"""V0686 86-E1: a poller's cursor over the store's two read routes never skips a row that commits late, on a REAL Postgres.

The reactors' poller (the registry's background_tasks/reactor_poller.py) follows GET /api/v1/events/export?since_seq=N&settled=true and
GET /api/v1/events/foreign?since_local_seq=N&settled=true. A sequence is not transactional: a writer can draw 4, another draw 5 and commit first,
and a cursor that moved to 5 would never see 4 (services/supply_cut.py). The routes answer only up to the settled value of the sequence
(services/settled_bound.py, computed at most once a second and shared) and name it in a header. This file drives the real routes over HTTP
(an ASGI app holding the real router, the store's own models and sessions, a throwaway database) and checks:

  1. export: while a writer holding seq 4 is open and 5 has committed, the answer stops at the settled bound (3), says so, and once the writer
     commits the next answer carries 4 and 5 in order; the same request without `settled` answers as before (5 appears at once, no header);
  2. export, the first answer's header carries the bound, a timestamp-only request (the poller's start) carries it too, and with nothing to
     serve and nothing settled before, the route answers 503 rather than an unsettled answer;
  3. foreign: the same two steps on `since_local_seq`, with rows inserted the way the replicator inserts them (no local_seq named: the default
     fills it); rows copied before the column read NULL and are never returned by the cursor; the route answers 409 index_missing until the
     partial index exists (never a scan) and is whole after;
  4. the startup step: on a table of existing rows it adds the sequence, the column and the default without rewriting the table (the relfilenode
     is the same), the old rows stay NULL, the second call changes nothing and says so;
  5. one computation serves every caller: twenty concurrent requests make one settled-bound computation, the next window makes another.

Run:  python tests/test_settled_export_db.py   (DATABASE_URL names a throwaway Postgres; asyncpg, SQLAlchemy, FastAPI and httpx installed)
Its own runner (the scenarios are named case_*), like test_supply_cut.py.
"""
import asyncio
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import asyncpg
import httpx
from fastapi import Depends, FastAPI
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("SETTLED_BOUND_WAIT_S", "0.3")
DSN = os.environ.get("DATABASE_URL", "").replace("postgresql+asyncpg://", "postgresql://")

from src.database import connection  # noqa: E402
from src.models import db_models  # noqa: E402
from src.routers import events as ev  # noqa: E402
from src.services import supply_cut  # noqa: E402
try:  # the two modules V0686 adds: absent on an older store, where every case below then fails on what it checks, not on an import
    from src.services import settled_bound as sb  # noqa: E402
    from src.services import foreign_local_seq as fls_mod  # noqa: E402
except ImportError:  # pragma: no cover
    sb = fls_mod = None

AUTH = {"reads_first": False}
EXPORT = "/api/v1/events/export"
FOREIGN = "/api/v1/events/foreign"


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


async def _with_store(body, with_foreign_column=True):
    schema = f"sexp_{uuid.uuid4().hex[:10]}"
    admin = await asyncpg.connect(DSN)
    await admin.execute(f"CREATE SCHEMA {schema}")
    engine = create_async_engine("postgresql+asyncpg://" + DSN.split("://", 1)[1], connect_args={"server_settings": {"search_path": schema}})
    maker = async_sessionmaker(engine, expire_on_commit=False)
    saved = connection.AsyncSessionLocal
    connection.AsyncSessionLocal = maker      # the routes read the settled bound through this
    if sb:
        sb.forget()
        fls_mod.forget()
    app = FastAPI()
    app.include_router(ev.router)

    async def _get_db():
        async with maker() as s:
            yield s
    app.dependency_overrides[ev.get_db] = _get_db

    async def _auth(db: AsyncSession = Depends(ev.get_db)):
        if AUTH["reads_first"]:
            # what an operator's request does on a cold standing cache: the store's own read of federation_operators on the REQUEST's session,
            # which nothing commits (es_auth step in verify_event_auth)
            ev._OPERATOR_STANDING.clear()
            await ev._operator_standing(db, "agentvault.com", "opx")
        return {"method": "test"}
    app.dependency_overrides[ev.verify_event_auth] = _auth
    pool = await asyncpg.create_pool(DSN, server_settings={"search_path": schema}, min_size=1, max_size=6)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(connection.Base.metadata.create_all)
            if not with_foreign_column and fls_mod:
                await conn.exec_driver_sql("ALTER TABLE foreign_events DROP COLUMN local_seq")
            if with_foreign_column and fls_mod:
                await fls_mod.ensure(conn)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://store") as client:
            return await body(client, pool, maker, schema)
    finally:
        pool.terminate()      # a failed case may still hold connections: close() would wait for them for ever
        connection.AsyncSessionLocal = saved
        if sb:
            sb.forget()
        await engine.dispose()
        await admin.execute(f"DROP SCHEMA {schema} CASCADE")
        await admin.close()


