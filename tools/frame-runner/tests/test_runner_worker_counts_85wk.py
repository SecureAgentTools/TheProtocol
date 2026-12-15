"""85-WK (2026-12-11): the three worker counts a frame owner may ask for, at the frame runner.

A real server on a temporary socket and a FAKE driver (test_frame_runner.py's rig). What a request may carry:
  - registry_workers (1-16), teg_workers (1-8) and event_store_workers (1-4): each a whole number inside its bounds, each
    left out (or null) for the provisioner's default of 4 / 4 / 2;
  - a value outside its bounds, a boolean, a text or a fraction is refused with its sentence BEFORE the driver is called;
  - the driver gets the flag of each count the request named, and no flag for a count it did not: a request that names none
    asks the driver for exactly what it asked before this order (the controls);
  - a resume carries the counts of the frame's own record, and a nightly pair's policy count yields to a request's own.
"""
import importlib.util
import pathlib

import pytest

HERE = pathlib.Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("frame_runner_workers", HERE.parent / "frame_runner.py")
fr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fr)
_tspec = importlib.util.spec_from_file_location("test_frame_runner_rig_workers", HERE / "test_frame_runner.py")
base = importlib.util.module_from_spec(_tspec)
_tspec.loader.exec_module(base)

rig = base.rig            # the same server, the same fake driver
call, calls, SPEC = base.call, base.calls, base.SPEC
FLAGS = ("--registry-workers", "--teg-workers", "--event-store-workers")


def argv_of(tmp_path, plan=True):
    return [c for c in calls(tmp_path) if ("--plan" in c["argv"]) == plan][-1]["argv"]


def val(argv, flag):
    return argv[argv.index(flag) + 1]


def test_control_a_request_that_names_no_count_asks_the_driver_for_none(rig):
    cfg, _, tmp_path = rig
    assert call(cfg, op="plan", spec=SPEC)["result"]["plan_ok"] is True
    argv = argv_of(tmp_path)
    for flag in FLAGS:
        assert flag not in argv, f"{flag} reached the driver from a request that did not name it"


def test_the_three_counts_reach_the_driver_as_its_three_flags(rig):
    cfg, _, tmp_path = rig
    spec = {**SPEC, "registry_workers": 1, "teg_workers": 1, "event_store_workers": 1}
    assert call(cfg, op="plan", spec=spec)["result"]["plan_ok"] is True
    argv = argv_of(tmp_path)
    assert [val(argv, f) for f in FLAGS] == ["1", "1", "1"]


def test_the_bounds_are_inclusive_at_both_ends(rig):
    cfg, _, tmp_path = rig
    spec = {**SPEC, "registry_workers": 16, "teg_workers": 8, "event_store_workers": 4}
    assert call(cfg, op="plan", spec=spec)["result"]["plan_ok"] is True
    assert [val(argv_of(tmp_path), f) for f in FLAGS] == ["16", "8", "4"]


def test_only_the_counts_a_request_names_are_passed(rig):
    cfg, _, tmp_path = rig
    assert call(cfg, op="plan", spec={**SPEC, "teg_workers": 2})["result"]["plan_ok"] is True
    argv = argv_of(tmp_path)
    assert val(argv, "--teg-workers") == "2"
    assert "--registry-workers" not in argv and "--event-store-workers" not in argv


def test_a_null_count_is_the_default_and_passes_no_flag(rig):
    cfg, _, tmp_path = rig
    spec = {**SPEC, "registry_workers": None, "teg_workers": None, "event_store_workers": None}
    assert call(cfg, op="plan", spec=spec)["result"]["plan_ok"] is True
    for flag in FLAGS:
        assert flag not in argv_of(tmp_path)


