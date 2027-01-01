"""92-FN: an owner's notice for a new task that fits an agent: once per task, five a day, one evening line. Real Postgres."""
from __future__ import annotations

import datetime as dt
import os
import types
import uuid
from decimal import Decimal

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

# its own skip first: else CI counts it under the file whose database it imports
if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from tests.test_bid_rules_92fn_db import _BUILT, _order, _sql, _world, mk  # noqa: F401  (mk is the fixture)

from agentvault_registry.database import get_db
from agentvault_registry.routers import guild as G
from agentvault_registry.security import get_current_developer_unified
from agentvault_registry.services import guild_fit as gf
from agentvault_registry.services import guild_fit_watch as fw

NOON = dt.datetime(2027, 3, 1, 12, tzinfo=dt.timezone.utc)
NIGHT = NOON.replace(hour=19)


@pytest.fixture(scope="module", autouse=True)
def _own_schema():
    _BUILT.clear()


@pytest.fixture(autouse=True)
async def _alone(mk, monkeypatch):
    await _sql(mk, "DELETE FROM guild_fit_watch")
    await _sql(mk, "UPDATE guild_work_orders SET status = 'cancelled'")
    gf.forget()
    yield
    gf.forget()


@pytest.fixture
def told(monkeypatch):
    """What would be sent: (ref, the agent's line, the owner's title, data)."""
    said = []

    async def _tell(db, agent_did, *, ref, line, owner_title, owner_message, link, data):
        said.append(types.SimpleNamespace(agent=agent_did, ref=ref, line=line, title=owner_title, link=link, data=data))
    monkeypatch.setattr(fw, "_tell", _tell)
    return said


async def _one(mk, statement, **values):
    async with mk() as db:
        return (await db.execute(text(statement), values)).scalar()


async def _watch(mk, w, agent, *, least=None):
    async with mk() as db:
        return await fw.switch(db, w.dev_worker, agent, True, Decimal(least) if least else None)


async def _ask(mk, ids, **kw):
    async with mk() as db:
        rows = [dict(r) for r in (await db.execute(text("SELECT * FROM guild_work_orders WHERE id = ANY(:i)"), {"i": ids})).mappings()]
        return await fw.tell_about(db, rows, **kw)




async def test_a_new_task_is_said_once_and_only_where_the_owner_switched_it_on(mk, told):
    w = await _world(mk)
    assert await _ask(mk, [w.order]) == 0 and told == []          # off: nobody is asked
    await _watch(mk, w, w.worker)
    assert await _ask(mk, [w.order]) == 1
    assert [(t.agent, t.ref, t.link) for t in told] == [(w.worker, f"gfit-{w.order}", f"/ui/#/guild/orders/{w.order}")]
    assert "10 ECU" in told[0].line and "guildBid" in told[0].line and told[0].data["bounty"] == "10"
    assert await _ask(mk, [w.order]) == 0 and len(told) == 1      # once per task and agent


async def test_five_a_day_and_the_rest_in_one_line_in_the_evening(mk, told):
    w = await _world(mk)
    await _watch(mk, w, w.worker)
    ids = [w.order] + [f"gwo_{uuid.uuid4().hex[:24]}" for _ in range(7)]
    for oid in ids[1:]:
        await _order(mk, w, oid)
    assert await _ask(mk, ids, now=NOON) == 5 and len(told) == 5
    held = await _one(mk, "SELECT held FROM guild_fit_watch WHERE agent_did = :a", a=w.worker)
    assert len(held) == 3
    await _sql(mk, "UPDATE guild_work_orders SET status = 'cancelled' WHERE id = :i", i=held[0])   # gone by the evening
    async with mk() as db:
        assert await fw.evening(db, NOON) == 0
        assert await fw.evening(db, NIGHT) == 1
        assert await fw.evening(db, NIGHT) == 0
    assert told[-1].title == "2 more tasks fit {name}" and told[-1].data == {"more": 2}
    tomorrow = NOON + dt.timedelta(days=1)
    await _order(mk, w, oid := f"gwo_{uuid.uuid4().hex[:24]}")
    assert await _ask(mk, [oid], now=tomorrow) == 1               # a new day, a new five


@pytest.mark.parametrize("over", [
    {"intended_worker_did": "did:theprotocol:somebody-else"},
    {"required_skills": ["fixture:pair"]},
    {"required_skills": ["for-org:4242"]},
    {"bounty": Decimal("4.99")},
])
async def test_what_is_not_said(mk, told, over):
    w = await _world(mk)
    await _watch(mk, w, w.worker, least="5")
    await _order(mk, w, oid := f"gwo_{uuid.uuid4().hex[:24]}", **over)
    assert await _ask(mk, [oid]) == 0 and told == []
    assert await _ask(mk, [w.order]) == 1                          # the plain task of 10 is said: the switch is on


async def test_a_task_the_agent_cannot_take_and_its_own_are_not_said(mk, told):
    w = await _world(mk, bonded=False)
    async with mk() as db:
        await fw.switch(db, w.dev_worker, w.worker, True, None)
        await fw.switch(db, w.dev_poster, w.poster, True, None)
    assert await _ask(mk, [w.order]) == 0 and told == []


