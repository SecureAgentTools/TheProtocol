"""90-SM: money that leaves an organization through a market listing's treasury asks what every draw of the organization asks: the
spend ceiling, the member's procurement limit and the compliance pack's hold. On a REAL PostgreSQL through the REAL hold and the
REAL approval (73-P2's and 74-RA's harness); the ledger is stood in for by a mover that keeps balances and honours its keys.

RED before: an administrator of the organization moved any amount, with no ceiling, limit or hold. Skipped unless ORGS_TEST_DB
names a throwaway database it may WIPE.
"""
from __future__ import annotations

import os

import pytest

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from decimal import Decimal  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.middleware import request_facts as rq  # noqa: E402
from agentvault_registry.services import exchange_service as xs  # noqa: E402
from tests.test_member_draw_approval_v0674_db import MEMBER, _set_member, _state  # noqa: E402
from tests.test_pack_hold_v0673_db import ORG, _approvals, _approve, _request, world  # noqa: E402,F401

OWNER = 1
TREASURY = "did:theprotocol:a.example:0000000a-0000-4000-8000-0000000000t1"
ELSEWHERE = "did:theprotocol:a.example:0000000a-0000-4000-8000-0000000000x1"
OTHER = "did:theprotocol:a.example:0000000a-0000-4000-8000-0000000000y1"


class Mover:
    def __init__(self):
        self.balances = {TREASURY: Decimal("10000")}
        self.legs = {}

    async def agent_balance(self, did):
        return self.balances.get(did, Decimal("0"))

    async def move(self, src, dst, amount, reason, key):
        if key not in self.legs:           # the ledger's own replay: a key moves once
            self.balances[src] = self.balances.get(src, Decimal("0")) - amount
            self.balances[dst] = self.balances.get(dst, Decimal("0")) + amount
            self.legs[key] = f"tx-{len(self.legs)}"
        return {"transaction_id": self.legs[key]}


@pytest.fixture
async def firm(world, monkeypatch):
    mover = Mover()
    monkeypatch.setattr(xs, "ExchangeMover", lambda: mover)
    monkeypatch.setenv("AGENT_RBAC_MODE", "enforce")
    async with world.mk() as db:
        db.add(models.ExchangeListing(id="L-SM", organization_id=ORG, symbol="SMA", display_name="SMA", total_shares=1000,
                                      treasury_agent_did=TREASURY, ipo_price=Decimal("1"), ipo_float=100, created_by_dev=OWNER))
        await db.commit()
    world.mover = mover
    return world


async def _settings(firm, **more):
    import json
    async with firm.mk() as s:
        had = (await s.execute(text("SELECT settings FROM organizations WHERE id = :o"), {"o": ORG})).scalar_one()
        await s.execute(text("UPDATE organizations SET settings = CAST(:v AS json) WHERE id = :o"),
                        {"v": json.dumps({**had, **more}), "o": ORG})
        await s.commit()


async def _move(firm, amount, *, developer=OWNER, dest=ELSEWHERE, key="k-sm-1", action="transfer"):
    """None when it moved, else the refusal (the route's two kinds: ExchangeError, and the hold's HTTPException)."""
    token = _request(key, None, "/api/v1/exchange/organizations/org-a/treasury/SMA/transfer")
    try:
        async with firm.mk() as db:
            await xs.treasury_move(db, ORG, "SMA", dest, Decimal(str(amount)), action, SimpleNamespace(id=developer),
                                   idempotency_key=key)
        return None
    except (xs.ExchangeError, HTTPException) as e:
        return e
    finally:
        rq._FACTS.reset(token)


def _said(e):
    return (e.status_code, str(getattr(e, "detail", e)))


@pytest.mark.asyncio
async def test_a_move_above_the_organizations_ceiling_is_refused_and_nothing_moves(firm):
    await _settings(firm, org_spend_ceiling_avt=30)
    refused = await _move(firm, 31)
    assert refused is not None and refused.status_code == 403 and "spend ceiling is 30" in str(refused), refused
    assert firm.mover.legs == {} and firm.mover.balances[TREASURY] == Decimal("10000")
    assert await _move(firm, 30, key="k-sm-2") is None
    assert firm.mover.balances[ELSEWHERE] == Decimal("30")


@pytest.mark.asyncio
async def test_the_ceiling_follows_the_switch_every_spend_follows(firm, monkeypatch):
    await _settings(firm, org_spend_ceiling_avt=30)
    for mode, key in (("shadow", "k-shadow"), ("off", "k-off")):
        monkeypatch.setenv("AGENT_RBAC_MODE", mode)
        assert await _move(firm, 31, key=key) is None, mode


@pytest.mark.asyncio
async def test_a_members_own_procurement_limit_binds_the_move(firm):
    await _set_member(firm, role="admin")
    await _settings(firm, procurement_limit_default=50)
    refused = await _move(firm, 60, developer=MEMBER)
    assert refused is not None and refused.status_code == 403 and "procurement limit" in str(refused), refused
    assert firm.mover.legs == {}


@pytest.mark.asyncio
async def test_a_held_move_waits_goes_after_its_approval_and_moves_once(firm):
    await _set_member(firm, role="admin")                                  # an administrator who does not decide
    held = await _move(firm, 500, developer=MEMBER)
    state, approval = _state(held)
    assert state == "pending" and firm.mover.legs == {}, held.detail
    [asked] = await _approvals(firm)
    await _approve(firm, approval)
    assert await _move(firm, 500, developer=MEMBER) is None
    assert await _move(firm, 500, developer=MEMBER) is None                # the same key again: released already, moved once
    assert firm.mover.balances[ELSEWHERE] == Decimal("500") and firm.mover.balances[TREASURY] == Decimal("9500")
    other = await _move(firm, 500, developer=MEMBER, dest=OTHER)           # the approval named its receiver
    assert other is not None and other.status_code == 409 and firm.mover.balances.get(OTHER) is None, other


@pytest.mark.asyncio
async def test_the_owners_own_move_and_a_sweep_inside_the_organization_go_as_before(firm):
    assert await _move(firm, 500, key="k-own") is None                     # the decider's own draw is released
    await _settings(firm, org_spend_ceiling_avt=30, procurement_limit_default=50)
    assert await _move(firm, 500, key="k-sweep", action="sweep") is None   # it stays in the organization
    assert firm.mover.balances[ELSEWHERE] == Decimal("1000")
