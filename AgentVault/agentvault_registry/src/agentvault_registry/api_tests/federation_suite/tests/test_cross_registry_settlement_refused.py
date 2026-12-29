"""89-MT5: a slash request every registry refuses ends REFUSED at once, and only then can an administrator close it.

A pair stages it without touching its federation: the run's own defendant is deleted for good at its home between the
filing and the ruling (deleteAdminAgent; its route takes only an agent holding nothing and named in no open dispute of
that registry, and filing tells the home nothing), so the home answers the request "not registered here". The origin still holds the
defendant's mirrored card and the dispute. Nothing moves: no registry took the request.

Deleting an agent for good is done only on a target torn down after its run (MCP_TESTER_EPHEMERAL_TARGET: the nightly
and proof pairs); a standing frame skips it, named (pair_only).
"""
from __future__ import annotations

from agentvault_registry.api_tests.federation_suite import throwaways
from agentvault_registry.api_tests.federation_suite.decorator import federation_test
from agentvault_registry.api_tests.federation_suite.rig import AssertionResult, FederationTestRig, PreconditionUnmet
from agentvault_registry.api_tests.federation_suite.tests.test_cross_registry_settlement_approve import (
    EPHEMERAL_ENV, on_a_pair,
)
from agentvault_registry.api_tests.federation_suite.tests.test_cross_registry_settlement_reject import (
    _A, _ADMIN, _B, _MIRROR_SEC, _REQUIRES, _agent, _settlements, mirrored_on, ours, settlement_of, undelivered,
)
from agentvault_registry.api_tests.federation_suite.tests.test_twoagent_contract_xframe import _call, _run, _until

PAIR_ONLY = (f"the run deletes an agent of its own for good, so this path runs only where its target is torn down "
             f"after its run ({EPHEMERAL_ENV}=true: the nightly and proof pairs)")
CLOSE_REASON = "federation suite: a settlement every registry refused is closed"
DELETE_REASON = "federation suite: the defendant's home deletes the run's own agent"   # the route asks 20 characters


