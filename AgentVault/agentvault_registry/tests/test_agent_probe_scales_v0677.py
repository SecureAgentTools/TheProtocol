"""V0677 77-HB4 (DESIGN_2026-11-25_AGENT_REACHABILITY.md, core line 6): the probing worker probes who matters, several at
once inside a budget, with backoff for a dead address; a good probe stamps "we reached it", never "it called us".

Measured at the V0676 cut: at most 100 agents per five minutes, ONE AT A TIME (ten seconds per request, a cycle of dead
dedicated hosts could run ~66 minutes), a dead address asked as often as a live one, and every agent with any address
probed (sbx-alpha: 6,019 candidates, 5,412 unhealthy). The candidate rule and the backoff are pinned on a real Postgres
in test_agent_probe_candidates_v0677_db.py; this file pins the parallel run, the budget, the one write per cycle and the
ask for a probe.

RED on v0677/heartbeat-presence (HB2's tip): _probe_all, _due_candidates, _write_results, probe_concurrency and the
presence module's probe asks do not exist, and the heartbeat has no `probe`. GREEN on v0677/reach-prober.
"""
from __future__ import annotations

import asyncio
import types

import pytest

from agentvault_registry.background_tasks import agent_health_checker as H


def _cands(n):
    return [types.SimpleNamespace(id=i, did=f"did:t:{i}", last_health="healthy", url=f"https://a{i}.example.org/a2a",
                                  asked=False) for i in range(n)]


# ---------------------------------------------------------------------------------------------- several at once

def test_probes_run_several_at_once_never_more_than_the_concurrency():
    state = {"now": 0, "max": 0}

    async def probe(url):
        state["now"] += 1
        state["max"] = max(state["max"], state["now"])
        await asyncio.sleep(0.02)
        state["now"] -= 1
        return "healthy", "HEAD 200"

    async def go():
        loop = asyncio.get_running_loop()
        t0 = loop.time()
        out = await H._probe_all(_cands(40), probe, concurrency=8, deadline=float("inf"), agent_timeout=5)
        return out, loop.time() - t0
    out, took = asyncio.run(go())
    assert len(out) == 40 and {c.id for c, _v, _d in out} == set(range(40))
    assert state["max"] == 8
    assert took < 40 * 0.02 / 2, f"40 probes of 20 ms took {took:.2f}s: they did not run together"


def test_control_one_at_a_time_when_the_concurrency_is_one():
    state = {"now": 0, "max": 0}

    async def probe(url):
        state["now"] += 1
        state["max"] = max(state["max"], state["now"])
        await asyncio.sleep(0)
        state["now"] -= 1
        return "healthy", "HEAD 200"
    asyncio.run(H._probe_all(_cands(5), probe, concurrency=1, deadline=float("inf"), agent_timeout=5))
    assert state["max"] == 1


def test_the_budget_stops_new_probes_and_leaves_the_rest_due():
    clock = {"t": 0.0}

    async def probe(url):
        clock["t"] += 1.0                      # every probe costs a second of the cycle
        return "unhealthy", "GET 404"
    out = asyncio.run(H._probe_all(_cands(10), probe, concurrency=1, deadline=3.0, agent_timeout=5,
                                   clock=lambda: clock["t"]))
    assert [c.id for c, _v, _d in out] == [0, 1, 2], "probes start only before the cycle's deadline; the rest wait"


def test_a_hung_address_is_cut_and_reads_unreachable_and_a_crash_is_a_reading():
    async def probe(url):
        if "a0." in url:
            await asyncio.sleep(10)
        if "a1." in url:
            raise RuntimeError("boom")
        return "healthy", "HEAD 200"
    out = asyncio.run(H._probe_all(_cands(3), probe, concurrency=3, deadline=float("inf"), agent_timeout=0.05))
    got = {c.id: (v, d) for c, v, d in out}
    assert got[0][0] == "unreachable" and "no answer" in got[0][1]
    assert got[1] == ("unreachable", "RuntimeError")
    assert got[2] == ("healthy", "HEAD 200")


