"""91-MT (91-IN's two plan tools and the list of what waits, V0691): a plan in an organization room of the run's own.

Only where the target is torn down after its run (MCP_TESTER_EPHEMERAL_TARGET: the nightly and proof pairs), for the reason
earned_ad_chat_approvals gives: a room stays after its organization is deleted. Elsewhere every row is NOT MEASURED, said.
  the plan               the run's agent asks a plan of two steps (each the sha256 of an act of the run's own, no production,
                         its act_facts); a 501 says plans are switched off here (CHAT_APPROVAL_PLANS, reported by no public
                         read), and then every row is NOT MEASURED with that answer. The owner reads the plan's digest and
                         approves it alone (a plan is never approved in a batch); the agent uses step 1 with its facts.
  changeChatApproval     an agent of another developer, outside the room, and a second agent of the run's developer, seated
                         in it, report step 1 failed: refused (only the agent that asked), and the plan still runs with step 1
                         used. Then the agent that asked reports it failed: the plan reads stopped at step 1, the step failed.
  getWhatWaits           the owner's list of what waits for a decision names the stopped plan (plan_stopped:<the plan's id>).
  decideChatPlan         a developer who is neither the organization's owner nor a named approver lets the stopped plan go on:
                         refused (the route says so after every other rule, so the plan is stopped before it is asked), and
                         the plan stays stopped. Then the owner lets it go on: no longer stopped, step 1 waits again, one
                         resume counted. A room that asks for a phone confirmation makes that row NOT MEASURED, said.
The organization is deleted after, and the agents and developers are removed (Throwaways)."""
from __future__ import annotations

import hashlib
import json
import secrets
import time
from typing import Any, Dict, List, Optional, Tuple

from agentvault_registry.api_tests.contracts.earned_ad_chat_approvals import (
    CONSUME, DECIDE, MEMBER_AGENT, NOT_EPHEMERAL, OUTSIDE_AGENT, REQUEST, STATUS, _approval, _call, _rest,
)
from agentvault_registry.api_tests.contracts.earned_ad_ephemeral import ephemeral_target
from agentvault_registry.api_tests.contracts.earned_fixtures import (
    Throwaways, by_another, ensure_asked, lc, not_reached, said, step, unmeasured,
)

CHANGE = "theprotocol_changeChatApproval"
PLAN = "theprotocol_decideChatPlan"
WAITS = "theprotocol_getWhatWaits"
TIERS = {CHANGE: "2", PLAN: "3", WAITS: "3"}
TOOLS = tuple(TIERS)
FAIL_WORDS = "only the agent that asked reports a step of its plan failed"
GO_ON_WORDS = "only the organization's owner or a named approver resumes a plan"
OTHER_DEV = "by a developer who is neither the organization's owner nor a named approver"
PLANS_OFF = "approval plans are switched off on this registry"
CHANGE_WHO = (OUTSIDE_AGENT, MEMBER_AGENT)


def _nm(outcomes: Dict[str, dict], why: str) -> None:
    for tool, tier in TIERS.items():
        if tool not in outcomes:
            unmeasured(outcomes, tool, tier, why)


def _owe_who(outcomes: Dict[str, dict], why: str) -> None:
    for what in CHANGE_WHO:
        ensure_asked(outcomes, (CHANGE,), what, why=why, tier="2")
    ensure_asked(outcomes, (PLAN,), OTHER_DEV, why=why, tier="3")


def _bug(outcomes: Dict[str, dict], tool: str, why: str) -> None:
    lc()._bugfind(outcomes, tool, TIERS[tool], f"{tool.replace('theprotocol_', '')}: {why}")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _plan(answer: Dict[str, Any]) -> Dict[str, Any]:
    p = _approval(answer).get("plan")
    return p if isinstance(p, dict) else {}


def _step_state(plan: Dict[str, Any], n: int) -> Optional[str]:
    for s in plan.get("steps") or []:
        if isinstance(s, dict) and s.get("step") == n:
            return str(s.get("state"))
    return None


def halted_at(plan: Dict[str, Any]) -> Optional[int]:
    """The step a plan stopped at, or None while it runs (the plan block names no state of its own: `halted`)."""
    h = plan.get("halted")
    return h.get("step") if isinstance(h, dict) else None


