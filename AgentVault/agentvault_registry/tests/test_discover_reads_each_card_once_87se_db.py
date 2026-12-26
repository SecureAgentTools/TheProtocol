"""V0688 87-SE: the discover statement reads each listed card ONCE, on a REAL Postgres, by what the statement reads.

WHY THIS TEST EXISTS. Discovery's first page took 2.86 s on sandbox B and the cause was not the number of cards but how often each
one was unpacked: a card is a compressed, out-of-line jsonb, every JSON path read of it unpacks the whole card again, and the page
statement read each card about seven times (the bond and enforcement checks, the origin, the price, the tags, the page's own
columns), and `COUNT(*) OVER ()` made it compute every column of the select list for every card of the population before the
page's LIMIT cut it to thirty. A clock cannot pin that (a busy runner is slow for other reasons), and the cards of a test database
are small. This asks the database what the statement READ: the buffers its plan touched (EXPLAIN (ANALYZE, BUFFERS)) against the
buffers of ONE read of every listed card, on cards big enough that each is stored out of line (8 KB of random hex does not
compress, so it goes to the TOAST table). One read of every card is the least a statement that lists them can cost; the page
statement may spend up to three times that (the page's own thirty cards, the agents and developers it joins). Measured on this
fixture: the new shape 1.1 to 1.2 times, the shape before V0688 17 times on a page and 7.7 on a filtered one. It needs no 50,000 cards.

The control is in the test: the same measure on a statement that reads each card seven times must refuse it, so the gate can fail.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...). CI has no real Postgres for the
registry tests: the text pins in tests/test_discover_narrow_card_87se.py carry this test's rule there.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import random
import uuid

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.routers import agent_cards as ac  # noqa: E402

NOW = dt.datetime.now(dt.timezone.utc)
BOND = "https://theprotocol.cloud/extensions/v1/reputation-bond"
LOCAL, MIRRORS, UNBONDED, DOC_BYTES = 70, 40, 30, 4096          # 8 KB of hex a card: stored out of line
LISTED = LOCAL + MIRRORS                                         # the bonded ones; the unbonded are listed in no population but the cheap part's
BASE = dict(q=None, origins=None, pricing=None, tag=None, verified_only=False, active_24h=False, encircled_only=False, foreign_only=False,
            answerable_only=False, bonded_only=False, include_unbonded=None, sort="relevance", limit=30, offset=0, viewer=None)
REQUESTS = {
    "the first page": {},
    "a word": {"q": "forge"},
    "a price sort": {"sort": "price_low"},
    "a page and a filter": {"pricing": "paid", "offset": 5, "limit": 10},
}
EMPTY_REQUESTS = {      # a page with no row of its own: it answers one row that carries the facets and the tags, in the same pass
    "a page past the end": {"offset": 5000},
    "a word without a hit": {"q": "zzzqqq"},
}
PAGE_FACTOR = 3        # the page statement may touch this many times the buffers of one read of every listed card
LISTED_CARDS = "c.is_active = TRUE AND c.agent_did IS NOT NULL AND c.unlisted = FALSE"      # the cards any population of the public lists


def _card(i, rnd, origin=None):
    c = {"name": f"agent-{i}", "description": f"forge agent {i}", "humanReadableId": f"hri-{i}", "iconUrl": f"https://x.example/{i}.png",
         "tags": ["chat", "forge"][: 1 + i % 2], "flare": {"tier": "none"}, "fees": {"settlement_currency": "ECU"},
         "documentation": rnd.randbytes(DOC_BYTES).hex()}
    if i % 5 == 0:
        c["pricing"] = {"payment_required": True, "base_rate": str(i), "currency": "ECU"}
    if origin:
        c["federation_metadata"] = {"source_registry": f"spiffe://{origin}/registry", "origin_registry_name": origin}
        c["extensions"] = [{"uri": BOND, "params": {"status": "locked"}}]
    return c


@pytest.fixture
async def maker(monkeypatch):
    monkeypatch.setenv("REPUTATION_BOND_MODE", "enforce")             # the population then reads each card's bond extension: the costly shape
    monkeypatch.setenv("ENFORCEMENT_PROPAGATION_MODE", "enforce")
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        # the proven order reads the credentials of work that traveled: a table only migration 0118 creates (it has no model)
        await conn.execute(text("CREATE TABLE guild_travel_credentials (id VARCHAR(40) PRIMARY KEY, order_id VARCHAR(40) NOT NULL, "
                                "host_registry VARCHAR(300) NOT NULL, worker_did VARCHAR(120) NOT NULL, poster_did VARCHAR(120) NOT NULL, "
                                "stars INTEGER, bounty NUMERIC(30, 10), currency VARCHAR(12), bundle JSONB NOT NULL, pubkey_id VARCHAR(32), "
                                "verified BOOLEAN NOT NULL DEFAULT FALSE, received_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
                                "CONSTRAINT uix_gtc_host_order UNIQUE (host_registry, order_id))"))
    mk = async_sessionmaker(engine, expire_on_commit=False)
    rnd = random.Random(87)
    async with mk() as s:
        s.add(models.Developer(id=1, name="d1", email="d1@example.org", hashed_password="x", handle="d1", is_verified=True, is_admin=False))
        await s.flush()
        for i in range(LOCAL + UNBONDED):
            did = f"did:theprotocol:eu.example:l{i}"
            s.add(models.Agent(did=did, client_id=f"c{i}", hashed_client_secret="x", creator_developer_id=1, status="active",
                               created_at=NOW, last_active_at=NOW if i % 3 == 0 else None, reputation_score=i,
                               reputation_bond_status="locked" if i < LOCAL else None))
        await s.flush()
        for i in range(LOCAL + UNBONDED):
            did = f"did:theprotocol:eu.example:l{i}"
            s.add(models.AgentCard(id=uuid.uuid4(), agent_did=did, developer_id=1, name=f"agent-{i}", description=f"forge agent {i}",
                                   is_active=True, unlisted=False, card_data=_card(i, rnd)))
        for i in range(MIRRORS):
            did = f"did:theprotocol:partner:m{i}"
            s.add(models.AgentCard(id=uuid.uuid4(), agent_did=did, developer_id=1, name=f"mirror-{i}", description=f"forge mirror {i}",
                                   is_active=True, unlisted=False, card_data=_card(1000 + i, rnd, origin="Partner Net")))
        await s.commit()
    async with engine.connect() as conn:
        conn = await conn.execution_options(isolation_level="AUTOCOMMIT")
        await conn.execute(text("VACUUM (ANALYZE) agent_cards"))
    yield mk
    await engine.dispose()


class Probe:
    """The route's session: remembers the page statement and what it was run with."""

    def __init__(self, session):
        self.s, self.page, self.card_statements = session, None, 0

    async def execute(self, stmt, params=None, *a, **k):
        if "agent_cards" in str(stmt):
            self.card_statements += 1
        if "full_total" in str(stmt) and "agent_cards" in str(stmt):
            self.page = (str(stmt), dict(params or {}))
        return await self.s.execute(stmt, params, *a, **k)

    def __getattr__(self, name):
        return getattr(self.s, name)


