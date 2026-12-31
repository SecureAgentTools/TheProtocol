"""CONTRACT SPINE — settlement core (P2, 2026-07-25).

Everything that moves money for a contract lives HERE, on the shared escrow rail
(`services/escrow.py`, `ctrref:{cid}:{leg}` legs → TEG treasury, zero-sum, Δ=0 by construction).

Doctrine (the §HARDENING invariants, restated where they bite):
  I-C2  claim-first — callers CLAIM the status transition (guarded UPDATE, committed) BEFORE any
        function here runs a leg. The reaper may re-drive `releasing` because of exactly that.
        The claim is written under the contract's own row lock, after both states were read there:
        the contract's and its milestones' (lock_contract; V0686 86-DS).
  I-C3  every leg's Idempotency-Key == its ref; amounts derive from SNAPSHOTS (fee_bps,
        template_royalty_bps, milestone.amount) so a re-drive replays byte-identical params.
  I-C6  Σ milestone.amount == total_amount (validated at create; asserted in E2E).
  I-C9  a missing optional payee (template author gone, org treasury absent) DROPS that leg and
        the payout re-sums to the full remainder — settlement never blocks on a royalty.
  I-C11 a payout is sent once. The call that claimed it sends its legs; a later drive asks the
        ledger first (escrow.sent_already: a key is forgotten after 24 hours, a row is not) and
        sends only what is missing. A payout to another registry leaves once per claim: its keys
        carry the claim's number, and nothing re-drives one by itself (V0686 86-DS).
  I-C12 an end that was claimed is owed until it is paid. A refund or a split that stops keeps the
        contract's end, says so in an event, and the reaper finishes it (V0686 86-DS).
  I-C13 the escrow pays accounts of this registry. What a split gives a provider on another one goes to
        the market's gateway account here, with a credit that names the provider, and the market's
        worker sends it home: the way a Guild order's split takes. A split whose share cannot travel
        now is refused before the claim, and the contract stays disputed (V0686 86-DS).
  I-C10 one settlement authority per escrow: a contract that mirrors a Guild order (origin_surface='guild')
        shows the order, and only the order moves its escrow. Every act on a contract asks refuse_mirrored()
        before its claim, and the three functions that pay ask it before any leg (V0686 86-MR).

Leg map for milestone `m` of contract `c` (gross = m.amount):
    fee      = gross · c.fee_bps/10000          → stays in treasury (NOT a leg — guild-identical)
    royalty  = gross · c.template_royalty_bps/10000  → template author   leg  m{seq}:settle_tpl
    payout   = gross − fee − royalty            → payee (or provider)   leg  m{seq}:settle
    forge lineage carve (FORGE_ROYALTY_ENABLED) further splits `payout` via
    forge_royalty.compute_legs (legs sum EXACTLY to payout) — combined template+forge carve is
    clamped to CONTRACT_ROYALTY_STACK_CAP_BPS (D2, default 750) with the overflow returned to the
    payee leg, re-summed exactly.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Collection, Dict, List, NamedTuple, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry.services import contract_cross_root as _cx
from agentvault_registry.services import escrow
from agentvault_registry.services import ruling_parts  # V0691 91-CH2: what a ruling does to each part
from agentvault_registry.services import work_steps  # V0691 91-CH: rounds of changes on a delivery
from agentvault_registry.services.escrow_end import Book, Leg, pay_legs, stopped, travel_waits, why_stopped

logger = logging.getLogger(__name__)

_Q = Decimal("0.0000000001")


# ── shared row/audit helpers (router + reaper both use these) ─────────────────────────────────

async def load_contract(db: AsyncSession, cid: str) -> Optional[dict]:
    row = (await db.execute(text("SELECT * FROM contracts WHERE id=:c"), {"c": cid})).mappings().first()
    return dict(row) if row else None


async def load_milestone(db: AsyncSession, cid: str, seq: int) -> Optional[dict]:
    row = (await db.execute(text(
        "SELECT * FROM contract_milestones WHERE contract_id=:c AND seq=:s"),
        {"c": cid, "s": seq})).mappings().first()
    return dict(row) if row else None


def mirror_refusal(c: dict) -> Optional[str]:
    """Why an act on this contract is refused, when it mirrors a Guild order; None for a contract with its own escrow.
    An awarded order mints a contract that shows it (services/guild_contract_mirror.py: origin_surface='guild',
    origin_ref the order's id, the order's own escrow reference). The column is read as a key on purpose: a row read
    without it cannot be judged, and nothing is claimed or paid on it."""
    if c["origin_surface"] != "guild":
        return None
    order = f"Guild order {c['origin_ref']}" if c.get("origin_ref") else "a Guild order"
    return f"Contract {c['id']} mirrors {order}, which holds the escrow and settles it: act on the order."


def refuse_mirrored(c: dict) -> None:
    """409, naming the Guild order to act on, for a contract that mirrors one. A route asks this before its claim, so a
    refusal changes no row; drive_release, refund_remainder and resolve_split ask it before any leg."""
    refuse(mirror_refusal(c))


def refuse(why: Optional[str]) -> None:
    """409 with this sentence, when there is one."""
    if why is not None:
        raise HTTPException(409, detail=why)


# ── one act at a time on a contract's units (V0686 86-DS) ─────────────────────────────────────
# Two states guard the same units: the contract's and its milestones'. An act that sets units aside, pays them out or gives them
# back locks the contract's row, reads both states, writes its claim and commits; only then is the ledger asked. The contract's
# row is always taken before a milestone's, so two acts never wait for each other.

# An accept that still takes the client's units (or never ended: the reaper asks the ledger then, and ends it).
SETTING_ASIDE = "(status='agreed' AND escrow_ref IS NULL AND total_amount > 0 AND origin_surface <> 'legacy')"


def stuck_minutes() -> int:
    """How long a payout may be under way before this registry takes it that its request has ended."""
    return int(os.getenv("CONTRACT_STUCK_MONEY_MINUTES", "30"))


# The releases under way, each with the number its claim wrote, and whether it is HELD: it stopped without a proof of what
# moved, or it went to another registry in a request that has ended, with no transfer recorded for it. Nothing finishes a held
# release by itself. The lock, the reaper and the administrators' queue read this one rule.
# V0691 91-CH2: a release a ruling claimed (`ruled`) has no request behind it and records no transfer: the market pays it, which can be
# asked and finished at any time, so its age never holds it.
# V0688 87-TC: a release to a provider on a network across a treaty is held only when it stopped without a proof (an event says so), never by its age:
# its payment is a swap out of the room kept for it, and the room's own record says whether it was made, so the reaper finishes it.
RELEASING = """
    SELECT m.contract_id, m.seq, last.created_at AS since, COALESCE(claim.ruling = 'true', false) AS ruled,
           COALESCE(last.event_type IN ('release_failed', 'release_held')
                    OR (NULLIF(TRIM(c.counterparty_home_registry), '') IS NOT NULL AND c.cross_root IS NULL AND m.payout_transfer_id IS NULL
                        AND claim.ruling IS DISTINCT FROM 'true' AND last.created_at < now() - make_interval(mins => :stuck)), false) AS held
    FROM contract_milestones m
    JOIN contracts c ON c.id = m.contract_id AND c.origin_surface <> 'guild'
    LEFT JOIN LATERAL (SELECT e.event_type, e.created_at FROM contract_events e
                       WHERE e.contract_id = m.contract_id AND e.payload->>'seq' = CAST(m.seq AS TEXT)
                         AND e.event_type IN ('releasing', 'release_failed', 'release_held')
                       ORDER BY e.id DESC LIMIT 1) last ON true
    LEFT JOIN LATERAL (SELECT e.payload->>'ruling' AS ruling FROM contract_events e
                       WHERE e.contract_id = m.contract_id AND e.payload->>'seq' = CAST(m.seq AS TEXT) AND e.event_type = 'releasing'
                       ORDER BY e.id DESC LIMIT 1) claim ON true
    WHERE m.status = 'releasing'