async def _event(con, kind="Probe"):
    """One event, one statement, the way the store inserts it (seq drawn at INSERT); returns its seq."""
    return await con.fetchval(
        "INSERT INTO events (id, event_type, aggregate_id, aggregate_type, data, timestamp, version, source_service, seq) "
        "VALUES ($1, $2, $3, 'Probe', '{}'::jsonb, now(), 1, 'test', nextval('events_seq_seq')) RETURNING seq",
        uuid.uuid4(), kind, f"agg-{uuid.uuid4().hex[:6]}")


async def _foreign_rows(maker, n, frame="peer.example"):
    """Rows as the replicator inserts them: explicit dicts, no local_seq named."""
    now = datetime.now(timezone.utc)
    rows = [{"id": uuid.uuid4(), "frame_id": frame, "source_event_id": uuid.uuid4(), "event_type": "Probe", "aggregate_id": f"a{i}",
             "data": {"i": i}, "timestamp": now, "source_service": "test", "source_seq": 1000 + i} for i in range(n)]
    async with maker() as s:
        await s.execute(pg_insert(db_models.ForeignEventModel).values(rows).on_conflict_do_nothing(index_elements=["frame_id", "source_event_id"]))
        await s.commit()


async def _later():
    await asyncio.sleep(1.1)   # past the one-second window the bound is shared for


def case_a_late_commit_below_the_cursor_is_not_skipped():
    async def body(client, pool, maker, schema):
        a, b, c = await pool.acquire(), await pool.acquire(), await pool.acquire()
        for _ in range(3):
            await _event(c)                                   # seqs 1..3, committed
        r = await client.get(EXPORT, params={"since_seq": 0, "settled": "true", "limit": 100})
        assert r.status_code == 200, r.text
        assert [e["seq"] for e in r.json()] == [1, 2, 3] and r.headers["x-settled-seq"] == "3", (r.json(), dict(r.headers))
        tx = a.transaction()
        await tx.start()
        s4 = await _event(a)                                  # seq 4, a writer that has not committed
        s5 = await _event(b)                                  # seq 5, committed first
        assert (s4, s5) == (4, 5)
        await _later()
        r = await client.get(EXPORT, params={"since_seq": 3, "settled": "true", "limit": 100})
        assert r.status_code == 200, r.text
        assert r.json() == [] and r.headers["x-settled-seq"] == "3" and r.headers.get("x-settled-stale") == "1", (r.json(), dict(r.headers))
        plain = await client.get(EXPORT, params={"since_seq": 3, "limit": 100})
        assert [e["seq"] for e in plain.json()] == [5] and "x-settled-seq" not in plain.headers, (plain.json(), dict(plain.headers))
        await tx.commit()
        await _later()
        r = await client.get(EXPORT, params={"since_seq": 3, "settled": "true", "limit": 100})
        assert [e["seq"] for e in r.json()] == [4, 5] and r.headers["x-settled-seq"] == "5" and "x-settled-stale" not in r.headers, (r.json(), dict(r.headers))
        for con in (a, b, c):
            await pool.release(con)
    _run(_with_store(body))


def case_a_timestamp_request_names_the_bound_and_an_unsettled_store_answers_503():
    async def body(client, pool, maker, schema):
        a, b = await pool.acquire(), await pool.acquire()
        tx = a.transaction()
        await tx.start()
        await _event(a)                                       # seq 1, open: nothing is settled yet
        await _event(b)                                       # seq 2, committed
        r = await client.get(EXPORT, params={"since": "2020-01-01T00:00:00Z", "settled": "true", "limit": 1})
        assert r.status_code == 503, (r.status_code, r.text)
        await tx.commit()
        await _later()
        r = await client.get(EXPORT, params={"since": "2020-01-01T00:00:00Z", "settled": "true", "limit": 1})
        assert r.status_code == 200 and r.headers["x-settled-seq"] == "2" and len(r.json()) == 1, (r.status_code, dict(r.headers))
        r = await client.get(EXPORT, params={"since_seq": 0, "limit": 5})
        assert r.status_code == 200 and "x-settled-seq" not in r.headers
        for con in (a, b):
            await pool.release(con)
    _run(_with_store(body))


