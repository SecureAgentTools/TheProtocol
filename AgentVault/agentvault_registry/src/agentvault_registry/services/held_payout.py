"""V0687 87-SP: a Guild order's payout that is held, and how it is ended.

The payout of a worker on another registry is staged through the poster, or through the organization's agent that commissioned the order,
whose own transfer carries it on (routers/guild._verify, _dispute_payout). When that transfer ends without a clear answer, or the request
was cut off, its units may have reached the worker: nothing sends them again and nothing takes them back by itself. The payout is held,
and while it is, the order is not split. The reaper brings the order before the administrators (`disputed`), and one of them ends the
payout in one of two ways, by the rules of services/held_ending:

  paid      the worker has the units. The order is settled, and nothing more goes to the worker.
  not_paid  the worker has none of them. They come back from the account they were sent through, and the order stays disputed: it can be
            split as any other.

The organization's agent that a payout is held with ends it by the same rules (AgentsPayout), in one of two other ways:

  replay    the units are sent on to the worker once more, under the key of their first transfer, and the order is settled. Nothing is
            sent when they have arrived already.
  return    the units go from the agent to the organization, the rest of the bounty follows from the escrow, and the order is closed
            unpaid.

Both doors lock the same row and read the same events. `paid` and `not_paid` are decisions: each is the only one from the moment it is
written. A `replay` and a `return` are attempts: each keeps the others out while its request may still be running, and what came of it the
records say. A return that has moved units is only finished, and at either door: by the agent as `return`, by an administrator as
`not_paid`, for the agent may be gone by then.

Anyone can read an order's events. They say how a payout was ended and why; what the records say stays in the answer to whoever ends it
and in the administrators' own log.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Awaitable, Callable, Dict, List, NoReturn, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from . import escrow, guild_escrow, held_ending, org_treasury
from .escrow_end import Book, Leg, pay_legs, why_stopped
from .held_ending import HOW, NOT_PAID, PAID, QUIET_MINUTES, REPLAY, RETURN, refuse
from .idempotency.cache import IDEMPOTENCY_TTL_SECONDS
from .payout_outcome import CONVERTED
from .transfer_records import CLOCKS, Said, refusal_said, transfer_said

logger = logging.getLogger(__name__)

SETTLE, DISPUTE_PAYOUT = "settle", "dispute_payout"     # what was to be paid: the verified work, or a ruling's share
# By what was to be paid: how the references begin under which the escrow gave its units away and takes them back (a random part follows),
# and the key its transfer was sent under
STAGED = {SETTLE: ("xf_stage", "xf_stage_return"), DISPUTE_PAYOUT: ("xfd_stage", "xfd_stage_return")}
KEYS = {SETTLE: "guild-{}-xfsettle", DISPUTE_PAYOUT: "guild-{}-xfdispute"}
# What the escrow pays beside a payout: a split's parts (a ruling's share for the poster is the last of them), and what a return leaves
WORKER, AT_THE_GATEWAY, POSTER, REST = "split_worker", "split_worker_xfge", "split_poster", "held_return_rest"
RETURNED_BY = "guild-{}-held-return"         # the key of the agent's own payment to its organization
STAGED_WITHIN = timedelta(minutes=15)       # the request that claimed a payout and gave its units away ended long before
PAGES = 50                                  # of what left the escrow's account in that time, read at most
# This registry answers for a transfer's key for a day. Of a transfer that was asked for within this time it still knows.
KNOWN = timedelta(seconds=IDEMPOTENCY_TTL_SECONDS) - timedelta(hours=1)

RETAINED, ENDING, NOTHING_MOVED = "xf_stage_retained", "held_payout_ending", "held_ending_failed"


@dataclass(frozen=True)
class Told(held_ending.Told):
    """A held payout, as its order's events tell it."""
    leg: str                                # SETTLE or DISPUTE_PAYOUT
    agent: Optional[str]                    # whom it was staged through; None when the request was cut off before it said so
    proven: bool                            # its transfer was answered, and the answer proves that it moved nothing
    converted: bool                         # or that its units were converted for the worker
    again: Tuple[datetime, ...]             # when it was sent on once more
    noted: bool = False                     # 91-AR: its transfer carries the order's note


