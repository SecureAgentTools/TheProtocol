"""V0677 77-WF1 (order gwo_9868cd8c59f6ccd83a49956b; DESIGN_2026-11-25_WAVE_WORKFLOW_AND_HANDS.md, part WF1): an organization's workflow
on a REAL PostgreSQL, the part's proof:

  - an organization's run posts its first step through the door with the treasury as the poster, and the commissioner and the run in its
    audit rows (the order's own `posted` event, the admin audit row, the organization's event); the order carries the run's room;
  - the same post tried twice yields one order (two advances at once on two sessions; a link the step lost is answered by the door's replay
    under the key derived from the workflow and the step);
  - a step above the organization's day budget parks with the limit named and nothing moves, and advance never posts it again;
  - the commissioner's grant taken away, the next post parks with the door's sentence;
  - an agent's own workflow posts as before: the agent is the poster, no door;
  - the run has one live progress card in its room, posted as its commissioner and kept current in place;
  - migration 0291 upgrades and downgrades, whatever migrations come after it.

The schema is the migrations' (`alembic upgrade head`): the workflow tables have no ORM model. The door's outside effects are stubbed as in
tests/test_org_commission_db.py (the replay cache, here with its real replay rule, the TEG's balance and escrow, the jurisdiction check, the
Guild's ledger event and order card, the posting lock's Redis); the organization, its agents, its grants and settings, the room, the workflows,
the orders and their events are real rows, and the door's checks and the limits are the real ones.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...). Red before: no organization on a workflow.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import types
import uuid
from decimal import Decimal

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

ALEMBIC = pathlib.Path(__file__).resolve().parents[1] / "alembic"
MIGRATION = ALEMBIC / "versions" / "0291_org_workflows.py"
WORKFLOW_COLUMNS = {f"agent_workflows.{c}" for c in ("organization_id", "commissioner_did", "started_at", "room_id", "card_message_id")}
STEP_COLUMNS = {f"agent_workflow_steps.{c}" for c in ("parked_reason", "parked_at")}
GRANT_SENTENCE = "commissioning for this organization needs its guild.post_for_org grant"
_BUILT: dict = {}


def _alembic(fn: str, rev: str) -> None:
    code = ("from alembic.config import Config; from alembic import command; c = Config(); "
            f"c.set_main_option('script_location', {str(ALEMBIC)!r}); command.{fn}(c, {rev!r})")
    r = subprocess.run([sys.executable, "-c", code], env=dict(os.environ, DATABASE_URL=URL), capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, r.stderr[-3000:]


async def _shape(engine):
    async with engine.connect() as c:
        rows = (await c.execute(text("SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'public' "
                                     "AND table_name IN ('agent_workflows', 'agent_workflow_steps')"))).all()
        head = (await c.execute(text("SELECT version_num FROM alembic_version"))).scalar()
    return {f"{t}.{col}" for t, col in rows}, head


@pytest.fixture
async def mk(monkeypatch):
    """The schema the migrations build, once for this file (every test seeds its own organization), and a session maker over it."""
    engine = create_async_engine(URL)
    if not _BUILT:
        async with engine.begin() as conn:
            await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
            await conn.execute(text("CREATE SCHEMA public"))
        # to this part's own revision and back to its own down revision, by name: a migration after it (the next cut chains them) changes
        # neither step (the second review of 77-WF1: "upgrade head" and "downgrade -1" held only while this one was the head)
        mod = _migration()
        _alembic("upgrade", mod.revision)
        _BUILT["up"] = await _shape(engine)
        _alembic("downgrade", mod.down_revision)
        _BUILT["down"] = await _shape(engine)
        _alembic("upgrade", mod.revision)
        _BUILT["again"] = await _shape(engine)
        _alembic("upgrade", "head")                    # the tests run on the whole schema
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr("agentvault_registry.database.AsyncSessionLocal", sessions)      # 91-SI: what runs in a session of its own
    yield sessions
    await engine.dispose()


class _Redis:
    def __init__(self):
        self.kv = {}

    async def set(self, key, value, ex=None, nx=False):
        if nx and key in self.kv:
            return None
        self.kv[key] = value
        return True

    async def get(self, key):
        return self.kv.get(key)

    async def delete(self, key):
        self.kv.pop(key, None)


@pytest.fixture
def door(monkeypatch):
    from agentvault_registry.background_tasks import leader
    from agentvault_registry.routers import guild
    from agentvault_registry.routers import org_commission as oc
    from agentvault_registry.services import admin_audit, guild_live_card, jurisdiction, organization_service, workflow_live_card
    from agentvault_registry.services import escrow
    from agentvault_registry.services import workflows as W
    from agentvault_registry.services.idempotency import cache
    from agentvault_registry.services.exchange_service import mover
    d = types.SimpleNamespace(W=W, oc=oc, deposits=[], audit_rows=[], org_events=[], cards=[], replay={}, door_calls=[], redis=_Redis())
    real_door = oc.commission_post

    async def _nothing(*a, **k):
        return None

    async def _lookup(scope, key, body, principal=None):
        rec = d.replay.get((scope, key, principal))
        if rec is None:
            return None, None
        return (rec[1], None) if rec[0] == json.dumps(body, sort_keys=True) else (None, "a different body")

    async def _store(scope, key, body, response, principal=None):
        d.replay[(scope, key, principal)] = (json.dumps(body, sort_keys=True), dict(response))

    async def _balance(did):
        return Decimal(1000)

    async def _deposit(did, amount, oid, *a, **k):
        d.deposits.append((did, Decimal(str(amount)), oid))

    async def _audit(db, **kw):
        d.audit_rows.append(kw)

    async def _org_event(event_type, org_id, data):
        d.org_events.append((event_type, org_id, data))

    async def _get_redis():
        return d.redis

    async def _spy_door(*a, **k):
        d.door_calls.append(a[1] if len(a) > 1 else k.get("org_id"))
        return await real_door(*a, **k)
    monkeypatch.setenv("GUILD_ENABLED", "true")
    monkeypatch.setenv("ORG_AGENT_COMMISSION_ENABLED", "true")
    monkeypatch.setenv("ORG_WORKFLOWS_ENABLED", "true")
    monkeypatch.setattr(leader, "get_redis", _get_redis)
    monkeypatch.setattr(cache, "idempotency_lookup", _lookup)
    monkeypatch.setattr(cache, "idempotency_store", _store)
    monkeypatch.setattr(mover, "agent_balance", _balance)
    monkeypatch.setattr(jurisdiction, "check_jurisdiction", _nothing)
    monkeypatch.setattr(guild.guild_escrow, "escrow_deposit", _deposit)

    async def _moved(db, refs):                    # the ledger's rows: what the deposit doubles recorded, under each order's reference
        return {f"guildref:{oid}:hold": amt for _, amt, oid in d.deposits if f"guildref:{oid}:hold" in refs}
    monkeypatch.setattr(escrow, "moved_under", _moved)
    monkeypatch.setattr(guild, "_emit", lambda *a, **k: None)
    monkeypatch.setattr(guild_live_card, "refresh_soon", lambda *a, **k: None)
    monkeypatch.setattr(admin_audit, "log_admin_action", _audit)
    monkeypatch.setattr(organization_service, "_emit_org_event", _org_event)
    monkeypatch.setattr(workflow_live_card, "refresh_soon", lambda wid: d.cards.append(wid))
    monkeypatch.setattr(oc, "commission_post", _spy_door)
    return d


async def _seed(mk, settings=None):
    """An organization with its own treasury, two of its agents holding its guild.post_for_org grant (the commissioner and a colleague), an agent
    of nobody's organization, and the organization's room, in which the commissioner and the owner take part."""
    from agentvault_registry.models import (Agent, AgentDelegationGrant, Conversation, ConversationParticipant, Developer, Organization)
    u = uuid.uuid4().hex[:8]
    async with mk() as s:
        dev = Developer(name=f"owner-{u}", email=f"o{u}@test.local", hashed_password="x", is_verified=True)
        s.add(dev)
        await s.flush()
        treasury = f"did:theprotocol:home.test:treasury-{uuid.uuid4()}"
        s.add(Agent(did=treasury, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x", creator_developer_id=dev.id, status="active",
                    enforcement_status="active"))
        await s.flush()
        org = Organization(id=str(uuid.uuid4()), name="Sessions", slug=f"sessions-{u}", owner_id=dev.id, is_active=True, settings=settings or {},
                           treasury_agent_did=treasury)
        s.add(org)
        await s.flush()
        dids = {}
        for name, member in (("commissioner", True), ("colleague", True), ("own", False)):
            did = f"did:theprotocol:home.test:{name}-{uuid.uuid4()}"
            s.add(Agent(did=did, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x", creator_developer_id=dev.id, status="active",
                        enforcement_status="active", organization_id=org.id if member else None))
            dids[name] = did
        await s.flush()
        for name in ("commissioner", "colleague"):
            s.add(AgentDelegationGrant(principal_type="org", principal_ref=f"org:{org.id}", delegate_agent_did=dids[name],
                                       permissions=["guild.post_for_org"]))
        room = str(uuid.uuid4())
        s.add(Conversation(id=room, kind="room", title="The wave", created_by_ptype="developer", created_by_id=str(dev.id)))
        await s.flush()
        s.add(ConversationParticipant(id=str(uuid.uuid4()), conversation_id=room, ptype="developer", developer_id=dev.id, state="active",
                                      role="owner"))
        s.add(ConversationParticipant(id=str(uuid.uuid4()), conversation_id=room, ptype="agent", agent_did=dids["commissioner"], state="active",
                                      role="member"))
        await s.commit()
        return types.SimpleNamespace(dev=dev.id, org=org.id, treasury=treasury, room=room, **dids)


def _as(seed, name):
    did = getattr(seed, name)
    return types.SimpleNamespace(did=did, organization_id=seed.org if name != "own" else None, name=None)


def _body(seed, *budgets, org=True, room=False):
    b = {"title": "The wave", "total_budget": sum(budgets),
         "steps": [{"key": f"s{i}", "role": f"worker {i}", "budget": x, "spec": f"part {i}"} for i, x in enumerate(budgets, start=1)]}
    if org:
        b["organization_id"] = seed.org
    if room:
        b["room_id"] = seed.room
    return b


async def _make(door, mk, seed, *budgets, who="commissioner", org=True, room=False):
    async with mk() as db:
        return (await door.W.create(db, getattr(seed, who), _body(seed, *budgets, org=org, room=room), agent=_as(seed, who)))["id"]


async def _advance(door, mk, seed, wid, who="commissioner"):
    async with mk() as db:
        return await door.W.advance(db, _as(seed, who), wid)


async def _rows(mk, sql, **params):
    async with mk() as s:
        return [tuple(r) for r in (await s.execute(text(sql), params)).all()]


async def _orders(mk, seed):
    """This test's orders only: the schema is built once for the file, so every test counts its own treasury's."""
    return await _rows(mk, "SELECT id FROM guild_work_orders WHERE poster_did = :p", p=seed.treasury)


async def _settle(mk, oid):
    async with mk() as s:
        await s.execute(text("UPDATE guild_work_orders SET status = 'settled', worker_did = 'did:theprotocol:home.test:a-worker', "
                             "deliverable = CAST(:d AS JSONB), settled_at = now() WHERE id = :o"), {"d": json.dumps({"text": "done"}), "o": oid})
        await s.commit()


# ─────────────────────────────── the migration ───────────────────────────────

def _migration():
    spec = importlib.util.spec_from_file_location("m0291", MIGRATION)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


async def test_migration_0291_adds_the_columns_and_its_downgrade_takes_them_away(mk):
    mod = _migration()
    assert mod.revision == "0291_org_workflows" and len(mod.revision) <= 32
    assert (MIGRATION.parent / f"{mod.down_revision}.py").exists(), mod.down_revision
    cols, head = _BUILT["up"]
    assert head == mod.revision and WORKFLOW_COLUMNS | STEP_COLUMNS <= cols
    cols_down, head_down = _BUILT["down"]
    assert head_down == mod.down_revision and not (WORKFLOW_COLUMNS | STEP_COLUMNS) & cols_down
    assert "agent_workflows.owner_did" in cols_down                                 # only its own columns went
    assert _BUILT["again"] == _BUILT["up"]


# ─────────────────────────────── the first post ───────────────────────────────

async def test_a_run_posts_its_first_step_through_the_door_as_the_treasury_with_the_commissioner_and_the_run_in_its_audit_rows(mk, door):
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 10, 5, room=True)
    out = await _advance(door, mk, seed, wid)
    oid = out["posted_order_id"]
    assert oid and out["status"] == "running" and door.door_calls == [seed.org]
    [(poster, room, status)] = await _rows(mk, "SELECT poster_did, announce_conversation_id, status FROM guild_work_orders WHERE id = :o", o=oid)
    assert poster == seed.treasury and room == seed.room and status == "open"         # the treasury posts; the order carries the run's room
    assert await _rows(mk, "SELECT event_type, actor_did FROM guild_order_events WHERE order_id = :o ORDER BY seq", o=oid) == [
        ("posted", seed.commissioner)]
    assert door.deposits == [(seed.treasury, Decimal(10), oid)]
    (row,) = door.audit_rows
    assert row["actor_id"] == seed.commissioner and row["target_id"] == seed.org
    assert row["details"]["workflow_id"] == wid and row["details"]["workflow_step"] == "s1" and row["details"]["order_id"] == oid
    [(etype, org_id, data)] = door.org_events
    assert (etype, org_id) == ("OrganizationWorkOrderPosted", seed.org)
    assert data == {"organization_id": seed.org, "by_agent_did": seed.commissioner, "order_id": oid, "workflow_id": wid, "workflow_step": "s1"}
    [(commissioner, started, wstatus)] = await _rows(mk, "SELECT commissioner_did, started_at, status FROM agent_workflows WHERE id = :w", w=wid)
    assert commissioner == seed.commissioner and started is not None and wstatus == "running"
    assert await _rows(mk, "SELECT step_key, order_id FROM agent_workflow_steps WHERE workflow_id = :w ORDER BY position", w=wid) == [
        ("s1", oid), ("s2", None)]


# ─────────────────────────────── one order ───────────────────────────────

async def test_the_same_post_tried_twice_yields_one_order(mk, door):
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 10)
    both = await asyncio.gather(_advance(door, mk, seed, wid), _advance(door, mk, seed, wid), return_exceptions=True)
    refused = [x for x in both if isinstance(x, HTTPException)]
    assert all(x.status_code == 409 for x in refused) and len(refused) <= 1, both
    assert len(await _orders(mk, seed)) == 1 and len(door.deposits) == 1
    again = await _advance(door, mk, seed, wid)
    assert again["posted_order_id"] is None and len(door.deposits) == 1
    [(oid,)] = await _orders(mk, seed)
    # the step loses its link (a restore, a hand edit): the next post asks the door under the same key, and the door answers the same order
    async with mk() as s:
        await s.execute(text("UPDATE agent_workflow_steps SET order_id = NULL WHERE workflow_id = :w"), {"w": wid})
        await s.commit()
    out = await _advance(door, mk, seed, wid)
    assert out["posted_order_id"] == oid and out["steps"][0]["order_id"] == oid
    assert len(await _orders(mk, seed)) == 1 and len(door.deposits) == 1


# ─────────────────────────────── a refused post parks ───────────────────────────────

async def test_a_step_above_the_day_budget_parks_with_the_limit_named_and_nothing_moves(mk, door):
    seed = await _seed(mk, settings={"procurement_limit_day": "10"})
    wid = await _make(door, mk, seed, 6, 6)
    first = await _advance(door, mk, seed, wid)
    await _settle(mk, first["posted_order_id"])
    out = await _advance(door, mk, seed, wid)
    want = ("the organization's budget is 10 a day: 6 is committed in the last 24 h, this draw is 6. An org owner can raise "
            "procurement_limit_day in Settings.")
    assert out["steps"][0]["receipt"] and out["parked"] == {"step": "s2", "sentence": want}
    assert out["steps"][1]["parked"]["sentence"] == want and out["steps"][1]["needs_attention"] is True
    assert door.deposits == [(seed.treasury, Decimal(6), first["posted_order_id"])]                   # nothing moved for the second step
    assert len(await _orders(mk, seed)) == 1
    assert await _rows(mk, "SELECT order_id, parked_reason FROM agent_workflow_steps WHERE workflow_id = :w AND step_key = 's2'", w=wid) == [
        (None, want)]
    again = await _advance(door, mk, seed, wid)                                     # never posted again by advance
    assert again["posted_order_id"] is None and len(door.deposits) == 1 and door.door_calls == [seed.org, seed.org]


async def test_the_commissioners_grant_taken_away_the_next_post_parks(mk, door):
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 4, 4)
    first = await _advance(door, mk, seed, wid)
    await _settle(mk, first["posted_order_id"])
    async with mk() as s:
        await s.execute(text("UPDATE agent_delegation_grants SET revoked_at = now() WHERE delegate_agent_did = :d"), {"d": seed.commissioner})
        await s.commit()
    out = await _advance(door, mk, seed, wid)
    assert out["parked"] == {"step": "s2", "sentence": GRANT_SENTENCE}
    assert len(door.deposits) == 1 and len(await _orders(mk, seed)) == 1
    with pytest.raises(HTTPException) as e:                                          # and a colleague does not post in its name
        await _advance(door, mk, seed, wid, who="colleague")
    assert e.value.status_code == 403


# ─────────────────────────────── the review's fixes ───────────────────────────────

async def test_a_deposit_that_moved_before_the_escrow_answered_400_keeps_its_id_and_holds_the_cancel(mk, door, monkeypatch):
    """Review fix 1 (and 4): the Guild's real post, its escrow stubbed as the TEG's Window B: the deposit moves, then the answer is 400. The
    Guild answers 402; the step parks keeping the id whose key, guildref:<id>:hold, replays that deposit (no order row exists to refund it),
    and a cancel of the run waits while it does."""
    from agentvault_registry.routers import guild
    moved = []

    async def _moved_then_400(did, amount, oid, *a, **k):
        moved.append((did, Decimal(str(amount)), oid))
        door.deposits.append((did, Decimal(str(amount)), oid))                  # the ledger's row: the cancel asks for it
        raise guild.guild_escrow.GuildEscrowError(400, "escrow deposit failed: Treasury receive failed")
    monkeypatch.setattr(guild.guild_escrow, "escrow_deposit", _moved_then_400)
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 5)
    out = await _advance(door, mk, seed, wid)
    [(did, amount, oid)] = moved
    want = "Escrow failed (insufficient balance?): escrow deposit failed: Treasury receive failed"
    assert (did, amount) == (seed.treasury, Decimal(5)) and out["posted_order_id"] is None
    assert out["parked"] == {"step": "s1", "sentence": want}
    assert await _rows(mk, "SELECT order_id, parked_reason FROM agent_workflow_steps WHERE workflow_id = :w", w=wid) == [(oid, want)]
    assert out["steps"][0]["parked"]["kept_order_id"] == oid and await _orders(mk, seed) == []
    with pytest.raises(HTTPException) as e:
        async with mk() as db:
            await door.W.cancel(db, _as(seed, "colleague"), wid)
    assert e.value.status_code == 409 and e.value.detail == door.W.HELD_SENTENCE.format(steps=f"s1 (order id {oid})")
    assert await _rows(mk, "SELECT status FROM agent_workflows WHERE id = :w", w=wid) == [("running",)]


async def test_a_kept_id_is_posted_again_with_no_balance_read_in_front_of_its_escrow(mk, door, monkeypatch):
    """Review 1, finding 4 (D6-497's class): the first try's deposit moves and its answer is lost (a timeout), so the step keeps its id and the
    treasury now holds less than the bounty. The next advance posts that same id. The door does not read the balance in front of the escrow,
    whose key answers the deposit that went through (one move per key, as the TEG keeps it): the step's order exists, with one deposit.
    With the balance read in front of a kept id, the step parks on "insufficient treasury balance" while its bounty sits in escrow."""
    import httpx
    from agentvault_registry.routers import guild
    from agentvault_registry.services.exchange_service import mover
    held, balance, lost = {}, [Decimal(5)], []

    async def _escrow(did, amount, oid, *a, **k):           # the TEG's escrow: one move per key, a replay answered without a move
        if oid in held:
            return
        held[oid] = Decimal(str(amount))
        balance[0] -= held[oid]
        door.deposits.append((did, held[oid], oid))
        if not lost:
            lost.append(oid)
            raise httpx.ReadTimeout("the answer was lost")

    async def _balance(did):
        return balance[0]
    monkeypatch.setattr(guild.guild_escrow, "escrow_deposit", _escrow)
    monkeypatch.setattr(mover, "agent_balance", _balance)
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 5)
    with pytest.raises(httpx.ReadTimeout):
        await _advance(door, mk, seed, wid)
    [(step_id, kept)] = await _rows(mk, "SELECT id, order_id FROM agent_workflow_steps WHERE workflow_id = :w", w=wid)
    assert kept == lost[0] and balance[0] == 0 and await _orders(mk, seed) == []
    await door.redis.delete(door.W._lock_key(step_id))      # the posting lock ran out
    out = await _advance(door, mk, seed, wid)
    assert out["posted_order_id"] == kept and out.get("parked") is None, out.get("parked")
    assert await _orders(mk, seed) == [(kept,)] and door.deposits == [(seed.treasury, Decimal(5), kept)]


async def test_a_cancel_committed_after_the_advance_read_the_run_posts_nothing_from_the_treasury(mk, door, monkeypatch):
    """Review fix 2, one after the other: the colleague's cancel commits right after the advance recorded the first step (after it read the
    run's status). The next claim finds the run cancelled: no order, no escrow, and the run stays cancelled."""
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 4, 4)
    first = await _advance(door, mk, seed, wid)
    await _settle(mk, first["posted_order_id"])
    real, fired = door.W._record_settled, []

    async def _then_a_cancel(db, steps, orders):
        await real(db, steps, orders)
        if not fired:
            async with mk() as other:
                fired.append(await door.W.cancel(other, _as(seed, "colleague"), wid))
    monkeypatch.setattr(door.W, "_record_settled", _then_a_cancel)
    with pytest.raises(HTTPException) as e:
        await _advance(door, mk, seed, wid)
    assert e.value.status_code == 409 and e.value.detail == door.W.CANCELLED and fired[0]["status"] == "cancelled"
    assert len(await _orders(mk, seed)) == 1 and len(door.deposits) == 1
    assert await _rows(mk, "SELECT status FROM agent_workflows WHERE id = :w", w=wid) == [("cancelled",)]
    assert await _rows(mk, "SELECT step_key, order_id FROM agent_workflow_steps WHERE workflow_id = :w ORDER BY position", w=wid) == [
        ("s1", first["posted_order_id"]), ("s2", None)]


