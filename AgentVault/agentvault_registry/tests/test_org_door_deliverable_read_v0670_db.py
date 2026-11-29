"""V0670 70-C8 (Guild gwo_7da58b87f0f00308cdb54044): an organization's agent reads the delivered work before it verifies and pays it, on a REAL Postgres.

Found in V0669's live check L-O6: the organization's agent awards and verifies through the agent door, but GET /api/v1/guild/orders/{id} answered it
"deliverable": null, "deliverable_withheld": true (the poster is the organization's treasury DID, not the agent), and the door had no read: it paid blind.
The rule now (routers/guild._may_see_deliverable): when the poster is an organization's treasury, an agent of THAT organization (agents.organization_id) that
holds a live `guild.post_for_org` grant of that organization (the door's own rule, guild._org_grant_exists) reads the deliverable, as the poster reads it.
Everyone else stays withheld as before: an agent of another organization (even one holding that organization's grant), an agent of the same organization without the
grant (or with a revoked or expired one, or one for another permission), a stranger agent, no caller. The poster's and the worker's own reads are unchanged.
Through the order read's own route function (order_detail) on real rows, and the predicate; the grant, the organization, the agents and the order are real rows.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import types
import uuid

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

NOW = dt.datetime.now(dt.timezone.utc)
DELIVERABLE = {"summary": "the readings", "readings_after": {"x": 1}}


@pytest.fixture
async def maker(monkeypatch):
    monkeypatch.setenv("GUILD_ENABLED", "true")
    from agentvault_registry.models import Base
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
        await conn.execute(text("ALTER TABLE guild_work_orders ADD COLUMN IF NOT EXISTS resolved_worker_amt NUMERIC(30,10)"))
        await conn.execute(text("ALTER TABLE guild_work_orders ADD COLUMN IF NOT EXISTS resolved_poster_amt NUMERIC(30,10)"))
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


def _agent(Agent, did, dev_id, org_id=None):
    return Agent(did=did, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x", creator_developer_id=dev_id, status="active",
                 enforcement_status="active", organization_id=org_id)


async def _seed(maker):
    """Two organizations, each with a treasury. Organization A: a commissioner (holds the grant), a plain member agent (no grant), agents with a revoked grant, an
    expired grant and a grant for another permission. Organization B: an agent holding B's grant. A worker agent, a stranger agent. One submitted order posted by
    A's treasury, one posted by B's, one posted by a plain agent (no organization), each carrying a deliverable."""
    from agentvault_registry.models import (Agent, AgentDelegationGrant, Developer, Organization, OrganizationMember)
    ns = types.SimpleNamespace()
    async with maker() as s:
        dev = Developer(name=f"owner-{uuid.uuid4().hex[:6]}", email=f"o{uuid.uuid4().hex[:6]}@test.local", hashed_password="x", is_verified=True)
        s.add(dev)
        await s.flush()
        orgs = {}
        for key in ("a", "b"):
            treasury = f"did:theprotocol:home.test:treasury-{key}-{uuid.uuid4()}"
            s.add(_agent(Agent, treasury, dev.id))
            await s.flush()
            org = Organization(id=str(uuid.uuid4()), name=f"Org {key}", slug=f"org-{key}-{uuid.uuid4().hex[:6]}", owner_id=dev.id, is_active=True, settings={},
                               treasury_agent_did=treasury)
            s.add(org)
            await s.flush()
            s.add(OrganizationMember(id=str(uuid.uuid4()), organization_id=org.id, developer_id=dev.id, role="owner", is_active=True))
            orgs[key] = org
        ns.org_a, ns.org_b = orgs["a"].id, orgs["b"].id
        ns.treasury_a, ns.treasury_b = orgs["a"].treasury_agent_did, orgs["b"].treasury_agent_did
        names = {"commissioner": ns.org_a, "plain_member": ns.org_a, "revoked": ns.org_a, "expired": ns.org_a, "other_permission": ns.org_a, "b_commissioner": ns.org_b,
                 "worker": None, "stranger": None, "poster_agent": None}
        for name, org_id in names.items():
            did = f"did:theprotocol:home.test:{name}-{uuid.uuid4()}"
            setattr(ns, name, did)
            s.add(_agent(Agent, did, dev.id, org_id))
        await s.flush()

        def grant(delegate, ref, perms, **kw):
            s.add(AgentDelegationGrant(principal_type="org", principal_ref=f"org:{ref}", delegate_agent_did=delegate, permissions=list(perms), **kw))
        grant(ns.commissioner, ns.org_a, ["guild.post_for_org"])
        grant(ns.revoked, ns.org_a, ["guild.post_for_org"], revoked_at=NOW)
        grant(ns.expired, ns.org_a, ["guild.post_for_org"], expires_at=NOW - dt.timedelta(hours=1))
        grant(ns.other_permission, ns.org_a, ["guild.bid_for_org"])
        grant(ns.b_commissioner, ns.org_b, ["guild.post_for_org"])
        # the plain member of A holds no grant; a stranger and the worker hold none
        for oid, poster in (("o_a", ns.treasury_a), ("o_b", ns.treasury_b), ("o_plain", ns.poster_agent)):
            await s.execute(text(
                "INSERT INTO guild_work_orders (id, poster_did, title, bounty, currency, fee_bps, status, worker_did, deliverable) "
                "VALUES (:i, :p, 't', 10, 'ECU', 250, 'submitted', :w, CAST(:d AS JSONB))"),
                {"i": oid, "p": poster, "w": ns.worker, "d": json.dumps(DELIVERABLE)})
        await s.commit()
    return ns


async def _read(maker, oid, agent_did=None):
    """The order read's own route function, as the route calls it (no developer token: the agent door's agent reads as an agent)."""
    from agentvault_registry.routers import guild
    async with maker() as s:
        reader = {"kind": "agent", "agent_did": agent_did} if agent_did else None
        out = await guild.order_detail(oid, db=s, dev=None, reader=reader)
    return out["order"] if isinstance(out, dict) and "order" in out else out


def _open(o):
    return o.get("deliverable") == DELIVERABLE and not o.get("deliverable_withheld")


def _withheld(o):
    return o.get("deliverable") is None and o.get("deliverable_withheld") is True and o.get("deliverable_keys") == sorted(DELIVERABLE)


async def test_the_organizations_commissioner_reads_the_deliverable_of_its_organizations_order(maker):
    ns = await _seed(maker)
    assert _open(await _read(maker, "o_a", ns.commissioner)), "the door pays blind without it (L-O6)"


async def test_the_pre_existing_readers_are_unchanged(maker):
    ns = await _seed(maker)
    assert _open(await _read(maker, "o_a", ns.worker)), "the worker reads what it delivered"
    assert _open(await _read(maker, "o_plain", ns.poster_agent)), "a plain poster agent reads"
    assert _open(await _read(maker, "o_a", ns.treasury_a)), "the treasury's own identity, as the poster, reads"


@pytest.mark.parametrize("who", ["plain_member", "revoked", "expired", "other_permission", "b_commissioner", "stranger", "poster_agent"])
async def test_CONTROL_everyone_else_reads_it_withheld_as_before(maker, who):
    ns = await _seed(maker)
    assert _withheld(await _read(maker, "o_a", getattr(ns, who))), who


async def test_CONTROL_no_caller_reads_it_withheld(maker):
    ns = await _seed(maker)
    assert _withheld(await _read(maker, "o_a", None))


async def test_the_grant_of_one_organization_opens_only_that_organizations_orders(maker):
    ns = await _seed(maker)
    assert _open(await _read(maker, "o_b", ns.b_commissioner)), "B's commissioner reads B's order"
    assert _withheld(await _read(maker, "o_b", ns.commissioner)), "A's commissioner reads B's order withheld"
    assert _withheld(await _read(maker, "o_plain", ns.commissioner)), "and an order posted by no organization"


async def test_an_order_without_a_deliverable_yet_answers_as_before(maker):
    ns = await _seed(maker)
    async with maker() as s:
        await s.execute(text("UPDATE guild_work_orders SET deliverable = NULL, status = 'awarded' WHERE id = 'o_a'"))
        await s.commit()
    o = await _read(maker, "o_a", ns.commissioner)
    assert o.get("deliverable") is None and not o.get("deliverable_withheld")
