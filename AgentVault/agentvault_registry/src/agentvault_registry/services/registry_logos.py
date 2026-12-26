"""Batch B P5 O1 (order gwo_f2a49921, session-volume, 2026-11-20; reviewed by session-code, REVIEWS_2026-11-20_BATCH_B.md C5): a registry's logo served to its peers, and a peer's logo served BY NAME.

Why (measured 2026-11-20, sessionlogs2026/DESIGN_2026-11-20_B_LOGOS.md): since V0663 the console draws a peer's logo only through its own registry
(GET /public/images?src=<the peer's address>, which fetches it through the outbound guard). EU's four operators run on EU's own host, so inside EU's container
their public names resolve to private addresses and the guard refuses them (`refused_private`): three of the four operators' logos stopped showing.

The fix does not relax the guard and fetches no address a request names:
  - every registry serves its OWN card icon to its peers on the federation path its proxy already passes
    (GET /api/v1/federation/registry-card/icon, routers/registry_logos), from the durable copy (registry_card_assets, mig 0141), normalised;
  - every registry serves a PEER's logo by name (GET /api/v1/public/registry-cards/{name}/icon): the peer is an ACTIVE row this registry holds, its icon is named by
    the card this registry stored for it. A RELATIVE icon (a path on the peer) is read from the peer's federation route over the SVID mTLS channel; an ABSOLUTE one goes
    through the outbound guard exactly as /public/images does. Either way the bytes are re-encoded and cached by services/card_icons.

What the review made explicit:
  - WHO the name is: the row's own name first; a card's `identity.registry_name` only for a card whose signature verified (a `discovered` row's card is written by whichever
    peer relayed it), rows in id order, so one name is one peer;
  - WHERE the dial goes: only an https DNS origin (host and optional port: no path, query, userinfo, IP address or loopback), through the ACTIVE-peer allowlist, with the SVID
    client certificate and NO federation secret and NO SPIFFE header: this route is public, so a row's base_url must never receive a credential;
  - HOW MUCH is read: decoded bytes capped at card_icons.MAX_BYTES while streaming, one total timeout, no redirect, no compression asked for and any Content-Encoding
    refused, an error body read for its first 400 bytes only;
  - HOW LONG it is kept: an hour, keyed on the peer, its base_url and the icon path (a card's etag moves with every solvency and market epoch and says nothing about the logo).
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlsplit

import httpx

from . import card_icons
from ..core import peer_reader   # V0688 87-FU2: the bounded reader of a peer's answer

logger = logging.getLogger(__name__)

FEDERATION_ICON_PATH = "/api/v1/federation/registry-card/icon"
MAX_NAME = 80
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]*")
PEER_LOGO_TTL_SEC = 3600
PEER_TOTAL_SEC = 15.0
PEER_CONNECT_SEC = 6.0
ERROR_BODY_BYTES = 400                          # how much of a peer's error body is read
NO_ICON_UPLOADED = "no icon uploaded"          # the words the peer's own route answers with when it serves but holds none

# why an icon is not served -> what the person reads (the design's table)
SENTENCES = {
    "no_card": "no registry card named {name} here",
    "no_icon": "{name}'s card names no icon",
    "not_served": "{name} does not serve its icon to peers yet",
    "peer_has_none": "{name} has no icon uploaded",
    "unreachable": "{name}'s icon could not be fetched",
}


def sentence(reason: str, name: str) -> str:
    return SENTENCES.get(reason, SENTENCES["unreachable"]).format(name=name)


def valid_name(name: str) -> bool:
    return bool(name) and len(name) <= MAX_NAME and _NAME.fullmatch(name) is not None


def is_absolute(address: str) -> bool:
    return address.lower().startswith(("http://", "https://", "data:"))


def safe_origin(url: Any) -> Optional[str]:
    """`https://host[:port]` of an https URL whose host is a DNS name (at least one dot, not an IP address, not loopback) and which carries no userinfo; its path,
    query and fragment are dropped. None for anything else: a row's base_url that is not this is never dialled."""
    from ..core.federation_view import _dns_host
    if not isinstance(url, str) or not url.strip():
        return None
    try:
        p = urlsplit(url.strip())
        port = p.port
    except ValueError:
        return None
    if p.scheme != "https" or p.username is not None or p.password is not None:
        return None
    host = _dns_host(p.hostname)
    if not host:
        return None
    return f"https://{host}" + (f":{port}" if port else "")


