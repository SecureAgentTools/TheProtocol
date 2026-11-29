"""V0677 77-HB2 (DESIGN_2026-11-25_AGENT_REACHABILITY.md): the heartbeat writes presence only, names the next interval,
takes one call for many agents, and keeps "it called us" apart from "we reached it".

Measured before (the planner's discovery at the V0676 cut): one heartbeat wrote a ledger event (93 percent of EU's
ledger), an agent_requests row, an agent_metrics update, an owner socket message nobody handles and up to one
last_active_at write per gunicorn worker per minute; its answer said nothing about when to come back; and the probing
worker stamped last_active_at on a healthy probe, so EU read 38 agents active for 21 that call.

RED on v0676/cut: services/agent_presence does not exist (every test here that imports it fails), the route emits and
broadcasts, its answer has no next_heartbeat_seconds, the metrics middleware queues a heartbeat, and the checker writes
last_active_at. GREEN on v0677/heartbeat-presence.
"""
from __future__ import annotations

import asyncio
import pathlib
import types

import jwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agentvault_registry import security
from agentvault_registry.crud import agent as agent_crud
from agentvault_registry.database import get_db

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "agentvault_registry"


class FakeRedis:
    """SET NX EX with a clock the test moves; enough of a pipeline for the presence claim."""

    def __init__(self, clock):
        self.clock = clock
        self.keys = {}
        self.sets = 0

    def pipeline(self, transaction=False):
        return _Pipe(self)

    def _set_nx(self, key, ex):
        self.sets += 1
        exp = self.keys.get(key)
        if exp is not None and exp > self.clock():
            return False
        self.keys[key] = self.clock() + ex
        return True


class _Pipe:
    def __init__(self, r):
        self.r, self.ops = r, []

    def set(self, key, value, nx=False, ex=None):
        assert nx and ex
        self.ops.append((key, ex))
        return self

    async def execute(self):
        return [self.r._set_nx(k, ex) for k, ex in self.ops]


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _presence(monkeypatch, *, redis=True):
    from agentvault_registry.services import agent_presence as P
    clock = Clock()
    fake = FakeRedis(clock) if redis else None
    writes = []

    async def _redis():
        return fake

    async def _write(ids):
        writes.append(list(ids))

    monkeypatch.setattr(P, "_redis", _redis)
    monkeypatch.setattr(P, "_write_called", _write)
    monkeypatch.setattr(P.time, "monotonic", clock)
    P._LOCAL.clear()
    return P, clock, fake, writes


# ---------------------------------------------------------------------------------------------- the interval

def test_the_answer_asks_for_five_minutes_and_the_registry_can_slow_every_client(monkeypatch):
    from agentvault_registry.services import agent_presence as P
    monkeypatch.delenv(P.NEXT_HEARTBEAT_ENV, raising=False)
    assert P.next_heartbeat_seconds() == 300
    monkeypatch.setenv(P.NEXT_HEARTBEAT_ENV, "900")
    assert P.next_heartbeat_seconds() == 900
    monkeypatch.setenv(P.NEXT_HEARTBEAT_ENV, "5")                 # never more often than a stamp can be taken
    assert P.next_heartbeat_seconds() == 60
    monkeypatch.setenv(P.NEXT_HEARTBEAT_ENV, "9999999")
    assert P.next_heartbeat_seconds() == 86400
    monkeypatch.setenv(P.NEXT_HEARTBEAT_ENV, "soon")
    assert P.next_heartbeat_seconds() == 300


# ---------------------------------------------------------------------------------------------- the stamp

def test_one_stamp_per_agent_per_minute_on_this_worker(monkeypatch):
    P, clock, fake, writes = _presence(monkeypatch)
    for _ in range(1000):
        asyncio.run(P.stamp_called([7]))
    assert writes == [[7]]
    assert fake.sets == 1, "a stamp this worker took a moment ago costs no network call"
    clock.t += 61
    asyncio.run(P.stamp_called([7]))
    assert writes == [[7], [7]]


def test_many_workers_share_one_minute_through_redis(monkeypatch):
    P, clock, fake, writes = _presence(monkeypatch)
    for _worker in range(8):                                   # eight workers, each with its own memory
        P._LOCAL.clear()
        asyncio.run(P.stamp_called([7]))
    assert writes == [[7]]
    clock.t += 61
    P._LOCAL.clear()
    asyncio.run(P.stamp_called([7]))
    assert writes == [[7], [7]]


def test_control_without_redis_each_worker_keeps_its_own_minute(monkeypatch):
    P, clock, fake, writes = _presence(monkeypatch, redis=False)
    for _worker in range(3):
        P._LOCAL.clear()
        for _ in range(50):
            asyncio.run(P.stamp_called([7]))
    assert writes == [[7], [7], [7]]


