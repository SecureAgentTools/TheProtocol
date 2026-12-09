"""V0681 80-DR (order gwo_48cdef497d08314fe79aefda): a sandbox-only stand-in that answers for the demo agents a registry's own cards name.

On Sandbox Gallery every demo agent's card names https://sandbox-g.theprotocol.cloud/api/v1/demo/<agent> as its endpoint and nothing answered
there (404): the health checker asks the declared address itself (HEAD, then GET), so the desk read the wallet UNHEALTHY, and an eval's call
scored 0. The route answers only where the registry states it is a sandbox (REGISTRY_ENVIRONMENT=sandbox), only for an agent whose own
active card names exactly that path, and it reads that card and nothing else. The card lookup's SQL runs on Postgres in the _db test.
RED before: the module did not exist, and every registry answered 404 there.
"""
from __future__ import annotations

import ast
import asyncio
import inspect

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agentvault_registry.database import get_db
from agentvault_registry.routers import demo_responder as dr
from agentvault_registry.services.eval_scoring import score_task

WALLET = "did:theprotocol:sandbox-g.theprotocol.cloud:aaaaaaaa-0000-4000-8000-00000000000a"
OTHER = "did:theprotocol:sandbox-g.theprotocol.cloud:bbbbbbbb-0000-4000-8000-00000000000b"
BASE = "https://sandbox-g.theprotocol.cloud/api/v1/demo/"
CARDS = [
    (WALLET, "Lantern Wallet (demo)", {"name": "Lantern Wallet (demo)", "url": BASE + "wallet", "supportedInterfaces": [{"url": BASE + "wallet"}]}),
    (OTHER, "A look-alike", {"name": "A look-alike", "url": BASE + "wallet2"}),
]


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _Session:
    """Answers the responder's one read with the candidate cards (the SQL's own filter is the _db test's), and counts any write."""

    def __init__(self, cards):
        self.cards, self.sql, self.writes = cards, [], 0

    async def execute(self, stmt, params=None):
        self.sql.append(" ".join(str(stmt).split()))
        return _Rows(self.cards)

    def add(self, *a, **k):
        self.writes += 1

    async def commit(self):
        self.writes += 1

    async def flush(self):
        self.writes += 1


@pytest.fixture
def make(monkeypatch):
    def _make(env, cards=CARDS):
        if env is None:
            monkeypatch.delenv("REGISTRY_ENVIRONMENT", raising=False)
        else:
            monkeypatch.setenv("REGISTRY_ENVIRONMENT", env)
        session = _Session(list(cards))
        app = FastAPI()
        app.include_router(dr.router, prefix="/api/v1")

        async def _db():
            yield session

        app.dependency_overrides[get_db] = _db
        return TestClient(app), session
    return _make


class _CheckerClient:
    """The health checker's own client call (client.fetch(method, url, max_redirects=...)), answered by the test app."""

    def __init__(self, tc):
        self.tc = tc

    async def fetch(self, method, url, max_redirects=0):
        return self.tc.request(method, url.replace("https://sandbox-g.theprotocol.cloud", ""))


def _checker_verdict(tc, url):
    from agentvault_registry.background_tasks.agent_health_checker import _probe_declared
    return asyncio.run(_probe_declared(_CheckerClient(tc), url))[0]


def test_off_a_sandbox_every_path_is_404_and_nothing_is_read(make):
    for env in (None, "production", "Sandbox", "staging"):
        tc, s = make(env)
        for method, path in (("GET", "wallet"), ("HEAD", "wallet"), ("GET", "wallet/health"), ("POST", "wallet")):
            r = tc.request(method, f"/api/v1/demo/{path}", json={"parts": [{"text": "hi"}]} if method == "POST" else None)
            assert r.status_code == 404, (env, method, path, r.status_code)
        assert s.sql == [], env
        assert _checker_verdict(tc, BASE + "wallet") == "unhealthy"


