"""89-LH: what a payment that passed the gate takes stands before anything leaves, and goes back when nothing moved, on a real
Postgres.

Every door that asks the gate is run with a capability permit presented: a payment that goes through leaves the permit's debit
with the amount it was asked with, one the ledger provably refused gives it back, and one whose outcome nobody knows keeps it.
The day's limit counts what was committed, at once; a hand's payment is held to its wallet's limits; an order whose deposit is
on its way is ended by nobody outside.

Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://..., its name starting with test_).
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import types
from decimal import Decimal

import pytest

if not os.environ.get("FIRMS_TEST_DB"):
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402

from tests.test_spend_doors_v0669_db import (AUTHOR, BUYER, _accept, _agent, _contract, _contract_template, _count,  # noqa: E402,F401
                                            _workflow_template, money, world)
from tests.test_funds_hold_xreg_held_v0683 import RECEIVER, _Db, rail  # noqa: E402,F401  (rail: the two-phase rail, its ledger scripted)
from tests.test_idempotency_kept_attempt import FakeRedis  # noqa: E402
from tests.test_lost_answers_v0689 import DONE, PROVEN, _Ledger, _Store  # noqa: E402
from tests.test_spend_limits_89lh_db import PROVIDER, _policy, _spend, gate, venue  # noqa: E402,F401
from tests.test_stop_89lh_db import _balance, _do, _stop, authorize  # noqa: E402,F401

SPENT = "SELECT budget_spent FROM agent_capability_tokens WHERE id = 41"
USES = "SELECT uses FROM agent_capability_tokens WHERE id = 41"
STATE = "SELECT status FROM agent_capability_tokens WHERE id = 41"
ROWS = "SELECT count(*) FROM agent_spend_admitted"
DAY = "SELECT COALESCE(SUM(amount), 0) FROM agent_spend_admitted WHERE agent_did = 'did:theprotocol:buyer-0669'"


async def _permit_request(maker, budget=100, issuer=BUYER, parent=None, pid=41):
    """A permit with a budget, and a request that presented it, as security.read_presented_permit leaves it."""
    await _do(maker, "INSERT INTO agent_capability_tokens (id, token_hash, token_prefix, issuer_agent_did, depth, parent_token_id, caveats, "
                     "budget_total, budget_spent, uses, status, expires_at) VALUES (:i, :h, 'att_', :d, :dp, :p, CAST('{}' AS JSONB), :b, "
                     "0, 0, 'issued', now() + interval '1 day')", i=pid, h=f"h{pid}", d=issuer, dp=1 if parent else 0, p=parent, b=budget)
    cap = {"id": pid, "caveats": {}, "budget_remaining": Decimal(budget)}
    return types.SimpleNamespace(state=types.SimpleNamespace(ironkey_capability=cap), headers={})


async def _take(maker, amount, request, **kw):
    """The gate as a door calls it, committed; answers what was taken."""
    from agentvault_registry import security
    async with maker() as s:
        taken = await security.enforce_agent_spend(s, BUYER, Decimal(str(amount)), currency="AVT", counterparty_did=PROVIDER,
                                                   same_registry=True, request=request, **kw)
        await s.commit()
    return taken


async def _debit(maker):
    return Decimal(str(await _count(maker, SPENT)))


# --- the gate and the give-back ----------------------------------------------------------------------------------------------------

async def test_a_passing_payment_takes_the_permit_and_the_day_and_gives_both_back_once(gate):
    from agentvault_registry.services import spend_taken
    maker, redis = gate
    await _policy(maker, max_per_day=10, rate_per_hour=5)
    request = await _permit_request(maker)
    taken = await _take(maker, 4, request)
    assert (await _debit(maker), await _count(maker, USES), await _count(maker, DAY), redis.counted()) == (4, 1, 4, 1)
    again = spend_taken.Taken(permit=taken.permit, day=list(taken.day), windows=list(taken.windows))
    await spend_taken.give_back(taken)
    assert (await _debit(maker), await _count(maker, USES), await _count(maker, ROWS), redis.counted()) == (0, 0, 0, 0)
    assert not taken, "what was given back is gone from it"
    await spend_taken.give_back(taken)
    assert (await _debit(maker), redis.counted()) == (0, 0)
    assert again


async def test_a_permit_that_read_exhausted_reads_live_again_unless_it_was_revoked(gate):
    from agentvault_registry.services import spend_taken
    maker, _ = gate
    request = await _permit_request(maker, budget=4)
    taken = await _take(maker, 4, request)
    assert await _count(maker, STATE) == "exhausted"
    await spend_taken.give_back(taken)
    assert await _count(maker, STATE) == "active"
    taken = await _take(maker, 4, request)
    await _do(maker, "UPDATE agent_capability_tokens SET status = 'revoked', revoked_at = now() WHERE id = 41")
    await spend_taken.give_back(taken)
    assert (await _count(maker, STATE), await _debit(maker)) == ("revoked", 0)


async def test_the_day_counts_at_once_and_two_at_once_cannot_take_the_last(gate, monkeypatch):
    from agentvault_registry.services import spend_taken
    maker, _ = gate
    await _policy(maker, max_per_day=10)
    real = spend_taken.day_used

    async def slowly(db, did):
        used = await real(db, did)
        await asyncio.sleep(0.4)      # both have read the day before either writes, unless the second is made to wait
        return used
    monkeypatch.setattr(spend_taken, "day_used", slowly)
    both = await asyncio.gather(_spend(maker, 6), _spend(maker, 6))
    assert sorted(x is None for x in both) == [False, True], both
    assert "per_day_cap_exceeded" in next(x for x in both if x)
    assert await _spend(maker, 4) is None, "the four that are left"
    assert "per_day_cap_exceeded" in await _spend(maker, 1)
    assert await _count(maker, DAY) == 10


async def test_a_give_back_after_the_hour_has_turned_returns_the_hour_that_was_counted(gate, monkeypatch):
    from agentvault_registry import agent_authz
    from agentvault_registry.services import spend_taken
    maker, redis = gate
    hour = {"now": "2026122610"}
    monkeypatch.setattr(agent_authz, "hour_bucket", lambda: hour["now"])
    await _policy(maker, rate_per_hour=2)
    counted = f"ironkey:spendrate:pol:{BUYER}:2026122610"
    taken = await _take(maker, 1, None)
    assert redis.n == {counted: 1}
    hour["now"] = "2026122611"
    await spend_taken.give_back(taken)
    assert redis.n == {counted: 0}, redis.n            # that hour, and no other
    taken = await _take(maker, 1, None)
    redis.n.clear()                                     # the window ran out before the send ended
    await spend_taken.give_back(taken)
    assert redis.n == {}, redis.n                       # nothing is owed, and no key without an end is made


async def test_a_refused_payment_takes_nothing_of_the_permit_or_the_day(gate):
    maker, redis = gate
    await _policy(maker, max_per_day=3, rate_per_hour=5)
    request = await _permit_request(maker)
    assert "per_day_cap_exceeded" in await _spend(maker, 4, request=request)
    assert (await _debit(maker), await _count(maker, ROWS), redis.counted()) == (0, 0, 0)


async def test_a_repeat_takes_nothing(gate):
    maker, redis = gate
    await _policy(maker, max_per_day=10, rate_per_hour=1)
    request = await _permit_request(maker, budget=4)
    await _take(maker, 4, request)
    assert await _take(maker, 4, request, approval_used=True) is None
    assert (await _debit(maker), await _count(maker, USES), await _count(maker, ROWS), redis.counted()) == (4, 1, 1, 1)


async def test_a_hands_payment_is_held_to_its_wallets_limits_and_counts_in_both_days(gate, monkeypatch):
    from agentvault_registry.services import spawn_anchor

    async def wallet(db, agent, request, record=True):
        assert record is False, "asking who pays writes nothing"
        return agent, AUTHOR
    monkeypatch.setattr(spawn_anchor, "resolve_spend_purse_agent", wallet)
    maker, _ = gate
    await _policy(maker, max_per_day=100)
    await _policy(maker, did=AUTHOR, max_per_tx=5, max_per_day=8)
    request = types.SimpleNamespace(state=types.SimpleNamespace(), headers={})
    refused = await _spend(maker, 6, request=request)
    assert refused.startswith(f"This agent spends from {AUTHOR}") and "per_tx_cap_exceeded" in refused, refused
    assert await _spend(maker, 5, request=request) is None
    assert await _count(maker, ROWS) == 2, "the hand's day and the wallet's"
    assert "per_day_cap_exceeded" in await _spend(maker, 4, request=request)
    await _policy(maker, did=AUTHOR, require_approval_above=2)
    assert "denied_above_approval_threshold" in await _spend(maker, 3, request=request)


# --- the transfer doors ------------------------------------------------------------------------------------------------------------

class _Answer:
    def __init__(self, status, body=None):
        self.status_code, self._body, self.text, self.headers = status, body or {}, str(body or ""), {}

    def json(self):
        return self._body


@pytest.fixture()
def ledger(monkeypatch, gate):
    """The TEG replaced by one outcome per call: a status code, or an exception; the transfer routes run with no limiter."""
    from agentvault_registry.middleware.rate_limiter import shared_limiter
    from agentvault_registry.routers import teg_integration as ti
    outcome = {"next": 200}

    async def token(*a, **k):
        return "t"

    async def nothing(*a, **k):
        return None

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, **kw):
            if url.endswith("/token/transfer/outcome"):
                return _Answer(404, {"detail": "Not Found"})       # a ledger that books no ids of the caller's
            what = outcome["next"]
            if isinstance(what, Exception):
                raise what
            body = kw.get("json") or {}
            if what != 200:
                return _Answer(what, {"detail": "refused by the ledger"})
            return _Answer(200, {"transaction_id": "tx", "status": "completed", "sender_agent_id": BUYER,
                                 "receiver_agent_id": PROVIDER, "system_receiver_id": "treasury", "amount": str(body.get("amount", "4")),
                                 "fee_amount": "0", "purpose": "a fee", "new_sender_balance": "1", "timestamp": "2026-12-26T00:00:00Z"})

        async def get(self, url, **kw):
            return _Answer(404)
    monkeypatch.setattr(shared_limiter, "enabled", False)
    monkeypatch.setattr(ti, "get_teg_token_for_agent", token)
    monkeypatch.setattr(ti, "_get_teg_client", lambda: _Client())
    monkeypatch.setattr(ti.httpx, "AsyncClient", lambda *a, **k: _Client())
    monkeypatch.setattr(ti, "_emit_transfer_events", nothing)
    monkeypatch.setattr(ti, "TEG_BULK_PROXY_ENABLED", False, raising=False)
    monkeypatch.delenv("TEG_BULK_PROXY_BACKEND", raising=False)
    monkeypatch.delenv("TEG_BULK_PROXY", raising=False)
    maker, _ = gate
    return maker, outcome, ti


async def _local_transfer(maker, ti, request):
    async with maker() as s:
        return await ti.transfer_teg_tokens(ti.TEGTransferRequest(receiver_agent_id=PROVIDER, amount="4"), request,
                                            await _agent(maker, BUYER), s, None, None)


async def _system_transfer(maker, ti, request):
    async with maker() as s:
        return await ti.transfer_teg_to_system(ti.TEGSystemTransferRequest(amount="4"), request, await _agent(maker, BUYER), s)


@pytest.mark.parametrize("door", [_local_transfer, _system_transfer], ids=["transfer", "system payment"])
@pytest.mark.parametrize("answer,left", [(200, 4), (400, 0), (httpx.ConnectError("no"), 0), (httpx.ReadTimeout("late"), 4),
                                         (500, 4)],
                         ids=["went through", "refused", "never reached", "no answer", "ledger error"])
async def test_a_transfer_keeps_or_gives_back_what_the_gate_took_by_how_it_ended(ledger, door, answer, left):
    maker, outcome, ti = ledger
    request = await _permit_request(maker)
    outcome["next"] = answer
    if answer == 200:
        await door(maker, ti, request)
    else:
        with pytest.raises(HTTPException):
            await door(maker, ti, request)
    assert await _debit(maker) == left


async def test_a_commit_that_fails_gives_nothing_back(ledger):
    """Its debit was never written: an earlier payment's stays as it is."""
    maker, _, ti = ledger
    request = await _permit_request(maker)
    await _local_transfer(maker, ti, request)
    assert await _debit(maker) == 4
    async with maker() as s:
        async def broken():
            await s.rollback()
            raise RuntimeError("the commit failed")
        s.commit = broken
        with pytest.raises((RuntimeError, HTTPException)):
            await ti.transfer_teg_tokens(ti.TEGTransferRequest(receiver_agent_id=PROVIDER, amount="4"), request,
                                         await _agent(maker, BUYER), s, None, None)
    assert await _debit(maker) == 4


