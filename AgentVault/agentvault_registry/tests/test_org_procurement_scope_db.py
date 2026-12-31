"""Batch B P1, order O3 (session-code, 2026-11-20): the scoped procurement limit on a REAL Postgres, through the
developer door's post route (routers/organizations.post_org_work_order) and the one choke point
(services/org_treasury._procurement_cap_or_raise).

1. An agent's own limit binds it, and the default binds an agent without one; a member's limit is unchanged.
2. Two posts at once that each fit the day budget alone but not together: one is refused. The advisory lock per
   organization makes the second wait for the first's commit and count it; the control: each alone passes.
3. A cancelled order frees its amount; expired orders, orders older than 24 hours and another poster's orders do not
   count, a settled one does.
4. A fund or sweep draw (it writes no order) takes no day check.

The route's outside effects are stubbed (the permission check, the replay cache in Redis, the TEG's balance and escrow,
the jurisdiction check, the event and the audit row); the organization, its treasury agent, the orders and their events
are real rows, and the lock is Postgres's own.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import asyncio
import os
import types
import uuid
from decimal import Decimal

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

AGENT = "did:theprotocol:home.test:7f0c1d2e-0000-4000-8000-000000000001"
OTHER_AGENT = "did:theprotocol:home.test:7f0c1d2e-0000-4000-8000-000000000002"


@pytest.fixture
async def maker(monkeypatch):
    from agentvault_registry.models import Base
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr("agentvault_registry.database.AsyncSessionLocal", sessions)      # 91-SI: what runs in a session of its own
    yield sessions
    await engine.dispose()


async def _seed(maker, settings):
    """A member, the organization with its own treasury agent, and the settings under test."""
    from agentvault_registry.models import Agent, Developer, Organization
    async with maker() as s:
        dev = Developer(name=f"owner-{uuid.uuid4().hex[:8]}", email=f"o{uuid.uuid4().hex[:6]}@test.local",
                        hashed_password="x", is_verified=True)
        s.add(dev)
        await s.flush()
        treasury = f"did:theprotocol:home.test:treasury-{uuid.uuid4()}"
        s.add(Agent(did=treasury, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x",
                    creator_developer_id=dev.id, status="active", enforcement_status="active"))
        await s.flush()
        org = Organization(id=str(uuid.uuid4()), name="Procure", slug=f"procure-{uuid.uuid4().hex[:6]}",
                           owner_id=dev.id, is_active=True, settings=settings, treasury_agent_did=treasury)
        s.add(org)
        await s.commit()
        return types.SimpleNamespace(dev=dev.id, org=org.id, treasury=treasury)


@pytest.fixture
def door(monkeypatch):
    """The developer door with its outside effects stubbed; the escrow takes as long as a TEG call, the window two
    racing posts would both pass through without the lock."""
    from agentvault_registry.routers import organizations as orgs, guild
    from agentvault_registry.services import admin_audit, guild_live_card, jurisdiction
    from agentvault_registry.services.idempotency import cache
    from agentvault_registry.services.exchange_service import mover
    escrowed: list = []

    async def _nothing(*a, **k):
        return None

    async def _lookup(scope, key, body, principal=None):
        return None, None

    async def _balance(did):
        return Decimal(1000)

    async def _escrow(did, amount, oid, *a, **k):
        escrowed.append((did, str(amount), oid))
        await asyncio.sleep(0.3)
    monkeypatch.setenv("GUILD_ENABLED", "true")
    monkeypatch.setattr(orgs, "get_organization_with_permission", _nothing)
    monkeypatch.setattr(cache, "idempotency_lookup", _lookup)
    monkeypatch.setattr(cache, "idempotency_store", _nothing)
    monkeypatch.setattr(mover, "agent_balance", _balance)
    monkeypatch.setattr(jurisdiction, "check_jurisdiction", _nothing)
    monkeypatch.setattr(guild.guild_escrow, "escrow_deposit", _escrow)
    from agentvault_registry.services import escrow as escrow_rail
    real_moved = escrow_rail.moved_under

    async def _moved(db, refs):                  # the ledger's rows: a post with an order id asks before it sends its bounty (90-GW)
        refs = list(refs)
        if not all(r.endswith((":hold", ":hold_back")) for r in refs):
            return await real_moved(db, refs)
        return {f"guildref:{o}:hold": Decimal(a) for _, a, o in escrowed if f"guildref:{o}:hold" in refs}
    monkeypatch.setattr(escrow_rail, "moved_under", _moved)
    monkeypatch.setattr(guild, "_emit", lambda *a, **k: None)
    monkeypatch.setattr(admin_audit, "log_admin_action", _nothing)
    monkeypatch.setattr(guild_live_card, "refresh_soon", lambda *a, **k: None)   # the room card: its own session, no room here
    return types.SimpleNamespace(orgs=orgs, escrowed=escrowed)


async def _post(door, maker, seed, bounty, key):
    async with maker() as db:
        return await door.orgs.post_org_work_order(
            door.orgs.OrgWorkOrderCreate(title="t", bounty=str(bounty)), org_id=seed.org, idempotency_key=key,
            current_developer=types.SimpleNamespace(id=seed.dev), db=db)


async def _orders(maker, poster):
    async with maker() as s:
        return (await s.execute(text("SELECT count(*) FROM guild_work_orders WHERE poster_did = :p"),
                                {"p": poster})).scalar()


# ─────────────────────────────── 1. an agent's own limit; members unchanged ───────────────────────────────

async def test_an_agents_own_limit_binds_it_and_the_default_binds_an_agent_without_one(maker):
    from agentvault_registry.services import org_treasury as ot
    seed = await _seed(maker, {"procurement_limits": {AGENT: "5"}, "procurement_limit_default": "50"})
    async with maker() as db:
        await ot._procurement_cap_or_raise(db, seed.org, None, Decimal("5"), agent_did=AGENT)
        with pytest.raises(ot.ProcurementCapExceeded) as e:
            await ot._procurement_cap_or_raise(db, seed.org, None, Decimal("6"), agent_did=AGENT)
        assert str(e.value).startswith("procurement limit 5 for this agent: this draw is 6.")
        await ot._procurement_cap_or_raise(db, seed.org, None, Decimal("50"), agent_did=OTHER_AGENT)
        with pytest.raises(ot.ProcurementCapExceeded):
            await ot._procurement_cap_or_raise(db, seed.org, None, Decimal("51"), agent_did=OTHER_AGENT)


async def test_a_members_limit_is_unchanged_and_an_agents_key_does_not_bind_a_member(maker, door):
    seed = await _seed(maker, {"procurement_limits": {AGENT: "1"}, "procurement_limit_default": "8"})
    assert (await _post(door, maker, seed, 8, "k-1"))["status"] == "open"
    with pytest.raises(HTTPException) as e:
        await _post(door, maker, seed, 9, "k-2")
    assert e.value.status_code == 403
    assert e.value.detail.startswith("procurement limit 8 for this member — this draw is 9.")


# ─────────────────────────────── 2. two posts at once ───────────────────────────────

async def test_two_posts_that_fit_alone_but_not_together_one_is_refused(maker, door):
    seed = await _seed(maker, {"procurement_limit_day": "10"})
    results = await asyncio.gather(_post(door, maker, seed, 6, "k-a"), _post(door, maker, seed, 6, "k-b"),
                                   return_exceptions=True)
    passed = [r for r in results if isinstance(r, dict)]
    refused = [r for r in results if isinstance(r, HTTPException)]
    assert len(passed) == 1 and len(refused) == 1, results
    assert refused[0].status_code == 403
    assert refused[0].detail.startswith(
        "the organization's budget is 10 a day: 6 is committed in the last 24 h, this draw is 6.")
    assert await _orders(maker, seed.treasury) == 1
    assert len(door.escrowed) == 1                  # the refused post moved nothing


async def test_control_each_post_alone_fits_and_each_organization_has_its_own_budget(maker, door):
    one = await _seed(maker, {"procurement_limit_day": "10"})
    two = await _seed(maker, {"procurement_limit_day": "10"})
    assert (await _post(door, maker, one, 6, "k-a"))["status"] == "open"
    assert (await _post(door, maker, two, 6, "k-b"))["status"] == "open"


# ─────────────────────────────── 3. what counts ───────────────────────────────

async def test_a_cancelled_order_frees_its_amount(maker, door):
    seed = await _seed(maker, {"procurement_limit_day": "10"})
    first = await _post(door, maker, seed, 10, "k-1")
    with pytest.raises(HTTPException) as e:
        await _post(door, maker, seed, 1, "k-2")
    assert e.value.status_code == 403 and ": 10 is committed in the last 24 h" in e.value.detail
    async with maker() as s:
        await s.execute(text("UPDATE guild_work_orders SET status = 'cancelled' WHERE id = :o"),
                        {"o": first["order_id"]})
        await s.commit()
    assert (await _post(door, maker, seed, 10, "k-3"))["status"] == "open"


async def test_expired_old_and_other_posters_orders_do_not_count_a_settled_one_does(maker, door):
    seed = await _seed(maker, {"procurement_limit_day": "10"})
    async with maker() as s:
        for oid, poster, bounty, status, hours in [
            ("gwo_expired", seed.treasury, 9, "expired", 1),
            ("gwo_older", seed.treasury, 9, "settled", 25),
            ("gwo_other", "did:theprotocol:home.test:someone-else", 9, "open", 1),
            ("gwo_settled", seed.treasury, 4, "settled", 2),
        ]:
            await s.execute(text(
                "INSERT INTO guild_work_orders (id, poster_did, title, bounty, currency, fee_bps, status, created_at) "
                "VALUES (:i, :p, 't', :b, 'ECU', 0, :st, clock_timestamp() - make_interval(hours => :h))"),
                {"i": oid, "p": poster, "b": bounty, "st": status, "h": hours})
        await s.commit()
    assert (await _post(door, maker, seed, 6, "k-1"))["status"] == "open"          # 4 settled + 6 = 10: fits
    with pytest.raises(HTTPException) as e:
        await _post(door, maker, seed, "0.5", "k-2")
    assert ": 10 is committed in the last 24 h, this draw is 0.5." in e.value.detail


# ─────────────────────────────── 4. fund and sweep ───────────────────────────────

async def test_a_fund_or_sweep_draw_takes_no_day_check(maker):
    from agentvault_registry.services import org_treasury as ot
    seed = await _seed(maker, {"procurement_limit_day": "1"})
    async with maker() as db:
        await ot._procurement_cap_or_raise(db, seed.org, seed.dev, Decimal("100"))
