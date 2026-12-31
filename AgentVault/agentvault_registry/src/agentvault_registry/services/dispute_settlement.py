"""V0657 (a), session-code 2026-11-06: one settlement authority for a dispute about a Guild order, the ruling's
preview, and the notices a ruling sends.

The Guild order and its dispute record did not know each other (the discovery, room seq 1441, items 1 and 2): the
Guild's resolve paid the split and left the record open; the ruling route closed the record, never touched the escrow,
and ran wallet compensation from whatever amount a party's evidence carried. Dispute 1 is what that allowed: its order
was resolved and the worker paid, its record stayed open, and a ruling against the worker that had delivered followed.
The contract spine solved the same for contracts (services/contract_settlement.py, settle_linked_contract_for_ruling and
close_linked_dispute); this is the Guild's twin:
- settle_guild_for_ruling(): a ruling on a record linked to an order splits the order's escrow by the ruling (or the
  ruler's split), through the Guild's own split_disputed_order, BEFORE the ruling is written: the ruling lands only when
  its split was made. A split whose payout is not confirmed stays owed, and the registry finishes it (V0687 87-SP). Where the
  worker is on another network and that payout showed to have never arrived, the ruling still stands and counts once: only its
  payment is made again (V0687 87-TG: guild_cross_root.ruled). An order no longer disputed is left alone (settled elsewhere:
  the single-authority invariant).
- close_record_for_guild_resolve(): the Guild's resolve closes the order's record with the ruling its split implies.
- closes_alone(): a record about a contract that mirrors a Guild order. The order's own record carries the ruling; this
  one is only closed, by a dismissal that changes nothing else (V0686 86-MR).
- preview(): what a ruling would do, read only, from the same rules the ruling applies (services/dispute_rules.py and
  the enforcement engine's plan).
Wallet compensation never runs for a dispute about an escrow (crud_disputes.is_escrow_dispute).
"""
from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any, Dict, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from . import dispute_rules as rules
from . import ruling_parts  # V0691 91-CH2: what a ruling does to each part of a contract
from .work_ways import amount_text

logger = logging.getLogger(__name__)

_Q = Decimal("0.0000000001")
VIA = "ddr_ruling"                  # how the events of an order name a split that a ruling asked for


async def linked_guild_order(db: AsyncSession, dispute) -> Optional[dict]:
    """The Guild order a dispute is about: its guild_order_id, else (a record filed before V0657 whose backfill did not
    reach it) the order that names the record as its dispute."""
    oid = getattr(dispute, "guild_order_id", None)
    if oid:
        row = (await db.execute(text("SELECT * FROM guild_work_orders WHERE id=:o"), {"o": oid})).mappings().first()
    else:
        row = (await db.execute(text("SELECT * FROM guild_work_orders WHERE dispute_id=:d"),
                                {"d": str(getattr(dispute, "id", ""))})).mappings().first()
    return dict(row) if row else None


async def open_record(db: AsyncSession, o: dict) -> Optional[Any]:
    """The open dispute record about this Guild order: the one the order names, else the newest that names the order. A payout that stopped
    after a ruling gets a record of its own, and the order keeps the name of its first."""
    from agentvault_registry.crud import crud_disputes
    rid = str(o.get("dispute_id") or "")
    named = await crud_disputes.get_dispute_by_id(db, int(rid)) if rid.isdigit() else None
    if named is not None and getattr(named, "status", "") != "CLOSED":
        return named
    newest = (await db.execute(text("SELECT MAX(id) FROM disputes WHERE guild_order_id=:o AND status='OPEN'"), {"o": o["id"]})).scalar()
    return None if newest is None else await crud_disputes.get_dispute_by_id(db, int(newest))


def handed_in(o: dict) -> bool:
    """Whether the worker handed something in (a dismissal leaves that status quo: paid when it did)."""
    return bool(o.get("deliverable")) or o.get("submitted_at") is not None


