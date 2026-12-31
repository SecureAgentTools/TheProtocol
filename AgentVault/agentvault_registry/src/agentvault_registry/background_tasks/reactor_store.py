"""V0690 90-NF: where each reactor has read to and which events it has handled, kept by the registry too.

The reactors keep both in the cache (reactor_cursor:*, reactor_seen:*, reactor_base.py), and the cache has no disk. These are
the same two things in the database (migration 0347): written beside the cache and read beside it. Every function is fail-open,
as the cache reads and writes are: what cannot be asked is None, and a reactor never stops for it.

One row per reactor for the place; the handled ids are bounded by the reactor's own ring size.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Dict, Iterable, List, Optional, Tuple

from sqlalchemy import text

from agentvault_registry import database

logger = logging.getLogger(__name__)

# The ids beyond a reactor's ring size are cleared at its first write of a process and then after every so many ids.
_TRIM_EVERY = 32
_writes: Dict[str, int] = {}

# Handled ids wait a moment and go in one transaction: one write per event made a reactor that catches up after an outage
# several times slower (test_reactor_poller_v0686_e1.py, case a).
_WAIT_S = 0.2
_waiting: Dict[str, Dict[str, None]] = {}
_caps: Dict[str, int] = {}
_timers: Dict[str, asyncio.Task] = {}

# V0691: about sixty listeners start in the same second in every worker process, and each question to the database takes a
# connection of its own, so a registry with several workers and no pool setting filled its database at its start. Every read and
# write here passes one gate, so the store needs at most this many connections per process however many listeners there are.
_AT_ONCE = 4
_gate_of: Optional[Tuple[asyncio.AbstractEventLoop, asyncio.Semaphore]] = None


def _gate() -> asyncio.Semaphore:
    """The gate of the running loop: a semaphore serves only the loop it was first made to wait in."""
    global _gate_of
    loop = asyncio.get_running_loop()
    if _gate_of is None or _gate_of[0] is not loop:
        _gate_of = (loop, asyncio.Semaphore(_AT_ONCE))
    return _gate_of[1]


async def load_place(reactor: str) -> Optional[datetime]:
    """Up to where this reactor has read; None when nothing is kept or it cannot be asked."""
    try:
        async with _gate(), database.AsyncSessionLocal() as db:
            return (await db.execute(text("SELECT read_to FROM reactor_places WHERE reactor = :r"),
                                     {"r": reactor})).scalar_one_or_none()
    except Exception as exc:  # noqa: BLE001
        logger.debug("[Reactor:%s] its kept place could not be read: %s", reactor, exc)
        return None


async def save_place(reactor: str, read_to: datetime) -> None:
    """Keep the place. The later one stands: a worker that is behind never moves it back."""
    try:
        async with _gate(), database.AsyncSessionLocal() as db:
            await db.execute(text(
                "INSERT INTO reactor_places (reactor, read_to) VALUES (:r, :t) ON CONFLICT (reactor) DO UPDATE "
                "SET read_to = GREATEST(reactor_places.read_to, EXCLUDED.read_to), updated_at = now()"),
                {"r": reactor, "t": read_to})
            await db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.debug("[Reactor:%s] its place could not be kept: %s", reactor, exc)


async def load_seen(reactor: str, cap: int) -> Optional[List[str]]:
    """The handled ids, newest first, at most `cap`; None when it cannot be asked."""
    try:
        async with _gate(), database.AsyncSessionLocal() as db:
            rows = await db.execute(text(
                "SELECT event_id FROM reactor_seen WHERE reactor = :r ORDER BY seen_at DESC, event_id DESC LIMIT :n"),
                {"r": reactor, "n": int(cap)})
            return [str(row[0]) for row in rows.fetchall()]
    except Exception as exc:  # noqa: BLE001
        logger.debug("[Reactor:%s] its handled ids could not be read: %s", reactor, exc)
        return None


def note_soon(reactor: str, event_id: str, cap: int) -> None:
    """Keep this id as handled: written with its neighbours a moment from now, or before the place is next saved."""
    _waiting.setdefault(reactor, {})[str(event_id)] = None
    _caps[reactor] = cap
    loop = asyncio.get_running_loop()
    timer = _timers.get(reactor)
    if timer is None or timer.done() or timer.get_loop() is not loop:
        _timers[reactor] = loop.create_task(_flush_in_a_moment(reactor))


async def _flush_in_a_moment(reactor: str) -> None:
    while _waiting.get(reactor):
        await asyncio.sleep(_WAIT_S)
        await flush(reactor)


async def flush(reactor: Optional[str] = None) -> None:
    """Write what waits, of one reactor or of all."""
    for name in [reactor] if reactor else list(_waiting):
        ids = _waiting.pop(name, None)
        if ids:
            await note_seen(name, ids, _caps[name])


async def note_seen(reactor: str, event_ids: Iterable[str], cap: int) -> None:
    """Keep these ids as handled, and now and then drop what lies beyond `cap`."""
    ids = [str(i) for i in event_ids if i]
    if not ids:
        return
    try:
        async with _gate(), database.AsyncSessionLocal() as db:
            await db.execute(text(
                "INSERT INTO reactor_seen (reactor, event_id) VALUES (:r, :e) "
                "ON CONFLICT (reactor, event_id) DO UPDATE SET seen_at = now()"),
                [{"r": reactor, "e": event_id} for event_id in ids])
            since = _writes.get(reactor)
            trim = since is None or since + len(ids) >= _TRIM_EVERY
            if trim:
                await db.execute(text(
                    "DELETE FROM reactor_seen WHERE reactor = :r AND event_id IN (SELECT event_id FROM reactor_seen "
                    "WHERE reactor = :r ORDER BY seen_at DESC, event_id DESC OFFSET :n)"), {"r": reactor, "n": int(cap)})
            _writes[reactor] = 0 if trim else since + len(ids)
            await db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.debug("[Reactor:%s] its handled ids could not be kept: %s", reactor, exc)