def icon_of_card(card: Any) -> Optional[str]:
    """The icon a stored registry card names (visual.icon_url), trimmed; None when it names none."""
    visual = card.get("visual") if isinstance(card, dict) else None
    v = visual.get("icon_url") if isinstance(visual, dict) else None
    return v.strip() if isinstance(v, str) and v.strip() else None


async def peer_for_name(db: Any, name: str) -> Optional[Dict[str, Any]]:
    """The ACTIVE peer this registry holds under `name`, with the icon its stored card names. The name is matched as the console's manifest keys a registry (lowercase,
    dash-joined): the ROW's name first; a card's own registry_name only as a fallback, and only for a card whose signature verified. Rows are read in id order, so one
    name is one peer. None when no ACTIVE peer answers to it."""
    from sqlalchemy import select
    from ..core.federation_view import key_of
    from ..models import PeerRegistry as P
    want = key_of(name)
    if not want:
        return None
    card = P.cached_registry_card
    stmt = (select(P.id, P.name, P.base_url, P.card_signature_verified,
                   card["identity"]["registry_name"].astext, card["visual"]["icon_url"].astext)
            .where(P.status == "ACTIVE").order_by(P.id))
    rows = (await db.execute(stmt)).all()

    def shaped(r) -> Dict[str, Any]:
        icon = (r[5] or "").strip() or None
        return {"name": r[1], "base_url": r[2], "icon": icon}
    for r in rows:
        if key_of(r[1]) == want:
            return shaped(r)
    for r in rows:
        if r[3] and r[4] and key_of(str(r[4])) == want:
            return shaped(r)
    return None


async def dial_plan(db: Any, base_url: str) -> Tuple[str, dict, dict]:
    """(target, httpx client config, headers) for the peer's federation icon route. The row's base_url is reduced to an https DNS origin first, the ACTIVE-peer allowlist and
    the internal mTLS remap decide where it goes (routers/guild._resolve_peer_url, the dial the card sync uses), and the result must be an https DNS origin again. The client
    carries the registry's SVID client certificate and NOTHING else: no X-Federation-Secret, no SPIFFE header (this route answers anyone, so a row's address never gets a
    credential). IconUnavailable("unreachable") when the peer cannot be resolved or is not dialable."""
    from ..identity import svid_client
    from ..routers.guild import _resolve_peer_url
    origin = safe_origin(base_url)
    if origin is None:
        logger.info("[registry-logo] %r is not an https DNS origin: not dialled", (base_url or "")[:80])
        raise card_icons.IconUnavailable("unreachable")
    try:
        target = safe_origin(await _resolve_peer_url(db, origin, route=("GET", FEDERATION_ICON_PATH)))     # V0687 87-TG: a partner's too
    except Exception as e:  # noqa: BLE001
        logger.info("[registry-logo] %s: no dial (%s)", origin, type(e).__name__)
        raise card_icons.IconUnavailable("unreachable")
    if target is None:
        raise card_icons.IconUnavailable("unreachable")
    cfg: dict = {"timeout": httpx.Timeout(PEER_TOTAL_SEC, connect=PEER_CONNECT_SEC), "follow_redirects": False}
    try:
        cert = svid_client.get_client_cert_config(target_url=target)
        if cert:
            cfg.update(cert)
    except Exception:  # noqa: BLE001 — no client certificate: the peer will refuse, and that is read as unreachable below
        pass
    return target, cfg, {"Accept": "image/*", "Accept-Encoding": "identity", "User-Agent": "TheProtocol-Registry registry-logo"}


async def _head(response: httpx.Response, limit: int) -> bytes:
    """At most `limit` bytes of a response body: the stream is left unread beyond them."""
    out = bytearray()
    async for chunk in response.aiter_bytes():
        out += chunk
        if len(out) >= limit:
            break
    return bytes(out[:limit])


