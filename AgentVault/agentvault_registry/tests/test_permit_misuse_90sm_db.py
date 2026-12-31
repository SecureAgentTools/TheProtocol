"""90-SM: the brake that ends a permit counts a call outside what the permit was GIVEN, not one that its issuer can no longer
back; a tool outside it is counted with the holder's name. On a real Postgres, enforcement on.

Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://..., its name starting test_)."""
from __future__ import annotations

import json
import os
import types

import pytest

if not os.environ.get("FIRMS_TEST_DB"):
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402

from tests.test_chat_erase_90er_db import AGENT, maker  # noqa: E402,F401
from tests.test_spend_limits_89lh_db import _Redis  # noqa: E402
from agentvault_registry import agent_delegation, database, models, security  # noqa: E402
from agentvault_registry.background_tasks import leader  # noqa: E402

PERMIT = "att_a-permit-of-the-test"
HELPER = "did:theprotocol:sbx.example:helper-90sm"


@pytest.fixture()
async def permit(maker, monkeypatch):
    """Bo's agent gave a helper a permit for teg.transfer and for one tool; `issuer` holds what Bo's agent may do today."""
    redis = _Redis()

    async def _get():
        return redis
    monkeypatch.setattr(leader, "get_redis", _get)
    monkeypatch.setattr(database, "AsyncSessionLocal", maker)
    monkeypatch.setenv("AGENT_RBAC_MODE", "enforce")
    monkeypatch.setenv("AGENT_DELEGATION_MODE", "enforce")
    monkeypatch.setenv("CAPABILITY_CIRCUIT_BREAKER_ENABLED", "true")
    issuer = {"teg.transfer", "staking.manage"}

    async def _issuer(db, did):
        return set(issuer)
    monkeypatch.setattr(agent_delegation, "issuer_effective", _issuer)
    async with maker() as s:
        s.add(models.Agent(did=HELPER, client_id="c-90sm", hashed_client_secret="x", creator_developer_id=2, status="active"))
        await s.flush()
        await s.execute(text(
            "INSERT INTO agent_capability_tokens (token_hash, token_prefix, issuer_agent_did, holder_agent_did, depth, "
            "caveats, budget_spent, uses, status, expires_at) VALUES (:h, 'att_', :i, :w, 0, CAST(:c AS JSONB), 0, 0, "
            "'issued', now() + interval '1 day')"),
            {"h": agent_delegation.hash_token(PERMIT), "i": AGENT, "w": HELPER,
             "c": json.dumps({"permissions": ["teg.transfer"], "tools": ["theprotocol_getMyBalance"]})})
        await s.commit()
    return types.SimpleNamespace(maker=maker, issuer=issuer)


async def _call(permit, right):
    """One request at a route that asks for `right`, the permit presented. The refusal's status, or None."""
    request = types.SimpleNamespace(headers={"X-Capability-Token": PERMIT}, state=types.SimpleNamespace())
    async with permit.maker() as s:
        try:
            await security.require_agent_permission(right)(request=request, current_agent=types.SimpleNamespace(did=HELPER),
                                                           agent_info={}, db=s)
        except HTTPException as exc:
            return exc.status_code
    return None


async def _door(permit, right):
    """The same at a door that signs the agent in without a right and takes units."""
    request = types.SimpleNamespace(headers={"X-Capability-Token": PERMIT}, state=types.SimpleNamespace())
    async with permit.maker() as s:
        try:
            await security.read_presented_permit(s, request, HELPER, right)
        except HTTPException as exc:
            return exc.status_code
    return None


async def _state(permit):
    async with permit.maker() as s:
        return (await s.execute(text("SELECT status FROM agent_capability_tokens WHERE holder_agent_did = :w"), {"w": HELPER})).scalar()


@pytest.mark.parametrize("call", [_call, _door])
async def test_after_the_issuer_lost_a_right_the_helpers_calls_are_refused_and_the_permit_lives(permit, call):
    assert await call(permit, "teg.transfer") is None                     # the control: it carries the right today
    permit.issuer.discard("teg.transfer")
    assert [await call(permit, "teg.transfer") for _ in range(6)] == [403] * 6
    assert await _state(permit) in ("issued", "active")


@pytest.mark.parametrize("call", [_call, _door])
async def test_five_calls_outside_the_permits_own_text_end_it(permit, call):
    assert [await call(permit, "staking.manage") for _ in range(5)] == [403] * 5       # the issuer may; the permit does not say it
    assert await _state(permit) == "revoked"


async def test_a_tool_outside_the_permit_is_counted_under_the_holders_name(permit, monkeypatch):
    from agentvault_registry.mcp import server
    name = next(n for n in ("theprotocol_getRegistryCard", "theprotocol_getNetworkHealth") if n in server.TOOL_DISPATCH)
    result, _ = await server._handle_tools_call(name, {"capability_token": PERMIT}, None)
    assert "outside its scope" in json.dumps(result), result
    async with permit.maker() as s:
        rows = (await s.execute(text("SELECT actor_id FROM security_audit_logs WHERE action = 'ironkey.capability_misuse'"))).all()
    assert [r[0] for r in rows] == [HELPER], rows
