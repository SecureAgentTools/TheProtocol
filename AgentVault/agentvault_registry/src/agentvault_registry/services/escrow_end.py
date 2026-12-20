"""V0687 87-SP: how an end that was claimed is paid, for a contract's escrow and for a Guild order's.

An act that ends what an escrow holds (a refund, a split) writes its claim and commits it, and only then do units move. From its claim on the
payout is owed until it is made. The rules are the same whoever's escrow it is, and they stand here once:

  - a leg is sent once. The ledger is asked what it holds under the leg's reference (services/escrow.sent_already), and a leg it shows is not
    sent again; while it cannot be asked nothing is sent;
  - the escrow pays accounts of this registry. A leg for a payee on another one goes to the market's gateway here, with a credit that names
    the payee, and the market's worker sends it home. An act whose share could not travel now is refused before its claim (travel_waits);
  - a payout that stops keeps its claim. An event says why (stopped), and the reaper asks the ledger and sends what is missing: half an hour
    after the claim, then 5 minutes after a failure, doubling up to a day (DUE). Where the ledger shows another amount than was due, the
    payout is held for an administrator until the ledger shows what was due (made_up).

A contract's own part is in services/contract_settlement and background_tasks/contract_reaper, a Guild order's in routers/guild,
services/guild_settlement and background_tasks/guild_order_reaper.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import Awaitable, Callable, Dict, List, NamedTuple, Optional, Set

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry.services import escrow

logger = logging.getLogger(__name__)


# ── the legs ──────────────────────────────────────────────────────────────────────────────────

class Leg(NamedTuple):
    """One payment out of an escrow. With `home` its payee is on that other registry: the units go to the market's gateway here, and a
    credit names the payee, so the market's worker sends them home."""
    payee: str
    amount: Decimal
    name: str                       # the last part of its reference
    reason: str = ""                # what the ledger books it as, where the book does not say it
    home: Optional[str] = None

    @property
    def sent_as(self) -> str:
        """Its name on the ledger, which tells the two ways apart."""
        return self.name + ("_xfge" if self.home else "")


@dataclass(frozen=True)
class Book:
    """Whose escrow the legs leave."""
    refs: str                       # how their references begin: "ctrref:<contract>:", "guildref:<order>:"
    send: Callable[[str, Leg], Awaitable[dict]]     # pays a leg to this account here, under its reference
    origin: str                     # how its credits for payees on other registries are marked (services/exchange_service)
    credit: Optional[str] = None    # such a credit's reference, where it is not the leg's own

    def ref(self, leg: Leg) -> str:
        return self.refs + leg.sent_as


async def sent_before(db: AsyncSession, due: Dict[str, Decimal]) -> Set[str]:
    """Of these legs ({reference: amount due}) the ones an earlier attempt sent, as the ledger shows them. EscrowError 503 while it cannot be
    asked, and escrow.OtherAmount when it shows another amount than was due: nothing is sent then."""
    from agentvault_registry.services.forensic_readers import ReadFailed
    try:
        return await escrow.sent_already(db, due)
    except ReadFailed as e:
        raise escrow.EscrowError(503, "the ledger could not be asked what an earlier attempt sent, so nothing was sent now") from e


async def pay_legs(db: AsyncSession, book: Book, legs: List[Leg], *, ask_first: bool) -> List[Leg]:
    """Send these legs, each under its own reference. `ask_first` when an earlier attempt may have sent some: what the ledger holds
    under their references is not sent again, and while it cannot be read nothing is sent. Returns the legs as they were paid: one
    for another registry that an earlier release of this software had paid into an account here comes back without its home."""
    sent = await sent_before(db, {book.ref(at): at.amount for leg in legs for at in (leg, leg._replace(home=None))}) if ask_first else set()
    paid = []
    for leg in legs:
        if leg.home and book.ref(leg._replace(home=None)) in sent:
            leg = leg._replace(home=None)
        ref = book.ref(leg)
        if leg.home:
            from agentvault_registry.services import exchange_passport, exchange_service
            if ref not in sent:
                await book.send(await exchange_passport.ensure_gateway(db), leg)
            # written once the units are with the gateway, and once for its reference: an attempt that finds both adds nothing
            await exchange_service._add_gateway_credit(db, leg.payee, leg.home[:128], leg.amount, book.origin, book.credit or ref)
            await db.commit()
        elif ref not in sent:
            await book.send(leg.payee, leg)
        paid.append(leg)
    return paid


# ── before the claim ──────────────────────────────────────────────────────────────────────────

