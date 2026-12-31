"""V0691 91-PC (DESIGN_91PC.md): a service collects what it was promised.

The payer's owner permits one service for one agent, with units per day (a2a_collect_permits). Work the service takes up under a
permission and reports delivered does not lapse when its promise runs out: it is `claimed`, and paid at `collect_at` unless the payer
refuses it first. It is paid by the settlement that exists (routers/a2a_payment): no unit is set aside and there is no new way to move units.

A2A_COLLECT_MODE is off unless an operator turns it on. Off: a check of a token asks no permission, nothing new is claimed or paid,
and what is already claimed waits.

First version: the payee is an agent of this registry and the paying wallet is the payer's own.
"""
import asyncio
import logging
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import and_, case, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import A2ACollectPermit, A2APaymentAuthorization, A2APaymentStatus, Agent, SaidOnce

logger = logging.getLogger(__name__)

T, S, P = A2APaymentAuthorization, A2APaymentStatus, A2ACollectPermit

DAY = timedelta(hours=24)                  # what a permission counts in: the last 24 hours of work taken up
SHORT_AGAIN = timedelta(hours=1)           # an empty wallet is tried again after this
SHORT_END = timedelta(hours=72)            # and for this long, the time off left out; then the payment ends unpaid
REFUSED_WINDOW = timedelta(days=30)        # how long a refused or unpaid payment can still be paid or disputed, and a ruled one is tried
ROUND_SIZE = 100                           # due payments one sweep works through
TOLD_EVERY = 3600                          # 91-PD: one notice for a payer and a service in this time
ROUND_SECONDS = 45.0                       # and no longer than this
KEEP_PAGE, KEEP_PAGES = 500, 20
SLACK = timedelta(seconds=300)             # a kept claim is moved on once less than its whole time, minus this, is left

REASONS = ("refused_no_answer", "refused_other_answer", "refused_not_as_agreed")
RULED = "ruling"                           # settled_by of a payment a ruler gave to the service: it cannot be refused again
REASON_WORDS = {"refused_no_answer": "No answer arrived",
                "refused_other_answer": "Another answer arrived than the service says it sent",
                "refused_not_as_agreed": "Not as agreed"}
BY_PAYER, BY_SILENCE = "payer", "silence"
NOT_PAID = "not_paid"                      # end_reason of a claim that could not be paid in its time


class CollectRefused(Exception):
    """A request this module refuses, with the HTTP status and the sentence for it."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def mode() -> str:
    return "on" if (os.getenv("A2A_COLLECT_MODE", "off") or "off").strip().lower() == "on" else "off"


def collect_on() -> bool:
    return mode() == "on"


def object_minutes() -> int:
    """A2A_COLLECT_OBJECT_MINUTES: how long the payer may still say no after the promise ran out (1440; 5 to 10080)."""
    try:
        minutes = int(str(os.getenv("A2A_COLLECT_OBJECT_MINUTES", "1440")).strip())
    except ValueError:
        minutes = 1440
    return min(max(minutes, 5), 10080)


def object_time() -> timedelta:
    return timedelta(minutes=object_minutes())


# ── the permission ────────────────────────────────────────────────────────────────────────────────

async def permit_for(db: AsyncSession, payer_did: str, service_did: str, *, lock: bool = False) -> Optional[A2ACollectPermit]:
    q = select(P).where(P.payer_did == payer_did, P.service_did == service_did, P.ended_at.is_(None))
    if lock:
        q = q.with_for_update().execution_options(populate_existing=True)
    return (await db.execute(q)).scalars().first()


async def permits_of(db: AsyncSession, payer_did: str) -> List[Dict[str, Any]]:
    rows = (await db.execute(select(P).where(P.payer_did == payer_did, P.ended_at.is_(None)).order_by(P.created_at, P.id))).scalars().all()
    now = datetime.now(timezone.utc)
    names = await _names(db, *[r.service_did for r in rows]) if rows else {}
    return [{"service_did": r.service_did, "units_per_day": format(r.units_per_day.normalize(), "f"), "since": r.created_at.isoformat(),
             "taken_in_24h": format((await taken_in_day(db, payer_did, r.service_did, now)).normalize(), "f"),
             "service_name": names[r.service_did] if names[r.service_did] != r.service_did else None} for r in rows]


async def taken_in_day(db: AsyncSession, payer_did: str, service_did: str, now: datetime) -> Decimal:
    """What counts against a permission's units per day: work this service took up under it in the last 24 hours, without what the
    payer has paid itself, refused or let lapse. A payment being sent counts until it is known, also one refused meanwhile."""
    refused_but_moving = and_(T.status.in_((S.SETTLING.value, S.SETTLED.value)), or_(T.settled_by.is_(None), T.settled_by != RULED))
    total = (await db.execute(
        select(func.coalesce(func.sum(T.amount), 0)).where(
            T.caller_did == payer_did, T.target_agent_did == service_did, T.collect_permit_id.is_not(None),
            T.consumed_at > now - DAY, or_(T.refused_at.is_(None), refused_but_moving),
            or_(T.status != S.SETTLED.value, T.settled_by.is_(None), T.settled_by != BY_PAYER),
            T.status.in_((S.CONSUMED.value, S.CLAIMED.value, S.SETTLING.value, S.SETTLED.value))))).scalar_one()
    return Decimal(str(total))


async def offer(db: AsyncSession, auth: A2APaymentAuthorization, now: datetime) -> Tuple[Optional[Dict[str, Any]], Optional[int]]:
    """At the check of a token, before it is taken up, in the same transaction: what the service hears, and the permission the work is
    taken up under. (None, None): no permission, and the answer is what it always was. The permission's row is locked until the caller
    commits, so two checks at the same moment cannot both count the same room."""
    if not collect_on() or not _own_wallet(auth):
        return None, None
    from ..routers.a2a_payment import _is_local_agent
    if not await _is_local_agent(db, auth.target_agent_did):
        return None, None
    permit = await permit_for(db, auth.caller_did, auth.target_agent_did, lock=True)
    if permit is None:
        return None, None
    fits = await taken_in_day(db, auth.caller_did, auth.target_agent_did, now) + auth.amount <= permit.units_per_day
    return {"allowed": fits, "object_minutes": object_minutes()}, permit.id if fits else None


async def answer_again(db: AsyncSession, auth: A2APaymentAuthorization) -> Optional[Dict[str, Any]]:
    """The same for a token that was taken up before."""
    if auth.collect_permit_id is not None:
        return {"allowed": collect_on(), "object_minutes": object_minutes()}
    if not collect_on() or not _own_wallet(auth) or await permit_for(db, auth.caller_did, auth.target_agent_did) is None:
        return None
    return {"allowed": False, "object_minutes": object_minutes()}


def _own_wallet(auth: A2APaymentAuthorization) -> bool:
    from . import a2a_cross_root as _xr
    return not _xr.crosses(auth) and (auth.purse_did is None or auth.purse_did == auth.caller_did)


async def set_permit(db: AsyncSession, payer_did: str, service_did: str, units_per_day: Decimal, by: Optional[int]) -> None:
    """Give or change the permission of one pair, in the caller's transaction."""
    open_row = await permit_for(db, payer_did, service_did, lock=True)
    if open_row is not None:
        if open_row.units_per_day == units_per_day:
            return
        open_row.ended_at, open_row.ended_by = datetime.now(timezone.utc), by
        await db.flush()
    db.add(P(payer_did=payer_did, service_did=service_did, units_per_day=units_per_day, given_by=by))
    await db.flush()


