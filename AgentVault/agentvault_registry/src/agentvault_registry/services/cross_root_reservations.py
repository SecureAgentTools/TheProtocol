"""V0686 86-TX: what this frame has promised to pay into a frame of a partner root, and the room that frame's ledger keeps for it.

A payment to a payee homed on a frame of a partner root is a currency swap whose second leg leaves that frame's FX reserve, inside the cap
its ledger gives this frame. Between the hour a payment is promised and the hour it is paid, other moves may use that cap up and the treaty
may begin to wind down. So the act that makes the promise (treaty_acts: an A2A authorization, the award of a Guild order) takes a
reservation first:

  reserve()       asks everything a payout asks before its first leg, by the payout's own functions (routers/teg_integration._partner_frame,
                  _partner_quote), writes the row `asked` and commits it, and then asks the receiving ledger for the room
                  (POST /api/v1/admin/fx/reservation). A refusal or no answer ends the row, and the act does not happen;
  open_in()       the act's own commit turns the row `open`, so a promise and its room exist together or not at all;
  paying_from()   the payout names its promise by act and reference: the row decides the payee, the wallet and the most it may pay;
  pay()           runs the swap. The row takes the swap's id and what it sends right before the first leg, the last step that moves
                  nothing, so a row without one had no leg under it. Then the row is put away as paid, or left as the swap left it;
  credit_of_swap()  asks that ledger what became of a payment nobody heard of again, when an administrator closes it (services/fx_held_close).
                  One that never arrived can not run any more from then on, and where the act's units are in escrow its room goes on under a
                  new id, in one step there and in one transaction here: the act decides the payment again;
  take_back()     before an escrow gives an act's units back (treaty_acts.units_in_escrow): it ends the row in the transaction that claims
                  the return, so no payout starts from it any more, or says which payout stands against it;
  ledger_pass()   once per licence cycle and partner frame: what this frame still holds and what it gave up. The answer brings that
                  ledger's numbers, what became of each reservation, and how the treaty stands on that side and until when. First it sees to
                  the dead letters of the swaps under its rows (_swap_letters), so that one whose process stopped can be ended as well.

THE STATES: `asked` (written before the ledger is asked; released when no act committed it within ASKED_SECONDS), `open`, `ended` with what
ended it. A row moves no money and proves no payment: the swap's own ledger rows do. It ends when its payment is settled, released or
expired (the act's own reconciliation: services/a2a_cross_root, services/guild_cross_root), when that ledger closed it, and when the treaty
ended on either side: at this frame's sever, when that ledger says so, or when the end date it last named has passed. While that ledger gives
no answer, or cannot tell how the treaty stands, and named no end, the row stays, and the partners page says when it last answered and what.
What became of a swap wins over every other end: a row whose swap paid reads `paid`, whatever ended it meanwhile.

THE SWITCH of an act (treaty_acts.mode) decides about new promises: `on` makes them, `closing` pays the ones made, `off` leaves them where they
are. Nothing here is asked, and no ledger is dialled, while no act is switched on and no row is held.
"""
from __future__ import annotations

import asyncio
import datetime as _dt
import logging
import os
import re
import uuid
from dataclasses import dataclass
from decimal import ROUND_UP, Decimal, InvalidOperation
from typing import Any, AsyncIterator, Awaitable, Callable, Collection, Dict, Iterable, List, Optional, Tuple

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError

from . import treaty_acts
from .payout_outcome import NO_FUNDS_MOVED

logger = logging.getLogger(__name__)

ASKED, OPEN, ENDED = "asked", "open", "ended"
PAID = "paid"
ONE_PATH, LIST_PATH, PEERS_PATH = "/api/v1/admin/fx/reservation", "/api/v1/admin/fx/reservations", "/api/v1/admin/fx/peers"
ASKED_SECONDS = 600
SWAP_SECONDS = 900          # no swap runs this long from its first leg on: every call it makes has a time limit of its own
MAX_IDS = 2000
PAGE_ROWS = 500
ASK_TIMEOUT = 15.0
PASS_SECONDS = 30.0         # what one pass gives the other ledgers: they are asked side by side, each within it
NO_ROOM_GOES_ON = "the payment under it never arrived, and that ledger runs a version that keeps no room for another one"
TREATY_ACTIVE, TREATY_WINDING_DOWN, TREATY_ENDED = "active", "winding_down", "ended"   # that ledger's words for the treaty


class TransferCommitment(BaseModel):
    """The promise a settlement pays: the act and what it pays (an A2A payment: its token's id). The two money routes take it only under this
    registry's own settlement marker, which covers the body (services/regulated_transfers), and refuse any other request that names one."""
    act: str = Field(..., pattern="^[a-z][a-z0-9_]{1,31}$")
    reference: str = Field(..., min_length=1, max_length=128)


# -- the shares and the margin ---------------------------------------------------------------------------------------------------------

def _pct(name: str, default: str, *, zero: bool = False) -> Decimal:
    """A percentage from the environment, above 0 (or from 0) up to 100; anything else reads as the default."""
    try:
        value = Decimal(str(os.getenv(name) or default).strip())
    except InvalidOperation:
        return Decimal(default)
    if not value.is_finite() or value > 100 or value < 0 or (value == 0 and not zero):
        return Decimal(default)
    return value


def margin_pct() -> Decimal:
    """How far the price may move between the promise and the payout and still fit the reservation (TREATY_RESERVE_MARGIN_PCT, 5)."""
    return _pct("TREATY_RESERVE_MARGIN_PCT", "5", zero=True)


def work_share_pct() -> Decimal:
    """The share of this frame's daily cap on a partner frame that promised payouts may use (TREATY_WORK_CAP_SHARE, 50)."""
    return _pct("TREATY_WORK_CAP_SHARE", "50")


def act_share_pct(act: str) -> Optional[Decimal]:
    """The part of that share one act may hold reserved at once; None for an act without a limit of its own. A2A payments:
    TREATY_A2A_CAP_SHARE, 20: an authorization locks no units, so it must not keep other work out."""
    return _pct("TREATY_A2A_CAP_SHARE", "20") if act == treaty_acts.A2A else None


def most(price: Any) -> Decimal:
    """The most a payout at this price may move out of that frame's reserve, in its unit: what the payee gets and the part of the fee that
    leaves the reserve, with the margin, rounded up to six decimals."""
    return ((price.net + price.fee_to_collector) * (Decimal("100") + margin_pct()) / Decimal("100")).quantize(
        Decimal("0.000001"), rounding=ROUND_UP)


# -- small helpers ---------------------------------------------------------------------------------------------------------------------

def utc_now() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


def aware(value: Any) -> Optional[_dt.datetime]:
    if not isinstance(value, _dt.datetime):
        return None
    return value.replace(tzinfo=_dt.timezone.utc) if value.tzinfo is None else value


def plain(value: Any) -> str:
    """13.000000000000000000 -> 13, 0E-18 -> 0."""
    out = format(Decimal(str(value or 0)), "f")
    return (out.rstrip("0").rstrip(".") if "." in out else out) or "0"


def _clean(value: Any, limit: int) -> str:
    """A sentence another frame wrote, for a row or an answer here: one line, printable, cut."""
    line = " ".join("".join(ch if ch.isprintable() else " " for ch in str(value or "")).split())
    return line if len(line) <= limit else line[: limit - 3].rstrip() + "..."


def _json(resp: Any) -> Dict[str, Any]:
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001 - an answer that is no JSON says nothing
        return {}
    return body if isinstance(body, dict) else {}


def _sentence(resp: Any, limit: int = 420) -> str:
    """What the other ledger said, without its route's name in front and without the part that says nothing was reserved."""
    from .payout_outcome import ledger_sentence
    said = ledger_sentence(resp) or _json(resp).get("detail") or getattr(resp, "text", "") or "no reason given"
    said = _clean(said, 2000)
    for head in ("fx/reservation: ", "fx/reservations: "):
        said = said.removeprefix(head)
    return _clean(said.removesuffix("; nothing was reserved"), limit)


def _when(value: Any) -> Optional[_dt.datetime]:
    """An ISO time another frame named, in UTC; None when it names none."""
    try:
        return aware(_dt.datetime.fromisoformat(str(value))) if value else None
    except ValueError:
        return None


def _session():
    from ..database import AsyncSessionLocal
    return AsyncSessionLocal()


def model():
    from ..models import CrossRootReservation
    return CrossRootReservation


# -- the promise -----------------------------------------------------------------------------------------------------------------------

async def partner_frame_of(db: Any, did: str) -> Optional[str]:
    """The trust domain of the partner root's frame `did` is homed on (its DID names it and this registry holds a row of it, in any status),
    else None. Reads nothing for a DID that names this frame or no issuer, and nothing while this registry holds no such row. An own agent is
    never one: the local table is asked first."""
    from ..models import Agent
    from ..routers import teg_integration as ti
    if ti._did_issuer_td(did) in ("", ti._norm_td(os.getenv("SPIRE_TRUST_DOMAIN", ""))):
        return None
    if await ti._partner_rows_held() is False:
        return None
    if (await db.execute(select(Agent.id).where(Agent.did == did).limit(1))).scalar_one_or_none() is not None:
        return None
    return await ti._partner_target(db, did)


async def may_start_refusal(db: Any, act: str, did: str, partner_td: str) -> Optional[str]:
    """Why no new act of this kind may start with `did`, homed on the partner frame `partner_td`, by this registry's switch and what it
    knows of that frame by itself; None when it may. Nothing is dialled and nothing is kept: a preview may ask it."""
    from ..routers import teg_integration as ti
    if treaty_acts.mode(act) != treaty_acts.ON:
        return (f"{did} is homed on {partner_td}, a frame of a partner root, and this registry does not start "
                f"{treaty_acts.ACT_LABELS.get(act, act)} with another network now")
    try:
        await ti._partner_frame(db, receiver_did=did, partner_td=partner_td, actor_did=did)
    except HTTPException as exc:
        return why_of(exc.detail)
    return None


