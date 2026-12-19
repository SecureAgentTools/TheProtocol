"""V0686 86-TX: an A2A payment to a payee homed on a frame of a partner root (treaty_acts.A2A, switch TREATY_A2A_MODE).

Such a payment settles as a currency swap out of that frame's FX reserve (routers/teg_integration._partner_fx_send), inside the cap its
ledger gives this frame. An authorization holds no units, so what the payee works for is the room: authorize takes a reservation on the
payee's home ledger first (services/cross_root_reservations) and issues no token without one. From then on:

  verify        answers for the reservation and the treaty too. A payment that can no longer be made is `valid: false` with the reason, and the
                token stays as it is. While the treaty winds down it is still valid, and the answer says until when. The first verify leaves
                the payer at least VERIFIED_SECONDS to settle;
  settle        asks first whether the reservation can be paid from now, and whether the treaty still runs, so the payer reads why not and keeps
                its token. The settlement names its reservation, and the money routes pay it from that or not at all;
  the row       decides what became of a settlement (after_attempt), whoever learned it: `paid` settles the token; a swap that moved nothing
                gives the token back, and it can be settled again while its reservation stands, for VERIFIED_SECONDS at least; once that has
                ended the token is `failed`, so both sides read that a new authorization is needed. A swap whose outcome is not known leaves
                the token `settling`: a payer that reads `failed` may pay a second time. A settlement that stopped before its swap began left
                no swap on the row (never_ran): nothing moved;
  the sweep     (background_tasks/a2a_payment_expiry, every minute) brings tokens and reservations together again after anything that stopped
                in between (reconcile), and gives back the room of a payment that was released, expired or settled.

THE SWITCH: `on` starts such payments, `closing` pays the ones authorized before, `off` leaves those where they are: a token nobody verified
yet does not verify and ends at its time; a verified one waits, and does not end while its reservation is kept.

A payment to any other payee takes none of these steps: `crosses` is False for its token, and authorize asks one question more, answered
without a read while this registry holds no partner's frame.
"""
from __future__ import annotations

import datetime as _dt
import logging
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Dict, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import and_, case, func, or_, select, update

from . import cross_root_reservations as _crr, treaty_acts
from .treaty_acts import A2A

logger = logging.getLogger(__name__)

VERIFIED_SECONDS = 300                    # what the first verify leaves the payer to settle, and a settlement that moved nothing
AGAIN_SECONDS = 3600                      # what a verified token gets while the switch is off: the longest a token lives
SWEEP_SECONDS = 180                       # three sweeps: a kept token never lapses between two of them
PAGE_ROWS = 500

SETTLED_, BACK, WAITS, LEFT = "settled", "back", "waits", "left"


def _models():
    from ..models import A2APaymentAuthorization, A2APaymentStatus
    return A2APaymentAuthorization, A2APaymentStatus


def crosses(auth: Any) -> bool:
    """Is this token a payment to a payee homed on a frame of a partner root?"""
    return bool(getattr(auth, "payee_home_root", None))


def commitment(token_id: str) -> Dict[str, str]:
    """What the settlement of a token names: the promise it pays (cross_root_reservations.TransferCommitment)."""
    return {"act": A2A, "reference": token_id}


# -- authorize -------------------------------------------------------------------------------------------------------------------------

async def payee_refusal(db: Any, did: str) -> Tuple[Optional[str], Optional[str]]:
    """(the partner's frame `did` is homed on, why no payment to it may start now), or (None, None) for every other payee. Nothing is dialled and
    nothing is counted: a preview may ask it."""
    partner_td = await _crr.partner_frame_of(db, did)
    if not partner_td:
        return None, None
    return partner_td, await _crr.may_start_refusal(db, A2A, did, partner_td)


async def admit(db: Any, did: str) -> Optional[str]:
    """Authorize's question about the payee when it is homed on a frame of a partner root: the act's switch and the treaty, in place of its bond
    (reputation_bond.cross_root_escrow). Returns that frame, or None for every other payee, whose bond is asked as before."""
    partner_td, why = await payee_refusal(db, did)
    if why:
        raise HTTPException(status_code=403, detail=f"{why}. Nothing was authorized.")
    if partner_td:
        from . import reputation_bond
        reputation_bond.cross_root_escrow("a2a_payee")
    return partner_td