async def test_a_claim_waits_for_a_cancel_that_holds_the_run_and_then_takes_nothing(mk, door, monkeypatch):
    """Review fix 2, at the same time: a cancel holds the run's row lock and has read the steps (none open); the commissioner's advance
    reaches its claim meanwhile and waits on that lock; the cancel commits; the claim then finds the run cancelled. Without the cancel's
    lock the claim would go through and post from the treasury; without the claim's, it would claim a step of a run the cancel ends."""
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 4, 4)
    first = await _advance(door, mk, seed, wid)
    await _settle(mk, first["posted_order_id"])
    real_orders = door.W._orders_of
    held, go, cancelling = asyncio.Event(), asyncio.Event(), set()

    async def _orders_then_wait(db, steps):
        out = await real_orders(db, steps)
        if id(db) in cancelling:
            held.set()
            await go.wait()
        return out
    monkeypatch.setattr(door.W, "_orders_of", _orders_then_wait)

    async def _cancel():
        async with mk() as db:
            cancelling.add(id(db))
            return await door.W.cancel(db, _as(seed, "colleague"), wid)
    c = asyncio.create_task(_cancel())
    await asyncio.wait_for(held.wait(), 30)
    a = asyncio.create_task(_advance(door, mk, seed, wid))
    waiting = 0
    for _ in range(100):                                                    # the advance's claim waits on the cancel's row lock
        if a.done():
            break
        waiting = (await _rows(mk, "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                                   "AND wait_event_type = 'Lock'"))[0][0]
        if waiting:
            break
        await asyncio.sleep(0.1)
    go.set()
    cancelled = await asyncio.wait_for(c, 30)
    got = (await asyncio.gather(asyncio.wait_for(a, 30), return_exceptions=True))[0]
    assert cancelled["status"] == "cancelled"
    assert isinstance(got, HTTPException) and got.status_code == 409 and got.detail == door.W.CANCELLED, got
    assert waiting >= 1
    assert len(await _orders(mk, seed)) == 1 and len(door.deposits) == 1
    assert await _rows(mk, "SELECT status FROM agent_workflows WHERE id = :w", w=wid) == [("cancelled",)]


# ─────────────────────────────── an agent's own workflow ───────────────────────────────

async def test_two_agents_starting_the_run_at_once_make_one_commissioner(mk, door, monkeypatch):
    """The second review of 77-WF1 (its claim 1): the commissioner and a colleague start the run at once. The colleague's whole start lands
    between the commissioner's read of the run (no commissioner yet) and its start: the colleague becomes the run's commissioner and posts
    the first step; the commissioner's start takes nothing and is refused as not the run's commissioner. One order, one deposit. Without the
    start's `commissioner_did IS NULL` the later start would take the run over."""
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 5, 5)
    real, inside = door.oc._door_caller_or_raise, []   # the start's own check of who may commission (78-CF: with the permit it names)

    async def _the_colleague_first(db, org_id, agent, **kw):
        out = await real(db, org_id, agent, **kw)
        if agent.did == seed.commissioner and not inside:
            inside.append(await _advance(door, mk, seed, wid, who="colleague"))
        return out
    monkeypatch.setattr(door.oc, "_door_caller_or_raise", _the_colleague_first)
    with pytest.raises(HTTPException) as e:
        await _advance(door, mk, seed, wid)
    assert e.value.status_code == 403 and e.value.detail.startswith("Only the run's commissioner advances it"), e.value.detail
    assert inside[0]["posted_order_id"] and await _orders(mk, seed) == [(inside[0]["posted_order_id"],)] and len(door.deposits) == 1
    assert await _rows(mk, "SELECT commissioner_did FROM agent_workflows WHERE id = :w", w=wid) == [(seed.colleague,)]


async def test_an_organizations_own_agent_without_the_grant_reads_nothing(mk, door):
    """The second review of 77-WF1 (its claim 2): a run is read by the organization's agents that may commission for it. One of its own
    agents that holds no guild.post_for_org grant is refused, as a stranger is; the colleague holding it reads."""
    from agentvault_registry.models import Agent
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 5)
    plain = f"did:theprotocol:home.test:plain-{uuid.uuid4()}"
    async with mk() as s:
        s.add(Agent(did=plain, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x", creator_developer_id=seed.dev, status="active",
                    enforcement_status="active", organization_id=seed.org))
        await s.commit()
    async with mk() as db:
        w = await door.W._load_workflow(db, wid)
        await door.W.require_reader(db, w, _as(seed, "colleague"))
        with pytest.raises(HTTPException) as e:
            await door.W.require_reader(db, w, types.SimpleNamespace(did=plain, organization_id=seed.org, name=None))
    assert e.value.status_code == 403 and GRANT_SENTENCE in str(e.value.detail), e.value.detail


