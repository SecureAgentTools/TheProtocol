"""V0674 74-TO (order gwo_2f8a27a9adba795c4d6ccace; found by 74-TL, sessionlogs2026/handins_v0674/74-TL.md): an agent's writes to an organization's
spend limits only tighten. On a REAL PostgreSQL through the REAL organizations router (every door that writes the limits: PUT /{org}/settings,
PUT /{org} with settings, PUT and DELETE /{org}/settings/procurement-limits/{key}).

Measured on v0673/cut (74-TL): an agent holding the organization's OWNER authority set its own procurement_limits entry to 0 (unlimited) and
procurement_limit_day and procurement_limit_default to 0 (no budget), each answered 200, so the limits never bound an owner agent.

Pinned:
  - an AGENT's write to procurement_limit_default, procurement_limit_day or procurement_limits may only tighten: lower a value, or set one where
    none was at or below what binds today (an entry's: its own, else the default); raising, removing or setting 0 (unlimited) is refused 403
    naming the rule, nothing is written, and the refusal is on the organization's audit trail;
  - a PERSON (an owner or admin login) still raises and removes, as before; an admin agent is refused as before (it needs owner);
  - a write that names no limit is untouched.
RED before: every agent write answered 200. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import os
import uuid
from types import SimpleNamespace
from urllib.parse import quote

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import org_authz  # noqa: E402

ORG = "org-to"
START = {"procurement_limit_default": "20", "procurement_limit_day": "100"}
RULE = "an agent can only tighten a spend limit; a person raises it"


@pytest.fixture
async def world(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        from agentvault_registry.security_oauth import audit_logger as al
        values = ", ".join(f"'{e.value}'" for e in al.SecurityEventType)
        await conn.execute(text(f"CREATE TYPE security_event_type AS ENUM ({values})"))
        await conn.run_sync(al.Base.metadata.create_all)                     # the audit trail, as production has it
    mk = async_sessionmaker(engine, expire_on_commit=False)
    dids = {}
    async with mk() as s:
        for i, role in ((1, "owner"), (2, "admin")):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True))
        await s.flush()
        s.add(models.Organization(id=ORG, name="TO", slug="to", owner_id=1, is_active=True, settings=dict(START)))
        await s.flush()
        s.add(models.OrganizationMember(id="om-1", organization_id=ORG, developer_id=1, role="owner", is_active=True))
        s.add(models.OrganizationMember(id="om-2", organization_id=ORG, developer_id=2, role="admin", is_active=True))
        for lvl in ("owner", "admin"):
            did = f"did:theprotocol:home.test:{lvl}-{uuid.uuid4()}"
            s.add(models.Agent(did=did, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x", creator_developer_id=1,
                               status="active", enforcement_status="active", organization_id=ORG))
            await s.flush()
            s.add(models.AgentDelegationGrant(principal_type="org", principal_ref="org:to", delegate_agent_did=did,
                                              permissions=sorted(org_authz.ORG_ROLE_PERMISSION_DEFAULTS[lvl] | {"guild.post_for_org"})))
            dids[lvl] = did
        await s.commit()
    from agentvault_registry.services import organization_service

    async def _no_event(*a, **k):        # the audit decorator's emit (its own tests: test_org_audit_*)
        return None
    monkeypatch.setattr(organization_service, "_emit_org_event", _no_event)
    yield SimpleNamespace(mk=mk, owner=dids["owner"], admin=dids["admin"])
    await engine.dispose()


async def call(w, who, method, path, json=None):
    """The real organizations router over the real database, as `who`: an agent's DID, or a developer id."""
    from fastapi import FastAPI
    from agentvault_registry import database
    from agentvault_registry.errors import register_error_handlers
    from agentvault_registry.routers import organizations as orgs
    from agentvault_registry.security import get_current_actor_for_read_or_key
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(orgs.router)

    async def get_db():
        async with w.mk() as s:
            yield s
    actor = ({"kind": "agent", "agent_did": who} if isinstance(who, str)
             else {"kind": "developer", "developer": SimpleNamespace(id=who, name=f"d{who}", is_admin=False)})
    app.dependency_overrides[database.get_db] = get_db
    app.dependency_overrides[get_current_actor_for_read_or_key] = lambda: actor
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://reg.test") as c:
        return await c.request(method, f"/api/v1/organizations/{ORG}" + path, json=json)


def entry(key):
    return f"/settings/procurement-limits/{quote(key, safe='')}"


async def settings(w):
    async with w.mk() as s:
        return (await s.get(models.Organization, ORG)).settings


async def set_settings(w, value):
    async with w.mk() as s:
        await s.execute(text("UPDATE organizations SET settings = CAST(:v AS json) WHERE id = :o"), {"v": __import__("json").dumps(value), "o": ORG})
        await s.commit()


async def refusals(w):
    async with w.mk() as s:
        return [(r[0], r[1]) for r in (await s.execute(text(
            "SELECT action, outcome FROM security_audit_logs WHERE action = 'org.settings_refused' ORDER BY timestamp"))).all()]


