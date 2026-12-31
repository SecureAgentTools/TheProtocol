"""90-MY: "what may I do now" answers what the payment gate decides, on a real Postgres.

For each limit alone, for all together, for a helper that pays from another agent's wallet, an organization's ceiling, a
compliance pack's threshold and a permit derived from a permit: read `can_send_now` = x from services/what_may_i, then ask
the gate itself (security.enforce_agent_spend, in a transaction that is rolled back). x passes; x plus the ledger's
smallest step is refused, and the refusal is over the limit the answer names.

Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://..., its name starting with test_).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import os
import time
import types
from decimal import Decimal

import pytest

if not os.environ.get("FIRMS_TEST_DB"):
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import select, text  # noqa: E402

from tests.test_spend_doors_v0669_db import AUTHOR, BUYER, world  # noqa: E402,F401
from tests.test_spend_limits_89lh_db import PROVIDER, _policy, gate  # noqa: E402,F401
from agentvault_registry import agent_delegation, models, security  # noqa: E402
from agentvault_registry.services import what_may_i  # noqa: E402

STEP = what_may_i.STEP
ORG = "org-90my"
TOKEN, PARENT = "att_" + "c" * 40, "att_" + "p" * 40


@pytest.fixture()
def balances(monkeypatch):
    """What the ledger answers, by DID; None: it does not answer."""
    from agentvault_registry.routers import teg_integration
    held = {BUYER: Decimal(100), AUTHOR: Decimal(100)}

    async def _balance(agent):
        if held.get(agent.did) is None:
            raise HTTPException(503, "the ledger does not answer")
        return types.SimpleNamespace(balance=str(held[agent.did]))
    monkeypatch.setattr(teg_integration, "get_teg_balance", _balance)
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "off")
    security._ACT_PRINCIPAL.set(None)
    return held


def _request(token=None):
    return types.SimpleNamespace(headers={"X-Capability-Token": token} if token else {}, state=types.SimpleNamespace())


async def _answer(maker, did=BUYER, token=None, act=None):
    async with maker() as s:
        agent = (await s.execute(select(models.Agent).where(models.Agent.did == did))).scalar_one()
        out = await what_may_i.limits_now(s, agent, request=_request(token), act_principal=act)
        await s.rollback()
    return out


async def _gate_says(maker, redis, amount, *, did=BUYER, token=None, act=None):
    """What the door and the gate do with a payment of `amount`, undone: None, or the refusal's words."""
    request = _request(token)
    counts = dict(redis.n)
    security._ACT_PRINCIPAL.set(act)
    try:
        async with maker() as s:
            try:
                await security.read_presented_permit(s, request, did, "teg.transfer")
                await security.enforce_agent_spend(s, did, amount, currency="AVT", counterparty_did=PROVIDER,
                                                   same_registry=True, request=request)
            except HTTPException as exc:
                return str(exc.detail)
            finally:
                await s.rollback()
        return None
    finally:
        redis.n = counts                                   # the gate counted the hour of a payment that is not made
        security._ACT_PRINCIPAL.set(None)


async def _check(maker, redis, x, code, words, **who):
    """The answer says `x`, limited by `code`; the gate passes x and refuses one step more with `words`."""
    out = await _answer(maker, **who)
    assert out["can_send_now"] == float(x) and out["limited_by"] == code, (out["can_send_now"], out["limited_by"], out["summary"])
    x = Decimal(str(out["can_send_now"]))
    if x > 0:
        assert await _gate_says(maker, redis, x, **who) is None, ("x itself must pass", x)
    said = await _gate_says(maker, redis, x + STEP, **who)
    assert said is not None and words in said, ("one step more", x + STEP, said)
    return out


async def _sql(maker, statement, **values):
    async with maker() as s:
        await s.execute(text(statement), values)
        await s.commit()


async def _admitted(maker, did, amount, hours_ago=1):
    await _sql(maker, "INSERT INTO agent_spend_admitted (agent_did, amount, admitted_at) VALUES "
                      "(:d, :a, now() - make_interval(hours => :h))", d=did, a=amount, h=hours_ago)