def case_the_foreign_cursor_follows_the_local_insert_order_and_never_scans():
    async def body(client, pool, maker, schema):
        fls = fls_mod
        # a row copied before the column: NULL, and never returned by the cursor
        await pool.execute("INSERT INTO foreign_events (id, frame_id, source_event_id, event_type, aggregate_id, data, timestamp, local_seq) "
                           "VALUES ($1, 'peer.example', $2, 'Probe', 'old', '{}'::jsonb, now(), NULL)", uuid.uuid4(), uuid.uuid4())
        # an existing store has no index until the by-hand migration runs (create_all built the model's here: drop it to look like one)
        await pool.execute("DROP INDEX IF EXISTS idx_foreign_local_seq")
        fls.forget()
        r = await client.get(FOREIGN, params={"since_local_seq": 0, "settled": "true"})
        if r.status_code == 200:
            raise AssertionError("the route answered before the index existed: it would scan the table")
        assert r.status_code == 409 and r.json()["detail"]["code"] == "index_missing", (r.status_code, r.text)
        await pool.execute("CREATE INDEX idx_foreign_local_seq ON foreign_events (local_seq) WHERE local_seq IS NOT NULL")
        fls.forget()
        await _foreign_rows(maker, 3)
        r = await client.get(FOREIGN, params={"since_local_seq": 0, "settled": "true", "limit": 100})
        assert r.status_code == 200, r.text
        got = [row["local_seq"] for row in r.json()]
        assert got == [1, 2, 3] and r.headers["x-settled-local-seq"] == "3", (got, dict(r.headers))
        a, b = await pool.acquire(), await pool.acquire()
        tx = a.transaction()
        await tx.start()
        await a.execute("INSERT INTO foreign_events (id, frame_id, source_event_id, event_type, aggregate_id, data, timestamp) "
                        "VALUES ($1, 'peer.example', $2, 'Probe', 'late', '{}'::jsonb, now())", uuid.uuid4(), uuid.uuid4())   # local_seq 4, open
        await _foreign_rows(maker, 1, frame="peer.two")                                                                      # local_seq 5, committed
        await _later()
        r = await client.get(FOREIGN, params={"since_local_seq": 3, "settled": "true", "limit": 100})
        assert r.json() == [] and r.headers["x-settled-local-seq"] == "3" and r.headers.get("x-settled-stale") == "1", (r.json(), dict(r.headers))
        await tx.commit()
        await _later()
        r = await client.get(FOREIGN, params={"since_local_seq": 3, "settled": "true", "limit": 100})
        assert [row["local_seq"] for row in r.json()] == [4, 5] and r.headers["x-settled-local-seq"] == "5", (r.json(), dict(r.headers))
        old = await client.get(FOREIGN, params={"frame_id": "peer.example", "limit": 100})
        assert old.status_code == 200 and len(old.json()) == 5, old.text        # the route without the cursor is as before (plus the column): the old row, three, the late one
        for con in (a, b):
            await pool.release(con)
    _run(_with_store(body))


def case_the_startup_step_adds_the_column_without_rewriting_the_table():
    async def body(client, pool, maker, schema):
        fls = fls_mod
        for i in range(50):
            await pool.execute("INSERT INTO foreign_events (id, frame_id, source_event_id, event_type, aggregate_id, data, timestamp) "
                               "VALUES ($1, 'peer.example', $2, 'Probe', $3, '{}'::jsonb, now())", uuid.uuid4(), uuid.uuid4(), f"o{i}")
        before = await pool.fetchval("SELECT relfilenode FROM pg_class WHERE relname = 'foreign_events' AND relnamespace = to_regnamespace(current_schema())")
        engine = maker.kw["bind"]
        async with engine.begin() as conn:
            changed = await fls.ensure(conn)
        assert changed is True
        after = await pool.fetchval("SELECT relfilenode FROM pg_class WHERE relname = 'foreign_events' AND relnamespace = to_regnamespace(current_schema())")
        assert before == after, "adding the column rewrote the table"
        assert await pool.fetchval("SELECT count(*) FROM foreign_events WHERE local_seq IS NULL") == 50
        async with engine.begin() as conn:
            assert await fls.ensure(conn) is False, "the second call found something to change"
        await _foreign_rows(maker, 2)
        assert await pool.fetchval("SELECT count(*) FROM foreign_events WHERE local_seq IS NOT NULL") == 2
        assert await pool.fetchval("SELECT count(*) FROM foreign_events WHERE local_seq IS NULL") == 50, "existing rows were backfilled"
    _run(_with_store(body, with_foreign_column=False))


