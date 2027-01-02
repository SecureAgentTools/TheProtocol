"""frame-doctor's DNS check (§LEGALKIT 2026-09-20): with --edge-tls internal (a test frame on Caddy's own CA) a public
name that does not resolve is a NOTE, because nothing needs it until the frame federates; with acme it stays a
refusal (Let's Encrypt cannot issue for a name that does not point here). The tools, the daemon, the ports and the
memory are patched out: this pins the one decision, not the host."""
import importlib.util
import os
import re
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("frame_doctor", os.path.join(HERE, "..", "frame-doctor.py"))
fd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fd)


def _quiet_host(monkeypatch, answers):
    monkeypatch.setattr(fd.shutil, "which", lambda tool: "/usr/bin/" + tool)
    monkeypatch.setattr(fd, "run", lambda *a, **k: (0, "27.0.0\n", ""))
    monkeypatch.setattr(fd, "port_free", lambda p: True)
    monkeypatch.setattr(fd, "host_ipv4s", lambda: {"203.0.113.10"})
    monkeypatch.setattr(fd, "resolve_public", lambda name: answers)
    for name in ("mem_gib", "disk_gb", "free_gb", "mem_total_gib"):
        if hasattr(fd, name):
            monkeypatch.setattr(fd, name, lambda *a, **k: 10_000)


def _args(tls):
    return SimpleNamespace(name="zz", public_name="zz.example.invalid", stack_root="/nonexistent-zz", images_prefix="theprotocol",
                           version="0", federation_port=8463, bundle_port=8464, ledger_port=8466, edge_https_port=8543,
                           edge_http_port=8580, edge_tls=tls, min_mem_gib=0, min_disk_gb=0, edge_via=None)


def _dns_lines(items):
    return [s for s in items if "A record" in s or "resolves to" in s]


def test_internal_tls_makes_a_missing_record_a_note(monkeypatch):
    _quiet_host(monkeypatch, answers=[])
    problems, notes = fd.checks(_args("internal"))
    assert _dns_lines(problems) == [], problems
    assert len(_dns_lines(notes)) == 1 and "internal TLS" in _dns_lines(notes)[0]


def test_internal_tls_makes_a_foreign_record_a_note(monkeypatch):
    _quiet_host(monkeypatch, answers=["198.51.100.7"])
    problems, notes = fd.checks(_args("internal"))
    assert _dns_lines(problems) == []
    assert len(_dns_lines(notes)) == 1 and "federates" in _dns_lines(notes)[0]


def test_acme_keeps_the_refusal(monkeypatch):
    """The control: the decision is on the TLS mode, not a loosening of the check."""
    _quiet_host(monkeypatch, answers=[])
    problems, notes = fd.checks(_args("acme"))
    assert len(_dns_lines(problems)) == 1 and "create one" in _dns_lines(problems)[0]
    assert _dns_lines(notes) == []


def test_a_record_pointing_here_is_quiet_either_way(monkeypatch):
    _quiet_host(monkeypatch, answers=["203.0.113.10"])
    for tls in ("acme", "internal"):
        problems, notes = fd.checks(_args(tls))
        assert _dns_lines(problems) == [] and _dns_lines(notes) == []


def test_a_host_without_curl_is_told_what_will_not_work(monkeypatch):
    """87-HK: the frame runner asks SPIRE through the host's curl, for an agent's certificate request alone."""
    for there in (True, False):
        _quiet_host(monkeypatch, answers=["203.0.113.10"])
        monkeypatch.setattr(fd.shutil, "which", lambda tool: "/usr/bin/" + tool if there or tool != "curl" else None)
        problems, notes = fd.checks(_args("internal"))
        assert not [p for p in problems if "curl" in p] and len([n for n in notes if "`curl`" in n]) == (not there)


