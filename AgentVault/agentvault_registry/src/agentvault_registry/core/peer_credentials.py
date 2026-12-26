"""What a call to another registry carries (V0687 87-TG).

A call to another registry is made with this registry's client certificate, which names the caller. Inside this network some routes also read the
network's internal headers: X-Federation-License, and X-Federation-Secret with X-Federation-SPIFFE-ID. `peer_headers` is the one place that writes
them for a peer, and it decides by the peer's ROW: a registry of a partner network, and an address this registry holds no peer row for, are called
with the certificate alone.

    crawl_written    whether a row was written by a crawl of another registry's answer (the topology walk, the registry-card fan-out) and not set by
                     an administrator: its address is a peer's word, so it is called with the certificate alone (V0688 87-FU2)
    PeerAddress      an address with what its peer row says: the row travels with the address to the place where the headers are made
    address_for      the address of a call whose caller holds no row: the row is found by host
    peer_headers     the network's internal headers for a call to that address
    partner_refusal  why a call to a registry of a partner network is not made, or None when that registry serves the route: a treaty names the
                     routes (core/mtls_auth.on_partner_list), the same list on both sides, and everything else is refused here, before it leaves

tests/test_peer_credentials_v0687.py holds the source tree to it: the two header names are written here, and in a named list of files that call this
registry's own store, its own parent or itself.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any, Dict, Iterable, Mapping, NamedTuple, Optional, Set, Tuple
from urllib.parse import urlsplit

from fastapi import HTTPException, status

logger = logging.getLogger(__name__)

# which of the internal headers a caller sends to a registry of this network
LICENCE = "licence"      # the licence key, when this registry holds one
SECRET = "secret"        # the internal secret with the SPIFFE id it is paired with
EITHER = "either"        # the licence key, else the secret
BOTH = "both"            # the licence key and the secret


# V0688 87-FU2: the contact address the two crawls write on a peer row they add (main.py's topology walk; federation_sync's card fan-out). A row
# of the first kind is typed cloud_operator or discovered, one of the second kind discovered; no administrator writes either address.
# The contact address alone says who wrote a row. The type `discovered` does not: the topology walk has retyped administrators' `direct_peer` rows
# seen at the second hop and beyond, so a row typed `discovered` that carries an administrator's contact address is an administrator's row.
CRAWL_CONTACTS = ("bfs-discovered@theprotocol.cloud", "admin@local")
CRAWLED_TYPE = "discovered"


class PeerFacts(NamedTuple):
    """What a peer row says about a registry, as plain values (a row's attributes expire at a commit). `crawled`: the row was written from
    another registry's answer, not set by an administrator."""
    name: str
    peer_type: str
    licence_state: Optional[str] = None
    trust_domain: Optional[str] = None
    crawled: bool = False


def is_crawl_contact(value: Any) -> bool:
    """Whether `value` is one of the two contact addresses only a crawl writes (CRAWL_CONTACTS), as the rows are compared (trimmed, lowercase)."""
    return str(value or "").strip().lower() in CRAWL_CONTACTS


def refuse_crawl_contact(value: Any) -> Any:
    """`value` unchanged, for a contact address a person or another registry typed; ValueError for a crawl's. Only a crawl writes these two
    addresses on a peer row: a row that carries one is dialled as a crawl-written row (the guard, never the cluster's own lanes), so an address an
    administrator, a developer or a peer's request could type would let them choose which way their own row is dialled."""
    if is_crawl_contact(value):
        raise ValueError("this contact address is written by the registry's own discovery and cannot be set; give a contact address of your own")
    return value


def contact_of_request(value: Any, *, otherwise: str = "admin@unknown.invalid") -> str:
    """The contact address a row made from a stored request takes: the request's, unless it is a crawl's (a request stored before the rule above)."""
    text = str(value or "").strip()
    return otherwise if not text or is_crawl_contact(text) else text


def crawl_written(row: Any) -> bool:
    """Whether a peer row (an ORM object, a query row or a mapping) was written by a crawl of another registry's answer and not set by an
    administrator: it carries the contact address a crawl writes (CRAWL_CONTACTS), whatever its type. A row that does not say is taken as set by an
    administrator, so a query that names the column it needs (admin_contact_email) is a query that decides."""
    if row is None:
        return False
    read = row.get if isinstance(row, Mapping) else (lambda key: getattr(row, key, None))
    return str(read("admin_contact_email") or "").strip().lower() in CRAWL_CONTACTS


def admin_set(model: Any) -> Any:
    """The SQL condition for the rows of `model` (PeerRegistry) that an administrator set: not carrying a crawl's contact address (the same
    question `crawl_written` asks, whatever the row's type). For every selection whose rows are the authority for an address a peer or a
    request supplied."""
    from sqlalchemy import func
    return func.lower(func.trim(func.coalesce(model.admin_contact_email, ""))).notin_(CRAWL_CONTACTS)


def walk_may_retype(row: Any, hop: int, *, cloud_operator: bool = False) -> bool:
    """Whether the topology walk may retype an existing row `direct_peer` -> `discovered` when it sees it at `hop`: only a row a crawl wrote
    (`crawl_written`), at the second hop or beyond, not yet marked discovered, and not a live cloud operator. A row an administrator set keeps its
    type, so it keeps its credentials."""
    if row is None or cloud_operator or (hop or 0) < 2:
        return False
    if str(getattr(row, "peer_type", None) or "") != "direct_peer" or getattr(row, "discovered_at", None) is not None:
        return False
    return crawl_written(row)


def facts_of(row: Any) -> Optional[PeerFacts]:
    """The facts of a peer row (an ORM object, a query row, a mapping, or an address that carries them). None for no row, and for one that does not
    say its type: nothing is assumed about it."""
    if row is None or isinstance(row, PeerFacts):
        return row
    if isinstance(row, PeerAddress):
        return row.peer
    read = row.get if isinstance(row, Mapping) else (lambda key: getattr(row, key, None))
    kind = str(read("peer_type") or "").strip().lower()
    if not kind:
        return None
    return PeerFacts(str(read("name") or ""), kind, read("licence_state") or None, read("trust_domain") or None, crawl_written(row))


def is_partner(row: Any) -> bool:
    """Is this the row (or the address) of a registry of a partner network?"""
    facts = facts_of(row)
    if facts is None:
        return False
    from ..services.federation_reachability import is_partner_corridor
    return is_partner_corridor(facts)


class PeerAddress(str):
    """An address this registry calls, with the facts of its peer row (`peer`, None without one). It is a plain string everywhere else; whatever string
    operations make of it carries no row, so `at` adds a path."""

    peer: Optional[PeerFacts]

    def __new__(cls, address: Any, row: Any = None) -> "PeerAddress":
        self = super().__new__(cls, address or "")
        self.peer = facts_of(row)
        return self

    @property
    def partner(self) -> bool:
        return is_partner(self.peer)

    def at(self, path: str) -> "PeerAddress":
        return PeerAddress(self.rstrip("/") + path, self.peer)


# -- an address whose caller holds no row ---------------------------------------------------------------------------------------------------

def _spot(url: Any) -> Tuple[str, int]:
    """(host, port) of an address; ("", 0) for one that names no host."""
    try:
        parts = urlsplit(str(url or ""))
        return (parts.hostname or "").lower(), parts.port or (80 if parts.scheme == "http" else 443)
    except ValueError:
        return "", 0


def _spots(url: Any) -> Set[Tuple[str, int]]:
    """An address as written, and as the dial turns it (routers/teg_integration._to_internal_mtls_url)."""
    from ..routers.teg_integration import _to_internal_mtls_url
    return {s for s in (_spot(url), _spot(_to_internal_mtls_url(str(url or "")))) if s[0]}


def row_of_host(url: Any, rows: Iterable[Any]) -> Any:
    """Of `rows`, the one this address belongs to, by host: as written, else as the dial turns both. A port decides only between rows of one host, and
    where it does not, a partner's row counts before another."""
    rows = [r for r in rows if getattr(r, "base_url", None)]
    here = _spots(url)
    hosts = {host for host, _ in here}
    if not hosts:
        return None
    found = [r for r in rows if _spot(r.base_url)[0] in hosts] or [r for r in rows if {host for host, _ in _spots(r.base_url)} & hosts]
    if not found:
        return None
    found = [r for r in found if _spot(r.base_url) in here] or found
    return next((r for r in found if is_partner(r)), found[0])


async def address_for(db: Any, url: Any, row: Any = None) -> PeerAddress:
    """`url` with its peer row: `row` when the caller holds it, else the one found by host. A row of this network counts while it is ACTIVE, a partner's
    in any status. Rows that cannot be read leave the address without one."""
    if row is not None or not url:
        return PeerAddress(url, row)
    from sqlalchemy import select
    from ..models import PeerRegistry as P
    try:
        rows = (await db.execute(select(P.name, P.base_url, P.status, P.peer_type, P.licence_state, P.trust_domain,
                                        P.admin_contact_email))).all()
        known = [r for r in rows if str(r.status or "").upper() == "ACTIVE" or is_partner(r)]
        return PeerAddress(url, await asyncio.to_thread(row_of_host, url, known))     # the dial's remap asks the resolver
    except Exception as exc:  # noqa: BLE001 - the call goes on with the certificate alone
        logger.warning("[peer-call] the peer rows could not be read for %s: %s", _spot(url)[0], type(exc).__name__)
        return PeerAddress(url)


# -- the headers ----------------------------------------------------------------------------------------------------------------------------

WARN_EVERY_SECONDS = 3600.0
_WARNED: Dict[str, float] = {}


def _say_no_row(address: Any) -> None:
    """One line per host and hour (and worker): a registry of this network without a row here would be called without its headers."""
    host = _spot(address)[0] or str(address or "")[:80]
    now = time.monotonic()
    if now - _WARNED.get(host, float("-inf")) >= WARN_EVERY_SECONDS:
        _WARNED[host] = now
        logger.warning("[peer-call] no peer row for %s: certificate only", host)


def _own_spiffe_id() -> str:
    from ..identity import svid_client
    return svid_client.get_spiffe_id() or ""


def peer_headers(to: Any, which: str, *, spiffe_id: Optional[str] = None, blanks: bool = False) -> Dict[str, str]:
    """The network's internal headers for a call to `to` (a PeerAddress): `which` of them the caller sends to a registry of this network, and none at all
    to a registry of a partner network, to a row a crawl wrote or to an address without a peer row. `spiffe_id` is the id the secret is paired with (this registry's own by
    default). An unset value is left out, or sent as an empty header with `blanks`."""
    facts = facts_of(to) if isinstance(to, PeerAddress) else None
    if facts is None:
        _say_no_row(to)
        return {}
    if is_partner(facts) or facts.crawled:      # a row a crawl wrote holds a peer's word for its address: the certificate alone
        return {}
    out: Dict[str, str] = {}
    licence = os.getenv("FEDERATION_LICENSE_KEY", "") if which != SECRET else ""
    if licence:
        out["X-Federation-License"] = licence
    if which in (SECRET, BOTH) or (which == EITHER and not licence):
        pair = {"X-Federation-Secret": os.getenv("FEDERATION_INTERNAL_SECRET", ""),
                "X-Federation-SPIFFE-ID": _own_spiffe_id() if spiffe_id is None else spiffe_id}
        out.update({k: v for k, v in pair.items() if v or blanks})
    return out


# -- a call a partner does not serve ----------------------------------------------------------------------------------------------------------

def partner_refusal(peer: Any, what: str = "this", route: Optional[Tuple[str, str]] = None) -> Optional[str]:
    """Why a call about `what` is not made to the registry of `peer` (a row or an address): it belongs to a partner network, and `route` (method, path) is
    not one the treaty names. None for a registry of this network, and for a route a partner serves."""
    if not is_partner(peer):
        return None
    if route is not None:
        from .mtls_auth import on_partner_list
        if on_partner_list(*route):
            return None
    facts = facts_of(peer)
    return (f"{(facts.name if facts else '') or 'this registry'} is a registry of another network, and the treaty with it does not carry {what}. "
            "Nothing was sent.")


class PartnerRefusal(HTTPException):
    """The same answer as an HTTP refusal (403), given before anything leaves."""

    def __init__(self, sentence: str):
        super().__init__(status_code=status.HTTP_403_FORBIDDEN, detail=sentence)


__all__ = ["LICENCE", "SECRET", "EITHER", "BOTH", "PeerFacts", "PeerAddress", "CRAWL_CONTACTS", "is_crawl_contact", "refuse_crawl_contact", "contact_of_request", "crawl_written", "admin_set", "walk_may_retype", "facts_of", "is_partner", "row_of_host", "address_for", "peer_headers",
           "partner_refusal", "PartnerRefusal"]
