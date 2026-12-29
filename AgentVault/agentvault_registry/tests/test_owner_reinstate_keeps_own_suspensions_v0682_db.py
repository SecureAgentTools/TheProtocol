"""V0682 82-S2 (F20): reinstating a developer reinstates the agents its suspension suspended, and no others.

Suspending a developer suspends its agents (the cascade, services/coordinated_suspension); reinstating the developer
reinstated EVERY suspended agent it owns, so an agent an administrator had suspended for its own reasons, or the
enforcement policy had, came back with its owner. The cascade's description promised the opposite. Each suspension
now records why it was placed (agents.suspension_source: developer, admin, enforcement), and the owner's
reinstatement lifts only the cascade's. A suspension placed before the record existed is kept (an administrator lifts
it on its own), and the response says how many were kept suspended. Found beside it: the cascade also took revoked
agents (it selected every agent not suspended), so a suspension and reinstatement of the owner made a revoked agent
active again, and the bulk suspension did the same; both leave a revoked agent revoked now.

Through the real routes (the developer's suspend and reinstate, the single and bulk agent suspends, the enforcement
engine) on a REAL Postgres; the levers' far ends are recorders. RED on F1 (da08cbfef): the owner's reinstatement
reinstates the agents suspended for their own reasons, and the revoked agent comes back active.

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

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402


@pytest.fixture
async def world(monkeypatch):
    from agentvault_registry.models import Base
    from tests import _audit_log_table
    from tests._doubles import StrictEmitter
    engine = create_async_engine(DB, pool_size=4)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
        await _audit_log_table.make(conn)
    emitter = StrictEmitter()
    monkeypatch.setattr("agentvault_registry.event_emitter.get_event_emitter", lambda: emitter)
    calls = []

    async def lever(name, did, *a, **k):
        calls.append((name, did))
        return True

    async def teg_suspend(did, reason, duration_hours=8760):
        return await lever("teg_suspend", did)

    async def teg_reinstate(did):
        return await lever("teg_reinstate", did)

    async def cross_teg(did, blocked, reason=""):
        return await lever("cross_teg_block" if blocked else "cross_teg_unblock", did)

    async def quiet(*a, **k):
        return None

    from agentvault_registry.services import coordinated_suspension as cs
    monkeypatch.setattr(cs, "_teg_suspend", teg_suspend)
    monkeypatch.setattr(cs, "_teg_reinstate", teg_reinstate)
    monkeypatch.setattr(cs, "_cross_teg_set_block", cross_teg)
    # 89-MT14: agent_mtls and revocation_drill bind the agent_spire names by import; imported before the stand-ins go in,
    # neither keeps one after this test (test_spire_stand_ins_leave_nothing_89mt14)
    from agentvault_registry.background_tasks import revocation_drill as _binds_spire_a  # noqa: F401
    from agentvault_registry.routers import agent_mtls as _binds_spire_b  # noqa: F401
    monkeypatch.setattr("agentvault_registry.services.agent_spire.delete_agent_spire_entry", lambda did: None)
    monkeypatch.setattr("agentvault_registry.services.agent_spire.register_agent_spire_entry",
                        lambda did: f"spiffe://test.local/agent/{did[-8:]}")
    monkeypatch.setattr("agentvault_registry.routers.agent_mtls._patch_agent_card_mtls", quiet)
    monkeypatch.setattr("agentvault_registry.background_tasks.reactor_helpers.dispatch_webhook_for_agents", quiet)
    monkeypatch.setattr("agentvault_registry.background_tasks.push_notify.notify_agent_owners", quiet)
    monkeypatch.setattr("agentvault_registry.background_tasks.push_notify.notify", quiet)
    yield SimpleNamespace(maker=async_sessionmaker(engine, expire_on_commit=False), calls=calls)
    await engine.dispose()


async def _seed(maker, n=1, *, statuses=None, offenses=0):
    """An owner with n agents (status per `statuses`, active by default) and an administrator."""
    from agentvault_registry.models import Agent, Developer, EnforcementAction
    async with maker() as s:
        owner = Developer(name="owner", email=f"o{uuid.uuid4().hex[:6]}@test.local", hashed_password="x",
                          is_verified=True)
        admin = Developer(name="admin", email=f"a{uuid.uuid4().hex[:6]}@test.local", hashed_password="x",
                          is_verified=True, is_admin=True)
        s.add_all([owner, admin])
        await s.flush()
        dids = []
        for i in range(n):
            st = (statuses or {}).get(i, "active")
            did = f"did:theprotocol:test:a{i}-{uuid.uuid4().hex[:8]}"
            s.add(Agent(did=did, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x",
                        creator_developer_id=owner.id, status=st, enforcement_status=st, mtls_enabled=False))
            for _ in range(offenses if i == 0 else 0):
                s.add(EnforcementAction(id=f"ea_{uuid.uuid4().hex[:10]}", agent_did=did, action_type="warn",
                                        trigger="dispute_ruling", trigger_reference="earlier", status="executed",
                                        escalation_level=1, policy_version=0))
            dids.append(did)
        await s.commit()
        return owner.id, admin.id, dids


async def _admin(s, admin_id):
    from agentvault_registry.models import Developer
    return await s.get(Developer, admin_id)


async def _status(maker, did):
    async with maker() as s:
        return (await s.execute(text("SELECT status FROM agents WHERE did = :d"), {"d": did})).scalar()


async def _suspend_owner(maker, owner_id, admin_id):
    from agentvault_registry import schemas
    from agentvault_registry.routers import admin_developers as ad
    async with maker() as s:
        return await ad.suspend_developer(developer_id=owner_id, db=s, admin=await _admin(s, admin_id),
                                          body=schemas.DeveloperSuspendRequest(reason="the owner's account is under review"))


async def _reinstate_owner(maker, owner_id, admin_id):
    from agentvault_registry.routers import admin_developers as ad
    async with maker() as s:
        out = await ad.reinstate_developer(developer_id=owner_id, db=s, admin=await _admin(s, admin_id))
    for _ in range(5):
        await asyncio.sleep(0)
    return out


async def _suspend_one(maker, did, admin_id):
    from agentvault_registry.routers import enforcement_admin as ea
    async with maker() as s:
        await ea.suspend_agent(agent_did=did, request=ea.SuspendRequest(reason="this agent sold a fake report"),
                               db=s, admin=await _admin(s, admin_id))


async def test_the_owners_reinstatement_keeps_an_agent_an_admin_suspended(world):
    owner, admin, (a_cascade, a_own) = await _seed(world.maker, 2)
    await _suspend_one(world.maker, a_own, admin)
    await _suspend_owner(world.maker, owner, admin)
    assert (await _status(world.maker, a_cascade), await _status(world.maker, a_own)) == ("suspended", "suspended")
    world.calls.clear()
    out = await _reinstate_owner(world.maker, owner, admin)
    assert await _status(world.maker, a_cascade) == "active"
    assert await _status(world.maker, a_own) == "suspended", "the owner's reinstatement lifted an admin's suspension"
    assert ("teg_reinstate", a_own) not in world.calls and ("teg_reinstate", a_cascade) in world.calls, world.calls
    assert "1 kept suspended" in (out.message or ""), out.message


async def test_an_admins_suspension_of_an_agent_the_cascade_suspended_is_kept(world):
    owner, admin, (a,) = await _seed(world.maker, 1)
    await _suspend_owner(world.maker, owner, admin)
    await _suspend_one(world.maker, a, admin)           # already suspended by the cascade: now for its own reason too
    await _reinstate_owner(world.maker, owner, admin)
    assert await _status(world.maker, a) == "suspended"


async def test_a_bulk_suspension_of_an_agent_the_cascade_suspended_is_kept(world):
    from agentvault_registry import schemas
    from agentvault_registry.routers import admin_agents as aa
    owner, admin, (a,) = await _seed(world.maker, 1)
    await _suspend_owner(world.maker, owner, admin)
    async with world.maker() as s:
        await aa.bulk_suspend_agents(body=schemas.AgentBulkSuspendRequest(agent_dids=[a], reason="a ring of fake reports"),
                                     db=s, admin=await _admin(s, admin))
    await _reinstate_owner(world.maker, owner, admin)
    assert await _status(world.maker, a) == "suspended"


async def test_the_enforcement_policys_suspension_is_kept(world):
    from agentvault_registry.services.enforcement_engine import get_enforcement_engine
    owner, admin, (a, b) = await _seed(world.maker, 2, offenses=3)
    async with world.maker() as s:
        action = await get_enforcement_engine().evaluate_dispute_outcome(db=s, defendant_did=a, dispute_id="d-4",
                                                                         disputed_amount=0)
    assert action.escalation_level == 4 and await _status(world.maker, a) == "suspended"
    await _suspend_owner(world.maker, owner, admin)
    await _reinstate_owner(world.maker, owner, admin)
    assert await _status(world.maker, a) == "suspended" and await _status(world.maker, b) == "active"


async def test_the_policys_suspension_of_an_agent_the_cascade_suspended_is_kept(world):
    from agentvault_registry.services.enforcement_engine import get_enforcement_engine
    owner, admin, (a,) = await _seed(world.maker, 1, offenses=3)
    await _suspend_owner(world.maker, owner, admin)
    async with world.maker() as s:
        await get_enforcement_engine().evaluate_dispute_outcome(db=s, defendant_did=a, dispute_id="d-4",
                                                                disputed_amount=0)
    await _reinstate_owner(world.maker, owner, admin)
    assert await _status(world.maker, a) == "suspended"


async def test_a_suspension_placed_before_the_record_is_kept(world):
    owner, admin, (a, b) = await _seed(world.maker, 2, statuses={0: "suspended"})   # no record of why
    await _suspend_owner(world.maker, owner, admin)
    out = await _reinstate_owner(world.maker, owner, admin)
    assert await _status(world.maker, a) == "suspended" and await _status(world.maker, b) == "active"
    assert "1 kept suspended" in (out.message or ""), out.message


async def test_a_revoked_agent_stays_revoked_through_its_owners_suspension_and_reinstatement(world):
    owner, admin, (a, b) = await _seed(world.maker, 2, statuses={0: "revoked"})
    await _suspend_owner(world.maker, owner, admin)
    assert await _status(world.maker, a) == "revoked", "the cascade replaced a revocation with a suspension"
    assert ("teg_suspend", a) not in world.calls
    await _reinstate_owner(world.maker, owner, admin)
    assert await _status(world.maker, a) == "revoked" and await _status(world.maker, b) == "active"
    assert ("teg_reinstate", a) not in world.calls


async def test_a_bulk_suspension_leaves_a_revoked_agent_revoked(world):
    from agentvault_registry import schemas
    from agentvault_registry.routers import admin_agents as aa
    owner, admin, (a,) = await _seed(world.maker, 1, statuses={0: "revoked"})
    async with world.maker() as s:
        out = await aa.bulk_suspend_agents(body=schemas.AgentBulkSuspendRequest(agent_dids=[a], reason="a ring of fake reports"),
                                           db=s, admin=await _admin(s, admin))
    assert await _status(world.maker, a) == "revoked" and out.skipped == 1, out
    assert ("teg_suspend", a) not in world.calls


async def test_control_the_owners_suspension_and_reinstatement_round_trip(world):
    owner, admin, dids = await _seed(world.maker, 3)
    await _suspend_owner(world.maker, owner, admin)
    assert [await _status(world.maker, d) for d in dids] == ["suspended"] * 3
    out = await _reinstate_owner(world.maker, owner, admin)
    assert [await _status(world.maker, d) for d in dids] == ["active"] * 3
    assert sorted(d for n, d in world.calls if n == "teg_reinstate") == sorted(dids)
    async with world.maker() as s:
        left = (await s.execute(text("SELECT count(*) FROM agents WHERE status = 'suspended'"))).scalar()
    assert left == 0 and "kept suspended" not in (out.message or ""), out.message


async def test_the_migration_adds_the_column_after_0303(world):
    import importlib.util
    import pathlib
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    p = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0304_agent_suspension_source.py"
    spec = importlib.util.spec_from_file_location("m0304", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert (m.revision, m.down_revision) == ("0304_agent_suspension_source", "0303_peer_compliance_checks")
    assert len(m.revision) <= 32

    def run(conn, step):
        with Operations.context(MigrationContext.configure(conn)):
            step()

    q = text("SELECT count(*) FROM information_schema.columns WHERE table_name = 'agents' "
             "AND column_name = 'suspension_source' AND is_nullable = 'YES'")
    engine = create_async_engine(DB)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(run, m.downgrade)
            gone = (await conn.execute(q)).scalar()
            await conn.run_sync(run, m.upgrade)
            back = (await conn.execute(q)).scalar()
    finally:
        await engine.dispose()
    assert (gone, back) == (0, 1)