async def _seated(t: Any, rpc: Any, parse: Any, bag: Any, dev: Dict[str, Any], oid: str,
                  djwt: str) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
    """Another developer with an agent (both outside the organization), and a second agent of the run's developer seated in
    its room: ({"access_token": ...} or {"why": ...}) each, as by_another reads them."""
    od = await t.developer("chat-plans-outside")
    other_dev = {"access_token": od["access_token"]} if od.get("access_token") and not od.get("why") else {
        "why": od.get("why") or "no second developer was made"}
    oa = await t.agent(od) if not od.get("why") else od
    outside = {"access_token": oa["agent_jwt"]} if oa.get("agent_jwt") else {"why": oa.get("why") or "no agent was made"}
    ma = await t.agent(dev)
    if not ma.get("agent_jwt"):
        return outside, {"why": ma.get("why") or "no agent was made"}, other_dev
    oka, _a, code = await _call(rpc, parse, "theprotocol_assignAgentToOrg", {"org_id": oid, "agent_did": ma["did"]}, djwt)
    st, _r = (await _rest(bag, parse, "POST", f"/api/v1/chat/org-rooms/{oid}/open", ma["agent_jwt"])) if oka else (0, {})
    member = ({"access_token": ma["agent_jwt"]} if oka and 200 <= st < 300 else
              {"why": f"the second agent took no seat in the room (assign HTTP {code}, open HTTP {st})"})
    return outside, member, other_dev


async def _change_who(rpc: Any, parse: Any, outcomes: Dict[str, dict], aid: str, read: Any,
                      outside: Dict[str, Any], member: Dict[str, Any]) -> Optional[str]:
    """Two agents that did not ask report the plan's used step failed: refused, and the plan still runs with step 1 used.
    Returns whom a door let through (the asking agent's own report is then not judged), else None."""
    from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT  # noqa: PLC0415 (91-MT: cycle)

    async def runs() -> Optional[bool]:
        plan = await read()
        return None if not plan else (halted_at(plan) is None and _step_state(plan, 1) == "used")
    through = None
    for other, what in ((outside, OUTSIDE_AGENT), (member, MEMBER_AGENT)):
        args = {"agent_jwt": (other or {}).get("access_token") or "", "approval_id": aid, "action": "step_failed", "step": 1,
                "note": "not this agent's plan"}
        if not await by_another(rpc, parse, outcomes, CHANGE, args, other, MAY_NOT, FAIL_WORDS, runs, tier="2", what=what):
            through = through or what
    return through


async def _plan_who(rpc: Any, parse: Any, outcomes: Dict[str, dict], aid: str, read: Any, other_dev: Dict[str, Any]) -> bool:
    """A developer who decides nothing here lets the stopped plan go on: refused, and the plan stays stopped at step 1.
    Returns whether the owner's own decision is still judged."""
    from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT  # noqa: PLC0415 (91-MT: cycle)

    async def stopped() -> Optional[bool]:
        plan = await read()
        return None if not plan else halted_at(plan) == 1
    return await by_another(rpc, parse, outcomes, PLAN, {"approval_id": aid, "act": "go_on", "note": "not this person's plan"},
                            other_dev, MAY_NOT, GO_ON_WORDS, stopped, tier="3", what=OTHER_DEV)


def _stopped_check(inner: Dict[str, Any]) -> Optional[str]:
    plan = _plan(inner)
    if halted_at(plan) != 1:
        return f"after step 1 was reported failed the plan reads halted {plan.get('halted')!r}, not stopped at step 1"
    if _step_state(plan, 1) != "failed":
        return f"after step 1 was reported failed it reads {_step_state(plan, 1)!r}, not 'failed'"
    return None


def _goes_on_check(inner: Dict[str, Any]) -> Optional[str]:
    plan = _plan(inner)
    if halted_at(plan) is not None:
        return f"after go_on the plan still reads stopped at step {halted_at(plan)}"
    if _step_state(plan, 1) != "waiting":
        return f"after go_on step 1 reads {_step_state(plan, 1)!r}, not 'waiting' (it may be tried once more)"
    if plan.get("resumes") != 1:
        return f"after one go_on the plan counts {plan.get('resumes')!r} resumes, not 1"
    return None


