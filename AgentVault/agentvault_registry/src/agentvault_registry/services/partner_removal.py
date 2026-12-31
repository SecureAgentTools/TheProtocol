"""V0691 90-SM numbers 20 and 21: what one registry's decision to take a partner off means for the others.

A network decides about a partner for itself and its own operators, an operator for itself alone. An operator writes into
its parent's event store, where its events look like the parent's own, so the three removal events (a quarantine, a
deactivation, a licence suspension) carry `decided_by`: "network", or the deciding operator's DID. A peer's copy counts
here only as a network's word about one of its OWN operators: the row this registry holds under that name has the
sender's trust domain and is no network's own row. A network's word about anybody else changes nothing here, neither out
nor in (the ledger's list decides about payments coming in too).
"""
from __future__ import annotations

import logging
import os
from typing import Any, Dict

from sqlalchemy import select

logger = logging.getLogger(__name__)

REMOVAL_EVENTS = frozenset({"RegistryQuarantined", "PeerRegistryDeactivated", "FederationLicenseSuspended"})
NETWORK = "network"


def _operator() -> str:
    """This registry's operator DID, "" on a network's own registry."""
    return (os.getenv("OPERATOR_DID") or "").strip()


def stamped(event_type: str, data: Any) -> Any:
    """A removal's data with who decided it; asked by the one emitter every route sends with."""
    if event_type not in REMOVAL_EVENTS or not isinstance(data, dict) or data.get("decided_by"):
        return data
    return {**data, "decided_by": _operator() or NETWORK}


async def counts_here(event_data: Dict[str, Any], *, reactor: str) -> bool:
    """Whether the removal this event tells takes the partner off here; one line says why when it does not. An event
    without `decided_by` (an older release) is judged as a network's. Rows that cannot be read raise, so the handler's run
    counts as failed and is made again."""
    from .federation_licence import normalize_trust_domain
    decider = str(event_data.get("decided_by") or NETWORK)
    sender = normalize_trust_domain(event_data.get("_foreign_frame_id"))
    if decider != NETWORK:
        why = "" if decider == _operator() else "an operator's decision counts for itself alone"
    elif sender:
        why = await _against_the_rows(str(event_data.get("teg_id") or ""), sender)
    else:
        why = ""
    if not why:
        return True
    logger.info("[Reactor:%s] the removal of %s decided by %s changes nothing here: %s", reactor,
                event_data.get("teg_id"), sender or decider, why)
    return False


async def _against_the_rows(teg_id: str, sender: str) -> str:
    """Why a peer's word about `teg_id` is not about an operator of the sender's own, or "" when it is."""
    from .. import database, models
    from ..background_tasks.reactor_helpers import partner_note_key
    from ..crud.crud_peer_registry import _partner_key
    from .federation_license_gate import network_of
    from .federation_licence import normalize_trust_domain
    key = partner_note_key(teg_id)
    async with database.AsyncSessionLocal() as db:
        rows = [r for r in (await db.execute(select(models.PeerRegistry))).scalars().all() if key and _partner_key(r.name) == key]
        if not rows:
            return "no row of that name here"
        for row in rows:
            if await network_of(db, row):
                return "the row of that name is a network's own"
    if not any(normalize_trust_domain(r.trust_domain) == sender for r in rows):
        return "the row of that name is not of the sender's network"
    return ""