def _wallet_is_the_authors(monkeypatch, maker):
    """The paying agent is a hand: its payments come out of the author's wallet."""
    from agentvault_registry.services import spawn_anchor

    async def wallet(db, agent, request, record=True):
        return await _agent(maker, AUTHOR), AUTHOR
    monkeypatch.setattr(spawn_anchor, "resolve_spend_purse_agent", wallet)


async def test_a_hands_transfer_is_refused_by_its_wallets_limit_and_takes_nothing(ledger, monkeypatch):
    maker, _, ti = ledger
    _wallet_is_the_authors(monkeypatch, maker)
    await _policy(maker, did=AUTHOR, max_per_tx=3)
    request = await _permit_request(maker)
    with pytest.raises(HTTPException) as e:
        await _local_transfer(maker, ti, request)
    assert e.value.status_code == 403 and f"This agent spends from {AUTHOR}" in e.value.detail, e.value.detail
    assert await _debit(maker) == 0


def _keyed_store(monkeypatch):
    from agentvault_registry.background_tasks import leader
    store = _Store()

    async def get():
        return store
    monkeypatch.setattr(leader, "get_redis", get)
    monkeypatch.setenv("IDEMPOTENCY_DURABLE", "off")


def _marked(request, key):
    """The request as this registry's own settlement of an earlier commitment sends it."""
    from agentvault_registry.services import regulated_transfers as rt
    body, headers = rt.settlement_request({"settles": "a promise"}, key)
    assert rt.MARKER_HEADER in headers

    async def read():
        return body
    request.headers, request.body = headers, read
    return request