@dataclass(frozen=True)
class Promise:
    """A reservation the receiving ledger gave: what the act keeps on its own row."""
    id: str
    partner_root: str
    partner_frame: str
    cross_root: Dict[str, str]
    currency: str
    reserved_amount: Decimal
    reserved_currency: str


def _refused(status_code: int, sentence: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail=sentence)


async def reserve(db: Any, *, act: str, reference: str, payee_did: str, wallet_did: str, amount: Decimal, actor_did: str) -> Promise:
    """Keep room on the payee's home ledger for one payout of `amount` from `wallet_did`, or refuse (HTTPException: nothing moved and nothing is
    promised). `reference` names what it will pay (an A2A payment: its token's id, a Guild order: its id). The row is written and committed
    before that ledger is asked, so an answer that never arrives leaves a row the next list gives back. The act commits it with open_in."""
    from ..routers import teg_integration as ti
    from .regulated_transfers import can_mark
    partner_td = await ti._partner_target(db, payee_did)
    if not partner_td:
        raise _refused(409, f"{payee_did} is not homed on a frame of a partner root this registry holds")
    if treaty_acts.mode(act) != treaty_acts.ON:
        raise _refused(403, str(await may_start_refusal(db, act, payee_did, partner_td)))
    if not treaty_acts.units_in_escrow(act) and not can_mark():   # the escrow's payouts are no requests: they need no marker
        raise _refused(503, "this registry cannot mark its own settlements (API_KEY_SECRET is unset or too weak), so a payment to another "
                            "network could not be paid from its reservation")
    frame = await ti._partner_frame(db, receiver_did=payee_did, partner_td=partner_td, actor_did=actor_did)
    base, price = await ti._partner_quote(db, frame, amount)
    ask = most(price)
    rid = f"crr_{uuid.uuid4().hex}"
    await _write_asked(rid, act=act, reference=reference, payee_did=payee_did, wallet_did=wallet_did, amount=amount, ask=ask, frame=frame)
    share = act_share_pct(act)
    body = {"reservation_id": rid, "act": act, "payee_did": payee_did, "amount": plain(ask), "work_share_pct": plain(work_share_pct()),
            **({"act_share_pct": plain(share)} if share is not None else {})}
    try:
        resp = await ti._partner_teg_post(base, ONE_PATH, body, timeout=ASK_TIMEOUT)
    except Exception as exc:  # noqa: BLE001 - no answer: it may hold the room, so the next list gives it back
        await end(rid, f"its ledger gave no answer ({type(exc).__name__})")
        raise _refused(503, f"The ledger of {partner_td} gave no answer to the request for room ({type(exc).__name__}); try again")
    said = _json(resp)
    kept = said.get("reservation") if isinstance(said.get("reservation"), dict) else {}
    if resp.status_code == 200 and kept.get("reservation_id") == rid and kept.get("state") == OPEN:
        await _keep_answer(partner_td, said)
        logger.info("[cross-root] %s holds %s %s for %s %s to %s", partner_td, plain(ask), frame.currency, act, reference, payee_did)
        return Promise(id=rid, partner_root=frame.stamp["host_root"], partner_frame=partner_td, cross_root=dict(frame.stamp),
                       currency=frame.local_currency, reserved_amount=ask, reserved_currency=frame.currency)
    if resp.status_code == 404 and "account" not in _sentence(resp):
        why, code = f"{partner_td} keeps no reservations yet (its ledger has no such route)", 409
    elif resp.status_code in (403, 404, 409, 429):
        why, code = f"{partner_td} gave no room for it: {_sentence(resp)}", (409 if resp.status_code == 404 else resp.status_code)
    else:
        why, code = f"The ledger of {partner_td} gave no room for it (HTTP {resp.status_code}: {_sentence(resp, 200)})", 503
    # a refusal of the route itself reserved nothing; anything else may have, and the next list gives it back
    await end(rid, why, told=resp.status_code in (403, 404, 409, 429))
    raise _refused(code, f"{why}. Asked: {plain(ask)} {frame.currency} for {plain(amount)} {frame.local_currency}, with a margin of "
                         f"{plain(margin_pct())} %")


async def _write_asked(rid: str, *, act: str, reference: str, payee_did: str, wallet_did: str, amount: Decimal, ask: Decimal,
                       frame: Any) -> None:
    """The row, in a commit of its own. A wallet's asked and open reservations of one act never add up to more than it holds: they are
    written one at a time under the wallet's own lock (an authorization locks no units). An act whose units are in escrow already asks no
    wallet; it asks what an earlier promise under the same reference sent out of the escrow. A second promise is refused while one is asked
    for or kept."""
    from ..models import Agent
    R = model()
    async with _session() as own:
        if not treaty_acts.units_in_escrow(act) and act != treaty_acts.SEND:   # 90-HS: a send's debit is decided by the ledger
            await own.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"cross-root-wallet:{act}:{wallet_did}"})
            balance = Decimal(str((await own.execute(select(Agent.liquid_balance).where(Agent.did == wallet_did))).scalar_one_or_none() or 0))
            held = (await own.execute(select(R.amount).where(R.wallet_did == wallet_did, R.act == act, R.state != ENDED))).scalars().all()
            reserved = sum((Decimal(str(a)) for a in held), Decimal("0"))
            if reserved + amount > balance:
                await own.rollback()
                raise _refused(402, f"Insufficient balance: {plain(balance)} {frame.local_currency} available, {plain(reserved)} of it already "
                                    f"promised to payees on other networks in {len(held)} payment(s), {plain(amount)} {frame.local_currency} "
                                    f"required")
        own.add(R(id=rid, act=act, reference=reference, partner_root=frame.stamp["host_root"], partner_frame=frame.trust_domain,
                  payee_did=payee_did, wallet_did=wallet_did, amount=amount, currency=frame.local_currency, reserved_amount=ask,
                  reserved_currency=frame.currency, cross_root=dict(frame.stamp), state=ASKED))
        try:
            await own.flush()
        except IntegrityError:   # uq_cross_root_reservations_live: one asked or open row per act and reference
            await own.rollback()
            raise _refused(409, f"Room for {treaty_acts.ACT_LABELS.get(act, act)} {reference} is being asked for right now, or is kept "
                                f"already. Nothing was changed; try again in a few minutes")
        if treaty_acts.units_in_escrow(act):   # after the row is written: the earlier ones have all ended by then, and no swap starts under those
            against = _against(act, reference, await _rows_of(own, act, reference))
            if against:
                await own.rollback()
                raise _refused(409, against)
        await own.commit()


async def open_in(db: Any, rid: str) -> None:
    """Turn an asked row open in the act's own transaction (the caller commits). Raises when it is no longer asked: the treaty may have ended
    in between, and then the act does not happen."""
    R = model()
    done = await db.execute(update(R).where(R.id == rid, R.state == ASKED).values(state=OPEN, opened_at=utc_now())
                            .execution_options(synchronize_session=False))
    if done.rowcount != 1:
        raise _refused(409, "The room kept for this payment was given back before it was authorized; try again")


async def end(rid: str, reason: str, *, told: bool = False, asked_only: bool = False, transaction_id: Optional[str] = None) -> bool:
    """End one row in a commit of its own; False when it had ended already. `told`: the receiving ledger holds nothing for it. `asked_only`:
    only while no act committed it. `transaction_id`: the ledger transaction of the first leg of the swap that paid it. PAID is written over any
    other end: the payment was made, whatever ended the row while its swap ran."""
    from sqlalchemy import or_
    R = model()
    values: Dict[str, Any] = {"state": ENDED, "reason": _clean(reason, 400), "ended_at": utc_now()}
    if told:
        values["told_at"] = utc_now()
    if transaction_id:
        values["transaction_id"] = str(transaction_id)[:128]
    if reason == PAID:   # also over one that read paid from that ledger's answer, to name the transaction
        still = or_(R.state != ENDED, R.reason.is_distinct_from(PAID), *([R.transaction_id.is_(None)] if transaction_id else []))
    else:
        still = (R.state == ASKED) if asked_only else (R.state != ENDED)
    async with _session() as own:
        done = await own.execute(update(R).where(R.id == rid, still).values(**values).execution_options(synchronize_session=False))
        await own.commit()
    return done.rowcount == 1


# -- the payout ------------------------------------------------------------------------------------------------------------------------

async def newest(db: Any, act: str, reference: str) -> Any:
    """The reservation of one payment: the live one, else the one written last; None when none was ever asked for."""
    R = model()
    return (await db.execute(select(R).where(R.act == act, R.reference == reference).order_by((R.state == ENDED).asc(), R.created_at.desc())
                             .limit(1).execution_options(populate_existing=True))).scalars().first()


def _waits(status_code: int, sentence: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail=f"{sentence} {NO_FUNDS_MOVED}")


async def paying_from(act: str, reference: str, *, payee_did: str, wallet_did: str, amount: Decimal, partner_frame: str) -> Any:
    """The open reservation a payout pays from: the one of its act and reference, for this payee on this frame, from this wallet, at least
    this amount, and with no payout of this payment whose outcome is not known, under this reservation or under one before it. Raises
    otherwise; every refusal says that nothing moved, but the one for a payment that was made already: that one must not read as if it could be
    made again."""
    try:
        async with _session() as own:
            row = await newest(own, act, reference)
            unknown = _sent(await _rows_of(own, act, reference)).swap_id
    except Exception as exc:  # noqa: BLE001 - a row that cannot be read pays nothing
        raise _waits(503, f"The reservation this payment pays from could not be read ({type(exc).__name__})")
    label = treaty_acts.ACT_LABELS.get(act, act)
    if row is None:
        raise _waits(409, f"No reservation is kept for {label} {reference}")
    if row.state == ENDED and row.reason == PAID:
        raise _refused(409, f"The reservation for {label} {reference} was paid already (swap {row.swap_id or 'not kept'}); it is not paid again")
    if row.state == ENDED:
        raise _waits(409, f"The reservation for {label} {reference} has ended ({row.reason or 'no reason kept'})")
    if row.state != OPEN:
        raise _waits(409, f"The reservation for {label} {reference} was never confirmed")
    if unknown:
        raise _waits(409, f"A payout under the reservation for {label} {reference} ran before (swap {unknown}) and its outcome is not known "
                          f"yet")
    if (row.payee_did, row.wallet_did, row.partner_frame) != (payee_did, wallet_did, partner_frame):
        raise _waits(403, f"The reservation for {label} {reference} is kept for another payee or another wallet")
    if amount > Decimal(str(row.amount)):
        raise _waits(403, f"The reservation for {label} {reference} is for {plain(row.amount)} {row.currency}, and the payout asks {plain(amount)}")
    return row