async def _organization(maker, did, settings):
    await _sql(maker, "INSERT INTO organizations (id, name, slug, owner_id, is_active, settings, created_at, updated_at) "
                      "VALUES (:o, 'Org', :o, 1, true, CAST(:s AS JSON), now(), now())", o=ORG, s=settings)
    await _sql(maker, "UPDATE agents SET organization_id = :o WHERE did = :d", o=ORG, d=did)


async def _role(maker, did, role):
    await _sql(maker, "INSERT INTO agent_role_grants (agent_did, grant_type, value) VALUES (:d, 'role', :r)", d=did, r=role)


async def _permit(maker, rid, token, issuer, holder, *, parent=None, caveats="{}", budget=None, spent=0):
    await _sql(maker, "INSERT INTO agent_capability_tokens (id, token_hash, token_prefix, issuer_agent_did, holder_agent_did, "
                      "parent_token_id, depth, caveats, budget_total, budget_spent, uses, status, expires_at) VALUES "
                      "(:i, :h, 'att_', :iss, :hol, :p, 0, CAST(:c AS JSONB), :b, :s, 0, 'issued', now() + interval '1 day')",
               i=rid, h=agent_delegation.hash_token(token), iss=issuer, hol=holder, p=parent, c=caveats, b=budget, s=spent)


@pytest.fixture()
async def paying(gate, balances):
    """Enforcement on, and an agent with a role that may pay."""
    maker, redis = gate
    await _role(maker, BUYER, "client")
    return maker, redis


# ── each limit alone ──────────────────────────────────────────────────────────────────────────────────────────────

async def test_the_limit_for_one_payment(paying, balances):
    maker, redis = paying
    await _policy(maker, max_per_tx=5)
    out = await _check(maker, redis, 5, "per_payment", "per_tx_cap_exceeded")
    assert out["per_payment"] == {"amount": 5.0, "whose": "your own policy"}
    assert out["summary"] == "You can send up to 5 AVT at a time."


async def test_the_day(paying, balances):
    maker, redis = paying
    await _policy(maker, max_per_day=12)
    await _admitted(maker, BUYER, 4, hours_ago=20)
    await _admitted(maker, BUYER, 3, hours_ago=1)
    out = await _check(maker, redis, 5, "day", "per_day_cap_exceeded")
    assert (out["day"]["limit"], out["day"]["used"], out["day"]["left"]) == (12.0, 7.0, 5.0)
    assert out["day"]["frees"]["amount"] == 4.0, "the oldest payment comes back first"
    back = dt.datetime.fromisoformat(out["day"]["frees"]["at"])
    assert dt.timedelta(hours=3, minutes=55) < back - dt.datetime.now(dt.timezone.utc) < dt.timedelta(hours=4, minutes=5)
    assert out["summary"] == "You can send up to 5 AVT more today, 5 at a time."


async def test_a_used_up_day_says_when_something_comes_back(paying, balances):
    maker, redis = paying
    await _policy(maker, max_per_day=12)
    await _admitted(maker, BUYER, 12, hours_ago=2)
    out = await _check(maker, redis, 0, "day", "per_day_cap_exceeded")
    assert "today's limit is used up; 12 AVT comes back at " in out["summary"], out["summary"]


async def test_a_rest_under_the_ledgers_step_reads_as_nothing_left(paying, balances):
    maker, redis = paying
    await _policy(maker, max_per_day=12)
    await _admitted(maker, BUYER, Decimal("11.999999999999999822"), hours_ago=2)   # 1.78e-16 of the day is left: no payment can be that
    out = await _check(maker, redis, 0, "day", "per_day_cap_exceeded")
    assert out["day"]["left"] == 0.0, out["day"]
    assert "today's limit is used up; " in out["summary"], out["summary"]