"""


@dataclass(frozen=True)
class Standing:
    """How a contract stands: its row, its releases under way, and whether its accept has ended."""
    row: dict
    releasing: Tuple[int, ...] = ()     # milestones whose release is under way
    held: Tuple[int, ...] = ()          # milestones whose release is held for an administrator
    setting_aside: bool = False         # the accept is still taking the client's units
    changing: bool = False              # V0691 91-CH3: a raise both sides signed is still being set aside

    def no_delivery(self) -> Optional[str]:
        """Why nothing may follow the accept yet; None once the units are set aside."""
        if self.changing:
            return (f"A change both sides signed for contract {self.row['id']} is still being set aside. Try again in a minute.")
        if self.setting_aside:
            return f"The client's units for contract {self.row['id']} are still being set aside. Try again in a minute."
        return None

    def no_release(self) -> Optional[str]:
        """Why no release may start now; None when one may."""
        if self.row["status"] not in ("agreed", "in_progress", "disputed"):
            return f"Contract {self.row['id']} is {self.row['status']}: nothing is released from it any more."
        if self.changing:
            return f"A change both sides signed for contract {self.row['id']} is still being set aside. Try again in a minute."
        return None

    def no_exit(self) -> Optional[str]:
        """Why an act that returns or splits all the contract still holds must wait; None when it may start."""
        if self.held:
            return (f"The release of milestone {self.held[0]} of contract {self.row['id']} is held for an administrator: its units may have "
                    f"reached the provider. The contract can be ended once that release is settled.")
        if self.releasing:
            return f"The release of milestone {self.releasing[0]} of contract {self.row['id']} is under way. Try again when it has ended."
        return self.no_delivery()


async def lock_contract(db: AsyncSession, cid: str) -> Standing:
    """Lock the contract's row until this transaction ends, then read how it stands. Each statement reads anew, so what another
    act committed before this one was given the lock is seen here."""
    return await read_standing(db, cid, lock=True)


async def read_standing(db: AsyncSession, cid: str, *, lock: bool = False) -> Standing:
    """How the contract stands now. Only an act that holds the lock (lock_contract) may decide on it."""
    row = (await db.execute(text(f"SELECT *, {SETTING_ASIDE} AS setting_aside FROM contracts WHERE id=:c"
                                 + (" FOR NO KEY UPDATE" if lock else "")), {"c": cid})).mappings().first()
    if row is None:
        raise HTTPException(404, detail="Contract not found")
    row = dict(row)
    setting_aside = bool(row.pop("setting_aside", False))
    # in the same statement, after the lock: seq 0 (parts count from 1) says that a raise is being set aside (services/contract_change)
    under_way = (await db.execute(text(f"SELECT r.seq, r.held FROM ({RELEASING}) r WHERE r.contract_id=:c "
                                       "UNION ALL SELECT 0, NULL FROM contract_changes WHERE contract_id=:c AND state='sent' ORDER BY 1"),
                                  {"c": cid, "stuck": stuck_minutes()})).all()
    changing = any(seq == 0 for seq, _held in under_way)
    under_way = [(seq, held) for seq, held in under_way if seq]
    return Standing(row=row, setting_aside=setting_aside, changing=changing,
                    releasing=tuple(int(seq) for seq, held in under_way if not held),
                    held=tuple(int(seq) for seq, held in under_way if held))


async def _lock_row(db: AsyncSession, cid: str) -> None:
    """The contract's row, before a milestone's is written."""
    await db.execute(text("SELECT 1 FROM contracts WHERE id=:c FOR NO KEY UPDATE"), {"c": cid})


def provider_home(c: dict) -> Optional[str]:
    """The registry the provider is homed on when that is another one; None for a provider of this registry."""
    return (c.get("counterparty_home_registry") or "").strip() or None


class SentOn(NamedTuple):
    """The names of a release that is sent on to another registry, under one claim: the reference its stage leaves the escrow
    under, the one its units come back under, and the message and the key of the client's own transfer. The release and the
    administrators' act on a held one (services/held_release) name them here."""
    stage: str
    back: str
    message: str
    key: str


def sent_on(cid: str, seq: int, claim: Optional[int]) -> SentOn:
    ref = f"ctrref:{cid}:m{seq}"
    return SentOn(stage=f"{ref}:xf_stage:{claim}", back=f"{ref}:xf_stage_return:{claim}", message=f"{ref}:xf:{claim}",
                  key=f"ctr-{cid}-m{seq}-xfsettle-{claim}")


def redrive_refusal(c: dict, m: dict) -> Optional[str]:
    """Why a release that is already under way may not be driven again; None when it may. One to another registry leaves once,
    with the call that claimed it; what is left of it after its transfer was recorded are legs on this registry."""
    if provider_home(c) is None or m.get("payout_transfer_id") or _cx.crossing(c):
        return None     # a payment across a treaty is made once whatever calls: the record of its room answers (contract_cross_root.made)
    return (f"The release of milestone {m['seq']} of contract {c['id']} is already under way to the provider's registry and is not sent a "
            f"second time. If it does not end, an administrator settles it.")


async def still_held(db: AsyncSession, c: dict) -> Decimal:
    """What the escrow holds for the contract's open milestones: nothing when no units were ever set aside. A milestone whose
    release is under way is not counted: its units are on their way."""
    if not c.get("escrow_ref"):
        return Decimal("0")
    from .contract_views import OPEN_PART       # V0689 89-CS: one rule, with what a list shows as held
    return Decimal(str((await db.execute(text(
        f"SELECT COALESCE(SUM(amount),0) FROM contract_milestones WHERE contract_id=:c AND {OPEN_PART}"),
        {"c": c["id"]})).scalar() or 0))


async def _pay_legs(db: AsyncSession, cid: str, legs: List[Leg], *, ask_first: bool) -> List[Leg]:
    """Send these legs of a contract's escrow (services/escrow_end.pay_legs)."""
    from agentvault_registry.services.exchange_service import CONTRACT_SHARE
    refs = f"ctrref:{cid}:"
    return await pay_legs(db, Book(
        refs, lambda to, leg: escrow.escrow_payout(db, to, leg.amount, refs + leg.sent_as, reason=leg.reason), CONTRACT_SHARE),
        legs, ask_first=ask_first)


async def next_seq(db: AsyncSession, cid: str) -> int:
    n = (await db.execute(text(
        "SELECT COALESCE(MAX(seq),0)+1 FROM contract_events WHERE contract_id=:c"), {"c": cid})).scalar()
    return int(n or 1)


async def audit(db: AsyncSession, cid: str, seq: int, etype: str,
                actor: Optional[str], payload: Optional[dict]) -> None:
    await write_step(db, cid, seq, etype, actor, payload)
    tell_step(cid, seq, etype)


async def write_step(db: AsyncSession, cid: str, seq: int, etype: str,
                     actor: Optional[str], payload: Optional[dict]) -> None:
    """The contract's event alone: for a step whose card and notices wait for something it has to name (`tell_step` then)."""
    await db.execute(text("""
        INSERT INTO contract_events (contract_id, seq, event_type, actor_did, payload)
        VALUES (:c, :q, :e, :a, CAST(:p AS JSONB))
    """), {"c": cid, "q": seq, "e": etype, "a": actor, "p": json.dumps(payload or {})})


def tell_step(cid: str, seq: int, etype: str) -> None:
    """Whoever follows a written step of a contract."""
    # V0689 89-OC: the contract's card follows every step, once this transaction has committed (lazy: it imports the chat service)
    from agentvault_registry.services import contract_live_card, step_notices
    contract_live_card.refresh_soon(cid, seq, etype)
    step_notices.contract_event(cid, seq, etype)        # V0689 89-ES: whoever the step concerns hears it


async def claim_release(db: AsyncSession, cid: str, seq: int, actor: Optional[str], stars: Optional[int] = None,
                        ruling: bool = False) -> int:
    """The event of a release its caller just claimed, in the same transaction. Its number names every move of this release. V0689 89-CS:
    the stars given with it stand here, so a release this registry finishes later rates the work as the caller did."""
    claim = await next_seq(db, cid)
    await audit(db, cid, claim, "releasing", actor, {"seq": seq, "claim": claim, **({"stars": stars} if stars is not None else {}),
                                                     **({"ruling": True} if ruling else {})})
    return claim


async def claimed_by_ruling(db: AsyncSession, cid: str, seq: int) -> bool:
    """V0691 91-CH2: the latest claim of this part's release is a ruling's: nobody's own request stands behind it."""
    return (await db.execute(text(
        "SELECT payload ->> 'ruling' FROM contract_events WHERE contract_id=:c AND event_type='releasing' AND payload ->> 'seq' = :s "
        "ORDER BY seq DESC LIMIT 1"), {"c": cid, "s": str(seq)})).scalar() == "true"


RULED_PART = "A ruling stands: this part is paid."


async def refuse_ruled_part(db: AsyncSession, cid: str, seq: int) -> None:
    """V0691 91-CH2: 409 for a part a ruling releases and that is not paid yet."""
    status_now = (await db.execute(text("SELECT status FROM contract_milestones WHERE contract_id=:c AND seq=:s"),
                                   {"c": cid, "s": seq})).scalar()
    if status_now == "releasing" and await claimed_by_ruling(db, cid, seq):
        raise HTTPException(409, detail=RULED_PART)


async def _claimed_stars(db: AsyncSession, cid: str, seq: int) -> Optional[int]:
    """The stars the latest claim of this milestone's release names, or None."""
    said = (await db.execute(text(
        "SELECT payload ->> 'stars' FROM contract_events WHERE contract_id=:c AND event_type='releasing' AND payload ->> 'seq' = :s "
        "ORDER BY seq DESC LIMIT 1"), {"c": cid, "s": str(seq)})).scalar()
    return int(said) if str(said or "").isdigit() else None


async def _last_stars(db: AsyncSession, cid: str) -> Optional[int]:
    """V0691 91-CH: the last stars the client gave with a release of any part, or None."""
    said = (await db.execute(text(
        "SELECT payload ->> 'stars' FROM contract_events WHERE contract_id=:c AND event_type='releasing' AND payload ->> 'stars' IS NOT NULL "
        "ORDER BY seq DESC LIMIT 1"), {"c": cid})).scalar()
    return int(said) if str(said or "").isdigit() else None


def emit(event_type: str, cid: str, data: dict, key: Optional[str] = None) -> None:
    """Fire-and-forget ES event (guild `_emit` twin; registry emitter is fail-open — no policy
    rows needed for the new Contract* types, and they never emit from TEG)."""
    try:
        from agentvault_registry.event_emitter import get_event_emitter
        get_event_emitter().emit_background(event_type=event_type, aggregate_id=cid, data=data, idempotency_key=key)
    except Exception:  # noqa: BLE001
        # §S4: a ledger event on a money path at debug level is invisible in
        # production (prod logs at INFO). Best-effort, but not unobservable.
        logger.warning("[CONTRACT] emit %s skipped for %s", event_type, cid, exc_info=True)


