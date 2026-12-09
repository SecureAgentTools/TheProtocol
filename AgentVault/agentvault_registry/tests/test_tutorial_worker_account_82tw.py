"""V0682 82-TW: the Guild agreed-test track needs a worker that belongs to another developer (the Guild refuses an order that
would pay the poster's own developer), so a person's tutorial session gives the track a second sandbox account for the worker,
made on the server and held to the first one's rules: the tester proxy key, non-admin, verified, agents unlisted, a password
nobody holds, the same daily cap on new accounts, the same hourly session cap, the token kept on the console (the page holds a
marker, `session:a:worker`), and the worker's funding counted against the same person's caps.
RED on 3ccdaaf61: there was one account per person, so the poster and the worker were one developer and the bid was refused.
    python3 -m pytest agentvault_registry/tests/test_tutorial_worker_account_82tw.py -q
"""
import asyncio
import json
import re
import time
import types

import pytest

from agentvault_registry import security
from agentvault_registry.core import api_test_proxy_key as pk
from agentvault_registry.routers import admin_tutorial as at
from agentvault_registry.routers import tutorial_sessions as tsr
from agentvault_registry.services import tutorial_session as ts

KEY = "k" * 48
PERSON = ts.person_ref(KEY, "eu.example", 6)
JWT_MAIN = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiI3NzcifQ.bWFpbi1zZXNzaW9uLXRva2Vu"
JWT_WORKER = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiI3NzgifQ.d29ya2VyLXNlc3Npb24tdG9r"


# ── fakes (the shapes of test_tutorial_execute_80lc / test_tutorial_sandbox_side_80lc) ─────────────────────────────────────

class FakeRedis:
    def __init__(self):
        self.d = {}

    async def get(self, k):
        return self.d.get(k)

    async def set(self, k, v, ex=None, nx=False):
        if nx and k in self.d:
            return None
        self.d[k] = v
        return True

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
    answer = None        # a function of the request body, or a (status, body) pair

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def _go(self, method, url, **kw):
        FakeClient.sent.append({"method": method, "url": url, **kw})
        a = FakeClient.answer
        return Resp(*(a(kw.get("json") or {}) if callable(a) else a))

    async def get(self, url, **kw):
        return await self._go("GET", url, **kw)

    async def post(self, url, **kw):
        return await self._go("POST", url, **kw)

    async def request(self, method, url, **kw):
        return await self._go(method, url, **kw)


def sandbox_answers(body):
    """The sandbox's person-session: a token per account (the worker's differs, and its answer names the role it made),
    else an operator act's answer."""
    if body.get("act"):
        return 200, {"ok": True}
    return 200, {"access_token": JWT_WORKER if body.get("role") == "worker" else JWT_MAIN, "expires_in": 3600,
                 "registry_name": "Sandbox Alpha", "public_url": "https://sandbox-a.example",
                 **({"role": body["role"]} if body.get("role") else {})}


def older_sandbox_answers(body):
    """A sandbox from before the worker's account: it reads no role and answers 200 with the person's own account."""
    return 200, {"access_token": JWT_MAIN, "expires_in": 3600, "registry_name": "Sandbox Alpha",
                 "public_url": "https://sandbox-a.example"}


@pytest.fixture
def console(monkeypatch):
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
    FakeClient.answer = sandbox_answers
    return redis, types.SimpleNamespace(id=4242)


def _start(dev, role=None):
    return asyncio.run(tsr.start_session(developer=dev, role=role) if role else tsr.start_session(developer=dev))


def _exec(dev, **body):
    return asyncio.run(at.execute_tutorial_call(request=body, developer=dev))


# ── the console: the worker's session ─────────────────────────────────────────────────────────────────────────────────────

def test_the_worker_session_is_a_second_account_on_sandbox_a_and_its_token_stays_here(console):
    redis, dev = console
    _start(dev)
    FakeClient.sent = []
    out = _start(dev, "worker")
    asked = [x["json"] for x in FakeClient.sent]
    assert asked == [{"person": ts.person_ref(KEY, tsr._console(), dev.id), "console": tsr._console(), "registry": "a",
                      "role": "worker"}]
    assert FakeClient.sent[0]["headers"] == {"X-Internal-Key": KEY}
    assert out["roles"] == {"worker": {"ready": True}}
    assert {s["registry"] for s in out["sandboxes"]} == {"a", "b"}          # the worker's account is no third sandbox
    assert JWT_WORKER not in json.dumps(out) and JWT_MAIN not in json.dumps(out)
    rec = asyncio.run(ts.load(redis, dev.id))
    assert ts.session_token(rec, "a:worker")[0] == JWT_WORKER and ts.session_token(rec, "a")[0] == JWT_MAIN


