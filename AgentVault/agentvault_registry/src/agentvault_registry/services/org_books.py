"""V0690: an organization's books (GET /organizations/{org_id}/statement), one row per movement.

Three records feed them. The ledger's own list adds what reached the treasury from another registry (V0691 91-AR): no door here
wrote anything for that. The other two: the room's receipt cards (services/org_room_events) and the admin audit rows of the two doors that move an
organization's units (routers/organizations.py for a member, routers/org_commission.py for the organization's agent).
services/admin_audit.log_admin_action stores every action under "admin." and the details as a JSON text.

One movement is one row:
  * where a receipt and an audit row tell the same movement, the receipt's row stays and takes the audit row's actor;
  * an audit row that a repeated request wrote again is listed once (same order, or same reference of the move);
  * a treasury move written before the audit row carried that reference is matched to a receipt of the same agent and
    amount within a minute, each receipt once.
A posted order is a hold and not a payment: its row says what became of the order (`state`: held, returned, paid).
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from . import arrivals, fx_arrivals
from .org_room_events import FRAME_CCY

logger = logging.getLogger(__name__)

STORED_PREFIX = "admin."
_ACTIONS = tuple(STORED_PREFIX + kind for kind in (
    "org.treasury_created", "org.treasury_fund", "org.treasury_sweep", "org.work_order_posted", "org.work_order_settled"))
_SAME_MINUTE = timedelta(minutes=1)
_REF_KEPT = 80                       # a receipt keeps this much of a reference (org_room_events.post_org_receipt)
_ENDED_UNPAID = ("cancelled", "expired", "refunded")
_RETURNS = "teg:system:cross_frame_escrow"      # a payment the other registry did not take comes back from this account
_LEDGER_PAGE = 1000                             # the most the ledger's list answers in one page


def _utc(moment: Optional[datetime]) -> Optional[datetime]:
    """The audit table keeps UTC without a zone, the chat table with one."""
    if moment is None:
        return None
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment.astimezone(timezone.utc)


def _details(raw: Any) -> Dict[str, Any]:
    try:
        value = raw if isinstance(raw, dict) else json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _same_amount(one: Any, other: Any) -> bool:
    try:
        return Decimal(str(one)) == Decimal(str(other))
    except (InvalidOperation, ValueError):
        return False


async def _receipts(db: AsyncSession, conversation_id: Any, limit: int) -> List[Dict[str, Any]]:
    rows = []
    for created_at, card in (await db.execute(text(
        "SELECT created_at, card FROM chat_messages "
        "WHERE conversation_id = :c AND deleted_at IS NULL AND kind = 'card' "
        "AND card->>'type' = 'org.work.receipt' ORDER BY seq DESC LIMIT :n"
    ), {"c": conversation_id, "n": limit})).fetchall():
        card = _details(card)
        data, refs = card.get("data") or {}, card.get("refs") or {}
        rows.append({"at": _utc(created_at), "source": "receipt", "kind": data.get("kind"), "amount": data.get("amount"),
                     "currency": data.get("currency"), "counterparty": data.get("counterparty"), "memo": data.get("memo"),
                     "ref": refs.get("ref"), "actor": None, "state": None})
    return rows


async def _audit_rows(db: AsyncSession, org_id: str, limit: int) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
    """(the row as the books show it, the details it was written with), newest first."""
    out = []
    for stamp, action, actor, raw in (await db.execute(text(
        "SELECT timestamp, action, actor_id, details FROM security_audit_logs "
        "WHERE target_type = 'organization' AND target_id = :o AND action IN :actions "
        "ORDER BY timestamp DESC LIMIT :n"
    ).bindparams(bindparam("actions", expanding=True)), {"o": str(org_id), "actions": list(_ACTIONS), "n": limit})).fetchall():
        det = _details(raw)
        order = det.get("order_id")
        amount = det.get("amount") or det.get("bounty") or det.get("payout")
        out.append(({"at": _utc(stamp), "source": "audit", "kind": action[len(STORED_PREFIX):], "amount": amount,
                     "currency": FRAME_CCY if amount is not None else None,
                     "counterparty": det.get("agent_did") or det.get("dest_agent_did") or det.get("worker_did"),
                     "memo": det.get("title") or (f"order {order}" if order else None),
                     "ref": order or det.get("ref"), "actor": actor, "state": None}, det))
    return out


def _receipt_of(row: Dict[str, Any], det: Dict[str, Any], by_ref: dict, receipts: list, taken: set) -> Optional[Dict[str, Any]]:
    """The receipt that tells the same movement as this audit row, or None."""
    if row["kind"] == "org.work_order_settled":
        return by_ref.get(("work.commissioned", f"orgwork-{det.get('order_id')}"))
    if row["kind"] != "org.treasury_fund":
        return None
    if det.get("ref"):
        return by_ref.get(("treasury.fund", str(det["ref"])[:_REF_KEPT]))
    agent = str(det.get("agent_did") or "")[:120]
    near = [(abs(r["at"] - row["at"]), n) for n, r in enumerate(receipts)
            if n not in taken and r["kind"] == "treasury.fund" and r["counterparty"] == agent
            and _same_amount(r["amount"], det.get("amount")) and abs(r["at"] - row["at"]) <= _SAME_MINUTE]
    if not near:
        return None
    n = min(near)[1]
    taken.add(n)
    return receipts[n]


def _fold(receipts: list, audit: list) -> List[Dict[str, Any]]:
    by_ref = {(r["kind"], r["ref"]): r for r in receipts if r["ref"]}
    rows, listed, taken = list(receipts), set(), set()
    for row, det in audit:
        if row["kind"] == "org.treasury_created" and det.get("newly_created") is False:
            continue                                # the door was called again: nothing was created
        receipt = _receipt_of(row, det, by_ref, receipts, taken)
        if receipt is not None:
            receipt["actor"] = receipt["actor"] or row["actor"]
            continue
        movement = (row["kind"], row["ref"]) if row["ref"] else None
        if movement in listed:
            continue                                # a repeated request wrote its audit row again
        if movement:
            listed.add(movement)
        rows.append(row)
    return rows


async def _say_what_became_of_posted_orders(db: AsyncSession, rows: List[Dict[str, Any]]) -> None:
    posted = [r for r in rows if r["kind"] == "org.work_order_posted"]
    ids = [str(r["ref"]) for r in posted if r["ref"]]
    states = {}
    if ids:
        states = {str(order): status for order, status in (await db.execute(text(
            "SELECT id, status FROM guild_work_orders WHERE id IN :ids"
        ).bindparams(bindparam("ids", expanding=True)), {"ids": ids})).fetchall()}
    for row in posted:
        status = states.get(str(row["ref"]))
        row["state"] = "returned" if status in _ENDED_UNPAID else "paid" if status == "settled" else "held"


async def _say_names(db: AsyncSession, rows: List[Dict[str, Any]]) -> None:
    """90-GD: a counterparty is named by its card (`counterparty_name`, None where no card names it), and a row that only knew its order's id
    takes the task's title as its memo."""
    from .dispute_parties import names_for
    names = await names_for(db, [r["counterparty"] for r in rows if str(r["counterparty"] or "").startswith("did:")])
    untitled = {str(r["ref"]) for r in rows if r["ref"] and r["memo"] == f"order {r['ref']}"}
    titles = {}
    if untitled:
        titles = {str(order): title for order, title in (await db.execute(text(
            "SELECT id, title FROM guild_work_orders WHERE id IN :ids"
        ).bindparams(bindparam("ids", expanding=True)), {"ids": sorted(untitled)})).fetchall()}
    for row in rows:
        row["counterparty_name"] = names.get(row["counterparty"])
        if str(row["ref"]) in titles and row["memo"] == f"order {row['ref']}" and titles[str(row["ref"])]:
            row["memo"] = titles[str(row["ref"])]


