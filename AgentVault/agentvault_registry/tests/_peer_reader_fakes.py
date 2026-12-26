"""A fake connection layer for the bounded reader, for tests of a place that reads another registry's answer.

The reader builds a real PeerClient over a transport it is handed (`inner=`), so a test keeps the reader's bound in place
and replaces only the network: the answer a place sees is the one the reader let through. `stand_in` returns what a test
patches over `peer_reader.client` (and `sync_stand_in` over `peer_reader.peer_request_sync`).
"""
from __future__ import annotations

from typing import Any, Callable, List, Optional

import httpx

from agentvault_registry.core import peer_reader

_REAL_CLIENT = peer_reader.client
_REAL_SYNC = peer_reader.peer_request_sync


def _transport(handler_or_transport: Any) -> httpx.AsyncBaseTransport:
    if isinstance(handler_or_transport, httpx.AsyncBaseTransport):
        return handler_or_transport
    return httpx.MockTransport(handler_or_transport)


def stand_in(handler_or_transport: Any, made: Optional[List[dict]] = None) -> Callable[..., Any]:
    """A peer_reader.client that builds the real reader over `handler_or_transport`. `made` (a list) collects, per client, the
    site, class, mode, the TLS settings the place asked for and whether the client follows redirects."""
    inner = _transport(handler_or_transport)

    def factory(site: str, **kw: Any):
        client = _REAL_CLIENT(site, inner=inner, **kw)
        if made is not None:
            made.append({"site": site, "cls": kw.get("cls"), "mode": kw.get("mode"), "verify": kw.get("verify", True),
                         "cert": kw.get("cert"), "follow_redirects": client.follow_redirects, "timeout": kw.get("timeout")})
        return client
    return factory


def sync_stand_in(handler_or_transport: Any, made: Optional[List[dict]] = None) -> Callable[..., Any]:
    """A peer_reader.peer_request_sync over the same fake layer."""
    inner = _transport(handler_or_transport)

    def request(method: str, url: Any, **kw: Any):
        if made is not None:
            made.append({"site": kw.get("site"), "url": str(url), "verify": kw.get("verify", True)})
        return _REAL_SYNC(method, url, inner=inner, **kw)
    return request
