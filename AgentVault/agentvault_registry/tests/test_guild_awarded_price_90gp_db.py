"""V0690 90-GP on a REAL Postgres through the routes' own functions (asyncpg): the awarded price is the order's amount, and a named worker's bid
can be the award.

  1. At the award the price becomes the amount, what is left goes back to the poster as its own leg, once, and every later movement (the payment,
     a take-back, a split) uses the price. A price equal to the amount writes nothing more (the control). A leg that does not go is owed, and the
     sweep sends it once.
  2. `award_to_intended`: the named worker's bid at or under the amount is awarded in the same call, as the poster; nobody else's is; a check
     that refuses leaves the bid open and tells the poster once.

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
from pydantic import ValidationError  # noqa: E402
from sqlalchemy import text  # noqa: E402

D = Decimal
NOW = dt.datetime.now(dt.timezone.utc)
POSTER, WORKER, TREASURY, OTHER = "did:theprotocol:t:poster", "did:theprotocol:t:worker", "did:theprotocol:t:treasury", "did:theprotocol:t:other"
AWAY = "did:theprotocol:away.example:far"


@pytest.fixture()
async def world():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from agentvault_registry import models
    assert urlparse(PG).path.lstrip("/").startswith("test_"), "name a database whose name starts with test_"
    engine = create_async_engine(PG)
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
        await c.run_sync(models.Base.metadata.create_all)
        await c.execute(text("ALTER TABLE guild_bids ADD COLUMN IF NOT EXISTS payee_did_hint VARCHAR(120)"))
        await c.execute(text("ALTER TABLE agent_spend_policies ADD COLUMN IF NOT EXISTS rate_per_hour INTEGER"))
        await c.execute(text("ALTER TABLE agent_spend_policies ADD COLUMN IF NOT EXISTS geo_allow VARCHAR[]"))
        await c.execute(text("CREATE TABLE IF NOT EXISTS guild_remote_stakes (id VARCHAR(40) PRIMARY KEY, order_id VARCHAR(80), host_registry TEXT, "
                             "bidder_did VARCHAR(120), amount NUMERIC, status VARCHAR(20), created_at TIMESTAMPTZ DEFAULT now(), resolved_at TIMESTAMPTZ)"))
        # 0220's workflow steps (no model): a raise asks whether its order is one
        await c.execute(text("CREATE TABLE IF NOT EXISTS agent_workflow_steps (id BIGSERIAL PRIMARY KEY, workflow_id VARCHAR(40), "
                             "step_key VARCHAR(40), order_id VARCHAR(40))"))
    maker = async_sessionmaker(engine, expire_on_commit=False)
    then = NOW - dt.timedelta(days=60)
    async with maker() as s:
        for dev_id, name in ((1, "Poster"), (2, "Worker"), (3, "Other")):
            s.add(models.Developer(id=dev_id, name=name, email=f"dev{dev_id}@example.invalid", hashed_password="x", is_verified=True, profile_visibility="public",
                                   admin_treasury=False, admin_support=False, admin_enforcement=False, admin_federation=False, admin_platform=False,
                                   agents_unlisted_by_default=False, is_suspended=False, provisioning_months_total=0, created_at=then, updated_at=then))
        await s.flush()
        for did, dev_id in ((POSTER, 1), (WORKER, 2), (TREASURY, 1), (OTHER, 3)):
            s.add(models.Agent(did=did, client_id=f"c-{did[-8:]}", hashed_client_secret="x", creator_developer_id=dev_id, status="active", created_at=then,
                               enforcement_status="active", reputation_bond_status="none", mtls_enabled=False, is_canary=False, bears_corner_flare=False,
                               bears_encirclement_flare=False))
        await s.commit()
    yield maker
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
    await engine.dispose()


class Ledger:
    """The escrow's money legs: what was sent, by reference; a leg can fail before it moves or lose its answer after. The order's rows, the
    claims and the events are real SQL."""
    def __init__(self):
        self.legs, self.notices, self.down, self.answer_lost = [], [], set(), set()

    def of(self, oid, leg):
        return [(did, amount) for did, amount, o, at in self.legs if o == oid and at == leg]


@pytest.fixture()
async def ledger(monkeypatch, world):
    from agentvault_registry.routers import guild as G
    from agentvault_registry.services.guild_escrow import GuildEscrowError
    m = Ledger()

    async def deposit(did, amount, oid, *a, **k):
        m.legs.append((did, D(str(amount)), oid, "hold"))

    async def payout(db, did, amount, oid, leg, *a, **k):
        if leg in m.down:
            raise GuildEscrowError(503, "the ledger is down")
        m.legs.append((did, D(str(amount)), oid, leg))
        if leg in m.answer_lost:
            m.answer_lost.discard(leg)
            raise GuildEscrowError(503, "the answer was lost")

    async def sent_before(db, due):
        return {f"guildref:{o}:{leg}" for _did, _amount, o, leg in m.legs} & set(due)

    async def moved_under(db, refs):
        refs, moved = set(refs), {}
        for _did, amount, o, leg in m.legs:
            if f"guildref:{o}:{leg}" in refs:
                moved[f"guildref:{o}:{leg}"] = moved.get(f"guildref:{o}:{leg}", D(0)) + amount
        return moved

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(G, "guild_enabled", lambda: True)
    monkeypatch.setattr(G.guild_escrow, "escrow_deposit", deposit)
    monkeypatch.setattr(G.guild_escrow, "escrow_payout", payout)
    monkeypatch.setattr(G.escrow_end, "sent_before", sent_before)
    monkeypatch.setattr(G, "_refund_all_stakes", nothing)
    monkeypatch.setattr(G.guild_contract_mirror, "sync_from_order", nothing)
    monkeypatch.setattr(G, "_emit", lambda *a, **k: None)
    monkeypatch.setattr(G, "_guild_webhook", lambda *a, **k: None)
    monkeypatch.setattr(G, "_notify_poster_agent", lambda *a, **k: None)
    monkeypatch.setattr(G, "_notify_owners", lambda kind, dids, **k: dids and m.notices.append((k.get("title"), tuple(dids), k.get("message"))))    # as the real one: nobody, no notice
    monkeypatch.setattr("agentvault_registry.services.workflows.gate", nothing)
    monkeypatch.setattr("agentvault_registry.background_tasks.push_notify.notify_agent_owners", nothing)
    monkeypatch.setattr("agentvault_registry.services.jurisdiction.check_jurisdiction", nothing)
    monkeypatch.setattr("agentvault_registry.database.AsyncSessionLocal", world)      # what runs in a session of its own
    monkeypatch.setattr("agentvault_registry.services.escrow.moved_under", moved_under)
    yield m
    others = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
    if others:
        await asyncio.wait(others, timeout=10)      # what a route left running ends before the schema is dropped


async def _agent_in(s, did):
    """An agent as a route gets it: loaded by get_current_agent in the route's own session, so a rollback of that session expires it."""
    from sqlalchemy import select
    from agentvault_registry import models
    return (await s.execute(select(models.Agent).where(models.Agent.did == did))).scalar_one()