async def test_a_permits_budget_rest_reads_as_nothing_left(gate, balances):
    maker, redis = gate
    await _role(maker, AUTHOR, "trader")
    await _permit(maker, 1, TOKEN, AUTHOR, BUYER, caveats='{"permissions": ["teg.transfer"]}', budget=10,
                  spent=Decimal("9.999999999999999822"))
    out = await _answer(maker, token=TOKEN)
    assert (out["can_send_now"], out["limited_by"]) == (0.0, "permit_budget"), out["summary"]
    assert out["permits"][0]["budget_left"] == 0.0
    assert "the permit's budget is used up" in out["summary"], out["summary"]


# V0691: a limit or a budget is stored as the number written (bound as a float, 0.3 stood just under 0.3 and refused it)

async def _owner_sets(maker, did, **limits):
    """The owner's own route."""
    from agentvault_registry.routers import agent_authz_api as authz
    async with maker() as s:
        owner = await s.get(models.Developer, 1)
        await authz.put_agent_authz(did, authz.AuthzUpdate(spend_policy=authz.SpendPolicyIn(**limits)), current=owner, db=s)


async def _agent_row(s, did):
    return (await s.execute(select(models.Agent).where(models.Agent.did == did))).scalar_one()


async def test_the_owners_limits_are_the_numbers_written(paying, balances):
    maker, redis = paying
    await _owner_sets(maker, BUYER, max_per_tx=0.3, max_per_day=2.2, require_approval_above=0.7)
    async with maker() as s:
        row = (await s.execute(text("SELECT max_per_tx, max_per_day, require_approval_above FROM agent_spend_policies "
                                    "WHERE agent_did = :d"), {"d": BUYER})).first()
    assert tuple(row) == (Decimal("0.3"), Decimal("2.2"), Decimal("0.7")), tuple(row)
    assert await _gate_says(maker, redis, Decimal("0.3")) is None
    assert "per_tx_cap_exceeded" in await _gate_says(maker, redis, Decimal("0.3000000001"))


async def test_a_day_of_a_decimal_limit_takes_exactly_it_and_reads_used_up(paying, balances):
    maker, redis = paying
    await _owner_sets(maker, BUYER, max_per_day=0.3)
    assert await _gate_says(maker, redis, Decimal("0.3")) is None
    await _owner_sets(maker, BUYER, max_per_day=2.2)
    await _admitted(maker, BUYER, Decimal("2.2"))
    out = await _answer(maker)
    assert (out["day"]["limit"], out["day"]["left"], out["can_send_now"]) == (2.2, 0.0, 0.0), out["summary"]


async def test_a_permit_issued_with_a_decimal_budget_pays_exactly_it(gate, balances):
    from agentvault_registry.routers import agent_delegation_api as api
    from tests import _audit_log_table
    maker, _redis = gate
    async with maker() as s:
        await _audit_log_table.make(await s.connection())   # the two routes keep their words in the audit log
        await s.commit()
    await _role(maker, AUTHOR, "trader")
    async with maker() as s:
        body = api.IssueIn(holder_agent_did=BUYER, caveats=api.CaveatsIn(permissions=["teg.transfer"]), budget_total=0.3)
        made = await api.issue_capability(body, issuer=await _agent_row(s, AUTHOR), db=s)
    async with maker() as s:
        paid = await api.consume_capability(api.ConsumeIn(token=made["token"], amount=0.3), holder=await _agent_row(s, BUYER), db=s)
    assert (paid["status"], paid["budget_remaining"]) == ("exhausted", 0.0), paid
    assert (await _answer(maker))["permits"] == [], "a used-up permit is no longer listed"
    async with maker() as s:
        mine = await api.my_capabilities(agent=await _agent_row(s, BUYER), db=s)
    assert [(t["status"], t["budget_remaining"]) for t in mine["tokens"]] == [("exhausted", 0.0)]


