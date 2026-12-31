"""91-MT: earn_chat_plans (api_tests/contracts/earned_ad_chat_plans.py), 91-IN's two plan tools and the list of what waits, on a
plan in an organization room of the run's own, against a stand-in that answers as the routes do (routers/chat.py: the plan's
request, its first approval with the digest shown, a step's use, /steps/{n}/fail, /resume; routers/waiting.py).

Each way a door or a read-back could be wrong turns its own row red: a report or a go_on let through for one who may not, refused
with other words, refused but done anyway; a report or a go_on that changes nothing; a list of what waits that misses the plan."""
from __future__ import annotations

import asyncio
import itertools
import json
from typing import Any, Dict, List, Optional, Tuple

import pytest

from agentvault_registry.api_tests.contracts import earned_admin_dev
from agentvault_registry.api_tests.contracts import earned_ad_chat_plans as P
from agentvault_registry.api_tests.contracts.earned_ad_ephemeral import EPHEMERAL_ENV
from agentvault_registry.api_tests.contracts.earned_fixtures import refusal_row
from agentvault_registry.api_tests.contracts.mcp_contracts import MCP_CONTRACTS

DEV, AGENT, DID = "dev-jwt", "agent-jwt", "did:theprotocol:sandbox-a:plans-agent"
OUT_DEV, OUT_AGENT, OUT_DID = "outside-dev-jwt", "outside-agent-jwt", "did:theprotocol:sandbox-a:outside-agent"
SECOND_AGENT, SECOND_DID = "second-agent-jwt", "did:theprotocol:sandbox-a:second-agent"
ROOM = "conv-org-room-plans"
DIGEST = "d" * 64
CHANGE_ROWS = {refusal_row(P.CHANGE, what): what for what in P.CHANGE_WHO}
PLAN_ROW = refusal_row(P.PLAN, P.OTHER_DEV)


def _body(obj: Any) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps(obj)}], "structuredContent": obj}}


def _parse(b: Dict[str, Any]) -> Any:
    try:
        return json.loads(b["result"]["content"][0]["text"])
    except Exception:                                                  # noqa: BLE001
        return {}


def _no(tool: str, code: int, words: str):
    return False, _body({"error": f"{tool.replace('theprotocol_', '')} returned HTTP {code}: {words}"}), str(code)


