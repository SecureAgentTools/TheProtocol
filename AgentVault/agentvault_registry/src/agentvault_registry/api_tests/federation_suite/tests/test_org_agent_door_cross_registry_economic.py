"""K1 (Batch B, P1's targeted check): an organization's order through its AGENT DOOR, awarded to a firm on the OTHER registry and PAID.

P1's design (DESIGN_2026-11-20_B_ORG_COMMISSIONING.md, "Release and rollout") gates production on ONE federation-suite test, and
under the fast lane the targeted checks replace the full proofs. Batch B shipped the door (C1, routers/org_commission.py), the
limits (C2), the audit trail (T6) and the MCP tools (T9) and added no such test. This is it.

What it drives, on the sandbox pair (Sandbox Alpha commissions, Sandbox Beta works):
  1. Alpha: an organization with a treasury of its own, an assigned agent holding the org's ADMIN slice (which carries
     guild.post_for_org and teg.transfer_xreg), and the agent's own per-order limit (C2).
  2. Beta: a firm (an organization with a treasury) and its agent holding the OWNER slice (guild.bid_for_org), bonded.
  3. THE REFUSAL FIRST: an order above the agent's limit is refused with the limit's own sentence and nothing leaves the treasury.
  4. The limit is raised; the agent posts the order AS the organization (guildOrgPost: the poster is the treasury); the firm's agent
     bids across registries AS the firm (guildCrossRegistryBid, on_behalf_of_org_id); the organization's agent awards (guildOrgAward);
     another agent of Beta's delivers on the order and is refused, the order still awarded to the firm's agent (91-MT);
     the firm submits (guildCrossRegistryBid, submit); the agent verifies (guildOrgVerify): the payout is staged through the
     commissioning agent's own cross-registry transfer and lands in the FIRM's treasury on Beta.
  5. The assertions are the MONEY, both ways, and the LEDGER: the organization's treasury on Alpha is down by exactly the bounty, the
     firm's treasury on Beta is UP by the bounty less its fee, delta is 0 on BOTH frames, and the organization's own audit trail
     (the route the console's audit tab reads) lists the post, the award and the verification.

The switch: ORG_AGENT_COMMISSION_ENABLED is a sandbox switch the sandbox roll turns on, and this test READS it by its effect (the door
answers 404 while it is off) and never sets it. On a registry without V0669 the door does not exist: the test FAILS there and names the
step (it is the gate, not a skip).

⚠ Writes (sandbox only, `requires`-gated): two organizations with treasuries, three agents, one order; funding goes through the canonical
admin rail (FLOW 4) and the agent's own remit, never a TEG mint. What the throwaway agents hold goes back to the treasury (throwaways).
The two organizations stay (identifiable by their `fedsuite-k1-` names); their treasuries hold only what the run left, said in the state.
"""
from __future__ import annotations

import json
import uuid
from typing import Any, Dict, List, Optional

from agentvault_registry.api_tests.federation_suite import throwaways
from agentvault_registry.api_tests.federation_suite.decorator import federation_test
from agentvault_registry.api_tests.fixture_tags import FEDERATION_SUITE as _FIXTURE_TAGS   # V0681 80-FT
from agentvault_registry.api_tests.federation_suite.rig import AssertionResult, FederationTestRig, PreconditionUnmet
from agentvault_registry.api_tests.federation_suite.tests.test_contract_spine_economic import _call, _num, _rest
from agentvault_registry.api_tests.federation_suite.tests.test_guild_lifecycle_economic import _new_agent

_A, _A_ADMIN, _B, _B_ADMIN = "sandbox-A", "sandbox-A-admin", "sandbox-B", "sandbox-B-admin"
_BOUNTY = "5.0"          # dust: enough to see on both treasuries
_CAP = "2.0"             # the commissioning agent's limit for the refusal leg (below the bounty)
_WIDE = "20.0"           # then raised above it
_SEED = "60.0"           # what the commissioning agent is funded with, to remit into the organization's treasury
_REMIT = "40.0"
_AUDIT_TYPES = ("OrganizationWorkOrderPosted", "OrganizationWorkOrderAwarded", "OrganizationWorkOrderVerified")
_FEE_CEILING = 0.10      # a cross-registry payout's fee is a fraction of the bounty: the firm keeps at least 90 %


