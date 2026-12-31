"""90-HS: the sends that are out.

V0690 90-HL: a payment inside this registry has its row too (rail "local"): its transfer_id is the ledger's transaction id.
91-SI: so has an exchange between two units (rail "fx"), under the swap's id, written before its first leg: the sweep reads its legs.
91-SI: and a Guild deposit into the escrow (rail "deposit"), written before it leaves and ended in the transaction that writes its order or
bid: the sweep asks the ledger under the deposit's reference.
91-SR: a route through another network has rows too: a leg that leaves this registry's @fx_router (rail "delivery"), and the units that are
on their way through another frame (rail "route"). Their ids are made from the route, never the ledger's, and their messages begin with
`fxroute:<route>:`, so that everything still open for a route can be asked for at once (open_for_route).

A two-phase send writes one row before it leaves (write) and removes it when it knows how the send ended: it arrived (close) or nothing moved
(close_nothing_moved, which also gives back what the spend gate counted for it, in the same transaction). A row that stays is a send whose
answer nobody has: background_tasks/open_transfer_sweeper asks this registry's ledger what became of it and ends it. The row holds what a
repeat of the send must be the same in, what the gate counted, and where the answer under the caller's key is kept. No token and no secret.

The row owns what the gate counted from the moment it is written: the request's own memory of it is emptied, so that only the one who removes
the row gives it back, and only once.
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry import database
from agentvault_registry.models import OpenTransfer
from agentvault_registry.services import spend_taken

logger = logging.getLogger(__name__)

RAIL_TWO_PHASE = "2pc"
RAIL_LOCAL = "local"      # V0690 90-HL: a payment inside this registry, under the ledger's transaction id
RAIL_EXCHANGE = "fx"      # 91-SI: an exchange between two units (routers/teg_integration._fx_cross_currency_swap), under the swap's id
# 91-SI: the sweep of V0690 asks every row that is not "local" for a two-phase send, and says "nothing moved" only after the row's end time.
# A row it cannot judge ends in a year it does not reach: it reads such a row as "not known" and leaves it standing
NEVER_ENDS = "9999-01-01T00:00:00+00:00"
RAIL_DEPOSIT = "deposit"  # 91-SI: a Guild deposit into the escrow (routers/guild), under an id made from what it is for
RAIL_DELIVERY = "delivery"      # 91-SR: a leg of a route that leaves this registry's @fx_router: to the receiver, or back to its origin
RAIL_ROUTE = "route"            # 91-SR: a route whose units are on their way through another frame, which is asked about it again
# 91-SI: a request under the key of a post that stopped takes it over (services/idempotency): the post may always be made again
REPEAT_UNTIL = 4102444800


# 91-SI: the word of a deposit whose units the sweep is sending back. The row carries it from before the return leaves to the row's end, and
# only the sweep ends such a row: the ledger can commit a return well after its caller gave up on the answer
RETURNING = "returning"


class NotThisTrys(RuntimeError):
    """91-SR: a leg of a route was not sent, and what stands for it is not this try's. Nothing says that nothing moved: no row and
    no letter is touched, and no try is counted."""


class LegAlreadyOut(NotThisTrys):
    """Another try's row of this leg stands."""


class LetterEnded(NotThisTrys):
    """The dead letter this return was for is no longer pending: somebody else ended it."""


def _not_returning():
    return OpenTransfer.said.is_distinct_from(RETURNING)


def route_row_id(route_id: str, leg: str) -> str:
    """91-SR: the id of the row of one leg of a route. Never the ledger's id of the leg: a job that does not know the rail must not take the
    row for a send of its own."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"fxroute:{route_id}:{leg}:row"))


async def open_for_route(db: AsyncSession, route_id: str, router_did: Optional[str]) -> bool:
    """91-SR: is anything of this route still out here (a delivery, a refund, its exchange, its way through another frame)? A row's text
    is its sender's own words, so it counts only when this registry's @fx_router pays it, or when the list itself says the route."""
    return (await db.execute(text(
        "SELECT 1 FROM open_transfers WHERE starts_with(message, :p) "
        "AND (payer_did = :router OR send->>'route_id' = :r OR send->>'route' = :r) LIMIT 1"),
        {"p": f"fxroute:{route_id}:", "router": router_did or None, "r": route_id})).first() is not None


def deposit_row_id(for_what: str) -> str:
    """91-SI: the id of a deposit's row. The column holds 36 characters and an escrow reference has more."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, for_what))