@dataclass(frozen=True)
class Promised:
    """What a token keeps of its reservation: its own columns, and what its event says about it."""
    reservation_id: str
    columns: Dict[str, Any]
    facts: Dict[str, Any]


async def promise(db: Any, partner_td: Optional[str], *, payee_did: str, purse_did: str, amount: Decimal, caller_did: str) -> Optional[Promised]:
    """Keep room for the payment on the payee's home ledger, under the id its token will have; None for a payee that is not on a partner's frame.
    Refused, nothing is authorized (HTTPException)."""
    if not partner_td:
        return None
    token_id = str(uuid.uuid4())
    kept = await _crr.reserve(db, act=A2A, reference=token_id, payee_did=payee_did, wallet_did=purse_did, amount=amount, actor_did=caller_did)
    return Promised(
        reservation_id=kept.id,
        columns={"id": token_id, "currency": kept.currency, "payee_home_root": kept.partner_root, "cross_root": dict(kept.cross_root)},
        facts={"currency": kept.currency, "cross_root": dict(kept.cross_root), "reservation_id": kept.id})


async def open_reservation(db: Any, promised: Promised) -> None:
    """The reservation opens in the token's own transaction (the caller commits)."""
    await _crr.open_in(db, promised.reservation_id)


# -- verify ----------------------------------------------------------------------------------------------------------------------------

async def verify(db: Any, auth: Any, now: _dt.datetime) -> Tuple[Optional[str], Optional[Dict[str, Optional[str]]]]:
    """(why the payment can not be made now, None), with the token as it was; or (None, how the treaty stands), with the token consumed."""
    from ..routers import teg_integration as ti
    T, S = _models()
    if await settle_from_row(db, auth.id):   # it was paid, and its token did not say so yet
        await db.refresh(auth)
        return f"Token status: {auth.status}", None
    row = await _crr.newest(db, A2A, auth.id)
    if row is None or row.state != _crr.OPEN:
        return "This payment can no longer be made: " + (
            (row.reason if row is not None else None) or "no room is kept for it on the payee's network"), None
    try:
        frame = await ti._partner_frame(db, receiver_did=auth.target_agent_did, partner_td=row.partner_frame, actor_did=auth.caller_did, kept=row)
        if auth.status == S.AUTHORIZED.value:   # one that was verified before is owed: the switch does not take it back
            _crr.assert_served(row, frame.treaty_state)
    except HTTPException as exc:
        return _crr.why_of(exc.detail), None
    treaty, ended = await _treaty(db, row, frame.treaty_state, now)
    if ended:
        return _past_the_end(row, treaty), None
    if auth.status == S.AUTHORIZED.value:
        ends = max(_crr.aware(auth.expires_at), now + _dt.timedelta(seconds=VERIFIED_SECONDS))
        await db.execute(update(T).where(T.id == auth.id, T.status == S.AUTHORIZED.value)
                         .values(status=S.CONSUMED.value, consumed_at=now, expires_at=ends).execution_options(synchronize_session=False))
        await db.commit()
        await db.refresh(auth)
        if auth.status != S.CONSUMED.value:   # its payer released or settled it in between
            return f"Token status: {auth.status}", None
    return None, treaty


def _past_the_end(row: Any, treaty: Dict[str, Optional[str]]) -> str:
    return f"This payment can no longer be made: the treaty with {row.partner_root} ended at {treaty['until']}"