class _World:
    def __init__(self, *, plans_off: bool = False, step_up: bool = False, **lies: bool):
        self.plans_off, self.step_up, self.lies = plans_off, step_up, lies
        self.plan: Optional[Dict[str, Any]] = None
        self.calls: List[Tuple[str, Dict[str, Any], str]] = []
        self.org_deleted = False
        self.opened: List[str] = []
        self._n = itertools.count(1)

    def _ser(self) -> Dict[str, Any]:
        p = self.plan or {}
        return {"id": p["id"], "status": p["status"], "conversation_id": ROOM, "request_digest": DIGEST,
                "plan": {"ordered": True, "halted": p["halted"], "ended_by_asker_at": None, "resumes": p["resumes"],
                         "steps": [{"step": s["step"], "state": s["state"], "label": s["label"]} for s in p["steps"]]}}

    def _halt(self) -> None:
        self.plan["steps"][0]["state"], self.plan["halted"] = "failed", {"at": "2026-12-28T14:00:00Z", "step": 1}

    def _resume(self) -> None:
        self.plan["steps"][0]["state"], self.plan["halted"] = "waiting", None
        self.plan["resumes"] += 1

    async def public(self, tool: str, args: dict, jwt: str = "", timeout: int = 20):
        self.calls.append((tool, dict(args), jwt))
        if tool == "theprotocol_createOrganization":
            return True, _body({"id": "org-1", "name": args["name"]}), "201"
        if tool == "theprotocol_assignAgentToOrg":
            assert args["org_id"] == "org-1" and args["agent_did"] in (DID, SECOND_DID) and jwt == DEV
            return True, _body({"ok": True}), "200"
        if tool == "theprotocol_deleteOrganization":
            self.org_deleted = True
            return True, _body({"deleted": True}), "200"
        if tool == P.REQUEST:
            assert args["agent_jwt"] == AGENT and args["conversation_id"] == ROOM and args["ordered"] is True
            if self.plans_off:
                return _no(tool, 501, "approval plans are switched off on this registry (CHAT_APPROVAL_PLANS)")
            steps = args["steps"]
            assert len(steps) == 2 and all(s["production"] is False and s["kind"] == "step" and s["act_facts"]["does"]
                                           for s in steps), steps
            self.plan = {"id": f"apr_{next(self._n)}", "status": "pending", "halted": None, "resumes": 0,
                         "steps": [{"step": i, "state": "waiting", "label": s["label"], "sha": s["artifact_sha256"],
                                    "facts": s["act_facts"]} for i, s in enumerate(steps, 1)]}
            return True, _body({"approval": self._ser(), "duplicate": False}), "201"
        if tool == P.STATUS:
            assert args["agent_jwt"] == AGENT and args["approval_id"] == (self.plan or {}).get("id")
            return True, _body(self._ser()), "200"
        if tool == P.DECIDE:
            assert jwt == DEV and args["approval_ids"] == [self.plan["id"]], "a plan is approved alone"
            if args.get("shown") != [DIGEST]:
                return _no(tool, 409, "This page is older than what this card says. Read it first (getChatApprovalStatus)")
            self.plan["status"] = "approved"
            return True, _body({"decision": "approve", "decided": [self.plan["id"]], "skipped": {}}), "200"
        if tool == P.CONSUME:
            s = self.plan["steps"][0]
            assert args["agent_jwt"] == AGENT and args["step"] == 1 and args["production"] is False
            assert args["act_sha256"] == s["sha"] and args["act_facts"] == s["facts"], "the use repeats the step's act and facts"
            s["state"] = "used"
            return True, _body({"approval": self._ser(), "step": 1, "kind": "step"}), "200"
        if tool == P.CHANGE:
            assert args["action"] == "step_failed" and args["step"] == 1 and args["approval_id"] == self.plan["id"]
            if args["agent_jwt"] in (OUT_AGENT, SECOND_AGENT):
                assert jwt == args["agent_jwt"], "another agent asks with its own token"
                who = "outside" if args["agent_jwt"] == OUT_AGENT else "member"
                if self.lies.get(f"change_{who}_lets_through"):
                    self._halt()
                    return True, _body({"approval": self._ser(), "already": False}), "200"
                if self.lies.get(f"change_{who}_refused_but_done"):
                    self._halt()
                if self.lies.get(f"change_{who}_other_words"):
                    return _no(tool, 403, "this registry is busy")
                return _no(tool, 403, f"{P.FAIL_WORDS}")
            assert args["agent_jwt"] == AGENT and jwt == DEV, "the agent that asked reports it"
            if not self.lies.get("fail_changes_nothing"):
                self._halt()
            return True, _body({"approval": self._ser(), "already": False}), "200"
        if tool == P.WAITS:
            assert jwt == DEV and args == {}
            items = ([{"id": f"plan_stopped:{self.plan['id']}", "kind": "plan_stopped", "group": "holds"}]
                     if self.plan and self.plan["halted"] and not self.lies.get("waits_misses_the_plan") else [])
            return True, _body({"items": items, "number": len(items), "groups": {}, "not_read": [], "more": False,
                                "server_time": "2026-12-28T14:00:00Z"}), "200"
        if tool == P.PLAN:
            assert args["act"] == "go_on" and args["approval_id"] == self.plan["id"] and "agent_jwt" not in args
            if jwt == OUT_DEV:
                if self.lies.get("plan_other_lets_through"):
                    self._resume()
                    return True, _body({"approval": self._ser(), "statement": {"signature": "s"}}), "200"
                if self.lies.get("plan_other_refused_but_done"):
                    self._resume()
                if self.lies.get("plan_other_other_words"):
                    return _no(tool, 403, "this registry is busy")
                return _no(tool, 403, P.GO_ON_WORDS)
            assert jwt == DEV
            if self.step_up:
                return True, _body({"status": "step_up_required", "step_up": {"challenge_id": "ch_1"}, "next": "Pocket"}), "200"
            if not self.lies.get("go_on_changes_nothing"):
                self._resume()
            return True, _body({"approval": self._ser(), "statement": {"signature": "s"}}), "200"
        raise AssertionError(tool)

    async def admin(self, tool: str, args: dict, jwt: str = "", timeout: int = 20):
        assert tool == "theprotocol_adminRequest" and args["endpoint"] == "/api/v1/chat/org-rooms/org-1/open"
        self.opened.append(args["developer_jwt"])
        return True, _body({"status_code": 200, "ok": True, "response": {"conversation_id": ROOM}}), "200"