# §NOTIFV2 — which PARTY a contract notification is FOR. This piggybacks on webhook()
# deliberately: it is the one function every transition already calls POST-COMMIT from every
# surface (router, reaper, settlement driver, legacy adapter, guild mirror), so wiring here
# means a rolled-back transition can never phantom-notify and no new surface can forget to.
# contract.created is absent on purpose (draft noise); contract.accepted is the legacy-adapter
# alias of agreed and maps to the same type.
_NOTIFY_TARGET = {
    "contract.offered": ("contract.offered", "provider"),      # a private offer landed on you
    "contract.agreed": ("contract.agreed", "both"),
    "contract.accepted": ("contract.agreed", "both"),
    "contract.milestone_submitted": ("contract.milestone_submitted", "client"),
    "contract.milestone_released": ("contract.milestone_released", "provider"),
    "contract.disputed": ("contract.disputed", "both"),
    "contract.completed": ("contract.completed", "both"),
    "contract.cancelled": ("contract.cancelled", "both"),
}

_NOTIFY_TITLE = {
    "contract.offered": "Contract offer received",
    "contract.agreed": "Contract agreed - escrow funded",
    "contract.milestone_submitted": "Milestone delivered - your review",
    "contract.milestone_released": "Milestone released - you were paid",
    "contract.disputed": "Contract disputed",
    "contract.completed": "Contract completed",
    "contract.cancelled": "Contract cancelled",
}


def webhook(event: str, c: dict, extra: Optional[dict] = None) -> None:
    """Owner-scoped fan-out to both parties' developers; fire-and-forget. Reads never call this
    (I-C8). §NOTIFV2: also fans out the typed PUSH notification for the party the event is FOR
    — dark until NOTIFY_V2_MODE=on because these keys have no legacy default (new types are
    silent under legacy verdicts, by design)."""
    try:
        import asyncio as _aio
        from agentvault_registry.background_tasks.reactor_helpers import dispatch_webhook_for_agents
        data = {"contract_id": c["id"], "status": c.get("status"),
                "client_did": c.get("client_did"), "provider_did": c.get("provider_did"),
                **(extra or {})}
        dids = [d for d in (c.get("client_did"), c.get("provider_did")) if d]
        _aio.create_task(dispatch_webhook_for_agents(event, data, dids, source_label="contracts_v2"))
    except Exception:  # noqa: BLE001
        logger.debug("[CONTRACT] webhook %s skipped", event, exc_info=True)
    try:
        target = _NOTIFY_TARGET.get(event)
        refused = event == "contract.cancelled" and bool((extra or {}).get("refused"))
        if refused:     # V0689 89-CS: a refusal is told to the client alone, with its reason; subscribers hear a cancellation
            target = ("contract.refused", "client")
        if not target:
            return
        type_key, party = target
        if party == "client":
            n_dids = [c.get("client_did")]
        elif party == "provider":
            n_dids = [c.get("provider_did")]
        else:
            n_dids = [c.get("client_did"), c.get("provider_did")]
        n_dids = [d for d in n_dids if d]
        if not n_dids:
            return
        import asyncio as _aio
        from agentvault_registry.background_tasks.push_notify import notify_agent_owners
        cid_short = str(c.get("id") or "")[:16]
        amt = c.get("total_amount")
        ccy = c.get("currency") or ""
        seq = (extra or {}).get("seq")
        bits = [str(c.get("title") or cid_short)]
        if seq is not None:
            bits.append(f"milestone {seq}")
        if amt is not None:
            bits.append(f"{amt} {ccy}".strip())
        if refused:
            bits.append(str((extra or {}).get("reason") or ""))
        _aio.create_task(notify_agent_owners(
            type_key, n_dids,
            title="Offer refused" if refused else _NOTIFY_TITLE.get(event, "Contract update"),
            message=" - ".join(bits)[:180],
            tags="scroll",
            priority="high" if type_key == "contract.disputed" else "default",
            click=f"/ui/#/guild/contracts/{c.get('id')}" if c.get("id") else "/ui/#/contracts",     # V0689 89-ES: opens it
        ))
    except Exception:  # noqa: BLE001
        logger.debug("[CONTRACT] notify %s skipped", event, exc_info=True)


# ── leg computation (pure, deterministic) ─────────────────────────────────────────────────────

async def accept_failed_this_hour(db: AsyncSession, cid: str) -> bool:
    """89-LH: whether an accept of this offer already failed in this clock hour, asked before this attempt's own row is written.
    Anybody may press accept on an open offer again and again; the client's owner is told of it once an hour."""
    return (await db.execute(text(
        "SELECT 1 FROM contract_events WHERE contract_id = :c AND event_type = 'escrow_failed' "
        "AND created_at >= date_trunc('hour', now()) LIMIT 1"), {"c": cid})).first() is not None


def tell_client_not_set_aside(c: dict, why: str, *, raised: Optional[Decimal] = None) -> None:
    """89-LH: a provider could not take an offer because the client's units could not be set aside. The reason is the client's
    own, so only the client's owner is told it. `raised`: what a change of terms would have added (V0691 91-CH3): the contract stands as
    it was, and the words say so. Never raises."""
    client = c.get("client_did")
    if not client:
        return
    try:
        import asyncio as _aio
        from agentvault_registry.background_tasks.push_notify import notify_agent_owners
        from agentvault_registry.services.work_ways import amount_text
        name, currency = c.get("title") or str(c.get("id") or "")[:16], c.get("currency") or ""
        title, what = "Contract acceptance failed", f'{name} - {c.get("total_amount")} {currency}'.strip()
        if raised is not None:
            title, what = "Contract raise not set aside", f'{name} - {amount_text(raised)} {currency} more'
        _aio.create_task(notify_agent_owners(
            "contract.accept_failed", [client], title=title,
            message=f"{what}: the units were not set aside. {why}"[:180], tags="scroll", priority="default",
            click="/ui/#/contracts"))
    except Exception:  # noqa: BLE001
        logger.debug("[CONTRACT] notify contract.accept_failed skipped", exc_info=True)


async def _template_royalty_payee(db: AsyncSession, c: dict) -> Optional[str]:
    """Resolve the template author payee: owner agent if it still exists, else the maintaining
    org's AGORA treasury agent, else None (drop the leg — I-C9)."""
    if not c.get("template_version_id"):
        return None
    row = (await db.execute(text("""
        SELECT t.owner_agent_did, t.maintained_by_org_id
        FROM contract_template_versions v JOIN contract_templates t ON t.id = v.template_id
        WHERE v.id = :v
    """), {"v": c["template_version_id"]})).first()
    if not row:
        return None
    owner, org = row[0], row[1]
    if owner and (await db.execute(text(
            "SELECT 1 FROM agents WHERE did=:d AND status='active'"), {"d": owner})).first():
        return owner
    if org:
        # §ORGTREASURY (Track C): the ONE resolver — prefers the org's own treasury, falls back
        # to its first AGORA listing (deterministically; this site used to LIMIT 1 unordered).
        from agentvault_registry.services.org_treasury import resolve_org_treasury_did
        t = await resolve_org_treasury_did(db, str(org))
        if t:
            return t
    return None


async def compute_release_legs(db: AsyncSession, c: dict, m: dict
                               ) -> Tuple[Decimal, List[Tuple[str, Decimal, str]]]:
    """→ (fee, [(did, amount, leg_name), …]). Deterministic from snapshots; legs sum to
    gross − fee EXACTLY. Zero-amount milestones → (0, [])."""
    gross = Decimal(str(m["amount"]))
    if gross <= 0:
        return Decimal("0"), []
    seq = int(m["seq"])
    fee = (gross * Decimal(int(c.get("fee_bps") or 0)) / Decimal(10000)).quantize(_Q)

    royalty = Decimal("0")
    tpl_payee = None
    tpl_bps = int(c.get("template_royalty_bps") or 0)
    if tpl_bps > 0:
        tpl_payee = await _template_royalty_payee(db, c)
        if tpl_payee:
            royalty = (gross * Decimal(tpl_bps) / Decimal(10000)).quantize(_Q)

    payout = gross - fee - royalty
    payee = c.get("payee_did") or c["provider_did"]
    legs: List[Tuple[str, Decimal, str]] = []

    # forge lineage carve on the payout (guild's _payout_with_royalty twin), stack-capped (D2)
    carve: List[Tuple[str, Decimal]] = [(payee, payout)]
    try:
        from agentvault_registry.forge_flags import royalty_enabled
        if royalty_enabled() and payout > 0:
            from agentvault_registry.services import forge_royalty
            carve = await forge_royalty.compute_legs(db, payout, payee)
    except Exception as e:  # noqa: BLE001
        logger.warning("[CONTRACT] forge carve unavailable (%s) — paying undivided", e)
        carve = [(payee, payout)]
    if len(carve) > 1:
        # D2 stack cap: template royalty + forge lineage carve together never exceed
        # CONTRACT_ROYALTY_STACK_CAP_BPS of gross; overflow returns to the payee head leg.
        cap_bps = int(os.getenv("CONTRACT_ROYALTY_STACK_CAP_BPS", "750"))
        cap_amt = (gross * Decimal(cap_bps) / Decimal(10000)).quantize(_Q) - royalty
        forge_amt = sum((a for (_d, a) in carve[1:]), Decimal("0"))  # head leg = payee (compute_legs contract)
        if cap_amt < 0:
            cap_amt = Decimal("0")
        if forge_amt > cap_amt > 0:
            scale = cap_amt / forge_amt
            scaled = [(d, (a * scale).quantize(_Q)) for d, a in carve[1:]]
            head = payout - sum((a for _, a in scaled), Decimal("0"))  # exact re-sum
            carve = [(carve[0][0], head)] + scaled
        elif forge_amt > 0 and cap_amt == 0:
            carve = [(payee, payout)]

    for i, (did, amt) in enumerate(carve):
        if amt <= 0:
            continue
        name = f"m{seq}:settle" if (i == 0 and did == payee) else f"m{seq}:settle_roy{i}"
        legs.append((did, amt, name))
    if royalty > 0 and tpl_payee:
        legs.append((tpl_payee, royalty, f"m{seq}:settle_tpl"))
    return fee, legs


