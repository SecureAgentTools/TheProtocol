"""90-HS: the job that ends the sends nobody answered.

Every 30 seconds one leader looks at the sends that are out for more than two minutes (services/open_transfers; a request itself lasts about
one). For each, under its row's lock, it asks this registry's ledger what became of the transfer (never anything else: it sends nothing and
refunds nothing):

- arrived: what follows a transfer is written (events, notice, balance rows), the answer under the caller's key becomes the success, the
  payer is told once, the row goes;
- nothing moved: what the spend gate counted goes back, the key is free again, the payer is told once, the row goes;
- not known: it waits, without an end. After an hour the row shows on the administrators' page and in one gauge.

V0690 90-HL: a payment inside this registry (rail "local") is asked of the ledger under its transaction id, with a question that closes
the id, so "nothing moved" holds from then on. When it was made, its events, balance rows, trust signal and fee audit are written here.
A press under its key ends it first, with the same function (end_local_for_press).
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional, Tuple

import httpx
from sqlalchemy import func, select, text

from .. import database
from ..models import Agent, OpenTransfer
from ..services import open_transfers, spend_taken

logger = logging.getLogger(__name__)

EVERY_S = 30
OLD_S = 120          # a request lasts about a minute; only what is older is looked at
WAITING_S = 3600     # from here a row is shown to the administrators and counted in the gauge
_PER_ROUND = 100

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
            "SELECT transfer_id FROM open_transfers WHERE sent_at < now() - make_interval(secs => :old) "
            "ORDER BY asked_at ASC NULLS FIRST, sent_at, transfer_id LIMIT :n"), {"old": OLD_S, "n": _PER_ROUND})).all()]
    for transfer_id in ids:
        try:
            if await _one(transfer_id) == "unread":
                break     # a ledger that does not answer: the round ends here, and the row just asked goes to the back
        except Exception as e:  # noqa: BLE001  one send that cannot be ended must not stop the others
            logger.error("[90-HS] the send %s could not be ended this round: %s: %s", transfer_id, type(e).__name__, e, exc_info=True)
    await _count_waiting()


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


async def _nothing_moved(db, row: OpenTransfer, *, given_back: bool = False, tell: bool = True) -> None:
    taken = spend_taken.from_row(row.taken)
    if taken:
        await spend_taken.give_back_within(db, taken)
    payer_did, actor_did, transfer_id = row.payer_did, row.actor_did, row.transfer_id
    receiver, amount = row.receiver_did, row.amount
    key = (row.key_scope, row.key_cache, row.key_slot, row.key_hash)
    await db.delete(row)
    await db.commit()
    if taken:
        await spend_taken.uncount(taken)
    if key[2]:
        from ..services.idempotency.cache import settle_sent
        await settle_sent(scope=key[0], cache_key=key[1], slot=key[2], body_hash=key[3], transfer_id=transfer_id, answer=None)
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
