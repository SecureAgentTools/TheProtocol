"""V0689 89-AH: what a registry holds that the agent-home rule would read wrong once it refuses. A listing that writes nothing.

While AGENT_HOME_MODE is shadow, a card can be stored with the sender's word as its origin, and `enforce` then keeps what is stored.
Listed are the cards the rule places nowhere, at a family only, or at another registry than the one the card says it comes from. Cards
that another family passed on and that are placed at their own are one count: they are stored as they should be read.
Run this inside each registry before the switch:

    python -m agentvault_registry.services.agent_home_stored_origins

Its transaction is READ ONLY, and it prints DIDs, card ids, registry identities and row names only. Exit 0: nothing to settle.
Exit 1: something is listed.
"""
from __future__ import annotations

import asyncio
import sys
from typing import Any, Dict, List

from sqlalchemy import select, text

from agentvault_registry.services import agent_home as _home

PLACED_NOWHERE = "placed_nowhere"                  # the rule reads no home from the card
FAMILY_ONLY = "at_a_family_only"                   # no peer row answers to the origin: the family is known, the registry is not
ANOTHER_REGISTRY = "not_where_the_card_says"       # placed at a registry that does not answer to the card's origin_registry_name
WHYS = (PLACED_NOWHERE, FAMILY_ONLY, ANOTHER_REGISTRY)


def _why(meta: Dict[str, Any], did: Any, rows: List[Any]) -> str:
    """What is wrong with where the rule places this card, or '' when nothing is."""
    from agentvault_registry.services.peer_identity import answers_to_name
    home = _home.home_from_card(meta, did, rows)
    if home is None:
        return PLACED_NOWHERE
    if home.kind != "row" or home.row is None:
        return FAMILY_ONLY
    named = meta.get("origin_registry_name")
    if named and not any(answers_to_name(r, named) for r in (home.row, _home.canon(rows, home.row))):
        return ANOTHER_REGISTRY
    return ""


async def reading(db: Any) -> Dict[str, Any]:
    """The listing as data."""
    from agentvault_registry.models import AgentCard, PeerRegistry
    await db.execute(text("SET TRANSACTION READ ONLY"))
    rows = list((await db.execute(select(PeerRegistry))).scalars().all())
    cards = (await db.execute(select(AgentCard.id, AgentCard.agent_did, AgentCard.card_data).order_by(AgentCard.id))).all()
    checked, passed_on, found = 0, 0, []  # type: int, int, List[Dict[str, Any]]
    for card_id, did, data in cards:
        meta = data.get("federation_metadata") if isinstance(data, dict) else None
        if not isinstance(meta, dict) or not (meta.get("first_synced_from") or meta.get("source_registry")):
            continue        # no origin recorded: a card made here
        checked += 1
        why = _why(meta, did, rows)
        if why:
            found.append({"card": str(card_id), "did": did, "why": why,
                          **{k: str(meta.get(k) or "") for k in (*_home.ORIGIN_KEYS, "origin_registry_name")}})
            continue
        issuer = _home.did_issuer(did)
        if issuer and {_home.source_trust_domain(meta.get(k)) for k in _home.ORIGIN_KEYS} - {"", issuer}:
            passed_on += 1
    old_type = sorted(str(r.name) for r in rows if str(r.peer_type or "").lower() == "direct_peer")
    return {"cards_with_an_origin": checked, "passed_on_and_placed": passed_on, "findings": found, "rows_typed_direct_peer": old_type}


def lines(result: Dict[str, Any]) -> List[str]:
    found = result["findings"]
    out = [f"cards with a recorded origin: {result['cards_with_an_origin']}"]
    out += [f"{why}: {sum(1 for f in found if f['why'] == why)}" for why in WHYS]
    out.append(f"passed on by another family and placed at their own: {result['passed_on_and_placed']}")
    old_type = result["rows_typed_direct_peer"]
    out.append(f"peer rows still typed direct_peer: {len(old_type)}" + (f" ({', '.join(old_type)})" if old_type else ""))
    out += [f"{f['why']} card={f['card']} did={f['did']} first_synced_from={f['first_synced_from']} source_registry={f['source_registry']} "
            f"origin_registry_name={f['origin_registry_name']}" for f in found]
    return out


async def _run() -> int:
    from agentvault_registry.database import get_db_context
    async with get_db_context() as db:
        result = await reading(db)
    print("\n".join(lines(result)))
    return 1 if result["findings"] or result["rows_typed_direct_peer"] else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_run()))
