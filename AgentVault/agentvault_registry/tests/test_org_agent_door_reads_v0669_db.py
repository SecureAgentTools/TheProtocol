"""V0669 T17 (order gwo_7a9ef3e3; design DESIGN_2026-11-20_B_ORG_COMMISSIONING.md): what the organization's console needs to SHOW of the agent door, on a REAL Postgres.

The server had the door (C1) and its limits (C2); the console showed none of it, and two reads were missing:
  1. GET /organizations/{id}/work-orders: each order names its COMMISSIONER (the agent that posted it, from the order's `posted` event, when that is not the treasury
     itself: the developer door's orders have none) and, for an order whose payout is HELD with the commissioning agent (an `xf_stage_retained` event not followed by a
     settle or a return, the order in settling/disputed/resolving), says so, with the amount and the agent holding it;
  2. GET /organizations/{id}/settings carries `procurement_day`: the day limit, and what is committed in the last 24 hours (the same sum the post's day check reads,
     cancelled and expired orders not counted), so the Settings tab shows the budget beside what has been used.
No new write. The reads are SQL over the tables the door writes, so they are tested on the real ones.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import datetime as dt
import os
import types
import uuid
from decimal import Decimal

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

NOW = dt.datetime.now(dt.timezone.utc)


@pytest.fixture
async def maker():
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


async def _seed(maker, settings=None):
    from agentvault_registry.models import Agent, Developer, Organization, OrganizationMember
    async with maker() as s:
        dev = Developer(name=f"owner-{uuid.uuid4().hex[:6]}", email=f"o{uuid.uuid4().hex[:6]}@test.local", hashed_password="x", is_verified=True)
        s.add(dev)
        await s.flush()
        treasury = f"did:theprotocol:home.test:treasury-{uuid.uuid4()}"
        agent = f"did:theprotocol:home.test:agent-{uuid.uuid4()}"
        for did in (treasury, agent):
            s.add(Agent(did=did, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x", creator_developer_id=dev.id, status="active", enforcement_status="active"))
        await s.flush()
        org = Organization(id=str(uuid.uuid4()), name="Sessions", slug=f"sessions-{uuid.uuid4().hex[:6]}", owner_id=dev.id, is_active=True, settings=settings or {},
                           treasury_agent_did=treasury)
        s.add(org)
        await s.flush()
        s.add(OrganizationMember(id=str(uuid.uuid4()), organization_id=org.id, developer_id=dev.id, role="owner", is_active=True))
        await s.commit()
        return types.SimpleNamespace(dev=dev.id, org=org.id, treasury=treasury, agent=agent)


async def _order(maker, seed, oid, bounty, status="open", *, by=None, hours_ago=1, events=()):
    """An order of the treasury, posted by `by` (an agent: the commissioner) or by nobody in particular (the developer door), with extra events [(type, payload)]."""
    async with maker() as s:
        await s.execute(text(
            "INSERT INTO guild_work_orders (id, poster_did, title, bounty, currency, status, fee_bps, created_at) "
            "VALUES (:i, :p, 'title', :b, 'ECU', :st, 250, now() - make_interval(hours => :h))"),
            {"i": oid, "p": seed.treasury, "b": str(bounty), "st": status, "h": hours_ago})
        seq = 1
        await s.execute(text("INSERT INTO guild_order_events (order_id, seq, event_type, actor_did, payload) VALUES (:o, 1, 'posted', :a, CAST('{}' AS JSONB))"),
                        {"o": oid, "a": by or seed.treasury})
        for et, payload in events:
            seq += 1
            await s.execute(text("INSERT INTO guild_order_events (order_id, seq, event_type, actor_did, payload) VALUES (:o, :q, :t, :a, CAST(:p AS JSONB))"),
                            {"o": oid, "q": seq, "t": et, "a": seed.agent, "p": __import__("json").dumps(payload)})
        await s.commit()


async def _listing(maker, seed):
    from agentvault_registry.models import Developer
    from agentvault_registry.routers import organizations as orgs
    async with maker() as db:
        dev = await db.get(Developer, seed.dev)
        out = await orgs.list_org_work_orders(org_id=seed.org, limit=50, current_developer=dev, db=db)
    return {o["id"]: o for o in out["orders"]}


async def test_an_order_the_agent_posted_names_its_commissioner_and_a_developer_doors_order_names_none(maker):
    """RED before: the listing carried no commissioner."""
    seed = await _seed(maker)
    await _order(maker, seed, "gwo_by_agent", 6, by=seed.agent)
    await _order(maker, seed, "gwo_by_member", 4)
    got = await _listing(maker, seed)
    assert got["gwo_by_agent"]["commissioner_did"] == seed.agent
    assert got["gwo_by_member"]["commissioner_did"] is None


async def test_a_held_payout_is_flagged_with_its_amount_and_the_agent_holding_it(maker):
    seed = await _seed(maker)
    await _order(maker, seed, "gwo_held", 6, status="settling", by=seed.agent,
                 events=[("xf_stage_retained", {"amount": "5.85", "stage_agent": seed.agent, "held_for": "admin"})])
    got = (await _listing(maker, seed))["gwo_held"]
    assert got["payout_held"] is True and Decimal(got["held_payout_amount"]) == Decimal("5.85") and got["held_by_did"] == seed.agent


async def test_a_payout_that_ended_is_not_held_and_neither_is_an_order_that_never_had_one(maker):
    seed = await _seed(maker)
    await _order(maker, seed, "gwo_replayed", 6, status="settled", by=seed.agent,
                 events=[("xf_stage_retained", {"amount": "5.85", "stage_agent": seed.agent}), ("settled", {})])
    await _order(maker, seed, "gwo_returned", 6, status="resolving", by=seed.agent,
                 events=[("xf_stage_retained", {"amount": "5.85", "stage_agent": seed.agent}), ("stage_returned", {})])
    await _order(maker, seed, "gwo_plain", 6, status="open", by=seed.agent)
    got = await _listing(maker, seed)
    for oid in ("gwo_replayed", "gwo_returned", "gwo_plain"):
        assert got[oid]["payout_held"] is False and got[oid]["held_payout_amount"] is None, oid


async def test_a_settled_order_says_what_the_worker_got(maker):
    """90-GD: `worker_paid` is the amount of the order's own "settled" event; null while the order is not settled or its event names none."""
    seed = await _seed(maker)
    await _order(maker, seed, "gwo_accepted", 6, status="settled", by=seed.agent, events=[("settled", {"payout": "5.85", "fee": "0.15"})])
    await _order(maker, seed, "gwo_ruled_zero", 6, status="settled", by=seed.agent, events=[("settled", {"resolution": "split", "worker": "0"})])
    await _order(maker, seed, "gwo_old", 6, status="settled", by=seed.agent, events=[("settled", {})])
    await _order(maker, seed, "gwo_open", 6, status="open", by=seed.agent)
    got = await _listing(maker, seed)
    assert {k: got[k]["worker_paid"] for k in got} == {"gwo_accepted": "5.85", "gwo_ruled_zero": "0", "gwo_old": None, "gwo_open": None}