def _buffers(plan):
    if isinstance(plan, str):
        plan = json.loads(plan)
    root = plan[0]["Plan"]
    return root.get("Shared Hit Blocks", 0) + root.get("Shared Read Blocks", 0)


async def _explain(session, sql, params=None):
    return _buffers((await session.execute(text("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)\n" + sql), params or {})).scalar())


async def _one_read_of_every_listed_card(session):
    """The least a statement that lists the cards can cost: unpack each one once (the cheap part of the population rule)."""
    return await _explain(session, "SELECT count(jsonb_typeof(c.card_data::jsonb)) FROM agent_cards c WHERE " + LISTED_CARDS)


async def _warm(session):
    await session.execute(text("SELECT count(card_data::text) FROM agent_cards"))


@pytest.mark.parametrize("name", list(REQUESTS) + list(EMPTY_REQUESTS))
async def test_the_page_statement_reads_each_listed_card_once(maker, name):
    async with maker() as session:
        await _warm(session)
        probe = Probe(session)
        answer = await ac.discover_agent_cards(db=probe, **{**BASE, **REQUESTS.get(name, EMPTY_REQUESTS.get(name))})
        assert probe.page, "the page statement was not found: the route's statement moved, find it before trusting this test"
        sql, params = probe.page
        assert bool(answer["items"]) == (name in REQUESTS), f"{name}: the page holds {len(answer['items'])} items"
        assert probe.card_statements == 1, (f"{name}: {probe.card_statements} statements read agent_cards; the facets, the tags and the "
                                            "extensions' facets ride the page statement, an empty page included (each statement of its own runs the card pass again)")
        spent = await _explain(session, sql, params)
        once = await _one_read_of_every_listed_card(session)
    print(f"\n[87-SE] {name}: the page statement touched {spent} buffers, one read of every listed card {once}: {spent / once:.2f} times")
    assert once > LISTED, f"the baseline read {once} buffers for {LISTED} cards: the cards are not stored out of line, the test measures nothing"
    assert spent <= PAGE_FACTOR * once, (
        f"{name}: the page statement touched {spent} buffers, {spent / once:.1f} times the {once} of reading every listed card once "
        f"(the limit is {PAGE_FACTOR}). A card is unpacked again for each JSON path the statement reads of it: read the whole card once "
        "(the slim CTE's inner select) and carry the narrow card on, join the whole card back for the page's rows only.")


