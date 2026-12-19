"""V0686 86-LS and 86-LS2, on a REAL PostgreSQL: the landing page's rule on the real discover statement.

The rule takes this registry's agents that are answerable and seen alive in the last 24 hours, one per developer, the agent
that settled the most Guild orders as the worker in the last 30 days first (work for its own organization counts), discover's
proven order between equals, a session's agent like any other. The fake-database tests hold the statement's text; this holds
what Postgres does with it, with today's shape:

  S1, a session's agent (its card carries the skill tag `session`): five orders settled in the window as the worker, every one
      posted by S2, its own developer's other session agent (work for its own organization), plus three settled 45 days ago, one
      awarded and one refunded (its status is not settled, though it carries a time inside the window: none of those counts); S2 posted them and settled none.
  L2, a live agent with the best record in discover's order and no settled order: it ranks below every agent that settled work.
  W3 settled 2; O4 settled 1 in the window and six before it; A6a 3 and A6b 1 (one developer: one place, the better record's).
  N5 settled 9 but was last seen two days ago; U7 settled 6 and has no description (not answerable); X8 settled 6 and its health
  probe came back unreachable: none of those three is taken.
  L10 and L9, live agents with no settled order, fill the rest in discover's order; the sixth place is L10's and L9 is left out.

RED on 2a02dd048 (V0685 as released): S1 was skipped for its session card and the order ignored the count.
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE. Skipped, never silently passed.
"""
from __future__ import annotations

import datetime as dt
import inspect
import os
import uuid

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.routers import agent_cards as ac  # noqa: E402
from agentvault_registry.services import landing_selection as ls  # noqa: E402

NOW = dt.datetime.now(dt.timezone.utc)
DAY = dt.timedelta(days=1)


def did(x):
    return f"did:theprotocol:eu.example:{x}"


S1, S2, L2, W3, O4, N5, A6A, A6B, U7, X8, L9, L10 = (did(x) for x in ("s1", "s2", "l2", "w3", "o4", "n5", "a6a", "a6b", "u7", "x8", "l9", "l10"))
SESSION_CARD = {"skills": [{"id": "coordinate", "name": "Coordinate", "description": "d", "tags": ["coordinate", "pilot", "session"]}]}
PLAIN_CARD = {"skills": [{"id": "weather", "name": "Weather", "description": "d", "tags": ["weather"]}]}
# did -> (developer, card, last seen, reputation, description, last_health)
AGENTS = {
    S1: (1, SESSION_CARD, NOW - dt.timedelta(hours=2), 300, "A session's coordinator", None),
    S2: (1, SESSION_CARD, NOW - dt.timedelta(hours=1), 800, "A session's poster", None),
    L2: (2, PLAIN_CARD, NOW - dt.timedelta(hours=1), 900, "Live, the best record in discover's order", None),
    W3: (3, PLAIN_CARD, NOW - dt.timedelta(hours=3), 200, "Settled two", None),
    O4: (4, PLAIN_CARD, NOW - dt.timedelta(hours=3), 100, "Settled one in the window", None),
    N5: (5, PLAIN_CARD, NOW - 2 * DAY, 100, "Settled nine, not seen for two days", None),
    A6A: (6, PLAIN_CARD, NOW - dt.timedelta(hours=2), 50, "Settled three", None),
    A6B: (6, PLAIN_CARD, NOW - dt.timedelta(hours=2), 60, "Settled one, a developer already shown", None),
    U7: (7, PLAIN_CARD, NOW - dt.timedelta(hours=2), 50, "", None),
    X8: (8, PLAIN_CARD, NOW - dt.timedelta(hours=2), 50, "Settled six, unreachable", "unreachable"),
    L9: (9, PLAIN_CARD, NOW - dt.timedelta(hours=2), 10, "Live, no record", None),
    L10: (10, PLAIN_CARD, NOW - dt.timedelta(hours=2), 500, "Live, no record, the better reputation", None),
}
# worker -> (poster, status, days ago)
ORDERS = (
    [(S1, S2, "settled", 3)] * 5 + [(S1, S2, "settled", 45)] * 3 + [(S1, S2, "awarded", 2), (S1, S2, "refunded", 2)]
    + [(W3, L2, "settled", 5)] * 2 + [(O4, L2, "settled", 9)] + [(O4, L2, "settled", 40)] * 6
    + [(N5, L2, "settled", 2)] * 9 + [(A6A, L2, "settled", 4)] * 3 + [(A6B, L2, "settled", 4)]
    + [(U7, L2, "settled", 4)] * 6 + [(X8, L2, "settled", 4)] * 6
)
EXPECTED = [S1, A6A, W3, O4, L2, L10]


