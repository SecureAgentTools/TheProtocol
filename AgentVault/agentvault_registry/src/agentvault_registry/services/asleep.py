"""V0691 91-SC: a network that was off costs nobody their time.

The loops that take something away on a date (the Guild's order reaper, the contract reaper, the sweep of agent payments) ask
`awake` first in every cycle. It keeps one row, registry_awake, with the last time this registry was seen running. When more
than ASLEEP_COUNTS_AFTER_MINUTES lie between that and now, the network was off: the time off is written to registry_asleep and
the dates of work that was running move by it (services/asleep_moves), once, before anything can lapse. While this cannot be
told (`awake` answers False) the loop sweeps nothing.
"""
from __future__ import annotations

import datetime as dt
import logging
import os
from typing import Dict, Optional, Set, Tuple

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

DEFAULT_MINUTES = 15
LEAST_MINUTES = 5                       # the loops come once a minute: less would count an ordinary pause as time off
FRESH = dt.timedelta(seconds=30)        # a younger stamp is left as it is: many workers ask, one write is enough


def threshold() -> Optional[dt.timedelta]:
    """ASLEEP_COUNTS_AFTER_MINUTES: from how long a gap the network counts as having been off (15, at least 5); 0: never."""
    try:
        minutes = int(str(os.getenv("ASLEEP_COUNTS_AFTER_MINUTES", DEFAULT_MINUTES)).strip())
    except ValueError:
        minutes = DEFAULT_MINUTES
    return dt.timedelta(minutes=max(minutes, LEAST_MINUTES)) if minutes > 0 else None


async def beat(db: AsyncSession) -> Optional[int]:
    """Look how long ago this registry was last seen, count the time off where it was long enough, and stamp: one transaction.
    Of two workers at the same moment the second waits for the row and finds a fresh stamp. Returns the number of the time off
    it counted, else None."""
    seen = (await db.execute(text("SELECT at, clock_timestamp() AS now FROM registry_awake WHERE id = 1"))).first()
    if seen is not None and dt.timedelta(0) <= seen.now - seen.at < FRESH:
        await db.rollback()
        return None
    await db.execute(text("INSERT INTO registry_awake (id, at) VALUES (1, clock_timestamp()) ON CONFLICT (id) DO NOTHING"))
    at = (await db.execute(text("SELECT at FROM registry_awake WHERE id = 1 FOR UPDATE"))).scalar_one()
    now = (await db.execute(text("SELECT clock_timestamp()"))).scalar_one()
    counted, moved, limit = None, [], threshold()
    if limit is not None and now - at > limit:
        counted, moved = await _count(db, at, now)
    await db.execute(text("UPDATE registry_awake SET at = clock_timestamp() WHERE id = 1"))
    await db.commit()
    if counted is not None:
        from . import chat_service
        chat_service.spawn(tell(at, now, moved), what=f"the notices of time off {counted}")
    return counted


def off_since_sql(since: str) -> str:
    """SQL for how long this registry was off after the moment `since` (an interval, 0 where it was not): for a limit that counts
    days from something that happened and has no date of its own. `since` names a column, never a value from outside."""
    return (f"COALESCE((SELECT SUM(a.until_at - GREATEST(a.from_at, {since})) FROM registry_asleep a WHERE a.until_at > {since}), "
            "INTERVAL '0')")


async def _count(db: AsyncSession, from_at: dt.datetime, until_at: dt.datetime) -> Tuple[int, list]:
    """Record one time off, move the dates of running work by it and write that into each work's history, in the caller's
    transaction."""
    from . import asleep_moves
    number = (await db.execute(text("INSERT INTO registry_asleep (from_at, until_at) VALUES (:f, :u) RETURNING id"),
                               {"f": from_at, "u": until_at})).scalar_one()
    moved = await asleep_moves.shift(db, from_at, until_at)
    await asleep_moves.note(db, moved, from_at, until_at)
    await db.execute(text("UPDATE registry_asleep SET moved = :n WHERE id = :i"), {"n": len(moved), "i": number})
    logger.warning("[ASLEEP] this registry was off from %s to %s: %s date(s) of running work moved (time off %s)",
                   from_at, until_at, len(moved), number)
    return int(number), moved


def _span(off: dt.timedelta) -> str:
    """A time off as a person says it."""
    minutes = int(off.total_seconds() // 60)
    if minutes < 120:
        return f"{minutes} minutes"
    hours = round(minutes / 60)
    return f"{hours} hours" if hours < 48 else f"{round(hours / 24)} days"


async def tell(from_at: dt.datetime, until_at: dt.datetime, moved: list) -> None:
    """Once the move is committed: the audit log's one row for this time off, and one notice for each person whose running work
    got a new date, however many works that are. Never raises."""
    from ..background_tasks import push_notify
    from ..database import get_db_context
    from .admin_audit import log_registry_action
    changed = [m for m in moved if m.after != m.before]
    try:
        async with get_db_context() as db:
            await log_registry_action(db, action="time_off", details={
                "from": from_at.isoformat(), "until": until_at.isoformat(), "dates": len(changed)})
            await db.commit()
            owners = dict((await db.execute(text(
                "SELECT did, creator_developer_id FROM agents WHERE did = ANY(:d) AND creator_developer_id IS NOT NULL"),
                {"d": sorted({d for m in changed for d in m.sides if d})})).all())
        works: Dict[int, Set[Tuple[str, str]]] = {}
        for m in changed:
            for did in m.sides:
                if did in owners:
                    works.setdefault(owners[did], set()).add((m.rail, m.ref))
        for developer, mine in sorted(works.items()):
            await push_notify.notify(
                "work.dates_moved", [developer], title="Dates moved", click="/ui#/desk",
                message=f"This network was off for {_span(until_at - from_at)}. Your running work has that much more time: "
                        f"{len(mine)} date{'' if len(mine) == 1 else 's'} moved.")
    except Exception:  # noqa: BLE001: the dates are moved and written; only the telling failed
        logger.warning("[ASLEEP] the notices of the time off from %s were not all sent", from_at, exc_info=True)


async def awake() -> bool:
    """What a loop asks first: True once the time off, if there was any, is counted, so that it may sweep. A frozen registry counts
    as off: nothing is swept and the stamp stays where it is, so that the whole freeze is counted once it is over."""
    from ..database import get_db_context
    from ..middleware import readonly_mode
    if readonly_mode.frozen():
        return False
    try:
        async with get_db_context() as db:
            await beat(db)
        return True
    except Exception:  # noqa: BLE001: nothing is taken away while it is not known whether the network was off
        logger.error("[ASLEEP] it could not be told whether this registry was off: nothing is swept in this cycle", exc_info=True)
        return False