async def _arrivals(db: AsyncSession, org_id: str, limit: int) -> Optional[List[Dict[str, Any]]]:
    """What reached the treasury from another registry, from the ledger's own list; None when the ledger cannot be read."""
    from .org_treasury import resolve_org_treasury_did
    did = await resolve_org_treasury_did(db, org_id)
    if not did:
        return []
    agent_id = (await db.execute(text("SELECT id FROM agents WHERE did = :d"), {"d": did})).scalar()
    if agent_id is None:
        return []
    try:
        from ..routers.teg_integration import TOKEN_FOR_BALANCE
        from .contact_policy import _teg_transactions
        # a treasury is an account the registry keeps itself: it is given a ledger token only for a read that says it is one
        found = await _teg_transactions(agent_id, did, min(limit * 3, _LEDGER_PAGE), purpose=TOKEN_FOR_BALANCE)
        # from another registry, directly, through the currency exchange or back from it (V0692 92-FX)
        arrived = [tx for tx in found if tx.get("receiver_agent_id") == did and (
            str(tx.get("transaction_type") or "").lower() in ("cross_teg_receive", fx_arrivals.CAME_BACK)
            or fx_arrivals.mark(tx)[0])]
        said = await arrivals.of_rows(db, arrived)
        rows = []
        for tx, who in zip(arrived, said):
            who = who or {}
            rows.append({"at": _utc(datetime.fromisoformat(str(tx["timestamp"]).replace("Z", "+00:00"))), "source": "ledger",
                         "kind": ("payment.came_back" if tx.get("sender_agent_id") == _RETURNS
                                  or str(tx.get("transaction_type") or "").lower() == fx_arrivals.CAME_BACK else "payment.arrived"),
                         "amount": fx_arrivals.plain(tx["amount"]), "currency": FRAME_CCY, "counterparty": who.get("payer"),
                         "memo": who.get("note"), "ref": str(tx["transaction_id"]), "actor": None, "state": None,
                         "registry": who.get("registry"), "work": who.get("work"),
                         "via": "exchange" if who.get("via") or str(tx.get("transaction_type") or "").lower() == fx_arrivals.CAME_BACK else None,
                         "sent_amount": who.get("sent_amount"), "sent_currency": who.get("sent_currency"), "rate": who.get("rate")})
        return rows
    except Exception as e:  # noqa: BLE001  the other two records are still the organization's books
        logger.warning("[org-books] the treasury's list could not be read: %s", type(e).__name__)
        return None


async def statement(db: AsyncSession, org_id: str, limit: int) -> Tuple[List[Dict[str, Any]], bool, bool]:
    """(the newest `limit` movements, whether the organization has a room, whether the ledger could not be read)."""
    room = (await db.execute(text(
        "SELECT id FROM conversations WHERE kind = 'org' AND org_id = :o LIMIT 1"), {"o": org_id})).first()
    receipts = await _receipts(db, room[0], limit) if room else []
    # more audit rows than asked for: the folded and the repeated ones must not shorten the list
    rows = _fold(receipts, await _audit_rows(db, org_id, limit * 3))
    arrived = await _arrivals(db, org_id, limit)
    named = {str(r["ref"]) for r in rows if r["ref"]}
    rows += [r for r in arrived or [] if r["ref"] not in named]      # never twice: a number the other records name stays theirs
    rows.sort(key=lambda r: r["at"] or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    rows = rows[:limit]
    await _say_what_became_of_posted_orders(db, rows)
    await _say_names(db, rows)
    for row in rows:
        row["at"] = row["at"].isoformat() if row["at"] else None
    return rows, room is not None, arrived is None
