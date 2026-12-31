"""90-HS: the job that ends the sends nobody answered.

Every 30 seconds one leader looks at the sends that are out for more than about three and a quarter minutes (services/open_transfers; a request
itself lasts about one, and the claim under its key has to be over: OLD_S). For each, under its row's lock, it asks this registry's ledger what became of the transfer (never anything else: it sends nothing and
refunds nothing):

- arrived: what follows a transfer is written (events, notice, balance rows), the answer under the caller's key becomes the success, the
  payer is told once, the row goes;
- nothing moved: what the spend gate counted goes back, the key is free again, the payer is told once, the row goes;
- not known: it waits, without an end. After an hour the row shows on the administrators' page and in one gauge.

V0690 90-HL: a payment inside this registry (rail "local") is asked of the ledger under its transaction id, with a question that closes
the id, so "nothing moved" holds from then on. When it was made, its events, balance rows, trust signal and fee audit are written here.
A press under its key ends it first, with the same function (end_local_for_press).

91-SI: an exchange between two units (rail "fx") is looked at once no request can still be working on it: its three legs are read by their
keys (services/fx_held_close). Nothing is given back, or called not moved, on one read: a late attempt can still commit after its caller gave
up, so two rounds in a row have to read the same. The credit moved: its record, the answer under the key, the word to the payer. Only the lock moved: a letter
the FX keeper refunds stands in its place, in the same transaction. Nothing moved, or the lock and its refund: nothing was sent. A leg that
cannot be read, is in flight, or disagrees with the store: it waits.

91-SI: a Guild deposit (rail "deposit") whose request is gone is asked of the ledger under its reference. Nothing there: nothing was sent.
There, and its order or bid counts it: the row is left over. There, and nothing counts it: it goes back to who paid it, and they are told
once.

91-SR: a leg of a route out of this registry's @fx_router (rail "delivery") is read at the ledger, never sent: arrived: its record, and
for a second delivery the word to the paying frame; nothing moved: the row goes. And a gateway's claim on a route whose request is gone
is ended by what stands here (routers/teg_integration._fx_hop_claim_end), so that whoever sent the route gets an answer.
A route whose units are on their way through another frame (rail "route") is asked about there again, with the body it was presented with,
until that frame answers: that frame pays a route once.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional, Tuple

import httpx
from sqlalchemy import func, or_, select, text, update

from .. import database
from ..models import Agent, FxRouteDeadLetter, OpenTransfer
from ..services import open_transfers, spend_taken
from ..services.idempotency.cache import DURABLE_CLAIM_RUNNING_S
from ..services.payout_outcome import error_moved_nothing
from . import fx_router_keeper

logger = logging.getLogger(__name__)

EVERY_S = 30
OLD_S = DURABLE_CLAIM_RUNNING_S + 15     # 90-TA: a row is taken only once the claim under its key may be ended
OLD_EXCHANGE_S = 300  # 91-SI: an exchange's own steps take longer (services/fx_held_close.YOUNG_SECONDS)
SECOND_READ_S = 20    # 91-SI: two equal reads count as two only when at least this long lies between them
WAITING_S = 3600     # from here a row is shown to the administrators and counted in the gauge
_PER_ROUND = 100
HELD_AGAIN_S = 600     # 91-SI: a held exchange that could not be closed is not read again for this long
HELD_PER_ROUND = 5     # 91-SI: held exchanges one round reads, each of them twice on every ledger
ROUTE_ASK_S = 60       # 91-SR: a route on its way is asked about again this often
ROUTES_PER_ROUND = 5   # 91-SR: routes asked about in one round: the other side may work on each as long as on a new one
_held_read: dict = {}  # letter id -> (when it was last read, what it said then)

try:
    from prometheus_client import Gauge
    WAITING = Gauge("open_transfers_waiting", "Sends that are out for more than an hour without a known end",
                    multiprocess_mode="livemostrecent")
except Exception:  # pragma: no cover
    WAITING = None

_running = False


async def sweep_once() -> None:
    """One round over the sends that are out."""
    async with database.AsyncSessionLocal() as db:
        ids = [r[0] for r in (await db.execute(text(
            "SELECT transfer_id FROM open_transfers WHERE rail <> :route AND sent_at < now() - make_interval(secs => CASE WHEN rail IN "
            "(:exchange, :deposit, :delivery) "
            "THEN CAST(:old_exchange AS double precision) ELSE CAST(:old AS double precision) END) "
            "ORDER BY asked_at ASC NULLS FIRST, sent_at, transfer_id LIMIT :n"),
            {"old": OLD_S, "old_exchange": max(OLD_EXCHANGE_S, OLD_S), "exchange": open_transfers.RAIL_EXCHANGE, "deposit": open_transfers.RAIL_DEPOSIT,
             "delivery": open_transfers.RAIL_DELIVERY, "route": open_transfers.RAIL_ROUTE, "n": _PER_ROUND})).all()]
    for transfer_id in ids:
        try:
            if await _one(transfer_id) == "unread":
                break     # a ledger that does not answer: the round ends here, and the row just asked goes to the back
        except Exception as e:  # noqa: BLE001  one send that cannot be ended must not stop the others
            logger.error("[90-HS] the send %s could not be ended this round: %s: %s", transfer_id, type(e).__name__, e, exc_info=True)
    try:
        await _close_held_letters()
    except Exception as e:  # noqa: BLE001
        logger.error("[91-SI] the held exchanges could not be read this round: %s: %s", type(e).__name__, e)
    try:
        await _follow_routes()
    except Exception as e:  # noqa: BLE001
        logger.error("[91-SR] the routes on their way could not be asked about this round: %s: %s", type(e).__name__, e)
    await _end_claims()     # after the rows: a delivery read in this round is recorded before its claim is looked at
    await _count_waiting()


async def _close_held_letters() -> None:
    """91-SI: a held exchange between two ledgers of one root is asked about by itself, as an administrator asks
    (services/fx_held_close.close_held: every leg by its key, twice, and nothing is closed on a read that could not be made). One
    into a partner root's network is the cross-root pass's to ask."""
    from ..services import fx_held_close as held
    D = FxRouteDeadLetter
    async with database.AsyncSessionLocal() as db:
        ids = (await db.execute(select(D.id).where(
            D.phase == held.HELD_PHASE, D.status == "pending", D.claimed_by.is_(None), D.cross_root.is_(None),
            D.created_at < func.now() - text(f"interval '{OLD_EXCHANGE_S} seconds'")).order_by(D.created_at, D.id)
            .limit(_PER_ROUND))).scalars().all()
    now = time.monotonic()
    for gone in set(_held_read) - set(ids):
        _held_read.pop(gone)
    for letter in [i for i in ids if i not in _held_read or now - _held_read[i][0] >= HELD_AGAIN_S][:HELD_PER_ROUND]:
        before = _held_read.get(letter, (0.0, None))[1]
        _held_read[letter] = (now, before)
        try:
            async with database.AsyncSessionLocal() as db:
                await held.close_held(db, letter, actor="system:fx_held",
                                      reason="read again by the job, leg by leg under the exchange's own keys")
        except held.CloseRefused as refused:
            said = str(refused.sentence)[:300]
            _held_read[letter] = (now, said)
            if said != before:      # why it stays is said once, and again when that changes
                logger.warning("[91-SI] the held exchange of letter %s stays held: %s", letter, said)
        except Exception as e:  # noqa: BLE001  one letter never costs the others
            logger.error("[91-SI] the held exchange of letter %s could not be read: %s: %s", letter, type(e).__name__, e,
                         exc_info=True)


async def _follow_routes() -> None:
    """91-SR: routes whose units are on their way through another frame and whose request is gone."""
    T = OpenTransfer
    async with database.AsyncSessionLocal() as db:
        ids = (await db.execute(select(T.transfer_id).where(
            T.rail == open_transfers.RAIL_ROUTE, T.sent_at < func.now() - text(f"interval '{OLD_EXCHANGE_S} seconds'"),
            or_(T.asked_at.is_(None), T.asked_at < func.now() - text(f"interval '{ROUTE_ASK_S} seconds'")))
            .order_by(T.asked_at.asc().nulls_first(), T.sent_at, T.transfer_id).limit(ROUTES_PER_ROUND))).scalars().all()
    async def asked(transfer_id: str) -> None:
        try:
            await _one_route(transfer_id)
        except Exception as e:  # noqa: BLE001  one route never costs the others
            logger.error("[91-SR] the route of row %s could not be asked about: %s: %s", transfer_id, type(e).__name__, e, exc_info=True)

    # side by side, each in sessions of its own: a silent other side costs a round one wait, not five
    await asyncio.gather(*(asked(t) for t in ids))


async def _one_route(transfer_id: str) -> str:
    """91-SR: the next frame is asked about the route again, with what it was asked the first time: it answers from its claim and pays
    nothing twice. No lock is held while it is asked (the answer may take as long as a route does); the answer is applied to a row that
    still stands. "not_known": it stays, and is asked again."""
    from ..routers import teg_integration as ti
    T = OpenTransfer
    async with database.AsyncSessionLocal() as db:
        row = (await db.execute(select(T).where(T.transfer_id == transfer_id, T.rail == open_transfers.RAIL_ROUTE))).scalar_one_or_none()
        if row is None:
            return "gone"
        send, payer, receiver, amount = dict(row.send or {}), row.payer_did, row.receiver_did, row.amount
        row.asked_at = datetime.now(timezone.utc)
        await db.commit()
    if send.get("kind") == "ingress":
        return await _one_ingress(transfer_id, send, payer, receiver, amount)
    if not send.get("recorded"):     # the exchange's record, under its own key
        record = ti._emit_fx_settled(transfer_id, payer, receiver, amount, send, wait=True)
        if record is None or await record:
            await open_transfers.note_send(transfer_id, recorded=True)
    async with database.AsyncSessionLocal() as db:
        onward = await ti._fx_route_ask_again(db, send)
    if ti._route_unanswered(onward):
        return "not_known"
    body, settled = send["onward"], onward.get("status") == "settled"
    local_ccy, dest_ccy, net = send["source_currency"], send["dest_currency"], send["net"]
    route_id, final = body["route_id"], body["final_receiver_did"]
    if send.get("claim"):            # a gateway that converted and forwarded: its claim answers the sender
        if settled:
            result = ti._fx_route_hop_result(ti._fx_route_core_hop(local_ccy, dest_ccy, transfer_id, amount, net), onward,
                                             fx_credited=net, dest_ccy=dest_ccy, gd_teg=send.get("target_teg_id"))
            await open_transfers.end_leg(transfer_id, send["claim"], onward=result)
            return "arrived"
        async with database.AsyncSessionLocal() as db:
            stands = await ti._fx_route_hop_parked(
                db, route_id=route_id, origin_did=body["origin_did"], amount=net, currency=dest_ccy, parked_at_did=receiver,
                origin_teg_id=body.get("origin_teg_id"), origin_registry_id=body.get("origin_registry_id"), receiver_did=final,
                memo=body.get("memo") or "", swap_id=transfer_id)
        return "parked" if stands else "not_known"
    about = dict(route_id=route_id, sender_did=payer, receiver_did=final, amount=amount, local_ccy=local_ccy, dest_ccy=dest_ccy,
                 gd_reg=send["target_registry_id"], gd_router=receiver, swap_id=transfer_id, fx_credited=net,
                 origin_agent_spiffe=body.get("origin_agent_spiffe") or "")
    if not settled:
        async with database.AsyncSessionLocal() as db:
            stands = await ti._fx_route_origin_parked(db, memo=body.get("memo") or "", **about)
        return "parked" if stands else "not_known"
    async with database.AsyncSessionLocal() as db:
        row = (await db.execute(select(T).where(T.transfer_id == transfer_id).with_for_update())).scalar_one_or_none()
        if row is None:
            return "gone"
        credited, _dest_final = await ti._fx_route_origin_settled(onward=onward, **about)
        await _settle_key(row, ti.CrossRegistryTransferResponse(
            transfer_id=route_id, status="completed", sender_did=payer, receiver_did=final, amount=amount, fee_amount=None,
            credited_amount=str(credited), source_teg=send.get("source_teg"), target_teg=onward.get("dest_teg", "") or "",
            transaction_hash=route_id, timestamp=row.sent_at.isoformat()).model_dump(mode="json"))
        who = row.actor_did or payer
        await db.delete(row)
        await db.commit()
    logger.warning("[91-SR] the route %s arrived; its request is gone", route_id)
    await _tell("money.send_arrived", who, title="Your send arrived",
                message=f"{amount} {local_ccy} to {final} arrived. The answer had been lost; the record is complete now.")
    return "arrived"


async def _one_ingress(transfer_id: str, send: dict, payer: str, gw_router: str, amount: str) -> str:
    """91-SR: an operator's route whose request is gone, or had no answer. The ingress is read at the ledger, never sent: it moved
    nothing: what was counted goes back; it arrived: the gateway is asked about the route with what it was asked the first time, and the
    row ends by its answer."""
    from ..routers import teg_integration as ti
    T = OpenTransfer
    body = send["onward"]
    route_id, final, local_ccy = body["route_id"], body["final_receiver_did"], send["source_currency"]

    async def _mine(db):
        return (await db.execute(select(T).where(T.transfer_id == transfer_id).with_for_update())).scalar_one_or_none()

    if not send.get("arrived"):
        outcome = await ti.ledger_record_outcome(send["leg_id"], send["leg_ends"], unread="unread")
        if outcome == "nothing_moved":
            async with database.AsyncSessionLocal() as db:
                row = await _mine(db)
                if row is not None:
                    await _nothing_moved(db, row, to=final)
            return "nothing_moved"
        if outcome != "arrived":
            return "not_known"
        # the leg's own events, under their own keys: written twice they are one
        await ti._emit_cross_registry_events(payer, gw_router, amount, f"fxroute:{route_id}:ingress", send["leg_id"], send["leg_id"],
                                             ti._get_local_teg_id(), send["target_teg_id"])
        facts = {"arrived": True, "net": _leg_credit(amount), "ingress_tx": send["leg_id"]}
        send = {**send, **facts}
        await open_transfers.note_send(transfer_id, **facts)
    async with database.AsyncSessionLocal() as db:
        onward = await ti._fx_route_ask_again(db, send)
    if ti._route_unanswered(onward):
        return "not_known"
    about = dict(route_id=route_id, sender_did=payer, receiver_did=final, amount=amount, ing_credited=send["net"],
                 ing_tx=send.get("ingress_tx"), local_ccy=local_ccy, gw_router=gw_router,
                 origin_agent_spiffe=body.get("origin_agent_spiffe") or "")
    async with database.AsyncSessionLocal() as db:
        row = await _mine(db)
        if row is None:
            return "gone"
        who = row.actor_did or payer
        if onward.get("status") != "settled":
            refusal = await ti._fx_route_op_refused(db, onward=onward, **about)
            if error_moved_nothing(refusal.status_code, refusal.detail):      # it reached nobody and is back with its payer
                await _nothing_moved(db, row, given_back=True, to=final)
                return "returned"
            await db.delete(row)      # parked or held further on: what was counted stands, and the key keeps what it has
            await db.commit()
            return "parked"
        credited = await ti._fx_route_op_settled(onward=onward, **about)
        await _settle_key(row, ti.CrossRegistryTransferResponse(
            transfer_id=route_id, status="completed", sender_did=payer, receiver_did=final, amount=amount, fee_amount=None,
            credited_amount=str(credited), source_teg=ti._get_local_teg_id(), target_teg=onward.get("dest_teg", "") or "",
            transaction_hash=route_id, timestamp=row.sent_at.isoformat()).model_dump(mode="json"))
        await db.delete(row)
        await db.commit()
    logger.warning("[91-SR] the route %s arrived; its request is gone", route_id)
    await _tell("money.send_arrived", who, title="Your send arrived",
                message=f"{amount} {local_ccy} to {final} arrived. The answer had been lost; the record is complete now.")
    return "arrived"


async def _end_claims() -> None:
    """91-SR: a gateway's claims on routes that no request is working on any more."""
    from ..routers import teg_integration as ti
    async with database.AsyncSessionLocal() as db:
        # in no order, so that claims which wait for something never keep the others from being looked at
        ids = [r[0] for r in (await db.execute(text(
            "SELECT route_id FROM fx_route_hop_claims WHERE settled_at IS NULL AND claimed_at < now() - make_interval(secs => :old) "
            "ORDER BY random() LIMIT :n"), {"old": float(OLD_EXCHANGE_S), "n": _PER_ROUND})).all()]
    for route_id in ids:
        try:
            await ti._fx_hop_claim_end(route_id)
        except Exception as e:  # noqa: BLE001
            logger.error("[91-SR] the claim on route %s could not be ended this round: %s: %s", route_id, type(e).__name__, e,
                         exc_info=True)


