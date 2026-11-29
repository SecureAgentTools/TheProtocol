"""V0674 74-TB (Guild gwo_baf489de5a39f40d5d5db497): when a federation call is slow, the suite records WHICH hop was slow.

The hops of one call: the docker daemon (exec create, start, inspect), the command in the container (curl), the MCP server, the registry
route (and, for an unverifiable admin bearer, its admin throttle and the Redis calls it takes) and the database. The call's own phases come
from the exec; a call that takes SLOW_CALL_SEC or more gets the rest probed once, and the verdict names what read slow, never why."""
from __future__ import annotations

import asyncio
import json
import re
import time
from types import SimpleNamespace

import pytest

from agentvault_registry.api_tests import multiframe_helpers as M
from agentvault_registry.api_tests.federation_suite import hops as H
from agentvault_registry.api_tests.federation_suite import rig as R


# ── the exec's phases ─────────────────────────────────────────────────────────────────────────────────────────────────────────

class _Api:
    """A docker API whose three calls cost what the test plants."""

    def __init__(self, create=0.0, start=0.0, inspect=0.0, fail_first=False):
        self.d = (create, start, inspect)
        self.fail_first = fail_first
        self.created = 0

    def exec_create(self, cid, args, stdout=True, stderr=True):
        self.created += 1
        time.sleep(self.d[0])
        if self.fail_first and self.created == 1:
            raise RuntimeError("daemon hiccup")
        return {"Id": "e1"}

    def exec_start(self, eid, demux=False):
        time.sleep(self.d[1])
        return b"ok"

    def exec_inspect(self, eid):
        time.sleep(self.d[2])
        return {"Running": False, "ExitCode": 0}


def _plant_docker(monkeypatch, api):
    cont = SimpleNamespace(id="c1", client=SimpleNamespace(api=api))
    monkeypatch.setattr(M, "_get_container", lambda name: cont)
    # V0679 79-TH: these hold the docker exec road (a frame that holds a socket); without one an exec is refused by its sentence
    # before the daemon is asked, and an HTTP call to the registry takes the HTTP road (api_tests/http_road.py)
    from agentvault_registry.api_tests import http_road
    monkeypatch.setattr(http_road, "run", lambda *a, **k: None)
    monkeypatch.setattr(http_road, "docker_socket_present", lambda: True)


def test_an_exec_keeps_how_long_each_of_its_three_daemon_calls_took(monkeypatch):
    _plant_docker(monkeypatch, _Api(create=0.12, start=0.2, inspect=0.08))
    rc, out = M.exec_in_container("c", ["true"], 5)
    assert (rc, out) == (0, "ok"), "the exec's result is what it always was"
    ph = M.last_exec_phases()
    assert ph["create_ms"] >= 110 and ph["start_ms"] >= 190 and ph["inspect_ms"] >= 70 and ph["tries"] == 1
    assert ph["start_ms"] > ph["create_ms"] > ph["inspect_ms"], "each phase kept apart: the planted order of their sizes holds"


def test_a_retried_exec_adds_its_second_try_to_the_same_record(monkeypatch):
    _plant_docker(monkeypatch, _Api(create=0.05, fail_first=True))
    rc, out = M.exec_in_container("c", ["true"], 5)
    assert (rc, out) == (0, "ok"), "the retry behaves as before"
    ph = M.last_exec_phases()
    assert ph["tries"] == 2 and ph["create_ms"] >= 90, "both tries are in the record"


def test_the_next_exec_starts_a_fresh_record(monkeypatch):
    _plant_docker(monkeypatch, _Api(create=0.1))
    M.exec_in_container("c", ["true"], 5)
    first = M.last_exec_phases()["create_ms"]
    _plant_docker(monkeypatch, _Api(create=0.0))
    M.exec_in_container("c", ["true"], 5)
    second = M.last_exec_phases()
    assert first >= 90 and second["create_ms"] < first and second["tries"] == 1, "the second exec's record does not carry the first's time"


# ── the probes' lines ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_probe_lines_parse_and_a_line_that_is_not_one_is_dropped_never_invented():
    out = "process 200 0.009\nroute 401 0.031\ngarbage line\nthrottle 429 0.006\ndatabase 200 3.512\nmcp 000 -1\nunknown 200 1.0\n"
    got = {p.name: p for p in H.parse_probe_lines(out)}
    assert set(got) == {"process", "route", "throttle", "database", "mcp"}
    assert got["database"].ms == 3512 and got["database"].status == "200"
    assert got["throttle"].status == "429" and got["throttle"].ms == 6
    assert got["mcp"].ms is None and "failed" in got["mcp"].note


