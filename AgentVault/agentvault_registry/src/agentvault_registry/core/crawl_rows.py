"""Which hosts are a crawl's word and no administrator's (V0688 87-CR).

A peer row that a crawl wrote (the topology walk, the registry-card fan-out; `peer_credentials.crawl_written`) holds an address another
registry LISTED, so a dial of it is a dial of an address a peer chose. The reader's `row` mode (core/peer_reader.py) asks this module, for each
request, whether the host it is about to dial belongs to such a row:

    OWN    the host is no crawl-written row's host, or an administrator's row has the same host: the request goes out as an operator's dial of
           an administrator's row always has
    CRAWL  the host is a crawl-written row's host and no administrator's row has it: the request goes through the outbound guard (a public
           address, pinned) or, for a sibling on this host, to this host's own public address

`decide(host)` is a set lookup on a copy of the peer rows held for REFRESH_SECONDS. The set is the hosts of every row a crawl wrote (whatever its
status) less the hosts of the rows an administrator set that are ACTIVE: a row that is pending, rejected or inactive is no administrator's word for a
host, so a developer's request for a peer row (even one that was never approved) takes no host out of it. A refresh reads the rows in a short session of its own
(READ_TIMEOUT_SECONDS) and is asked for again at once after a crawl writes a row or an administrator confirms one (`invalidate`). The copy is
of EVERY peer row, whatever its status: a row that is inactive or waiting still names its host. The registry runs several workers, each with
its own copy, so the writer also says so on the websocket manager's Redis channel (`announce`, topic `crawl:rows`): every worker that hears
it invalidates its own copy, and a worker subscribes in the background when it first reads (and again at each refresh, which heals a listener
that died) and reads once more after a fresh subscription, so a row written before it was listening is not missed. A read that was under way
when the rows changed is discarded (the generation moved), never kept as current. REFRESH_SECONDS stays as the fallback for a word that never
arrived (no Redis, a failed publish: Redis delivers each word once). When the rows
cannot be read the last good set stands, and a process that never read them decides OWN for every host: a registry that cannot read its own
database is not one that refuses every peer. Each failed read is counted (crawl_rows_unreadable_total) and said once per WARN_EVERY_SECONDS.

A host is compared in one form (core/host_names.canonical_host: ASCII through the IDNA codec httpx writes a request with, lowercase, no trailing
dot) wherever it is read from: the rows, the reach check's candidate and the request's host. It is taken as written in the row and as the dial turns it
by NAME (core/host_names.internal_host_name: the name rules of routers/teg_integration._to_internal_mtls_url; that function's resolver step changes the
port and never the host, so the set needs no resolver and the event loop runs none). A port decides nothing here: one host, one answer.

Building the set never aborts: a row that raises (an address urlsplit refuses) is skipped and counted (crawl_rows_row_skipped_total). A process that has
not read the rows yet reads them once, whoever asks first: the other decisions wait for that one read (single-flight).
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import logging
import time
from typing import Any, Iterable, Mapping
from urllib.parse import urlsplit

from . import own_addresses
from .host_names import canonical_host, internal_host_name

logger = logging.getLogger(__name__)

__all__ = ["ADMIN_STATUS", "CRAWL", "OWN", "REFRESH_SECONDS", "announce", "candidate", "count_write_refused", "decide", "hosts", "hosts_from_rows",
           "invalidate", "same_host_address", "SAME_HOST_PORTS"]

OWN = "own"
CRAWL = "crawl"
ADMIN_STATUS = "ACTIVE"       # a row an administrator set speaks for its host only while it is in this status

REFRESH_SECONDS = 60.0         # a copy of the peer rows is this old at most
RETRY_SECONDS = 10.0           # after a failed read, the next read is this far off
READ_TIMEOUT_SECONDS = 3.0     # one read of the rows, in a session of its own
WARN_EVERY_SECONDS = 3600.0    # a failed read is said once in this time (the counter counts every one)
ANNOUNCE_TIMEOUT_SECONDS = 2.0   # a writer waits this long, at most, for the channel to take its word
SUBSCRIBE_TIMEOUT_SECONDS = 5.0  # the background subscription of a worker

# the two ports a sibling on this host is served on through the host's public address: the console (443) and the federation lane (8443)
# (the guard's own-address rule reads the same pair: core/own_addresses)
SAME_HOST_PORTS = own_addresses.SAME_HOST_PORTS

try:  # pragma: no cover - import guard, as in outbound_guard
    from prometheus_client import Counter as _Counter

    CRAWL_ROWS_UNREADABLE_TOTAL = _Counter(
        "crawl_rows_unreadable_total",
        "Reads of the peer rows that the crawl-row decision could not complete (the last good set stood, or every host was decided as an "
        "administrator's)",
    )
except Exception:  # pragma: no cover - metrics never decide a dial
    CRAWL_ROWS_UNREADABLE_TOTAL = None

try:  # pragma: no cover - import guard, as above
    CRAWL_ROW_WRITE_REFUSED_TOTAL = _Counter(
        "crawl_row_write_refused_total",
        "Peer rows a crawl did not write because the node was listed and not reached the way a crawl-written row is dialled",
        ["source", "reason"],
    )
except Exception:  # pragma: no cover - metrics never decide a write
    CRAWL_ROW_WRITE_REFUSED_TOTAL = None

try:  # pragma: no cover - import guard, as above
    CRAWL_ROWS_ANNOUNCE_TOTAL = _Counter(
        "crawl_rows_announce_total",
        "Words to the other workers that the peer rows changed (sent: Redis took it; failed: Redis is there and did not; no_redis: this worker "
        "alone)",
        ["result"],
    )
except Exception:  # pragma: no cover - metrics never decide a dial
    CRAWL_ROWS_ANNOUNCE_TOTAL = None

try:  # pragma: no cover - import guard, as above
    CRAWL_ROW_SKIPPED_TOTAL = _Counter(
        "crawl_rows_row_skipped_total",
        "Peer rows the crawl-row set skipped because reading their address raised (the rest of the set was built)",
    )
except Exception:  # pragma: no cover - metrics never decide a dial
    CRAWL_ROW_SKIPPED_TOTAL = None

try:  # pragma: no cover - import guard, as above
    CRAWL_ROWS_READ_DROPPED_TOTAL = _Counter(
        "crawl_rows_read_dropped_total",
        "Reads of the peer rows that were dropped because the rows changed while they were read (the next decision reads again)",
    )
except Exception:  # pragma: no cover - metrics never decide a dial
    CRAWL_ROWS_READ_DROPPED_TOTAL = None

_hosts: frozenset = frozenset()
_first_task: Any = None         # the one first read of a process that has never read the rows, shared by every decision that asks meanwhile
_skipped_warned_at: float = float("-inf")
_generation: int = 0            # moves with every invalidate: a read that began before it is not current
_subscribe_task: Any = None
_announce_warned_at: float = float("-inf")
_read_at: float = 0.0           # when the rows were last read (or asked for, while that read is under way)
_next_try_at: float = 0.0       # a process that never read them tries again no sooner than this
_ever_read: bool = False
_warned_at: float = float("-inf")
_candidates: contextvars.ContextVar = contextvars.ContextVar("crawl_row_candidates", default=frozenset())


def _bump(counter: Any, **labels: str) -> None:
    if counter is None:
        return
    try:
        (counter.labels(**labels) if labels else counter).inc()
    except Exception:  # noqa: BLE001 - bookkeeping never changes a decision
        pass


def _row_hosts(address: Any) -> set:
    """A row's host as written and as the dial turns it by name, each in the canonical form. Raises for an address urlsplit refuses."""
    host = urlsplit(str(address).strip()).hostname
    if not host:
        return set()
    return {h for h in (canonical_host(host), canonical_host(internal_host_name(host))) if h}