async def test_a_run_names_only_a_room_its_creator_takes_part_in(mk, door):
    """The second review of 77-WF1 (its claim 3), through the Guild's own room check (no stub): the colleague is not in the organization's
    room, so a run it creates naming that room is refused and nothing is written; the commissioner, who is in it, names it."""
    seed = await _seed(mk)
    before = await _rows(mk, "SELECT count(*) FROM agent_workflows")
    with pytest.raises(HTTPException) as e:
        await _make(door, mk, seed, 5, who="colleague", room=True)
    assert e.value.status_code in (403, 404, 409, 422), (e.value.status_code, e.value.detail)
    assert await _rows(mk, "SELECT count(*) FROM agent_workflows") == before
    wid = await _make(door, mk, seed, 5, room=True)
    assert await _rows(mk, "SELECT room_id FROM agent_workflows WHERE id = :w", w=wid) == [(seed.room,)]


async def test_an_agents_own_workflow_posts_as_before(mk, door):
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 7, who="own", org=False)
    out = await _advance(door, mk, seed, wid, who="own")
    oid = out["posted_order_id"]
    assert await _rows(mk, "SELECT poster_did, announce_conversation_id FROM guild_work_orders WHERE id = :o", o=oid) == [(seed.own, None)]
    assert await _rows(mk, "SELECT event_type, actor_did FROM guild_order_events WHERE order_id = :o", o=oid) == [("posted", seed.own)]
    assert door.deposits == [(seed.own, Decimal(7), oid)]                            # its own wallet, as before
    assert door.door_calls == [] and door.audit_rows == [] and door.org_events == [] and door.cards == []
    assert "organization" not in out
    assert await _rows(mk, "SELECT organization_id, commissioner_did, room_id FROM agent_workflows WHERE id = :w", w=wid) == [(None, None, None)]


