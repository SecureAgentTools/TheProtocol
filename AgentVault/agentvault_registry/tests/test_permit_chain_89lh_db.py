"""89-LH: a permit holds up the whole chain it was derived through, and a presented permit is read or refused, on a real Postgres.

What a derived permit may do is what every issuer above it may do now, and a debit counts against every permit above it, all
or nothing; a permit whose parent no longer stands conveys nothing; a bound nothing reads is refused; a permit presented
where none is read is refused; a permit with no holder is derived from by whoever has the token and not by whoever knows its
number; a clamp ends direct grants too; an approved amount is offered again only to the same agent, receiver and unit.

Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://..., its name starting with test_).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import types
from decimal import Decimal

import pytest

if not os.environ.get("FIRMS_TEST_DB"):
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402

from tests import _audit_log_table  # noqa: E402
from tests.test_spend_doors_v0669_db import (AUTHOR, BUYER, _contract_template, _count, _workflow_template, money,  # noqa: E402,F401
                                             world)
from tests.test_spend_doors_v0669_db import _agent as _agent_row  # noqa: E402
from tests.test_spend_limits_89lh_db import PROVIDER, _policy, _spend, gate, venue  # noqa: E402,F401

from agentvault_registry import agent_delegation as capmod  # noqa: E402

GIVEN = "exchange.trade"                       # a permission no agent holds without a grant


async def _grant(maker, did, permission=GIVEN):
    async with maker() as s:
        await s.execute(text("INSERT INTO agent_role_grants (agent_did, grant_type, value) VALUES (:d, 'permission', :p)"),
                        {"d": did, "p": permission})
        await s.commit()


async def _ungrant(maker, did):
    async with maker() as s:
        await s.execute(text("DELETE FROM agent_role_grants WHERE agent_did = :d"), {"d": did})
        await s.commit()


async def _permit(maker, issuer, holder=None, parent=None, *, budget=None, max_uses=None, caveats=None, depth=0, unit="AVT"):
    plain = capmod.generate_token()
    async with maker() as s:
        row = (await s.execute(text(
            "INSERT INTO agent_capability_tokens (token_hash, token_prefix, issuer_agent_did, holder_agent_did, parent_token_id, "
            "depth, caveats, budget_total, budget_spent, currency, max_uses, uses, status, expires_at) VALUES "
            "(:h, :p, :i, :o, :par, :dp, CAST(:c AS JSONB), :b, 0, :u, :m, 0, 'issued', now() + interval '1 hour') RETURNING id"),
            {"h": capmod.hash_token(plain), "p": plain[:12], "i": issuer, "o": holder, "par": parent, "dp": depth,
             "c": json.dumps(caveats or {"permissions": [GIVEN]}), "b": budget, "m": max_uses, "u": unit})).first()
        await s.commit()
    return row.id, plain


async def _chain(maker, **root):
    """BUYER gives AUTHOR, AUTHOR gives PROVIDER, PROVIDER derives once more: (root, child, grandchild) as (id, token)."""
    top = await _permit(maker, BUYER, AUTHOR, **root)
    mid = await _permit(maker, AUTHOR, PROVIDER, top[0], depth=1)
    low = await _permit(maker, PROVIDER, None, mid[0], depth=2)
    return top, mid, low


async def _spent(maker, token_id):
    async with maker() as s:
        r = (await s.execute(text("SELECT budget_spent, uses FROM agent_capability_tokens WHERE id = :i"), {"i": token_id})).first()
    return Decimal(str(r.budget_spent)), r.uses


async def _set(maker, token_id, sql):
    async with maker() as s:
        await s.execute(text(f"UPDATE agent_capability_tokens SET {sql} WHERE id = :i"), {"i": token_id})
        await s.commit()


# --- the debit up the chain -------------------------------------------------------------------------------------------------------

async def test_a_debit_counts_against_every_permit_above_it(world):
    top, mid, low = await _chain(world, budget=100)
    async with world() as s:
        assert await capmod.debit_chain(s, low[0], Decimal("7")) is True
        await s.commit()
    for permit in (top, mid, low):
        assert await _spent(world, permit[0]) == (Decimal("7"), 1)


@pytest.mark.parametrize("which,change", [
    (0, "budget_total = 5"), (0, "max_uses = 0"), (0, "status = 'revoked', revoked_at = now()"), (0, "status = 'exhausted'"),
    (0, "expires_at = now() - interval '1 second'"), (1, "budget_total = 5"), (1, "status = 'revoked', revoked_at = now()"),
], ids=["root_budget", "root_uses", "root_revoked", "root_exhausted", "root_expired", "parent_budget", "parent_revoked"])
async def test_one_permit_of_the_chain_that_cannot_take_it_stops_the_whole_debit(world, which, change):
    top, mid, low = await _chain(world)
    await _set(world, (top, mid)[which][0], change)
    async with world() as s:
        assert await capmod.debit_chain(s, low[0], Decimal("7")) is False
        await s.commit()
    for permit in (top, mid, low):
        assert await _spent(world, permit[0]) == (Decimal("0"), 0), "nothing was written anywhere"


async def test_two_spends_at_once_cannot_both_take_the_parents_last_budget(world):
    top = await _permit(world, BUYER, AUTHOR, budget=10)
    one = await _permit(world, AUTHOR, PROVIDER, top[0], depth=1)
    two = await _permit(world, AUTHOR, PROVIDER, top[0], depth=1)
    async with world() as first, world() as second:
        assert await capmod.debit_chain(first, one[0], Decimal("7")) is True          # not committed yet
        other = asyncio.create_task(capmod.debit_chain(second, two[0], Decimal("7")))
        await asyncio.sleep(0.5)
        assert not other.done(), "the second spend waits for the first"
        await first.commit()
        assert await asyncio.wait_for(other, 5) is False
        await second.commit()
    assert await _spent(world, top[0]) == (Decimal("7"), 1)
    assert await _spent(world, two[0]) == (Decimal("0"), 0)


async def test_the_gate_debits_the_chain_and_refuses_at_the_parents_budget(gate):
    maker, _ = gate
    top, mid, low = await _chain(maker, budget=10)
    for did in (BUYER, AUTHOR, PROVIDER):
        await _grant(maker, did)
    await _policy(maker, did=PROVIDER)
    async with maker() as s:
        cap, why = await capmod.resolve_capability(s, low[1], PROVIDER)
    assert why is None
    request = types.SimpleNamespace(headers={"X-Capability-Token": low[1]}, state=types.SimpleNamespace(ironkey_capability=cap))
    assert await _spend(maker, 7, receiver=AUTHOR, request=request, did=PROVIDER) is None
    assert await _spent(maker, top[0]) == (Decimal("7"), 1)
    assert "capability" in await _spend(maker, 7, receiver=AUTHOR, request=request, did=PROVIDER)
    assert await _spent(maker, top[0]) == (Decimal("7"), 1) and await _spent(maker, low[0]) == (Decimal("7"), 1)


# D6-154: a permit consumed once explicitly ('active') still pays on a money path, while its budget, its uses, its revocation
# and the exhausted status still bind it. (These cases ran on SQLite until the debit became one statement over the chain.)
@pytest.mark.parametrize("state,max_uses,pays", [
    ("status = 'active', budget_spent = 1, uses = 1", None, True),
    ("status = 'issued'", None, True),
    ("status = 'active', budget_spent = 10, uses = 1", None, False),
    ("status = 'active', budget_spent = 1, uses = 3", 3, False),
    ("status = 'exhausted', budget_spent = 10, uses = 1", None, False),
    ("status = 'revoked', revoked_at = now()", None, False),
], ids=["active", "fresh", "budget_spent", "uses_spent", "exhausted", "revoked"])
async def test_a_permit_already_debited_still_pays_while_it_is_live(gate, state, max_uses, pays):
    maker, _ = gate
    token_id, _plain = await _permit(maker, AUTHOR, BUYER, budget=10, max_uses=max_uses)
    await _set(maker, token_id, state)
    await _policy(maker)
    spent, uses = await _spent(maker, token_id)
    request = types.SimpleNamespace(headers={}, state=types.SimpleNamespace(ironkey_capability={"id": token_id, "caveats": {}}))
    answer = await _spend(maker, 1, request=request)
    if pays:
        assert answer is None
        assert await _spent(maker, token_id) == (spent + 1, uses + 1)
    else:
        assert "exhausted" in answer
        assert await _spent(maker, token_id) == (spent, uses)


# --- the rights up the chain ------------------------------------------------------------------------------------------------------

async def test_a_derived_permit_holds_only_what_every_issuer_above_it_still_holds(world):
    top, mid, low = await _chain(world)
    for did in (BUYER, AUTHOR, PROVIDER):
        await _grant(world, did)
    async with world() as s:
        cap, why = await capmod.resolve_capability(s, low[1], BUYER)
    assert why is None and GIVEN in cap["permissions"]
    await _ungrant(world, BUYER)                                                      # the first issuer loses it
    async with world() as s:
        cap, why = await capmod.resolve_capability(s, low[1], BUYER)
    assert why is None and GIVEN not in cap["permissions"], cap["permissions"]


@pytest.mark.parametrize("change,why", [
    ("status = 'exhausted'", "parent_status_exhausted"),
    ("status = 'revoked', revoked_at = now()", "parent_status_revoked"),
    ("expires_at = now() - interval '1 second'", "parent_expired"),
])
async def test_a_permit_whose_parent_no_longer_stands_conveys_nothing(world, change, why):
    top, mid, low = await _chain(world)
    await _set(world, top[0], change)
    async with world() as s:
        cap, reason = await capmod.resolve_capability(s, low[1], BUYER)
    assert cap is None and reason == why


async def test_a_permit_that_carries_a_bound_nothing_reads_is_not_honoured(world):
    _, plain = await _permit(world, BUYER, AUTHOR, caveats={"permissions": [], "operations": ["ipo"]})
    async with world() as s:
        cap, why = await capmod.resolve_capability(s, plain, AUTHOR)
    assert cap is None and why == "caveat_not_read:operations"


# --- a presented permit is read or refused ----------------------------------------------------------------------------------------

def _request(token=None, **state):
    return types.SimpleNamespace(headers={"X-Capability-Token": token} if token else {}, state=types.SimpleNamespace(**state))


@pytest.mark.parametrize("token", ["att_" + "0" * 64, "eyJ.not.ours", "plain"])
async def test_a_presented_permit_that_does_not_resolve_is_refused_and_never_ignored(gate, token):
    from agentvault_registry import security
    maker, _ = gate
    async with maker() as s:
        with pytest.raises(HTTPException) as e:
            await security.read_presented_permit(s, _request(token), BUYER, "teg.transfer")
    assert e.value.status_code == 403
    check = security.require_agent_permission("teg.transfer")
    async with maker() as s:
        with pytest.raises(HTTPException) as e:
            await check(_request(token), types.SimpleNamespace(did=BUYER), {}, s)
    assert e.value.status_code == 403 and "Capability token rejected" in e.value.detail


async def test_a_permit_read_for_a_door_rides_on_the_request_and_is_asked_for_that_permission(gate):
    from agentvault_registry import security
    maker, _ = gate
    await _grant(maker, BUYER)
    _, plain = await _permit(maker, BUYER, AUTHOR)
    request = _request(plain)
    async with maker() as s:
        await security.read_presented_permit(s, request, AUTHOR, GIVEN)
    assert request.state.ironkey_capability["issuer_did"] == BUYER
    async with maker() as s:
        with pytest.raises(HTTPException) as e:
            await security.read_presented_permit(s, _request(plain), AUTHOR, "teg.transfer_xreg")
    assert "does not carry teg.transfer_xreg" in e.value.detail


async def test_a_spend_door_that_read_no_permit_refuses_one_that_was_presented(gate, monkeypatch):
    maker, _ = gate
    await _policy(maker)
    assert "it is not read here" in await _spend(maker, 3, request=_request("att_" + "0" * 64))
    assert await _spend(maker, 3, request=_request()) is None
    for mode in ("shadow", "off"):
        monkeypatch.setenv("AGENT_DELEGATION_MODE", mode)
        assert await _spend(maker, 3, request=_request("att_" + "0" * 64)) is None, mode


# --- only these listings, at the market -------------------------------------------------------------------------------------------

async def test_the_market_asks_the_permits_listings_before_an_order_and_a_launch_buy(venue):
    from agentvault_registry.routers import exchange as ex
    maker, _, _ = venue
    await _policy(maker, max_per_tx=1)        # a listing the permit names gets as far as the owner's limit
    agent = types.SimpleNamespace(did=BUYER)

    async def refusal(only, route):
        cap = {"id": 1, "caveats": {"resources_listings": only}}
        request = types.SimpleNamespace(headers={}, state=types.SimpleNamespace(ironkey_capability=cap))
        async with maker() as s:
            with pytest.raises(HTTPException) as e:
                if route == "order":
                    body = ex.PlaceOrderRequest(listing="EX", side="buy", order_type="market", qty=3)
                    await ex.place_order.__wrapped__(body, request, agent, s, None)
                else:
                    await ex.ipo_buy.__wrapped__("ex", ex.IpoBuyRequest(qty=1), request, agent, s, None)
        return str(e.value.detail)

    for route in ("order", "launch"):
        assert "this permit trades only ['OTHER']" in await refusal(["OTHER"], route), route
        assert "per_tx_cap_exceeded" in await refusal(["lst-1"], route), route


# --- a permit at the doors that sign an agent in without a permission -------------------------------------------------------------

async def _buy_contract(s, maker, tid, request):
    from agentvault_registry.routers import contract_templates as CT
    await _contract_template(maker, tid, 8)
    return await CT.purchase_template(tid, agent=await _agent_row(maker, BUYER), db=s, request=request)


async def _buy_workflow(s, maker, tid, request):
    from agentvault_registry.routers import workflow_templates as WT
    await _workflow_template(maker, tid, 8)
    out = await WT.purchase_template(tid, agent=await _agent_row(maker, BUYER), db=s, request=request)
    if getattr(out, "status_code", 200) == 403:
        raise HTTPException(403, json.loads(out.body).get("message") or str(json.loads(out.body)))
    return out


async def _post(s, maker, tid, request):
    from agentvault_registry.routers import guild
    return await guild.post_order(guild.OrderPostIn(title=tid, bounty=8), await _agent_row(maker, BUYER), s, request)


@pytest.mark.parametrize("door,permission,unit", [(_buy_contract, "contracts.engage", "ECU"), (_buy_workflow, "contracts.engage", "ECU"),
                                                  (_post, "contracts.engage", "AVT")],
                         ids=["contract_template", "workflow_template", "guild_post"])
async def test_a_spend_at_the_door_counts_against_the_permit_and_stops_at_its_budget(gate, money, monkeypatch, door, permission, unit):
    maker, _ = gate
    monkeypatch.setenv("GUILD_ENABLED", "true")
    await _grant(maker, PROVIDER, permission)
    await _grant(maker, BUYER, permission)
    token_id, plain = await _permit(maker, PROVIDER, BUYER, budget=10, unit=unit, caveats={"permissions": [permission]})
    async with maker() as s:
        await door(s, maker, "tpl_first", _request(plain))
    assert await _spent(maker, token_id) == (Decimal("8"), 1)
    async with maker() as s:
        with pytest.raises(HTTPException) as e:
            await door(s, maker, "tpl_second", _request(plain))
    assert e.value.status_code == 403 and "capability" in str(e.value.detail), e.value.detail
    assert await _spent(maker, token_id) == (Decimal("8"), 1)


# --- deriving ---------------------------------------------------------------------------------------------------------------------

@pytest.fixture()
def no_audit_table(monkeypatch):
    """This rig has no audit table; the real writer would roll the derived permit back with its own row."""
    from agentvault_registry.routers import agent_delegation_api as api

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(api, "log_ironkey_action", nothing)


def _agent(did):
    return types.SimpleNamespace(did=did, creator_developer_id=2)


async def _derive(maker, parent_id, who, *, token=None, **body):
    from agentvault_registry.routers import agent_delegation_api as api
    async with maker() as db:
        return await api.attenuate_capability(
            parent_id, api.AttenuateIn(caveats=api.CaveatsIn(permissions=[]), **body), holder=_agent(who), db=db, request=_request(token))


async def test_a_permit_with_no_holder_is_derived_from_with_the_token_and_not_with_its_number(world, no_audit_table):
    top, plain = await _permit(world, BUYER, None, budget=50)
    for token in (None, "att_" + "0" * 64):
        with pytest.raises(HTTPException) as e:
            await _derive(world, top, AUTHOR, token=token)
        assert e.value.status_code == 403
    assert (await _derive(world, top, AUTHOR, token=plain))["parent_token_id"] == top
    assert (await _derive(world, top, BUYER))["parent_token_id"] == top               # its issuer needs none


async def test_a_derived_permit_can_name_who_may_present_it(world, no_audit_table):
    top, _ = await _permit(world, BUYER, AUTHOR)
    child = await _derive(world, top, AUTHOR, holder_agent_did=PROVIDER)
    async with world() as s:
        assert (await capmod.resolve_capability(s, child["token"], PROVIDER))[1] is None
        assert (await capmod.resolve_capability(s, child["token"], BUYER))[1] == "holder_mismatch"


# --- a parent's own numbers, its hour, and the phone's meter -----------------------------------------------------------------------

@pytest.mark.parametrize("which,change,why", [
    (0, "budget_total = 5, budget_spent = 5", "parent_budget_exhausted"),
    (1, "budget_total = 5, budget_spent = 5", "parent_budget_exhausted"),
    (0, "max_uses = 2, uses = 2", "parent_uses_exhausted"),
    (1, "max_uses = 2, uses = 2", "parent_uses_exhausted"),
], ids=["root_budget", "parent_budget", "root_uses", "parent_uses"])
async def test_a_parent_with_nothing_left_stops_its_child_though_it_still_reads_live(world, which, change, why):
    top, mid, low = await _chain(world)
    for did in (BUYER, AUTHOR, PROVIDER):
        await _grant(world, did)
    async with world() as s:
        cap, said = await capmod.resolve_capability(s, low[1], PROVIDER)
    assert said is None and GIVEN in cap["permissions"], said
    await _set(world, (top, mid)[which][0], change)
    async with world() as s:
        assert await capmod.resolve_capability(s, low[1], PROVIDER) == (None, why)


async def test_siblings_share_the_hour_their_parent_names(gate):
    maker, _ = gate
    top = await _permit(maker, BUYER, AUTHOR, caveats={"permissions": [GIVEN], "rate_per_hour": 1})
    one = await _permit(maker, AUTHOR, PROVIDER, top[0], depth=1)
    two = await _permit(maker, AUTHOR, PROVIDER, top[0], depth=1)
    for did in (BUYER, AUTHOR, PROVIDER):
        await _grant(maker, did)
    await _policy(maker, did=PROVIDER)

    async def pay(permit):
        async with maker() as s:
            cap, why = await capmod.resolve_capability(s, permit[1], PROVIDER)
        assert why is None and cap["rates"] == [(top[0], 1)], (why, cap)
        request = types.SimpleNamespace(headers={"X-Capability-Token": permit[1]}, state=types.SimpleNamespace(ironkey_capability=cap))
        return await _spend(maker, 1, receiver=AUTHOR, request=request, did=PROVIDER)
    assert await pay(one) is None
    assert "payments in the current hour" in await pay(two)
    assert await _spent(maker, top[0]) == (Decimal("1"), 1)


async def test_the_phone_meters_with_the_one_debit(world):
    from agentvault_registry.routers import phone_fabric
    top, mid, low = await _chain(world, budget=3)
    async with world() as s:
        await phone_fabric._debit(s, low[0], Decimal("2"))
        await s.commit()
    for permit in (top, mid, low):
        assert await _spent(world, permit[0]) == (Decimal("2"), 1)
    async with world() as s:          # more than the root has left: refused, nothing written
        with pytest.raises(HTTPException) as e:
            await phone_fabric._debit(s, low[0], Decimal("2"))
        assert e.value.status_code == 403
        await s.commit()
    assert await _spent(world, low[0]) == (Decimal("2"), 1)
    await _set(world, low[0], "status = 'revoked', revoked_at = now()")
    async with world() as s:          # a revoked permit is not written back to live
        with pytest.raises(HTTPException):
            await phone_fabric._debit(s, low[0], Decimal("1"))
        await s.commit()
    async with world() as s:
        assert (await s.execute(text("SELECT status FROM agent_capability_tokens WHERE id = :i"), {"i": low[0]})).scalar() == "revoked"


async def test_the_debit_that_takes_the_last_of_a_permit_ends_it(world):
    top, mid, low = await _chain(world, budget=10)
    one = await _permit(world, BUYER, AUTHOR, max_uses=1)
    async with world() as s:
        assert await capmod.debit_permit(s, low[0], Decimal("4")) is True
        assert await capmod.debit_permit(s, one[0], Decimal("4")) is True
        await s.commit()
    async with world() as s:
        rows = dict((await s.execute(text("SELECT id, status FROM agent_capability_tokens"))).fetchall())
    assert rows[low[0]] == "active" and rows[one[0]] == "exhausted"


# --- the clamp and the approved amounts -------------------------------------------------------------------------------------------

async def test_a_clamp_ends_what_was_granted_directly_too(world, monkeypatch):
    from agentvault_registry.routers import agent_authz_api as authz
    async with world() as s:
        await _audit_log_table.make(await s.connection())   # the audit log has a metadata of its own
        await s.commit()
    await _grant(world, BUYER)
    await _policy(world, max_per_tx=50)
    async with world() as s:
        await authz.admin_clamp_agent(BUYER, authz.ClampIn(zero_cap=True), current=types.SimpleNamespace(id=1), db=s)
    assert await _count(world, f"SELECT count(*) FROM agent_role_grants WHERE agent_did = '{BUYER}' AND grant_type = 'permission'") == 0
    async with world() as s:
        row = (await s.execute(text("SELECT details, actor_id FROM security_audit_logs WHERE action = 'ironkey.authz_clamp' "
                                    "AND target_id = :d"), {"d": BUYER})).one()
    said = row.details if isinstance(row.details, dict) else json.loads(row.details)
    assert row.actor_id == "1" and said["zero_cap"] is True and said["spend_policy_before"]["max_per_tx"] == 50.0
    assert {"type": "permission", "value": GIVEN, "expires_at": None} in said["grants_before"], said


async def test_only_this_agents_unused_approvals_to_this_receiver_in_this_unit_are_offered_again(gate):
    from agentvault_registry.services import spend_approvals
    maker, _ = gate
    rows = [("a1", BUYER, "5", "AVT", PROVIDER, "approved", 600), ("a2", BUYER, "6", "AVT", PROVIDER, "approved", 600),
            ("a3", BUYER, "7", "AVT", PROVIDER, "consumed", 600), ("a4", BUYER, "8", "AVT", PROVIDER, "approved", -600),
            ("a5", BUYER, "9", "BVT", PROVIDER, "approved", 600), ("a6", BUYER, "10", "AVT", AUTHOR, "approved", 600),
            ("a7", AUTHOR, "11", "AVT", PROVIDER, "approved", 600), ("a8", BUYER, "12", "AVT", PROVIDER, "pending", 600)]
    now = dt.datetime.now(dt.timezone.utc)
    async with maker() as s:
        for i, (rid, did, amount, unit, receiver, status, ttl) in enumerate(rows):
            await s.execute(text(
                "INSERT INTO agent_spend_approvals (id, agent_did, developer_id, action, amount, currency, counterparty_did, status, "
                "expires_at, resolved_at) VALUES (:i, :d, 1, 'spend', CAST(:a AS NUMERIC), :c, :r, :st, :e, :at)"),
                {"i": rid, "d": did, "a": amount, "c": unit, "r": receiver, "st": status, "e": now + dt.timedelta(seconds=ttl),
                 "at": now - dt.timedelta(seconds=len(rows) - i)})
        await s.commit()
    assert await spend_approvals.approved_amounts(BUYER, PROVIDER, "AVT") == [Decimal("5"), Decimal("6")]
    assert await spend_approvals.approved_amounts(BUYER, PROVIDER, "AVT", limit=1) == [Decimal("5")]