async def _settings(maker, seed):
    from agentvault_registry.models import Developer
    from agentvault_registry.routers import organizations as orgs
    async with maker() as db:
        dev = await db.get(Developer, seed.dev)
        return await orgs.get_organization_settings(actor={"kind": "developer", "developer": dev}, org_id=seed.org, db=db)


async def test_the_settings_read_carries_the_day_budget_and_what_is_committed(maker):
    """RED before: no procurement_day. The sum is the post's own: the last 24 h, cancelled and expired not counted, older orders not counted."""
    seed = await _seed(maker, {"procurement_limit_day": "20"})
    await _order(maker, seed, "gwo_a", 6, by=seed.agent, hours_ago=2)
    await _order(maker, seed, "gwo_b", 4, status="awarded", hours_ago=10)
    await _order(maker, seed, "gwo_c", 9, status="cancelled", hours_ago=3)
    await _order(maker, seed, "gwo_d", 9, status="expired", hours_ago=3)
    await _order(maker, seed, "gwo_old", 50, status="settled", hours_ago=30)
    day = (await _settings(maker, seed))["procurement_day"]
    assert Decimal(day["limit"]) == Decimal(20) and Decimal(day["committed"]) == Decimal(10) and day["window_hours"] == 24


async def test_without_a_day_limit_the_read_still_says_what_is_committed(maker):
    seed = await _seed(maker)
    await _order(maker, seed, "gwo_a", 6, by=seed.agent, hours_ago=2)
    day = (await _settings(maker, seed))["procurement_day"]
    assert day["limit"] is None and Decimal(day["committed"]) == Decimal(6)


async def test_the_day_check_and_the_read_share_one_sum(maker):
    """One definition: the cap's refusal quotes the committed amount the read shows."""
    from agentvault_registry.services import org_treasury
    seed = await _seed(maker, {"procurement_limit_day": "8"})
    await _order(maker, seed, "gwo_a", 6, by=seed.agent, hours_ago=2)
    async with maker() as db:
        committed = await org_treasury.day_committed(db, seed.treasury)
        assert committed == Decimal(6)
        with pytest.raises(org_treasury.ProcurementCapExceeded) as e:
            await org_treasury._procurement_cap_or_raise(db, seed.org, seed.dev, Decimal(5), commissioning_poster=seed.treasury)
    assert "6 is committed in the last 24 h" in str(e.value)
