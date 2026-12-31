"""89-LH commit 4, the stop (design paper DESIGN_89LH): a stop reaches everything that is not yet somebody else's right, on a
REAL Postgres through the routes' and workers' own functions.

A stop is a suspension, a freeze, a revocation of the agent, or the revocation of the mandate or permit a promise was made under.
Each rule both ways: a contract offer nobody accepted, a payment token nobody verified, a verified one (it waits, and ends when its
payer is revoked), resting buys and stop orders of the market; and authorize counting the payer's open tokens.

Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE. Skipped, never silently passed.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import os
import types
from decimal import Decimal

import pytest

if not os.environ.get("FIRMS_TEST_DB"):
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402

from tests.test_spend_doors_v0669_db import AUTHOR, BUYER, _accept, _agent, _contract, _count, money, world  # noqa: E402,F401
from tests.test_spend_limits_89lh_db import gate, venue  # noqa: E402,F401

PROVIDER = "did:theprotocol:provider-0669"
CANNOT = "The client cannot commit units at the moment"
NOW = dt.datetime.now(dt.timezone.utc)

# 91-MT: a deadline is read at its use, so a run longer than its offset cannot outlive it (NOW stays the one instant of the past rows)
def _now():
    return dt.datetime.now(dt.timezone.utc)



async def _do(maker, sql, **params):
    async with maker() as s:
        await s.execute(text(sql), params)
        await s.commit()


async def _stop(maker, did=BUYER, column="status", value="suspended"):
    assert column in ("status", "enforcement_status")
    await _do(maker, f"UPDATE agents SET {column} = :v WHERE did = :d", v=value, d=did)


async def _lift(maker, did=BUYER):
    await _do(maker, "UPDATE agents SET status = 'active', enforcement_status = 'active' WHERE did = :d", d=did)


async def _mandate(maker, mid="lm_89lh", status="signed", agent=BUYER):
    from agentvault_registry import models
    async with maker() as s:
        s.add(models.LiabilityMandate(id=mid, developer_id=1, agent_did=agent, tier="T1", scope=[], status=status,
                                      presence_method="totp", authority_snapshot={}, content_hash="0" * 64))
        await s.commit()
    return mid


async def _permit(maker, status="active", issuer=BUYER, holder=BUYER, tag="a"):
    from agentvault_registry import models
    async with maker() as s:
        row = models.AgentCapabilityToken(token_hash=f"h-{tag}", token_prefix=f"ct_{tag}", issuer_agent_did=issuer, holder_agent_did=holder,
                                          depth=0, caveats={}, budget_spent=Decimal("0"), uses=0, status=status,
                                          expires_at=_now() + dt.timedelta(hours=1))
        s.add(row)
        await s.commit()
        return row.id


# --- 1. a contract offer nobody has accepted --------------------------------------------------------------------------------------

async def _v2_accept(maker, cid, provider=PROVIDER):
    from agentvault_registry.routers import contracts_v2 as C2
    async with maker() as s:
        return await C2.accept_as(s, cid, provider)


async def _refused_cannot(maker, call, money, cid):
    with pytest.raises(HTTPException) as e:
        await call
    assert (e.value.status_code, e.value.detail) == (409, CANNOT), e.value.detail
    assert money.deposits == [], money.deposits
    assert await _count(maker, "SELECT status FROM contracts WHERE id = :c", c=cid) == "offered"
    assert await _count(maker, "SELECT provider_did FROM contracts WHERE id = :c", c=cid) is None


@pytest.mark.parametrize("column", ["status", "enforcement_status"])
async def test_a_stopped_client_is_not_drawn_on_and_the_offer_comes_back_when_the_stop_is_lifted(world, money, column):
    await _contract(world, "ctr_s", 4)
    await _stop(world, column=column)
    await _refused_cannot(world, _v2_accept(world, "ctr_s"), money, "ctr_s")
    await _lift(world)
    await _v2_accept(world, "ctr_s")
    assert [d[:2] for d in money.deposits] == [(BUYER, Decimal("4"))]


async def test_an_offer_made_under_a_mandate_ends_with_the_mandate(world, money):
    await _mandate(world)
    await _contract(world, "ctr_m", 4)
    await _do(world, "UPDATE contracts SET mandate_id = 'lm_89lh' WHERE id = 'ctr_m'")
    await _do(world, "UPDATE liability_mandates SET status = 'revoked' WHERE id = 'lm_89lh'")
    await _refused_cannot(world, _v2_accept(world, "ctr_m"), money, "ctr_m")
    # an expiry is no stop: what was promised while the mandate ran stands
    await _do(world, "UPDATE liability_mandates SET status = 'expired' WHERE id = 'lm_89lh'")
    await _v2_accept(world, "ctr_m")
    assert len(money.deposits) == 1


async def test_an_offer_made_under_a_permit_ends_with_the_permit_or_with_its_issuer(world, money):
    permit = await _permit(world, issuer=AUTHOR, holder=BUYER)
    await _contract(world, "ctr_p", 4)
    await _do(world, "UPDATE contracts SET permit_id = :p WHERE id = 'ctr_p'", p=permit)
    await _stop(world, AUTHOR)   # the one who gave the permit is stopped
    await _refused_cannot(world, _v2_accept(world, "ctr_p"), money, "ctr_p")
    await _lift(world, AUTHOR)
    await _do(world, "UPDATE agent_capability_tokens SET status = 'revoked' WHERE id = :p", p=permit)
    await _refused_cannot(world, _v2_accept(world, "ctr_p"), money, "ctr_p")
    await _do(world, "UPDATE agent_capability_tokens SET status = 'exhausted' WHERE id = :p", p=permit)
    await _v2_accept(world, "ctr_p")
    assert len(money.deposits) == 1


async def test_the_legacy_accept_asks_the_same(world, money, monkeypatch):
    await _contract(world, "ctr_l", 4)
    await _stop(world)
    await _refused_cannot(world, _accept(world, "ctr_l", monkeypatch), money, "ctr_l")
    await _lift(world)
    await _accept(world, "ctr_l", monkeypatch)
    assert len(money.deposits) == 1


async def test_two_accepts_and_a_freeze_give_one_outcome(world, money):
    await _contract(world, "ctr_2", 4)
    await _stop(world)
    both = await asyncio.gather(_v2_accept(world, "ctr_2", PROVIDER), _v2_accept(world, "ctr_2", AUTHOR), return_exceptions=True)
    assert [getattr(r, "status_code", r) for r in both] == [409, 409] and money.deposits == [], both
    await _lift(world)
    for n in range(5):
        cid = f"ctr_r{n}"
        await _contract(world, cid, 4)
        before = len(money.deposits)
        got = await asyncio.gather(_v2_accept(world, cid, PROVIDER), _v2_accept(world, cid, AUTHOR), _stop(world),
                                   return_exceptions=True)
        won = [r for r in got[:2] if not isinstance(r, BaseException)]
        assert len(won) <= 1 and len(money.deposits) - before == len(won), got
        assert (await _count(world, "SELECT provider_did FROM contracts WHERE id = :c", c=cid) is not None) == bool(won), got
        await _lift(world)


async def test_the_ledgers_refusal_of_a_stopped_account_tells_the_provider_nothing_of_why(world, money, monkeypatch):
    """The registry's row reads live and the ledger's account is suspended: the accept answers as for any stop."""
    from agentvault_registry.services import escrow

    async def refused(did, amount, ref, *a, **k):
        raise escrow.EscrowError(403, "escrow deposit failed: Reason: under investigation for fraud", payer_stopped=True)
    monkeypatch.setattr(escrow, "escrow_deposit", refused)
    for cid, call in (("ctr_g2", lambda: _v2_accept(world, "ctr_g2")), ("ctr_g1", lambda: _accept(world, "ctr_g1", monkeypatch))):
        await _contract(world, cid, 4)
        with pytest.raises(HTTPException) as e:
            await call()
        assert (e.value.status_code, e.value.detail) == (409, CANNOT), e.value.detail
        assert await _count(world, "SELECT status FROM contracts WHERE id = :c", c=cid) == "offered"
        trail = await _count(world, "SELECT string_agg(payload::text, ' ') FROM contract_events WHERE contract_id = :c", c=cid)
        assert "the units were not taken" in trail and "fraud" not in trail, trail


async def test_a_stopped_hand_draws_on_its_principal_no_longer(world, money, monkeypatch):
    from agentvault_registry.routers import contracts_v2 as C2

    async def principal(db, agent, request):
        return BUYER

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(C2, "_require_enabled", lambda: None)
    monkeypatch.setattr(C2, "_party_of_record", principal)
    hand = await _agent(world, AUTHOR)
    monkeypatch.setattr(C2.cs, "webhook", lambda *a, **k: None)
    body = C2.ContractCreateIn(title="A job", total_amount=Decimal("3"), currency="AVT")
    request = types.SimpleNamespace(headers={}, state=types.SimpleNamespace(), url=types.SimpleNamespace(path="/api/v1/contracts/v2"))
    async with world() as s:
        out = await C2.create_contract_v2(body, request, hand, s)
    assert (out["client_did"], await _count(world, "SELECT hand_did FROM contracts")) == (BUYER, AUTHOR)
    await _stop(world, AUTHOR)
    await _refused_cannot(world, _v2_accept(world, out["id"]), money, out["id"])
    await _refused_cannot(world, _accept(world, out["id"], monkeypatch), money, out["id"])
    await _lift(world, AUTHOR)
    await _v2_accept(world, out["id"])
    assert [d[0] for d in money.deposits] == [BUYER]


async def test_no_contract_answer_carries_what_it_was_made_under(world, money, monkeypatch):
    from agentvault_registry.routers import contracts_v2 as C2
    await _mandate(world)
    await _contract(world, "ctr_q", 4)
    await _do(world, "UPDATE contracts SET mandate_id = 'lm_89lh', permit_id = 7, hand_did = :h WHERE id = 'ctr_q'", h=AUTHOR)
    monkeypatch.setattr(C2, "_require_enabled", lambda: None)
    async with world() as s:
        listed = (await C2.list_open_offers(db=s))["items"]
    assert [i["id"] for i in listed] == ["ctr_q"]
    assert not {"mandate_id", "permit_id", "hand_did"} & set(listed[0]), listed[0]


async def test_a_draft_made_under_what_was_revoked_is_not_published(world, monkeypatch):
    from agentvault_registry.routers import contracts_v2 as C2
    monkeypatch.setattr(C2, "_require_enabled", lambda: None)
    monkeypatch.setattr(C2.cs, "emit", lambda *a, **k: None)
    monkeypatch.setattr(C2.cs, "webhook", lambda *a, **k: None)
    await _mandate(world)
    permit = await _permit(world)
    buyer = await _agent(world, BUYER)
    request = types.SimpleNamespace(headers={}, state=types.SimpleNamespace(), url=types.SimpleNamespace(path="/x"))

    async def draft(cid, **under):
        await _contract(world, cid, 4)
        await _do(world, "UPDATE contracts SET status = 'draft', mandate_id = :m, permit_id = :p WHERE id = :c",
                  c=cid, m=under.get("mandate"), p=under.get("permit"))

    async def publish(cid):
        async with world() as s:
            return await C2.offer_contract(cid, request, buyer, s)
    await draft("ctr_d1", mandate="lm_89lh")
    await draft("ctr_d2", permit=permit)
    await draft("ctr_d3")
    await _do(world, "UPDATE liability_mandates SET status = 'revoked' WHERE id = 'lm_89lh'")
    await _do(world, "UPDATE agent_capability_tokens SET status = 'revoked' WHERE id = :p", p=permit)
    for cid in ("ctr_d1", "ctr_d2"):
        with pytest.raises(HTTPException) as e:
            await publish(cid)
        assert e.value.status_code == 409 and "was revoked" in e.value.detail, e.value.detail
        assert await _count(world, "SELECT status FROM contracts WHERE id = :c", c=cid) == "draft"
    await _stop(world)
    with pytest.raises(HTTPException) as e:
        await publish("ctr_d3")
    assert (e.value.status_code, e.value.detail) == (409, CANNOT)
    await _lift(world)
    assert (await publish("ctr_d3"))["status"] == "offered"
    with pytest.raises(HTTPException) as e:
        await publish("ctr_d3")
    assert e.value.detail == "Contract is offered, not draft"


# --- what a new promise is written with -------------------------------------------------------------------------------------------

async def test_a_mandate_and_a_permit_are_written_on_the_offer(world, money, monkeypatch):
    from agentvault_registry.routers import contracts_v2 as C2
    from agentvault_registry.services import liability

    async def passed(*a, **k):
        return "lm_89lh"

    async def principal(db, agent, request):
        return BUYER
    monkeypatch.setattr(liability, "check_liability_gate", passed)   # asked where a hand binds its principal
    monkeypatch.setattr(C2, "_party_of_record", principal)
    monkeypatch.setattr(C2, "_require_enabled", lambda: None)
    monkeypatch.setattr(C2.cs, "webhook", lambda *a, **k: None)
    request = types.SimpleNamespace(headers={}, state=types.SimpleNamespace(ironkey_capability={"id": 77}),
                                    url=types.SimpleNamespace(path="/api/v1/contracts/v2"))
    hand = await _agent(world, AUTHOR)
    body = C2.ContractCreateIn(title="A job", total_amount=Decimal("3"), currency="AVT", provider_did=PROVIDER)
    async with world() as s:
        await C2.create_contract_v2(body, request, hand, s)
    assert await _count(world, "SELECT mandate_id FROM contracts") == "lm_89lh"
    assert await _count(world, "SELECT permit_id FROM contracts") == 77


# --- 2. a payment token ----------------------------------------------------------------------------------------------------------

async def _token(maker, tok, *, status="authorized", caller=BUYER, payee=PROVIDER, amount="2", ttl=600, **more):
    from agentvault_registry import models
    from agentvault_registry.routers import a2a_payment as ap
    async with maker() as s:
        row = models.A2APaymentAuthorization(caller_did=caller, target_agent_did=payee, amount=Decimal(amount), token_hash=ap._hash_token(tok),
                                             token_prefix=tok[:12], status=status, idempotency_key=f"a2a-pay-{tok}",
                                             expires_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=ttl), **more)
        s.add(row)
        await s.commit()
        return row.id


async def _verify(maker, tok):
    from agentvault_registry.routers import a2a_payment as ap
    async with maker() as s:
        return await ap.verify_payment(ap.VerifyRequest(token=tok), db=s)


async def _status(maker, tid):
    return await _count(maker, "SELECT status FROM a2a_payment_authorizations WHERE id = :i", i=tid)


async def test_a_token_is_not_verified_while_its_payer_is_stopped_and_is_once_it_is_lifted(world):
    tid = await _token(world, "apt_stop_0001")
    await _stop(world)
    said = await _verify(world, "apt_stop_0001")
    assert (said.valid, said.error) == (False, CANNOT), said
    assert await _status(world, tid) == "authorized"
    await _lift(world)
    assert (await _verify(world, "apt_stop_0001")).valid is True
    assert await _status(world, tid) == "consumed"


async def test_a_token_is_not_verified_after_its_mandate_or_permit_was_revoked(world):
    await _mandate(world)
    permit = await _permit(world)
    under_m = await _token(world, "apt_mand_0001", mandate_id="lm_89lh")
    under_p = await _token(world, "apt_perm_0001", permit_id=permit)
    await _do(world, "UPDATE liability_mandates SET status = 'revoked' WHERE id = 'lm_89lh'")
    await _do(world, "UPDATE agent_capability_tokens SET status = 'revoked' WHERE id = :p", p=permit)
    for tok, tid in (("apt_mand_0001", under_m), ("apt_perm_0001", under_p)):
        said = await _verify(world, tok)
        assert (said.valid, said.error) == (False, CANNOT) and await _status(world, tid) == "authorized", (tok, said)


async def test_a_hands_token_is_not_verified_while_the_wallet_that_pays_is_stopped(world, monkeypatch):
    from agentvault_registry.services import funds_hold

    async def purse_of(db, did):
        return AUTHOR
    monkeypatch.setattr(funds_hold, "purse_of", purse_of)
    tid = await _token(world, "apt_hand_0001")
    await _stop(world, AUTHOR)
    said = await _verify(world, "apt_hand_0001")
    assert (said.valid, said.error) == (False, CANNOT) and await _status(world, tid) == "authorized", said
    await _lift(world, AUTHOR)
    assert (await _verify(world, "apt_hand_0001")).valid is True


async def _settle(maker, tok, monkeypatch):
    from agentvault_registry.routers import a2a_payment as ap
    from agentvault_registry.services import funds_hold, spawn_anchor
    sent = []

    async def recorded(**kw):
        sent.append(kw["auth_id"])

    async def nothing(*a, **k):
        return None

    async def itself(db, agent, request, record=True):
        return agent, agent.did
    monkeypatch.setattr(ap, "_process_settlement_async", recorded)
    monkeypatch.setattr(funds_hold, "payout_gate", nothing)
    monkeypatch.setattr(spawn_anchor, "resolve_spend_purse_agent", itself)
    buyer = await _agent(maker, BUYER)
    request = types.SimpleNamespace(headers={"Authorization": "Bearer t"}, state=types.SimpleNamespace())
    async with maker() as s:
        out = await ap.settle_payment(ap.SettleRequest(token=tok), request, buyer, s, None)
    await asyncio.sleep(0)
    return out, sent


async def test_settle_takes_no_unverified_token_whose_mandate_was_revoked_and_takes_a_verified_one(world, monkeypatch):
    await _mandate(world)
    loose = await _token(world, "apt_set_0001", mandate_id="lm_89lh")
    owed = await _token(world, "apt_set_0002", mandate_id="lm_89lh", status="consumed")
    await _do(world, "UPDATE liability_mandates SET status = 'revoked' WHERE id = 'lm_89lh'")
    with pytest.raises(HTTPException) as e:
        await _settle(world, "apt_set_0001", monkeypatch)
    assert e.value.status_code == 409 and "Nothing was paid" in e.value.detail, e.value.detail
    assert await _status(world, loose) == "authorized"
    out, sent = await _settle(world, "apt_set_0002", monkeypatch)
    assert out.status == "settling" and sent == [owed]


async def test_a_refused_transfer_of_a_stopped_payer_leaves_the_token_owed(world, monkeypatch):
    from agentvault_registry.routers import a2a_payment as ap

    async def no_transfer(*a, **k):
        return None

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(ap, "AsyncSessionLocal", world)
    monkeypatch.setattr(ap, "_settle_via_transfer", no_transfer)
    monkeypatch.setattr(ap, "_notify_payer", nothing)
    waits = await _token(world, "apt_bg_0001", status="settling", consumed_at=NOW)
    loose = await _token(world, "apt_bg_0003", status="settling")
    fails = await _token(world, "apt_bg_0002", status="settling", consumed_at=NOW)
    await _stop(world)
    await ap._process_settlement_async(waits, "jwt", PROVIDER, Decimal("2"), "m", None)
    await ap._process_settlement_async(loose, "jwt", PROVIDER, Decimal("2"), "m", None)
    assert (await _status(world, waits), await _status(world, loose)) == ("consumed", "authorized")
    await _lift(world)
    await ap._process_settlement_async(fails, "jwt", PROVIDER, Decimal("2"), "m", None)
    assert await _status(world, fails) == "failed"


async def test_a_transfer_with_no_answer_is_not_put_back_while_its_payer_is_stopped(world, monkeypatch):
    """89-LH beside 89-NE: a transfer that may have arrived stays settling. Put back to verified, it could be settled a second
    time once the stop is lifted, and a stop can outlive the 24 hours the transfer's key protects."""
    from agentvault_registry.routers import a2a_payment as ap

    async def lost(*a, **k):
        raise ap.SettlementNotKnown("no answer (ReadTimeout)")
    monkeypatch.setattr(ap, "AsyncSessionLocal", world)
    monkeypatch.setattr(ap, "_settle_via_transfer", lost)
    unsure = await _token(world, "apt_nk_0001", status="settling", consumed_at=NOW)
    await _stop(world)
    await ap._process_settlement_async(unsure, "jwt", PROVIDER, Decimal("2"), "m", None)
    assert await _status(world, unsure) == "settling"


