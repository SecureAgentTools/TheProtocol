"""V0670 70-C3 (order gwo_7844dc05): a room check reads membership and never seats anyone, on a REAL Postgres through the
REAL routes.

The Guild's room check (services/guild_live_card.room_refusal: an order posted with a room or named into one later, through
the poster's own door, an organization's agent door and its developer door) asked resolve_membership with its auto-join, so
the CHECK seated the poster's agent: in a direct message through the household rule (its developer is in the thread), in an
organization's room through the live org table, committed with the order's room claim. The code and content changes' room
check (services/code_change_card.room_refusal) did the same. A check now asks with seat=False: the same rules and the same
refusals, nothing written, and a join that would be announced to another registry refused as before. The seat is made by the
act that joins (the principal's own read or post), which still joins.

RED before (main 5d5169dcb): each check left a new conversation_participants row for the poster's agent.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import os
import uuid
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

import httpx  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import chat_federation as fed  # noqa: E402
from agentvault_registry.services import chat_service as cs  # noqa: E402

HOST = "https://a.example"
ORG = "org-sessions"
POSTER = "did:theprotocol:a.example:0000000c-0000-4000-8000-000000000003"   # developer 1's agent, assigned to ORG
REMOTE = "dev:9@https://b.example"                                         # a member on another registry


@pytest.fixture
async def maker(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        # columns only migrations create (the models have none) that the routes read
        await conn.execute(text("ALTER TABLE organizations ADD COLUMN chat_enabled boolean NOT NULL DEFAULT true"))
        await conn.execute(text("ALTER TABLE organizations ADD COLUMN chat_open_policy varchar(32) DEFAULT 'owner_admin'"))
        await conn.execute(text("ALTER TABLE guild_work_orders ADD COLUMN IF NOT EXISTS resolved_worker_amt NUMERIC(30,10)"))
        await conn.execute(text("ALTER TABLE guild_work_orders ADD COLUMN IF NOT EXISTS resolved_poster_amt NUMERIC(30,10)"))
    mk = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setenv("GUILD_ENABLED", "true")
    monkeypatch.setattr(fed, "self_base_url", lambda: HOST)
    monkeypatch.setattr(cs, "deliver", lambda *a, **k: None)
    monkeypatch.setattr(cs, "spawn", lambda coro, what=None: coro.close())
    monkeypatch.setattr(fed, "wake_after_commit", lambda db: None)
    from agentvault_registry.security_oauth import audit_logger as _al

    async def _no_audit(*a, **k):
        return None
    monkeypatch.setattr(_al.SecurityAuditor, "log_event", _no_audit)
    from agentvault_registry.services import guild_live_card

    async def _post_now(oid):           # the card is the Guild's own (no seat), and its own tests'; here the check is
        return "card-1"
    monkeypatch.setattr(guild_live_card, "post_now", _post_now)
    yield mk
    await engine.dispose()


async def _seed(mk):
    """Developer 1 (an owner of ORG) and its agent POSTER (assigned to ORG); developer 2. A direct message between developers
    1 and 2 (POSTER not seated: the household rule would seat it), ORG's room (nobody seated: the org table would seat POSTER),
    and an open Guild order POSTER posted, with no room yet."""
    async with mk() as db:
        for i in (1, 2):
            db.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}",
                                    is_verified=True))
        await db.flush()
        db.add(models.Organization(id=ORG, name="TheProtocol Sessions", slug="sessions", owner_id=1, is_active=True,
                                   settings={}))
        await db.flush()
        db.add(models.OrganizationMember(id="om-1", organization_id=ORG, developer_id=1, role="owner", is_active=True))
        db.add(models.Agent(did=POSTER, client_id="c-poster", hashed_client_secret="x", creator_developer_id=1,
                            status="active", enforcement_status="active", organization_id=ORG))
        dm = models.Conversation(id=str(uuid.uuid4()), kind="dm", title=None, created_by_ptype="developer",
                                 created_by_id="1", dm_pair_key="dev:1|dev:2")
        room = models.Conversation(id=str(uuid.uuid4()), kind="org", org_id=ORG, title="TheProtocol Sessions",
                                   created_by_ptype="developer", created_by_id="1")
        db.add_all([dm, room])
        await db.flush()
        for dev in (1, 2):
            db.add(models.ConversationParticipant(conversation_id=dm.id, ptype="developer", developer_id=dev,
                                                  role="member", state="active"))
        oid = "gwo_" + uuid.uuid4().hex[:24]
        await db.execute(text(
            "INSERT INTO guild_work_orders (id, poster_did, title, bounty, currency, fee_bps, status) "
            "VALUES (:o, :p, '70-C3', 120, 'ECU', 0, 'open')"), {"o": oid, "p": POSTER})
        await db.commit()
        return SimpleNamespace(dm=dm.id, room=room.id, oid=oid)


async def _seats(mk, conv_id):
    """Every seat of the conversation, as the facts a check could change."""
    async with mk() as db:
        rows = (await db.execute(text(
            "SELECT ptype, developer_id, agent_did, remote_key, role, state, can_post FROM conversation_participants "
            "WHERE conversation_id = :c ORDER BY ptype, developer_id, agent_did, remote_key"), {"c": conv_id})).all()
        return [tuple(r) for r in rows]


async def _order_room(mk, oid):
    async with mk() as db:
        return (await db.execute(text("SELECT announce_conversation_id FROM guild_work_orders WHERE id = :o"),
                                 {"o": oid})).scalar()


class Caller:
    """The real Guild and chat routers over the real database, as POSTER."""

    def __init__(self, mk):
        from fastapi import FastAPI
        from agentvault_registry import database
        from agentvault_registry.errors import register_error_handlers
        from agentvault_registry.routers import chat, guild
        from agentvault_registry.security import (get_current_actor_for_read, get_current_actor_for_read_or_key,
                                                  get_current_agent)
        agent = SimpleNamespace(did=POSTER, id=3, name="session agent", creator_developer_id=1, status="active",
                                organization_id=ORG)
        actor = {"kind": "agent", "agent": agent, "agent_did": POSTER}
        app = FastAPI()
        register_error_handlers(app)
        app.include_router(guild.router)
        app.include_router(chat.router)

        async def get_db():
            async with mk() as s:
                yield s
        app.dependency_overrides[database.get_db] = get_db
        app.dependency_overrides[get_current_agent] = lambda: agent
        app.dependency_overrides[get_current_actor_for_read] = lambda: actor
        app.dependency_overrides[get_current_actor_for_read_or_key] = lambda: actor
        self.app = app

    async def call(self, method, path, json=None):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://reg.test") as c:
            return await c.request(method, path, json=json)

    async def name_room(self, oid, room):
        return await self.call("POST", f"/api/v1/guild/orders/{oid}/room", {"room_id": room})


# --- the checks seat nobody ----------------------------------------------------------------------------------------------

async def test_the_check_on_a_direct_message_seats_nobody_and_the_order_takes_the_room(maker):
    """The household rule: POSTER's developer is in the thread, so the check answers as before (the order takes the room),
    and the thread's seats are what they were. RED before: POSTER was seated by the check."""
    s = await _seed(maker)
    before = await _seats(maker, s.dm)
    r = await Caller(maker).name_room(s.oid, s.dm)
    assert r.status_code == 200, r.text
    assert await _order_room(maker, s.oid) == s.dm
    assert await _seats(maker, s.dm) == before


