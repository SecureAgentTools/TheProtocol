"""V0690 90-GW (order gwo_bcd0ce6d0ae45e33a198a19a), the server's part, through the real routes on a REAL PostgreSQL.

A post takes its test and an Idempotency-Key in the same call:

  - the order carries its agreed test from its first moment; a refused test posts nothing, moves nothing and keeps no key;
  - the same key twice answers the same order and the escrow holds one bounty, also when the store forgot the key, and without a store;
  - a refused post gives the key back, and the next press asks the ledger under the same order id;
  - without a key a post is what it was.

What the "Network" page and the page of your own task read:
  - the board for peers names each poster and leaves out the tasks of one organization's own agents;
  - one order for a peer carries its text, test, bid count and how many of the poster's orders were paid;
  - the order page carries each bidder's record beside the bids.
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE. Red before: the route knows neither field nor header.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import os
from decimal import Decimal

import httpx
import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import FastAPI, Header, HTTPException  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models, security  # noqa: E402
# work types import contract_templates lazily, and it binds security.enforce_agent_spend by name: imported here, before the
# fixture's stand-in, so the stand-in never stays in it for the files that run after this one in the same process
from agentvault_registry.routers import contract_templates  # noqa: E402,F401
from agentvault_registry.core.federation_auth import get_federation_identity  # noqa: E402
from agentvault_registry.background_tasks import leader  # noqa: E402
from agentvault_registry.database import get_db  # noqa: E402
from agentvault_registry.routers import guild, work_types  # noqa: E402
from agentvault_registry.security import get_current_agent  # noqa: E402
from agentvault_registry.services import guild_live_card, jurisdiction, quantum_receipts as qr  # noqa: E402
from agentvault_registry.services import escrow as escrow_rail, forensic_readers  # noqa: E402
from agentvault_registry.services.idempotency import cache  # noqa: E402
from tests.test_firm_member_work_v0658_db import TRAVEL_DDL  # noqa: E402
from tests.test_idempotency_kept_attempt import FakeRedis  # noqa: E402

THEN = dt.datetime(2026, 11, 1, tzinfo=dt.timezone.utc)
POSTER, OTHER, ATTESTOR, OWN_ATTESTOR = "did:a:poster", "did:a:other", "did:a:attestor", "did:a:own-attestor"
ORDERS = "/api/v1/guild/orders"
PEER = "spiffe://near.test/operator/north"
BY_ATTESTOR = {"kind": "attested", "checker": {"kind": "agent", "did": ATTESTOR}}
BY_OWN = {"kind": "attested", "checker": {"kind": "agent", "did": OWN_ATTESTOR}}
TASK = {"title": "Proofread", "spec": "Twelve pages, British spelling.", "bounty": 5}


class _World:
    """The app, the ledger's deposits under their keys (a key that was used answers without moving again, until the key is
    forgotten; every move stays on its rows under the order's reference) and the store."""

    def __init__(self):
        self.tries, self.held, self.refuse, self.redis = [], {}, 0, FakeRedis()
        self.moves, self.lose, self.refused_with, self.unreadable, self.gated = [], 0, 400, False, []

    async def deposit(self, did, amount, oid, *a, **k):
        self.tries.append(oid)
        if self.refuse:
            self.refuse -= 1
            raise guild.guild_escrow.GuildEscrowError(self.refused_with, "escrow deposit failed: insufficient balance")
        if oid not in self.held:
            self.held[oid] = Decimal(str(amount))
            self.moves.append((oid, Decimal(str(amount))))
        if self.lose:
            self.lose -= 1
            raise httpx.ReadTimeout("no answer")          # the bounty moved, the answer was lost

    async def moved_under(self, db, refs):
        if self.unreadable:
            raise forensic_readers.ReadFailed("TEG rows: the ledger is down")
        sent = {ref: [a for o, a in self.moves if ref == f"guildref:{o}:hold"] for ref in refs}
        return {ref: sum(amounts) for ref, amounts in sent.items() if amounts}

    async def post(self, body, key=None, who=POSTER, path=ORDERS):
        headers = {"x-agent": who, **({"Idempotency-Key": key} if key else {})}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="https://r.example") as c:
            return await c.post(path, json=body, headers=headers)

    async def get(self, path):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="https://r.example") as c:
            r = await c.get(path)
        assert r.status_code == 200, r.text
        return r.json()

    async def rows(self, sql, **p):
        async with self.mk() as s:
            return (await s.execute(text(sql), p)).mappings().all()


