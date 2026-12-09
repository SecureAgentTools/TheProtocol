"""Ready before payment (V0683 83-PB): create_a2a_router's ready hook and PaymentVerifier's durable store of used tokens.

The hook is asked after authentication and before the payment verifier: not ready answers 503 with Retry-After and the
registry is never asked about the token, so the caller is not charged for work the agent cannot take. Without a hook
the router's dependencies are the ones it always had. A store of used tokens keeps reject_reused_tokens across
restarts and across processes that share it.
"""
import asyncio
import sqlite3
from typing import Any, Dict

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from theprotocol.agent import BaseA2AAgent, NotReady, create_a2a_router
from theprotocol.agent.ready import ReadyThenPay
from theprotocol.payment import SqliteSeenTokens
from theprotocol.payment.verifier import PaymentVerifier, _verify_cache

AGENT = "did:theprotocol:00000000-0000-4000-8000-000000000000"
SEND = {"jsonrpc": "2.0", "id": 1, "method": "message/send",
        "params": {"message": {"role": "user", "parts": [{"text": "hi"}]}}}


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    _verify_cache.clear()
    for k in ("REGISTRY_URL", "AGENT_DID", "PAYMENT_REQUIRED", "SPIFFE_ENDPOINT_SOCKET", "ENABLE_MTLS"):
        monkeypatch.delenv(k, raising=False)
    yield
    _verify_cache.clear()


class _Agent(BaseA2AAgent):
    async def handle_task_send(self, task_id, message):
        return "t1"


def _verifier(asked, **kw):
    v = PaymentVerifier("https://registry.invalid", AGENT, **kw)

    async def fake_verify(url, token):
        asked.append(token)
        return {"valid": True, "token_id": f"id-{token}", "caller_did": "did:caller", "target_agent_did": AGENT,
                "amount": "5"}

    v._verify_with_registry = fake_verify
    return v


def _client(**kw) -> TestClient:
    app = FastAPI()
    app.include_router(create_a2a_router(_Agent(), **kw), prefix="/a2a")
    return TestClient(app)


PAID = {"X-Payment-Token": "apt_abc"}


# ── the hook ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_without_a_hook_the_routers_dependencies_are_the_ones_it_always_had(monkeypatch):
    monkeypatch.setenv("REGISTRY_URL", "https://registry.invalid")
    monkeypatch.setenv("AGENT_DID", AGENT)
    deps = [d.dependency for d in create_a2a_router(_Agent()).dependencies]
    assert [type(d).__name__ for d in deps] == ["PaymentVerifier"]
    r = _client().post("/a2a/", json=SEND)
    assert r.status_code == 402, r.text


def test_not_ready_answers_503_with_retry_after_and_the_registry_is_never_asked():
    asked = []
    r = _client(ready=lambda request: False, payment_verifier=_verifier(asked)).post("/a2a/", json=SEND, headers=PAID)
    assert r.status_code == 503, r.text
    assert r.headers["Retry-After"] == "5"
    assert "No payment was taken" in r.json()["detail"]
    assert asked == []


def test_a_hooks_reason_and_retry_after_reach_the_caller():
    asked = []
    hook = lambda request: NotReady("the machine is charging", 30)  # noqa: E731
    r = _client(ready=hook, payment_verifier=_verifier(asked)).post("/a2a/", json=SEND, headers=PAID)
    assert r.status_code == 503 and r.headers["Retry-After"] == "30"
    assert "the machine is charging" in r.json()["detail"] and asked == []


@pytest.mark.parametrize("given, want", [(0, "1"), (-5, "1"), (99999, "3600"), ("soon", "5")])
def test_retry_after_is_kept_between_one_second_and_an_hour(given, want):
    r = _client(ready=lambda request: NotReady("busy", given), payment_verifier=_verifier([])).post(
        "/a2a/", json=SEND, headers=PAID)
    assert r.status_code == 503 and r.headers["Retry-After"] == want


@pytest.mark.parametrize("answer", [None, "yes", 1, {"ready": True}])
def test_an_answer_that_is_not_true_false_or_not_ready_is_not_ready(answer):
    asked = []
    r = _client(ready=lambda request: answer, payment_verifier=_verifier(asked)).post("/a2a/", json=SEND, headers=PAID)
    assert r.status_code == 503 and asked == []


def test_a_hook_that_raises_is_not_ready_and_says_nothing_of_the_error():
    asked = []

    def hook(request):
        raise RuntimeError("controller at 10.0.0.7 timed out")

    r = _client(ready=hook, payment_verifier=_verifier(asked)).post("/a2a/", json=SEND, headers=PAID)
    assert r.status_code == 503 and asked == []
    assert "10.0.0.7" not in r.text and "RuntimeError" not in r.text


def test_ready_then_the_payment_is_checked_and_the_call_served():
    asked, calls = [], []

    async def hook(request):
        calls.append(request.url.path)
        return True

    c = _client(ready=hook, payment_verifier=_verifier(asked))
    assert c.post("/a2a/", json=SEND).status_code == 402         # ready, and no token: the payment check refuses
    r = c.post("/a2a/", json=SEND, headers=PAID)
    assert r.status_code == 200, r.text
    assert r.json()["result"]["id"] == "t1" and asked == ["apt_abc"] and len(calls) == 2