async def _count_waiting() -> None:
    if WAITING is None:
        return
    async with database.AsyncSessionLocal() as db:
        WAITING.set((await db.execute(select(func.count()).select_from(OpenTransfer).where(
            OpenTransfer.sent_at < func.now() - text(f"interval '{WAITING_S} seconds'")))).scalar() or 0)


async def _one(transfer_id: str, *, given_back: bool = False) -> Optional[str]:
    from ..routers import teg_integration as ti
    async with database.AsyncSessionLocal() as db:     # holds the row: a request that ends the same send waits for this round
        row = (await db.execute(select(OpenTransfer).where(OpenTransfer.transfer_id == transfer_id)
                                .with_for_update(skip_locked=True))).scalar_one_or_none()
        if row is None:
            return None
        if row.rail == open_transfers.RAIL_LOCAL:
            return (await _one_local(db, row))[0]
        if row.rail == open_transfers.RAIL_EXCHANGE:
            return await _one_exchange(db, row)
        if row.rail == open_transfers.RAIL_DEPOSIT:
            return await _one_deposit(db, row)
        if row.rail == open_transfers.RAIL_DELIVERY:
            return await _one_delivery(db, row)
        outcome = await ti.ledger_record_outcome(transfer_id, row.ends_at.isoformat(), unread="unread")
        row.asked_at = datetime.now(timezone.utc)
        if outcome == "arrived":
            await _arrived(db, row)
        elif outcome == "nothing_moved":
            await _nothing_moved(db, row, given_back=given_back)
        else:
            row.said = "not_known"
            await db.commit()
        return outcome


