"""V0688 ANP-KEY: how this registry reads the DID document of a did:wba name.

A caller names a host, and this registry then makes a request to it. So the request is bound as tightly as the ANP text allows (ANP-03 2.5.2):

  * the name is checked before any network call: a lowercase host name of two labels or more, no IP literal, no port, a short path of plain
    segments, never this registry's own domain, never a name the ledger or the database rule refuses;
  * a read takes one of 4 slots per worker BEFORE anything is resolved, and the name is resolved on a small thread pool of its own (a slow
    resolver can fill that pool and nothing else in the process);
  * the host is resolved ONCE; every address it returns must be a public one (private, loopback, link-local, multicast, unspecified, reserved,
    carrier-grade, and the IPv4-in-IPv6 forms with the embedded IPv4 checked) and none of this registry's own; one bad address refuses the name;
  * the connection goes to the checked address (the URL carries the address; `Host` and the TLS name are the host's), so a second DNS answer is
    never asked for;
  * https only, certificate checked for the name against the public CA bundle (httpx's own, with the environment ignored: the internal CA this
    registry trusts for its own services is not a CA for the internet), no redirect followed, no cookie, no credential, no compression;
  * status 200, a JSON content type, at most 64 KiB (counted while reading), at most 8 s for the whole read, at most 4 reads at once per worker.

Every refusal is `AnpRefused` with a fixed sentence (see anp_refusal). Nothing here reads the document: services/anp_did_document does.
"""
from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import re
import socket
import weakref
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Awaitable, Callable, Collection, Iterator, List, Optional, Tuple

import httpx

from .anp_refusal import AnpRefused

MAX_BODY_BYTES = 64 * 1024
FETCH_SECONDS = 8.0
RESOLVE_SECONDS = 3.0
SLOT_WAIT_SECONDS = 2.0
MAX_CONCURRENT = 4
MAX_NAME_CHARS = 255
MAX_PATH_SEGMENTS = 6
ACCEPTED_TYPES = frozenset({"application/json", "application/did+json", "application/did+ld+json"})

_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_SEGMENT = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_E1_SEGMENT = re.compile(r"^e1_[A-Za-z0-9_-]{43}$")

Resolver = Callable[[str], Awaitable[List[str]]]


# --------------------------------------------------------------------------------------------------------------------------------------
# The name
# --------------------------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class WbaName:
    did: str
    host: str
    segments: Tuple[str, ...]
    kind: str                    # "naked" (a host alone), "path" (an older path name) or "e1" (the last segment binds a key)
    fingerprint: Optional[str]   # the 43 characters after "e1_", for an e1 name

    @property
    def path(self) -> str:
        """The document's path (ANP-03 2.5.2): /.well-known/did.json for a host alone, else /<segments>/did.json."""
        if not self.segments:
            return "/.well-known/did.json"
        return "/" + "/".join(self.segments) + "/did.json"


def parse_wba_name(did: object) -> WbaName:
    """The did:wba name read by ANP-03 2.2, stricter than it where a name could reach beyond a public host. Raises AnpRefused(400)."""
    if not isinstance(did, str) or not did.startswith("did:wba:") or len(did) > MAX_NAME_CHARS:
        raise AnpRefused(400, "This name is not a did:wba name this registry can read.")
    parts = did[len("did:wba:"):].split(":")
    host, segments = parts[0], tuple(parts[1:])
    if "%" in host:
        raise AnpRefused(400, "This registry reads names on port 443 only: a name with a port in it is not one it reads.")
    labels = host.split(".")
    if (len(host) > 253 or len(labels) < 2 or not all(_LABEL.fullmatch(label) for label in labels)
            or not any(ch.isalpha() for ch in labels[-1])):
        raise AnpRefused(400, "The host of this name is not a public host name this registry can read.")
    if len(segments) > MAX_PATH_SEGMENTS or not all(_SEGMENT.fullmatch(s) and set(s) != {"."} for s in segments):
        raise AnpRefused(400, "The path of this name is not one this registry can read.")
    kind, fingerprint = ("path" if segments else "naked"), None
    if segments and segments[-1].startswith("k1_"):
        raise AnpRefused(400, "A name ending in a k1_ part binds its key in a way this registry does not read yet.")
    if segments and segments[-1].startswith("e1_"):
        if len(segments) < 2 or not _E1_SEGMENT.fullmatch(segments[-1]):
            raise AnpRefused(400, "The e1_ part of this name is not one this registry can read.")
        kind, fingerprint = "e1", segments[-1][len("e1_"):]
    return WbaName(did=did, host=host, segments=segments, kind=kind, fingerprint=fingerprint)