async def fetch_from_peer(plan: Tuple[str, dict, dict]) -> bytes:
    """The peer's own icon over the federation channel: streamed, DECODED bytes capped at card_icons.MAX_BYTES, one total timeout, no redirect.
    IconUnavailable("not_served") for a peer that answers 404 or 405 without saying it serves the route (an older release), ("peer_has_none") for one that serves it and
    holds no upload, ("too_large") for more than the cap, ("unreachable") for anything else (an answer of 401 or 403 is logged: this registry's identity was not taken)."""
    target, cfg, headers = plan
    url = target + FEDERATION_ICON_PATH

    async def go() -> bytes:
        # V0688 87-FU2: the address is an ACTIVE peer's (dial_plan); the reader bounds the decoded bytes and the whole call under
        # this module's own limits, which bite first and name the reason
        async with peer_reader.client("registry_logo", cls="S1", mode="row", **cfg) as client:
            async with client.stream("GET", url, headers=headers) as r:
                # any Content-Encoding is refused before a byte is read: identity was asked for, so a body that is compressed is a peer ignoring it, and a compressed body is
                # the only kind whose decoded size the cap below could not bound chunk by chunk
                encoding = r.headers.get("content-encoding", "").strip().lower()
                if encoding and encoding != "identity":
                    raise card_icons.IconUnavailable("unreachable")
                if r.status_code in (404, 405):
                    detail = (await _head(r, ERROR_BODY_BYTES)).decode("utf-8", "replace")      # an error body is read for its first words, never whole
                    raise card_icons.IconUnavailable("peer_has_none" if NO_ICON_UPLOADED in detail else "not_served")
                if r.status_code in (401, 403):
                    logger.warning("[registry-logo] %s answered %s: this registry's identity was not taken", target, r.status_code)
                    raise card_icons.IconUnavailable("unreachable")
                if r.status_code != 200:
                    raise card_icons.IconUnavailable("unreachable")
                declared = r.headers.get("content-length", "")
                if declared.isdigit() and int(declared) > card_icons.MAX_BYTES:
                    raise card_icons.IconUnavailable("too_large")
                body = bytearray()
                async for chunk in r.aiter_bytes():
                    body += chunk
                    if len(body) > card_icons.MAX_BYTES:
                        raise card_icons.IconUnavailable("too_large")
                return bytes(body)
    try:
        return await asyncio.wait_for(go(), PEER_TOTAL_SEC)
    except card_icons.IconUnavailable:
        raise
    except (asyncio.TimeoutError, httpx.TimeoutException):
        raise card_icons.IconUnavailable("unreachable")
    except Exception as e:  # noqa: BLE001 — a peer that cannot be dialled is "unreachable"; the person reads the sentence
        logger.info("[registry-logo] %s: %s", target, type(e).__name__)
        raise card_icons.IconUnavailable("unreachable")


def cache_address(peer: Dict[str, Any]) -> str:
    """What the cache holds a peer's logo under: the peer, its base_url and the icon path its stored card names (joined so no two peers' strings can make one key),
    never an address from a request. The entry lives PEER_LOGO_TTL_SEC: a logo changed under the same path shows within the hour."""
    import hashlib
    h = hashlib.sha256("\0".join([peer["name"], peer["base_url"], peer["icon"] or ""]).encode("utf-8", "surrogatepass")).hexdigest()
    return f"registry-logo:{h}"


async def own_icon(db: Any) -> Optional[card_icons.Icon]:
    """This registry's own icon from its durable copy (registry_card_assets), normalised as every icon served here is (a PNG of at most 256 px: the upload takes 500 KB,
    a peer's reader takes 256 KB); None when none was uploaded. IconUnavailable when the stored bytes are not an image."""
    from sqlalchemy import select
    from ..models import RegistryCardAsset
    row = (await db.execute(select(RegistryCardAsset).where(RegistryCardAsset.kind == "icon"))).scalar_one_or_none()
    if row is None or not row.content:
        return None
    return card_icons.normalise(bytes(row.content), max_bytes=600 * 1024)
