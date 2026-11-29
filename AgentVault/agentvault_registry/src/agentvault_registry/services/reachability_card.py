"""V0677 77-HB5 (DESIGN_2026-11-25_AGENT_REACHABILITY.md, core line 7): other registries read what the home signs.

An agent's reachability reading (77-HB3: reachable, quiet, not reachable or unknown, never a cause) is a fact only its
HOME registry can state: the home holds the two stamps (when it last called us, when we last reached it). It rides the
agent's card as a home extension, exactly as the bond, the enforcement state, the listing state and the organization
do (services/home_extensions.py):

  * DERIVED at every point a native card is served (the federation export, the signed well-known card, the single and
    batch card reads), from this registry's reading, never persisted into card_data;
  * STRIPPED from owner content (HOME_EXTENSION_URIS), so an owner cannot write a reading the home never made;
  * carried by a MIRROR as its home served it, and never derived there: a peer shows what the home signed and never
    its own guess (the peer has no stamps for a foreign agent, and its probing worker never probes a mirror);
  * the card is TOUCHED when the reading changes (`on_reading_changed`, called by 77-HB3 at its change point), so a
    peer's incremental pull re-fetches it.

What travels is the reading's state and the time it took that state (`since`), never an age: an age would change the
card, its ETag and its signature on every serve, and a mirror would read it stale the moment it arrived. A reader
computes the age from `since`.

The reading itself is 77-HB3's (services/agent_reachability.py), imported directly: a build without it fails the
boot-import gate (the card routers import services/home_extensions at boot, which imports this module) instead of
shipping cards with no block. Its contract, as this module calls it:

    async def card_states(db, dids) -> Dict[did, {"state": <one of READING_STATES>, "since": <ISO 8601 or None>}]

for the native agents among `dids` (a DID with no reading is left out). The words are the reading's own
(agent_reachability.READING_STATES), defined once.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, Optional, Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from .agent_reachability import READING_STATES, card_states as _reading_card_states   # 77-HB3: its words, and the reading

logger = logging.getLogger(__name__)

REACHABILITY_EXTENSION_URI = "https://theprotocol.cloud/extensions/v1/reachability"


def registry_display_name() -> str:
    try:
        from agentvault_registry.services.reputation_bond import registry_display_name as _rdn
        return _rdn()
    except Exception:  # noqa: BLE001
        return "registry"


def _clean(state: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """A state the card may carry: a known word and a time (or none). Anything else is not stated (never guessed)."""
    if not isinstance(state, dict):
        return None
    word = str(state.get("state") or "").strip().lower()
    if word not in READING_STATES:
        return None
    since = state.get("since")
    return {"state": word, "since": since if isinstance(since, str) and since else None}


def extension_entry(state: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "uri": REACHABILITY_EXTENSION_URI,
        "required": False,
        "description": "Reachability reading stated by the agent's home registry",
        "params": {
            "version": 1,
            "state": state["state"],
            "since": state.get("since"),
            "registry": state.get("registry") or registry_display_name(),
        },
    }


def inject_extension(card: Dict[str, Any], state: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Derive-time: drop any stale reachability block, add the home's current one when it has a reading."""
    if not isinstance(card, dict):
        return card
    exts = [e for e in (card.get("extensions") or [])
            if not (isinstance(e, dict) and e.get("uri") == REACHABILITY_EXTENSION_URI)]
    st = _clean(state)
    if st is not None:
        exts.append(extension_entry({**st, "registry": (state or {}).get("registry")}))
    if exts:
        card["extensions"] = exts
    elif "extensions" in card:
        card["extensions"] = []
    return card


def _as_dict(card_data: Any) -> Dict[str, Any]:
    if isinstance(card_data, dict):
        return card_data
    if isinstance(card_data, (str, bytes)):
        try:
            v = json.loads(card_data)
            return v if isinstance(v, dict) else {}
        except (ValueError, TypeError):
            return {}
    return {}


def extension_from_card(card_data: Any) -> Optional[Dict[str, Any]]:
    """The home's reading as a card carries it, or None. Read from a MIRROR: what the home signed, never recomputed."""
    for ext in (_as_dict(card_data).get("extensions") or []):
        if isinstance(ext, dict) and ext.get("uri") == REACHABILITY_EXTENSION_URI:
            p = ext.get("params") or {}
            st = _clean(p) if isinstance(p, dict) else None
            if st is None:
                return None
            return {**st, "registry": p.get("registry")}
    return None


async def _reading_states(db: AsyncSession, dids: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    """77-HB3's reading for these native agents (see the module docstring for the contract): the one adapter."""
    return await _reading_card_states(db, list(dids))


async def card_states(db: AsyncSession, dids: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    """Batch, for the export and the card reads: this registry's reading for its own agents, ready to inject."""
    ids = sorted({d for d in dids if d})
    if not ids:
        return {}
    reg = registry_display_name()
    out = {}
    for did, st in (await _reading_states(db, ids)).items():
        c = _clean(st)
        if c is not None:
            out[did] = {**c, "registry": reg}
    return out


async def card_state(db: AsyncSession, did: str) -> Optional[Dict[str, Any]]:
    return (await card_states(db, [did])).get(did)


async def on_reading_changed(db: AsyncSession, did: str) -> int:
    """77-HB3's change point calls this in its own transaction: the native card moves, so every peer's incremental
    pull re-fetches it and its mirror carries the new reading. The same touch the enforcement state uses."""
    from agentvault_registry.services.enforcement_propagation import touch_native_card_no_commit
    return await touch_native_card_no_commit(db, did)


__all__ = ["REACHABILITY_EXTENSION_URI", "READING_STATES", "extension_entry", "inject_extension",
           "extension_from_card", "card_states", "card_state", "on_reading_changed"]
