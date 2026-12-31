"""91-CA: the MCP tools' `act_facts`: the ask, a plan's steps, the use and a change of a step carry them to the routes as they are; a call
without them sends what it sent before. What the registry accepts is its own rule (tests/test_act_facts_91ca*.py)."""
from __future__ import annotations

import asyncio

import pytest

from agentvault_registry.mcp import tools_chat_approvals as t
from agentvault_registry.services.chat_approvals import UNSEEN

CONV = "conv-1"
SHA = ["%064x" % (i + 1) for i in range(3)]
FACTS = {"does": ["Rolls V0691 to EU"], "where": ["EU"], "way_back": "Yes: the old image stays"}


class _Resp:
    status_code = 200

    def json(self):
        return {}


def _wire(monkeypatch):
    calls = []

    async def _call(method, path, *, token, params=None, body=None, timeout=15.0):
        calls.append((method, path, body))
        return _Resp(), None
    monkeypatch.setattr(t, "_call", _call)
    monkeypatch.setattr(t, "require_agent_auth", lambda auth: None)
    return calls, type("A", (), {"auth_type": "agent", "raw_token": "tok"})()


def _four(auth, **more):
    """Each of the four ways a fact reaches a route, with the arguments it needs."""
    return [
        t.request_chat_approval(auth, CONV, "one act", "ref-one-0001", artifact_sha256=SHA[0], **more),
        t.consume_chat_approval(auth, "apr_1", "one act", SHA[0], **more),
        t.consume_chat_approval(auth, "apr_1", "step two", SHA[1], step=2, **more),
        t.change_chat_approval(auth, "apr_1", "change_step", step=2, client_ref="ref-change-01", artifact_sha256=SHA[2], **more),
    ]


def test_each_way_carries_the_facts_as_they_are(monkeypatch):
    calls, auth = _wire(monkeypatch)
    for call in _four(auth, act_facts=FACTS):
        asyncio.run(call)
    assert len(calls) == 4 and all(body["act_facts"] == FACTS for _m, _p, body in calls), calls


def test_a_call_without_facts_sends_no_such_key(monkeypatch):
    calls, auth = _wire(monkeypatch)
    for call in _four(auth):
        asyncio.run(call)
    assert len(calls) == 4 and not any("act_facts" in body for _m, _p, body in calls), calls


def test_a_plans_steps_carry_their_own(monkeypatch):
    calls, auth = _wire(monkeypatch)
    steps = [{"label": "switch", "artifact_sha256": SHA[0], "act_facts": FACTS}, {"label": "act", "artifact_sha256": SHA[1]}]
    asyncio.run(t.request_chat_approval(auth, CONV, "the bracket", "ref-plan-0001", steps=steps))
    sent = calls[-1][2]["steps"]
    assert sent[0]["act_facts"] == FACTS and "act_facts" not in sent[1] and "act_facts" not in calls[-1][2]


def _schema(name):
    return next(s for s in t.CHAT_APPROVAL_AGENT_TOOL_SCHEMAS if s["name"] == name)["inputSchema"]["properties"]


@pytest.mark.parametrize("tool", ["theprotocol_requestChatApproval", "theprotocol_consumeChatApproval", "theprotocol_changeChatApproval"])
def test_the_tools_say_they_take_them(tool):
    prop = _schema(tool)["act_facts"]
    assert prop["type"] == "object" and "way_back" in prop["description"]


def test_a_plans_step_says_it_too():
    assert _schema("theprotocol_requestChatApproval")["steps"]["items"]["properties"]["act_facts"]["type"] == "object"


# the decide tools name what was read, and never fill it in by themselves

