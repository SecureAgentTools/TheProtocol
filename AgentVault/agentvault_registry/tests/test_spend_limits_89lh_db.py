"""89-LH: an owner's spend limits hold at every door, on a real Postgres.

The hard limits come before the approval and an approval answers the threshold alone; the hour counts the payment that
passes; an agent that may pay only named receivers is refused where none will ever be named and asked at the award or the
accept where one is named later; a market and a stop order ask with the very amount the venue reserves; a repeat of a send
debits a permit once; and a form field that cannot hold is refused.

Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://..., its name starting with test_).
"""
from __future__ import annotations

import datetime as dt
import os
import types
from decimal import Decimal

import pytest

if not os.environ.get("FIRMS_TEST_DB"):
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from pydantic import ValidationError  # noqa: E402
from sqlalchemy import text  # noqa: E402

from tests.test_spend_doors_v0669_db import AUTHOR, BUYER, _contract, _count, money, world  # noqa: E402,F401

PROVIDER = "did:theprotocol:provider-0669"
NOBODY_YET = "This agent may pay only the receivers its owner named, and this payment has none yet."


class _Redis:
    """The hour windows in memory. `filled_meanwhile`: a window reads empty and is full when it is counted."""
    def __init__(self):
        self.n, self.filled_meanwhile = {}, False

    async def get(self, key):
        return None if self.filled_meanwhile else self.n.get(key)

    async def incr(self, key):
        self.n[key] = self.n.get(key, 0) + 1
        return self.n[key] + (1000 if self.filled_meanwhile else 0)

    async def decr(self, key):
        self.n[key] = self.n.get(key, 0) - 1
        return self.n[key]

    async def expire(self, key, seconds):
        return True

    async def delete(self, key):
        self.n.pop(key, None)

    def counted(self):
        return sum(self.n.values())


@pytest.fixture()
def gate(monkeypatch, world):
    """Enforcement on, the windows in memory, the approval queue and the give-back's own session on the test database.
    Answers (sessionmaker, redis)."""
    from agentvault_registry import database
    from agentvault_registry.background_tasks import leader
    from agentvault_registry.services import spend_approvals
    redis = _Redis()

    async def _get():
        return redis

    async def _session():
        return world()
    monkeypatch.setattr(leader, "get_redis", _get)
    monkeypatch.setattr(spend_approvals, "_isolated", _session)
    monkeypatch.setattr(database, "AsyncSessionLocal", world)      # services/spend_taken.give_back opens its own
    monkeypatch.setenv("AGENT_RBAC_MODE", "enforce")
    monkeypatch.setenv("AGENT_DELEGATION_MODE", "enforce")   # the two move together
    return world, redis


async def _policy(maker, did=BUYER, **set_):
    cols = {"counterparty_mode": "any", **set_}
    names = ", ".join(cols)
    async with maker() as s:
        await s.execute(text("DELETE FROM agent_spend_policies WHERE agent_did = :d"), {"d": did})
        await s.execute(text(f"INSERT INTO agent_spend_policies (agent_did, {names}) VALUES (:d, {', '.join(':' + n for n in cols)})"),
                        {"d": did, **cols})
        await s.commit()


async def _approved(maker, amount, receiver, did=BUYER, currency="AVT"):
    async with maker() as s:
        await s.execute(text(
            "INSERT INTO agent_spend_approvals (id, agent_did, developer_id, action, amount, currency, counterparty_did, status, "
            "expires_at, resolved_at) VALUES ('spa_t', :d, 1, 'spend', CAST(:a AS NUMERIC), :c, :r, 'approved', now() + interval '10 min', now())"),
            {"d": did, "a": str(amount), "c": currency, "r": receiver})
        await s.commit()