def waits_names(answer: Dict[str, Any], aid: str) -> bool:
    items = answer.get("items") if isinstance(answer.get("items"), list) else []
    return any(isinstance(i, dict) and str(i.get("id")) == f"plan_stopped:{aid}" for i in items)


async def _plan_path(rpc: Any, parse: Any, outcomes: Dict[str, dict], tag: str, conv: str, ajwt: str, djwt: str,
                     seats: Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]) -> None:
    outside, member, other_dev = seats
    steps = [{"label": f"MCP tester plan {tag} step {n}", "artifact_sha256": _sha(f"mcp-tester-plan-{tag}-{n}"),
              "production": False, "kind": "step",
              "act_facts": {"does": [f"The MCP tester's step {n} of its own run; nothing outside the run"], "way_back": "None"}}
             for n in (1, 2)]
    ok, r, code = await _call(rpc, parse, REQUEST, {
        "agent_jwt": ajwt, "conversation_id": conv, "title": f"MCP tester plan {tag}", "client_ref": f"mcp-plan-{tag}",
        "reason": "The MCP tester asks a plan of its own, in a room of its own.", "expires_in_seconds": 3600,
        "steps": steps, "ordered": True}, djwt)
    aid = str(_approval(r).get("id") or "")
    if not ok or not aid:
        words = said(r)
        why = (f"plans are switched off on this target (CHAT_APPROVAL_PLANS; no public read reports it): {words}"
               if PLANS_OFF in words else f"no plan of the run's own (requestChatApproval answered HTTP {code}: {words})")
        return _nm(outcomes, why)

    async def read() -> Dict[str, Any]:
        oks, s, _c = await _call(rpc, parse, STATUS, {"agent_jwt": ajwt, "approval_id": aid, "wait_seconds": 0}, djwt)
        return _plan(s) if oks else {}
    oks, s, _c = await _call(rpc, parse, STATUS, {"agent_jwt": ajwt, "approval_id": aid, "wait_seconds": 0}, djwt)
    digest = str(_approval(s).get("request_digest") or _approval(s).get("facts_digest") or "")
    okd, d, cd = await _call(rpc, parse, DECIDE, {"conversation_id": conv, "decision": "approve", "approval_ids": [aid],
                                                  "shown": [digest] if digest else [], "note": "a plan of its own run"}, djwt)
    oks, s, _c = await _call(rpc, parse, STATUS, {"agent_jwt": ajwt, "approval_id": aid, "wait_seconds": 0}, djwt)
    if not (okd and oks and str(_approval(s).get("status")) == "approved"):
        why = ("the room asks for a phone confirmation, which no run can give" if "step_up" in json.dumps(d, default=str) else
               f"the owner's approval of the plan reads {_approval(s).get('status')!r} (decide answered HTTP {cd}: {said(d)})")
        return _nm(outcomes, f"no approved plan of the run's own: {why}")
    first = steps[0]
    oku, u, cu = await _call(rpc, parse, CONSUME, {"agent_jwt": ajwt, "approval_id": aid, "step": 1, "production": False,
                                                   "act_label": first["label"], "act_sha256": first["artifact_sha256"],
                                                   "act_facts": first["act_facts"]}, djwt)
    if not oku or _step_state(await read(), 1) != "used":
        return _nm(outcomes, f"the plan's first step could not be used, so none can fail (consume answered HTTP {cu}: {said(u)})")

    # changeChatApproval: the agents that did not ask, then the agent that did
    through = await _change_who(rpc, parse, outcomes, aid, read, outside, member)
    if through:
        not_reached(outcomes, CHANGE, through)
        return _nm(outcomes, f"another agent's report went through ({through}): the plan is not the run's own any more")
    ok, _c = await step(rpc, parse, CHANGE, "2", {"agent_jwt": ajwt, "approval_id": aid, "action": "step_failed", "step": 1,
                                                  "note": "the MCP tester reports its own step failed"}, djwt, outcomes)
    if not ok:
        return _nm(outcomes, "the plan's step could not be reported failed, so no plan of the run's own is stopped")
    await step(rpc, parse, STATUS, "2", {"agent_jwt": ajwt, "approval_id": aid, "wait_seconds": 0}, djwt, outcomes,
               record_as_separate=False, verify_against=CHANGE, verify_against_check=_stopped_check)

    # getWhatWaits: the stopped plan waits for its owner
    okw, w = await step(rpc, parse, WAITS, "3", {}, djwt, outcomes)
    if okw and not waits_names(w, aid):
        _bug(outcomes, WAITS, f"the owner's list of what waits does not name the stopped plan (plan_stopped:{aid})")

    # decideChatPlan: a developer who decides nothing here, then the owner
    if not await _plan_who(rpc, parse, outcomes, aid, read, other_dev):
        return not_reached(outcomes, PLAN, OTHER_DEV)
    ok, p = await step(rpc, parse, PLAN, "3", {"approval_id": aid, "act": "go_on", "note": "the run's own plan goes on"},
                       djwt, outcomes)
    if ok and str(p.get("status") or "") == "step_up_required":
        outcomes.pop(PLAN, None)
        return unmeasured(outcomes, PLAN, "3", "the room asks for a phone confirmation before a plan goes on, which no run can give")
    if ok:
        await step(rpc, parse, STATUS, "2", {"agent_jwt": ajwt, "approval_id": aid, "wait_seconds": 0}, djwt, outcomes,
                   record_as_separate=False, verify_against=PLAN, verify_against_check=_goes_on_check)


