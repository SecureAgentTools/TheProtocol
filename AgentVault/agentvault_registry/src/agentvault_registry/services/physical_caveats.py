"""V0683 83-PH: the physical caveats of a permit (an att_ capability token, agent_delegation).

The envelope a machine works in lives on the permit, beside the economic caveats it already carries (budget, max per
transaction, uses, lifetime, counterparties). Five new axes:

- allowed_topics: the topics the machine's proxy may publish work on (it checks before it publishes);
- certified_weights_sha256: the model the work may be sent to (the proxy refuses to dispatch to a machine reporting
  another hash, and a milestone whose evidence names another hash is flagged at its release, services/physical_weights);
- zone_ids, max_speed_mps, max_force_n: DECLARED. They are carried to the machine's controller with each order and
  enforced by the machine's own safety functions; the proxy checks only that an order stays inside the zone list.
  Nothing here enforces a speed or a force, and every surface says so.

Attenuation as for every caveat (agent_delegation.caveats_subset_ok): a child's topics and zones a subset of its
parent's, its limits no higher, its weights hash equal. A permit that carries any of the five names a machine: its
revocation asks that machine to park where its owner chose it (services/safe_park).
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

LIST_AXES = ("allowed_topics", "zone_ids")
LIMIT_AXES = ("max_speed_mps", "max_force_n")
WEIGHTS = "certified_weights_sha256"
AXES = LIST_AXES + LIMIT_AXES + (WEIGHTS,)
MAX_ITEMS = 64
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_TOPIC = re.compile(r"^[A-Za-z0-9_./{}:-]{1,200}$")
_ZONE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
_LIMIT_MAX = Decimal("1000000")


class CaveatError(ValueError):
    """A physical caveat that is not what the contract says (the route answers 422 with the sentence)."""


def _limit(name: str, v: Any) -> str:
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        raise CaveatError(f"{name}: a number") from None
    if not d.is_finite() or d <= 0 or d > _LIMIT_MAX:
        raise CaveatError(f"{name}: a number above 0 and at most {_LIMIT_MAX}")
    return format(d.normalize(), "f")


def normalized(c: Dict[str, Any]) -> Dict[str, Any]:
    """The physical caveats a request named, checked and in one spelling (absent axes stay absent). A topic is a name
    with no MQTT wildcard (`#`, `+`): a permit names the topics it allows, never a pattern of them."""
    out: Dict[str, Any] = {}
    for name in LIST_AXES:
        v = c.get(name)
        if v is None:
            continue
        if not isinstance(v, list) or not v or len(v) > MAX_ITEMS:
            raise CaveatError(f"{name}: a list of 1 to {MAX_ITEMS} names")
        rule = _TOPIC if name == "allowed_topics" else _ZONE
        for item in v:
            if not isinstance(item, str) or not rule.match(item):
                raise CaveatError(f"{name}: each a name of the allowed characters (no wildcard), at most "
                                  f"{200 if name == 'allowed_topics' else 64} characters")
        out[name] = sorted(set(v))
    for name in LIMIT_AXES:
        if c.get(name) is not None:
            out[name] = _limit(name, c[name])
    w = c.get(WEIGHTS)
    if w is not None:
        if not isinstance(w, str) or not _HEX64.match(w.lower()):
            raise CaveatError(f"{WEIGHTS}: 64 hex characters (a SHA-256)")
        out[WEIGHTS] = w.lower()
    return out


def names_a_machine(caveats: Dict[str, Any]) -> bool:
    return any(caveats.get(a) not in (None, [], "") for a in AXES)


def subset_ok(child: Dict[str, Any], parent: Dict[str, Any]) -> Tuple[bool, Optional[str]]:
    """A child permit stays inside its parent's envelope: topics and zones a subset (a parent that names none leaves
    the axis open), limits no higher (a bounded parent forces a bound), the weights hash equal (a parent that names one
    forces the same one)."""
    for name in LIST_AXES:
        pv = parent.get(name)
        if pv:
            cv = child.get(name) or []
            if not cv or not set(cv).issubset(set(pv)):
                return False, f"{name}_exceed_parent"
    for name in LIMIT_AXES:
        pv = parent.get(name)
        if pv is not None:
            cv = child.get(name)
            if cv is None or Decimal(str(cv)) > Decimal(str(pv)):
                return False, f"{name}_exceeds_parent"
    pw = parent.get(WEIGHTS)
    if pw and child.get(WEIGHTS) != pw:
        return False, f"{WEIGHTS}_differs_from_parent"
    return True, None


def envelope(caveats: Dict[str, Any]) -> Dict[str, Any]:
    """The physical part of a permit's caveats, as a proxy reads it."""
    return {a: caveats[a] for a in AXES if caveats.get(a) not in (None, [], "")}


def describe(caveats: Dict[str, Any]) -> List[str]:
    """One line per declared limit, worded as what it is: the machine's to enforce."""
    lines = []
    for name, unit in (("max_speed_mps", "m/s"), ("max_force_n", "N")):
        if caveats.get(name) is not None:
            lines.append(f"{name}: {caveats[name]} {unit}, declared: enforced by the machine's own safety functions")
    if caveats.get("zone_ids"):
        lines.append("zone_ids: declared; the proxy checks only that an order stays inside the list")
    return lines
