"""V0691 91-SC: the dates of work that was running when the network went off move by the time it was off. services/asleep calls
this inside its one transaction, before any sweep can act on a date.

What moves: the date of an awarded order; a round of changes, or the time a failed test left, on both rails, with the round's own
row; a running contract's deadline and the dates of its parts that are not handed in; the time an agent's payment that was taken
up has to be paid. Never past the end of a treaty the work stands under, and never back. What ends to protect somebody, or takes
nothing when it ends, keeps its date: tokens, permits, approvals, offers, open orders, holds.
"""
from __future__ import annotations

import datetime as dt
import logging
from dataclasses import dataclass
from typing import List, Optional, Tuple

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from . import hand_again, work_steps

logger = logging.getLogger(__name__)

PAYMENT, CONTRACT = "a2a_payment", "contract"


@dataclass(frozen=True)
class Moved:
    """One piece of work whose date moved: which, the date a person reads before and after, and its two sides."""
    rail: str                       # work_steps.ORDER, CONTRACT or PAYMENT
    ref: str
    title: str
    sides: Tuple[str, str]          # the payer's and the worker's DID
    before: dt.datetime
    after: dt.datetime
    capped: bool = False            # a treaty's end cut it short


def _later(old, off: dt.timedelta, end: Optional[dt.datetime]):
    """`old` moved by `off`, never past `end` and never back: (the new moment, whether the end cut it short)."""
    old = hand_again._aware(old)
    new = old + off
    if end is not None and new > end:
        return max(old, end), True
    return new, False


async def _orders(db: AsyncSession, from_at: dt.datetime, off: dt.timedelta) -> List[Moved]:
    from ..background_tasks.guild_order_reaper import lapse_days
    rows = (await db.execute(text(
        "SELECT id, title, status, deadline, again_until, again_by, poster_did, worker_did FROM guild_work_orders "
        "WHERE (status = 'awarded' AND dispute_id IS NULL AND deadline IS NOT NULL "
        "       AND deadline + make_interval(days => :lapse) > :from) "
        "   OR (status IN ('awarded', 'submitted') AND again_until > :from) "
        "ORDER BY id FOR UPDATE"), {"lapse": lapse_days(), "from": from_at})).mappings().all()
    moved: List[Moved] = []
    for r in rows:
        oid = r["id"]
        open_again = r["again_until"] is not None and hand_again._aware(r["again_until"]) > from_at
        # the order's own date: of work not handed in, and of a payer's open round, whose date it is. A failed test's time stands by itself
        own = r["deadline"] is not None and (r["status"] == "awarded" or (open_again and r["again_by"] == "payer"))
        end = await work_steps.treaty_end(db, work_steps.ORDER, oid, None)
        deadline, cut_date = _later(r["deadline"], off, end) if own else (r["deadline"], False)
        again, cut_again = _later(r["again_until"], off, end) if open_again else (r["again_until"], False)
        await db.execute(text("UPDATE guild_work_orders SET deadline = :d, again_until = :u WHERE id = :o"),
                         {"d": deadline, "u": again, "o": oid})
        if own:
            await work_steps._mirror(db, work_steps.ORDER, oid, "due_at = :until", {"until": deadline})
            await work_steps._mirror_date(db, work_steps.ORDER, oid, deadline)
        if open_again:
            await work_steps._mirror(db, work_steps.ORDER, oid, "again_until = :until", {"until": again})
            await db.execute(text(
                "UPDATE work_steps SET until = :u WHERE rail = :rail AND work = :o AND part = 0 AND answer IS NULL AND until > :from"),
                {"u": again, "rail": work_steps.ORDER, "o": oid, "from": from_at})
        before, after = (r["deadline"], deadline) if own else (r["again_until"], again)
        before, after, capped = hand_again._aware(before), hand_again._aware(after), cut_date or cut_again
        if after is not None and (after != before or capped):
            moved.append(Moved(work_steps.ORDER, oid, r["title"] or "", (r["poster_did"], r["worker_did"]), before, after, capped))
    return moved