def assert_served(row: Any, treaty_state: Optional[str]) -> None:
    """The act's switch, for a promise that was made: `on` and `closing` pay it, `off` leaves it where it is."""
    if not treaty_acts.is_served(row.act, treaty_state):
        raise _waits(403, f"{treaty_acts.ACT_LABELS.get(row.act, row.act)} with another network {treaty_acts.is_or_are(row.act)} switched off on "
                          f"this registry ({treaty_acts.SWITCH_ENV.get(row.act)}): the payment waits")


async def treaty_of(db: Any, row: Any, treaty_state: str, now: _dt.datetime) -> Tuple[Dict[str, Optional[str]], bool]:
    """({state: active | draining, until}, has that end passed), for the treaty a promise was made under. A treaty winds down when either side
    ends it, and the earlier end counts. This side's end is its own record's, from the withdrawal on (the frame's verdict `treaty_state` follows
    with the next licence cycle); the other side's is what its ledger said last."""
    from ..models import CrossRootLedger
    from . import federation_licence as fl, partner_treaty
    ours = partner_treaty.sunset_at((await fl.newest_opt_ins(db)).get(fl.normalize_trust_domain(row.partner_root)))
    theirs = await db.get(CrossRootLedger, row.partner_frame, populate_existing=True)
    winds_there = theirs is not None and theirs.treaty_state == TREATY_WINDING_DOWN
    if ours is None and not winds_there and treaty_state != fl.TREATY_DRAINING:
        return {"state": "active", "until": None}, False
    known = sorted(e for e in map(aware, (ours, theirs.treaty_until if winds_there else None)) if e is not None)
    return {"state": "draining", "until": iso(known[0]) if known else None}, bool(known and known[0] <= now)


def past_the_end(row: Any, treaty: Dict[str, Optional[str]]) -> str:
    return f"This payment can no longer be made: the treaty with {row.partner_root} ended at {treaty['until']}"


async def payable(db: Any, act: str, reference: str, *, payee_did: str, wallet_did: str, amount: Decimal, actor_did: str,
                  noted: bool = True) -> Any:
    """The reservation a payout can pay from now. An act asks before it claims its payout: refused (HTTPException), whoever pays reads why, the
    act stays as it is, and the partners page shows what the payment waits for (`noted`; a preview leaves no note). Nothing is dialled. The
    payout asks the same again (routers/teg_integration._pay_partner_frame)."""
    from ..routers import teg_integration as ti
    frame_td = ti._did_issuer_td(payee_did)
    kept = await paying_from(act, reference, payee_did=payee_did, wallet_did=wallet_did, amount=amount, partner_frame=frame_td)
    try:
        frame = await ti._partner_frame(db, receiver_did=payee_did, partner_td=frame_td, actor_did=actor_did, kept=kept)
        assert_served(kept, frame.treaty_state)
        treaty, ended = await treaty_of(db, kept, frame.treaty_state, utc_now())
        if ended:
            raise HTTPException(status_code=409, detail=f"{past_the_end(kept, treaty)} {NO_FUNDS_MOVED}")
    except HTTPException as exc:
        if noted:
            await note_refusal(kept.id, exc.detail)
        raise
    return kept


async def pay(row: Any, swap: Callable[..., Awaitable[Any]], *, amount: Optional[Decimal] = None,
              still: Optional[Callable[[Any], Awaitable[Optional[str]]]] = None, swap_id: Optional[str] = None) -> Any:
    """Run the payout's swap under this reservation. The swap asks `starting` right before its first leg, and that writes its id on the row
    with the `amount` it sends (None: the whole amount), if the row is still open and no other payout runs under it. Until then whatever stops
    the payment leaves nothing behind. From then on an answer that proves nothing moved takes the id off again and keeps the sentence, so the
    payment can be tried again; a completed swap ends the row as paid; any other outcome leaves the id there, and no second payout runs until
    it is known.

    `still` is the act's own last question, asked with the session that writes the swap's id: None when what claimed this payout still stands
    (the act locks its own row, so nothing decides it otherwise before the id is written), else why it does not. A payment that stood still for
    long is thereby not made after its act was decided another way."""
    from . import payout_outcome as po
    R = model()
    swap_id, started = swap_id or str(uuid.uuid4()), False       # 90-HS: a passport order's send keeps the order's own id

    async def starting() -> None:
        nonlocal started
        why, written = None, False
        try:
            async with _session() as own:
                why = await still(own) if still is not None else None
                if why is None:
                    done = await own.execute(update(R).where(R.id == row.id, R.state == OPEN, R.swap_id.is_(None)).values(
                        swap_id=swap_id, swap_at=utc_now(), swap_amount=amount, last_refusal=None).execution_options(synchronize_session=False))
                    written = done.rowcount == 1
                    await own.commit()
        except Exception as exc:  # noqa: BLE001 - it may be written all the same, and no leg follows
            await free(row.id, swap_id, f"it could not be started ({type(exc).__name__})")
            raise _waits(503, f"The reservation this payment pays from could not be written ({type(exc).__name__})")
        if not written:
            raise _waits(409, why or "Another payout under this reservation is running, or it has just ended")
        started = True

    try:
        out = await swap(swap_id=swap_id, reservation_id=row.id, starting=starting)
    except HTTPException as exc:
        nothing = po.error_moved_nothing(exc.status_code, exc.detail)   # held funds say so too
        if started and not nothing:
            raise
        if started:
            await free(row.id, swap_id, _price_moved(exc.detail))
        else:
            await note_refusal(row.id, exc.detail)
        if nothing:
            raise
        raise _waits(exc.status_code, po.quoted(why_of(exc.detail)))   # no leg was sent, whatever the refusal says
    except Exception as exc:  # noqa: BLE001
        if started:
            raise
        logger.exception("[cross-root] the payout under %s could not be started", row.id)
        refusal = _waits(503, f"The payment could not be started ({type(exc).__name__})")
        await note_refusal(row.id, refusal.detail)
        raise refusal
    try:
        await end(row.id, PAID, told=True, transaction_id=getattr(out, "transaction_hash", None))
    except Exception as exc:  # noqa: BLE001 - the payment is made; the act's reconciliation and that ledger's next answer end the row
        logger.error("[cross-root] reservation %s was paid by swap %s and could not be put away: %s", row.id, swap_id, type(exc).__name__)
    return out


def _price_moved(detail: Any) -> Any:
    """A payout refused because it asks more than the room kept for it, said as what it is: only the price can have moved."""
    if "only the amount it keeps moves" not in str(detail or ""):   # that ledger's words (core/fx_reservations.move_refusal)
        return detail
    return f"The price moved past the margin kept for this payment, so the payment waits. {detail}"


def why_of(detail: Any, limit: int = 500) -> str:
    """A refusal's sentence for a row or a page: without the marker the payout rails read."""
    return _clean(str(detail or "").replace(f" {NO_FUNDS_MOVED}", ""), limit)


async def free(rid: str, swap_id: str, why: Any) -> bool:
    """Take a swap that moved nothing, or whose units came back, off its reservation, and keep why. A letter it had meanwhile (_swap_letters) is
    closed: only the row leads to that ledger's word on it. False when the swap was not there or could not be taken off: it then stays, named
    in the log, and the payment waits."""
    from ..models import FxRouteDeadLetter as D
    R = model()
    now, said = utc_now(), why_of(why)
    try:
        async with _session() as own:
            done = await own.execute(update(R).where(R.id == rid, R.swap_id == swap_id)   # an ended row too: its swap moved nothing
                                     .values(swap_id=None, swap_at=None, swap_amount=None, last_refusal=said)
                                     .execution_options(synchronize_session=False))
            if done.rowcount == 1:
                await own.execute(_held_letters(D.route_id == swap_id).values(
                    status="closed", resolved_at=now, closed_at=now, closed_by="the swap itself", closed_reason=said[:300],
                    last_error=f"closed, nothing owed: {said}"[:480]))
            await own.commit()
    except Exception as exc:  # noqa: BLE001
        logger.error("[cross-root] swap %s moved nothing and could not be taken off reservation %s: %s", swap_id, rid, type(exc).__name__)
        return False
    return done.rowcount == 1


async def came_back(db: Any, act: str) -> AsyncIterator[Tuple[str, str]]:
    """The payments of an act whose swap's units came back: its dead letter was closed with nothing owed, or refunded. The swap leaves its row;
    then (its reference, why) is handed to the act, one payment at a time.

    V0687 87-TG: an act whose units are in escrow decides the payment again, so its room stays. A swap that stopped at its first or its refund
    leg has no credit that could still run: its own row stays open. About a credit that ledger was asked: it closed that row, and the room goes
    on under another one (credit_of_swap). Every other payment ends with its swap: its row ends first, so nothing pays from it again."""
    from sqlalchemy import or_
    from ..models import FxRouteDeadLetter as D
    R = model()
    back = (await db.execute(select(R.id, R.reference, R.swap_id, D.status, D.closed_reason, D.swap_stage).join(D, D.route_id == R.swap_id).where(
        R.act == act, or_(R.state != ENDED, R.reason.is_distinct_from(PAID)), D.status.in_(("closed", "refunded")))
        .limit(PAGE_ROWS))).all()
    for rid, reference, swap_id, state, reason, stage in back:
        why = f"swap {swap_id} was {'closed with nothing owed' if state == 'closed' else 'refunded to the payer'}" + (f" ({reason})" if reason else "")
        if not (treaty_acts.units_in_escrow(act) and stage in ("lock", "refund")):
            await end(rid, why)   # before the swap leaves it: nothing pays from it again
        if await free(rid, swap_id, why):
            yield reference, why