async def _keep(maker):
    from agentvault_registry.background_tasks import a2a_payment_expiry as exp
    async with maker() as s:
        await exp._keep_stopped_tokens(s, dt.datetime.now(dt.timezone.utc))
        await s.commit()


async def _left(maker, tid):
    return await _count(maker, "SELECT EXTRACT(EPOCH FROM (expires_at - now())) FROM a2a_payment_authorizations WHERE id = :i", i=tid)


async def test_a_verified_token_waits_while_its_payer_is_stopped_and_ends_when_it_is_revoked(world, monkeypatch):
    from agentvault_registry.background_tasks import a2a_payment_expiry as exp

    async def nothing(rows):
        return None
    monkeypatch.setattr(exp, "_tell_payer_revoked", nothing)
    owed = await _token(world, "apt_keep_0001", status="consumed", ttl=60)
    loose = await _token(world, "apt_keep_0002", ttl=60)
    await _keep(world)
    assert await _left(world, owed) < 120, "a live payer's token runs out as any does"
    await _stop(world)
    await _keep(world)
    assert await _left(world, owed) > 3000, "a stopped payer's verified token is moved on"
    assert await _left(world, loose) < 120, "one nobody verified is still a promise"
    await _do(world, "UPDATE a2a_payment_authorizations SET expires_at = now() + interval '60 seconds' WHERE id = :i", i=owed)
    await _stop(world, value="revoked")
    await _keep(world)
    assert await _status(world, owed) == "failed"
    assert await _count(world, "SELECT end_reason FROM a2a_payment_authorizations WHERE id = :i", i=owed) == "payer_revoked"
    assert (await _verify(world, "apt_keep_0001")).error == "Token status: failed (payer_revoked)"


