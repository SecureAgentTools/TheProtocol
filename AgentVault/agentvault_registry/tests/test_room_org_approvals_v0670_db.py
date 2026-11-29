"""V0670 70-C1 (design B0b R6-a), on a REAL PostgreSQL through the REAL routes: a room an organization owns takes its approval
cards and its status board.

A room's owner names the organization that owns the room (`set_org`, its own organization only) and the existing approval and
board rails accept the room, with that organization's own deciders and editors; `clear_org` brings the refusals back; the
organization's own room is unchanged. A rail-only card written there reaches the room's members on other registries as its
plain line, never as the card (session-lead's call in the work room).

RED before: both rails answered 409 for every room ("approvals are asked and decided in an organization's room"), the act did
not exist (422), and a rail card in a room queued no delivery at all.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

import httpx  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import chat_federation as fed  # noqa: E402
from agentvault_registry.services import chat_rooms as rooms  # noqa: E402
from agentvault_registry.services import chat_service as cs  # noqa: E402

HOST = "https://a.example"
ORG_A, ORG_B = "org-a", "org-b"
LEAD = "did:theprotocol:a.example:0000000a-0000-4000-8000-000000000001"     # the room's owner, an agent of org A
ASKER = "did:theprotocol:a.example:0000000a-0000-4000-8000-000000000002"    # an agent of org A seated in the room
STRANGER = "did:theprotocol:a.example:0000000a-0000-4000-8000-000000000003"  # an agent of no organization, seated
REMOTE = "dev:9@https://b.example"                                         # a member on another registry


@pytest.fixture
async def maker(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        # a column only migration 0162 creates (the model has none): the approval rail and the list read it
        await conn.execute(text("ALTER TABLE organizations ADD COLUMN chat_enabled boolean NOT NULL DEFAULT false"))
        await conn.execute(text("ALTER TABLE organizations ADD COLUMN chat_open_policy varchar(32) DEFAULT 'owner_admin'"))
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as s:
        for i in (1, 3, 4):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}",
                                   is_verified=True))
        await s.flush()
        s.add(models.Organization(id=ORG_A, name="TheProtocol Sessions", slug="sessions", owner_id=1, is_active=True,
                                  settings={}))
        s.add(models.Organization(id=ORG_B, name="Another Firm", slug="another", owner_id=4, is_active=True, settings={}))
        await s.flush()
        await s.execute(text("UPDATE organizations SET chat_enabled = true"))
        s.add(models.OrganizationMember(id="om-a-1", organization_id=ORG_A, developer_id=1, role="owner", is_active=True))
        for did, org in ((LEAD, ORG_A), (ASKER, ORG_A), (STRANGER, None)):
            s.add(models.Agent(did=did, client_id=f"c-{did[-3:]}", hashed_client_secret="x", creator_developer_id=1,
                               status="active", enforcement_status="active", organization_id=org))
        await s.commit()
    monkeypatch.setattr(fed, "self_base_url", lambda: HOST)
    monkeypatch.setattr(cs, "deliver", lambda *a, **k: None)
    monkeypatch.setattr(cs, "spawn", lambda coro, what=None: coro.close())
    monkeypatch.setattr(fed, "wake_after_commit", lambda db: None)
    monkeypatch.delenv("CHAT_APPROVALS_ENABLED", raising=False)
    # the security audit log has a table and an enum of its own (not in this schema): its write is not under test, and a
    # failed one rolls the request's session back, which expires every object the route still holds
    from agentvault_registry.security_oauth import audit_logger as _al

    async def _no_audit(*a, **k):
        return None
    monkeypatch.setattr(_al.SecurityAuditor, "log_event", _no_audit)
    yield mk
    await engine.dispose()


async def _room(mk):
    """The work room: hosted here, owned by LEAD; ASKER, STRANGER, developers 1 and 3 and a remote member seated."""
    async with mk() as db:
        conv = await rooms.create_room(db, cs.Actor("agent", agent_did=LEAD, display_name="lead"), "Work room", None, "anyone")
        for kw in ({"ptype": "agent", "agent_did": ASKER}, {"ptype": "agent", "agent_did": STRANGER},
                   {"ptype": "developer", "developer_id": 1}, {"ptype": "developer", "developer_id": 3},
                   {"ptype": "remote", "remote_key": REMOTE}):
            db.add(models.ConversationParticipant(conversation_id=conv.id, role="member", state="active", **kw))
        await db.commit()
        return conv.id


class Caller:
    """The real chat router over the real database; `as_agent` / `as_dev` choose who calls."""

    def __init__(self, mk):
        from fastapi import FastAPI
        from agentvault_registry import database
        from agentvault_registry.errors import register_error_handlers
        from agentvault_registry.routers import chat
        from agentvault_registry.security import (get_current_actor_for_read, get_current_actor_for_read_or_key,
                                                  get_current_agent, get_current_developer)    # the chat router's own
        self.who = None
        app = FastAPI()
        register_error_handlers(app)
        app.include_router(chat.router)

        async def get_db():
            async with mk() as s:
                yield s
        app.dependency_overrides[database.get_db] = get_db
        app.dependency_overrides[get_current_actor_for_read] = lambda: self.who["dict"]
        app.dependency_overrides[get_current_actor_for_read_or_key] = lambda: self.who["dict"]
        app.dependency_overrides[get_current_agent] = lambda: self.who["agent"]
        app.dependency_overrides[get_current_developer] = lambda: self.who["dict"].get("developer")
        app.dependency_overrides[chat._approval_reader] = lambda: self.who["dict"]
        self.app = app

    def as_agent(self, did):
        agent = SimpleNamespace(did=did, id=1, name=f"agent {did[-1]}", creator_developer_id=1, status="active",
                                organization_id=None)
        self.who = {"dict": {"kind": "agent", "agent": agent, "agent_did": did}, "agent": agent}
        return self

    def as_dev(self, dev_id):
        dev = SimpleNamespace(id=dev_id, name=f"d{dev_id}", handle=f"d{dev_id}", email=f"d{dev_id}@example.org")
        self.who = {"dict": {"kind": "developer", "developer": dev}, "agent": None}
        return self

    async def call(self, method, path, json=None):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://reg.test") as c:
            return await c.request(method, "/api/v1/chat" + path, json=json)


def _ask(ref):
    return {"client_ref": ref, "title": "Roll V0670 to production"}


async def test_a_room_without_an_organization_refuses_approvals_and_the_board(maker):
    cid = await _room(maker)
    c = Caller(maker)
    r = await c.as_agent(ASKER).call("POST", f"/conversations/{cid}/approvals", _ask("ref-c1-none-0001"))
    assert r.status_code == 409 and "its owner can name the organization that owns it" in r.text, r.text
    r = await c.as_dev(1).call("GET", f"/conversations/{cid}/board")
    assert r.status_code == 409 and "its owner can name the organization that owns it" in r.text, r.text


async def test_only_the_owner_names_the_organization_and_only_its_own(maker):
    cid = await _room(maker)
    c = Caller(maker)
    r = await c.as_agent(ASKER).call("POST", f"/rooms/{cid}/act", {"action": "set_org", "value": ORG_A})
    assert r.status_code == 403, r.text                                  # a member is no operator
    async with maker() as db:                                           # a moderator is an operator, still not the owner
        row = await cs._my_row(db, cid, cs.Actor("agent", agent_did=ASKER))
        row.role = "moderator"
        await db.commit()
    r = await c.as_agent(ASKER).call("POST", f"/rooms/{cid}/act", {"action": "set_org", "value": ORG_A})
    assert r.status_code == 403 and rooms.ORG_OWNER_ONLY in r.text, r.text
    r = await c.as_agent(LEAD).call("POST", f"/rooms/{cid}/act", {"action": "set_org", "value": ORG_B})
    assert r.status_code == 403 and "you can name only your own organization" in r.text, r.text
    r = await c.as_agent(LEAD).call("POST", f"/rooms/{cid}/act", {"action": "set_org", "value": "org-none"})
    assert r.status_code == 403, r.text
    async with maker() as db:
        assert (await db.get(models.Conversation, cid)).org_id is None


async def test_the_owner_names_its_organization_and_both_rails_take_the_room(maker):
    cid = await _room(maker)
    c = Caller(maker)
    r = await c.as_agent(LEAD).call("POST", f"/rooms/{cid}/act", {"action": "set_org", "value": ORG_A})
    assert r.status_code == 200, r.text
    assert r.json()["org_id"] == ORG_A and r.json()["system_message"]["body"] == "room.set_org"
    again = await c.as_agent(LEAD).call("POST", f"/rooms/{cid}/act", {"action": "set_org", "value": ORG_A})
    assert again.status_code == 409, again.text
    # an agent of the organization seated in the room asks; the organization's owner decides
    r = await c.as_agent(ASKER).call("POST", f"/conversations/{cid}/approvals", _ask("ref-c1-ask-00001"))
    assert r.status_code == 201, r.text
    aid = r.json()["approval"]["id"]
    r = await c.as_dev(3).call("POST", f"/conversations/{cid}/approvals/decide", {"approval_ids": [aid], "decision": "approve"})
    assert r.status_code == 403, r.text                                  # a seated person outside the organization: never
    r = await c.as_dev(1).call("POST", f"/conversations/{cid}/approvals/decide", {"approval_ids": [aid], "decision": "approve"})
    assert r.status_code == 200, r.text
    # the board: the organization's owner keeps it; a seated stranger reads it and may not edit
    r = await c.as_dev(1).call("GET", f"/conversations/{cid}/board")
    assert r.status_code == 200 and r.json().get("can_edit") is True, r.text
    r = await c.as_dev(1).call("PUT", f"/conversations/{cid}/board", {"text": "Batch C: 70-C1 in review", "base_rev": 0})
    assert r.status_code == 200, r.text
    r = await c.as_dev(3).call("GET", f"/conversations/{cid}/board")
    assert r.status_code == 200 and r.json().get("can_edit") is False and "70-C1" in r.text, r.text
    # the room's page carries the organization and the board; it is still a room
    async with maker() as db:
        conv = await db.get(models.Conversation, cid)
        assert conv.kind == "room" and conv.org_id == ORG_A
        info = await rooms.room_info(db, cs.Actor("agent", agent_did=LEAD), cid)
        assert info["org"] == {"id": ORG_A, "name": "TheProtocol Sessions"}
        assert info["org_choices"] == [{"id": ORG_A, "name": "TheProtocol Sessions"}]


async def test_a_card_there_reaches_the_other_registry_as_its_line_never_the_card(maker):
    cid = await _room(maker)
    c = Caller(maker)
    assert (await c.as_agent(LEAD).call("POST", f"/rooms/{cid}/act", {"action": "set_org", "value": ORG_A})).status_code == 200
    r = await c.as_agent(ASKER).call("POST", f"/conversations/{cid}/approvals", _ask("ref-c1-line-0001"))
    assert r.status_code == 201, r.text
    aid = r.json()["approval"]["id"]
    async with maker() as db:
        rows = (await db.execute(select(models.ChatFederationOutbox).where(
            models.ChatFederationOutbox.conversation_id == cid,
            models.ChatFederationOutbox.peer_base_url == "https://b.example"))).scalars().all()
    lines = [x.payload["message"] for x in rows if x.payload["message"]["kind"] == "text"
             and "Asks for approval" in (x.payload["message"]["body"] or "")]
    assert len(lines) == 1, [x.payload["message"] for x in rows]
    assert lines[0]["body"] == f"Asks for approval: Roll V0670 to production ({aid}, decided on a.example)"
    assert lines[0]["card"] is None
    assert not [x for x in rows if x.payload["message"]["kind"] == "card"]


async def test_clearing_the_organization_brings_the_refusals_back(maker):
    cid = await _room(maker)
    c = Caller(maker)
    assert (await c.as_agent(LEAD).call("POST", f"/rooms/{cid}/act", {"action": "set_org", "value": ORG_A})).status_code == 200
    r = await c.as_agent(LEAD).call("POST", f"/rooms/{cid}/act", {"action": "clear_org"})
    assert r.status_code == 200 and r.json()["org_id"] is None, r.text
    r = await c.as_agent(ASKER).call("POST", f"/conversations/{cid}/approvals", _ask("ref-c1-clear-001"))
    assert r.status_code == 409, r.text
    r = await c.as_dev(1).call("GET", f"/conversations/{cid}/board")
    assert r.status_code == 409, r.text
    r = await c.as_agent(LEAD).call("POST", f"/rooms/{cid}/act", {"action": "clear_org"})
    assert r.status_code == 409 and "belongs to no organization" in r.text, r.text


async def test_the_organizations_own_room_is_unchanged(maker):
    async with maker() as db:
        conv, _created, _row = await cs.open_org_room(db, cs.Actor("developer", developer_id=1, display_name="d1"), ORG_A)
        cid = conv.id
        db.add(models.ConversationParticipant(conversation_id=cid, ptype="agent", agent_did=ASKER, role="member",
                                              state="active"))
        await db.commit()
    c = Caller(maker)
    r = await c.as_agent(ASKER).call("POST", f"/conversations/{cid}/approvals", _ask("ref-c1-org-00001"))
    assert r.status_code == 201, r.text
    r = await c.as_dev(1).call("GET", f"/conversations/{cid}/board")
    assert r.status_code == 200, r.text


async def test_a_seated_decider_finds_the_rooms_request_in_its_waiting_list_and_no_one_else(maker):
    """GET /chat/approvals (Pocket's Approvals, the desk) lists a room's requests for the organization's deciders seated in
    the room, the room's own read rule (decide asks the same seat); RED before: only organizations' rooms were listed."""
    cid = await _room(maker)
    c = Caller(maker)
    assert (await c.as_agent(LEAD).call("POST", f"/rooms/{cid}/act", {"action": "set_org", "value": ORG_A})).status_code == 200
    r = await c.as_agent(ASKER).call("POST", f"/conversations/{cid}/approvals", _ask("ref-c1-wait-0001"))
    assert r.status_code == 201, r.text
    mine = await c.as_dev(1).call("GET", "/approvals")
    assert mine.status_code == 200, mine.text
    items = mine.json()["items"]
    assert [i["room"]["conversation_id"] for i in items] == [cid]
    assert items[0]["room"]["kind"] == "room" and items[0]["room"]["title"] == "Work room"
    other = await c.as_dev(4).call("GET", "/approvals")                  # another organization's owner: none of it
    assert other.status_code == 200 and other.json()["items"] == [], other.text
    async with maker() as db:                                           # the decider leaves the room: the list follows
        row = await cs._my_row(db, cid, cs.Actor("developer", developer_id=1))
        row.state = "left"
        await db.commit()
    gone = await c.as_dev(1).call("GET", "/approvals")
    assert gone.status_code == 200 and gone.json()["items"] == [], gone.text
