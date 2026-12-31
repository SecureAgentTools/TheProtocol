"""V0669 T9 (order gwo_810d31c5; design DESIGN_2026-11-20_B_ORG_COMMISSIONING.md, O4): the DEVELOPER door names a room, on a REAL Postgres.

C1 gave the agent door its room (OrgAgentOrderCreate.room_id; POST /org-orders/{org}/{oid}/room). The developer door (POST /organizations/{org}/work-orders) had none: its
body carried no room_id, and the order could not be named into one afterwards. Now:
  1. `room_id` on the post is checked against the posting MEMBER through the Guild's own refusal (guild_live_card.room_refusal, asked of the developer as a developer
     principal), before the escrow: a room the member takes no part in answers 422 "room_id: ..." and nothing moves; a room they take part in is accepted, the order
     carries it and its card is queued (guild_live_card.refresh_soon);
  2. POST /organizations/{org}/work-orders/{oid}/room names the room later (org admin; one room per order; the same refusal; the card posted after the commit);
  3. the agent door's room tests and the Guild's own (the poster agent's) are unchanged (the controls).
The door's outside effects are stubbed as in test_org_commission_db.py (the replay cache, the TEG's balance and escrow, the jurisdiction check, the event, the audit row, the card
write, which is guild_live_card's own and its own tests'); the organization, its members, the rooms, their participants and the orders are real rows.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import datetime as dt
import os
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

NOW = dt.datetime.now(dt.timezone.utc)


@pytest.fixture
async def maker(monkeypatch):
    from agentvault_registry.models import Base
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
        await conn.execute(text("ALTER TABLE guild_work_orders ADD COLUMN IF NOT EXISTS resolved_worker_amt NUMERIC(30,10)"))
        await conn.execute(text("ALTER TABLE guild_work_orders ADD COLUMN IF NOT EXISTS resolved_poster_amt NUMERIC(30,10)"))
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr("agentvault_registry.database.AsyncSessionLocal", sessions)      # 91-SI: what runs in a session of its own
    yield sessions
    await engine.dispose()


async def _seed(maker):
    """An organization with its own treasury; an owner (a member who takes part in the room), a plain member who does not; two rooms (one the owner is in)."""
    from agentvault_registry.models import (Agent, Conversation, ConversationParticipant, Developer, Organization, OrganizationMember)
    async with maker() as s:
        devs = []
        for name in ("owner", "member"):
            d = Developer(name=f"{name}-{uuid.uuid4().hex[:6]}", email=f"{name}{uuid.uuid4().hex[:6]}@test.local", hashed_password="x", is_verified=True)
            s.add(d)
            devs.append(d)
        await s.flush()
        treasury = f"did:theprotocol:home.test:treasury-{uuid.uuid4()}"
        s.add(Agent(did=treasury, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x", creator_developer_id=devs[0].id, status="active",
                    enforcement_status="active"))
        await s.flush()
        org = Organization(id=str(uuid.uuid4()), name="Sessions", slug=f"sessions-{uuid.uuid4().hex[:6]}", owner_id=devs[0].id, is_active=True, settings={},
                           treasury_agent_did=treasury)
        s.add(org)
        await s.flush()
        s.add(OrganizationMember(id=str(uuid.uuid4()), organization_id=org.id, developer_id=devs[0].id, role="owner", is_active=True))
        s.add(OrganizationMember(id=str(uuid.uuid4()), organization_id=org.id, developer_id=devs[1].id, role="member", is_active=True))
        rooms = []
        for title in ("Release work", "Another room"):
            c = Conversation(id=str(uuid.uuid4()), kind="room", title=title, created_by_ptype="developer", created_by_id=str(devs[0].id))
            s.add(c)
            rooms.append(c.id)
        await s.flush()
        s.add(ConversationParticipant(id=str(uuid.uuid4()), conversation_id=rooms[0], ptype="developer", developer_id=devs[0].id, state="active", role="owner"))
        s.add(ConversationParticipant(id=str(uuid.uuid4()), conversation_id=rooms[1], ptype="developer", developer_id=devs[1].id, state="active", role="member"))
        await s.commit()
        return types.SimpleNamespace(owner=devs[0].id, member=devs[1].id, org=org.id, treasury=treasury, room_in=rooms[0], room_out=rooms[1])


def _build_door(monkeypatch, stub_card):
    from agentvault_registry.routers import guild
    from agentvault_registry.routers import organizations as orgs
    from agentvault_registry.services import admin_audit, guild_live_card, jurisdiction
    from agentvault_registry.services.idempotency import cache
    from agentvault_registry.services.exchange_service import mover
    d = types.SimpleNamespace(orgs=orgs, deposits=[], refreshed=[], posted_now=[])

    async def _nothing(*a, **k):
        return None

    async def _lookup(scope, key, body, principal=None):
        return None, None

    async def _balance(did):
        return Decimal(1000)

    async def _deposit(did, amount, oid, *a, **k):
        d.deposits.append((did, str(amount), oid))

    async def _post_now(oid):
        d.posted_now.append(oid)
        return "card-1"
    monkeypatch.setenv("GUILD_ENABLED", "true")
    monkeypatch.setattr(cache, "idempotency_lookup", _lookup)
    monkeypatch.setattr(cache, "idempotency_store", _nothing)
    monkeypatch.setattr(mover, "agent_balance", _balance)
    monkeypatch.setattr(jurisdiction, "check_jurisdiction", _nothing)
    monkeypatch.setattr(guild.guild_escrow, "escrow_deposit", _deposit)
    from agentvault_registry.services import escrow as escrow_rail
    real_moved = escrow_rail.moved_under

    async def _moved(db, refs):                  # the ledger's rows: a post with an order id asks before it sends its bounty (90-GW)
        refs = list(refs)
        if not all(r.endswith((":hold", ":hold_back")) for r in refs):
            return await real_moved(db, refs)
        return {f"guildref:{o}:hold": Decimal(a) for _, a, o in d.deposits if f"guildref:{o}:hold" in refs}
    monkeypatch.setattr(escrow_rail, "moved_under", _moved)
    monkeypatch.setattr(guild, "_emit", lambda *a, **k: None)
    monkeypatch.setattr(guild, "_notify_owners", lambda *a, **k: None)
    monkeypatch.setattr(guild.guild_contract_mirror, "sync_from_order", _nothing)
    if stub_card:
        monkeypatch.setattr(guild_live_card, "refresh_soon", lambda oid, *a, **k: d.refreshed.append(oid))
        monkeypatch.setattr(guild_live_card, "post_now", _post_now)
    monkeypatch.setattr(admin_audit, "log_admin_action", _nothing)
    from agentvault_registry.services import organization_service
    monkeypatch.setattr(organization_service, "_emit_org_event", _nothing)         # the audit decorator's emit (its own tests: test_org_audit_*)
    return d


@pytest.fixture
def door(monkeypatch):
    return _build_door(monkeypatch, True)


@pytest.fixture
def door_with_the_real_card(monkeypatch, maker):
    """session-code's review of T9, finding 5: the card is posted, not only asked for. guild_live_card.refresh and post_now run as written, against
    the test database (their own session factory, database.get_db_context, is pointed at it); only the WebSocket delivery of the posted message is
    left out (no socket is open in a test)."""
    import contextlib

    from agentvault_registry import database
    from agentvault_registry.services import chat_service as cs

    @contextlib.asynccontextmanager
    async def _ctx():
        async with maker() as s:
            yield s
    monkeypatch.setattr(database, "get_db_context", _ctx)
    monkeypatch.setattr(cs, "deliver", lambda *a, **k: None)
    return _build_door(monkeypatch, False)


async def _dev(maker, dev_id):
    from agentvault_registry.models import Developer
    async with maker() as s:
        return await s.get(Developer, dev_id)


async def _post(door, maker, seed, who, key, **body):
    dev = await _dev(maker, who)
    async with maker() as db:
        return await door.orgs.post_org_work_order(door.orgs.OrgWorkOrderCreate(title="t", bounty="6", **body), org_id=seed.org, idempotency_key=key,
                                                   current_developer=dev, db=db)


async def _order(maker, oid):
    async with maker() as s:
        return dict((await s.execute(text("SELECT announce_conversation_id, poster_did, status FROM guild_work_orders WHERE id = :o"), {"o": oid})).mappings().first())


async def _count(maker):
    async with maker() as s:
        return (await s.execute(text("SELECT count(*) FROM guild_work_orders"))).scalar()


# --- 1. the post names a room ------------------------------------------------------------------------------------------------------------

async def test_a_room_the_member_takes_no_part_in_is_refused_before_anything_moves(maker, door):
    """RED before: OrgWorkOrderCreate had no room_id (a body naming one was dropped and the order posted without a room)."""
    seed = await _seed(maker)
    with pytest.raises(HTTPException) as e:
        await _post(door, maker, seed, seed.owner, "k-1", room_id=seed.room_out)
    assert e.value.status_code == 422 and e.value.detail.startswith("room_id:"), e.value.detail
    assert await _count(maker) == 0 and door.deposits == [] and door.refreshed == []


async def test_a_room_that_does_not_exist_is_refused_the_same_way(maker, door):
    seed = await _seed(maker)
    with pytest.raises(HTTPException) as e:
        await _post(door, maker, seed, seed.owner, "k-1", room_id=str(uuid.uuid4()))
    assert e.value.status_code == 422 and "no conversation" in e.value.detail


async def test_a_room_the_member_takes_part_in_is_accepted_the_order_carries_it_and_its_card_is_queued(maker, door):
    seed = await _seed(maker)
    res = await _post(door, maker, seed, seed.owner, "k-1", room_id=seed.room_in)
    o = await _order(maker, res["order_id"])
    assert o["announce_conversation_id"] == seed.room_in and o["poster_did"] == seed.treasury and o["status"] == "open"
    assert res["order_id"] in door.refreshed                                    # the card is the Guild's own, posted after the commit
    assert [(did, Decimal(a)) for did, a, _ in door.deposits] == [(seed.treasury, Decimal(6))]


async def test_without_a_room_the_order_posts_as_before_a_control(maker, door):
    seed = await _seed(maker)
    res = await _post(door, maker, seed, seed.owner, "k-1")
    assert (await _order(maker, res["order_id"]))["announce_conversation_id"] is None


# --- 2. naming the room later ------------------------------------------------------------------------------------------------------------

async def _name(door, maker, seed, who, oid, room):
    dev = await _dev(maker, who)
    async with maker() as db:
        return await door.orgs.name_org_work_order_room(door.orgs.OrgWorkRoomIn(room_id=room), org_id=seed.org, oid=oid, current_developer=dev, db=db)


async def test_the_room_can_be_named_later_by_an_admin_who_takes_part_in_it(maker, door):
    seed = await _seed(maker)
    oid = (await _post(door, maker, seed, seed.owner, "k-1"))["order_id"]
    out = await _name(door, maker, seed, seed.owner, oid, seed.room_in)
    assert out["ok"] and out["room_id"] == seed.room_in and out["card_message_id"] == "card-1"
    assert (await _order(maker, oid))["announce_conversation_id"] == seed.room_in and door.posted_now == [oid]


async def test_naming_a_room_the_member_is_not_in_is_refused_and_one_room_per_order(maker, door):
    seed = await _seed(maker)
    oid = (await _post(door, maker, seed, seed.owner, "k-1"))["order_id"]
    with pytest.raises(HTTPException) as e:
        await _name(door, maker, seed, seed.owner, oid, seed.room_out)
    assert e.value.status_code == 422 and e.value.detail.startswith("room_id:")
    await _name(door, maker, seed, seed.owner, oid, seed.room_in)
    with pytest.raises(HTTPException) as e2:
        await _name(door, maker, seed, seed.owner, oid, seed.room_out)
    assert e2.value.status_code in (409, 422)
    assert (await _order(maker, oid))["announce_conversation_id"] == seed.room_in


async def test_only_an_organization_admin_may_name_the_room(maker, door):
    seed = await _seed(maker)
    oid = (await _post(door, maker, seed, seed.owner, "k-1"))["order_id"]
    with pytest.raises(HTTPException) as e:
        await _name(door, maker, seed, seed.member, oid, seed.room_out)
    assert e.value.status_code == 403


async def test_an_order_of_another_organization_is_not_found(maker, door):
    seed = await _seed(maker)
    seed2 = await _seed(maker)
    oid = (await _post(door, maker, seed2, seed2.owner, "k-9"))["order_id"]
    dev = await _dev(maker, seed.owner)
    async with maker() as db:
        with pytest.raises(HTTPException) as e:
            await door.orgs.name_org_work_order_room(door.orgs.OrgWorkRoomIn(room_id=seed.room_in), org_id=seed.org, oid=oid, current_developer=dev, db=db)
    assert e.value.status_code == 404


# --- 4. the card is really posted (session-code's review of T9, finding 5) ----------------------------------------------------------------------

async def _card_in_room(maker, room, oid):
    async with maker() as s:
        mid = (await s.execute(text("SELECT announce_message_id FROM guild_work_orders WHERE id = :o"), {"o": oid})).scalar()
        rows = (await s.execute(text("SELECT id, kind FROM chat_messages WHERE conversation_id = :c"), {"c": room})).all()
    return mid, rows


async def test_naming_the_room_later_posts_the_orders_card_into_it_for_real(maker, door_with_the_real_card):
    door = door_with_the_real_card
    seed = await _seed(maker)
    oid = (await _post(door, maker, seed, seed.owner, "k-1"))["order_id"]
    out = await _name(door, maker, seed, seed.owner, oid, seed.room_in)
    mid, rows = await _card_in_room(maker, seed.room_in, oid)
    assert out["ok"] and mid and out["card_message_id"] == str(mid), "the order records its card and the naming answers with it"
    assert [(r[0], r[1]) for r in rows] == [(mid, "card")], "one card, in the room that was named, and nothing in the other"
    assert (await _card_in_room(maker, seed.room_out, oid))[1] == []


async def test_a_post_with_a_room_posts_its_card_after_the_commit_for_real(maker, door_with_the_real_card):
    import asyncio
    door = door_with_the_real_card
    seed = await _seed(maker)
    res = await _post(door, maker, seed, seed.owner, "k-1", room_id=seed.room_in)
    for _ in range(50):                                           # refresh_soon spawns the post: wait for it, never a fixed sleep
        mid, rows = await _card_in_room(maker, seed.room_in, res["order_id"])
        if mid:
            break
        await asyncio.sleep(0.1)
    assert mid and [(r[0], r[1]) for r in rows] == [(mid, "card")]