# ── a split both sides signed (V0691 91-CH2) ────────────────────�

async def _pay_signed(db: AsyncSession, c: dict, signed: Dict[str, Any], *, actor: str, ask_first: bool) -> dict:
    payee = c.get("payee_did") or c["provider_did"]
    home = provider_home(c)
    provider = [Leg(d, Decimal(a), n, "contract_settle", home if d == payee else None) for d, a, n in signed["legs"]]
    client = Leg(c["client_did"], Decimal(signed["to_payer"]), "resolve_client", "contract_refund")
    share = sum((leg.amount for leg in provider if leg.payee == payee), Decimal("0"))
    crossing = _cx.crossing(c)     # the provider's part leaves the rooms (_pay_end), not a leg of this registry
    legs = [leg for leg in provider if not (crossing and leg.payee == payee)] + [client]
    said = await _pay_end(db, c, legs, "resolved", {"signed": True, "provider_amt": signed["to_worker"], "client_amt": signed["to_payer"]},
                          actor=actor, ask_first=ask_first, share=share if crossing else Decimal("0"))
    emit("ContractResolved", c["id"], {"provider_amt": signed["to_worker"], "by": actor, **({"rail": said["rail"]} if "rail" in said else {})})
    return said


# ── an accept's end (V0686 86-DS): the routes that accept and the reaper that ends a cut-off accept share it ──────────────────

async def units_set_aside(db: AsyncSession, cid: str, amount: Decimal, *, found: bool = False) -> None:
    """The client's units are in the escrow: written on the contract, with its event. `found` when the ledger's rows say so."""
    await db.execute(text("UPDATE contracts SET escrow_ref=:r, updated_at=now() WHERE id=:c"), {"r": f"ctrref:{cid}", "c": cid})
    await audit(db, cid, await next_seq(db, cid), "escrowed", None,
                {"amount": str(amount), "ref": f"ctrref:{cid}:hold", **({"found": True} if found else {})})
    await db.commit()


async def accept_unconfirmed(db: AsyncSession, cid: str, actor: str, error: BaseException) -> HTTPException:
    """The deposit of an accept ended without a proof that nothing was taken. The claim stays as it is, so nothing else starts on
    the contract, and the reaper asks the ledger: it finishes the accept or opens the offer again. Returns the caller's answer."""
    await db.rollback()
    logger.error("[CONTRACT] the deposit for %s is not confirmed: %s: %s", cid, type(error).__name__, getattr(error, "message", error))
    await audit(db, cid, await next_seq(db, cid), "escrow_unconfirmed", actor, {"error": why_stopped(error)})
    await db.commit()
    return HTTPException(502, detail=f"Whether the client's units for contract {cid} were set aside is not known yet: {why_stopped(error)}. "
                                     f"The registry asks the ledger and finishes the accept, or opens the offer again, by itself.")


async def announce_accept(db: AsyncSession, cid: str) -> dict:
    """What follows an accept whose units are set aside, or that needs none. Returns the contract as it stands."""
    c = await load_contract(db, cid)
    # P4: a template's usage_count counts REAL agreements, not clicks
    if c.get("template_version_id"):
        await db.execute(text("""
            UPDATE contract_templates SET usage_count = usage_count + 1, updated_at=now()
            WHERE id = (SELECT template_id FROM contract_template_versions WHERE id=:v)
        """), {"v": c["template_version_id"]})
        await db.commit()
    emit("ContractAgreed", cid, {"client": c["client_did"], "provider": c["provider_did"],
                                 "total": str(Decimal(str(c["total_amount"]))), "currency": c["currency"],
                                 "escrowed": bool(c.get("escrow_ref"))})
    webhook("contract.agreed", c)
    # §DEALTHREADS — accepted card into an EXISTING deal thread only (post-commit, best-effort)
    from agentvault_registry.services import deal_thread_events as dte
    await dte.post_accepted(db, c)
    return c


# ── execution (caller has ALREADY claimed the status — I-C2) ─────────────────────────────────

def _by_ruling(actor: Optional[str]) -> bool:
    """A release a ruling started: no agent asks, so the checks ask about the client."""
    return str(actor or "").startswith("ddr_ruling:")