async def _treaty(db: Any, row: Any, treaty_state: str, now: _dt.datetime) -> Tuple[Dict[str, Optional[str]], bool]:
    """({state: active | draining, until}, has that end passed). A treaty winds down when either side ends it: this side's end is its own
    record's, the other side's is what its ledger said last. The earlier one counts."""
    from ..models import CrossRootLedger
    from . import federation_licence as fl, partner_treaty
    ends, winding = [], treaty_state == fl.TREATY_DRAINING
    if winding:
        opt_in = (await fl.newest_opt_ins(db)).get(fl.normalize_trust_domain(row.partner_root))
        ends.append(partner_treaty.sunset_at(opt_in) if opt_in is not None else None)
    theirs = await db.get(CrossRootLedger, row.partner_frame, populate_existing=True)
    if theirs is not None and theirs.treaty_state == _crr.TREATY_WINDING_DOWN:
        winding = True
        ends.append(theirs.treaty_until)
    known = sorted(e for e in map(_crr.aware, ends) if e is not None)
    if not winding:
        return {"state": "active", "until": None}, False
    return {"state": "draining", "until": _crr.iso(known[0]) if known else None}, bool(known and known[0] <= now)


# -- settle ----------------------------------------------------------------------------------------------------------------------------

async def before_settle(db: Any, auth: Any, purse_did: str) -> None:
    """Can the payment be made from its reservation now? Asked before the settle claims the token: refused (HTTPException), the payer reads why,
    the token stays as it is, and the partners page shows what it waits for."""
    from ..routers import teg_integration as ti
    frame_td = ti._did_issuer_td(auth.target_agent_did)
    kept = await _crr.paying_from(A2A, auth.id, payee_did=auth.target_agent_did, wallet_did=purse_did, amount=Decimal(str(auth.amount)),
                                  partner_frame=frame_td)
    try:
        frame = await ti._partner_frame(db, receiver_did=auth.target_agent_did, partner_td=frame_td, actor_did=auth.caller_did, kept=kept)
        _crr.assert_served(kept, frame.treaty_state)
        treaty, ended = await _treaty(db, kept, frame.treaty_state, _crr.utc_now())
        if ended:
            raise HTTPException(status_code=409, detail=f"{_past_the_end(kept, treaty)} {_crr.NO_FUNDS_MOVED}")
    except HTTPException as exc:
        await _crr.note_refusal(kept.id, exc.detail)
        raise
    await _crr.settling(kept.id)


async def settle_from_row(db: Any, token_id: str) -> bool:
    """Settle a token whose reservation reads paid, in whatever state it was left. False when its reservation does not."""
    row = await _crr.newest(db, A2A, token_id)
    if row is None or row.state != _crr.ENDED or row.reason != _crr.PAID:
        return False
    await _settled(db, token_id, reservation_id=row.id, swap_id=row.swap_id or row.id, transaction_id=row.transaction_id)
    return True


async def _settled(db: Any, token_id: str, *, reservation_id: Optional[str], swap_id: str, transaction_id: Optional[str]) -> bool:
    """Write the token's payment on it. Whoever writes it also gives the receipt on the ledger and does what every settled token owes
    (routers/a2a_payment._after_settled), once. False when it was settled before."""
    from ..event_emitter import emit_or_report, get_event_emitter
    from ..routers import a2a_payment as _a2a
    T, S = _models()
    done = await db.execute(update(T).where(T.id == token_id, T.status != S.SETTLED.value).values(
        status=S.SETTLED.value, settlement_tx_id=swap_id, settled_at=_crr.utc_now(), fx_route_id=swap_id, fx_transaction_id=transaction_id)
        .execution_options(synchronize_session=False))
    await db.commit()
    if done.rowcount != 1:
        return False
    auth = await db.get(T, token_id, populate_existing=True)
    logger.info("[A2APay] %s settled across roots by swap %s (reservation %s)", token_id, swap_id, reservation_id)
    await emit_or_report(
        get_event_emitter(), where="a2a-payment.settled", event_type="A2APaymentSettled", aggregate_id=auth.caller_did,
        data={"token_id": auth.id, "caller_did": auth.caller_did, "target_agent_did": auth.target_agent_did, "amount": str(auth.amount),
              "currency": auth.currency, "contract_id": auth.contract_id, "cross_root": auth.cross_root, "reservation_id": reservation_id,
              "fx_route_id": swap_id, "fx_transaction_id": transaction_id},
        idempotency_key=f"a2a-settled-{auth.id}")
    await _a2a._after_settled(db, auth, swap_id, auth.contract_id)
    return True


