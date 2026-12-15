"""V0683 83-SB: the learned tool listing's store (mcp/learned_toolsets) and migration 0309, on a REAL Postgres.

1. A group's first record writes its first and last use and a count of 1; each later record moves the last use and the
   count and keeps the first use. Core and misc are never stored, nor a name outside the group grammar.
2. A group unused for 60 days is no longer listed, a direct call's freshness does not bring it back, and the account's
   next record deletes it, so learning it again starts it afresh.
3. A direct call's freshness moves the last use of a learned group once it is a day old, never adds a group, and never
   touches another account's rows.
4. forget removes the named groups, or every group of the account; another account keeps its own.
5. listing and note_call through the real session: an agent's use counts for the agent's owner. (The real clock here: a
   use recorded at a fixed day would drop out of the listing 60 days after that day.)
6. A store that cannot be read (the table gone) lists no learned group and says so (FAILED) instead of failing the
   listing; a credential the registry does not take is still refused.
7. A developer's rows go with the developer (ON DELETE CASCADE); 0309's downgrade drops the table and its upgrade puts it
   back, the same as the model.
RED on v0682/cut2 (31df4e087): there is no mcp/learned_toolsets, no model and no migration 0309.
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import os
import pathlib
from contextlib import asynccontextmanager

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from alembic.operations import Operations  # noqa: E402
from alembic.runtime.migration import MigrationContext  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.mcp import learned_toolsets as L  # noqa: E402
from agentvault_registry.mcp.auth_bridge import MCPAuthContext  # noqa: E402

UTC = dt.timezone.utc
T0 = dt.datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
DAY = dt.timedelta(days=1)
VERSIONS = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions"


@pytest.fixture
async def engine():
    eng = create_async_engine(URL)
    async with eng.begin() as c:
        await c.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
        await c.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(eng, expire_on_commit=False)
    async with mk() as s:
        for i in (1, 2):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}",
                                   is_verified=True))
        await s.flush()
        s.add(models.Agent(id=7, did="did:theprotocol:test:a1", client_id="a1", hashed_client_secret="x",
                           creator_developer_id=1, status="active"))   # an id no developer has: the owner is not the agent
        await s.commit()
    yield eng
    await eng.dispose()


@pytest.fixture
def session(engine):
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


@pytest.fixture
def real_session(session, monkeypatch):
    """learned_toolsets' own DB context on this database, and a credential check that takes k1 (developer 1) only."""
    @asynccontextmanager
    async def ctx():
        async with session() as db:
            yield db

    async def auth(token, db):
        return {"k1": MCPAuthContext(auth_type="developer", developer_id=1, raw_token="k1")}.get(token, MCPAuthContext())
    monkeypatch.setattr(L, "get_db_context", ctx)
    monkeypatch.setattr(L, "authenticate_mcp_token", auth)
    monkeypatch.delenv("MCP_LEARNED_TOOLSETS", raising=False)
    return session


async def rows(engine, developer_id=None):
    q = "SELECT developer_id, toolset, first_used_at, last_used_at, use_count FROM mcp_learned_toolsets"
    q += " WHERE developer_id = :d ORDER BY toolset" if developer_id is not None else " ORDER BY developer_id, toolset"
    async with engine.connect() as c:
        res = await c.execute(text(q), {"d": developer_id} if developer_id is not None else {})
        return [tuple(r) for r in res]


async def test_a_record_counts_each_use_and_keeps_the_first(engine, session):
    async with session() as db:
        await L.record(db, 1, {"guild", "chat"}, now=T0)
        await L.record(db, 1, {"guild", "core", "misc", "Not A Group", ""}, now=T0 + DAY)
    assert await rows(engine) == [(1, "chat", T0, T0, 1), (1, "guild", T0, T0 + DAY, 2)]
    async with session() as db:
        assert await L.learned_groups(db, 1, now=T0 + DAY) == {"guild", "chat"}
        assert await L.learned_groups(db, 2, now=T0 + DAY) == set()


async def test_sixty_days_unused_is_no_longer_listed_and_the_next_record_starts_it_afresh(engine, session):
    async with session() as db:
        await L.record(db, 1, {"guild", "chat"}, now=T0)
        await L.record(db, 1, {"chat"}, now=T0 + 30 * DAY)
        await L.record(db, 2, {"guild"}, now=T0)
    day60, day61 = T0 + 60 * DAY, T0 + 60 * DAY + dt.timedelta(seconds=1)
    async with session() as db:
        assert await L.learned_groups(db, 1, now=day60) == {"guild", "chat"}, "60 days to the second still lists"
        assert await L.learned_groups(db, 1, now=day61) == {"chat"}
        assert await L.refresh(db, 1, {"guild"}, now=day61) == 0, "a dropped group stays dropped"
        assert await L.learned_groups(db, 1, now=day61) == {"chat"}
        await L.record(db, 1, {"wallet"}, now=day61)
    assert [r[1] for r in await rows(engine, 1)] == ["chat", "wallet"], "the next record deletes the stale row"
    assert [r[1] for r in await rows(engine, 2)] == ["guild"], "another account's stale row waits for its own record"
    async with session() as db:
        await L.record(db, 1, {"guild"}, now=day61)
    assert [r for r in await rows(engine, 1) if r[1] == "guild"] == [(1, "guild", day61, day61, 1)]