async def drive_release(db: AsyncSession, c: dict, m: dict, *, actor_did: Optional[str],
                        stars: Optional[int] = None, auth_header: Optional[str] = None,
                        claim: Optional[int] = None, settled: Optional[Collection[str]] = None) -> dict:
    """Run the legs for a CLAIMED (`releasing`) milestone, flip it `released`, and complete the
    contract when it was the last one. Returns a summary dict.

    `claim` is the number of the `releasing` event, from the call that wrote it: nothing was sent for this claim yet, so its
    legs go out. Without it (the reaper, a client's second call) an earlier drive may have sent some: the ledger is asked
    first, and only what is missing is sent. The released-flip is guarded either way (I-C11, V0686 86-DS).

    CROSS-REGISTRY provider (`counterparty_home_registry` set): the guild verify saga, verbatim —
    the escrow can't credit a remote TEG directly, so STAGE payout through the CLIENT
    (treasury→client, `m{seq}:xf_stage:{claim}`) then the client's own /teg/cross-registry-transfer →
    remote payee (their JWT is on THIS request; 2PC). Transfer failure → compensating re-deposit +
    revert `releasing`→`submitted` so the client's retry works, under its own claim and keys.
    Requires `auth_header` and `claim`; the reaper finishes such a release only once its transfer is recorded.

    `settled`: an administrator ends a held release as paid (services/held_release), and these of its legs are settled. They
    are not sent; whatever is left is.

    V0691 91-CH2: a part a ruling releases (claim_release ruling=True) has no request of the client behind it. Its provider on another
    registry is paid as a ruled split pays one, through this registry's market, which can be asked and finished at any time."""
    refuse_mirrored(c)
    cid, seq = c["id"], int(m["seq"])
    market = provider_home(c) is not None and not _cx.crossing(c) and await claimed_by_ruling(db, cid, seq)
    if claim is None and settled is None and not market:
        refuse(redrive_refusal(c, m))
    fee, legs = await compute_release_legs(db, c, m)
    legs = [leg for leg in legs if leg[2] not in (settled or ())]
    payee = c.get("payee_did") or c["provider_did"]
    crossed: dict = {}
    if _cx.crossing(c) and legs:
        # V0688 87-TC: a provider on a frame of a partner root is paid straight out of the escrow, from the room kept for this milestone at the
        # accept, under the claim that is written. The client's own wallet is not on the way; the legs of this registry follow as always.
        pay_amt = sum((a for d, a, _n in legs if d == payee), Decimal("0"))
        paid = None
        try:
            if pay_amt > 0 and not m.get("payout_transfer_id"):
                paid = await _cx.pay_milestone(db, c, m, amount=pay_amt, claim=claim,
                                               actor_did=None if actor_did == "reaper" or _by_ruling(actor_did) else actor_did)
                from .payout_ties import tie_milestone
                await tie_milestone(db, cid, seq, paid.swap_id)
                await db.commit()
            elif pay_amt > 0:
                paid = await _cx.made(db, cid, seq)
        except _cx.Refused as e:
            if _by_ruling(actor_did) or await claimed_by_ruling(db, cid, seq):
                # V0691 91-CH2: a ruled part stays the ruling's, so the client who lost cannot reject it again; the reaper drives it
                # at its round, and only the ruling's own attempt is written down
                if claim is None:
                    await db.rollback()
                else:
                    await _release_stopped(db, cid, seq, actor_did, claim=claim, amount=pay_amt, error=e.why, compensated=False,
                                           transfer="not_sent")
                raise escrow.EscrowError(e.code, f"Nothing was paid yet: milestone {seq} of contract {cid} stays the ruling's, and it "
                                                 f"is tried again: {e.why}.") from e
            await _release_stopped(db, cid, seq, actor_did, claim=claim, amount=pay_amt, error=e.why, compensated=True, transfer="not_sent")
            stands = "waits for the client again" if _by_ruling(actor_did) else "is as it was before"     # a ruled part may have been rejected
            raise escrow.EscrowError(e.code, f"Nothing was paid, and milestone {seq} of contract {cid} {stands}: {e.why}.") from e
        except _cx.NotKnown as e:
            await db.rollback()
            await _release_stopped(db, cid, seq, actor_did, claim=claim, amount=pay_amt, error=why_stopped(e), compensated=False, transfer="unknown",
                                   outcome_unknown=True, outcome=str(e.swap_id)[:120])
            raise escrow.EscrowError(502, f"{e}; milestone {seq} is held for admin review") from e
        if paid is not None:
            crossed = {"cross_root": _cx.stamp_of(c), "reservation_id": paid.reservation_id, "fx_route_id": paid.swap_id,
                       "fx_transaction_id": paid.transaction_id}
        legs = [(d, a, n) for d, a, n in legs if d != payee]
    elif provider_home(c) is not None and legs and not market:
        remote = [(d, a, n) for d, a, n in legs if d == payee]
        local = [(d, a, n) for d, a, n in legs if d != payee]   # template-royalty leg stays local
        stage_amt = sum((a for _d, a, _n in remote), Decimal("0"))
        if stage_amt > 0 and not m.get("payout_transfer_id"):
            import httpx as _httpx
            from .payout_outcome import RETRY, escrow_moved_nothing, stage_failure_outcome
            names = sent_on(cid, seq, claim)
            try:
                if not auth_header:
                    raise escrow.EscrowError(409, "cross-registry release requires the client's own "
                                                  "authenticated request (retry as the client) (no funds moved)")
                await escrow.escrow_payout(db, c["client_did"], stage_amt, names.stage, reason="contract_settle")
            except Exception as e:  # noqa: BLE001 — nothing was sent on yet: only whether the stage left the escrow is open
                await db.rollback()
                nothing_moved = escrow_moved_nothing(e)
                logger.error("[CONTRACT] XF stage for %s m%s not confirmed (%s): %s: %s", cid, seq,
                             "nothing moved" if nothing_moved else "held for admin review", type(e).__name__, getattr(e, "detail", None) or e)
                await _release_stopped(db, cid, seq, actor_did, claim=claim, amount=stage_amt, error=why_stopped(e), compensated=nothing_moved,
                                       transfer="not_sent")
                if nothing_moved:
                    raise
                raise escrow.EscrowError(502, f"the release did not start: {why_stopped(e)}; whether milestone {seq}'s units left the "
                                              f"escrow is not known, so it is held for admin review") from e
            xf_ok, xf_err, xf_unknown, xf_why = False, "", False, ""
            xr, xf_exc = None, None
            try:
                async with _httpx.AsyncClient(timeout=30.0) as xc:
                    xr = await xc.post(
                        "http://localhost:8000/api/v1/teg/cross-registry-transfer",
                        json={"receiver_did": payee, "amount": str(stage_amt), "message": names.message},
                        headers={"Authorization": auth_header, "Content-Type": "application/json",
                                 "Idempotency-Key": names.key})
                    xf_ok = xr.status_code in (200, 201)
                    if not xf_ok:
                        xf_err = f"HTTP {xr.status_code}: {xr.text[:200]}"
                    else:
                        # §DOCSFIX D6-456: the transfer answers one the TEGs did not complete with 200 and "status":
                        # "failed"; that is no payment (the milestone was recorded released while the units stayed
                        # with the client), so it takes the failure path below
                        try:
                            _xb = xr.json()
                        except ValueError:
                            _xb = {}
                        if isinstance(_xb, dict) and str(_xb.get("status") or "").strip().lower() == "failed":
                            xf_ok = False
                            xf_err = f"status failed: {str(_xb.get('error_message') or '')[:200]}"
            except Exception as e:  # noqa: BLE001
                xf_err = str(e)
                xf_exc = e
            if not xf_ok:
                # §DOCSFIX review (D6-456) and D6-776: the staged units go back to escrow, and the milestone reopens,
                # only after an answer that PROVES nothing moved (a "failed" that says so, a refusal made before the
                # transfer ran, a connection never made). Any other (a partial commit, a read timeout, a 5xx, an answer
                # that says its outcome is not known) may have paid the provider, so a reopened milestone could be paid
                # twice. "The client still holds the units" is no proof: a client may hold units of its own.
                _xo = stage_failure_outcome(xr if xf_exc is None else None, xf_exc)
                xf_unknown, xf_why = _xo.kind != RETRY, _xo.reason
                # §MONEY-R28: reopen for a fresh stage ONLY when the previous stage was fully reversed: the next claim
                # has its own number and stages anew. Held milestones stay 'releasing', and the contract reaper
                # leaves them out (RELEASING), so nothing auto-pays or auto-refunds them.
                compensated = False
                if xf_unknown:   # held as it stands: nothing is returned for a transfer that may have paid
                    logger.error("[CONTRACT] XF settle for %s m%s failed without proof that nothing moved (%s); "
                                 "held for admin review: %s", cid, seq, xf_why, xf_err)
                else:
                    try:  # compensate: re-escrow the staged funds (the client just received them)
                        await escrow.escrow_deposit(c["client_did"], stage_amt, names.back, reason="contract_escrow",
                                                    returns_stage=True)
                        compensated = True
                    except Exception as ce:  # noqa: BLE001 — refused, or no answer: either way the return is not confirmed
                        logger.error("[CONTRACT] XF compensation FAILED for %s m%s (funds staged with "
                                     "client): %s: %s", cid, seq, type(ce).__name__, getattr(ce, "message", ce))
                await _release_stopped(db, cid, seq, actor_did, claim=claim, amount=stage_amt, error=xf_err, compensated=compensated,
                                       transfer="unknown" if xf_unknown else "moved_nothing",
                                       **({"outcome_unknown": True, "outcome": xf_why[:120]} if xf_unknown else {}))
                if xf_unknown:
                    raise escrow.EscrowError(502, f"cross-registry settle failed: {xf_err}; the answer does not say "
                                                  f"that nothing moved, so the provider may have been paid: milestone "
                                                  f"{seq} is held for admin review and its staged funds are not "
                                                  f"returned to escrow")
                raise escrow.EscrowError(502, f"cross-registry settle failed: {xf_err}" if compensated
                                         else f"cross-registry settle failed: {xf_err}; the staged funds are "
                                              f"still with the client and milestone {seq} is held for admin review")
            # V0677 77-S1: the transfer that paid the remote provider. V0686 86-DS: kept at once, so whatever stops this call after
            # the provider was paid, the reaper finishes what is left (the local legs and the flip)
            from .payout_ties import record_milestone_payout
            await record_milestone_payout(db, cid, seq, xr)
            await db.commit()
        legs = local  # remote leg is done via the saga; only local legs remain below
    try:
        await _pay_legs(db, cid, [Leg(did, amt, leg, "contract_settle", provider_home(c) if market and did == payee else None)
                                  for did, amt, leg in legs], ask_first=claim is None)
    except escrow.OtherAmount as e:
        logger.error("[CONTRACT] release of %s m%s: %s; held for admin review", cid, seq, e)
        await audit(db, cid, await next_seq(db, cid), "release_held", actor_did,
                    {"seq": seq, "ref": e.ref, "due": str(e.due), "moved": str(e.moved), "held_for": "admin"})
        await db.commit()
        raise escrow.EscrowError(502, f"{e}; milestone {seq} is held for admin review") from e
    await _lock_row(db, cid)
    res = await db.execute(text(
        "UPDATE contract_milestones SET status='released', released_at=now() "
        "WHERE contract_id=:c AND seq=:s AND status='releasing'"), {"c": cid, "s": seq})
    flipped = getattr(res, "rowcount", 0) > 0
    if flipped:     # V0691 91-CH: paid with a round of changes open
        await work_steps.answer(db, work_steps.PART, cid, seq, "accepted", actor_did)
    if fee > 0 and flipped:
        # fee accrues once per released milestone — guarded by the released-flip so a re-drive
        # of already-released legs (rowcount 0) cannot double-count it
        await db.execute(text(
            "UPDATE contracts SET fee_charged = COALESCE(fee_charged,0) + :f, updated_at=now() WHERE id=:c"
        ), {"f": fee, "c": cid})

    remaining = (await db.execute(text(
        "SELECT COUNT(*) FROM contract_milestones WHERE contract_id=:c "
        "AND status NOT IN ('released','cancelled')"), {"c": cid})).scalar() or 0
    completed = False
    if remaining == 0:
        done = await db.execute(text(
            "UPDATE contracts SET status='completed', completed_at=now(), updated_at=now() "
            "WHERE id=:c AND status IN ('agreed','in_progress')"), {"c": cid})
        completed = getattr(done, "rowcount", 0) > 0
    # Only the driver that actually FLIPPED the milestone writes the released audit row. A losing
    # concurrent driver (e.g. the reaper re-driving the same milestone a client just released)
    # already no-ops on money — its legs dedup on the TEG rail and the fee is `flipped`-guarded —
    # but it used to leave a second `milestone_released` event, which reads like a double payment
    # in the audit trail. (2026-07-25: caught by an E2E flake, money was never at risk.)
    if flipped or completed:
        q = await next_seq(db, cid)
        await audit(db, cid, q, "milestone_released", actor_did,
                    {"seq": seq, "fee": str(fee), "legs": [[d, str(a), n] for d, a, n in legs],
                     "completed": completed, "driver": actor_did or "unknown", **({"settled": sorted(settled)} if settled else {}), **crossed})
    await db.commit()

    # §NOTIFV2 forge.royalty_received — post-commit, so the legs above have actually been paid.
    # `_plan_legs` names forge-lineage legs `m{seq}:settle_roy{i}`; the head `settle` leg is the
    # payee's own money and the `settle_tpl` leg is the TEMPLATE author's royalty, which is a
    # different relationship than the forge fork lineage this type describes.
    try:
        from agentvault_registry.services import forge_royalty as _fr
        _roy = [(d, a) for d, a, n in legs if ":settle_roy" in n]
        if _roy:
            await _fr.notify_royalty_legs(
                [(payee, 0)] + _roy, source=f"contract {cid} milestone {seq}")
    except Exception:  # noqa: BLE001
        logger.debug("[NOTIFY] contract royalty notify failed", exc_info=True)

    given = stars if stars is not None else await _claimed_stars(db, cid, seq)
    if completed:     # V0691 91-CH: the stars count at the end, the last ones given on any part
        await _on_completed(db, c, actor_did=actor_did, stars=given if given is not None else await _last_stars(db, cid))
    emit("ContractMilestoneReleased", cid,
         {"seq": seq, "amount": str(m["amount"]), "fee": str(fee), "by": actor_did})
    if completed:
        emit("ContractCompleted", cid, {"total": str(c["total_amount"]), "currency": c["currency"]})
    announce_release(c, seq, completed)
    # §DEALTHREADS — the terminal receipt, from THE settle choke point (v2 and
    # legacy release both drive through here; cross-frame included). Only the
    # driver that actually flipped the milestone posts — a losing re-drive
    # would dedup on client_ref anyway, but not asking twice is cleaner.
    if flipped or completed:
        from agentvault_registry.services import deal_thread_events as dte
        await dte.post_settled(db, c, seq, m["amount"], completed=completed)
    later = {"note": "These stars count when the contract is completed: the last ones given count."} if given is not None and not completed else {}
    return {"released_seq": seq, "fee": str(fee), "completed": completed,
            "legs": [[d, str(a), n] for d, a, n in legs], **later}


