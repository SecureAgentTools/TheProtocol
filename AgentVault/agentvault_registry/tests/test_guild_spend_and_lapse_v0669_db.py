"""V0669 T1 (order gwo_1932a19a; design DESIGN_2026-11-20_B_GUILD_ROOM_FIXES.md fixes 2 and 3; gwo_5d99ec47 is T5): the Guild post is a spend like any other, an awarded
order the worker let lapse can be taken back, and the reaper lapses it by itself, on a REAL Postgres through the routes' own functions (asyncpg).

  1. POST /guild/orders applies enforce_agent_spend to an AGENT poster before the escrow (an agent whose owner caps it at 10 posted 20: 201 and escrowed). An
     organization's own treasury (both organization doors post as it) keeps its procurement limit instead.
  2. cancel: the poster may cancel an AWARDED order once its work deadline passed with no hand-in (return_order_bounty: the claim, then the refund, every stake back);
     before the deadline 409 naming when the worker's time ends; submitted 409; a hand-in and the withdraw race: one wins by the claim.
  3. the reaper: an awarded order with no hand-in and no dispute a party filed lapses LAPSE_DAYS (7) after its work deadline, through return_order_bounty, once; an order
     with a dispute, or not yet that old, does not lapse. This replaces the automatic dispute at the deadline plus the grace.

Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...). Skipped, never silently passed.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import os
from decimal import Decimal
from urllib.parse import urlparse

import pytest

PG = os.environ.get("FIRMS_TEST_DB")
if not PG:
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402

NOW = dt.datetime.now(dt.timezone.utc)


@pytest.fixture()
async def world(monkeypatch):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from agentvault_registry import models
    assert urlparse(PG).path.lstrip("/").startswith("test_"), "name a database whose name starts with test_"
    engine = create_async_engine(PG)
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
        await c.run_sync(models.Base.metadata.create_all)
        await c.execute(text("ALTER TABLE guild_bids ADD COLUMN IF NOT EXISTS payee_did_hint VARCHAR(120)"))
        # the two columns migration 0148 adds to the spend policy (the model does not declare them; check_spend_policy reads them)
        await c.execute(text("ALTER TABLE agent_spend_policies ADD COLUMN IF NOT EXISTS rate_per_hour INTEGER"))
        await c.execute(text("ALTER TABLE agent_spend_policies ADD COLUMN IF NOT EXISTS geo_allow VARCHAR[]"))
        await c.execute(text("CREATE TABLE IF NOT EXISTS guild_remote_stakes (id VARCHAR(40) PRIMARY KEY, order_id VARCHAR(80), host_registry TEXT, bidder_did VARCHAR(120), "
                             "amount NUMERIC, status VARCHAR(20), created_at TIMESTAMPTZ DEFAULT now(), resolved_at TIMESTAMPTZ)"))
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr("agentvault_registry.database.AsyncSessionLocal", maker)      # 91-SI: what runs in a session of its own
    then = NOW - dt.timedelta(days=60)
    async with maker() as s:
        for dev_id, name in ((1, "Poster"), (2, "Worker")):
            s.add(models.Developer(id=dev_id, name=name, email=f"dev{dev_id}@example.invalid", hashed_password="x", is_verified=True, profile_visibility="public",
                                   admin_treasury=False, admin_support=False, admin_enforcement=False, admin_federation=False, admin_platform=False,
                                   agents_unlisted_by_default=False, is_suspended=False, provisioning_months_total=0, created_at=then, updated_at=then))
        await s.flush()
        for did, dev_id in (("did:a:poster", 1), ("did:a:worker", 2), ("did:a:treasury", 1)):
            s.add(models.Agent(did=did, client_id=f"c-{did[-8:]}", hashed_client_secret="x", creator_developer_id=dev_id, status="active", created_at=then,
                               enforcement_status="active", reputation_bond_status="none", mtls_enabled=False, is_canary=False, bears_corner_flare=False,
                               bears_encirclement_flare=False))
        await s.commit()
    yield maker
    others = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
    if others:
        await asyncio.wait(others, timeout=10)      # what a route left running ends before the schema is dropped
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
    await engine.dispose()


class Money:
    """The escrow's money legs recorded; the order's rows, the claims and the events are real SQL."""
    def __init__(self):
        self.deposits, self.payouts, self.stake_refunds, self.notices = [], [], [], []


@pytest.fixture()
def money(monkeypatch, world):
    from agentvault_registry.routers import guild as G
    m = Money()

    async def deposit(did, amount, oid, *a, **k):
        m.deposits.append((did, Decimal(str(amount)), oid))

    async def payout(db, did, amount, oid, leg, *a, **k):
        m.payouts.append((did, Decimal(str(amount)), oid, leg))

    async def stakes(db, oid, *a, **k):      # 91-BD: every ending claims the stakes with its own claim, and they are sent after it
        m.stake_refunds.append(oid)
        return []

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(G, "guild_enabled", lambda: True)
    monkeypatch.setattr(G.guild_escrow, "escrow_deposit", deposit)
    monkeypatch.setattr(G.guild_escrow, "escrow_payout", payout)
    monkeypatch.setattr(G, "_claim_stakes", stakes)
    monkeypatch.setattr(G.guild_contract_mirror, "sync_from_order", nothing)
    monkeypatch.setattr(G, "_emit", lambda *a, **k: None)
    monkeypatch.setattr(G, "_notify_owners", lambda kind, dids, **k: m.notices.append((kind, tuple(dids), k.get("message"))))
    monkeypatch.setattr("agentvault_registry.services.workflows.gate", nothing)
    monkeypatch.setattr("agentvault_registry.background_tasks.push_notify.notify_agent_owners", nothing)
    monkeypatch.setattr("agentvault_registry.services.jurisdiction.check_jurisdiction", nothing)
    for name in ("_guild_webhook", "_tr_touch"):
        if hasattr(G, name):
            monkeypatch.setattr(G, name, (lambda *a, **k: None) if name == "_guild_webhook" else nothing)
    return m


async def _agent(maker, did):
    from agentvault_registry import models
    async with maker() as s:
        return await s.get(models.Agent, (await s.execute(text("SELECT id FROM agents WHERE did=:d"), {"d": did})).scalar())


async def _order(maker, oid, *, status="awarded", deadline=None, dispute_id=None, bounty=25, stake=None):
    from agentvault_registry import models
    async with maker() as s:
        s.add(models.GuildWorkOrder(id=oid, poster_did="did:a:poster", worker_did="did:a:worker" if status != "open" else None, title=f"T {oid}", bounty=bounty,
                                    currency="ECU", status=status, created_at=NOW - dt.timedelta(days=30), deadline=deadline, dispute_id=dispute_id))
        await s.flush()
        s.add(models.GuildBid(order_id=oid, bidder_did="did:a:worker", price=bounty, status="awarded" if status != "open" else "open", eta_seconds=3600))
        await s.commit()


async def _status(maker, oid):
    async with maker() as s:
        return (await s.execute(text("SELECT status FROM guild_work_orders WHERE id=:o"), {"o": oid})).scalar()


# --- 1. the post applies the poster's spend policy --------------------------------------------------------------------------------

async def _post(G, maker, did, bounty):
    agent = await _agent(maker, did)
    async with maker() as s:
        return await G._post_order(G.OrderPostIn(title="A task", spec="s", bounty=bounty, currency="ECU"), agent, s)


async def test_an_agent_capped_at_10_cannot_post_an_order_of_20_and_nothing_is_escrowed(world, money, monkeypatch):
    """RED before: 201, escrowed (the post was the one money door with no spend check)."""
    from agentvault_registry.routers import guild as G
    monkeypatch.setenv("AGENT_RBAC_MODE", "enforce")
    async with world() as s:
        await s.execute(text("INSERT INTO agent_spend_policies (agent_did, max_per_tx, counterparty_mode) VALUES ('did:a:poster', 10, 'any')"))
        await s.commit()
    with pytest.raises(HTTPException) as e:
        await _post(G, world, "did:a:poster", 20)
    assert e.value.status_code == 403 and "Agent spend policy violation" in str(e.value.detail), e.value.detail
    assert money.deposits == []                                           # no escrow
    async with world() as s:
        assert (await s.execute(text("SELECT count(*) FROM guild_work_orders"))).scalar() == 0


async def test_under_the_cap_it_posts_and_escrows_once(world, money, monkeypatch):
    from agentvault_registry.routers import guild as G
    monkeypatch.setenv("AGENT_RBAC_MODE", "enforce")
    async with world() as s:
        await s.execute(text("INSERT INTO agent_spend_policies (agent_did, max_per_tx, counterparty_mode) VALUES ('did:a:poster', 10, 'any')"))
        await s.commit()
    res = await _post(G, world, "did:a:poster", 8)
    assert res["status"] == "open" and [d[:2] for d in money.deposits] == [("did:a:poster", Decimal("8"))]


async def test_control_with_no_policy_the_post_is_unchanged(world, money, monkeypatch):
    from agentvault_registry.routers import guild as G
    monkeypatch.setenv("AGENT_RBAC_MODE", "enforce")
    res = await _post(G, world, "did:a:poster", 1000)
    assert res["status"] == "open" and len(money.deposits) == 1


async def test_with_rbac_off_the_post_is_byte_inert(world, money, monkeypatch):
    from agentvault_registry.routers import guild as G
    monkeypatch.setenv("AGENT_RBAC_MODE", "off")
    async with world() as s:
        await s.execute(text("INSERT INTO agent_spend_policies (agent_did, max_per_tx, counterparty_mode) VALUES ('did:a:poster', 10, 'any')"))
        await s.commit()
    assert (await _post(G, world, "did:a:poster", 20))["status"] == "open"


async def test_an_organizations_own_treasury_keeps_its_procurement_limit_instead(world, money, monkeypatch):
    """Both organization doors post as the organization's treasury agent: its limit is the procurement cap (C2), not an agent spend policy, so a policy on the
    treasury agent does not refuse the post here."""
    from agentvault_registry import models
    from agentvault_registry.routers import guild as G
    monkeypatch.setenv("AGENT_RBAC_MODE", "enforce")
    async with world() as s:
        s.add(models.Organization(id="org-t", name="Org T", slug="org-t", owner_id=1, treasury_agent_did="did:a:treasury", created_at=NOW, updated_at=NOW))
        await s.flush()
        await s.execute(text("INSERT INTO agent_spend_policies (agent_did, max_per_tx, counterparty_mode) VALUES ('did:a:treasury', 10, 'any')"))
        await s.commit()
    res = await _post(G, world, "did:a:treasury", 20)
    assert res["status"] == "open" and money.deposits[0][0] == "did:a:treasury"


# --- 2. the poster takes back an awarded order whose work deadline passed -------------------------------------------------------------

async def _cancel(G, maker, oid, did="did:a:poster", reason=None):
    agent = await _agent(maker, did)
    async with maker() as s:
        return await G.cancel(oid, agent, s, G.GuildCancelBody(reason=reason) if reason else None)


async def test_an_awarded_order_past_its_work_deadline_is_taken_back_once_with_the_bounty_and_the_stakes(world, money):
    """RED before: 409 'Order is awarded - cannot cancel' (gwo_e595b125, 250 ECU, was stuck for a day)."""
    from agentvault_registry.routers import guild as G
    await _order(world, "gwo_over01", deadline=NOW - dt.timedelta(hours=3))
    res = await _cancel(G, world, "gwo_over01", reason="the worker missed its time")
    assert res["status"] == "cancelled" and res["from"] == "awarded"
    assert await _status(world, "gwo_over01") == "cancelled"
    assert [(p[0], p[1], p[3]) for p in money.payouts] == [("did:a:poster", Decimal("25"), "refund")]
    assert money.stake_refunds == ["gwo_over01"]                          # the worker's stake comes back (his answer 10)
    assert any("did:a:worker" in n[1] for n in money.notices), money.notices  # the worker is told
    with pytest.raises(HTTPException) as e:                               # exactly once
        await _cancel(G, world, "gwo_over01")
    assert e.value.status_code == 409 and len(money.payouts) == 1


async def test_before_the_work_deadline_the_withdraw_is_refused_naming_when_the_workers_time_ends(world, money):
    from agentvault_registry.routers import guild as G
    when = NOW + dt.timedelta(days=2)
    await _order(world, "gwo_early1", deadline=when)
    with pytest.raises(HTTPException) as e:
        await _cancel(G, world, "gwo_early1")
    assert e.value.status_code == 409 and "has until" in e.value.detail and when.strftime("%Y-%m-%d") in e.value.detail, e.value.detail
    assert await _status(world, "gwo_early1") == "awarded" and money.payouts == []


async def test_a_handed_in_order_is_refused_and_says_to_verify_it(world, money):
    from agentvault_registry.routers import guild as G
    await _order(world, "gwo_sub001", status="submitted", deadline=NOW - dt.timedelta(days=1))
    with pytest.raises(HTTPException) as e:
        await _cancel(G, world, "gwo_sub001")
    assert e.value.status_code == 409 and "verify" in e.value.detail.lower(), e.value.detail
    assert money.payouts == []


async def test_only_the_poster_may_take_it_back(world, money):
    from agentvault_registry.routers import guild as G
    await _order(world, "gwo_own001", deadline=NOW - dt.timedelta(days=1))
    with pytest.raises(HTTPException) as e:
        await _cancel(G, world, "gwo_own001", did="did:a:worker")
    assert e.value.status_code == 403 and "Only the poster" in e.value.detail


async def test_a_hand_in_that_wins_the_race_makes_the_withdraw_refuse_and_nothing_is_refunded(world, money, monkeypatch):
    """The withdraw read 'awarded' and the worker's hand-in landed before its claim: one wins by the claim, the other 409."""
    from agentvault_registry.routers import guild as G
    await _order(world, "gwo_race01", deadline=NOW - dt.timedelta(hours=2))
    real_load = G._load

    async def stale(db, oid):
        o = await real_load(db, oid)
        async with world() as other:                                       # the hand-in commits in another session before the claim
            await other.execute(text("UPDATE guild_work_orders SET status='submitted' WHERE id=:o"), {"o": oid})
            await other.commit()
        return o
    monkeypatch.setattr(G, "_load", stale)
    with pytest.raises(HTTPException) as e:
        await _cancel(G, world, "gwo_race01")
    assert e.value.status_code == 409
    assert await _status(world, "gwo_race01") == "submitted" and money.payouts == []


