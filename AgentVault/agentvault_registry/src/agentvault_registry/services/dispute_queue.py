"""V0657 (a), item 3: one ruler's queue for every dispute, wherever it lives.

Disputes lived in three places and the Disputes page showed one: dispute records; Guild orders in `disputed`; contracts
in `disputed` (the contract reaper filed no record before V0689, and POST /admin/contracts/{cid}/resolve had no
screen). The queue lists:
- every OPEN dispute record (with the order or contract it is about and what is at stake);
- every Guild order in `disputed` with no open record, and every contract in `disputed` with no open record (a Guild
  order's contract mirror is the order's, never listed twice);
- every move of a contract's units that is held, or has not ended by itself within the hour (services/held_release, V0686), and
  of a Guild order's (services/guild_settlement, V0687): one that is held names the endings an administrator can choose for it;
- every delivered piece of work of another network's agent that an administrator ends (services/treaty_held, V0687): the room kept
  for its payment is gone, or it was ruled on and its payment never arrived. The second kind is ruled on already, so it stands here
  once and gets no new record.
file_record() gives an order or a contract without one its record (filed by the system, linked), so every dispute is
ruled from the same screen, by the same rules, through the same settlement authority.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .dispute_rules import reason_words
from .held_ending import HOW, NOT_PAID, PAID, REPLAY, RETURN


def _iso(v):
    return v.isoformat() if hasattr(v, "isoformat") else v


async def queue(db: AsyncSession) -> Dict[str, Any]:
    from . import guild_settlement, held_release
    from .dispute_parties import names_for
    items: List[Dict[str, Any]] = []
    guild = await guild_settlement.waiting(db)
    on_its_way = {w["id"]: w["amount"] for w in guild if w["what"] == "payout"}

    def still_held(oid: str, bounty: Any, status: str) -> str:
        """What is left of an order's bounty for a ruling to divide: not what a held payout took out, and nothing once it is split."""
        return "0" if status == "resolving" else str(Decimal(str(bounty)) - on_its_way.get(oid, 0))
    recs = (await db.execute(text(
        "SELECT d.id, d.complainant_did, d.defendant_did, d.reason, d.filed_by, d.guild_order_id, d.contract_ref, "
        "d.contract_id, d.amount_claimed, d.created_at, o.bounty AS order_bounty, o.currency AS order_currency, "
        "o.title AS order_title, o.status AS order_status, c.title AS contract_title, p.amount AS payment_amount, "
        "p.refused_at AS payment_refused_at "
        "FROM disputes d LEFT JOIN guild_work_orders o ON o.id = d.guild_order_id "
        "LEFT JOIN contracts c ON c.id = d.contract_ref "
        "LEFT JOIN a2a_payment_authorizations p ON p.id = d.payment_token_id "
        "WHERE d.status = 'OPEN' ORDER BY d.created_at, d.id"))).mappings().all()
    for r in recs:
        stake = None
        # V0691 91-PD: the payment a dispute names was refused, or ended unpaid
        payment = "a refused payment" if r.get("payment_refused_at") else "an unpaid payment"
        if r["order_bounty"] is not None:
            stake = {"amount": still_held(r["guild_order_id"], r["order_bounty"], r["order_status"]), "currency": r["order_currency"],
                     "what": "the order's escrow"}
        elif r["amount_claimed"] is not None:
            stake = {"amount": str(r["amount_claimed"]), "what": "the complainant's claim"}
        elif r.get("payment_amount") is not None:     # V0691 91-PD
            stake = {"amount": str(r.get("payment_amount")), "what": payment}
        items.append({"kind": "dispute", "id": r["id"], "dispute_id": r["id"], "reason": r["reason"],
                      "reason_text": reason_words(r["reason"], contract=bool(r["contract_ref"]) and not r["guild_order_id"]),
                      "filed_by": r["filed_by"],
                      "complainant_did": r["complainant_did"], "defendant_did": r["defendant_did"],
                      "guild_order_id": r["guild_order_id"], "contract_ref": r["contract_ref"],
                      # every row names its subject (session-watch, seq 1582): the order's title, the contract's, or
                      # the record itself for a party's filing about neither
                      "title": r["order_title"] or r.get("contract_title")
                               or (f"{payment.capitalize()} of {Decimal(str(r.get('payment_amount'))).normalize():f}"
                                   if r.get("payment_amount") is not None else f"Dispute #{r['id']}"),
                      "at_stake": stake, "opened_at": _iso(r["created_at"])})
    orders = (await db.execute(text(
        "SELECT o.id, o.title, o.poster_did, o.worker_did, o.bounty, o.currency, o.dispute_id, o.created_at "
        "FROM guild_work_orders o LEFT JOIN disputes d ON d.status = 'OPEN' "
        "AND (d.guild_order_id = o.id OR CAST(d.id AS TEXT) = o.dispute_id) "
        "WHERE o.status = 'disputed' AND d.id IS NULL "
        "ORDER BY o.created_at"))).mappings().all()
    stands = {w["id"] for w in guild if w.get("ruled")}
    for o in orders:
        if o["id"] in stands:
            continue
        items.append({"kind": "guild", "id": o["id"], "dispute_id": None, "title": o["title"],
                      "complainant_did": o["poster_did"], "defendant_did": o["worker_did"],
                      "guild_order_id": o["id"], "reason": None, "reason_text": "No open dispute record",
                      "at_stake": {"amount": still_held(o["id"], o["bounty"], "disputed"), "currency": o["currency"],
                                   "what": "the order's escrow"},
                      "opened_at": _iso(o["created_at"])})
    contracts = (await db.execute(text(
        "SELECT c.id, c.title, c.client_did, c.provider_did, c.currency, c.dispute_id, c.updated_at, "
        "CASE WHEN c.escrow_ref IS NULL THEN 0 ELSE (SELECT COALESCE(SUM(m.amount),0) FROM contract_milestones m "
        " WHERE m.contract_id = c.id AND m.status NOT IN ('released','cancelled','releasing')) END AS remainder "
        "FROM contracts c LEFT JOIN disputes d ON CAST(d.id AS TEXT) = c.dispute_id "
        "WHERE c.status = 'disputed' AND c.origin_surface <> 'guild' "
        "AND (c.dispute_id IS NULL OR d.id IS NULL OR d.status <> 'OPEN') ORDER BY c.updated_at"))).mappings().all()
    for c in contracts:
        items.append({"kind": "contract", "id": c["id"], "dispute_id": None, "title": c["title"],
                      "complainant_did": c["client_did"], "defendant_did": c["provider_did"],
                      "contract_ref": c["id"], "reason": None, "reason_text": "No open dispute record",
                      "at_stake": {"amount": str(c["remainder"]), "currency": c["currency"],
                                   "what": "the contract's unreleased escrow"},
                      "opened_at": _iso(c["updated_at"])})
    for w in await held_release.waiting(db):
        why = SENT_ON if w["what"] == "release" and w["held"] and w["away"] else WAITS[(w["what"], bool(w["held"]))]
        key = f"{w['id']}:change{w['number']}" if w["what"] == "change" else w["id"] if w["seq"] is None else f"{w['id']}:m{w['seq']}"
        items.append({"kind": "held", "id": key, "dispute_id": None,
                      "title": w["title"], "complainant_did": w["client_did"], "defendant_did": w["provider_did"],
                      "contract_ref": w["id"], "seq": w["seq"], "endings": w["endings"], "reason": None, "reason_text": why,
                      "at_stake": {"amount": str(w["amount"]), "currency": w["currency"], "what": "the contract's escrow"},
                      "opened_at": _iso(w["since"])})
    for w in guild:
        is_contract = w.get("act") == "contracts"      # V0688 87-TC: a contract of another network's agent that an administrator ends
        items.append({"kind": "held", "id": w["id"], "dispute_id": None, "title": w["title"], "complainant_did": w["poster_did"],
                      "defendant_did": w["worker_did"], "guild_order_id": None if is_contract else w["id"],
                      **({"contract_ref": w["id"]} if is_contract else {}), "endings": w["endings"], "treaty_act": w.get("act"), "reason": None,
                      "reason_text": (CONTRACT_TREATY_WAIT if is_contract else GUILD_WAITS[(w["what"], w["state"])]) + (f": {w['why']}" if w.get("why") else ""),
                      # V0687 87-TG: the ruling that is paid again as it was made
                      "ruled": {"dispute_id": w["ruled"].record, "worker_share": str(w["ruled"].share)} if w.get("ruled") else None,
                      "at_stake": {"amount": str(w["amount"]), "currency": w["currency"], "what": "the contract's escrow" if is_contract else "the order's escrow"},
                      "opened_at": _iso(w["since"])})
    names = await names_for(db, [x for i in items for x in (i.get("complainant_did"), i.get("defendant_did")) if x])
    for i in items:
        i["complainant_name"] = names.get(i.get("complainant_did"))
        i["defendant_name"] = names.get(i.get("defendant_did"))
    counts = {k: sum(1 for i in items if i["kind"] == k) for k in ("dispute", "guild", "contract", "held")}
    return {"items": items, "counts": counts, "total": len(items)}