async def _spend(maker, amount, *, receiver=PROVIDER, same=True, request=None, did=BUYER, commit=True, **kw):
    """The gate as a door calls it; the answer is None, or the refusal's words."""
    from agentvault_registry import security
    async with maker() as s:
        try:
            await security.enforce_agent_spend(s, did, Decimal(str(amount)), currency="AVT", counterparty_did=receiver,
                                               same_registry=same, request=request, **kw)
        except HTTPException as exc:
            assert exc.status_code == 403, (exc.status_code, exc.detail)
            return str(exc.detail)
        await (s.commit() if commit else s.rollback())
    return None


async def _approval(maker):
    return await _count(maker, "SELECT status FROM agent_spend_approvals WHERE id = 'spa_t'")


# --- the order of the checks -----------------------------------------------------------------------------------------------------

async def test_an_approval_answers_the_threshold_and_nothing_else(gate):
    """RED before: the approved retry skipped every check behind the threshold, so a receiver outside the list was paid."""
    maker, _ = gate
    await _policy(maker, require_approval_above=5, counterparty_mode="allowlist", counterparty_allow=[AUTHOR])
    await _approved(maker, 10, PROVIDER)
    assert "counterparty_not_allowlisted" in await _spend(maker, 10)
    assert await _approval(maker) == "approved", "a refused payment uses no approval"


async def test_the_organizations_ceiling_comes_before_the_approval(gate):
    """RED before: the approval was used up and then the ceiling refused."""
    maker, _ = gate
    await _policy(maker, require_approval_above=5)
    async with maker() as s:
        await s.execute(text("INSERT INTO organizations (id, name, slug, owner_id, is_active, settings, created_at, updated_at) "
                             "VALUES ('org-lh', 'Org', 'org-lh', 1, true, CAST(:s AS JSON), now(), now())"),
                        {"s": '{"org_spend_ceiling_avt": 6}'})
        await s.execute(text("UPDATE agents SET organization_id = 'org-lh' WHERE did = :d"), {"d": BUYER})
        await s.commit()
    await _approved(maker, 10, PROVIDER)
    assert "Org spend ceiling exceeded" in await _spend(maker, 10)
    assert await _approval(maker) == "approved"


async def test_a_full_hour_refuses_at_once_and_asks_nobody(gate):
    maker, redis = gate
    await _policy(maker, require_approval_above=5, rate_per_hour=1)
    assert await _spend(maker, 3) is None and redis.counted() == 1
    assert "rate_per_hour_exceeded" in await _spend(maker, 10)
    assert await _count(maker, "SELECT count(*) FROM agent_spend_approvals") == 0, "nobody is asked for a payment the hour refuses"


async def test_the_hour_counts_the_payment_that_passes_and_not_the_one_that_waits(gate):
    maker, redis = gate
    await _policy(maker, require_approval_above=5, rate_per_hour=5)
    assert "approval_pending" in await _spend(maker, 10) or "approval" in await _spend(maker, 10)
    assert redis.counted() == 0, "a payment that waits is not counted"
    async with maker() as s:
        await s.execute(text("UPDATE agent_spend_approvals SET status = 'approved', resolved_at = now()"))
        await s.commit()
    assert await _spend(maker, 10) is None
    assert redis.counted() == 1
    assert await _count(maker, "SELECT status FROM agent_spend_approvals") == "consumed"


async def test_a_window_filled_at_the_last_moment_leaves_the_approval(gate):
    maker, redis = gate
    await _policy(maker, require_approval_above=5, rate_per_hour=1)
    await _approved(maker, 10, PROVIDER)
    redis.filled_meanwhile = True
    assert "rate_per_hour_exceeded" in await _spend(maker, 10)
    assert await _approval(maker) == "approved", "it works when there is room again"
    assert redis.counted() == 0, "and the refused count is taken back"
    redis.filled_meanwhile = False
    assert await _spend(maker, 10) is None and await _approval(maker) == "consumed"


async def test_a_refused_payment_is_not_counted(gate):
    """RED before: every attempt counted, refused ones too."""
    maker, redis = gate
    await _policy(maker, max_per_tx=5, rate_per_hour=1)
    assert "per_tx_cap_exceeded" in await _spend(maker, 10)
    assert redis.counted() == 0 and await _spend(maker, 3) is None and redis.counted() == 1


