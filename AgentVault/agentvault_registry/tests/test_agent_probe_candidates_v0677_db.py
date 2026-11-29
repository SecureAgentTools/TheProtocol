"""V0677 77-HB4: who the probing worker asks, and when, on a real Postgres.

1. WHO: only an agent that offers a service, by the V0662 rule the track record already shows as `service_declared`
   (services/track_record.declares_live_service): its ACTIVE card's first declared address (url, then the first two
   interfaces; loopback skipped) is not a special-use name. The SQL twin must read the same fields in the same order
   (the §FEDSYNCTRUTH lesson: a prefilter that read another field wasted 97 of 100 slots), so this test compares the
   query with the Python rule over the same cards.
2. WHEN: a reachable agent is due five minutes after its probe; an address that did not answer is due after as long as
   it has been dead (since last reached, or since the agent was made), at most a day; never probed is due now; an
   agent that asked for a probe is due now and goes first.
3. THE WRITE: a healthy probe stamps last_reached_at and never last_active_at; another verdict keeps last_reached_at.

RED on v0677/heartbeat-presence: _due_candidates and _write_results do not exist. GREEN on v0677/reach-prober.
V0678 78-PF: each test reads the time when it runs (the `now` fixture). A NOW read at import was stale by the time a parallel
worker ran the file (xdist imports every module when it collects): the query compares with the database's now(), so a row
seeded "4 minutes ago" was more than five minutes old and due (V0677's build: healthy_4m came back due).
V0679 79-TG: still a race. The query compared with the database's now() while the rows were seeded from the test's, so healthy_4m
stayed not due only while under a minute passed between the two (red: the test's clock 61 s behind the database's brings it back
due). The query now takes the test's `now` (_due_candidates(..., now=)), and each test runs at three clocks: the wall clock, 61 s
behind it and six hours ahead; the worker's call, without one, still reads the database's own (its own test, with wide margins).
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import datetime as dt
import os
import types
import uuid

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.background_tasks import agent_health_checker as H  # noqa: E402
from agentvault_registry.services.track_record import declares_live_service  # noqa: E402

UTC = dt.timezone.utc
M = dt.timedelta(minutes=1)

# (name, card_data, card active, agent status) — the card shapes the rule has to agree on
SHAPES = [
    ("plain", {"url": "https://agent.example.org/a2a"}, True, "active"),
    ("iface", {"supportedInterfaces": [{"url": "https://iface.example.org/a2a"}]}, True, "active"),
    ("loopback_then_iface", {"url": "http://localhost:8000/a2a", "supportedInterfaces": [{"url": "https://x.example.org/a2a"}]}, True, "active"),
    ("upper_loopback", {"url": "http://LOCALHOST:8000/a2a"}, True, "active"),
    ("reserved_first", {"url": "https://bot.agents.local/a2a", "supportedInterfaces": [{"url": "https://fine.example.org"}]}, True, "active"),
    ("reserved_invalid", {"url": "https://mbrgate.invalid"}, True, "active"),
    ("reserved_upper", {"url": "https://BOT.TEST/a2a"}, True, "active"),
    ("docker_name", {"supportedInterfaces": [{"url": "http://ironhand-alpha:8051/a2a"}]}, True, "active"),
    ("second_iface", {"supportedInterfaces": [{"url": "http://127.0.0.1:9/a2a"}, {"url": "https://two.example.org"}]}, True, "active"),
    ("third_iface_ignored", {"supportedInterfaces": [{"url": ""}, {"url": "http://0.0.0.0/"}, {"url": "https://three.example.org"}]}, True, "active"),
    ("blank", {"url": "   "}, True, "active"),
    ("nothing", {"name": "no address"}, True, "active"),
    ("inactive_card", {"url": "https://gone.example.org"}, False, "active"),
    ("suspended", {"url": "https://held.example.org"}, True, "suspended"),
    ("unhealthy_status", {"url": "https://un.example.org"}, True, "unhealthy"),
]


@pytest.fixture(params=[0, -61, 6 * 3600], ids=["wall_clock", "61s_behind", "6h_ahead"])
def now(request):
    """The test's clock, passed to the query: the wall clock, 61 s behind it (V0677 build 4's case: a row seeded 4 minutes before it
    is 5 minutes and 1 second before the database's), and six hours ahead. Read when the test runs, never at import."""
    return dt.datetime.now(UTC) + dt.timedelta(seconds=request.param)