def case_one_computation_serves_every_caller_in_a_window():
    async def body(client, pool, maker, schema):
        con = await pool.acquire()
        await _event(con)
        calls = []
        real = supply_cut.settled_seqs

        async def counting(db, names, **kw):
            calls.append(tuple(names))
            return await real(db, names, **kw)
        supply_cut.settled_seqs = counting
        try:
            rs = await asyncio.gather(*[client.get(EXPORT, params={"since_seq": 0, "settled": "true"}) for _ in range(20)])
            assert all(r.status_code == 200 and r.headers["x-settled-seq"] == "1" for r in rs), [r.status_code for r in rs]
            assert len(calls) == 1, f"{len(calls)} computations for twenty callers in one window"
            await _later()
            await client.get(EXPORT, params={"since_seq": 0, "settled": "true"})
            assert len(calls) == 2, len(calls)
        finally:
            supply_cut.settled_seqs = real
        await pool.release(con)
    _run(_with_store(body))


def case_the_requesters_own_open_read_does_not_hold_up_its_answer():
    """An operator's request on a cold standing cache has read federation_operators on its own session before the route runs, and nothing
    commits that read: left open, the wait for settled writers counts the requester itself and the answer is a timeout (503 with no earlier
    value, a stale bound with one) for the operator and, the computation being shared, for every caller of that window."""
    async def body(client, pool, maker, schema):
        con = await pool.acquire()
        await _event(con)
        os.environ["SETTLED_BOUND_WAIT_S"] = "0.5"
        AUTH["reads_first"] = True
        try:
            t0 = time.monotonic()
            r = await client.get(EXPORT, params={"since_seq": 0, "settled": "true"})
            assert r.status_code == 200 and r.headers["x-settled-seq"] == "1" and "x-settled-stale" not in r.headers, (r.status_code, dict(r.headers), r.text[:200])
            assert time.monotonic() - t0 < 0.45, "the request waited for its own open read"
            await _later()
            await _foreign_rows(maker, 2)
            r = await client.get(FOREIGN, params={"since_local_seq": 0, "settled": "true"})
            assert r.status_code in (200, 409) and "x-settled-stale" not in r.headers, (r.status_code, r.text[:200])
        finally:
            AUTH["reads_first"] = False
            os.environ.pop("SETTLED_BOUND_WAIT_S", None)
        await pool.release(con)
    _run(_with_store(body))


def case_a_row_built_through_the_orm_gets_its_local_seq():
    """Nothing inserts through the ORM today (the replicator's dicts leave local_seq to the default), but a row built as ForeignEventModel(...)
    must not be written with an explicit NULL, which the cursor would never serve."""
    async def body(client, pool, maker, schema):
        async with maker() as s:
            s.add(db_models.ForeignEventModel(id=uuid.uuid4(), frame_id="peer.example", source_event_id=uuid.uuid4(), event_type="Probe",
                                              aggregate_id="a", data={}, timestamp=datetime.now(timezone.utc), source_service="test", source_seq=1))
            await s.commit()
        async with pool.acquire() as con:
            n = await con.fetchval("SELECT count(*) FROM foreign_events WHERE local_seq IS NOT NULL")
        assert n == 1, f"{n} of 1 ORM-built rows carry a local_seq"
    _run(_with_store(body))


CASES = [
    case_a_late_commit_below_the_cursor_is_not_skipped,
    case_a_timestamp_request_names_the_bound_and_an_unsettled_store_answers_503,
    case_the_foreign_cursor_follows_the_local_insert_order_and_never_scans,
    case_the_startup_step_adds_the_column_without_rewriting_the_table,
    case_one_computation_serves_every_caller_in_a_window,
    case_the_requesters_own_open_read_does_not_hold_up_its_answer,
    case_a_row_built_through_the_orm_gets_its_local_seq,
]

if __name__ == "__main__":
    if not DSN:
        print("NOT RUN: DATABASE_URL names no throwaway Postgres (a missing database is never a pass)")
        sys.exit(3)
    ok = 0
    for fn in CASES:
        t0 = time.monotonic()
        try:
            fn()
            ok += 1
            print(f"PASS  {fn.__name__}  ({time.monotonic() - t0:.1f} s)")
        except Exception as e:  # noqa: BLE001
            import traceback
            print(f"FAIL  {fn.__name__}: {type(e).__name__}: {e}")
            traceback.print_exc()
    print(f"\n{ok}/{len(CASES)} passed")
    sys.exit(0 if ok == len(CASES) else 1)