def refused(r):
    return r.status_code == 403 and RULE in r.text


@pytest.mark.asyncio
async def test_an_owner_agent_cannot_raise_remove_or_unlimit_its_own_entry(world):
    w = world
    await set_settings(w, {**START, "procurement_limits": {w.owner: "10"}})
    for amount in ("15", "0"):                                                               # a raise, and unlimited
        r = await call(w, w.owner, "PUT", entry(w.owner), {"amount": amount})
        assert refused(r), (amount, r.status_code, r.text)                                   # red before: 200
    assert refused(await call(w, w.owner, "DELETE", entry(w.owner)))                         # removing: the default (20) would bind
    assert (await settings(w))["procurement_limits"] == {w.owner: "10"}                      # nothing written
    assert len(await refusals(w)) == 3 and {o for _a, o in await refusals(w)} == {"denied"}  # each on the audit trail


@pytest.mark.asyncio
async def test_an_owner_agent_cannot_raise_or_unlimit_the_default_or_the_day_budget(world):
    w = world
    for patch in ({"procurement_limit_day": "200"}, {"procurement_limit_day": "0"}, {"procurement_limit_default": "30"},
                  {"procurement_limit_default": "0"}, {"procurement_limit_day": "0", "procurement_limit_default": "0"}):
        r = await call(w, w.owner, "PUT", "/settings", patch)
        assert refused(r), (patch, r.status_code, r.text)
    r = await call(w, w.owner, "PUT", "", {"settings": {"procurement_limit_day": "500"}})     # the other door that writes settings
    assert refused(r), r.text
    assert {k: (await settings(w))[k] for k in START} == START


@pytest.mark.asyncio
async def test_an_owner_agent_can_lower_a_limit_and_set_one_where_none_was(world):
    w = world
    assert (await call(w, w.owner, "PUT", entry(w.owner), {"amount": "15"})).status_code == 200   # none was: the default 20 bound it
    assert (await call(w, w.owner, "PUT", entry(w.owner), {"amount": "12"})).status_code == 200   # lower
    assert (await call(w, w.owner, "PUT", "/settings", {"procurement_limit_day": "80", "procurement_limit_default": "18"})).status_code == 200
    st = await settings(w)
    assert (st["procurement_limits"][w.owner], st["procurement_limit_day"], st["procurement_limit_default"]) == ("12", "80", "18")
    assert await refusals(w) == []


@pytest.mark.asyncio
async def test_an_entry_set_where_none_was_above_the_default_is_a_raise(world):
    w = world
    assert refused(await call(w, w.owner, "PUT", entry(w.owner), {"amount": "25"}))         # the default 20 binds it today
    await set_settings(w, {"procurement_limit_day": "100"})                                  # no default: an entry where none was tightens
    assert (await call(w, w.owner, "PUT", entry(w.owner), {"amount": "25"})).status_code == 200


@pytest.mark.asyncio
async def test_replacing_the_map_without_an_entry_is_a_removal(world):
    w = world
    other = "did:theprotocol:home.test:other-" + str(uuid.uuid4())
    await set_settings(w, {**START, "procurement_limits": {w.owner: "10", other: "5"}})
    r = await call(w, w.owner, "PUT", "/settings", {"procurement_limits": {w.owner: "10"}})  # the PUT replaces the map: `other` goes
    assert refused(r), r.text
    r = await call(w, w.owner, "PUT", "/settings", {"procurement_limits": {w.owner: "8", other: "5"}, "public_listing": True})
    assert r.status_code == 200, r.text                                                      # every entry kept or lowered
    assert (await settings(w))["procurement_limits"] == {w.owner: "8", other: "5"}


@pytest.mark.asyncio
async def test_a_write_naming_no_limit_and_a_person_are_unchanged(world):
    w = world
    assert (await call(w, w.owner, "PUT", "/settings", {"public_listing": True})).status_code == 200
    assert (await call(w, 1, "PUT", "/settings", {"procurement_limit_day": "500", "procurement_limit_default": "0"})).status_code == 200
    assert (await call(w, 1, "PUT", entry(w.owner), {"amount": "0"})).status_code == 200
    assert (await call(w, 2, "DELETE", entry(w.owner))).status_code == 200                    # an admin person removes
    st = await settings(w)
    assert (st["procurement_limit_day"], st["procurement_limit_default"], st.get("procurement_limits")) == ("500", "0", {})
    assert await refusals(w) == []


@pytest.mark.asyncio
async def test_an_admin_agent_is_refused_as_before(world):
    w = world
    r = await call(w, w.admin, "PUT", entry(w.admin), {"amount": "5"})
    assert r.status_code == 403 and "needs owner" in r.text, r.text                          # the level, not the new rule
    assert (await call(w, w.admin, "PUT", "/settings", {"procurement_limit_day": "50"})).status_code == 403
