"""D6-202 (V0666 docs package, gwo_3e8149aa1bbcfaab7f7c4300, session-tester): the store's two reads behind the
point-in-time balance, on a real Postgres; and D6-296, the snapshot the all-balances fallback starts from.

EventStore.single_writer() reads projection_config.single_writer (the trigger's switch); EventStore.ledger_deltas() sums
an agent's LedgerBalanceChanged entries up to a moment, keyed as the trigger keys a row (materialized_balances.sql):
an agent DID across every TEG feeding the store, a system singleton per emitting TEG as `<did>@<frame>`. Each case in a
fresh schema of a THROWAWAY database from DATABASE_URL, dropped at the end, as tests/test_lockdown_table.py does. The
cases also apply the REAL trigger and compare: the sum up to now equals the materialized row, for an agent and a system
row. Red on master a6c508ce (EventStore has neither read).

Run:  python tests/test_ledger_deltas_sql.py   (DATABASE_URL names a throwaway Postgres; sqlalchemy[asyncio] and asyncpg)
The scenarios are named case_* so a whole-directory pytest run collects none of them; this file is its own runner.
"""
import asyncio
import json
import os
import re
import sys
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

URL = os.environ.get("DATABASE_URL", "")
DSN = re.sub(r"^postgresql(\+\w+)?://", "postgresql+asyncpg://", URL)
if DSN:
    os.environ["DATABASE_URL"] = DSN          # the store's own package builds its engine from it at import (asyncpg)
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SQL = (ROOT / "src" / "migrations" / "materialized_balances.sql").read_text()

EVENTS_DDL = """
CREATE TABLE events (
    id UUID PRIMARY KEY,
    event_type VARCHAR(100) NOT NULL,
    aggregate_id VARCHAR(255) NOT NULL,
    aggregate_type VARCHAR(50) NOT NULL DEFAULT 'Agent',
    data JSONB NOT NULL,
    timestamp TIMESTAMPTZ NOT NULL DEFAULT now(),
    version INTEGER NOT NULL DEFAULT 1,
    source_service VARCHAR(50) NOT NULL DEFAULT 'registry'
)
"""
A = "did:theprotocol:eu.theprotocol.cloud:00000000-0000-4000-8000-00000000000a"
B = "did:theprotocol:eu.theprotocol.cloud:00000000-0000-4000-8000-00000000000b"
FEE = "teg:system:fee_collector"
T0 = datetime(2026, 11, 15, 12, 0, tzinfo=timezone.utc)


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


async def _with_store(body, single_writer=True, trigger=True):
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    schema = f"lbc_{uuid.uuid4().hex[:10]}"
    admin = create_async_engine(DSN)
    async with admin.begin() as conn:
        await conn.execute(text(f"CREATE SCHEMA {schema}"))
    eng = create_async_engine(DSN, connect_args={"server_settings": {"search_path": schema}})
    async with eng.begin() as conn:
        await conn.execute(text(EVENTS_DDL))
        if trigger:
            raw = await conn.get_raw_connection()
            await raw.driver_connection.execute(SQL)          # the whole file, as the store applies it at boot
            await conn.execute(text("UPDATE projection_config SET single_writer = :sw WHERE id = 1"), {"sw": single_writer})

    async def lbc(ts, kind, frame, entries):
        async with eng.begin() as conn:
            await conn.execute(text("INSERT INTO events (id, event_type, aggregate_id, data, timestamp) "
                                    "VALUES (:id, 'LedgerBalanceChanged', :agg, CAST(:data AS jsonb), :ts)"),
                               {"id": str(uuid.uuid4()), "agg": f"tx-{uuid.uuid4().hex[:8]}", "ts": ts,
                                "data": json.dumps({"kind": kind, "frame": frame, "entries": entries})})

    async def row(did):
        async with eng.connect() as conn:
            r = (await conn.execute(text("SELECT liquid_balance, staked_balance FROM materialized_balances "
                                         "WHERE agent_did = :d"), {"d": did})).first()
            return (Decimal(r[0]), Decimal(r[1])) if r else None

    from src.services.event_store import EventStore
    try:
        async with AsyncSession(eng) as db:
            return await body(EventStore(db), lbc, row)
    finally:
        await eng.dispose()
        async with admin.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        await admin.dispose()


def _e(did, dl, ds="0"):
    return {"agent_did": did, "delta_liquid": dl, "delta_staked": ds}


async def _history(lbc):
    await lbc(T0 + timedelta(minutes=1), "mint", "eu-registry", [_e(A, "100")])
    await lbc(T0 + timedelta(minutes=2), "transfer", "eu-registry", [_e(A, "-30"), _e(B, "29.5"), _e(FEE, "0.5")])
    await lbc(T0 + timedelta(minutes=3), "stake", "eu-registry", [_e(A, "-20", "20")])
    await lbc(T0 + timedelta(minutes=4), "transfer", "op-amsterdam", [_e(B, "-1"), _e(A, "0.99"), _e(FEE, "0.01")])
    await lbc(T0 + timedelta(hours=2), "transfer", "eu-registry", [_e(A, "-50"), _e(B, "50")])   # after the moment