def add(db: AsyncSession, *, send: dict, payer_did: str, actor_did: Optional[str], receiver_did: str, amount: str, message: Optional[str],
        taken: Optional[spend_taken.Taken], key: Optional[dict], rail: str) -> None:
    """The row of a new send, into the caller's transaction: it stands once the caller commits. The caller then empties `taken` (the
    row holds it) and marks the send listed."""
    db.add(OpenTransfer(
        transfer_id=send["transfer_id"], rail=rail, payer_did=payer_did, actor_did=actor_did, receiver_did=receiver_did,
        amount=str(amount), message=message, send={**send, "listed": True},      # an answer "not known" kept under the key carries it
        taken=spend_taken.to_row(taken), ends_at=datetime.fromisoformat(send["expires_at"]), **(key or {})))


async def write(*, send: dict, payer_did: str, actor_did: Optional[str], receiver_did: str, amount: str, message: Optional[str],
                taken: Optional[spend_taken.Taken], key: Optional[dict], rail: str = RAIL_TWO_PHASE, claim: Optional[str] = None,
                letter: Optional[str] = None) -> None:
    """The row of a send that is about to leave, committed on its own. A repeat of a send (the same transfer_id) keeps the row it has, with
    what was counted for the first; what this repeat was counted with is added to it. Raises when the row cannot be written: then nothing may
    be sent."""
    transfer_id = send["transfer_id"]
    replaced = None
    async with database.AsyncSessionLocal() as db:
        if claim is not None:
            # 91-SR: a gateway's leg is written only while its claim on the route runs: the job that ends a claim holds it while it looks
            # for rows, so either it sees this one, or nothing is sent after it has answered for the route
            held = (await db.execute(text("SELECT settled_at FROM fx_route_hop_claims WHERE route_id = :r FOR UPDATE"),
                                     {"r": claim})).first()
            if held is not None and held.settled_at is not None:
                raise RuntimeError("the route has been ended here")
            # 91-SR: and none while a letter returns the route's units (only that letter's own return): the claim stays open until
            # they are back, so a request that comes late finds the letter here and sends nothing
            if letter is None and (await db.execute(text(
                    "SELECT 1 FROM fx_route_dead_letters WHERE route_id = :r AND phase = 'pre_conversion'"), {"r": claim})).first():
                raise RuntimeError("the route's units are being returned from here")
        route_leg = rail in (RAIL_DELIVERY, RAIL_ROUTE)
        if letter is not None:
            # asked without a lock first: the job locks a standing row and then its letter, so this one never holds the letter while
            # it waits for a row
            if route_leg and (await db.execute(select(OpenTransfer.transfer_id).where(OpenTransfer.transfer_id == transfer_id))).first():
                raise LegAlreadyOut("this leg of the route is already out")
            # 91-SR: a return is written only while its letter still waits for it, and the letter stays locked until the row stands:
            # who reads the letter later reads the row with it
            held = (await db.execute(text("SELECT status, phase FROM fx_route_dead_letters WHERE id = :i FOR UPDATE"),
                                     {"i": letter})).first()
            if held is None or held.status != "pending" or held.phase != "pre_conversion":
                raise LetterEnded("the letter of this return has ended")
        row = (await db.execute(select(OpenTransfer).where(OpenTransfer.transfer_id == transfer_id).with_for_update())).scalar_one_or_none()
        if row is not None and route_leg:
            raise LegAlreadyOut("this leg of the route is already out")
        if row is not None and row.said == RETURNING and (row.send or {}).get("leg") == send.get("leg"):
            # 91-SI: the same deposit while it is on its way back: the ledger shows no return yet, so nothing is sent under its name
            raise RuntimeError("the deposit of an earlier try is on its way back")
        if row is not None and rail in (RAIL_EXCHANGE, RAIL_DEPOSIT):
            # 91-SI: only another send of the same passport order, or a repeat of the same deposit, comes here under a standing row's id,
            # after the ledger showed nothing under it: the cut one moved nothing, so what was counted for it goes back, its key is free, and
            # this one's row replaces it
            replaced = (spend_taken.from_row(row.taken), row.key_scope, row.key_cache, row.key_slot, row.key_hash)
            if replaced[0]:
                await spend_taken.give_back_within(db, replaced[0])
            await db.delete(row)
            await db.flush()
            if replaced[3] and await another_under(db, replaced[1], replaced[3], transfer_id):
                replaced = (replaced[0], None, None, None, None)     # 90-TA: that other send's end decides what the key says
            row = None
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
        try:
            await db.commit()
        except Exception:
            # 91-SI: a commit can stand although its answer was lost. Then the row holds the count, and only the row's end gives it back
            if taken and await _holds(transfer_id, taken):
                spend_taken.empty(taken)
            raise
    send["listed"] = True
    spend_taken.empty(taken)
    if replaced:
        gone, scope, cache, slot, body_hash = replaced
        if gone:
            await spend_taken.uncount(gone)
        if slot and slot != (key or {}).get("key_slot"):
            from agentvault_registry.services.idempotency.cache import settle_sent
            await settle_sent(scope=scope, cache_key=cache, slot=slot, body_hash=body_hash, transfer_id=transfer_id, answer=None)