async def lifecycle_earn_chat_plans(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    """A plan in an organization room of the run's own (the module docstring)."""
    if not ephemeral_target():
        _owe_who(outcomes, NOT_EPHEMERAL)
        return _nm(outcomes, NOT_EPHEMERAL)
    if getattr(bag, "rpc_admin", None) is None:
        why = "this flow carries no admin bridge (bag.rpc_admin): the organization room opens through a route no MCP tool wraps"
        _owe_who(outcomes, why)
        return _nm(outcomes, why)
    tag = f"{int(time.time())}-{secrets.token_hex(2)}"
    t = Throwaways(rpc, parse, bag, "chat-plans")
    djwt, oid = "", None
    try:
        dev = await t.developer("chat-plans")
        ag = await t.agent(dev) if not dev.get("why") else dev
        if ag.get("why"):
            return _nm(outcomes, f"no agent of the run's own: {ag.get('why')}")
        djwt, ajwt, did = dev["access_token"], ag["agent_jwt"], ag["did"]
        ok, org, code = await _call(rpc, parse, "theprotocol_createOrganization", {
            "name": f"mcp-fixture-plans-{tag}", "description": "The MCP tester's organization: deleted after its run."}, djwt)
        oid = str(org.get("id")) if ok and org.get("id") else None
        if not oid:
            return _nm(outcomes, f"no organization of the run's own could be made (HTTP {code}: {said(org)})")
        ok, _a, code = await _call(rpc, parse, "theprotocol_assignAgentToOrg", {"org_id": oid, "agent_did": did}, djwt)
        if not ok:
            return _nm(outcomes, f"the run's agent could not join its organization (HTTP {code})")
        st, room = await _rest(bag, parse, "POST", f"/api/v1/chat/org-rooms/{oid}/open", djwt)
        conv = str(room.get("conversation_id") or "")
        st2, _r = await _rest(bag, parse, "POST", f"/api/v1/chat/org-rooms/{oid}/open", ajwt)
        if not conv or not (200 <= st2 < 300):
            return _nm(outcomes, f"the organization room did not open for both (HTTP {st} and {st2})")
        seats = await _seated(t, rpc, parse, bag, dev, oid, djwt)
        await _plan_path(rpc, parse, outcomes, tag, conv, ajwt, djwt, seats)
    finally:
        if oid:
            await _call(rpc, parse, "theprotocol_deleteOrganization", {"org_id": oid}, djwt)
        _nm(outcomes, "the flow ended before it reached this tool (its other rows say why)")
        _owe_who(outcomes, "the flow ended before a plan of the run's own stood to be asked about (its rows say why)")
        await t.close()


LIFECYCLES: List[Dict[str, Any]] = [
    {"name": "earn_chat_plans", "makes": True, "runner": lifecycle_earn_chat_plans},
]