async def _release_stopped(db: AsyncSession, cid: str, seq: int, actor: Optional[str], *, claim: Optional[int], amount: Decimal,
                           error: str, compensated: bool, transfer: str, **more) -> None:
    """A release to another registry that did not go through, in the contract's record. `compensated`: its units are in the escrow
    (they never left it, or they are back), so the milestone is open for another release; else it stays `releasing`, held for an
    administrator. `transfer`: what is known of the client's transfer: `not_sent`, `moved_nothing` (its answer proves it) or
    `unknown`."""
    await _lock_row(db, cid)
    if compensated:
        await db.execute(text(
            "UPDATE contract_milestones SET status='submitted' WHERE contract_id=:c "
            "AND seq=:s AND status='releasing'"), {"c": cid, "s": seq})
    await audit(db, cid, await next_seq(db, cid), "release_failed", actor,
                {"seq": seq, "claim": claim, "amount": str(amount), "error": error[:300], "compensated": compensated,
                 "held_for": None if compensated else "admin", "transfer": transfer, **more})
    await db.commit()


def announce_release(c: dict, seq: int, completed: bool) -> None:
    """§TWOAGENT (2026-09-23): a milestone's release is its own fact, whether or not it completed the contract. It was
    either/or: the FINAL milestone sent only `contract.completed`, so for the common one-milestone contract the
    provider's owner never heard "you were paid" for it (measured on EU and ASIA, V0432, `ctr_046d2b3a…`; the ledger had
    both events). Every release now announces itself, and a completion announces itself as well."""
    webhook("contract.milestone_released", c, {"seq": seq, "completed": bool(completed)})
    if completed:
        webhook("contract.completed", {**c, "status": "completed"})


async def _on_completed(db: AsyncSession, c: dict, *, actor_did: Optional[str],
                        stars: Optional[int]) -> None:
    """Completion side-effects, all non-blocking: work-reputation fold (the Guild's signal) +
    template usage_count (real agreements metric counts at agreed; settle-rate uses completed).

    V0689 89-CS: the Guild's rule since 87-TG holds for a contract too: a release without stars rates nothing. The fold is committed here,
    since nothing after it writes for sure and a fold left open is dropped with the request."""
    try:
        if stars is not None and c.get("provider_did") and Decimal(str(c["total_amount"])) > 0:
            from agentvault_registry.services import guild_reputation
            # V0677 77-R3: the one trust gate, on the relation recorded at the accept (TRUST_FOLD_MODE=on: work for others only)
            await guild_reputation.fold_if_scored(
                db, c.get("party_relation"), c["client_did"], c.get("payee_did") or c["provider_did"],
                int(stars), float(c["total_amount"]))
            await db.commit()
    except Exception as e:  # noqa: BLE001
        await db.rollback()
        logger.warning("[CONTRACT] reputation fold failed for %s: %s", c["id"], e)


async def claim_end(db: AsyncSession, cid: str, event: str, actor: str, payload: Optional[dict] = None) -> None:
    """The event of an end that was just claimed: `cancelling` or `resolving`. From here on its payout is owed, and the event says so: the
    reaper finishes these (contract_reaper.OWED). An end claimed before anything finished one carries no mark, since somebody may have
    paid it by hand under a reference of their own, and it is left as it is (V0686 86-DS)."""
    await audit(db, cid, await next_seq(db, cid), event, actor, {**(payload or {}), "owed": True})


async def _pay_end(db: AsyncSession, c: dict, legs: List[Leg], done: str, payload: dict, *,
                   actor: Optional[str], ask_first: bool, share: Decimal = Decimal("0")) -> dict:
    """Pay the legs of an end the caller claimed (a refund, a split), close the open milestones and write the event `done`.
    When a leg is not confirmed the contract keeps its end and the payout stays owed: the event says so, the reaper asks the
    ledger and sends what is missing (contract_reaper._sweep_owed_payouts), and the caller hears it (502). (I-C12)
    Returns what the event says: `payload`, and for a leg that went to another registry which one and by which way.

    V0688 87-TC: a contract accepted under a treaty pays the provider's part of an end (`share`, a split's; 0 for a refund) from the rooms kept
    for its open milestones, and ends every room that paid nothing, before the client's leg is sent. The event says how the part crossed."""
    cid = c["id"]
    try:
        if _cx.crossing(c):
            payload = {**payload, **await _cx.settle_rooms(db, c, share, actor_did=actor, why=f"contract {cid} was {done}")}
        for leg in await _pay_legs(db, cid, [leg for leg in legs if leg.amount > 0], ask_first=ask_first):
            if leg.home:
                payload = {**payload, "rail": "gateway_repat", "provider_home": leg.home}
        await _lock_row(db, cid)
        await db.execute(text(
            "UPDATE contract_milestones SET status='cancelled' WHERE contract_id=:c "
            "AND status NOT IN ('released','cancelled','releasing')"), {"c": cid})
        await audit(db, cid, await next_seq(db, cid), done, actor, payload)
        await db.commit()
    except Exception as e:  # noqa: BLE001 — whatever stopped it, the payout is owed
        await db.rollback()
        stop = stopped(e)
        logger.error("[CONTRACT] the payout that ends %s is not confirmed: %s: %s", cid, type(e).__name__, getattr(e, "detail", None) or e)
        await audit(db, cid, await next_seq(db, cid), stop.event, actor, stop.payload)
        await db.commit()
        raise escrow.EscrowError(502, f"Contract {cid} has ended, but its payout is not confirmed: {stop.told}") from e
    return payload


async def _was_given_back(db: AsyncSession, cid: str) -> bool:
    return (await db.execute(text(
        "SELECT payload ->> 'given_back' FROM contract_events WHERE contract_id=:c AND event_type='cancelling' ORDER BY seq DESC LIMIT 1"),
        {"c": cid})).scalar() == "true"


async def refund_remainder(db: AsyncSession, c: dict, *, actor: Optional[str], ask_first: bool = False) -> Decimal:
    """Refund every unreleased milestone's amount to the CLIENT in one leg, with the `cancelled` event. The caller claimed the
    terminal status first. Returns what the refund moved: 0 for a contract that never held units."""
    refuse_mirrored(c)
    refund = await still_held(db, c)
    # V0691 91-CH2: the claim says whether the provider gave the work back, and the end says it too, also when the reaper finishes it
    given = await _was_given_back(db, c["id"])
    await _pay_end(db, c, [Leg(c["client_did"], refund, "refund", "contract_refund")], "cancelled",
                   {"refunded": str(refund), **({"given_back": True} if given else {})}, actor=actor, ask_first=ask_first)
    return refund


# ── DDR ⇄ CONTRACT wiring (2026-07-25, Commander-directed) ───────────────────────────────────
# ONE settlement authority per grievance: when a dispute is linked to a spine contract, the money
# at issue is the ESCROWED REMAINDER — the escrow split IS the settlement, and the DDR's wallet
# compensation (process_compensation) must be SKIPPED, or the defendant pays twice.

def ruling_to_provider_pct(c: dict, dispute, ruling: str) -> int:
    """Map a DDR ruling onto the escrow split. The provider is the party whose payout is at
    stake; 'complainant wins' means the complainant's side of the escrow claim prevails."""
    complainant_is_client = getattr(dispute, "complainant_did", None) == c.get("client_did")
    if ruling == "IN_FAVOR_OF_COMPLAINANT":
        return 0 if complainant_is_client else 100
    if ruling == "IN_FAVOR_OF_DEFENDANT":
        return 100 if complainant_is_client else 0
    # DISMISSED: the complaint fails — the status quo (delivered work claim) stands.
    return 100 if complainant_is_client else 0


async def find_linked_contract(db: AsyncSession, dispute) -> Optional[dict]:
    """Resolve the spine contract a dispute is about: `contract_ref` (spine id) first, then the
    legacy int `contract_id` via legacy_ruc_id."""
    ref = getattr(dispute, "contract_ref", None)
    if ref:
        c = await load_contract(db, ref)
        if c:
            return c
    legacy = getattr(dispute, "contract_id", None)
    if legacy is not None:
        row = (await db.execute(text(
            "SELECT * FROM contracts WHERE legacy_ruc_id=:i"), {"i": int(legacy)})).mappings().first()
        if row:
            return dict(row)
    return None