def _skipped(exc: BaseException) -> None:
    global _skipped_warned_at
    _bump(CRAWL_ROW_SKIPPED_TOTAL)
    now = time.monotonic()
    if now - _skipped_warned_at >= WARN_EVERY_SECONDS:
        _skipped_warned_at = now
        logger.warning("[crawl-rows] a peer row was skipped while the set was built (%s); the counter crawl_rows_row_skipped_total counts each",
                       type(exc).__name__)


def hosts_from_rows(rows: Iterable[Any]) -> frozenset:
    """The hosts of the rows a crawl wrote (any status), less the hosts of the rows an administrator set that are ACTIVE (a host as written in the row
    and as the dial turns it by name, in the canonical form). A row that raises is skipped and counted; the set is always built."""
    from .peer_credentials import crawl_written
    crawl, admin = set(), set()
    for row in rows:
        try:
            read = row.get if isinstance(row, Mapping) else (lambda key: getattr(row, key, None))
            address = read("base_url")
            if not address:
                continue
            found = _row_hosts(address)
            if crawl_written(row):
                crawl.update(found)
            elif str(read("status") or "").strip().upper() == ADMIN_STATUS:
                admin.update(found)
        except Exception as exc:  # noqa: BLE001 - one bad row never costs the others
            _skipped(exc)
    return frozenset(crawl - admin)