@pytest.fixture
async def engine():
    eng = create_async_engine(URL)
    async with eng.begin() as c:
        await c.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
        await c.run_sync(models.Base.metadata.create_all)
    yield eng
    await eng.dispose()


async def _seed(eng, rows):
    """rows: [(did, card_data, card_active, status, last_health, last_health_at, last_reached_at, created_at)]"""
    mk = async_sessionmaker(eng, expire_on_commit=False)
    async with mk() as s:
        s.add(models.Developer(id=1, name="d1", email="d1@example.org", hashed_password="x", handle="d1", is_verified=True))
        await s.flush()
        for did, card, active, status, lh, lha, lra, created in rows:
            s.add(models.Agent(did=did, client_id=did, hashed_client_secret="x", creator_developer_id=1, status=status))
            await s.flush()
            s.add(models.AgentCard(id=uuid.uuid4(), agent_did=did, developer_id=1, name=did, description="d",
                                   card_data=card, is_active=active))
        await s.commit()
        for did, card, active, status, lh, lha, lra, created in rows:
            await s.execute(text("UPDATE agents SET last_health = :lh, last_health_at = :lha, last_reached_at = :lra, "
                                 "created_at = :c WHERE did = :d"),
                            {"lh": lh, "lha": lha, "lra": lra, "c": created, "d": did})
        await s.commit()
        ids = dict((await s.execute(text("SELECT did, id FROM agents"))).all())
    return mk, ids


async def _due(mk, now, asked=(), budget=1000):
    async with mk() as s:
        return await H._due_candidates(s, list(asked), budget, now=now)


async def test_only_agents_that_offer_a_service_are_probed_by_the_same_rule_the_track_record_shows(engine, now):
    rows = [(f"did:t:{n}", card, active, status, None, None, None, now - 3 * M) for n, card, active, status in SHAPES]
    mk, ids = await _seed(engine, rows)
    got = {r.did for r in await _due(mk, now)}
    want = {f"did:t:{n}" for n, card, active, status in SHAPES
            if active and status in ("active", "unhealthy") and declares_live_service(card)}
    assert got == want, f"SQL picked {sorted(got - want)} beyond the rule and missed {sorted(want - got)}"
    # the controls the comparison rests on: both sides really differ across these shapes
    assert "did:t:plain" in got and "did:t:docker_name" in got and "did:t:second_iface" in got
    assert not {"did:t:reserved_first", "did:t:upper_loopback", "did:t:nothing", "did:t:inactive_card",
                "did:t:suspended", "did:t:third_iface_ignored"} & got
    by = {r.did: r.url for r in await _due(mk, now)}
    assert by["did:t:loopback_then_iface"] == "https://x.example.org/a2a", "the probed address is the first non-loopback one"


