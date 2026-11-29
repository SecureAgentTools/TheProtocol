"""V0677 77-HB7: agent_requests rolled up and pruned, on a REAL PostgreSQL through the REAL worker cycle.

Seeded: two agents' requests over 45 days and today, at hours that cross a Berlin midnight (the session runs in
Europe/Berlin, so a day cut in the session's zone would misplace them), with a quiet stretch of 19 days (no row at all) that
is longer than the rollup's span (2 days a cycle, so early cycles leave rolled and unrolled days behind the
retention's cutoff side by side). Pinned, cycle by cycle:
  - the rollup: every agent's every whole UTC day equals what its raw rows say (requests, successes, errors, the mean
    response time, the distinct endpoints), and it is kept after its rows are gone;
  - the prune: no row of a day the rollup has not passed is ever deleted; at the end no row is older than the retention and
    every row inside it is still there; the quiet stretch does not stop the rollup;
  - a cycle deletes at most its cap, says what is left, and the counter counts what it deleted;
  - a second pass changes nothing; agent_metrics is never touched;
  - the 30-day reading of /agent-metrics (build_agent_metrics over _recent_requests) is the same before and after.
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import collections
import datetime as dt
import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.background_tasks import agent_request_rollup as rr  # noqa: E402
from agentvault_registry.routers import metrics as mr  # noqa: E402

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
TODAY = NOW.date()
DAYS = [d for d in range(1, 46) if not 21 <= d <= 39]      # 19 quiet days, longer than the span of 2
A, B = "did:theprotocol:test:hb7-a", "did:theprotocol:test:hb7-b"


def rows_for(day_ago: int):
    """(did, hour, minute, status, endpoint, ms) of one day; 23:30 UTC is 00:30 the next day in Berlin."""
    out = [(A, 1, 0, 200, "/e1", 10 + day_ago), (A, 13, 0, 200, "/e2", 20 + day_ago), (A, 23, 30, 500, "/e1", 30 + day_ago)]
    if day_ago % 2 == 0:
        out.append((B, 23, 45, 404, "/e3", 5))
    return out


@pytest.fixture
async def world(monkeypatch):
    engine = create_async_engine(URL, connect_args={"server_settings": {"timezone": "Europe/Berlin"}})
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    ids = {}
    async with mk() as s:
        s.add(models.Developer(id=1, name="d1", email="d1@example.org", hashed_password="x", handle="d1", is_verified=True))
        await s.flush()
        for did in (A, B):
            ag = models.Agent(did=did, client_id=f"c-{did[-1]}", hashed_client_secret="x", creator_developer_id=1, status="active",
                              enforcement_status="active")
            s.add(ag)
            await s.flush()
            ids[did] = ag.id
        s.add(models.AgentMetrics(agent_id=ids[A], agent_did=A, total_requests=999, successful_requests=900, failed_requests=99,
                                  total_response_time_ms=12345, last_request_at=NOW - dt.timedelta(hours=1)))
        for d in DAYS:
            day = TODAY - dt.timedelta(days=d)
            for did, h, m, st, ep, ms in rows_for(d):
                s.add(models.AgentRequest(agent_id=ids[did], agent_did=did, endpoint=ep, method="POST", status_code=st,
                                          response_time_ms=ms, created_at=dt.datetime.combine(day, dt.time(h, m), tzinfo=UTC)))
        for h in (1, 2):                                                     # today's rows: never rolled, never pruned
            s.add(models.AgentRequest(agent_id=ids[A], agent_did=A, endpoint="/e9", method="GET", status_code=200,
                                      response_time_ms=1, created_at=dt.datetime.combine(TODAY, dt.time(h), tzinfo=UTC)))
        await s.commit()
    for k, v in {"AGENT_REQUESTS_RETENTION_DAYS": "31", "AGENT_REQUEST_ROLLUP_DAYS_PER_CYCLE": "2",
                 "AGENT_REQUEST_PRUNE_BATCH": "100", "AGENT_REQUEST_PRUNE_MAX_BATCHES": "100",
                 "AGENT_REQUESTS_PRUNE_ENABLED": "true"}.items():
        monkeypatch.setenv(k, v)
    yield mk, ids
    await engine.dispose()


def expected_rollup(ids):
    acc = collections.defaultdict(list)
    for d in DAYS:
        day = TODAY - dt.timedelta(days=d)
        for did, h, m, st, ep, ms in rows_for(d):
            acc[(ids[did], day)].append((st, ep, ms))
    return {k: (len(v), sum(1 for st, _, _ in v if st < 400), sum(1 for st, _, _ in v if st >= 400),
                round(sum(ms for _, _, ms in v) / len(v), 6), len({ep for _, ep, _ in v})) for k, v in acc.items()}


async def rollup_now(mk):
    async with mk() as s:
        rows = (await s.execute(select(models.AgentDailyStats))).scalars().all()
    return {(r.agent_id, r.date): (r.requests_count, r.success_count, r.error_count, round(r.avg_response_time_ms, 6),
                                   r.unique_endpoints) for r in rows}


async def raw_days(mk):
    async with mk() as s:
        rows = (await s.execute(text("SELECT agent_id, (created_at AT TIME ZONE 'UTC')::date, count(*) FROM agent_requests "
                                     "GROUP BY 1, 2"))).all()
    return {(a, d): n for a, d, n in rows}


async def reading_30d(mk, did):
    async with mk() as s:
        agent = (await s.execute(select(models.Agent).where(models.Agent.did == did))).scalar_one()
        m = (await s.execute(select(models.AgentMetrics).where(models.AgentMetrics.agent_id == agent.id))).scalar_one()
        recent = await mr._recent_requests(s, agent, "30d", NOW)
        return mr.build_agent_metrics(did, agent, m, recent, NOW), len(recent)


async def cycle(mk):
    async with mk() as s:
        return await rr.cycle_once(now=NOW, db=s)


async def test_rolled_up_and_pruned_in_order_and_nothing_a_reading_needs_dropped(world):
    mk, ids = world
    expect = expected_rollup(ids)
    before_raw = await raw_days(mk)
    before_reading = await reading_30d(mk, A)
    before_pruned = rr._PRUNED._value.get() if rr._PRUNED is not None else 0
    deleted_total = 0
    for _ in range(20):
        summary = await cycle(mk)
        deleted_total += summary["prune"]["deleted"]
        rolled, raw = await rollup_now(mk), await raw_days(mk)
        for key, n in before_raw.items():
            if key[1] >= TODAY:
                assert raw.get(key) == n, "today's rows are never touched"
            if raw.get(key) != n:                                     # a day that lost rows was rolled first, exactly
                assert rolled.get(key) == expect[key], f"{key} pruned before it was rolled"
        for key, val in rolled.items():
            assert val == expect[key], f"{key}: the rollup says {val}, the rows said {expect[key]}"
    assert set(rolled) == set(expect), "every agent's every whole UTC day is rolled (the quiet stretch did not stop it)"
    cutoff = rr.day_start(TODAY - dt.timedelta(days=31))
    async with mk() as s:
        old = (await s.execute(text("SELECT count(*) FROM agent_requests WHERE created_at < :c"), {"c": cutoff})).scalar_one()
        kept = (await s.execute(text("SELECT count(*) FROM agent_requests WHERE created_at >= :c"), {"c": cutoff})).scalar_one()
        metric = (await s.execute(select(models.AgentMetrics))).scalar_one()
    assert old == 0, "nothing older than the retention is left"
    assert kept == sum(n for (a, d), n in before_raw.items() if rr.day_start(d) >= cutoff), "every row inside it is"
    assert deleted_total == sum(before_raw.values()) - kept
    if rr._PRUNED is not None:
        assert rr._PRUNED._value.get() - before_pruned == deleted_total, "the counter counts what was deleted"
    assert (metric.total_requests, metric.successful_requests, metric.total_response_time_ms) == (999, 900, 12345)
    assert await reading_30d(mk, A) == before_reading, "the 30-day reading is the same before and after"
    again = await cycle(mk)
    assert again["prune"]["deleted"] == 0 and await rollup_now(mk) == rolled, "a second pass changes nothing"


async def test_a_cycle_deletes_at_most_its_cap_and_says_what_is_left(world, monkeypatch):
    mk, _ = world
    monkeypatch.setenv("AGENT_REQUEST_PRUNE_BATCH", "10")
    monkeypatch.setenv("AGENT_REQUEST_PRUNE_MAX_BATCHES", "1")
    monkeypatch.setenv("AGENT_REQUEST_ROLLUP_DAYS_PER_CYCLE", "60")          # roll everything in one cycle
    monkeypatch.setenv("AGENT_REQUESTS_RETENTION_DAYS", "8")                 # so more than one batch is past the cutoff
    first = await cycle(mk)
    assert first["prune"]["deleted"] == 10 and first["prune"]["batches"] == 1 and first["prune"]["remaining_past_cutoff"] > 0
    left = first["prune"]["remaining_past_cutoff"]
    second = await cycle(mk)
    assert second["prune"]["deleted"] == min(10, left)
    assert second["prune"]["remaining_past_cutoff"] == left - second["prune"]["deleted"]


async def test_unset_the_prune_deletes_nothing_and_the_rollup_still_runs(world, monkeypatch):
    mk, ids = world
    monkeypatch.delenv("AGENT_REQUESTS_PRUNE_ENABLED", raising=False)
    before = await raw_days(mk)
    for _ in range(20):
        summary = await cycle(mk)
        assert summary["prune"]["deleted"] == 0
    assert await raw_days(mk) == before, "not one row deleted"
    assert await rollup_now(mk) == expected_rollup(ids), "the rollup ran in full"