# --- a repeat of a send (89-NT) ---------------------------------------------------------------------------------------------------

async def test_a_repeat_asks_no_approval_again_and_the_hour_and_the_day_do_not_refuse_it(gate):
    maker, redis = gate
    await _policy(maker, require_approval_above=5, rate_per_hour=1, max_per_day=12, max_per_tx=20)
    assert await _spend(maker, 3) is None                       # fills the hour
    async with maker() as s:                                    # and the day already holds what the first send moved
        await s.execute(text("INSERT INTO agent_spend_admitted (agent_did, amount, admitted_at) VALUES (:d, 10, now())"),
                        {"d": BUYER})
        await s.commit()
    assert await _spend(maker, 10, approval_used=True) is None
    assert redis.counted() == 1
    assert "per_tx_cap_exceeded" in await _spend(maker, 25, approval_used=True), "every other limit is asked as before"


async def test_a_permits_budget_is_debited_once_for_a_send_whose_first_answer_was_lost(gate):
    maker, _ = gate
    async with maker() as s:
        await s.execute(text(
            "INSERT INTO agent_capability_tokens (id, token_hash, token_prefix, issuer_agent_did, depth, caveats, budget_total, "
            "budget_spent, uses, status, expires_at) VALUES (41, 'h', 'att_', :d, 0, CAST('{}' AS JSONB), 10, 0, 0, 'issued', "
            "now() + interval '1 day')"), {"d": AUTHOR})
        await s.commit()
    request = types.SimpleNamespace(state=types.SimpleNamespace(ironkey_capability={"id": 41, "caveats": {}, "budget_remaining": Decimal(10)}))
    spent = "SELECT budget_spent FROM agent_capability_tokens WHERE id = 41"
    assert await _spend(maker, 4, request=request) is None                    # the first press: its door commits what was taken
    assert await _count(maker, spent) == 4
    assert await _spend(maker, 4, request=request, approval_used=True) is None      # the second takes nothing
    assert await _count(maker, spent) == 4
    assert await _count(maker, "SELECT uses FROM agent_capability_tokens WHERE id = 41") == 1


# --- the receiver ----------------------------------------------------------------------------------------------------------------

async def test_only_the_named_receivers_and_a_payment_with_none_says_so(gate):
    """RED before: a payment without a receiver passed the list."""
    from agentvault_registry import security
    maker, _ = gate
    await _policy(maker, counterparty_mode="allowlist", counterparty_allow=[AUTHOR])
    assert await _spend(maker, 1, receiver=security.NO_COUNTERPARTY) == NOBODY_YET
    assert await _spend(maker, 1, receiver=AUTHOR) is None


async def test_a_posted_order_passes_and_its_receiver_is_asked_when_there_is_one(gate):
    from agentvault_registry import security
    maker, _ = gate
    for mode, allow in (("allowlist", [AUTHOR]), ("same_registry", None)):
        await _policy(maker, counterparty_mode=mode, counterparty_allow=allow)
        assert await _spend(maker, 1, receiver=security.RECEIVER_LATER, same=None) is None, mode
    async with maker() as s:
        assert await security.spend_receiver_refusal(s, BUYER, PROVIDER, same_registry=True) is None
        assert await security.spend_receiver_refusal(s, BUYER, PROVIDER, same_registry=False) == "counterparty_off_registry"
    await _policy(maker, counterparty_mode="allowlist", counterparty_allow=[AUTHOR])
    async with maker() as s:
        assert await security.spend_receiver_refusal(s, BUYER, PROVIDER, same_registry=True) == "counterparty_not_allowlisted"
        assert await security.spend_receiver_refusal(s, BUYER, AUTHOR, same_registry=True) is None