# --- authorize counts the open tokens ------------------------------------------------------------------------------------------

@pytest.fixture()
def authorize(world, monkeypatch):
    """authorize through the route's function: the gates that are not this file's subject answer yes, the payee is local, no fee."""
    from agentvault_registry.routers import a2a_payment as ap
    from agentvault_registry.services import regulated_transfers, spawn_anchor

    async def nothing(*a, **k):
        return None

    async def no_fee(*a, **k):
        return Decimal("0")

    async def local(*a, **k):
        return True

    async def itself(db, agent, request, record=True):
        return agent, agent.did
    monkeypatch.setattr(ap._rb, "gate", nothing)
    monkeypatch.setattr(ap._ep, "gate", nothing)
    monkeypatch.setattr(ap._xr, "admit", nothing)
    monkeypatch.setattr(ap._xr, "promise", nothing)
    monkeypatch.setattr(ap, "enforce_agent_spend", nothing)
    monkeypatch.setattr(ap, "_is_local_agent", local)
    monkeypatch.setattr(ap, "_local_settlement_fee", no_fee)
    monkeypatch.setattr(ap, "_settle_permission_refusal", nothing)
    monkeypatch.setattr(ap, "emit_or_report", nothing)
    monkeypatch.setattr(regulated_transfers, "check_commitment", nothing)
    monkeypatch.setattr(spawn_anchor, "resolve_spend_purse_agent", itself)

    async def run(amount, *, permit=None, mandate=None):
        buyer = await _agent(world, BUYER)
        request = types.SimpleNamespace(headers={"x-a2a-rail": "buy"}, url=types.SimpleNamespace(path="/x", scheme="https", netloc="r"),
                                        base_url="https://r/", state=types.SimpleNamespace(ironkey_capability={"id": permit} if permit else None))
        async with world() as s:
            return await ap.authorize_payment(ap.AuthorizeRequest(target_agent_did=PROVIDER, amount=str(amount)), request, buyer, s,
                                              None, mandate)
    return world, run, monkeypatch