# V0686 86-DS: why a move of a contract's units stands here, by what it is and whether it is held for an administrator
WAITS = {("release", True): "The release stopped, and the ledger shows another amount for it than was due",
         ("release", False): "The release has not ended yet. The registry tries again by itself",
         ("end", True): "The contract has ended, and the ledger shows another amount for its last payout than was due",
         ("end", False): "The contract has ended, and its last payout is not confirmed yet. The registry tries again by itself",
         ("accept", True): "The ledger shows another amount than the client was to set aside",
         ("accept", False): "The client's units are still being set aside. The registry tries again by itself",
         ("change", False): "Units of a signed change of terms are not confirmed yet. The registry asks the ledger by itself"}
SENT_ON = "The release to another registry stopped, and its units may have reached the provider"
# V0687 87-SP: and of a Guild order's: a split by whether it is held, a payout that is held by the ending that was chosen for it
GUILD_WAITS = {("split", True): "The order is split, and the ledger shows another amount for its payout than was due",
               ("split", False): "The order is split, and its payout is not confirmed yet. The registry tries again by itself",
               ("split", "network"): "The order is split, and its payout is not confirmed yet",
               ("payout", None): "The payout to another registry stopped, and its units may have reached the worker",
               **{("payout", e): f"The payout is being ended {HOW[e]}. Only that ending can follow" for e in (PAID, NOT_PAID)},
               ("payout", REPLAY): "The organization's agent has just sent the payout on again",
               ("payout", RETURN): "The organization's agent has just begun to return the payout",
               ("treaty", None): "The work was delivered, and an administrator ends the order"}