def test_a_sandbox_that_ignores_the_role_is_refused_not_taken_for_the_workers_account(console):
    # A server that ignores a field still answers 200: without the role in the answer, the token is the person's own
    # account, and keeping it as the worker's would make poster and worker one developer again.
    redis, dev = console
    _start(dev)
    FakeClient.answer = older_sandbox_answers
    with pytest.raises(tsr.HTTPException) as e:
        _start(dev, "worker")
    assert e.value.status_code == 502 and "role" in e.value.detail
    rec = asyncio.run(ts.load(redis, dev.id))
    assert ts.session_token(rec, "a:worker")[0] is None and ts.session_token(rec, "a")[0] == JWT_MAIN
    assert asyncio.run(tsr.session_state(developer=dev))["roles"] == {}


def test_the_worker_session_needs_the_persons_own_session_first(console):
    with pytest.raises(tsr.HTTPException) as e:
        _start(console[1], "worker")
    assert e.value.status_code == 409 and FakeClient.sent == []


def test_a_role_the_tutorial_does_not_know_is_refused(console):
    _start(console[1])
    with pytest.raises(tsr.HTTPException) as e:
        _start(console[1], "admin")
    assert e.value.status_code == 400


def test_the_worker_session_counts_against_the_same_hourly_cap(console, monkeypatch):
    redis, dev = console
    monkeypatch.setattr(tsr, "SESSIONS_PER_HOUR", 2)
    _start(dev)
    _start(dev, "worker")
    with pytest.raises(tsr.HTTPException) as e:
        _start(dev, "worker")
    assert e.value.status_code == 429


def test_renewing_the_persons_session_keeps_the_workers_and_the_record_lives_as_long_as_the_persons(console):
    redis, dev = console
    _start(dev)
    _start(dev, "worker")
    rec = asyncio.run(ts.load(redis, dev.id))
    rec["sessions"]["a:worker"]["exp"] = int(time.time()) + 900      # the worker's session ends first
    asyncio.run(ts.save(redis, dev.id, rec))
    _start(dev)                                                       # the person's session renewed (60 minutes)
    rec = asyncio.run(ts.load(redis, dev.id))
    assert ts.session_token(rec, "a:worker")[0] == JWT_WORKER
    assert ts.record_ttl(rec) > 3000                                  # not cut to the worker's 15 minutes


def test_the_session_state_says_whether_the_workers_session_is_open(console):
    redis, dev = console
    _start(dev)
    assert asyncio.run(tsr.session_state(developer=dev))["roles"] == {}
    _start(dev, "worker")
    assert asyncio.run(tsr.session_state(developer=dev))["roles"] == {"worker": {"ready": True}}


# ── the console: execute on the worker's session ──────────────────────────────────────────────────────────────────────────

def test_a_step_on_the_workers_marker_runs_on_the_workers_account(console):
    redis, dev = console
    _start(dev)
    _start(dev, "worker")
    FakeClient.answer = (200, {"bootstrap_token": "x"})
    _exec(dev, method="POST", path="/onboard/bootstrap/request-token", auth_type="developer", auth_token="session:a:worker", body={})
    assert FakeClient.sent[-1]["headers"]["Authorization"] == f"Bearer {JWT_WORKER}"
    _exec(dev, method="POST", path="/onboard/bootstrap/request-token", auth_type="developer", auth_token="session:a", body={})
    assert FakeClient.sent[-1]["headers"]["Authorization"] == f"Bearer {JWT_MAIN}"


def test_the_workers_marker_without_the_workers_session_is_refused(console):
    redis, dev = console
    _start(dev)
    FakeClient.sent = []
    with pytest.raises(at.HTTPException) as e:
        _exec(dev, method="POST", path="/onboard/bootstrap/request-token", auth_type="developer", auth_token="session:a:worker", body={})
    assert e.value.status_code == 409 and FakeClient.sent == []