# ── pure judgments (pinned in tests/test_fedsuite_org_door_cross_registry_v0669.py, each with a control) ─────────────────────────────

def judge_money(*, bounty: float, org_treasury: Dict[str, Optional[float]], firm_treasury: Dict[str, Optional[float]],
                delta_a: Optional[float], delta_b: Optional[float]) -> Dict[str, Any]:
    """The payout's money, both ways. org_treasury / firm_treasury carry before and after. A reading that is None is UNREAD, never a zero:
    the verdict names it and fails. The payout must land on the FIRM's registry (Beta), not be a debit that goes nowhere."""
    o0, o1, f0, f1 = org_treasury.get("before"), org_treasury.get("after"), firm_treasury.get("before"), firm_treasury.get("after")
    unread = [n for n, v in (("the organization's treasury before", o0), ("the organization's treasury after", o1),
                             ("the firm's treasury before", f0), ("the firm's treasury after", f1)) if v is None]
    out: Dict[str, Any] = {"unread": unread}
    if unread:
        out["ok"] = False
        return out
    spent, gained = round(o0 - o1, 6), round(f1 - f0, 6)
    out.update(org_spent=spent, firm_gained=gained,
               org_down_by_the_bounty=abs(spent - bounty) <= 1e-6,
               firm_up_by_the_bounty_less_its_fee=0 < gained <= bounty + 1e-9 and gained >= bounty * (1 - _FEE_CEILING),
               delta_a_zero=delta_a is not None and abs(delta_a) <= 1e-9,
               delta_b_zero=delta_b is not None and abs(delta_b) <= 1e-9)
    out["ok"] = bool(out["org_down_by_the_bounty"] and out["firm_up_by_the_bounty_less_its_fee"] and out["delta_a_zero"]
                     and out["delta_b_zero"])
    return out


def judge_audit(events: Optional[List[Dict[str, Any]]], order_id: str) -> Dict[str, Any]:
    """The organization's own audit trail lists the post, the award and the verification of THIS order. None = unread (503: the audit
    backend), which is its own state, never an empty trail."""
    if events is None:
        return {"unread": True, "ok": False, "missing": list(_AUDIT_TYPES)}
    seen = set()
    for e in events:
        if not isinstance(e, dict) or e.get("event_type") not in _AUDIT_TYPES:
            continue
        data = e.get("data") if isinstance(e.get("data"), dict) else {}
        # the post names the order in its answer (result_id), the others in the request path: any of the three keys names it
        if order_id in (data.get("order_id"), data.get("oid"), data.get("id")) or order_id in json.dumps(data, default=str):
            seen.add(e["event_type"])
    missing = [t for t in _AUDIT_TYPES if t not in seen]
    return {"unread": False, "ok": not missing, "missing": missing, "seen": sorted(seen)}


def cap_refusal_ok(refusal: Optional[str]) -> bool:
    """C2's own sentence (services/org_treasury.py): the agent's procurement limit and the draw it was asked for."""
    return bool(refusal) and "procurement limit" in refusal and "for this agent" in refusal


# ── REST/MCP helpers on a named registry ───────────────────────────────────────────────────────────────────────────────────────────

async def _delta_on(rig, admin_label: str) -> Optional[float]:
    r, refused = await _call(rig, admin_label, "adminQueryEventStore", {"path": "/api/v1/projections/supply-audit"})
    if refused or not isinstance(r, dict):
        return None
    body = r.get("response") if isinstance(r.get("response"), dict) else r
    d = body.get("delta")
    return None if d is None else _num(d)