class _Throwaways:
    closed = 0

    def __init__(self, rpc, parse, bag, tag):
        self.agents = 0

    async def developer(self, role: str, verify: bool = True) -> Dict[str, Any]:
        if role == "chat-plans-outside":
            return {"developer_id": 10, "access_token": OUT_DEV}
        return {"developer_id": 9, "access_token": DEV}

    async def agent(self, dev: Dict[str, Any], label: str = "") -> Dict[str, Any]:
        if dev.get("access_token") == OUT_DEV:
            return {"did": OUT_DID, "agent_jwt": OUT_AGENT, "owner_jwt": OUT_DEV}
        self.agents += 1
        if self.agents > 1:
            return {"did": SECOND_DID, "agent_jwt": SECOND_AGENT, "owner_jwt": DEV}
        return {"did": DID, "agent_jwt": AGENT, "owner_jwt": DEV}

    async def close(self) -> None:
        type(self).closed += 1


def _run(w: _World, monkeypatch) -> Dict[str, dict]:
    from agentvault_registry.api_tests.contracts.mcp_contracts import McpFixtureBag
    monkeypatch.setattr(P, "Throwaways", _Throwaways)
    bag = McpFixtureBag(sentinel_did="did:theprotocol:offline-sentinel", sentinel_jwt="sentinel-jwt",
                        developer_jwt="runner-dev-jwt", developer_id="1")
    bag.rpc_admin = w.admin                # type: ignore[attr-defined]
    out: Dict[str, dict] = {}
    asyncio.run(P.lifecycle_earn_chat_plans(w.public, _parse, bag, out))
    return out


def _ok(row: Optional[dict]) -> bool:
    return bool(row) and bool(row.get("healthy")) and not row.get("skip_reason") and not row.get("fail_reason")


@pytest.fixture(autouse=True)
def _leave_a_current_event_loop():
    yield
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())


def test_it_is_registered_and_the_sweep_says_where_each_plan_tool_is_earned():
    assert "earn_chat_plans" in [lc["name"] for lc in earned_admin_dev.LIFECYCLES]
    for tool in (P.CHANGE, P.PLAN):
        c = MCP_CONTRACTS[tool]
        assert c.expect_status == "error_4xx" and "earned_ad_chat_plans" in str(c.success_path_unmeasured), tool


def test_a_standing_frame_asks_nothing_and_says_why(monkeypatch):
    monkeypatch.delenv(EPHEMERAL_ENV, raising=False)
    w = _World()
    out = _run(w, monkeypatch)
    assert w.calls == [] and sorted(out) == sorted(list(P.TIERS) + list(CHANGE_ROWS) + [PLAN_ROW])
    assert all(EPHEMERAL_ENV in str(r.get("skip_reason")) for r in out.values())


def test_a_pair_earns_the_three_tools_and_every_door_holds(monkeypatch):
    monkeypatch.setenv(EPHEMERAL_ENV, "true")
    _Throwaways.closed = 0
    w = _World()
    out = _run(w, monkeypatch)
    for name in [*P.TIERS, *CHANGE_ROWS, PLAN_ROW]:
        assert _ok(out.get(name)), (name, out.get(name))
    assert w.plan["status"] == "approved" and w.plan["halted"] is None and w.plan["resumes"] == 1
    assert [s["state"] for s in w.plan["steps"]] == ["waiting", "waiting"]
    order = [(t, a.get("agent_jwt") or j) for t, a, j in w.calls if t in (P.CHANGE, P.PLAN, P.WAITS)]
    assert order == [(P.CHANGE, OUT_AGENT), (P.CHANGE, SECOND_AGENT), (P.CHANGE, AGENT), (P.WAITS, DEV),
                     (P.PLAN, OUT_DEV), (P.PLAN, DEV)], "the ones who may not ask first, each before the one it is for"
    assert w.opened == [DEV, AGENT, SECOND_AGENT] and w.org_deleted and _Throwaways.closed == 1


def test_plans_switched_off_make_every_row_not_measured_with_the_answer(monkeypatch):
    monkeypatch.setenv(EPHEMERAL_ENV, "true")
    out = _run(_World(plans_off=True), monkeypatch)
    for tool in P.TIERS:
        assert "CHAT_APPROVAL_PLANS" in str(out[tool].get("skip_reason")), out[tool]
    assert all(not _ok(out[n]) and out[n].get("skip_reason") for n in [*CHANGE_ROWS, PLAN_ROW])