def test_the_compose_version_is_held_to_the_minimum_its_message_names():
    """CB-076: the check compared the major version only, so docker compose 2.20 passed a check that asks for 2.24."""
    for ok in ("2.24.0", "2.24", "v2.29.7", "2.40.3\n", "3.0.0"):
        assert fd.compose_version_problem(ok) is None, ok
    for old in ("2.20.2", "v2.23.9", "1.29.2"):
        assert "2.24 or newer" in fd.compose_version_problem(old), old
    assert "not a version" in fd.compose_version_problem("garbage")


def test_checks_refuses_a_compose_older_than_2_24(monkeypatch):
    _quiet_host(monkeypatch, answers=["203.0.113.10"])
    monkeypatch.setattr(fd, "run", lambda argv, **k: (0, "2.20.2", "") if argv[:3] == ["docker", "compose", "version"]
                        else (0, "27.0.0\n", ""))
    problems, _ = fd.checks(_args("internal"))
    assert [p for p in problems if "docker compose 2.20.2 is too old" in p]


def test_a_finished_frame_is_named_as_running_not_interrupted(tmp_path):
    """§EXTTEST run 2: the doctor called a finished, running frame 'an interrupted standup ... frame-up resumes it'."""
    (tmp_path / "devframe-1700000000").mkdir()
    assert not fd.finished_frame(str(tmp_path), "devframe")
    (tmp_path / "devframe-1700000001").mkdir()
    (tmp_path / "devframe-1700000001" / "frame-up.json").write_text("{}")
    assert fd.finished_frame(str(tmp_path), "devframe")
    assert not fd.finished_frame(str(tmp_path), "other")


def test_a_dangling_compose_link_is_found(tmp_path, monkeypatch):
    """§EXTTEST run 2, finding 1: Docker Desktop's links in a WSL distribution point at nothing while it is stopped."""
    plugins = tmp_path / ".docker" / "cli-plugins"
    plugins.mkdir(parents=True)
    (plugins / "docker-compose").symlink_to(tmp_path / "nowhere" / "docker-compose")
    monkeypatch.setattr(fd.os.path, "expanduser", lambda p: str(tmp_path / p[2:]) if p.startswith("~/") else p)
    assert str(plugins / "docker-compose") in fd.dangling_compose_links()


# kit beta.30 (agentvault2-7c, 2026-10-31; the dev machine's beta.29 run, finding 2): a downloaded kit's images are public
def test_an_image_only_a_profile_starts_is_not_asked_for():
    """95-KF: frame-up pulls what this list names and refuses when one cannot be pulled; the speech sidecar's image is on no
    public host, so a clean server was refused."""
    tdir = os.path.join(fd.EXPORT_ROOT, "templates", "frame-test")
    assert re.search(r"(?m)^FT_SPEECH_IMAGE=\S+$", open(os.path.join(tdir, "frame-test.env.tmpl")).read())     # it is named there
    got = fd.public_images()
    assert not [i for i in got if "speech" in i]
    assert {"caddy:2-alpine"} <= set(got) and any(i.startswith("nginx:") for i in got) and any("spire-server" in i for i in got)
    assert any(i.startswith("postgres:") for i in got) and len(got) >= 8


def test_the_default_images_prefix_is_the_public_namespace_unless_build_sh_made_all_six(monkeypatch):
    monkeypatch.delenv("IMAGE_REGISTRY", raising=False)
    assert fd.default_images_prefix("1.0.0-beta.30", inspect=lambda ref: False) == fd.PUBLIC_IMAGES_PREFIX
    assert fd.default_images_prefix("1.0.0-beta.30", inspect=lambda ref: True) == fd.LOCAL_IMAGES_PREFIX
    five = lambda ref: not ref.startswith("localhost/theprotocol/directory:")   # one local image missing: the public namespace
    assert fd.default_images_prefix("1.0.0-beta.30", inspect=five) == fd.PUBLIC_IMAGES_PREFIX
    monkeypatch.setenv("IMAGE_REGISTRY", "registry.example.org/mine")
    assert fd.default_images_prefix("1.0.0-beta.30", inspect=lambda ref: True) == "registry.example.org/mine"
    assert fd.PUBLIC_IMAGES_PREFIX == "images.theprotocol.cloud/theprotocol"