async def _balance(maker, n, did=BUYER):
    await _do(maker, "UPDATE agents SET liquid_balance = :n WHERE did = :d", n=Decimal(str(n)), d=did)


async def test_open_tokens_count_against_the_balance(authorize):
    maker, run, _ = authorize
    await _balance(maker, 10)
    first = await run(8)
    with pytest.raises(HTTPException) as e:
        await run(8)
    assert e.value.status_code == 402 and "of what is there is already authorized in 1 open payment(s)" in e.value.detail, e.value.detail
    await run(2)          # what is left is left
    for status, counts in (("consumed", True), ("settling", True), ("settled", False), ("failed", False), ("released", False), ("expired", False)):
        await _do(maker, "DELETE FROM a2a_payment_authorizations WHERE id <> :i", i=first.token_id)
        await _do(maker, "UPDATE a2a_payment_authorizations SET status = :s WHERE id = :i", s=status, i=first.token_id)
        if counts:
            with pytest.raises(HTTPException):
                await run(8)
        else:
            await run(8)
    await _do(maker, "DELETE FROM a2a_payment_authorizations")
    await run(8)
    await _do(maker, "UPDATE a2a_payment_authorizations SET expires_at = now() - interval '1 second'")
    await run(8)          # one whose time ran out promises nothing


