"""V0683 83-PH (M4): the agreed test `tolerance`, checked by the registry with the opening the poster shows.

The agreement names services/numeric_tolerance's parameters: the metric, epsilon as a rational, the scale, how many
outputs the delivery holds, how many of them are checked and how many must pass, and the digest of the opening. The
opening (which outputs are checked, their references and a salt) stays with the poster until a delivery stands: shown
before it, hidden canaries would not be hidden. The poster shows it once (POST /api/v1/acceptance/openings); the
registry checks it against the digest in the agreement, computes the outcome in exact arithmetic and records its own
verdict on the delivery standing, with the opening's digest as its evidence.

One opening checks one delivery: checks of several deliveries against the same references would let a worker find the
hidden canaries, changing outputs and reading the counts, so any other delivery stored for the work is not checked
against it, and it does not pay through the test either: the registry records `failed` for it, with the reason, and the
reject step opens a dispute that a person rules on. The kind is open where the registry serves compute workloads
(COMPUTE_WORKLOADS_MODE shadow or on) and gates a payout only under on: under shadow the gate logs what on would refuse
(services/acceptance.settlement_gate); under off the route refuses and the gate logs only. The opening itself is not recorded: the poster keeps it, its digest proves it to anyone it is given to,
and the SDK carries the same check (theprotocol/compute/tolerance.py, byte for byte services/numeric_tolerance.py).
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Mapping, Optional

from ..core.compute_mode import compute_workloads_mode
from . import acceptance as acc
from . import numeric_tolerance as nt
from . import quantum_receipts as qr

KIND = "tolerance"
SPENT_REASON = ("the opening was shown for an earlier delivery, so this one cannot be checked against it and does not pay "
                "through the test: the reject step opens a dispute that a person rules on")


def params_problems(params: Any) -> List[str]:
    return nt.params_problems(params)


def spent(params: Mapping[str, Any], verdicts: List[Dict[str, Any]]) -> bool:
    """Whether the opening was shown already: a passed or failed verdict whose evidence is the opening's digest."""
    od = params.get("opening_digest")
    for p in verdicts:
        v = p.get("verdict") or {}
        if od and v.get("evidence_digest") == od and v.get("outcome") in ("passed", "failed"):
            return True
    return False


def without_opening(agreed: Mapping[str, Any], verdicts: List[Dict[str, Any]]) -> Optional[tuple]:
    """What the registry records on a delivery before the poster shows anything: nothing yet (None), or failed once the
    opening was shown for an earlier delivery."""
    if spent(agreed.get("params") or {}, verdicts):
        return "failed", SPENT_REASON
    return None


async def show(db, *, rail: str, ref: str, seq: Optional[int], actor_did: str, opening: Any) -> Dict[str, Any]:
    """The poster shows the opening of the test on the delivery standing; the registry checks it and records its verdict.
    Raises acc.AcceptanceRefusal. The caller commits."""
    if acc.mode() == "off":
        raise acc.AcceptanceRefusal(403, "switched_off", "agreed tests are switched off on this registry (GUILD_ACCEPTANCE_MODE)")
    if compute_workloads_mode() == "off":
        raise acc.AcceptanceRefusal(403, "switched_off", "this registry serves no compute workloads (COMPUTE_WORKLOADS_MODE), so no "
                                                         "tolerance test is checked here")
    row = await acc.work_row(db, rail, ref, seq, lock=True)
    payer, _worker = acc.parties(rail, row)
    if actor_did != payer:
        raise acc.AcceptanceRefusal(403, "not_the_payer", "only the poster of the order (the client of the contract) shows the opening")
    agreement, verdicts = await acc.recorded(db, rail, ref, seq)
    agreed = (agreement or {}).get("agreement") or {}
    if agreed.get("kind") != KIND:
        raise acc.AcceptanceRefusal(409, "not_a_tolerance_test", "this work's agreed test is not a numeric tolerance test")
    from . import acceptance_recompute as rc
    current, no_form = rc.digest_or_problem(rail, row)
    if no_form:
        raise acc.AcceptanceRefusal(409, rc.NOT_CANONICAL, f"{no_form}, so no agreed test is checked on it")
    if current is None:
        raise acc.AcceptanceRefusal(409, "no_delivery", "nothing is delivered yet: the opening is shown after the delivery, and "
                                                        "stays hidden until then")
    params = agreed.get("params") or {}
    standing = acc.verdict_for(verdicts, current)
    if standing is not None:   # decided: the same answer again, never a second verdict
        return {"outcome": standing.get("outcome"), "verdict_digest": qr.digest_of(standing), "reason": standing.get("reason"),
                "already": True}
    if spent(params, verdicts):
        raise acc.AcceptanceRefusal(409, "opening_spent", SPENT_REASON)
    problems = await asyncio.to_thread(nt.opening_problems, params, opening)
    if problems:
        raise acc.AcceptanceRefusal(422, "opening_invalid", "; ".join(problems[:10]))
    outcome, reason, counts = await asyncio.to_thread(nt.outcome, params, opening, rc.deliverable_of(rail, row))
    out = await acc.record_registry_verdict(db, rail=rail, ref=ref, seq=seq, outcome=outcome,
                                            evidence_digest=params["opening_digest"], reason=reason)
    return {**out, "reason": reason, "counts": counts, "rung": nt.rung_of(params), "already": False}