@dataclass(frozen=True)
class Found(held_ending.Found):
    """What the records say about it."""
    name: Optional[str] = None              # the random part of the reference it was staged under
    holder: Optional[str] = None            # and the account it was staged through
    returning: bool = False                 # a return of it has moved units: it is finished, and nothing else follows
    beside: bool = False                    # a split of the order was begun beside it, and has paid a part

    @property
    def to_return(self) -> Decimal:
        return Decimal(0) if self.returning else super().to_return


def doc(payload: Any) -> Dict[str, Any]:
    """An event's payload."""
    return payload if isinstance(payload, dict) else json.loads(payload or "{}")


def note_of(oid: str) -> str:
    """91-AR: the note on an order's payment to a worker at another registry. It names the order, so that both sides can tell two
    payments apart. No "ref:" in front: that mark belongs to the ledger's own accounts."""
    return f"guildref:{oid}:xf"


async def claim_note(db: AsyncSession, oid: str, leg: str) -> Dict[str, Any]:
    """91-AR: what the claim of such a payment says about the note: {"note": True}, or nothing where an earlier claim of this leg says
    nothing. The note is part of the body that the transfer's key keeps, so every try of one order sends the same body: a try after
    one without the note goes without it."""
    silent = (await db.execute(text(       # a split's claim is a "resolving" too, and sends nothing under this leg's key: `via` leaves it out
        "SELECT count(*) FROM guild_order_events WHERE order_id = :o AND event_type = :t "
        "AND (CAST(:via AS TEXT) IS NULL OR payload->>'via' = :via) AND COALESCE(payload->>'note', '') <> 'true'"),
        {"o": oid, "t": "settling" if leg == SETTLE else "resolving",
         "via": DISPUTE_PAYOUT if leg == DISPUTE_PAYOUT else None})).scalar()
    return {} if silent else {"note": True}


async def read(db: AsyncSession, oid: str) -> Optional[Told]:
    """The payout of this order that is held, or None. One is, from the event that says so, or from the reaper's word that the order's
    cross-registry payout stopped half-way, until an event says how it ended."""
    rows = (await db.execute(text("""
        SELECT id, event_type, actor_did, payload, created_at, created_at < now() - make_interval(mins => :quiet) AS quiet FROM guild_order_events
        WHERE order_id = :o AND id > COALESCE((SELECT MAX(id) FROM guild_order_events
                                               WHERE order_id = :o AND event_type IN ('settled', 'stage_returned')), 0)
        ORDER BY id
    """), {"o": oid, "quiet": QUIET_MINUTES})).mappings().all()
    leg = since = amount = agent = chosen = None
    held = refused = converted = False      # refused: its transfer was, and that is proven
    newest, quiet, unclear, again = 0, True, 0, []
    noted: Dict[str, bool] = {}
    for row in rows:
        kind, said, at = row["event_type"], doc(row["payload"]), row["created_at"]
        over = False        # its request has ended, with everything it had asked for
        if kind == "settling" or (kind == "resolving" and said.get("via") == DISPUTE_PAYOUT):
            leg, since = SETTLE if kind == "settling" else DISPUTE_PAYOUT, at
            noted[leg] = bool(said.get("note"))
        elif kind == RETAINED:
            leg, since, held = DISPUTE_PAYOUT if said.get("leg") == DISPUTE_PAYOUT else SETTLE, since or at, True
            amount, agent, refused = said.get("amount"), said.get("stage_agent"), not said.get("outcome_unknown")
            converted = CONVERTED in str(said.get("outcome"))      # read from the whole answer (payout_outcome.stage_failure_outcome)
            over = refused and not said.get("return_unknown")
        elif kind == "disputed" and row["actor_did"] == "reaper" and said.get("xreg") and not held:
            # a split that stopped half-way is marked the same way, and stages nothing
            held = (leg, said.get("stuck")) in ((SETTLE, "settling"), (DISPUTE_PAYOUT, "resolving"))
        elif kind == ENDING:
            chosen = said.get("ending")
            if chosen == REPLAY:
                again, unclear = [*again, at], unclear + 1
        elif kind == NOTHING_MOVED:
            unclear = max(0, unclear - (said.get("ending") == REPLAY))
            if said.get("ending") == chosen:      # of a replay it says nothing about the one before
                chosen, over = None, chosen != REPLAY or not unclear
        else:
            continue
        newest = int(row["id"])
        quiet = quiet if kind == "disputed" else over or bool(row["quiet"])
    if not held:
        return None
    if chosen in (REPLAY, RETURN) and quiet:      # an attempt binds nobody longer than its request can run: what came of it, the records say
        chosen = None
    return Told(since=since, newest=newest, quiet=quiet, chosen=chosen, amount=None if amount is None else str(amount), leg=leg, agent=agent,
                proven=refused and not unclear, converted=converted, again=tuple(again), noted=noted.get(leg, False))


