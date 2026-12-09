"""V0680 80-KC (session-volume): a frame admin's CURRENT login comes from the frame admins' secret files, not from the standup's FIRST_ADMIN_PASSWORD.

A frame whose admin password was rotated after its standup keeps the standup's FIRST_ADMIN_PASSWORD in its env file, and a driver that logs in
with it gets 401 (EU's and sbx-alpha's, 2026-11-29). standup_extras.frame_admin_login reads, in order: STANDUP_ADMIN_CREDS_FILE (73-R1's
override), EU's and ASIA's frame admins file, the sandbox pair's creds files, the frame's own .<name>_frame_admin.secret.json, and only then
the env file (a frame just stood up, before any rotation). A file readable by others is ignored. Every test rotates a password: the env
file holds the stale one.
    python3 -m pytest scripts/hetzner_demo/tests/test_frame_admin_login_80kc.py -q"""
import importlib.util, json, os, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))


def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE.parent / f"{name}.py")
    mod = importlib.util.module_from_spec(spec); sys.modules[name] = mod; spec.loader.exec_module(mod)
    return mod


EX = load("standup_extras")
SF = load("standup_federate")
STALE = {"FIRST_ADMIN_EMAIL": "admin@frame.example", "FIRST_ADMIN_PASSWORD": "stale-standup-password"}


def write(p, body, mode=0o600):
    p.write_text(json.dumps(body)); os.chmod(p, mode)
    return p


def test_eu_and_asia_read_their_frame_admins_file(tmp_path, monkeypatch):
    monkeypatch.delenv("STANDUP_ADMIN_CREDS_FILE", raising=False)
    write(tmp_path / ".eu_asia_frame_admins.secret.json",
          {"_written": "x", "frames": {"eu": {"admin_email": "admin@frame.example", "admin_password": "rotated-eu"}}})
    lg = EX.frame_admin_login("eu", STALE, secrets_dir=str(tmp_path))
    assert (lg["admin_email"], lg["admin_password"]) == ("admin@frame.example", "rotated-eu")
    assert lg["source"] == ".eu_asia_frame_admins.secret.json[eu]"


def test_the_sandbox_pair_reads_its_creds_file(tmp_path, monkeypatch):
    monkeypatch.delenv("STANDUP_ADMIN_CREDS_FILE", raising=False)
    write(tmp_path / ".sbx_alpha_creds.secret.json", {"admin_email": "admin@frame.example", "admin_password": "rotated-alpha", "rotated": "x"})
    lg = EX.frame_admin_login("sbx-alpha", STALE, secrets_dir=str(tmp_path))
    assert (lg["admin_password"], lg["source"]) == ("rotated-alpha", ".sbx_alpha_creds.secret.json")


def test_any_other_frame_reads_its_own_frame_admin_file(tmp_path, monkeypatch):
    monkeypatch.delenv("STANDUP_ADMIN_CREDS_FILE", raising=False)
    write(tmp_path / ".sandbox-g_frame_admin.secret.json", {"admin_email": "admin@frame.example", "admin_password": "rotated-g"})
    lg = EX.frame_admin_login("sandbox-g", STALE, secrets_dir=str(tmp_path))
    assert (lg["admin_password"], lg["source"]) == ("rotated-g", ".sandbox-g_frame_admin.secret.json")


def test_the_env_file_only_when_nothing_is_on_file(tmp_path, monkeypatch):
    monkeypatch.delenv("STANDUP_ADMIN_CREDS_FILE", raising=False)
    lg = EX.frame_admin_login("fresh", STALE, secrets_dir=str(tmp_path))
    assert (lg["admin_password"], lg["source"]) == ("stale-standup-password", "env:FIRST_ADMIN_PASSWORD")


def test_a_file_readable_by_others_is_ignored(tmp_path, monkeypatch):
    monkeypatch.delenv("STANDUP_ADMIN_CREDS_FILE", raising=False)
    write(tmp_path / ".sandbox-g_frame_admin.secret.json", {"admin_email": "admin@frame.example", "admin_password": "rotated-g"}, mode=0o644)
    assert EX.frame_admin_login("sandbox-g", STALE, secrets_dir=str(tmp_path))["source"] == "env:FIRST_ADMIN_PASSWORD"