# ─────────────────────────────── the run's card ───────────────────────────────

async def test_the_run_has_one_live_card_in_its_room_posted_and_kept_by_its_commissioner(mk, door, monkeypatch):
    from agentvault_registry.services import chat_service as cs
    from agentvault_registry.services import workflow_live_card as wl
    told = []
    monkeypatch.setattr(cs, "deliver", lambda *a, **k: told.append("posted"))

    async def _told(*a, **k):
        told.append("updated")
    monkeypatch.setattr(cs, "deliver_card_update", _told)
    monkeypatch.setattr(cs, "notify_progress_finished", _told)
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 3, 3, room=True)
    first = await _advance(door, mk, seed, wid)
    assert door.cards == [wid]
    async with mk() as s:
        mid = await wl.refresh_in(s, wid)
    rows = await _rows(mk, "SELECT id, kind, sender_ptype, sender_id, card FROM chat_messages WHERE conversation_id = :c", c=seed.room)
    assert [(r[0], r[1], r[2], r[3]) for r in rows] == [(mid, "card", "agent", seed.commissioner)] and told == ["posted"]
    card = rows[0][4] if isinstance(rows[0][4], dict) else json.loads(rows[0][4])
    assert card["type"] == "progress" and [s["state"] for s in card["data"]["steps"]] == ["running", "pending"]
    assert await _rows(mk, "SELECT card_message_id FROM agent_workflows WHERE id = :w", w=wid) == [(mid,)]
    await _settle(mk, first["posted_order_id"])
    await _advance(door, mk, seed, wid)
    async with mk() as s:
        assert await wl.refresh_in(s, wid) == mid                                    # the same card, kept current in place
    [(mid2, rev, card2)] = await _rows(mk, "SELECT id, card_rev, card FROM chat_messages WHERE conversation_id = :c", c=seed.room)
    card2 = card2 if isinstance(card2, dict) else json.loads(card2)
    assert mid2 == mid and rev == 1 and [s["state"] for s in card2["data"]["steps"]] == ["done", "running"]
    assert told == ["posted", "updated", "updated"]


# ─────────────────────────────── V0677 77-WF2: dependencies, advance on settle, a split is no pass ───────────────────────────

async def _settle_by_split(mk, oid, worker="2.5", poster="2.5"):
    """The order settled through its dispute's resolution, as routers/guild.split_disputed_order writes it: status settled and its
    `settled` event naming the split and the two shares."""
    async with mk() as s:
        seq = (await s.execute(text("SELECT COALESCE(MAX(seq), 0) + 1 FROM guild_order_events WHERE order_id = :o"), {"o": oid})).scalar()
        await s.execute(text("UPDATE guild_work_orders SET status = 'settled', worker_did = 'did:theprotocol:home.test:a-worker', "
                             "deliverable = CAST(:d AS JSONB), settled_at = now() WHERE id = :o"), {"d": json.dumps({"text": "half"}), "o": oid})
        await s.execute(text("INSERT INTO guild_order_events (order_id, seq, event_type, actor_did, payload) VALUES "
                             "(:o, :q, 'settled', 'admin', CAST(:p AS JSONB))"),
                        {"o": oid, "q": seq, "p": json.dumps({"resolution": "split", "worker": worker, "poster": poster})})
        await s.commit()


async def test_wf2_a_step_settled_by_a_split_after_a_dispute_is_no_pass(mk, door):
    """WF2's defect, red first: the one receipt rule counted a step whose order settled through its dispute's resolution as a pass, so the
    run's next step posted from the treasury. The step now has no receipt and nothing after it posts; it waits for an act."""
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 4, 4)
    first = await _advance(door, mk, seed, wid)
    await _settle_by_split(mk, first["posted_order_id"])
    out = await _advance(door, mk, seed, wid)
    assert out["posted_order_id"] is None and len(await _orders(mk, seed)) == 1 and len(door.deposits) == 1
    assert await _rows(mk, "SELECT step_key, receipt IS NULL FROM agent_workflow_steps WHERE workflow_id = :w ORDER BY position", w=wid) == [
        ("s1", True), ("s2", True)]


async def _make_with(door, mk, seed, steps, *, org=True):
    """A run whose steps are written in full: [(key, budget, depends_on or None), ...]."""
    body = {"title": "The wave", "total_budget": sum(b for _k, b, _d in steps),
            "steps": [{"key": k, "role": f"worker {k}", "budget": b, "spec": f"part {k}", **({"depends_on": d} if d is not None else {})}
                      for k, b, d in steps]}
    if org:
        body["organization_id"] = seed.org
    async with mk() as db:
        return (await door.W.create(db, seed.commissioner if org else seed.own, body,
                                    agent=_as(seed, "commissioner" if org else "own")))["id"]


async def _act(door, mk, seed, wid, act, key, who="commissioner"):
    async with mk() as db:
        return await getattr(door.W, act)(db, _as(seed, who), wid, key)


async def _step_rows(mk, wid):
    return {k: (o, a, sk) for k, o, a, sk in await _rows(
        mk, "SELECT step_key, order_id, attempt, skipped_at IS NOT NULL FROM agent_workflow_steps WHERE workflow_id = :w", w=wid)}


async def test_wf2_two_steps_that_depend_on_the_first_post_when_it_settles_and_one_above_the_day_budget_waits(mk, door):
    """The design's proof, its first half: two steps depend on the first; when it settles they post through the door, each from the
    treasury; one that would pass the organization's day budget parks with the limit named, and the other goes on."""
    seed = await _seed(mk, settings={"procurement_limit_day": "12"})
    wid = await _make_with(door, mk, seed, [("s1", 4, []), ("s2", 5, ["s1"]), ("s3", 5, ["s1"])])
    first = await _advance(door, mk, seed, wid)
    assert first["posted_order_ids"] == [first["posted_order_id"]] and first["steps"][1]["waits_on"] == ["s1"]
    await _settle(mk, first["posted_order_id"])
    out = await _advance(door, mk, seed, wid)
    rows = await _step_rows(mk, wid)
    assert out["posted_order_ids"] == [rows["s2"][0]] and rows["s3"][0] is None
    want = ("the organization's budget is 12 a day: 9 is committed in the last 24 h, this draw is 5. An org owner can raise "
            "procurement_limit_day in Settings.")
    assert out["parked_steps"] == [{"step": "s3", "sentence": want}] and out["parked"] == {"step": "s3", "sentence": want}
    assert door.deposits == [(seed.treasury, Decimal(4), first["posted_order_id"]), (seed.treasury, Decimal(5), rows["s2"][0])]
    assert out["steps"][2]["acts"] == ["post_again", "skip"] and out["steps"][0]["receipt"]