def test_the_probe_script_asks_each_hop_once_and_only_what_the_call_needs():
    base = H.probe_script(None, "", False)
    assert "process" in base and "route" in base and "database" in base
    assert "throttle" not in base, "a call that does not go through the admin throttle never adds to its count"
    assert "mcp" not in base, "no JWT: the MCP probe is left out (its minting may be the slow hop)"
    full = H.probe_script("JWT.X.Y", "/mcp/admin/rpc", True)
    assert "throttle" in full and "'mcp %{http_code}" in full and "Bearer JWT.X.Y" in full and "/mcp/admin/rpc" in full
    assert base.count("JWT.X.Y") == 0 and full.count("JWT.X.Y") == 1, "the JWT appears in the MCP probe alone"


# ── the verdict names the planted slow hop ───────────────────────────────────────────────────────────────────────────────────────

def _ct(**kw):
    d = dict(tool="theprotocol_adminRequest", total_ms=24000, execs=1, tries=1)
    d.update(kw)
    return H.CallTimes(**d)


def _fast():
    return [H.Probe("exec", 60), H.Probe("process", 9, "200"), H.Probe("route", 31, "401"), H.Probe("database", 37, "200"),
            H.Probe("throttle", 6, "429"), H.Probe("mcp", 40, "200")]


def _with(probes, name, ms):
    return [H.Probe(p.name, ms, p.status) if p.name == name else p for p in probes]


@pytest.mark.parametrize("hop,probe", [
    ("docker daemon", "exec"), ("registry process", "process"), ("registry route", "route"),
    ("admin throttle (Redis)", "throttle"), ("MCP server", "mcp"), ("database", "database"),
])
def test_each_probe_that_reads_slow_names_its_own_hop_and_no_other(hop, probe):
    v = H.explain(_ct(), _with(_fast(), probe, 9500))
    assert f"{hop} read 9.5 s afterwards" in v
    for other in ("docker daemon", "registry process", "registry route", "admin throttle (Redis)", "MCP server", "database"):
        if other != hop:
            assert f"{other} read" not in v, f"{other} was fast and is not named"


def test_the_calls_own_phases_name_the_daemon_the_command_or_the_login():
    assert "docker daemon: exec create 11.0 s and inspect 10.0 s" in H.explain(_ct(create_ms=11000, inspect_ms=10000, start_ms=50), _fast())
    assert "the command inside the container ran 22.0 s" in H.explain(_ct(start_ms=22000, create_ms=30), _fast())
    assert "minting the admin JWT took 6.0 s" in H.explain(_ct(login_ms=6000), _fast())
    v = H.explain(_ct(execs=1, tries=2, create_ms=5), _fast())
    assert "the exec was asked 2 times for 1 call(s)" in v


def test_an_unreadable_probe_is_said_so_not_called_fast():
    v = H.explain(_ct(), [H.Probe("route", None, "", "curl failed or timed out")] + _fast()[3:])
    assert "registry route: its probe could not be read afterwards (curl failed or timed out)" in v


def test_nothing_slow_afterwards_is_said_plainly_with_what_it_cannot_tell():
    v = H.explain(_ct(total_ms=23000, create_ms=40, start_ms=80, inspect_ms=30), _fast())
    assert "no hop read slow afterwards" in v
    assert "cannot tell a one-off from a path only this call takes" in v
    assert "slow:" not in v, "no hop is accused when none read slow"


# ── probe_hops with a planted slow hop ───────────────────────────────────────────────────────────────────────────────────────

def _planted(route_ms=31, noop_s=0.0, script_rc=0, drop=()):
    lines = {"process": "process 200 0.009", "route": f"route 401 {route_ms / 1000:.3f}", "database": "database 200 0.037",
             "throttle": "throttle 429 0.006", "mcp": "mcp 200 0.040"}

    def exec_fn(container, argv, timeout):
        if argv == ["true"]:
            time.sleep(noop_s)
            return 0, ""
        return script_rc, "\n".join(v for k, v in lines.items() if k not in drop) + "\n"
    return exec_fn


def test_probe_hops_names_a_planted_slow_route_and_a_planted_slow_exec(monkeypatch):
    monkeypatch.setattr(H, "SLOW_HOP_MS", 150)
    probes = asyncio.run(H.probe_hops("c", "JWT.X.Y", "/mcp/admin/rpc", _planted(route_ms=900, noop_s=0.0), throttle=True))
    v = H.explain(_ct(), probes)
    assert re.search(r"registry route read (8[5-9][0-9]|9[0-4][0-9]) ms afterwards", v) and "docker daemon read" not in v, v   # a planted 0.9 s, measured within a few ms
    probes = asyncio.run(H.probe_hops("c", "JWT.X.Y", "/mcp/admin/rpc", _planted(noop_s=0.3), throttle=True))
    v = H.explain(_ct(), probes)
    assert re.search(r"docker daemon read (29[0-9]|3[0-4][0-9]) ms afterwards", v) and "registry route read" not in v, v   # a planted 0.3 s, measured within a few ms