async def test_the_amount_that_asks_a_person(paying, balances):
    maker, redis = paying
    await _policy(maker, require_approval_above=5)
    out = await _check(maker, redis, 5, "approval", "approval")
    assert out["asks_a_person"] == {"above": 5.0, "who": "your owner"}
    assert out["summary"] == "You can send up to 5 AVT at a time. Above 5, your owner decides."


async def test_the_hour(paying, balances):
    maker, redis = paying
    await _policy(maker, rate_per_hour=2)
    out = await _answer(maker)
    assert (out["hour"]["limit"], out["hour"]["used"], out["hour"]["left"]) == (2, 0, 2) and out["can_send_now"] > 0
    assert await _gate_says(maker, redis, Decimal(1)) is None
    from agentvault_registry.agent_authz import hour_bucket
    redis.n[f"ironkey:spendrate:pol:{BUYER}:{hour_bucket()}"] = 2
    out = await _check(maker, redis, 0, "hour", "rate_per_hour_exceeded")
    assert "free again at " in out["summary"], out["summary"]


async def test_the_organizations_ceiling(paying, balances):
    maker, redis = paying
    await _policy(maker, max_per_tx=9)
    await _organization(maker, BUYER, '{"org_spend_ceiling_avt": 6}')
    out = await _check(maker, redis, 6, "per_payment", "Org spend ceiling exceeded")
    assert out["per_payment"] == {"amount": 6.0, "whose": "your organization"}


async def test_a_compliance_packs_threshold(paying, balances, monkeypatch):
    maker, redis = paying
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "enforce")
    await _organization(maker, BUYER, '{"compliance_packs": {"board": {"approval_thresholds": '
                                      '{"payment_amount": 40, "mode": "enforce"}}}}')
    out = await _check(maker, redis, Decimal("39.999999"), "approval", "compliance pack")
    assert out["asks_a_person"] == {"from": 40.0, "who": "the organization's owner"}
    assert out["summary"].endswith("From 40 on, the organization's owner decides."), out["summary"]


async def test_a_permit_and_the_permit_above_it(gate, balances):
    maker, redis = gate
    await _role(maker, AUTHOR, "trader")
    await _role(maker, PROVIDER, "trader")
    await _permit(maker, 1, PARENT, AUTHOR, PROVIDER, caveats='{"permissions": ["teg.transfer"]}', budget=20, spent=16)
    await _permit(maker, 2, TOKEN, PROVIDER, BUYER, parent=1, budget=10,
                  caveats='{"permissions": ["teg.transfer"], "max_per_tx": 8}')
    out = await _check(maker, redis, 4, "permit_budget", "budget", token=TOKEN)
    assert out["under_permit"] == 2
    held = out["permits"]
    assert [(p["id"], p["from"], p["budget_left"], p["max_per_payment"]) for p in held] == [(2, PROVIDER, 4.0, 8.0)]
    assert TOKEN not in str(out) and agent_delegation.hash_token(TOKEN) not in str(out), "never the token"


async def test_a_permits_limit_for_one_payment(gate, balances):
    maker, redis = gate
    await _role(maker, AUTHOR, "trader")
    await _permit(maker, 3, TOKEN, AUTHOR, BUYER, caveats='{"permissions": ["teg.transfer"], "max_per_tx": 3}', budget=50)
    await _check(maker, redis, 3, "per_payment", "Capability caveat violation", token=TOKEN)


async def test_a_permit_that_is_refused(gate, balances):
    maker, redis = gate
    await _role(maker, BUYER, "trader")
    out = await _check(maker, redis, 0, "permit", "unknown_token", token=TOKEN)
    assert "refused (unknown_token)" in out["summary"]


async def test_a_grant_the_caller_acts_under(paying, balances):
    maker, redis = paying
    await _sql(maker, "CREATE TABLE agent_delegation_credentials (id VARCHAR(40) PRIMARY KEY, issuer_did VARCHAR, "
                      "delegate_did VARCHAR, caveats JSONB, revoked_at TIMESTAMPTZ, received_at TIMESTAMPTZ)")
    await _sql(maker, "INSERT INTO agent_delegation_credentials VALUES ('g1', 'did:theprotocol:far', :d, "
                      "CAST('{\"max_per_tx\": 7}' AS JSONB), NULL, now())", d=BUYER)
    await _check(maker, redis, 7, "per_payment", "Delegation caveat violation", act="agent:did:theprotocol:far")