def test_the_decide_tools_send_what_the_caller_read_and_only_with_a_yes(monkeypatch):
    calls, auth = _wire(monkeypatch)
    monkeypatch.setattr(t, "require_developer_auth", lambda a: None)
    asyncio.run(t.decide_chat_approval(auth, CONV, "approve", approval_ids=["apr_1"], shown=["d1"]))
    asyncio.run(t.decide_chat_approval(auth, CONV, "deny", approval_ids=["apr_1"], shown=["d1"]))
    asyncio.run(t.decide_chat_approval(auth, CONV, "approve", approval_ids=["apr_1"]))
    asyncio.run(t.decide_chat_plan(auth, "apr_1", "accept_change", amendment_id="ama_1", shown=["d2"]))
    asyncio.run(t.decide_chat_plan(auth, "apr_1", "refuse_change", amendment_id="ama_1", shown=["d2"]))
    asyncio.run(t.decide_chat_plan(auth, "apr_1", "go_on", shown=["d2"]))
    assert [body.get("shown") for _m, _p, body in calls] == [["d1"], None, None, ["d2"], None, None]


def test_approve_all_reads_the_list_and_names_nothing_from_it(monkeypatch):
    calls = []

    class _List(_Resp):
        def json(self):
            return {"items": [{"id": "apr_1", "status": "pending", "request_digest": "d1", "act_facts": FACTS}]}

    async def _call(method, path, *, token, params=None, body=None, timeout=15.0):
        calls.append((method, path, body))
        return (_List() if method == "GET" else _Resp()), None
    monkeypatch.setattr(t, "_call", _call)
    monkeypatch.setattr(t, "require_developer_auth", lambda a: None)
    auth = type("A", (), {"auth_type": "developer", "raw_token": "tok"})()
    asyncio.run(t.decide_chat_approval(auth, CONV, "approve"))
    assert calls[-1][0] == "POST" and "shown" not in calls[-1][2]


@pytest.mark.parametrize("tool", ["theprotocol_decideChatApproval", "theprotocol_decideChatPlan"])
def test_the_decide_tools_say_to_read_first(tool):
    schema = next(x for x in t.CHAT_APPROVAL_DEVELOPER_TOOL_SCHEMAS if x["name"] == tool)
    assert schema["inputSchema"]["properties"]["shown"]["type"] == "array" and "first" in schema["description"]


# the phone's confirmation and the page's sentence, as a tool's caller has to read them

class _Answer:
    def __init__(self, status, body):
        self.status_code, self._body, self.text = status, body, str(body)

    def json(self):
        return self._body


def _decide(monkeypatch, answer, call, **more):
    async def _call(method, path, *, token, params=None, body=None, timeout=15.0):
        return answer, None
    monkeypatch.setattr(t, "_call", _call)
    monkeypatch.setattr(t, "require_developer_auth", lambda a: None)
    auth = type("A", (), {"auth_type": "developer", "raw_token": "tok"})()
    if call == "approval":
        return asyncio.run(t.decide_chat_approval(auth, CONV, "approve", approval_ids=["apr_1"], **more))
    return asyncio.run(t.decide_chat_plan(auth, "apr_1", "accept_change", amendment_id="ama_1", **more))


STEP_UP = {"error": "step_up_required", "message": "Confirm on your phone.", "step_up": {"challenge_id": "ch_1"}}


@pytest.mark.parametrize("call", ["approval", "plan"])
def test_the_call_to_repeat_after_the_phone_names_shown_when_it_was_given(monkeypatch, call):
    with_it = _decide(monkeypatch, _Answer(428, STEP_UP), call, shown=["d1"])
    assert with_it["status"] == "step_up_required" and with_it["next"].endswith("challenge_id and the same shown.")
    assert _decide(monkeypatch, _Answer(428, STEP_UP), call)["next"].endswith("plus challenge_id.")


@pytest.mark.parametrize("call,digest", [("approval", "request_digest"), ("plan", "facts_digest")])
def test_a_tool_says_what_its_caller_does_where_the_route_speaks_to_a_page(monkeypatch, call, digest):
    said = _decide(monkeypatch, _Answer(409, {"detail": UNSEEN}), call)["error"]
    assert "getChatApprovalStatus" in said and f"its {digest} in shown" in said and "Nothing was decided." in said
    assert "Reload" not in said and "page" not in said
    other = _decide(monkeypatch, _Answer(409, {"detail": "it was already decided"}), call)["error"]
    assert other.endswith("HTTP 409: it was already decided")          # every other refusal stays the registry's words

