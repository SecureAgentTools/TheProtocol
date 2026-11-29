"""V0677 77-S2: a peer's replication position moves only after its batch was stored.

Before this order the poll loop moved the position to the batch's highest seq whatever the store answered: a bulk insert
that failed for any reason but a duplicate returned 0, the position advanced, and those events were never asked for
again. The copy then missed them with no trace (found by the seam's discovery, 2026-11-25).

  1. the rule itself (src/services/replication_cursor.py, pure): stored -> the batch's highest seq; not stored -> unchanged;
     never back; a batch without a seq leaves it alone;
  2. the poll loop obeys it: one turn of _peer_poll_loop with the store failing writes no position; with the store
     succeeding it writes the batch's highest seq;
  3. the bulk store says "could not store" (None) apart from "stored nothing new" (0).

Run:  python -m pytest tests/test_replication_cursor_after_store.py   or   python tests/test_replication_cursor_after_store.py
Needs no database: the session is a fake. DATABASE_URL only has to be set for the import (nothing connects).
"""
import asyncio
import importlib.util
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _cursor_module():
    spec = importlib.util.spec_from_file_location("replication_cursor", ROOT / "src" / "services" / "replication_cursor.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _replicator():
    os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@127.0.0.1:1/none")
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import src.services.cross_frame_replicator as mod
    return mod


def test_cursor_moves_only_when_the_batch_was_stored():
    c = _cursor_module()
    batch = [{"id": "a", "seq": 5}, {"id": "b", "seq": 7}, {"id": "c", "seq": 6}]
    assert c.next_cursor(4, batch, stored=True) == 7
    assert c.next_cursor(4, batch, stored=False) == 4, "a batch that was not stored must not move the position"


def test_cursor_never_moves_back_and_ignores_a_batch_without_seq():
    c = _cursor_module()
    assert c.next_cursor(9, [{"id": "a", "seq": 5}], stored=True) == 9
    assert c.next_cursor(9, [{"id": "a"}, {"id": "b", "seq": "x"}], stored=True) == 9
    assert c.next_cursor(None, [], stored=True) == 0
    assert c.batch_max_seq([{"seq": "12"}, {"seq": 3}, "not an event"]) == 12
    assert c.batch_max_seq([]) is None


class _Row:
    status = "active"
    url = "https://peer.invalid"
    last_seq = 4
    last_timestamp = None


class _Result:
    def scalar_one_or_none(self):
        return _Row()


def _one_turn(store_answer):
    """Run one turn of the poll loop with a fake session; return the position updates it wrote."""
    from sqlalchemy.sql.dml import Update
    mod = _replicator()
    written = []

    class _Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def execute(self, stmt):
            if isinstance(stmt, Update):
                written.append(stmt.compile().params)
                return None
            return _Result()

        async def commit(self):
            return None

    async def _fetch(url, since_seq=0):
        return [{"id": "a", "seq": 5, "timestamp": "2026-11-25T10:00:00Z"}, {"id": "b", "seq": 7, "timestamp": "2026-11-25T10:00:01Z"}]

    async def _store(frame_id, events):
        return store_answer

    async def _stop(_seconds):
        raise asyncio.CancelledError()

    saved = (mod.async_session_maker, mod._fetch_remote_events, mod._store_foreign_events_bulk, asyncio.sleep)
    mod.async_session_maker = lambda: _Session()
    mod._fetch_remote_events = _fetch
    mod._store_foreign_events_bulk = _store
    asyncio.sleep = _stop
    try:
        async def _run():
            try:
                await mod._peer_poll_loop("peer.invalid")
            except asyncio.CancelledError:
                pass
        asyncio.run(_run())
    finally:
        mod.async_session_maker, mod._fetch_remote_events, mod._store_foreign_events_bulk, asyncio.sleep = saved
    return written, mod


def test_the_poll_loop_writes_no_position_when_the_store_failed():
    written, mod = _one_turn(None)
    assert written == [], f"the position moved past a batch that was not stored: {written}"
    assert mod.replication_store_failures().get("peer.invalid", 0) >= 1, "a failed batch must be counted"


def test_the_poll_loop_writes_the_batch_top_when_the_store_succeeded():
    written, _ = _one_turn(2)
    assert len(written) == 1 and written[0]["last_seq"] == 7, written


def test_stored_nothing_new_still_moves_the_position():
    written, _ = _one_turn(0)
    assert len(written) == 1 and written[0]["last_seq"] == 7, "0 new rows means every event was already there"


def test_the_bulk_store_tells_failure_from_nothing_new():
    mod = _replicator()

    class _Broken:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def execute(self, stmt):
            raise RuntimeError("connection is closed")

        async def rollback(self):
            return None

        async def commit(self):
            return None

    saved = mod.async_session_maker
    mod.async_session_maker = lambda: _Broken()
    try:
        answer = asyncio.run(mod._store_foreign_events_bulk("peer.invalid", [{"id": "00000000-0000-0000-0000-000000000001", "seq": 5}]))
    finally:
        mod.async_session_maker = saved
    assert answer is None, f"a store error must answer None, not {answer!r}"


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