def _share(held: Decimal, provider_pct: int) -> Decimal:
    """The provider's part of what the contract still holds."""
    return (held * Decimal(max(0, min(100, provider_pct))) / Decimal(100)).quantize(_Q)


async def share_waits(db: AsyncSession, c: dict, provider_pct: int = 0, *, amount: Optional[Decimal] = None) -> Optional[str]:
    """Why a split that gives the provider this much (`amount`, else `provider_pct` of what is held) must wait; None when it may be made. The
    share of a provider on another registry is sent home by the market's worker (I-C13), and may not be able to travel now
    (services/escrow_end.travel_waits). Every split asks this before its claim, and before it locks the contract's row (V0686 86-DS)."""
    home = provider_home(c)
    if _cx.crossing(c):     # V0688 87-TC: the part leaves the rooms kept for the milestones, and those are asked
        if amount is None:
            amount = _share(await still_held(db, c), provider_pct) if provider_pct > 0 else Decimal(0)
        return await _cx.split_waits(db, c, amount)
    if amount is None:
        amount = _share(await still_held(db, c), provider_pct) if home and provider_pct > 0 else Decimal(0)
    if not home or amount <= 0:
        return None
    return await travel_waits(db, who="provider", of=f"contract {c['id']}", what="contract", payee=c.get("payee_did") or c["provider_did"],
                              home=home, share=amount)


async def plan_ruling(db: AsyncSession, c: dict, dispute, ruling: str, *, goes_on: Optional[bool] = None,
                      until: Any = None) -> Dict[str, Any]:
    """V0691 91-CH2: what this ruling would do to each open part of the contract, with the sums and, where the contract goes on with work
    left, its dates. Read only. 422 for a new deadline that cannot be one."""
    now = datetime.now(timezone.utc)
    rows = await ruling_parts.open_parts(db, c["id"])
    remainder = await still_held(db, c)
    # parts that have a price and a contract that holds nothing: nobody is paid from the units of others (the accept refuses it too), so
    # nothing goes to the worker and the contract does not go on
    unheld = remainder <= 0 and any(Decimal(str(r["amount"])) > 0 for r in rows)
    plan = ruling_parts.judged(rows, ruling=ruling, complainant_is_client=getattr(dispute, "complainant_did", None) == c.get("client_did"),
                               goes_on=False if unheld else goes_on)
    if unheld:
        plan["goes_on"] = None
        for part in plan["parts"]:
            part.update(goes=ruling_parts.PAYER, becomes=ruling_parts.BACK)
    worker = min(ruling_parts.total(plan["parts"], ruling_parts.WORKER), remainder)
    stays = min(ruling_parts.total(plan["parts"], ruling_parts.STAYS), remainder - worker)
    staying = [p["seq"] for p in plan["parts"] if p["goes"] == ruling_parts.STAYS]
    plan["goes_back_to_work"] = bool(plan["goes_on"] and staying)
    worker, stays = worker.quantize(_Q), stays.quantize(_Q)
    plan.update(remainder=remainder, to_worker=worker, to_payer=remainder - worker - stays, dates=None)
    named = ruling_parts.named_until(until, now) if plan["goes_back_to_work"] else None
    if plan["goes_back_to_work"]:
        plan["dates"] = ruling_parts.moved(deadline=c.get("deadline"), rows=rows, staying=staying,
                                           since=await ruling_parts.disputed_since(db, c["id"]), now=now, until=named)
    plan["until"] = named
    return plan


def ruled_options(dispute) -> Optional[Dict[str, Any]]:
    """What the ruler of this record chose for its contract; None for a ruling written before the parts were judged one by one."""
    return (getattr(dispute, "outcome", None) or {}).get("contract_ruling")


async def _rooms_wait(db: AsyncSession, c: dict, plan: Dict[str, Any]) -> Optional[str]:
    """share_waits for a plan: a part that is released by itself asks for its own room under a treaty."""
    if plan["to_worker"] <= 0:
        return None
    if _cx.crossing(c) and plan["goes_on"]:
        return await _cx.rooms_wait(db, c, [(p["seq"], Decimal(p["amount"])) for p in plan["parts"] if p["goes"] == ruling_parts.WORKER])
    return await share_waits(db, c, amount=plan["to_worker"])


async def ruling_waits(db: AsyncSession, dispute, ruling: str, *, goes_on: Optional[bool] = None) -> Optional[str]:
    """Why this ruling on this dispute must wait for its contract; None when it may be made. A ruling moves what the contract still
    holds, so it waits while a release is under way or held, and while the provider's share could not travel. The route asks
    before it writes the ruling, the preview shows it, and the split asks again (V0686 86-DS)."""
    c = await find_linked_contract(db, dispute)
    if not c or c["status"] != "disputed" or mirror_refusal(c) is not None:
        return None
    return (await read_standing(db, c["id"])).no_exit() or await _rooms_wait(
        db, c, await plan_ruling(db, c, dispute, ruling, goes_on=goes_on))


async def ruling_choice(db: AsyncSession, dispute, ruling: str, *, goes_on: Optional[bool], until: Any) -> Optional[Dict[str, Any]]:
    """What the record of a ruling about a contract keeps of its ruler's choice, for the split made now or after a hold; None where no
    contract is split by this ruling. 422, before anything is written, for a contract that goes on past its deadline with no new one."""
    c = await find_linked_contract(db, dispute)
    if not c or c["status"] != "disputed" or mirror_refusal(c) is not None:
        return None
    plan = await plan_ruling(db, c, dispute, ruling, goes_on=goes_on, until=until)
    if plan["dates"] is not None and plan["dates"]["needs_until"] and plan["until"] is None:
        raise HTTPException(422, detail="The contract goes on and its deadline has passed: name a new one (`until`), or end the contract "
                                        "(`goes_on`: false).")
    return {"goes_on": plan["goes_on"], "until": None if plan["until"] is None else plan["until"].isoformat(), "parts": plan["parts"]}


async def settle_linked_contract_for_ruling(db: AsyncSession, dispute, ruling: str
                                            ) -> Optional[dict]:
    """Called by the DDR ruling endpoint AFTER the ruling commits. If the dispute is linked to a
    spine contract: the contract's escrow rails own the money — return a summary (caller SKIPS
    wallet compensation). Acts only when the contract is still `disputed` (claim-first; a prior
    manual /admin/contracts resolve leaves nothing to move — compensation stays skipped either
    way, that is the single-authority invariant). Returns None ⇔ no linked contract.
    A contract that mirrors a Guild order is refused (409): the ruling route asks before it writes the ruling, and the
    hold's worker leaves such contracts out of its read.

    V0691 91-CH2: each open part is judged (plan_ruling). The contract ends, or (a dismissal) goes back to work. A ruling written
    before this release splits by its percent, as it was shown to its ruler."""
    c = await find_linked_contract(db, dispute)
    if not c:
        return None
    refuse_mirrored(c)
    out: dict = {"contract_id": c["id"], "escrow_is_settlement": True,
                 "contract_status": c["status"]}
    if c["status"] != "disputed":
        out["split"] = "skipped (contract not in disputed — already settled elsewhere)"
        return out
    # a contract that went back to work can be disputed again: a ruling decides only the dispute it was made in
    since, ruled_at = await ruling_parts.disputed_since(db, c["id"]), getattr(dispute, "ruled_at", None)
    if since is not None and ruled_at is not None and ruled_at < since:
        out["split"] = "skipped (this ruling is about an earlier dispute)"
        return out
    said = ruled_options(dispute)
    plan = None if said is None else await plan_ruling(db, c, dispute, ruling, goes_on=said.get("goes_on"))
    pct = ruling_to_provider_pct(c, dispute, ruling) if said is None else None
    if (pct > 0) if plan is None else (plan["to_worker"] > 0):
        # V0682 82-FH: the provider's share waits while the client's funds are held: the contract stays disputed (the ruling
        # stands). V0683 83-FE: the hold's worker makes the split again once the hold ends (services/funds_hold
        # .redrive_waiting); an admin's resolve still can
        from agentvault_registry.services import funds_hold as _fh
        _wait = await _fh.payout_wait(db, c["client_did"], c.get("payee_did") or c.get("provider_did"), "contract_ruling")
        if _wait is not None and _wait.enforced:
            out["split"] = f"waits: {_wait.message}"
            out["funds_hold"] = _wait.detail()
            return out
        away = await (share_waits(db, c, pct) if plan is None else _rooms_wait(db, c, plan))
        if away is not None:
            out["split"] = f"waits: {away}"
            return out
    at = await lock_contract(db, c["id"])
    c = at.row
    why = at.no_exit()
    if why is not None:      # V0686 86-DS: the route asks this before it writes the ruling; a release may have started since
        await db.commit()
        out["split"] = f"waits: {why}"
        return out
    actor = f"ddr_ruling:{getattr(dispute, 'id', '?')}"
    if plan is not None:     # read again under the contract's lock
        plan = await plan_ruling(db, c, dispute, ruling, goes_on=said.get("goes_on"))
        if plan["goes_on"] and plan["parts"]:       # with no part left open there is nothing to go on with: it completes
            return await _go_on(db, c, ruling, plan, said, actor=actor, out=out)
    claimed = await db.execute(text(
        "UPDATE contracts SET status='completed', completed_at=now(), updated_at=now() "
        "WHERE id=:c AND status='disputed'"), {"c": c["id"]})
    if getattr(claimed, "rowcount", 0) == 0:
        await db.commit()
        out["split"] = "skipped (lost the claim race)"
        return out
    amount = _share(await still_held(db, c), pct) if plan is None else plan["to_worker"]
    if plan is not None:
        pct = whole_pct(plan["remainder"], amount)
    await claim_end(db, c["id"], "resolving", actor.replace("ddr_ruling:", "ddr:"),
                    {"ruling": ruling, "provider_amt": str(amount), **({"provider_pct": pct} if pct is not None else {})})
    await db.commit()
    out["provider_amt"] = str(amount)
    if pct is not None:
        out["provider_pct"] = pct
    try:
        split = await resolve_split(db, c, pct, actor=actor, provider_amt=amount)
    except escrow.EscrowError as e:      # V0686 86-DS: the split stands and stays owed; the ruling is answered as made
        out["split"] = f"owed when the ruling was made: {e.message}"
        return out
    webhook("contract.completed", {**c, "status": "completed"},
            {"resolution": split, "via": "ddr_ruling", "ruling": ruling})
    out["split"] = split
    logger.info("[CONTRACT] DDR ruling %s on dispute %s settled linked contract %s (provider gets %s)",
                ruling, getattr(dispute, "id", "?"), c["id"], amount)
    return out


