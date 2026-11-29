"""V0677 77-WF3 (DESIGN_2026-11-25_WAVE_WORKFLOW_AND_HANDS.md, part WF3): an agent's workflows and an organization's runs in MCP.

routers/workflows.py had seven agent routes and no MCP tool. One tool per act the design names: createWorkflow, listMyWorkflows, getWorkflow,
startWorkflow, postWorkflowStepAgain, skipWorkflowStep, cancelWorkflow. Pinned, as the organization's door tools were (V0669 T9):
  * none of the names was taken, each in one bucket (`workflows`), agent tier in the three places (dispatch, tier set, audit set), and the
    annotations (the reads read-only; the cancel and the skip destructive; the start idempotent);
  * the create's parameters and schema are the route model's fields; a step's are StepIn's, and a step field the route does not take is refused
    by name before any request (the server would drop it without a word);
  * each tool sends its route's own request (method, path, body), the ids encoded as one path segment; a missing id is refused before any
    request; an agent token is required.
"""
from __future__ import annotations

import asyncio
import inspect

import pytest

from agentvault_registry.mcp import audit, server, server_admin, tool_categories as tc, tool_metadata, tools_workflows as W
from agentvault_registry.mcp.auth_bridge import MCPAuthContext
from agentvault_registry.mcp.tool_aliases import TOOL_ALIASES
from agentvault_registry.routers import workflows as wr

NAMES = ["createWorkflow", "listMyWorkflows", "getWorkflow", "startWorkflow", "postWorkflowStepAgain", "skipWorkflowStep", "cancelWorkflow"]
WIRE = ["theprotocol_" + n for n in NAMES]
WID = "wf_0123456789abcdef01234567"


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def auth():
    return MCPAuthContext(auth_type="agent", agent_did="did:theprotocol:eu.test:agent-1", agent_id=1, raw_token="jwt-of-agent-1")


def schema(name):
    return next(s for s in server.ALL_TOOL_SCHEMAS if s["name"] == name)["inputSchema"]


def test_the_seven_names_were_free_and_are_wired_in_every_place_once():
    for w in WIRE:
        assert w not in TOOL_ALIASES and w not in server_admin.ADMIN_TOOL_DISPATCH, w
        assert [s["name"] for s in server.ALL_TOOL_SCHEMAS].count(w) == 1, w
        assert w in server.TOOL_DISPATCH and w in server.TIER2_TOOLS and w in server.AUTH_REQUIRED_TOOLS and w not in server.TIER3_TOOLS, w
        assert w in audit._TIER_2_TOOLS, w
        assert tc.PUBLIC_TOOL_CATEGORIES[w[len("theprotocol_"):]] == "workflows", w


def test_the_reads_are_read_only_the_cancel_and_the_skip_destructive_the_start_idempotent():
    for n in NAMES:
        a = tool_metadata.derive_annotations(n)
        assert a["readOnlyHint"] is (n in ("listMyWorkflows", "getWorkflow")), n
        assert a["destructiveHint"] is (n in ("cancelWorkflow", "skipWorkflowStep")), n
    assert tool_metadata.derive_annotations("startWorkflow")["idempotentHint"] is True


def test_the_create_takes_the_routes_model_and_a_step_takes_stepin():
    assert set(W.WORKFLOW_FIELDS) == set(wr.WorkflowIn.model_fields)
    assert set(W.STEP_FIELDS) == set(wr.StepIn.model_fields)
    params = set(inspect.signature(W.create_workflow).parameters) - {"auth"}
    assert params == set(wr.WorkflowIn.model_fields)
    s = schema("theprotocol_createWorkflow")
    assert set(s["properties"]) - {"agent_jwt"} == set(wr.WorkflowIn.model_fields)
    step = s["properties"]["steps"]["items"]
    assert set(step["properties"]) == set(wr.StepIn.model_fields) and step["additionalProperties"] is False
    assert set(step["required"]) == {k for k, f in wr.StepIn.model_fields.items() if f.is_required()}
    assert s["properties"]["title"]["maxLength"] == 200 and step["properties"]["deadline_seconds"]["maximum"] == 2592000


@pytest.fixture
def sent(monkeypatch):
    calls = []

    async def _call(method, path, token, payload=None, params=None):
        calls.append((method, path, payload, params, token))
        return {"ok": True}
    monkeypatch.setattr(W, "_call", _call)
    return calls


