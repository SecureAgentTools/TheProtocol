"""One bounded reader for every answer another root gives this registry (V0688 87-FU2).

A federation call reads an answer the peer wrote: a card, a page of agent cards, the reply to a transfer leg. Until
this module most of those calls read it with no limit beyond httpx's per-phase timeout, so a peer (or a name that
only looks like one) could send a body of any size, or send it a byte a second and never trip a phase timeout. The
registry's own limit has to live where the bytes arrive, not in each caller, so it lives in the connection layer.

THE RULE
  * An answer is read through a client from client(...) and never longer than its class's cap. The count is on the
    bytes the caller will see: a gzip or deflate answer is inflated here, under the cap, so a small compressed body
    cannot become a large one (any other content coding is refused). A Content-Length over the cap refuses before
    the first byte; an answer with none (chunked) is counted as it arrives and refused at the cap.
  * ONE time limit covers the whole call: connecting, the request, the headers and the whole body. httpx's own
    timeout is per phase (each read of a body that keeps trickling in resets it); this is the total. It is never
    below the per-phase timeout the call site already set, so a call that completes today is not cut shorter by it.
  * A redirect is never followed. The 3xx comes back as it is, a status the caller did not ask for.
  * The mTLS settings pass through as the call site builds them today: verify (True, a CA path or an SSLContext),
    cert (the SVID pair) and limits go to the connection layer unchanged.
  * A refusal is a PeerAnswerRefused, an httpx.RequestError (a call site's existing handlers for a failed request
    handle it with no change), counted in peer_answer_refused_total{site, reason}, logged once at WARNING with the
    site and the class of refusal. Its text is fixed: it carries nothing the peer wrote, no address, no body.
  * Two modes. "operator": the address is a peer row an administrator approved (or this registry's own parent), so
    the guard's address decision does not apply (a same-host peer is dialled on an internal address, which is how
    federation works here); only the bound does. "guarded": the address came from a request body, an invitation, a
    card or a peer's own answer, so the whole outbound guard applies as well (core/outbound_guard: every resolved
    address public, the connection pinned to a checked address, `Connection: close`). A third, "row" (V0688 87-CR): the address is a
    peer row's, and a crawl may have written the row: each request asks core/crawl_rows whether its host is a crawl-written row's host
    (and no administrator's). If not, it goes out as "operator" does. If so, the guard judges the name: a public address is dialled
    pinned, a name that resolves to a private address on port 443 or 8443 is dialled at this host's own public address with the name
    as Host and as the TLS server name (a sibling on this host), and anything else is refused (crawl_row_private, crawl_row_port).

THE CLASSES (the table below is the default; each class's cap and total time take an env override)
    PEER_READER_<CLASS>_MAX_BYTES        the cap in bytes, a whole number above 0
    PEER_READER_<CLASS>_TOTAL_SECONDS    the total time in seconds, a number above 0
An override that is not such a number is ignored (the default stands) and logged once. The environment is read when
a client is built, so a cap that bites on a node is raised in its env file and the container recreated: no build.

FOR A CALL SITE
    async with peer_reader.client("federation_sync", cls="D1", mode="operator", timeout=15.0, **cfg) as client:
        resp = await client.get(url)                        # as before; the answer is bounded
    page:   peer_reader.client(SITE, cls="D2", mode="operator", page="registry_cards", ...)
    data = await peer_reader.fetch_json(client, "GET", url)    # status 200 and JSON, or PeerAnswerRefused
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import json
import logging
import os
import zlib
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

import httpx

from . import crawl_rows, outbound_guard
from .tls_client import client_cert_verify

logger = logging.getLogger(__name__)

__all__ = [
    "BoundedTransport", "CLASSES", "MODES", "PAGES", "Page", "PeerAnswerRefused", "PeerAnswerTooSlow", "PeerClient", "REASONS",
    "ReadClass", "bound_to_any", "client", "fetch_json", "limits_for", "page_cap", "peer_request", "read_json",
    "under_peer_base",
]

MODES = ("operator", "guarded", "row")

# The classes of refusal: the counter's `reason` label and the log line's (a fixed set, so the label stays small).
REASONS = (
    "too_large",   # the answer ran past the class's cap (Content-Length up front, or counted as it arrived)
    "too_slow",    # the whole call ran past the class's total time
    "encoded",     # a content coding this reader does not inflate (anything but gzip and deflate)
    "status",      # fetch_json: the peer answered a status other than the one asked for
    "not_json",    # fetch_json / read_json: the answer is not JSON
    "crawl_row_private",   # mode row: a crawl-written row's name does not resolve to a public address or to a sibling on this host
    "crawl_row_port",      # mode row: a crawl-written row's name resolves to a private address and the port is not 443 or 8443
)

OVERHEAD_BYTES = 1024 * 1024          # a page's envelope, the headers of its items and its paging fields
_ACCEPT_ENCODING = "gzip, deflate"
_DEFAULT_LIMITS = httpx.Limits(max_connections=100, max_keepalive_connections=20)

try:  # pragma: no cover - import guard, as in outbound_guard
    from prometheus_client import Counter as _Counter

    PEER_ANSWER_REFUSED_TOTAL = _Counter(
        "peer_answer_refused_total",
        "Answers from another root the bounded reader refused (too large, too slow, a content coding it does not "
        "inflate, a status or a body that is not what the call asked for), by calling site and class of refusal",
        ["site", "reason"],
    )
except Exception:  # pragma: no cover - metrics never decide a read
    PEER_ANSWER_REFUSED_TOTAL = None

try:  # pragma: no cover - import guard, as above
    CRAWL_ROW_PATH_TOTAL = _Counter(
        "crawl_row_path_total",
        "Requests of a mode-row client to the host of a crawl-written peer row, by calling site and the way they went: public (the guard's "
        "pinned address), same_host (this host's own public address) or refused",
        ["site", "path"],
    )
except Exception:  # pragma: no cover - metrics never decide a read
    CRAWL_ROW_PATH_TOTAL = None


@dataclass(frozen=True)
class ReadClass:
    """What a place reads decides its limits. `max_bytes` None means derived per place (page_cap)."""
    name: str
    max_bytes: Optional[int]
    total_seconds: float
    reads: str
    derivation: str


# The default limits, and where each came from. Every number here is a default: PEER_READER_<CLASS>_* overrides it.
# The override names are written out here so that the switch scan sees each one (config/switches.json).
_CAP_SETTING = {"D1": "PEER_READER_D1_MAX_BYTES", "D2": "PEER_READER_D2_MAX_BYTES", "A1": "PEER_READER_A1_MAX_BYTES",
                "R1": "PEER_READER_R1_MAX_BYTES", "S1": "PEER_READER_S1_MAX_BYTES", "F1": "PEER_READER_F1_MAX_BYTES"}
_TIME_SETTING = {"D1": "PEER_READER_D1_TOTAL_SECONDS", "D2": "PEER_READER_D2_TOTAL_SECONDS", "A1": "PEER_READER_A1_TOTAL_SECONDS",
                 "R1": "PEER_READER_R1_TOTAL_SECONDS", "S1": "PEER_READER_S1_TOTAL_SECONDS", "F1": "PEER_READER_F1_TOTAL_SECONDS"}
CLASSES: Dict[str, ReadClass] = {
    "D1": ReadClass(
        "D1", 1024 * 1024, 12.0,
        "a small signed or status document: a registry card, a JWKS, a policy-compliance answer, a sync watermark, a "
        "manifest, a probe, an FX rate, a credential key",
        "1 MB is the cap frame_fee_check already reads its two documents under (MAX_BYTES), 32 times the 32 KB the "
        "card validator allows one card; 12 s is its TOTAL_SECONDS"),
    "D2": ReadClass(
        "D2", None, 30.0,
        "a page or a list: the agent-cards page, the registry-cards fan-out, a peer's guild board, the tickers, the "
        "directory relay, a peer's federation listings",
        "per page (PAGES below): the page's own item limit times the per-item cap, plus 1 MB of envelope; each page "
        "names where its two numbers come from"),
    "A1": ReadClass(
        "A1", 256 * 1024, 20.0,
        "the answer to a command: a transfer leg, a lock, a bid, a submit, a stake, a notice, a credential, a slash "
        "request, a revoke, a chat post or join, an invitation, a finalize, a canary fire, a mail relay, a callback",
        "a command's answer is a status and a small receipt (a few KB measured on the sandbox's pair proof); 256 KB "
        "is 64 times a receipt and the same order as the largest request body these routes accept"),
    "R1": ReadClass(
        "R1", None, 60.0,
        "data another registry is asked for by POST: a read of its books under an audit grant, the relayed backlog list",
        "per page (PAGES): the read's own item limit times a per-item size, plus 1 MB of envelope. 60 s for the first byte and in all: "
        "the answering registry builds the whole answer and writes its log row before it sends the first byte (22 s measured for 37 MB)"),
    "S1": ReadClass(
        "S1", 2 * 1024 * 1024, 30.0,
        "a streamed file: a peer's logo",
        "registry_logos.MAX_BYTES (the cap the logo fetch already enforced as it streamed)"),
    "F1": ReadClass(
        "F1", 5 * 1024 * 1024 + 64 * 1024, 60.0,
        "a file a member of a room or thread sent, fetched from its home or the room's host: a chat attachment",
        "the chat attachment cap (chat_media.MAX_BYTES, CHAT_MEDIA_MAX_BYTES, 5 MB) plus 64 KB, so a file at the cap "
        "still reaches the caller's own 413; the site passes the live cap (max_bytes=); 60 s is four times the 15 s "
        "a chat leg waits for a first byte (chat_federation.DELIVER_TIMEOUT_S), for a body of up to 5 MB"),
}


@dataclass(frozen=True)
class Page:
    """A D2 place's page: `items` (None: the caller passes its own limit as items=) times `per_item`, plus the
    envelope. `derivation` says where each number comes from."""
    items: Optional[int]
    per_item: int
    derivation: str


_CARD_BYTES = 32 * 1024     # services/registry_card_validator.MAX_CARD_BYTES: the cap a card document is validated under

PAGES: Dict[str, Page] = {
    "audit_read": Page(
        10_000, 6 * 1024,
        "audit_grants.TX_CAP, the most ledger events one read under a grant serves, at 6 KB each; a whole account's export is "
        "answered under the same cap (37 MB measured for 16,407 agents)"),
    "backlog_read": Page(
        200, 32 * 1024,
        "backlog.PAGE_MAX items, each with its longest texts (a problem of 6,000 and a proof of 4,000 characters) in 3 bytes a character"),
    "agent_cards_page": Page(
        None, _CARD_BYTES,
        "items: FEDERATION_SYNC_PAGE_LIMIT (default 2000, clamped 100 to 20000, federation_sync._sync_page_limit), the "
        "caller passes it; per item: 32 KB, the card-document cap of the validator (the largest agent card measured on "
        "sbx-alpha is 4,757 B of 52,733, the mean 1,594 B). Default: 2000 x 32 KB + 1 MB = 65 MB"),
    "agent_cards_query": Page(
        None, _CARD_BYTES,
        "items: the `limit` the caller asks the peer for (federation_helper.query_peer_registry); per item as "
        "agent_cards_page"),
    "registry_cards": Page(
        1000, _CARD_BYTES,
        "items: 1000 registries, a network ceiling (the route has no page; a frame list is tens); per item: 32 KB, "
        "the cap the registry-card validator enforces on every card it takes (MAX_CARD_BYTES). 1000 x 32 KB + 1 MB"),
    "federation_listings": Page(
        1000, _CARD_BYTES,
        "the trusted-registries and topology maps of a peer: one entry per registry, 1000 as registry_cards, each "
        "entry at most a registry card (32 KB)"),
    "delegations_for_issuer": Page(
        1000, 4 * 1024,
        "the live credentials one peer holds for one issuer: 1000 rows, each a credential's status (about 1 KB, 4 KB "
        "with room)"),
    "guild_board": Page(
        500, 16 * 1024,
        "a peer's open Guild orders: 500 orders, each an order's brief and terms (16 KB with room)"),
    "venue_listings": Page(
        500, 4 * 1024,
        "a venue's listings and recent trades (the tickers' source): 500 rows of about 1 KB, 4 KB with room"),
    "directory_page": Page(
        1000, 8 * 1024,
        "the parent's Directory read relayed to a console: 1000 entries of at most 8 KB"),
}


class PeerAnswerRefused(httpx.RequestError):
    """The bounded reader refused an answer. `site` is the calling site's name, `reason` one of REASONS. The text
    names no address and carries nothing the peer wrote. `status` is the answer's status where one had come
    (too_large, encoded): the answer is not read, but it was given (V0691 90-SM C18)."""

    def __init__(self, site: str, reason: str, *, request: Optional[httpx.Request] = None, detail: str = "",
                 status: Optional[int] = None) -> None:
        self.site = site
        self.reason = reason
        self.status = status
        text = f"peer answer refused: site={site} reason={reason}"
        super().__init__(f"{text} {detail}".strip(), request=request)


class PeerAnswerTooSlow(PeerAnswerRefused, httpx.ReadTimeout):
    """The whole call ran past its class's total time. It is a refusal like the others (reason too_slow) and it is also the read
    timeout it is: a handler a call site wrote for httpx's timeouts (the canary's `timeout`, a sync's retry) reads it as one, as it
    did before the call had a total time."""


# What stands where a caller keeps the answer's text and the reader refused it after the status had come (V0691 90-SM)
ANSWER_NOT_READ = "The answer's text was not read: it is over the size limit, or in a coding that is not read."


def _refuse(site: str, reason: str, request: Optional[httpx.Request] = None, detail: str = "",
            status: Optional[int] = None) -> PeerAnswerRefused:
    """Count and log one refusal; return the exception for the caller to raise."""
    if PEER_ANSWER_REFUSED_TOTAL is not None:
        try:
            PEER_ANSWER_REFUSED_TOTAL.labels(site=site, reason=reason).inc()
        except Exception:  # never let bookkeeping change the decision
            pass
    logger.warning("[peer-reader] refused an answer: site=%s reason=%s", site, reason)
    kind = PeerAnswerTooSlow if reason == "too_slow" else PeerAnswerRefused
    return kind(site, reason, request=request, detail=detail, status=status)


# --- limits ---------------------------------------------------------------------------------------------------

_warned: set = set()


def _env_number(name: str, whole: bool) -> Optional[float]:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return None
    try:
        value = int(raw.strip()) if whole else float(raw.strip())
        if value > 0 and value == value and value != float("inf"):
            return value
    except ValueError:
        pass
    if name not in _warned:
        _warned.add(name)
        logger.warning("[peer-reader] %s is not a number above 0: ignored, the default stands", name)
    return None


def page_cap(items: int, per_item: int, overhead: int = OVERHEAD_BYTES) -> int:
    """The cap of a page: its item limit times the per-item cap the receiving side enforces, plus the envelope."""
    return int(items) * int(per_item) + int(overhead)


def _phase_seconds(timeout: Any) -> float:
    """The largest per-phase time a call site set (httpx.Timeout or a number), 0 when it set none or None."""
    if timeout is None or timeout is httpx.USE_CLIENT_DEFAULT:
        return 0.0
    if isinstance(timeout, httpx.Timeout):
        return max((v for v in (timeout.connect, timeout.read, timeout.write, timeout.pool) if v is not None),
                   default=0.0)
    try:
        return max(0.0, float(timeout))
    except (TypeError, ValueError):
        return 0.0


def limits_for(cls: str, *, page: Optional[str] = None, items: Optional[int] = None, per_item: Optional[int] = None,
               max_bytes: Optional[int] = None, total_seconds: Optional[float] = None,
               timeout: Any = None) -> Tuple[int, float]:
    """(cap in bytes, total seconds) for a place of class `cls`. The environment wins, then what the site passed,
    then the class's default (a D2 place names its `page` in PAGES, and passes `items` when the page's limit is the
    caller's own). The total is never below the per-phase `timeout` the site already sets, unless the environment
    says so."""
    if cls not in CLASSES:
        raise ValueError(f"a peer read has a class from {sorted(CLASSES)}, not {cls!r}")
    spec = CLASSES[cls]
    cap_setting = _CAP_SETTING.get(cls)
    cap = _env_number(cap_setting, True)
    if cap is None:
        if max_bytes is not None:
            cap = int(max_bytes)
        elif spec.max_bytes is not None:
            cap = spec.max_bytes
        elif page is not None:
            if page not in PAGES:
                raise ValueError(f"a D2 place names a page from {sorted(PAGES)}, not {page!r}")
            spec_page = PAGES[page]
            n = items if items is not None else spec_page.items
            if n is None:
                raise ValueError(f"the page {page} takes its item limit from the caller: items=")
            cap = page_cap(n, per_item if per_item is not None else spec_page.per_item)
        else:
            raise ValueError(f"a {cls} place names its page: page= (one of PAGES)")
    time_setting = _TIME_SETTING.get(cls)
    total = _env_number(time_setting, False)
    if total is None:
        total = max(float(total_seconds) if total_seconds is not None else spec.total_seconds, _phase_seconds(timeout))
    return int(cap), float(total)


# --- the bound ------------------------------------------------------------------------------------------------

class _Inflater:
    """gzip or deflate, inflated under a byte budget: a small compressed body cannot become a large one."""

    def __init__(self, coding: str) -> None:
        self._coding = coding
        self._raw_tried = False
        self._d = zlib.decompressobj(16 + zlib.MAX_WBITS if coding == "gzip" else zlib.MAX_WBITS)
        self._first = True

    def feed(self, data: bytes, budget: int) -> Optional[List[bytes]]:
        """The inflated pieces of `data`, or None when they would pass `budget` bytes."""
        pieces: List[bytes] = []
        got = 0
        buf = data
        while True:
            try:
                out = self._d.decompress(buf, budget - got + 1)
            except zlib.error as exc:
                if self._first and self._coding == "deflate" and not self._raw_tried:
                    # a server that sends deflate without the zlib wrapper: httpx tries the raw stream as well
                    self._raw_tried = True
                    self._d = zlib.decompressobj(-zlib.MAX_WBITS)
                    continue
                raise httpx.DecodingError("the answer is not valid compressed data") from exc
            self._first = False
            got += len(out)
            if got > budget:
                return None
            if out:
                pieces.append(out)
            buf = self._d.unconsumed_tail
            if not out:
                break
        return pieces

    def finish(self, budget: int) -> Optional[bytes]:
        try:
            tail = self._d.flush()
        except zlib.error as exc:
            raise httpx.DecodingError("the answer is not valid compressed data") from exc
        return None if tail and len(tail) > budget else tail


class _BoundStream(httpx.AsyncByteStream):
    """The answer's body as the caller reads it: counted against the cap, against the call's deadline, inflated."""

    def __init__(self, inner: httpx.AsyncByteStream, *, site: str, request: httpx.Request, cap: int, deadline: float,
                 coding: Optional[str], status: Optional[int] = None) -> None:
        self._status = status
        self._inner = inner
        self._site = site
        self._request = request
        self._cap = cap
        self._deadline = deadline
        self._inflater = _Inflater(coding) if coding else None

    async def __aiter__(self):
        loop = asyncio.get_running_loop()
        total = 0
        it = self._inner.__aiter__()
        while True:
            left = self._deadline - loop.time()
            if left <= 0:
                raise _refuse(self._site, "too_slow", self._request)
            try:
                raw = await asyncio.wait_for(it.__anext__(), left)
            except StopAsyncIteration:
                break
            except (asyncio.TimeoutError, TimeoutError):
                raise _refuse(self._site, "too_slow", self._request)
            if self._inflater is None:
                total += len(raw)
                if total > self._cap:
                    raise _refuse(self._site, "too_large", self._request, status=self._status)
                if raw:
                    yield raw
                continue
            pieces = self._inflater.feed(raw, self._cap - total)
            if pieces is None:
                raise _refuse(self._site, "too_large", self._request, status=self._status)
            for piece in pieces:
                total += len(piece)
                yield piece
        if self._inflater is not None:
            tail = self._inflater.finish(self._cap - total)
            if tail is None:
                raise _refuse(self._site, "too_large", self._request, status=self._status)
            if tail:
                yield tail

    async def aclose(self) -> None:
        await self._inner.aclose()


def _count_path(site: str, path: str) -> None:
    if CRAWL_ROW_PATH_TOTAL is not None:
        try:
            CRAWL_ROW_PATH_TOTAL.labels(site=site, path=path).inc()
        except Exception:  # never let bookkeeping change the decision
            pass


class _RowTransport(httpx.AsyncBaseTransport):
    """Mode row (V0688 87-CR): the connection layer for an address that is a peer row's, whoever wrote the row. Each request asks
    core/crawl_rows whether its host is a crawl-written row's host (and no administrator's):

      * no: the operator layer, as mode "operator" dials (a same-host peer on an internal address, which is how federation works here);
      * yes, and the guard accepts the name (every address it resolves to is public): the guard's layer, pinned to a checked address
        (counted `same_host` when the address is this host's own, `public` otherwise; this host's own address on a port other than 443 and
        8443 is refused as crawl_row_port, before any connection);
      * yes, and the name resolves to a private address, on port 443 or 8443: this host's own public address on the same port, the name
        as Host and as the TLS server name (what `_crawl_get` does for a sibling on this host); the private address is never dialled;
      * yes, and anything else: refused before any connection (crawl_row_private, crawl_row_port), counted under the site's name.
    """

    def __init__(self, site: str, *, operator: httpx.AsyncBaseTransport, guard: httpx.AsyncBaseTransport) -> None:
        self.site = site
        self._operator = operator
        self._guard = guard

    @staticmethod
    def _at_address(request: httpx.Request, address: str) -> httpx.Request:
        headers = request.headers.copy()
        headers["Connection"] = "close"            # a connection to an address is not kept for the next name that resolves to it
        headers["Host"] = request.url.netloc.decode("ascii")
        extensions = dict(request.extensions)
        if request.url.scheme == "https":
            extensions["sni_hostname"] = request.url.raw_host.decode("ascii")      # the certificate is checked for the NAME
        return outbound_guard._forward(request, request.url.copy_with(host=address), headers, extensions)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if await crawl_rows.decide(request.url.host) == crawl_rows.OWN:
            return await self._operator.handle_async_request(request)
        try:
            dest = await outbound_guard._decide(request.url, outbound_guard._resolve_timeout(request), False)
        except TimeoutError:
            raise httpx.ConnectTimeout("the destination's name did not resolve in time", request=request)
        if dest.refusal == "own_port":
            _count_path(self.site, "refused")
            outbound_guard.count_own(self.site, dest.port, "refused")
            raise _refuse(self.site, "crawl_row_port", request)
        if dest.refusal is None:
            _count_path(self.site, "same_host" if dest.own else "public")
            return await self._guard.handle_async_request(request)
        if dest.refusal == "private" and not dest.literal:
            if dest.port not in crawl_rows.SAME_HOST_PORTS:
                _count_path(self.site, "refused")
                outbound_guard.count_own(self.site, dest.port, "refused")
                raise _refuse(self.site, "crawl_row_port", request)
            address = crawl_rows.same_host_address()
            if address:
                _count_path(self.site, "same_host")
                outbound_guard.count_own(self.site, dest.port, "dialled")
                return await self._operator.handle_async_request(self._at_address(request, address))
        _count_path(self.site, "refused")
        raise _refuse(self.site, "crawl_row_private", request)

    async def aclose(self) -> None:
        await self._operator.aclose()


class BoundedTransport(httpx.AsyncBaseTransport):
    """An httpx transport that bounds every answer it carries: size, total time, content coding; never a redirect
    (the client above it is built with follow_redirects off). `inner` is the connection layer a test hands in (an
    httpx.MockTransport, or a real transport); without one it is built from verify, cert, trust_env and limits, as
    httpx builds it for a client, or, in mode "guarded", as the outbound guard builds it."""

    def __init__(self, site: str, *, mode: str, max_bytes: int, total_seconds: float,
                 inner: Optional[httpx.AsyncBaseTransport] = None, verify: Any = True, cert: Any = None,
                 trust_env: bool = True, limits: httpx.Limits = _DEFAULT_LIMITS, allow_private: bool = False,
                 own_ports: bool = False) -> None:
        if mode not in MODES:
            raise ValueError(f"a peer read is in mode {MODES}, not {mode!r}")
        self.site = outbound_guard._site_name(site)
        self.mode = mode
        self.max_bytes = int(max_bytes)
        self.total_seconds = float(total_seconds)
        if mode == "guarded":
            self._base: httpx.AsyncBaseTransport = outbound_guard.GuardedTransport(
                self.site, inner=inner, verify=verify, cert=cert, trust_env=trust_env, limits=limits,
                allow_private=allow_private, own_ports=own_ports)
        elif mode == "row":
            ctx = client_cert_verify(verify, cert)
            operator = inner if inner is not None else httpx.AsyncHTTPTransport(
                verify=ctx, cert=None if ctx is not verify else cert, trust_env=trust_env, limits=limits)
            self._base = _RowTransport(self.site, operator=operator, guard=outbound_guard.GuardedTransport(
                self.site, inner=operator, allow_private=allow_private))
        else:
            ctx = client_cert_verify(verify, cert)
            # a context that already holds the certificate pair is not given the pair again (httpx 0.28 warns of it)
            self._base = inner if inner is not None else httpx.AsyncHTTPTransport(
                verify=ctx, cert=None if ctx is not verify else cert, trust_env=trust_env, limits=limits)
        self._owns = inner is None or mode == "guarded"

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.total_seconds
        request.headers["Accept-Encoding"] = _ACCEPT_ENCODING   # the codings this reader inflates, and no others
        try:
            response = await asyncio.wait_for(self._base.handle_async_request(request), self.total_seconds)
        except (asyncio.TimeoutError, TimeoutError):
            raise _refuse(self.site, "too_slow", request)
        coding = (response.headers.get("content-encoding") or "identity").strip().lower()
        if coding in ("", "identity"):
            inflate: Optional[str] = None
        elif coding in ("gzip", "x-gzip"):
            inflate = "gzip"
        elif coding == "deflate":
            inflate = "deflate"
        else:
            await response.aclose()
            raise _refuse(self.site, "encoded", request, status=response.status_code)
        if inflate is None and request.method != "HEAD":          # a HEAD's Content-Length names a body it does not carry
            length = response.headers.get("content-length", "")
            if length.isdigit() and int(length) > self.max_bytes:
                await response.aclose()
                raise _refuse(self.site, "too_large", request, status=response.status_code)
        headers = httpx.Headers([(k, v) for k, v in response.headers.multi_items()
                                 if not (inflate and k.lower() == "content-encoding")])
        return httpx.Response(
            response.status_code, headers=headers, extensions=response.extensions,
            stream=_BoundStream(response.stream, site=self.site, request=request, cap=self.max_bytes,
                                deadline=deadline, coding=inflate, status=response.status_code))

    async def aclose(self) -> None:
        if self._owns:
            await self._base.aclose()


_REFUSED_KWARGS = ("transport", "mounts", "proxy", "proxies", "app")


class PeerClient(outbound_guard.AsyncClientBase):
    """An httpx.AsyncClient whose every request goes through BoundedTransport. It takes the client's keyword
    arguments (timeout, headers, auth, base_url, ...) and verify, cert, trust_env and limits for its connections. It
    never follows a redirect."""

    def __init__(self, site: str, *, cls: str, mode: str, page: Optional[str] = None, items: Optional[int] = None,
                 per_item: Optional[int] = None, max_bytes: Optional[int] = None, total_seconds: Optional[float] = None,
                 inner: Optional[httpx.AsyncBaseTransport] = None, verify: Any = True, cert: Any = None,
                 trust_env: bool = True, limits: httpx.Limits = _DEFAULT_LIMITS, allow_private: bool = False,
                 **kwargs: Any) -> None:
        for name in _REFUSED_KWARGS:
            if name in kwargs:
                raise TypeError(f"a peer client takes no {name}=: every request goes through its bounded transport")
        if "http2" in kwargs:
            raise TypeError("a peer client speaks HTTP/1.1")
        if kwargs.pop("follow_redirects", False) or "max_redirects" in kwargs:
            raise ValueError("a peer client never follows a redirect: a peer answers at its own address or not at all")
        cap, total = limits_for(cls, page=page, items=items, per_item=per_item, max_bytes=max_bytes,
                                total_seconds=total_seconds, timeout=kwargs.get("timeout"))
        transport = BoundedTransport(site, mode=mode, max_bytes=cap, total_seconds=total, inner=inner, verify=verify,
                                     cert=cert, trust_env=trust_env, limits=limits, allow_private=allow_private)
        self.site = transport.site
        self.cls = cls
        self.mode = mode
        self.max_bytes = cap
        self.total_seconds = total
        super().__init__(transport=transport, follow_redirects=False, **kwargs)

    async def send(self, request: httpx.Request, *, stream: bool = False, auth: Any = httpx.USE_CLIENT_DEFAULT,
                   follow_redirects: Any = httpx.USE_CLIENT_DEFAULT) -> httpx.Response:
        if follow_redirects is True:
            raise ValueError("a peer client never follows a redirect")
        return await super().send(request, stream=stream, auth=auth, follow_redirects=False)


def client(site: str, *, cls: str, mode: str, **kwargs: Any) -> PeerClient:
    """The client a call site builds in place of httpx.AsyncClient(...): the same keyword arguments, every answer
    bounded by `cls`'s limits, refusals counted under `site`. A D2 place also names its page: page= (one of PAGES)."""
    return PeerClient(site, cls=cls, mode=mode, **kwargs)