def waits(oid: str) -> str:
    """Why the order is not split while its payout is held."""
    return (f"The payout of Guild order {oid} is held for an administrator: its units may have reached the worker. End that payout first: as "
            f"paid it settles the order, and as not paid the order can be split.")


# ── where its units are ───────────────────────────────────────────────────────────────────────

async def _left(frame: Any, account: str, since: datetime, until: datetime) -> List[Dict[str, Any]]:
    """Everything that left this account in that time, oldest first. Raises ReadFailed while the ledger gives no whole answer."""
    from .forensic_readers import ReadFailed
    start, rows = since.isoformat(), {}
    for _page in range(PAGES):
        out = (await frame.outflows([{"agent_id": account, "since": start, "until": until.isoformat()}]))[(account, start)]
        if "error" in out:
            raise ReadFailed(f"TEG outflows: {out['error']}")
        page = {(r.get("transaction_id"), r.get("receiver")): r for r in out.get("rows") or []}
        new = page.keys() - rows.keys()
        rows.update(page)
        if not out.get("truncated"):
            return list(rows.values())
        if not new:
            break
        start = str(list(page.values())[-1]["at"])      # the next page begins with the last row of this one
    raise ReadFailed("TEG outflows: more left the escrow's account in that time than is read here")


async def _staged(db: AsyncSession, oid: str, told: Told) -> Optional[Tuple[str, str]]:
    """The random part of the reference under which the escrow gave the payout's units away, and the account it gave them to; None when it
    gave them to nobody. No event of the order tells the first: both are read off what left the escrow's accounts after the claim."""
    from agentvault_registry.config import settings
    from .forensic_readers import FrameReaders, ReadFailed
    begins = f"ref:guildref:{oid}:{STAGED[told.leg][0]}:"
    frame = FrameReaders(db)
    fees = (await frame.rows_read(attached_messages=[begins], booked=True))[1]["fee_collector"]
    if not fees:
        raise ReadFailed("the ledger does not name its fee account, which the escrow pays from too")
    stages = []
    for account in dict.fromkeys((settings.TEG_SYSTEM_TREASURY_DID, fees)):
        stages += [r for r in await _left(frame, account, told.since - CLOCKS, told.since + STAGED_WITHIN)
                   if str(r.get("attached_message") or "").startswith(begins) and str(r.get("status") or "").lower() == "completed"]
    if not stages:
        return None
    newest = max(stages, key=lambda r: datetime.fromisoformat(str(r["at"])))
    return newest["attached_message"][len(begins):].partition("|")[0], newest["receiver"]


# ── an administrator ends it ──────────────────────────────────────────────────────────────────