async def end_now(transfer_id: str) -> None:
    """The administrators' act has just changed what the ledger says of this send: its row, if it has one, is ended now
    instead of at the next round. Never raises."""
    try:
        await _one(transfer_id, given_back=True)
    except Exception as e:  # noqa: BLE001  the next round ends it
        logger.warning("[90-HS] the send %s is left to the next round: %s: %s", transfer_id, type(e).__name__, e)


async def _arrived(db, row: OpenTransfer) -> None:
    from ..routers import teg_integration as ti
    send = dict(row.send or {})
    receiver, amount, message = row.receiver_did, row.amount, row.message
    if receiver is None or amount is None:     # a row read in from an earlier version's kept answer: the ledger's record names them
        record = await ti.ledger_record(row.transfer_id)
        receiver, amount, message = record.get("receiver_did"), record.get("amount"), record.get("memo")
        if not receiver or not amount:
            row.said = "arrived_unrecorded"    # an older ledger names neither: it stays for the administrators
            await db.commit()
            return
    async with database.AsyncSessionLocal() as work:
        payer: Optional[Agent] = (await work.execute(select(Agent).where(Agent.did == row.payer_did))).scalar_one_or_none()
        headers = None
        if payer is not None:
            try:
                headers = ti.prepare_teg_headers(await ti.get_teg_token_for_agent(payer.id, row.payer_did))
            except Exception as e:  # noqa: BLE001  the balance row is read again later; the record does not wait for it
                logger.warning("[90-HS] no sign-in for the payer of %s: %s", row.transfer_id, type(e).__name__)
        async with httpx.AsyncClient(verify=ti.get_httpx_verify()) as client:
            await ti.record_two_phase_success(client, headers, payer, row.payer_did, receiver, amount, message, send, row.transfer_id,
                                              work)
    answer = ti.two_phase_completed(send, row.payer_did, receiver, amount, row.transfer_id).model_dump(mode="json")
    await _settle_key(row, answer)
    payer_did, actor_did, transfer_id = row.payer_did, row.actor_did, row.transfer_id
    await db.delete(row)
    await db.commit()
    logger.warning("[90-HS] the send %s arrived; its answer had been lost. What follows it is written", transfer_id)
    await _tell("money.send_arrived", actor_did or payer_did,
                title="Your send arrived",
                message=f"{amount} units to {receiver} arrived. The answer had been lost; the record is complete now.")