async def test_two_authorizations_at_once_cannot_take_the_same_units(authorize):
    maker, run, monkeypatch = authorize
    from agentvault_registry.routers import a2a_payment as ap
    await _balance(maker, 10)
    real = ap._promised_open

    async def slowly(db, purse):
        out = await real(db, purse)
        await asyncio.sleep(0.4)
        return out
    monkeypatch.setattr(ap, "_promised_open", slowly)
    both = await asyncio.gather(run(8), run(8), return_exceptions=True)
    assert sorted(getattr(r, "status_code", 200) for r in both) == [200, 402], both
    assert await _count(maker, "SELECT count(*) FROM a2a_payment_authorizations") == 1


async def test_a_hands_token_counts_against_the_wallet_that_pays_it(authorize):
    maker, run, _ = authorize
    await _balance(maker, 10)
    await _token(maker, "apt_purse_001", caller=AUTHOR, amount="8", purse_did=BUYER)
    with pytest.raises(HTTPException) as e:
        await run(8)
    assert e.value.status_code == 402, e.value.detail
    await _token(maker, "apt_purse_002", caller=BUYER, amount="2", purse_did=AUTHOR)   # paid by another wallet: not this one's
    await run(2)


async def test_a_token_keeps_the_permit_it_was_authorized_under(authorize):
    maker, run, monkeypatch = authorize
    from agentvault_registry.services import liability

    async def passed(*a, **k):
        return "lm_89lh"
    monkeypatch.setattr(liability, "check_liability_gate", passed)
    await _balance(maker, 10)
    out = await run(1, permit=41, mandate="lm_89lh")
    row = (await _count(maker, "SELECT permit_id FROM a2a_payment_authorizations WHERE id = :i", i=out.token_id),
           await _count(maker, "SELECT mandate_id FROM a2a_payment_authorizations WHERE id = :i", i=out.token_id),
           await _count(maker, "SELECT purse_did FROM a2a_payment_authorizations WHERE id = :i", i=out.token_id))
    assert row == (41, "lm_89lh", BUYER), row      # the wallet is recorded on every token, the payer's own too


