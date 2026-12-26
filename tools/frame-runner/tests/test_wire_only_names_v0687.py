"""V0687 (the demonstration network, session-lead's decision 1 of 2026-12-21): the runner policy's `wire_only_names`.

A production frame named in the policy is wired into ONLY the host sidecar pieces listed for it (`--wire-only a,b`), not the fleet's whole
wiring (`--wire-prod`); every other frame keeps `--wire-prod`, a nightly pair keeps its `--wire-only sni,bundle`. The policy is checked at
the runner's start: an unknown or repeated piece, an empty list, a nightly name or a malformed frame name refuses to start the runner,
never a frame's standup half way. The runner's list of pieces is pinned equal to the driver's own WIRE_PIECES.
"""
import ast
import importlib.util
import os
import pathlib
import shutil
import sys
import threading

import pytest

HERE = pathlib.Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("frame_runner_wireonly", HERE.parent / "frame_runner.py")
fr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fr)
_tspec = importlib.util.spec_from_file_location("test_frame_runner_rig_wo", HERE / "test_frame_runner.py")
base = importlib.util.module_from_spec(_tspec)
_tspec.loader.exec_module(base)

REGISTRY, TEG = "agentvault2-registry-a:v0470", "agentvault2-teg-layer:opprov1"
SPEC = dict(base.SPEC, frame_label="Washington", ticker="WAS", currency_name="Washington Unit", registry_image=REGISTRY,
            teg_image=TEG, location_label="Washington, D.C., USA", lat=38.9072, lng=-77.0369)


def _cfg(tmp_path, **extra):
    (tmp_path / "stack").mkdir(exist_ok=True)
    (tmp_path / "standup_driver.py").write_text(base.FAKE_DRIVER)
    shutil.copy(base.REPO_ROOT / "scripts" / "hetzner_demo" / "template_shape.py", tmp_path / "template_shape.py")
    (tmp_path / "template.yml.tmpl").write_text(base.FIXTURE_TEMPLATE)
    teardown = tmp_path / "teardown_hetzner_frame.sh"
    teardown.write_text(base.FAKE_TEARDOWN)
    teardown.chmod(0o755)
    plist = tmp_path / "protected-frames.list"
    plist.write_text("# fixture\neu\nasia\n")
    tok = tmp_path / "smtp.token"
    tok.write_text("a-real-looking-token\n")
    conf = {"images": {"registry": [REGISTRY], "teg": [TEG]}, "allowed_uids": [os.getuid(), 1000], "min_free_gb": 0,
            "max_load": 10 ** 6, "min_mem_gib": 0, "nightly": {"dir": str(tmp_path / "nightly")},
            "mail": {"server": "smtp.example.test", "address": "noreply@example.test", "token_file": str(tok)}}
    conf.update(extra)
    return fr.Config(conf=conf, socket=str(tmp_path / "run" / "fr.sock"), state=str(tmp_path / "state"),
                     driver=str(tmp_path / "standup_driver.py"), teardown=str(teardown), python=sys.executable,
                     stack_root=str(tmp_path / "stack"), protected_list=str(plist), template=str(tmp_path / "template.yml.tmpl"))


def _plan_argv(tmp_path, name, **extra):
    cfg = _cfg(tmp_path, **extra)
    srv = fr.make_server(cfg)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        r = fr.call(cfg.socket, {"op": "plan", "spec": {**SPEC, "name": name}}, timeout=60)
        assert r["ok"] is True and r["result"]["plan_ok"] is True, r
        mine = [c for c in base.calls(tmp_path) if c["argv"][c["argv"].index("--name") + 1] == name and "--plan" in c["argv"]]
        return mine[-1]["argv"]
    finally:
        srv.shutdown()
        srv.server_close()


def val(argv, flag):
    return argv[argv.index(flag) + 1]


def test_a_named_frame_is_wired_into_its_pieces_only(tmp_path):
    argv = _plan_argv(tmp_path, "washington", wire_only_names={"washington": "prometheus,auditor,sni"})
    assert val(argv, "--wire-only") == "prometheus,auditor,sni"
    assert "--wire-prod" not in argv, "the whole fleet wiring (apex, directory) must not be asked for a frame the policy limits"


def test_control_a_frame_not_named_keeps_the_whole_wiring(tmp_path):
    argv = _plan_argv(tmp_path, "juice", wire_only_names={"washington": "prometheus,auditor,sni"})
    assert "--wire-prod" in argv and "--wire-only" not in argv


def test_control_no_key_is_the_old_behaviour(tmp_path):
    argv = _plan_argv(tmp_path, "washington")
    assert "--wire-prod" in argv and "--wire-only" not in argv


def test_wire_prod_off_wires_nothing_even_for_a_named_frame(tmp_path):
    argv = _plan_argv(tmp_path, "washington", wire_prod=False, wire_only_names={"washington": "sni"})
    assert "--wire-prod" not in argv and "--wire-only" not in argv


@pytest.mark.skipif(os.getuid() != 0, reason="the nightly names are root's")
def test_control_a_nightly_frame_keeps_its_own_pieces(tmp_path):
    argv = _plan_argv(tmp_path, "nt261221x1a", wire_only_names={"washington": "prometheus,auditor,sni"})
    assert val(argv, "--wire-only") == "sni,bundle" and "--wire-prod" not in argv


@pytest.mark.parametrize("bad", [
    {"washington": "prometheus,nosuchpiece"},          # a piece the driver does not know
    {"washington": "sni,sni"},                         # a piece twice
    {"washington": ""},                                # nothing
    {"washington": "sni,,bundle"},                     # an empty piece
    {"nt261221x1a": "sni"},                            # the nightly job's namespace
    {"Washington": "sni"},                             # not a frame name
    {"a": "sni"},                                      # not a frame name (too short)
])
def test_a_bad_policy_refuses_the_runner_at_start(tmp_path, bad):
    with pytest.raises(SystemExit) as exc:
        _cfg(tmp_path, wire_only_names=bad)
    assert "wire_only_names" in str(exc.value)


def test_the_runners_pieces_are_the_drivers_pieces():
    tree = ast.parse((base.REPO_ROOT / "scripts" / "hetzner_demo" / "standup_driver.py").read_text())
    driver = next(ast.literal_eval(n.value) for n in tree.body
                  if isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "WIRE_PIECES" for t in n.targets))
    assert tuple(driver) == fr.WIRE_ONLY_PIECES