async def after_attempt(db: Any, token_id: str, *, paid: bool = False, tx_id: Optional[str] = None, since: Optional[_dt.datetime] = None) -> str:
    """Write down what became of a settlement, by its reservation: `settled`; `back` (nothing moved: _put_back); `waits` (a swap whose outcome is
    not known: the token stays settling); `left` (another act decided the token meanwhile). `paid`: the transfer answered that it completed,
    which counts when the row could not be put away. `since` (the sweep, which did not run the settlement): one that began after it may not have
    come to its swap yet, and waits."""
    if await settle_from_row(db, token_id):
        return SETTLED_
    row = await _crr.newest(db, A2A, token_id)
    swap_id = row.swap_id if row is not None else None
    if paid:
        await _settled(db, token_id, reservation_id=row.id if row is not None else None, swap_id=swap_id or tx_id or token_id, transaction_id=None)
        return SETTLED_
    if swap_id:
        logger.warning("[A2APay] %s stays settling: the outcome of swap %s is not known", token_id, swap_id)
        return WAITS
    began = _crr.aware(row.swap_at) if row is not None else None
    if since is not None and began is not None and began > since:
        return WAITS
    over = row is None or row.state == _crr.ENDED
    return BACK if await _put_back(db, token_id, why=row.last_refusal if row is not None else None, over=over) else LEFT


async def never_ran(db: Any, token_id: str, *, scope: str, key: str, callers: Tuple[str, ...], bodies: Tuple[dict, ...]) -> bool:
    """A settlement whose process stopped before its swap began: its reservation names no swap, and the request that claimed the transfer's key
    runs no more. That key is given back, so its payer can settle again. False while it runs, or where nobody can tell."""
    from .idempotency.cache import give_back_stopped
    row = await _crr.newest(db, A2A, token_id)
    if row is not None and row.swap_id:
        return False
    return await give_back_stopped(scope, key, callers, bodies)


async def _put_back(db: Any, token_id: str, *, why: Optional[str], over: bool) -> bool:
    """Give a settling token back as the settle found it (consumed once verified, else authorized): nothing moved, or its units came back. Its
    payer asked in time, so it leaves VERIFIED_SECONDS at least to settle again. `over`: its reservation has ended, so nothing can pay it any
    more, and it is failed."""
    from ..routers import a2a_payment as _a2a
    T, S = _models()
    values = {"status": S.FAILED.value} if over else {
        "status": case((T.consumed_at.is_not(None), S.CONSUMED.value), else_=S.AUTHORIZED.value),
        "expires_at": func.greatest(T.expires_at, _crr.utc_now() + _dt.timedelta(seconds=VERIFIED_SECONDS))}
    done = await db.execute(update(T).where(T.id == token_id, T.status == S.SETTLING.value).values(**values)
                            .execution_options(synchronize_session=False))
    await db.commit()
    if done.rowcount != 1:
        return False
    auth = await db.get(T, token_id, populate_existing=True)
    logger.warning("[A2APay] the settlement of %s moved nothing (now %s): %s", token_id, auth.status, (why or "no reason kept")[:300])
    _a2a.count_settlement("failed" if over else "back")
    await _a2a._notify_payer("payment.settlement_failed", auth, None)
    return True


# -- release ---------------------------------------------------------------------------------------------------------------------------

async def release(db: Any, auth: Any) -> None:
    """Release an authorized token and end its reservation, in the caller's transaction. A settle that took the token in between wins."""
    T, S = _models()
    done = await db.execute(update(T).where(T.id == auth.id, T.status == S.AUTHORIZED.value).values(status=S.RELEASED.value)
                            .execution_options(synchronize_session=False))
    if done.rowcount != 1:
        await db.refresh(auth)
        raise HTTPException(status_code=409, detail=f"Cannot release token in status: {auth.status}")
    await given_up(db, auth.id)


async def given_up(db: Any, token_id: str) -> None:
    """End the reservation of a payment its payer gave up, in the caller's transaction. The other ledger hears it within a minute (reconcile)."""
    await _crr.give_up(db, A2A, token_id, "the payment was released")


