"""V0677 77-KH: what the registry hover card needs on each topology row, read from that registry's own signed card.

The hover card names a registry, its unit and who regulates it (DESIGN_2026-11-25_REGISTRY_CARD.md, the hover card). Until
77-KH the topology rows carried none of the three, so the console read "unknown". Each row now carries:

  display_name   the card's display name, from a card whose signature verified only (the manifest's rule,
                 core/federation_view.entry_from_card: the signature does not cover the display name)
  unit           the card's settlement currency code
  regulated_by   the regulatory certificates the card publishes (compliance.regulatory_certificates), each as the card
                 states it: the regulator's trust domain and the name this registry knows it by, the jurisdiction, the
                 domain, the end date and the demonstration mark; and whether THIS registry holds a passing verdict about
                 that regulator's licence. A certificate is the regulator's signed statement: verifying it is the
                 console's plate (services/registryCard/plate.ts), so every entry says `stated: true`.
  software_version  (V0685 85-LA3) the card's identity.software_version, as the card publishes it, from a card whose
                 signature verified only. The hover card showed "not published" for every registry nobody had clicked,
                 because the version reached the console only with a full card fetch; the card itself publishes it.

A card that is missing or whose signature did not verify yields no facts at all (None each), never a guess about another
registry. PURE: dicts in, dicts out (tests/test_topology_facts_v0677.py).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping, Optional

MAX_STATED = 8
MAX_VERSION_LEN = 64


def _s(v: Any) -> Optional[str]:
    return v.strip() if isinstance(v, str) and v.strip() else None


def software_version(card: Mapping[str, Any] | None, *, verified: bool = False) -> Optional[str]:
    """The software version a card publishes (identity.software_version), or None: no card, a card whose signature did
    not verify, a value that is not a short printable string. Never a guess about another registry."""
    if not verified or not isinstance(card, Mapping):
        return None
    ident = card.get("identity") if isinstance(card.get("identity"), Mapping) else {}
    v = _s(ident.get("software_version"))
    if not v or len(v) > MAX_VERSION_LEN or not v.isprintable():
        return None
    return v


def _td(v: Any) -> str:
    return (_s(v) or "").lower().removeprefix("spiffe://").strip("/")


def _when(v: Any) -> Optional[datetime]:
    s = _s(v)
    if not s:
        return None
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def stated_certificates(card: Mapping[str, Any] | None, *, regulators: Mapping[str, Mapping[str, Any]] | None = None,
                        now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """The regulatory certificates a card publishes, as it states them. `regulators`: trust domain -> {name, passing},
    what this registry knows about each regulator frame. A certificate that cannot be read, is not a regulatory
    certificate, or has ended is left out."""
    from .federation_licence import parse_jws
    from .regulatory_certificates import KIND
    comp = (card or {}).get("compliance") if isinstance((card or {}).get("compliance"), Mapping) else {}
    certs = comp.get("regulatory_certificates") if isinstance(comp.get("regulatory_certificates"), list) else []
    now = now or datetime.now(timezone.utc)
    known = regulators or {}
    out: List[Dict[str, Any]] = []
    for jws in certs[:MAX_STATED]:
        try:
            _h, p, _si, _sig = parse_jws(jws)
        except (ValueError, TypeError):
            continue
        if not isinstance(p, Mapping) or p.get("kind") != KIND:
            continue
        reg = p.get("regulator") if isinstance(p.get("regulator"), Mapping) else {}
        rtd = _td(reg.get("trust_domain"))
        ends = _when(p.get("expires_at"))
        if not rtd or ends is None or ends <= now:
            continue
        k = known.get(rtd) or {}
        out.append({
            "regulator_trust_domain": rtd,
            "regulator": _s(k.get("name")) or rtd,
            "jurisdiction": _s(p.get("jurisdiction")),
            "domain": _s(p.get("domain")),
            "expires_at": ends.isoformat(),
            "demonstration": p.get("demonstration") is True,
            # this registry's own verdict about the regulator's licence; None: it has no peer row for that regulator
            "regulator_licence_passing": (bool(k.get("passing")) if k else None),
            "stated": True,
        })
    return out


def card_facts(card: Mapping[str, Any] | None, *, name: str, base_url: Optional[str] = None, peer_type: Optional[str] = None,
               verified: bool = False, regulators: Mapping[str, Mapping[str, Any]] | None = None,
               now: Optional[datetime] = None) -> Dict[str, Any]:
    """{display_name, unit, regulated_by, software_version} for one topology row; all None unless the card is present and verified."""
    if not isinstance(card, Mapping) or not verified:
        return {"display_name": None, "unit": None, "regulated_by": None, "software_version": None}
    from ..core.federation_view import entry_from_card
    try:
        e = entry_from_card(card, name=name, base_url=base_url, peer_type=peer_type, verified=True)
        return {
            "display_name": e.get("display_name"),
            "unit": e.get("currency"),
            "regulated_by": stated_certificates(card, regulators=regulators, now=now),
            "software_version": software_version(card, verified=True),
        }
    except Exception:  # noqa: BLE001  (a card of an unexpected shape yields no facts; it never fails the topology row)
        return {"display_name": None, "unit": None, "regulated_by": None, "software_version": None}


def regulator_index(peers: List[Any]) -> Dict[str, Dict[str, Any]]:
    """trust domain -> {name, passing} from peer rows: the name a verified card gives, else the row's name; passing when
    this registry holds a passing verdict about that frame's licence (federation_licence.PASSING_STATES)."""
    from .federation_licence import PASSING_STATES
    out: Dict[str, Dict[str, Any]] = {}
    for r in peers or []:
        card = getattr(r, "cached_registry_card", None)
        card = card if isinstance(card, Mapping) else {}
        ident = card.get("identity") if isinstance(card.get("identity"), Mapping) else {}
        td = _td(ident.get("trust_domain") or getattr(r, "trust_domain", None))
        if not td:
            continue
        verified = bool(getattr(r, "card_signature_verified", False)) and bool(card)
        nm = (_s(ident.get("display_name")) or _s(ident.get("registry_name")) if verified else None) or _s(getattr(r, "name", None))
        passing = str(getattr(r, "licence_state", "") or "") in PASSING_STATES
        prev = out.get(td)
        # an operator shares its frame's trust domain: the frame's row (passing, or the first seen) names it
        if prev is None or (passing and not prev["passing"]):
            out[td] = {"name": nm, "passing": passing}
    return out
