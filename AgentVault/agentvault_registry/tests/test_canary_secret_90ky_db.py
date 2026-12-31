"""90-KY point 3: an agent's new secret is written to its test row by the door that made it. Both doors, on a REAL Postgres.

Skipped unless DISPUTES_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import os

import pytest

DB = os.environ.get("DISPUTES_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres it may wipe: set DISPUTES_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import select  # noqa: E402

from agentvault_registry.services import canary_secret  # noqa: E402
from tests.test_agent_key_sign_in_v0688_db import RESET, ROTATE, owners, with_the_secret  # noqa: E402
from tests.test_agent_own_key_v0688_db import SECRETS, hashed, w  # noqa: E402,F401


@pytest.fixture()
def passphrase(monkeypatch):
    monkeypatch.setenv("REGISTRY_SIGNING_KEY_PASSPHRASE", "a-passphrase-for-this-test-only")


async def two_test_agents(w):
    async with w.mk() as s:
        for i, did in enumerate((w.did, w.second)):
            s.add(w.models.CanaryAgent(agent_did=did, client_id=f"c-{i}", client_secret=SECRETS[i], registry_id="here",
                                       registry_url="https://home.test", frame="test", is_active=True, prefund_amount=0, notes="t"))
        await s.commit()


async def row(w, did):
    async with w.mk() as s:
        r = (await s.execute(select(w.models.CanaryAgent).where(w.models.CanaryAgent.agent_did == did))).scalar_one()
        return r.client_id, r.client_secret


async def test_the_administrators_rotation_writes_the_new_one_to_the_row(w, passphrase):
    await two_test_agents(w)
    r = await w.outside.post(ROTATE.format(w.did), headers=w.person["admin"])
    assert r.status_code == 200, r.text
    client_id, stored = await row(w, w.did)
    assert stored.startswith("aesgcm:") and canary_secret.opened(stored) == r.json()["new_client_secret"] and client_id == "c-0"
    assert (await with_the_secret(w, client_id, canary_secret.opened(stored))).status_code == 200   # what the runner will send
    assert await row(w, w.second) == ("c-1", SECRETS[1])                                            # the other agent's row stays


async def test_the_owners_reset_writes_the_new_client_id_and_secret(w, passphrase):
    await two_test_agents(w)
    r = await owners(w, RESET)
    assert r.status_code == 200, r.text
    client_id, stored = await row(w, w.did)
    assert client_id == r.json()["client_id"] != "c-0" and canary_secret.opened(stored) == r.json()["client_secret"]
    assert stored.startswith("aesgcm:")
    assert (await with_the_secret(w, client_id, canary_secret.opened(stored))).status_code == 200
    assert await row(w, w.second) == ("c-1", SECRETS[1])


async def test_an_agent_without_a_test_row_gets_none(w, passphrase):
    r = await owners(w, RESET)
    assert r.status_code == 200, r.text
    async with w.mk() as s:
        assert (await s.execute(select(w.models.CanaryAgent))).scalars().all() == []
