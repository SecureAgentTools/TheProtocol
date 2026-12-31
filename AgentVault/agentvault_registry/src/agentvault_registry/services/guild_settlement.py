"""V0687 87-SP: by which rules the escrow of a disputed Guild order is divided. What moves its units is in routers/guild.

They are the rules a contract's split follows (services/contract_settlement), by the same helpers (services/escrow_end):

  - what is divided is what the escrow still holds. The ledger is asked, whoever splits: a settlement that stopped half-way may have
    paid a part, which stays paid, and a split that was begun is finished as it was begun, never with another share;
  - a split waits, and says what for: while a payout of the order is held (services/held_payout), while the ledger cannot be asked, and
    while the worker's share could not travel to the worker's registry. The ruler reads the same sentence before a ruling;
  - the part of a worker on a partner network leaves the escrow under its reservation (services/guild_cross_root), so what left that way
    counts as paid beside the order's own legs, and a payment whose outcome is not known makes the split wait;
  - from its claim on a split is owed. The claim (`resolving`) says what each side gets. When its payout stops an event says why, the
    reaper asks the ledger and sends what is missing, and an administrator may go on with it at any time.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Dict, List, Mapping, NamedTuple, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from . import escrow, held_payout
from .guild_escrow import stake_leg
from .escrow_end import DUE, HELD, SINCE, Trail, attempts, travel_waits
from .held_ending import SHOWN_AFTER_MINUTES

logger = logging.getLogger(__name__)

_Q = Decimal("0.0000000001")
SAME = Decimal("0.0001")            # two shares closer than this are one: a sentence names a share with four digits
RELEASE, SLASH = "release", "slash"  # which way the worker's stake goes: back to the worker, or to the poster

TRAIL = Trail("guild_order_events", "order_id")
# An order whose split was claimed and is not paid to its end. `stopped`: none of its attempts is still running; `last`: why the newest
# one stopped. `pays_worker`: the poster's escrow gives the worker something; `slashes`: a stake set aside here goes to the poster.
# A split claimed before its claim said what each side gets carries no mark: the reaper puts such an order back to disputed.
OWED = f"""
    SELECT o.id, o.poster_did, o.worker_did, COALESCE(o.payee_did, o.worker_did) AS payee, claim.actor_did, claim.payload AS claim,
           {HELD} AS held, {SINCE} AS since, claim.created_at AS ended_at, {DUE} AS due,
           ({HELD} OR tries.failures > 0 OR claim.created_at < now() - make_interval(mins => :stuck)) AS stopped,
           (SELECT e.payload FROM guild_order_events e WHERE e.order_id = o.id AND e.id > claim.id
              AND e.event_type IN ('payout_failed', 'payout_held') ORDER BY (e.event_type = 'payout_held') DESC, e.id DESC LIMIT 1) AS last,
           CAST(claim.payload->>'worker' AS NUMERIC) > 0 AS pays_worker,
           (claim.payload->>'stake' = '{SLASH}' AND EXISTS (
              SELECT 1 FROM guild_bids b WHERE b.order_id = o.id AND b.bidder_did = o.worker_did AND b.stake_status = 'held'
                AND b.stake_amount > 0 AND COALESCE(b.stake_escrow_ref, '') NOT LIKE 'remote:%')) AS slashes
    FROM guild_work_orders o
    {attempts(TRAIL, "o.id", "resolving")}
    WHERE o.status = 'resolving' AND claim.payload->>'owed' = 'true'
"""


def stuck_minutes() -> int:
    """After how long an order that still settles counts as stopped."""
    return int(os.getenv("GUILD_STUCK_MONEY_MINUTES", "30"))


class Waits(Exception):
    """An order that cannot be split now, and why, in the words the ruler reads."""

    def __init__(self, why: str, status_code: int = 409):
        super().__init__(why)
        self.why, self.status_code = why, status_code


def home_of(o: dict) -> Optional[str]:
    """The registry the worker is on, when that is another one."""
    return (o.get("worker_home_registry") or "").strip().rstrip("/") or None


def payee_of(o: dict) -> str:
    """Whom the work is paid to: the account of the worker's organization when the order names one, else the worker."""
    return o.get("payee_did") or o["worker_did"]


def shown(share: Decimal) -> str:
    return f"{share.quantize(SAME).normalize():f}"


# ── before the claim ──────────────────────────────────────────────────────────────────────────