def test_the_knobs_are_bounded(monkeypatch):
    monkeypatch.delenv("AGENT_PROBE_CONCURRENCY", raising=False)
    monkeypatch.delenv("AGENT_PROBE_BUDGET", raising=False)
    assert (H.probe_concurrency(), H.probe_budget()) == (8, 400)
    monkeypatch.setenv("AGENT_PROBE_CONCURRENCY", "1000")
    monkeypatch.setenv("AGENT_PROBE_BUDGET", "0")
    assert (H.probe_concurrency(), H.probe_budget()) == (64, 1)
    monkeypatch.setenv("AGENT_PROBE_CONCURRENCY", "many")
    assert H.probe_concurrency() == 8


# ---------------------------------------------------------------------------------------------- one cycle

class _Session:
    def __init__(self, rows):
        self.rows, self.sql, self.commits = rows, [], 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def execute(self, stmt, params=None):
        self.sql.append((str(stmt), params))
        rows = self.rows if "WITH cand AS" in str(stmt) else []
        return types.SimpleNamespace(fetchall=lambda: rows)

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        pass


class _Client:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


def _cycle(monkeypatch, rows, verdicts, asked=()):
    sess = _Session(rows)
    transitions, forgotten = [], []
    monkeypatch.setattr(H, "AsyncSessionLocal", lambda: sess)
    monkeypatch.setattr(H, "guarded_client", lambda *a, **k: _Client())

    async def _probe_one(client, url):
        return verdicts[url]

    async def _asked():
        return list(asked)

    async def _forget(ids):
        forgotten.extend(ids)

    async def _transition(db, did, old, new, url):
        transitions.append((did, old, new))
    monkeypatch.setattr(H, "_probe_one", _probe_one)
    monkeypatch.setattr(H, "_asked_ids", _asked)
    monkeypatch.setattr(H, "_forget_asks", _forget)
    monkeypatch.setattr(H, "_on_transition", _transition)
    out = asyncio.run(H._check_all_agents())
    return out, sess, transitions, forgotten


def test_one_cycle_writes_every_verdict_in_one_statement_after_the_probes(monkeypatch):
    rows = [types.SimpleNamespace(id=1, did="d1", last_health="healthy", url="https://a.example.org", asked=False),
            types.SimpleNamespace(id=2, did="d2", last_health="healthy", url="https://b.example.org", asked=False),
            types.SimpleNamespace(id=3, did="d3", last_health=None, url="https://c.example.org", asked=True)]
    verdicts = {"https://a.example.org": ("healthy", "HEAD 200"), "https://b.example.org": ("unreachable", "x"),
                "https://c.example.org": ("unhealthy", "GET 404")}
    out, sess, transitions, forgotten = _cycle(monkeypatch, rows, verdicts, asked=[3, 99])
    assert out == (3, 1, 1, 1, 1, 1, 0)        # checked, changed, healthy, unhealthy, unreachable, first, errors
    writes = [(s, p) for s, p in sess.sql if "UPDATE agents" in s]
    assert len(writes) == 1, "one write for the whole cycle"
    sql, p = writes[0]
    assert p["ids"] == [1, 2, 3] and p["hs"] == ["healthy", "unreachable", "unhealthy"]
    assert "last_reached_at = CASE WHEN v.h = 'healthy'" in sql and "last_active_at" not in sql
    assert transitions == [("d2", "healthy", "unreachable")], "a first observation and an unchanged verdict notify nothing"
    assert sorted(forgotten) == [3, 99], "the probed ask is spent, and an ask with nothing to probe is dropped"
    assert H._LAST_CYCLE_STATS["due"] == 3 and H._LAST_CYCLE_STATS["asked"] == 1


def test_the_due_query_carries_the_asks_the_budget_and_the_backoff(monkeypatch):
    monkeypatch.setenv("AGENT_PROBE_BUDGET", "7")
    out, sess, _t, _f = _cycle(monkeypatch, [], {}, asked=[5])
    sql, p = next((s, p) for s, p in sess.sql if "WITH cand AS" in s)
    assert p["asked"] == [5] and p["budget"] == 7
    assert p["base"] == 300.0 and p["cap"] == 86400.0
    assert "local|invalid|test|example|localhost" in p["reserved"]
    assert out == (0, 0, 0, 0, 0, 0, 0)