async def _nothing_moved(db, row: OpenTransfer, *, given_back: bool = False, tell: bool = True, to: Optional[str] = None) -> None:
    taken = spend_taken.from_row(row.taken)
    if taken:
        await spend_taken.give_back_within(db, taken)
    payer_did, actor_did, transfer_id = row.payer_did, row.actor_did, row.transfer_id
    receiver, amount = to or row.receiver_did, row.amount        # `to`: whom the payer meant, where the row's receiver is a station
    await _free_key(db, row)
    await db.delete(row)
    await db.commit()
    if taken:
        await spend_taken.uncount(taken)
    logger.warning("[90-HS] the send %s moved nothing; its answer had been lost", transfer_id)
    if not tell:
        return
    what = f"{amount} units to {receiver}" if amount and receiver else "A send"
    title, end = (("Your send did not arrive", "it did not arrive, the units are back with you") if given_back
                  else ("Nothing was sent", "nothing was sent. You can send it again"))
    await _tell("money.send_not_sent", actor_did or payer_did, title=title, message=f"{what}: {end}.")


async def _one_local(db, row: OpenTransfer, *, tell: bool = True) -> Tuple[str, Optional[dict]]:
    """A payment inside this registry, its row locked: ("arrived", its answer), ("nothing_moved", None), or it stays (("unread", None)
    where the ledger gave no answer, else ("not_known", None)). Only a ledger known to take ids may end it with "never"."""
    from ..routers import teg_integration as ti
    send = dict(row.send or {})
    ids = bool(send.get("ids"))
    word, facts = await ti.ledger_move_outcome(row.transfer_id, row.payer_did, row.receiver_did, row.amount, send.get("fee"), close=ids)
    row.asked_at = datetime.now(timezone.utc)
    if word == "moved":
        return "arrived", await _local_arrived(db, row, facts, tell=tell)
    if word == "never" and ids:
        await _nothing_moved(db, row, tell=tell)
        return "nothing_moved", None
    if word == "other_move":
        if row.said != word:
            logger.error("[90-HL] another move stands under the id of the payment %s; it waits for an administrator", row.transfer_id)
        row.said = word
    else:
        row.said = "not_known"
    await db.commit()
    return ("unread" if word == "unread" else "not_known"), None