@pytest.mark.parametrize("marker", ["session:a:admin", "session:a:", "session:c:worker", "session:a:worker:x"])
def test_a_marker_that_is_not_one_is_refused(console, marker):
    redis, dev = console
    _start(dev)
    _start(dev, "worker")
    with pytest.raises(at.HTTPException) as e:
        _exec(dev, method="POST", path="/onboard/bootstrap/request-token", auth_type="developer", auth_token=marker, body={})
    assert e.value.status_code == 400


# ── the sandbox: the worker's account ─────────────────────────────────────────────────────────────────────────────────────

class Result:
    def __init__(self, v):
        self.v = v

    def scalar_one_or_none(self):
        return self.v

    def scalar_one(self):
        return self.v


class FakeDB:
    def __init__(self, answers):
        self.answers = list(answers)
        self.added = []

    async def execute(self, stmt):
        return Result(self.answers.pop(0) if self.answers else None)

    def add(self, obj):
        obj.id = 900 + len(self.added)
        obj.token_version = 0
        self.added.append(obj)

    async def commit(self):
        pass

    async def refresh(self, obj):
        pass


def req(key=KEY):
    return types.SimpleNamespace(headers={"X-Internal-Key": key} if key else {})


@pytest.fixture
def sandbox(monkeypatch):
    import agentvault_registry.background_tasks.agent_card_pullsync as pull
    monkeypatch.setattr(pull, "_is_sandbox_mode", lambda: True)
    monkeypatch.setattr(pk, "configured_key", lambda: KEY)
    monkeypatch.setattr(security, "hash_password", lambda p: "hashed")
    monkeypatch.setattr(tsr, "_card_facts", lambda: {"registry_name": "Sandbox Alpha", "public_url": "https://sandbox-a.example"})


def test_the_workers_account_is_another_developer_with_the_same_rules(sandbox):
    db = FakeDB([None, 0])           # no worker account yet; none made today
    out = asyncio.run(tsr.person_session(req(), {"person": PERSON, "role": "worker"}, db=db))
    dev = db.added[0]
    assert dev.email == ts.tutorial_email(PERSON, "worker") != ts.tutorial_email(PERSON)
    assert dev.is_admin is False and dev.is_verified is True and dev.agents_unlisted_by_default is True
    assert dev.hashed_password == "hashed"
    assert security.jwt.decode(out["access_token"], security.SECRET_KEY, algorithms=[security.ALGORITHM])["sub"] == str(dev.id)
    assert "password" not in out and "recovery_keys" not in out
    assert out["role"] == "worker"          # the answer names the account it made: a console refuses one without it


def test_the_persons_own_session_answer_names_no_role(sandbox):
    out = asyncio.run(tsr.person_session(req(), {"person": PERSON}, db=FakeDB([None, 0])))
    assert "role" not in out and out["access_token"]


def test_the_workers_account_counts_against_the_same_daily_cap(sandbox, monkeypatch):
    monkeypatch.setattr(tsr, "ACCOUNTS_PER_DAY", 5)
    with pytest.raises(tsr.HTTPException) as e:
        asyncio.run(tsr.person_session(req(), {"person": PERSON, "role": "worker"}, db=FakeDB([None, 5])))
    assert e.value.status_code == 429
    # the cap counts every tutorial account by the same LIKE pattern: the worker's address is one of them
    like = "tutorial-%@tutorial.invalid"
    assert re.fullmatch(like.replace(".", r"\.").replace("%", ".*"), ts.tutorial_email(PERSON, "worker"))


def test_the_workers_account_takes_the_proxy_key_and_holds_no_admin_flag(sandbox):
    with pytest.raises(tsr.HTTPException) as e:
        asyncio.run(tsr.person_session(req(None), {"person": PERSON, "role": "worker"}, db=FakeDB([])))
    assert e.value.status_code == 401
    flagged = types.SimpleNamespace(id=79, is_admin=True, token_version=0, __table__=types.SimpleNamespace(columns=[]))
    with pytest.raises(tsr.HTTPException) as e:
        asyncio.run(tsr.person_session(req(), {"person": PERSON, "role": "worker"}, db=FakeDB([flagged])))
    assert e.value.status_code == 409


