"""V0677 77-S2 (A): each copied event keeps the peer's own position (its seq), and the gaps in what the copy holds can be named.

Before this order foreign_events kept no source position: the export sends `seq` with every event, the copy dropped it,
so the copy could not say which of the peer's events it holds and a missing one could not be found (the seam's
discovery, 2026-11-25).

  1. the copy's table has source_seq (nullable: rows copied before it have none) and a partial index on
     (frame_id, source_seq) that serves "the highest source seq held for a frame" and "is there a gap";
  2. a store whose table already exists gains the column at startup, under the migration lock (create_all never alters
     an existing table), and the index from migrations/003_foreign_events_source_seq.sql, built CONCURRENTLY by hand
     as 002 was;
  3. both store paths, the bulk insert and the per-event one, write each event's seq into source_seq (None when the
     event carries none);
  4. the rule that names the gaps (src/services/replication_cursor.py, pure): given the source seqs held for a frame
     in a window, the ranges of the window the copy does not hold.

Run:  python tests/test_replication_source_seq.py   (or python -m pytest on it)
Needs no database: the session is a fake. DATABASE_URL only has to be set for the import (nothing connects).
"""
import ast
import asyncio
import importlib.util
import os
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


def _cursor_module():
    spec = importlib.util.spec_from_file_location("replication_cursor", SRC / "services" / "replication_cursor.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _import(name):
    os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@127.0.0.1:1/none")
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    return importlib.import_module(name)


def _function(path, name):
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    raise AssertionError(f"{name} not found in {path}")


# ── 1. the column and its index ────────────────────────────────────────────────────────────────────────────────────

def test_the_copy_has_a_nullable_source_seq_column():
    models = _import("src.models.db_models")
    cols = models.ForeignEventModel.__table__.c
    assert "source_seq" in cols, "foreign_events has no source_seq column"
    col = cols["source_seq"]
    assert col.nullable, "rows copied before V0677 have no source seq: the column must be nullable"
    assert col.type.__class__.__name__ == "BigInteger", col.type


def test_an_index_serves_the_highest_seq_and_the_gap_queries():
    models = _import("src.models.db_models")
    found = [ix for ix in models.ForeignEventModel.__table__.indexes
             if [c.name for c in ix.columns] == ["frame_id", "source_seq"]]
    assert found, "no index on foreign_events (frame_id, source_seq)"
    where = found[0].dialect_options["postgresql"].get("where")
    assert where is not None and "source_seq IS NOT NULL" in str(where), \
        "the index is partial: rows copied before V0677 (NULL) stay out of it"


# ── 2. an existing store gains it ──────────────────────────────────────────────────────────────────────────────────

def test_startup_adds_the_column_under_the_migration_lock():
    startup = ast.unparse(_function(SRC / "main.py", "startup_event"))
    ddl = "ALTER TABLE foreign_events ADD COLUMN IF NOT EXISTS source_seq BIGINT NULL"
    assert ddl in startup, "startup does not add source_seq to an existing foreign_events"
    assert startup.index("pg_try_advisory_xact_lock") < startup.index(ddl), "only the worker holding the lock runs DDL"


def test_the_retrofit_file_builds_the_index_concurrently():
    files = sorted((ROOT / "migrations").glob("003_*.sql"))
    assert len(files) == 1, f"expected one migrations/003_*.sql, found {files}"
    sql = " ".join(files[0].read_text().split())
    assert "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_foreign_frame_source_seq ON foreign_events (frame_id, source_seq) WHERE source_seq IS NOT NULL" in sql, sql[:400]
    assert "ALTER TABLE foreign_events ADD COLUMN IF NOT EXISTS source_seq BIGINT NULL" in sql


# ── 3. both store paths keep it ────────────────────────────────────────────────────────────────────────────────────

class _Res:
    def fetchall(self):
        return []

    def scalar_one_or_none(self):
        return None


def _capturing_session(params_seen):
    from sqlalchemy.dialects import postgresql

    class _Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def execute(self, stmt):
            params_seen.append(stmt.compile(dialect=postgresql.dialect()).params)
            return _Res()

        async def commit(self):
            return None

        async def rollback(self):
            return None

    return _Session


def _events():
    return [
        {"id": str(uuid.uuid4()), "seq": 41, "event_type": "LedgerBalanceChanged", "timestamp": "2026-11-25T10:00:00Z"},
        {"id": str(uuid.uuid4()), "seq": "42", "event_type": "FxSwapSettled", "timestamp": "2026-11-25T10:00:01Z"},
        {"id": str(uuid.uuid4()), "event_type": "TokensTransferred", "timestamp": "2026-11-25T10:00:02Z"},  # no seq
    ]


def test_the_bulk_store_keeps_each_events_source_seq():
    mod = _import("src.services.cross_frame_replicator")
    seen = []
    saved = mod.async_session_maker
    mod.async_session_maker = _capturing_session(seen)
    try:
        asyncio.run(mod._store_foreign_events_bulk("peer.invalid", _events()))
    finally:
        mod.async_session_maker = saved
    assert len(seen) == 1, seen
    got = [seen[0].get(f"source_seq_m{i}", "absent") for i in range(3)]
    assert got == [41, 42, None], f"source_seq per row: {got}"


def test_the_per_event_store_keeps_the_source_seq():
    mod = _import("src.services.cross_frame_replicator")
    seen = []
    saved = mod.async_session_maker
    mod.async_session_maker = _capturing_session(seen)
    try:
        asyncio.run(mod._store_foreign_event("peer.invalid", _events()[0]))
    finally:
        mod.async_session_maker = saved
    assert len(seen) == 1 and seen[0].get("source_seq", "absent") == 41, seen


# ── 4. the rule that names the gaps ────────────────────────────────────────────────────────────────────────────────

def test_event_seq_reads_one_events_position():
    c = _cursor_module()
    assert c.event_seq({"seq": 7}) == 7 and c.event_seq({"seq": "8"}) == 8
    assert c.event_seq({"seq": None}) is None and c.event_seq({"seq": "x"}) is None
    assert c.event_seq({}) is None and c.event_seq("not an event") is None


def test_seq_gaps_names_every_range_the_copy_lacks():
    c = _cursor_module()
    assert c.seq_gaps([5, 6, 9, 12], after=4, up_to=13) == [(7, 8), (10, 11), (13, 13)]
    assert c.seq_gaps([5, 6, 7], after=4, up_to=7) == [], "a window held whole has no gap"
    assert c.seq_gaps([], after=10, up_to=12) == [(11, 12)], "nothing held: the whole window is the gap"


def test_seq_gaps_takes_unsorted_repeated_and_outside_values():
    c = _cursor_module()
    assert c.seq_gaps([9, 5, 5, None, "6", 2, 99], after=4, up_to=10) == [(7, 8), (10, 10)]
    assert c.seq_gaps([1, 2, 3], after=5, up_to=5) == [] and c.seq_gaps([1], after=5, up_to=3) == []


if __name__ == "__main__":
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("PASS", name)
            except Exception as e:  # the runner prints every failure and exits non-zero
                failed += 1
                print("FAIL", name, "::", repr(e)[:300])
    sys.exit(1 if failed else 0)