class Payout(held_ending.Held):
    """The held payout of an order."""
    what, payee, purse = "payout", "worker", "the poster's account"
    CHOSEN, FAILED = ENDING, NOTHING_MOVED

    def __init__(self, db: AsyncSession, oid: str):
        super().__init__(db)
        self.oid = oid
        self.which = f"The payout of Guild order {oid}"
        self.order: Dict[str, Any] = {}     # the order when it was locked

    async def lock(self) -> None:
        from agentvault_registry.routers import guild
        await guild._lock_order(self.db, self.oid)
        self.order = await guild._load(self.db, self.oid)

    async def read(self, ending: str) -> Told:
        from . import guild_cross_root
        from .guild_settlement import stuck_minutes
        if guild_cross_root.crosses(self.order):     # V0687 87-TG: its payment is a swap straight out of the escrow, staged with nobody
            waits = await guild_cross_root.not_known(self.db, self.oid)
            refuse(f"{self.which} is not ended here: {waits}." if waits else f"{self.which} is not held.")
        status, told = self.order["status"], await read(self.db, self.oid)
        if status == "settling" or (status == "resolving" and told is not None):
            refuse(f"{self.which} is not before the administrators yet. The registry brings it there by itself when it has not ended "
                   f"{stuck_minutes()} minutes after its last step.")
        if status != "disputed" or told is None:
            refuse(f"{self.which} is not held.")
        return told

    def due(self, told: Told) -> Decimal:
        """What it was to send on."""
        from agentvault_registry.routers import guild
        if told.amount:
            return Decimal(told.amount)
        if told.leg == DISPUTE_PAYOUT:
            return Decimal(str(self.order.get("resolved_worker_amt") or 0))
        return Decimal(str(self.order["bounty"])) - guild._fee_of(self.order)

    async def look_up(self, told: Told) -> Found:
        from .forensic_readers import ReadFailed
        from .guild_settlement import payee_of
        db, o, oid = self.db, self.order, self.oid
        if o.get("payout_transfer_id"):
            return Found(Said(True, f"Transfer {o['payout_transfer_id']} is recorded for it."), None, False)
        stage = await _staged(db, oid, told)
        if stage is None:
            if told.amount:
                raise ReadFailed(f"the ledger does not show the units that {told.agent} was given to send on")
            return Found(Said(False, "Its units were not sent on to the worker."), None, False)
        name, holder = stage
        out, back = (f"{leg}:{name}" for leg in STAGED[told.leg])
        moved = await self._moved(out, back, WORKER, AT_THE_GATEWAY, POSTER, REST)
        if out not in moved:
            raise ReadFailed(f"the ledger shows nothing under guildref:{oid}:{out}")
        self.purse = "the poster's account" if holder == o["poster_did"] else f"the account of {holder}, which was to send them on"
        # A ruling's share for the poster follows the payout of the worker's. Anything else that went out under a split's legs is a split's
        worker, poster = moved.get(WORKER, 0) + moved.get(AT_THE_GATEWAY, 0), moved.get(POSTER, 0)
        ruled = poster > 0 and worker == 0 and poster == Decimal(str(o.get("resolved_poster_amt") or 0))
        beside = worker + poster > 0 and not ruled
        returning = REST in moved or (back not in moved and await self._return_begun(told, moved[out]))
        if returning:
            said = Said(False, "Its return to the organization has begun, and only that can be finished.")
        elif back in moved:
            said = Said(False, "Its units are back in the escrow.")
        elif ruled:
            said = Said(True, "The poster's part of the ruling was paid, and that only follows the worker's.")
        else:
            said = await transfer_said(db, payer=holder, payee=payee_of(o), amount=moved[out], written=str(self.due(told)),
                                        message=note_of(self.oid) if told.noted else None,
                                       key=KEYS[told.leg].format(oid), since=told.since, again=told.again)
            if told.converted and said.left is not True:
                said = Said(True, "Its transfer was answered: the units were converted for the worker. They are delivered from the gateway of the "
                                  "worker's side and never return to the account they were sent from.")
            elif told.proven and said.nothing and said.key != "claimed":
                said = replace(said, left=False, why="Its units were not sent on to the worker.")
        if beside:
            said = replace(said, why=f"{said.why} A split of the order was begun beside this payout: the ledger shows {_units(worker)} for the "
                                     f"worker and {_units(poster)} for the poster.")
        return Found(said, moved[out], back in moved, name, holder, returning, beside)

    async def _moved(self, *legs: str) -> Dict[str, Decimal]:
        """What the ledger shows as moved under each of these legs of the order."""
        shown = await escrow.moved_under(self.db, [f"guildref:{self.oid}:{leg}" for leg in legs])
        return {leg: shown[ref] for leg in legs if (ref := f"guildref:{self.oid}:{leg}") in shown}

    async def _return_begun(self, told: Told, given: Decimal) -> bool:
        """Whether units have left the agent that the payout is held with for its organization. They may not have reached it yet."""
        org = await _organization(self.db, self.order["poster_did"]) if told.agent and told.agent != self.order["poster_did"] else None
        return org is not None and await org_treasury.remit_has_begun(
            self.db, org_id=org, agent_did=told.agent, amount=given, idempotency_key=RETURNED_BY.format(self.oid))

    async def still_held(self, told: Told) -> None:
        """Lock the order again to end this payout. 409 when it has ended since."""
        await self.lock()
        now = await read(self.db, self.oid)
        if now is None or now.since != told.since:
            refuse(f"{self.which} has ended in the meantime.")

    async def note(self, event: str, told: Told, actor: str, said: Dict[str, Any]) -> None:
        from agentvault_registry.routers import guild
        for_all = {k: v for k, v in said.items() if k in ("ending", "reason", "checked") and v is not None}
        await guild._audit(self.db, self.oid, await guild._next_seq(self.db, self.oid), event, actor,
                           {**for_all, "amount": str(self.due(told)), "leg": told.leg})


