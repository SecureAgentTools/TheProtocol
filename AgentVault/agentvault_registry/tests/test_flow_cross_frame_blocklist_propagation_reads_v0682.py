"""V0682 82-SM: the API tester's cross-frame blocklist flow reads a peer only through what it can reach from inside its
registry.

The flow used to read its peers through a Docker socket no registry holds (docker exec, container logs), read
Sandbox-B's blocklist with the TEG admin key on a host name that no longer resolves, and counted an operator's 404 as
proof of delivery; its last step answered healthy when the reading itself had failed. No route on a peer's registry
reads that peer's TEG blocklist (the peer's federation blocklist route takes block and unblock only), and the fan-out's
per-peer result is written only to this registry's log: those rows now say NOT MEASURED with the reason, never healthy.
The suspend and the reinstate still run on the flow's own registry.

The fakes answer as a frame with no Docker socket does: a curl to the registry the flow runs in goes through, anything
else is refused, and a Docker client fails the test.
"""
from __future__ import annotations

import asyncio
import json
import sys
import types

import pytest

from agentvault_registry.api_tests import http_road
from agentvault_registry.api_tests import multiframe_helpers as mh
from agentvault_registry.api_tests.categories.flow_cross_frame_blocklist_propagation import (
    test_flow_cross_frame_blocklist_propagation as flow,
)

AGENT = "did:theprotocol:crossframe-agent-1"
SUSPEND = "http://localhost:8000/api/v1/admin/agents/bulk/suspend"
REINSTATE = "http://localhost:8000/api/v1/admin/agents/bulk/reinstate"
UNREAD_ROWS = (3, 4, 5, 6, 9)


@pytest.fixture
def world(monkeypatch):
    state = {"execs": [], "docker": [], "logins": 0,
             "suspend": {"succeeded": 1, "failed": 0}, "reinstate": {"succeeded": 1}}

    def _exec(name, args, timeout=30):
        script = args[2] if isinstance(args, list) and len(args) == 3 else str(args)
        state["execs"].append((name, script))
        if SUSPEND in script:
            return 0, json.dumps(state["suspend"]) + "\n200"
        if REINSTATE in script:
            return 0, json.dumps(state["reinstate"]) + "\n200"
        return http_road.NOT_RUN_RC, "this registry holds no Docker socket"

    class _NoDocker:
        def __init__(self, *a, **k):
            state["docker"].append(k)
            raise AssertionError("the flow reached for a container log")

    fake_docker = types.ModuleType("docker")
    fake_docker.DockerClient = _NoDocker
    monkeypatch.setitem(sys.modules, "docker", fake_docker)

    async def _login(target, side):
        state["logins"] += 1
        return True, "developer-jwt", "ok"

    async def _onboard(target, side, jwt, name):
        return True, {"did": AGENT, "client_id": "cid", "client_secret": "csecret"}, "ok"

    async def _no_wait(seconds):
        return None

    monkeypatch.setattr(flow, "exec_in_container", _exec)
    monkeypatch.setattr(flow, "login_admin", _login)
    monkeypatch.setattr(flow, "onboard_agent", _onboard)
    monkeypatch.setattr(flow, "asyncio", types.SimpleNamespace(sleep=_no_wait, to_thread=asyncio.to_thread))
    monkeypatch.setattr(http_road, "registry_base", lambda container: (http_road.LOCAL, "this registry itself"))
    return state


def _run():
    cls = flow.TestFlowCrossFrameBlocklistPropagation
    obj = cls.__new__(cls)
    obj.flow_values = {}
    return asyncio.run(obj.test_cross_frame_blocklist_propagation_flow("developer-jwt"))


def _step(out, n):
    return next(r for r in out["results"] if r["step"] == n)


def test_the_flow_suspends_and_reinstates_and_says_what_it_cannot_read(world):
    out = _run()
    assert [r["step"] for r in out["results"]] == [1, 2, 3, 4, 5, 6, 8, 9]
    for n in (1, 2, 8):
        assert _step(out, n)["healthy"] is True, _step(out, n)
    for n in UNREAD_ROWS:
        row = _step(out, n)
        assert row["not_measured"] is True and row["unmeasured"] is True, row
        assert row["healthy"] is False and row["statusCode"] is None and row["error"] is None, row
        assert row["not_measured_reason"] and row["responseData"]["reason"] == row["not_measured_reason"], row
    assert out["success"] is False
    assert out["successful_steps"] == 3 and out["not_measured_steps"] == 5


def test_the_reasons_say_why_each_reading_cannot_be_made(world):
    out = _run()
    assert "written only to this registry's log" in _step(out, 3)["not_measured_reason"]
    for n in (4, 5, 6):
        reason = _step(out, n)["not_measured_reason"]
        assert "takes block and unblock only" in reason and "whether the block arrived" in reason, reason
    assert "whether the unblock arrived" in _step(out, 9)["not_measured_reason"]


def test_no_peer_is_read_by_exec_by_log_or_with_the_admin_key(world):
    _run()
    scripts = [script for _, script in world["execs"]]
    assert len(scripts) == 2 and SUSPEND in scripts[0] and REINSTATE in scripts[1], scripts
    assert not any("TEG_ADMIN_API_KEY" in s or "teg-layer" in s for s in scripts)
    assert world["docker"] == []


def test_peers_are_named_by_their_labels_never_by_a_container(world):
    out = _run()
    text = json.dumps(out["results"])
    target = mh.get_target("sandbox")
    containers = [target.a_registry_container, target.b_registry_container]
    containers += [op.registry_container for op in mh.SANDBOX_OPERATOR_TARGETS.values()]
    assert not [c for c in containers if c and c in text]
    assert "Sandbox-B" in _step(out, 4)["name"] and "Sandbox-B" in _step(out, 9)["name"]
    labels = list(mh.SANDBOX_OPERATOR_TARGETS)
    assert [label in _step(out, 5 + i)["name"] for i, label in enumerate(labels)] == [True] * len(labels)


def test_a_failed_suspend_stops_the_flow_before_any_peer_row(world):
    world["suspend"] = {"succeeded": 0, "failed": 1}
    out = _run()
    assert [r["step"] for r in out["results"]] == [1, 2]
    assert _step(out, 2)["healthy"] is False and out["success"] is False
    assert not any(REINSTATE in script for _, script in world["execs"])


def test_a_failed_reinstate_is_reported(world):
    world["reinstate"] = {"succeeded": 0}
    out = _run()
    assert _step(out, 8)["healthy"] is False and out["success"] is False


def test_outside_its_target_registry_the_flow_calls_nothing_and_says_why(world, monkeypatch):
    monkeypatch.setattr(http_road, "registry_base",
                        lambda container: ("http://another-registry:8000", "its name, on a network this registry shares"))
    out = _run()
    [row] = out["results"]
    assert row["not_measured"] is True and row["healthy"] is False and row["statusCode"] is None
    assert "is not this one" in row["not_measured_reason"]
    assert world["execs"] == [] and world["logins"] == 0
    assert out["success"] is False
