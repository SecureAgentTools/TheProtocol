"""Host names as this registry compares them (V0688 87-CR).

    canonical_host     the one form of a host the crawl-row set, the reach check and the reader's decision all compare in: ASCII, lowercase, no
                       trailing dot. A name written in unicode goes through the IDNA codec httpx writes a request with (`idna.encode` of the
                       lowercased name), so `bücher.example.com`, `xn--bcher-kva.example.com` and `XN--BCHER-KVA.example.com.` are one host whichever of
                       urlsplit (as written) and httpx's `URL.host` (decoded to unicode) a caller read it from.
    internal_host_name the host a peer's address is dialled at inside this cluster: the NAME rules of routers/teg_integration._to_internal_mtls_url
                       and nothing else. The function itself ends with a resolver step (a host that resolves to a private address is dialled on
                       port 8443); that step changes the port, never the host, so a host set needs none of it, and the resolver (a blocking call)
                       stays out of the event loop.

The function stays as it was and keeps its own copy of the rules: it has to be self-contained (the operator distribution and
tests/test_teg_dial_url.py compile it alone, outside the package). So the rules exist twice, and tests/test_host_names_v0688.py holds them together:
the host of the address `_to_internal_mtls_url` returns is `internal_host_name`'s for every host in a table, whatever the resolver says.
"""
from __future__ import annotations

from typing import Any

_API_HOST = "api.theprotocol.cloud"
_API_ALIASES = ("registry.theprotocol.cloud", "agentvault-nginx-a", "nginx-a")
_FRAME_B_OP_SUFFIX = ".frame-b.theprotocol.cloud"
_OP_SUFFIX = ".op.theprotocol.cloud"


def canonical_host(host: Any) -> str:
    """The one form of `host` (see the module): "" for nothing. A name that the IDNA codec refuses stays as written (lowercase, no trailing
    dot): httpx refuses it too, so no request is ever made to it."""
    h = str(host or "").strip().lower().rstrip(".")
    if not h or h.isascii():
        return h
    try:
        import idna
        return idna.encode(h).decode("ascii").lower().rstrip(".")
    except Exception:  # noqa: BLE001 - an unencodable name is not a name httpx can dial
        return h


def internal_host_name(host: Any) -> str:
    """The host of `routers/teg_integration._to_internal_mtls_url` for `host`, by its name rules alone (see the module)."""
    h = str(host or "").lower()
    if h in _API_ALIASES:
        h = _API_HOST
    if h.startswith("op-") and h.endswith(_FRAME_B_OP_SUFFIX):
        h = h.replace(_FRAME_B_OP_SUFFIX, _OP_SUFFIX)
    if h.endswith(".internal") and "." in h:
        return f"{h.split('.', 1)[0]}{_OP_SUFFIX}"
    return h


__all__ = ["canonical_host", "internal_host_name"]