def _units(amount: Any) -> str:
    return f"{Decimal(amount).normalize():f}"


async def _organization(db: AsyncSession, treasury: str) -> Optional[str]:
    """The organization whose treasury this account is."""
    return (await db.execute(text("SELECT id FROM organizations WHERE treasury_agent_did = :t"), {"t": treasury})).scalar()


async def _not_confirmed(payout: Payout, ending: str, what: str, error: Exception) -> NoReturn:
    """A step of an ending that was chosen stopped, whatever stopped it: sent again, the ending goes on there."""
    from .ledger_unavailable import refusal_from_error
    await payout.db.rollback()
    logger.error("[HELD] %s: %s is not confirmed: %s: %s", payout.which, what, type(error).__name__, getattr(error, "detail", None) or error)
    raise refusal_from_error(error) or HTTPException(502, detail=(
        f"{payout.which} is being ended {HOW[ending]}, but {what} is not confirmed: {why_stopped(error)}. Send the same ending again in "
        f"{QUIET_MINUTES} minutes: the ledger is asked first.")) from error


async def _rest_goes_out(payout: Payout, told: Told, ending: str, rest: Decimal, leg: str) -> Decimal:
    """What this ending leaves of the bounty goes back to the poster, and the worker's stake to the worker, each once. Returns what the
    poster got: a split that was begun beside the payout may have paid the poster another part, and nothing is added to it then."""
    from agentvault_registry.routers import guild
    db, oid, o = payout.db, payout.oid, payout.order
    book = Book(f"guildref:{oid}:", lambda to, part: guild_escrow.escrow_payout(db, to, part.amount, oid, part.sent_as), origin="")
    try:
        try:
            await pay_legs(db, book, [Leg(o["poster_did"], rest, leg)] if rest > 0 else [], ask_first=True)
        except escrow.OtherAmount as e:
            if leg != POSTER:
                raise
            rest = e.moved
        if told.leg == SETTLE:      # a ruling has decided about the stake before
            await guild._resolve_worker_stake(db, oid, o["worker_did"], o["worker_did"], "release")
    except Exception as e:  # noqa: BLE001 — whatever stopped it, this ending is the order's and goes on where it stopped
        await _not_confirmed(payout, ending, "what else the order's escrow owes", e)
    return rest


async def end(db: AsyncSession, oid: str, ending: str, reason: str, *, actor: str, checked: bool = False) -> dict:
    """End an order's held payout as `paid` or `not_paid`, on an administrator's word and within what the records allow. `checked`: they
    have looked at the worker's account; asked for where no record settles whether the worker has the units."""
    payout = Payout(db, oid)
    told, found = await payout.choose(ending, reason, actor=actor, checked=checked)
    out = await (settle if ending == PAID else _not_paid)(payout, told, found, ending, reason, actor)
    return {"order_id": oid, "ending": ending, "records": found.said.why, **out}


async def remember(db: AsyncSession, oid: str) -> None:
    """Record the transfer that paid the worker of this held payout on its order, where one is known to have. Its answer is kept for a day,
    and whoever ends the payout may come later."""
    from agentvault_registry.routers import guild
    from .payout_ties import tie_order
    payout, told = Payout(db, oid), await read(db, oid)
    if told is None:
        return
    payout.order = await guild._load(db, oid)
    said = (await payout.look_up(told)).said
    if said.left is True and await tie_order(db, oid, said.transfer_id):
        await db.commit()


