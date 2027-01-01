"""Which relation two registries have, read from their PUBLIC CARDS and never from a setting (87-TS, section 2 of the order).

A registry card names the network it belongs to: `federation.licence.network` is the trust domain of the network's root (a frame's own
domain when it is the root, `licence.state` genesis). Two registries whose cards name the same root are two frames of ONE network; two
different roots are TWO networks. A treaty is read from the card's licence: `treaties[]` (the signed treaty between the roots, each with
its partner root and state) and `partner_opt_ins[]` (the opt-in this network gave to the partner root).
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

ONE_NETWORK, TWO_NETWORKS, UNKNOWN = "one_network", "two_networks", "unknown"


def _norm(td: Any) -> str:
    return str(td or "").strip().lower().removeprefix("spiffe://").strip("/")


def licence_of(card: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    fed = (card or {}).get("federation")
    lic = fed.get("licence") if isinstance(fed, dict) else None
    return lic if isinstance(lic, dict) else {}


def trust_domain_of(card: Optional[Dict[str, Any]]) -> str:
    ident = (card or {}).get("identity")
    return _norm(ident.get("trust_domain")) if isinstance(ident, dict) else ""


def root_of(card: Optional[Dict[str, Any]]) -> str:
    """The trust domain of the network root this registry's card names ('' when the card names none)."""
    return _norm(licence_of(card).get("network"))


def under_a_test_root(card: Optional[Dict[str, Any]], test_roots: List[str]) -> bool:
    """Whether this one card names a test root: what can still be asked about a pair while the other side is off."""
    root = root_of(card)
    return bool(root) and root in {_norm(r) for r in test_roots if _norm(r)}


def relation(card_a: Optional[Dict[str, Any]], card_b: Optional[Dict[str, Any]]) -> Tuple[str, str]:
    """(relation, the sentence that says what was read)."""
    ra, rb = root_of(card_a), root_of(card_b)
    if not ra or not rb:
        side = "the first" if not ra else "the second"
        return UNKNOWN, f"the card of {side} registry names no network root (federation.licence.network), so the relation is not known"
    if ra == rb:
        return ONE_NETWORK, f"both cards name the root {ra}: two frames of one network"
    return TWO_NETWORKS, f"the cards name two roots, {ra} and {rb}: two networks"


def treaty_states(card: Optional[Dict[str, Any]], partner_root: str) -> List[str]:
    """The states this card's licence gives to the treaty with `partner_root` (newest last, as the card lists them)."""
    p = _norm(partner_root)
    return [str(t.get("state") or "") for t in (licence_of(card).get("treaties") or [])
            if isinstance(t, dict) and _norm(t.get("partner_root")) == p]


def opt_in_state(card: Optional[Dict[str, Any]], partner_root: str) -> str:
    p = _norm(partner_root)
    rows = [o for o in (licence_of(card).get("partner_opt_ins") or []) if isinstance(o, dict) and _norm(o.get("partner_root")) == p]
    return str(rows[-1].get("state") or "") if rows else ""


def treaty_between(card_a: Optional[Dict[str, Any]], card_b: Optional[Dict[str, Any]]) -> Tuple[str, str]:
    """('active' or what else, why): the treaty of the two networks as BOTH cards read it. Active only when each side's card holds an
    active treaty with the other's root and an active opt-in."""
    ra, rb = root_of(card_a), root_of(card_b)
    if not ra or not rb or ra == rb:
        return "none", "the two cards do not name two different roots"
    ta, tb = treaty_states(card_a, rb), treaty_states(card_b, ra)
    oa, ob = opt_in_state(card_a, rb), opt_in_state(card_b, ra)
    if "active" in ta and "active" in tb and oa == "active" and ob == "active":
        return "active", f"the cards of {ra} and {rb} both hold an active treaty and an active opt-in"
    read = f"{ra}: treaties {ta or 'none'}, opt-in {oa or 'none'}; {rb}: treaties {tb or 'none'}, opt-in {ob or 'none'}"
    return "not_active", f"no active treaty on both cards ({read})"