async def test_wf2_a_step_on_two_dependencies_posts_only_when_both_have_passed(mk, door):
    """session-lead's gap on WF2: a fan-in. s1; s2 and s3 on s1; s4 on [s2, s3]. s2 passing alone posts nothing for s4 (it waits on s3);
    s3 passing then posts it. A step waiting on its first dependency alone would post s4 after s2."""
    seed = await _seed(mk)
    wid = await _make_with(door, mk, seed, [("s1", 1, []), ("s2", 1, ["s1"]), ("s3", 1, ["s1"]), ("s4", 1, ["s2", "s3"])])
    first = await _advance(door, mk, seed, wid)
    await _settle(mk, first["posted_order_id"])
    fan_out = await _advance(door, mk, seed, wid)
    rows = await _step_rows(mk, wid)
    assert sorted(fan_out["posted_order_ids"]) == sorted([rows["s2"][0], rows["s3"][0]]) and rows["s4"][0] is None
    await _settle(mk, rows["s2"][0])
    one = await _advance(door, mk, seed, wid)
    assert one["posted_order_ids"] == [] and (await _step_rows(mk, wid))["s4"][0] is None
    assert one["steps"][3]["waits_on"] == ["s3"] and one["steps"][3]["depends_on"] == ["s2", "s3"]
    await _settle(mk, rows["s3"][0])
    both = await _advance(door, mk, seed, wid)
    s4 = (await _step_rows(mk, wid))["s4"][0]
    assert s4 and both["posted_order_ids"] == [s4] and len(door.deposits) == 4


async def test_wf2_a_step_whose_order_ended_is_posted_again_under_a_new_attempt_and_key(mk, door):
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 4, 4)
    first = await _advance(door, mk, seed, wid)
    async with mk() as s:
        await s.execute(text("UPDATE guild_work_orders SET status = 'cancelled' WHERE id = :o"), {"o": first["posted_order_id"]})
        await s.commit()
    still = await _advance(door, mk, seed, wid)                          # an ended step is never posted again by advance
    assert still["posted_order_ids"] == [] and still["steps"][0]["acts"] == ["post_again", "skip"]
    again = await _act(door, mk, seed, wid, "post_again", "s1")
    rows = await _step_rows(mk, wid)
    assert again["acted"] == {"step": "s1", "act": "post_again"} and again["posted_order_id"] == rows["s1"][0] != first["posted_order_id"]
    assert rows["s1"][1] == 2 and len(door.deposits) == 2
    assert any(key[1] == f"workflow-{wid}-s1-2" for key in door.replay), sorted(k[1] for k in door.replay)


async def test_wf2_two_presses_of_post_again_at_once_post_one_order(mk, door, monkeypatch):
    """92-UK2: the second press has read the step before the first one wrote it, so the first runs whole inside that window."""
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 4, 4)
    first = await _advance(door, mk, seed, wid)
    async with mk() as s:
        await s.execute(text("UPDATE guild_work_orders SET status = 'cancelled' WHERE id = :o"), {"o": first["posted_order_id"]})
        await s.commit()
    read_on, inside = door.W._read_own_permit, []

    async def meanwhile(db, agent, w, request):
        await read_on(db, agent, w, request)
        if not inside:
            inside.append(True)
            await _act(door, mk, seed, wid, "post_again", "s1")
    monkeypatch.setattr(door.W, "_read_own_permit", meanwhile)
    await _act(door, mk, seed, wid, "post_again", "s1")
    rows = await _step_rows(mk, wid)
    assert rows["s1"][1] == 2, rows
    assert len(door.deposits) == 2, door.deposits        # the first post and one more


async def test_wf2_a_skip_that_read_the_step_before_post_again_wrote_closes_nothing(mk, door, monkeypatch):
    """92-UK2: the step was posted again inside the skip's window: its new order is open and funded, so the step is not skipped."""
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 4, 4)
    first = await _advance(door, mk, seed, wid)
    async with mk() as s:
        await s.execute(text("UPDATE guild_work_orders SET status = 'cancelled' WHERE id = :o"), {"o": first["posted_order_id"]})
        await s.commit()
    read_on, inside = door.W._read_own_permit, []

    async def meanwhile(db, agent, w, request):
        await read_on(db, agent, w, request)
        if not inside:
            inside.append(True)
            await _act(door, mk, seed, wid, "post_again", "s1")
    monkeypatch.setattr(door.W, "_read_own_permit", meanwhile)
    with pytest.raises(HTTPException) as e:
        await _act(door, mk, seed, wid, "skip", "s1")
    assert e.value.status_code == 409 and "waits for no act" in e.value.detail, e.value.detail
    rows = await _step_rows(mk, wid)
    assert rows["s1"][1] == 2 and rows["s1"][0] and not rows["s1"][2], rows


async def test_wf2_a_split_step_is_skipped_or_posted_again_and_a_skip_is_on_the_chain(mk, door):
    from agentvault_registry.services import workflow_rules as wr
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 4, 4)
    first = await _advance(door, mk, seed, wid)
    await _settle_by_split(mk, first["posted_order_id"])
    view = (await _advance(door, mk, seed, wid))["steps"][0]
    assert view["no_pass"]["resolution"] == "split" and view["acts"] == ["post_again", "skip"] and view["needs_attention"] is True
    with pytest.raises(HTTPException) as e:
        await _act(door, mk, seed, wid, "skip", "s1", who="colleague")    # only the run's commissioner acts on its steps
    assert e.value.status_code == 403
    out = await _act(door, mk, seed, wid, "skip", "s1")
    s1 = out["steps"][0]
    assert s1["skipped"]["by"] == seed.commissioner and s1["output_hash"] == wr.output_hash(door.W.SKIPPED_OUTPUT) and out["chain_ok"]
    assert out["posted_order_id"] and len(door.deposits) == 2                                    # s2 goes on after the skip
    with pytest.raises(HTTPException) as e:
        await _act(door, mk, seed, wid, "skip", "s2")                     # s2's order is open: it waits for no act
    assert e.value.status_code == 409
    # the other act on another run: the split step posted again, a new order for the same step
    wid2 = await _make(door, mk, seed, 4, 4)
    f2 = await _advance(door, mk, seed, wid2)
    await _settle_by_split(mk, f2["posted_order_id"])
    again = await _act(door, mk, seed, wid2, "post_again", "s1")
    assert again["posted_order_id"] not in (None, f2["posted_order_id"]) and (await _step_rows(mk, wid2))["s1"][1] == 2


async def test_wf2_the_run_advances_when_its_order_settles_and_the_sweep_is_the_backstop(mk, door, monkeypatch):
    """Nobody calls advance: the settle's wake posts the next step, as the commissioner; the sweep does the same for a wake that did not
    run; a commissioner that is no longer active posts nothing."""
    import asyncio
    from agentvault_registry import database
    monkeypatch.setattr(database, "AsyncSessionLocal", mk)
    monkeypatch.setattr(door.W, "WAKE_DELAY_S", 0)
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 4, 4, 4)
    first = await _advance(door, mk, seed, wid)
    await _settle(mk, first["posted_order_id"])
    door.W.wake_for_order(first["posted_order_id"])
    await asyncio.gather(*list(door.W._WAKES))
    rows = await _step_rows(mk, wid)
    assert rows["s2"][0] and len(door.deposits) == 2                     # posted by the wake
    await _settle(mk, rows["s2"][0])
    async with mk() as db:
        assert await door.W.sweep(db) >= 1
    rows = await _step_rows(mk, wid)
    assert rows["s3"][0] and len(door.deposits) == 3                     # posted by the sweep
    # a commissioner that is no longer active: the sweep posts nothing in its name
    wid2 = await _make(door, mk, seed, 4, 4)
    f2 = await _advance(door, mk, seed, wid2)
    await _settle(mk, f2["posted_order_id"])
    async with mk() as s:
        await s.execute(text("UPDATE agents SET status = 'suspended' WHERE did = :d"), {"d": seed.commissioner})
        await s.commit()
    async with mk() as db:
        await door.W.sweep(db)
    assert (await _step_rows(mk, wid2))["s2"][0] is None and len(door.deposits) == 4


async def test_wf2_the_cap_is_a_setting_for_an_organizations_run_and_dependencies_name_earlier_steps(mk, door, monkeypatch):
    seed = await _seed(mk)
    monkeypatch.setenv("ORG_WORKFLOW_MAX_STEPS", "2")
    with pytest.raises(HTTPException) as e:
        await _make_with(door, mk, seed, [("a", 1, None), ("b", 1, None), ("c", 1, None)])
    assert e.value.status_code == 422 and "1 to 2" in e.value.detail
    monkeypatch.setenv("ORG_WORKFLOW_MAX_STEPS", "13")
    await _make_with(door, mk, seed, [(f"k{i}", 1, None) for i in range(13)])                   # 13 for an organization's run
    for steps, why in (([("a", 1, ["b"]), ("b", 1, None)], "earlier"), ([("a", 1, None), ("b", 1, ["a", "a"])], "twice"),
                       ([("a", 1, ["a"])], "earlier")):
        with pytest.raises(HTTPException) as e:
            await _make_with(door, mk, seed, steps)
        assert e.value.status_code == 422 and why in e.value.detail, e.value.detail
    with pytest.raises(HTTPException) as e:
        await _make_with(door, mk, seed, [("a", 1, None), ("b", 1, ["a"])], org=False)          # an agent's own names none
    assert e.value.status_code == 422 and "organization" in e.value.detail