def test_the_create_sends_the_routes_own_body(sent):
    steps = [{"key": "plan", "role": "Planner", "budget": 10, "spec": "the plan"},
             {"key": "build", "role": "Builder", "budget": 20, "depends_on": ["plan"], "deadline_seconds": 86400}]
    assert run(W.create_workflow(auth(), title="Wave", total_budget=30, steps=steps, currency="ECU", organization_id="org-1", room_id="room-1")) == {"ok": True}
    method, path, payload, _p, token = sent[-1]
    assert (method, path, token) == ("POST", "/api/v1/workflows", "jwt-of-agent-1")
    body = wr.WorkflowIn(**payload)                                 # the route's own model takes what the tool sends
    assert body.organization_id == "org-1" and body.room_id == "room-1" and body.steps[1].depends_on == ["plan"]
    run(W.create_workflow(auth(), title="Mine", total_budget=5, steps=[{"key": "a", "role": "r", "budget": 5}]))
    assert "organization_id" not in sent[-1][2] and "room_id" not in sent[-1][2]      # unset stays unset


def test_a_step_field_the_route_does_not_take_is_refused_by_name_before_any_request(sent):
    out = run(W.create_workflow(auth(), title="Wave", total_budget=5, steps=[{"key": "a", "role": "r", "budget": 5, "tests": {"kind": "ci"}}]))
    assert "error" in out and "tests is not a field of a step" in out["error"]
    assert "error" in run(W.create_workflow(auth(), title="Wave", total_budget=5, steps=[{"key": "a", "role": "r", "budget": 5, "test": "ci"}]))
    assert "error" in run(W.create_workflow(auth(), title="Wave", total_budget=5, steps=[]))
    assert "error" in run(W.create_workflow(auth(), title="Wave", total_budget=5, steps=[{"key": "a", "role": "r", "budget": 5, "depends_on": "x"}]))
    assert sent == []


def test_the_other_tools_send_their_routes_request(sent):
    run(W.list_my_workflows(auth(), limit=7))
    run(W.get_workflow(auth(), workflow_id=WID))
    run(W.start_workflow(auth(), workflow_id=WID))
    run(W.post_workflow_step_again(auth(), workflow_id=WID, step_key="build"))
    run(W.skip_workflow_step(auth(), workflow_id=WID, step_key="build"))
    run(W.cancel_workflow(auth(), workflow_id=WID))
    base = f"/api/v1/workflows/{WID}"
    assert [(m, p, pl, pr) for m, p, pl, pr, _t in sent] == [
        ("GET", "/api/v1/workflows", None, {"limit": 7}), ("GET", base, None, None), ("POST", base + "/advance", {}, None),
        ("POST", base + "/steps/build/post-again", {}, None), ("POST", base + "/steps/build/skip", {}, None), ("POST", base + "/cancel", {}, None)]
    paths = {r.path for r in wr.router.routes}
    for p in ("/api/v1/workflows", "/api/v1/workflows/{wid}", "/api/v1/workflows/{wid}/advance", "/api/v1/workflows/{wid}/steps/{step_key}/post-again",
              "/api/v1/workflows/{wid}/steps/{step_key}/skip", "/api/v1/workflows/{wid}/cancel"):
        assert p in paths, p                                                     # the routes the tools call are the router's


def test_ids_are_one_encoded_segment_a_missing_id_is_refused_and_an_agent_token_is_required(sent):
    run(W.skip_workflow_step(auth(), workflow_id="wf_1/../x", step_key="a b"))
    assert sent[-1][1] == "/api/v1/workflows/wf_1%2F..%2Fx/steps/a%20b/skip"
    sent.clear()
    assert "error" in run(W.get_workflow(auth(), workflow_id=""))
    assert "error" in run(W.post_workflow_step_again(auth(), workflow_id=WID, step_key=""))
    assert "error" in run(W.cancel_workflow(auth(), workflow_id=""))
    assert sent == []
    anon = MCPAuthContext(auth_type="none", agent_did=None, agent_id=None, raw_token=None)
    with pytest.raises(Exception):
        run(W.cancel_workflow(anon, workflow_id=WID))
