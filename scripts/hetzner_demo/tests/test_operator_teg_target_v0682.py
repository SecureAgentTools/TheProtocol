"""V0682 82-S4: the host's Prometheus scrapes an operator's TEG where it answers.

The operator bundle's TEG binds a unix socket from this release (GUNICORN_BIND: unix:/sock/teg/teg.sock) and has no TCP
listener; its nginx-teg serves the TEG's /metrics on its plain health listener (8080). Both target writers (the file_sd
one, sidecars.file_sd_targets, and the static yml one, standup_extras.prometheus_jobs) wrote cloud-op-<op>-teg:8080 for
every operator, a target that can never answer on such a stack: FrameComponentDown for a healthy operator, the class
V0674 74-TH closed for the frames. Each writer now reads the operator's own compose (operator_teg_target): a TEG on a
socket is scraped at cloud-op-<op>-nginx-teg:8080; an older stack (a TCP TEG), or one whose compose cannot be read, keeps
cloud-op-<op>-teg:8080. The job name and labels stay, so FrameComponentDown and the status page key on the same series.
RED on stack 595dfb85: both writers, and wire(), name cloud-op-<op>-teg:8080 for an operator whose compose binds the socket
(4 tests), and the rule's two new functions do not exist (2). The controls go through the writers alone and pass on both
trees: an older stack, a missing compose and a bind that is not the TEG's socket keep the TEG's own address.
"""
import pathlib
import sys
import types

import pytest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import sidecars as sc  # noqa: E402

ex = sc.extras   # the module sidecars itself calls, so a stub set here is the one wire() reaches

BUNDLE = (HERE.parents[1] / "distribution" / "nginx-templates" / "docker-compose.operator.yml").read_text(encoding="utf-8")
BIND = "      GUNICORN_BIND: unix:/sock/teg/teg.sock\n"
OLDER = BUNDLE.replace(BIND, "", 1)    # the bundle before V0682: the TEG states no GUNICORN_BIND (gunicorn's 0.0.0.0:8080)


def _stack(root, op, compose):
    d = root / f"cloud-op-{op}"
    d.mkdir(parents=True, exist_ok=True)
    (d / "docker-compose.operator.yml").write_text(compose, encoding="utf-8")


def _frame(root, ops):
    return {"name": "harbor", "env_label": "sandbox", "stack_dir": str(root / "harbor-1790000000") + "/", "operators": ops}


def _teg_target(targets, op):
    [g] = [t for t in targets if t["labels"]["job"] == f"{op}-teg"]
    return g["targets"]


def _job(text, job):
    return text.split(f"job_name: '{job}'", 1)[1].split("job_name:", 1)[0]


@pytest.fixture
def static_writer(tmp_path, monkeypatch):
    """prometheus_jobs against a scratch prometheus.yml, the operator stacks under tmp_path, and its closing reload of the
    host's Prometheus (docker exec) stubbed, so a test never touches it."""
    monkeypatch.setattr(ex, "subprocess", types.SimpleNamespace(
        run=lambda *a, **k: types.SimpleNamespace(returncode=0, stdout="", stderr="")))
    monkeypatch.setattr(ex, "OPERATOR_STACK_ROOT", str(tmp_path), raising=False)
    prom = tmp_path / "prometheus.yml"
    prom.write_text("scrape_configs:\n", encoding="utf-8")
    return prom


def test_a_socket_operator_is_scraped_through_its_nginx_teg(tmp_path):
    _stack(tmp_path, "harborop", BUNDLE)
    t = sc.file_sd_targets(_frame(tmp_path, ["harborop"]))
    [g] = [x for x in t if x["labels"]["job"] == "harborop-teg"]
    assert g["targets"] == ["cloud-op-harborop-nginx-teg:8080"]
    assert g["labels"] == {"job": "harborop-teg", "component": "teg", "frame": "harborop", "parent": "harbor", "env": "sandbox"}
    [reg] = [x for x in t if x["labels"]["job"] == "harborop-registry"]
    assert reg["targets"] == ["cloud-op-harborop-registry:8000"]                 # the registry's target as always


def test_the_static_writer_scrapes_the_same_address(tmp_path, static_writer):
    _stack(tmp_path, "harborop", BUNDLE)
    n = ex.prometheus_jobs("harbor", "sandbox", ["harborop"], prom_path=str(static_writer), join=lambda *a, **k: None)
    text = static_writer.read_text(encoding="utf-8")
    assert n == 3
    job = _job(text, "harborop-teg")
    assert "targets: ['cloud-op-harborop-nginx-teg:8080']" in job and "component: 'teg'" in job and "frame: 'harborop'" in job
    assert "cloud-op-harborop-teg:8080" not in text