def case_an_agent_sums_its_entries_up_to_the_moment_and_matches_the_trigger_at_the_end():
    async def body(es, lbc, row):
        await _history(lbc)
        dl, ds, n, last = await es.ledger_deltas(A, T0 + timedelta(minutes=30))
        assert (dl, ds, n) == (Decimal("50.99"), Decimal("20"), 4), (dl, ds, n)
        assert last == T0 + timedelta(minutes=4), last
        now = await es.ledger_deltas(A, T0 + timedelta(days=1))
        assert (now[0], now[1]) == await row(A), (now, await row(A))
        assert await es.ledger_deltas(A, T0) == (Decimal(0), Decimal(0), 0, None)
    _run(_with_store(body))


def case_a_system_singleton_is_one_row_per_emitting_teg_as_the_trigger_keys_it():
    async def body(es, lbc, row):
        await _history(lbc)
        eu = await es.ledger_deltas(f"{FEE}@eu-registry", T0 + timedelta(days=1))
        ams = await es.ledger_deltas(f"{FEE}@op-amsterdam", T0 + timedelta(days=1))
        assert (eu[0], ams[0]) == (Decimal("0.5"), Decimal("0.01")), (eu, ams)
        assert (eu[0], eu[1]) == await row(f"{FEE}@eu-registry") and (ams[0], ams[1]) == await row(f"{FEE}@op-amsterdam")
        # the trigger keeps no un-suffixed system row: asking for one reads nothing, never the sum of every TEG
        assert await es.ledger_deltas(FEE, T0 + timedelta(days=1)) == (Decimal(0), Decimal(0), 0, None)
        assert await row(FEE) is None
    _run(_with_store(body))


def case_the_switch_is_read_from_the_store():
    async def on(es, lbc, row):
        assert await es.single_writer() is True
    async def off(es, lbc, row):
        assert await es.single_writer() is False
    async def none(es, lbc, row):
        assert await es.single_writer() is False        # no projection_config at all: the trigger's default
    _run(_with_store(on, single_writer=True))
    _run(_with_store(off, single_writer=False))
    _run(_with_store(none, trigger=False))


def case_the_fallback_baseline_is_this_frames_own_snapshot():
    """D6-296: the all-balances fallback replay starts from get_latest_snapshot(); a snapshot a federated operator wrote
    (its agents only; it carries source_operator_id) must never be the frame store's baseline, however recent."""
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
    from src.models.db_models import Base
    from src.services.event_store import EventStore

    async def go():
        schema = f"snap_{uuid.uuid4().hex[:10]}"
        admin = create_async_engine(DSN)
        async with admin.begin() as conn:
            await conn.execute(text(f"CREATE SCHEMA {schema}"))
        eng = create_async_engine(DSN, connect_args={"server_settings": {"search_path": schema}})
        try:
            async with eng.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
                for at, op, agents in ((T0, None, [{"did": A, "liquid": "100", "staked": "0"}]),
                                       (T0 + timedelta(minutes=5), "00000000-0000-4000-8000-0000000000a1",
                                        [{"did": B, "liquid": "3", "staked": "0"}])):
                    await conn.execute(text(
                        "INSERT INTO events (id, event_type, aggregate_id, aggregate_type, data, timestamp, version, "
                        "source_service, source_operator_id) VALUES (:id, 'ProjectionSnapshot', 'snapshot', 'System', "
                        "CAST(:data AS jsonb), :ts, 1, 'registry', :op)"),
                        {"id": str(uuid.uuid4()), "data": json.dumps({"agents": agents}), "ts": at, "op": op})
            async with AsyncSession(eng) as db:
                snap = await EventStore(db).get_latest_snapshot()
            assert snap is not None and snap.timestamp == T0, snap
            assert [a["did"] for a in snap.data["agents"]] == [A], snap.data
        finally:
            await eng.dispose()
            async with admin.begin() as conn:
                await conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
            await admin.dispose()
    _run(go())


CASES = [
    case_the_fallback_baseline_is_this_frames_own_snapshot,
    case_an_agent_sums_its_entries_up_to_the_moment_and_matches_the_trigger_at_the_end,
    case_a_system_singleton_is_one_row_per_emitting_teg_as_the_trigger_keys_it,
    case_the_switch_is_read_from_the_store,
]

if __name__ == "__main__":
    if not URL:
        print("DATABASE_URL is not set: this test needs a throwaway Postgres")
        sys.exit(2)
    failed = 0
    for t in CASES:
        try:
            t()
            print(f"PASS  {t.__name__}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            import traceback
            print(f"FAIL  {t.__name__}: {e}")
            traceback.print_exc()
    print(f"\n{len(CASES) - failed}/{len(CASES)} passed")
    sys.exit(1 if failed else 0)
