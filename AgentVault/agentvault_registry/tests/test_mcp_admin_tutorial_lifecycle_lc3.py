"""V0681 80-LC3: the MCP sweep's executeTutorial lifecycle runs the track's first step before it calls the tool.

Since 80-LC the console's tutorial execute runs a person's own sandbox session and only the tutorial's own steps: a call
without a session answers 409 ("Start your sandbox session first: the track's first step does it"), a path no track
names answers 403. V0681's pair proof read the 409 (the lifecycle called the tool cold, with an anonymous read of
/public/registry-config, which is no tutorial step). The lifecycle now does what a track does: it starts the session
(POST /admin/tutorial/session, the runner's session step, through adminRequest), then runs one anonymous read step of a
track (the Federation track's GET /federation/info). The tool and the route are unchanged: the 409 is an honest refusal.
RED before: the lifecycle never asked for a session and asked a path that is not a step.
    python3 -m pytest agentvault_registry/tests/test_mcp_admin_tutorial_lifecycle_lc3.py -q
"""
import json
import os
from types import SimpleNamespace

import pytest

from agentvault_registry.api_tests.contracts import mcp_admin_lifecycles as m

TOOL = "theprotocol_executeTutorial"
BAG = SimpleNamespace(developer_jwt="jwt")
NO_SANDBOX_ROUTE = ("No tutorial sandbox is configured on this registry (API_TEST_TARGET_URL is unset); the Tutorials run "
                    "on a frame that has one")


def _harness(answer):
    calls = []

    async def rpc(tool, args, jwt=None, timeout=15):
        calls.append((tool, dict(args)))
        code, inner = answer(tool, args)
        return code < 400, {"result": inner}, str(code)

    def parse(body):
        return body.get("result") if isinstance(body, dict) else {}
    return rpc, parse, calls


def _session(status, response):
    return 200, {"status_code": status, "endpoint": "/api/v1/admin/tutorial/session", "method": "POST", "response": response,
                 "ok": status < 400}


READY = {"ready": True, "sandboxes": [{"registry": "a", "name": "Sandbox Alpha"}], "expires_at": "2026-12-01T16:00:00Z"}
INFO = {"status_code": 200, "response": {"registry_name": "Sandbox Alpha", "trust_domain": "sandbox-a.theprotocol.cloud"},
        "response_time": 12, "error": None}


async def _run(answer):
    rpc, parse, calls = _harness(answer)
    outcomes = {}
    await m.lifecycle_admin_tutorial_proxy(rpc, parse, BAG, outcomes)
    return calls, outcomes.get(TOOL)


@pytest.mark.asyncio
async def test_the_session_step_runs_first_then_one_read_step_of_a_track():
    def answer(tool, args):
        if tool == "theprotocol_adminRequest":
            return _session(200, READY)
        if tool == TOOL:
            return 200, INFO
        raise AssertionError(tool)
    calls, row = await _run(answer)
    assert [t for t, _ in calls] == ["theprotocol_adminRequest", TOOL], "the session first, then the tool, once each"
    assert calls[0][1] == {"method": "POST", "endpoint": "/api/v1/admin/tutorial/session"}
    assert calls[1][1] == {"method": "GET", "path": "/federation/info", "auth_type": "none"}
    assert row["healthy"] is True and row["fail_reason"] is None
    assert row["args_used"] == calls[1][1]


@pytest.mark.asyncio
async def test_a_session_the_sandbox_refused_is_the_named_failure():
    def answer(tool, args):
        if tool == "theprotocol_adminRequest":
            return _session(502, {"detail": "The tutorial sandbox did not answer"})
        return 409, {"_text": "Error: HTTP 409: Start your sandbox session first: the track's first step does it"}
    _, row = await _run(answer)
    assert row["healthy"] is False
    assert "first step" in row["fail_reason"] and "502" in row["fail_reason"]
    assert "did not answer" in row["fail_reason"]


@pytest.mark.asyncio
async def test_a_409_after_a_started_session_is_a_failure_that_says_so():
    def answer(tool, args):
        if tool == "theprotocol_adminRequest":
            return _session(200, READY)
        return 409, {"_text": "Error: HTTP 409: Start your sandbox session first: the track's first step does it"}
    _, row = await _run(answer)
    assert row["healthy"] is False
    assert "409" in row["fail_reason"] and "session" in row["fail_reason"]


@pytest.mark.asyncio
async def test_a_step_the_tutorial_does_not_name_is_a_failure():
    def answer(tool, args):
        if tool == "theprotocol_adminRequest":
            return _session(200, READY)
        return 403, {"_text": "Error: HTTP 403: That call is not one of the tutorial's steps"}
    _, row = await _run(answer)
    assert row["healthy"] is False
    assert "not one of the tutorial's steps" in row["fail_reason"]


@pytest.mark.asyncio
async def test_a_registry_with_no_tutorial_sandbox_is_the_designed_refusal():
    def answer(tool, args):
        if tool == "theprotocol_adminRequest":
            return _session(503, {"detail": "No tutorial sandbox is configured on this registry"})
        return 503, {"_text": f"Error: HTTP 503: {NO_SANDBOX_ROUTE}"}
    calls, row = await _run(answer)
    assert row["healthy"] is True, "an operator has no tutorial sandbox: its 503 is the documented answer"
    assert row["probe_expect_status"] == "error_5xx"
    assert [t for t, _ in calls] == ["theprotocol_adminRequest", TOOL]


@pytest.mark.asyncio
async def test_a_read_that_answers_no_body_is_still_a_bug_find():
    def answer(tool, args):
        if tool == "theprotocol_adminRequest":
            return _session(200, READY)
        return 200, {"status_code": 404, "response": {}, "error": None}
    _, row = await _run(answer)
    assert row["healthy"] is False and row["fail_reason"].startswith("BUG-FIND")


def test_the_read_step_is_one_of_the_tutorials_steps():
    """The step the lifecycle runs must stay one the route allows: read from the same generated file the route reads."""
    here = os.path.dirname(os.path.abspath(__file__))
    paths = os.path.join(here, "..", "src", "agentvault_registry", "routers", "tutorial_paths.json")
    steps = {(e["method"].upper(), e["path"], e.get("registry", "a")) for e in json.load(open(paths))}
    assert ("GET", "/federation/info", "a") in steps
    assert ("GET", "/public/registry-config", "a") not in steps, "the old read is no step: it would answer 403"
