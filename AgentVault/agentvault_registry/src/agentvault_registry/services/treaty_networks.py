"""V0688 G1: the networks this registry holds an ACTIVE treaty with, as the globe draws them.

Where this reads from, and where it never does: the partner roots come from this frame's opt-ins to the roots its network's list
names (federation_licence.partner_roots), their name from the partner certificate this network's genesis signed for the root, and
each of their registries from the peer row typed partner that this frame holds for it, with the position and marks its own signed
card states. This registry's own directory is never read: a partner root's frames are not members of it.

Only what is drawn is returned: the network's public name and trust domain, and per registry its names, the position its card
declares, the card's lifecycle state and marks (the visual block), and the public card's address. No peer address of any kind,
no licence verdict, no hash, no counts. A treaty that is draining or severed is not listed at all; a registry whose card names
no position is not listed either (the globe places a registry by its card and by nothing else).

A read answers from a copy kept for a minute per worker: the globe asks on every switch of the viewer, and the treaty changes by
a signed act, never by the second.
"""
from __future__ import annotations

import logging
import time as _time
from typing import Any, Dict, Iterable, List, Optional
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

CARD_PATH = "/.well-known/registry-card.json"
CACHE_SECONDS = 60.0
# the card's visual block, key by key: what the hover card and the orb read, nothing else a card might carry there
VISUAL_KEYS = ("icon_url", "orb_color", "orb_glow_color", "orb_pulse_speed_hz", "orb_size_px", "halo_enabled", "halo_thickness",
               "theme", "sovereign_variant", "flare_encirclement_variant", "flare_encirclement_overlay", "flare_corner_variant")
_cache: Dict[str, Any] = {"at": 0.0, "data": None}


def _text(v: Any, limit: int = 200) -> Optional[str]:
    return v.strip()[:limit] if isinstance(v, str) and v.strip() else None


def _coord(lat: Any, lng: Any) -> Optional[Dict[str, float]]:
    try:
        a, o = float(lat), float(lng)
    except (TypeError, ValueError):
        return None
    if not (-90.0 <= a <= 90.0 and -180.0 <= o <= 180.0) or (a == 0.0 and o == 0.0):
        return None
    return {"lat": a, "lng": o}


def card_url_of(card: Any) -> Optional[str]:
    """The address of the registry's public card: its own public address plus the well-known path, only when that address is an
    https address with a dotted public host (a card that names an internal or odd address gets none)."""
    ident = (card or {}).get("identity") if isinstance(card, dict) else None
    pub = _text((ident or {}).get("public_url"), 300)
    if not pub:
        return None
    u = urlparse(pub)
    if u.scheme != "https" or not u.hostname or "." not in u.hostname or u.username or u.password:
        return None
    host = u.hostname.lower()
    if host.endswith((".local", ".internal", ".invalid", ".localhost")) or host.replace(".", "").isdigit():
        return None
    return f"https://{host}{':' + str(u.port) if u.port and u.port != 443 else ''}{CARD_PATH}"


def registry_entry(row: Any) -> Optional[Dict[str, Any]]:
    """One registry of a partner root as the globe draws it, from its peer row's cached signed card; None when its card names no
    position."""
    card = getattr(row, "cached_registry_card", None)
    if not isinstance(card, dict):
        return None
    op = card.get("operator") if isinstance(card.get("operator"), dict) else {}
    at = _coord(op.get("latitude"), op.get("longitude"))
    if at is None:
        return None
    ident = card.get("identity") if isinstance(card.get("identity"), dict) else {}
    life = card.get("lifecycle") if isinstance(card.get("lifecycle"), dict) else {}
    visual = card.get("visual") if isinstance(card.get("visual"), dict) else {}
    name = _text(getattr(row, "name", None)) or _text(ident.get("registry_name"))
    if not name:
        return None
    return {
        "name": name,
        "display_name": _text(ident.get("display_name")),
        "trust_domain": _text(getattr(row, "trust_domain", None)) or _text(ident.get("trust_domain")),
        "lat": at["lat"], "lng": at["lng"],
        "status": _text(life.get("status"), 32),
        "visual": {k: (visual[k][:300] if isinstance(visual[k], str) else visual[k])
                   for k in VISUAL_KEYS if isinstance(visual.get(k), (str, int, float, bool))},
        "card_url": card_url_of(card),
    }


def draw_list(roots: Iterable[Any], rows_of: Dict[str, List[Any]], names: Dict[str, str]) -> List[Dict[str, Any]]:
    """The networks to draw. `roots` are the PartnerRoot contexts of this frame; a root is drawn only while this frame's treaty
    with it is active AND its partner certificate is active on this network's list. `rows_of`: its peer rows by root trust domain;
    `names`: the root's public name by trust domain (from the partner certificate). Pure."""
    out: List[Dict[str, Any]] = []
    for ctx in sorted(roots, key=lambda c: str(getattr(c, "trust_domain", ""))):
        td = str(getattr(ctx, "trust_domain", "") or "")
        if not td or getattr(ctx, "treaty", None) != "active" or getattr(ctx, "state", None) != "active":
            continue
        regs = []
        for row in rows_of.get(td, []):
            if getattr(row, "status", None) != "ACTIVE" or getattr(row, "licence_state", None) != "partner":
                continue
            one = registry_entry(row)
            if one is not None:
                regs.append(one)
        if not regs:
            continue
        regs.sort(key=lambda r: (r["name"].lower(), r["lat"], r["lng"]))
        out.append({"name": _text(names.get(td)) or td, "trust_domain": td, "treaty": "active", "registries": regs})
    return out


async def _read(db) -> List[Dict[str, Any]]:
    from agentvault_registry.services import federation_licence as fl
    from agentvault_registry.services import partner_treaty as pt
    root_row = await fl.get_cert(db, "root")
    root_cert, _why = fl.verify_root(root_row.jws if root_row else None, genesis_td=fl.genesis_trust_domain(),
                                     pin=fl.genesis_cert_pin())
    if root_cert is None:
        return []
    contexts = await fl.partner_roots(db, root=root_cert, now_ts=int(_time.time()))
    live = {td: c for td, c in contexts.items() if c.treaty == fl.TREATY_ACTIVE and c.state == "active"}
    if not live:
        return []
    root_names = await fl.partner_root_domains(db)
    rows_of: Dict[str, List[Any]] = {}
    names: Dict[str, str] = {}
    for td, ctx in live.items():
        rows_of[td] = await pt.rows_of_root(db, td, root_names, pt.subjects_of(ctx))
        pc = fl.load_cert(ctx.certificate) if ctx.certificate else None
        names[td] = (pc.sub_name if pc is not None else "") or td
    return draw_list(live.values(), rows_of, names)


async def treaty_networks(db) -> List[Dict[str, Any]]:
    """The networks to draw, from a copy at most CACHE_SECONDS old. Never raises: a read that fails is an empty list (the
    globe then draws only this network, as it did before the switch existed) and is logged."""
    now = _time.monotonic()
    if _cache["data"] is not None and now - _cache["at"] < CACHE_SECONDS:
        return _cache["data"]
    try:
        data = await _read(db)
    except Exception as exc:  # noqa: BLE001 - a public read never fails on this
        logger.warning("[treaty-networks] the partner roots could not be read: %s", type(exc).__name__)
        data = []
    _cache["at"], _cache["data"] = now, data
    return data


def forget() -> None:
    """Drop the kept copy (a test, or a caller that has just changed a treaty)."""
    _cache["at"], _cache["data"] = 0.0, None
