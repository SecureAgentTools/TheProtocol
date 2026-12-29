"""90-HS: the sends that are out.

V0690 90-HL: a payment inside this registry has its row too (rail "local"): its transfer_id is the ledger's transaction id.

A two-phase send writes one row before it leaves (write) and removes it when it knows how the send ended: it arrived (close) or nothing moved
(close_nothing_moved, which also gives back what the spend gate counted for it, in the same transaction). A row that stays is a send whose
answer nobody has: background_tasks/open_transfer_sweeper asks this registry's ledger what became of it and ends it. The row holds what a
repeat of the send must be the same in, what the gate counted, and where the answer under the caller's key is kept. No token and no secret.

The row owns what the gate counted from the moment it is written: the request's own memory of it is emptied, so that only the one who removes
the row gives it back, and only once.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry import database
from agentvault_registry.models import OpenTransfer
from agentvault_registry.services import spend_taken

logger = logging.getLogger(__name__)

RAIL_TWO_PHASE = "2pc"
RAIL_LOCAL = "local"      # V0690 90-HL: a payment inside this registry, under the ledger's transaction id


def add(db: AsyncSession, *, send: dict, payer_did: str, actor_did: Optional[str], receiver_did: str, amount: str, message: Optional[str],
        taken: Optional[spend_taken.Taken], key: Optional[dict], rail: str) -> None:
    """The row of a new send, into the caller's transaction: it stands once the caller commits. The caller then empties `taken` (the
    row holds it) and marks the send listed."""
    db.add(OpenTransfer(
        transfer_id=send["transfer_id"], rail=rail, payer_did=payer_did, actor_did=actor_did, receiver_did=receiver_did,
        amount=str(amount), message=message, send={**send, "listed": True},      # an answer "not known" kept under the key carries it
        taken=spend_taken.to_row(taken), ends_at=datetime.fromisoformat(send["expires_at"]), **(key or {})))


async def write(*, send: dict, payer_did: str, actor_did: Optional[str], receiver_did: str, amount: str, message: Optional[str],
                taken: Optional[spend_taken.Taken], key: Optional[dict], rail: str = RAIL_TWO_PHASE) -> None:
    """The row of a send that is about to leave, committed on its own. A repeat of a send (the same transfer_id) keeps the row it has, with
    what was counted for the first; what this repeat was counted with is added to it. Raises when the row cannot be written: then nothing may
    be sent."""
    transfer_id = send["transfer_id"]
    async with database.AsyncSessionLocal() as db:
        row = (await db.execute(select(OpenTransfer).where(OpenTransfer.transfer_id == transfer_id).with_for_update())).scalar_one_or_none()
        if row is None:
            add(db, send=send, payer_did=payer_did, actor_did=actor_did, receiver_did=receiver_did, amount=amount, message=message,
                taken=taken, key=key, rail=rail)
        else:
            if row.receiver_did is None:      # read in from the version before the list, which kept less: a repeat names the rest
                row.actor_did, row.receiver_did, row.amount, row.message = actor_did, receiver_did, str(amount), message
            if key and not row.key_cache:
                row.key_scope, row.key_slot, row.key_cache, row.key_hash = (
                    key["key_scope"], key["key_slot"], key["key_cache"], key["key_hash"])
            if taken:
                row.taken = spend_taken.to_row(spend_taken.both(spend_taken.from_row(row.taken), taken))
        await db.commit()
    send["listed"] = True
    spend_taken.empty(taken)


async def close(transfer_id: str) -> None:
    """The send arrived and what follows it is written: the row goes, what was counted stands. Never raises: a row that could not be removed
    is found by the sweep, which writes nothing twice."""
    try:
        async with database.AsyncSessionLocal() as db:
            await db.execute(delete(OpenTransfer).where(OpenTransfer.transfer_id == transfer_id))
            await db.commit()
    except Exception:  # noqa: BLE001
        logger.error("[90-HS] the row of the send %s could not be removed; the sweep will find it", transfer_id, exc_info=True)


async def close_nothing_moved(transfer_id: str) -> None:
    """Nothing moved: the row goes and what was counted for it goes back, in one transaction. Never raises: then the row stays with what it
    holds, and the sweep ends it."""
    try:
        async with database.AsyncSessionLocal() as db:
            row = (await db.execute(select(OpenTransfer).where(OpenTransfer.transfer_id == transfer_id).with_for_update())
                   ).scalar_one_or_none()
            if row is None:
                return
            taken = spend_taken.from_row(row.taken)
            if taken:
                await spend_taken.give_back_within(db, taken)
            await db.delete(row)
            await db.commit()
    except Exception:  # noqa: BLE001
        logger.error("[90-HS] the send %s moved nothing and its row could not be ended; the sweep will", transfer_id, exc_info=True)
        return
    if taken:
        await spend_taken.uncount(taken)


async def take_over(transfer_id: str) -> Optional[spend_taken.Taken]:
    """The send is about to be made again under a new transfer_id (the ledger says the first ended without a debit): its row goes, and what
    was counted for it comes back to the caller, whose new row holds it. None: there is no row. Raises when the store cannot be read."""
    async with database.AsyncSessionLocal() as db:
        row = (await db.execute(select(OpenTransfer).where(OpenTransfer.transfer_id == transfer_id).with_for_update())).scalar_one_or_none()
        if row is None:
            return None
        taken = spend_taken.from_row(row.taken) or spend_taken.Taken()
        await db.delete(row)
        await db.commit()
        return taken


async def send_under_key(scope: str, slot: str, body_hash: str) -> Optional[dict]:
    """The send that is out under this key and this request, as a repeat of it must be made, or None. Never raises: a list that cannot be
    read is read as holding nothing (the key then answers as it did before the list)."""
    try:
        async with database.AsyncSessionLocal() as db:
            row = (await db.execute(select(OpenTransfer.send).where(
                OpenTransfer.key_scope == scope, OpenTransfer.key_slot == slot, OpenTransfer.key_hash == body_hash)
                .order_by(OpenTransfer.sent_at.desc()).limit(1))).first()
    except Exception:  # noqa: BLE001
        logger.warning("[90-HS] the list of sends that are out could not be read", exc_info=True)
        return None
    return dict(row[0]) if row else None


async def any_under_keys(scope: str, slots: list) -> bool:
    """Is a send out under one of these keys? For a reader that must not call a payment failed while its send is out. Raises when the list
    cannot be read."""
    async with database.AsyncSessionLocal() as db:
        return (await db.execute(text("SELECT 1 FROM open_transfers WHERE key_scope = :s AND key_slot = ANY(:k) LIMIT 1"),
                                 {"s": scope, "k": list(slots)})).first() is not None


def payload_of(row: Any) -> dict:
    """What a repeat or a record of this send needs, from its row."""
    return dict(row.send or {})
