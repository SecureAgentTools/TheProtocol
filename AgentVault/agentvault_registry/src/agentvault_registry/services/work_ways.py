"""V0691 91-CH2: what each side of a work can do at this moment, for orders and contracts.

One rule for the reads and for the routes: a read carries `ways` made here, and a route refuses what is not in it, so no page
offers a button that the registry would refuse. Pure: the caller gathers the facts under the work's lock. The pages test
against services/work/ways.cases.json in the console, which tests/test_ways_cases_91ch2.py makes from this function.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Dict, Optional, Tuple

ORDER, CONTRACT = "order", "contract"
SPLIT = "split"
DATE = "date"       # a later date: the worker asks, the payer's signature makes it hold
TERMS = "terms"     # 91-CH3: a contract's parts, sums and deadline anew, which both sides sign (services/contract_change)
COURIER_STEP = "ways"      # the word a registry says under contract-courier's `steps`: it carries these acts for its agents
PROPOSALS_STEP = "proposals"      # and this one: it shows its agent a proposal and carries the answer
TERMS_STEP = "terms"      # and this one: it shows its agent a change of terms
FROM_HOME = (COURIER_STEP, PROPOSALS_STEP, TERMS_STEP)      # what a registry takes that calls these acts, or whose agent's proposal is signed

# the status words in which a work holds units for a step between the two sides; a contract that pays or ends shows none
_OPEN = {ORDER: ("awarded", "submitted", "disputed"), CONTRACT: ("agreed", "in_progress", "disputed")}
_IN_WORK = ("awarded", "pending")
_DELIVERED = ("submitted", "rejected")
# who the dispute protects, so who may let it go: the payer at its own rejection or complaint and at a missed date, the worker at
# its own complaint and where the payer stayed silent
_PROTECTED = {"payer": "payer", "clock_deadline": "payer", "worker": "worker", "clock_silence": "worker"}


@dataclass(frozen=True)
class Facts:
    rail: str                             # ORDER or CONTRACT
    status: str                           # the work's status word
    part_status: str                      # the status word of the part at hand; an order's is its own
    held: Any                             # what is still held for the whole work
    seq: Optional[int] = None             # the part at hand; an order names none
    delivery: Optional[int] = None        # the delivery that stands, None where nothing was handed in
    amount: Any = None                    # what the part at hand pays
    disputed_by: Optional[str] = None     # payer, worker, clock_deadline or clock_silence
    test_failed: bool = False             # the agreed test refused the delivery that stands, and this registry holds to it
    date_passed: bool = False             # the date that counts for this act has passed
    later_parts: bool = False             # a contract part follows the one at hand
    let_go_used: bool = False             # this delivery was let go once already
    can_date: bool = False                # a date of the work can still be extended (work_steps.time_runs)
    payer_stopped: bool = False           # the payer cannot commit units at the moment
    elsewhere: Optional[str] = None       # 'payer' or 'worker': the side that is on another registry
    elsewhere_steps: Tuple[str, ...] = () # what that registry says it takes (contract-courier's `steps`)
    older: bool = False                   # a contract of the older kind, whose terms are not changed


def amount_text(value: Any) -> str:
    """Amounts travel as text with a point and no exponent: 35, 0.5, 0.00000001."""
    text = format(Decimal(str(value)), "f")
    return (text.rstrip("0").rstrip(".") if "." in text else text) or "0"


def may_split(side: dict) -> bool:
    """Whether a side's ways offer a split. Proposing alone does not say so: an order in work takes a later date and no split."""
    return SPLIT in ((side.get("propose") or {}).get("kinds") or ())


def nothing() -> Dict[str, Dict[str, Any]]:
    """The ways of a work that offers none."""
    return {"payer": {}, "worker": {}}


def ways(f: Facts) -> Dict[str, Dict[str, Any]]:
    """{"payer": {...}, "worker": {...}}: the acts that are open to each side. A key that is missing is refused."""
    payer: Dict[str, Any] = {}
    worker: Dict[str, Any] = {}
    out = {"payer": payer, "worker": worker}
    held = Decimal(str(f.held or 0))
    if f.status not in _OPEN.get(f.rail, ()) or f.part_status == "releasing" or held <= 0:
        return out
    disputed = f.status == "disputed"
    in_work = not disputed and f.part_status in _IN_WORK
    delivered = f.delivery is not None and f.part_status in _DELIVERED

    if disputed or in_work:
        worker["give_back"] = {"amount": amount_text(held)}
    if disputed:
        if delivered and not f.test_failed and not f.payer_stopped:
            payer["pay"] = {**({"seq": f.seq} if f.seq is not None else {}), "delivery": f.delivery,
                            "amount": amount_text(f.amount if f.amount is not None else held),
                            "needs_until": bool(f.rail == CONTRACT and f.later_parts and f.date_passed)}
        protected = _PROTECTED.get(f.disputed_by or "")
        # a rejection inside the worker's own dispute: both have complained, so letting go would undo the other side's: open to neither
        if protected == "worker" and f.part_status == "rejected":
            protected = None
        if protected and not f.let_go_used:
            # only the payer names a new date: a later one would cost the payer, so the worker never sets it (DESIGN_91CH.md section 6)
            out[protected]["let_go"] = {"needs_until": bool(protected == "payer" and (f.date_passed or f.disputed_by == "clock_deadline"))}
    # an order in work takes no split: nothing was delivered, and its worker can give it back
    if f.rail == CONTRACT or not in_work:
        offer = {"kinds": [SPLIT], "held": amount_text(held)}
        worker["propose"] = offer
        if not f.payer_stopped:
            payer["propose"] = dict(offer)
    if f.can_date and not disputed:      # in a dispute the date is named with the way out of it
        offer = worker.get("propose") or {"kinds": [], "held": amount_text(held)}
        worker["propose"] = {**offer, "kinds": [*offer["kinds"], DATE]}
    if f.rail == CONTRACT and f.status in ("agreed", "in_progress") and not f.older:
        for side in (payer, worker):
            if "propose" in side:
                side["propose"] = {**side["propose"], "kinds": [*side["propose"]["kinds"], TERMS]}

    if f.elsewhere:
        # another registry that does not name a step cannot show it to its side or carry it back
        if "proposals" not in f.elsewhere_steps:
            payer.pop("propose", None)
            worker.pop("propose", None)
        elif TERMS_STEP not in f.elsewhere_steps:
            for side in (payer, worker):
                if "propose" in side:
                    side["propose"] = {**side["propose"], "kinds": [k for k in side["propose"]["kinds"] if k != TERMS]}
        if "ways" not in f.elsewhere_steps:
            out[f.elsewhere].pop("let_go", None)
            if f.rail == ORDER and f.elsewhere == "worker":
                worker.pop("give_back", None)
    return out