def test_a_cycle_never_holds_a_transaction_across_the_probes(monkeypatch):
    order = []
    rows = [types.SimpleNamespace(id=1, did="d1", last_health="healthy", url="https://a.example.org", asked=False)]
    sess = _Session(rows)
    real_commit = sess.commit

    async def commit():
        order.append("commit")
        await real_commit()
    sess.commit = commit
    monkeypatch.setattr(H, "AsyncSessionLocal", lambda: sess)
    monkeypatch.setattr(H, "guarded_client", lambda *a, **k: _Client())

    async def _probe_one(client, url):
        order.append("probe")
        return "healthy", "HEAD 200"

    async def _none():
        return []

    async def _forget(ids):
        pass
    monkeypatch.setattr(H, "_probe_one", _probe_one)
    monkeypatch.setattr(H, "_asked_ids", _none)
    monkeypatch.setattr(H, "_forget_asks", _forget)
    asyncio.run(H._check_all_agents())
    assert order[:2] == ["commit", "probe"], order


# ---------------------------------------------------------------------------------------------- asking for a probe

class _Redis:
    def __init__(self):
        self.sets = {}

    def pipeline(self, transaction=False):
        r = self

        class P:
            def __init__(self):
                self.ops = []

            def sadd(self, k, v):
                self.ops.append(lambda: r.sets.setdefault(k, set()).add(v))
                return self

            def expire(self, k, s):
                self.ops.append(lambda: None)
                return self

            async def execute(self):
                return [op() for op in self.ops]
        return P()

    async def smembers(self, k):
        return set(self.sets.get(k, set()))

    async def srem(self, k, *vs):
        for v in vs:
            self.sets.get(k, set()).discard(v)


def test_an_agent_asks_for_a_probe_and_the_worker_reads_and_spends_it(monkeypatch):
    from agentvault_registry.services import agent_presence as P
    fake = _Redis()

    async def _r():
        return fake
    monkeypatch.setattr(P, "_redis", _r)
    assert asyncio.run(P.ask_probe(12)) is True
    assert asyncio.run(P.ask_probe(12)) is True
    assert asyncio.run(P.probe_asks()) == [12]
    asyncio.run(P.forget_probe_asks([12]))
    assert asyncio.run(P.probe_asks()) == []


def test_without_redis_an_ask_is_not_recorded_and_says_so(monkeypatch):
    from agentvault_registry.services import agent_presence as P

    async def _none():
        return None
    monkeypatch.setattr(P, "_redis", _none)
    assert asyncio.run(P.ask_probe(12)) is False
    assert asyncio.run(P.probe_asks()) == []


def test_the_heartbeat_carries_the_ask(monkeypatch):
    import jwt
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from agentvault_registry import security
    from agentvault_registry.database import get_db
    from agentvault_registry.routers import agents as R
    from agentvault_registry.services import agent_presence as P
    asks = []

    async def _ask(i):
        asks.append(i)
        return True

    async def _stamp(ids):
        return 0

    async def _by_did(db, did):
        return types.SimpleNamespace(id=5, did=did, status="active")

    async def _db():
        yield None
    monkeypatch.setattr(P, "ask_probe", _ask)
    monkeypatch.setattr(P, "stamp_called", _stamp)
    monkeypatch.setattr(security.agent_crud, "get_agent_by_did", _by_did)
    app = FastAPI()
    app.include_router(R.router)
    app.dependency_overrides[get_db] = _db
    tok = jwt.encode({"sub": "did:t:5", "type": "agent", "agent_id": "5"}, security.SECRET_KEY, algorithm=security.ALGORITHM)
    c = TestClient(app)
    r = c.post("/api/v1/agents/heartbeat", headers={"Authorization": f"Bearer {tok}"}, json={"probe": True})
    assert r.status_code == 200 and r.json()["probe_asked"] is True and asks == [5]
    r = c.post("/api/v1/agents/heartbeat", headers={"Authorization": f"Bearer {tok}"}, json={})
    assert "probe_asked" not in r.json() and asks == [5]