async def peer_request(method: str, url: Any, *, site: str, cls: str, mode: str, timeout: Any = 10.0,
                       verify: Any = True, cert: Any = None, page: Optional[str] = None, items: Optional[int] = None,
                       per_item: Optional[int] = None, inner: Optional[httpx.AsyncBaseTransport] = None,
                       **kwargs: Any) -> httpx.Response:
    """One bounded request on a client of its own, for a call site that makes one call. The keyword arguments are
    build_request's; the response is read."""
    async with PeerClient(site, cls=cls, mode=mode, page=page, items=items, per_item=per_item, timeout=timeout,
                          verify=verify, cert=cert, inner=inner) as c:
        return await c.request(method, url, **kwargs)


def peer_request_sync(method: str, url: Any, *, site: str, cls: str, mode: str, **kwargs: Any) -> httpx.Response:
    """peer_request for a call site that is not async (agent_spire's proxy calls). It runs on a thread of its own with its
    own event loop, so a loop running in the caller's thread is no obstacle, and it blocks the caller as the sync client did.
    The response is read; a refusal is raised here as PeerAnswerRefused."""
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, peer_request(method, url, site=site, cls=cls, mode=mode, **kwargs)).result()


def read_json(response: httpx.Response, *, site: str = "peer_reader") -> Any:
    """The JSON of an answer already read, or PeerAnswerRefused(not_json) with no word of the answer in it."""
    try:
        return json.loads(response.content)
    except (ValueError, UnicodeDecodeError):
        raise _refuse(site, "not_json", response.request if response._request is not None else None)


