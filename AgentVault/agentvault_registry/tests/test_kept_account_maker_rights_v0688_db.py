"""V0688 88-LN: the id of the person who made an organization's account gives them no right over it, on a REAL Postgres.

An organization's treasury, a listing's account and the exchange's gateway are rows of `agents` the registry keeps for what they serve. Their
`creator_developer_id` is whoever set the organization up. It used to give that person, with nothing taken from the account, the owner's freeze
(and its lift), the delete of the row, the move into and out of an organization, a reputation bond and the roles of the account. Here the person is
also the owner of the organization, so even the organization's own authority does not move such an account. Every door answers a kept account as it
answers an agent that is not the caller's, and an agent the person made is treated as before.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import os
import uuid

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.routers import agent_authz_api, developers, organizations, reputation_bond  # noqa: E402
from agentvault_registry.services import owner_freeze  # noqa: E402

KEPT = {"an organization's treasury": "did:theprotocol:orgtreasury-meridian", "a listing's account": "did:theprotocol:org-mrd-treasury",
        "the exchange's gateway": "did:theprotocol:agora-gateway-ecu"}
MINE = "did:theprotocol:ours.test:00000000-0000-4000-8000-000000000001"


@pytest.fixture
async def w(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
        await c.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as s:
        maker = models.Developer(name="maker", email="maker@example.org", hashed_password="x", is_verified=True)
        s.add(maker)
        await s.flush()
        org = models.Organization(id=str(uuid.uuid4()), name="Meridian", slug="meridian", owner_id=maker.id, is_active=True)
        s.add(org)
        s.add(models.OrganizationMember(id=str(uuid.uuid4()), organization_id=org.id, developer_id=maker.id, role="owner", is_active=True))
        await s.flush()
        for n, d in enumerate([MINE, *KEPT.values()]):
            s.add(models.Agent(did=d, client_id=f"c{n}", hashed_client_secret="h", creator_developer_id=maker.id, status="active",
                               organization_id=None if d == MINE else org.id))
        await s.commit()
        seen = type("W", (), {})()
        seen.s, seen.maker, seen.org_id = s, maker, org.id
        yield seen
    await engine.dispose()


async def organization_of(w, did):
    return (await w.s.execute(text("SELECT organization_id FROM agents WHERE did = :d"), {"d": did})).scalar_one()


@pytest.mark.parametrize("what, did", list(KEPT.items()))
async def test_the_owners_freeze_does_not_reach_a_kept_account(w, what, did):
    with pytest.raises(owner_freeze.FreezeError) as e:
        await owner_freeze.owned_agent(w.s, did, w.maker)
    assert (e.value.status, e.value.code) == (404, "not_found"), what
    assert (await owner_freeze.owned_agent(w.s, MINE, w.maker)).did == MINE


@pytest.mark.parametrize("what, did", list(KEPT.items()))
async def test_the_row_of_a_kept_account_is_not_deleted_by_its_maker(w, what, did):
    with pytest.raises(HTTPException) as e:
        await developers.delete_developer_agent(did, w.s, w.maker)
    assert e.value.status_code == 404 and e.value.detail == "Agent not found or not authorized", what
    assert (await w.s.execute(text("SELECT status FROM agents WHERE did = :d"), {"d": did})).scalar_one() == "active"
    assert await developers.delete_developer_agent(MINE, w.s, w.maker) is None
    assert (await w.s.execute(text("SELECT status FROM agents WHERE did = :d"), {"d": MINE})).scalar_one() == "revoked"


@pytest.mark.parametrize("what, did", list(KEPT.items()))
async def test_a_kept_account_is_neither_assigned_nor_taken_out_of_its_organization(w, what, did):
    other = models.Organization(id=str(uuid.uuid4()), name="Other", slug="other", owner_id=w.maker.id, is_active=True)
    w.s.add(other)
    w.s.add(models.OrganizationMember(id=str(uuid.uuid4()), organization_id=other.id, developer_id=w.maker.id, role="owner", is_active=True))
    await w.s.commit()
    with pytest.raises(HTTPException) as e:
        await organizations.assign_agent_to_org(other.id, did, team_id=None, leave_organization_id=w.org_id, developer=w.maker, db=w.s)
    assert e.value.status_code == 403 and "nobody assigns it" in e.value.detail, what
    with pytest.raises(HTTPException) as e:
        await organizations.unassign_agent_from_org({"kind": "developer", "developer": w.maker}, w.org_id, did, w.s)
    assert e.value.status_code == 403 and "nobody takes it out" in e.value.detail, what
    assert await organization_of(w, did) == w.org_id


async def test_an_agent_the_person_made_is_assigned_and_taken_out_as_before(w):
    await organizations.assign_agent_to_org(w.org_id, MINE, team_id=None, leave_organization_id=None, developer=w.maker, db=w.s)
    assert await organization_of(w, MINE) == w.org_id
    await organizations.unassign_agent_from_org({"kind": "developer", "developer": w.maker}, w.org_id, MINE, w.s)
    assert await organization_of(w, MINE) is None


@pytest.mark.parametrize("what, did", list(KEPT.items()))
async def test_a_kept_account_is_no_ones_to_bond_and_no_ones_to_give_roles(w, what, did):
    with pytest.raises(HTTPException) as e:
        await reputation_bond._owned_agent(w.s, w.maker, did)
    assert e.value.status_code == 404, what
    with pytest.raises(HTTPException) as e:
        await agent_authz_api._load_owned_agent(w.s, did, w.maker)
    assert e.value.status_code == 403 and e.value.detail == "Not your agent", what
    assert (await reputation_bond._owned_agent(w.s, w.maker, MINE)).did == MINE
    assert (await agent_authz_api._load_owned_agent(w.s, MINE, w.maker)).did == MINE