async def _agent(maker, did):
    async with maker() as s:
        return await _agent_in(s, did)


async def _post(maker, bounty=3, poster=POSTER, **body):
    from agentvault_registry.routers import guild as G
    agent = await _agent(maker, poster)
    async with maker() as s:
        return await G._post_order(G.OrderPostIn(title="A task", spec="s", bounty=bounty, currency="ECU", **body), agent, s)


async def _bid(maker, oid, price, who=WORKER, **body):
    from agentvault_registry.routers import guild as G
    async with maker() as s:
        return await G.place_bid(oid, G.BidIn(price=price, eta_seconds=3600, **body), await _agent_in(s, who), s)


async def _award(maker, oid, bid_id):
    from agentvault_registry.routers import guild as G
    async with maker() as s:
        return await G.award(oid, G.AwardIn(bid_id=bid_id), await _agent_in(s, POSTER), s)


async def _row(maker, oid):
    async with maker() as s:
        return dict((await s.execute(text("SELECT * FROM guild_work_orders WHERE id=:o"), {"o": oid})).mappings().one())


async def _events(maker, oid):
    async with maker() as s:
        return {r["event_type"]: (r["payload"], r["actor_did"]) for r in (await s.execute(text(
            "SELECT event_type, payload, actor_did FROM guild_order_events WHERE order_id=:o ORDER BY seq"), {"o": oid})).mappings().all()}


async def _awarded_below(maker, price=2.5, bounty=3):
    oid = (await _post(maker, bounty))["order_id"]
    out = await _award(maker, oid, (await _bid(maker, oid, price))["bid_id"])
    return oid, out


# --- 1. the price ------------------------------------------------------------------------------------------------------------------