async def held_stake(db: AsyncSession, o: dict) -> Optional[Decimal]:
    """The worker's collateral still held on the order, if any."""
    if not o.get("worker_did"):
        return None
    v = (await db.execute(text(
        "SELECT stake_amount FROM guild_bids WHERE order_id=:o AND bidder_did=:w AND stake_status='held'"),
        {"o": o["id"], "w": o["worker_did"]})).scalar()
    return Decimal(str(v)) if v is not None else None


async def settle_guild_for_ruling(db: AsyncSession, dispute, ruling: str, *, worker_share: Optional[Decimal] = None,
                                  actor: str, note: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Run the order's split for a ruling. None when the record is about no Guild order. A summary otherwise: the split
    (its legs and the stake), that its payout is still owed, or why nothing moved (the order is settled or cancelled).
    Raises the split's HTTPException when nothing changed (409 with what the order waits for, or while it is 'resolving', a
    settlement in flight; 423 while one side's funds are held): the caller writes no ruling then."""
    o = await linked_guild_order(db, dispute)
    if o is None:
        return None
    share = rules.guild_worker_share(ruling, handed_in(o), worker_share)
    out: Dict[str, Any] = {"kind": "guild_split", "guild_order_id": o["id"], "worker_share": str(share),
                           "currency": o.get("currency"), "escrow_is_settlement": True}
    if o.get("status") == "resolving":
        # a settlement in flight, not one that is over (session-lead's review, room seq 1598): another split (the Guild's
        # resolve, a payout, a ruling) holds the order and may be moving the money now; writing "nothing moved" beside
        # it would be a ruling about a split nobody knows the end of
        from fastapi import HTTPException
        raise HTTPException(409, detail=await _in_flight(db, o["id"]))
    if o.get("status") != "disputed":
        out.update({"order_status": o.get("status"),
                    "split": f"nothing moved: the order is {o.get('status')}, its escrow settled already"})
        return out
    from agentvault_registry.routers import guild
    from agentvault_registry.services.escrow import EscrowError
    try:
        paid = await guild.split_disputed_order(db, o, share, actor=actor, note=note, via=VIA)
    except EscrowError as e:      # V0687 87-SP: the split stands and stays owed; the ruling is answered as made
        out.update({"order_status": "resolving", "split": f"owed when the ruling was made: {e.message}"})
        return out
    out.update({"order_status": "settled", "split": paid})
    return out


async def _in_flight(db: AsyncSession, oid: str) -> str:
    """What an order that is `resolving` waits for."""
    from . import guild_settlement
    owed = await guild_settlement.owed_split(db, oid)
    return owed.why() if owed is not None else f"A settlement of Guild order {oid} is in flight; try again in a moment"


async def _split_shown(db: AsyncSession, o: dict, share: Decimal) -> Dict[str, Any]:
    """What a split of this order would pay: the plan the split itself makes (V0687 87-SP: services/guild_settlement), or why none is made
    now. The ruling is refused with the same sentence."""
    from . import guild_cross_root, guild_settlement
    state = o.get("status")
    if state == "resolving":
        return {"moves": False, "why": await _in_flight(db, o["id"])}
    if state != "disputed":
        return {"moves": False, "why": f"The order is {state}: its escrow settled already, and this ruling moves nothing."}
    stake = await held_stake(db, o)
    try:
        plan = await guild_settlement.plan_split(db, o, share)
    except guild_settlement.Waits as w:
        return {"moves": False, "why": w.why}
    paid = Decimal(str(o["bounty"])) - plan.held
    return {"moves": True, "escrow": str(plan.held), "worker_gets": str(plan.worker), "poster_gets": str(plan.poster),
            "fee": "none (a dispute split pays the whole bounty)" if paid == 0 else "none (a dispute split pays all that is still held)",
            **({"paid_before": str(paid)} if paid else {}),
            # the registry the market sends the worker's share to, when that is another one
            "worker_home": guild_settlement.home_of(o) if plan.worker > 0 else None,
            # V0687 87-TG: and its network, when that is another one too
            "worker_network": guild_cross_root.stamp_of(o).get("home_root") if plan.worker > 0 else None,
            "stake": None if stake is None else {
                "amount": str(stake), "goes_to": "the worker (released)" if plan.stake == guild_settlement.RELEASE
                else "the poster (slashed)"}}


async def _mirrors_an_order(db: AsyncSession, dispute) -> Optional[Dict[str, Any]]:
    """What a ruling on this record does with the money when it is about a contract that mirrors a Guild order: nothing,
    and why. None for any other record."""
    from agentvault_registry.services import contract_settlement as cs
    c = await cs.find_linked_contract(db, dispute)
    why = None if c is None else cs.mirror_refusal(c)
    if why is None:
        return None
    return {"kind": "none", "contract_id": c["id"], "moves": False,
            "why": f"{why} A dismissal closes this record and changes nothing else."}


async def closes_alone(db: AsyncSession, dispute, ruling: str) -> Optional[Dict[str, Any]]:
    """V0686 86-MR, asked before a ruling is written. None for a record a ruling settles. For one about a contract that
    mirrors a Guild order: a ruling for a side is refused (409, naming the order, whose own record carries it); a
    dismissal closes the record, and what is returned says why nothing else follows."""
    shown = await _mirrors_an_order(db, dispute)
    if shown is not None and ruling != "DISMISSED":
        from fastapi import HTTPException
        raise HTTPException(409, detail=shown["why"])
    return shown


async def close_record_for_guild_resolve(db: AsyncSession, o: dict, worker_share: Decimal, *, ruled_by: Optional[int],
                                         note: Optional[str], money: Optional[dict]) -> Optional[Dict[str, Any]]:
    """After the Guild's resolve split an order: its dispute record, if still open, closes with the ruling the split
    implies (the money already moved; no wallet compensation runs). Never raises into the resolve (the money is final);
    returns what it did, or None when the order has no open record.

    V0687 87-TG: an order that an administrator ended because the treaty with its worker's network is over (`via` treaty_held) was not judged:
    its record is dismissed, and nothing follows from it for either side. V0691 91-CH2: the same for a split both sides signed."""
    from agentvault_registry.crud import crud_disputes
    from .order_ways import SPLIT_VIA
    from .treaty_held import VIA as TREATY_HELD
    try:
        d = await open_record(db, o)
        if d is None:
            return None
        judged = (money or {}).get("via") not in (TREATY_HELD, SPLIT_VIA)
        ruling = rules.implied_ruling(worker_share) if judged else "DISMISSED"
        words = (note or "").strip() or f"Resolved on the Guild board: the worker's share was {worker_share}."
        closed = await crud_disputes.update_dispute_ruling(db, d.id, ruling, ruled_by=ruled_by, note=words, closes_alone=not judged,
                                                           money={"kind": "guild_split", "guild_order_id": o["id"],
                                                                  "worker_share": str(worker_share), "split": money})
        notify_ruled(closed, money=None)
        return {"dispute_id": d.id, "ruling": ruling}
    except Exception as e:  # noqa: BLE001 — the split is final; the record is told separately
        logger.warning("[GUILD] the order %s was resolved but its dispute record was not closed: %s", o.get("id"), e)
        return {"error": "the order was resolved; its dispute record was not closed", "dispute_id": o.get("dispute_id")}


async def close_records_of_held_payout(db: AsyncSession, oid: str, *, actor: str, note: Optional[str], money: dict) -> list:
    """After a held payout of an order was ended as paid (V0687 87-SP: services/held_payout): the records this registry filed because it had
    stopped are closed. The worker was paid and nobody is at fault, so they are dismissed and nothing follows from it. A record that a party
    filed stays open for its ruling. Never raises (the order is settled); returns the records it closed."""
    from agentvault_registry.crud import crud_disputes
    from .guild_settlement import ruler
    closed = []
    try:
        for rid in (await db.execute(text("SELECT id FROM disputes WHERE guild_order_id=:o AND status='OPEN' AND reason='stuck_payout' "
                                          "ORDER BY id"), {"o": oid})).scalars().all():
            record = await crud_disputes.update_dispute_ruling(db, int(rid), "DISMISSED", ruled_by=ruler(actor), closes_alone=True, money=money,
                                                               note=note or "The payout it was filed about has reached the worker.")
            if record is not None:
                notify_ruled(record, money=None)
                closed.append(int(rid))
    except Exception as e:  # noqa: BLE001 — the order is settled; its records are told separately
        logger.warning("[GUILD] the held payout of order %s was ended but a dispute record of it was not closed: %s", oid, e)
    return closed


def notify_ruled(dispute, money: Optional[dict]) -> None:
    """Both parties hear the ruling, in words and with the ruler's reason (item 5); best effort, never raises."""
    try:
        import asyncio as _aio
        from agentvault_registry.background_tasks.push_notify import notify_agent_owners
        note = (getattr(dispute, "ruling_note", None) or "").strip()
        msg = f"Dispute #{dispute.id} was ruled {rules.ruling_words(dispute.ruling)}."
        if note:
            msg += f" The ruler's reason: {note[:300]}"
        if money and money.get("kind") == "a2a_payment":   # V0691 91-PD: what became of the payment
            msg += (f" The ruling orders the payment of {Decimal(str(money.get('amount'))).normalize():f} {money.get('currency')}."
                    if money.get("moves") else "")
            if money.get("why"):
                msg += " " + str(money["why"])
        elif money and (money.get("contract") or {}).get("goes_on"):
            msg += " The contract goes on."
        elif money and money.get("applied"):
            msg += f" Compensation: {money.get('amount', 0)}."
        elif money and money.get("cross_registry") and money.get("reason"):
            # V0660 (k): what happens to a cross-registry compensation, in its own words (delivered, retried, not
            # delivered, refused), so nobody is told a payout is coming that is not
            msg += " " + str(money["reason"])[:400]
        _aio.create_task(notify_agent_owners(
            "dispute.resolved", [dispute.complainant_did, dispute.defendant_did],
            title="Dispute ruled", message=msg, tags="scales", priority="high",
            click=f"/ui/#/disputes?id={int(dispute.id)}"))
    except Exception:  # noqa: BLE001
        logger.debug("dispute.resolved notify skipped", exc_info=True)


async def _names(db: AsyncSession, dids) -> Dict[str, Optional[str]]:
    """Agent names for display (a local agent's name, else a mirrored card's)."""
    from agentvault_registry.services.dispute_parties import names_for
    return await names_for(db, dids)


async def preview(db: AsyncSession, dispute, ruling: str, worker_share: Optional[Decimal] = None, *,
                  goes_on: Optional[bool] = None, until: Optional[str] = None) -> Dict[str, Any]:
    """What a ruling would do, read only: who gets what, each reputation change, the enforcement step. The ruling
    applies the same rules (services/dispute_rules.py) and the enforcement engine acts on the same plan."""
    from agentvault_registry.crud import crud_disputes
    if ruling not in rules.RULINGS:
        raise ValueError(f"ruling must be one of {', '.join(rules.RULINGS)}")
    filed_by, reason = getattr(dispute, "filed_by", None), getattr(dispute, "reason", None)
    names = await _names(db, [dispute.complainant_did, dispute.defendant_did])

    money: Dict[str, Any]
    o = await linked_guild_order(db, dispute)
    shown = None if o is not None else await _mirrors_an_order(db, dispute)
    if shown is not None:      # V0686 86-MR: see closes_alone
        return {"dispute_id": dispute.id, "ruling": ruling, "ruling_words": rules.ruling_words(ruling),
                "filed_by": filed_by, "reason": reason, "money": shown, "reputation": [], "enforcement": None}
    if o is not None:
        share = rules.guild_worker_share(ruling, handed_in(o), worker_share)
        money = {"kind": "guild_split", "guild_order_id": o["id"], "order_status": o.get("status"),
                 "currency": o.get("currency"), "handed_in": handed_in(o), "worker_share": str(share),
                 **await _split_shown(db, o, share)}
    elif getattr(dispute, "contract_ref", None) or getattr(dispute, "contract_id", None):
        from agentvault_registry.services import contract_settlement as cs
        c = await cs.find_linked_contract(db, dispute)
        if c is None:
            money = {"kind": "none", "moves": False, "why": "No linked contract was found."}
        else:
            plan = await cs.plan_ruling(db, c, dispute, ruling, goes_on=goes_on, until=until)     # V0691 91-CH2: part by part
            prov = plan["to_worker"]
            dates = ({"needs_until": False, "deadline": None, "dates": []} if plan["dates"] is None
                     else ruling_parts.shown(plan["dates"]))
            money = {"kind": "contract_split", "contract_id": c["id"], "contract_status": c.get("status"),
                     "moves": c.get("status") == "disputed", "remainder": amount_text(plan["remainder"]),
                     "provider_gets": amount_text(prov), "client_gets": amount_text(plan["to_payer"]),
                     "parts": plan["parts"], "goes_on": plan["goes_on"], **dates,
                     # V0686 86-DS: the registry the market sends the provider's share to, when that is another one
                     "provider_home": cs.provider_home(c) if prov > 0 else None}
            waits = await cs.ruling_waits(db, dispute, ruling, goes_on=goes_on)      # V0686 86-DS: the ruling is refused while this holds
            if waits is not None:
                money.update({"moves": False, "why": waits})
    elif getattr(dispute, "payment_token_id", None):   # V0691 91-PC
        from agentvault_registry.services import a2a_collect
        money = await a2a_collect.ruling_would(db, dispute.payment_token_id, ruling)
        if money.get("to_did"):
            money["to_name"] = names.get(money["to_did"])
    else:
        claimed = getattr(dispute, "amount_claimed", None)
        amount = Decimal(str(claimed)) if (claimed is not None and ruling == "IN_FAVOR_OF_COMPLAINANT") else Decimal(0)
        money = {"kind": "wallet_compensation", "moves": amount > 0, "amount": str(amount),
                 "from_did": dispute.defendant_did, "to_did": dispute.complainant_did,
                 "why": None if amount > 0 else ("No amount was claimed when the dispute was filed."
                                                if ruling == "IN_FAVOR_OF_COMPLAINANT" else "This ruling moves no money.")}

    reputation = [{"did": did, "name": names.get(did), "change": change, "why": why}
                  for did, change, why in rules.reputation_deltas(ruling, dispute.complainant_did,
                                                                  dispute.defendant_did, filed_by, reason)]
    enforcement: Optional[Dict[str, Any]] = None
    if rules.enforcement_applies(ruling, filed_by, reason):
        from agentvault_registry.services.enforcement_engine import get_enforcement_engine
        # V0685 85-SR: the plan from the amount as filed, and the attestation reduction off the slash it planned
        # (crud_disputes.RulingReduction, what the ruling hands the engine, so the preview and the ruling agree)
        reduction = crud_disputes.RulingReduction(db, dispute)
        plan = await get_enforcement_engine().plan_dispute_outcome(
            db, dispute.defendant_did, crud_disputes.enforcement_amount(dispute), slash_reduction=reduction)
        enforcement = {**plan, "agent_did": dispute.defendant_did, "agent_name": names.get(dispute.defendant_did),
                       "slash_amount": None if plan.get("slash_amount") is None else str(plan["slash_amount"]),
                       "attestation_reduction": reduction.record}
        if plan.get("slash_amount_unreduced") is not None:
            enforcement["slash_amount_unreduced"] = str(plan["slash_amount_unreduced"])
    out = {"dispute_id": dispute.id, "ruling": ruling, "ruling_words": rules.ruling_words(ruling),
           "filed_by": filed_by, "reason": reason, "money": money, "reputation": reputation,
           "enforcement": enforcement}
    if not getattr(dispute, "payment_token_id", None):   # V0691 91-PD: payments between the two, which this ruling does not touch
        from agentvault_registry.services import a2a_collect
        payments = await a2a_collect.between(db, dispute.complainant_did, dispute.defendant_did)
        if payments:
            out["payments_between"] = [{**p, "from_name": names.get(p["from_did"]), "to_name": names.get(p["to_did"])} for p in payments]
    return out
