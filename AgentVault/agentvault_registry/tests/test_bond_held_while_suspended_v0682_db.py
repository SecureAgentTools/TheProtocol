"""V0682 82-S2 (F5): a suspended or revoked agent's reputation bond is neither released nor unlocked.

The bond is the collateral the enforcement policy slashes. Its release (the whole bond back to its funder) and its
maturity unlock (the declared share back) paid out of the treasury's escrow without asking whether the agent was
suspended, so an agent under suspension, or its owner through the owner's door, could take the collateral out before
the slash that would have reached it. Both now refuse (409) while the agent is suspended or revoked, on either of its
two status fields, before anything is stamped or paid; every door (the agent's, the owner's, the MCP tool) goes
through these two functions.

Through the service functions on a REAL Postgres; the treasury payout is a recorder. RED on F12 (649b89553): the
suspended and revoked agents' bonds are paid out. Control: an active agent's matured bond is released and unlocked,
each paid once.

Skipped unless DISPUTES_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone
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
    from agentvault_registry.services import reputation_bond as rb
    from tests._doubles import StrictEmitter
    engine = create_async_engine(DB, pool_size=4)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    emitter = StrictEmitter()
    monkeypatch.setattr("agentvault_registry.event_emitter.get_event_emitter", lambda: emitter)
    paid = []

    async def payout(db, target, amount, ref, reason=""):
        paid.append((target, Decimal(str(amount)), reason))
        return {"transaction_id": f"tx-{len(paid)}"}

    async def quiet(*a, **k):
        return None
    monkeypatch.setattr("agentvault_registry.services.escrow.escrow_payout", payout)
    monkeypatch.setattr(rb, "_emit", quiet)
    monkeypatch.setattr(rb, "_tell_bond", quiet)
    yield SimpleNamespace(maker=async_sessionmaker(engine, expire_on_commit=False), paid=paid)
    await engine.dispose()


async def _seed(maker, *, status="active", enforcement_status=None):
    """An agent with a bond of 250 it funded itself, matured 30 days ago (past any cooldown)."""
    from agentvault_registry.models import Agent, Developer, ReputationBond
    long_ago = datetime.now(timezone.utc) - timedelta(days=30)
    async with maker() as s:
        owner = Developer(name="owner", email=f"o{uuid.uuid4().hex[:6]}@test.local", hashed_password="x",
                          is_verified=True)
        s.add(owner)
        await s.flush()
        did = f"did:theprotocol:test:agent-{uuid.uuid4().hex[:8]}"
        s.add(Agent(did=did, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x",
                    creator_developer_id=owner.id, status=status, enforcement_status=enforcement_status or status))
        s.add(ReputationBond(id=f"rb_{uuid.uuid4().hex[:10]}", agent_did=did, amount=Decimal("250"), status="matured",
                             locked_at=long_ago - timedelta(days=30), matured_at=long_ago, funded_by="self",
                             funder_did=did, escrow_ref=f"esc-{uuid.uuid4().hex[:6]}"))
        await s.commit()
        return did


async def _act(maker, did, fn):
    from agentvault_registry.models import Agent
    from agentvault_registry.services import reputation_bond as rb
    from sqlalchemy import select
    async with maker() as s:
        agent = (await s.execute(select(Agent).where(Agent.did == did))).scalar_one()
        try:
            return await getattr(rb, fn)(s, agent, actor="test", policy={})
        except HTTPException as e:
            return e


async def _bond(maker, did):
    async with maker() as s:
        return (await s.execute(text("SELECT status, amount, release_ref, partial_release_ref FROM reputation_bonds "
                                     "WHERE agent_did = :d"), {"d": did})).one()


@pytest.mark.parametrize("fn", ["release", "unlock"])
@pytest.mark.parametrize("status,enforcement_status", [("suspended", None), ("revoked", None),
                                                        ("active", "suspended")])
async def test_a_held_agents_bond_stays_bonded(world, fn, status, enforcement_status):
    did = await _seed(world.maker, status=status, enforcement_status=enforcement_status)
    out = await _act(world.maker, did, fn)
    assert isinstance(out, HTTPException) and out.status_code == 409, out
    held = enforcement_status if status == "active" else status
    assert f"is {held}" in str(out.detail), out.detail
    assert world.paid == [], "the bond was paid out of a held agent's escrow"
    row = await _bond(world.maker, did)
    assert (row.status, Decimal(row.amount), row.release_ref, row.partial_release_ref) == ("matured", Decimal("250"),
                                                                                           None, None)


async def test_control_an_active_agents_bond_is_released_once(world):
    did = await _seed(world.maker)
    bond = await _act(world.maker, did, "release")
    assert not isinstance(bond, HTTPException) and bond.status == "released", bond
    assert world.paid == [(did, Decimal("250"), "bond_release")]


async def test_control_an_active_agents_bond_is_unlocked_once(world):
    did = await _seed(world.maker)
    bond = await _act(world.maker, did, "unlock")
    assert not isinstance(bond, HTTPException) and bond.status == "matured", bond
    assert world.paid == [(did, Decimal("150"), "bond_unlock")]          # the default 60 percent of 250