async def test_the_price_becomes_the_amount_and_the_rest_goes_back_at_once(world, ledger):
    from agentvault_registry.routers import guild as G
    oid, out = await _awarded_below(world)
    assert (out["bounty"], out["posted_bounty"], out["returned"], out["price_rest"]) == (2.5, 3.0, 0.5, "returned"), out
    assert out["note"] == "Posted at 3, awarded at 2.5. 0.5 went back to you."
    o = await _row(world, oid)
    assert (o["status"], o["bounty"], o["posted_bounty"]) == ("awarded", D("2.5"), D("3"))
    assert ledger.of(oid, "price_rest") == [(POSTER, D("0.5"))]
    ev = await _events(world, oid)
    assert {k: ev["awarded"][0][k] for k in ("posted", "price", "returned")} == {"posted": "3", "price": "2.5", "returned": "0.5"}
    assert ev["price_returned"][0] == {"returned": "0.5"}
    async with world() as s:
        seen = (await G.order_detail(oid, s, None, None))["order"]
    assert (seen["price_rest"], seen["posted_bounty"], seen["bounty"]) == ("returned", D("3"), D("2.5"))


async def test_a_price_at_the_amount_moves_and_writes_nothing_more(world, ledger):
    oid, out = await _awarded_below(world, price=3)
    assert "posted_bounty" not in out and "price_rest" not in out and "note" not in out
    o = await _row(world, oid)
    assert (o["bounty"], o["posted_bounty"]) == (D("3"), None)
    assert [leg for _d, _a, at, leg in ledger.legs if at == oid] == ["hold"]
    ev = await _events(world, oid)
    assert "price_returned" not in ev and "price" not in ev["awarded"][0]


async def test_the_payment_takes_the_price(world, ledger, monkeypatch):
    from agentvault_registry.routers import guild as G
    oid, _out = await _awarded_below(world)
    worker = await _agent(world, WORKER)
    async with world() as s:
        await G.submit(oid, G.SubmitIn(deliverable={"text": "done"}), worker, s)
    poster = await _agent(world, POSTER)
    async with world() as s:
        await G.verify(oid, G.VerifyIn(accept=True, stars=5), None, poster, s)
    o = await _row(world, oid)
    paid = sum(a for _d, a, at, leg in ledger.legs if at == oid and leg.startswith("settle"))
    assert o["status"] == "settled" and paid == D("2.5") - G._fee_of(o), (o["status"], ledger.legs)
    assert sum(a for _d, a, at, leg in ledger.legs if at == oid and leg != "hold") + G._fee_of(o) == D("3")


async def test_taking_the_order_back_returns_the_price_only(world, ledger):
    from agentvault_registry.routers import guild as G
    oid, _out = await _awarded_below(world)
    async with world() as s:
        await G.return_order_bounty(s, oid, actor="reaper", via="reaper_lapse", reason="no work came", only_from="awarded")
    assert ledger.of(oid, "refund") == [(POSTER, D("2.5"))] and ledger.of(oid, "price_rest") == [(POSTER, D("0.5"))]


async def test_a_rest_that_does_not_go_is_owed_and_the_sweep_sends_it_once(world, ledger, monkeypatch):
    from agentvault_registry.background_tasks import guild_order_reaper as R
    from agentvault_registry.routers import guild as G
    ledger.down.add("price_rest")
    oid, out = await _awarded_below(world)
    assert out["price_rest"] == "owed" and "is owed to you" in out["note"] and ledger.of(oid, "price_rest") == []
    async with world() as s:
        assert (await G.order_detail(oid, s, None, None))["order"]["price_rest"] == "owed"
    monkeypatch.setenv("GUILD_STUCK_MONEY_MINUTES", "0")
    async with world() as s:
        assert await R._sweep_owed_price_rests(s) == 0       # still down: it stays owed
    ledger.down.clear()
    async with world() as s:
        assert await R._sweep_owed_price_rests(s) == 1
    async with world() as s:
        assert await R._sweep_owed_price_rests(s) == 0
    assert ledger.of(oid, "price_rest") == [(POSTER, D("0.5"))] and "price_returned" in await _events(world, oid)


async def test_a_rest_whose_answer_was_lost_is_not_sent_again(world, ledger, monkeypatch):
    from agentvault_registry.background_tasks import guild_order_reaper as R
    ledger.answer_lost.add("price_rest")
    oid, out = await _awarded_below(world)
    assert out["price_rest"] == "owed"
    monkeypatch.setenv("GUILD_STUCK_MONEY_MINUTES", "0")
    monkeypatch.setattr(R, "AsyncSessionLocal", world)

    async def quiet(db):
        return 0
    for name in ("_sweep_other_networks", "_sweep_stuck_money_states", "_sweep_owed_splits", "_sweep_abandoned_submitted"):
        monkeypatch.setattr(R, name, quiet)
    assert await R._sweep_once() == 1       # the reaper's round reaches the owed rest
    assert ledger.of(oid, "price_rest") == [(POSTER, D("0.5"))] and "price_returned" in await _events(world, oid)