def refuse_own_domain(name: WbaName, own_host: str) -> None:
    """A name on this registry's own host (or under it) belongs to rows this registry makes itself."""
    own = (own_host or "").strip().lower().rstrip(".")
    if own and (name.host == own or name.host.endswith("." + own)):
        raise AnpRefused(403, "A name on this registry's own domain is made here, not registered from outside.")


# --------------------------------------------------------------------------------------------------------------------------------------
# The addresses
# --------------------------------------------------------------------------------------------------------------------------------------

_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_EXTRA_REFUSED = tuple(ipaddress.ip_network(n) for n in (
    "192.88.99.0/24",    # the old 6to4 relay anycast
    "198.18.0.0/15",     # benchmarking
    "64:ff9b:1::/48",    # local-use NAT64
    "100::/64",          # discard-only
    "fec0::/10",         # the old site-local range
))


def _embedded_v4(addr: ipaddress._BaseAddress) -> Iterator[ipaddress.IPv4Address]:
    """The IPv4 addresses an IPv6 address carries (mapped, 6to4, Teredo server and client, NAT64): each is checked as an address of its own."""
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            yield addr.ipv4_mapped
        if addr.sixtofour is not None:
            yield addr.sixtofour
        if addr.teredo is not None:
            yield from addr.teredo
        if addr in _NAT64:
            yield ipaddress.IPv4Address(int(addr) & 0xFFFFFFFF)


def _bad(addr: ipaddress._BaseAddress) -> bool:
    return (not addr.is_global or addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_multicast or addr.is_unspecified
            or addr.is_reserved or any(addr.version == n.version and addr in n for n in _EXTRA_REFUSED))


def address_refused(text: str, own: Collection[str] = ()) -> bool:
    """True when this address may not be connected to: not public, or one of this registry's own, or an address that wraps such an IPv4."""
    if not isinstance(text, str) or "%" in text:
        return True
    try:
        addr = ipaddress.ip_address(text.strip())
    except ValueError:
        return True
    own_addrs = set()
    for item in own:
        try:
            one = ipaddress.ip_address(item)
        except ValueError:
            continue
        own_addrs.add(one)
        own_addrs.update(_embedded_v4(one))
    for candidate in (addr, *_embedded_v4(addr)):
        if _bad(candidate) or candidate in own_addrs:
            return True
    return False


_NOT_RESOLVED = "The host of this name did not resolve to an address."


_RESOLVER_POOL: Optional[ThreadPoolExecutor] = None


def _resolver_pool() -> ThreadPoolExecutor:
    """The threads lookups run on: as many as there are slots, and no other work shares them. A lookup that outlives its wait holds one of these
    until the resolver answers; nothing else in the process waits for it."""
    global _RESOLVER_POOL
    if _RESOLVER_POOL is None:
        _RESOLVER_POOL = ThreadPoolExecutor(max_workers=MAX_CONCURRENT, thread_name_prefix="anp-resolve")
    return _RESOLVER_POOL


def _lookup(host: str):
    return socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)


async def system_resolver(host: str) -> List[str]:
    """The host's addresses from the system resolver, once, in the order it gave them."""
    loop = asyncio.get_running_loop()
    try:
        infos = await asyncio.wait_for(loop.run_in_executor(_resolver_pool(), _lookup, host), RESOLVE_SECONDS)
    except (OSError, asyncio.TimeoutError):
        raise AnpRefused(422, "The host of this name did not resolve to an address.") from None
    found: List[str] = []
    for info in infos:
        address = info[4][0]
        if address not in found:
            found.append(address)
    return found


async def own_addresses(own_host: str, resolver: Optional[Resolver] = None) -> frozenset:
    """The addresses this registry answers on: what its own public host name resolves to. Unknown means no read (fail closed)."""
    try:
        return frozenset(await (resolver or system_resolver)(own_host))
    except AnpRefused:
        raise AnpRefused(503, "This registry cannot tell its own address now, so it reads no DID document now.") from None


# --------------------------------------------------------------------------------------------------------------------------------------
# The read
# --------------------------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class FetchedDocument:
    body: bytes
    sha256: str
    content_type: str


