"""V0681 80-LC: the console's tutorial execute runs a person's own sandbox session, the tutorial's steps only, and no credential
ever reaches the browser: a raw token is refused, a placeholder is put back on the server, every answer is lifted.
RED on V0680's cut: execute forwarded any path with whatever token the browser sent, and answered the sandbox's body whole.
    python3 -m pytest agentvault_registry/tests/test_tutorial_execute_80lc.py -q
"""
import asyncio
import json
import logging
import os
import subprocess
import sys
import types

import pytest

from agentvault_registry.routers import admin_tutorial as at
from agentvault_registry.routers import tutorial_sessions as tsr
from agentvault_registry.services import tutorial_session as ts
from agentvault_registry.core import api_test_proxy_key as pk

KEY = "k" * 48
JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiI3NzcifQ.c2lnbmF0dXJlLXZhbHVlLWhlcmU"


class FakeRedis:
    def __init__(self):
        self.d = {}

    async def get(self, k):
        return self.d.get(k)

    async def set(self, k, v, ex=None):
        self.d[k] = v

    async def delete(self, k):
        self.d.pop(k, None)

    async def incr(self, k):
        self.d[k] = int(self.d.get(k, 0)) + 1
        return self.d[k]

    async def expire(self, k, s):
        return True

    async def incrbyfloat(self, k, v):
        self.d[k] = float(self.d.get(k, 0)) + v
        return self.d[k]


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
def env(monkeypatch):
    redis = FakeRedis()

    async def _r():
        return redis
    monkeypatch.setattr(tsr, "_redis", _r)
    monkeypatch.setattr(at, "SANDBOX_URL", "http://sandbox-a:8000")
    monkeypatch.setattr(tsr, "SANDBOX_URL", "http://sandbox-a:8000")
    monkeypatch.setattr(pk, "configured_key", lambda: KEY)
    monkeypatch.setattr(pk, "proxy_headers", lambda: {"X-Internal-Key": KEY})
    monkeypatch.setattr(at.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(tsr.httpx, "AsyncClient", FakeClient)
    FakeClient.sent = []
    FakeClient.answer = (200, {})
    dev = types.SimpleNamespace(id=4242)
    return redis, dev


def _session(redis, dev, regs=("a",)):
    import time
    rec = ts.new_record({r: {"token": f"sandbox-session-token-{r}", "exp": int(time.time()) + 3600, "name": "Sandbox Alpha",
                             "public_url": "https://sandbox-a.example"} for r in regs})
    asyncio.run(ts.save(redis, dev.id, rec))


def _exec(dev, **body):
    return asyncio.run(at.execute_tutorial_call(request=body, developer=dev))


# ── the allowlist ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_allowlist_is_the_track_files_own():
    here = os.path.dirname(os.path.abspath(__file__))
    r = subprocess.run([sys.executable, "-I", os.path.join(here, "..", "scripts", "gen_tutorial_paths.py"), "--check"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.parametrize("method,path,reg,want", [
    ("POST", "/onboard/bootstrap/request-token", "a", "call"),
    ("GET", "/agents/by-did/did:theprotocol:x", "a", "call"),
    ("POST", "/teg/treasury/fund-agent", "a", "operator"),
    ("PUT", "/admin/disputes/17/ruling?ruling=IN_FAVOR_OF_COMPLAINANT", "a", "operator"),
    ("POST", "/agora/admin/listings/ABC123/approve", "a", "operator"),
    ("POST", "/auth/login", "a", None),                              # the console starts the session itself
    ("POST", "/admin/federation/peers/9/approve", "a", None),        # read only: changes the sandbox for everyone
    ("PUT", "/admin/jurisdiction-profile", "a", None),
    ("GET", "/admin/registry-card", "a", None),
    ("POST", "/teg/treasury/mint", "a", None),                       # never a step
    ("GET", "/agents/by-did/x/../../admin", "a", None),
])
def test_only_the_tutorials_own_steps_are_allowed(method, path, reg, want):
    assert at.allowed_step(method, path, reg) == want


def test_operator_acts_are_read_from_the_path():
    assert at.operator_act_for("/admin/disputes/17/ruling?ruling=DISMISSED", None) == ("dispute-ruling", {"dispute_id": "17", "ruling": "DISMISSED"})
    assert at.operator_act_for("/agora/admin/listings/ABC123/approve", None) == ("listing-approve", {"listing_ref": "ABC123"})
    assert at.operator_act_for("/teg/treasury/fund-agent", {"target_agent_did": "d", "amount": "5"})[0] == "fund-agent"


# ── execute ───────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_no_session_no_call(env):
    redis, dev = env
    with pytest.raises(at.HTTPException) as e:
        _exec(dev, method="POST", path="/onboard/bootstrap/request-token", auth_type="developer", auth_token="session:a")
    assert e.value.status_code == 409 and FakeClient.sent == []


def test_a_raw_credential_from_the_browser_is_refused(env):
    redis, dev = env
    _session(redis, dev)
    with pytest.raises(at.HTTPException) as e:
        _exec(dev, method="GET", path="/teg/balance", auth_type="agent", auth_token=JWT)
    assert e.value.status_code == 400 and FakeClient.sent == []


def test_a_call_outside_the_tracks_is_refused(env):
    redis, dev = env
    _session(redis, dev)
    with pytest.raises(at.HTTPException) as e:
        _exec(dev, method="POST", path="/teg/treasury/mint", auth_type="developer", auth_token="session:a", body={"amount": 1})
    assert e.value.status_code == 403 and FakeClient.sent == []


def test_the_session_token_is_put_in_on_the_server(env):
    redis, dev = env
    _session(redis, dev)
    _exec(dev, method="POST", path="/onboard/bootstrap/request-token", auth_type="developer", auth_token="session:a", body={})
    assert FakeClient.sent[-1]["headers"]["Authorization"] == "Bearer sandbox-session-token-a"
    assert FakeClient.sent[-1]["url"] == "http://sandbox-a:8000/api/v1/onboard/bootstrap/request-token"


def test_credentials_in_an_answer_are_held_and_a_placeholder_puts_them_back(env, caplog):
    redis, dev = env
    _session(redis, dev)
    FakeClient.answer = (201, {"agent_did": "did:theprotocol:new", "client_id": "cid-1", "client_secret": "s3cr3t-of-the-agent",
                               "nested": {"tokens": [{"access_token": JWT}]}})
    with caplog.at_level(logging.DEBUG):
        out = _exec(dev, method="POST", path="/onboard/create_agent", auth_type="bootstrap", auth_token=None, body={"name": "x"})
    shown = json.dumps(out)
    assert "s3cr3t-of-the-agent" not in shown and JWT not in shown
    assert out["response"]["agent_did"] == "did:theprotocol:new"
    held = out["response"]["client_secret"]
    assert ts.PLACEHOLDER_RE.fullmatch(held)
    assert "s3cr3t-of-the-agent" not in caplog.text and JWT not in caplog.text
    # the agent token step: the body carries the placeholder; the sandbox receives the secret
    FakeClient.answer = (200, {"access_token": JWT, "token_type": "bearer"})
    out2 = _exec(dev, method="POST", path="/auth/agent/token", auth_type="none", body={"username": "cid-1", "password": held})
    assert FakeClient.sent[-1]["data"]["password"] == "s3cr3t-of-the-agent"
    agent_token = out2["response"]["access_token"]
    assert ts.PLACEHOLDER_RE.fullmatch(agent_token) and JWT not in json.dumps(out2)
    # an agent step: the header carries the held token
    FakeClient.answer = (200, {"balance": "10"})
    _exec(dev, method="GET", path="/teg/balance", auth_type="agent", auth_token=agent_token)
    assert FakeClient.sent[-1]["headers"]["Authorization"] == f"Bearer {JWT}"


def test_a_placeholder_from_another_session_is_refused(env):
    redis, dev = env
    _session(redis, dev)
    with pytest.raises(at.HTTPException) as e:
        _exec(dev, method="GET", path="/teg/balance", auth_type="agent", auth_token="‹held for you #0123456789ab›")
    assert e.value.status_code == 409


def test_the_registry_b_steps_go_through_sandbox_a_relay(env):
    redis, dev = env
    _session(redis, dev, regs=("a", "b"))
    _exec(dev, method="POST", path="/onboard/bootstrap/request-token", auth_type="developer", auth_token="session:b", body={}, registry="b")
    assert FakeClient.sent[-1]["url"] == "http://sandbox-a:8000/api/v1/sandbox/b/api/v1/onboard/bootstrap/request-token"
    assert FakeClient.sent[-1]["headers"]["Authorization"] == "Bearer sandbox-session-token-b"


def test_an_operator_step_asks_the_sandbox_with_the_proxy_key_never_the_admin_path(env):
    redis, dev = env
    _session(redis, dev)
    _exec(dev, method="POST", path="/teg/treasury/fund-agent", auth_type="developer", auth_token="session:a",
          body={"target_agent_did": "did:theprotocol:mine", "amount": "100"})
    sent = FakeClient.sent[-1]
    assert sent["url"] == "http://sandbox-a:8000/api/v1/admin/tutorial/operator-act"
    assert sent["headers"] == {"X-Internal-Key": KEY}
    assert sent["json"]["act"] == "fund-agent" and sent["json"]["person"] == ts.person_ref(KEY, tsr._console(), dev.id)


def test_a_person_is_limited_per_minute(env, monkeypatch):
    redis, dev = env
    _session(redis, dev)
    monkeypatch.setattr(at, "EXECUTE_PER_MINUTE", 3)
    for _ in range(3):
        _exec(dev, method="GET", path="/teg/balance", auth_type="developer", auth_token="session:a")
    with pytest.raises(at.HTTPException) as e:
        _exec(dev, method="GET", path="/teg/balance", auth_type="developer", auth_token="session:a")
    assert e.value.status_code == 429


def test_a_sandbox_that_does_not_answer_says_so_and_names_no_address(env, monkeypatch):
    redis, dev = env
    _session(redis, dev)

    async def boom(self, method, url, **kw):
        raise RuntimeError(f"connect failed to {url} with token sandbox-session-token-a")
    monkeypatch.setattr(FakeClient, "_go", boom)
    out = _exec(dev, method="GET", path="/teg/balance", auth_type="developer", auth_token="session:a")
    assert out["error"] == "The sandbox did not answer" and "sandbox-a" not in json.dumps(out)


# ── the session ───────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_session_answer_names_the_sandboxes_and_never_a_token(env):
    redis, dev = env
    FakeClient.answer = (200, {"access_token": JWT, "expires_in": 3600, "registry_name": "Sandbox Alpha", "public_url": "https://sandbox-a.example"})
    out = asyncio.run(tsr.start_session(developer=dev))
    assert out["ready"] and JWT not in json.dumps(out)
    assert {s["registry"] for s in out["sandboxes"]} == {"a", "b"}
    assert all(x["json"]["person"] == ts.person_ref(KEY, tsr._console(), dev.id) for x in FakeClient.sent)
    assert ts.session_token(asyncio.run(ts.load(redis, dev.id)), "a")[0] == JWT


def test_sessions_are_limited_per_hour(env, monkeypatch):
    redis, dev = env
    monkeypatch.setattr(tsr, "SESSIONS_PER_HOUR", 2)
    FakeClient.answer = (200, {"access_token": JWT, "expires_in": 3600})
    asyncio.run(tsr.start_session(developer=dev))
    asyncio.run(tsr.start_session(developer=dev))
    with pytest.raises(tsr.HTTPException) as e:
        asyncio.run(tsr.start_session(developer=dev))
    assert e.value.status_code == 429
