"""V0691 91-CH2 (DESIGN_91CH.md sections 7 and 14.4): what a ruling does to each part of a contract.

A dismissal takes the complaint away and nothing else: whoever rules lets the contract go on (the default) or ends it. Nobody is paid for a
part that was never begun. A ruling for a side ends the contract. This module says what happens to which part and reads what it needs for
that; services/contract_settlement moves the units."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Dict, List, Mapping, Optional, Sequence

from fastapi import HTTPException
from sqlalchemy import text

from .work_ways import amount_text

REJECTED, HANDED_IN, NEVER_BEGUN = "rejected", "handed_in", "never_begun"
PAID, BACK, IN_WORK = "paid", "back", "in_work"
WORKER, PAYER, STAYS = "worker", "payer", "stays"
# a new deadline a ruler names lies this far ahead
SHORTEST, LONGEST = dt.timedelta(hours=24), dt.timedelta(days=90)
# the steps of a contract's record that took it out of a dispute: the days of the next one count from the dispute after the last of them
LEFT_DISPUTE = ("ruled", "pay_after_all", "let_go")


def state_of(status: str) -> str:
    """What a part that is not paid and not ended is, for a ruling."""
    return {"rejected": REJECTED, "submitted": HANDED_IN}.get(status, NEVER_BEGUN)


def side_of(ruling: str, complainant_is_client: bool) -> Optional[str]:
    """For whom a ruling is: the payer, the worker, or nobody (a dismissal)."""
    if ruling == "DISMISSED":
        return None
    return PAYER if (ruling == "IN_FAVOR_OF_COMPLAINANT") == complainant_is_client else WORKER


def judged(parts: Sequence[Mapping[str, Any]], *, ruling: str, complainant_is_client: bool,
           goes_on: Optional[bool]) -> Dict[str, Any]:
    """{"goes_on", "parts": [{"seq", "title", "amount", "state", "goes", "becomes"}]} for the open parts of a contract. `goes_on` is asked
    only at a dismissal (default yes); for a ruling about a side it is None and the contract ends."""
    side = side_of(ruling, complainant_is_client)
    on = None if side is not None else goes_on is not False
    out: List[Dict[str, Any]] = []
    for p in parts:
        state = state_of(p["status"])
        if side == PAYER or (not on and state == NEVER_BEGUN):
            goes, becomes = PAYER, BACK
        elif on and state != REJECTED:
            goes, becomes = STAYS, HANDED_IN if state == HANDED_IN else IN_WORK
        else:
            goes, becomes = WORKER, PAID
        out.append({"seq": int(p["seq"]), "title": p["title"], "amount": amount_text(p["amount"]), "state": state, "goes": goes,
                    "becomes": becomes})
    return {"goes_on": on, "parts": out}


def total(parts: Sequence[Mapping[str, Any]], goes: str) -> Decimal:
    """What the judged parts that go this way amount to."""
    return sum((Decimal(p["amount"]) for p in parts if p["goes"] == goes), Decimal("0"))


def handed_in_total(parts: Sequence[Mapping[str, Any]]) -> Decimal:
    """What was rejected or handed in among these rows of parts: the base of a split by percent. What was never begun is not in it."""
    return sum((Decimal(str(p["amount"])) for p in parts if state_of(p["status"]) != NEVER_BEGUN), Decimal("0"))


async def open_parts(db: Any, cid: str) -> List[Dict[str, Any]]:
    """The parts of a contract that are not paid, not ended and not being paid."""
    rows = (await db.execute(text(
        "SELECT seq, title, amount, status, due_at FROM contract_milestones WHERE contract_id = :c "
        "AND status NOT IN ('released', 'cancelled', 'releasing') ORDER BY seq"), {"c": cid})).mappings().all()
    return [dict(r) for r in rows]


async def disputed_since(db: Any, cid: str) -> Optional[dt.datetime]:
    """When the dispute that stands began, from the contract's record."""
    return (await db.execute(text(
        "SELECT MIN(created_at) FROM contract_events WHERE contract_id = :c AND event_type = 'disputed' AND seq > COALESCE("
        "(SELECT MAX(seq) FROM contract_events WHERE contract_id = :c AND event_type = ANY(:left)), 0)"),
        {"c": cid, "left": list(LEFT_DISPUTE)})).scalar()


def _aware(when: Optional[dt.datetime]) -> Optional[dt.datetime]:
    return when if when is None or when.tzinfo else when.replace(tzinfo=dt.timezone.utc)


def named_until(until: Any, now: dt.datetime) -> Optional[dt.datetime]:
    """The new deadline a ruler names: a time with its zone, at least a day and at most 90 days ahead (422)."""
    if until is None:
        return None
    when = until
    if isinstance(until, str):
        try:
            when = dt.datetime.fromisoformat(until.strip().replace("Z", "+00:00"))
        except ValueError:
            raise HTTPException(422, detail="`until` is not a time. Write it as 2027-01-31T18:00:00Z.")
    if when.tzinfo is None:
        raise HTTPException(422, detail="`until` needs a zone: 2027-01-31T18:00:00Z, or with +01:00.")
    if not now + SHORTEST <= when <= now + LONGEST:
        raise HTTPException(422, detail="The new deadline lies at least one day and at most 90 days ahead.")
    return when


def moved(*, deadline: Optional[dt.datetime], rows: Sequence[Mapping[str, Any]], staying: Sequence[int], since: Optional[dt.datetime],
          now: dt.datetime, until: Optional[dt.datetime]) -> Dict[str, Any]:
    """The dates of a contract that goes on: the deadline and the date of every part that stays move by the days of the dispute. A deadline
    that has passed all the same asks for a new one (`needs_until`), which `until` gives. `dates`: [{"seq", "from", "to"}]."""
    cost = max(now - _aware(since), dt.timedelta(0)) if since is not None else dt.timedelta(0)
    deadline = _aware(deadline)
    to = deadline + cost if deadline is not None else None
    needs = to is not None and to <= now
    if deadline is not None and until is not None:
        to = until
    elif needs:
        to = None
    dates = []
    for r in rows:
        due = _aware(r.get("due_at"))
        if due is None or int(r["seq"]) not in staying:
            continue
        later = due + cost
        dates.append({"seq": int(r["seq"]), "from": due, "to": min(later, to) if to is not None else later})
    return {"needs_until": needs, "deadline": {"from": deadline, "to": to}, "dates": dates}


def shown(dates: Mapping[str, Any]) -> Dict[str, Any]:
    """The dates of `moved` as an answer carries them."""
    iso = lambda at: None if at is None else at.astimezone(dt.timezone.utc).isoformat()  # noqa: E731
    return {"needs_until": dates["needs_until"], "deadline": {k: iso(v) for k, v in dates["deadline"].items()},
            "dates": [{"seq": d["seq"], "from": iso(d["from"]), "to": iso(d["to"])} for d in dates["dates"]]}