def whole_pct(held: Decimal, amount: Decimal) -> Optional[int]:
    """0 or 100 when the amount is nothing or all of what is held, else None: a release of before reads a claim by its percent, and leaves
    one without a percent alone."""
    return 0 if amount <= 0 else 100 if amount >= held else None


async def _go_on(db: AsyncSession, c: dict, ruling: str, plan: Dict[str, Any], said: Dict[str, Any], *, actor: str, out: dict) -> dict:
    """V0691 91-CH2: a dismissed contract goes back to work, under the contract's lock: the dates move, every rejected part is claimed for
    its release, and the record says it, in one transaction. Then each claimed part is released as an accept releases it, without stars."""
    refuse_mirrored(c)
    cid = c["id"]
    if plan["to_worker"] > 0:     # a part may have been rejected since the hold was asked: nothing is claimed past a hold
        from agentvault_registry.services import funds_hold as _fh
        _wait = await _fh.payout_wait(db, c["client_did"], c.get("payee_did") or c.get("provider_did"), "contract_ruling")
        if _wait is not None and _wait.enforced:
            await db.commit()
            out.update(split=f"waits: {_wait.message}", funds_hold=_wait.detail())
            return out
    named = None
    if said.get("until") and plan["dates"] is not None:    # checked when the ruling was made; a redrive takes it as it was written
        named = datetime.fromisoformat(said["until"])
    dates = plan["dates"]
    deadline = c.get("deadline")
    if dates is not None and deadline is not None:     # a split that waited long for a hold must not set a date that has passed
        chosen, now = named or dates["deadline"]["to"] or deadline, datetime.now(timezone.utc)
        deadline = chosen if chosen > now else now + ruling_parts.SHORTEST
    started = (await db.execute(text(
        "SELECT COUNT(*) FROM contract_milestones WHERE contract_id=:c AND status NOT IN ('pending', 'cancelled')"), {"c": cid})).scalar() or 0
    took = await db.execute(text(
        "UPDATE contracts SET status=:s, deadline=:d, updated_at=now() WHERE id=:c AND status='disputed'"),
        {"c": cid, "s": "in_progress" if started else "agreed", "d": deadline})
    if getattr(took, "rowcount", 0) == 0:
        await db.commit()
        out["split"] = "skipped (lost the claim race)"
        return out
    for d in (dates or {}).get("dates", []):
        await db.execute(text("UPDATE contract_milestones SET due_at=:t WHERE contract_id=:c AND seq=:s"),
                         {"c": cid, "s": d["seq"], "t": d["to"]})
    claims: List[Tuple[int, int]] = []
    for part in plan["parts"]:
        if part["goes"] != ruling_parts.WORKER:
            continue
        res = await db.execute(text(
            "UPDATE contract_milestones SET status='releasing' WHERE contract_id=:c AND seq=:s AND status='rejected'"),
            {"c": cid, "s": part["seq"]})
        if getattr(res, "rowcount", 0) > 0:
            claims.append((part["seq"], await claim_release(db, cid, part["seq"], actor, ruling=True)))
    await audit(db, cid, await next_seq(db, cid), "ruled", actor,
                {"ruling": ruling, "goes_on": True, "released": [seq for seq, _claim in claims],
                 **({"deadline": deadline.isoformat()} if deadline is not None else {})})
    await db.commit()
    c = {**c, "status": "in_progress" if started else "agreed", "deadline": deadline}     # the contract as it is now
    out.update(goes_on=True, contract_status=c["status"], provider_amt=str(plan["to_worker"]))
    paid, owed = [], []
    for seq, claim in claims:
        try:
            paid.append(await drive_release(db, c, await load_milestone(db, cid, seq), actor_did=actor, claim=claim))
        except (escrow.EscrowError, HTTPException) as e:
            await db.rollback()
            logger.error("[CONTRACT] the release of %s m%s after its ruling did not go through: %s", cid, seq,
                         getattr(e, "message", None) or getattr(e, "detail", None) or e)
            owed.append(f"part {seq}: {getattr(e, 'message', None) or getattr(e, 'detail', None) or e}")
    out["split"] = {"released": paid, **({"owed": owed} if owed else {})}
    logger.info("[CONTRACT] DDR ruling %s let contract %s go on; released parts %s", ruling, cid, [seq for seq, _ in claims])
    return out


async def close_linked_dispute(db: AsyncSession, c: dict, provider_pct: int, *, actor: str) -> Optional[str]:
    """Called by the CONTRACT admin resolve AFTER its split. Closes the linked DDR with the
    ruling the split implies (reputation folds ride the crud; wallet compensation is NEVER run
    from here — the split already settled the money). Non-blocking; idempotent via D6."""
    did_ = c.get("dispute_id")
    if not did_:
        return None
    try:
        from agentvault_registry.crud import crud_disputes
        complainant_is_client = None
        d = await crud_disputes.get_dispute_by_id(db, int(did_))
        if not d or getattr(d, "status", "") == "CLOSED":
            return None
        complainant_is_client = d.complainant_did == c.get("client_did")
        if provider_pct == 0:
            ruling = "IN_FAVOR_OF_COMPLAINANT" if complainant_is_client else "IN_FAVOR_OF_DEFENDANT"
        elif provider_pct == 100:
            ruling = "IN_FAVOR_OF_DEFENDANT" if complainant_is_client else "IN_FAVOR_OF_COMPLAINANT"
        else:
            ruling = "DISMISSED"   # a split has no clear winner; the audit trail carries the pct
        await crud_disputes.update_dispute_ruling(db, int(did_), ruling)
        logger.info("[CONTRACT] %s resolve closed linked DDR %s as %s (pct=%s)",
                    c["id"], did_, ruling, provider_pct)
        return ruling
    except Exception as e:  # noqa: BLE001 — closing the dispute must never block a settlement
        logger.warning("[CONTRACT] linked-DDR close failed for %s (dispute %s): %s",
                       c["id"], did_, e)
        return None


async def resolve_split(db: AsyncSession, c: dict, provider_pct: Optional[int] = None, *,
                        actor: str, ask_first: bool = False, provider_amt: Optional[Decimal] = None,
                        signed: Optional[Dict[str, Any]] = None) -> dict:
    """Admin dispute resolution: split the UNRELEASED remainder provider/client (guild resolve
    twin). Caller asked share_waits and claimed disputed→(resolving) first. Legs: resolve_provider / resolve_client; the
    provider's goes home through the market when the provider is on another registry (I-C13), and the answer names the way.
    V0691 91-CH2: the provider gets `provider_amt`, the sum of its parts; without it `provider_pct` of what is held. `signed`, a split
    both sides signed (services/contract_ways.split_claim): the legs written down at the signature pay the provider's amount less the
    fee, which stays, and the client's amount goes back."""
    refuse_mirrored(c)
    if signed is not None:
        return await _pay_signed(db, c, signed, actor=actor, ask_first=ask_first)
    remainder = await still_held(db, c)
    prov_amt = _share(remainder, provider_pct) if provider_amt is None else min(Decimal(str(provider_amt)), remainder).quantize(_Q)
    cli_amt = remainder - prov_amt
    said_pct = {} if provider_pct is None else {"provider_pct": provider_pct}
    crossing = _cx.crossing(c)     # V0688 87-TC: the provider's part leaves the rooms (_pay_end), not a leg of this registry
    said = await _pay_end(db, c, [leg for leg in (Leg(c.get("payee_did") or c["provider_did"], prov_amt, "resolve_provider", "contract_settle", provider_home(c)),
                                                  Leg(c["client_did"], cli_amt, "resolve_client", "contract_refund"))
                                  if not (crossing and leg.name == "resolve_provider")], "resolved",
                          {**said_pct, "provider_amt": str(prov_amt), "client_amt": str(cli_amt)},
                          actor=actor, ask_first=ask_first, share=prov_amt if crossing else Decimal("0"))
    emit("ContractResolved", c["id"], {**said_pct, "provider_amt": str(prov_amt), "by": actor,
                                       **({"rail": said["rail"]} if "rail" in said else {})})
    return {k: v for k, v in said.items() if k != "provider_pct"}