async def settle(payout: Payout, told: Told, found: Found, ending: str, reason: Optional[str], actor: str) -> dict:
    """The worker has the units: what the escrow still owes others goes out, and the order is settled."""
    from agentvault_registry.routers import guild
    from . import dispute_settlement, guild_contract_mirror
    from .payout_ties import tie_order
    db, oid, o, amount = payout.db, payout.oid, payout.order, payout.due(told)
    payee = o.get("payee_did") or o["worker_did"]
    if found.said.transfer_id and await tie_order(db, oid, found.said.transfer_id):
        await db.commit()
    # A ruling's share for the poster waits in the escrow until the worker's is paid; of verified work the fee stays with the treasury
    due = Decimal(str(o.get("resolved_poster_amt") or 0)) if told.leg == DISPUTE_PAYOUT else Decimal(0)
    fee = Decimal(str(o["bounty"])) - amount if told.leg == SETTLE else None
    rest = await _rest_goes_out(payout, told, ending, due, POSTER)
    await payout.still_held(told)
    await db.execute(text("UPDATE guild_work_orders SET status='settled', settled_at=now(), fee_charged=COALESCE(:fee, fee_charged) WHERE id=:o"),
                     {"o": oid, "fee": fee})
    # §TRAVELREC: the record just changed, so move the card clock or no peer that mirrors this agent will ever see the new number.
    await guild._tr_touch(db, o.get("worker_did"))
    split = {"resolution": "split_paid", "worker": str(amount), "poster": str(rest)} if told.leg == DISPUTE_PAYOUT else {}
    await guild._audit(db, oid, await guild._next_seq(db, oid), "settled", actor,
                       {"via": "held_payout", "ending": ending, "amount": str(amount), "payee": payee, **split})
    await db.commit()
    paid = {"split": True, "worker_amt": str(amount), "poster_amt": str(rest)} if split else {
        "payee": payee, "firm": o.get("payee_org_id"), "payout": str(amount), "fee": str(fee)}
    guild._emit("GuildOrderSettled", oid, {"worker": o["worker_did"], "via": "held_payout", **paid}, idempotency_key=f"guild-settled-{oid}")
    await guild_contract_mirror.sync_from_order(db, oid)
    closed = await dispute_settlement.close_records_of_held_payout(db, oid, actor=actor, note=reason, money={
        "kind": "held_payout", "guild_order_id": oid, "ending": ending, "amount": str(amount)})
    other = {"records": f"{found.said.why} The poster's part is {_units(rest)}, where {_units(due)} was due: the ledger showed it as paid, and "
                        f"nothing was added."}
    return {"status": "settled", "amount": str(amount), "disputes_closed": closed, **(other if rest != due else {})}


async def _not_paid(payout: Payout, told: Told, found: Found, ending: str, reason: Optional[str], actor: str) -> dict:
    """The worker has none of the units: they go back to the escrow, and the order stays before the administrators. Where a return to the
    organization has begun, that is finished instead."""
    from agentvault_registry.routers import guild
    if found.returning:
        return await _returned(payout, told, found, ending, actor)
    db, oid = payout.db, payout.oid
    await payout.take_back(ending, told, found, actor, lambda: guild_escrow.escrow_deposit(
        found.holder, found.staged, oid, leg=f"{STAGED[told.leg][1]}:{found.name}", returns_stage=True))
    await payout.still_held(told)
    await guild._audit(db, oid, await guild._next_seq(db, oid), "stage_returned", actor,
                       {"via": "held_payout", "ending": ending, "amount": str(found.staged or 0), "to": "escrow"})
    await db.commit()
    return {"status": payout.order["status"], "returned": str(found.staged or 0)}


# ── the organization's agent it is held with ends it ──────────────────────────────────────────

# Sends this much to the worker from the agent's own account, with the agent's own token, under this key and with this note (or
# none): the transfer's answer.
Send = Callable[[str, str, str, Optional[str]], Awaitable[Any]]


