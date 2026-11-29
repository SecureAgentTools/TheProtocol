#!/usr/bin/env python3
"""V0677 77-S1 (closing 77-S2's stated gap): the copy's new column through a REAL Postgres.

77-S2's tests use a fake session, so the INSERT that names source_seq never met a database. This file runs the store's
own functions against a real Postgres through the driver production uses (asyncpg, the store's own engine):

  1. a new store (the model's own table): the column and its partial index exist;
  2. the bulk insert stores each event's seq; the same batch again stores nothing and answers 0, never None;
  3. the one-event path stores the seq, and answers False for a duplicate without raising;
  4. an event without a usable seq (a peer on an older release) is stored with NULL;
  5. the peer facts read a real cross_frame_peers row;
  6. an EXISTING store without the column: the bulk insert answers None ("could not store"), so the poll loop holds its
     position (the reason 77-S2 exists); after the statement main.py runs at start, the same batch is stored, and the
     rows from before read NULL;
  7. the hand-run migration (migrations/003) runs as written, leaves a valid index, and that index is the one the model
     builds on a new store.

Run it by hand (the store has no test job in CI):
  REPL_TEST_DATABASE_URL=postgresql+asyncpg://<user>:<password>@<host>:5432/repl_throwaway python tests/<this file>
It DROPS and creates foreign_events and cross_frame_peers, so it refuses any database not named repl_throwaway.
Without REPL_TEST_DATABASE_URL it exits 3 and says NOT RUN: a missing database is never a pass.
"""
from __future__ import annotations

import asyncio
import os
import re
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
URL = os.environ.get("REPL_TEST_DATABASE_URL", "")
THROWAWAY_DB = "repl_throwaway"
INDEX = "idx_foreign_frame_source_seq"
RESULTS = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok)))
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail and not ok else ""))


def _events(n: int, first_seq: int) -> list:
    now = datetime.now(timezone.utc).isoformat()
    return [{"id": str(uuid.uuid4()), "seq": first_seq + i, "event_type": "ReplicationRealStoreProbe",
             "aggregate_id": f"agg-{i}", "data": {"n": i}, "timestamp": now, "source_service": "test"}
            for i in range(n)]