class Plan(NamedTuple):
    """What a split gives each side."""
    share: Decimal                  # the worker's part, 0 to 1
    worker: Decimal
    poster: Decimal
    held: Decimal                   # what is divided: the bounty, or what a settlement that stopped half-way left of it
    parked: Decimal                 # of that settlement, what reached the market's gateway for a worker on another registry
    stake: str                      # which way the worker's stake goes, if one is held

    def claim(self, via: str, note: Optional[str]) -> Dict[str, Any]:
        """The event that claims it. From here on its payout is owed, and what each side gets stands in the order's record."""
        return {"via": via, "worker_share": str(self.share), "worker": str(self.worker), "poster": str(self.poster),
                "held": str(self.held), "stake": self.stake, "note": note, "owed": True,
                **({"parked": str(self.parked)} if self.parked else {})}


def _settlement_legs() -> tuple:
    """The legs by which an order's verified work is paid here (routers/guild._payout_with_royalty, _auto_settle_eval_bounty_xreg)."""
    from agentvault_registry.forge_flags import ROYALTY_MAX_DEPTH
    return ("settle", *(f"settle_roy{i}" for i in range(ROYALTY_MAX_DEPTH + 1)), "settle_xfge")


async def still_held(db: AsyncSession, o: dict, paid: Optional[Dict[str, Decimal]] = None) -> Decimal:
    """What the escrow still holds of this order's bounty, by the ledger's rows (`paid`, when they were read already) and, for a worker on a
    partner network, by the payment's reservation. Waits while either cannot be said. Every end that divides or returns a bounty asks this."""
    from . import cross_root_reservations as _crr, guild_cross_root
    paid = paid if paid is not None else await _paid(db, o["id"], _settlement_legs())
    left = Decimal(str(o["bounty"])) - sum((paid[leg] for leg in _settlement_legs()), Decimal(0))
    if guild_cross_root.crosses(o):
        took = await _crr.sent(db, guild_cross_root.GUILD, o["id"])
        if took.swap_id:
            raise Waits(f"The escrow of Guild order {o['id']} waits: {guild_cross_root.NotKnown(took.swap_id).message}.")
        left -= took.paid
    return max(Decimal(0), left)


async def plan_split(db: AsyncSession, o: dict, share: Decimal) -> Plan:
    """How this share divides what the order's escrow still holds, or Waits with the reason why it cannot be divided so now."""
    from . import guild_cross_root
    oid, bounty, home = o["id"], Decimal(str(o["bounty"])), home_of(o)
    if await held_payout.read(db, oid) is not None:
        raise Waits(held_payout.waits(oid))
    # 91-BD: the worker's collateral is named by which of their deposits on this order it is
    no = (await db.execute(text("SELECT stake_no FROM guild_bids WHERE order_id = :o AND bidder_did = :w"), {"o": oid, "w": o["worker_did"]})).scalar()
    released, slashed = (stake_leg(f"stake_{way}", o["worker_did"], no) for way in (RELEASE, SLASH))
    paid = await _paid(db, oid, ("split_worker", "split_worker_xfge", "split_poster", released, slashed, *_settlement_legs()))
    held = await still_held(db, o, paid)
    given, back = paid["split_worker"] + paid["split_worker_xfge"], paid["split_poster"]
    if given or back:
        # A split that was begun before its claim said what each side gets. It divided the whole bounty, whatever was paid before it
        begun = (given or bounty - back) / bounty
        if abs(begun - share) > SAME:
            raise Waits(f"An earlier split of Guild order {oid} gave the worker a share of {shown(begun)}, and a part of it is paid. It can only "
                        f"be finished as it was begun, with that share.")
        share, worker, poster = begun, given or max(Decimal(0), held - back), back or max(Decimal(0), held - given)
    else:
        worker = (held * share).quantize(_Q)
        poster = held - worker
        if home and worker > 0:
            why = (await guild_cross_root.split_waits(db, o, worker) if guild_cross_root.crosses(o) else
                   await travel_waits(db, who="worker", of=f"Guild order {oid}", what="order", payee=payee_of(o), home=home, share=worker))
            if why is not None:
                raise Waits(why)
    # a stake leaves once: one that an earlier attempt moved goes no other way
    stake = SLASH if paid[slashed] else RELEASE if paid[released] or share >= 1 else SLASH
    return Plan(share, worker, poster, held, paid["settle_xfge"], stake)


async def _paid(db: AsyncSession, oid: str, legs: tuple) -> Dict[str, Decimal]:
    """What the ledger shows under each of these legs of the order; Waits while it cannot be asked."""
    from .forensic_readers import ReadFailed
    refs = {leg: f"guildref:{oid}:{leg}" for leg in legs}
    try:
        moved = await escrow.moved_under(db, refs.values())
    except ReadFailed as e:
        logger.warning("[GUILD] %s: what it has paid could not be read: %s", oid, e)
        raise Waits(f"The ledger could not be asked what Guild order {oid} has paid already, so nothing was changed. Try again later.", 503) from e
    return {leg: moved.get(ref, Decimal(0)) for leg, ref in refs.items()}


