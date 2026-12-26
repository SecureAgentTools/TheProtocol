"""F8: the deposit reference a parked route keeps, on a real Postgres.

A route that was parked while carrying a deposit reference (`agdep:<order id>`) keeps it on its dead-letter row, so the keeper that delivers it
later pays with the same text under the same key. The pieces that touch the database, as the tests of the engine and the keeper
(tests/test_route_memo_v0688.py) stand them in:

  migration 0331   the column (additive, nullable, 64 characters), its downgrade, a second upgrade that changes nothing
  recorder         _record_fx_dead_letter writes the reference when it is given one, and a row written without one is the row it always was;
                   the first write of a route stands (the table's one row per route)
  model            the keeper reads the column through the ORM row
  parked listing   /federation/fx/parked-at hands the far keeper the reference with each row

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import datetime
import importlib.util
import inspect
import os
import pathlib
import uuid

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.routers import federation_sync as fs  # noqa: E402
from agentvault_registry.routers import teg_integration as ti  # noqa: E402

MIGRATION = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0334_fx_dead_letter_memo.py"
ORDER = "3f1c6f7a-0b5e-4d5b-9f17-0a2d9d3b6f01"
REF = f"agdep:{ORDER}"
ROUTER = "did:theprotocol:fx-router-sbxa"
ORIGIN = "did:theprotocol:agora-gateway-sbxalphaop-sbxa"
RECEIVER = "did:theprotocol:trader-1"


def migration():
    spec = importlib.util.spec_from_file_location("m0331", MIGRATION)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_migration(sync_conn, which):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    with Operations.context(MigrationContext.configure(sync_conn)):
        getattr(migration(), which)()


def new_route() -> str:
    return str(uuid.uuid4())


@pytest.fixture
async def mk():
    engine = create_async_engine(URL)
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
        await c.run_sync(models.Base.metadata.create_all)
        await c.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ux_fx_route_dead_letters_route_id ON fx_route_dead_letters (route_id)"))   # migration 0085
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def record(mk, route, **kw):
    async with mk() as s:
        await ti._record_fx_dead_letter(s, route_id=route, origin_did=ORIGIN, amount="1.99", currency="SBXA", parked_at_did=ROUTER,
                                        receiver_did=RECEIVER, **kw)


async def row_of(mk, route):
    async with mk() as s:
        return (await s.execute(select(models.FxRouteDeadLetter).where(models.FxRouteDeadLetter.route_id == route))).scalar_one()


async def columns(conn):
    return {r[0]: (r[1], r[2]) for r in (await conn.execute(text(
        "SELECT column_name, is_nullable, character_maximum_length FROM information_schema.columns WHERE table_name='fx_route_dead_letters'"
    ))).all()}


async def test_migration_0331_adds_the_column_and_takes_it_away_again(mk):
    engine = mk.kw["bind"]
    async with engine.begin() as c:
        await c.execute(text("ALTER TABLE fx_route_dead_letters DROP COLUMN memo"))            # the table as 0330 left it
        assert "memo" not in await columns(c)
        await c.run_sync(run_migration, "upgrade")
        assert (await columns(c))["memo"] == ("YES", 64)
        await c.run_sync(run_migration, "upgrade")                                             # twice is no error, nothing changes
        assert (await columns(c))["memo"] == ("YES", 64)
        await c.execute(text(
            "INSERT INTO fx_route_dead_letters (id, route_id, origin_did, amount, currency, parked_at_did, phase, status, retries, created_at) "
            "VALUES ('i1', 'r1', 'o', 1, 'SBXA', 'p', 'pre_conversion', 'pending', 0, now())"))
        assert (await c.execute(text("SELECT memo FROM fx_route_dead_letters WHERE id = 'i1'"))).scalar() is None   # a row before this has none
        await c.run_sync(run_migration, "downgrade")
        assert "memo" not in await columns(c)
        await c.run_sync(run_migration, "downgrade")                                           # twice is no error
        await c.run_sync(run_migration, "upgrade")
        assert "memo" in await columns(c)
        assert (await c.execute(text("SELECT count(*) FROM fx_route_dead_letters"))).scalar() == 1, "the rows stay through both ways"


async def test_the_migration_leaves_a_database_without_the_table_alone(mk):
    engine = mk.kw["bind"]
    async with engine.begin() as c:
        await c.execute(text("DROP TABLE fx_route_dead_letters"))
        await c.run_sync(run_migration, "upgrade")
        await c.run_sync(run_migration, "downgrade")


async def test_the_recorder_writes_the_reference_it_is_given(mk):
    route = new_route()
    await record(mk, route, phase="egress_unknown", memo=REF)
    row = await row_of(mk, route)
    assert row.memo == REF and row.phase == "egress_unknown" and row.status == "pending" and row.receiver_did == RECEIVER


@pytest.mark.parametrize("memo", [None, ""])
async def test_a_row_written_without_a_reference_is_the_row_it_always_was(mk, memo):
    route = new_route()
    await record(mk, route, phase="egress_unknown", memo=memo)
    row = await row_of(mk, route)
    assert row.memo is None and row.phase == "egress_unknown" and row.status == "pending"


async def test_the_first_write_of_a_route_stands(mk):
    route = new_route()
    await record(mk, route, phase="egress_unknown", memo=REF)
    await record(mk, route, phase="egress_unknown", memo=f"agdep:{uuid.uuid4()}")
    await record(mk, route, phase="pre_conversion")
    assert (await row_of(mk, route)).memo == REF


async def test_the_recorder_writes_it_beside_the_other_optional_columns(mk):
    route = new_route()
    await record(mk, route, phase="post_conversion_remote", memo=REF, swap_stage="credit", dest_teg_id="teg-b", dest_registry_id="sbx-beta",
                 cross_root={"root": "partner"}, began=datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=1))
    row = await row_of(mk, route)
    assert row.memo == REF and row.swap_stage == "credit" and row.dest_teg_id == "teg-b" and row.cross_root == {"root": "partner"}


async def test_the_parked_listing_hands_the_far_keeper_the_reference_with_the_row(mk, monkeypatch):
    with_ref, without = new_route(), new_route()
    old = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=1)
    await record(mk, with_ref, phase="post_conversion_remote", memo=REF, began=old)
    await record(mk, without, phase="post_conversion_remote", began=old)

    async def _ok(*a, **k):
        return None
    monkeypatch.setattr(fs, "_fxsh_require_enabled", lambda: None)
    monkeypatch.setattr(fs, "_fxsh_validate_router", _ok)
    listing = inspect.unwrap(fs.fx_parked_at)
    async with mk() as s:
        out = await listing(router_did=ROUTER, min_age_sec=900, limit=25, db=s, spiffe_id="spiffe://frame-b/service/registry")
    got = {r["route_id"]: r["memo"] for r in out["rows"]}
    assert got == {with_ref: REF, without: None}, got
