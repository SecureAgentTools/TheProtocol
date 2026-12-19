"""V0686 86-E1: the local insert order of foreign_events (`local_seq`), so a reader can follow the copy of a peer's events with a cursor.

WHY: the copy keeps each event's seq on the PEER's store (`source_seq`) and the time it was copied (`replicated_at`), and neither is an order
of insertion HERE. The reactors' backstop polls `/events/foreign` by the event's own timestamp, which moves only on an event of the
reactor's own type and is unsafe when events arrive late (the export route's docstring says so of the same cursor). `local_seq` is drawn from
`foreign_events_local_seq` when a row is inserted, so "rows after N" is a cursor, bounded by the settled value of that sequence
(services/settled_bound.py) like the events table's `seq`.

WHAT RUNS WHERE (the precedent is migrations/003_foreign_events_source_seq.sql):
  * the SEQUENCE, the COLUMN (nullable: rows copied before V0686 have none and are never served by this cursor) and the column's DEFAULT
    (nextval, so every writer gets a value, the replicator's bulk insert included) are added at startup by `ensure()`: catalog changes
    only, no table rewrite, and only when the catalog says one is missing, so a store that has them takes no ACCESS EXCLUSIVE lock at boot.
    The default is set AFTER the column exists with no default, which is what keeps `ADD COLUMN` from rewriting a table of millions of rows.
  * the INDEX is built online by hand on an existing store (migrations/005_foreign_events_local_seq.sql, CREATE INDEX CONCURRENTLY);
    create_all builds it on a new store. Until it is valid the route answers 409 `index_missing` (`index_ready`) rather than scan the table,
    and the registry's poller keeps the reactors on their own polls.
"""
from __future__ import annotations

import time
from typing import Any, Dict, Optional

from sqlalchemy import text

SEQUENCE = "foreign_events_local_seq"
INDEX = "idx_foreign_local_seq"
LOCK_TIMEOUT = "5s"

_READY_TTL_S = 30.0
_ready: Dict[str, Any] = {"at": 0.0, "value": False}


async def _column_state(conn: Any) -> Optional[bool]:
    """None: the column does not exist. False: it exists without the default. True: column and default are both there."""
    row = (await conn.execute(text(
        "SELECT column_default FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = 'foreign_events' AND column_name = 'local_seq'"
    ))).first()
    if row is None:
        return None
    return bool(row[0] and SEQUENCE in str(row[0]))


async def ensure(conn: Any) -> bool:
    """Make the sequence, the column and its default exist. True when something was changed, False when the catalog already had all three."""
    await conn.execute(text(f"CREATE SEQUENCE IF NOT EXISTS {SEQUENCE}"))
    state = await _column_state(conn)
    if state is True:
        return False
    # a lock that cannot be had in a few seconds fails the boot's DDL loudly rather than queueing every writer of the table behind it
    await conn.execute(text(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'"))
    if state is None:
        await conn.execute(text("ALTER TABLE foreign_events ADD COLUMN IF NOT EXISTS local_seq BIGINT NULL"))
    await conn.execute(text(f"ALTER TABLE foreign_events ALTER COLUMN local_seq SET DEFAULT nextval('{SEQUENCE}')"))
    return True


async def index_ready(db: Any, ttl_s: float = _READY_TTL_S) -> bool:
    """True when the partial index exists and is valid (an aborted CONCURRENTLY build leaves an INVALID one). Cached for ttl_s per process:
    the answer changes once, when the index is built by hand."""
    now = time.monotonic()
    if _ready["value"] and now - _ready["at"] < ttl_s:
        return True
    if not _ready["value"] and now - _ready["at"] < min(ttl_s, 5.0) and _ready["at"]:
        return False
    row = (await db.execute(text(
        "SELECT i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid WHERE c.relname = :n "
        "AND c.relnamespace = to_regnamespace(current_schema())"
    ), {"n": INDEX})).first()
    await db.commit()
    _ready["at"] = now
    _ready["value"] = bool(row and row[0])
    return _ready["value"]


def forget() -> None:
    """Drop the cached answer (the tests build the index between two calls)."""
    _ready["at"] = 0.0
    _ready["value"] = False