async def test_this_registrys_own_settlement_takes_nothing_a_second_time(ledger, monkeypatch):
    maker, _, ti = ledger
    monkeypatch.setenv("API_KEY_SECRET", "0123456789abcdef0123456789abcdef")
    _keyed_store(monkeypatch)
    await _policy(maker, max_per_tx=1)          # a new payment of 4 would be refused
    request = _marked(await _permit_request(maker), "press-settle-1")
    async with maker() as s:
        out = await ti.transfer_teg_tokens(ti.TEGTransferRequest(receiver_agent_id=PROVIDER, amount="4"), request,
                                           await _agent(maker, BUYER), s, "press-settle-1", None)
    assert out.status == "completed" and await _debit(maker) == 0
    with pytest.raises(HTTPException) as e:                                          # the same request without the marker
        await _local_transfer(maker, ti, await _permit_request(maker, pid=42))
    assert "per_tx_cap_exceeded" in e.value.detail, e.value.detail


# --- the swap (the transfer to another registry) -----------------------------------------------------------------------------------

@pytest.fixture()
def swap(rail, gate, monkeypatch):  # noqa: F811
    """The route as it is: the two-phase rail with its ledger scripted, the gate on the real database in a session of its own."""
    from agentvault_registry import security
    from agentvault_registry.middleware.rate_limiter import shared_limiter
    from agentvault_registry.routers import teg_integration as ti
    from agentvault_registry.services import spawn_anchor
    maker, _ = gate
    monkeypatch.setattr(shared_limiter, "enabled", False)

    async def real_gate(_db, did, amount, **kw):
        async with maker() as s:
            taken = await security.enforce_agent_spend(s, did, amount, **kw)
            await s.commit()
        return taken
    monkeypatch.setattr(ti, "enforce_agent_spend", real_gate)
    scripted = spawn_anchor.resolve_spend_purse_agent      # the rail's answer; the gate asks it too, without writing the spawn row

    async def purse(db, agent, request, record=True):
        return await scripted(db, agent, request)
    monkeypatch.setattr(spawn_anchor, "resolve_spend_purse_agent", purse)

    async def short(delay, *a, **k):      # the rail's backoff is skipped; the heartbeat of a key waits, so that the send goes on
        await asyncio.tasks.sleep(delay if delay >= 1 else 0)
    monkeypatch.setattr(asyncio, "sleep", short)

    async def run(script, request, key=None):
        teg = _Ledger(script)
        monkeypatch.setattr(ti.httpx, "AsyncClient", teg)
        out = await ti.cross_registry_transfer(ti.CrossRegistryTransferRequest(receiver_did=RECEIVER, amount="4"), request, "2pc",
                                               await _agent(maker, BUYER), _Db(), key, None)
        return out, teg
    return maker, run


@pytest.mark.parametrize("script,left", [
    ([DONE], 4), ([(400, {"detail": PROVEN["PREPARE_FAILED"]})], 0),
    ([(httpx.ReadTimeout("late"), None), (httpx.ReadTimeout("late"), None)], 4)], ids=["went through", "refused", "no answer"])
async def test_a_swap_keeps_or_gives_back_what_the_gate_took_by_how_it_ended(swap, script, left):
    maker, run = swap
    request = await _permit_request(maker)
    try:
        await run(script, request)
    except HTTPException:
        pass
    assert await _debit(maker) == left


async def test_a_swaps_commit_that_fails_gives_nothing_back(swap, monkeypatch):
    maker, run = swap
    request = await _permit_request(maker)

    async def broken(self):
        raise RuntimeError("the commit failed")
    monkeypatch.setattr(_Db, "commit", broken)
    with pytest.raises((RuntimeError, HTTPException)):
        await run([DONE], request)
    assert await _debit(maker) == 4      # the gate committed in a session of its own here: a give-back would show