async def _read_again(db, row: OpenTransfer, said: str) -> str:
    """91-SI: what this round read is noted, and nothing else happens: the next round acts if it reads the same."""
    row.asked_at, row.said = datetime.now(timezone.utc), said
    await db.commit()
    return "not_known"


def _just_read(row: OpenTransfer) -> bool:
    """91-SI: the read this one would confirm is too young to be confirmed: the row is left as it is."""
    return row.asked_at is not None and row.asked_at > datetime.now(timezone.utc) - timedelta(seconds=SECOND_READ_S)


async def _deposit_counted(db, row: OpenTransfer, send: dict) -> Optional[bool]:
    """91-SI: does the deposit's order, or the bid of its payer, count it? None: a bid holds the order's lock, so its row is not read yet."""
    oid = send["order_id"]
    order = (await db.execute(text("SELECT id FROM guild_work_orders WHERE id = :o"), {"o": oid})).first()
    if send.get("kind") == "bounty" or order is None:
        return order is not None
    # the order's lock, as a bid takes it: never waited for, because the bid that holds it may be waiting for this row
    if (await db.execute(text("SELECT id FROM guild_work_orders WHERE id = :o FOR UPDATE SKIP LOCKED"), {"o": oid})).first() is None:
        return None
    return (await db.execute(text("SELECT 1 FROM guild_bids WHERE order_id = :o AND bidder_did = :d AND stake_escrow_ref = :r"),
                             {"o": oid, "d": row.payer_did, "r": f"guildref:{oid}:{send['leg']}"})).first() is not None


async def _one_deposit(db, row: OpenTransfer) -> Optional[str]:
    """91-SI: a Guild deposit whose request is gone, its row locked. The ledger reads and the return run in a session of their own, so that
    the row stays locked until it ends: a repeat of the request waits for it (open_transfers.keep)."""
    from ..services import escrow, guild_escrow
    from ..services.forensic_readers import ReadFailed
    if row.sent_at > datetime.now(timezone.utc) - timedelta(seconds=OLD_EXCHANGE_S):
        return None          # a repeat of its request took it since the round began
    send = dict(row.send or {})
    oid = send["order_id"]
    ref, back_ref = f"guildref:{oid}:{send['leg']}", f"guildref:{oid}:{send['back']}"
    returning = row.said == open_transfers.RETURNING

    async def _stays(said: str) -> str:
        row.asked_at, row.said = datetime.now(timezone.utc), open_transfers.RETURNING if returning else said
        await db.commit()
        return "unread" if said == "unread" else "not_known"

    async with database.AsyncSessionLocal() as other:
        try:
            moved = await escrow.moved_under(other, [ref, back_ref])
        except ReadFailed as e:
            logger.warning("[91-SI] the deposit %s: the ledger could not be read: %s", ref, e)
            return await _stays("unread")
        if ref not in moved:
            if returning:
                logger.error("[91-SI] the deposit %s: the ledger no longer shows what is on its way back: it stays", ref)
                return await _stays("disagree")
            if row.said != "nothing_there":
                return await _read_again(db, row, "nothing_there")
            if _just_read(row):
                return "not_known"
            await _nothing_moved(db, row, tell=False)
            return "nothing_moved"
        counted = await _deposit_counted(db, row, send)
        if counted is None:
            return await _stays("waiting")
        if counted:
            await db.delete(row)
            await db.commit()
            return "arrived"
        amount = Decimal(str(row.amount))
        if moved[ref] != amount:
            logger.error("[91-SI] the deposit %s: the ledger holds %s, its row says %s: it stays", ref, moved[ref], amount)
            return await _stays("disagree")
        if back_ref in moved and moved[back_ref] != amount:
            # not the whole deposit: the ledger pays a return in two steps where the fee account holds a part of it
            logger.error("[91-SI] the deposit %s: %s of %s went back: it stays for an administrator", ref, moved[back_ref], amount)
            row.asked_at, row.said = datetime.now(timezone.utc), open_transfers.RETURNING
            await db.commit()
            return "not_known"
        if not returning:
            if row.said != "uncounted":
                return await _read_again(db, row, "uncounted")
            if _just_read(row):
                return "not_known"
            if back_ref not in moved:
                # written and committed before the return leaves: from here no request takes this row or writes on this deposit
                row.asked_at, row.said = datetime.now(timezone.utc), open_transfers.RETURNING
                await db.commit()
                return "not_known"
        if back_ref not in moved:
            try:
                await guild_escrow.escrow_payout(other, row.payer_did, amount, oid, send["back"])
            except Exception as e:  # noqa: BLE001
                logger.warning("[91-SI] the deposit %s is not back yet: %s: %s", ref, type(e).__name__, getattr(e, "message", None) or e)
                return await _stays("return_failed")
    who, unit, what = row.actor_did or row.payer_did, send.get("unit") or "units", "bid" if send.get("kind") != "bounty" else "post"
    from ..routers.guild import _amount_words
    words = _amount_words(amount)
    await _nothing_moved(db, row, tell=False)          # what was counted goes back, the key is free, the row goes
    logger.warning("[91-SI] the deposit %s of a %s that was not completed went back to its payer", ref, what)
    which = f'"{send["title"]}"' if send.get("title") else oid
    await _tell("money.send_not_sent", who, title="Your deposit came back",
                message=f"{words} {unit} for the order {which}: your {what} was not completed, the units are back on the account that "
                        f"paid them.")
    return "nothing_moved"