def test_a_role_the_sandbox_does_not_know_is_refused(sandbox):
    with pytest.raises(tsr.HTTPException) as e:
        asyncio.run(tsr.person_session(req(), {"person": PERSON, "role": "admin"}, db=FakeDB([])))
    assert e.value.status_code == 400
    with pytest.raises(ValueError):
        ts.tutorial_email(PERSON, "admin")


def test_the_role_reaches_the_second_registry_too(sandbox, monkeypatch):
    seen = []

    async def relay(path, body):
        seen.append((path, body))
        return {"access_token": "t", "expires_in": 3600}
    monkeypatch.setattr(tsr, "_relay_b", relay)
    asyncio.run(tsr.person_session(req(), {"person": PERSON, "role": "worker", "registry": "b"}, db=FakeDB([])))
    assert seen and seen[0][1].get("role") == "worker"


# ── the sandbox: the worker's funding, under the person's caps ────────────────────────────────────────────────────────────

def _agent(did, owner):
    from agentvault_registry import models
    return models.Agent(did=did, creator_developer_id=owner)


@pytest.fixture
def acts(sandbox, monkeypatch):
    me = types.SimpleNamespace(id=77)
    redis = FakeRedis()

    async def _r():
        return redis

    async def _account(db, person, make):
        return me
    monkeypatch.setattr(tsr, "_redis", _r)
    monkeypatch.setattr(tsr, "_account", _account)
    called = []

    async def fund(db, request, actor_label, idempotency_key=None):
        called.append((request.target_agent_did, request.amount))
        return {"ok": True}
    import agentvault_registry.routers.teg_integration as tegi
    monkeypatch.setattr(tegi, "_fund_agent_from_treasury_internal", fund)
    return me, redis, called


def _fund_worker_agent(owner_id, worker, amount="500", ref="tutorial-gat-fund-worker"):
    did = "did:theprotocol:the-workers"
    body = {"person": PERSON, "act": "fund-agent", "args": {"target_agent_did": did, "amount": amount, "reference_id": ref}}
    # the real ownership check: the agent (made by owner_id), then the person's worker account, then the agent again
    return asyncio.run(tsr.operator_act(req(), body, db=FakeDB([_agent(did, owner_id), worker, _agent(did, owner_id)])))


def test_an_agent_of_the_workers_account_is_funded_and_counted_as_the_persons(acts):
    me, redis, called = acts
    worker = types.SimpleNamespace(id=78, email=ts.tutorial_email(PERSON, "worker"))
    assert _fund_worker_agent(78, worker) == {"ok": True}
    today = tsr.datetime.date.today().isoformat()
    assert called == [("did:theprotocol:the-workers", "500.0")]
    assert redis.d[f"tutorial:fund:{PERSON}:{today}"] == 500.0          # the person's day, not a second allowance


def test_control_an_agent_of_someone_else_is_still_refused(acts):
    me, redis, called = acts
    worker = types.SimpleNamespace(id=78, email=ts.tutorial_email(PERSON, "worker"))
    with pytest.raises(tsr.HTTPException) as e:
        _fund_worker_agent(99, worker)
    assert e.value.status_code == 403 and called == []
    with pytest.raises(tsr.HTTPException) as e:
        _fund_worker_agent(78, None)                                  # no worker account: an agent of 78 is not the person's
    assert e.value.status_code == 403 and called == []


def test_the_worker_and_the_person_share_one_daily_funding_cap(acts, monkeypatch):
    me, redis, called = acts
    monkeypatch.setattr(tsr, "FUND_CAP_PER_DAY", 800)
    poster = "did:theprotocol:the-posters"
    body = {"person": PERSON, "act": "fund-agent", "args": {"target_agent_did": poster, "amount": "500",
                                                            "reference_id": "tutorial-gat-fund-poster"}}
    asyncio.run(tsr.operator_act(req(), body, db=FakeDB([_agent(poster, me.id)])))     # the person's own account's agent
    worker = types.SimpleNamespace(id=78, email=ts.tutorial_email(PERSON, "worker"))
    with pytest.raises(tsr.HTTPException) as e:
        _fund_worker_agent(78, worker, amount="500")                                    # 500 + 500 > the person's 800
    assert e.value.status_code == 429 and "a day per person" in e.value.detail
    assert called == [(poster, "500.0")]