async def test_a_hands_token_names_the_wallet_that_pays_it(authorize):
    maker, run, monkeypatch = authorize
    from agentvault_registry.routers import a2a_payment as ap
    from agentvault_registry.services import spawn_anchor

    async def wallet(db, agent, request, record=True):
        return await _agent(maker, AUTHOR), AUTHOR

    async def passes(*a, **k):
        return None
    monkeypatch.setattr(spawn_anchor, "resolve_spend_purse_agent", wallet)
    monkeypatch.setattr(ap, "_purse_refusal", passes)
    await _balance(maker, 10, AUTHOR)
    out = await run(8)
    assert await _count(maker, "SELECT purse_did FROM a2a_payment_authorizations WHERE id = :i", i=out.token_id) == AUTHOR
    with pytest.raises(HTTPException) as e:
        await run(8)
    assert e.value.status_code == 402 and "the wallet this agent spends from" in e.value.detail, e.value.detail


# --- 3. the market ---------------------------------------------------------------------------------------------------------------

async def _resting_buy(maker, oid="o-buy", agent=BUYER):
    from agentvault_registry import models
    async with maker() as s:
        s.add(models.ExchangeOrder(id=oid, listing_id="lst-1", agent_did=agent, side="buy", order_type="limit", price=Decimal("2"), qty=1,
                                   remaining=1, escrow_amount=Decimal("2.2"), status="open"))
        await s.commit()