async def _one_delivery(db, row: OpenTransfer) -> str:
    """91-SR: a leg of a route out of this registry's @fx_router whose request is gone, its row locked. What became of it is read at
    the ledger and nothing is sent. Records and the claim are written in sessions of their own, so that the row stays locked until it
    goes."""
    from ..routers import teg_integration as ti
    send = dict(row.send or {})
    route_id, kind, local = send["route_id"], send["kind"], bool(send.get("local"))
    if local:
        ids = send.get("ids")
        if ids is None:
            ids = await ti.ledger_takes_ids() is True
        # the id is closed only where the units then go back to where they came from. Where this registry delivers again under it
        # (`again`), it is only asked: nothing so far, and a late first try and the second delivery are one move by the id
        again = bool(send.get("again"))
        word, _facts = await ti.ledger_move_outcome(send["move_id"], row.payer_did, row.receiver_did, row.amount, None,
                                                    close=bool(ids) and not again)
        nothing = ids and (word == "never" or (again and word == "none"))
        outcome = "arrived" if word == "moved" else "nothing_moved" if nothing else word
        leg = send["move_id"]
    else:
        leg = send["leg_id"]
        outcome = await ti.ledger_record_outcome(leg, send["leg_ends"], unread="unread")
    row.asked_at = datetime.now(timezone.utc)

    async def _stays(said: str) -> str:
        row.said = said
        await db.commit()
        return "unread" if outcome == "unread" else "not_known"

    if outcome not in ("arrived", "nothing_moved"):
        return await _stays("not_known")
    credited = row.amount
    if outcome == "arrived":
        if not local:          # the leg's own events, under their own keys: written twice they are one
            await ti._emit_cross_registry_events(row.payer_did, row.receiver_did, row.amount, row.message, leg, leg,
                                                 ti._get_local_teg_id(), send["target_teg_id"])
            credited = _leg_credit(row.amount)
        if kind == "refund":
            await open_transfers.note_claim(db, route_id, refunded=True)     # commits with the row's removal
        elif kind == "dead-letter-refund":                                   # the keeper's return: its letter ends, with the row
            held = (await db.execute(select(FxRouteDeadLetter.amount).where(FxRouteDeadLetter.route_id == route_id))).scalar()
            alone = held is not None and Decimal(str(row.amount)) == Decimal(str(held))      # 91-SR: the fees did not go along
            await db.execute(update(FxRouteDeadLetter).where(FxRouteDeadLetter.route_id == route_id, FxRouteDeadLetter.status != "refunded")
                             .values(status="refunded", resolution_tx=leg, resolved_at=datetime.now(timezone.utc),
                                     last_error=ti.FX_FEES_NOT_BACK if alone else None))
        else:
            async with database.AsyncSessionLocal() as other:
                if not await ti._record_fx_delivery(
                        other, route_id=route_id, receiver_did=row.receiver_did, amount=credited,
                        currency=send.get("currency") or ti._local_frame_currency(),
                        kind="recovery" if kind == "recovery" else "egress-local" if local else "egress", tx_id=leg):
                    return await _stays("arrived_unrecorded")
    if kind == "recovery":     # a second delivery: the frame that paid for the route waits to hear it
        async with database.AsyncSessionLocal() as other:
            if outcome == "arrived":
                await fx_router_keeper.end_not_sent(other, route_id, leg)
                told = await fx_router_keeper.tell_origin(other, send.get("origin_peer"), row.payer_did, route_id, "swept", tx=leg,
                                                          credited=fx_router_keeper._units(credited))
            else:
                told = await fx_router_keeper.tell_origin(other, send.get("origin_peer"), row.payer_did, route_id, "released",
                                                          err="the second delivery did not happen")
        if not told:
            return await _stays("not_told")
    transfer_id = row.transfer_id
    await db.delete(row)
    await db.commit()
    logger.warning("[91-SR] the %s leg of route %s (row %s) %s; its request is gone", kind, route_id, transfer_id,
                   "had arrived" if outcome == "arrived" else "had moved nothing")
    return outcome


def _leg_credit(amount) -> str:
    """What a route's one-to-one leg leaves its receiver (routers/teg_integration._fx_route_1to1_2pc): the amount less 0.5 %."""
    sent = Decimal(str(amount))
    return str(sent - (sent * Decimal("0.5") / Decimal("100")).quantize(Decimal("0.000001")))


def _of_a_route(row: OpenTransfer) -> bool:
    return bool((row.send or {}).get("route"))


def _tells(row: OpenTransfer) -> bool:
    """91-SI: whom a cut exchange concerns. A payout of this registry's escrow is the order's to say, and a gateway's exchange for a route
    is not its payer's: the payer of a route sits on another registry. (A route that starts here has its payer here.)"""
    return not (row.send or {}).get("escrow") and not (row.send or {}).get("claim")


def _sent_to(send: dict) -> tuple:
    """91-SI: (TEG, registry): the names the credit was sent to."""
    return (send.get("peer_teg_id") or send.get("target_teg_id"), send.get("peer_registry_id") or send.get("target_registry_id"))