@pytest.mark.parametrize("lie, row, said", [
    ("fail_changes_nothing", P.CHANGE, "not stopped at step 1"),
    ("go_on_changes_nothing", P.PLAN, "still reads stopped at step 1"),
    ("waits_misses_the_plan", P.WAITS, "does not name the stopped plan"),
])
def test_an_act_or_a_read_that_does_not_do_what_it_says_turns_its_row_red(lie, row, said, monkeypatch):
    monkeypatch.setenv(EPHEMERAL_ENV, "true")
    out = _run(_World(**{lie: True}), monkeypatch)
    assert not out[row]["healthy"] and said in str(out[row].get("fail_reason")), (lie, out[row])


@pytest.mark.parametrize("who, row", [("outside", refusal_row(P.CHANGE, P.CHANGE_WHO[0])),
                                      ("member", refusal_row(P.CHANGE, P.CHANGE_WHO[1]))])
@pytest.mark.parametrize("lie, said, own_judged", [("lets_through", "expected 4xx, got 200", False),
                                                   ("other_words", "does not say", True),
                                                   ("refused_but_done", "BUG-FIND", False)])
def test_each_wrong_door_at_the_report_turns_its_own_row_red(who, row, lie, said, own_judged, monkeypatch):
    monkeypatch.setenv(EPHEMERAL_ENV, "true")
    out = _run(_World(**{f"change_{who}_{lie}": True}), monkeypatch)
    assert not out[row]["healthy"] and said in str(out[row].get("fail_reason")), (lie, out[row])
    other = next(n for n in CHANGE_ROWS if n != row)
    if lie == "other_words":
        assert _ok(out.get(other)), out.get(other)
    if own_judged:
        assert _ok(out.get(P.CHANGE)), out.get(P.CHANGE)
    else:
        assert "not reached" in str(out[P.CHANGE].get("skip_reason")), out[P.CHANGE]


@pytest.mark.parametrize("lie, said, own_judged", [("lets_through", "expected 4xx, got 200", False),
                                                   ("other_words", "does not say", True),
                                                   ("refused_but_done", "BUG-FIND", False)])
def test_each_wrong_door_at_go_on_turns_its_own_row_red(lie, said, own_judged, monkeypatch):
    monkeypatch.setenv(EPHEMERAL_ENV, "true")
    out = _run(_World(**{f"plan_other_{lie}": True}), monkeypatch)
    assert not out[PLAN_ROW]["healthy"] and said in str(out[PLAN_ROW].get("fail_reason")), (lie, out[PLAN_ROW])
    assert all(_ok(out[n]) for n in CHANGE_ROWS) and _ok(out[P.CHANGE])
    if own_judged:
        assert _ok(out.get(P.PLAN)), out.get(P.PLAN)
    else:
        assert "not reached" in str(out[P.PLAN].get("skip_reason")), out[P.PLAN]


def test_a_room_asking_a_phone_before_go_on_leaves_that_row_not_measured_and_says_so(monkeypatch):
    monkeypatch.setenv(EPHEMERAL_ENV, "true")
    out = _run(_World(step_up=True), monkeypatch)
    assert "phone confirmation" in str(out[P.PLAN].get("skip_reason")), out[P.PLAN]
    assert _ok(out[PLAN_ROW]) and _ok(out[P.CHANGE]) and _ok(out[P.WAITS])


def test_without_the_other_developer_its_rows_are_not_measured_and_say_why(monkeypatch):
    monkeypatch.setenv(EPHEMERAL_ENV, "true")
    real = _Throwaways.developer

    async def no_outsider(self, role, verify=True):
        if role == "chat-plans-outside":
            return {"why": "POST /auth/register answered HTTP 503"}
        return await real(self, role, verify)
    monkeypatch.setattr(_Throwaways, "developer", no_outsider)
    out = _run(_World(), monkeypatch)
    for name in (refusal_row(P.CHANGE, P.CHANGE_WHO[0]), PLAN_ROW):
        assert "HTTP 503" in str(out[name].get("skip_reason")), out[name]
    assert _ok(out[refusal_row(P.CHANGE, P.CHANGE_WHO[1])]) and _ok(out[P.CHANGE]) and _ok(out[P.PLAN])


def test_halted_at_reads_the_plan_block_the_route_writes():
    assert P.halted_at({"halted": {"at": "x", "step": 2}}) == 2 and P.halted_at({"halted": None}) is None
    assert P.waits_names({"items": [{"id": "plan_stopped:apr_1"}]}, "apr_1") and not P.waits_names({"items": [{"id": "card:apr_1"}]}, "apr_1")