async def test_wf2_a_kept_id_is_never_skipped_and_is_posted_again_under_the_same_id(mk, door, monkeypatch):
    from agentvault_registry.routers import guild
    real = guild.guild_escrow.escrow_deposit

    async def _moved_then_400(did, amount, oid, *a, **k):
        raise guild.guild_escrow.GuildEscrowError(400, "escrow deposit failed: Treasury receive failed")
    monkeypatch.setattr(guild.guild_escrow, "escrow_deposit", _moved_then_400)
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 5)
    await _advance(door, mk, seed, wid)
    [(kept, attempt, _sk)] = (await _step_rows(mk, wid)).values()
    assert kept and attempt == 1
    with pytest.raises(HTTPException) as e:
        await _act(door, mk, seed, wid, "skip", "s1")
    assert e.value.status_code == 409 and e.value.detail == door.W.KEPT_NO_SKIP.format(step="s1", oid=kept)
    monkeypatch.setattr(guild.guild_escrow, "escrow_deposit", real)       # the rig's: the deposit now answers
    out = await _act(door, mk, seed, wid, "post_again", "s1")
    assert out["posted_order_id"] == kept and (await _step_rows(mk, wid))["s1"][1] == 1


async def test_wf2_migration_0292_adds_its_columns_and_its_downgrade_takes_them_away(mk):
    mod = importlib.util.module_from_spec(spec := importlib.util.spec_from_file_location(
        "m0292", ALEMBIC / "versions" / "0292_org_workflow_deps.py"))
    spec.loader.exec_module(mod)
    assert mod.revision == "0292_org_workflow_deps" and (ALEMBIC / "versions" / f"{mod.down_revision}.py").exists()
    engine = create_async_engine(URL)
    want = {f"agent_workflow_steps.{c}" for c in ("depends_on", "attempt", "skipped_at", "skipped_by")}
    try:
        _alembic("downgrade", mod.down_revision)
        assert not want & (await _shape(engine))[0]
        _alembic("upgrade", mod.revision)
        assert want <= (await _shape(engine))[0]
    finally:
        _alembic("upgrade", "head")
        await engine.dispose()


# ─────────────────────────────── V0677 77-WF3: a step's agreed test ───────────────────────────────
# session-lead (work room seq 2675): the step's test travels through A10's hook, the organization door's `test`, which the Guild's post records
# on the order before the escrow; with GUILD_ACCEPTANCE_MODE off the step posts without it and its view says not agreed.

STEP_TEST = {"kind": "schema", "params": {"schema": {"type": "object"}}}


async def _make_tested(door, mk, seed, *, org=True, test=STEP_TEST):
    steps = [{"key": "s1", "role": "worker s1", "budget": 2, "spec": "part s1", "test": test},
             {"key": "s2", "role": "worker s2", "budget": 2, "spec": "part s2"}]
    body = {"title": "The wave", "total_budget": 4, "steps": steps, **({"organization_id": seed.org} if org else {})}
    who = "commissioner" if org else "own"
    async with mk() as db:
        return (await door.W.create(db, getattr(seed, who), body, agent=_as(seed, who)))["id"]


async def test_wf3_a_steps_test_is_named_on_its_order_when_agreed_tests_are_on(mk, door, monkeypatch):
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    seed = await _seed(mk)
    wid = await _make_tested(door, mk, seed)
    out = await _advance(door, mk, seed, wid)
    oid = out["posted_order_id"]
    assert oid and not out.get("parked_steps")
    assert await _rows(mk, "SELECT acceptance_kind FROM guild_work_orders WHERE id = :o", o=oid) == [("schema",)]
    events = [e for (e,) in await _rows(mk, "SELECT event_type FROM guild_order_events WHERE order_id = :o ORDER BY seq", o=oid)]
    assert "test_agreed" in events, events
    t = out["steps"][0]["test"]
    assert t["agreed"] is True and t["agreement"] == STEP_TEST and t["note"] is None
    assert out["steps"][1]["test"] is None                                  # a step that names none shows none
    assert door.deposits == [(seed.treasury, Decimal(2), oid)]              # the treasury paid the step once


async def test_wf3_with_agreed_tests_off_the_step_posts_without_its_test_and_reads_not_agreed(mk, door, monkeypatch):
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "off")
    seed = await _seed(mk)
    wid = await _make_tested(door, mk, seed)
    async with mk() as db:
        before = await door.W.view(db, wid)                                  # what the create answers: the run says it before the post
    assert before["steps"][0]["test"]["note"] == door.W.TESTS_OFF and before["steps"][1]["test"] is None
    out = await _advance(door, mk, seed, wid)
    oid = out["posted_order_id"]
    assert oid and not out.get("parked_steps")                              # the door refuses a named test while off: the step is not parked
    assert await _rows(mk, "SELECT acceptance_kind FROM guild_work_orders WHERE id = :o", o=oid) == [(None,)]
    t = out["steps"][0]["test"]
    assert t["agreed"] is False and t["note"] == door.W.NOT_AGREED and t["agreement"] == STEP_TEST
    async with mk() as db:
        again = await door.W.view(db, wid)
    assert again["steps"][0]["test"]["agreed"] is False                      # the read says so too, not only the advance's answer


async def test_wf3_a_steps_test_is_checked_at_create_and_named_only_on_an_organizations_run(mk, door):
    seed = await _seed(mk)
    for test, want in (({"kind": "telepathy"}, "step s1: test: kind: one of"),
                       ({**STEP_TEST, "binding": {"rail": "guild_work_order"}}, "binding is written by the registry"),
                       ({"kind": "schema", "params": {"schema": {"type": "object"}}, "on_pass": "pay"}, "step s1: test: on_pass")):
        with pytest.raises(HTTPException) as e:
            await _make_tested(door, mk, seed, test=test)
        assert e.value.status_code == 422 and want in str(e.value.detail), e.value.detail
    with pytest.raises(HTTPException) as e:
        await _make_tested(door, mk, seed, org=False)
    assert "test is a step of an organization's run" in str(e.value.detail)
    assert await _rows(mk, "SELECT count(*) FROM agent_workflows WHERE owner_did IN (:a, :b)", a=seed.commissioner, b=seed.own) == [(0,)]


def _ancestors(revision: str) -> set:
    """Every revision below `revision` in the chain the migration files write (revision and down_revision, read with ast)."""
    import ast
    down = {}
    for f in (ALEMBIC / "versions").glob("*.py"):
        vals = {}
        for node in ast.parse(f.read_text()).body:
            target = node.targets[0] if isinstance(node, ast.Assign) and len(node.targets) == 1 else getattr(node, "target", None)
            if isinstance(target, ast.Name) and target.id in ("revision", "down_revision") and getattr(node, "value", None) is not None:
                try:
                    vals[target.id] = ast.literal_eval(node.value)
                except ValueError:
                    pass
        if isinstance(vals.get("revision"), str):
            d = vals.get("down_revision")
            down[vals["revision"]] = (d,) if isinstance(d, str) else tuple(d or ())
    seen, todo = set(), list(down.get(revision, ()))
    while todo:
        r = todo.pop()
        if r not in seen:
            seen.add(r)
            todo.extend(down.get(r, ()))
    return seen


async def test_wf3_migration_0295_adds_the_step_test_and_its_downgrade_takes_it_away(mk):
    mod = importlib.util.module_from_spec(spec := importlib.util.spec_from_file_location(
        "m0295", ALEMBIC / "versions" / "0295_workflow_step_test.py"))
    spec.loader.exec_module(mod)
    assert mod.revision == "0295_workflow_step_test"
    # the chain as the files write it: on its branch 0295 merges 0290 and 0292 (one head again); the release cut re-chains it into one
    # line. Either way both are its ancestors, every parent it names exists, and the downgrade goes to the parent the file names.
    parents = (mod.down_revision,) if isinstance(mod.down_revision, str) else tuple(mod.down_revision)
    assert parents and all((ALEMBIC / "versions" / f"{r}.py").exists() for r in parents), parents
    assert {"0290_template_acceptance", "0292_org_workflow_deps"} <= _ancestors(mod.revision), parents
    engine = create_async_engine(URL)
    try:
        _alembic("downgrade", parents[0] if len(parents) == 1 else "0292_org_workflow_deps")
        assert "agent_workflow_steps.test" not in (await _shape(engine))[0]
        _alembic("upgrade", mod.revision)
        assert "agent_workflow_steps.test" in (await _shape(engine))[0]
    finally:
        _alembic("upgrade", "head")
        await engine.dispose()


# ─────────────────────────────── V0677 77-WF4: an organization's runs, listed ───────────────────────────────