async def test_freshness_moves_a_day_old_last_use_and_adds_nothing(engine, session):
    async with session() as db:
        await L.record(db, 1, {"guild"}, now=T0)
        await L.record(db, 2, {"guild"}, now=T0)
        assert await L.refresh(db, 1, {"guild", "chat"}, now=T0 + dt.timedelta(hours=23)) == 0, "not yet a day old"
        assert await L.refresh(db, 1, {"guild", "chat"}, now=T0 + 40 * DAY) == 1
        assert await L.refresh(db, 1, set(), now=T0 + 40 * DAY) == 0
    assert await rows(engine, 1) == [(1, "guild", T0, T0 + 40 * DAY, 1)], "the count is the loads and uses, not calls"
    assert await rows(engine, 2) == [(2, "guild", T0, T0, 1)]


async def test_forget_removes_the_named_groups_or_all_of_them(engine, session):
    async with session() as db:
        await L.record(db, 1, {"guild", "chat", "wallet"}, now=T0)
        await L.record(db, 2, {"guild"}, now=T0)
        assert await L.forget(db, 1, {"guild"}) == 1
        assert await L.forget(db, 1, set()) == 0
        assert [r[1] for r in await rows(engine, 1)] == ["chat", "wallet"]
        assert await L.forget(db, 1, None) == 2
    assert await rows(engine, 1) == [] and [r[1] for r in await rows(engine, 2)] == ["guild"]


async def test_through_the_real_session_an_agents_use_counts_for_its_owner(engine, real_session):
    async with engine.connect() as c:
        agent_id = (await c.execute(text("SELECT id FROM agents WHERE client_id = 'a1'"))).scalar()
    agent = MCPAuthContext(auth_type="agent", agent_id=agent_id, agent_did="did:theprotocol:test:a1", raw_token="t")
    await L.note_call("a-key-of-developer-2", "theprotocol_guildBid", agent, via_invoke=True)
    assert [(r[0], r[1], r[4]) for r in await rows(engine)] == [(1, "guild", 1)]
    assert await L.listing("k1") == ({"guild"}, L.READ)
    assert await L.listing_groups("k1") == {"guild"}
    with pytest.raises(L.MCPAuthError):
        await L.listing_groups("not-a-credential")


async def test_a_store_that_cannot_be_read_lists_no_learned_group_and_says_so(engine, real_session):
    async with real_session() as db:
        await L.record(db, 1, {"guild"})
    assert await L.listing("k1") == ({"guild"}, L.READ)
    async with engine.begin() as c:
        await c.execute(text("DROP TABLE mcp_learned_toolsets"))
    assert await L.listing("k1") == (set(), L.FAILED)
    with pytest.raises(L.MCPAuthError):
        await L.listing("not-a-credential")


async def test_rows_go_with_the_developer_and_0309_runs_both_ways(engine, session):
    async with session() as db:
        await L.record(db, 1, {"guild"}, now=T0)
        await L.record(db, 2, {"chat"}, now=T0)
    async with engine.begin() as c:
        await c.execute(text("DELETE FROM agents WHERE creator_developer_id = 1"))
        await c.execute(text("DELETE FROM developers WHERE id = 1"))
    assert [(r[0], r[1]) for r in await rows(engine)] == [(2, "chat")]

    p = VERSIONS / "0309_mcp_learned_toolsets.py"
    spec = importlib.util.spec_from_file_location("m0309", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert (m.revision, m.down_revision) == ("0309_mcp_learned_toolsets", "0308_conversation_copy_unique")
    assert len(m.revision) <= 32

    def run(conn, step):
        with Operations.context(MigrationContext.configure(conn)):
            step()

    shape = text("SELECT column_name, data_type, is_nullable, column_default FROM information_schema.columns "
                 "WHERE table_schema = 'public' AND table_name = 'mcp_learned_toolsets' ORDER BY column_name")
    keys = text("SELECT c.contype, pg_get_constraintdef(c.oid) FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid "
                "WHERE t.relnamespace = 'public'::regnamespace AND t.relname = 'mcp_learned_toolsets' ORDER BY c.contype, 2")
    async with engine.begin() as c:
        model_shape, model_keys = (await c.execute(shape)).all(), (await c.execute(keys)).all()
        await c.run_sync(run, m.downgrade)
        gone = (await c.execute(text("SELECT to_regclass('public.mcp_learned_toolsets')"))).scalar()
        await c.run_sync(run, m.upgrade)
        mig_shape, mig_keys = (await c.execute(shape)).all(), (await c.execute(keys)).all()
    assert gone is None
    assert mig_shape == model_shape and len(mig_shape) == 5, (mig_shape, model_shape)
    assert mig_keys == model_keys, (mig_keys, model_keys)
    kinds = {k[0].decode() if isinstance(k[0], bytes) else k[0] for k in mig_keys}   # pg_constraint.contype is a "char"
    assert {"c", "f", "p"} <= kinds and any("ON DELETE CASCADE" in k[1] for k in mig_keys), mig_keys