_SEMAPHORES: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore]" = weakref.WeakKeyDictionary()


def _semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    sem = _SEMAPHORES.get(loop)
    if sem is None:
        sem = _SEMAPHORES[loop] = asyncio.Semaphore(MAX_CONCURRENT)
    return sem


async def _read_one(host: str, address: str, port: int, path: str, verify) -> FetchedDocument:
    netloc = f"[{address}]" if ":" in address else address
    headers = {
        "Host": host if port == 443 else f"{host}:{port}",
        "Accept": "application/json, application/did+json;q=0.9",
        "Accept-Encoding": "identity",
        "User-Agent": "TheProtocol-Registry-DID-Reader/1",
    }
    async with httpx.AsyncClient(verify=verify, trust_env=False, follow_redirects=False, timeout=httpx.Timeout(FETCH_SECONDS),
                                 limits=httpx.Limits(max_connections=1)) as client:
        async with client.stream("GET", f"https://{netloc}:{port}{path}", headers=headers, extensions={"sni_hostname": host}) as resp:
            if 300 <= resp.status_code < 400:
                raise AnpRefused(422, "The DID document of this name answered with a redirect, and this registry follows none.")
            if resp.status_code != 200:
                raise AnpRefused(422, "The DID document of this name was not served (the host did not answer 200).")
            content_type = resp.headers.get("content-type", "").split(";")[0].strip().lower()
            if content_type not in ACCEPTED_TYPES:
                raise AnpRefused(422, "The DID document of this name was served as a kind of content this registry does not read.")
            if resp.headers.get("content-encoding", "identity").strip().lower() not in ("", "identity"):
                raise AnpRefused(422, "The DID document of this name was served compressed, and this registry reads it only as sent.")
            declared = resp.headers.get("content-length", "")
            if declared.isdigit() and int(declared) > MAX_BODY_BYTES:
                raise AnpRefused(422, "The DID document of this name is larger than this registry reads.")
            chunks: List[bytes] = []
            total = 0
            async for chunk in resp.aiter_raw():
                total += len(chunk)
                if total > MAX_BODY_BYTES:
                    raise AnpRefused(422, "The DID document of this name is larger than this registry reads.")
                chunks.append(chunk)
    body = b"".join(chunks)
    return FetchedDocument(body=body, sha256=hashlib.sha256(body).hexdigest(), content_type=content_type)


async def fetch_did_document(name: WbaName, *, resolver: Optional[Resolver] = None, own: Collection[str] = (), own_hosts: Collection[str] = (),
                             verify=True, port: int = 443, check: Callable[[str, Collection[str]], bool] = address_refused) -> FetchedDocument:
    """Read the DID document of a name: take a slot, resolve once, check every address, connect to a checked one. `own` are this registry's own
    addresses and `own_hosts` the host names it answers on (resolved here, inside the slot, with the name). `verify`, `port` and `check` are for
    the tests' local server (a loopback address is none a read may use); the route passes none of them."""
    sem = _semaphore()
    try:
        await asyncio.wait_for(sem.acquire(), SLOT_WAIT_SECONDS)
    except asyncio.TimeoutError:
        raise AnpRefused(429, "This registry is reading other DID documents just now. Try again shortly.") from None
    try:
        if own_hosts:
            own = frozenset(own).union(*[await own_addresses(host, resolver) for host in own_hosts])
        addresses = await (resolver or system_resolver)(name.host)
        if not addresses:
            raise AnpRefused(422, _NOT_RESOLVED)
        if any(check(a, own) for a in addresses):
            raise AnpRefused(422, "The host of this name answers on an address this registry does not connect to.")
        loop = asyncio.get_running_loop()
        deadline = loop.time() + FETCH_SECONDS
        for address in addresses:
            try:
                return await asyncio.wait_for(_read_one(name.host, address, port, name.path, verify), max(deadline - loop.time(), 0.05))
            except asyncio.TimeoutError:
                raise AnpRefused(422, "The DID document of this name was not read in time.") from None
            except (httpx.ConnectError, httpx.ConnectTimeout):
                continue
            except httpx.TimeoutException:
                raise AnpRefused(422, "The DID document of this name was not read in time.") from None
            except httpx.HTTPError:
                raise AnpRefused(422, "The DID document of this name could not be read over https.") from None
        raise AnpRefused(422, "The DID document of this name could not be read over https.")
    finally:
        sem.release()
