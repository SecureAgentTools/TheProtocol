"""V0681 80-OG (order gwo_0a67a51757f388777a8658b7) on a REAL PostgreSQL: an operator's stated genesis is the root row it holds, read
through federation_licence.get_cert on the schema the models build. A replaced root is not stated; an operator that holds no root
states nothing. test_operator_genesis_v0681.py holds the rule and the guards (configured(), the licence worker) on stand-ins.
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
RED before: stated_genesis did not exist.
"""
from __future__ import annotations

import datetime as dt
import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import federation_licence as fl  # noqa: E402

GENESIS = "sandbox-a.theprotocol.cloud"


def _cert(hash_, *, role="root", type_="genesis", state="active", td=GENESIS):
    return models.FederationLicenceCert(hash=hash_, role=role, lid=hash_[:36], type=type_, sub_trust_domain=td, sub_name="Sandbox Alpha",
                                        iss_trust_domain=td, plan="genesis", issued_at=dt.datetime.now(dt.timezone.utc), state=state,
                                        jws="h.p.s")


@pytest.fixture
async def s(monkeypatch):
    for k in ("FEDERATION_GENESIS_TRUST_DOMAIN", "FEDERATION_GENESIS_CERT_HASH", "FEDERATION_LICENCE_MODE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("OPERATOR_DID", "did:theprotocol:op-test")
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        yield session
    await engine.dispose()


async def test_the_operator_states_the_root_row_it_holds(s):
    assert await fl.stated_genesis(s) == (None, None)                       # no root held: nothing stated
    s.add(_cert("a" * 64, state="replaced"))                                # an older root the newer one replaced
    s.add(_cert("5c8fdcde5283ff93" + "b" * 48))
    s.add(_cert("c" * 64, role="held_operator", type_="operator"))          # its own operator licence is no genesis
    await s.commit()
    assert await fl.stated_genesis(s) == (GENESIS, "5c8fdcde5283ff93" + "b" * 48)
    assert fl.configured() is False