async def test_a_stopped_buyers_resting_order_is_matched_by_nobody_and_is_ended(venue):
    maker, _, svc = venue
    await _resting_buy(maker)

    async def seen():
        async with maker() as s:
            return (await svc._best_opposite_price(s, "lst-1", "sell", AUTHOR),
                    await svc._immediately_fillable_qty(s, "lst-1", "sell", Decimal("1"), AUTHOR))
    assert await seen() == (Decimal("2"), 1)
    async with maker() as s:
        assert await svc.end_stopped_buys(s) == 0, "a live buyer's order rests"
    await _stop(maker)
    assert await seen() == (None, 0)
    async with maker() as s:
        listing = await svc._get_listing(s, "lst-1")
        from agentvault_registry import models
        taker = models.ExchangeOrder(id="o-sell", listing_id="lst-1", agent_did=AUTHOR, side="sell", order_type="limit",
                                     price=Decimal("1"), qty=1, remaining=1, status="open", tif="gtc")
        assert await svc._match(s, listing, taker, taker_cap=Decimal("1")) == []
    async with maker() as s:
        assert await svc.end_stopped_buys(s) == 1
    assert await _count(maker, "SELECT status FROM exchange_orders WHERE id = 'o-buy'") == "cancelled"


@pytest.mark.parametrize("side,stop_at,cross", [("buy", "3", "5"), ("sell", "1", "0.5")])
async def test_a_stop_order_does_not_fire_while_its_agent_is_stopped(venue, monkeypatch, side, stop_at, cross):
    maker, price, svc = venue
    async with maker() as s:
        placed = await svc.place_stop_order(s, agent_did=BUYER, listing_ref="EX", side=side, order_type="market", qty=1,
                                            stop_price=Decimal(stop_at), admit=None, admitted_agent_did=AUTHOR)
    oid = placed.order.id
    fired = []

    async def place(db, **kw):
        fired.append(kw["client_order_id"])
    monkeypatch.setattr(svc, "place_order", place)
    price["last"] = Decimal(cross)

    async def round_():
        async with maker() as s:
            return await svc.trigger_armed_stops(s)
    for who in (BUYER, AUTHOR):      # the agent it trades for, and the one that armed it
        await _stop(maker, who)
        assert await round_() == 0 and fired == [], who
        assert await _count(maker, "SELECT status FROM exchange_orders WHERE id = :i", i=oid) == "armed", who
        await _lift(maker, who)
    assert await round_() == 1 and fired == [f"stoptrig-{oid}"]


