"""89-LH: what a payment that passed the spend gate took, and how it is taken and given back.

For the payment that passes, the gate (security.enforce_agent_spend) takes: one count in each hour's window the payment falls in,
one row of the day's sum for the paying agent (and for the wallet's, where a hand pays from another's) where that policy bounds the
day, and the budget and one use of a presented permit and of every permit above it. A door commits this before it calls the ledger,
so that it stands whatever happens to the request. When the door then learns that nothing moved, it gives it back (give_back). When
that is not known, it stands.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, List, Optional, Tuple

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

# the day's sum is read over 24 hours; a row older than this is of no more use and goes when its agent's next one is written
_KEPT_HOURS = 48


@dataclass
class Taken:
    permit: Optional[Tuple[int, Decimal]] = None      # (the presented permit, the amount); its chain took the same
    day: List[int] = field(default_factory=list)       # rows of agent_spend_admitted
    windows: List[Tuple[str, int]] = field(default_factory=list)    # the hours' windows counted
    hour: str = ""                                                  # the clock hour they were counted in

    def __bool__(self) -> bool:
        return bool(self.permit or self.day or self.windows)


def to_row(taken: Optional[Taken]) -> Optional[dict]:
    """What was taken, for the list of the sends that are out (90-HS), so that whoever ends the send can give it back."""
    if not taken:
        return None
    return {"permit": [taken.permit[0], str(taken.permit[1])] if taken.permit else None, "day": list(taken.day),
            "windows": [list(w) for w in taken.windows], "hour": taken.hour}


def from_row(row: Optional[dict]) -> Optional[Taken]:
    if not row:
        return None
    permit = row.get("permit")
    return Taken(permit=(int(permit[0]), Decimal(str(permit[1]))) if permit else None, day=[int(i) for i in row.get("day") or []],
                 windows=[(str(w[0]), int(w[1])) for w in row.get("windows") or []], hour=str(row.get("hour") or ""))


def empty(taken: Optional[Taken]) -> None:
    """What was taken is held somewhere else now: this holder gives nothing back."""
    if taken is not None:
        taken.permit, taken.day, taken.windows = None, [], []


def both(first: Optional[Taken], then: Optional[Taken]) -> Optional[Taken]:
    """What two sends of one payment took, as one: a send that is made again because the first ended without a debit (89-NE) keeps what the
    first was counted with. The hours' counts of an hour that is over are left out."""
    if not first:
        return then
    if not then:
        return first
    hour = then.hour if then.windows else first.hour
    return Taken(permit=then.permit or first.permit, day=first.day + then.day,
                 windows=(first.windows if first.hour == hour else []) + then.windows, hour=hour)


async def give_back_within(db: AsyncSession, taken: Taken) -> None:
    """The permit's budget and use and the day's rows, inside the caller's transaction (the hours' counts are uncount's)."""
    from agentvault_registry.agent_delegation import give_back_permit
    if taken.permit:
        await give_back_permit(db, taken.permit[0], taken.permit[1])
    for row in taken.day:
        await db.execute(text("DELETE FROM agent_spend_admitted WHERE id = :i"), {"i": row})


async def uncount(taken: Taken) -> None:
    if taken.windows:
        from agentvault_registry.agent_authz import uncount_windows
        await uncount_windows(taken.windows, taken.hour)


def keep(request: Any, taken: Optional[Taken]) -> None:
    """Leave what was taken on the request, for the place that learns how the send ended."""
    state = getattr(request, "state", None)
    if state is not None:
        state.spend_taken = taken


def kept(request: Any) -> Optional[Taken]:
    return getattr(getattr(request, "state", None), "spend_taken", None)


def _amount(value: Any) -> Optional[Decimal]:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


async def day_used(db: AsyncSession, agent_did: str) -> Decimal:
    """What the agent committed itself to in the last 24 hours."""
    used = (await db.execute(text(
        "SELECT COALESCE(SUM(amount), 0) FROM agent_spend_admitted "
        "WHERE agent_did = :d AND admitted_at > now() - interval '24 hours'"), {"d": agent_did})).scalar()
    return Decimal(str(used or 0))


async def day_oldest(db: AsyncSession, agent_did: str) -> Optional[Tuple[Any, Decimal]]:
    """The oldest payment still counted in the agent's last 24 hours, (when, amount): what comes back first."""
    row = (await db.execute(text(
        "SELECT admitted_at, amount FROM agent_spend_admitted "
        "WHERE agent_did = :d AND admitted_at > now() - interval '24 hours' ORDER BY admitted_at, id LIMIT 1"),
        {"d": agent_did})).first()
    return None if row is None else (row[0], Decimal(str(row[1])))