async def test_this_registry_only_refuses_a_place_that_is_not_known(gate):
    """RED before: "not known" passed as "here"."""
    maker, _ = gate
    await _policy(maker, counterparty_mode="same_registry")
    assert "counterparty_registry_not_known" in await _spend(maker, 1, same=None)
    assert await _spend(maker, 1, same=True) is None


async def test_an_open_offer_is_accepted_only_by_a_receiver_the_client_may_pay(gate, money):
    """RED before: the accept asked nothing about the client, so any provider drew on it."""
    from agentvault_registry.routers import contracts_v2 as C2
    maker, _ = gate
    await _policy(maker, counterparty_mode="allowlist", counterparty_allow=[AUTHOR])
    await _contract(maker, "ctr_lh", 4)
    async with maker() as s:
        with pytest.raises(HTTPException) as e:
            await C2.accept_as(s, "ctr_lh", PROVIDER)
    assert (e.value.status_code, e.value.detail) == (403, "The client cannot commit units to this provider.")
    assert money.deposits == []
    assert await _count(maker, "SELECT status FROM contracts WHERE id = 'ctr_lh'") == "offered"


async def test_an_award_asks_the_posters_policy_about_the_winner(gate, monkeypatch):
    """RED before: the award asked nothing about the poster's policy."""
    from agentvault_registry.routers import guild
    from agentvault_registry.services import guild_self_dealing, org_door_permits, pack_rules, regulated_transfers, workflows
    maker, _ = gate
    bid = {"id": "bid-1", "bidder_did": PROVIDER, "status": "open", "on_behalf_of_org_id": None, "home_registry_url": None,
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

    class _Reached(Exception):
        pass

    class _Room:
        async def ask_for_bid(self, *a, **k):
            raise _Reached

    class _Db:
        """The bid row from memory, everything else from the database."""
        def __init__(self, session):
            self.s = session

        async def execute(self, stmt, *a, **k):
            if "FROM guild_bids" in str(stmt):
                return types.SimpleNamespace(mappings=lambda: types.SimpleNamespace(first=lambda: bid))
            return await self.s.execute(stmt, *a, **k)

        def __getattr__(self, name):
            return getattr(self.s, name)

    async def _award():
        async with maker() as s:
            await guild._award_bid("o-1", types.SimpleNamespace(bid_id="bid-1", bid_version=1), types.SimpleNamespace(did=BUYER), _Db(s),
                                   actor_did=None, room=_Room())

    await _policy(maker, counterparty_mode="allowlist", counterparty_allow=[AUTHOR])
    with pytest.raises(HTTPException) as e:
        await _award()
    assert (e.value.status_code, e.value.detail) == (403, "The owner of this agent allows payments only to the receivers they named.")
    await _policy(maker, counterparty_mode="same_registry")
    bid["home_registry_url"] = "https://far.example"
    with pytest.raises(HTTPException) as e:
        await _award()
    assert (e.value.status_code, e.value.detail) == (403, "The owner of this agent allows payments on this registry only.")
    bid["home_registry_url"] = None
    with pytest.raises(_Reached):
        await _award()                      # a winner on this registry goes on to the award


# --- the orders of the venue -----------------------------------------------------------------------------------------------------

@pytest.fixture()
async def venue(monkeypatch, gate):
    """One listing whose last price is 2, without the venue's own preconditions."""
    from agentvault_registry import models
    from agentvault_registry.services import exchange_service as svc
    maker, _ = gate
    price = {"last": Decimal("2")}

    async def _nothing(*a, **k):
        return None

    async def _last(db, listing_id):
        return price["last"]

    async def _moved(*a, **k):
        raise AssertionError("units moved")
    monkeypatch.setattr(svc, "_require_venue_open", _nothing)
    monkeypatch.setattr(svc, "ensure_participant", _nothing)
    monkeypatch.setattr(svc, "_circuit_breaker_resume", _nothing)
    monkeypatch.setattr(svc, "_last_price", _last)
    monkeypatch.setattr(svc.ExchangeMover, "move", _moved)
    async with maker() as s:
        s.add(models.Organization(id="org-x", name="Ex", slug="ex", owner_id=2))
        await s.flush()
        s.add(models.ExchangeListing(id="lst-1", organization_id="org-x", symbol="EX", display_name="Ex", total_shares=100,
                                     ipo_float=10, ipo_price=Decimal("2"), treasury_agent_did=AUTHOR, status="trading",
                                     approved=True, tick=Decimal("0.01"), band_pct=Decimal("50"), created_by_dev=2))
        await s.commit()
    return maker, price, svc


async def test_a_market_buy_asks_with_the_amount_it_reserves(venue):
    """RED before: a market buy asked nothing."""
    maker, _, svc = venue
    asked = []

    async def admit(amount):
        asked.append(amount)
        raise HTTPException(403, "no")
    async with maker() as s:
        with pytest.raises(HTTPException):
            await svc.place_order(s, BUYER, "EX", "buy", "market", 3, admit=admit)
    assert asked == [Decimal("6.6")], asked
    assert await _count(maker, "SELECT count(*) FROM exchange_orders") == 0


async def test_a_stop_order_that_would_reserve_more_than_it_was_admitted_with_asks_again(venue):
    maker, price, svc = venue
    await _policy(maker, max_per_tx=10)

    async def admit(amount):
        async with maker() as s:
            from agentvault_registry import security
            await security.enforce_agent_spend(s, BUYER, amount, currency="AVT", counterparty_did=security.NO_COUNTERPARTY,
                                               same_registry=True, request=None)
    async with maker() as s:
        placed = await svc.place_stop_order(s, agent_did=BUYER, listing_ref="EX", side="buy", order_type="market", qty=3,
                                            stop_price=Decimal("3"), admit=admit, admitted_agent_did=BUYER)
    order_id = placed.order.id
    admitted = await _count(maker, "SELECT admitted_amount FROM exchange_orders WHERE id = :i", i=order_id)
    assert admitted == Decimal("9.9"), admitted
    price["last"] = Decimal("5")       # it fires at a price whose cap is 16.5, above the owner's 10
    async with maker() as s:
        assert await svc.trigger_armed_stops(s) == 1
    status, reason = (await _count(maker, "SELECT status FROM exchange_orders WHERE id = :i", i=order_id),
                      await _count(maker, "SELECT reject_reason FROM exchange_orders WHERE id = :i", i=order_id))
    assert status == "rejected" and "per_tx_cap_exceeded" in reason, (status, reason)


async def test_a_launch_buy_asks_however_the_listing_is_spelled(venue, monkeypatch):
    """The route looked the listing up by the spelling it was given and the venue finds any: in small letters nobody was asked."""
    from agentvault_registry.routers import exchange as ex
    maker, _, _ = venue
    await _policy(maker, max_per_tx=1)
    request = types.SimpleNamespace(headers={}, state=types.SimpleNamespace())
    agent = types.SimpleNamespace(did=BUYER)
    for spelled in ("EX", "ex", "lst-1"):
        async with maker() as s:
            with pytest.raises(HTTPException) as e:
                await ex.ipo_buy.__wrapped__(spelled, ex.IpoBuyRequest(qty=1), request, agent, s, None)
        assert e.value.status_code == 403 and "per_tx_cap_exceeded" in str(e.value.detail), (spelled, e.value.detail)
    assert await _count(maker, "SELECT count(*) FROM exchange_ipo_purchases") == 0


async def test_a_full_hour_that_is_only_observed_is_written_down_once(gate, monkeypatch):
    from agentvault_registry.services import admin_audit
    maker, redis = gate
    monkeypatch.setenv("AGENT_RBAC_MODE", "shadow")
    monkeypatch.setenv("AGENT_DELEGATION_MODE", "shadow")
    written = []

    async def _write(db, *, action, details=None, **kw):
        written.append((action, (details or {}).get("reason")))
    monkeypatch.setattr(admin_audit, "log_ironkey_action", _write)
    await _policy(maker, rate_per_hour=1)
    assert await _spend(maker, 1) is None and not written
    assert await _spend(maker, 1) is None, "shadow refuses nothing"
    assert written == [("spend_deny", "rate_per_hour_exceeded:max=1")], written
    assert redis.counted() == 1, "the hour holds what fits in it"


# --- what an owner writes --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("body", [
    {"max_per_tx": 5, "max_per_month": 100},                               # a field nobody reads
    {"max_per_tx": -1},
    {"max_per_day": float("nan")},
    {"allowed_currencies": []},
    {"geo_allow": []},
    {"counterparty_mode": "everyone"},
    {"counterparty_mode": "allowlist"},
    {"counterparty_mode": "allowlist", "counterparty_allow": []},
    {"counterparty_mode": "allowlist", "counterparty_allow": ["bob"]},
    {"counterparty_mode": "any", "counterparty_allow": [PROVIDER]},
])
def test_what_an_owner_writes_either_holds_or_is_refused(body):
    """RED before: each of these was stored or silently dropped."""
    from agentvault_registry.routers.agent_authz_api import SpendPolicyIn
    with pytest.raises(ValidationError):
        SpendPolicyIn(**body)