@pytest.fixture
async def w(monkeypatch):
    for name, value in (("GUILD_ACCEPTANCE_MODE", "on"), ("GUILD_ENABLED", "true"), ("CONTRACT_TEMPLATES_ENABLED", "true"),
                        ("IDEMPOTENCY_DURABLE", "off")):
        monkeypatch.setenv(name, value)
    world = _World()

    async def _nothing(*a, **k):
        return None

    async def _store():
        return world.redis
    async def _gate(db, did, amount, **k):
        world.gated.append(did)
    monkeypatch.setattr(guild.guild_escrow, "escrow_deposit", world.deposit)
    monkeypatch.setattr(escrow_rail, "moved_under", world.moved_under)
    monkeypatch.setattr(security, "enforce_agent_spend", _gate)
    monkeypatch.setattr(guild, "_emit", lambda *a, **k: None)
    monkeypatch.setattr(jurisdiction, "check_jurisdiction", _nothing)
    monkeypatch.setattr(guild_live_card, "refresh_soon", lambda *a, **k: None)
    monkeypatch.setattr(leader, "get_redis", _store)
    monkeypatch.setattr(cache, "_has_store", lambda: world.redis is not None)

    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        await conn.execute(text(TRAVEL_DDL))        # tables migrations make (0118, 0287), which the track record reads
        await conn.execute(text("ALTER TABLE guild_travel_credentials ADD COLUMN IF NOT EXISTS trust_fold VARCHAR(8)"))
    world.mk = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr("agentvault_registry.database.AsyncSessionLocal", world.mk)      # 91-SI: what runs in a session of its own
    async with world.mk() as s:
        for i in (1, 2, 3, 7):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}",
                                   is_verified=True, is_admin=(i == 7)))
        await s.flush()
        for did, dev, signs in ((POSTER, 1, False), (OTHER, 2, False), (ATTESTOR, 3, True), (OWN_ATTESTOR, 1, True)):
            key = qr._crypto()[0].Ed25519PrivateKey.generate() if signs else None
            s.add(models.Agent(did=did, client_id=did.replace(":", "-"), hashed_client_secret="x", creator_developer_id=dev,
                               status="active", created_at=THEN, public_key_jwk=qr.public_jwk(key) if signs else None))
        await s.flush()
        for did in (ATTESTOR, OWN_ATTESTOR):
            s.add(models.AgentRoleGrant(agent_did=did, grant_type="role", value="attestor", granted_by_dev_id=7))
        await s.commit()

    async def _db():
        async with world.mk() as s:
            yield s

    async def _agent(x_agent: str = Header(...)):
        async with world.mk() as s:
            return (await s.execute(select(models.Agent).where(models.Agent.did == x_agent))).scalar_one()
    app = FastAPI()
    app.include_router(guild.router)
    app.include_router(work_types.router)
    app.dependency_overrides.update({get_db: _db, get_current_agent: _agent, get_federation_identity: lambda: PEER})
    world.app = app
    yield world
    await engine.dispose()


async def _orders(w):
    return await w.rows("SELECT id, poster_did, acceptance_kind FROM guild_work_orders ORDER BY created_at")


async def test_the_post_carries_its_test_from_its_first_moment(w):
    r = await w.post({**TASK, "test": BY_ATTESTOR})
    assert r.status_code == 200, r.text
    assert r.json()["test"]["kind"] == "attested" and r.json()["test"]["agreement_digest"]
    (order,) = await _orders(w)
    assert order["acceptance_kind"] == "attested" and list(w.held) == [order["id"]]


async def test_a_refused_test_posts_nothing_moves_nothing_and_keeps_no_key(w):
    r = await w.post({**TASK, "test": BY_OWN}, key="k1")
    assert r.status_code == 409 and r.json()["detail"].startswith("checker_related: "), r.text
    assert await _orders(w) == [] and w.tries == []
    r = await w.post({**TASK, "test": BY_ATTESTOR}, key="k1")          # the person mends the form and presses again
    assert r.status_code == 200, r.text
    assert len(await _orders(w)) == 1


async def test_the_same_key_twice_is_one_order_and_one_bounty(w):
    first = await w.post({**TASK, "test": BY_ATTESTOR}, key="k1")
    again = await w.post({**TASK, "test": BY_ATTESTOR}, key="k1")
    assert first.status_code == again.status_code == 200, (first.text, again.text)
    assert first.json() == again.json() and again.headers.get("Idempotent-Replayed") == "true"
    assert len(await _orders(w)) == 1 and len(w.tries) == 1