# ── a split that was claimed ──────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Owed:
    """A split whose payout is not made yet."""
    order: str
    claim: Dict[str, Any]           # what its claim says: the worker's share and what each side gets
    stopped: bool                   # none of its attempts is still running
    last: Optional[Dict[str, Any]]  # what holds it, or what its newest attempt left behind
    unknown: Optional[str] = None   # V0687 87-TG: what there is to say of a payment to another network whose outcome is not known

    def why(self) -> str:
        """What it waits for, for an administrator."""
        if not self.stopped:
            return f"The split of Guild order {self.order} is under way. Try again in a few minutes."
        last = self.last or {}
        if "due" in last:
            return (f"Guild order {self.order} is split, but its payout is held for an administrator: the ledger shows {last['moved']} under "
                    f"{last['ref']}, where {last['due']} is due.")
        if self.unknown:
            return f"Guild order {self.order} is split, but its payout is not confirmed: {self.unknown}."
        return (f"Guild order {self.order} is split, but its payout is not confirmed: {last.get('error') or 'its request was cut off'}. The "
                f"registry asks the ledger and sends what is missing by itself.")

    def go_on(self, share: Decimal) -> Dict[str, Any]:
        """Its claim, for an administrator who goes on with it. Waits while an attempt is still running, and for any other share than the one
        it was claimed with."""
        claimed = Decimal(self.claim["worker_share"])
        if abs(claimed - share) > SAME:
            raise Waits(f"Guild order {self.order} is being split with a worker's share of {shown(claimed)}: only that split may be finished.")
        if not self.stopped:
            raise Waits(self.why())
        return self.claim


async def owed_split(db: AsyncSession, oid: str) -> Optional[Owed]:
    """The split of this order that was claimed and is not paid to its end, or None."""
    row = (await db.execute(text(f"SELECT w.claim, w.stopped, w.last, o.cross_root IS NOT NULL AS crosses FROM ({OWED}) w "
                                 "JOIN guild_work_orders o ON o.id = w.id WHERE w.id = :o"),
                            {"o": oid, "stuck": stuck_minutes()})).mappings().first()
    if row is None:
        return None
    return Owed(order=oid, claim=held_payout.doc(row["claim"]), stopped=bool(row["stopped"]),
                last=held_payout.doc(row["last"]) if row["last"] else None, unknown=await _not_known(db, {**row, "id": oid}))


async def _not_known(db: AsyncSession, split: Mapping[str, Any]) -> Optional[str]:
    """V0687 87-TG: the worker of this split is on another network, and nobody can say yet whether its payment arrived. This registry does not send
    such a payment again."""
    from . import guild_cross_root
    return await guild_cross_root.not_known(db, split["id"]) if split["crosses"] else None


def ruler(actor: Optional[str]) -> Optional[int]:
    """The administrator an event's actor names ("admin:7"), for the order's dispute record."""
    kind, _, who = (actor or "").partition(":")
    return int(who) if kind == "admin" and who.isdigit() else None


# ── what waits for an administrator (services/dispute_queue shows it) ─────────────────────────

async def waiting(db: AsyncSession) -> List[Dict[str, Any]]:
    """The units of Guild orders that stopped on their way, oldest first: the payouts that are held (services/held_payout), and the splits
    that are held, or have not ended by themselves within the hour (`state`: whether one is held). With them the delivered work of other
    networks' agents that an administrator ends (services/treaty_held)."""
    from . import treaty_held
    splits = (await db.execute(text(f"""
        SELECT w.id, o.title, w.poster_did, w.worker_did, o.currency, 'split' AS what, w.held AS state, w.claim->>'held' AS amount, w.ended_at AS since,
               o.cross_root IS NOT NULL AS crosses
        FROM ({OWED}) w JOIN guild_work_orders o ON o.id = w.id
        WHERE w.held OR w.ended_at < now() - make_interval(mins => :shown)
    """), {"stuck": stuck_minutes(), "shown": SHOWN_AFTER_MINUTES})).mappings().all()
    shown = []
    for s in splits:
        why = None if s["state"] else await _not_known(db, s)
        shown.append({**s, "endings": [], **({"state": "network", "why": why} if why else {})})
    return sorted([*await held_payout.waiting(db), *shown, *await treaty_held.waiting(db)], key=lambda w: (w["since"], w["id"]))