async def main() -> int:
    os.environ["DATABASE_URL"] = URL
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from sqlalchemy import text
    from src.database.connection import AsyncSessionLocal, engine
    from src.models.db_models import CrossFramePeerModel, ForeignEventModel
    import src.services.cross_frame_replicator as rep
    from src.services.replication_cursor import next_cursor

    async def scalar(sql: str, **params):
        async with engine.connect() as c:
            return (await c.execute(text(sql), params)).scalar()

    async def rows(sql: str, **params):
        async with engine.connect() as c:
            return (await c.execute(text(sql), params)).fetchall()

    indexdef_sql = f"SELECT pg_get_indexdef(indexrelid) FROM pg_index WHERE indexrelid::regclass::text = '{INDEX}'"

    # 1. a new store: the model's own tables
    async with engine.begin() as c:
        await c.execute(text("DROP TABLE IF EXISTS foreign_events"))
        await c.execute(text("DROP TABLE IF EXISTS cross_frame_peers"))
        await c.run_sync(lambda s: ForeignEventModel.__table__.create(s))
        await c.run_sync(lambda s: CrossFramePeerModel.__table__.create(s))
    col = await scalar("SELECT data_type FROM information_schema.columns "
                       "WHERE table_name = 'foreign_events' AND column_name = 'source_seq'")
    check("a new store has the column, as BIGINT", col == "bigint", repr(col))
    model_indexdef = await scalar(indexdef_sql)
    check("a new store has the partial index",
          bool(model_indexdef) and "source_seq IS NOT NULL" in model_indexdef, repr(model_indexdef))

    # 2. the bulk insert
    batch = _events(3, first_seq=11)
    n = await rep._store_foreign_events_bulk("frame-x", batch)
    check("the bulk insert stores a batch of three", n == 3, repr(n))
    got = {str(r[0]): r[1] for r in await rows(
        "SELECT source_event_id, source_seq FROM foreign_events WHERE frame_id = 'frame-x'")}
    check("each row holds its own event's seq", got == {e["id"]: e["seq"] for e in batch}, repr(got))
    check("no copied row reads verified",
          (await scalar("SELECT count(*) FROM foreign_events WHERE verified")) == 0)
    again = await rep._store_foreign_events_bulk("frame-x", batch)
    check("the same batch again stores nothing and answers 0, never None", again is not None and again == 0, repr(again))

    # 3. the one-event path
    one = _events(1, first_seq=21)[0]
    ok = await rep._store_foreign_event("frame-x", one, strict=True)
    seq = await scalar("SELECT source_seq FROM foreign_events WHERE source_event_id = CAST(:i AS uuid)", i=one["id"])
    check("the one-event path stores the seq", ok is True and seq == 21, f"{ok!r} {seq!r}")
    dup = await rep._store_foreign_event("frame-x", one, strict=True)
    check("the one-event path answers False for a duplicate and does not raise", dup is False, repr(dup))

    # 4. no usable seq
    noseq = _events(2, first_seq=41)
    noseq[0].pop("seq")
    noseq[1]["seq"] = "not-a-number"
    n2 = await rep._store_foreign_events_bulk("frame-x", noseq)
    nulls = await scalar("SELECT count(*) FROM foreign_events WHERE frame_id = 'frame-x' AND source_seq IS NULL")
    check("an event without a usable seq is stored with NULL", n2 == 2 and nulls == 2, f"{n2!r} {nulls!r}")

    # 5. the peer facts read a real row
    async with AsyncSessionLocal() as db:
        db.add(CrossFramePeerModel(frame_id="frame-x", url="https://peer.invalid", status="active", last_seq=13))
        await db.commit()
    async with AsyncSessionLocal() as db:
        facts = await rep.replication_peer_facts(db)
    fact = facts.get("frame-x") or {}
    check("the peer facts read the position from the real row",
          fact.get("position_seq") == 13 and fact.get("status") == "active", repr(fact))

    # 6. an existing store without the column
    async with engine.begin() as c:
        await c.execute(text("ALTER TABLE foreign_events DROP COLUMN source_seq"))
    check("the old shape has neither the column's index", (await scalar(indexdef_sql)) is None)
    await engine.dispose()  # fresh connections, as a store has at its start
    old = _events(3, first_seq=31)
    r = await rep._store_foreign_events_bulk("frame-y", old)
    held = await scalar("SELECT count(*) FROM foreign_events WHERE frame_id = 'frame-y'")
    check("without the column the bulk insert answers None (could not store) and stores nothing",
          r is None and held == 0, f"{r!r} {held!r}")
    # the position stands BELOW the batch (30 < 31..33): a batch counted as stored would move it to 33
    check("so the position is held", next_cursor(30, old, r is not None) == 30)

    found = re.findall(r'"(ALTER TABLE foreign_events ADD COLUMN[^"]+)"', (ROOT / "src" / "main.py").read_text())
    check("main.py carries exactly one statement that adds the column", len(found) == 1, repr(found))
    if len(found) == 1:
        async with engine.begin() as c:
            await c.execute(text(found[0]))
            await c.execute(text(found[0]))  # a second start changes nothing
        await engine.dispose()
        r2 = await rep._store_foreign_events_bulk("frame-y", old)
        check("after the start-up statement the same batch is stored", r2 == 3, repr(r2))
        got_y = {str(x[0]): x[1] for x in await rows(
            "SELECT source_event_id, source_seq FROM foreign_events WHERE frame_id = 'frame-y'")}
        check("and each row holds its seq", got_y == {e["id"]: e["seq"] for e in old}, repr(got_y))
        before = await scalar("SELECT count(*) FROM foreign_events WHERE frame_id = 'frame-x' AND source_seq IS NOT NULL")
        check("rows from before the column read NULL", before == 0, repr(before))

    # 7. the hand-run migration, as written (CONCURRENTLY cannot run inside a transaction)
    sql = (ROOT / "migrations" / "003_foreign_events_source_seq.sql").read_text()
    statements = [s.strip() for s in re.sub(r"--[^\n]*", "", sql).split(";") if s.strip()]
    check("the migration file holds its statements", len(statements) >= 2, repr(len(statements)))
    async with engine.connect() as c:
        ac = await c.execution_options(isolation_level="AUTOCOMMIT")
        for statement in statements:
            await ac.execute(text(statement))
    valid = await scalar(f"SELECT indisvalid FROM pg_index WHERE indexrelid::regclass::text = '{INDEX}'")
    check("the hand-run migration leaves a valid index", valid is True, repr(valid))
    migration_indexdef = await scalar(indexdef_sql)
    check("it is the index the model builds on a new store", migration_indexdef == model_indexdef,
          f"{migration_indexdef!r} != {model_indexdef!r}")

    async with engine.begin() as c:
        await c.execute(text("DROP TABLE IF EXISTS foreign_events"))
        await c.execute(text("DROP TABLE IF EXISTS cross_frame_peers"))
    await engine.dispose()

    failed = [name for name, ok in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)} PASS, {len(failed)} FAIL")
    return 1 if failed else 0


if __name__ == "__main__":
    if not URL:
        print("NOT RUN: REPL_TEST_DATABASE_URL is not set (this file needs a real, throwaway Postgres)")
        sys.exit(3)
    if urlsplit(URL).path.lstrip("/") != THROWAWAY_DB:
        print(f"REFUSED: this file drops and creates tables; it runs only against a database named {THROWAWAY_DB!r}")
        sys.exit(2)
    sys.exit(asyncio.run(main()))