async def test_the_same_key_with_another_task_is_refused(w):
    assert (await w.post(TASK, key="k1")).status_code == 200
    r = await w.post({**TASK, "bounty": 6}, key="k1")
    assert r.status_code == 422 and "different" in r.json()["detail"], r.text
    assert len(await _orders(w)) == 1 and len(w.tries) == 1


async def test_a_key_the_store_forgot_still_answers_its_order(w):
    first = await w.post(TASK, key="k1")
    w.redis = FakeRedis()                                       # a day later, or a store that was emptied
    again = await w.post(TASK, key="k1")
    assert again.status_code == 200, again.text
    assert again.json()["order_id"] == first.json()["order_id"]
    assert {k: again.json()[k] for k in ("status", "bounty", "currency", "deadline", "intended_worker_did", "room_id")} == {
        k: first.json()[k] for k in ("status", "bounty", "currency", "deadline", "intended_worker_did", "room_id")}
    assert len(await _orders(w)) == 1 and len(w.tries) == 1


async def test_without_a_store_the_same_key_is_still_one_order(w):
    w.redis = None
    first = await w.post({**TASK, "test": BY_ATTESTOR}, key="k1")
    again = await w.post({**TASK, "test": BY_ATTESTOR}, key="k1")
    assert first.status_code == again.status_code == 200, (first.text, again.text)
    assert again.json()["order_id"] == first.json()["order_id"] and again.json()["test"] == first.json()["test"]
    assert len(await _orders(w)) == 1 and len(w.tries) == 1


async def test_a_refusal_gives_the_key_back_and_the_next_press_keeps_the_order_id(w):
    w.refuse = 1
    r = await w.post(TASK, key="k1")
    assert r.status_code == 402, r.text
    assert await _orders(w) == []
    r = await w.post(TASK, key="k1")
    assert r.status_code == 200, r.text
    assert w.tries == [r.json()["order_id"]] * 2 and list(w.held) == [r.json()["order_id"]]


async def test_control_without_a_key_two_posts_are_two_orders(w):
    for _ in range(2):
        assert (await w.post(TASK)).status_code == 200
    assert len(await _orders(w)) == 2 and len(w.held) == 2


async def test_a_key_is_its_agents_own(w):
    mine = await w.post(TASK, key="k1")
    theirs = await w.post(TASK, key="k1", who=OTHER)
    assert mine.status_code == theirs.status_code == 200
    assert mine.json()["order_id"] != theirs.json()["order_id"]
    assert [o["poster_did"] for o in await _orders(w)] == [POSTER, OTHER]


async def test_a_post_from_a_work_type_takes_the_key_too(w):
    body = {"work_type": "document-review", "bounty": 5, "test": {"checker": {"kind": "agent", "did": ATTESTOR}},
            "terms": {"subject": "a field guide to the Guild", "language": "English", "length_words": 1800}}
    path = "/api/v1/guild/orders/from-template"
    first = await w.post(body, key="k1", path=path)
    again = await w.post(body, key="k1", path=path)
    assert first.status_code == again.status_code == 200, (first.text, again.text)
    assert again.json()["order_id"] == first.json()["order_id"]
    assert len(await _orders(w)) == 1 and len(w.tries) == 1


async def test_a_post_from_a_work_type_takes_the_named_workers_flag(w):
    meant = "did:theprotocol:near.test:someone"
    body = {"work_type": "document-review", "bounty": 5, "test": {"checker": {"kind": "agent", "did": ATTESTOR}},
            "terms": {"subject": "a field guide to the Guild", "language": "English", "length_words": 1800},
            "intended_worker_did": meant, "award_to_intended": True}
    out = await w.post(body, key="k1", path="/api/v1/guild/orders/from-template")
    assert out.status_code == 200, out.text
    assert out.json()["award_to_intended"] is True
    assert (await w.rows("SELECT award_to_intended, intended_worker_did FROM guild_work_orders")) == [{"award_to_intended": True, "intended_worker_did": meant}]


ALL_ORDERS = "SELECT id, acceptance_kind FROM guild_work_orders"


