"""V0692 92-FX: a payment that arrived through the currency exchange, as a row like any other.

The ledger holds such a credit as `fx_fx_swap_credit` from the exchange's own account, noted `fxref:<key of the leg>`, and
a route delivered here as a transfer from this registry's router, noted `fxroute:<route>:egress-local`. Neither says who
paid. The table fx_arrivals keeps that, filed under the very note the ledger's row carries:

  * a direct exchange: from the paying network's copied `FxSwapSettled` (background_tasks/reactor_fx_arrivals). A copy
    counts for the sending network's own agents alone, and its amount must be the ledger row's.
  * a route delivered here: from the request that asked this registry to deliver it (who paid and their note).

What nobody here knows stays unknown and the row is still listed, as one through the exchange: a route another network
delivered here, and anything from before the record could be read. Nothing here moves or counts units.
"""
from __future__ import annotations

import logging
import os
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from sqlalchemy import text

from .fx_leg_keys import leg_key

logger = logging.getLogger(__name__)

CREDIT = "fx_fx_swap_credit"      # the ledger's row of an exchange's credit
CAME_BACK = "fx_fx_swap_refund"   # the ledger's row of an exchange that returned what was sent
_ROUTE = re.compile(r"^fxroute:([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}):(egress|egress-local)(?: |$)")

_FILE = text("INSERT INTO fx_arrivals (swap_id, ledger_ref, receiver_did, payer_did, amount, sent_amount, sent_currency, rate, "
             "source_teg, note) VALUES (:swap_id, :ledger_ref, :receiver, :payer, :amount, :sent, :sent_ccy, :rate, :teg, :note) "
             "ON CONFLICT DO NOTHING")


def router_did() -> str:
    """This registry's account that holds a routed payment on its way (FX_ROUTER_DID); empty where there is none."""
    return (os.getenv("FX_ROUTER_DID", "") or "").strip()


def _number(value: Any) -> Optional[Decimal]:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return number if number.is_finite() and 0 < number < Decimal("1e18") else None


def plain(value: Any) -> str:
    """An amount as a person writes it (0.4975), not as the ledger's column returns it (0.497500000000000000)."""
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return str(value)
    return format(number.normalize(), "f") if number.is_finite() else str(value)


def mark(row: Mapping[str, Any]) -> Tuple[bool, Optional[str]]:
    """(whether this ledger row is a payment that arrived through the exchange, the note it may be filed under)."""
    kind = str(row.get("transaction_type") or "").lower()
    note = str(row.get("attached_message") or "")
    if kind == CREDIT:
        return True, note if note.startswith("fxref:") else None
    leg = _ROUTE.match(note or str((row.get("arrival") or {}).get("note") or ""))
    if leg is None:
        return False, None
    if kind == "transfer" and leg.group(2) == "egress-local" and router_did() and row.get("sender_agent_id") == router_did():
        return True, f"fxroute:{leg.group(1)}:egress-local"
    # another network's router delivered it: the ledger names that router, which did not pay
    return (kind == "cross_teg_receive" and leg.group(2) == "egress" and row.get("arrival") is not None), None


async def records(db: Any, rows: Sequence[Mapping[str, Any]]) -> List[Optional[Dict[str, Any]]]:
    """One answer per ledger row: None for a row that did not come through the exchange, else what is filed about it (an
    empty dict where nothing is, or where what is filed is not about this row). A table that cannot be read says nothing."""
    marks = [mark(row) for row in rows]
    refs = sorted({ref for through, ref in marks if through and ref})
    filed: Dict[str, Mapping[str, Any]] = {}
    if refs:
        try:
            async with db.begin_nested():
                found = await db.execute(text("SELECT ledger_ref, receiver_did, payer_did, amount, sent_amount, sent_currency, "
                                              "rate, source_teg, note FROM fx_arrivals WHERE ledger_ref = ANY(:refs)"),
                                         {"refs": refs})
                filed = {r["ledger_ref"]: r for r in found.mappings()}
        except Exception as e:  # noqa: BLE001  the payments are listed without their payer
            logger.warning("[fx-arrivals] the records could not be read: %s", type(e).__name__)
    out: List[Optional[Dict[str, Any]]] = []
    for row, (through, ref) in zip(rows, marks):
        if not through:
            out.append(None)
            continue
        entry = filed.get(ref) if ref else None
        if entry is None or entry["receiver_did"] != row.get("receiver_agent_id") or (
                ref.startswith("fxref:") and _number(row.get("amount")) != entry["amount"]):
            out.append({})
            continue
        out.append({"payer": entry["payer_did"], "note": entry["note"], "source_teg_id": entry["source_teg"],
                    "sent_amount": None if entry["sent_amount"] is None else plain(entry["sent_amount"]),
                    "sent_currency": entry["sent_currency"],
                    "rate": None if entry["rate"] is None else plain(entry["rate"])})
    return out


async def file_swap(db: Any, data: Mapping[str, Any], sender: str) -> bool:
    """A network's copied FxSwapSettled: filed when it pays an agent of this registry and the payer is that network's own
    agent. A repeat changes nothing. True when a new record was written."""
    from .agent_home import copy_counts
    swap_id, receiver = str(data.get("swap_id") or ""), str(data.get("to") or "")
    escrow = data.get("escrow")
    payer = str((escrow.get("payer") if isinstance(escrow, Mapping) else data.get("from")) or "")
    amount = _number(data.get("amount_out"))
    if not (0 < len(swap_id) <= 80 and receiver and payer and amount is not None) or receiver == router_did():
        return False
    here = (await db.execute(text("SELECT is_federated_mirror FROM agents WHERE did = :d"), {"d": receiver})).first()
    if here is None or here[0] or not await copy_counts(db, payer, sender):
        return False
    done = await db.execute(_FILE, {
        "swap_id": swap_id, "ledger_ref": f"fxref:{leg_key(swap_id, 'leg2-credit')}", "receiver": receiver, "payer": payer[:255],
        "amount": amount, "sent": _number(data.get("amount_in")), "sent_ccy": str(data.get("source_currency") or "")[:16] or None,
        "rate": _number(data.get("rate")), "teg": str(data.get("source_teg") or "")[:255] or None, "note": None})
    await db.commit()
    return done.rowcount > 0


async def file_route(*, route_id: str, receiver_did: str, payer_did: str, amount: Any, note: str, presenter: str) -> None:
    """A route this registry is asked to deliver to an agent of its own: who paid and what they wrote, under the note the
    delivery will carry. In its own session and never raising: the delivery does not depend on it."""
    from .. import database
    from .agent_home import speaks_for
    number = _number(amount)
    if number is None or not route_id or len(route_id) > 40 or not payer_did:
        return
    try:
        async with database.AsyncSessionLocal() as db:
            here = (await db.execute(text("SELECT is_federated_mirror FROM agents WHERE did = :d"), {"d": receiver_did})).first()
            if here is None or here[0] or not (await speaks_for(db, presenter, payer_did, route="fx-arrivals")).allowed:
                return
            await db.execute(_FILE, {
                "swap_id": route_id, "ledger_ref": f"fxroute:{route_id}:egress-local", "receiver": receiver_did,
                "payer": payer_did[:255], "amount": number, "sent": None, "sent_ccy": None, "rate": None, "teg": None,
                "note": (note or "")[:512] or None})
            await db.commit()
    except Exception as e:  # noqa: BLE001  the payment is then listed as one through the exchange
        logger.warning("[fx-arrivals] the payer of route %s could not be written down: %s", route_id, type(e).__name__)