async def travel_waits(db: AsyncSession, *, who: str, of: str, what: str, payee: str, home: str, share: Decimal) -> Optional[str]:
    """Why a share for a payee on another registry cannot be sent there now; None when it can. The market's worker sends it home, so it
    waits while the market is switched off here, and while that worker's send would be refused: its own route is asked, which may ask
    other registries, so no row is locked meanwhile. `who` is paid (the provider, the worker) `of` what ("contract ctr_1", "Guild order
    gwo_1"), and `what` stays disputed until then."""
    from agentvault_registry.services import exchange_service, smart_transfer
    where, stays = f"The {who} of {of} is on another registry, {home}", f"Nothing is paid and the {what} stays disputed"
    if not exchange_service.EXCHANGE_ENABLED:
        return (f"{where}, and a share is sent there by this registry's market, which is switched off (EXCHANGE_ENABLED). {stays}: "
                f"switch the market on first, or settle it with nothing for the {who}.")
    route = await smart_transfer.derive_route(db, exchange_service.GATEWAY_DID, payee, str(share))
    if route.method == "refused":
        return f"{where}, and units cannot be sent there now: {route.refusal_detail} {stays}."
    return None


# ── a payout that stopped ─────────────────────────────────────────────────────────────────────

def why_stopped(error: BaseException) -> str:
    """Why a move of units stopped, in a few words for the record and for the answer. The whole error is logged."""
    if isinstance(error, escrow.OtherAmount):
        return str(error)
    if isinstance(error, escrow.EscrowError):
        return error.message[:300]
    status = getattr(error, "status_code", None)
    if status:
        return f"the ledger refused or did not answer (HTTP {status})"
    return f"the ledger did not answer ({type(error).__name__})"


class Stop(NamedTuple):
    """What a payout that stopped leaves behind: its event, and what its caller hears after "... is not confirmed: "."""
    event: str
    payload: dict
    told: str


def stopped(error: BaseException) -> Stop:
    if isinstance(error, escrow.OtherAmount):
        return Stop("payout_held", {"ref": error.ref, "due": str(error.due), "moved": str(error.moved), "held_for": "admin"},
                    f"{why_stopped(error)}. It is held for an administrator.")
    return Stop("payout_failed", {"error": why_stopped(error)},
                f"{why_stopped(error)}. The registry asks the ledger and sends what is missing by itself; nothing more is needed.")


# ── what is owed ──────────────────────────────────────────────────────────────────────────────
# Pieces of the query that finds the ends whose payout is owed (contract_reaper.OWED, guild_settlement.OWED): the event that claimed the
# end, what its attempts left behind, and when the next one is due: half an hour after the claim (a first attempt may still be under way),
# then 5 minutes after a failure, doubling up to a day. One that is held for an administrator is not tried again before the ledger shows
# what was due (made_up).

class Trail(NamedTuple):
    """Where the events of these ends are kept, and by which column."""
    table: str
    key: str


HELD = "COALESCE(tries.held, false)"
SINCE = "COALESCE(tries.last_failed, claim.created_at)"
DUE = f"""{SINCE} < now() - make_interval(mins => CASE WHEN COALESCE(tries.failures, 0) = 0
               THEN :stuck ELSE LEAST(5 * power(2, LEAST(tries.failures, 12) - 1), 1440)::int END)"""


def attempts(trail: Trail, of: str, *claims: str) -> str:
    """The joins that name them: `claim`, the newest of these events of the end `of`, and `tries`, what came after it."""
    return f"""JOIN LATERAL (SELECT e.id, e.event_type, e.actor_did, e.payload, e.created_at FROM {trail.table} e
                  WHERE e.{trail.key} = {of} AND e.event_type IN ({', '.join(f"'{c}'" for c in claims)})
                  ORDER BY e.id DESC LIMIT 1) claim ON true
    JOIN LATERAL (SELECT COUNT(*) FILTER (WHERE e.event_type = 'payout_failed') AS failures,
                         MAX(e.created_at) FILTER (WHERE e.event_type = 'payout_failed') AS last_failed,
                         BOOL_OR(e.event_type = 'payout_held') AS held
                  FROM {trail.table} e
                  WHERE e.{trail.key} = {of} AND e.id > claim.id AND e.event_type IN ('payout_failed', 'payout_held')) tries ON true"""


async def made_up(db: AsyncSession, owed: str, trail: Trail, *, stuck: int, read: int) -> List[str]:
    """Of the ends that are held because the ledger showed another amount than was due, those it now shows the due amount for: what was
    missing was sent by hand under the same reference. The ledger is asked every round, for some of them at a time."""
    from agentvault_registry.services.forensic_readers import ReadFailed
    rows = (await db.execute(text(f"""
        SELECT o.id, h.ref, h.due FROM ({owed}) o
        JOIN LATERAL (SELECT e.payload->>'ref' AS ref, CAST(e.payload->>'due' AS NUMERIC) AS due FROM {trail.table} e
                      WHERE e.{trail.key} = o.id AND e.event_type = 'payout_held' ORDER BY e.id DESC LIMIT 1) h ON true
        WHERE o.held ORDER BY random() LIMIT {int(read)}
    """), {"stuck": stuck})).all()
    if not rows:
        return []
    try:
        moved = await escrow.moved_under(db, [ref for _id, ref, _due in rows])
    except ReadFailed as e:
        logger.warning("[ESCROW] %d held payout(s) wait: %s", len(rows), e)
        return []
    return [end for end, ref, due in rows if moved.get(ref) == due]