async def test_the_control_a_statement_that_reads_each_card_seven_times_is_refused(maker):
    """The measure can fail: seven paths read off the stored card, each unpacking it again, spend far more than the limit."""
    async with maker() as session:
        await _warm(session)
        seven = ("SELECT count(a), count(b), count(c2), count(d), count(e), count(f), count(g) FROM ("
                 "SELECT c.card_data#>>'{name}' a, c.card_data#>>'{pricing,base_rate}' b, c.card_data->'tags' c2, c.card_data->'flare' d, "
                 "c.card_data->>'humanReadableId' e, c.card_data#>>'{fees,settlement_currency}' f, c.card_data->>'iconUrl' g "
                 "FROM agent_cards c WHERE " + LISTED_CARDS + ") t")
        spent = await _explain(session, seven)
        once = await _one_read_of_every_listed_card(session)
    assert spent > PAGE_FACTOR * once, f"seven reads cost {spent} against {once}: the measure cannot tell the old shape from the new one"


async def test_an_empty_page_still_says_the_real_total_and_carries_its_facets_and_tags(maker):
    """What the one row of an empty page must say: a page past the end the real total (not 0), a word without a hit none and no facets."""
    async with maker() as session:
        past = await ac.discover_agent_cards(db=session, **{**BASE, "offset": 5000})
        miss = await ac.discover_agent_cards(db=session, **{**BASE, "q": "zzzqqq"})
        full = await ac.discover_agent_cards(db=session, **BASE)
    assert past["items"] == [] and past["has_more"] is False
    assert past["total"] == LISTED == past["facets"]["total"], "a page past the end answers the real total, the facets' grand total"
    assert past["facets"]["origins"] == full["facets"]["origins"] and past["facets"]["tags"] == full["facets"]["tags"]
    assert past["facets"]["tags"], "the tags of the population ride the empty page"
    assert miss["items"] == [] and miss["total"] == 0 and miss["facets"]["total"] == 0 and miss["facets"]["origins"] == []


async def test_jit_is_off_inside_the_requests_transaction_and_back_after_it(maker):
    """The page statement is priced above jit_above_cost and would be compiled (about 90 ms on sandbox B): the route sets jit off with
    SET LOCAL, which lasts the transaction. A pooled connection must not carry it to the next request."""
    async with maker() as session:
        before = (await session.execute(text("SHOW jit"))).scalar()
        await session.rollback()
        await ac.discover_agent_cards(db=session, **BASE)
        inside = (await session.execute(text("SHOW jit"))).scalar()
        await session.rollback()
        after = (await session.execute(text("SHOW jit"))).scalar()
    assert inside == "off", f"jit reads {inside!r} inside the request's transaction"
    assert after == before, f"jit reads {after!r} after the transaction, it read {before!r} before: the setting outlived it"


async def test_the_answer_is_the_population_and_the_page(maker):
    """The measure above is only worth what the statement still answers: the bonded population, thirty rows, the whole card on each."""
    async with maker() as session:
        answer = await ac.discover_agent_cards(db=session, **BASE)
    assert answer["total"] == LISTED
    assert len(answer["items"]) == 30
    assert answer["facets"]["origins"] and sum(o["count"] for o in answer["facets"]["origins"]) == LISTED
