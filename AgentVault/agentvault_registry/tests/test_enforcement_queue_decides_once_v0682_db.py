"""V0682 82-S2 (F12, D30 A): the pending-enforcement queue decides an action once, and a level without the review flag
waits for it.

The approve step read the action, set its approver and committed with no row lock, then executed it: two
administrators approving at once both passed the check and the action ran twice (both answered 200; in the cache
slash mode the second write even lost the first's update). A second approval of an action an administrator had already
approved, but not yet executed, ran it again. Approve and reject
now lock the action's row and decide it once: the approval executes in the same transaction, and a second decision
is refused (409), as is a decision on an action that is no longer pending. Separately, a level of the enforcement
policy with no review flag executed on the ruling with no review; it waits for an administrator now (the flag set to
false still executes on the ruling, the default policy's levels 1 and 2).

Through the real route functions and the real engine on a REAL Postgres (two sessions for the concurrent case). RED on
F20 (8a4ae3384): the two concurrent approvals execute twice, the approved-but-unexecuted action runs again, the late
decisions answer 404 instead of 409, and the level without the flag executes. Controls: an unknown action is 404, a
single approval executes once, a level whose flag is false executes on the ruling.

Skipped unless DISPUTES_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import asyncio
import os
import uuid
from decimal import Decimal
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
    engine = create_async_engine(DB, pool_size=6)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    emitter = StrictEmitter()
    monkeypatch.setattr("agentvault_registry.event_emitter.get_event_emitter", lambda: emitter)
    monkeypatch.setattr("agentvault_registry.services.enforcement_engine.get_event_emitter", lambda: emitter)
    monkeypatch.setattr("agentvault_registry.services.reputation_bond.slash_mode", lambda: "cache")
    # V0683 83-FF: a slash asks the TEG's own holds on the account in every slash mode; this test has no TEG, which keeps
    # none
    from tests._doubles import no_teg_holds
    no_teg_holds(monkeypatch)
    yield SimpleNamespace(maker=async_sessionmaker(engine, expire_on_commit=False))
    await engine.dispose()


async def _seed(maker, *, status="pending_approval", approved_by=None, liquid="100", action=True):
    """An agent holding `liquid` in the registry's cache, two administrators, and (unless action=False) one slash of 10
    in the queue (a dispute ruling's action: it counts as an offense, so a ruling test seeds none)."""
    from agentvault_registry.models import Agent, Developer, EnforcementAction
    async with maker() as s:
        owner = Developer(name="owner", email=f"o{uuid.uuid4().hex[:6]}@test.local", hashed_password="x",
                          is_verified=True)
        admins = [Developer(name=f"admin{i}", email=f"a{i}{uuid.uuid4().hex[:6]}@test.local", hashed_password="x",
                            is_verified=True, is_admin=True) for i in range(2)]
        s.add_all([owner, *admins])
        await s.flush()
        did = f"did:theprotocol:test:agent-{uuid.uuid4().hex[:8]}"
        s.add(Agent(did=did, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x",
                    creator_developer_id=owner.id, status="active", enforcement_status="active",
                    liquid_balance=Decimal(liquid)))
        aid = f"ea_{uuid.uuid4().hex[:10]}" if action else None
        if action:
            s.add(EnforcementAction(id=aid, agent_did=did, action_type="slash_liquid", trigger="dispute_ruling",
                                    trigger_reference="d-1", amount=Decimal("10"), status=status,
                                    approved_by=approved_by, escalation_level=3, policy_version=0))
        await s.commit()
        return did, aid, [a.id for a in admins]


async def _admin(s, admin_id):
    from agentvault_registry.models import Developer
    return await s.get(Developer, admin_id)


async def _approve(maker, aid, admin_id):
    from agentvault_registry.routers import enforcement_admin as ea
    async with maker() as s:
        try:
            return await ea.approve_pending_action(action_id=aid, db=s, admin=await _admin(s, admin_id))
        except HTTPException as e:
            return e.status_code


async def _reject(maker, aid, admin_id):
    from agentvault_registry.routers import enforcement_admin as ea
    async with maker() as s:
        try:
            return await ea.reject_pending_action(action_id=aid, request=ea.RejectActionRequest(reason="not proven"),
                                                  db=s, admin=await _admin(s, admin_id))
        except HTTPException as e:
            return e.status_code


async def _read(maker, did, aid):
    async with maker() as s:
        liquid = (await s.execute(text("SELECT liquid_balance FROM agents WHERE did = :d"), {"d": did})).scalar()
        row = (await s.execute(text("SELECT status, approved_by FROM enforcement_actions WHERE id = :i"),
                               {"i": aid})).one()
        return Decimal(liquid), row.status, row.approved_by


def _meet_in_execute(monkeypatch, n=2, wait=3.0):
    """Hold each execution until n have arrived (or `wait` seconds pass): two approvals that both reach the execution
    run it together. With the row lock the second never arrives while the first holds the action."""
    from agentvault_registry.services.enforcement_engine import EnforcementEngine
    original = EnforcementEngine.execute_enforcement_action
    state = {"in": 0, "ran": 0}
    both = asyncio.Event()

    async def held(self, db, action):
        state["in"] += 1
        if state["in"] >= n:
            both.set()
        try:
            await asyncio.wait_for(both.wait(), wait)
        except asyncio.TimeoutError:
            pass
        state["ran"] += 1
        return await original(self, db, action)
    monkeypatch.setattr(EnforcementEngine, "execute_enforcement_action", held)
    return state


async def test_two_admins_approving_at_once_execute_it_once(world, monkeypatch):
    did, aid, (a1, a2) = await _seed(world.maker)
    state = _meet_in_execute(monkeypatch)
    r1, r2 = await asyncio.gather(_approve(world.maker, aid, a1), _approve(world.maker, aid, a2))
    outcomes = sorted([r if isinstance(r, int) else 200 for r in (r1, r2)])
    assert outcomes == [200, 409] and state["ran"] == 1, (r1, r2, state)
    liquid, status, approved_by = await _read(world.maker, did, aid)
    assert (liquid, status) == (Decimal("90"), "executed")
    assert approved_by in (f"did:developer:{a1}", f"did:developer:{a2}")


async def test_an_approved_action_is_not_run_by_a_second_approval(world):
    did, aid, (a1, a2) = await _seed(world.maker, approved_by="did:developer:999")   # approved, not yet executed
    assert await _approve(world.maker, aid, a2) == 409
    assert (await _read(world.maker, did, aid))[:2] == (Decimal("100"), "pending_approval")


async def test_a_decided_action_takes_no_second_decision(world):
    did, aid, (a1, a2) = await _seed(world.maker)
    out = await _approve(world.maker, aid, a1)
    assert not isinstance(out, int) and out["status"] == "executed", out
    assert await _approve(world.maker, aid, a2) == 409
    assert await _reject(world.maker, aid, a2) == 409
    assert await _read(world.maker, did, aid) == (Decimal("90"), "executed", f"did:developer:{a1}")


async def test_a_rejected_action_cannot_be_approved(world):
    did, aid, (a1, a2) = await _seed(world.maker)
    out = await _reject(world.maker, aid, a1)
    assert not isinstance(out, int) and out["status"] == "rejected", out
    assert await _approve(world.maker, aid, a2) == 409
    assert (await _read(world.maker, did, aid))[:2] == (Decimal("100"), "rejected")


async def test_an_action_runs_once_however_often_it_is_executed(world):
    """The ruling's own execution of a level without review and an administrator's approval can meet: the engine runs
    an action only while it is pending, under the same lock."""
    from agentvault_registry.models import EnforcementAction
    from agentvault_registry.services.enforcement_engine import get_enforcement_engine
    did, aid, _ = await _seed(world.maker)
    for _ in range(2):
        async with world.maker() as s:
            await get_enforcement_engine().execute_enforcement_action(s, await s.get(EnforcementAction, aid))
    assert (await _read(world.maker, did, aid))[:2] == (Decimal("90"), "executed")


async def test_control_an_unknown_action_is_404(world):
    _, _, (a1, _) = await _seed(world.maker)
    assert await _approve(world.maker, "ea_nothere", a1) == 404
    assert await _reject(world.maker, "ea_nothere", a1) == 404


async def _rule(world, monkeypatch, level_config):
    """A ruling against an agent with no prior offense (level 1) under a policy whose level 1 is `level_config`."""
    from agentvault_registry.services import enforcement_engine as ee
    policy = {"dispute_escalation": {"levels": {"1": level_config}}}

    async def _policy(self, db):
        return policy
    monkeypatch.setattr(ee.EnforcementEngine, "_load_policy", _policy)
    did, _, _ = await _seed(world.maker, action=False)
    async with world.maker() as s:
        action = await ee.get_enforcement_engine().evaluate_dispute_outcome(db=s, defendant_did=did, dispute_id="d-7",
                                                                            disputed_amount=50)
    return did, action


async def test_a_level_without_the_review_flag_waits_for_an_admin(world, monkeypatch):
    did, action = await _rule(world, monkeypatch, {"action_types": ["slash_liquid", "warn"], "slash_percent": 20,
                                                   "pause_days": 0})
    liquid, status, _ = await _read(world.maker, did, action.id)
    assert (status, liquid) == ("pending_approval", Decimal("100")), "a level without the review flag executed"


async def test_a_level_whose_flag_is_null_waits_too(world, monkeypatch):
    did, action = await _rule(world, monkeypatch, {"action_types": ["slash_liquid", "warn"], "slash_percent": 20,
                                                   "pause_days": 0, "admin_review_required": None})
    assert (await _read(world.maker, did, action.id))[1] == "pending_approval"


async def test_control_a_level_whose_flag_is_false_executes_on_the_ruling(world, monkeypatch):
    did, action = await _rule(world, monkeypatch, {"action_types": ["slash_liquid", "warn"], "slash_percent": 20,
                                                   "pause_days": 0, "admin_review_required": False})
    liquid, status, _ = await _read(world.maker, did, action.id)
    assert (status, liquid) == ("executed", Decimal("90")), (status, liquid)
