"""V0691, third cut, point 7: POST /teg/treasury/fund-agent hands the caller's Idempotency-Key on to the ledger service.

The route kept a key for 24 hours only once it had an answer. A request whose answer the registry never got from the ledger
service (a timeout, a lost connection) stored nothing, so the same key asked again, after the short claim ran out, paid a second
time. The ledger service keeps a key durably and answers a repeat without moving anything; the route now sends it one, bound to
the caller.
"""
from types import SimpleNamespace

import pytest

from agentvault_registry.routers import teg_integration as ti
from agentvault_registry.services.idempotency import cache


async def _run(monkeypatch, *, admin_id, key):
    sent = []

    async def _fund(db, request, *, actor_label, idempotency_key=None):
        sent.append(idempotency_key)
        return {"success": True, "transaction_id": "tx-1"}

    async def _lookup(scope, idempotency_key, body, *, principal):
        return None, None

    async def _store(scope, idempotency_key, body, result, *, principal):
        return None

    monkeypatch.setattr(ti, "_fund_agent_from_treasury_internal", _fund)
    monkeypatch.setattr("agentvault_registry.services.idempotency.idempotency_lookup", _lookup)
    monkeypatch.setattr("agentvault_registry.services.idempotency.idempotency_store", _store)
    req = ti.TreasuryFundAgentRequest(target_agent_did="did:theprotocol:6f1c2a9e-0b3d-4c55-9a7e-2f4d8c1b7e30", amount="1", reason="gcc_fund")
    admin = SimpleNamespace(id=admin_id, email="a@example.org")
    await ti.fund_agent_from_treasury(req, db=None, current_admin=admin, idempotency_key=key)
    return sent[0]


@pytest.mark.asyncio
async def test_the_ledger_gets_the_callers_key(monkeypatch):
    got = await _run(monkeypatch, admin_id=7, key="press-1")
    assert got == cache.caller_key(cache.developer_caller(7), "press-1")


@pytest.mark.asyncio
async def test_the_same_press_derives_the_same_key_and_another_administrator_another(monkeypatch):
    first = await _run(monkeypatch, admin_id=7, key="press-1")
    again = await _run(monkeypatch, admin_id=7, key="press-1")
    other = await _run(monkeypatch, admin_id=8, key="press-1")
    assert first and first == again and first != other


@pytest.mark.asyncio
async def test_without_a_key_none_is_sent(monkeypatch):
    assert await _run(monkeypatch, admin_id=7, key=None) is None