async def test_a_helper_and_the_wallet_that_pays_for_it(gate, balances, monkeypatch):
    maker, redis = gate
    monkeypatch.setenv("SPAWN_WALLET_ANCHOR_MODE", "on")
    await _role(maker, AUTHOR, "trader")
    await _permit(maker, 4, TOKEN, AUTHOR, BUYER, caveats='{"permissions": ["teg.transfer"], "anchored": true, "max_per_tx": 50}',
                  budget=500)
    await _policy(maker, did=AUTHOR, require_approval_above=4, max_per_tx=20, counterparty_mode="allowlist",
                  counterparty_allow=[PROVIDER])
    out = await _check(maker, redis, 4, "per_payment", "that wallet", token=TOKEN)
    assert out["paid_from"] == AUTHOR and out["balance"] is None and out["held"] is None, "the wallet's account is not shown"
    assert out["receivers"]["allow"] is None and PROVIDER not in str(out["receivers"]), "nor the wallet's receivers"
    assert "wallet that pays" in out["receivers"]["words"]
    assert out["asks_a_person"] is None, "nobody can be asked in the wallet's name"


async def test_the_receivers_the_currency_and_the_place(paying, balances):
    maker, redis = paying
    await _policy(maker, counterparty_mode="allowlist", counterparty_allow=[])
    await _check(maker, redis, 0, "receivers", "counterparty_not_allowlisted")
    await _policy(maker, allowed_currencies=["USD"])
    await _check(maker, redis, 0, "currency", "currency_not_allowed")
    await _policy(maker, geo_allow=["somewhere-else"])
    await _check(maker, redis, 0, "place", "geo_not_allowed")


async def test_no_role_that_may_pay(gate, balances):
    maker, _ = gate
    out = await _answer(maker)
    assert out["can_send_now"] == 0 and out["limited_by"] == "role", out["summary"]
    assert {"act": "teg.transfer", "because": "needs a role"}.items() <= next(c for c in out["cannot"]
                                                                           if c["act"] == "teg.transfer").items()
    door = security.require_agent_permission("teg.transfer")
    async with maker() as s:
        agent = (await s.execute(select(models.Agent).where(models.Agent.did == BUYER))).scalar_one()
        with pytest.raises(HTTPException) as refused:
            await door(request=_request(), current_agent=agent, agent_info={}, db=s)
    assert refused.value.status_code == 403


# ── all together ──────────────────────────────────────────────────────────────────────────────────────────────────

async def test_all_limits_together_the_smallest_counts(paying, balances):
    maker, redis = paying
    await _policy(maker, max_per_tx=9, max_per_day=12, require_approval_above=8, rate_per_hour=5)
    await _organization(maker, BUYER, '{"org_spend_ceiling_avt": 7}')
    await _admitted(maker, BUYER, 7)
    out = await _check(maker, redis, 5, "day", "per_day_cap_exceeded")
    assert out["per_payment"]["amount"] == 7.0 and out["asks_a_person"]["above"] == 8.0
    assert out["summary"] == "You can send up to 5 AVT more today, 5 at a time.", "nothing is left to ask over"


# ── the account: balance, fee, hold ───────────────────────────────────────────────────────────────────────────────

async def test_the_balance_less_the_fee(paying, balances):
    maker, _ = paying
    balances[BUYER] = Decimal(10)
    out = await _answer(maker)
    x = Decimal(str(out["can_send_now"]))
    rate = out["fee"]["rate_percent"]
    from agentvault_registry.services.transaction_fee_service import TransactionFeeService as Fees
    assert rate > 0 and out["limited_by"] == "balance" and out["balance"] == 10.0
    assert x + Fees.fee_at(x, rate) <= 10 < x + STEP + Fees.fee_at(x + STEP, rate), (x, rate)
    assert out["fee"]["example"] == {"amount": float(x), "fee": float(Fees.fee_at(x, rate))}


