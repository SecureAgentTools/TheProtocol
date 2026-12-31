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


# V0691: the approval requests of a room are read and decided from a seat in it

SHA_A, SHA_B = "a" * 64, "b" * 64
ROLE_REFUSAL = "only the organization's owner or a named approver decides an amendment"
NO_SEAT = "you are not a member of this room"
ENDED = ("removed", "left", "waiting")


def _words(state):
    return cs.JOIN_REQUEST_WAITS if state == "waiting" else cs.ROOM_STOPPED


async def _owned_room(maker):
    cid = await _room(maker)
    c = Caller(maker)
    assert (await c.as_agent(LEAD).call("POST", f"/rooms/{cid}/act", {"action": "set_org", "value": ORG_A})).status_code == 200
    return cid, c


async def _end_seat(maker, c, cid, dev_id, state):
    """The developer's seat ends: the owner removes it, the member leaves, or it is a request to join that waits."""
    if state == "removed":
        r = await c.as_agent(LEAD).call("POST", f"/rooms/{cid}/act", {"action": "remove", "member": f"dev:{dev_id}"})
        assert r.status_code == 200, r.text
    elif state == "left":
        r = await c.as_dev(dev_id).call("POST", f"/conversations/{cid}/leave")
        assert r.status_code == 200, r.text
    async with maker() as db:
        row = await cs._my_row(db, cid, cs.Actor("developer", developer_id=dev_id))
        if state == "waiting":
            row.state, row.role = "pending", "member"
            await db.commit()
        assert row.state == ("pending" if state == "waiting" else "left"), row.state


@pytest.mark.parametrize("state", ENDED)
async def test_the_requests_are_read_from_a_seat_in_the_room(maker, state):
    cid, c = await _owned_room(maker)
    first = await c.as_agent(ASKER).call("POST", f"/conversations/{cid}/approvals", _ask("ref-seat-read-0001"))
    aid = first.json()["approval"]["id"]
    assert (await c.as_dev(3).call("GET", f"/approvals/{aid}")).status_code == 200        # seated: reads today
    assert (await c.as_dev(3).call("GET", f"/conversations/{cid}/approvals")).status_code == 200
    await _end_seat(maker, c, cid, 3, state)
    for path in (f"/conversations/{cid}/approvals", f"/approvals/{aid}", f"/approvals/{aid}?wait=20"):
        r = await c.as_dev(3).call("GET", path)
        assert r.status_code == 403 and _words(state) in r.text, (path, r.status_code, r.text)
        assert "Roll V0670" not in r.text


def _phone(monkeypatch):
    """Every decision asks for the phone, and each question is recorded."""
    from agentvault_registry.services import chat_approvals as ca
    asked = []

    async def ask(*a, **k):
        asked.append(k.get("decision"))
        raise cs.ChatError(428, "confirm on your phone")

    monkeypatch.setattr(ca, "presence_required", lambda *a, **k: True)
    monkeypatch.setattr(ca, "require_device_presence", ask)
    return asked


async def _waiting_things(maker, c, cid):
    """A request that waits, a plan that is halted, a plan with an amendment that waits."""
    async def post(path, body, who=ASKER):
        r = await c.as_agent(who).call("POST", path, body)
        assert r.status_code in (200, 201), r.text
        return r.json()

    steps = [{"label": "first", "artifact_sha256": SHA_A}, {"label": "second", "artifact_sha256": SHA_B}]
    waiting = (await post(f"/conversations/{cid}/approvals", _ask("ref-seat-dec-0001")))["approval"]["id"]
    plans = []
    for n in (1, 2):
        aid = (await post(f"/conversations/{cid}/approvals",
                          {"client_ref": f"ref-seat-plan-000{n}", "title": "a plan", "steps": steps}))["approval"]["id"]
        r = await c.as_dev(1).call("POST", f"/conversations/{cid}/approvals/decide",
                                   {"decision": "approve", "approval_ids": [aid]})
        assert r.status_code == 200 and r.json()["decided"], r.text
        plans.append(aid)
    halted, amended = plans
    await post(f"/approvals/{halted}/consume", {"act_label": "first", "act_sha256": SHA_A, "production": False, "step": 1})
    await post(f"/approvals/{halted}/steps/1/fail", {"note": "it failed"})
    am = (await post(f"/approvals/{amended}/steps/2/amend",
                     {"client_ref": "ref-seat-amend-01", "artifact_sha256": "c" * 64, "label": "second, mended",
                      "reason": "a typo"}))["amendment"]["id"]
    return waiting, halted, amended, am


async def _written(maker, waiting, halted, amended, am):
    async with maker() as db:
        one = await db.get(models.ChatApproval, waiting)
        plan = await db.get(models.ChatApproval, halted)
        change = await db.get(models.ChatApprovalAmendment, am)
        return (one.status, one.decision_statement is None, plan.plan_halted_step, len(plan.plan_resumes or []), change.status)