async def test_a_swaps_own_settlement_takes_nothing_a_second_time(swap, monkeypatch):
    maker, run = swap
    monkeypatch.setenv("API_KEY_SECRET", "0123456789abcdef0123456789abcdef")
    _keyed_store(monkeypatch)
    await _policy(maker, max_per_tx=1)
    request = _marked(await _permit_request(maker), "press-settle-2")
    out, teg = await run([DONE], request, key="press-settle-2")
    assert teg.posts and await _debit(maker) == 0


async def test_a_swap_counts_into_the_day_at_once(swap):
    """Both sends on one request, as a batch does it: the refused second one gives nothing back."""
    maker, run = swap
    await _policy(maker, max_per_day=5)
    request = await _permit_request(maker)
    await run([DONE], request)
    with pytest.raises(HTTPException) as e:
        await run([DONE], request)
    assert "per_day_cap_exceeded" in e.value.detail and await _count(maker, DAY) == 4, e.value.detail


# --- A2A ---------------------------------------------------------------------------------------------------------------------------

def _a2a_request(permit):
    return types.SimpleNamespace(headers={"x-a2a-rail": "buy"}, url=types.SimpleNamespace(path="/x", scheme="https", netloc="r"),
                                 base_url="https://r/", state=permit.state)


@pytest.fixture()
def a2a(authorize, gate, monkeypatch):  # noqa: F811
    """authorize through the route's function, with the REAL spend gate (the other gates answer yes, the payee is local)."""
    from agentvault_registry import security
    from agentvault_registry.routers import a2a_payment as ap
    maker, _, _ = authorize
    monkeypatch.setattr(ap, "enforce_agent_spend", security.enforce_agent_spend)

    async def run(request):
        async with maker() as s:
            return await ap.authorize_payment(ap.AuthorizeRequest(target_agent_did=PROVIDER, amount="4"), _a2a_request(request),
                                              await _agent(maker, BUYER), s, None, None)
    return maker, run


async def test_an_authorization_commits_what_it_took_with_its_token_or_nothing(a2a):
    maker, run = a2a
    await _balance(maker, 6)
    request = await _permit_request(maker)
    out = await run(request)
    assert await _debit(maker) == 4
    assert await _count(maker, f"SELECT purse_did FROM a2a_payment_authorizations WHERE id = '{out.token_id}'") == BUYER
    with pytest.raises(HTTPException) as e:          # what is left does not cover a second one
        await run(request)
    assert e.value.status_code == 402 and await _debit(maker) == 4, e.value.detail


@pytest.mark.parametrize("ended", ["used up", "parent revoked"])
async def test_a_payer_settles_though_the_permit_it_authorized_under_has_ended(a2a, monkeypatch, ended):
    """A permit that the authorization used up, or whose parent has ended since, would leave delivered work unpaid. Through the
    app, so that whatever the route's sign-in depends on runs."""
    from fastapi import FastAPI
    from agentvault_registry import security
    from agentvault_registry.routers import a2a_payment as ap
    from agentvault_registry.services import funds_hold
    maker, run = a2a
    await _balance(maker, 100)
    await _permit_request(maker, pid=40)
    out = await run(await _permit_request(maker, pid=41, parent=40))
    presented = "att_the_authorizations_permit"
    await _do(maker, "UPDATE agent_capability_tokens SET token_hash = :h WHERE id = 41", h=hashlib.sha256(presented.encode()).hexdigest())
    if ended == "used up":
        await _do(maker, "UPDATE agent_capability_tokens SET status = 'exhausted', budget_spent = budget_total WHERE id = 41")
    else:
        await _do(maker, "UPDATE agent_capability_tokens SET status = 'revoked', revoked_at = now() WHERE id = 40")
    sent = []

    async def recorded(**kw):
        sent.append(kw["auth_id"])

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(ap, "_process_settlement_async", recorded)
    monkeypatch.setattr(funds_hold, "payout_gate", nothing)
    for module, name in ((ap._rb, "gate"), (ap._ep, "gate"), (ap._xr, "admit"), (ap._xr, "promise")):
        monkeypatch.setattr(module, name, nothing)
    buyer = await _agent(maker, BUYER)

    async def session():
        async with maker() as s:
            yield s
    app = FastAPI()
    app.include_router(ap.router)
    app.dependency_overrides[security.get_current_agent] = lambda: buyer
    app.dependency_overrides[security.verify_agent_token] = lambda: {"sub": BUYER}
    app.dependency_overrides[ap.get_db] = session
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://registry.test") as client:
        r = await client.post("/api/v1/a2a-payment/settle", json={"token": out.token},
                              headers={"Authorization": "Bearer t", "X-Capability-Token": presented})
    await asyncio.sleep(0.1)
    assert r.status_code == 200, r.text
    assert len(sent) == 1, sent


async def test_a_hands_authorization_is_refused_by_its_wallets_limit(a2a, monkeypatch):
    maker, run = a2a
    _wallet_is_the_authors(monkeypatch, maker)
    await _policy(maker, did=AUTHOR, max_per_tx=3)
    await _balance(maker, 100, did=AUTHOR)
    request = await _permit_request(maker)
    with pytest.raises(HTTPException) as e:
        await run(request)
    assert "per_tx_cap_exceeded" in e.value.detail and await _debit(maker) == 0, e.value.detail


def test_settling_asks_the_sign_in_and_reads_no_permit():
    """A permit that the authorization used up, or whose parent has ended since, would leave delivered work unpaid."""
    import inspect
    from agentvault_registry import security
    from agentvault_registry.routers import a2a_payment as ap
    assert inspect.signature(ap.settle_payment).parameters["current_agent"].default.dependency is security.get_current_agent


@pytest.mark.parametrize("answer,dispatched,left", [
    (HTTPException(400, "insufficient balance"), True, 0), (HTTPException(503, "no funds moved"), False, 0),
    (HTTPException(504, "no answer"), True, 4), (RuntimeError("broke"), True, 4), (RuntimeError("broke"), False, 0),
    ("came back", True, 0), ("sent", True, 4)])