def test_the_73r1_override_still_wins(tmp_path, monkeypatch):
    write(tmp_path / ".sandbox-g_frame_admin.secret.json", {"admin_email": "admin@frame.example", "admin_password": "rotated-g"})
    ov = write(tmp_path / "override.json", {"sandbox-g": {"admin_email": "other@frame.example", "admin_password": "override"}})
    monkeypatch.setenv("STANDUP_ADMIN_CREDS_FILE", str(ov))
    lg = EX.frame_admin_login("sandbox-g", STALE, secrets_dir=str(tmp_path))
    assert (lg["admin_email"], lg["admin_password"], lg["source"]) == ("other@frame.example", "override", "STANDUP_ADMIN_CREDS_FILE")


def test_the_secrets_dir_is_read_at_call_time_not_at_import(tmp_path, monkeypatch):
    monkeypatch.delenv("STANDUP_ADMIN_CREDS_FILE", raising=False)
    write(tmp_path / ".sandbox-g_frame_admin.secret.json", {"admin_email": "admin@frame.example", "admin_password": "rotated-g"})
    monkeypatch.setattr(EX, "SECRETS_DIR", str(tmp_path))
    assert EX.frame_admin_login("sandbox-g", STALE)["admin_password"] == "rotated-g"


def test_frame_facts_takes_the_current_login(tmp_path, monkeypatch):
    monkeypatch.delenv("STANDUP_ADMIN_CREDS_FILE", raising=False)
    sd = tmp_path / "stack"; sd.mkdir()
    (sd / "hetzner-demo-run.json").write_text(json.dumps({"name": "sbx-alpha", "ts": 1, "public_url": "https://sbx-alpha.example"}))
    (sd / ".env.frame-test").write_text("FIRST_ADMIN_EMAIL=admin@frame.example\nFIRST_ADMIN_PASSWORD=stale-standup-password\nSPIRE_TRUST_DOMAIN=a.example\n")
    (sd / "docker-compose.frame-test.yml").write_text('ports:\n  - "127.0.0.1:8150:8000"\n')
    sec = tmp_path / "secrets"; sec.mkdir()
    write(sec / ".sbx_alpha_creds.secret.json", {"admin_email": "admin@frame.example", "admin_password": "rotated-alpha"})
    monkeypatch.setattr(SF.extras, "SECRETS_DIR", str(sec))          # standup_federate loads its own standup_extras
    f = SF.frame_facts(str(sd))
    assert f["admin_password"] == "rotated-alpha"


def test_onboarding_logs_in_with_the_current_login(tmp_path, monkeypatch):
    OB = load("onboard_sovereign_agents")
    monkeypatch.delenv("STANDUP_ADMIN_CREDS_FILE", raising=False)
    sd = tmp_path / "stack"; sd.mkdir()
    (sd / "hetzner-demo-run.json").write_text(json.dumps({"name": "eu", "ts": 1}))
    envp = sd / ".env.frame-test"
    envp.write_text("FIRST_ADMIN_EMAIL=admin@frame.example\nFIRST_ADMIN_PASSWORD=stale-standup-password\n")
    sec = tmp_path / "secrets"; sec.mkdir()
    write(sec / ".eu_asia_frame_admins.secret.json", {"frames": {"eu": {"admin_email": "admin@frame.example", "admin_password": "rotated-eu"}}})
    monkeypatch.setattr(OB._extras, "SECRETS_DIR", str(sec))         # onboarding loads its own standup_extras
    sent = {}
    def fake_http(method, url, body=None, headers=None, form=False):
        sent.update(body or {})
        return 200, {"access_token": "t"}
    monkeypatch.setattr(OB, "http", fake_http)
    assert OB._admin_headers("http://127.0.0.1:1", envp) == {"Authorization": "Bearer t"}
    assert sent["password"] == "rotated-eu"