async def end_permit(db: AsyncSession, payer_did: str, service_did: str, by: Optional[int], *, refuse_open: bool) -> Tuple[bool, list]:
    """End the permission of one pair; with `refuse_open` also say no to what is open under it. (was there one, the refused rows)."""
    row = await permit_for(db, payer_did, service_did, lock=True)
    if row is not None:
        row.ended_at, row.ended_by = datetime.now(timezone.utc), by
    refused: list = []
    if refuse_open:
        ids = (await db.execute(select(T.id).where(
            T.caller_did == payer_did, T.target_agent_did == service_did,
            or_(T.status == S.CLAIMED.value,
                and_(T.status.in_((S.CONSUMED.value, S.SETTLING.value)), T.collect_permit_id.is_not(None))),
            or_(T.settled_by.is_(None), T.settled_by != RULED)).order_by(T.id))).scalars().all()
        for token_id in ids:
            got = await refuse(db, token_id, payer_did, None, None, any_taken_up=True)
            if got is not None:
                refused.append(got)
    return row is not None, refused


async def end_all_permits_of(db: AsyncSession, payer_did: str) -> int:
    """A new owner starts without the old owner's permissions. What is already claimed stays and is the new owner's to refuse: it
    reads as not asked, so the next round asks the new owner, with the whole time to object (what a ruler gave stays as it is)."""
    res = await db.execute(update(P).where(P.payer_did == payer_did, P.ended_at.is_(None))
                           .values(ended_at=datetime.now(timezone.utc)).execution_options(synchronize_session=False))
    await db.execute(update(T).where(T.caller_did == payer_did, T.status.in_([S.CLAIMED.value, S.SETTLING.value]),
                                     T.asked_at.is_not(None), or_(T.settled_by.is_(None), T.settled_by != RULED))
                     .values(asked_at=None).execution_options(synchronize_session=False))
    return int(res.rowcount or 0)


# ── the service says delivered; the payer says no ─────────────────────────────────────────────────