async def test_a_reachable_agent_waits_five_minutes_and_a_dead_address_backs_off(engine, now):
    card = {"url": "https://agent.example.org/a2a"}
    long_ago = now - dt.timedelta(days=30)
    rows = [
        ("healthy_4m", card, True, "active", "healthy", now - 4 * M, now - 4 * M, long_ago),
        ("healthy_6m", card, True, "active", "healthy", now - 6 * M, now - 6 * M, long_ago),
        # dead for an hour (reached 65 min ago), last asked 5 min ago: waits an hour
        ("dead_1h_asked_5m", card, True, "active", "unreachable", now - 5 * M, now - 65 * M, long_ago),
        # dead for 10 minutes (reached 21 min ago, failed 11 min ago): waits 10 minutes, so it is due
        ("dead_10m_asked_11m", card, True, "active", "unhealthy", now - 11 * M, now - 21 * M, long_ago),
        # never reached, made 30 days ago: at most a day between probes
        ("never_reached_23h", card, True, "active", "unreachable", now - 23 * 60 * M, None, long_ago),
        ("never_reached_25h", card, True, "active", "unreachable", now - 25 * 60 * M, None, long_ago),
        # a new agent whose address failed: made 3 minutes ago, failed 1 minute ago, waits the five minute floor
        ("new_failed_1m", card, True, "active", "unhealthy", now - 1 * M, None, now - 3 * M),
        ("never_probed", card, True, "active", None, None, None, long_ago),
    ]
    mk, ids = await _seed(engine, rows)
    due = [r.did for r in await _due(mk, now)]
    assert set(due) == {"healthy_6m", "dead_10m_asked_11m", "never_reached_25h", "never_probed"}, due
    assert due[0] == "never_probed", "never probed goes first, then the oldest probe"
    asked = await _due(mk, now, asked=[ids["dead_1h_asked_5m"]])
    assert asked[0].did == "dead_1h_asked_5m" and asked[0].asked is True, "an ask is due now and goes first"
    assert [r.did for r in await _due(mk, now, budget=2)] == ["never_probed", "never_reached_25h"], "the budget takes the oldest"


async def test_a_healthy_probe_stamps_we_reached_it_and_never_it_called_us(engine, now):
    card = {"url": "https://agent.example.org/a2a"}
    before = now - dt.timedelta(days=2)
    rows = [("a", card, True, "active", "unhealthy", now - 10 * M, before, before),
            ("b", card, True, "active", "healthy", now - 10 * M, before, before)]
    mk, ids = await _seed(engine, rows)

    async def go():
        async with mk() as s:
            await s.execute(text("UPDATE agents SET last_active_at = :t"), {"t": before})
            await s.commit()
        seen = dt.datetime.now(UTC)
        res = [(types.SimpleNamespace(id=ids["a"]), "healthy", "HEAD 200"),
               (types.SimpleNamespace(id=ids["b"]), "unreachable", "ConnectError")]
        async with mk() as s:
            await H._write_results(s, res, seen)
        async with mk() as s:
            got = {d: (lh, lra, la) for d, lh, lra, la in (await s.execute(text(
                "SELECT did, last_health, last_reached_at, last_active_at FROM agents"))).all()}
        return seen, got
    seen, got = await go()
    assert got["a"][0] == "healthy" and abs((got["a"][1] - seen).total_seconds()) < 1
    assert got["b"][0] == "unreachable" and got["b"][1] == before, "a failed probe keeps when we last reached it"
    assert got["a"][2] == before and got["b"][2] == before, "a probe never writes it called us"


async def test_the_workers_call_without_a_clock_reads_the_databases_own(engine):
    """V0679 79-TG: the worker passes no `now`; the query measures "due" at the database's now(). Seeded from that clock, with margins
    of minutes (30 s and 30 minutes after a healthy probe, against its five), so no run's speed decides it."""
    card = {"url": "https://agent.example.org/a2a"}
    async with engine.connect() as c:
        db_now = (await c.execute(text("SELECT now()"))).scalar()
    long_ago = db_now - dt.timedelta(days=30)
    rows = [("healthy_30s", card, True, "active", "healthy", db_now - dt.timedelta(seconds=30), db_now - dt.timedelta(seconds=30), long_ago),
            ("healthy_30m", card, True, "active", "healthy", db_now - 30 * M, db_now - 30 * M, long_ago)]
    mk, ids = await _seed(engine, rows)
    async with mk() as s:
        due = [r.did for r in await H._due_candidates(s, [], 1000)]
    assert due == ["healthy_30m"], due
