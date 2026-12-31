"""V0691 91-CH: a contract is accepted once it was offered; a draft is not, at either accept door.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import os
from urllib.parse import urlparse

import pytest

URL = os.getenv("ORGS_TEST_DB", "")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException, Request  # noqa: E402
from sqlalchemy import select, text  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.routers import contracts as older  # noqa: E402
from tests import _treaty_guild as g  # noqa: E402
from tests._treaty_contracts import contract_world, create, relay  # noqa: E402,F401  (fixture)
from tests._treaty_guild import WORKER, guild_world  # noqa: E402,F401  (fixtures and names)
from tests.test_a2a_cross_root_v0686_db import frame, mk, world  # noqa: E402,F401  (fixtures)

assert "test" in urlparse(URL).path, "ORGS_TEST_DB must name a test database"
NAMED, STRANGER = "did:theprotocol:here:named", "did:theprotocol:here:stranger"


@pytest.fixture
async def w(contract_world):
    async with contract_world.mk() as db:
        for did, client in ((NAMED, "c-named"), (STRANGER, "c-stranger")):
            db.add(models.Agent(did=did, client_id=client, hashed_client_secret="x", creator_developer_id=2, status="active",
                                liquid_balance=0))
        await db.commit()
    return contract_world


async def _older_accept(w, cid: str, did: str) -> HTTPException:
    async with w.mk() as db:
        agent = (await db.execute(select(models.Agent).where(models.Agent.did == did))).scalar_one()
        with pytest.raises(HTTPException) as refused:
            await older.accept_contract(cid, older.ContractAccept(upgrader_agent_did=did),
                                        Request({"type": "http", "headers": [], "method": "POST", "path": "/"}), db=db, current_agent=agent)
    return refused.value


async def _row(w, cid: str) -> tuple:
    async with w.mk() as db:
        return tuple((await db.execute(text("SELECT status, provider_did FROM contracts WHERE id=:c"), {"c": cid})).one())


async def test_a_draft_is_not_accepted_at_the_older_door(w):
    named = await create(w, provider=NAMED, draft=True)
    open_to_anyone = await create(w, provider=None, draft=True)
    before = g.units(w)
    for cid, did in ((named, NAMED), (open_to_anyone, NAMED), (open_to_anyone, STRANGER)):
        refused = await _older_accept(w, cid, did)
        assert refused.status_code == 400 and "not found or not in PROPOSED" in refused.detail, (cid, did, refused.detail)
    assert await _row(w, named) == ("draft", NAMED) and await _row(w, open_to_anyone) == ("draft", None)
    assert g.units(w) == before, "nothing was set aside"


async def test_the_claim_itself_takes_an_offered_contract_only(w):
    """The accept's second line: the UPDATE that claims it asks the status again, so a draft that reaches it is not claimed either."""
    cid = await create(w, provider=NAMED, draft=True)
    before = g.units(w)
    async with w.mk() as db:
        c = await older._resolve(db, cid)
        with pytest.raises(HTTPException) as refused:
            await older._do_accept(db, c, provider_did=NAMED, via=None)
    assert refused.value.status_code == 400 and "not found or not in PROPOSED" in refused.value.detail
    assert await _row(w, cid) == ("draft", NAMED) and g.units(w) == before


async def test_another_registrys_accept_of_a_draft_is_refused(w):
    cid = await create(w, provider=WORKER, draft=True)
    before = g.units(w)
    out = await relay(w, cid, "offer.accept", status=None)
    assert (await _row(w, cid))[0] == "draft" and g.units(w) == before, out


async def test_the_offered_contract_is_accepted_at_the_older_door(w, monkeypatch):
    """The control: the same door takes the same contract once it was sent."""
    cid = await create(w, provider=NAMED)
    async with w.mk() as db:
        agent = (await db.execute(select(models.Agent).where(models.Agent.did == NAMED))).scalar_one()
        out = await older.accept_contract(cid, older.ContractAccept(upgrader_agent_did=NAMED),
                                          Request({"type": "http", "headers": [], "method": "POST", "path": "/"}), db=db, current_agent=agent)
    assert out.status == "ACCEPTED" and await _row(w, cid) == ("agreed", NAMED)