class AgentsPayout(Payout):
    """The same payout, for the agent of the organization that it is held with."""
    look = "Look at the worker's account on its own registry. If the units are there, an administrator ends this payout as paid. If they are not,"

    def __init__(self, db: AsyncSession, oid: str, agent: str):
        super().__init__(db, oid)
        self.agent = agent

    async def lock(self) -> None:
        try:
            await super().lock()
        except HTTPException as e:      # there is no such order
            raise HTTPException(e.status_code, detail="No such work order for this organization") from e

    async def read(self, ending: str) -> Told:
        status, told = self.order["status"], await read(self.db, self.oid)
        if status not in ("settling", "disputed", "resolving"):
            refuse(f"Order is {status}: no payout of it is held")
        if told is None:
            refuse(f"{self.which} is not held.")
        if str(told.agent or "").lower() != self.agent.lower():
            refuse("no payout of this order is held with this agent")
        return told

    async def look_up(self, told: Told) -> Found:
        from .forensic_readers import ReadFailed
        found = await super().look_up(told)
        self.purse = "your account"
        if found.said.key == "unknown" and found.said.left is not True:
            raise ReadFailed("what this registry keeps under the transfer's key cannot be read")
        return found

    def against(self, ending: str, told: Told, found: Found) -> Optional[str]:
        why, said = super().against(ending, told, found), found.said
        if found.beside:        # an administrator's act: the order has paid more than its bounty, and who keeps what is theirs to say
            return f"{self.which} can only be ended by an administrator. {said.why}"
        if why is not None or ending == RETURN or said.left is True or said.key == "none":
            return why
        if said.key == "claimed" and not told.quiet:
            return self.busy(told)
        # a request under the key would be answered from what is kept there, and send nothing
        return (f"{said.why} This registry does not send the same transfer again within a day. "
                + (f"{self.look} end it by return." if said.left is None else "End it by return."))

    def unsettled(self, ending: str, told: Told, found: Found) -> Optional[str]:
        if found.said.left is not None:
            return None
        if ending == REPLAY and found.said.nothing and datetime.now(timezone.utc) - max((told.since, *told.again)) < KNOWN:
            return None     # a transfer that went through would still answer under the key
        return f"{self.look} send the ending again and say that you have checked."

    async def gate(self, ending: str, found: Found) -> None:
        if ending == REPLAY and found.said.left is not True:
            # what goes to a worker waits while the poster's funds are held, as it did when it was first sent (V0682 82-FH)
            from . import funds_hold
            from .guild_settlement import payee_of
            await funds_hold.payout_gate(self.db, self.order["poster_did"], payee_of(self.order), "guild_held_payout")


async def end_by_agent(db: AsyncSession, oid: str, ending: str, *, agent: str, send: Send, checked: bool = False) -> dict:
    """End an order's payout that is held with this agent of its organization, by `replay` or by `return`, within what the records allow.
    `checked`: the agent has looked at the worker's account, and the units are not there; asked for where no record settles it."""
    payout = AgentsPayout(db, oid, agent)
    told, found = await payout.choose(ending, None, actor=agent, checked=checked)
    if ending == RETURN:
        out = await _returned(payout, told, found, RETURN, agent)
    else:
        if found.said.left is not True:
            found = replace(found, said=await _sent_on(payout, told, send))
        out = await settle(payout, told, found, REPLAY, None, agent)
    return {"ending": ending, "records": found.said.why, **out}


def _in_words(answer: Any) -> str:
    """What a transfer that was not made was answered."""
    try:
        said = answer.json()
    except ValueError:
        said = None
    words = (said.get("detail") or said.get("error_message")) if isinstance(said, dict) else None
    return words if isinstance(words, str) else f"HTTP {answer.status_code}"


async def _sent_on(payout: AgentsPayout, told: Told, send: Send) -> Said:
    """The units go from the agent's account to the worker once more, under the key of their first transfer. An HTTPException when they
    did not, or when nobody knows."""
    from agentvault_registry.routers import guild
    from .guild_settlement import payee_of
    from .payout_outcome import RETRY, stage_failure_outcome
    from .payout_ties import transfer_id_of
    answer = error = None
    try:
        answer = await send(payee_of(payout.order), str(payout.due(told)), KEYS[told.leg].format(payout.oid),
                            note_of(payout.oid) if told.noted else None)
        if guild._xf_answer(answer)[0]:
            transfer = transfer_id_of(answer)
            return Said(True, "The units were sent on now" + (f", with transfer {transfer}." if transfer else "."), transfer_id=transfer)
        words = _in_words(answer)
        said, why = refusal_said(words), words[:300]
        if said.left is True:       # converted for the worker: that is the payment, though it is not delivered yet
            return said
    except Exception as e:  # noqa: BLE001 — what it proves is asked below
        error, why = e, f"the transfer did not answer ({type(e).__name__})"
    logger.error("[HELD] %s: its units were not sent on: %s", payout.which, why)
    if stage_failure_outcome(answer, error).kind == RETRY:
        await payout.opened_again(REPLAY, told, payout.agent, why)
        raise HTTPException(409, detail=f"Nothing changed: the units were not sent on ({why}). The payout is still held with you, and either ending "
                                        f"can be chosen.") from error
    raise HTTPException(502, detail=f"Whether the units reached the worker is not known: {why}. Send an ending again in {QUIET_MINUTES} minutes: the "
                                    f"records are asked first.") from error