async def note_refusal(rid: str, why: Any) -> None:
    """Keep on the row why its payout could not run, for the partners page; not while another one runs under it. Best effort: it never replaces
    the refusal it records."""
    R = model()
    try:
        async with _session() as own:
            await own.execute(update(R).where(R.id == rid, R.swap_id.is_(None)).values(last_refusal=why_of(why))
                              .execution_options(synchronize_session=False))
            await own.commit()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[cross-root] the refusal of a payout under %s was not kept: %s", rid, type(exc).__name__)


async def settling(rid: str) -> None:
    """Keep on the row when a settlement under it began, until its swap does. Best effort: without it the sweep may give the payment back while
    it still runs, and the row settles it all the same."""
    R = model()
    try:
        async with _session() as own:
            await own.execute(update(R).where(R.id == rid, R.swap_id.is_(None)).values(swap_at=utc_now()).execution_options(synchronize_session=False))
            await own.commit()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[cross-root] the start of a settlement under %s was not kept: %s", rid, type(exc).__name__)


def _held_letters(*where: Any) -> Any:
    """The dead letters held for an answer, as the update that ends them (services/fx_held_close ends the others)."""
    from ..models import FxRouteDeadLetter as D
    from .fx_held_close import HELD_PHASE
    return update(D).where(D.phase == HELD_PHASE, D.status == "pending", *where).execution_options(synchronize_session=False)


async def _swap_letters() -> None:
    """The dead letters of the swaps under these rows. A letter whose row reads paid is resolved. A swap that left its id on a row and nothing
    else (its process stopped, or its letter or its end could not be written) gets a letter once it cannot be running any more: the one of a
    swap whose outcome is not known (routers/teg_integration._record_fx_dead_letter), under the time it began. That ledger's next answer, or an
    administrator's close, then says what became of it. Nothing moves here."""
    from ..models import FxRouteDeadLetter as D
    from ..routers import teg_integration as ti
    from .fx_held_close import HELD_PHASE
    R = model()
    async with _session() as db:
        await _delivered(db)
        await db.commit()
        sent = func.coalesce(R.swap_amount, R.amount)   # what the swap took: a refund returns that, and no more
        stopped = (await db.execute(select(R.id, R.swap_id, R.swap_at, R.partner_frame, R.payee_did, R.wallet_did, sent, R.currency, R.cross_root)
                                    .where(R.swap_id.is_not(None), R.swap_at < utc_now() - _dt.timedelta(seconds=SWAP_SECONDS),
                                           R.reason.is_distinct_from(PAID), ~select(D.id).where(D.route_id == R.swap_id).exists())
                                    .order_by(R.swap_at).limit(PAGE_ROWS))).all()
        for rid, swap_id, began, frame, payee_did, wallet_did, amount, currency, stamp in stopped:
            names = [ti._partner_names(r.name) for r in await ti._rows_of_trust_domain(db, frame)][:1]
            registry_id, teg_id = names[0] if names else (None, None)
            keys = ti.swap_leg_keys(swap_id)
            # under the row's own lock, and only while the row still waits for this swap: one taken off it since (free) needs no letter
            if (await db.execute(select(R.id).where(R.id == rid, R.swap_id == swap_id, R.reason.is_distinct_from(PAID)).with_for_update())
                    ).first() is None:
                await db.rollback()
                continue
            await ti._record_fx_dead_letter(
                db, route_id=swap_id, origin_did=wallet_did, amount=amount, currency=currency, parked_at_did="@fx_reserve", phase=HELD_PHASE,
                origin_teg_id=ti._get_local_teg_id(), origin_registry_id=ti._get_local_registry_id(), receiver_did=payee_did,
                note=(f"the swap ended without a word of how; swap {swap_id}: lock key={keys['lock']}, credit key={keys['credit']}, refund "
                      f"key={keys['refund']}"),
                swap_stage="credit", dest_teg_id=teg_id, dest_registry_id=registry_id, cross_root=stamp, began=began)


CLOSE_HELD_AFTER_SECONDS = int(os.getenv("CROSS_ROOT_CLOSE_HELD_AFTER_SECONDS", "600"))   # a held swap is read again once it is this old
CLOSE_HELD_AGAIN_SECONDS = 600     # and one that could not be decided is not read again for this long, so the others are not kept waiting
CLOSE_HELD_BATCH = 5               # held swaps one pass reads (each is read twice, on three ledgers)
_close_tried: Dict[str, float] = {}


async def _close_held_swaps() -> Dict[str, int]:
    """V0688 87-TC part 2: a payment to another network whose swap got no answer is asked again, leg by leg under the leg's own key, by the ledger's
    pass, as an administrator asks it (services/fx_held_close.close_held: each leg is read on its TEG and in this frame's store, twice, the credit on
    the ledger of that network by its reservation, and nothing is closed on a read that could not be made). A swap whose legs all say nothing moved
    is closed with nothing owed; one whose lock moved and whose credit did not is handed to the keeper, which sends its own refund leg; one whose
    credit moved is closed as delivered, with its record (91-SI), and that ledger's answer ends its row as paid (_apply). Every other answer leaves the letter held, and it is read
    again later. Only swaps into a frame of a partner root, and only once they are CLOSE_HELD_AFTER_SECONDS old. Nothing here moves a unit on its own:
    the close writes the letter, and the keeper and the acts' reconciliation do the rest, as after an administrator's close. Never raises."""
    import time
    from ..models import FxRouteDeadLetter as D
    from . import fx_held_close as held
    out = {"read": 0, "closed": 0, "handed": 0, "waits": 0}
    now = time.monotonic()
    for key in [k for k, at in _close_tried.items() if now - at > CLOSE_HELD_AGAIN_SECONDS]:
        _close_tried.pop(key, None)
    try:
        async with _session() as db:
            ids = (await db.execute(select(D.id).where(
                D.phase == held.HELD_PHASE, D.status == "pending", D.claimed_by.is_(None), D.cross_root.is_not(None),
                D.created_at < utc_now() - _dt.timedelta(seconds=CLOSE_HELD_AFTER_SECONDS)).order_by(D.created_at).limit(PAGE_ROWS))).scalars().all()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[cross-root] the held swaps could not be read: %s", type(exc).__name__)
        return out
    for letter in [i for i in ids if i not in _close_tried][:CLOSE_HELD_BATCH]:
        _close_tried[letter] = now
        out["read"] += 1
        try:
            async with _session() as db:
                said = await held.close_held(db, letter, actor="the pass of the ledgers",
                                             reason="read again by the pass, leg by leg under the swap's own keys, on the ledgers' own evidence")
            out["handed" if said["outcome"] == "refundable" else "closed"] += 1
        except held.CloseRefused as refused:
            out["waits"] += 1
            logger.info("[cross-root] held swap %s stays held: %s", letter, str(refused.sentence)[:300])
        except Exception as exc:  # noqa: BLE001 - one letter never costs the others
            out["waits"] += 1
            logger.warning("[cross-root] held swap %s could not be read: %s: %s", letter, type(exc).__name__, str(exc)[:160])
    if out["closed"] or out["handed"]:
        logger.warning("[cross-root] held swaps read again: %d closed, %d handed to the keeper, %d still held", out["closed"], out["handed"], out["waits"])
    return out


async def give_up(db: Any, act: str, reference: str, why: str) -> bool:
    """End the open reservation of a payment nobody will ask for, in the caller's transaction. One a swap ran under stays: what became of that
    swap decides."""
    R = model()
    done = await db.execute(update(R).where(R.act == act, R.reference == reference, R.state == OPEN, R.swap_id.is_(None))
                            .values(state=ENDED, reason=_clean(why, 400), ended_at=utc_now()).execution_options(synchronize_session=False))
    return done.rowcount == 1


# -- a plain send (90-HS) ----------------------------------------------------------------------------------------------------------------
# A plain send to a partner network keeps room like an act does, so that one whose answer is lost can be asked about and ended. It is
# best effort: where the other ledger says no, the send goes as it did before there was room for sends.
SEND_NOT_KEPT = (403, 404, 409, 422, 429)     # answers that say no: an older ledger (no act "send", no route), no room, too many open
TELL_NOW_SECONDS = 5.0


async def for_send(db: Any, *, payee_did: str, wallet_did: str, amount: Decimal, actor_did: str) -> Optional[TransferCommitment]:
    """Room on the payee's ledger for one plain send: exactly what it moves out of that reserve (the credit and the fee that leaves it),
    without a margin. That ledger takes it without a switch and counts it under the cap only. None: it keeps none, and the send goes as
    before. Raises, before the first leg, when it gives no answer: that silence is where unknown outcomes come from."""
    from ..routers import teg_integration as ti
    partner_td = await ti._partner_target(db, payee_did)
    frame = await ti._partner_frame(db, receiver_did=payee_did, partner_td=partner_td, actor_did=actor_did)
    base, price = await ti._partner_quote(db, frame, amount)
    ask = (price.net + price.fee_to_collector).quantize(Decimal("0.000001"), rounding=ROUND_UP)
    rid, reference = f"crr_{uuid.uuid4().hex}", f"send_{uuid.uuid4().hex}"
    await _write_asked(rid, act=treaty_acts.SEND, reference=reference, payee_did=payee_did, wallet_did=wallet_did, amount=amount,
                       ask=ask, frame=frame)
    body = {"reservation_id": rid, "act": treaty_acts.SEND, "payee_did": payee_did, "amount": plain(ask),
            "work_share_pct": plain(work_share_pct())}
    try:
        resp = await ti._partner_teg_post(base, ONE_PATH, body, timeout=ASK_TIMEOUT)
        said, status = _json(resp), resp.status_code
    except Exception as exc:  # noqa: BLE001
        said, status, resp = {}, None, type(exc).__name__
    kept = said.get("reservation") if isinstance(said.get("reservation"), dict) else {}
    if status == 200 and kept.get("reservation_id") == rid and kept.get("state") == OPEN:
        await _keep_answer(partner_td, said)
        async with _session() as own:
            await open_in(own, rid)
            await own.commit()
        return TransferCommitment(act=treaty_acts.SEND, reference=reference)
    if status in SEND_NOT_KEPT:
        await end(rid, f"that ledger keeps none for it (HTTP {status}: {_sentence(resp, 200)})", told=True)
        logger.info("[cross-root] %s keeps no room for a plain send (HTTP %s): it goes without", partner_td, status)
        return None
    what = resp if status is None else f"HTTP {status}"       # it may hold the room: given back at once
    why = f"its ledger gave no answer it could be read by ({what})"
    await end(rid, why)
    await _tell_at_once(partner_td)
    raise _refused(503, f"The ledger of {partner_td} gave no answer to the request for room ({what}); try again {NO_FUNDS_MOVED}")