async def test_the_attempts_helper_gives_back_only_on_proof(gate, answer, dispatched, left):
    from agentvault_registry.services import spend_taken
    maker, _ = gate
    request = await _permit_request(maker)
    taken = await _take(maker, 4, request)
    attempt = types.SimpleNamespace(dispatched=dispatched)

    async def run():
        spend_taken.keep(request, taken)      # as the door does, once the gate passed
        if isinstance(answer, BaseException):
            raise answer
        return answer
    call = spend_taken.run_giving_back(attempt, request, run, moved_nothing=lambda code, detail: code < 500,
                                       answer_moved_nothing=lambda a: a == "came back")
    if isinstance(answer, BaseException):
        with pytest.raises(type(answer)):
            await call
    else:
        assert await call == answer
    assert await _debit(maker) == left


async def test_an_earlier_payments_take_on_the_same_request_stays_when_the_next_one_is_refused(gate):
    """A batch sends every item on one request: the second item's refusal is no proof about the first."""
    from agentvault_registry.services import spend_taken
    maker, _ = gate
    request = await _permit_request(maker)
    spend_taken.keep(request, await _take(maker, 4, request))

    async def run():
        raise HTTPException(403, "refused before anything was taken")
    with pytest.raises(HTTPException):
        await spend_taken.run_giving_back(types.SimpleNamespace(dispatched=False), request, run, moved_nothing=lambda c, d: True)
    assert await _debit(maker) == 4


def _the_real_move():
    from agentvault_registry.services import exchange_service
    return exchange_service.ExchangeMover.move


REAL_MOVE = _the_real_move()      # the venue fixture replaces it


# --- the market --------------------------------------------------------------------------------------------------------------------

def _mover(monkeypatch, svc, outcome):
    async def move(self, *a, **k):
        if outcome["next"] == "unreached":
            raise svc.MoverError(502, "exchange mover unreachable: ConnectError") from httpx.ConnectError("no")
        if outcome["next"] == "refused":       # the ledger's refusal for the balance, which it gives after its lookup
            raise svc.MoverError(400, "exchange mover 400: insufficient", refused="insufficient", nothing_under_key=True)
        if outcome["next"] == "lost":
            raise svc.MoverError(502, "exchange mover timeout: ReadTimeout") from httpx.ReadTimeout("late")
        return {"status": "ok", "transaction_id": "t"}
    monkeypatch.setattr(svc.ExchangeMover, "move", move)


def _admit(maker_session, request):
    async def admit(amount, *_):
        from agentvault_registry import security
        return await security.enforce_agent_spend(maker_session, BUYER, amount, currency="AVT", counterparty_did=security.NO_COUNTERPARTY,
                                                  same_registry=True, request=request)
    return admit


async def _order_status(maker):
    return await _count(maker, "SELECT status FROM exchange_orders ORDER BY created_at DESC LIMIT 1")


@pytest.mark.parametrize("answer,left,order", [("ok", 4, "open"), ("refused", 0, "rejected"), ("lost", 4, "funding")])
async def test_a_buy_order_keeps_or_gives_back_by_how_its_deposit_ended(venue, monkeypatch, answer, left, order):
    maker, _, svc = venue
    outcome = {"next": answer}
    _mover(monkeypatch, svc, outcome)
    request = await _permit_request(maker)
    async with maker() as s:
        try:
            placed = await svc.place_order(s, BUYER, "lst-1", "buy", "limit", 2, price=Decimal("2"), admit=_admit(s, request))
        except svc.ExchangeError:
            placed = None
    assert await _debit(maker) == left and await _order_status(maker) == order
    if answer == "lost":
        assert placed.note == svc.DEPOSIT_IN_FLIGHT


@pytest.mark.parametrize("answer,left,state", [("ok", 4, "allocated"), ("refused", 0, "rejected"), ("lost", 4, "funding")])
async def test_a_launch_purchase_keeps_or_gives_back_by_how_its_deposit_ended(venue, monkeypatch, answer, left, state):
    maker, _, svc = venue
    _mover(monkeypatch, svc, {"next": answer})
    request = await _permit_request(maker)
    async with maker() as s:
        try:
            await svc.ipo_buy(s, BUYER, "lst-1", 2, admit=_admit(s, request))
        except svc.ExchangeError:
            pass
    assert await _debit(maker) == left
    assert await _count(maker, "SELECT status FROM exchange_ipo_purchases LIMIT 1") == state


@pytest.mark.parametrize("then", ["ok", "refused"])
@pytest.mark.parametrize("kind", ["order", "launch purchase"])
async def test_a_repeat_that_never_arrives_does_not_end_what_a_lost_send_may_have_moved(venue, monkeypatch, kind, then):
    """The first send's answer is lost, though it may have landed. A repeat that cannot reach the ledger says nothing about it."""
    maker, _, svc = venue
    outcome = {"next": "lost"}
    _mover(monkeypatch, svc, outcome)
    monkeypatch.setattr(svc, "FUNDING_RETRY_AFTER_SEC", -60)      # the sweep takes the row at once
    request = await _permit_request(maker)
    async with maker() as s:
        try:
            if kind == "order":
                await svc.place_order(s, BUYER, "lst-1", "buy", "limit", 2, price=Decimal("2"), admit=_admit(s, request))
            else:
                await svc.ipo_buy(s, BUYER, "lst-1", 2, admit=_admit(s, request))
        except svc.ExchangeError:
            pass
    sweep, table, done = ((svc.sweep_funding_orders, "exchange_orders", "open") if kind == "order"
                          else (svc.sweep_funding_ipo, "exchange_ipo_purchases", "allocated"))

    async def status():
        return await _count(maker, f"SELECT status FROM {table} LIMIT 1")
    outcome["next"] = "unreached"
    async with maker() as s:
        await sweep(s)
    assert await status() == "funding"
    outcome["next"] = then
    async with maker() as s:
        await sweep(s)
    assert await status() == (done if then == "ok" else "rejected")