async def test_wf4_an_organizations_runs_are_listed_for_its_agents_that_may_commission_with_their_steps_counted(mk, door):
    seed = await _seed(mk)
    wid = await _make_with(door, mk, seed, [("s1", 1, []), ("s2", 1, ["s1"]), ("s3", 1, ["s1"])])
    mine = await _make_with(door, mk, seed, [("a", 1, None)], org=False)          # an agent's own workflow is not the organization's
    first = await _advance(door, mk, seed, wid)
    await _settle(mk, first["posted_order_id"])
    await _advance(door, mk, seed, wid)                                           # s1 done (its receipt), s2 and s3 posted
    async with mk() as db:
        runs = await door.W.list_for_org(db, seed.org)
    assert [r["id"] for r in runs] == [wid] and mine not in [r["id"] for r in runs]
    assert runs[0]["steps"] == {"steps": 3, "posted": 3, "done": 1, "skipped": 0, "parked": 0}
    assert runs[0]["commissioner_did"] == seed.commissioner and runs[0]["status"] == "running" and runs[0]["started_at"]
    assert runs[0]["total_budget"] == "3" or Decimal(runs[0]["total_budget"]) == 3
    async with mk() as db:
        await door.W.require_org_reader(db, seed.org, _as(seed, "colleague"))   # an agent of the organization with its grant reads them
        with pytest.raises(HTTPException) as e:
            await door.W.require_org_reader(db, seed.org, _as(seed, "own"))      # an agent of no organization does not
    assert e.value.status_code in (403, 404) and "commission" in str(e.value.detail)


# ─────────────────────────────── V0679 79-TG: the step's claim, alone ───────────────────────────────

async def test_the_steps_claim_alone_lets_one_of_two_posts_at_once_through_and_the_other_asks_nothing(mk, door, monkeypatch):
    """V0679 79-TG (77-WF5's mutations: the claim without `AND order_id IS NULL` passed every test, because the posting lock and the
    door's key answered first). With no posting lock, two posts of the same step at once, each holding the step as it read before
    either claimed: the run's row lock makes them take turns, exactly one claims the step and asks the door, the other is refused
    (409) and asks nothing."""
    async def _no_lock():
        return None
    monkeypatch.setattr(door.W, "_redis", _no_lock)
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 10)
    async with mk() as s:               # started as advance starts a run: its commissioner, running
        await s.execute(text("UPDATE agent_workflows SET commissioner_did = :a, started_at = now(), status = 'running' WHERE id = :w"),
                        {"a": seed.commissioner, "w": wid})
        await s.commit()
    async with mk() as s:
        w = await door.W._load_workflow(s, wid)
        steps = await door.W._load_steps(s, wid)
    assert [x["order_id"] for x in steps] == [None]

    async def post():
        async with mk() as db:
            return await door.W._post_org_step(db, dict(w), [dict(x) for x in steps], dict(steps[0]), _as(seed, "commissioner"))
    both = await asyncio.gather(post(), post(), return_exceptions=True)
    posted = [x for x in both if not isinstance(x, BaseException)]
    refused = [x for x in both if isinstance(x, HTTPException)]
    assert len(posted) == 1 and len(refused) == 1, both
    assert refused[0].status_code == 409 and "Another call is posting this step" in str(refused[0].detail)
    oid, parked = posted[0]
    assert oid and parked is None
    assert len(door.door_calls) == 1, f"the door was asked {len(door.door_calls)} times: the refused post asks nothing"
    assert await _orders(mk, seed) == [(oid,)] and len(door.deposits) == 1
    assert await _rows(mk, "SELECT order_id FROM agent_workflow_steps WHERE workflow_id = :w", w=wid) == [(oid,)]


# --- 90-GW: an order posted again is the same order, for a run's step too ------------------------------------------------------------------

class _Ledger:
    """The TEG's escrow as a post sees it: one move per key, a key it has forgotten moves again, and every move stays on its row."""

    def __init__(self):
        self.keys, self.rows, self.lose, self.unreached, self.refuse, self.unreadable = set(), [], 0, 0, None, False
        self.gated = []                 # the agent's spend gate, once per count against its day

    async def deposit(self, did, amount, oid, *a, **k):
        import httpx
        from agentvault_registry.routers import guild
        if self.unreached:
            self.unreached -= 1
            raise httpx.ConnectError("the ledger was not reached")
        if self.refuse:      # as the escrow raises it: 91-SI: whether the refusal also speaks about an earlier try under the key
            from agentvault_registry.services.payout_outcome import refused_again
            said = "Insufficient agent balance for treasury receive"
            raise guild.guild_escrow.GuildEscrowError(self.refuse, f"escrow deposit failed: {said}",
                                                      again=refused_again(self.refuse, said))
        if oid not in self.keys:
            self.keys.add(oid)
            self.rows.append((did, Decimal(str(amount)), oid))
        if self.lose:
            self.lose -= 1
            raise httpx.ReadTimeout("the answer was lost")

    async def moved_under(self, db, refs):
        from agentvault_registry.services import forensic_readers
        if self.unreadable:
            raise forensic_readers.ReadFailed("TEG rows: the ledger is down")
        sent = {ref: sum(a for _, a, o in self.rows if ref == f"guildref:{o}:hold") for ref in refs}
        return {ref: amount for ref, amount in sent.items() if amount}


async def _own_run(door, mk, monkeypatch, *budgets):
    """An agent's own run (no organization), its spend gate open, on a ledger of its own."""
    from agentvault_registry import security
    from agentvault_registry.routers import guild
    from agentvault_registry.services import escrow
    ledger = _Ledger()

    async def _gate(db, did, amount, **k):
        ledger.gated.append((did, Decimal(str(amount))))
    monkeypatch.setattr(guild.guild_escrow, "escrow_deposit", ledger.deposit)
    monkeypatch.setattr(escrow, "moved_under", ledger.moved_under)
    monkeypatch.setattr(security, "enforce_agent_spend", _gate)
    seed = await _seed(mk)
    return ledger, seed, await _make(door, mk, seed, *budgets, who="own", org=False)


async def _claim(mk, wid):
    return (await _rows(mk, "SELECT order_id FROM agent_workflow_steps WHERE workflow_id = :w ORDER BY position", w=wid))[0][0]


async def _cancel(door, mk, seed, wid, who="own"):
    async with mk() as db:
        return await door.W.cancel(db, _as(seed, who), wid)


async def _status(mk, wid):
    return (await _rows(mk, "SELECT status FROM agent_workflows WHERE id = :w", w=wid))[0][0]


async def test_an_agents_own_step_keeps_its_id_after_a_lost_answer_and_takes_its_bounty_once(mk, door, monkeypatch):
    """The bounty moved and its answer was lost. The step keeps the order's id, the run is neither cancelled nor finished, and the next
    advance, a day later (the ledger's key forgotten), writes that order and moves nothing."""
    import httpx
    ledger, seed, wid = await _own_run(door, mk, monkeypatch, 5)
    ledger.lose = 1
    with pytest.raises(HTTPException) as e:
        await _advance(door, mk, seed, wid, who="own")
    assert e.value.status_code == 502 and e.value.detail == door.W.NO_ANSWER_OWN, e.value.detail
    kept = await _claim(mk, wid)
    assert kept and [o for _, _, o in ledger.rows] == [kept]
    assert await _rows(mk, "SELECT id FROM guild_work_orders WHERE id = :o", o=kept) == []
    with pytest.raises(HTTPException) as e:
        await _cancel(door, mk, seed, wid)
    assert e.value.status_code == 409
    assert e.value.detail == door.W.UNWRITTEN_SENTENCE.format(steps="s1", next=door.W.UNWRITTEN_OWN)
    assert await _status(mk, wid) == "draft" and await _claim(mk, wid) == kept
    ledger.keys.clear()
    out = await _advance(door, mk, seed, wid, who="own")
    assert out["posted_order_id"] == kept and len(ledger.rows) == 1, ledger.rows
    assert ledger.gated == [(seed.own, Decimal(5))], ledger.gated          # one count of the agent's day, one move, one order
    assert await _rows(mk, "SELECT id, poster_did FROM guild_work_orders WHERE id = :o", o=kept) == [(kept, seed.own)]
    with pytest.raises(HTTPException) as e:                  # now there is an order to cancel first, and the sentence says so
        await _cancel(door, mk, seed, wid)
    assert e.value.detail.startswith("Cancel or settle the open step order first"), e.value.detail


@pytest.mark.parametrize("never_reached", [False, True], ids=["on the first try", "after a try that never reached the ledger"])
async def test_the_ledgers_refusal_frees_the_step(mk, door, monkeypatch, never_reached):
    """A refusal that proves nothing was taken: the step has no id any more, and the run can be cancelled."""
    import httpx
    ledger, seed, wid = await _own_run(door, mk, monkeypatch, 5)
    if never_reached:
        ledger.unreached = 1
        with pytest.raises(HTTPException) as e:
            await _advance(door, mk, seed, wid, who="own")
        assert e.value.status_code == 502
        assert await _claim(mk, wid) is not None
    ledger.refuse = 400                 # the ledger's own refusal for the balance, said after it has looked the key up
    with pytest.raises(HTTPException) as e:
        await _advance(door, mk, seed, wid, who="own")
    assert e.value.status_code == 402 and await _claim(mk, wid) is None and ledger.rows == []
    assert (await _cancel(door, mk, seed, wid))["status"] == "cancelled"