async def _treasury(rig, admin_label: str, org_id: str) -> Optional[float]:
    st, resp = await _rest(rig, "GET", f"/api/v1/organizations/{org_id}/treasury", label=admin_label)
    if st != 200 or not isinstance(resp, dict):
        return None
    for k in ("balance", "treasury_balance", "liquid_balance", "token_balance"):
        if resp.get(k) is not None:
            return _num(resp[k])
    return None


async def _make_org(rig, label: str, admin_label: str, tag: str, what: str) -> str:
    r, refused = await _call(rig, label, "createOrganization", {
        "name": f"Fedsuite K1 {what} {tag}", "description": "federation suite K1 probe (the org agent door, a remote firm)"})
    if refused or not isinstance(r, dict):
        raise PreconditionUnmet(f"createOrganization on {label} refused: {refused}")
    org_id = r.get("id") or r.get("organization_id") or (r.get("organization") or {}).get("id")
    if not org_id:
        raise PreconditionUnmet(f"createOrganization on {label} returned no id (keys={sorted(r)[:8]})")
    st, resp = await _rest(rig, "POST", f"/api/v1/organizations/{org_id}/treasury", label=admin_label)
    if st not in (200, 201):
        raise PreconditionUnmet(f"the {what} organization's treasury on {label}: HTTP {st} {json.dumps(resp, default=str)[:160]}")
    return str(org_id)


async def _assign_and_grant(rig, admin_label: str, org_id: str, did: str, role: str) -> None:
    st, resp = await _rest(rig, "POST", f"/api/v1/organizations/{org_id}/agents/{did}/assign", label=admin_label)
    if st not in (200, 201, 204):
        raise PreconditionUnmet(f"assign {did[-8:]} to {org_id[:8]} HTTP {st}: {json.dumps(resp, default=str)[:160]}")
    st, resp = await _rest(rig, "POST", f"/api/v1/organizations/{org_id}/agents/grant-bulk", label=admin_label, body={"role": role})
    if st not in (200, 201):
        raise PreconditionUnmet(f"the org's {role} slice for {did[-8:]}: HTTP {st} {json.dumps(resp, default=str)[:160]}")


async def _fund(rig, admin_label: str, did: str, amount: str, tag: str) -> None:
    st, resp = await _rest(rig, "POST", "/api/v1/teg/treasury/fund-agent", label=admin_label,
                           body={"target_agent_did": did, "amount": amount, "reason": f"federation suite K1 {tag}"})
    if st != 200:
        raise PreconditionUnmet(f"fund-agent on {admin_label} HTTP {st}: {json.dumps(resp, default=str)[:160]}")


async def _put_cap(rig, org_id: str, did: str, cap: str) -> None:
    st, resp = await _rest(rig, "PUT", f"/api/v1/organizations/{org_id}/settings", label=_A_ADMIN,
                           body={"procurement_limits": {did: cap}})
    if st != 200:
        raise PreconditionUnmet(f"the agent's limit ({cap}): HTTP {st} {json.dumps(resp, default=str)[:160]}")


async def _audit_events(rig, org_id: str) -> Optional[List[Dict[str, Any]]]:
    st, resp = await _rest(rig, "GET", f"/api/v1/organizations/{org_id}/audit?limit=200&event_types=" + ",".join(_AUDIT_TYPES), label=_A_ADMIN)
    if st != 200 or not isinstance(resp, dict):
        return None
    return [e for e in (resp.get("events") or []) if isinstance(e, dict)]


async def _order(rig, order_id: str) -> Dict[str, Any]:
    r, refused = await _call(rig, _A, "guildGetOrder", {"order_id": order_id})
    return r if isinstance(r, dict) and not refused else {}


async def _fail(rig, state: Dict[str, Any], why: str) -> AssertionResult:
    state["verdict"] = why
    return await rig.assert_within(budget_sec=1.0, predicate=_false, description=why, capture_state=lambda: state)


async def _false() -> bool:
    return False


# ── the test ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