def _three(cid, waiting, halted, amended, am):
    return ((f"/conversations/{cid}/approvals/decide", {"decision": "approve", "approval_ids": [waiting]}),
            (f"/approvals/{halted}/resume", {}),
            (f"/approvals/{amended}/amendments/{am}/decide", {"decision": "approve"}))


@pytest.mark.parametrize("state", ENDED)
async def test_a_decision_is_taken_from_a_seat_in_the_room(maker, monkeypatch, state):
    monkeypatch.setenv("CHAT_APPROVAL_PLANS", "on")
    cid, c = await _owned_room(maker)
    things = await _waiting_things(maker, c, cid)
    before = await _written(maker, *things)
    assert before == ("pending", True, 1, 0, "pending")
    await _end_seat(maker, c, cid, 1, state)
    asked = _phone(monkeypatch)
    for path, body in _three(cid, *things):
        r = await c.as_dev(1).call("POST", path, body)
        assert r.status_code == 403 and _words(state) in r.text, (path, r.status_code, r.text)
    assert await _written(maker, *things) == before and asked == []


async def test_a_named_approver_without_a_seat_decides_nothing(maker, monkeypatch):
    monkeypatch.setenv("CHAT_APPROVAL_PLANS", "on")
    cid, c = await _owned_room(maker)
    things = await _waiting_things(maker, c, cid)
    async with maker() as db:
        db.add(models.Developer(id=5, name="d5", email="d5@example.org", hashed_password="x", handle="d5", is_verified=True))
        await db.flush()
        db.add(models.OrganizationMember(id="om-a-5", organization_id=ORG_A, developer_id=5, role="member", is_active=True,
                                         can_approve=True))
        await db.commit()
    before = await _written(maker, *things)
    asked = _phone(monkeypatch)
    for path, body in _three(cid, *things):
        r = await c.as_dev(5).call("POST", path, body)
        assert r.status_code == 403 and NO_SEAT in r.text, (path, r.status_code, r.text)
    assert await _written(maker, *things) == before and asked == []


async def test_a_decided_amendment_is_answered_to_a_seated_decider_only(maker, monkeypatch):
    monkeypatch.setenv("CHAT_APPROVAL_PLANS", "on")
    cid, c = await _owned_room(maker)
    _waiting, _halted, amended, am = await _waiting_things(maker, c, cid)
    path, body = f"/approvals/{amended}/amendments/{am}/decide", {"decision": "approve"}
    assert (await c.as_dev(1).call("POST", path, body)).status_code == 200
    assert (await c.as_dev(1).call("POST", path, body)).json()["already"] is True
    for who in (3, 4):                      # seated here but no decider; another organization's owner
        r = await c.as_dev(who).call("POST", path, body)
        assert r.status_code == 403 and ROLE_REFUSAL in r.text and "a plan" not in r.text, (who, r.status_code, r.text)
    await _end_seat(maker, c, cid, 1, "left")
    r = await c.as_dev(1).call("POST", path, body)
    assert r.status_code == 403 and cs.ROOM_STOPPED in r.text, r.text


async def test_the_organizations_own_room_reads_by_the_organization(maker):
    async with maker() as db:
        conv, _created, _row = await cs.open_org_room(db, cs.Actor("developer", developer_id=1, display_name="d1"), ORG_A)
        cid = conv.id
        db.add(models.ConversationParticipant(conversation_id=cid, ptype="agent", agent_did=ASKER, role="member",
                                              state="active"))
        await db.commit()
    c = Caller(maker)
    aid = (await c.as_agent(ASKER).call("POST", f"/conversations/{cid}/approvals",
                                        _ask("ref-seat-org-0001"))).json()["approval"]["id"]
    async with maker() as db:               # the seat is gone, the membership in the organization is not
        row = await cs._my_row(db, cid, cs.Actor("developer", developer_id=1))
        row.state = "left"
        await db.commit()
    assert (await c.as_dev(1).call("GET", f"/approvals/{aid}")).status_code == 200
    assert (await c.as_dev(1).call("GET", f"/conversations/{cid}/approvals")).status_code == 200


# V0691: asking for a change of a plan's step takes a seat in the room now

def _notices(monkeypatch):
    """The push notices an act sends, recorded instead of sent."""
    from agentvault_registry.background_tasks import push_notify
    sent = []

    async def notify(kind, who, **k):
        sent.append(kind)

    monkeypatch.setattr(push_notify, "notify", notify)
    monkeypatch.setattr(push_notify, "spawn_notice", lambda coro: sent.append("spawned") or coro.close())
    return sent