def test_on_a_sandbox_the_agent_reads_healthy_as_the_checker_asks(make):
    tc, _ = make("sandbox")
    assert tc.head("/api/v1/demo/wallet").status_code == 200
    body = tc.get("/api/v1/demo/wallet").json()
    assert body["status"] == "healthy" and body["did"] == WALLET and body["agent"] == "Lantern Wallet (demo)" and body["demo"] is True
    assert tc.get("/api/v1/demo/wallet/health").json()["status"] == "healthy"
    assert _checker_verdict(tc, BASE + "wallet") == "healthy"


def test_a_message_gets_the_same_reply_every_time(make):
    tc, _ = make("sandbox")
    ping = {"parts": [{"text": "eval ping"}]}
    first, second = tc.post("/api/v1/demo/wallet", json=ping), tc.post("/api/v1/demo/wallet", json=ping)
    assert first.status_code == 200 and first.text == second.text
    words = first.json()["parts"][0]["text"]
    assert "Lantern Wallet (demo)" in words and "eval ping" in words and "demonstration" in words
    assert tc.post("/api/v1/demo/wallet", json={"parts": [{"text": "another"}]}).json()["parts"][0]["text"] != words
    rpc = tc.post("/api/v1/demo/wallet", json={"jsonrpc": "2.0", "id": 7, "method": "message/send", "params": {"message": {"role": "user", **ping}}}).json()
    assert rpc["id"] == 7 and rpc["result"]["parts"][0]["text"] == words
    other = tc.post("/api/v1/demo/wallet", json={"jsonrpc": "2.0", "id": 8, "method": "tasks/get", "params": {}}).json()
    assert other["id"] == 8 and other["error"]["code"] == -32601


def test_an_eval_can_score_the_reply(make):
    tc, _ = make("sandbox")
    r = tc.post("/api/v1/demo/wallet", json={"parts": [{"text": "eval ping"}]})
    assert score_task("status_ok", None, status_code=r.status_code, body=r.text, latency_ms=5) == (1.0, True)
    assert score_task("contains", {"value": "Lantern Wallet (demo)"}, status_code=r.status_code, body=r.text, latency_ms=5) == (1.0, True)


def test_an_unknown_agent_is_404(make):
    tc, s = make("sandbox")
    for name in ("nobody", "walle", "wallet3"):
        assert tc.get(f"/api/v1/demo/{name}").status_code == 404, name
    assert tc.get("/api/v1/demo/wallet2").json()["did"] == OTHER      # the path a card names, exactly
    reads = len(s.sql)
    assert tc.get("/api/v1/demo/..hidden").status_code == 404           # not a name: refused before any read
    assert len(s.sql) == reads


def test_nothing_is_written_and_nothing_else_is_reached(make):
    tc, s = make("sandbox")
    tc.get("/api/v1/demo/wallet")
    tc.post("/api/v1/demo/wallet", json={"parts": [{"text": "pay me"}]})
    assert s.writes == 0 and s.sql and all(q.upper().startswith("SELECT") for q in s.sql)
    imported = {n.module or "" for n in ast.walk(ast.parse(inspect.getsource(dr))) if isinstance(n, ast.ImportFrom)}
    imported |= {a.name for n in ast.walk(ast.parse(inspect.getsource(dr))) if isinstance(n, ast.Import) for a in n.names}
    assert not [m for m in imported if any(w in m for w in ("teg", "escrow", "event_emitter", "httpx", "requests"))], imported


def test_the_route_is_mounted_public_and_out_of_the_reference():
    from agentvault_registry.core import auth_tiers
    from agentvault_registry.main import app
    ops = {(m, p): tier for m, p, tier in auth_tiers.operations(app)}
    # the walker lists GET, POST, PUT, PATCH and DELETE (core/auth_tiers._METHODS); HEAD is the client tests' to prove
    for m, p in (("GET", "/api/v1/demo/{agent}"), ("POST", "/api/v1/demo/{agent}"), ("GET", "/api/v1/demo/{agent}/health")):
        assert (m, p) in ops and ops[(m, p)] is None, (m, p)
    assert not [p for p in app.openapi()["paths"] if p.startswith("/api/v1/demo")]
