"""90-GW: an order posted again is the same order, at an organization's two doors (the member's work-orders door and its agent's).

The bounty moves and its answer is lost; a day later the ledger has forgotten its key and the treasury holds less than the bounty; the next
press under the same Idempotency-Key writes that order and moves nothing: one move, one order, one count against the day. REAL Postgres.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import os
import types
from decimal import Decimal

import httpx
import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.background_tasks import leader  # noqa: E402
from agentvault_registry.routers import guild, org_commission as oc, organizations as orgs  # noqa: E402
from agentvault_registry.services import admin_audit, escrow, guild_live_card, jurisdiction, organization_service  # noqa: E402
from agentvault_registry.services.exchange_service import mover  # noqa: E402
from agentvault_registry.services.idempotency import cache  # noqa: E402
from tests.test_idempotency_kept_attempt import FakeRedis  # noqa: E402
from tests.test_org_commission_db import _grant, _seed, maker  # noqa: E402,F401
from tests.test_org_workflows_v0677_db import _Ledger  # noqa: E402


class _Treasury(_Ledger):
    """The ledger with the treasury's balance, which a move lowers."""

    def __init__(self):
        super().__init__()
        self.balance = Decimal(10)

    async def deposit(self, did, amount, oid, *a, **k):
        before = len(self.rows)
        try:
            await super().deposit(did, amount, oid, *a, **k)
        finally:
            if len(self.rows) > before:
                self.balance -= Decimal(str(amount))

    async def agent_balance(self, did):
        return self.balance


@pytest.fixture
def door(monkeypatch):
    ledger, redis = _Treasury(), FakeRedis()

    async def _nothing(*a, **k):
        return None

    async def _store():
        return redis
    for name, value in (("GUILD_ENABLED", "true"), ("ORG_AGENT_COMMISSION_ENABLED", "true"), ("IDEMPOTENCY_DURABLE", "off")):
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(leader, "get_redis", _store)
    monkeypatch.setattr(cache, "_has_store", lambda: True)
    monkeypatch.setattr(mover, "agent_balance", ledger.agent_balance)
    monkeypatch.setattr(escrow, "moved_under", ledger.moved_under)
    monkeypatch.setattr(guild.guild_escrow, "escrow_deposit", ledger.deposit)
    monkeypatch.setattr(jurisdiction, "check_jurisdiction", _nothing)
    monkeypatch.setattr(guild, "_emit", lambda *a, **k: None)
    monkeypatch.setattr(guild, "_notify_owners", lambda *a, **k: None)
    monkeypatch.setattr(guild.guild_contract_mirror, "sync_from_order", _nothing)
    monkeypatch.setattr(guild_live_card, "refresh_soon", lambda *a, **k: None)
    monkeypatch.setattr(admin_audit, "log_admin_action", _nothing)
    monkeypatch.setattr(organization_service, "_emit_org_event", _nothing)
    return types.SimpleNamespace(ledger=ledger, redis=redis)


async def _ready(maker, settings=None):
    seed = await _seed(maker, settings)
    await _grant(maker, seed.agent, f"org:{seed.org}", ["guild.post_for_org"])
    async with maker() as s:
        s.add(models.OrganizationMember(id=f"m-{seed.org}"[:36], organization_id=seed.org, developer_id=seed.dev, role="owner", is_active=True))
        await s.commit()
    return seed


async def _press(maker, seed, which, key, bounty="6"):
    async with maker() as db:
        if which == "member":
            dev = await db.get(models.Developer, seed.dev)
            return await orgs.post_org_work_order(orgs.OrgWorkOrderCreate(title="t", bounty=bounty), org_id=seed.org, idempotency_key=key,
                                                  current_developer=dev, db=db)
        return await oc.post_org_order(oc.OrgAgentOrderCreate(title="t", bounty=bounty), org_id=seed.org, idempotency_key=key,
                                       agent=types.SimpleNamespace(did=seed.agent, organization_id=seed.org), db=db)


async def _orders(maker, seed):
    async with maker() as s:
        return [r[0] for r in (await s.execute(text("SELECT id FROM guild_work_orders WHERE poster_did = :p"), {"p": seed.treasury})).all()]


DOORS = pytest.mark.parametrize("which", ["member", "agent"])