async def test_control_an_open_order_is_cancelled_as_before(world, money):
    from agentvault_registry.routers import guild as G
    await _order(world, "gwo_open01", status="open")
    res = await _cancel(G, world, "gwo_open01")
    assert res["status"] == "cancelled" and len(money.payouts) == 1


# --- 3. the reaper lapses an awarded order 7 days after its work deadline ------------------------------------------------------------

@pytest.fixture()
def reaper(monkeypatch, world, money):
    from agentvault_registry.background_tasks import guild_order_reaper as R

    async def zero(db):
        return 0
    monkeypatch.setattr(R, "AsyncSessionLocal", world)
    monkeypatch.setattr(R, "_sweep_stuck_money_states", zero)
    monkeypatch.setattr(R, "_sweep_abandoned_submitted", zero)
    monkeypatch.setattr(R, "_card_follows", lambda *a, **k: None)
    return R


async def test_an_awarded_order_lapses_seven_days_after_its_work_deadline_once(world, money, reaper):
    """RED before: the reaper opened a dispute at the deadline plus the grace and the bounty stayed in escrow until a ruling."""
    await _order(world, "gwo_lapse1", deadline=NOW - dt.timedelta(days=8))
    await reaper._sweep_once()
    assert await _status(world, "gwo_lapse1") == "cancelled"
    assert [(p[0], p[1], p[3]) for p in money.payouts] == [("did:a:poster", Decimal("25"), "refund")] and money.stake_refunds == ["gwo_lapse1"]
    async with world() as s:
        ev = (await s.execute(text("SELECT event_type, actor_did, payload->>'via' FROM guild_order_events WHERE order_id='gwo_lapse1' "
                                   "AND event_type <> 'refunded' ORDER BY seq DESC LIMIT 1"))).one()
        assert tuple(ev)[0] == "cancelled" and tuple(ev)[1] == "reaper"
        # V0677 77-B2: and, after the refund leg, the record that the bounty is back
        last = (await s.execute(text("SELECT event_type FROM guild_order_events WHERE order_id='gwo_lapse1' ORDER BY seq DESC LIMIT 1"))).scalar()
        assert last == "refunded"
        assert (await s.execute(text("SELECT count(*) FROM disputes"))).scalar() == 0           # no automatic dispute any more
    await reaper._sweep_once()                                                                    # once
    assert len(money.payouts) == 1


async def test_an_order_not_yet_seven_days_late_does_not_lapse_and_opens_no_dispute(world, money, reaper):
    await _order(world, "gwo_young1", deadline=NOW - dt.timedelta(days=6))
    await reaper._sweep_once()
    assert await _status(world, "gwo_young1") == "awarded" and money.payouts == []


async def test_an_order_a_party_disputed_does_not_lapse(world, money, reaper):
    await _order(world, "gwo_disp01", deadline=NOW - dt.timedelta(days=9), dispute_id="ddr_1")
    await _order(world, "gwo_disp02", status="disputed", deadline=NOW - dt.timedelta(days=9))
    await reaper._sweep_once()
    assert await _status(world, "gwo_disp01") == "awarded" and await _status(world, "gwo_disp02") == "disputed" and money.payouts == []


async def test_a_handed_in_order_does_not_lapse(world, money, reaper):
    await _order(world, "gwo_subm01", status="submitted", deadline=NOW - dt.timedelta(days=9))
    await reaper._sweep_once()
    assert await _status(world, "gwo_subm01") == "submitted" and money.payouts == []
