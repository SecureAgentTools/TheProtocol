"""77-P3 (DESIGN_2026-11-25_APPROVAL_PLANS.md, part P3): the MCP tools' plan arguments.

requestChatApproval carries `steps` and `ordered` (a plan), consumeChatApproval carries `step` (one step's act), and the developer's
decide tool's "approve all" leaves plans alone as it leaves choices: a plan is approved by itself, after its steps are read (the
registry refuses one in a batch: tests/test_chat_approval_plans_v0678_db.py). Cases marked BASE fail on 77-P2's tip (37af43a8a);
test_control_* pass on both.
"""
from __future__ import annotations

import asyncio

from agentvault_registry.mcp import tools_chat_approvals as t

CONV = "conv-1"
SHA = ["%064x" % (i + 1) for i in range(4)]
STEPS = [{"label": "switch", "artifact_sha256": SHA[0]}, {"label": "act", "artifact_sha256": SHA[1], "production": False},
         {"label": "put it back", "artifact_sha256": SHA[2], "kind": "restore"}]


class _Resp:
    status_code = 200
    items = []

    def json(self):
        return {"items": self.items}


def _wire(monkeypatch, items=()):
    calls = []

    async def _call(method, path, *, token, params=None, body=None, timeout=15.0):
        calls.append((method, path, body))
        r = _Resp()
        r.items = list(items)
        return r, None
    monkeypatch.setattr(t, "_call", _call)
    monkeypatch.setattr(t, "require_agent_auth", lambda auth: None)
    monkeypatch.setattr(t, "require_developer_auth", lambda auth: None)
    return calls, type("A", (), {"auth_type": "agent", "raw_token": "tok"})()


def test_request_carries_a_plans_steps_and_order(monkeypatch):
    # BASE: the tool takes no steps
    calls, auth = _wire(monkeypatch)
    asyncio.run(t.request_chat_approval(auth, CONV, "the bracket", "ref-plan-0001", steps=STEPS, ordered=False))
    body = calls[-1][2]
    assert body["ordered"] is False and [x["kind"] for x in body["steps"]] == ["step", "step", "restore"]
    assert body["steps"][0] == {"label": "switch", "artifact_sha256": SHA[0], "production": False, "kind": "step"}
    bad = asyncio.run(t.request_chat_approval(auth, CONV, "x", "ref-plan-0002", steps="not a list"))
    assert "steps must be a list" in bad["error"]
    asyncio.run(t.request_chat_approval(auth, CONV, "x", "ref-plan-0003", steps=["not a step", "nor this"]))
    assert calls[-1][2]["steps"] == ["not a step", "nor this"]          # forwarded: the registry refuses them by name (422)


def test_control_a_single_act_request_carries_no_steps(monkeypatch):
    calls, auth = _wire(monkeypatch)
    asyncio.run(t.request_chat_approval(auth, CONV, "one act", "ref-one-0001", artifact_sha256=SHA[3]))
    assert "steps" not in calls[-1][2] and "ordered" not in calls[-1][2]


def test_consume_carries_the_step(monkeypatch):
    # BASE: the tool takes no step
    calls, auth = _wire(monkeypatch)
    asyncio.run(t.consume_chat_approval(auth, "apr_1", "switch", SHA[0], production=False, step=1))
    assert calls[-1][2] == {"act_label": "switch", "act_sha256": SHA[0], "production": False, "step": 1}
    for bad in (0, 13, "two"):
        assert "step must be a whole number" in asyncio.run(t.consume_chat_approval(auth, "apr_1", "x", SHA[0], step=bad))["error"]


def test_control_a_single_use_carries_no_step(monkeypatch):
    calls, auth = _wire(monkeypatch)
    asyncio.run(t.consume_chat_approval(auth, "apr_1", "one act", SHA[3]))
    assert "step" not in calls[-1][2]


def test_approve_all_leaves_plans_alone_as_it_leaves_choices(monkeypatch):
    # BASE: approve all sweeps a pending plan in with the rest
    items = [{"id": "apr_a", "status": "pending"}, {"id": "apr_c", "status": "pending", "options": ["x", "y"]},
             {"id": "apr_p", "status": "pending", "plan": {"steps": []}}]
    calls, auth = _wire(monkeypatch, items)
    asyncio.run(t.decide_chat_approval(auth, CONV, "approve"))
    assert calls[-1][2]["approval_ids"] == ["apr_a"]
    asyncio.run(t.decide_chat_approval(auth, CONV, "deny"))                   # denying everything shown is fine
    assert calls[-1][2]["approval_ids"] == ["apr_a", "apr_c", "apr_p"]