@pytest.mark.parametrize("task", [TASK, {**TASK, "test": BY_ATTESTOR}], ids=["without a test", "with its test"])
async def test_a_bounty_whose_answer_was_lost_is_not_sent_again_after_the_ledger_forgot_its_key(w, task):
    w.lose = 1
    first = await w.post(task, key="press")
    assert first.status_code == 502, first.text
    assert "(outcome not known)" in first.json()["detail"] and "same Idempotency-Key" in first.json()["detail"], first.text
    assert await w.rows(ALL_ORDERS) == [] and len(w.moves) == 1
    w.held.clear()                                          # a day later: the ledger's key is forgotten, its row is not
    again = await w.post(task, key="press")
    assert again.status_code == 200, again.text
    assert len(w.moves) == 1 and w.gated == [POSTER], (w.moves, w.gated)          # one bounty, one count of the day
    (order,) = await w.rows(ALL_ORDERS)
    assert order["id"] == again.json()["order_id"] and order["acceptance_kind"] == ("attested" if "test" in task else None)


async def test_a_ledger_that_cannot_be_read_posts_nothing_and_sends_nothing(w):
    w.unreadable = True
    got = await w.post(TASK, key="press")
    assert got.status_code == 503 and "nothing was posted" in got.json()["detail"], got.text
    assert w.moves == [] and w.gated == [] and await w.rows(ALL_ORDERS) == []
    w.unreadable = False
    assert (await w.post(TASK, key="press")).status_code == 200 and len(w.moves) == 1


async def test_another_amount_under_the_posts_reference_is_refused(w):
    w.lose = 1
    await w.post(TASK, key="press")
    w.moves[:] = [(w.moves[0][0], Decimal(4))]
    got = await w.post(TASK, key="press")
    assert got.status_code == 409 and "nothing was posted" in got.json()["detail"], got.text
    assert await w.rows(ALL_ORDERS) == []


async def test_a_lost_answer_without_a_key_says_to_read_the_transactions_first(w):
    w.lose = 1
    got = await w.post(TASK)
    assert got.status_code == 502 and "Read your transactions before you post again." in got.json()["detail"], got.text


async def test_a_ledger_that_failed_is_not_told_as_refused(w):
    w.refuse, w.refused_with = 1, 500
    got = await w.post(TASK, key="press")
    assert got.status_code == 502 and "(outcome not known)" in got.json()["detail"], got.text
    assert (await w.post(TASK, key="press")).status_code == 200 and len(w.moves) == 1


async def test_from_a_work_type_a_lost_answer_is_met_the_same_way(w):
    body = {"work_type": "document-review", "bounty": 5, "test": {"checker": {"kind": "agent", "did": ATTESTOR}},
            "terms": {"subject": "a field guide to the Guild", "language": "English", "length_words": 1800}}
    path = "/api/v1/guild/orders/from-template"
    w.lose = 1
    assert (await w.post(body, key="press", path=path)).status_code == 502
    w.held.clear()
    again = await w.post(body, key="press", path=path)
    assert again.status_code == 200 and len(w.moves) == 1, again.text


async def test_the_servers_own_callers_keep_the_escrows_own_error(w):
    """A workflow's step reads the error to keep its order's id: the escrow's error reaches it as it is. The ledger is asked first for its
    order id, as for every caller that brings one, and when it cannot be read nothing is sent."""
    async with w.mk() as s:
        agent = (await s.execute(select(models.Agent).where(models.Agent.did == POSTER))).scalar_one()
        w.lose = 1
        with pytest.raises(httpx.ReadTimeout):
            await guild._post_order(guild.OrderPostIn(**TASK), agent, s, order_id="gwo_" + "ab" * 12)
    w.unreadable = True
    async with w.mk() as s:
        agent = (await s.execute(select(models.Agent).where(models.Agent.did == POSTER))).scalar_one()
        with pytest.raises(HTTPException) as e:
            await guild._post_order(guild.OrderPostIn(**TASK), agent, s, order_id="gwo_" + "cd" * 12)
    assert e.value.status_code == 503 and len(w.moves) == 1, e.value.detail


async def _card(w, did, name):
    async with w.mk() as s:
        s.add(models.AgentCard(developer_id=1, agent_did=did, name=name, card_data={"name": name}))
        await s.commit()