@DOORS
async def test_a_lost_answer_then_the_next_press_is_one_move_one_order(maker, door, which):
    seed = await _ready(maker)
    door.ledger.lose = 1
    with pytest.raises(HTTPException) as e:
        await _press(maker, seed, which, "press")
    assert e.value.status_code == 502, e.value.detail
    assert "(outcome not known)" in e.value.detail and "same Idempotency-Key" in e.value.detail, e.value.detail
    assert await _orders(maker, seed) == [] and len(door.ledger.rows) == 1 and door.ledger.balance == 4
    door.ledger.keys.clear()                                   # a day later: the ledger's key is forgotten, its row is not
    res = await _press(maker, seed, which, "press")            # and the treasury holds less than the bounty
    assert await _orders(maker, seed) == [res["order_id"]] and len(door.ledger.rows) == 1, door.ledger.rows
    assert door.ledger.rows[0][2] == res["order_id"] and door.ledger.balance == 4
    assert res["org_id"] == seed.org and res["poster_did"] == seed.treasury


@DOORS
async def test_a_short_treasury_with_nothing_of_this_order_on_the_ledger_is_refused(maker, door, which):
    seed = await _ready(maker)
    door.ledger.balance = Decimal(5)
    with pytest.raises(HTTPException) as e:
        await _press(maker, seed, which, "press")
    assert e.value.status_code == 409 and e.value.detail == "insufficient treasury balance: has 5, needs 6"
    assert await _orders(maker, seed) == [] and door.ledger.rows == []


@DOORS
async def test_the_ledgers_refusal_gives_the_key_back(maker, door, which):
    seed = await _ready(maker)
    door.ledger.refuse = 402
    with pytest.raises(HTTPException) as e:
        await _press(maker, seed, which, "press")
    assert e.value.status_code == 402 and door.ledger.rows == []
    door.ledger.refuse = None
    res = await _press(maker, seed, which, "press")            # the same key: not "still in progress", not the old refusal
    assert await _orders(maker, seed) == [res["order_id"]]


@DOORS
async def test_a_standing_order_answers_as_its_door_does_after_the_key_store_forgot(maker, door, which):
    seed = await _ready(maker)
    first = await _press(maker, seed, which, "press")
    door.redis.__init__()                                      # the store lost every record
    again = await _press(maker, seed, which, "press")
    assert again["order_id"] == first["order_id"] and len(door.ledger.rows) == 1
    for field in ("org_id", "poster_did", "status", "bounty") + (("commissioned_by",) if which == "agent" else ()):
        assert again[field] == first[field], field


@DOORS
async def test_a_landed_bounty_gets_its_order_though_the_days_budget_is_used_up_since(maker, door, which):
    """The first press took the bounty and its answer was lost; another order then used the day's budget. The same press writes the order
    and takes nothing; a new order past the budget is refused as before."""
    seed = await _ready(maker, {"procurement_limit_day": "10"})
    door.ledger.balance = Decimal(20)
    door.ledger.lose = 1
    with pytest.raises(HTTPException) as e:
        await _press(maker, seed, which, "press")
    assert e.value.status_code == 502
    other = await _press(maker, seed, which, "other")                    # 6 of the day's 10 are committed now
    door.ledger.keys.clear()
    res = await _press(maker, seed, which, "press")
    assert sorted(await _orders(maker, seed)) == sorted([other["order_id"], res["order_id"]])
    assert len(door.ledger.rows) == 2 and door.ledger.balance == 8, door.ledger.rows
    with pytest.raises(HTTPException) as e:
        await _press(maker, seed, which, "third")
    assert e.value.status_code == 403 and e.value.detail.startswith("the organization's budget is 10 a day"), e.value.detail
    assert len(door.ledger.rows) == 2


async def test_the_member_and_the_agent_with_one_key_value_post_two_orders(maker, door):
    seed = await _ready(maker)
    door.ledger.balance = Decimal(20)
    a = await _press(maker, seed, "member", "press")
    b = await _press(maker, seed, "agent", "press")
    assert a["order_id"] != b["order_id"] and len(door.ledger.rows) == 2


async def test_a_ledger_that_cannot_be_read_posts_nothing_and_says_how_to_repeat(maker, door):
    seed = await _ready(maker)
    door.ledger.unreadable = True
    with pytest.raises(HTTPException) as e:
        await _press(maker, seed, "member", "press")
    assert e.value.status_code == 503 and e.value.detail.endswith("Send the same post again with the same Idempotency-Key.")
    assert await _orders(maker, seed) == [] and door.ledger.rows == []


async def test_a_servers_caller_keeps_the_raw_error(maker, door):
    """A workflow's step names its order's id and reads the ledger's error itself: no words in front of it."""
    seed = await _ready(maker)
    door.ledger.lose = 1
    async with maker() as db:
        with pytest.raises(httpx.ReadTimeout):
            await oc.commission_post(db, seed.org, types.SimpleNamespace(did=seed.agent, organization_id=seed.org),
                                     oc.OrgAgentOrderCreate(title="t", bounty="6"), "step-key", order_id="gwo_" + "a" * 24)
    assert [o for _, _, o in door.ledger.rows] == ["gwo_" + "a" * 24]