def test_a_failed_write_never_fails_the_caller_and_still_waits_its_minute(monkeypatch):
    P, clock, fake, writes = _presence(monkeypatch)

    async def _boom(ids):
        raise RuntimeError("lock timeout")
    monkeypatch.setattr(P, "_write_called", _boom)
    assert asyncio.run(P.stamp_called([7])) == 0
    assert asyncio.run(P.stamp_called([7])) == 0
    assert fake.sets == 1


def test_several_agents_in_one_write(monkeypatch):
    P, clock, fake, writes = _presence(monkeypatch)
    asyncio.run(P.stamp_called([3, 1, 2, 2]))
    asyncio.run(P.stamp_called([2, 4]))
    assert writes == [[1, 2, 3], [4]]


def test_the_request_stamp_goes_through_the_presence_minute(monkeypatch):
    P, clock, fake, writes = _presence(monkeypatch)
    for _ in range(20):
        asyncio.run(agent_crud.update_agent_last_active(None, 9))
    assert writes == [[9]]


# ---------------------------------------------------------------------------------------------- the route

AGENTS = {
    "did:theprotocol:eu.test:runner": types.SimpleNamespace(id=1, did="did:theprotocol:eu.test:runner", status="active"),
    "did:theprotocol:eu.test:two": types.SimpleNamespace(id=2, did="did:theprotocol:eu.test:two", status="active"),
    "did:theprotocol:eu.test:three": types.SimpleNamespace(id=3, did="did:theprotocol:eu.test:three", status="active"),
    "did:theprotocol:eu.test:held": types.SimpleNamespace(id=4, did="did:theprotocol:eu.test:held", status="suspended"),
}


def _token(did):
    a = AGENTS[did]
    return jwt.encode({"sub": did, "type": "agent", "agent_id": str(a.id)}, security.SECRET_KEY,
                      algorithm=security.ALGORITHM)


def _client(monkeypatch):
    from agentvault_registry.routers import agents as R
    calls = {"emit": 0, "broadcast": 0}

    async def _by_did(db, did):
        return AGENTS.get(did)

    async def _emit(*a, **k):
        calls["emit"] += 1
        return True

    async def _broadcast(*a, **k):
        calls["broadcast"] += 1

    async def _db():
        yield None

    monkeypatch.setattr(security.agent_crud, "get_agent_by_did", _by_did)
    monkeypatch.setattr(R.event_emitter, "emit", _emit)
    monkeypatch.setattr(R.manager, "broadcast", _broadcast)
    app = FastAPI()
    app.include_router(R.router)
    app.dependency_overrides[get_db] = _db
    return TestClient(app), calls


def test_a_thousand_heartbeats_write_no_event_no_socket_message_and_one_stamp(monkeypatch):
    P, clock, fake, writes = _presence(monkeypatch)
    monkeypatch.delenv(P.NEXT_HEARTBEAT_ENV, raising=False)
    client, calls = _client(monkeypatch)
    h = {"Authorization": f"Bearer {_token('did:theprotocol:eu.test:runner')}"}
    bodies = [None, {}, {"status": "active", "metrics": {"cpu": 50}}]   # every body a client sends today
    for n in range(1000):
        b = bodies[n % 3]
        r = client.post("/api/v1/agents/heartbeat", headers=h, **({} if b is None else {"json": b}))
        assert r.status_code == 200, r.text
        j = r.json()
        assert j["status"] == "acknowledged" and j["did"] == "did:theprotocol:eu.test:runner"
        assert j["next_heartbeat_seconds"] == 300 and "agents" not in j
    assert calls == {"emit": 0, "broadcast": 0}
    assert writes == [[1]]


def test_one_call_carries_many_agents_each_admitted_like_any_call(monkeypatch):
    P, clock, fake, writes = _presence(monkeypatch)
    client, calls = _client(monkeypatch)
    h = {"Authorization": f"Bearer {_token('did:theprotocol:eu.test:runner')}"}
    toks = [_token("did:theprotocol:eu.test:two"), "not-a-token", _token("did:theprotocol:eu.test:held"),
            _token("did:theprotocol:eu.test:three"), _token("did:theprotocol:eu.test:runner")]
    r = client.post("/api/v1/agents/heartbeat", headers=h, json={"tokens": toks})
    assert r.status_code == 200, r.text
    rows = r.json()["agents"]
    assert [(x["index"], x["acknowledged"]) for x in rows] == [(0, True), (1, False), (2, False), (3, True), (4, True)]
    assert rows[0]["did"] == "did:theprotocol:eu.test:two" and rows[3]["did"] == "did:theprotocol:eu.test:three"
    assert rows[1]["http_status"] == 401 and "did" not in rows[1]
    assert rows[2]["http_status"] == 403 and "suspended" in rows[2]["refused"]
    assert not any(t in r.text for t in toks if t != "not-a-token"), "a token is never echoed"
    assert writes == [[1], [2, 3]], "the caller by its own call, the admitted others in one write"
    assert calls == {"emit": 0, "broadcast": 0}