async def _returned(payout: Payout, told: Told, found: Found, ending: str, actor: str) -> dict:
    """The worker has none of the units: they go from the agent to the organization, with what the escrow still holds of the bounty, and the
    order is closed unpaid. A return that has begun goes on where it stopped: nothing is taken from the agent's account again."""
    from agentvault_registry.routers import guild
    from . import dispute_settlement, guild_contract_mirror
    db, oid, o = payout.db, payout.oid, payout.order
    bounty, amount = Decimal(str(o["bounty"])), str(payout.due(told))
    theirs = Decimal(0) if found.returned else found.staged      # what the agent was given of it, and not the escrow's again
    remit = {"org_id": await _organization(db, o["poster_did"]), "agent_did": told.agent, "amount": theirs,
             "idempotency_key": RETURNED_BY.format(oid)}
    if not found.returning:
        await payout.take_back(ending, told, found, actor, lambda: org_treasury.remit_agent_to_org(db, **remit), refused=_not_remitted)
    elif theirs:
        try:
            await org_treasury.finish_remit(db, **remit)
        except Exception as e:  # noqa: BLE001 — whatever stopped it, the units have left the agent's account
            await _not_confirmed(payout, ending, "whether its units have reached the organization", e)
    await _rest_goes_out(payout, told, ending, bounty - theirs, REST)
    await payout.still_held(told)
    await db.execute(text("UPDATE guild_work_orders SET status='cancelled', settled_at=now() WHERE id=:o"), {"o": oid})
    await guild._audit(db, oid, await guild._next_seq(db, oid), "stage_returned", actor,
                       {"via": "held_payout", "ending": ending, "amount": amount, "to": o["poster_did"]})
    await db.commit()
    # V0688 87-FU: the whole bounty is back with the organization, and the order's own record says so (a backlog item linked to the order
    # reads this event; without it the item stayed "refund owed" for good)
    await guild._refunded(db, oid, actor, o["bounty"])
    guild._emit("GuildOrderCancelled", oid, {"refund": str(bounty), "via": "held_payout"})
    await guild_contract_mirror.sync_from_order(db, oid)
    closed = await dispute_settlement.close_records_of_held_payout(
        db, oid, actor=actor, note="The payout it was filed about went back to the organization, and its order is closed unpaid.",
        money={"kind": "held_payout", "guild_order_id": oid, "ending": ending, "amount": amount})
    finished = {"records": f"{found.said.why} It is finished: the organization has the whole bounty back, and the order is closed unpaid."}
    return {"status": "cancelled", "amount": amount, "disputes_closed": closed, **(finished if found.returning else {})}


def _not_remitted(error: Exception) -> Optional[str]:
    """Why the agent's account gave nothing to its organization, where that is proven: the remit's own refusals, which come before anything
    moves as the ledger was asked whether one had begun, and the ledger's."""
    return str(error) if type(error) is ValueError else getattr(error, "refused", None)


# ── what waits for an administrator (services/guild_settlement.waiting) ───────────────────────

async def waiting(db: AsyncSession) -> List[Dict[str, Any]]:
    """The held payouts that are before the administrators. `state`: the ending that was chosen already, or None; `endings`: how an administrator
    can end each now; `amount`: what it was to send on, the rest of the bounty being still in the escrow."""
    orders = (await db.execute(text("""
        SELECT o.* FROM guild_work_orders o
        WHERE o.status = 'disputed' AND EXISTS (
            SELECT 1 FROM guild_order_events e WHERE e.order_id = o.id
               AND (e.event_type = :retained OR (e.event_type = 'disputed' AND e.actor_did = 'reaper' AND e.payload->>'xreg' = 'true')))
    """), {"retained": RETAINED})).mappings().all()
    rows = []
    for o in orders:
        told = await read(db, o["id"])
        if told is not None:
            payout = Payout(db, o["id"])
            payout.order = dict(o)
            ends = [PAID, NOT_PAID] if told.chosen is None else [told.chosen] if told.chosen in (PAID, NOT_PAID) else []
            rows.append({**payout.order, "what": "payout", "state": told.chosen, "endings": ends, "amount": payout.due(told), "since": told.since})
    return rows