async def test_a_hold_on_the_account(paying):
    maker, _ = paying
    ends = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)

    async def hold(n, amount, mode="enforce"):
        async with maker() as s:
            s.add(models.AgentFundsHold(teg_hold_id=f"h{n}", agent_did=BUYER, purse_did=BUYER, amount=amount, source="admin",
                                        mode=mode, reason="r", placed_by=1, place_presence="totp", place_act_id=f"a{n}",
                                        expires_at=ends))
            await s.commit()
    await hold(1, None, mode="shadow")
    assert (await _answer(maker))["held"] is None, "a hold in trial binds nothing"
    await hold(2, Decimal(90))
    out = await _answer(maker)
    assert out["held"] == {"whole_account": False, "amount": 90.0} and 9 < out["can_send_now"] <= 10, out
    await hold(3, None)
    out = await _answer(maker)
    assert out["can_send_now"] == 0 and out["limited_by"] == "hold" and "a hold is on the account" in out["summary"]


# ── not enforced, and not known ───────────────────────────────────────────────────────────────────────────────────

async def test_under_shadow_nothing_refuses_and_it_says_so(paying, balances, monkeypatch):
    maker, redis = paying
    monkeypatch.setenv("AGENT_RBAC_MODE", "shadow")
    await _policy(maker, max_per_tx=5, max_per_day=6)
    out = await _answer(maker)
    assert out["enforced"] is False and out["limited_by"] == "balance" and out["can_send_now"] > 90
    assert out["per_payment"]["amount"] == 5.0 and out["day"]["limit"] == 6.0, "the limits are still said"
    assert out["summary"].startswith("Spend limits are not enforced on this registry now. You can send up to "), out["summary"]
    assert await _gate_says(maker, redis, Decimal(str(out["can_send_now"]))) is None


async def test_an_hour_that_can_not_be_read_is_not_zero_and_not_free(paying, balances, monkeypatch):
    maker, redis = paying
    await _policy(maker, rate_per_hour=5)
    from agentvault_registry.background_tasks import leader

    async def gone():
        return None
    monkeypatch.setattr(leader, "get_redis", gone)
    out = await _answer(maker)
    assert out["can_send_now"] is None and out["not_known"] == ["hour"] and out["hour"] is None
    assert out["summary"] == "The hour's count can not be read now; payments may be refused."
    assert await _gate_says(maker, redis, Decimal(1)) is not None, "under enforce the gate refuses then"


async def test_a_ledger_that_does_not_answer(paying, balances):
    maker, _ = paying
    balances[BUYER] = None
    out = await _answer(maker)
    assert out["can_send_now"] is None and out["balance"] is None and "balance" in out["not_known"]
    assert "can not be read now" in out["summary"]


async def test_a_rest_under_the_smallest_payment_is_nothing(paying, balances):
    """The ledger takes no payment under 0.01: a rest of the day under it is not promised."""
    maker, _ = paying
    await _policy(maker, max_per_day=1)
    await _admitted(maker, BUYER, Decimal("0.9906"))
    out = await _answer(maker)
    assert (out["can_send_now"], out["limited_by"], out["day"]["left"]) == (0.0, "day", 0.0094), out["summary"]
    assert out["summary"].startswith("You can send nothing now: what is left (0.0094) is less than the smallest payment, 0.01; "
                                     "0.9906 AVT comes back at "), out["summary"]
    await _sql(maker, "UPDATE agent_spend_admitted SET amount = 0.99")
    assert (await _answer(maker))["can_send_now"] == 0.01