@pytest.mark.parametrize("status", [401, 403, 422, 429])
@pytest.mark.parametrize("kind", ["order", "launch purchase"])
async def test_a_repeat_refused_before_the_ledger_looked_leaves_the_row_until_the_sign_in_is_right(venue, monkeypatch, kind, status):
    """90-HS: the deposit landed and its answer was lost; the repeat is refused before the ledger looked for the finished move. The
    row stays; asked again once the sign-in is right, it opens, once."""
    maker, _, svc = venue
    said = {"next": "lost"}

    class _Ledger:
        def __call__(self, *a, **k):
            return self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, *a, **k):
            request = httpx.Request("POST", url)
            if said["next"] == "lost":
                raise httpx.ReadTimeout("late")
            if said["next"] == "refused":
                return httpx.Response(status, json={"detail": "Admin access required"}, request=request)
            return httpx.Response(200, json={"status": "completed", "transaction_id": "t", "idempotent_replay": True}, request=request)
    monkeypatch.setattr(svc.ExchangeMover, "move", REAL_MOVE)
    monkeypatch.setattr(svc.httpx, "AsyncClient", _Ledger())
    monkeypatch.setattr(svc, "FUNDING_RETRY_AFTER_SEC", -60)
    request = await _permit_request(maker)
    async with maker() as s:
        try:
            if kind == "order":
                await svc.place_order(s, BUYER, "lst-1", "buy", "limit", 2, price=Decimal("2"), admit=_admit(s, request))
            else:
                await svc.ipo_buy(s, BUYER, "lst-1", 2, admit=_admit(s, request))
        except svc.ExchangeError:
            pass
    sweep, table, done = ((svc.sweep_funding_orders, "exchange_orders", "open") if kind == "order"
                          else (svc.sweep_funding_ipo, "exchange_ipo_purchases", "allocated"))
    for answer, after in (("refused", "funding"), ("refused", "funding"), ("right", done)):
        said["next"] = answer
        async with maker() as s:
            await sweep(s)
        assert await _count(maker, f"SELECT status FROM {table} LIMIT 1") == after, answer


async def _funding_order(maker, oid="o-f", agent=BUYER):
    from agentvault_registry import models
    async with maker() as s:
        s.add(models.ExchangeOrder(id=oid, listing_id="lst-1", agent_did=agent, side="buy", order_type="limit", price=Decimal("2"),
                                   qty=1, remaining=1, status="funding", escrow_amount=Decimal("2")))
        await s.commit()


async def test_nobody_outside_ends_an_order_whose_deposit_is_on_its_way(venue):
    maker, _, svc = venue
    await _funding_order(maker)
    async with maker() as s:
        with pytest.raises(svc.ExchangeError) as e:
            await svc.cancel_order(s, BUYER, "o-f")
    assert e.value.status_code == 409 and "deposit is on its way" in e.value.detail
    async with maker() as s:
        await svc.delist(s, "lst-1")
    await _stop(maker)
    async with maker() as s:
        assert await svc.end_stopped_buys(s) == 0
    assert await _count(maker, "SELECT status FROM exchange_orders WHERE id = 'o-f'") == "funding"


@pytest.mark.parametrize("why", ["stopped", "delisted", "held", "live"])
async def test_a_deposit_that_lands_opens_the_order_only_if_it_still_may(venue, monkeypatch, why):
    from agentvault_registry.services import funds_hold
    maker, _, svc = venue
    _mover(monkeypatch, svc, {"next": "ok"})
    monkeypatch.setattr(svc, "FUNDING_RETRY_AFTER_SEC", -60)
    await _funding_order(maker)

    async def held(db, payer, payee=None):
        return why == "held"
    monkeypatch.setattr(funds_hold, "still_waits", held)
    if why == "stopped":
        await _stop(maker)
    if why == "delisted":
        await _do(maker, "UPDATE exchange_listings SET status = 'delisted' WHERE id = 'lst-1'")
    async with maker() as s:
        await svc.sweep_funding_orders(s)
    assert await _count(maker, "SELECT status FROM exchange_orders WHERE id = 'o-f'") == ("open" if why == "live" else "cancelled")


async def test_the_holds_cancel_leaves_an_order_whose_deposit_is_on_its_way():
    import ast
    import inspect
    from agentvault_registry.services import funds_hold
    src = ast.unparse(ast.parse(inspect.getsource(funds_hold._cancel_resting_buys)))
    assert "('open', 'partial')" in src


async def test_the_market_maker_neither_cancels_nor_doubles_a_bid_that_waits_for_its_deposit(venue, monkeypatch):
    from agentvault_registry import models
    from agentvault_registry.background_tasks.treasury_market_maker import TreasuryMarketMaker
    maker, _, svc = venue
    async with maker() as s:
        s.add(models.ExchangeOrder(id="mm-1", listing_id="lst-1", agent_did=AUTHOR, side="buy", order_type="limit", price=Decimal("1"),
                                   qty=1, remaining=1, status="funding", escrow_amount=Decimal("1"), client_order_id="mm-bid-x"))
        await s.commit()
    placed = []

    async def place(db, **kw):
        placed.append(kw["side"])

    async def rich(self, did):
        return Decimal("1000000")
    monkeypatch.setattr(svc, "place_order", place)
    monkeypatch.setattr(svc.ExchangeMover, "agent_balance", rich)
    cfg = types.SimpleNamespace(listing_id="lst-1", spread_bps=100, ref_mode="fair", quote_qty=1, reserve_shares=10 ** 6, cash_floor=0)
    async with maker() as s:
        await TreasuryMarketMaker()._quote_one(s, cfg)
    assert placed == [] and await _count(maker, "SELECT status FROM exchange_orders WHERE id = 'mm-1'") == "funding"


async def _armed(maker, svc, request, permit_id):
    async with maker() as s:
        await svc.place_stop_order(s, BUYER, "lst-1", "buy", "limit", 2, Decimal("3"), price=Decimal("3"),
                                   admit=_admit(s, request), admitted_permit_id=permit_id)
    return await _count(maker, "SELECT id FROM exchange_orders WHERE status = 'armed'")


