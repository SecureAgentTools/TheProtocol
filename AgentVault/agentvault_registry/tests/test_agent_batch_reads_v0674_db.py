"""V0674 74-AM (Guild gwo_b05e831aef584442955a642d): several of your agents' metrics and deployments in ONE request, on a REAL Postgres
through the REAL routes, each answer the same as the single read's.

CrowdSec banned his phone on 2026-11-24 00:06Z for 55 reads of GET /agent-metrics/<did> in one burst (the agents pane read one agent
at a time). POST /developers/me/agents/metrics and /deployments answer up to 50 agents the caller CREATED, each exactly as its single
read answers (the same builders), the rest named in `skipped`. RED before (the cut): no such route.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...)."""
from __future__ import annotations

import datetime as dt
import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.routers import agent_cicd, developers, metrics  # noqa: E402

NOW = dt.datetime(2026, 11, 24, 12, 0, 0, tzinfo=dt.timezone.utc)


class _Frozen(dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW if tz else NOW.replace(tzinfo=None)


@pytest.fixture
async def world(monkeypatch):
    monkeypatch.setattr(metrics, "datetime", _Frozen)
    eng = create_async_engine(URL)
    async with eng.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS batch74am CASCADE"))
        await conn.execute(text("CREATE SCHEMA batch74am"))
    await eng.dispose()
    eng = create_async_engine(URL, connect_args={"server_settings": {"search_path": "batch74am"}})
    async with eng.begin() as conn:
        await conn.run_sync(models.Base.metadata.create_all)
        await conn.execute(text("CREATE TABLE agent_pipelines (id serial PRIMARY KEY, pipeline_name varchar)"))
        await conn.execute(text(
            "CREATE TABLE agent_deployments (id serial PRIMARY KEY, agent_did varchar NOT NULL, deployment_type varchar, "
            "environment varchar, status varchar, started_at timestamptz NOT NULL, completed_at timestamptz, "
            "duration_seconds integer, error_message text, version_id varchar, pipeline_id integer)"))
    mk = async_sessionmaker(eng, expire_on_commit=False)
    async with mk() as db:
        ada = models.Developer(name="ada", email="ada@x.example", hashed_password="x", is_verified=True)
        bob = models.Developer(name="bob", email="bob@x.example", hashed_password="x", is_verified=True)
        db.add_all([ada, bob])
        await db.flush()
        agents = {}
        for key, dev in (("a1", ada), ("a2", ada), ("a3", bob), ("a4", ada)):
            a = models.Agent(did=f"did:theprotocol:{key}", client_id=f"cid-{key}", hashed_client_secret="x", creator_developer_id=dev.id)
            db.add(a)
            agents[key] = a
        await db.flush()
        for key, total, ok in (("a1", 40, 30), ("a2", 5, 5), ("a3", 9, 9)):
            a = agents[key]
            db.add(models.AgentMetrics(agent_id=a.id, agent_did=a.did, total_requests=total, successful_requests=ok, failed_requests=total - ok,
                                       total_response_time_ms=ok * 120, last_request_at=NOW - dt.timedelta(minutes=5)))
            for i in range(total if total < 12 else 12):
                db.add(models.AgentRequest(agent_id=a.id, agent_did=a.did, endpoint=f"/e{i % 3}", method="GET",
                                           status_code=500 if (key == "a1" and i % 4 == 0) else 200, response_time_ms=100 + i,
                                           created_at=NOW - dt.timedelta(hours=i * 20)))
        await db.execute(text("INSERT INTO agent_versions (id, agent_did, version, is_current) VALUES ('v-1', 'did:theprotocol:a1', '1.2.0', true)"))
        await db.execute(text("INSERT INTO agent_pipelines (pipeline_name) VALUES ('main')"))
        for did, n in ((agents["a1"].did, 7), (agents["a2"].did, 2), (agents["a3"].did, 3)):
            for i in range(n):
                await db.execute(text(
                    "INSERT INTO agent_deployments (agent_did, deployment_type, environment, status, started_at, completed_at, duration_seconds, "
                    "error_message, version_id, pipeline_id) VALUES (:d, 'cicd', 'prod', :s, :t, :t, 30, NULL, 'v-1', 1)"),
                    {"d": did, "s": "success" if i % 2 else "failed", "t": NOW - dt.timedelta(hours=i + 1)})
        await db.commit()
    try:
        yield SimpleNs(mk=mk, ada=ada, bob=bob, agents=agents)
    finally:
        await eng.dispose()
        base = create_async_engine(URL)   # the schemas this fixture built go when it ends: a later test on this database must not meet their tables
        async with base.begin() as conn:
            for schema in ("batch74am",):
                await conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        await base.dispose()


class SimpleNs:
    def __init__(self, **kw):
        self.__dict__.update(kw)


async def _single_metrics(mk, dev, did, time_range="24h"):
    async with mk() as db:
        return await metrics.get_agent_metrics(agent_id=did, db=db, current_developer=dev, time_range=time_range)


@pytest.mark.parametrize("time_range", ["1h", "24h", "7d", "all"])
async def test_each_agents_batch_answer_is_its_single_answer(world, time_range):
    dids = [world.agents[k].did for k in ("a1", "a2", "a4")]
    async with world.mk() as db:
        out = await developers.get_agent_metrics_batch({"agent_dids": dids, "time_range": time_range}, db, world.ada)
    assert set(out["metrics"]) == set(dids) and out["skipped"] == []
    for did in dids:
        assert out["metrics"][did] == await _single_metrics(world.mk, world.ada, did, time_range), did
    assert out["metrics"][world.agents["a1"].did]["total_requests"] == 40, "the loaded agent's numbers are real, not the empty answer"
    assert out["metrics"][world.agents["a4"].did]["total_requests"] == 0, "an owned agent with no metrics row answers the empty shape"


async def test_an_agent_that_is_not_yours_or_does_not_exist_is_skipped_and_never_answered(world):
    mine, theirs = world.agents["a1"].did, world.agents["a3"].did
    async with world.mk() as db:
        out = await developers.get_agent_metrics_batch({"agent_dids": [mine, theirs, "did:theprotocol:nobody"]}, db, world.ada)
    assert list(out["metrics"]) == [mine]
    assert out["skipped"] == [theirs, "did:theprotocol:nobody"]
    assert theirs not in str(out["metrics"]), "nothing of another developer's agent is in the answer"


async def test_deployments_batch_rows_are_the_single_reads_rows_newest_first(world):
    a1, a2, a4, a3 = (world.agents[k].did for k in ("a1", "a2", "a4", "a3"))
    async with world.mk() as db:
        out = await developers.get_agent_deployments_batch({"agent_dids": [a1, a2, a4, a3], "limit": 5}, db, world.ada)
    assert out["skipped"] == [a3]
    assert list(out["deployments"]) == [a1, a2, a4]
    assert len(out["deployments"][a1]) == 5 and len(out["deployments"][a2]) == 2 and out["deployments"][a4] == []
    for did in (a1, a2):
        async with world.mk() as db:
            single = await agent_cicd.list_deployments(agent_did=did, limit=5, offset=0, environment=None, status=None, db=db,
                                                       current_developer=world.ada)
        assert out["deployments"][did] == single["deployments"], did
    started = [r["started_at"] for r in out["deployments"][a1]]
    assert started == sorted(started, reverse=True), "newest first"


async def test_the_batch_limits_are_enforced_and_a_repeated_did_is_one_answer(world):
    many = [f"did:theprotocol:x{i}" for i in range(51)]
    async with world.mk() as db:
        with pytest.raises(HTTPException) as e:
            await developers.get_agent_metrics_batch({"agent_dids": many}, db, world.ada)
        assert e.value.status_code == 400
        with pytest.raises(HTTPException) as e:
            await developers.get_agent_deployments_batch({"agent_dids": many}, db, world.ada)
        assert e.value.status_code == 400
        for bad in ({"agent_dids": "did:x"}, {"agent_dids": [1, 2]}, {"agent_dids": [""]}):
            with pytest.raises(HTTPException) as e:
                await developers.get_agent_metrics_batch(bad, db, world.ada)
            assert e.value.status_code == 422
        with pytest.raises(HTTPException) as e:
            await developers.get_agent_metrics_batch({"agent_dids": [world.agents["a1"].did], "time_range": "forever"}, db, world.ada)
        assert e.value.status_code == 422
        for lim in (0, 11, "5", True):
            with pytest.raises(HTTPException) as e:
                await developers.get_agent_deployments_batch({"agent_dids": [world.agents["a1"].did], "limit": lim}, db, world.ada)
            assert e.value.status_code == 422, lim
        a1 = world.agents["a1"].did
        out = await developers.get_agent_metrics_batch({"agent_dids": [a1, a1, a1]}, db, world.ada)
        assert list(out["metrics"]) == [a1]
        empty = await developers.get_agent_metrics_batch({"agent_dids": []}, db, world.ada)
        assert empty == {"metrics": {}, "skipped": []}
