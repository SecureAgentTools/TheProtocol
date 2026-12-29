"""V0682 82-S2 (F1): an agent suspended on its own is suspended everywhere, as the bulk levers suspend it.

The single-agent suspend (POST /admin/enforcement/agents/{did}/suspend, the console's Suspend and the MCP suspendAgent
tool) only marked the agent suspended in the registry: its TEG account stayed active, its mTLS identity stayed valid and
other frames' TEGs kept taking units for it. The bulk levers and the developer cascade run coordinated suspension
(services/coordinated_suspension): the registry flip, the mTLS revoke, the TEG account's suspension and the cross-TEG
block. The single suspend and reinstate now run the same, and so does the enforcement policy's top level, which
suspended the agent the same registry-only way (found beside F1).

Through the real route functions on a REAL Postgres; the four levers' far ends are recorders (the TEG, the cross-TEG
blocklist, SPIRE). RED on v0681/cut3 (3ccdaaf61): the single suspend and reinstate and the level-4 suspension call
none of the levers. Controls: the owner hears of each flip once (no second webhook or push from the two paths), a
revoked agent is not reinstated.

Skipped unless DISPUTES_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import asyncio
import os
import uuid
from types import SimpleNamespace

import pytest

DB = os.environ.get("DISPUTES_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres it may wipe: set DISPUTES_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402


@pytest.fixture
async def world(monkeypatch):
    from agentvault_registry.models import Base
    from tests._doubles import StrictEmitter
    engine = create_async_engine(DB, pool_size=4)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    emitter = StrictEmitter()
    monkeypatch.setattr("agentvault_registry.event_emitter.get_event_emitter", lambda: emitter)
    calls = []

    async def teg_suspend(did, reason, duration_hours=8760):
        calls.append(("teg_suspend", did))
        return True

    async def teg_reinstate(did):
        calls.append(("teg_reinstate", did))
        return True

    async def cross_teg(did, blocked, reason=""):
        calls.append(("cross_teg_block" if blocked else "cross_teg_unblock", did))
        return True

    def spire_delete(did):
        calls.append(("spire_delete", did))

    def spire_register(did):
        calls.append(("spire_register", did))
        return f"spiffe://test.local/agent/{did.rsplit(':', 1)[-1]}"

    async def card_patch(*a, **k):
        return None

    async def webhook(event, payload, dids, **k):
        calls.append(("webhook", event, tuple(dids)))

    async def push(event, dids, **k):
        calls.append(("push", event, tuple(dids)))

    from agentvault_registry.services import coordinated_suspension as cs
    monkeypatch.setattr(cs, "_teg_suspend", teg_suspend)
    monkeypatch.setattr(cs, "_teg_reinstate", teg_reinstate)
    monkeypatch.setattr(cs, "_cross_teg_set_block", cross_teg)
    # 89-MT14: agent_mtls and revocation_drill bind the agent_spire names by import; imported before the stand-ins go in,
    # neither keeps one after this test (test_spire_stand_ins_leave_nothing_89mt14)
    from agentvault_registry.background_tasks import revocation_drill as _binds_spire_a  # noqa: F401
    from agentvault_registry.routers import agent_mtls as _binds_spire_b  # noqa: F401
    monkeypatch.setattr("agentvault_registry.services.agent_spire.delete_agent_spire_entry", spire_delete)
    monkeypatch.setattr("agentvault_registry.services.agent_spire.register_agent_spire_entry", spire_register)
    monkeypatch.setattr("agentvault_registry.routers.agent_mtls._patch_agent_card_mtls", card_patch)
    monkeypatch.setattr("agentvault_registry.background_tasks.reactor_helpers.dispatch_webhook_for_agents", webhook)
    monkeypatch.setattr("agentvault_registry.background_tasks.push_notify.notify_agent_owners", push)
    yield SimpleNamespace(maker=async_sessionmaker(engine, expire_on_commit=False), calls=calls, emitter=emitter)
    await engine.dispose()


async def _seed(maker, *, mtls=True, status="active", enforcement_status="active", offenses=0):
    from agentvault_registry.models import Agent, Developer, EnforcementAction
    async with maker() as s:
        owner = Developer(name="owner", email=f"o{uuid.uuid4().hex[:6]}@test.local", hashed_password="x",
                          is_verified=True)
        admin = Developer(name="admin", email=f"a{uuid.uuid4().hex[:6]}@test.local", hashed_password="x",
                          is_verified=True, is_admin=True)
        s.add_all([owner, admin])
        await s.flush()
        did = f"did:theprotocol:test:agent-{uuid.uuid4().hex[:8]}"
        s.add(Agent(did=did, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x",
                    creator_developer_id=owner.id, status=status, enforcement_status=enforcement_status,
                    mtls_enabled=mtls, spiffe_id=f"spiffe://test.local/agent/{did[-8:]}" if mtls else None))
        for _ in range(offenses):
            s.add(EnforcementAction(id=f"ea_{uuid.uuid4().hex[:10]}", agent_did=did, action_type="warn",
                                    trigger="dispute_ruling", trigger_reference="earlier", status="executed",
                                    escalation_level=1, policy_version=0))
        await s.commit()
        return did, admin.id


async def _admin(s, admin_id):
    from agentvault_registry.models import Developer
    return await s.get(Developer, admin_id)


async def _agent(maker, did):
    async with maker() as s:
        row = (await s.execute(text("SELECT status, enforcement_status, mtls_enabled FROM agents WHERE did = :d"),
                               {"d": did})).one()
        return tuple(row)


async def _settle():
    for _ in range(5):
        await asyncio.sleep(0)


def _levers(calls, did):
    return [c[0] for c in calls if c[0] in ("teg_suspend", "teg_reinstate", "cross_teg_block", "cross_teg_unblock",
                                             "spire_delete", "spire_register") and c[1] == did]


async def test_the_single_suspend_pulls_every_lever(world):
    from agentvault_registry.routers import enforcement_admin as ea
    did, admin_id = await _seed(world.maker)
    async with world.maker() as s:
        out = await ea.suspend_agent(agent_did=did, request=ea.SuspendRequest(reason="fraud reported by a buyer"),
                                     db=s, admin=await _admin(s, admin_id))
    await _settle()
    assert sorted(_levers(world.calls, did)) == ["cross_teg_block", "spire_delete", "teg_suspend"], world.calls
    assert await _agent(world.maker, did) == ("suspended", "suspended", False)
    assert out["enforcement_status"] == "suspended" and out.get("levers", {}).get("teg") == "suspended", out
    async with world.maker() as s:
        n = (await s.execute(text("SELECT count(*) FROM enforcement_actions WHERE agent_did = :d AND action_type = "
                                  "'suspend' AND trigger = 'admin_manual' AND status = 'executed'"), {"d": did})).scalar()
    assert n == 1


async def test_the_single_reinstate_pulls_every_lever(world):
    from agentvault_registry.routers import enforcement_admin as ea
    did, admin_id = await _seed(world.maker)
    async with world.maker() as s:
        await ea.suspend_agent(agent_did=did, request=ea.SuspendRequest(reason="fraud reported by a buyer"),
                               db=s, admin=await _admin(s, admin_id))
    world.calls.clear()
    async with world.maker() as s:
        out = await ea.reinstate_agent(agent_did=did, request=ea.ReinstateRequest(reason="cleared after review"),
                                       db=s, admin=await _admin(s, admin_id))
    await _settle()
    assert sorted(_levers(world.calls, did)) == ["cross_teg_unblock", "spire_register", "teg_reinstate"], world.calls
    assert await _agent(world.maker, did) == ("active", "active", True)
    assert out["enforcement_status"] == "active" and out.get("levers", {}).get("teg") == "reinstated", out


async def test_the_owner_hears_of_each_flip_once(world):
    from agentvault_registry.routers import enforcement_admin as ea
    did, admin_id = await _seed(world.maker)
    async with world.maker() as s:
        await ea.suspend_agent(agent_did=did, request=ea.SuspendRequest(reason="fraud reported by a buyer"),
                               db=s, admin=await _admin(s, admin_id))
    async with world.maker() as s:
        await ea.reinstate_agent(agent_did=did, request=ea.ReinstateRequest(reason="cleared after review"),
                                 db=s, admin=await _admin(s, admin_id))
    await _settle()
    told = [c[:2] for c in world.calls if c[0] in ("webhook", "push")]
    for one in (("webhook", "agent.status_changed"), ("webhook", "agent.suspended"), ("push", "agent.suspended"),
                ("webhook", "agent.reinstated"), ("push", "agent.reinstated")):
        n = told.count(one)
        if one == ("webhook", "agent.status_changed"):
            assert n == 2, (one, told)          # once for the suspension, once for the reinstatement
        else:
            assert n == 1, (one, told)


async def test_the_enforcement_policys_top_level_suspends_through_every_lever(world):
    from agentvault_registry.services.enforcement_engine import get_enforcement_engine
    did, _ = await _seed(world.maker, offenses=3)
    async with world.maker() as s:
        action = await get_enforcement_engine().evaluate_dispute_outcome(db=s, defendant_did=did, dispute_id="d-4",
                                                                         disputed_amount=0)
    await _settle()
    assert action.escalation_level == 4
    assert sorted(_levers(world.calls, did)) == ["cross_teg_block", "spire_delete", "teg_suspend"], world.calls
    assert await _agent(world.maker, did) == ("suspended", "suspended", False)


async def test_control_a_revoked_agent_is_not_reinstated(world):
    from agentvault_registry.routers import enforcement_admin as ea
    did, admin_id = await _seed(world.maker, status="revoked", enforcement_status="revoked", mtls=False)
    async with world.maker() as s:
        with pytest.raises(HTTPException) as e:
            await ea.reinstate_agent(agent_did=did, request=ea.ReinstateRequest(reason="try to bring it back"),
                                     db=s, admin=await _admin(s, admin_id))
    assert e.value.status_code == 400
    await _settle()
    assert _levers(world.calls, did) == [] and await _agent(world.maker, did) == ("revoked", "revoked", False)