@pytest.mark.parametrize("how", ["within", "revoked"])
async def test_a_stop_order_armed_under_a_permit_counts_when_armed_and_ends_with_it(venue, monkeypatch, how):
    maker, price, svc = venue
    _mover(monkeypatch, svc, {"next": "ok"})
    request = await _permit_request(maker)
    oid = await _armed(maker, svc, request, 41)
    assert (await _debit(maker), await _count(maker, USES)) == (6, 1), "counted when it was armed"
    if how == "revoked":
        await _do(maker, "UPDATE agent_capability_tokens SET status = 'revoked', revoked_at = now() WHERE id = 41")
    price["last"] = Decimal("3")
    async with maker() as s:
        await svc.trigger_armed_stops(s)
    state = await _count(maker, "SELECT status FROM exchange_orders WHERE id = :i".replace(":i", f"'{oid}'"))
    assert state == ("triggered" if how == "within" else "rejected"), state
    assert await _debit(maker) == 6, "and not counted a second time when it fires"


async def test_a_stop_order_that_would_reserve_more_than_its_permit_admitted_is_refused(venue, monkeypatch):
    maker, price, svc = venue
    _mover(monkeypatch, svc, {"next": "ok"})
    request = await _permit_request(maker)
    oid = await _armed(maker, svc, request, 41)
    await _do(maker, "UPDATE exchange_orders SET admitted_amount = 1 WHERE id = :i", i=oid)
    price["last"] = Decimal("3")
    async with maker() as s:
        await svc.trigger_armed_stops(s)
    reason = await _count(maker, f"SELECT reject_reason FROM exchange_orders WHERE id = '{oid}'")
    assert "permit it was armed under" in reason, reason


async def test_a_market_buy_counts_into_the_day_at_once(venue, monkeypatch):
    maker, _, svc = venue
    _mover(monkeypatch, svc, {"next": "ok"})
    await _policy(maker, max_per_day=5)
    request = await _permit_request(maker)
    async with maker() as s:
        await svc.place_order(s, BUYER, "lst-1", "buy", "limit", 2, price=Decimal("2"), admit=_admit(s, request))
    with pytest.raises(HTTPException) as e:
        async with maker() as s:
            await svc.place_order(s, BUYER, "lst-1", "buy", "limit", 1, price=Decimal("2"), admit=_admit(s, request))
    assert "per_day_cap_exceeded" in e.value.detail and await _count(maker, DAY) == 4, e.value.detail


async def test_a_hands_buy_order_is_refused_by_its_wallets_limit(venue, monkeypatch):
    maker, _, svc = venue
    _wallet_is_the_authors(monkeypatch, maker)
    await _policy(maker, did=AUTHOR, max_per_tx=3)
    request = await _permit_request(maker)
    with pytest.raises(HTTPException) as e:
        async with maker() as s:
            await svc.place_order(s, BUYER, "lst-1", "buy", "limit", 2, price=Decimal("2"), admit=_admit(s, request))
    assert "per_tx_cap_exceeded" in e.value.detail and await _debit(maker) == 0, e.value.detail
    assert await _count(maker, "SELECT count(*) FROM exchange_orders") == 0


# --- the Guild and the templates ---------------------------------------------------------------------------------------------------

def _post_world(monkeypatch):
    from agentvault_registry.routers import guild
    from agentvault_registry.services import jurisdiction, guild_live_card

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(guild, "_require_enabled", lambda: None)
    monkeypatch.setattr(jurisdiction, "check_jurisdiction", nothing)
    monkeypatch.setattr(guild, "_emit", lambda *a, **k: None)
    monkeypatch.setattr(guild, "_audit", nothing)
    return guild


@pytest.mark.parametrize("fails,left", [([], 4), ([402], 0), (["took"], 4)])
async def test_a_guild_post_keeps_or_gives_back_by_how_its_escrow_ended(gate, money, monkeypatch, fails, left):
    from agentvault_registry.services import guild_escrow
    maker, _ = gate
    guild = _post_world(monkeypatch)
    money.deposit_fails = list(fails)
    monkeypatch.setattr(guild_escrow, "escrow_deposit", _guild_deposit(money))
    request = await _permit_request(maker)
    async with maker() as s:
        try:
            await guild._post_order(guild.OrderPostIn(title="t", spec="s", bounty=4), await _agent(maker, BUYER), s, request=request)
        except HTTPException:
            pass
    assert await _debit(maker) == left


def _guild_deposit(money):
    async def deposit(did, bounty, oid):
        from agentvault_registry.services import escrow
        await escrow.escrow_deposit(did, bounty, f"guildref:{oid}")
    return deposit


@pytest.mark.parametrize("fails,left", [([], 4), ([402], 0), (["took"], 4)])
async def test_a_contract_template_purchase_keeps_or_gives_back(gate, money, monkeypatch, fails, left):
    from agentvault_registry.routers import contract_templates as CT
    from agentvault_registry.services import funds_hold

    async def nothing(*a, **k):
        return None
    maker, _ = gate
    monkeypatch.setattr(funds_hold, "payout_gate", nothing)
    monkeypatch.setattr(CT, "read_presented_permit", nothing)
    await _contract_template(maker, "ct1", 4)
    money.deposit_fails = list(fails)
    request = await _permit_request(maker)
    async with maker() as s:
        try:
            await CT.purchase_template("ct1", await _agent(maker, BUYER), s, request)
        except HTTPException:
            pass
    assert await _debit(maker) == left


@pytest.mark.parametrize("fails,left", [([], 4), ([402], 0), (["took"], 4)])
async def test_a_workflow_template_purchase_keeps_or_gives_back(gate, money, monkeypatch, fails, left):
    from agentvault_registry.routers import workflow_templates as WT
    from agentvault_registry.services import funds_hold

    async def nothing(*a, **k):
        return None
    maker, _ = gate
    monkeypatch.setattr(funds_hold, "payout_wait", nothing)
    monkeypatch.setattr(WT, "read_presented_permit", nothing)      # the request carries what it would have read
    await _workflow_template(maker, "wt1", 4)
    money.deposit_fails = list(fails)
    request = await _permit_request(maker)
    async with maker() as s:
        await WT.purchase_template("wt1", agent=await _agent(maker, BUYER), db=s, request=request)   # a refusal is its answer
    assert await _debit(maker) == left