@federation_test(
    name="org_agent_door_hires_a_remote_firm_and_pays_it",
    category="org_commission",
    budget_sec=300.0,
    severity="critical",
    requires=[_A, _A_ADMIN, _B, _B_ADMIN],
    tags=["organizations", "guild", "federation", "economic", "money", "delta", "audit", "batch-b"],
)
async def test_org_agent_door_hires_a_remote_firm_and_pays_it(rig: FederationTestRig) -> AssertionResult:
    """Cap refusal, then post, bid across registries, award, submit, verify: the firm's treasury on Beta is paid, the organization's on
    Alpha is down by the bounty, delta is 0 on both, and the organization's audit lists the post, the award and the verification."""
    agents: List[Dict[str, str]] = []
    try:
        return await _run(rig, agents)
    finally:
        for who in agents:
            await throwaways.retire(rig, who["label"], who["did"])


async def _run(rig: FederationTestRig, agents: List[Dict[str, str]]) -> AssertionResult:
    tag = uuid.uuid4().hex[:8]
    state: Dict[str, Any] = {"tag": tag}

    # ── arrange (outside the poller: assert_within swallows raises, and the money steps run ONCE) ──
    da, db = await _delta_on(rig, _A_ADMIN), await _delta_on(rig, _B_ADMIN)
    state["delta_before"] = {"A": da, "B": db}
    if da is None or db is None:
        raise PreconditionUnmet("a supply audit is unreadable (A: %r, B: %r): refusing to move money without guarding delta" % (da, db))
    if abs(da) > 1e-9 or abs(db) > 1e-9:
        raise PreconditionUnmet(f"delta is already not 0 (A {da}, B {db}): refusing to run an economic test")

    org_a = await _make_org(rig, _A, _A_ADMIN, tag, "commissioner")
    org_b = await _make_org(rig, _B, _B_ADMIN, tag, "firm")
    state.update(org_a=org_a, org_b=org_b)
    boss = await _new_agent(rig, f"k1-{tag}-boss", label=_A, bond=False)
    agents.append(boss)
    firm_agent = await _new_agent(rig, f"k1-{tag}-firm", label=_B, bond=True)
    agents.append(firm_agent)
    await _assign_and_grant(rig, _A_ADMIN, org_a, boss["did"], "admin")
    await _assign_and_grant(rig, _B_ADMIN, org_b, firm_agent["did"], "owner")
    await _fund(rig, _A_ADMIN, boss["did"], _SEED, "commissioner seed")
    st, resp = await _rest(rig, "POST", f"/api/v1/organizations/{org_a}/treasury/remit", label=_A_ADMIN, body={"amount": _REMIT},
                           jwt=boss["jwt"], headers={"Idempotency-Key": f"fedsuite-k1-remit-{tag}"})
    if st != 200:
        raise PreconditionUnmet(f"the commissioning agent could not remit {_REMIT} into the organization's treasury: HTTP {st} {json.dumps(resp, default=str)[:160]}")
    await _put_cap(rig, org_a, boss["did"], _CAP)

    # the peer's name as Beta knows it: the target of the firm's bid
    cfg, cref = await _call(rig, _A, "getPublicRegistryConfig", {})
    target = (cfg or {}).get("registry_name") if isinstance(cfg, dict) and not cref else None
    if not target:
        raise PreconditionUnmet(f"Sandbox Alpha names no registry_name ({cref})")
    state["target"] = target

    t_org0, t_firm0 = await _treasury(rig, _A_ADMIN, org_a), await _treasury(rig, _B_ADMIN, org_b)
    state["org_treasury_before"], state["firm_treasury_before"] = t_org0, t_firm0
    if t_org0 is None or t_firm0 is None or t_org0 < _num(_BOUNTY):
        raise PreconditionUnmet(f"the treasuries are unread or short (org {t_org0}, firm {t_firm0}): nothing to measure")

    # ── act ──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
    # 1. the agent door and the limit, read by their effect: the first call is the order ABOVE the agent's limit
    _r, refusal = await _call(rig, _A, "guildOrgPost", {
        "org_id": org_a, "idempotency_key": f"fedsuite-k1-cap-{tag}", "title": f"fedsuite k1 over the limit {tag}",
        "bounty": _BOUNTY, "required_skills": _FIXTURE_TAGS,   # V0681 80-FT: a refusal, tagged so an order it ever posts stays off the board
        "agent_jwt": boss["jwt"]})
    state["cap_refusal"] = refusal
    if refusal and ("Not Found" in refusal or "404" in refusal or "nknown tool" in refusal or "not found" in refusal.lower()):
        return await _fail(rig, state, "the organization's agent door is not there: guildOrgPost answered %r. Either this registry predates V0669 or "
                           "ORG_AGENT_COMMISSION_ENABLED is off on Sandbox Alpha (the sandbox roll turns it on; this test reads it and never sets it)" % refusal[:120])
    if not cap_refusal_ok(refusal):
        return await _fail(rig, state, f"an order above the agent's own limit ({_CAP}) was not refused with the limit's sentence: {refusal!r} / {str(_r)[:120]}")
    await _put_cap(rig, org_a, boss["did"], _WIDE)

    # 2. post AS the organization
    posted, pref = await _call(rig, _A, "guildOrgPost", {
        "org_id": org_a, "idempotency_key": f"fedsuite-k1-post-{tag}", "title": f"fedsuite k1 remote firm {tag}", "bounty": _BOUNTY,
        "spec": "federation suite K1: an organization's order awarded to a firm on another registry",
        "required_skills": _FIXTURE_TAGS, "agent_jwt": boss["jwt"]})   # V0681 80-FT: off the board
    oid = (posted or {}).get("order_id") if isinstance(posted, dict) else None
    state["order_id"] = oid
    if pref or not oid:
        return await _fail(rig, state, f"guildOrgPost refused or named no order: {pref or posted!r}")

    # 3. the firm's mirror on Alpha must read bonded before Alpha takes its bid (the peer gates a remote bid on its mirror)
    async def _mirrored() -> bool:
        _st, found = await _rest(rig, "GET", f"/api/v1/agent-cards/discover?q={firm_agent['did']}&limit=3", label=_A_ADMIN)
        items = (found or {}).get("items") if isinstance(found, dict) else None
        return any(isinstance(i, dict) and i.get("agent_did") == firm_agent["did"] and i.get("is_bonded") is True for i in (items or []))
    wait = await rig.assert_within(budget_sec=120.0, predicate=_mirrored, poll_interval_sec=10.0,
                                   description="the firm agent's card reads bonded on Sandbox Alpha", capture_state=lambda: state)
    if not wait.passed:
        state["order_cancelled"] = await _cancel(rig, org_a, oid, boss)
        raise PreconditionUnmet("the firm agent's card did not read bonded on Sandbox Alpha within two minutes: " + str(wait.failure_detail))

    # 4. the firm bids AS the firm, across registries
    _b, bref = await _call(rig, _B, "guildCrossRegistryBid", {
        "agent_jwt": firm_agent["jwt"], "target_registry_url": target, "order_id": oid, "action": "bid", "price": _BOUNTY,
        "eta_seconds": 3600, "pitch": f"fedsuite k1 {tag}", "on_behalf_of_org_id": org_b})
    state["bid_refused"] = bref
    detail = await _order(rig, oid)
    bid_id = next((b.get("id") for b in (detail.get("bids") or []) if isinstance(b, dict) and b.get("bidder_did") == firm_agent["did"]), None)
    state["bid_id"] = bid_id
    if bref or bid_id is None:
        state["order_cancelled"] = await _cancel(rig, org_a, oid, boss)
        return await _fail(rig, state, f"the firm's cross-registry bid did not land on the order: {bref!r}, bids seen {len(detail.get('bids') or [])}")

    # 5. award, submit, verify
    _a, aref = await _call(rig, _A, "guildOrgAward", {"org_id": org_a, "order_id": oid, "bid_id": bid_id, "agent_jwt": boss["jwt"]})
    state["award_refused"] = aref
    if not aref:
        # 91-MT: another agent of Beta's, not the order's worker, delivers on it across registries (a delivery asks no bond). The host
        # refuses it with the awarded worker's sentence, and the order still reads awarded to the firm's agent: the firm's own
        # delivery right after is the control that this road carries a delivery at all.
        other = await _new_agent(rig, f"k1-{tag}-other", label=_B, bond=False)
        agents.append(other)
        _o, oref = await _call(rig, _B, "guildCrossRegistryBid", {
            "agent_jwt": other["jwt"], "target_registry_url": target, "order_id": oid, "action": "submit",
            "deliverable_text": f"fedsuite k1 not the worker {tag}"})
        now = (await _order(rig, oid)).get("order") or {}
        state["another_agent_submit"] = {"refused": oref, "status_after": now.get("status"), "worker_after": now.get("worker_did")}
        if not (oref and "Only the awarded worker can submit" in oref and now.get("status") == "awarded"
                and now.get("worker_did") == firm_agent["did"]):
            state["order_cancelled"] = await _cancel(rig, org_a, oid, boss)
            return await _fail(rig, state, "another agent of Sandbox Beta delivered on the firm's order and was not refused with the "
                               f"awarded worker's sentence, or the order moved: {oref!r}, status {now.get('status')!r}, "
                               f"worker {str(now.get('worker_did'))[-12:]!r}")
    _s, sref = await _call(rig, _B, "guildCrossRegistryBid", {
        "agent_jwt": firm_agent["jwt"], "target_registry_url": target, "order_id": oid, "action": "submit",
        "deliverable_text": f"fedsuite k1 deliverable {tag}", "on_behalf_of_org_id": org_b})
    state["submit_refused"] = sref
    _v, vref = await _call(rig, _A, "guildOrgVerify", {"org_id": org_a, "order_id": oid, "accept": True, "stars": 5, "agent_jwt": boss["jwt"]})
    state["verify_refused"] = vref
    if aref or sref or vref:
        state["order_cancelled"] = await _cancel(rig, org_a, oid, boss)
        return await _fail(rig, state, f"a step of the order was refused (award {aref!r}, submit {sref!r}, verify {vref!r})")

    # ── assert: the MONEY both ways, delta on both frames, the order, the org's audit ─────────────────────────────────────────────────
    async def settled() -> bool:
        order = (await _order(rig, oid)).get("order") or {}
        org1, firm1 = await _treasury(rig, _A_ADMIN, org_a), await _treasury(rig, _B_ADMIN, org_b)
        d_a, d_b = await _delta_on(rig, _A_ADMIN), await _delta_on(rig, _B_ADMIN)
        money = judge_money(bounty=_num(_BOUNTY), org_treasury={"before": t_org0, "after": org1},
                            firm_treasury={"before": t_firm0, "after": firm1}, delta_a=d_a, delta_b=d_b)
        audit = judge_audit(await _audit_events(rig, org_a), oid)
        state["order_status"], state["money"], state["audit"] = order.get("status"), money, audit
        return bool(order.get("status") == "settled" and money.get("ok") and audit.get("ok"))

    result = await rig.assert_within(
        budget_sec=150.0, predicate=settled, poll_interval_sec=5.0, capture_state=lambda: state,
        description="the firm on Sandbox Beta is paid through the organization's agent, the treasury on Alpha is down by the bounty, "
                    "delta is 0 on both, and the organization's audit lists the post, the award and the verification")
    if not result.passed:
        state["order_cancelled"] = await _cancel(rig, org_a, oid, boss)
    return result


async def _cancel(rig, org_id: str, oid: str, boss: Dict[str, str]) -> Optional[str]:
    """An unsettled order gives its bounty back to the treasury through the agent door; None when it was cancelled, else why not."""
    _r, refused = await _call(rig, _A, "guildOrgCancel", {"org_id": org_id, "order_id": oid, "reason": "federation suite K1 cleanup",
                                                         "agent_jwt": boss["jwt"]})
    return refused