async def _contracts(db: AsyncSession, from_at: dt.datetime, off: dt.timedelta) -> List[Moved]:
    from .deadline_grace import grace_hours
    grace = dt.timedelta(hours=grace_hours())
    # an order's mirror follows its order, above
    rows = (await db.execute(text(
        "SELECT c.id, c.title, c.deadline, c.client_did, c.provider_did FROM contracts c "
        "WHERE c.status IN ('agreed', 'in_progress') AND c.origin_surface <> 'guild' "
        "AND ((c.deadline IS NOT NULL AND c.deadline + make_interval(hours => :grace) > :from) "
        "     OR EXISTS (SELECT 1 FROM contract_milestones m WHERE m.contract_id = c.id "
        "                AND m.status IN ('pending', 'submitted') AND m.again_until > :from)) "
        "ORDER BY c.id FOR UPDATE OF c"), {"grace": grace_hours(), "from": from_at})).mappings().all()
    moved: List[Moved] = []
    for c in rows:
        cid = c["id"]
        running = c["deadline"] is not None and hand_again._aware(c["deadline"]) + grace > from_at
        parts = (await db.execute(text(
            "SELECT seq, status, due_at, again_until, again_by FROM contract_milestones "
            "WHERE contract_id = :c AND status IN ('pending', 'submitted') ORDER BY seq FOR UPDATE"), {"c": cid})).mappings().all()
        ends = {p["seq"]: await work_steps.treaty_end(db, work_steps.PART, cid, p["seq"]) for p in parts}
        end = min((e for e in ends.values() if e is not None), default=None)
        before = after = None
        capped = False
        if running:
            deadline, capped = _later(c["deadline"], off, end)
            await db.execute(text("UPDATE contracts SET deadline = :d, updated_at = now() WHERE id = :c"), {"d": deadline, "c": cid})
            before, after = hand_again._aware(c["deadline"]), deadline
        for p in parts:
            open_again = p["again_until"] is not None and hand_again._aware(p["again_until"]) > from_at
            own = p["due_at"] is not None and ((p["status"] == "pending" and running) or (open_again and p["again_by"] == "payer"))
            if not (own or open_again):
                continue
            due, cut_due = _later(p["due_at"], off, ends[p["seq"]]) if own else (p["due_at"], False)
            again, cut_again = _later(p["again_until"], off, ends[p["seq"]]) if open_again else (p["again_until"], False)
            await db.execute(text("UPDATE contract_milestones SET due_at = :d, again_until = :u WHERE contract_id = :c AND seq = :s"),
                             {"d": due, "u": again, "c": cid, "s": p["seq"]})
            if open_again:
                await db.execute(text(
                    "UPDATE work_steps SET until = :u WHERE rail = :rail AND work = :c AND part = :s AND answer IS NULL "
                    "AND until > :from"), {"u": again, "rail": work_steps.PART, "c": cid, "s": p["seq"], "from": from_at})
            capped = capped or cut_due or cut_again
            if before is None:          # a contract without a date of its own: the first date that moved speaks for it
                old, new = (p["due_at"], due) if own else (p["again_until"], again)
                before, after = hand_again._aware(old), hand_again._aware(new)
        if before is not None and (after != before or capped):
            moved.append(Moved(CONTRACT, cid, c["title"] or "", (c["client_did"], c["provider_did"]), before, after, capped))
    return moved


async def _payment_treaty_end(db: AsyncSession, token_id: str) -> Optional[dt.datetime]:
    """As work_steps.treaty_end, for a payment to another network: its treaty's end while it winds down. Nothing is dialled."""
    from ..models import CrossRootReservation as R
    from . import cross_root_reservations as crr
    from .treaty_acts import A2A
    row = (await db.execute(select(R).where(R.act == A2A, R.reference == token_id, R.state != "ended").limit(1))).scalars().first()
    if row is None:
        return None
    treaty, _ended = await crr.treaty_of(db, row, "", crr.utc_now())
    return hand_again._aware(treaty.get("until")) if treaty.get("until") else None


async def _payments(db: AsyncSession, from_at: dt.datetime, off: dt.timedelta) -> List[Moved]:
    """Payments an agent's service took up and nobody settled yet: their time to be paid (a promise nobody took up keeps its end)."""
    from ..models import A2APaymentAuthorization as T, A2APaymentStatus as S
    rows = (await db.execute(select(T.id, T.caller_did, T.target_agent_did, T.expires_at).where(
        T.status == S.CONSUMED.value, T.expires_at > from_at).order_by(T.id).with_for_update())).all()
    moved: List[Moved] = []
    for token_id, caller, target, ends in rows:
        until, capped = _later(ends, off, await _payment_treaty_end(db, token_id))
        await db.execute(update(T).where(T.id == token_id).values(expires_at=until).execution_options(synchronize_session=False))
        moved.append(Moved(PAYMENT, token_id, "", (caller, target), hand_again._aware(ends), until, capped))
    # V0691 91-PC: a claimed payment's date to be collected moves too, so the payer has its whole time to refuse
    claims = (await db.execute(select(T.id, T.caller_did, T.target_agent_did, T.collect_at).where(
        T.status == S.CLAIMED.value, T.collect_at > from_at).order_by(T.id).with_for_update())).all()
    for token_id, caller, target, due in claims:
        until, capped = _later(due, off, None)
        await db.execute(update(T).where(T.id == token_id).values(collect_at=until).execution_options(synchronize_session=False))
        moved.append(Moved(PAYMENT, token_id, "", (caller, target), hand_again._aware(due), until, capped))
    return moved


async def note(db: AsyncSession, moved: List[Moved], from_at: dt.datetime, until_at: dt.datetime) -> None:
    """The line in each moved work's own history, in the caller's transaction. A payment has no history."""
    from ..routers import guild
    from . import contract_settlement
    for m in moved:
        said = {"until": m.after.isoformat(), "before": m.before.isoformat(), "off_from": from_at.isoformat(),
                "off_until": until_at.isoformat(), **({"capped": True} if m.capped else {})}
        if m.rail == work_steps.ORDER:
            await guild._audit(db, m.ref, await guild._next_seq(db, m.ref), "dates_moved", "registry", said)
        elif m.rail == CONTRACT:
            await contract_settlement.audit(db, m.ref, await contract_settlement.next_seq(db, m.ref), "dates_moved", "registry", said)


async def shift(db: AsyncSession, from_at: dt.datetime, until_at: dt.datetime) -> List[Moved]:
    """Move the dates of work that was running at `from_at` by the time off, in the caller's transaction."""
    off = until_at - from_at
    return (await _orders(db, from_at, off)) + (await _contracts(db, from_at, off)) + (await _payments(db, from_at, off))