async def give_back_send(reference: str) -> None:
    """A plain send that was refused: its room goes back at once. One whose swap left its id there (its outcome is not known, or it
    was paid) keeps it. Best effort: it never replaces the send's own answer."""
    try:
        async with _session() as own:
            await give_up(own, treaty_acts.SEND, reference, "the send was refused: nothing was sent under it")
            await own.commit()
            row = await newest(own, treaty_acts.SEND, reference)
        if row is not None and row.state == ENDED and row.told_at is None:
            await _tell_at_once(row.partner_frame)
    except Exception as exc:  # noqa: BLE001 - the next pass tells that ledger
        logger.warning("[cross-root] the room of %s could not be given back now: %s", reference, type(exc).__name__)


async def _tell_at_once(frame: str) -> None:
    """Tell a partner ledger now what was given up toward it, not with the next cycle's list."""
    try:
        await asyncio.wait_for(_tell(frame, whole=False), TELL_NOW_SECONDS)
    except Exception as exc:  # noqa: BLE001
        logger.info("[cross-root] %s is told with the next list (%s)", frame, type(exc).__name__)


async def _tell_sender(type_key: str, wallet_did: str, title: str, message: str) -> None:
    """One notice to the sender of a plain send. Best effort: the send has ended whether or not anybody hears of it."""
    try:
        from ..background_tasks.push_notify import notify_agent_owners
        await notify_agent_owners(type_key, [wallet_did], title=title, message=message, tags="money_with_wings", click="/ui#/economy")
    except Exception as exc:  # noqa: BLE001
        logger.warning("[90-HS] the sender could not be told: %s", type(exc).__name__)


async def _sends_came_back() -> int:
    """A plain send that was not known, ended by the partner ledger's word with its units back at the sender (its letter closed with
    nothing owed, or refunded by the keeper): its row ends and its sender is told once."""
    told = 0
    try:
        async with _session() as db:
            async for reference, why in came_back(db, treaty_acts.SEND):
                row = await newest(db, treaty_acts.SEND, reference)
                if row is None:
                    continue
                told += 1
                logger.warning("[90-HS] the send %s to %s did not arrive: %s", reference, row.payee_did, why)
                await _tell_sender("money.send_not_sent", row.wallet_did, "Your send did not arrive",
                                   f"{plain(row.amount)} {row.currency} to {row.payee_did} did not arrive. The units are in your account.")
    except Exception as exc:  # noqa: BLE001 - the next pass sees to them
        logger.warning("[cross-root] the sends whose units came back could not be read: %s", type(exc).__name__)
    return told


# -- an act whose units are in escrow ----------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Sent:
    """What the payouts of one promise took out of the escrow, by their reservations."""
    paid: Decimal                    # what a swap that paid its payee sent
    swap_id: Optional[str]           # a swap whose outcome is not known: its units may be with the payee or may come back
    under_way: Decimal               # what that one sent

    @property
    def gone(self) -> Decimal:
        """What the escrow can not count on."""
        return self.paid + self.under_way


async def _rows_of(db: Any, act: str, reference: str, *, locked: bool = False) -> List[Any]:
    """Every reservation this payment ever had, the oldest first: a new treaty may keep room for a payment whose first room ended."""
    R = model()
    stmt = select(R).where(R.act == act, R.reference == reference).order_by(R.created_at, R.id).execution_options(populate_existing=True)
    return list((await db.execute(stmt.with_for_update() if locked else stmt)).scalars().all())


def _sent(rows: Iterable[Any]) -> Sent:
    took = {True: Decimal("0"), False: Decimal("0")}
    unknown = None
    for row in rows:
        paid = row.state == ENDED and row.reason == PAID
        if paid or row.swap_id:
            took[paid] += Decimal(str(row.swap_amount if row.swap_amount is not None else row.amount))
            unknown = unknown if paid else row.swap_id
    return Sent(paid=took[True], swap_id=unknown, under_way=took[False])


async def sent(db: Any, act: str, reference: str) -> Sent:
    """What left the escrow for this payment through a swap. The escrow's own legs do not show it: the swap's first leg is under its own key."""
    return _sent(await _rows_of(db, act, reference))


def _against(act: str, reference: str, rows: Iterable[Any]) -> Optional[str]:
    """Why the escrow's units for this payment may not be promised again or given back: a payout under an earlier promise was made, or its
    outcome is not known. None when nothing left the escrow."""
    gone, label = _sent(rows), treaty_acts.ACT_LABELS.get(act, act)
    if gone.swap_id:
        return (f"A payout of {label} {reference} to another network ran (swap {gone.swap_id}) and its outcome is not known yet: its units may be "
                f"with the payee")
    return f"{label} {reference} was paid to another network already ({plain(gone.paid)})" if gone.paid else None


async def take_back(db: Any, act: str, reference: str, why: str) -> Optional[str]:
    """Before an escrow gives units back: end every reservation of this payment, in the transaction that claims the return, so that no payout
    starts from one any more (pay's `starting` finds it ended). Returns None, or what stands against the return (_against). Then nothing is
    ended and the caller claims nothing."""
    rows = await _rows_of(db, act, reference, locked=True)
    against = _against(act, reference, rows)
    if against:
        return against
    now = utc_now()
    for row in rows:
        if row.state != ENDED:
            row.state, row.reason, row.ended_at = ENDED, _clean(why, 400), now
    await db.flush()
    return None


# -- what that ledger says, once per cycle -----------------------------------------------------------------------------------------------

_PLAIN = re.compile(r"[0-9]{1,30}(\.[0-9]{1,18})?")


def _amount(value: Any) -> Optional[str]:
    return value if isinstance(value, str) and _PLAIN.fullmatch(value) else None


def _count(value: Any) -> Optional[int]:
    return value if type(value) is int and 0 <= value < 1_000_000 else None


def _figures(room: Any) -> Optional[Dict[str, Any]]:
    """A ledger's numbers for this frame as a row and the partners page keep them: the ones this build knows, for the acts it knows, each a
    plain number or None, and nothing else that ledger may send."""
    if not isinstance(room, dict):
        return None
    acts = room.get("reserved_by_act") if isinstance(room.get("reserved_by_act"), dict) else {}
    held = {act: acts[act] for act in treaty_acts.ACT_LABELS if isinstance(acts.get(act), dict) and _count(acts[act].get("open")) is not None}
    return {"window_hours": _count(room.get("window_hours")),
            **{name: _amount(room.get(name)) for name in ("cap", "moved", "work_moved", "reserved", "room")},
            "reserved_by_act": {act: {"open": one["open"], "amount": _amount(one.get("amount"))} for act, one in held.items()}}


async def _keep_answer(partner_td: str, said: Dict[str, Any], *, error: Optional[str] = None) -> None:
    """Keep a partner frame's ledger's answer (its numbers and how the treaty stands there), or that it gave none. Best effort."""
    from sqlalchemy.dialects.postgresql import insert
    from ..models import CrossRootLedger as L
    now = utc_now()
    if error is not None:
        values: Dict[str, Any] = {"tried_at": now, "last_error": _clean(error, 400)}
    else:
        treaty = said.get("treaty") if isinstance(said.get("treaty"), dict) else {}
        state, until = str(treaty.get("state") or ""), _when(treaty.get("until"))
        values = {"tried_at": now, "last_error": None, "said_at": now, "numbers": _figures(said.get("room")),
                  # a treaty that ledger cannot tell about has no state here, and its reason is shown
                  "treaty_state": state if state in (TREATY_ACTIVE, TREATY_WINDING_DOWN, TREATY_ENDED) else None,
                  "treaty_why": _clean(treaty.get("why"), 400) or None}
        if until is not None or state == TREATY_ACTIVE:   # the end named last stays known until the treaty reads active again
            values["treaty_until"] = until if state != TREATY_ACTIVE else None
    try:
        async with _session() as own:
            stmt = insert(L).values(trust_domain=partner_td, **values)
            await own.execute(stmt.on_conflict_do_update(index_elements=[L.trust_domain], set_=values))
            await own.commit()
    except Exception as exc:  # noqa: BLE001 - what the page shows; the rows are decided from the answer itself
        logger.warning("[cross-root] the answer of %s was not kept: %s", partner_td, type(exc).__name__)


async def _dialable(db: Any) -> List[str]:
    """The partner frames this registry holds an ACTIVE row of whose verdict reads partner or draining: the ones a list is sent to."""
    from ..models import PeerRegistry
    from .federation_licence import PARTNER_VERDICTS, normalize_trust_domain
    rows = (await db.execute(select(PeerRegistry.trust_domain).where(
        PeerRegistry.status == "ACTIVE", PeerRegistry.licence_state.in_(PARTNER_VERDICTS)))).scalars().all()
    return sorted({normalize_trust_domain(td) for td in rows} - {""})


async def _held(db: Any, frame: str) -> Tuple[List[Any], List[str]]:
    """(the asked and open rows toward a frame, the ids of ended rows its ledger has not confirmed)."""
    R = model()
    live = (await db.execute(select(R).where(R.partner_frame == frame, R.state != ENDED).order_by(R.created_at)
                             .execution_options(populate_existing=True))).scalars().all()
    owed = (await db.execute(select(R.id).where(R.partner_frame == frame, R.state == ENDED, R.told_at.is_(None))
                             .order_by(R.ended_at).limit(MAX_IDS))).scalars().all()
    return list(live), [str(i) for i in owed]