@pytest.fixture
async def mk():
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
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        for i in sorted({a[0] for a in AGENTS.values()}):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True,
                                   is_admin=False))
        await s.flush()
        for d, (dev, card, seen, rep, desc, health) in AGENTS.items():
            s.add(models.Agent(did=d, client_id=f"c-{d.split(':')[-1]}", hashed_client_secret="x", creator_developer_id=dev, status="active",
                               created_at=NOW - 60 * DAY, last_active_at=seen, reputation_score=rep, last_health=health))
        await s.flush()
        for d, (dev, card, _seen, _rep, desc, _h) in AGENTS.items():
            s.add(models.AgentCard(id=uuid.uuid4(), agent_did=d, developer_id=dev, name=d.split(":")[-1].upper(), description=desc,
                                   is_active=True, unlisted=False, card_data={**card, "name": d.split(":")[-1].upper(), "description": desc}))
        for n, (worker, poster, status, ago) in enumerate(ORDERS):
            s.add(models.GuildWorkOrder(id=f"gwo_{n:04d}", poster_did=poster, worker_did=worker, title=f"order {n}", spec="s", bounty=5,
                                        currency="ECU", status=status, created_at=NOW - (ago + 1) * DAY,
                                        settled_at=NOW - ago * DAY if status in ("settled", "refunded") else None))
        await s.commit()
    yield maker
    await engine.dispose()


def _kwargs(**over):
    out = {}
    for name, p in inspect.signature(ac.discover_agent_cards).parameters.items():
        if name != "db":
            out[name] = getattr(p.default, "default", None)
    out["viewer"] = None
    out.update(over)
    return out


async def _landing(mk, **over):
    async with mk() as s:
        page = await ac.discover_agent_cards(db=s, **_kwargs(selection="landing", **over))
    return [i["agent_did"] for i in page["items"]], page


async def test_the_landing_selection_on_the_real_statement(mk):
    got, page = await _landing(mk)
    assert got == EXPECTED, got
    assert page["applied_filters"]["selection"] == "landing" and len(got) == ls.SIZE


async def test_a_session_agent_with_settled_work_ranks_above_a_live_agent_with_none_and_has_one_place(mk):
    got, _ = await _landing(mk)
    assert got.index(S1) < got.index(L2), "the session agent that settled five orders ranks above the live agent that settled none"
    assert S2 not in got, "S2 posted the five orders and settled none; and S1 already shows its developer"


async def test_one_per_developer_holds_and_the_better_record_is_the_one_shown(mk):
    got, _ = await _landing(mk)
    assert A6A in got and A6B not in got


async def test_an_agent_that_is_not_alive_or_not_answerable_is_not_taken_whatever_it_settled(mk):
    got, _ = await _landing(mk)
    for d, why in ((N5, "last seen two days ago"), (U7, "no description"), (X8, "its health probe came back unreachable")):
        assert d not in got, why


async def test_the_equals_come_in_discovers_own_order(mk):
    got, _ = await _landing(mk)
    # L2 (reputation 900) before L10 (500) before L9 (10): none of the three settled an order
    assert got[-2:] == [L2, L10] and L9 not in got


async def test_a_pin_still_comes_first_and_uses_up_its_developers_place(mk):
    async with mk() as s:
        await ls.set_pins(s, [L9])
    got, _ = await _landing(mk)
    assert got[0] == L9 and got[1:] == [S1, A6A, W3, O4, L2]


async def test_the_count_is_the_workers_settled_orders_of_the_window_and_nothing_else(mk):
    sql = ("WITH base AS (SELECT did AS agent_did FROM agents) SELECT agent_did, " + ls.SETTLED_SELECT_SQL
           + " FROM base " + ls.SETTLED_JOIN_SQL)
    async with mk() as s:
        rows = (await s.execute(text(sql), {"landing_days": ls.SETTLED_DAYS})).mappings().all()
    counts = {r["agent_did"]: r[ls.SETTLED_COLUMN] for r in rows}
    assert counts[S1] == 5, "five settled in the window; three 45 days ago, one awarded and one refunded (with a time in the window) do not count"
    assert counts[S2] == 0, "the poster of an order does not count it"
    assert counts[O4] == 1, "one in the window, six before it"
    assert (counts[W3], counts[A6A], counts[A6B], counts[N5], counts[L2], counts[L9]) == (2, 3, 1, 9, 0, 0)
    assert len(rows) == len(AGENTS), "a LEFT JOIN: an agent with no settled order is still a row"


async def test_the_cut_at_the_candidate_limit_keeps_the_agents_with_settled_work_whatever_their_rank(mk, monkeypatch):
    # the rule reads CANDIDATES rows (200 on a registry with thousands of agents) before it picks: if the statement cut by discover's
    # order alone, an agent with settled work ranked 300th by it would never be read. Three rows are read here: the three most settled.
    monkeypatch.setattr(ls, "CANDIDATES", 3)
    got, _ = await _landing(mk)
    assert got == [S1, A6A, W3], got
