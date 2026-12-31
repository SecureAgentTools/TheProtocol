"""90-TA: the rows of the cut sends go into the real es_emit_outbox in one statement, each under its own key.

Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://..., its name starting with test_).
"""
from __future__ import annotations

import importlib.util
import os
import pathlib
from urllib.parse import urlparse

import pytest

if not os.environ.get("FIRMS_TEST_DB"):
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import database, event_emitter, models  # noqa: E402

PG = os.environ["FIRMS_TEST_DB"]
MIGRATION = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0178_es_emit_outbox.py"


def _run_migration(conn):
    """The table as the product makes it: its unique key and its defaults are what is under test."""
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    spec = importlib.util.spec_from_file_location("m0178_90ta", MIGRATION)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with Operations.context(MigrationContext.configure(conn)):
        migration.upgrade()


@pytest.fixture()
async def sessions(monkeypatch):
    assert urlparse(PG).path.lstrip("/").startswith("test_"), "name a database whose name starts with test_"
    engine = create_async_engine(PG)
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
        await c.run_sync(_run_migration)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(database, "AsyncSessionLocal", maker)
    yield maker
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
    await engine.dispose()


def _payload(key, amount="1"):
    return {"event_type": "TokensTransferred", "aggregate_id": f"did:theprotocol:test:{key}", "aggregate_type": "Agent",
            "data": {"transaction_id": key, "amount": amount}, "idempotency_key": key}


async def _rows(maker):
    async with maker() as s:
        return {r.idempotency_key: r for r in (await s.execute(select(models.EsEmitOutbox))).scalars().all()}


async def test_one_statement_writes_exactly_the_new_rows_each_once(sessions):
    async with sessions() as s:
        s.add(models.EsEmitOutbox(event_type="TokensTransferred", aggregate_id="did:theprotocol:test:there", payload={"data": "first"},
                                  idempotency_key="key-there", last_error="written before"))
        await s.commit()

    ok = await event_emitter._outbox_enqueue_all(
        [_payload("key-there", amount="2"), _payload("key-new"), _payload("key-twice"), _payload("key-twice", amount="9")],
        event_emitter._CUT_BY_A_STOP)

    rows = await _rows(sessions)
    assert ok is True
    assert sorted(rows) == ["key-new", "key-there", "key-twice"]
    assert rows["key-there"].last_error == "written before" and rows["key-there"].payload == {"data": "first"}
    for key in ("key-new", "key-twice"):
        row = rows[key]
        assert (row.attempts, row.last_error, row.delivered_at, row.dead_at) == (0, event_emitter._CUT_BY_A_STOP, None, None)
        assert row.payload["data"] == {"transaction_id": key, "amount": "1"} and row.next_attempt_at is not None


async def test_more_rows_than_one_statement_holds_all_stand(sessions):
    # one statement takes at most 32,767 values, about 5,400 rows of this table
    ok = await event_emitter._outbox_enqueue_all([_payload(f"key-{i}") for i in range(6000)], event_emitter._CUT_BY_A_STOP)
    assert ok is True and len(await _rows(sessions)) == 6000