async def ledger_pass(*, whole: bool = True) -> Dict[str, Any]:
    """Tell each partner frame's ledger what this frame holds and what it gave up, and take its answer (the module's docstring). `whole`: name
    every asked and open reservation, so that ledger closes what this frame no longer holds, and ask the frames this registry may pay even when
    nothing is held, for their numbers; without it only what was given up is sent, and only where something was in the last ASKED_SECONDS (an
    older one waits for the whole pass: that ledger did not answer). Takes no longer than PASS_SECONDS for all of them. Never raises."""
    R = model()
    try:
        await _swap_letters()
    except Exception as exc:  # noqa: BLE001 - the next pass sees to them
        logger.error("[cross-root] the dead letters of the swaps under reservations could not be seen to: %s", type(exc).__name__)
    lately = () if whole else (R.ended_at > utc_now() - _dt.timedelta(seconds=ASKED_SECONDS),)
    try:
        async with _session() as db:
            may_dial = set(await _dialable(db))
            owed = set((await db.execute(select(R.partner_frame).where(R.state == ENDED, R.told_at.is_(None), *lately).distinct())).scalars().all())
            held = owed & may_dial   # one that cannot be told is not worth a line
            if whole:
                held |= set((await db.execute(select(R.partner_frame).where(R.state != ENDED).distinct())).scalars().all())
                if any(treaty_acts.mode(act) != treaty_acts.OFF for act in PAID_ACTS):
                    held |= may_dial
    except Exception as exc:  # noqa: BLE001
        logger.warning("[cross-root] the reservations could not be read: %s", type(exc).__name__)
        return {"error": type(exc).__name__}

    async def _one(frame: str) -> Dict[str, Any]:
        try:
            if frame not in may_dial:
                return await _no_answer(frame, None)
            try:
                return await asyncio.wait_for(_tell(frame, whole=whole), PASS_SECONDS)
            except asyncio.TimeoutError:
                return await _no_answer(frame, f"no answer in {PASS_SECONDS:g} seconds")
        except Exception as exc:  # noqa: BLE001 - one frame never costs the others
            logger.warning("[cross-root] the pass for %s failed: %s: %s", frame, type(exc).__name__, str(exc)[:160])
            return {"error": type(exc).__name__}
    frames = sorted(held)
    told = dict(zip(frames, await asyncio.gather(*map(_one, frames))))
    if whole:   # after the word of those ledgers, which ends what it can: only the swaps still held are read one by one
        await _close_held_swaps()
        await _sends_came_back()
    await _finish_parts()
    return told


# the acts whose payouts go through a reservation in this build: the ones this registry tells its ledger it serves (acts_on)
PAID_ACTS: Tuple[str, ...] = (treaty_acts.A2A, treaty_acts.GUILD, treaty_acts.CONTRACTS)


def acts_on() -> List[str]:
    """The acts this frame takes promises for now: built to pay across roots, and switched on. Its own ledger reads them with the partner
    list (core/mtls_auth.licence_verdicts_snapshot) and gives no partner frame room for any other."""
    return [act for act in PAID_ACTS if treaty_acts.mode(act) == treaty_acts.ON]


async def _tell(frame: str, *, whole: bool) -> Dict[str, Any]:
    from ..routers import teg_integration as ti
    async with _session() as db:
        live, owed = await _held(db, frame)
    was_open = {r.id for r in live if r.state == OPEN}
    stale = set()
    for r in live:   # no act committed it in all this time: it is given back (one that was committed since the read stays)
        if r.state == ASKED and (utc_now() - aware(r.created_at)).total_seconds() > ASKED_SECONDS:
            if await end(r.id, "its act was never committed", asked_only=True):
                stale.add(r.id)
        elif (r.act == treaty_acts.SEND and r.state == OPEN and r.swap_id is None   # 90-HS: nobody comes back to pay it
                and (utc_now() - aware(r.created_at)).total_seconds() > ASKED_SECONDS):
            async with _session() as own:
                if await give_up(own, r.act, r.reference, "its send stopped before anything left"):
                    stale.add(r.id)
                await own.commit()
    owed = (sorted(stale) + owed)[:MAX_IDS]
    ids = [r.id for r in live if r.id not in stale]
    # the whole list or none: a list that is cut would close what it leaves out
    body: Dict[str, Any] = {"close": owed, "holds": ids if whole and len(ids) <= MAX_IDS else None}
    if body["holds"] is None and not owed:
        return {"asked": False}
    try:
        base = await ti._partner_teg_checked(frame)
        resp = await ti._partner_teg_post(base, LIST_PATH, body, timeout=ASK_TIMEOUT)
    except HTTPException as exc:
        return await _no_answer(frame, why_of(exc.detail, 300))
    except Exception as exc:  # noqa: BLE001
        return await _no_answer(frame, f"no answer ({type(exc).__name__})")
    said = _json(resp)
    if resp.status_code != 200 or not isinstance(said.get("reservations"), dict):
        return await _no_answer(frame, f"HTTP {resp.status_code}: {_sentence(resp, 300)}")
    await _keep_answer(frame, said)
    return {"asked": True, "ok": True, **await _apply(frame, said, owed, was_open)}