async def _fetch_rows() -> list:
    from sqlalchemy import select
    from ..database import get_db_context
    from ..models import PeerRegistry as P
    async with get_db_context() as db:
        return list((await db.execute(select(P.base_url, P.admin_contact_email, P.status))).all())


def _unreadable(exc: BaseException) -> None:
    global _warned_at
    if CRAWL_ROWS_UNREADABLE_TOTAL is not None:
        try:
            CRAWL_ROWS_UNREADABLE_TOTAL.inc()
        except Exception:  # never let bookkeeping change the decision
            pass
    now = time.monotonic()
    if now - _warned_at >= WARN_EVERY_SECONDS:
        _warned_at = now
        logger.warning("[crawl-rows] the peer rows could not be read (%s): %s", type(exc).__name__,
                       f"keeping the last {len(_hosts)} hosts" if _ever_read else "every host is decided as an administrator's until they can")


async def _read(fetch, now) -> str:
    """One read of the rows into the set: "ok", "dropped" (the rows changed while they were read) or "failed" (the last set stands)."""
    global _hosts, _read_at, _next_try_at, _ever_read
    if fetch is None:
        _ensure_subscribed()     # the production read: this worker hears the other workers' words from now on
    gen = _generation
    try:
        rows = await asyncio.wait_for((fetch or _fetch_rows)(), READ_TIMEOUT_SECONDS)
        if gen != _generation:
            # the rows changed while they were read, and this read may predate the change: it is dropped (counted), the next decision reads again
            _bump(CRAWL_ROWS_READ_DROPPED_TOTAL)
            return "dropped"
        _hosts = hosts_from_rows(rows)
        _ever_read = True
        _read_at = now()
        return "ok"
    except Exception as exc:  # noqa: BLE001 - the last set stands (an empty one for a process that never read the rows)
        _unreadable(exc)
        if _ever_read:
            _read_at = now() - REFRESH_SECONDS + RETRY_SECONDS
        else:
            _next_try_at = now() + RETRY_SECONDS
        return "failed"


async def _first_read(fetch, now) -> str:
    """The first read of a process: one task for everyone who asks while it is under way (a decision waits for it, at most READ_TIMEOUT_SECONDS)."""
    global _first_task
    loop = asyncio.get_running_loop()
    task = _first_task
    if task is None or task.done() or task.get_loop() is not loop:
        task = _first_task = loop.create_task(_read(fetch, now))
    return await asyncio.shield(task)      # a caller that goes away does not cancel the read the others wait for


async def hosts(*, fetch=None, now=time.monotonic) -> frozenset:
    """The set of crawl-row hosts, refreshed when it is REFRESH_SECONDS old. A failed read keeps the last set."""
    global _read_at
    t = now()
    if _ever_read:
        if t - _read_at < REFRESH_SECONDS:
            return _hosts
        _read_at = t             # one reader at a time: the others use the last set while this read is under way
        await _read(fetch, now)
        return _hosts
    if t < _next_try_at:
        return _hosts
    for _ in range(2):           # a first read the rows' change made stale is dropped: ask once more
        if await _first_read(fetch, now) != "dropped":
            break
    return _hosts


