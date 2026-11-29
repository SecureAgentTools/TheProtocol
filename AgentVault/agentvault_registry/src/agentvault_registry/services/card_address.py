"""V0677 77-CA: an agent's card names an address on its own frame, never another network's.

A card made through POST /onboard/create_agent with no address of its own (or a loopback one, which nobody outside the
host can reach) took whatever the client invented: the console wrote http://localhost:8000/agents/<id>, and helpers wrote
the network's apex, so a card on a frame that is not the apex named an address that does not resolve there. The default
is this frame's own public address, read through the one reader (core/public_url.public_base_url_static: loopback is
refused there). An address the caller chose is kept as sent. A frame with no public address does not invent one: the card
keeps what it was sent and the caller is told why.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlsplit

_LOOPBACK_HOSTS = {"localhost", "0.0.0.0", "::1", "[::1]", "ip6-localhost"}


def is_unusable_address(url: Any) -> bool:
    """True for no address, an address that is not http(s), or one on a loopback host."""
    if not isinstance(url, str) or not url.strip():
        return True
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return True
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return True
    host = parts.hostname.lower()
    return host in _LOOPBACK_HOSTS or host.startswith("127.") or host.endswith(".localhost")


def _slug(card: Dict[str, Any]) -> str:
    hri = card.get("humanReadableId") or card.get("human_readable_id") or card.get("name") or "agent"
    slug = re.sub(r"[^a-z0-9._-]+", "-", str(hri).strip().lower()).strip("-")
    return slug[:100] or "agent"


def default_card_address(card: Dict[str, Any], base: Optional[str]) -> Tuple[Dict[str, Any], Optional[str]]:
    """The card with its address and its provider's address defaulted to this frame (a new dict; the input is untouched).

    Returns (card, note). The note is None when nothing needed saying, else one sentence for the caller: the frame has
    no public address, so an unusable address was kept as sent.
    """
    out = dict(card)
    ifaces = out.get("supportedInterfaces")
    first = ifaces[0] if isinstance(ifaces, list) and ifaces and isinstance(ifaces[0], dict) else None
    current = (first or {}).get("url") or out.get("url")
    provider = out.get("provider") if isinstance(out.get("provider"), dict) else None
    address_unusable = is_unusable_address(current)
    provider_unusable = provider is not None and is_unusable_address(provider.get("url"))
    if not address_unusable and not provider_unusable:
        return out, None
    if not base:
        return out, ("This registry has no public address (PUBLIC_URL is unset or a loopback address), so the agent's "
                     "card keeps the address it was sent. Set PUBLIC_URL, or send the agent's own address in "
                     "supportedInterfaces[0].url.")
    base = base.rstrip("/")
    if address_unusable:
        own = f"{base}/agents/{_slug(out)}"
        if first is not None:
            new_first = dict(first, url=own)
            out["supportedInterfaces"] = [new_first] + list(ifaces[1:])
        else:
            out["supportedInterfaces"] = [{"url": own, "protocolBinding": out.get("preferredTransport") or "JSONRPC",
                                           "protocolVersion": out.get("protocolVersion") or "1.0"}]
        out["url"] = own
    if provider_unusable:
        out["provider"] = dict(provider, url=base)
    return out, None