def test_a_batch_is_bounded(monkeypatch):
    P, clock, fake, writes = _presence(monkeypatch)
    client, _ = _client(monkeypatch)
    h = {"Authorization": f"Bearer {_token('did:theprotocol:eu.test:runner')}"}
    r = client.post("/api/v1/agents/heartbeat", headers=h, json={"tokens": ["x"] * (P.BATCH_MAX + 1)})
    assert r.status_code == 422


def test_owner_private_heartbeat_message_is_gone_from_the_route():
    src = (SRC / "routers" / "agents.py").read_text()
    body = src[src.index('@router.post("/heartbeat"'):src.index('@router.delete("/me"')]
    assert "broadcast" not in body and "emit(" not in body and "AgentHeartbeat" not in body


# ---------------------------------------------------------------------------------------------- no request row, no metric

def test_the_metrics_middleware_records_no_heartbeat(monkeypatch):
    from starlette.applications import Starlette
    from starlette.responses import JSONResponse
    from starlette.routing import Route
    from agentvault_registry.middleware import metrics_collector as M

    async def ok(request):
        return JSONResponse({})
    app = Starlette(routes=[Route("/api/v1/agents/heartbeat", ok, methods=["POST"]),
                            Route("/api/v1/agents/me", ok, methods=["GET"])])
    app.add_middleware(M.MetricsCollectionMiddleware)
    while not M.metrics_queue.empty():
        M.metrics_queue.get_nowait()
    tok = jwt.encode({"sub": "did:theprotocol:eu.test:runner", "type": "agent", "agent_id": "1"},
                     M.settings.API_KEY_SECRET, algorithm=M.ALGORITHM)
    c = TestClient(app)
    for _ in range(5):
        assert c.post("/api/v1/agents/heartbeat", headers={"Authorization": f"Bearer {tok}"}).status_code == 200
    assert M.metrics_queue.qsize() == 0
    assert c.get("/api/v1/agents/me", headers={"Authorization": f"Bearer {tok}"}).status_code == 200   # control
    assert M.metrics_queue.qsize() == 1
    M.metrics_queue.get_nowait()


def test_the_metrics_processor_stamps_through_the_presence_minute(monkeypatch):
    from contextlib import asynccontextmanager
    from agentvault_registry.middleware import metrics_collector as M
    from agentvault_registry.services import agent_presence as P
    executed, stamped = [], []

    class _Res:
        def scalar_one_or_none(self):
            return types.SimpleNamespace(total_requests=0, successful_requests=0, failed_requests=0,
                                         total_response_time_ms=0, last_request_at=None, last_updated=None)

    class _Db:
        async def execute(self, stmt):
            executed.append(str(stmt))
            return _Res()

        def add(self, row):
            pass

        async def commit(self):
            pass

    @asynccontextmanager
    async def _ctx():
        yield _Db()

    async def _stamp(ids):
        stamped.append(list(ids))
        return 1
    monkeypatch.setattr(M, "get_db_context", _ctx)
    monkeypatch.setattr(P, "stamp_called", _stamp)
    import datetime as _dt
    asyncio.run(M.process_metric({"agent_id": 5, "agent_did": "d", "endpoint": "/api/v1/teg/balance", "method": "GET",
                                  "status_code": 200, "response_time_ms": 3,
                                  "timestamp": _dt.datetime.now(_dt.timezone.utc)}))
    assert stamped == [[5]]
    assert not any("UPDATE agents" in s.upper() for s in executed), executed


# ---------------------------------------------------------------------------------------------- two stamps, never one number

def test_a_healthy_probe_stamps_we_reached_it_and_never_it_called_us():
    src = (SRC / "background_tasks" / "agent_health_checker.py").read_text()
    assert "last_active_at =" not in src and "SET last_active_at" not in src
    # V0677 77-HB4: the cycle's one write (agent_health_checker._WRITE_SQL) stamps it; pinned on Postgres in
    # test_agent_probe_candidates_v0677_db.py
    assert "last_reached_at = CASE WHEN v.h = 'healthy'" in src


def test_the_model_and_the_migration_carry_last_reached_at():
    from agentvault_registry.models import Agent
    assert "last_reached_at" in Agent.__table__.columns
    mig = (SRC.parents[1] / "alembic" / "versions" / "0275_agent_last_reached_at.py").read_text()
    assert "ADD COLUMN IF NOT EXISTS last_reached_at" in mig
    # the backfill writes only what is known: a probe that read healthy, at that probe's time; never last_active_at
    assert "last_reached_at = last_health_at" in mig and "last_health = 'healthy'" in mig
    assert "last_reached_at = last_active_at" not in mig