async def _one_exchange(db, row: OpenTransfer) -> str:
    """91-SI: an exchange whose request is gone, its row locked. Its legs are read by their keys and it ends by what they say; nothing is
    sent from here. "not_known" leaves it, without ending the round: another ledger's silence says nothing about the others."""
    from ..services import fx_held_close as held
    if row.sent_at > datetime.now(timezone.utc) - timedelta(seconds=OLD_EXCHANGE_S):
        return None          # its request looked at it since the round began (open_transfers.touch)
    send = dict(row.send or {})
    teg_id, registry_id = _sent_to(send)
    legs = await held.read_exchange(row.transfer_id, row.sent_at, dest_teg_id=teg_id, dest_registry_id=registry_id,
                                    dest_partner=bool(send.get("cross_root")), dest_frame=send.get("dest_frame"),
                                    receiver_did=row.receiver_did)
    outcome, sentence, _leg = held.decide("credit", legs)
    answered = row.said == "answered"      # its request had the success: no later read takes that back
    if outcome == "made" and send.get("onward"):     # 91-SR: the route goes on from here (_follow_routes)
        row.rail, row.said, row.asked_at = open_transfers.RAIL_ROUTE, None, None
        await open_transfers.note_converted(db, open_transfers.RAIL_EXCHANGE, send)
        await db.commit()
        logger.warning("[91-SR] the exchange %s was made; its route goes on", row.transfer_id)
        return "arrived"
    if outcome == "made" and not _of_a_route(row):
        return await _exchange_settled(db, row, send, legs)
    if outcome in ("nothing_owed", "refundable") and not answered:
        if row.said != outcome:
            return await _read_again(db, row, outcome)
        if _just_read(row):
            return "not_known"
        if outcome == "nothing_owed":
            await _nothing_moved(db, row, tell=_tells(row))
            return "nothing_moved"
        return await _exchange_to_keeper(db, row, send, legs, sentence)
    # 91-SR: the units of a route's exchange are not at their receiver with this: the row is the last trace of them, and it stays
    said = "answered" if answered else "route_waits" if outcome == "made" else outcome
    if row.said != said and outcome != "made":
        logger.warning("[91-SI] the exchange %s stays: %s", row.transfer_id, sentence)
    row.asked_at, row.said = datetime.now(timezone.utc), said
    await db.commit()
    return "not_known"


async def _exchange_to_keeper(db, row: OpenTransfer, send: dict, legs: dict, sentence: str) -> str:
    """Only the lock moved: in one transaction the row goes, what was counted goes back, and a letter stands that the FX keeper refunds on
    the swap's own refund leg (it tells the payer when the units are back)."""
    from ..routers import teg_integration as ti
    transfer_id = row.transfer_id
    taken = spend_taken.from_row(row.taken)
    if taken:
        await spend_taken.give_back_within(db, taken)
    teg_id, registry_id = _sent_to(send)
    await _free_key(db, row)     # the credit was never sent: the key is free whether or not the letter stands this round
    stands = await ti._record_fx_dead_letter(
        db, route_id=transfer_id, origin_did=row.payer_did, amount=row.amount, currency=send.get("source_currency"),
        parked_at_did="@fx_reserve", phase="swap_refundable", origin_teg_id=send.get("source_teg"),
        origin_registry_id=send.get("source_registry_id"), receiver_did=row.receiver_did, note=f"handed to the keeper: {sentence}",
        swap_stage="credit", dest_teg_id=teg_id, dest_registry_id=registry_id,
        cross_root=send.get("cross_root"), began=row.sent_at, ends_row=transfer_id,
        closed={"by": "system:fx_open", "why": "the request ended between the lock and the credit",
                "evidence": {"read_by": "system:fx_open", "swap_id": transfer_id, "legs": legs, "outcome": "refundable",
                             "sentence": sentence, "tell": (row.actor_did or row.payer_did) if _tells(row) else None,
                             "at": datetime.now(timezone.utc).isoformat()}})
    if not stands:          # nothing was written, and the row stays with what it holds: the next round asks again
        return "not_known"
    if taken:
        await spend_taken.uncount(taken)
    logger.warning("[91-SI] the exchange %s stopped after its lock; the FX keeper returns the units", transfer_id)
    return "nothing_moved"


async def _exchange_settled(db, row: OpenTransfer, send: dict, legs: dict) -> str:
    """The credit moved: the exchange happened. Its record, the answer under the caller's key, the word to the payer, then the row goes."""
    from ..routers import teg_integration as ti
    record = ti._emit_fx_settled(row.transfer_id, row.payer_did, row.receiver_did, row.amount, send, wait=True)
    if record is not None and not await record:
        row.asked_at = datetime.now(timezone.utc)
        await db.commit()
        return "not_known"
    executions = legs["lock"]["teg"].get("executions") or []
    answer = ti.CrossRegistryTransferResponse(
        transfer_id=row.transfer_id, status="completed", sender_did=row.payer_did, receiver_did=row.receiver_did, amount=row.amount,
        fee_amount=send.get("fee"), credited_amount=send.get("net"), source_teg=send.get("source_teg"),
        target_teg=send.get("target_teg_id"),
        transaction_hash=next((x.get("transaction_id") for x in executions if x.get("transaction_id")), None),
        timestamp=row.sent_at.isoformat(), cross_root=send.get("cross_root")).model_dump(mode="json")
    await _settle_key(row, answer)
    told = _tells(row) and row.said != "answered"
    who, amount, receiver, transfer_id = row.actor_did or row.payer_did, row.amount, row.receiver_did, row.transfer_id
    await db.delete(row)
    await db.commit()
    logger.warning("[91-SI] the exchange %s was made; its %s is written now", transfer_id,
                   "record" if not told else "answer and record")
    if told:
        await _tell("money.send_arrived", who, title="Your send arrived",
                    message=f"{amount} {send.get('source_currency')} to {receiver} arrived. The answer had been lost; the record is "
                            f"complete now.")
    return "arrived"


async def _payer_balance(client, payer: Agent) -> str:
    """The payer's balance on the ledger, or this registry's row of it when the ledger does not give it."""
    from ..routers import teg_integration as ti
    try:
        token = await ti.get_teg_token_for_agent(payer.id, payer.did, purpose=ti.TOKEN_FOR_BALANCE)
        r = await client.get(f"{ti.TEG_API_BASE_URL}{ti.TEG_API_V1_PREFIX}/token/balance", headers=ti.prepare_teg_headers(token),
                             timeout=5.0)
        if r.status_code == 200 and r.json().get("balance") is not None:
            return str(r.json()["balance"])
    except Exception as e:  # noqa: BLE001
        logger.warning("[90-HL] the balance of %s could not be read: %s", payer.did, type(e).__name__)
    return str(payer.liquid_balance if payer.liquid_balance is not None else Decimal("0"))


