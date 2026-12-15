"""The card extensions only a card's HOME registry may state (§TWOAGENT #10, 2026-09-23; the organization, V0657 (b)).

The reputation bond (§REPBOND), the enforcement state (§ENFPROP) and the listing state (§LISTPROP) are each derived from
this registry's own rows at the moment a card is served (`inject_extension` in their modules), and a MIRROR keeps the copy
its home served: that copy is how the fact crosses frames. What had no rule was the NATIVE card, in both directions:

  * its stored card_data is owner content (the create and update routes, the pull-sync of the agent's own well-known
    card, a CI/CD restore, an import), and nothing kept a home extension out of it, so an owner could write a bond block
    this registry never granted;
  * the card reads served stored card_data and derived nothing, so the federated Directory, which indexes exactly the
    single-card read, recorded every native card as unbonded and unenforced whatever this registry held.

Two halves, one list of URIs:

  strip_home_extensions(card_data)             every owner-content write path, before it persists
  derive_for_read / derive_for_read_batch      every read that serves a native card's card_data: the same three calls the
                                               card-export and the federation export make, in the same order, so every
                                               read of a native card states the same thing

A mirror is never touched by either half.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from . import enforcement_propagation as _ep
from . import listing_propagation as _lp
from . import org_mark as _om
from . import reachability_card as _rc
from . import reputation_bond as _rb
from . import declared_links as _dl          # V0677 77-R5: the declared links of the agent's owner and organization

logger = logging.getLogger(__name__)

HOME_EXTENSION_URIS = frozenset({
    _rb.BOND_EXTENSION_URI,
    _ep.ENFORCEMENT_EXTENSION_URI,
    _lp.LISTING_EXTENSION_URI,
    _om.ORG_EXTENSION_URI,           # V0657 (b): the agent's organization, only its home states it
    _rc.REACHABILITY_EXTENSION_URI,  # V0677 77-HB5: the reachability reading, only its home holds the stamps
    _dl.EXTENSION_URI,               # V0677 77-R5: the declared links of its owner and its organization, both homes confirmed
})


def is_native(card_data: Any) -> bool:
    """A card is native unless it names where it was mirrored FROM — by either key.

    ⚠ IT USED TO READ ONLY `source_registry`, while agent_cards.py asked
    `not (fm.get("source_registry") or fm.get("first_synced_from"))` inline, twice. One rule, three copies, two
    meanings — and the narrow one was the rule that owner checks could have leaned on. The federated insert stamps
    BOTH keys, so widening this only ever classifies MORE cards as mirrors, never fewer.
    """
    if not isinstance(card_data, dict):
        return False
    fm = card_data.get("federation_metadata")
    if not isinstance(fm, dict):
        return True
    return not (fm.get("source_registry") or fm.get("first_synced_from"))


# The two keys is_native reads: a card is a mirror when federation_metadata names either one.
MIRROR_CLAIM_KEYS = ("source_registry", "first_synced_from")


def keep_home_claims(card_data: Any, stored: Any = None) -> Any:
    """Owner content never says where a card was mirrored from; the registry alone does, when it ingests one.

    `is_native` reads `federation_metadata.source_registry` and `first_synced_from`, and the card model, the canonicalizer and
    `strip_home_extensions` all let an owner's `federation_metadata` through. A native card that carried either key was
    classed a mirror: its owner's own account deletion left it whole (the erasure spares mirrors), the card routes refused
    the owner's later edits, and the home extensions were served as the owner wrote them. So every owner-content write path
    calls this beside `strip_home_extensions`.

    `stored` is the card as it is held now (None for a new card):
      * the stored card is native: both keys are dropped from the written `federation_metadata`, the rest of it is kept;
      * the stored card carries a claim (a mirror a write path should not reach, the routes refuse it): its whole stored
        `federation_metadata` stays, as the pull-sync keeps the registry-owned fields, so a write cannot turn a mirror native.

    Returns a NEW dict when something changed and the same object otherwise."""
    if not isinstance(card_data, dict):
        return card_data
    stored_fm = stored.get("federation_metadata") if isinstance(stored, dict) else None
    if isinstance(stored_fm, dict) and any(stored_fm.get(k) for k in MIRROR_CLAIM_KEYS):
        return card_data if card_data.get("federation_metadata") == stored_fm else {**card_data, "federation_metadata": stored_fm}
    fm = card_data.get("federation_metadata")
    if not isinstance(fm, dict) or not any(k in fm for k in MIRROR_CLAIM_KEYS):
        return card_data
    return {**card_data, "federation_metadata": {k: v for k, v in fm.items() if k not in MIRROR_CLAIM_KEYS}}


def strip_home_extensions(card_data: Any) -> Any:
    """Owner content never carries a home extension: drop the three from the top-level `extensions`.

    Returns a NEW dict when something was dropped and the same object otherwise, so an unaffected card is persisted
    byte for byte as it came. Every other extension (the payment extension, the owner's own) is kept in order."""
    if not isinstance(card_data, dict):
        return card_data
    exts = card_data.get("extensions")
    if not isinstance(exts, list):
        return card_data
    kept = [e for e in exts if not (isinstance(e, dict) and e.get("uri") in HOME_EXTENSION_URIS)]
    if len(kept) == len(exts):
        return card_data
    return {**card_data, "extensions": kept}


def _derived(card_data: Dict[str, Any], did: Optional[str], bond: Optional[Dict[str, Any]],
             enforcement: Optional[Dict[str, Any]], listing: Optional[Dict[str, Any]],
             org: Optional[Dict[str, Any]] = None, reach: Optional[Dict[str, Any]] = None,
             links: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    out = dict(strip_home_extensions(card_data))
    if not did:
        return out                      # no agent to state anything about: the owner's copies are dropped, nothing added
    out = _rb.inject_extension(out, bond)
    out = _ep.inject_extension(out, enforcement)
    out = _lp.inject_extension(out, listing)
    out = _om.inject_extension(out, org)
    out = _rc.inject_extension(out, reach)
    out = _dl.inject_extension(out, links)
    return out


async def derive_for_read(db: AsyncSession, card_data: Any, did: Optional[str]) -> Any:
    """The single-card read of a NATIVE card: stored card_data with the three stated from this registry's rows.

    A mirror (or anything that is not a dict) comes back untouched. If a state cannot be read the card is served with
    the owner's copies dropped and nothing added, and the failure is logged: a read never states a bond this registry
    did not vouch for, and never fails a card over a garnish."""
    if not is_native(card_data):
        return card_data
    if not did:
        return _derived(card_data, None, None, None, None)
    try:
        bond = await _rb.card_state(db, did)
        enforcement = await _ep.card_state(db, did)
        listing = await _lp.card_state(db, did)
        org = await _om.card_state(db, did)
        reach = await _rc.card_state(db, did)
        links = await _dl.card_state(db, did)               # V0677 77-R5: nothing is read while DECLARED_LINKS_ENABLED is off
    except Exception as e:  # noqa: BLE001
        logger.warning("[HOMEEXT] %s: the home extensions could not be read (%s); served without them", did, e)
        return _derived(card_data, None, None, None, None)
    return _derived(card_data, did, bond, enforcement, listing, org, reach, links)


async def derive_for_read_batch(db: AsyncSession, items: List[Dict[str, Any]], dids: Sequence[Optional[str]]) -> None:
    """The list twin, parallel to the flare batch: `items[i]["card_data"]` is replaced for every native card, with one
    query per extension for the whole page. `dids[i]` is the agent DID of `items[i]` (None for a card without one)."""
    if not items or len(items) != len(dids):
        return
    idxs = [i for i, it in enumerate(items) if is_native(it.get("card_data"))]
    if not idxs:
        return
    wanted = sorted({dids[i] for i in idxs if dids[i]})
    bonds: Dict[str, Dict[str, Any]] = {}
    enfs: Dict[str, Dict[str, Any]] = {}
    lsts: Dict[str, Dict[str, Any]] = {}
    orgs: Dict[str, Dict[str, Any]] = {}
    reaches: Dict[str, Dict[str, Any]] = {}
    dls: Dict[str, Dict[str, Any]] = {}
    failed = False
    if wanted:
        try:
            bonds = await _rb.card_states(db, wanted)
            enfs = await _ep.card_states(db, wanted)
            lsts = await _lp.card_states(db, wanted)
            orgs = await _om.card_states(db, wanted)
            reaches = await _rc.card_states(db, wanted)
            dls = await _dl.card_states(db, wanted)
        except Exception as e:  # noqa: BLE001
            failed = True
            logger.warning("[HOMEEXT] a page of %d native cards: the home extensions could not be read (%s); served without them",
                           len(wanted), e)
    for i in idxs:
        did = None if failed else dids[i]
        items[i]["card_data"] = _derived(items[i]["card_data"], did, bonds.get(did or ""), enfs.get(did or ""),
                                         lsts.get(did or ""), orgs.get(did or ""), reaches.get(did or ""),
                                         dls.get(did or ""))


__all__ = ["HOME_EXTENSION_URIS", "is_native", "strip_home_extensions", "derive_for_read", "derive_for_read_batch"]