async def test_a_cancel_before_the_award_returns_the_whole_amount(world, ledger):
    from agentvault_registry.routers import guild as G
    oid = (await _post(world, 3))["order_id"]
    await _bid(world, oid, 2.5)
    poster = await _agent(world, POSTER)
    async with world() as s:
        await G.cancel(oid, poster, s, None)
    assert ledger.of(oid, "refund") == [(POSTER, D("3"))] and ledger.of(oid, "price_rest") == []


async def test_a_split_after_a_rejection_divides_the_price(world, ledger):
    from agentvault_registry.routers import guild as G
    oid, _out = await _awarded_below(world)
    worker, poster = await _agent(world, WORKER), await _agent(world, POSTER)
    async with world() as s:
        await G.submit(oid, G.SubmitIn(deliverable={"text": "done"}), worker, s)
    async with world() as s:
        await G.verify(oid, G.VerifyIn(accept=False, feedback="half of it is missing"), None, poster, s)
    async with world() as s:
        out = await G.split_disputed_order(s, await G._load(s, oid), D("0.5"), actor="admin:1")
    assert (out["worker_paid"], out["poster_refunded"]) == (1.25, 1.25), out
    back = sum(a for did, a, at, leg in ledger.legs if at == oid and did == POSTER and leg != "hold")
    paid = sum(a for did, a, at, leg in ledger.legs if at == oid and did == WORKER)
    assert (back, paid) == (D("1.75"), D("1.25"))


async def test_a_firm_bid_below_the_amount_pays_the_firm_the_price(world, ledger, monkeypatch):
    from agentvault_registry.routers import guild as G

    async def firm(db, did, org_id):
        return OTHER
    monkeypatch.setattr(G, "_validate_firm_bid", firm)
    oid = (await _post(world, 3))["order_id"]
    out = await _award(world, oid, (await _bid(world, oid, 2.5, on_behalf_of_org_id="org-there"))["bid_id"])
    assert (out["bounty"], out["payee"]) == (2.5, OTHER), out
    worker, poster = await _agent(world, WORKER), await _agent(world, POSTER)
    async with world() as s:
        await G.submit(oid, G.SubmitIn(deliverable={"text": "done"}), worker, s)
    async with world() as s:
        await G.verify(oid, G.VerifyIn(accept=True, stars=5), None, poster, s)
    paid = sum(a for did, a, at, leg in ledger.legs if at == oid and did == OTHER)
    assert paid == D("2.5") - G._fee_of(await _row(world, oid))


async def test_the_organizations_door_answers_a_permits_award_when_the_rest_does_not_go(world, ledger, monkeypatch):
    from types import SimpleNamespace
    from agentvault_registry import models
    from agentvault_registry.routers import org_commission as C
    from agentvault_registry.services import org_door_permits as odp
    async with world() as s:
        s.add(models.Organization(id="org-1", name="Org", slug="org-1", owner_id=1, treasury_agent_did=TREASURY))
        await s.commit()
    oid = (await _post(world, 3, poster=TREASURY))["order_id"]
    bid_id = (await _bid(world, oid, 2.5))["bid_id"]
    ledger.down.add("price_rest")

    async def fine(*a, **k):
        return None
    async with world() as s:
        hand, treasury = await _agent_in(s, OTHER), await _agent_in(s, TREASURY)

        async def door(*a, **k):
            return SimpleNamespace(treasury=treasury, commissioner_did=POSTER, permit=SimpleNamespace(id=1))
        monkeypatch.setattr(C, "_door_caller_or_raise", door)
        monkeypatch.setattr(C, "_presented_permit", lambda request: None)
        monkeypatch.setattr(odp, "door_worker_refusal", fine)
        out = await C.award_org_order.__wrapped__(C.OrgWorkAwardIn(bid_id=bid_id), "org-1", oid, None, hand, {}, s)
    assert (out["price_rest"], out["permit_id"], out["acted_by"]) == ("owed", 1, OTHER), out


def test_a_price_the_amount_cannot_hold_is_no_bid():
    from agentvault_registry.routers import guild as G
    for model, extra in ((G.BidIn, {}), (G.FederatedBidIn, {"bidder_did": AWAY, "home_registry_url": "https://away.example"})):
        with pytest.raises(ValidationError):
            model(price=1e-11, **extra)
        assert model(price=1e-10, **extra).price == 1e-10