def treaty_with_test_root(card: Optional[Dict[str, Any]], test_roots: List[str]) -> Tuple[bool, str]:
    """Is this registry's own card holding an active treaty with a root this console names as a test root (the order: the flow is offered
    only there)? (offered, why)."""
    roots = {_norm(r) for r in test_roots if _norm(r)}
    if not roots:
        return False, "this console names no test root (MCP_TESTER_TEST_GENESIS), so no treaty suite is offered"
    own = root_of(card)
    if not own:
        return False, "its card names no network root"
    for t in licence_of(card).get("treaties") or []:
        if isinstance(t, dict) and str(t.get("state") or "") == "active" and _norm(t.get("partner_root")) in roots:
            return True, f"its network {own} holds an active treaty with the test root {_norm(t.get('partner_root'))}"
    return False, f"its network {own} holds no active treaty with a test root ({', '.join(sorted(roots))})"


def offered(card_a: Optional[Dict[str, Any]], card_b: Optional[Dict[str, Any]], test_roots: List[str], ended: bool = False) -> Tuple[bool, str]:
    """May the treaty suite run between these two registries? Only between two networks (two roots), both roots named as test roots by
    this console (so never on production), holding an active treaty with each other: (offered, why not). `ended`: the life run's phase after
    the treaty was ended: the same two networks and test roots, and the treaty is NOT required to be active (the run says what the cards read)."""
    rel, why = relation(card_a, card_b)
    if rel != TWO_NETWORKS:
        return False, f"not offered: {why}"
    roots = {_norm(r) for r in test_roots if _norm(r)}
    named = [(_norm(root_of(c))) for c in (card_a, card_b)]
    missing = [r for r in named if r not in roots]
    if missing:
        return False, (f"not offered: this console names {', '.join(sorted(roots)) or 'no test root'} as test roots (MCP_TESTER_TEST_GENESIS) and "
                       f"{', '.join(missing)} is not one of them")
    state, tw = treaty_between(card_a, card_b)
    if ended:
        return True, f"after the end, the cards read: {tw}"
    if state != "active":
        return False, f"not offered: {tw}"
    return True, tw


def operator_of(card_a: Optional[Dict[str, Any]], card_b: Optional[Dict[str, Any]], test_roots: List[str]) -> Tuple[bool, str]:
    """Is B a test network's own operator of A (90-SL, the operator's evening)? Both cards name one root, a test root of this console (so never
    production); B runs in A's trust domain under a name of its own; A's public address is that trust domain (the network's own registry, an
    operator lives under an address of its own). (yes, what was read)."""
    rel, why = relation(card_a, card_b)
    if rel != ONE_NETWORK:
        return False, f"not one network: {why}"
    root = root_of(card_a)
    if root not in {_norm(r) for r in test_roots if _norm(r)}:
        return False, f"the root {root} is not a test root of this console (MCP_TESTER_TEST_GENESIS)"
    td_a, td_b = trust_domain_of(card_a), trust_domain_of(card_b)
    ident_a = (card_a or {}).get("identity") if isinstance((card_a or {}).get("identity"), dict) else {}
    ident_b = (card_b or {}).get("identity") if isinstance((card_b or {}).get("identity"), dict) else {}
    name_a, name_b = str(ident_a.get("registry_name") or ""), str(ident_b.get("registry_name") or "")
    if not td_a or td_a != td_b:
        return False, f"the second registry runs in {td_b or 'no trust domain'}, not in the first's {td_a or 'none'}: it is not its operator"
    if not name_b or name_a == name_b:
        return False, "the two cards name one registry"
    host_a = (urlparse(str(ident_a.get("public_url") or "")).hostname or "").lower()
    if host_a != td_a:
        return False, f"the first registry's address {host_a or 'none'} is not its trust domain {td_a}: it is not the network's own registry"
    return True, f"{name_b} runs in {td_a}, the trust domain of {name_a}, under the test root {root}"