async def test_the_check_in_an_organizations_room_seats_nobody_and_the_order_takes_the_room(maker):
    """The live org table: POSTER is assigned to ORG, so it may announce in ORG's room; the room's seats stay empty (and the
    seat it would get reads as a fresh seat reads: not muted). RED before: POSTER was seated by the check."""
    s = await _seed(maker)
    assert await _seats(maker, s.room) == []
    r = await Caller(maker).name_room(s.oid, s.room)
    assert r.status_code == 200, r.text
    assert await _order_room(maker, s.oid) == s.room
    assert await _seats(maker, s.room) == []


# --- the checks still read the real seat (the controls) ------------------------------------------------------------------

async def test_a_muted_seat_is_still_refused_and_left_as_it_is(maker):
    s = await _seed(maker)
    async with maker() as db:
        db.add(models.ConversationParticipant(conversation_id=s.room, ptype="agent", agent_did=POSTER, role="member",
                                              state="active", can_post=False))
        await db.commit()
    before = await _seats(maker, s.room)
    r = await Caller(maker).name_room(s.oid, s.room)
    assert r.status_code == 422 and "room_id: the poster may not post in this room now" in r.text, r.text
    assert await _seats(maker, s.room) == before and await _order_room(maker, s.oid) is None


async def test_a_seat_kept_after_leaving_the_organization_is_refused(maker):
    s = await _seed(maker)
    async with maker() as db:
        db.add(models.ConversationParticipant(conversation_id=s.room, ptype="agent", agent_did=POSTER, role="member",
                                              state="active"))
        await db.execute(text("UPDATE agents SET organization_id = NULL WHERE did = :d"), {"d": POSTER})
        await db.commit()
    r = await Caller(maker).name_room(s.oid, s.room)
    assert r.status_code == 422 and "not an active member of this organization" in r.text, r.text
    assert await _order_room(maker, s.oid) is None


