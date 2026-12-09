"""V0682 82-SM: the pending enforcement queue's pages cover every waiting action once, and its total counts them.

GET /api/v1/admin/enforcement/pending answers one page of the actions waiting for an administrator, newest first, and
since V0682 the number of waiting actions under the same filter (`total`), so the console can show the whole queue's
size and page through it. Actions filed in the same moment (one ruling files several) tied on the only sort key, so
two pages could list one action twice and another never. Through the real route function on a REAL Postgres: six
waiting actions with one filing time, paged two at a time, appear once each, in the order of their ids; the total
counts the waiting ones under the filter, never a decided one. RED before the change: the total is missing, and the
statement sorts on the filing time alone.

Skipped unless DISPUTES_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import datetime
import os
from types import SimpleNamespace

import pytest

DB = os.environ.get("DISPUTES_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres it may wipe: set DISPUTES_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.dialects import postgresql  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

AT = datetime.datetime(2026, 12, 5, 9, 30, tzinfo=datetime.timezone.utc)


@pytest.fixture
async def maker():
    from agentvault_registry.models import Base, EnforcementAction
    engine = create_async_engine(DB)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    m = async_sessionmaker(engine, expire_on_commit=False)
    async with m() as s:
        # six waiting actions filed in the same moment (four slashes, two suspensions), inserted out of id order,
        # one decided action filed later, and one older waiting action
        for n in (4, 1, 6, 3, 5, 2):
            s.add(EnforcementAction(id=f"ea_same_{n}", agent_did=f"did:theprotocol:test:a{n}",
                                    action_type="suspend" if n in (2, 5) else "slash_liquid", trigger="dispute_ruling",
                                    trigger_reference="d-1", amount=n, status="pending_approval",
                                    escalation_level=3, policy_version=0, created_at=AT))
        s.add(EnforcementAction(id="ea_decided", agent_did="did:theprotocol:test:d", action_type="slash_liquid",
                                trigger="dispute_ruling", trigger_reference="d-2", amount=1, status="executed",
                                escalation_level=3, policy_version=0, created_at=AT + datetime.timedelta(minutes=5)))
        s.add(EnforcementAction(id="ea_older", agent_did="did:theprotocol:test:o", action_type="slash_liquid",
                                trigger="dispute_ruling", trigger_reference="d-0", amount=1, status="pending_approval",
                                escalation_level=3, policy_version=0, created_at=AT - datetime.timedelta(days=1)))
        await s.commit()
    yield m
    await engine.dispose()


async def _page(maker, page, per_page, action_type=None):
    from agentvault_registry.routers import enforcement_admin as ea
    async with maker() as s:
        return await ea.list_pending_actions(action_type=action_type, page=page, per_page=per_page, db=s,
                                             admin=SimpleNamespace(id=1, is_admin=True))


async def test_the_pages_cover_every_waiting_action_once_newest_first(maker):
    pages = [await _page(maker, p, 2) for p in (1, 2, 3, 4, 5)]
    listed = [a["id"] for pg in pages for a in pg["items"]]
    assert listed == ["ea_same_6", "ea_same_5", "ea_same_4", "ea_same_3", "ea_same_2", "ea_same_1", "ea_older"]
    assert [pg["total"] for pg in pages] == [7] * 5
    assert pages[4]["items"] == []


async def test_the_total_counts_the_waiting_actions_under_the_filter(maker):
    first = await _page(maker, 1, 20, action_type="suspend")
    assert [a["id"] for a in first["items"]] == ["ea_same_5", "ea_same_2"]
    assert first["total"] == 2
    slashes = await _page(maker, 2, 2, action_type="slash_liquid")
    assert [a["id"] for a in slashes["items"]] == ["ea_same_3", "ea_same_1"]
    assert slashes["total"] == 5, "the decided action is not counted"


async def test_the_statement_breaks_a_tie_on_the_id(maker, monkeypatch):
    from agentvault_registry.crud import crud_enforcement
    seen = []
    async with maker() as s:
        real = s.execute

        async def _execute(stmt, *a, **k):
            seen.append(str(stmt.compile(dialect=postgresql.dialect())))
            return await real(stmt, *a, **k)
        monkeypatch.setattr(s, "execute", _execute)
        await crud_enforcement.get_pending_enforcement_actions(s, page=1, per_page=2)
    [listing] = seen
    assert "ORDER BY enforcement_actions.created_at DESC, enforcement_actions.id DESC" in listing
