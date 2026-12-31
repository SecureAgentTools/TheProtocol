"""V0691 90-SM B3: an administrator's row can carry the type "discovered" (rows retyped before V0688). Such a row is now
pulled by this registry, kept from the fan-out and published. Nothing is taken away: a crawl's row typed "frame" is pulled
and published as before (its card carries the licence), and a crawl's row typed "discovered" is neither."""
from __future__ import annotations

import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.background_tasks import federation_sync as fs  # noqa: E402
from agentvault_registry.crud import crud_peer_registry  # noqa: E402

PERSON, CRAWL = "admin@example.org", "bfs-discovered@theprotocol.cloud"
# name, type, contact, status: the four cases, and two rows nobody publishes
ROWS = [("set-typed-discovered", "discovered", PERSON, "ACTIVE"), ("set-frame", "frame", PERSON, "ACTIVE"),
        ("crawl-typed-frame", "frame", CRAWL, "ACTIVE"), ("crawl-typed-discovered", "discovered", CRAWL, "ACTIVE"),
        ("set-partner", "partner", PERSON, "ACTIVE"), ("set-gone", "frame", PERSON, "INACTIVE")]


@pytest.fixture
async def db(monkeypatch):
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", "example.org")
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        session.add(models.Developer(id=1, name="a", email="a@example.org", hashed_password="x", handle="a", is_verified=True))
        await session.flush()
        for name, kind, contact, status in ROWS:
            session.add(models.PeerRegistry(owner_developer_id=1, name=name, base_url=f"https://{name}.example.net", peer_type=kind,
                                            admin_contact_email=contact, status=status, discovery_auth_info={}))
        await session.commit()
        yield session
    await engine.dispose()


async def test_the_published_list_gains_the_administrators_discovered_row_and_loses_nothing(db):
    listed = {p.name for p in await crud_peer_registry.list_active_peer_registries(db)}
    assert listed == {"set-typed-discovered", "set-frame", "crawl-typed-frame"}
    assert await crud_peer_registry.count_active_peer_registries(db) == 3


async def test_the_pull_dials_every_row_but_a_crawls_discovered_one(db):
    every, dialled = await fs.registry_card_peers(db)
    assert {p.name for p in dialled} == {"set-typed-discovered", "set-frame", "set-partner", "crawl-typed-frame"}
    assert {p.name for p in every} - {p.name for p in dialled} == {"crawl-typed-discovered"}


async def test_our_own_reachable_operator_is_dialled_though_a_crawl_wrote_it(db):
    op = models.PeerRegistry(owner_developer_id=1, name="op", base_url="https://op-x.example.org", peer_type="discovered",
                             admin_contact_email=CRAWL, status="ACTIVE", discovery_auth_info={})
    assert fs.pulled_directly(op) is True


def test_the_overwrite_guard_asks_the_pulls_own_question():
    import inspect
    source = inspect.getsource(fs)
    assert source.count("pulled_directly(peer_row)") == 1 and 'peer_row.peer_type != "discovered"' not in source