def test_the_schemas_name_the_new_arguments():
    # BASE: no plan arguments
    schema = {s["name"]: s["inputSchema"]["properties"] for s in t.CHAT_APPROVAL_AGENT_TOOL_SCHEMAS}
    req, use = schema["theprotocol_requestChatApproval"], schema["theprotocol_consumeChatApproval"]
    assert req["steps"]["maxItems"] == 12 and req["steps"]["items"]["properties"]["kind"]["enum"] == ["step", "restore"]
    assert req["ordered"]["default"] is True and (use["step"]["minimum"], use["step"]["maximum"]) == (1, 12)


# ── 91-IN: the asker's own changes, and what is decided about a plan after its first decision ──────────────────────────────────────

def test_each_change_takes_its_own_route_and_body(monkeypatch):
    calls, auth = _wire(monkeypatch)

    def go(*a, **k):
        assert "error" not in asyncio.run(t.change_chat_approval(auth, *a, **k))
        return calls[-1]
    assert go("apr_1", "take_back") == ("POST", "/api/v1/chat/approvals/apr_1/withdraw", None)
    assert go("apr_1", "step_failed", step=2, note="it broke") == (
        "POST", "/api/v1/chat/approvals/apr_1/steps/2/fail", {"note": "it broke"})
    assert go("apr_1", "step_failed", step=2) == ("POST", "/api/v1/chat/approvals/apr_1/steps/2/fail", {})
    assert go("apr_1", "change_step", step=3, client_ref="ref-change-01", artifact_sha256=SHA[0], label="act, fixed", reason="typo") == (
        "POST", "/api/v1/chat/approvals/apr_1/steps/3/amend",
        {"client_ref": "ref-change-01", "artifact_sha256": SHA[0], "expires_in_seconds": 3600, "label": "act, fixed", "reason": "typo"})
    assert go("apr_1", "take_back_change", amendment_id="ama_1") == (
        "POST", "/api/v1/chat/approvals/apr_1/amendments/ama_1/withdraw", None)


def test_a_change_that_lacks_something_is_refused_here(monkeypatch):
    calls, auth = _wire(monkeypatch)
    for args, kw, word in ((("apr_1", "delete"), {}, "action must be"), (("", "take_back"), {}, "approval_id is required"),
                           (("apr_1", "step_failed"), {}, "needs step"), (("apr_1", "step_failed"), {"step": 13}, "needs step"),
                           (("apr_1", "change_step"), {"step": 1, "client_ref": "ref-change-01"}, "needs client_ref and artifact_sha256"),
                           (("apr_1", "take_back_change"), {}, "needs amendment_id")):
        assert word in asyncio.run(t.change_chat_approval(auth, *args, **kw))["error"], (args, kw)
    assert calls == []


def test_each_plan_decision_takes_its_own_route(monkeypatch):
    calls, auth = _wire(monkeypatch)
    asyncio.run(t.decide_chat_plan(auth, "apr_1", "go_on", note="once more", challenge_id="pch_1"))
    assert calls[-1] == ("POST", "/api/v1/chat/approvals/apr_1/resume",
                         {"surface": "mcp", "note": "once more", "challenge_id": "pch_1"})
    for act, word in (("accept_change", "approve"), ("refuse_change", "deny")):
        asyncio.run(t.decide_chat_plan(auth, "apr_1", act, amendment_id="ama_1"))
        assert calls[-1] == ("POST", "/api/v1/chat/approvals/apr_1/amendments/ama_1/decide", {"surface": "mcp", "decision": word})
    n = len(calls)
    for args, kw, word in ((("apr_1", "approve"), {}, "act must be"), (("", "go_on"), {}, "approval_id is required"),
                           (("apr_1", "accept_change"), {}, "needs amendment_id"), (("apr_1", "refuse_change"), {}, "needs amendment_id")):
        assert word in asyncio.run(t.decide_chat_plan(auth, *args, **kw))["error"], (args, kw)
    assert len(calls) == n


def test_a_plan_decision_that_waits_for_the_phone_is_no_error(monkeypatch):
    calls, auth = _wire(monkeypatch)

    async def _call(method, path, *, token, params=None, body=None, timeout=15.0):
        r = _Resp()
        r.status_code = 428
        r.json = lambda: {"error": "step_up_required", "message": "Confirm it.", "step_up": {"challenge_id": "pch_9"}}
        return r, None
    monkeypatch.setattr(t, "_call", _call)
    got = asyncio.run(t.decide_chat_plan(auth, "apr_1", "go_on"))
    assert "error" not in got and got["status"] == "step_up_required" and got["step_up"] == {"challenge_id": "pch_9"}
    assert "decideChatPlan again" in got["next"]


def test_the_session_preset_holds_no_decision():
    from agentvault_registry.mcp import tool_categories as tc
    session = tc.PUBLIC_OVERLAY_BUCKETS["session"][1]
    assert "changeChatApproval" in session
    assert not session & {"decideChatApproval", "decideChatPlan"}
