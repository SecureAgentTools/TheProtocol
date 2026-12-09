"""V0681 80-DR (order gwo_48cdef497d08314fe79aefda): the demo responder's card lookup on a REAL Postgres. An agent is answered for only when its
own active card on this registry (a native agent's card, not a mirror) names exactly /api/v1/demo/<agent> as its endpoint: in `url` or its
first interface's url. A name's `_` is a letter here, not a wildcard. RED before: the module did not exist.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import os
import uuid

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.routers import demo_responder as dr  # noqa: E402

BASE = "https://sandbox-g.theprotocol.cloud/api/v1/demo/"
DEV = 1
D = lambda n: f"did:theprotocol:sandbox-g.theprotocol.cloud:{n:08d}-0000-4000-8000-000000000000"  # noqa: E731
NATIVE = {  # did -> (name, card_data, active)
    D(1): ("Lantern Wallet (demo)", {"url": BASE + "wallet", "supportedInterfaces": [{"url": BASE + "wallet"}]}, True),
    D(2): ("Iris's Helper (demo)", {"supportedInterfaces": [{"url": BASE + "iris_helper"}]}, True),
    D(3): ("A look-alike", {"url": BASE + "irisXhelper"}, True),
    D(4): ("Gone (demo)", {"url": BASE + "gone"}, False),
    D(5): ("Elsewhere", {"url": "https://sandbox-g.theprotocol.cloud/api/v1/other/wallet"}, True),
}
MIRROR = (D(9), "A mirror (demo)", {"url": BASE + "mirror", "federation_metadata": {"source_registry": "sbx-alpha"}})


@pytest.fixture
async def maker():
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as s:
        s.add(models.Developer(id=DEV, name="svc-tours", email="t@example.org", hashed_password="x", is_verified=True))
        await s.flush()
        for did, (name, card, active) in NATIVE.items():
            s.add(models.Agent(did=did, client_id=f"demo-{did.rsplit(':', 1)[-1][:8]}", hashed_client_secret="x", creator_developer_id=DEV, status="active"))
            await s.flush()
            s.add(models.AgentCard(id=uuid.uuid4(), agent_did=did, developer_id=DEV, name=name, description="demo",
                                   card_data={"name": name, **card}, is_active=active))
        did, name, card = MIRROR
        s.add(models.AgentCard(id=uuid.uuid4(), agent_did=None, developer_id=DEV, name=name, description="mirror",
                               card_data={"name": name, **card}, is_active=True))
        await s.commit()
    yield mk
    await engine.dispose()


async def _find(mk, name):
    async with mk() as s:
        return await dr.demo_agent(s, name)


async def test_an_own_card_naming_the_path_is_found(maker):
    assert (await _find(maker, "wallet"))["did"] == D(1)
    assert (await _find(maker, "iris_helper"))["did"] == D(2)          # its first interface names it
    assert (await _find(maker, "irisXhelper"))["did"] == D(3)          # `_` matched no other letter


async def test_a_mirror_an_inactive_card_and_another_path_are_not(maker):
    for name in ("mirror", "gone", "nobody", "other"):
        assert await _find(maker, name) is None, name