def test_a_probe_the_script_did_not_print_is_a_probe_that_could_not_be_read():
    probes = asyncio.run(H.probe_hops("c", None, "", _planted(drop=("database", "mcp"))))
    db = [p for p in probes if p.name == "database"][0]
    assert db.ms is None and "no line" in db.note
    assert not [p for p in probes if p.name == "mcp"], "no JWT: no MCP probe was asked, so none is reported missing"


# ── the real client records the call and probes a slow one ───────────────────────────────────────────────────────────────────

def _answer(payload):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps(payload)}]}})
    return 0, f"{body}\n{R._HTTP_MARKER}200--"


def _client(monkeypatch, exec_fn, phases=None):
    monkeypatch.setattr(R, "exec_in_container", exec_fn)
    monkeypatch.setattr(R, "last_exec_phases", lambda: dict(phases or {}))
    monkeypatch.setattr(R, "record_transport_lost", lambda: None)
    c = R.MCPClient(SimpleNamespace(container="sbx-alpha-registry", label="sandbox-A", rpc_path="/mcp/admin/rpc"))

    async def _jwt():
        c._jwt = "JWT.X.Y"
        return "JWT.X.Y"
    c._ensure_jwt = _jwt
    return c


def test_a_call_keeps_its_login_and_its_execs_phases_in_the_record_it_was_given(monkeypatch):
    c = _client(monkeypatch, lambda container, argv, timeout: _answer({"ok": True}),
                phases={"create_ms": 30, "start_ms": 70, "inspect_ms": 10, "tries": 1})
    ct = H.CallTimes()
    out = asyncio.run(c.call("adminRequest", {"method": "GET", "endpoint": "/x"}, times=ct))
    assert out == {"ok": True}, "the call's result is what it always was"
    assert ct.tool == "theprotocol_adminRequest" and ct.execs == 1
    assert (ct.create_ms, ct.start_ms, ct.inspect_ms, ct.tries) == (30, 70, 10, 1)
    assert ct.slow is None and ct.failed is False, "a fast call is never probed"


def test_a_slow_call_is_probed_once_and_its_verdict_names_the_planted_hop(monkeypatch):
    calls = []

    def exec_fn(container, argv, timeout):
        calls.append(argv)
        if argv[:2] == ["sh", "-c"] and "tools/list" in argv[2]:                          # the probe script
            return 0, "process 200 0.009\nroute 401 0.031\ndatabase 200 4.800\nthrottle 429 0.006\nmcp 200 0.040\n"
        if argv == ["true"]:
            return 0, ""
        return _answer({"ok": True})
    monkeypatch.setattr(R, "SLOW_CALL_SEC", 0.0)                                           # any call counts as slow in this test
    c = _client(monkeypatch, exec_fn, phases={"create_ms": 30, "start_ms": 70, "inspect_ms": 10, "tries": 1})
    ct = H.CallTimes(probe_throttle=True)
    out = asyncio.run(c.call("adminRequest", {"method": "GET", "endpoint": "/x"}, times=ct))
    assert out == {"ok": True}, "probing a slow call never changes its result"
    assert ct.slow and "database read 4.8 s afterwards" in ct.slow["verdict"]
    assert ct.slow["probes"]["database"] == 4800 and ct.slow["probes"]["throttle"] == 6
    assert sum(1 for a in calls if a[:2] == ["sh", "-c"] and "tools/list" in a[2]) == 1, "the probe script ran once"


def test_a_slow_call_that_fails_still_raises_what_it_raised_and_is_probed(monkeypatch):
    def exec_fn(container, argv, timeout):
        if argv[:2] == ["sh", "-c"] and "tools/list" in argv[2]:
            return 0, "process 200 0.009\nroute 401 0.031\ndatabase 200 0.037\nmcp 200 0.040\n"
        if argv == ["true"]:
            return 0, ""
        return 1, "exec exception: ReadTimeout"                                           # the call's exec failed
    monkeypatch.setattr(R, "SLOW_CALL_SEC", 0.0)
    c = _client(monkeypatch, exec_fn, phases={"create_ms": 21000, "start_ms": 20, "inspect_ms": 9000, "tries": 2})
    ct = H.CallTimes()
    with pytest.raises(R.MCPError):
        asyncio.run(c.call("adminRequest", {"method": "GET", "endpoint": "/x"}, times=ct))
    assert ct.failed is True and ct.slow
    assert "docker daemon: exec create 21.0 s and inspect 9.0 s" in ct.slow["verdict"]


def test_a_failure_in_the_probes_never_changes_the_calls_outcome(monkeypatch):
    def exec_fn(container, argv, timeout):
        if argv == ["true"] or "tools/list" in str(argv):
            raise RuntimeError("the daemon is gone")
        return _answer({"ok": True})
    monkeypatch.setattr(R, "SLOW_CALL_SEC", 0.0)
    c = _client(monkeypatch, exec_fn)
    out = asyncio.run(c.call("adminRequest", {"method": "GET", "endpoint": "/x"}))
    assert out == {"ok": True}


@pytest.fixture(autouse=True)
def _leave_a_current_event_loop():
    yield
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())