# -- the sweep -------------------------------------------------------------------------------------------------------------------------

async def keep_while_off(db: Any, now: _dt.datetime) -> int:
    """While the switch is `off` a verified token waits with its reservation: its end moves on, as it does under a funds hold. The caller commits."""
    if treaty_acts.mode(A2A) != treaty_acts.OFF:
        return 0
    T, S = _models()
    ending = (T.status == S.CONSUMED.value, T.payee_home_root.is_not(None), T.expires_at < now + _dt.timedelta(seconds=SWEEP_SECONDS))
    if (await db.execute(select(T.id).where(*ending).limit(1))).first() is None:
        return 0
    R = _crr.model()
    kept = select(R.id).where(R.act == A2A, R.reference == T.id, R.state == _crr.OPEN).exists()
    done = await db.execute(update(T).where(*ending, kept).values(expires_at=now + _dt.timedelta(seconds=AGAIN_SECONDS))
                            .execution_options(synchronize_session=False))
    return int(done.rowcount or 0)


async def reconcile(db: Any) -> Dict[str, int]:
    """Bring tokens and reservations together, whatever stopped between them (the sweep's last step; a failure leaves the sweep's own work):

      paid, and the token does not say so        the token is settled from its row;
      the units of an unknown swap came back     (its dead letter was closed with nothing owed, or refunded) the row ends, the swap leaves it,
                                                 and the token is failed;
      the token is over, its row is open         the row ends: released, expired, settled. One whose swap is not known waits for that."""
    from ..models import FxRouteDeadLetter as D
    T, S = _models()
    R = _crr.model()
    out = {"settled": 0, "returned": 0, "ended": 0}
    if (await db.execute(select(R.id).where(R.act == A2A).limit(1))).first() is None:
        return out
    for token_id in (await db.execute(select(T.id).join(R, and_(R.act == A2A, R.reference == T.id)).where(
            R.state == _crr.ENDED, R.reason == _crr.PAID, T.status != S.SETTLED.value).limit(PAGE_ROWS))).scalars().all():
        out["settled"] += await settle_from_row(db, token_id)
    back = (await db.execute(select(R.id, R.reference, R.swap_id, D.status, D.closed_reason).join(D, D.route_id == R.swap_id).where(
        R.act == A2A, or_(R.state != _crr.ENDED, R.reason.is_distinct_from(_crr.PAID)), D.status.in_(("closed", "refunded")))
        .limit(PAGE_ROWS))).all()
    for rid, token_id, swap_id, state, reason in back:
        why = f"swap {swap_id} was {'closed with nothing owed' if state == 'closed' else 'refunded to the payer'}" + (f" ({reason})" if reason else "")
        await _crr.end(rid, why)   # before the swap leaves it: nothing pays from it again
        if await _crr.free(rid, swap_id, why):
            await _put_back(db, token_id, why=why, over=True)
            out["returned"] += 1
    over = (await db.execute(select(R.id, R.swap_id, T.status).outerjoin(T, T.id == R.reference).where(
        R.act == A2A, R.state == _crr.OPEN, or_(T.id.is_(None), T.status.in_(
            (S.RELEASED.value, S.EXPIRED.value, S.FAILED.value, S.SETTLED.value)))).limit(PAGE_ROWS))).all()
    for rid, swap_id, state in over:
        if swap_id and state == S.SETTLED.value:
            out["ended"] += await _crr.end(rid, _crr.PAID)
        elif not swap_id:
            out["ended"] += await _crr.end(rid, f"the payment is {state}" if state else "no payment keeps it any more")
    await db.rollback()   # the reads above hold no transaction open while the other ledgers are told
    await _crr.ledger_pass(whole=False)
    if any(out.values()):
        logger.info("[A2APay] across roots: %d settled from their reservation, %d returned, %d reservation(s) ended", *out.values())
    return out


__all__ = ["crosses", "commitment", "payee_refusal", "admit", "Promised", "promise", "open_reservation", "verify", "before_settle", "settle_from_row", "after_attempt",
           "never_ran", "release", "given_up", "keep_while_off", "reconcile"]