def invalidate() -> None:
    """The rows changed (a crawl wrote one, an administrator confirmed one): read them again before the next decision, and drop any read
    that began before this call."""
    global _read_at, _generation
    _generation += 1
    _read_at = float("-inf")


def _count_announce(result: str) -> None:
    if CRAWL_ROWS_ANNOUNCE_TOTAL is None:
        return
    try:
        CRAWL_ROWS_ANNOUNCE_TOTAL.labels(result=result).inc()
    except Exception:  # noqa: BLE001 - bookkeeping never changes a decision
        pass


async def announce() -> None:
    """The rows changed here: invalidate this worker's copy and tell every other worker to invalidate theirs (the websocket manager's Redis
    channel, topic `crawl:rows`). Never raises; a word that does not reach the others costs them at most REFRESH_SECONDS."""
    global _announce_warned_at
    invalidate()
    try:
        from ..routers.websocket import manager
        took = await asyncio.wait_for(manager.announce_crawl_rows(), ANNOUNCE_TIMEOUT_SECONDS)
    except Exception as exc:  # noqa: BLE001 - the others read at their next refresh
        took = False
        now = time.monotonic()
        if now - _announce_warned_at >= WARN_EVERY_SECONDS:
            _announce_warned_at = now
            logger.warning("[crawl-rows] the other workers were not told that the peer rows changed (%s): they read them within %ds",
                           type(exc).__name__, int(REFRESH_SECONDS))
    _count_announce("no_redis" if took is None else "sent" if took else "failed")


def _ensure_subscribed() -> None:
    """Hear the other workers' words: a background task per worker, started at a read, never awaited by a decision."""
    global _subscribe_task
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    task = _subscribe_task
    if task is not None and not task.done() and task.get_loop() is loop:
        return
    _subscribe_task = loop.create_task(_subscribe())


async def _subscribe() -> None:
    try:
        from ..routers.websocket import manager
        fresh = await asyncio.wait_for(manager.crawl_rows_subscribe(), SUBSCRIBE_TIMEOUT_SECONDS)
    except Exception as exc:  # noqa: BLE001 - the age stands in for the words not heard
        logger.debug("[crawl-rows] the channel is not subscribed (%s): the copy is read at least every %ds", type(exc).__name__,
                     int(REFRESH_SECONDS))
        return
    if fresh:
        invalidate()     # a row written before this worker was listening is read now


_name = canonical_host


@contextlib.contextmanager
def candidate(host: str):
    """For the length of the block, in this task alone, `host` is decided as a crawl-written row's host: the row it would belong to is not
    written yet, and what a crawl is about to write is dialled the way it will be dialled once it is a row."""
    name = _name(host)
    token = _candidates.set(_candidates.get() | {name} if name else _candidates.get())
    try:
        yield
    finally:
        _candidates.reset(token)


def count_write_refused(source: str, reason: str) -> None:
    """A crawl listed a node, did not reach it and wrote no row for it (best effort, never raises)."""
    if CRAWL_ROW_WRITE_REFUSED_TOTAL is None:
        return
    try:
        CRAWL_ROW_WRITE_REFUSED_TOTAL.labels(source=source, reason=reason).inc()
    except Exception:  # noqa: BLE001
        pass


async def decide(host: str, *, fetch=None) -> str:
    """OWN or CRAWL for a request to `host`."""
    name = _name(host)
    if name and name in _candidates.get():
        return CRAWL
    return CRAWL if name and name in await hosts(fetch=fetch) else OWN


def same_host_address() -> str:
    """The address of this host as the world reaches it (the one `_crawl_get` dials for a sibling on this host); "" when it is not known."""
    from ..routers import agent_locations
    return agent_locations._get_host_public_ip()