async def keep(transfer_id: str) -> Optional[dict]:
    """91-SI: a request repeats what this row was made for: the row is its own now, young again, so the sweep leaves it, and what the sweep
    read about it before counts for nothing. Waits while the sweep is acting on it. A row whose units are on their way back is left as it
    is. None: there is no row. Else {"returning": bool, "leg": the deposit's name}. Raises when the store cannot be read."""
    async with database.AsyncSessionLocal() as db:
        await db.execute(update(OpenTransfer).where(OpenTransfer.transfer_id == transfer_id, _not_returning())
                         .values(sent_at=func.now(), asked_at=None, said=None))
        await db.commit()
        row = (await db.execute(select(OpenTransfer.said, OpenTransfer.send).where(OpenTransfer.transfer_id == transfer_id))).first()
    return None if row is None else {"returning": row.said == RETURNING, "leg": (row.send or {}).get("leg")}


async def _holds(transfer_id: str, taken: spend_taken.Taken) -> bool:
    """91-SI: does the row hold this count? True also when it cannot be read: a count is never given back twice."""
    try:
        async with database.AsyncSessionLocal() as db:
            row = (await db.execute(select(OpenTransfer.taken).where(OpenTransfer.transfer_id == transfer_id))).first()
    except Exception:  # noqa: BLE001
        return True
    held = spend_taken.from_row(row[0]) if row else None
    if held is None:
        return False
    if taken.day:
        return set(taken.day) <= set(held.day)
    return held.permit == taken.permit and all(w in held.windows for w in taken.windows)


async def touch(transfer_id: str) -> bool:
    """91-SI: the row is young again, so the sweep leaves it, and what the sweep read about it before counts for nothing. False: there is
    no such row, or its units are on their way back: the request that asked sends nothing more. Raises when the store cannot be written."""
    async with database.AsyncSessionLocal() as db:
        here = (await db.execute(update(OpenTransfer).where(OpenTransfer.transfer_id == transfer_id, _not_returning())
                                 .values(sent_at=func.now(), asked_at=None, said=None).returning(OpenTransfer.transfer_id))).first()
        await db.commit()
    return here is not None


async def give_count_back(transfer_id: str) -> None:
    """91-SI: a repeat is judged without what its own first try was counted with: the count goes back and the row stays, in one
    transaction. Raises when the store cannot be written."""
    async with database.AsyncSessionLocal() as db:
        row = (await db.execute(select(OpenTransfer).where(OpenTransfer.transfer_id == transfer_id, _not_returning()).with_for_update())
               ).scalar_one_or_none()
        taken = spend_taken.from_row(row.taken) if row is not None else None
        if not taken:
            return
        await spend_taken.give_back_within(db, taken)
        row.taken = None
        await db.commit()
    await spend_taken.uncount(taken)


async def end_within(db: AsyncSession, transfer_id: str) -> bool:
    """91-SI: the row ends with what the caller writes, in the caller's transaction. False: the sweep has ended it, or is sending its units
    back: then the caller writes nothing."""
    return bool((await db.execute(delete(OpenTransfer).where(OpenTransfer.transfer_id == transfer_id, _not_returning()))).rowcount)


async def mark(transfer_id: str, said: str) -> None:
    """A word for the sweep on a row that stays. Never raises: the row then says nothing, and the sweep treats it as any other."""
    try:
        async with database.AsyncSessionLocal() as db:
            await db.execute(text("UPDATE open_transfers SET said = :s WHERE transfer_id = :t"), {"s": said, "t": transfer_id})
            await db.commit()
    except Exception:  # noqa: BLE001
        logger.warning("[91-SI] the row of the send %s could not be marked %s", transfer_id, said, exc_info=True)


async def note_claim(db: AsyncSession, route_id: str, **facts) -> None:
    """91-SR: a fact on a gateway's running claim on a route (nothing where none runs). No commit: it goes with the caller's."""
    await db.execute(text("UPDATE fx_route_hop_claims SET answer = COALESCE(answer, CAST('{}' AS jsonb)) || CAST(:f AS jsonb) "
                          "WHERE route_id = :r AND settled_at IS NULL"), {"r": route_id, "f": json.dumps(facts)})