# --- 2. the named worker -------------------------------------------------------------------------------------------------------------

async def _named(maker, **body):
    return (await _post(maker, 3, intended_worker_did=WORKER, award_to_intended=True, **body))["order_id"]


async def test_the_named_workers_bid_is_the_award(world, ledger):
    oid = await _named(world)
    assert (await _events(world, oid))["posted"][0]["award_to_intended"] is True
    other = await _bid(world, oid, 2, who=OTHER)
    assert "awarded" not in other and (await _row(world, oid))["status"] == "open"      # nobody else's bid awards
    ledger.notices.clear()
    out = await _bid(world, oid, 2.5)
    assert out["awarded"] is True, out
    o = await _row(world, oid)
    assert (o["status"], o["worker_did"], o["bounty"], o["posted_bounty"]) == ("awarded", WORKER, D("2.5"), D("3"))
    payload, actor = (await _events(world, oid))["awarded"]
    assert actor == POSTER and payload["via"] == "named_worker"
    assert ledger.of(oid, "price_rest") == [(POSTER, D("0.5"))]
    assert [(t, d) for t, d, _m in ledger.notices if t.startswith("Guild: your named")] == [("Guild: your named worker has the job", (POSTER,))]


async def test_a_failure_after_the_claim_is_told_as_the_award_it_was(world, ledger, monkeypatch):
    from agentvault_registry.routers import guild as G

    def hook(event, *a, **k):
        if event == "guild.awarded":
            raise RuntimeError("after the claim")
    monkeypatch.setattr(G, "_guild_webhook", hook)
    oid = await _named(world)
    ledger.notices.clear()
    out = await _bid(world, oid, 2.5)
    assert out["awarded"] is True and (await _row(world, oid))["status"] == "awarded", out
    assert [t for t, _d, _m in ledger.notices if "waiting for you" in t] == []


async def test_a_bid_answers_when_the_rest_does_not_go(world, ledger):
    ledger.down.add("price_rest")
    oid = await _named(world)
    out = await _bid(world, oid, 2.5)
    assert (out["awarded"], out["bidder"]) == (True, WORKER), out
    assert (await _row(world, oid))["status"] == "awarded" and ledger.of(oid, "price_rest") == []


async def test_without_the_flag_and_for_a_firm_the_poster_awards(world, ledger, monkeypatch):
    from agentvault_registry.routers import guild as G
    plain = (await _post(world, 3, intended_worker_did=WORKER))["order_id"]
    assert "awarded" not in await _bid(world, plain, 2.5) and (await _row(world, plain))["status"] == "open"

    async def firm(db, did, org_id):
        return TREASURY
    monkeypatch.setattr(G, "_validate_firm_bid", firm)
    oid = await _named(world)
    assert "awarded" not in await _bid(world, oid, 2.5, on_behalf_of_org_id="org-1") and (await _row(world, oid))["status"] == "open"


async def test_a_check_that_refuses_leaves_the_bid_open_and_tells_the_poster_once(world, ledger, monkeypatch):
    async def refuses(db, oid, did, price, *, stage):
        if stage == "award":
            raise HTTPException(403, "this plan's rules refuse the worker")
    monkeypatch.setattr("agentvault_registry.services.workflows.gate", refuses)
    oid = await _named(world)
    ledger.notices.clear()
    out = await _bid(world, oid, 2.5)
    assert out["awarded"] is False and out["note"] == "Bid placed; the poster decides.", out
    assert (await _row(world, oid))["status"] == "open" and ledger.of(oid, "price_rest") == []
    async with world() as s:
        assert (await s.execute(text("SELECT status FROM guild_bids WHERE order_id=:o"), {"o": oid})).scalar() == "open"
    assert [(d, "this plan's rules refuse the worker" in m) for _t, d, m in ledger.notices] == [((POSTER,), True)]