async def test_a_refusal_before_the_deposit_says_nothing_about_an_earlier_try(mk, door, monkeypatch):
    """The step keeps the id of a try whose outcome is not known, whatever the next try is refused for before it reaches the ledger."""
    import httpx
    from agentvault_registry import security
    ledger, seed, wid = await _own_run(door, mk, monkeypatch, 5)
    ledger.lose = 1
    with pytest.raises(HTTPException):
        await _advance(door, mk, seed, wid, who="own")
    kept = await _claim(mk, wid)
    ledger.unreadable = True
    with pytest.raises(HTTPException) as e:
        await _advance(door, mk, seed, wid, who="own")
    assert e.value.status_code == 503 and e.value.detail.endswith("Try again in a moment."), e.value.detail
    assert await _claim(mk, wid) == kept
    ledger.unreadable = False

    async def _no(*a, **k):
        raise HTTPException(403, "the spend policy says no")
    ledger.rows, moved = [], ledger.rows                     # the ledger's row is not there, so the gate is asked
    monkeypatch.setattr(security, "enforce_agent_spend", _no)
    with pytest.raises(HTTPException) as e:
        await _advance(door, mk, seed, wid, who="own")
    assert e.value.status_code == 403 and await _claim(mk, wid) == kept and moved


async def test_a_fresh_step_that_cannot_ask_the_ledger_is_not_claimed(mk, door, monkeypatch):
    ledger, seed, wid = await _own_run(door, mk, monkeypatch, 5)
    ledger.unreadable = True
    with pytest.raises(HTTPException) as e:
        await _advance(door, mk, seed, wid, who="own")
    assert e.value.status_code == 503 and await _claim(mk, wid) is None and ledger.rows == []


async def test_an_organizations_run_with_no_order_yet_says_that_it_asks_again_by_itself(mk, door, monkeypatch):
    import httpx
    from agentvault_registry.routers import guild
    from agentvault_registry.services import escrow
    ledger = _Ledger()
    ledger.lose = 1
    monkeypatch.setattr(guild.guild_escrow, "escrow_deposit", ledger.deposit)
    monkeypatch.setattr(escrow, "moved_under", ledger.moved_under)
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 5)
    with pytest.raises(httpx.ReadTimeout):              # a machine's caller keeps the raw error, and the step its id
        await _advance(door, mk, seed, wid)
    with pytest.raises(HTTPException) as e:
        await _cancel(door, mk, seed, wid, who="colleague")
    assert e.value.detail == door.W.UNWRITTEN_SENTENCE.format(steps="s1", next=door.W.UNWRITTEN_ORG), e.value.detail
    assert await _status(mk, wid) == "running" and len(ledger.rows) == 1


# --- 90-GW: a cancel of a run whose step has an id and no order asks the ledger ---------------------------------------------------------

async def _left_open(mk, door, monkeypatch, *, landed: bool):
    """An agent's own run whose last post ended with its outcome not known, with the bounty on the ledger or not."""
    ledger, seed, wid = await _own_run(door, mk, monkeypatch, 5)
    if landed:
        ledger.lose = 1
    else:
        ledger.unreached = 1
    with pytest.raises(HTTPException) as e:
        await _advance(door, mk, seed, wid, who="own")
    assert e.value.status_code == 502 and e.value.detail == door.W.NO_ANSWER_OWN
    [(step_id, kept)] = await _rows(mk, "SELECT id, order_id FROM agent_workflow_steps WHERE workflow_id = :w", w=wid)
    assert kept and door.redis.kv.get(door.W._unsure_key(step_id)) and not door.redis.kv.get(door.W._lock_key(step_id))
    return ledger, seed, wid, step_id, kept


async def _stays_open(mk, door, seed, wid, kept, code, sentence, who="own"):
    before = await _status(mk, wid)
    with pytest.raises(HTTPException) as e:
        await _cancel(door, mk, seed, wid, who=who)
    assert e.value.status_code == code and e.value.detail == sentence, e.value.detail
    assert await _status(mk, wid) == before != "cancelled" and await _claim(mk, wid) == kept


async def test_a_cancel_with_the_bounty_on_the_ledger_is_refused(mk, door, monkeypatch):
    ledger, seed, wid, step_id, kept = await _left_open(mk, door, monkeypatch, landed=True)
    await door.redis.delete(door.W._unsure_key(step_id))                      # however long ago it was
    await _stays_open(mk, door, seed, wid, kept, 409, door.W.UNWRITTEN_SENTENCE.format(steps="s1", next=door.W.UNWRITTEN_OWN))
    assert door.redis.kv.get(door.W._lock_key(step_id)) is None               # the cancel let the posting lock go again


async def test_a_cancel_waits_while_an_empty_ledger_cannot_be_believed_yet(mk, door, monkeypatch):
    """Nothing is on the ledger, and the last try's outcome was not known: a deposit may still be on its way. Once that is over the cancel
    goes through and no step keeps an id."""
    ledger, seed, wid, step_id, kept = await _left_open(mk, door, monkeypatch, landed=False)
    await _stays_open(mk, door, seed, wid, kept, 409, door.W.BEING_POSTED)
    await door.redis.delete(door.W._unsure_key(step_id))                      # its 120 seconds ran out
    await door.redis.set(door.W._lock_key(step_id), "1")                      # a call is posting it right now
    await _stays_open(mk, door, seed, wid, kept, 409, door.W.BEING_POSTED)
    assert door.redis.kv.get(door.W._lock_key(step_id)) == "1"                # that call's lock is not this cancel's to drop
    await door.redis.delete(door.W._lock_key(step_id))
    assert (await _cancel(door, mk, seed, wid))["status"] == "cancelled"
    assert await _claim(mk, wid) is None and ledger.rows == [] and door.redis.kv.get(door.W._lock_key(step_id)) is None


async def test_a_cancel_that_cannot_read_the_ledger_leaves_the_run_open(mk, door, monkeypatch):
    ledger, seed, wid, step_id, kept = await _left_open(mk, door, monkeypatch, landed=False)
    await door.redis.delete(door.W._unsure_key(step_id))
    ledger.unreadable = True
    await _stays_open(mk, door, seed, wid, kept, 503, door.W.CANCEL_UNREAD)
    assert door.redis.kv.get(door.W._lock_key(step_id)) is None


async def test_a_run_cancelled_while_an_advance_was_on_its_way_posts_nothing(mk, door, monkeypatch):
    ledger, seed, wid, step_id, kept = await _left_open(mk, door, monkeypatch, landed=False)
    real = door.redis.set

    async def _cancelled_first(key, value, **kw):
        if key == door.W._lock_key(step_id):                                  # between this call's read of the run and its post
            async with mk() as db:
                await db.execute(text("UPDATE agent_workflows SET status = 'cancelled' WHERE id = :w"), {"w": wid})
                await db.commit()
        return await real(key, value, **kw)
    monkeypatch.setattr(door.redis, "set", _cancelled_first)
    with pytest.raises(HTTPException) as e:
        await _advance(door, mk, seed, wid, who="own")
    assert e.value.status_code == 409 and e.value.detail == door.W.CANCELLED
    assert ledger.rows == [] and await _rows(mk, "SELECT id FROM guild_work_orders WHERE id = :o", o=kept) == []


@pytest.mark.parametrize("answer", [409, None], ids=["the ledger says an earlier one still runs", "a lost answer"])
async def test_an_organizations_parked_step_is_freed_only_when_its_last_try_is_over(mk, door, monkeypatch, answer):
    """An organization's run has the same dead end: a step that keeps an id of a deposit that never moved. The cancel asks the ledger."""
    import httpx
    from agentvault_registry.routers import guild
    from agentvault_registry.services import escrow
    ledger = _Ledger()

    async def _says(did, amount, oid, *a, **k):
        if answer:
            raise guild.guild_escrow.GuildEscrowError(answer, "escrow deposit failed: in progress")
        raise httpx.ReadTimeout("the answer was lost")
    monkeypatch.setattr(guild.guild_escrow, "escrow_deposit", _says)
    monkeypatch.setattr(escrow, "moved_under", ledger.moved_under)
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 5)
    if answer:
        out = await _advance(door, mk, seed, wid)
        assert out["parked"]["step"] == "s1"
    else:
        with pytest.raises(httpx.ReadTimeout):
            await _advance(door, mk, seed, wid)
    [(step_id, kept)] = await _rows(mk, "SELECT id, order_id FROM agent_workflow_steps WHERE workflow_id = :w", w=wid)
    assert kept and door.redis.kv.get(door.W._unsure_key(step_id))
    with pytest.raises(HTTPException) as e:
        await _cancel(door, mk, seed, wid, who="colleague")
    assert e.value.detail == door.W.BEING_POSTED and await _claim(mk, wid) == kept, e.value.detail
    await door.redis.delete(door.W._unsure_key(step_id))
    await door.redis.delete(door.W._lock_key(step_id))                        # the organization's run holds it after a lost answer
    assert (await _cancel(door, mk, seed, wid, who="colleague"))["status"] == "cancelled"
    assert await _claim(mk, wid) is None


async def test_one_run_lets_one_through_and_the_next_one_after_it(mk):
    """92-UK2 (services/one_run): the lock of the staking repair, against a real Postgres, across commits of the act's own session."""
    from agentvault_registry.services.one_run import one_run
    async with mk() as a, mk() as b:
        async with one_run(a, "repair") as first:
            await a.commit()                                       # the act commits while it runs
            async with one_run(b, "repair") as second:
                async with one_run(b, "another") as other:
                    assert (first, second, other) == (True, False, True)
        async with one_run(b, "repair") as later:
            assert later is True