@pytest.mark.parametrize("field, bad, bound", [
    ("registry_workers", 0, 16), ("registry_workers", 17, 16), ("registry_workers", -1, 16),
    ("teg_workers", 0, 8), ("teg_workers", 9, 8),
    ("event_store_workers", 0, 4), ("event_store_workers", 5, 4),
    ("registry_workers", True, 16), ("teg_workers", "4", 8), ("event_store_workers", 2.5, 4),
])
def test_a_count_outside_its_bounds_is_refused_with_its_sentence_before_the_driver(rig, field, bad, bound):
    cfg, _, tmp_path = rig
    r = call(cfg, op="plan", spec={**SPEC, field: bad})
    assert r["ok"] is False, r
    assert field in r["refused"] and f"from 1 to {bound}" in r["refused"], r["refused"]
    assert not (tmp_path / "calls.jsonl").exists(), "the driver ran for a request the runner should have refused"


def test_a_standup_with_an_out_of_bounds_count_never_starts(rig):
    cfg, _, _ = rig
    r = call(cfg, op="standup", spec={**SPEC, "teg_workers": 99})
    assert r["ok"] is False and "teg_workers" in r["refused"]
    assert call(cfg, op="status")["result"]["jobs"] == []


def test_a_resume_carries_the_counts_the_frame_was_built_with(rig):
    cfg, _, tmp_path = rig
    spec = {**SPEC, "registry_workers": 1, "teg_workers": 1, "event_store_workers": 1}
    started = call(cfg, op="standup", spec=spec)["result"]
    assert started["started"] is True
    assert base.wait_state(cfg, started["job"]["id"])["state"] == "succeeded"
    rid = call(cfg, op="resume", name="juice", from_step="wire")["result"]["job"]["id"]
    assert base.wait_state(cfg, rid)["state"] == "succeeded"
    resumed = [c for c in calls(tmp_path) if "--resume-stack-dir" in c["argv"]][-1]["argv"]
    assert [val(resumed, f) for f in FLAGS] == ["1", "1", "1"], "a resume must render the frame it was born as"


def test_the_runner_lists_the_three_fields_in_its_closed_spec(rig, monkeypatch):
    cfg, srv, _ = rig
    # a ping also reports image drift, which asks the docker CLI: a CI container has none, and this test reads the spec
    monkeypatch.setattr(srv.runner, "image_drift", lambda: [])
    fields = call(cfg, op="ping")["result"]["spec_fields"]
    for f in ("registry_workers", "teg_workers", "event_store_workers"):
        assert f in fields


def test_the_runner_and_the_driver_agree_on_every_bound():
    """The runner's bounds are the driver's: a count the runner lets through must not be one the driver refuses."""
    import sys
    driver_dir = base.REPO_ROOT / "scripts" / "hetzner_demo"
    sys.path.insert(0, str(driver_dir))
    try:
        drv = importlib.import_module("standup_driver")
    finally:
        sys.path.remove(str(driver_dir))
    runner = {key: high for key, _flag, _what, high in fr.WORKER_FIELDS}
    driver = {attr: high for attr, _field, _flag, _what, _kind, high in drv.WORKER_FLAGS}
    assert runner == driver
    assert [flag for _k, flag, _w, _h in fr.WORKER_FIELDS] == [flag for _a, _f, flag, *_ in drv.WORKER_FLAGS]


def _nightly_argv(rig, **counts):
    cfg, srv, tmp_path = rig
    cfg.nightly_registry_workers = 8                  # sbx-alpha's, the nightly policy's registry count
    cfg.nightly_dir = str(tmp_path / "nightly")
    return srv.runner.driver_argv({**SPEC, **counts, "nightly": {"pair": "nt261211x1", "role": "a"}}, allocate=False)


def test_a_nightly_pair_keeps_the_policys_registry_count_when_the_request_names_none(rig):
    argv = _nightly_argv(rig)
    assert argv.count("--registry-workers") == 1 and val(argv, "--registry-workers") == "8"
    assert "--teg-workers" not in argv and "--event-store-workers" not in argv


def test_a_requests_own_registry_count_wins_over_the_nightly_policys_and_is_passed_once(rig):
    argv = _nightly_argv(rig, registry_workers=1)
    assert argv.count("--registry-workers") == 1 and val(argv, "--registry-workers") == "1"


def test_a_nightly_pair_takes_the_policys_registry_count_beside_a_request_for_the_others(rig):
    argv = _nightly_argv(rig, teg_workers=2)
    assert val(argv, "--registry-workers") == "8" and val(argv, "--teg-workers") == "2"
