"""V0672 72-OP3 (order gwo_638e07c16d3571d6d28518e6), on a REAL Postgres: a peer row that names this registry itself is never
listed as its peer (GET /api/v1/federation/registries, the route's own function) and is deactivated with a reason by the
federation cycle's pass, never deleted (a deleted row is re-inserted by the next fan-out, and only a deleted row triggers the
card GC). RED before: the operator listed itself, and nothing deactivated the row.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from tests.test_one_registry_name_v0672 import OPERATOR, _env  # noqa: E402


@pytest.fixture
async def mk(monkeypatch):
    _env(monkeypatch, OPERATOR)
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        s.add(models.Developer(id=1, name="admin", email="admin@example.org", hashed_password="x", is_verified=True, is_admin=True))
        await s.flush()
        for name, base, ptype in (("shenzhen", "https://shenzhen.op.theprotocol.cloud:8443", "discovered"),
                                  ("ASIA", "https://asia.theprotocol.cloud:8443", "frame"),
                                  ("hochiminh", "https://hochiminh.op.theprotocol.cloud:8443", "discovered")):
            s.add(models.PeerRegistry(name=name, base_url=base, status="ACTIVE", peer_type=ptype, owner_developer_id=1,
                                      admin_contact_email="admin@local", discovery_auth_info={}))
        await s.commit()
    yield maker
    await engine.dispose()


async def test_an_operator_never_lists_itself_and_its_own_row_is_deactivated_with_a_reason(mk):
    from agentvault_registry.routers import registry_health as R
    from agentvault_registry.services import peer_self_rows as ps
    async with mk() as db:
        listed = await R.list_federated_registries(status_filter=None, page=1, per_page=20, db=db, viewer=None)
    assert sorted(p.registry_name for p in listed) == ["ASIA", "hochiminh"]
    async with mk() as db:
        assert await ps.deactivate_self_rows(db) == ["shenzhen"]
    async with mk() as db:
        rows = {r.name: r for r in (await db.execute(select(models.PeerRegistry))).scalars().all()}
    assert set(rows) == {"shenzhen", "ASIA", "hochiminh"}                       # deactivated, never deleted
    own = rows["shenzhen"]
    assert (own.status, own.deactivated_reason) == ("INACTIVE", ps.SELF_REASON) and own.deactivated_at is not None
    assert len(ps.SELF_REASON) <= 64
    assert (rows["ASIA"].status, rows["hochiminh"].status) == ("ACTIVE", "ACTIVE")
    async with mk() as db:
        assert await ps.deactivate_self_rows(db) == []                          # a second pass finds nothing