async def test_an_agents_seat_in_a_thread_with_another_registry_is_neither_made_nor_announced_by_the_check(maker):
    """POSTER's developer is in a direct message that has a member on another registry. The act would seat POSTER here (an
    agent is joined by being addressed; nothing is announced), so the check answers as the act would, and seats and queues
    nothing. RED before: POSTER was seated by the check."""
    s = await _seed(maker)
    async with maker() as db:
        db.add(models.ConversationParticipant(conversation_id=s.dm, ptype="remote", remote_key=REMOTE, role="member",
                                              state="active"))
        await db.commit()
    before = await _seats(maker, s.dm)
    r = await Caller(maker).name_room(s.oid, s.dm)
    assert r.status_code == 200, r.text
    assert await _seats(maker, s.dm) == before
    async with maker() as db:
        assert (await db.execute(text("SELECT count(*) FROM chat_federation_outbox"))).scalar() == 0


async def test_a_developers_join_that_would_be_announced_is_refused_by_the_check_and_nothing_is_written(maker):
    """The developer door asks the check of a developer: developer 1's agent sits in a thread with a member on another
    registry, so developer 1 joining it would be announced there (the confirm a read asks for). A check never announces: it
    is refused as before, and nothing is seated or queued."""
    from agentvault_registry.services import guild_live_card
    s = await _seed(maker)
    async with maker() as db:
        await db.execute(text("DELETE FROM conversation_participants WHERE conversation_id = :c"), {"c": s.dm})
        db.add(models.ConversationParticipant(conversation_id=s.dm, ptype="agent", agent_did=POSTER, role="member",
                                              state="active"))
        db.add(models.ConversationParticipant(conversation_id=s.dm, ptype="remote", remote_key=REMOTE, role="member",
                                              state="active"))
        await db.commit()
    before = await _seats(maker, s.dm)
    async with maker() as db:
        why = await guild_live_card.room_refusal(db, s.dm, cs.Actor("developer", developer_id=1, display_name="d1"))
        await db.commit()                       # what a route commits after its check: nothing the check wrote
    assert why and cs.HOUSEHOLD_JOIN_CONFIRM in why, why
    assert await _seats(maker, s.dm) == before
    async with maker() as db:
        assert (await db.execute(text("SELECT count(*) FROM chat_federation_outbox"))).scalar() == 0


# --- the act that joins still joins --------------------------------------------------------------------------------------

@pytest.mark.parametrize("where", ["dm", "room"])
async def test_the_act_that_joins_still_joins(maker, where):
    """POSTER's own post is the act: it is seated (the household rule in the direct message, the org table in the room)."""
    s = await _seed(maker)
    conv = getattr(s, where)
    r = await Caller(maker).call("POST", f"/api/v1/chat/conversations/{conv}/messages",
                                 {"kind": "text", "body": "hello", "client_ref": f"ref-c3-{where}-0001"})
    assert r.status_code in (200, 201), r.text
    mine = [row for row in await _seats(maker, conv) if row[2] == POSTER]
    assert [(m[0], m[5]) for m in mine] == [("agent", "active")], mine