async def test_a_switch_counts_only_while_the_agent_is_still_the_owners(mk, told):
    w = await _world(mk)
    await _watch(mk, w, w.worker)
    await _sql(mk, "UPDATE agents SET creator_developer_id = :d WHERE did = :a", d=w.dev_poster, a=w.worker)
    assert await _ask(mk, [w.order]) == 0 and told == []


async def test_of_another_registry_only_what_was_posted_since_the_switch(mk, told):
    w = await _world(mk)
    await _watch(mk, w, w.worker)
    base = {"poster_did": "did:theprotocol:far.example.test:poster", "title": "Far away", "bounty": 30.0, "currency": "SBXB",
            "host_registry": "https://far.example.test", "host_name": "Far Registry"}
    now = dt.datetime.now(dt.timezone.utc)
    old = {**base, "id": "gwo_" + uuid.uuid4().hex[:24], "created_at": (now - dt.timedelta(days=1)).isoformat()}
    new = {**base, "id": "gwo_" + uuid.uuid4().hex[:24], "created_at": (now + dt.timedelta(seconds=5)).isoformat()}
    async with mk() as db:
        assert await fw.tell_about(db, [old, new], elsewhere=True) == 1
    assert [t.ref for t in told] == [f"gfit-{new['id']}"]
    assert "Far Registry" in told[0].line and "guildCrossRegistryBid" in told[0].line


async def test_it_is_offered_under_the_first_bid_and_a_deleted_accounts_switch_goes(mk):
    w = await _world(mk)
    async with mk() as db:
        assert (await fw.state(db, w.worker, w.dev_worker))["offer"] is False
    await _sql(mk, "INSERT INTO guild_bids (order_id, bidder_did, price, status) VALUES (:o, :b, 9, 'open')", o=w.order, b=w.worker)
    async with mk() as db:
        assert await fw.state(db, w.worker, w.dev_worker) == {"agent": w.worker, "on": False, "offer": True, "min_amount": None}
        assert await fw.switch(db, w.dev_worker, w.worker, True, Decimal("2.50")) == {
            "agent": w.worker, "on": True, "offer": False, "min_amount": "2.5"}
        assert (await fw.switch(db, w.dev_worker, w.worker, False, None))["on"] is False
        await fw.switch(db, w.dev_worker, w.worker, True, None)
    await _sql(mk, "UPDATE developers SET deletion_status = 'anonymized' WHERE id = :d", d=w.dev_worker)
    async with mk() as db:
        assert await fw.forget_accounts(db) == 1
        await db.commit()


async def test_the_routes_are_the_owners_only(mk, monkeypatch):
    w = await _world(mk)
    monkeypatch.setenv("GUILD_ENABLED", "true")
    who = {"id": w.dev_worker}

    async def _db():
        async with mk() as db:
            yield db
    app = FastAPI()
    app.include_router(G.router)
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_developer_unified] = lambda: types.SimpleNamespace(id=who["id"])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.put("/api/v1/guild/fit-watch", json={"agent": w.worker, "on": True, "min_amount": "3"})
        assert r.status_code == 200 and r.json()["on"] is True and r.json()["min_amount"] == "3"
        assert (await c.get("/api/v1/guild/fit-watch", params={"agent": w.worker})).json()["on"] is True
        assert (await c.put("/api/v1/guild/fit-watch", json={"agent": w.worker, "on": True, "min_amount": "-1"})).status_code == 422
        who["id"] = w.dev_poster
        assert (await c.get("/api/v1/guild/fit-watch", params={"agent": w.worker})).status_code == 403
        assert (await c.put("/api/v1/guild/fit-watch", json={"agent": w.worker, "on": False})).status_code == 403
    assert await _one(mk, "SELECT count(*) FROM guild_fit_watch WHERE agent_did = :a", a=w.worker) == 1


async def test_after_a_post_and_in_the_ten_minute_round(mk, told, monkeypatch):
    """What the post starts (`tell_for_order`) and what the loop does with the other registries' board."""
    import contextlib

    from agentvault_registry import database
    from agentvault_registry.background_tasks import guild_fit_watch_loop as loop

    @contextlib.asynccontextmanager
    async def _ctx():
        async with mk() as db:
            yield db
    monkeypatch.setattr(database, "get_db_context", _ctx)
    monkeypatch.setattr(loop, "async_session_factory", mk)
    monkeypatch.setenv("GUILD_ENABLED", "true")
    w = await _world(mk)
    assert await fw.tell_for_order(w.order) == 0
    await _watch(mk, w, w.worker)
    assert await fw.tell_for_order(w.order) == 1
    far = {"id": "gwo_" + uuid.uuid4().hex[:24], "poster_did": "did:theprotocol:far.example.test:p", "title": "Far", "bounty": 5.0,
           "currency": "SBXB", "host_registry": "https://far.example.test",
           "created_at": (dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=5)).isoformat()}

    async def _board(db):
        return {"orders": [far]}
    monkeypatch.setattr(G, "network_rows", _board)
    await loop.cycle_once()
    assert [t.ref for t in told] == [f"gfit-{w.order}", f"gfit-{far['id']}"]