def test_wire_hands_the_static_writer_the_frames_stack_root(tmp_path, static_writer, monkeypatch):
    stacks = tmp_path / "stacks"                       # not the writer's default root: only wire() can name it
    _stack(stacks, "harborop", BUNDLE)
    monkeypatch.setattr(sc, "ensure_on_network", lambda *a, **k: "stub")
    m = {"prometheus": {"mode": "static-yml", "config": str(static_writer)}}
    f = dict(_frame(stacks, ["harborop"]), frame_label="Harbor", ticker="HRB", currency_name="Harbor Unit", role="sandbox frame",
             public_url="https://harbor.example", es_public_url="", es_port=0, fed_port=0, identity_net="")
    sc.wire(m, f, only={"prometheus"}, log=lambda *a, **k: None)
    assert "targets: ['cloud-op-harborop-nginx-teg:8080']" in _job(static_writer.read_text(encoding="utf-8"), "harborop-teg")


def test_a_mixed_frame_scrapes_each_operator_where_it_answers(tmp_path):
    _stack(tmp_path, "newop", BUNDLE)
    _stack(tmp_path, "oldop", OLDER)
    t = sc.file_sd_targets(_frame(tmp_path, ["newop", "oldop"]))
    assert _teg_target(t, "newop") == ["cloud-op-newop-nginx-teg:8080"]
    assert _teg_target(t, "oldop") == ["cloud-op-oldop-teg:8080"]


def test_the_rule_reads_the_bundle_it_ships_with():
    assert BIND in BUNDLE
    assert ex.operator_teg_binds_socket(BUNDLE) and not ex.operator_teg_binds_socket(OLDER)


def test_the_operator_stack_root_follows_the_frames_stack_dir():
    assert sc.operator_stack_root({"stack_dir": "/srv/stacks/harbor-1790000000/"}) == "/srv/stacks"
    assert sc.operator_stack_root({"stack_dir": ""}) == ex.OPERATOR_STACK_ROOT == "/opt/theprotocol/stack"


# ---- controls: through the writers alone, so they pass on both trees -----------------------------------------------

def test_control_an_older_operator_keeps_the_tegs_own_address(tmp_path):
    _stack(tmp_path, "oldop", OLDER)
    assert _teg_target(sc.file_sd_targets(_frame(tmp_path, ["oldop"])), "oldop") == ["cloud-op-oldop-teg:8080"]


def test_control_the_static_writer_keeps_an_older_operators_address(tmp_path, static_writer):
    _stack(tmp_path, "oldop", OLDER)
    ex.prometheus_jobs("harbor", "sandbox", ["oldop"], prom_path=str(static_writer), join=lambda *a, **k: None)
    assert "targets: ['cloud-op-oldop-teg:8080']" in _job(static_writer.read_text(encoding="utf-8"), "oldop-teg")


def test_control_an_operator_without_a_readable_compose_keeps_the_tegs_own_address(tmp_path):
    assert _teg_target(sc.file_sd_targets(_frame(tmp_path, ["nostack"])), "nostack") == ["cloud-op-nostack-teg:8080"]


@pytest.mark.parametrize("shape,line", [
    (BUNDLE.replace(BIND, "      # GUNICORN_BIND: unix:/sock/teg/teg.sock\n", 1), "      # GUNICORN_BIND: unix:"),     # commented
    (OLDER.replace("      TEG_LAYER_URL: https://nginx-teg:8443\n",
                   "      TEG_LAYER_URL: https://nginx-teg:8443\n" + BIND, 1), BIND),                              # on the registry
    (BUNDLE.replace(BIND, "      GUNICORN_BIND: 0.0.0.0:8080\n", 1), "      GUNICORN_BIND: 0.0.0.0:8080"),        # a TCP bind
], ids=["commented", "on-the-registry", "tcp-bind"])
def test_control_a_bind_that_is_not_the_tegs_socket_does_not_count(tmp_path, shape, line):
    assert line in shape                      # the shape was made, so the address below is about it
    _stack(tmp_path, "someop", shape)
    assert _teg_target(sc.file_sd_targets(_frame(tmp_path, ["someop"])), "someop") == ["cloud-op-someop-teg:8080"]
