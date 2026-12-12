"""V0683 83-TU: a tutorial step whose answer the page never received can be asked again without writing twice.

In the V0682 walk the browser dropped two requests the console had answered (the host's network changed under it), the
step said "Network Error", and running it again sent it to the sandbox again. A writing step now carries an
Idempotency-Key the console keeps the answer under (services/idempotency/cache), so the same key again answers from what
the first send got. RED on fe0bba062: execute takes no key, so every send under it reaches the sandbox.
    python3 -m pytest agentvault_registry/tests/test_tutorial_execute_kept_83tu.py -q
"""
import asyncio
import json
import time
import types

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agentvault_registry.background_tasks import leader
from agentvault_registry.core import api_test_proxy_key as pk
from agentvault_registry.routers import admin_tutorial as at
from agentvault_registry.routers import tutorial_sessions as tsr
from agentvault_registry.security import get_current_developer
from agentvault_registry.services import tutorial_session as ts
from agentvault_registry.services.idempotency import cache, durable


class Redis:
    """The commands the kept-attempt claim and the tutorial session send, with TTLs on a clock the test moves (`now`)."""

    def __init__(self):
        self.now = 1000.0
        self.data = {}

    def _alive(self, k):
        v = self.data.get(k)
        if v is None:
            return None
        val, exp = v
        if exp is not None and exp <= self.now:
            del self.data[k]
            return None
        return val

    async def get(self, k):
        return self._alive(k)

    async def set(self, k, v, nx=False, ex=None):
        if nx and self._alive(k) is not None:
            return None
        self.data[k] = (str(v), self.now + ex if ex else None)
        return True

    async def delete(self, *ks):
        for k in ks:
            self.data.pop(k, None)

    async def exists(self, k):
        return 1 if self._alive(k) is not None else 0

    async def ttl(self, k):
        return -2 if self._alive(k) is None else -1

    async def incr(self, k):
        n = int(self._alive(k) or 0) + 1
        self.data[k] = (str(n), None)
        return n

    async def expire(self, k, s):
        return True

    async def eval(self, script, numkeys, *args):
        assert script == cache._CLAIM_LUA and numkeys == 2
        k1, k2, claim, ttl, token, beat_ttl = args
        if self._alive(k1) is not None:
            return 0
        self.data[k1] = (claim, self.now + int(ttl))
        self.data[k2] = (token, self.now + int(beat_ttl))
        return 1


class Resp:
    def __init__(self, status, body):
        self.status_code, self._b = status, body
        self.text = json.dumps(body)

    def json(self):
        return self._b


class FakeClient:
    sent = []
    answer = (200, {})

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def _go(self, method, url, **kw):
        FakeClient.sent.append({"method": method, "url": url, **kw})
        return Resp(*FakeClient.answer)

    async def get(self, url, **kw):
        return await self._go("GET", url, **kw)

    async def delete(self, url, **kw):
        return await self._go("DELETE", url, **kw)

    async def post(self, url, **kw):
        return await self._go("POST", url, **kw)

    async def request(self, method, url, **kw):
        return await self._go(method, url, **kw)


