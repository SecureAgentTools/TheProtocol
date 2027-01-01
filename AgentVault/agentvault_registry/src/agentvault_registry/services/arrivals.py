"""V0691 91-AR section 3 (91-WP): who paid, for a payment from another registry.

The ledger says what its record of the arrival holds: the payer, the certificate it saw, the sending ledger's name and the note.
This says which registry that was, in the words of this registry's own peer rows, and which order or contract the note names. A read
that fails leaves the names out, never the payment: each read has its own savepoint, so the caller's transaction stays usable.
"""
from __future__ import annotations

import logging
import os
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence

from sqlalchemy import text

from . import fx_arrivals, peer_identity
from .agent_home import did_issuer
from .federation_licence import local_trust_domain

logger = logging.getLogger(__name__)

_IDENTITY = re.compile(r"^spiffe://([^/]+)/(?:operator/([^/]+)/[^/]+|service/teg-layer)$", re.IGNORECASE)
# the notes the registries write on an order's and a contract part's payment (routers/guild.py, services/contract_settlement.py)
_ORDER = re.compile(r"^guildref:(gwo_[0-9a-f]{12,40}):xf$")
_PART = re.compile(r"^ctrref:(ctr_[0-9a-f]{12,40}):m(\d{1,3}):xf(?::|$)")


def _known(value: Any) -> Optional[str]:
    said = str(value or "").strip()
    return said if said and said.lower() != "unknown" else None


def registry_of(rows: List[Any], record: Mapping[str, Any], *, local_td: str, operator: bool) -> Optional[str]:
    """The shown name of the registry a payment came from: this registry's row for it, else the trust domain; None where the record
    does not say ("another registry"). Never a ledger's own name."""
    payer = _known(record.get("payer"))
    seen = _IDENTITY.match(str(record.get("source_identity") or "").strip())
    teg = str(record.get("source_teg_id") or "").strip().lower()
    if seen:
        td, name, itself = seen.group(1).lower(), seen.group(2), seen.group(2) is None
    else:      # an older record: the domain is the payer's DID's, the ledger's name says which operator of it
        td = did_issuer(payer) if payer else ""
        name = teg[4:] if teg.startswith("teg-") and teg != "teg-layer" else None
        itself = teg == "teg-layer"
        # a payer "unknown": an operator of our own network is still named; on an operator, "teg-layer" is its network's registry
        if not td and (name or (itself and operator)):
            td = local_td
    if not td:
        return None
    if name:
        row = peer_identity.peer_named_among(rows, td, name)
    else:
        row = peer_identity.frame_row_among(rows, td) if itself else None
    return str(row.name) if row is not None else td


def work_of(note: Any) -> Optional[Dict[str, Any]]:
    """The order or the contract part a payment's note names, or None. The note is the payer's own word."""
    said = str(note or "")
    order = _ORDER.match(said)
    if order:
        return {"kind": "order", "id": order.group(1), "seq": None}
    part = _PART.match(said)
    return {"kind": "contract", "id": part.group(1), "seq": int(part.group(2))} if part else None


async def _held_here(db: Any, works: Sequence[Mapping[str, Any]]) -> set:
    """Which of these orders and contracts this registry has: only those get a link."""
    held: set = set()
    for kind, table in (("order", "guild_work_orders"), ("contract", "contracts")):
        ids = sorted({w["id"] for w in works if w["kind"] == kind})
        if ids:
            found = await db.execute(text(f"SELECT id FROM {table} WHERE id = ANY(:ids)"), {"ids": ids})  # noqa: S608 (fixed names)
            held |= set(found.scalars().all())
    return held


async def shown(db: Any, records: Sequence[Optional[Mapping[str, Any]]]) -> List[Optional[Dict[str, Any]]]:
    """One answer per record of a page (None stays None): {payer, registry, note, work}. The peer rows are read once."""
    if not any(records):
        return [None for _ in records]
    rows: List[Any] = []
    try:
        async with db.begin_nested():
            rows = await peer_identity.peer_rows(db)
    except Exception as e:  # noqa: BLE001  names are missing then, the payments are not
        logger.warning("[arrivals] the peer rows could not be read: %s", type(e).__name__)
    local_td, operator = local_trust_domain(), bool((os.getenv("OPERATOR_DID") or "").strip())
    out: List[Optional[Dict[str, Any]]] = []
    for record in records:
        if not record:
            out.append(None)
            continue
        out.append({"payer": _known(record.get("payer")), "note": record.get("note") or None, "work": work_of(record.get("note")),
                    "registry": registry_of(rows, record, local_td=local_td, operator=operator)})
    works = [a["work"] for a in out if a and a["work"]]
    if works:
        try:
            async with db.begin_nested():
                held = await _held_here(db, works)
        except Exception as e:  # noqa: BLE001  no link then
            logger.warning("[arrivals] whether the orders and contracts are here could not be read: %s", type(e).__name__)
            held = set()
        for a in out:
            if a and a["work"]:
                a["work"] = {**a["work"], "here": a["work"]["id"] in held}
    return out


async def of_rows(db: Any, rows: Sequence[Mapping[str, Any]]) -> List[Optional[Dict[str, Any]]]:
    """One answer per row of a ledger page, None for a row that did not arrive from elsewhere. A payment from another
    registry carries its record in the ledger; one through the currency exchange (V0692 92-FX) does not, so what
    services/fx_arrivals has filed about it stands in its place, with `via: "exchange"` and what was sent."""
    exchanged = await fx_arrivals.records(db, rows)
    answers = await shown(db, [row.get("arrival") if through is None else through or None
                               for row, through in zip(rows, exchanged)])
    for i, through in enumerate(exchanged):
        if through is not None:
            said = answers[i] or {"payer": None, "registry": None, "note": None, "work": None}
            answers[i] = {**said, "via": "exchange", "sent_amount": through.get("sent_amount"),
                          "sent_currency": through.get("sent_currency"), "rate": through.get("rate")}
    return answers