async def test_a_stop_order_of_a_revoked_agent_is_ended_with_the_reason(venue):
    maker, price, svc = venue
    async with maker() as s:
        placed = await svc.place_stop_order(s, agent_did=BUYER, listing_ref="EX", side="buy", order_type="market", qty=1,
                                            stop_price=Decimal("3"), admit=None, admitted_agent_did=BUYER)
    await _stop(maker, value="revoked")
    price["last"] = Decimal("5")
    async with maker() as s:
        assert await svc.trigger_armed_stops(s) == 0
    status, reason = (await _count(maker, "SELECT status FROM exchange_orders WHERE id = :i", i=placed.order.id),
                      await _count(maker, "SELECT reject_reason FROM exchange_orders WHERE id = :i", i=placed.order.id))
    assert status == "rejected" and "revoked" in reason, (status, reason)


# --- a used-up permit can still be revoked ------------------------------------------------------------------------------------

async def test_only_a_permit_that_could_still_be_used_asks_its_machine_to_park(world, monkeypatch):
    from agentvault_registry import agent_delegation
    from agentvault_registry.services import safe_park
    asked = []

    async def noted(db, revoked):
        asked.extend(r["holder_agent_did"] for r in revoked)
        return []
    monkeypatch.setattr(safe_park, "note_permits_revoked", noted)
    parent = await _permit(world, holder=BUYER, tag="par")
    for tag, holder, status in (("use", AUTHOR, "active"), ("spent", PROVIDER, "exhausted")):
        child = await _permit(world, holder=holder, status=status, tag=tag)
        await _do(world, "UPDATE agent_capability_tokens SET parent_token_id = :p WHERE id = :c", p=parent, c=child)
    lapsed = await _permit(world, holder=PROVIDER, tag="old")
    await _do(world, "UPDATE agent_capability_tokens SET parent_token_id = :p, expires_at = now() - interval '1 second' WHERE id = :c",
              p=parent, c=lapsed)
    async with world() as s:
        assert await agent_delegation.revoke_subtree(s, parent, "ended by its owner") == 4
        await s.commit()
    assert sorted(asked) == sorted([BUYER, AUTHOR]), asked


# --- 0337 goes up, down and up again --------------------------------------------------------------------------------------------

async def test_the_migration_adds_and_removes_its_columns(world):
    import importlib.util
    from pathlib import Path

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy.ext.asyncio import create_async_engine

    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0337_spend_admission.py"
    spec = importlib.util.spec_from_file_location("m0337_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def run(conn, step):
        with Operations.context(MigrationContext.configure(conn)):
            step()

    async def present():
        async with world() as s:
            found = set((await s.execute(text("SELECT table_name, column_name FROM information_schema.columns "
                                              "WHERE table_schema = 'public'"))).all())
        return [(t, c) for t, c, _ in module._COLUMNS if (t, c) in found]
    wanted = [(t, c) for t, c, _ in module._COLUMNS]
    engine = create_async_engine(os.environ["FIRMS_TEST_DB"])
    try:
        for step, there in ((module.downgrade, []), (module.upgrade, wanted), (module.downgrade, []), (module.upgrade, wanted),
                            (module.upgrade, wanted)):
            async with engine.begin() as conn:
                await conn.run_sync(run, step)
            assert await present() == there, step.__name__
    finally:
        await engine.dispose()

async def test_a_used_up_permit_is_revoked_too(world):
    from agentvault_registry import agent_delegation
    used = await _permit(world, status="exhausted", tag="used")
    async with world() as s:
        assert await agent_delegation.revoke_subtree(s, used, "ended by its owner") == 1
        await s.commit()
    assert await _count(world, "SELECT status FROM agent_capability_tokens WHERE id = :p", p=used) == "revoked"