CONTRACT_TREATY_WAIT = "Work was delivered on the contract, and an administrator ends it"


class QueueRefused(ValueError):
    """The record cannot be filed (the message says why)."""


async def _guild_reason(db: AsyncSession, oid: str) -> str:
    """Why an order is disputed, from its own newest 'disputed' event (the reaper's note, a poster's reject), else the
    deadline sweep, which wrote none before V0657."""
    ev = (await db.execute(text(
        "SELECT actor_did, payload FROM guild_order_events WHERE order_id=:o AND event_type='disputed' "
        "ORDER BY seq DESC LIMIT 1"), {"o": oid})).mappings().first()
    if ev is None:
        return "deadline_missed"
    if ev["actor_did"] != "reaper":
        return "rejected_by_poster"
    payload = ev["payload"] or {}
    if payload.get("reason") in ("deadline_missed",):
        return "deadline_missed"
    return "poster_silent" if payload.get("reason") == "submitted_timeout" else "stuck_payout"


async def _contract_reason(db: AsyncSession, cid: str) -> str:
    """Why a contract stands disputed with no record (V0689 89-CS): while a delivery waits, it is the client that did not check it,
    so a ruling costs the provider nothing for it (services/dispute_rules.reputation_deltas); otherwise nothing was handed in."""
    waiting = (await db.execute(text("SELECT 1 FROM contract_milestones WHERE contract_id=:c AND status='submitted' LIMIT 1"),
                                {"c": cid})).first()
    return "poster_silent" if waiting else "deadline_missed"