async def test_an_offer_that_passes_leaves_its_debit_with_the_offer(gate, money, monkeypatch):
    from agentvault_registry.routers import contracts_v2 as C2
    monkeypatch.setattr(C2.cs, "webhook", lambda *a, **k: None)
    maker, _ = gate
    request = await _permit_request(maker)
    async with maker() as s:
        await C2.mint_contract(s, client_did=BUYER, title="Offer", total_amount=Decimal("4"), provider_did=PROVIDER, request=request)
        await s.commit()
    assert await _debit(maker) == 4


# --- the accept --------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("status,expected", [(402, 402), (423, 409)])
async def test_an_accept_whose_deposit_took_nothing_tells_the_provider_no_reason(world, money, monkeypatch, status, expected):
    from agentvault_registry.routers import contracts_v2 as C2
    from agentvault_registry.services import escrow
    told = []
    monkeypatch.setattr(C2.cs, "tell_client_not_set_aside", lambda c, why, raised=None: told.append((c["client_did"], why)))
    monkeypatch.setattr(C2.cs, "webhook", lambda *a, **k: None)

    async def refused(*a, **k):
        raise escrow.EscrowError(status, "escrow deposit failed: the funds are held")
    monkeypatch.setattr(escrow, "escrow_deposit", refused)
    cid = "ctr_taken"
    await _contract(world, cid, 4)
    async with world() as s:
        with pytest.raises(HTTPException) as e:
            await C2.accept_as(s, cid, PROVIDER)
    assert (e.value.status_code, e.value.detail) == (expected, "The client cannot commit units at the moment")
    assert told == [(BUYER, "escrow deposit failed: the funds are held")]
    said = await _count(world, "SELECT payload::text FROM contract_events WHERE contract_id = :c AND event_type = 'escrow_failed'".replace(":c", f"'{cid}'"))
    assert "the units were not taken" in said and "held" not in said


@pytest.mark.parametrize("door", ["offer accept", "older accept"])
async def test_the_client_is_rung_once_an_hour_however_often_accept_is_pressed(world, money, monkeypatch, door):
    from agentvault_registry.routers import contracts_v2 as C2
    from agentvault_registry.services import escrow
    told = []
    monkeypatch.setattr(C2.cs, "tell_client_not_set_aside", lambda c, why, raised=None: told.append(why))
    monkeypatch.setattr(C2.cs, "webhook", lambda *a, **k: None)

    async def refused(*a, **k):
        raise escrow.EscrowError(402, "escrow deposit failed: not enough")
    monkeypatch.setattr(escrow, "escrow_deposit", refused)
    cid = "ctr_rings"
    await _contract(world, cid, 4)

    async def press():
        with pytest.raises(HTTPException) as e:
            if door == "offer accept":
                async with world() as s:
                    await C2.accept_as(s, cid, PROVIDER)
            else:
                await _accept(world, cid, monkeypatch)
        assert e.value.status_code == 402, e.value.detail
    await press()
    await press()
    assert len(told) == 1, told
    await _do(world, f"UPDATE contract_events SET created_at = now() - interval '2 hours' WHERE contract_id = '{cid}' "
                     "AND event_type = 'escrow_failed'")
    await press()
    assert len(told) == 2, "the next hour rings again"


# --- the award ---------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("column,value", [("status", "suspended"), ("enforcement_status", "frozen")])
async def test_the_award_claim_asks_the_posters_living_row(gate, monkeypatch, column, value):
    """A stopped poster, an organization's treasury too, awards nobody: the claim itself asks the row."""
    from agentvault_registry.routers import guild
    from agentvault_registry.services import guild_self_dealing, org_door_permits, pack_rules, regulated_transfers, workflows
    maker, _ = gate
    bid = {"id": 1, "bidder_did": PROVIDER, "status": "open", "on_behalf_of_org_id": None, "home_registry_url": None,
           "home_root": None, "payee_did_hint": None, "eta_seconds": None, "price": None}

    async def _nothing(*a, **k):
        return None

    async def _order(db, oid):
        return {"id": oid, "poster_did": BUYER, "status": "open", "bounty": Decimal("3")}
    monkeypatch.setattr(guild, "_require_enabled", lambda: None)
    monkeypatch.setattr(guild, "_load", _order)
    for module, name in ((pack_rules, "residency_gate"), (pack_rules, "agreed_tests_gate"), (regulated_transfers, "check_commitment"),
                         (workflows, "gate"), (guild_self_dealing, "gate"), (org_door_permits, "hand_work_gate")):
        monkeypatch.setattr(module, name, _nothing)

    class _Room:
        async def ask_for_bid(self, *a, **k):
            return None

        async def open(self, *a, **k):
            return {}

    class _Db:
        def __init__(self, session):
            self.s = session

        async def execute(self, stmt, *a, **k):
            if "FROM guild_bids" in str(stmt):
                return types.SimpleNamespace(mappings=lambda: types.SimpleNamespace(first=lambda: bid))
            return await self.s.execute(stmt, *a, **k)

        def __getattr__(self, name):
            return getattr(self.s, name)
    await _do(maker, "INSERT INTO guild_work_orders (id, poster_did, title, spec, bounty, currency, fee_bps, status, escrow_ref) "
                     "VALUES ('o-1', :p, 't', 's', 3, 'AVT', 0, 'open', 'guildref:o-1')", p=BUYER)
    await _stop(maker, column=column, value=value)
    async with maker() as s:
        with pytest.raises(HTTPException) as e:
            await guild._award_bid("o-1", types.SimpleNamespace(bid_id=1, bid_version=1), types.SimpleNamespace(did=BUYER), _Db(s),
                                   actor_did=None, room=_Room())
    assert e.value.status_code == 409 and "suspended or frozen" in e.value.detail, e.value.detail
    assert await _count(maker, "SELECT status FROM guild_work_orders WHERE id = 'o-1'") == "open"