async def test_a_unit_nobody_here_knows_is_refused(gate):
    from agentvault_registry.routers import agent_authz_api as api
    maker, _ = gate
    async with maker() as s:
        with pytest.raises(HTTPException) as e:
            await api._apply_spend(s, BUYER, api.SpendPolicyIn(allowed_currencies=["xyz"]), 1)
        assert e.value.status_code == 422 and "XYZ" in e.value.detail
    async with maker() as s:
        await api._apply_spend(s, BUYER, api.SpendPolicyIn(allowed_currencies=["avt"], counterparty_mode="allowlist",
                                                           counterparty_allow=[PROVIDER]), 1)
        await s.commit()
    assert await _count(maker, "SELECT allowed_currencies FROM agent_spend_policies WHERE agent_did = :d", d=BUYER) == ["AVT"]


# --- an approved payment gets settled --------------------------------------------------------------------------------------------

async def test_a_local_settlement_carries_the_marker_and_the_gate_is_not_asked_again(monkeypatch):
    """RED before: the local settlement was asked as a new payment, so an approved one needed a second approval and failed."""
    from agentvault_registry.routers import a2a_payment as a2a
    from agentvault_registry.services import regulated_transfers as rt
    monkeypatch.setenv("API_KEY_SECRET", "a-throwaway-secret-of-sufficient-length-89lh")
    monkeypatch.delenv("A2A_SETTLE_VIA_SMART_SEND", raising=False)
    sent = {}

    class _Client:
        async def post(self, url, json=None, headers=None, content=None):
            sent.update(url=url, headers=headers, content=content)
            return types.SimpleNamespace(status_code=200, json=lambda: {"transaction_id": "t-1"}, text="")

    async def _local(db, did):
        return True
    monkeypatch.setattr(a2a, "_get_settle_client", lambda: _Client())
    monkeypatch.setattr(a2a, "_is_local_agent", _local)
    assert await a2a._settle_via_transfer("jwt", PROVIDER, Decimal("2"), None, "m", idempotency_key="k-1") == "t-1"
    assert sent["url"].endswith("/api/v1/teg/transfer")

    async def _body():
        return sent["content"]
    request = types.SimpleNamespace(headers=sent["headers"], body=_body, state=types.SimpleNamespace())
    assert await rt.request_settles(request, "k-1") is True

    from agentvault_registry.routers import teg_integration as ti
    rt.mark_settles(request, True)
    assert ti._settles_earlier_commitment(request) is True
    assert ti._settles_earlier_commitment(types.SimpleNamespace(state=types.SimpleNamespace())) is False