async def file_record(db: AsyncSession, kind: str, ref: str) -> int:
    """A record for a disputed order or contract that has none open: filed by the system, linked, its parties told.
    Returns the new record's id. Raises QueueRefused."""
    from ..crud import crud_disputes
    from . import guild_cross_root
    from .dispute_settlement import open_record
    if kind == "guild":
        o = (await db.execute(text("SELECT id, poster_did, worker_did, status, dispute_id, cross_root FROM guild_work_orders "
                                   "WHERE id=:o"), {"o": ref})).mappings().first()
        if o is None or o["status"] != "disputed":
            raise QueueRefused(f"Order {ref} is not disputed")
        standing = await open_record(db, dict(o))
        if standing is not None:
            raise QueueRefused(f"Order {ref} has an open dispute record (#{standing.id})")
        ruled = await guild_cross_root.ruled(db, o)
        if ruled is not None:
            raise QueueRefused(f"Order {ref} was ruled on (dispute #{ruled.record}), and that ruling stands: only its payment is made again")
        reason = await _guild_reason(db, ref)
        filed_by = "party" if reason == "rejected_by_poster" else "system"
        d = await crud_disputes.create_dispute(db, complainant_did=o["poster_did"],
                                               defendant_did=o["worker_did"] or o["poster_did"],
                                               guild_order_id=ref, reason=reason, filed_by=filed_by)
        await _attach(db, kind, ref, d.id)
        return int(d.id)
    if kind == "contract":
        c = (await db.execute(text("SELECT id, client_did, provider_did, status, origin_surface, dispute_id "
                                   "FROM contracts WHERE id=:c"), {"c": ref})).mappings().first()
        if c is None or c["status"] != "disputed":
            raise QueueRefused(f"Contract {ref} is not disputed")
        if c["origin_surface"] == "guild":
            raise QueueRefused(f"Contract {ref} mirrors a Guild order: rule on the order's record")
        if not c["provider_did"]:
            raise QueueRefused(f"Contract {ref} has no provider to name as the defendant")
        if await _open_record(db, c["dispute_id"]):
            raise QueueRefused(f"Contract {ref} has an open dispute record (#{c['dispute_id']})")
        d = await crud_disputes.create_dispute(db, complainant_did=c["client_did"], defendant_did=c["provider_did"],
                                               contract_ref=ref, reason=await _contract_reason(db, ref), filed_by="system")
        await _attach(db, kind, ref, d.id)
        return int(d.id)
    raise QueueRefused("kind must be guild or contract")


async def _attach(db: AsyncSession, kind: str, ref: str, record: int) -> None:
    """V0691 91-CH2: the work carries the new record, or the record closes where the work left its dispute in between."""
    from . import contract_ways
    closed = await contract_ways.attach_record(db, kind, ref, record)
    await db.commit()
    await contract_ways.told(closed)


async def _open_record(db: AsyncSession, rid: Optional[str]) -> bool:
    if not rid:
        return False
    try:
        n = int(str(rid))
    except ValueError:
        return False
    st = (await db.execute(text("SELECT status FROM disputes WHERE id=:i"), {"i": n})).scalar()
    return st == "OPEN"