async def take_day(db: AsyncSession, agent_dids: Iterable[str], amount: Any, *, refuse: bool,
                   own: Optional[str] = None) -> Tuple[List[int], Optional[str]]:
    """Count the payment into the day of each of these agents whose policy bounds the day: (the rows written, None), or ([...], why) when
    a day has no room for it (`refuse`). Each policy row is locked until the caller's transaction ends, in DID order, so two payments at
    once cannot both take the last of a day. It rides the caller's transaction; a refusal is undone by the caller's savepoint.

    `own` (V0691 91-GL): the agent that pays for itself; its day is the higher one where it earned it, read again here under the lock
    (services/limit_tests.limits_in_force). Every other agent's day is its lower one."""
    amt = _amount(amount)
    rows: List[int] = []
    if amt is None or amt <= 0:
        return rows, None
    for did in sorted(set(agent_dids)):
        locked = (await db.execute(text(
            "SELECT max_per_day, tested_max_per_day FROM agent_spend_policies WHERE agent_did = :d FOR NO KEY UPDATE"), {"d": did})).first()
        cap = locked[0] if locked is not None else None
        if cap is None:
            continue
        if did == own and locked[1] is not None:
            from agentvault_registry.services.limit_tests import limits_in_force
            cap = (await limits_in_force(db, did, True))["max_per_day"]
        await db.execute(text("DELETE FROM agent_spend_admitted WHERE agent_did = :d "
                              "AND admitted_at < now() - make_interval(hours => :h)"), {"d": did, "h": _KEPT_HOURS})
        if refuse:
            used = await day_used(db, did)
            if used + amt > Decimal(str(cap)):
                return rows, f"per_day_cap_exceeded:max={cap},used_24h={used}"
        rows.append(int((await db.execute(text(
            "INSERT INTO agent_spend_admitted (agent_did, amount, admitted_at) VALUES (:d, :a, clock_timestamp()) RETURNING id"),
            {"d": did, "a": amt})).scalar()))
    return rows, None


async def give_back(taken: Optional[Taken]) -> None:
    """Nothing moved: the permit's budget and use, the day's rows and the hours' counts go back, once, in a transaction of their own.
    The caller has committed or rolled back its own. Never raises: what cannot be given back stands, and is written to the log."""
    if not taken:
        return
    mine = Taken(permit=taken.permit, day=list(taken.day), windows=list(taken.windows), hour=taken.hour)
    empty(taken)
    if mine.permit or mine.day:
        try:
            from agentvault_registry.database import AsyncSessionLocal
            async with AsyncSessionLocal() as db:
                await give_back_within(db, mine)
                await db.commit()
        except Exception:  # noqa: BLE001  the strict side: it stays counted
            logger.error("[AGENT-RBAC] what a payment that moved nothing had taken could not be given back (permit %s, day rows %s)",
                         mine.permit, mine.day, exc_info=True)
    await uncount(mine)


async def give_back_if_nothing_moved(taken: Optional[Taken], error: BaseException) -> None:
    """For a door whose send is an escrow deposit: give back when the failure proves the ledger took nothing."""
    from agentvault_registry.services.payout_outcome import deposit_took_nothing
    if taken and deposit_took_nothing(error):
        await give_back(taken)


async def run_giving_back(attempt: Any, request: Any, run, *, moved_nothing, answer_moved_nothing=lambda _answer: False):
    """A transfer door's work under its attempt (inside services/idempotency/cache.run_kept): when it ends with a proof that nothing
    moved, what the gate took goes back. `moved_nothing(status, detail)` is the door's own reading of an error answer after the send;
    before the send everything proves it. A failure whose outcome is not known keeps what was taken."""
    from fastapi import HTTPException
    keep(request, None)     # one request can carry several payments (a batch): an earlier one's take is not this attempt's
    try:
        answer = await run()
    except HTTPException as exc:
        if not attempt.dispatched or moved_nothing(exc.status_code, exc.detail):
            await give_back(kept(request))
        raise
    except Exception:
        if not attempt.dispatched:
            await give_back(kept(request))
        raise
    if answer_moved_nothing(answer):
        await give_back(kept(request))
    return answer