def test_the_environments_verifier_runs_behind_the_hook(monkeypatch):
    monkeypatch.setenv("REGISTRY_URL", "https://registry.invalid")
    monkeypatch.setenv("AGENT_DID", AGENT)
    router = create_a2a_router(_Agent(), ready=lambda request: True)
    deps = [d.dependency for d in router.dependencies]
    assert len(deps) == 1 and isinstance(deps[0], ReadyThenPay) and isinstance(deps[0].verifier, PaymentVerifier)
    assert _client(ready=lambda request: True).post("/a2a/", json=SEND).status_code == 402


def test_with_payment_switched_off_the_hook_still_decides(monkeypatch):
    monkeypatch.setenv("REGISTRY_URL", "https://registry.invalid")
    monkeypatch.setenv("AGENT_DID", AGENT)
    assert _client(ready=lambda request: False, payment_required=False).post("/a2a/", json=SEND).status_code == 503
    assert _client(ready=lambda request: True, payment_required=False).post("/a2a/", json=SEND).status_code == 200


def test_a_payment_the_authenticator_no_longer_asks_for_first_is_recorded_as_the_callers_identity():
    class _Req:
        def __init__(self):
            self.headers = dict(PAID)
            self.state = type("S", (), {})()
            self.state.mtls_auth = {"verified": False, "method": None, "agent_did": None, "spiffe_id": None}

    req = _Req()
    out = asyncio.run(ReadyThenPay(lambda r: True, _verifier([]))(req))
    assert out["verified"] is True
    assert req.state.mtls_auth["method"] == "payment" and req.state.mtls_auth["agent_did"] == "did:caller"


# ── the store of used tokens ─────────────────────────────────────────────────────────────────────────────────────────

def test_the_store_claims_a_key_once_across_instances_and_keeps_only_its_digest(tmp_path):
    f = tmp_path / "state" / "used.db"
    a = SqliteSeenTokens(f)
    assert a.claim("apt_secret_one") is True
    assert a.claim("apt_secret_one") is False
    b = SqliteSeenTokens(f)                                    # another process, or the same one after a restart
    assert b.claim("apt_secret_one") is False and b.claim("apt_secret_two") is True
    a.close(), b.close()
    assert b"apt_secret_one" not in f.read_bytes()


def test_the_store_forgets_a_key_after_keep_days(tmp_path):
    now = [1_000_000.0]
    s = SqliteSeenTokens(tmp_path / "used.db", keep_days=1, clock=lambda: now[0])
    assert s.claim("k1") is True
    now[0] += 86400 + 3600                                     # a day and an hour on: the next claim prunes
    assert s.claim("k2") is True
    assert s.seen("k1") is False and s.seen("k2") is True
    with pytest.raises(ValueError):
        SqliteSeenTokens(tmp_path / "x.db", keep_days=0)


def test_a_token_used_before_a_restart_is_refused_after_it(tmp_path):
    from fastapi import HTTPException

    class _Req:
        def __init__(self):
            self.headers = dict(PAID)
            self.state = type("S", (), {})()

    f = tmp_path / "used.db"
    first = _verifier([], reject_reused_tokens=True, seen_store=SqliteSeenTokens(f))
    assert asyncio.run(first(_Req()))["verified"] is True
    _verify_cache.clear()
    after = _verifier([], reject_reused_tokens=True, seen_store=SqliteSeenTokens(f))   # a fresh process
    with pytest.raises(HTTPException) as ei:
        asyncio.run(after(_Req()))
    assert ei.value.status_code == 402 and "already used" in ei.value.detail
    assert sqlite3.connect(str(f)).execute("SELECT count(*) FROM tp_payment_tokens_used").fetchone()[0] == 1


def test_a_store_that_cannot_answer_refuses_with_503_and_an_async_store_is_awaited():
    from fastapi import HTTPException

    class _Req:
        def __init__(self):
            self.headers = dict(PAID)
            self.state = type("S", (), {})()

    class Broken:
        def claim(self, key):
            raise sqlite3.OperationalError("disk I/O error")

    with pytest.raises(HTTPException) as ei:
        asyncio.run(_verifier([], reject_reused_tokens=True, seen_store=Broken())(_Req()))
    assert ei.value.status_code == 503 and ei.value.headers["Retry-After"] == "5"

    class Async:
        def __init__(self):
            self.keys = set()

        async def claim(self, key):
            fresh = key not in self.keys
            self.keys.add(key)
            return fresh

    v = _verifier([], reject_reused_tokens=True, seen_store=Async())
    assert asyncio.run(v(_Req()))["verified"] is True
    _verify_cache.clear()
    with pytest.raises(HTTPException) as ei:
        asyncio.run(v(_Req()))
    assert ei.value.status_code == 402