def _named(said: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """What an answer says of each reservation it names."""
    given = said.get("reservations") if isinstance(said.get("reservations"), dict) else {}
    return {str(rid): one for rid, one in list(given.items())[:2 * MAX_IDS] if isinstance(one, dict)}


def _credited(swap_id: str, one: Dict[str, Any]) -> bool:
    """Does that ledger name the credit of this very swap as the move it paid? The credit's key comes from the swap's id and goes to that
    ledger with the credit alone, so one that never got the credit cannot name it."""
    from ..routers import teg_integration as ti
    return str(one.get("move") or "") == ti.swap_leg_keys(swap_id)["credit"]


async def _apply(frame: str, said: Dict[str, Any], owed: Collection[str], was_open: Collection[str],
                 goes_on: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Put a ledger's answer on the rows (_rows_say), and the treaty's end on that side on all of them: it ends them, or is kept on them."""
    R = model()
    counts = await _rows_say(frame, _named(said), owed, was_open, goes_on)
    treaty = said.get("treaty") if isinstance(said.get("treaty"), dict) else {}
    state, until = str(treaty.get("state") or ""), _when(treaty.get("until"))
    if state == TREATY_ENDED:
        counts["closed"] += await end_frames([frame], f"the treaty has ended on {frame}: {_clean(treaty.get('why'), 200) or 'no reason given'}",
                                             told=True)
    elif state == TREATY_ACTIVE or (state == TREATY_WINDING_DOWN and until is not None):
        # a wind-down answered without its end leaves the one named last: right after a withdrawal a worker there may not know it yet
        async with _session() as db:
            await db.execute(update(R).where(R.partner_frame == frame, R.state != ENDED)
                             .values(treaty_until=until if state == TREATY_WINDING_DOWN else None).execution_options(synchronize_session=False))
            await db.commit()
    elif state != TREATY_WINDING_DOWN:   # it cannot tell how the treaty stands: as when it gives no answer
        counts["closed"] += await _end_passed(frame)
    return counts


def _ended_there(frame: str) -> str:
    """How the reason of a row begins that this frame's ledger ended."""
    return f"closed by the ledger of {frame}: "


def goes_on_as(rid: str, swap_id: str) -> str:
    """The id under which the room of a reservation goes on when the payout `swap_id` under it never arrived. It is made from the two, so the same
    question names the same one again."""
    return f"crr_{uuid.uuid5(uuid.NAMESPACE_OID, f'{rid} {swap_id}').hex}"


async def _go_on(db: Any, row: Any, rid: str) -> None:
    """Keep the room of a row that has just ended under its new id, in the transaction that ended it: the payment it was promised for can be made
    again. Not when it is kept already."""
    from sqlalchemy import or_
    R = model()
    await db.flush()     # its end first: one row of a payment is open at a time
    if (await db.execute(select(R.id).where(or_(R.id == rid, (R.act == row.act) & (R.reference == row.reference) & (R.state != ENDED))).limit(1))).first():
        return
    db.add(R(id=rid, act=row.act, reference=row.reference, partner_root=row.partner_root, partner_frame=row.partner_frame, payee_did=row.payee_did,
             wallet_did=row.wallet_did, amount=row.amount, currency=row.currency, reserved_amount=row.reserved_amount,
             reserved_currency=row.reserved_currency, cross_root=dict(row.cross_root), state=OPEN, opened_at=utc_now(), treaty_until=row.treaty_until))


# 90-HS: the contract parts (reference_of) that another network's word has just settled, to be written on their contracts. Drained by the
# pass that heard it, outside any pass's time limit; the contract reaper stays the net below (a restart loses this set).
_PARTS: set = set()


async def _finish_parts() -> None:
    while _PARTS:
        reference = _PARTS.pop()
        try:
            from ..background_tasks.contract_reaper import finish_paid
            cid, _, seq = reference.rpartition(":m")
            async with _session() as db:
                await finish_paid(db, cid, int(seq))
        except Exception as exc:  # noqa: BLE001 - the reaper finishes it later
            logger.warning("[cross-root] the contract part %s could not be written as paid now: %s: %s", reference, type(exc).__name__,
                           str(exc)[:160])


async def _rows_say(frame: str, named: Dict[str, Dict[str, Any]], owed: Collection[str], was_open: Collection[str],
                    goes_on: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """What a ledger says of reservations, on their rows: paid and closed ones end, an ended one it no longer holds is confirmed. `was_open`: the
    rows that were open when the list was written: one that ledger does not know yet may have been placed, and its act committed, while the list
    was on its way. A row that ends with a swap under it is named once more by the next list: the swap may have been on its way when that ledger
    closed the row, and then that answer says `paid`.

    Its word `paid` settles a payment, so it counts only where this frame does not know better: the swap has ended with its credit's outcome not
    known (its dead letter is still held at the credit), and the move named is that credit. A swap that runs puts its own end on the row. Any
    other `paid` for a row with a swap changes nothing, and one this frame knows to be wrong is an error in the log.

    `goes_on`: the ids under which that ledger was asked to let the room of a row go on (credit_of_swap). A row it closed for that goes on here
    too, also when an earlier answer that said so was lost and its list ended the row meanwhile. Where that ledger closed the other one since,
    the row says why. Where it says nothing of the other one, it runs an earlier version, which keeps no room for a payment that never arrived:
    the row says that."""
    from ..models import FxRouteDeadLetter as D
    from .fx_held_close import HELD_PHASE
    R = model()
    now, counts = utc_now(), {"paid": 0, "closed": 0, "confirmed": 0}
    arrived: List[Tuple[str, str, str]] = []     # 90-HS: the plain sends this answer settles, told after the commit
    parts: List[str] = []      # 90-HS: the contract parts whose payment it settles: written on the contract in this same step

    def _end(row: Any, reason: str, what: str) -> None:
        row.state, row.reason, row.ended_at = ENDED, _clean(reason, 400), now
        row.told_at = now if reason == PAID or not row.swap_id else None
        counts[what] += 1

    async with _session() as db:
        rows = (await db.execute(select(R).where(R.partner_frame == frame, R.id.in_(list(named))).order_by(R.id).with_for_update())).scalars().all()
        # the letters of their swaps, held too: an administrator's close at the same moment decides before this or after it, never beside it
        letters = {route: (phase, status, stage) for route, phase, status, stage in (await db.execute(
            select(D.route_id, D.phase, D.status, D.swap_stage).where(D.route_id.in_([r.swap_id for r in rows if r.swap_id])).order_by(D.id)
            .with_for_update())).all()}
        for row in rows:
            state, paid_here = str(named[row.id].get("state") or ""), row.state == ENDED and row.reason == PAID
            if state == "paid" and row.swap_id and not paid_here:
                letter = letters.get(row.swap_id)
                if letter == (HELD_PHASE, "pending", "credit") and _credited(row.swap_id, named[row.id]):
                    _end(row, PAID, "paid")   # the swap this frame ran under it was paid: that wins over any other end
                    if row.act == treaty_acts.SEND:
                        arrived.append((row.wallet_did, f"{plain(row.swap_amount or row.amount)} {row.currency}", row.payee_did))
                    elif row.act == treaty_acts.CONTRACTS:
                        parts.append(row.reference)
                elif letter is not None:
                    logger.error("[cross-root] %s says that reservation %s was paid, and swap %s here is %s, %s, stopped at its %s, with another "
                                 "credit than the one it names or none: nothing is settled on that word", frame, row.id, row.swap_id, *letter)
            elif row.state == ENDED:
                if row.id in owed and row.told_at is None and state in ("closed", "paid", "unknown"):
                    row.told_at = now
                    counts["confirmed"] += 1
                    if state == "paid" and not paid_here:
                        logger.error("[cross-root] %s says that reservation %s was paid, and no payout of it was made here", frame, row.id)
            elif state == "paid":
                logger.error("[cross-root] %s says that reservation %s was paid, and no payout of it ran here", frame, row.id)
                _end(row, f"{_ended_there(frame)}it says that a payment was made under it, and none was made from here", "closed")
            elif state == "closed":
                _end(row, f"{_ended_there(frame)}{_clean(named[row.id].get('reason'), 200) or 'no reason given'}", "closed")
            elif state == "unknown" and row.state == OPEN and row.id in was_open:
                _end(row, f"{_ended_there(frame)}it keeps none under this id", "closed")
            again = (goes_on or {}).get(row.id)
            if again and state == "closed" and str(row.reason).startswith(_ended_there(frame)):
                then = named.get(again)
                if then is None:
                    row.reason = _clean(f"{_ended_there(frame)}{_clean(named[row.id].get('reason'), 80) or 'no reason given'}; {NO_ROOM_GOES_ON}", 400)
                elif then.get("state") == OPEN:
                    await _go_on(db, row, again)
                elif then.get("state") == "closed":
                    row.reason = _clean(f"{_ended_there(frame)}{_clean(then.get('reason'), 200) or 'no reason given'}", 400)
        await db.flush()
        await _delivered(db, frame)
        await db.commit()
    for wallet_did, what, payee_did in arrived:
        await _tell_sender("money.send_arrived", wallet_did, "Your send arrived", f"{what} to {payee_did} arrived.")
    _PARTS.update(parts)
    return counts


async def _delivered(db: Any, *frames: str) -> None:
    """Resolve the held dead letters of swaps whose reservation reads paid (toward these frames, else toward any), whenever each of the two was
    written: what the letter was held for is known. In the caller's transaction."""
    from ..models import FxRouteDeadLetter as D
    R = model()
    paid = select(R.swap_id).where(R.state == ENDED, R.reason == PAID, R.swap_id.is_not(None), *([R.partner_frame.in_(frames)] if frames else []))
    ended = (await db.execute(_held_letters(D.route_id.in_(paid)).values(
        status="delivered", resolved_at=utc_now(), last_error="paid: the receiving ledger confirmed the credit")
        .returning(D.route_id, D.origin_did, D.receiver_did, D.amount, D.close_evidence))).all()
    for letter in ended:      # 91-SI: the exchange was made: its record, once, under the exchange's own key
        terms = (letter.close_evidence or {}).get("terms")
        if terms:
            from ..routers.teg_integration import _emit_fx_settled
            _emit_fx_settled(letter.route_id, letter.origin_did, letter.receiver_did,
                             format(Decimal(str(letter.amount)).normalize(), "f"), terms)


async def credit_of_swap(swap_id: str) -> Optional[Dict[str, Any]]:
    """What became of the credit of a swap that paid from a reservation, asked on the ledger that made it or not, in the words of
    services/fx_held_close.read_teg_leg: moved | in_flight | not_run | unreadable. None for a swap that names none: a partner root's frame is
    asked about its reservations alone. The question gives the reservation back, so a credit that did not run cannot run any more, and the
    answer goes on the row as any other does.

    V0687 87-TG: where the units are in escrow the payment is decided again once they are back, also while the treaty winds down, when no new room
    is given. So the question names a new id too: that ledger closes the reservation and lets its room go on under it, in one step."""
    from ..routers import teg_integration as ti
    R = model()
    try:
        async with _session() as db:
            row = (await db.execute(select(R).where(R.swap_id == swap_id).limit(1))).scalars().first()
    except Exception as exc:  # noqa: BLE001
        return {"answer": "unreadable", "why": f"the destination is a frame of a partner root, and the reservation the credit paid from could not "
                                               f"be read here ({type(exc).__name__})"}
    if row is None:
        return None
    who = {"reservation_id": row.id}
    goes_on = {}
    if treaty_acts.units_in_escrow(row.act) and (row.state == OPEN or str(row.reason).startswith(_ended_there(row.partner_frame))):
        goes_on = {row.id: goes_on_as(row.id, swap_id)}     # not for a row that this registry ended: its treaty is over here
    try:
        base = await ti._partner_teg_checked(row.partner_frame)
        resp = await ti._partner_teg_post(base, LIST_PATH, {"close": [row.id], "holds": None, **({"renew": goes_on} if goes_on else {})},
                                          timeout=ASK_TIMEOUT)
    except HTTPException as exc:
        return {"answer": "unreadable", "why": why_of(exc.detail, 300), **who}
    except Exception as exc:  # noqa: BLE001
        return {"answer": "unreadable", "why": f"the ledger of {row.partner_frame} gave no answer ({type(exc).__name__})", **who}
    said = _json(resp) if resp.status_code == 200 else {}
    one = _named(said).get(row.id) or {}
    state = _clean(one.get("state"), 40)
    answer = {"paid": "moved", "taken": "in_flight", "closed": "not_run"}.get(state)
    if answer is None:   # a reservation it never had, or no answer to this question
        return {"answer": "unreadable", "why": f"the ledger of {row.partner_frame} says {state or f'HTTP {resp.status_code}'} of the reservation "
                                               f"the credit paid from", **who}
    if answer == "moved" and not _credited(swap_id, one):
        return {"answer": "unreadable", "why": f"the ledger of {row.partner_frame} says paid of the reservation the credit paid from, and names "
                                               f"another move than that credit", **who}
    await _keep_answer(row.partner_frame, said)
    await _apply(row.partner_frame, said, {row.id}, {row.id}, goes_on)
    again = goes_on.get(row.id)
    if (_named(said).get(again) or {}).get("state") == OPEN:
        who["goes_on_as"] = again
    return {"answer": answer, "executions": [], "move": one.get("move"), **who}


async def _end_passed(frame: str) -> int:
    """End the rows toward a frame once the end of the treaty that it named last has passed."""
    R = model()
    async with _session() as db:
        passed = (await db.execute(select(R.id).where(R.partner_frame == frame, R.state != ENDED, R.treaty_until.is_not(None),
                                                      R.treaty_until <= utc_now()).limit(1))).first()
    return await end_frames([frame], f"the end of the treaty that {frame} named has passed") if passed else 0


async def _no_answer(frame: str, why: Optional[str]) -> Dict[str, Any]:
    """That ledger gave no answer (or is not dialled any more): its rows end only when the end it named last has passed."""
    if why is not None:
        await _keep_answer(frame, {}, error=why)
    return {"asked": why is not None, "ok": False, "error": why or "not dialled: no ACTIVE partner row", "closed": await _end_passed(frame)}


async def end_frames(frames: Iterable[str], reason: str, *, db: Any = None, told: bool = False) -> int:
    """End every asked and open reservation toward these frames: in the caller's transaction (`db`), else in one of its own. `told`: their
    ledgers hold nothing for them any more; one with a swap under it is asked about all the same, while its frame can be dialled."""
    from sqlalchemy import case
    R = model()
    names = sorted({str(f or "").strip().lower() for f in frames} - {""})
    if not names:
        return 0
    values: Dict[str, Any] = {"state": ENDED, "reason": _clean(reason, 400), "ended_at": utc_now()}
    if told:
        values["told_at"] = case((R.swap_id.is_(None), utc_now()), else_=None)
    stmt = (update(R).where(R.partner_frame.in_(names), R.state != ENDED).values(**values).execution_options(synchronize_session=False))
    if db is not None:
        return int((await db.execute(stmt)).rowcount or 0)
    async with _session() as own:
        done = int((await own.execute(stmt)).rowcount or 0)
        await own.commit()
    return done


async def give_back_before_sever(db: Any, frames: Iterable[str], *, timeout: float = 5.0) -> Dict[str, str]:
    """Before this frame cuts the trust with these frames: give back to each ledger what this frame still holds there. Best effort, all at
    once and `timeout` seconds for it, the check of each ledger's identity included: a ledger that is not reached closes them at its own end of
    the treaty. Its answer is the last one there is: a payment it confirms is put on its row before the sever ends the others. Returns what
    each answered; a frame where nothing is held is not asked."""
    from ..routers import teg_integration as ti

    async def _give_back(frame: str, ids: List[str]) -> Any:
        base = await ti._partner_teg_checked(frame)
        return await ti._partner_teg_post(base, LIST_PATH, {"close": ids, "holds": None}, timeout=timeout)

    async def _answer(frame: str, ids: List[str]) -> str:
        try:
            resp = await asyncio.wait_for(_give_back(frame, ids), timeout)
        except HTTPException as exc:
            return why_of(exc.detail, 200)
        except Exception as exc:  # noqa: BLE001
            return f"no answer ({type(exc).__name__})"
        paid = {rid: one for rid, one in _named(_json(resp)).items() if one.get("state") == "paid"} if resp.status_code == 200 else {}
        if paid:
            try:
                await _rows_say(frame, paid, (), ())
            except Exception as exc:  # noqa: BLE001 - the sever goes on
                logger.error("[cross-root] the payments %s confirmed at the sever could not be written: %s", frame, type(exc).__name__)
        return f"HTTP {resp.status_code}"

    held: Dict[str, List[str]] = {}
    for frame in sorted({str(f or "").strip().lower() for f in frames} - {""}):
        live, owed = await _held(db, frame)
        if live or owed:
            held[frame] = ([r.id for r in live] + owed)[:MAX_IDS]
    return dict(zip(held, await asyncio.gather(*(_answer(frame, ids) for frame, ids in held.items()))))


# -- what is open, both ways -------------------------------------------------------------------------------------------------------------

async def own_ledger_peers() -> Dict[str, Dict[str, Any]]:
    """What each frame named on this frame's own ledger moved and holds reserved here: {trust domain: its entry of GET /fx/peers}. Raises when it
    cannot be read."""
    from ..routers import teg_integration as ti
    base, key = os.environ.get("TEG_API_BASE_URL", "http://teg-layer:8080"), os.environ.get("TEG_ADMIN_API_KEY", "")
    resp = await ti._teg_get_with_retry(ti._get_teg_client(), f"{base}{PEERS_PATH}", headers={"Authorization": f"Bearer {key}"}, timeout=10.0)
    resp.raise_for_status()
    return {str(p.get("trust_domain") or "").strip().lower(): p for p in _json(resp).get("peers") or [] if isinstance(p, dict)}


def _names(frames: Collection[str]) -> List[str]:
    return sorted({str(f or "").strip().lower() for f in frames} - {""})


def count_theirs(peers: Dict[str, Any], frames: Collection[str], act: str) -> int:
    """How many these frames have promised to payees here: what they hold open on this frame's ledger (`peers`: own_ledger_peers). Raises when
    that could not be read."""
    count = 0
    for name in _names(frames):
        entry = peers.get(name)
        if entry is None or "open" not in entry:   # no cap on this ledger, or one that keeps no reservations yet: nothing is open here
            continue
        if not isinstance(entry.get("open"), list):
            raise RuntimeError(f"the open reservations of {name} could not be read")
        count += sum(1 for one in entry["open"] if isinstance(one, dict) and one.get("act") == act)
    return count


async def count_open(db: Any, frames: Collection[str], act: str) -> int:
    """How many promised payouts of an act are open toward these frames, in both directions: this frame's own asked and open rows, with the ended
    ones whose swap's outcome is not known, and the reservations these frames hold open on this frame's ledger. Raises when either cannot be
    read: an unread count never ends a treaty early."""
    from sqlalchemy import and_, or_
    R = model()
    names = _names(frames)
    if not names:
        return 0
    unknown = and_(R.swap_id.is_not(None), R.reason.is_distinct_from(PAID))
    ours = len((await db.execute(select(R.id).where(R.partner_frame.in_(names), R.act == act, or_(R.state != ENDED, unknown)))).all())
    return ours + count_theirs(await own_ledger_peers(), names, act)


async def count_open_a2a(db: Any, frames: Collection[str]) -> int:
    """treaty_acts.OPEN_ITEM_COUNTERS' counter for A2A payments."""
    return await count_open(db, frames, treaty_acts.A2A)


async def count_open_guild(db: Any, frames: Collection[str]) -> int:
    """treaty_acts.OPEN_ITEM_COUNTERS' counter for Guild work: the awarded orders whose payout is promised, on either side."""
    return await count_open(db, frames, treaty_acts.GUILD)


async def count_open_contracts(db: Any, frames: Collection[str]) -> int:
    """treaty_acts.OPEN_ITEM_COUNTERS' counter for contracts: the milestones of agreed contracts whose payout is promised (one reservation each), on
    either side."""
    return await count_open(db, frames, treaty_acts.CONTRACTS)


def inbound_for_page(entry: Any, *, currency: str, window_hours: Any) -> Optional[Dict[str, Any]]:
    """What one frame may take out of THIS frame's reserve, for the partners page: its entry of the own ledger's GET /fx/peers. None when that
    ledger names no cap for it, or keeps no reservations yet. `open` is None when they could not be read (`error` says why). Pure."""
    if not isinstance(entry, dict) or "open" not in entry:
        return None
    rows = entry.get("open")
    return {"currency": currency, "window_hours": window_hours, "cap": entry.get("cap"), "moved": entry.get("used"),
            "work_moved": entry.get("work_moved"), "reserved": entry.get("reserved"), "room": entry.get("room"),
            "open": [{"id": one.get("reservation_id"), "act": one.get("act"), "payee_did": one.get("payee_did"), "amount": one.get("amount"),
                      "since": one.get("placed_at")} for one in rows if isinstance(one, dict)] if isinstance(rows, list) else None,
            "error": entry.get("error")}


async def outbound_for_page(db: Any, frames: Collection[str]) -> Dict[str, Dict[str, Any]]:
    """{frame: what THIS frame may take out of that frame's reserve}, for the partners page: its ledger's last answer in its unit and when it
    was given, this registry's own shares of that cap, how the treaty stands there, and the promises asked and open, the oldest first."""
    from ..models import A2APaymentAuthorization as T, CrossRootLedger as L
    from ..routers import teg_integration as ti
    R = model()
    names = _names(frames)
    if not names:
        return {}
    said = {one.trust_domain: one for one in (await db.execute(select(L).where(L.trust_domain.in_(names)))).scalars().all()}
    rows = (await db.execute(select(R).where(R.partner_frame.in_(names), R.state != ENDED).order_by(R.created_at, R.id)
                             .limit(PAGE_ROWS))).scalars().all()
    tokens = [r.reference for r in rows if r.act == treaty_acts.A2A]
    ends = dict((await db.execute(select(T.id, T.expires_at).where(T.id.in_(tokens)))).all()) if tokens else {}
    out: Dict[str, Dict[str, Any]] = {}
    for name in names:
        one = said.get(name)
        numbers = dict(one.numbers) if one is not None and isinstance(one.numbers, dict) else None
        out[name] = {
            "said_at": iso(one.said_at) if one is not None else None, "tried_at": iso(one.tried_at) if one is not None else None,
            "error": one.last_error if one is not None else None,
            "numbers": {"currency": await ti._resolve_peer_currency(db, trust_domain=name), **numbers} if numbers is not None else None,
            "shares": {"work_pct": plain(work_share_pct()), "a2a_pct": plain(act_share_pct(treaty_acts.A2A))},
            "treaty": {"state": one.treaty_state if one is not None else None, "until": iso(one.treaty_until) if one is not None else None,
                       "why": one.treaty_why if one is not None else None},
            "reservations": [{
                "id": r.id, "act": r.act, "reference": r.reference, "state": r.state, "payee_did": r.payee_did, "amount": plain(r.amount),
                "currency": r.currency, "reserved_amount": plain(r.reserved_amount), "reserved_currency": r.reserved_currency,
                "since": iso(r.opened_at or r.created_at), "ends_at": iso(ends.get(r.reference)) if r.act == treaty_acts.A2A else None,
                "waits": r.last_refusal, "swap_id": r.swap_id} for r in rows if r.partner_frame == name]}
    return out


def iso(value: Any) -> Optional[str]:
    value = aware(value)
    return value.astimezone(_dt.timezone.utc).isoformat() if value is not None else None


__all__ = ["ASKED", "OPEN", "ENDED", "PAID", "PAID_ACTS", "acts_on", "margin_pct", "work_share_pct", "act_share_pct", "most", "plain",
           "partner_frame_of", "may_start_refusal", "Promise", "reserve", "open_in", "end", "newest", "paying_from", "assert_served", "treaty_of",
           "past_the_end", "payable", "pay", "free", "came_back", "note_refusal", "settling", "give_up", "Sent", "sent", "take_back", "model",
           "aware", "iso", "utc_now", "why_of", "ledger_pass", "credit_of_swap", "end_frames", "give_back_before_sever", "own_ledger_peers", "count_theirs",
           "count_open", "count_open_a2a", "count_open_guild", "count_open_contracts", "inbound_for_page", "outbound_for_page", "TransferCommitment"]