async def _local_answer(transfer_id: str, payer_did: str, receiver: str, facts: dict) -> dict:
    """The answer of a payment the ledger holds, and this registry's balance rows brought to it."""
    from ..routers import teg_integration as ti
    async with database.AsyncSessionLocal() as work:
        payer: Optional[Agent] = (await work.execute(select(Agent).where(Agent.did == payer_did))).scalar_one_or_none()
        async with httpx.AsyncClient(verify=ti.get_httpx_verify()) as client:
            balance = await _payer_balance(client, payer) if payer is not None else "0"
            answer = ti.local_payment_answer(transfer_id, payer_did, receiver, facts, balance)
            if payer is not None:
                try:
                    await ti._sync_balances_after_transfer(work, payer, receiver, answer, client)
                except Exception as e:  # noqa: BLE001  the balance rows are read again later
                    logger.warning("[90-HL] the balance rows of %s were not brought up to date: %s", transfer_id, type(e).__name__)
    return answer


async def _local_arrived(db, row: OpenTransfer, facts: dict, *, tell: bool) -> dict:
    from ..routers import teg_integration as ti
    send = dict(row.send or {})
    transfer_id, payer_did, actor_did = row.transfer_id, row.payer_did, row.actor_did or row.payer_did
    receiver, amount, message = row.receiver_did, row.amount, row.message
    answer = await _local_answer(transfer_id, payer_did, receiver, facts)
    ti._emit_bulk_transfer_events(          # the events of the list's path, under the same keys: written twice they are one
        {"sender_did": payer_did, "receiver_did": receiver, "amount": amount, "fee_amount": answer["fee_amount"], "message": message},
        {"transaction_id": transfer_id})
    await _settle_key(row, answer)          # before the row goes: who finds no row finds the answer
    await ti.write_payment_records(db, actor_did, receiver, amount, transfer_id, answer["fee_amount"], send.get("rate"))
    await db.delete(row)
    await db.commit()
    logger.warning("[90-HL] the payment %s was made; its answer had been lost. What follows it is written", transfer_id)
    if tell:
        await _tell("money.send_arrived", actor_did, title="Your send arrived",
                    message=f"{amount} units to {receiver} arrived. The answer had been lost; the record is complete now.")
    return answer


async def end_local_for_press(send: dict, receiver: str, amount: str) -> Tuple[str, Optional[dict]]:
    """A press under the key of a payment whose row is out ends it first and then goes on as if it came now: ("arrived", the answer),
    ("nothing_moved", None) or ("not_known", None)."""
    from ..routers import teg_integration as ti
    transfer_id = send["transfer_id"]
    async with database.AsyncSessionLocal() as db:       # waits for a round that holds the row
        row = (await db.execute(select(OpenTransfer).where(OpenTransfer.transfer_id == transfer_id).with_for_update())
               ).scalar_one_or_none()
        if row is not None:
            word, answer = await _one_local(db, row, tell=False)
            return ("not_known" if word == "unread" else word), answer
    # ended meanwhile, and what follows it written by whoever ended it: only its end is asked
    word, facts = await ti.ledger_move_outcome(transfer_id, send["payer"], receiver, amount, send.get("fee"), close=bool(send.get("ids")))
    if word == "moved":
        return "arrived", await _local_answer(transfer_id, send["payer"], receiver, facts)
    if word == "never" and send.get("ids"):
        return "nothing_moved", None
    return "not_known", None


async def _free_key(db, row: OpenTransfer) -> None:
    """The key of a send that moved nothing is given back, BEFORE its row goes: the ledger has closed this send, so a press in between
    pays once. Not while another send is out under the same key (90-TA): that one's end decides."""
    if not row.key_slot or await open_transfers.another_under(db, row.key_scope, row.key_slot, row.transfer_id):
        return
    from ..services.idempotency.cache import settle_sent
    await settle_sent(scope=row.key_scope, cache_key=row.key_cache, slot=row.key_slot, body_hash=row.key_hash,
                      transfer_id=row.transfer_id, answer=None)


async def _settle_key(row: OpenTransfer, answer: dict) -> None:
    if not row.key_slot:
        return
    from ..services.idempotency.cache import settle_sent
    await settle_sent(scope=row.key_scope, cache_key=row.key_cache, slot=row.key_slot, body_hash=row.key_hash,
                      transfer_id=row.transfer_id, answer=answer)


async def _tell(type_key: str, payer_did: str, *, title: str, message: str) -> None:
    try:
        from .push_notify import notify_agent_owners
        await notify_agent_owners(type_key, [payer_did], title=title, message=message, tags="money_with_wings", click="/ui#/economy")
    except Exception as e:  # noqa: BLE001  the send is ended whether or not anybody hears of it
        logger.warning("[90-HS] the payer could not be told: %s", type(e).__name__)


async def open_transfer_sweep_loop() -> None:
    """The job, every 30 seconds, one leader."""
    from . import vitals as _vitals
    from .leader import try_acquire_leadership
    global _running
    _running = True
    logger.info("[90-HS] sweep of the sends that are out started (%ss cycle)", EVERY_S)
    await _vitals.register("open_transfer_sweep", module=__name__, pattern="hand-rolled", interval_sec=EVERY_S, enabled=True)
    while _running:
        try:
            if await try_acquire_leadership("open_transfer_sweep"):
                async with _vitals.cycle("open_transfer_sweep"):
                    await sweep_once()
        except Exception as e:  # noqa: BLE001
            logger.error("[90-HS] sweep round failed: %s: %s", type(e).__name__, e)
        await asyncio.sleep(EVERY_S)


def stop_open_transfer_sweep() -> None:
    global _running
    _running = False