async def fetch_json(client_: PeerClient, method: str, url: Any, *, ok: Tuple[int, ...] = (200,),
                     **kwargs: Any) -> Any:
    """One request for a JSON document, as frame_fee_check reads its two: the status must be one of `ok` (else
    PeerAnswerRefused(status), the status number the only thing it says) and the body must be JSON (else not_json)."""
    response = await client_.request(method, url, **kwargs)
    if response.status_code not in ok:
        raise _refuse(client_.site, "status", response.request, detail=f"HTTP {int(response.status_code)}")
    return read_json(response, site=client_.site)


# --- the address a call names, bound to a peer's row ---

_DEFAULT_PORTS = {"http": 80, "https": 443}


def _address_of(url: Any, *, strict: bool) -> Optional[Tuple[str, str, int, Tuple[str, ...]]]:
    """(scheme, host, port, path segments) of an absolute http(s) URL in one form, or None for anything that is not
    plainly one. Refused whole, so no two parsers can read it two ways: a character a URL does not carry (a space or
    control character, a backslash, anything beyond ASCII), a user part, a host with an escape in it, an escaped dot,
    slash or backslash in the path, a `.`, `..` or empty segment, a port that is not a number. `strict` is for the
    address a caller supplied (taken as written); a row's own value is trimmed first."""
    if not isinstance(url, str):
        return None
    text = url if strict else url.strip()
    if not text or any(ord(c) <= 0x20 or ord(c) >= 0x7F or c == "\\" for c in text):
        return None
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if scheme not in _DEFAULT_PORTS or not host or "%" in host or "@" in parts.netloc:
        return None
    path = parts.path
    lowered = path.lower()
    if any(escape in lowered for escape in ("%2e", "%2f", "%5c")) or "//" in path:
        return None
    segments = tuple(path.strip("/").split("/")) if path.strip("/") else ()
    if any(segment in (".", "..") for segment in segments):
        return None
    return scheme, host, port if port is not None else _DEFAULT_PORTS[scheme], segments


def under_peer_base(url: Any, base: Any) -> bool:
    """Whether `url` names the registry whose base address is `base`, or a path under its own: the same scheme, the same
    host and the same port (a port left out is the scheme's own), and the base's path segment by segment, never as a
    string prefix. A host that only begins with the peer's (`peer.example.attacker.test`), a user part
    (`peer.example@attacker.test`), another port, a host with a dot after it and every form that two parsers could read
    two ways are not the peer; a host in capitals is. Never raises."""
    named, own = _address_of(url, strict=True), _address_of(base, strict=False)
    if named is None or own is None:
        return False
    return named[:3] == own[:3] and named[3][:len(own[3])] == own[3]


def bound_to_any(url: Any, bases: Any) -> bool:
    """Whether `url` is under the base address of one of `bases` (the ACTIVE peers' rows): `under_peer_base`."""
    return any(under_peer_base(url, base) for base in (bases or ()))