@pytest.mark.parametrize("limit, code, sentence", [
    ({"require_approval_above": 0}, "approval", "Every payment waits for your owner's yes."),
    ({"max_per_tx": 0}, "per_payment", "You can send nothing now: your own policy allows 0 for one payment."),
    ({"max_per_day": 0}, "day", "You can send nothing now: your own policy allows 0 a day."),
    ({"require_approval_above": Decimal("0.005")}, "approval", "Every payment waits for your owner's yes."),
])
async def test_a_limit_of_nothing_is_said_as_what_it_is(paying, balances, limit, code, sentence):
    maker, _ = paying
    await _policy(maker, **limit)
    out = await _answer(maker)
    assert (out["can_send_now"], out["limited_by"], out["summary"]) == (0.0, code, sentence)


async def test_a_pack_that_holds_every_payment_says_who_is_waited_for(paying, balances, monkeypatch):
    maker, _ = paying
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "enforce")
    await _organization(maker, BUYER, '{"compliance_packs": {"board": {"approval_thresholds": '
                                      '{"payment_amount": 0, "mode": "enforce"}}}}')
    out = await _answer(maker)
    assert (out["can_send_now"], out["summary"]) == (0.0, "Every payment waits for the organization's owner's yes."), out


async def test_a_ledger_that_hangs_is_waited_for_three_seconds(paying, balances, monkeypatch):
    from agentvault_registry.routers import teg_integration
    maker, _ = paying

    async def _hang(agent):
        await asyncio.sleep(60)
    monkeypatch.setattr(teg_integration, "get_teg_balance", _hang)
    started = time.monotonic()
    out = await _answer(maker)
    assert what_may_i.BALANCE_WAIT_SECONDS == 3.0 and 2.5 < time.monotonic() - started < 8
    assert out["can_send_now"] is None and "balance" in out["not_known"]


async def test_the_five_fields_do_not_depend_on_the_new_part(gate, balances, monkeypatch):
    """A payment client starts only on an answer: a new part that fails takes nothing of the old ones with it."""
    from agentvault_registry.routers import agent_authz_api
    maker, _ = gate
    await _role(maker, BUYER, "client")
    await _policy(maker, max_per_tx=5)

    async def _fails(db, agent, **kw):
        await db.execute(text("SELECT no_such_column"))          # leaves the transaction unusable
    monkeypatch.setattr(what_may_i, "limits_now", _fails)
    async with maker() as s:
        agent = (await s.execute(select(models.Agent).where(models.Agent.did == BUYER))).scalar_one()
        out = await agent_authz_api.get_my_authz(request=_request(), current_agent=agent, agent_info={}, db=s)
        assert (await s.execute(text("SELECT 1"))).scalar_one() == 1
    assert (out["agent_did"], out["mode"], out["roles"], out["spend_policy"]["max_per_tx"]) == (BUYER, "enforce", ["client"], 5.0)
    assert (out["can_send_now"], out["not_known"]) == (None, ["limits"]) and "payments may be refused" in out["summary"]


async def test_the_owners_block_stays_as_it_was_and_the_answer_stands_beside_it(gate, balances):
    """TheProtocol Proxy reads these five before a payment."""
    from agentvault_registry.routers import agent_authz_api
    maker, _ = gate
    await _role(maker, BUYER, "client")
    await _policy(maker, max_per_tx=5, max_per_day=20, allowed_currencies=["AVT"])
    async with maker() as s:
        agent = (await s.execute(select(models.Agent).where(models.Agent.did == BUYER))).scalar_one()
        out = await agent_authz_api.get_my_authz(request=_request(), current_agent=agent, agent_info={}, db=s)
    assert (out["agent_did"], out["mode"], out["roles"]) == (BUYER, "enforce", ["client"])
    assert "teg.transfer" in out["effective_permissions"]
    assert out["spend_policy"]["max_per_tx"] == 5.0 and out["spend_policy"]["max_per_day"] == 20.0
    assert out["can_send_now"] == 5.0 and out["mandates"] == {"needed_for": [], "held": []} and out["permits"] == []
    assert out["not_known"] == []