async def end_leg(transfer_id: str, route_id: str, **facts) -> None:
    """91-SR: a route's leg whose end its request knows: the fact on the claim and the row's removal, in one transaction. Never raises:
    a row that stays is read again by the sweep, which notes the same."""
    try:
        async with database.AsyncSessionLocal() as db:
            await note_claim(db, route_id, **facts)
            await db.execute(delete(OpenTransfer).where(OpenTransfer.transfer_id == transfer_id))
            await db.commit()
    except Exception:  # noqa: BLE001
        logger.error("[91-SR] the row of a leg of route %s could not be ended; the sweep will", route_id, exc_info=True)


async def note_converted(db: AsyncSession, rail: str, send: Optional[dict]) -> None:
    """91-SR: a gateway's exchange for a route was made: said on its claim in the transaction that removes the exchange's row, so that the
    job that ends the claim never takes made units for units that are still to be returned. The row says which claim it was written
    for (`send`): its text is its sender's own."""
    claim = (send or {}).get("claim")
    if rail == RAIL_EXCHANGE and claim:
        await note_claim(db, claim, converted=True)


async def to_route(transfer_id: str) -> bool:
    """91-SR: a route's exchange is made: its row becomes the route's row, in the transaction that says on a gateway's claim that it
    converted. The row carries what the next frame is asked (`send["onward"]`, written before the exchange started). Never raises: a row
    that could not be turned stays an exchange's, and the job turns it."""
    try:
        async with database.AsyncSessionLocal() as db:
            row = (await db.execute(select(OpenTransfer).where(OpenTransfer.transfer_id == transfer_id, OpenTransfer.rail == RAIL_EXCHANGE)
                                    .with_for_update())).scalar_one_or_none()
            if row is None:
                return False
            row.rail, row.said, row.asked_at, row.sent_at = RAIL_ROUTE, None, None, datetime.now(timezone.utc)
            await note_converted(db, RAIL_EXCHANGE, row.send)
            await db.commit()
            return True
    except Exception:  # noqa: BLE001
        logger.error("[91-SR] the row of the exchange %s could not be turned into its route's; the job will", transfer_id, exc_info=True)
        return False


async def note_send(transfer_id: str, **facts) -> None:
    """91-SR: a fact on a row that stays. Never raises: what is not noted is done again, under its own key."""
    try:
        async with database.AsyncSessionLocal() as db:
            row = (await db.execute(select(OpenTransfer).where(OpenTransfer.transfer_id == transfer_id).with_for_update())).scalar_one_or_none()
            if row is not None:
                row.send = {**(row.send or {}), **facts}
                await db.commit()
    except Exception:  # noqa: BLE001
        logger.warning("[91-SR] a note on the row %s could not be written", transfer_id, exc_info=True)


async def close(transfer_id: str) -> None:
    """The send arrived and what follows it is written: the row goes, what was counted stands. Never raises: a row that could not be removed
    is found by the sweep, which writes nothing twice."""
    try:
        async with database.AsyncSessionLocal() as db:
            gone = (await db.execute(delete(OpenTransfer).where(OpenTransfer.transfer_id == transfer_id, _not_returning())
                                     .returning(OpenTransfer.rail, OpenTransfer.send))).first()
            if gone is not None:
                await note_converted(db, gone.rail, gone.send)
            await db.commit()
    except Exception:  # noqa: BLE001
        logger.error("[90-HS] the row of the send %s could not be removed; the sweep will find it", transfer_id, exc_info=True)


async def close_nothing_moved(transfer_id: str, leg: Optional[str] = None) -> None:
    """Nothing moved: the row goes and what was counted for it goes back, in one transaction. Never raises: then the row stays with what it
    holds, and the sweep ends it. 91-SR: with `leg`, the ledger's id of the try that moved nothing, only a row written for that try
    goes: a route's row has the same id for every try."""
    try:
        async with database.AsyncSessionLocal() as db:
            row = (await db.execute(select(OpenTransfer).where(OpenTransfer.transfer_id == transfer_id).with_for_update())
                   ).scalar_one_or_none()
            if row is None or row.said == RETURNING or (leg is not None and (row.send or {}).get("leg_id") != leg):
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


async def another_under(db, scope: str, slot: str, transfer_id: str) -> bool:
    """90-TA: is a send out under this key beside the one named?"""
    return (await db.execute(text("SELECT 1 FROM open_transfers WHERE key_scope = :s AND key_slot = :k AND transfer_id <> :t LIMIT 1"),
                             {"s": scope, "k": slot, "t": transfer_id})).first() is not None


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