@federation_test(
    name="xframe_settlement_no_registry_takes_is_closed",
    category="disputes_xframe",
    budget_sec=600.0,
    severity="major",
    requires=_REQUIRES,
    tags=["disputes", "xframe", "cross_frame", "settlements", "pair_only"],
)
async def test_xframe_settlement_refused_and_closed(rig: FederationTestRig) -> AssertionResult:
    if not on_a_pair():
        raise PreconditionUnmet(f"NOT MEASURED: {PAIR_ONLY}")
    planned = ["the_origin_mirrors_the_defendant", "the_origin_takes_the_dispute", "the_evidence_names_the_amount",
               "the_defendants_home_no_longer_holds_it", "the_ruling_ends_refused_by_every_peer",
               "getFederationDisputeSettlement_reads_it_refused", "the_home_holds_no_settlement_of_it",
               "closeDisputeSettlement_closes_it", "the_settlement_reads_closed", "a_second_close_is_refused"]

    async def body(legs, made, hooks):
        defendant = await _agent(rig, _B, "defendant", made)
        complainant = await _agent(rig, _A, "complainant", made)
        seen = await _until(lambda: mirrored_on(rig, _ADMIN[_A], defendant["did"]), _MIRROR_SEC)
        if not legs.check("the_origin_mirrors_the_defendant", bool(seen), {"within_sec": _MIRROR_SEC}):
            return

        async def _file():
            r, why = await _call(rig, _A, "submitDispute", {
                "agent_jwt": complainant["jwt"], "defendant_did": defendant["did"], "amount_claimed": "1",
                "description": "federation suite: a cross-frame settlement no registry takes"})
            if why and "not known to this registry" in why:
                return None
            return {"r": r, "refused": why}
        filed = await _until(_file, _MIRROR_SEC)
        r = (filed or {}).get("r")
        dispute_id = str((r or {}).get("id") or (r or {}).get("dispute_id") or "") if isinstance(r, dict) else ""
        if not legs.check("the_origin_takes_the_dispute", bool(dispute_id) and not (filed or {}).get("refused"),
                          {"refused": (filed or {}).get("refused")}):
            return
        _e, why = await _call(rig, _A, "submitDisputeEvidence", {
            "agent_jwt": complainant["jwt"], "dispute_id": dispute_id,
            "evidence_data": {"amount_disputed": 1, "note": "federation suite"}})   # the tool takes no evidence_type
        if not legs.check("the_evidence_names_the_amount", not why, {"refused": why}):
            return

        # the home deletes the run's own defendant: what it holds goes back first, the route takes nothing else
        left = await throwaways.return_balance(rig, defendant["did"], _B)
        gone, why = await _call(rig, _ADMIN[_B], "deleteAdminAgent", {
            "agent_did": defendant["did"], "confirm_did": defendant["did"], "reason": DELETE_REASON})
        status = gone.get("status") if isinstance(gone, dict) else None
        if not legs.check("the_defendants_home_no_longer_holds_it", not why and status == "deleted",
                          {"refused": why, "status": status, "balance": left}):
            return
        made.remove((_B, defendant["did"]))
        throwaways.retired(defendant["did"])

        ruled, why = await _call(rig, _ADMIN[_A], "updateDisputeRuling",
                                 {"dispute_id": dispute_id, "ruling": "IN_FAVOR_OF_COMPLAINANT"})
        comp = (ruled or {}).get("compensation") if isinstance(ruled, dict) else None
        off = None if why else undelivered(comp)
        if off:
            raise PreconditionUnmet(off)
        comp = comp if isinstance(comp, dict) else {}
        sid = str(comp.get("settlement_id") or "")
        if not legs.check("the_ruling_ends_refused_by_every_peer",
                          not why and sid and comp.get("settlement_status") == "refused",
                          {"refused": why, "compensation": comp}):
            return

        got, why = await _call(rig, _A, "getFederationDisputeSettlement", {"settlement_id": sid})
        row = settlement_of(got)
        legs.check("getFederationDisputeSettlement_reads_it_refused",
                   not why and str(row.get("id")) == sid and row.get("status") == "REFUSED"
                   and not str(row.get("defendant_registry_url") or "").strip(),
                   {"refused": why, "status": row.get("status"),
                    "a_registry_holds_it": bool(str(row.get("defendant_registry_url") or "").strip())})
        theirs, why = await _call(rig, _B, "getFederationDisputeSettlements", {"limit": 100})
        listed = _settlements(theirs)   # None: no list in the answer, which says nothing about what the home holds
        legs.check("the_home_holds_no_settlement_of_it",
                   not why and listed is not None and not ours(listed, defendant["did"], dispute_id),
                   {"refused": why, "listed": None if listed is None else len(listed)})

        # the answer names the administrator who closed it: only these of its fields go into the evidence
        closed, why = await _call(rig, _A, "closeDisputeSettlement", {"settlement_id": sid, "reason": CLOSE_REASON})
        ans = closed if isinstance(closed, dict) else {}
        legs.check("closeDisputeSettlement_closes_it",
                   not why and ans.get("status") == "CLOSED" and ans.get("previous_status") == "REFUSED"
                   and ans.get("audit_recorded") is True,
                   {"refused": why, "answer": {k: ans.get(k) for k in ("status", "previous_status", "audit_recorded")}})
        got, why = await _call(rig, _A, "getFederationDisputeSettlement", {"settlement_id": sid})
        legs.check("the_settlement_reads_closed", not why and settlement_of(got).get("status") == "CLOSED",
                   {"refused": why, "status": settlement_of(got).get("status")})
        _c, why = await _call(rig, _A, "closeDisputeSettlement", {"settlement_id": sid, "reason": CLOSE_REASON})
        legs.check("a_second_close_is_refused", "is CLOSED" in str(why or ""), {"answer": str(why or "")[:200]})

    return await _run(rig, planned, "a settlement every registry refused is read, closed and not closed twice", body)