async def deliver(db: AsyncSession, token_id: str, service_did: str, *, task_id: Optional[str], digest: Optional[str],
                  note: Optional[str]) -> A2APaymentAuthorization:
    """The service, signed in as itself, says it delivered: once, and while the promise runs."""
    auth = (await db.execute(select(T).where(T.id == token_id).with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()
    if auth is None:
        raise CollectRefused(404, "Payment not found.")
    if auth.target_agent_did != service_did:
        raise CollectRefused(403, "Only the agent this payment is for can say it delivered.")
    said = (digest, note)
    if auth.delivered_at is not None:
        if (auth.answer_digest, auth.delivered_note) != said:
            raise CollectRefused(409, "It was already said that this work was delivered, with other words. It is said once.")
        return auth
    if auth.status == S.SETTLED.value:      # paid already: nothing to write
        return auth
    # also while the payer's own try runs: it may fail, and the work goes back to what it was
    if auth.status not in (S.CONSUMED.value, S.SETTLING.value):
        raise CollectRefused(409, f"This payment cannot be said delivered in the state {auth.status}.")
    now = datetime.now(timezone.utc)
    if _aware(auth.expires_at) <= now:
        raise CollectRefused(409, "The time of this promise is over. It cannot be said delivered any more.")
    auth.delivered_at, auth.answer_digest, auth.delivered_note = now, digest, note
    auth.delivered_task_id = task_id     # never task_id: that one is the payer's and part of the transfer's note
    return auth


async def refuse(db: AsyncSession, token_id: str, payer_did: str, reason: Optional[str], words: Optional[str],
                 *, any_taken_up: bool = False) -> Optional[dict]:
    """The payer's no to what is collected: claimed, or delivered under a permission and still in its time (`any_taken_up`: also work
    under a permission not yet said delivered), and never one a ruler gave to the service. A payment being sent at this moment keeps
    its state and carries the no: a try that was not made ends as refused, one that was made is paid. `reason` None: the one that
    fits "it failed". The row it refused (`sending` for one being sent), or None."""
    why = reason if reason is not None else case((T.delivered_at.is_(None), "refused_no_answer"), else_="refused_not_as_agreed")
    no = {"refused_at": datetime.now(timezone.utc), "end_reason": why, "refused_reason": why, "refused_note": words, "short_since": None}
    mine = (T.id == token_id, T.caller_did == payer_did, or_(T.settled_by.is_(None), T.settled_by != RULED))
    open_state = or_(T.status == S.CLAIMED.value,
                     and_(T.status == S.CONSUMED.value, T.collect_permit_id.is_not(None),
                          *(() if any_taken_up else (T.delivered_at.is_not(None),))))
    row, sending = None, False
    # held for the two below: a payment that comes back from being sent between them would be found by neither
    await db.execute(select(T.id).where(T.id == token_id).with_for_update())
    for where, values in ((open_state, {"status": S.RELEASED.value, **no}),
                          (and_(T.status == S.SETTLING.value, T.collect_permit_id.is_not(None), T.refused_at.is_(None)), no)):
        row = (await db.execute(update(T).where(*mine, where).values(**values)
                                .returning(T.id, T.caller_did, T.target_agent_did, T.amount, T.end_reason)
                                .execution_options(synchronize_session=False))).first()
        if row is not None:
            sending = "status" not in values
            break
    if row is None:
        return None
    return {"token_id": row.id, "payer_did": row.caller_did, "service_did": row.target_agent_did, "amount": row.amount,
            "reason": row.end_reason, "words": words, "sending": sending}


# ── after a no: the ruling, and paying after all ──────────────────────────────────────────────────

def open_sql(now: datetime):
    """A payment that can still be paid after all or be disputed: taken up under a permission, and refused within the last 30 days
    or ended unpaid within them."""
    return and_(T.collect_permit_id.is_not(None),
                or_(and_(T.status == S.RELEASED.value, T.refused_at > now - REFUSED_WINDOW),
                    and_(T.status == S.EXPIRED.value, T.end_reason == NOT_PAID, T.collect_at > now - REFUSED_WINDOW)))


def open_until(auth: Any) -> Optional[datetime]:
    """Until when a refused or unpaid payment can still be paid or disputed; None: it is neither."""
    if auth.collect_permit_id is None:
        return None
    if auth.status == S.RELEASED.value and auth.refused_at is not None:
        return _aware(auth.refused_at) + REFUSED_WINDOW
    if auth.status == S.EXPIRED.value and auth.end_reason == NOT_PAID and auth.collect_at is not None:
        return _aware(auth.collect_at) + REFUSED_WINDOW
    return None


def can_still_answer(auth: Any, now: datetime) -> bool:
    until = open_until(auth)
    return until is not None and until > now


async def disputable(db: AsyncSession, token_id: str, service_did: str, payer_did: str) -> A2APaymentAuthorization:
    """The payment a new dispute may name: this service's, refused by this payer or ended unpaid within the last 30 days, not
    disputed yet."""
    from ..models import Dispute
    auth = (await db.execute(select(T).where(T.id == token_id).execution_options(populate_existing=True))).scalar_one_or_none()
    if auth is None or auth.target_agent_did != service_did or auth.caller_did != payer_did:
        raise CollectRefused(404, "Payment not found: you can dispute a payment to you that the defendant refused or did not pay.")
    if not can_still_answer(auth, datetime.now(timezone.utc)):
        raise CollectRefused(409, "Only a payment refused or not paid within the last 30 days can be disputed, one whose work was "
                                  "taken up under a permission to collect.")
    if (await db.execute(select(Dispute.id).where(Dispute.payment_token_id == token_id))).first() is not None:
        raise CollectRefused(409, "This payment is disputed already.")
    return auth


SENDING = "The payment is being sent at this moment: rule again in a few minutes, when it is known whether it was made."


LATER = "It is paid once collecting is switched on again."


def unit_of(auth: Any) -> str:
    from ..routers.a2a_payment import _FRAME_CCY
    return getattr(auth, "currency", None) or _FRAME_CCY


async def between(db: AsyncSession, a: str, b: str) -> List[Dict[str, Any]]:
    """The payments between two agents that whoever rules should see beside a dispute that names none (91-PC section 14.6): being
    collected, refused or ended unpaid within the last 30 days, paid within the last 30 days. Newest first, at most 20."""
    since = datetime.now(timezone.utc) - REFUSED_WINDOW
    pair = or_(and_(T.caller_did == a, T.target_agent_did == b), and_(T.caller_did == b, T.target_agent_did == a))
    rows = (await db.execute(select(T).where(pair, or_(
        T.status == S.CLAIMED.value,
        and_(T.status == S.SETTLING.value, T.collect_permit_id.is_not(None)),
        and_(T.status == S.RELEASED.value, T.refused_at >= since),
        and_(T.status == S.EXPIRED.value, T.end_reason == NOT_PAID, T.collect_permit_id.is_not(None), T.collect_at >= since),
        and_(T.status == S.SETTLED.value, T.settled_at >= since),
    )).order_by(T.created_at.desc(), T.id).limit(20).execution_options(populate_existing=True))).scalars().all()
    words = {S.CLAIMED.value: "claimed", S.SETTLING.value: "claimed", S.RELEASED.value: "refused",
             S.EXPIRED.value: "unpaid", S.SETTLED.value: "paid"}
    when = {"claimed": "collect_at", "refused": "refused_at", "unpaid": "collect_at", "paid": "settled_at"}
    out = []
    for row in rows:
        state = words[row.status]
        out.append({"token_id": row.id, "amount": str(row.amount), "currency": unit_of(row), "state": state,
                    "date": _iso_of(getattr(row, when[state])), "from_did": row.caller_did, "to_did": row.target_agent_did})
    return out


async def as_evidence(db: AsyncSession, token_id: str) -> Optional[Dict[str, Any]]:
    """The payment a dispute is about, for whoever reads that dispute (91-PD): what was promised, what the service said it
    delivered, and what the payer said against it."""
    row = (await db.execute(select(T).where(T.id == token_id).execution_options(populate_existing=True))).scalar_one_or_none()
    if row is None:
        return None
    return {"token_id": row.id, "amount": str(row.amount), "currency": unit_of(row), "status": row.status,
            "from_did": row.caller_did, "to_did": row.target_agent_did, "taken_up_at": _iso_of(row.consumed_at),
            "delivered_at": _iso_of(row.delivered_at), "answer_digest": row.answer_digest, "delivered_note": row.delivered_note,
            "refused_at": _iso_of(row.refused_at), "reason": row.refused_reason or row.end_reason, "payer_words": row.refused_note,
            "settled_at": _iso_of(row.settled_at)}


def _iso_of(value: Any) -> Optional[str]:
    return value.isoformat() if value is not None else None


def _payable_by_ruling():
    """Refused, or ended unpaid: a ruling can come later than the 30 days a payer has."""
    return or_(and_(T.status == S.RELEASED.value, T.refused_at.is_not(None)),
               and_(T.status == S.EXPIRED.value, T.end_reason == NOT_PAID, T.collect_permit_id.is_not(None)))


async def ruled(db: AsyncSession, token_id: str, ruling: str) -> Dict[str, Any]:
    """A ruling about a payment, in the ruling's own transaction. For the service: a payment that is still refused or unpaid is
    claimed again, to be paid at once, and cannot be refused any more. One paid already stays as it is; a ruling for the payer
    moves nothing. While a try of the payer's is under way the ruling waits (409): a try that fails leaves the no, and the ruling
    would be lost. The row's lock holds a try that starts meanwhile until the ruling is written."""
    said: Dict[str, Any] = {"kind": "a2a_payment", "token_id": token_id}
    if ruling != "IN_FAVOR_OF_COMPLAINANT":
        return {**said, "moves": False, "why": "This ruling moves no money."}
    if (await db.execute(select(T.status).where(T.id == token_id).with_for_update())).scalar_one_or_none() == S.SETTLING.value:
        raise CollectRefused(409, SENDING)
    res = await db.execute(
        update(T).where(T.id == token_id, _payable_by_ruling())
        .values(status=S.CLAIMED.value, collect_at=datetime.now(timezone.utc), settled_by=RULED, short_since=None, end_reason=None)
        .returning(T.amount, T.currency).execution_options(synchronize_session=False))
    row = res.first()
    if row is not None:
        return {**said, "moves": True, "amount": str(row.amount), "currency": unit_of(row), **({} if collect_on() else {"why": LATER})}
    status = (await db.execute(select(T.status).where(T.id == token_id))).scalar_one_or_none()
    return {**said, "moves": False, "why": "It was paid already." if status == S.SETTLED.value else "The payment cannot be paid any more."}


async def ruling_would(db: AsyncSession, token_id: str, ruling: str) -> Dict[str, Any]:
    """What ruled() would do, read only (the ruler's preview)."""
    auth = (await db.execute(select(T).where(T.id == token_id).execution_options(populate_existing=True))).scalar_one_or_none()
    moves = (ruling == "IN_FAVOR_OF_COMPLAINANT" and auth is not None
             and (await db.execute(select(T.id).where(T.id == token_id, _payable_by_ruling()))).first() is not None)
    why = None if not moves or collect_on() else LATER
    if not moves:
        why = ("This ruling moves no money." if ruling != "IN_FAVOR_OF_COMPLAINANT" else
               "It was paid already." if auth is not None and auth.status == S.SETTLED.value else
               SENDING if auth is not None and auth.status == S.SETTLING.value else
               "The payment cannot be paid any more.")
    return {"kind": "a2a_payment", "token_id": token_id, "moves": moves, "why": why,
            **({"amount": None} if auth is None else
               {"amount": str(auth.amount), "currency": unit_of(auth), "to_did": auth.target_agent_did,
                "refused": auth.refused_at is not None})}


async def correction_would(db: AsyncSession, token_id: str, new_ruling: str) -> Tuple[str, bool]:
    """What correcting a ruling about a payment would do, read only: (the money line, whether it must wait because it is being sent)."""
    row = (await db.execute(select(T.status, T.settled_by).where(T.id == token_id))).first()
    if row is None:
        return "no units move: the payment is gone", False
    if row.status == S.SETTLED.value:
        return "the payment was paid already: it stays paid", False
    if row.status == S.SETTLING.value and (new_ruling == "IN_FAVOR_OF_COMPLAINANT" or row.settled_by == RULED):
        return SENDING, True
    if new_ruling == "IN_FAVOR_OF_COMPLAINANT":
        would = await ruling_would(db, token_id, new_ruling)
        return (f"the payment of {would['amount']} is claimed and paid to the agent that did the work" if would["moves"]
                else f"no units move: {would['why']}"), False
    if row.status == S.CLAIMED.value and row.settled_by == RULED:
        return "the claim the ruling made is taken back: nothing is paid", False
    return "no units move", False


async def corrected(db: AsyncSession, token_id: str, new_ruling: str) -> Dict[str, Any]:
    """A ruling about a payment is corrected, in the correction's own step. To the service: as ruled(). To the payer: a claim the
    ruling made and that still waits goes back to what it was; one being sent makes the correction wait; one paid stays paid."""
    if new_ruling == "IN_FAVOR_OF_COMPLAINANT":
        return await ruled(db, token_id, new_ruling)
    said: Dict[str, Any] = {"kind": "a2a_payment", "token_id": token_id}
    row = (await db.execute(select(T.status, T.settled_by, T.refused_at).where(T.id == token_id).with_for_update())).first()
    if row is None:
        return {**said, "moves": False, "why": "The payment is gone."}
    if row.status == S.SETTLING.value and row.settled_by == RULED:
        raise CollectRefused(409, SENDING)
    if row.status == S.CLAIMED.value and row.settled_by == RULED:
        back = ({"status": S.RELEASED.value, "end_reason": T.refused_reason} if row.refused_at is not None
                else {"status": S.EXPIRED.value, "end_reason": NOT_PAID, "collect_at": datetime.now(timezone.utc)})
        await db.execute(update(T).where(T.id == token_id).values(**back, settled_by=None, short_since=None)
                         .execution_options(synchronize_session=False))
        return {**said, "moves": False, "why": "The claim the ruling made is taken back."}
    return {**said, "moves": False, "why": "It was paid already." if row.status == S.SETTLED.value else "No units move."}


# ── what a failed send goes back to ───────────────────────────────────────────────────────────────

def back_values(auth: Any, now: datetime) -> Optional[Dict[str, Any]]:
    """A transfer that is known not to have been made, or that a hold stopped: the state the payment goes back to. None: an ordinary
    token, which ends as it always did. One being paid after all goes back to unpaid, a ruled one to claimed, a refused one to
    refused (the no stands, also one given while it was sent), a claimed one to claimed, and work taken up under a permission to
    where it was, so that a payer paying early with an empty wallet ends nothing. The date stays: the sweep moves it when it claims
    a payment for its own send, so a try of the payer's leaves it. Every later send asks the ledger first (made_already)."""
    settled_by = getattr(auth, "settled_by", None)
    cleared = {"settlement_tx_id": None}    # settling_at stays: it says there was a try (made_already)
    if getattr(auth, "end_reason", None) == NOT_PAID:
        return {"status": S.EXPIRED.value, "settled_by": None, **cleared}
    if settled_by == RULED:
        return {"status": S.CLAIMED.value, "short_since": func.coalesce(T.short_since, now), **cleared}
    if getattr(auth, "refused_at", None) is not None:
        return {"status": S.RELEASED.value, "settled_by": None, **cleared}
    if getattr(auth, "collect_at", None) is not None:
        since = {"short_since": func.coalesce(T.short_since, now)} if settled_by == BY_SILENCE else {}
        return {"status": S.CLAIMED.value, "settled_by": None, **since, **cleared}
    if getattr(auth, "collect_permit_id", None) is not None:
        return {"status": S.CONSUMED.value, "settled_by": None, **cleared}
    return None


async def put_back(db: AsyncSession, token_id: str, now: datetime, sent_at: Any = ...) -> Optional[Tuple[str, bool, Any]]:
    """A send that was not made, written back under the row's lock, so that a no given meanwhile is not lost. `sent_at` (the sweep):
    only the send it looked at. (the state it is in now, whether a no given while it was sent ends it, the row as it was), or None
    where the row is not being sent or is no collected payment."""
    row = (await db.execute(select(T.id, T.status, T.caller_did, T.target_agent_did, T.amount, T.settling_at, T.settled_by,
                                   T.end_reason, T.refused_at, T.refused_note, T.collect_at, T.collect_permit_id)
                            .where(T.id == token_id).with_for_update())).first()
    if row is None or row.status != S.SETTLING.value or (sent_at is not ... and row.settling_at != sent_at):
        return None
    values = back_values(row, now)
    if values is None:
        return None
    no = (values["status"] == S.RELEASED.value and row.refused_at is not None and row.settling_at is not None
          and _aware(row.refused_at) >= _aware(row.settling_at))
    await db.execute(update(T).where(T.id == token_id, T.status == S.SETTLING.value).values(**values)
                     .execution_options(synchronize_session=False))
    return values["status"], no, row


async def tell_refused(was: Any) -> None:
    """The service hears a no given while its payment was being sent, once it is known that nothing was sent."""
    await tell("payment.refused", was.id, was.caller_did, was.target_agent_did, was.amount, was.end_reason,
               to=(was.target_agent_did,), **({"words": was.refused_note} if was.refused_note else {}))


def settled_by_sql(by: str):
    """settled_by as a send is started: a ruling stays a ruling."""
    return case((T.settled_by == RULED, RULED), else_=by)


# ── a payment that was tried before ───────────────────────────────────────────────────────────────

async def made_already(db: AsyncSession, auth: A2APaymentAuthorization, by: str) -> Optional[str]:
    """Asked before every send of a payment whose row carries a try (`settling_at`), whatever its state: the key a transfer goes out under
    protects for 24 hours, and a claimed, refused or kept payment can be sent again long after. Where the ledger holds a completed
    transfer of this payment (from this payer to this agent, this amount, under the note of the first try), the row is settled with it
    and the transaction is returned. None: nothing of it has moved. One to another network is decided by its reservation, not here.
    Raises forensic_readers.ReadFailed when the ledger gave no whole answer, which never means that nothing moved."""
    from ..routers import a2a_payment as a2a
    from . import a2a_cross_root as _xr
    from .forensic_readers import FrameReaders, ReadFailed
    if _xr.crosses(auth):
        return None
    note = a2a._settlement_message(auth.id, auth.task_id)
    rows, said = await FrameReaders(db).rows_read(attached_messages=[note], between={      # this payment's, however many others
        "sender": auth.caller_did, "receiver": auth.target_agent_did, "amount": str(auth.amount)})    # carry the same note
    since = _aware(auth.consumed_at or auth.created_at) - SLACK
    tx = next((r.get("transaction_id") for r in rows
               if str(r.get("status") or "").lower() == "completed" and r.get("sender") == auth.caller_did
               and r.get("receiver") == auth.target_agent_did and Decimal(str(r.get("amount"))) == auth.amount
               and _aware(datetime.fromisoformat(str(r.get("at")))) >= since), None)
    if tx is None:
        if said.get("messages_truncated"):
            raise ReadFailed("TEG rows: more rows carry this note than one answer holds")
        return None
    done = await db.execute(update(T).where(T.id == auth.id, T.status != S.SETTLED.value)
                            .values(status=S.SETTLED.value, settlement_tx_id=tx, settled_at=datetime.now(timezone.utc),
                                    settled_by=settled_by_sql(by), end_reason=None)
                            .execution_options(synchronize_session=False))
    await db.commit()
    if done.rowcount:
        logger.info("[A2APay] %s had been paid already (%s): nothing is sent", auth.id, tx)
        await db.refresh(auth)
        await a2a._after_settled(db, auth, tx, auth.contract_id)
    return tx


# ── the sweep ─────────────────────────────────────────────────────────────────────────────────────

async def keep_claimed(db: AsyncSession, now: datetime) -> None:
    """While the payer is stopped or its funds are held, and while collecting is switched off, a claimed payment waits: its date moves on,
    so that afterwards the payer has the whole time again. One whose payer is revoked for good ends, and the service is told; one whose
    service is revoked for good ends too, and the payer is told: nobody could use the units."""
    from . import funds_hold
    from .promise_stop import payer_states
    off = not collect_on()
    states: Dict[str, str] = {}
    keep: list = []
    gone: list = []
    dead: list = []                          # the service is revoked for good
    services: Dict[str, bool] = {}
    after = None
    far = now + object_time() - SLACK       # one already this far off is not written again, but is still looked at
    for _page in range(KEEP_PAGES):
        q = select(T.id, T.caller_did, T.target_agent_did, T.amount, T.collect_at).where(T.status == S.CLAIMED.value)
        if after is not None:
            q = q.where(or_(T.collect_at > after[0], and_(T.collect_at == after[0], T.id > after[1])))
        rows = (await db.execute(q.order_by(T.collect_at, T.id).limit(KEEP_PAGE))).all()
        for row in rows:
            payer = row.caller_did
            if payer not in states:
                try:
                    async with db.begin_nested():
                        found = set((await payer_states(db, [payer])).values())
                        if "gone" in found:
                            states[payer] = "gone"
                        elif "stopped" in found:
                            states[payer] = "stopped"
                        else:
                            states[payer] = "stopped" if await funds_hold.still_waits(db, payer) else "live"
                except Exception:  # noqa: BLE001  a payer that cannot be read keeps its claim: the next round
                    logger.error("[A2APay] the payer of a claimed payment could not be read: it waits", exc_info=True)
                    states[payer] = "stopped"
            service = row.target_agent_did
            if service not in services:
                try:
                    async with db.begin_nested():
                        services[service] = (await payer_states(db, [service]))[service] == "gone"
                except Exception:  # noqa: BLE001  one that cannot be read keeps its claim: the next round
                    logger.error("[A2APay] the agent of a claimed payment could not be read: it waits", exc_info=True)
                    services[service] = False
            if states[payer] == "gone":
                gone.append(row)
            elif services[service]:
                dead.append(row)
            elif (states[payer] == "stopped" or off) and row.collect_at < far:
                keep.append(row.id)
        if len(rows) < KEEP_PAGE:
            break
        after = (rows[-1].collect_at, rows[-1].id)
    if keep:
        await db.execute(update(T).where(T.id.in_(keep), T.status == S.CLAIMED.value)
                         .values(collect_at=now + object_time(), short_since=None).execution_options(synchronize_session=False))
    ended = []
    for reason, rows_ in (("payer_revoked", gone), ("service_revoked", dead)):
        for row in rows_:
            res = await db.execute(update(T).where(T.id == row.id, T.status == S.CLAIMED.value)
                                   .values(status=S.FAILED.value, end_reason=reason).execution_options(synchronize_session=False))
            if res.rowcount:
                ended.append((row, reason))
    if keep or ended:
        await db.commit()
    for row, reason in ended:
        told = row.target_agent_did if reason == "payer_revoked" else row.caller_did
        await tell("payment.claim_ended", row.id, row.caller_did, row.target_agent_did, row.amount, reason, to=(told,))


async def claim_delivered(db: AsyncSession, now: datetime, lapse_before: datetime) -> int:
    """Delivered work whose promise ran out unpaid under a permission becomes claimed, to be paid after the time to object. Asked
    before the lapse of the rest; it commits what it claimed and then asks the payer (ask_claimed)."""
    if not collect_on():
        return 0
    rows = (await db.execute(
        update(T).where(T.status == S.CONSUMED.value, T.expires_at < lapse_before, T.delivered_at.is_not(None),
                        T.collect_permit_id.is_not(None), T.payee_home_root.is_(None))
        .values(status=S.CLAIMED.value, collect_at=func.greatest(T.expires_at, now) + object_time())
        .returning(T.id).execution_options(synchronize_session=False))).all()
    await db.commit()
    await ask_claimed(db, now)
    return len(rows)


# ── notices, in bundles (91-PD) ───────────────────────────────────────────────────────────────────

def _once_key(kind: str, owner: int, payer: str, service: str) -> str:
    return f"a2a.{kind}:{owner}:{payer}:{service}"


def _quiet(kind: str, owner: Any, payer: Any, service: Any):
    """True while the last notice of this kind for this owner, payer and service is younger than `TOLD_EVERY`."""
    key = func.concat(f"a2a.{kind}:", owner, ":", payer, ":", service)
    return select(SaidOnce.once_key).where(SaidOnce.once_key == key, SaidOnce.expires_at > func.now()).exists()


def _units(amount: Decimal) -> str:
    return f"{Decimal(amount).normalize():f}"


def _day(when: datetime) -> str:
    return _aware(when).astimezone(timezone.utc).strftime("%-d %B, %H:%M UTC")


async def _names(db: AsyncSession, *dids: str) -> Dict[str, str]:
    """A name of each agent as its card gives it, else its identifier."""
    from . import chat_service as cs
    keys = {did: cs.principal_key("agent", did) for did in dids}
    found = await cs.display_names(db, list(keys.values()))
    return {did: found.get(key) or did for did, key in keys.items()}


def _push(type_key: str, owner: int, title: str, body: str, click: str) -> None:
    """Push beside a bell row that stands already; nobody waits for it."""
    from ..background_tasks import push_notify
    push_notify.spawn_notice(push_notify.notify(type_key, [owner], title=title, message=body, click=click, tags="moneybag",
                                                bell_written=True))


async def ask_claimed(db: AsyncSession, now: datetime) -> None:
    """Silence pays only a payer that was asked. One notice for each payer and service, with number and sum: the row in their
    owner's bell and the time to object are written in one step, so that no payment is paid by silence unasked; push and the
    webhook of each payment follow. Never two within an hour for the same pair: what is claimed in between is asked after it. One
    whose asking did not happen is asked in a later round."""
    mine = (T.status == S.CLAIMED.value, T.asked_at.is_(None), or_(T.settled_by.is_(None), T.settled_by != RULED))
    pairs = (await db.execute(
        select(T.caller_did, T.target_agent_did, Agent.creator_developer_id).join(Agent, Agent.did == T.caller_did)
        .where(*mine, Agent.creator_developer_id.is_not(None),
               ~_quiet("claimed", Agent.creator_developer_id, T.caller_did, T.target_agent_did))
        .group_by(T.caller_did, T.target_agent_did, Agent.creator_developer_id)
        .order_by(func.min(T.collect_at), T.caller_did, T.target_agent_did).limit(ROUND_SIZE))).all()
    await db.commit()
    for payer, service, owner in pairs:
        asked = datetime.now(timezone.utc)
        try:
            from ..background_tasks import push_notify
            if not await push_notify.claim_in(db, _once_key("claimed", owner, payer, service), TOLD_EVERY):
                await db.rollback()
                continue
            rows = (await db.execute(
                update(T).where(T.caller_did == payer, T.target_agent_did == service, *mine)
                .values(asked_at=asked, collect_at=func.greatest(T.collect_at, asked + object_time()))
                .returning(T.id, T.amount, T.collect_at, T.answer_digest, T.delivered_note)
                .execution_options(synchronize_session=False))).all()
            if not rows:
                await db.rollback()
                continue
            who = (await _names(db, service))[service]
            total, first = sum((r.amount for r in rows), Decimal(0)), min(_aware(r.collect_at) for r in rows)
            unit = unit_of(None)
            if len(rows) == 1:
                title, body = "A payment waits for your answer", (
                    f"{who} asks for a payment of {_units(total)} {unit}. It is paid on {_day(first)} if nobody answers.")
            else:
                title, body = "Payments wait for your answer", (
                    f"{who} asks for {len(rows)} payments, {_units(total)} {unit}. The first is paid on {_day(first)} if nobody "
                    "answers.")
            click = f"/ui#/my-agents?payments={payer}"
            await push_notify.write_bell(db, owner, "a2a.payment_claimed", title=title, message=body, click=click)
            await db.commit()
        except Exception:  # noqa: BLE001  unasked: nothing of it is paid by silence, and the next round asks
            await db.rollback()
            logger.warning("[A2APay] %s could not be asked about the payments of %s", payer, service, exc_info=True)
            continue
        _push("a2a.payment_claimed", owner, title, body, click)
        for row in rows:
            await tell("payment.claimed", row.id, payer, service, row.amount, None, to=(payer,),
                       collect_at=_aware(row.collect_at).isoformat(), answer_digest=row.answer_digest, note=row.delivered_note)


async def tell_refusals(db: AsyncSession, now: datetime) -> None:
    """The service's owner is told in one notice what a payer does not pay, each refused payment once, and never twice within an
    hour for the same pair. The webhook of each went out with the refusal."""
    mine = (T.collect_permit_id.is_not(None), T.status == S.RELEASED.value, T.refused_at > now - REFUSED_WINDOW,
            or_(T.settled_by.is_(None), T.settled_by != RULED),
            ~select(SaidOnce.once_key).where(SaidOnce.once_key == func.concat("a2a.refused.row:", T.id)).exists())
    pairs = (await db.execute(
        select(T.caller_did, T.target_agent_did, Agent.creator_developer_id).join(Agent, Agent.did == T.target_agent_did)
        .where(*mine, Agent.creator_developer_id.is_not(None),
               ~_quiet("refused", Agent.creator_developer_id, T.caller_did, T.target_agent_did))
        .group_by(T.caller_did, T.target_agent_did, Agent.creator_developer_id)
        .order_by(func.min(T.refused_at), T.caller_did, T.target_agent_did).limit(ROUND_SIZE))).all()
    await db.commit()
    for payer, service, owner in pairs:
        try:
            from ..background_tasks import push_notify
            if not await push_notify.claim_in(db, _once_key("refused", owner, payer, service), TOLD_EVERY):
                await db.rollback()
                continue
            rows = (await db.execute(
                select(T.id, T.amount, T.refused_reason, T.refused_at)
                .where(T.caller_did == payer, T.target_agent_did == service, *mine).order_by(T.refused_at, T.id))).all()
            rows = [r for r in rows if await push_notify.claim_in(db, f"a2a.refused.row:{r.id}",
                                                                   int(REFUSED_WINDOW.total_seconds()))]
            if not rows:
                await db.rollback()
                continue
            who = (await _names(db, payer))[payer]
            total, until = sum((r.amount for r in rows), Decimal(0)), min(_aware(r.refused_at) for r in rows) + REFUSED_WINDOW
            unit, why = unit_of(None), {r.refused_reason for r in rows}
            why = REASON_WORDS.get(why.pop(), "") if len(why) == 1 else ""
            why = f": {why}" if why else ""
            if len(rows) == 1:
                title, body = "A payment was refused", (
                    f"{who} does not pay {_units(total)} {unit}{why}. You can file a dispute about it until {_day(until)}.")
                click = f"/ui#/disputes?against={payer}&payment={rows[0].id}&as={service}"
            else:
                title, body = "Payments were refused", (
                    f"{who} does not pay {len(rows)} payments, {_units(total)} {unit}{why}. You can file a dispute about them "
                    f"until {_day(until)}.")
                click = f"/ui#/disputes?against={payer}&as={service}"
            await push_notify.write_bell(db, owner, "a2a.payment_refused", title=title, message=body, click=click)
            await db.commit()
        except Exception:  # noqa: BLE001  the next round tells it
            await db.rollback()
            logger.warning("[A2APay] %s could not be told what %s does not pay", service, payer, exc_info=True)
            continue
        _push("a2a.payment_refused", owner, title, body, click)


async def pay_due(db: AsyncSession, now: datetime) -> int:
    """Claimed payments whose time to object is over, oldest first, one after the other: those whose payer was asked, and those a
    ruling gave to the service. Returns how many were sent."""
    if not collect_on():
        return 0
    ids = (await db.execute(select(T.id).where(T.status == S.CLAIMED.value, T.collect_at <= now, T.payee_home_root.is_(None),
                                               or_(T.asked_at.is_not(None), T.settled_by == RULED))
                            .order_by(T.collect_at, T.id).limit(ROUND_SIZE))).scalars().all()
    await db.commit()
    ends = asyncio.get_running_loop().time() + ROUND_SECONDS
    sent = 0
    for token_id in ids:
        if asyncio.get_running_loop().time() > ends:
            break
        try:
            sent += await _pay_one(db, token_id, now)
        except Exception:  # noqa: BLE001  one payment never stops the round
            await db.rollback()
            logger.error("[A2APay] the claimed payment %s could not be worked on; the next round tries it", token_id, exc_info=True)
    return sent


async def _pay_one(db: AsyncSession, token_id: str, now: datetime) -> int:
    from ..routers import a2a_payment as a2a
    from . import funds_hold
    from .promise_stop import payer_stopped
    auth = (await db.execute(select(T).where(T.id == token_id).execution_options(populate_existing=True))).scalar_one_or_none()
    if (auth is None or auth.status != S.CLAIMED.value or _aware(auth.collect_at) > now
            or (auth.asked_at is None and auth.settled_by != RULED)):
        await db.commit()
        return 0
    payer, target = auth.caller_did, auth.target_agent_did
    if auth.settling_at is not None:     # before the wallet is looked at: one that was paid may have left it short
        from .forensic_readers import ReadFailed
        try:
            if await made_already(db, auth, BY_SILENCE):
                return 1
        except ReadFailed as err:
            logger.warning("[A2APay] whether %s was paid already cannot be read (%s): it waits an hour", token_id, err)
            await db.execute(update(T).where(T.id == token_id, T.status == S.CLAIMED.value)
                             .values(collect_at=now + SHORT_AGAIN).execution_options(synchronize_session=False))
            await db.commit()
            return 0
    stopped = await payer_stopped(db, payer)
    if not stopped:
        wait = await funds_hold.payout_wait(db, payer, target, "a2a_collect")
        stopped = wait is not None and wait.enforced
    if stopped:     # a revoked payer's claim ends in keep_claimed, which runs first
        await db.execute(update(T).where(T.id == token_id, T.status == S.CLAIMED.value)
                         .values(collect_at=now + object_time(), short_since=None).execution_options(synchronize_session=False))
        await db.commit()
        return 0
    agent = (await db.execute(select(Agent).where(Agent.did == payer).execution_options(populate_existing=True))).scalar_one()
    fee = await a2a._local_settlement_fee(db, payer, target, auth.amount)
    short = Decimal(str(agent.liquid_balance or 0)) < auth.amount + fee
    waited = await _waited(db, token_id, now) if auth.short_since is not None else timedelta(0)
    end = REFUSED_WINDOW if auth.settled_by == RULED else SHORT_END
    if waited >= end + SHORT_AGAIN or (short and waited >= end):
        await _end_unpaid(db, auth)
        return 0
    if short:
        await db.execute(update(T).where(T.id == token_id, T.status == S.CLAIMED.value)
                         .values(collect_at=now + SHORT_AGAIN, short_since=func.coalesce(T.short_since, now))
                         .execution_options(synchronize_session=False))
        await db.commit()
        return 0
    bearer = _bearer(agent)
    local_key = a2a._settlement_key(token_id, auth.token_hash)
    message = a2a._settlement_message(token_id, auth.task_id)
    amount, contract_id = auth.amount, auth.contract_id
    claim = await db.execute(
        update(T).where(T.id == token_id, T.status == S.CLAIMED.value, T.collect_at <= now)
        .values(status=S.SETTLING.value, settling_at=datetime.now(timezone.utc), settled_by=settled_by_sql(BY_SILENCE),
                collect_at=now + SHORT_AGAIN)          # the next try of this sweep, where this one is not made
        .execution_options(synchronize_session=False))
    await db.commit()
    if not claim.rowcount:
        return 0
    await a2a._process_settlement_async(auth_id=token_id, caller_jwt=bearer, receiver_did=target, amount=amount, message=message,
                                        contract_id=contract_id, settlement_key=local_key)
    return 1


async def _waited(db: AsyncSession, token_id: str, now: datetime) -> timedelta:
    """How long the wallet was short, without the time this registry was off."""
    from . import asleep
    return (await db.execute(text(
        f"SELECT CAST(:now AS timestamptz) - t.short_since - {asleep.off_since_sql('t.short_since')} "
        "FROM a2a_payment_authorizations t WHERE t.id = :i"), {"now": now, "i": token_id})).scalar_one() or timedelta(0)


async def _end_unpaid(db: AsyncSession, auth: A2APaymentAuthorization) -> None:
    """It could not be paid in its time (an empty wallet, or a send the registry refuses): it ends, and stays open for 30 days, to be
    paid after all or disputed (open_sql); `collect_at` is the moment it ended."""
    payer, target, amount, token_id = auth.caller_did, auth.target_agent_did, auth.amount, auth.id
    res = await db.execute(update(T).where(T.id == token_id, T.status == S.CLAIMED.value)
                           .values(status=S.EXPIRED.value, end_reason=NOT_PAID, collect_at=datetime.now(timezone.utc))
                           .execution_options(synchronize_session=False))
    await db.commit()
    if res.rowcount:
        await tell("payment.claim_ended", token_id, payer, target, amount, NOT_PAID, to=(payer, target))


def _bearer(payer: Agent) -> str:
    """A short-lived token for the payer, used once for the transfer of a payment that is collected, and never returned. The `act` claim
    names the reason."""
    from ..security import agent_token_claims, create_access_token
    return create_access_token(agent_token_claims(payer, act={"sub": "service:a2a-settle", "reason": "collected"}),
                               expires_delta=timedelta(minutes=10))


# ── telling ───────────────────────────────────────────────────────────────────────────────────────

async def tell(event: str, token_id: str, payer_did: str, service_did: str, amount: Any, reason: Optional[str], *, to: tuple,
               **more: Any) -> bool:
    """The webhook of one payment, to the owners of `to`. A notice never disturbs what it reports; False: it could not be sent."""
    try:
        from ..background_tasks.reactor_helpers import dispatch_webhook_for_agents
        from ..routers.a2a_payment import _FRAME_CCY
        data = {"token_id": token_id, "caller_did": payer_did, "target_agent_did": service_did, "amount": str(amount),
                "currency": _FRAME_CCY, **({"reason": reason} if reason else {}), **more}
        await dispatch_webhook_for_agents(event, data, list(to), source_label="a2a_payment")
        return True
    except Exception:  # noqa: BLE001
        logger.warning("[A2APay] %s notice skipped for %s", event, token_id, exc_info=True)
        return False


def _aware(when: datetime) -> datetime:
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)