async def _asked_amendments(maker, aid, cid):
    """The plan's amendments with their states, and how many messages the room holds."""
    async with maker() as db:
        rows = (await db.execute(select(models.ChatApprovalAmendment).where(
            models.ChatApprovalAmendment.approval_id == aid))).scalars().all()
        lines = (await db.execute(select(models.ChatMessage).where(models.ChatMessage.conversation_id == cid))).scalars().all()
        return sorted((m.client_ref, m.step, m.status) for m in rows), len(lines)


def _amend(ref):
    return {"client_ref": ref, "artifact_sha256": "d" * 64, "label": "first, mended", "reason": "a typo"}


@pytest.mark.parametrize("state", ENDED)
async def test_a_change_of_a_step_is_asked_from_a_seat_in_the_room(maker, monkeypatch, state):
    monkeypatch.setenv("CHAT_APPROVAL_PLANS", "on")
    cid, c = await _owned_room(maker)
    _waiting, _halted, amended, _am = await _waiting_things(maker, c, cid)   # the seated agent asked one change
    if state == "removed":
        r = await c.as_agent(LEAD).call("POST", f"/rooms/{cid}/act", {"action": "remove", "member": f"agt:{ASKER}"})
        assert r.status_code == 200, r.text
    elif state == "left":
        r = await c.as_agent(ASKER).call("POST", f"/conversations/{cid}/leave")
        assert r.status_code == 200, r.text
    async with maker() as db:
        row = await cs._my_row(db, cid, cs.Actor("agent", agent_did=ASKER))
        if state == "waiting":
            row.state, row.role = "pending", "member"
            await db.commit()
        assert row.state == ("pending" if state == "waiting" else "left"), row.state
    before = await _asked_amendments(maker, amended, cid)
    assert before[0] == [("ref-seat-amend-01", 2, "pending")]
    sent = _notices(monkeypatch)
    repeat = {"client_ref": "ref-seat-amend-01", "artifact_sha256": "c" * 64, "label": "second, mended", "reason": "a typo"}
    for step, body in ((1, _amend("ref-seat-amend-02")), (2, repeat)):
        r = await c.as_agent(ASKER).call("POST", f"/approvals/{amended}/steps/{step}/amend", body)
        assert r.status_code == 403 and _words(state) in r.text, (step, r.status_code, r.text)
        assert "a plan" not in r.text and "mended" not in r.text
    assert await _asked_amendments(maker, amended, cid) == before and sent == []


async def test_a_seated_agent_asks_a_change_and_hears_its_repeat(maker, monkeypatch):
    monkeypatch.setenv("CHAT_APPROVAL_PLANS", "on")
    cid, c = await _owned_room(maker)
    _waiting, _halted, amended, _am = await _waiting_things(maker, c, cid)
    before = await _asked_amendments(maker, amended, cid)
    sent = _notices(monkeypatch)
    path = f"/approvals/{amended}/steps/1/amend"
    r = await c.as_agent(ASKER).call("POST", path, _amend("ref-seat-amend-02"))
    assert r.status_code == 201, r.text
    again = await c.as_agent(ASKER).call("POST", path, _amend("ref-seat-amend-02"))
    assert again.status_code == 201 and again.json()["already"] is True, again.text
    after = await _asked_amendments(maker, amended, cid)
    assert after[0] == [("ref-seat-amend-01", 2, "pending"), ("ref-seat-amend-02", 1, "pending")]
    assert after[1] == before[1] + 1 and sent, (before, after, sent)


async def test_the_organizations_own_room_asks_a_change_as_before(maker, monkeypatch):
    monkeypatch.setenv("CHAT_APPROVAL_PLANS", "on")
    async with maker() as db:
        conv, _created, _row = await cs.open_org_room(db, cs.Actor("developer", developer_id=1, display_name="d1"), ORG_A)
        cid = conv.id
        db.add(models.ConversationParticipant(conversation_id=cid, ptype="agent", agent_did=ASKER, role="member",
                                              state="active"))
        await db.commit()
    c = Caller(maker)
    steps = [{"label": "first", "artifact_sha256": SHA_A}, {"label": "second", "artifact_sha256": SHA_B}]
    r = await c.as_agent(ASKER).call("POST", f"/conversations/{cid}/approvals",
                                     {"client_ref": "ref-seat-org-plan-1", "title": "a plan", "steps": steps})
    aid = r.json()["approval"]["id"]
    r = await c.as_dev(1).call("POST", f"/conversations/{cid}/approvals/decide",
                               {"decision": "approve", "approval_ids": [aid]})
    assert r.status_code == 200 and r.json()["decided"], r.text
    r = await c.as_agent(ASKER).call("POST", f"/approvals/{aid}/steps/1/amend", _amend("ref-seat-org-amend-1"))
    assert r.status_code == 201, r.text