async def test_the_board_for_peers_names_its_posters_and_leaves_out_the_tasks_of_one_organization(w):
    await _card(w, POSTER, "Harbor Texts")
    open_one = (await w.post({**TASK, "stake_required": 2, "test": BY_ATTESTOR})).json()["order_id"]
    firm = (await w.post({**TASK, "title": "For us", "required_skills": ["for-org:o1"]})).json()["order_id"]
    board = await w.get("/api/v1/federation/guild/board")
    assert [o["id"] for o in board["orders"]] == [open_one], board
    row = board["orders"][0]
    assert (row["poster_name"], row["stake_required"], row["has_test"], row["bid_count"]) == ("Harbor Texts", 2.0, True, 0)
    assert {o["id"] for o in (await w.get(ORDERS))["orders"]} == {open_one, firm}       # this registry's own list keeps both


async def test_one_order_for_a_peer_carries_what_a_bidder_reads(w):
    await _card(w, POSTER, "Harbor Texts")
    await _card(w, ATTESTOR, "Ada")
    paid = (await w.post(TASK)).json()["order_id"]
    async with w.mk() as s:
        await s.execute(text("UPDATE guild_work_orders SET status = 'settled' WHERE id = :o"), {"o": paid})
        await s.commit()
    meant = "did:theprotocol:near.test:someone"
    oid = (await w.post({**TASK, "required_skills": ["proofreading"], "intended_worker_did": meant, "test": BY_ATTESTOR})).json()["order_id"]
    told = await w.get(f"/api/v1/federation/guild/orders/{oid}")
    assert told["spec"] == TASK["spec"] and told["required_skills"] == ["proofreading"] and told["intended_worker_did"] == meant
    assert (told["bid_count"], told["poster_name"], told["poster_org_name"], told["poster_paid"]) == (0, "Harbor Texts", None, 1)
    assert told["test"] == {"kind": "attested", "checker": "agent", "checker_name": "Ada", "verdict_within_hours": 72}
    assert (await w.get(f"/api/v1/federation/guild/orders/{paid}"))["test"] is None
    # the Guild's share of this order, so the other registry's page says what a bid pays; its own reading keeps it
    from agentvault_registry.services import guild_cross_root as gcr
    assert told["fee_bps"] == gcr.their_order(told)["fee_bps"] == 250
    # 90-GP: this registry says that it pays the price of a bid and the home hands that on; an older host says nothing, and then nothing is there
    assert told["pays_the_bid"] is True and gcr.their_order(told)["pays_the_bid"] is True
    assert "pays_the_bid" not in gcr.their_order({k: v for k, v in told.items() if k != "pays_the_bid"})
    # and whether the named worker's bid is the award, so that the other registry's page can say it before the press
    assert told["award_to_intended"] is False and gcr.their_order({**told, "award_to_intended": True})["award_to_intended"] is True
    assert "award_to_intended" not in gcr.their_order({k: v for k, v in told.items() if k != "award_to_intended"})


async def test_the_order_page_carries_each_bidders_record(w):
    done = (await w.post(TASK)).json()["order_id"]
    oid = (await w.post({**TASK, "title": "Next"})).json()["order_id"]
    async with w.mk() as s:
        await s.execute(text("UPDATE guild_work_orders SET status = 'settled', worker_did = :w, settled_at = now() WHERE id = :o"),
                        {"w": OTHER, "o": done})
        for did in (OTHER, ATTESTOR):
            s.add(models.GuildBid(order_id=oid, bidder_did=did, price=4, status="open", created_at=THEN))
        await s.commit()
    got = await w.get(f"{ORDERS}/{oid}")
    assert {b["bidder_did"] for b in got["bids"]} == {OTHER, ATTESTOR}
    assert got["records"][OTHER]["local_jobs"] == 1 and ATTESTOR not in got["records"]   # no history: no entry


@pytest.mark.parametrize("value,want", [(None, 250), ("400", 400), ("9999", 2000), ("x", 250)])
def test_the_public_config_states_the_guilds_share(monkeypatch, value, want):
    from agentvault_registry import main as M
    from agentvault_registry.core import federation_view as fv

    async def no_manifest():
        return None
    monkeypatch.setattr(fv, "manifest_now", no_manifest)
    if value is None:
        monkeypatch.delenv("GUILD_FEE_BPS", raising=False)
    else:
        monkeypatch.setenv("GUILD_FEE_BPS", value)
    route = next(r for r in M.app.routes if getattr(r, "path", "") == "/api/v1/public/registry-config")
    assert asyncio.run(route.endpoint())["guild_fee_bps"] == want == guild._fee_bps()