@pytest.fixture
def kept(monkeypatch):
    r = Redis()

    async def _r():
        return r
    monkeypatch.setattr(tsr, "_redis", _r)
    monkeypatch.setattr(leader, "get_redis", _r)
    monkeypatch.setattr(at, "SANDBOX_URL", "http://sandbox-a:8000")
    monkeypatch.setattr(pk, "configured_key", lambda: "k" * 48)
    monkeypatch.setattr(pk, "proxy_headers", lambda: {})
    monkeypatch.setattr(at.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(durable, "enabled", lambda: False)
    monkeypatch.setattr(cache, "IDEMPOTENCY_INFLIGHT_WAIT_SECONDS", 0.05)
    monkeypatch.setattr(cache, "IDEMPOTENCY_INFLIGHT_POLL_SECONDS", 0.005)
    FakeClient.sent = []
    FakeClient.answer = (200, {})
    return r, types.SimpleNamespace(id=4242)


def _session(redis, dev):
    rec = ts.new_record({"a": {"token": "sandbox-session-token-a", "exp": int(time.time()) + 3600, "name": "Sandbox Alpha",
                               "public_url": "https://sandbox-a.example"}})
    asyncio.run(ts.save(redis, dev.id, rec))


WRITE = {"method": "POST", "path": "/onboard/bootstrap/request-token", "auth_type": "developer", "auth_token": "session:a", "body": {}}
READ = {"method": "GET", "path": "/teg/balance", "auth_type": "developer", "auth_token": "session:a"}


@pytest.fixture
def web(kept):
    """The route over HTTP, as the console sends to it: the key is a header."""
    _, dev = kept
    app = FastAPI()
    app.include_router(at.router, prefix="/api/v1")
    app.dependency_overrides[get_current_developer] = lambda: dev
    with TestClient(app) as client:
        yield client


def _post(web, req, key=None):
    return web.post("/api/v1/admin/tutorial/execute", json=req, headers={"Idempotency-Key": key} if key else {})


def _call(dev, req, key):
    return at.execute_tutorial_call(request=dict(req), developer=dev, idempotency_key=key)


def _run(coro):
    return asyncio.run(coro)


def test_the_same_key_again_answers_from_the_first_send_and_sends_nothing(kept, web):
    _session(*kept)
    FakeClient.answer = (201, {"bootstrap_ref": "first"})
    first = _post(web, WRITE, "k1")
    FakeClient.answer = (201, {"bootstrap_ref": "second"})
    again = _post(web, WRITE, "k1")
    assert len(FakeClient.sent) == 1
    assert again.json() == first.json() and again.json()["response"] == {"bootstrap_ref": "first"}
    assert again.headers.get(cache.REPLAYED_HEADER) == "true" and cache.REPLAYED_HEADER not in first.headers


def test_a_new_key_or_none_sends_again(kept, web):
    _session(*kept)
    for key in ("k1", "k2", None, None):
        assert _post(web, WRITE, key).status_code == 200
    assert len(FakeClient.sent) == 4


def test_a_read_is_never_kept(kept, web):
    _session(*kept)
    _post(web, READ, "k1")
    _post(web, READ, "k1")
    assert len(FakeClient.sent) == 2


def test_while_the_first_send_runs_the_same_key_says_so_and_sends_nothing(kept, monkeypatch):
    r, dev = kept
    _session(r, dev)

    async def go():
        release = asyncio.Event()
        original = FakeClient._go

        async def slow(self, method, url, **kw):
            await release.wait()
            return await original(self, method, url, **kw)
        monkeypatch.setattr(FakeClient, "_go", slow)
        first = asyncio.ensure_future(_call(dev, WRITE, "k1"))
        await asyncio.sleep(0.02)
        second = await asyncio.wait_for(_call(dev, WRITE, "k1"), 5)   # sent again, it would wait on the first
        release.set()
        return await first, second, await _call(dev, WRITE, "k1")

    first, second, third = _run(go())
    assert second["outcome"] == "unknown" and "no answer yet" in second["error"] and second["status_code"] == 0
    assert third == first
    assert len(FakeClient.sent) == 1


def test_a_send_cut_off_before_its_answer_is_never_sent_again(kept, monkeypatch):
    r, dev = kept
    _session(r, dev)

    async def go():
        original = FakeClient._go

        async def stuck(self, method, url, **kw):
            await original(self, method, url, **kw)
            await asyncio.sleep(3600)
        monkeypatch.setattr(FakeClient, "_go", stuck)
        first = asyncio.ensure_future(_call(dev, WRITE, "k1"))
        await asyncio.sleep(0.02)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        r.now += cache.IDEMPOTENCY_BEAT_TTL_SECONDS + 1   # the cancelled request's beat has stopped
        return await asyncio.wait_for(_call(dev, WRITE, "k1"), 5)     # sent again, it would hang as the first did

    again = _run(go())
    assert again["outcome"] == "unknown" and "may have run" in again["error"]
    assert len(FakeClient.sent) == 1


def test_a_sandbox_that_could_not_be_reached_gives_the_key_back(kept, web, monkeypatch):
    _session(*kept)
    original = FakeClient._go

    async def down(self, method, url, **kw):
        raise httpx.ConnectError("refused")
    monkeypatch.setattr(FakeClient, "_go", down)
    out = _post(web, WRITE, "k1").json()
    assert out["outcome"] == "not_sent" and "nothing was sent" in out["error"]
    monkeypatch.setattr(FakeClient, "_go", original)
    FakeClient.answer = (201, {"bootstrap_ref": "sent"})
    assert _post(web, WRITE, "k1").json()["response"] == {"bootstrap_ref": "sent"}


def test_a_write_the_sandbox_never_answered_says_it_may_have_run_and_stays_kept(kept, web, monkeypatch):
    _session(*kept)
    sends = []

    async def slow(self, method, url, **kw):
        sends.append(url)
        raise httpx.ReadTimeout("no answer")
    monkeypatch.setattr(FakeClient, "_go", slow)
    out = _post(web, WRITE, "k1").json()
    assert out["outcome"] == "unknown" and "may have run" in out["error"]
    assert _post(web, WRITE, "k1").json() == out
    assert len(sends) == 1


def test_a_refusal_before_sending_gives_the_key_back(kept, web):
    assert _post(web, WRITE, "k1").status_code == 409   # no sandbox session yet
    _session(*kept)
    assert _post(web, WRITE, "k1").status_code == 200
    assert len(FakeClient.sent) == 1


def test_the_same_key_for_another_request_is_refused(kept, web):
    _session(*kept)
    _post(web, WRITE, "k1")
    assert _post(web, {**WRITE, "body": {"other": 1}}, "k1").status_code == 422
    assert len(FakeClient.sent) == 1