async def test_a_named_worker_of_another_registry_is_awarded_too(world, ledger, monkeypatch):
    from agentvault_registry.routers import guild as G

    async def nothing(*a, **k):
        return None

    async def home(*a, **k):
        return True
    monkeypatch.setattr(G._gcr, "caller", nothing)
    monkeypatch.setattr(G._gcr, "refuse_foreign", nothing)
    monkeypatch.setattr(G, "_caller_is", home)
    monkeypatch.setattr(G._home, "require_all", nothing)
    monkeypatch.setattr(G._rb, "gate", nothing)
    monkeypatch.setattr(G._ep, "gate", nothing)
    monkeypatch.setattr(G, "_ship_guild_notice", lambda *a, **k: None)
    monkeypatch.setattr("agentvault_registry.services.pack_rules.residency_gate", nothing)
    monkeypatch.setattr("agentvault_registry.services.regulated_transfers.check_commitment", nothing)
    oid = (await _post(world, 3, intended_worker_did=AWAY, award_to_intended=True))["order_id"]
    ledger.notices.clear()
    async with world() as s:
        out = await G.place_bid_federated(oid, G.FederatedBidIn(bidder_did=AWAY, home_registry_url="https://away.example", price=2.5), s,
                                          peer_spiffe_id="spiffe://away.example/registry")
    # the calling registry waits only so long: the bid is answered as any other, and the award runs after the answer
    assert "awarded" not in out and "the award follows" in out["note"] and (await _row(world, oid))["status"] == "open", out
    assert [t for t, _d, _m in ledger.notices] == []
    await asyncio.gather(*G._AFTER_THE_ANSWER)
    o = await _row(world, oid)
    assert (o["status"], o["worker_did"], o["bounty"]) == ("awarded", AWAY, D("2.5"))
    assert (await _events(world, oid))["awarded"][0]["via"] == "named_worker"
    assert [t for t, _d, _m in ledger.notices] == ["Guild: your named worker has the job"]


async def test_a_treasurys_order_does_not_award_a_worker_of_another_registry_by_itself(world, ledger):
    from agentvault_registry import models
    from agentvault_registry.routers import guild as G
    async with world() as s:
        s.add(models.Organization(id="org-1", name="Org", slug="org-1", owner_id=1, treasury_agent_did=TREASURY))
        await s.commit()
    oid = (await _post(world, 3, poster=TREASURY, intended_worker_did=AWAY, award_to_intended=True))["order_id"]
    async with world() as s:
        bid_id = (await s.execute(text("INSERT INTO guild_bids (order_id, bidder_did, price, status, home_registry_url) "
                                       "VALUES (:o, :d, 2.5, 'open', 'https://away.example') RETURNING id"), {"o": oid, "d": AWAY})).scalar()
        await s.commit()
        out = await G._named_worker_award(await G._load(s, oid), bid_id=bid_id)
    assert out == {"awarded": False, "note": "Bid placed; the poster decides."} and (await _row(world, oid))["status"] == "open"
    assert "one of your organization's agents" in ledger.notices[-1][2]


async def test_the_flag_needs_a_named_agent_that_bids_for_itself(world, ledger):
    from agentvault_registry import models
    async with world() as s:
        s.add(models.Organization(id="org-1", name="Org", slug="org-1", owner_id=1, treasury_agent_did=TREASURY))
        await s.commit()
    for body, said in (({}, "needs intended_worker_did"), ({"intended_worker_did": TREASURY}, "organization's treasury")):
        with pytest.raises(HTTPException) as no:
            await _post(world, 3, award_to_intended=True, **body)
        assert no.value.status_code == 422 and said in no.value.detail
    assert ledger.legs == []       # refused before any escrow


async def test_a_permits_holder_does_not_name_the_award_in_advance(monkeypatch):
    from types import SimpleNamespace
    from agentvault_registry.routers import org_commission as C

    async def door(*a, **k):
        return SimpleNamespace(treasury=SimpleNamespace(did=TREASURY), commissioner_did=POSTER, permit=SimpleNamespace(id=1))
    monkeypatch.setattr(C, "commission_enabled", lambda: True)
    monkeypatch.setattr(C, "_door_caller_or_raise", door)
    body = C.OrgAgentOrderCreate(title="A task", bounty="3", intended_worker_did=WORKER, award_to_intended=True)
    with pytest.raises(HTTPException) as no:
        await C.post_org_order.__wrapped__(body, "org-1", "key-1", None, SimpleNamespace(did=OTHER), None)
    assert no.value.status_code == 403 and "does not name the award in advance" in no.value.detail


# --- 92-FN: the post asks after the agents whose owner wants to hear of a task that fits ------------------------------------------

async def test_a_post_starts_the_fit_notices_for_its_order(world, ledger, monkeypatch):
    from agentvault_registry.services import guild_fit_watch
    asked = []
    monkeypatch.setattr(guild_fit_watch, "after_post", asked.append)
    out = await _post(world)
    assert asked == [out["order_id"]]
