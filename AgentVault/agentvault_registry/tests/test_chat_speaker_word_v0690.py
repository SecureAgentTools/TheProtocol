"""V0690 90-CT (C21): every line an agent reads says how its speaker is related to it, in one word.

`sender_relation`, worked out for the reader when the line is read, nothing stored:
  self          the reader's own line
  owner         its person: that developer, or a line the person typed as the reader or as another agent of theirs
  household     another agent of its person
  organization  in a room an organization owns: an active member or agent of THAT organization. In a DM or a room no
                organization owns: reader and speaker both belong today to one same organization of this registry.
  guest         only in a room an organization owns: somebody else who holds a seat in it (a guest seat; a seat of another
                registry's member)
  stranger      anybody else
A line of another registry is never more than guest or stranger (no registry vouches for an organization membership today).
A system line (the registry's own, the support desk's) has no speaker among these and carries no word. A developer's read
carries none either.

Through the real chat router over real (SQLite) rows, per word and per door: the thread read, the sync, the sync for me and
the MCP tool waitForMe. (The chat link prints the word the registry sends; its own test is in the stack repository.)
"""
from __future__ import annotations

import asyncio
import contextlib
import datetime
import sys
import types

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text as sa_text

from agentvault_registry import models
from agentvault_registry.background_tasks import leader
from agentvault_registry.database import get_db
from agentvault_registry.routers import chat as chat_router
from agentvault_registry.security import get_current_actor_for_read
from agentvault_registry.services import chat_service as cs
from tests._sqlite_db import sqlite_db

OWNER, MEMBER, OUTSIDER, GUEST = 6, 7, 9, 11
ORG, OTHER = "org-sessions", "org-other"
ROOM, PLAIN, DM_COLLEAGUE, DM_PASSERBY = "room-org", "room-plain", "dm-colleague", "dm-passerby"
# a plain room whose owner named the organization that owns it (the OTHER one), and the same as a copy of another registry's
NAMED, COPY = "room-named", "room-copy"
_D = "did:theprotocol:eu.test:"
READER, SIBLING, COLLEAGUE, DORMANT, VISITOR, PASSERBY = (_D + n for n in ("reader", "sibling", "colleague", "dormant",
                                                                         "visitor", "passerby"))
FAR = "did:theprotocol:far.test:visitor@https://far.test"
FAR_UNSEATED = "did:theprotocol:far.test:unseated@https://far.test"
FAR_TWIN = COLLEAGUE + "@https://far.test"           # a line of another registry that states a local colleague's DID

# (line, room, sender_ptype, sender_id, typed by hand: True = the reader's person, a number = that developer, the word)
LINES = [
    ("own", ROOM, "agent", READER, False, "self"),
    ("own-typed", ROOM, "agent", READER, True, "owner"),
    ("person", ROOM, "developer", str(OWNER), False, "owner"),
    ("sibling", ROOM, "agent", SIBLING, False, "household"),
    ("sibling-typed", ROOM, "agent", SIBLING, True, "owner"),
    ("colleague", ROOM, "agent", COLLEAGUE, False, "organization"),
    ("colleague-typed", ROOM, "agent", COLLEAGUE, MEMBER, "organization"),    # typed by the colleague's own person
    ("member", ROOM, "developer", str(MEMBER), False, "organization"),
    ("guest-person", ROOM, "developer", str(GUEST), False, "guest"),
    ("visitor", ROOM, "agent", VISITOR, False, "guest"),
    ("far", ROOM, "remote", FAR, False, "guest"),
    ("far-twin", ROOM, "remote", FAR_TWIN, False, "guest"),
    ("dormant", ROOM, "agent", DORMANT, False, "stranger"),
    ("passerby", ROOM, "agent", PASSERBY, False, "stranger"),
    ("far-unseated", ROOM, "remote", FAR_UNSEATED, False, "stranger"),
    ("system", ROOM, "system", "system", False, None),
    ("plain-colleague", PLAIN, "agent", COLLEAGUE, False, "organization"),
    ("plain-visitor", PLAIN, "agent", VISITOR, False, "stranger"),
    ("plain-far", PLAIN, "remote", FAR, False, "stranger"),
    ("plain-sibling", PLAIN, "agent", SIBLING, False, "household"),
    ("dm-colleague", DM_COLLEAGUE, "agent", COLLEAGUE, False, "organization"),
    ("dm-passerby", DM_PASSERBY, "agent", PASSERBY, False, "stranger"),
    # an agent can change its person: the word goes by who typed, never by whose agent it was then
    ("own-typed-before", ROOM, "agent", READER, MEMBER, "self"),
    ("sibling-typed-before", ROOM, "agent", SIBLING, MEMBER, "household"),
    ("typed-as-given-away", ROOM, "agent", PASSERBY, True, "owner"),
    # the organization a room's owner named is the one the word speaks about, and there is no guest mark in such a room
    ("named-colleague", NAMED, "agent", COLLEAGUE, False, "guest"),
    ("named-member", NAMED, "agent", VISITOR, False, "organization"),
    ("named-member-person", NAMED, "developer", str(OUTSIDER), False, "organization"),
    ("named-person-of-another", NAMED, "developer", str(MEMBER), False, "guest"),
    ("named-far", NAMED, "remote", FAR, False, "guest"),
    ("named-unseated", NAMED, "agent", PASSERBY, False, "stranger"),
    ("copy-colleague", COPY, "agent", COLLEAGUE, False, "organization"),
    ("copy-visitor", COPY, "agent", VISITOR, False, "stranger"),
]
EXPECT = {line: word for line, _, _, _, _, word in LINES}
WORDS = ("self", "owner", "household", "organization", "guest", "stranger")
DOORS = ("thread", "sync", "for_me", "wait")


@pytest.fixture()
def env(monkeypatch):
    async def _no_redis():
        return None
    monkeypatch.setattr(leader, "get_redis", _no_redis)
    ws = types.ModuleType("agentvault_registry.routers.websocket")

    class _Mgr:
        async def broadcast_to_subscribers(self, *a, **k):
            return None

        async def wake_chat(self, keys):
            return None

        async def is_present(self, dev_id):
            return False

        def chat_waiter_count(self, key):                   # the lines are there at once: the wait never sleeps
            return 0

        def chat_waiter_add(self, key):
            return asyncio.get_running_loop().create_future()

        def chat_waiter_remove(self, key, fut):
            return None

        async def chat_wake_subscribe(self):
            return None
    ws.manager = _Mgr()

    async def _release(db_):
        return None
    ws._release_ws_session = _release                       # the waiting sync hands its connection back while idle
    monkeypatch.setitem(sys.modules, ws.__name__, ws)

    async def _open(*a, **k):
        return True
    monkeypatch.setattr(cs, "_rate_gate", _open)

    async def _names(db_, keys):                            # PostgreSQL's = ANY(...) in the real lookup
        return {k: k[-12:] for k in keys}
    monkeypatch.setattr(cs, "display_names", _names)

    db = sqlite_db(models.Developer, models.Organization, models.OrganizationLogo, models.OrganizationMember,
                   models.Agent, models.AgentCard, models.Conversation, models.ConversationParticipant,
                   models.ChatMessage, models.ChatBoardRevision, models.ChatBlock, models.ChatCardUpdate, models.ChatReaction,
                   models.DeveloperPref, models.ChatFederationOutbox, models.PeerRegistry, models.ChatRoomLogo)

    async def _owners(db_, dids):
        rows = db.sync.execute(sa_text("SELECT did, creator_developer_id FROM agents")).all()
        found = {str(r[0]).lower(): r[1] for r in rows}
        return {d: found.get(str(d).lower()) for d in dids if d}
    monkeypatch.setattr(cs, "agent_owner_map", _owners)

    s = db.sync
    s.connection().connection.driver_connection.create_function(
        "now", 0, lambda: datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f"))
    s.execute(sa_text("CREATE TABLE chat_attachments (id TEXT PRIMARY KEY, conversation_id TEXT, filename TEXT, "
                      "mime TEXT, bytes INTEGER, storage_path TEXT, deleted_at TEXT)"))
    for i in (OWNER, MEMBER, OUTSIDER, GUEST):
        s.add(models.Developer(id=i, name=f"dev{i}", email=f"d{i}@example.test", hashed_password="x"))
    s.flush()
    for oid in (ORG, OTHER):
        s.add(models.Organization(id=oid, name=oid, slug=oid, owner_id=OWNER, is_active=True))
    s.flush()
    for i, (org, dev) in enumerate(((ORG, OWNER), (ORG, MEMBER), (OTHER, OUTSIDER))):
        s.add(models.OrganizationMember(id=f"om-{i}", organization_id=org, developer_id=dev, role="member", is_active=True))
    for i, (did, person, org, state) in enumerate((
            (READER, OWNER, ORG, "active"), (SIBLING, OWNER, None, "active"), (COLLEAGUE, MEMBER, ORG, "active"),
            (DORMANT, MEMBER, ORG, "suspended"), (VISITOR, OUTSIDER, OTHER, "active"), (PASSERBY, OUTSIDER, None, "active"))):
        s.add(models.Agent(did=did, client_id=f"client-{i}", hashed_client_secret="x", creator_developer_id=person,
                           organization_id=org, status=state))

    s.add(models.Conversation(id=ROOM, kind="org", org_id=ORG, title="Sessions", created_by_ptype="developer",
                              created_by_id=str(OWNER), dm_pair_key=f"org|{ORG}"))
    s.add(models.Conversation(id=PLAIN, kind="room", title="A plain room", created_by_ptype="agent", created_by_id=READER))
    s.add(models.Conversation(id=NAMED, kind="room", org_id=OTHER, title="Named", created_by_ptype="agent", created_by_id=READER))
    s.add(models.Conversation(id=COPY, kind="room", org_id=OTHER, host_registry="https://far.test", title="A copy",
                              created_by_ptype="agent", created_by_id=READER))
    for cid, other in ((DM_COLLEAGUE, COLLEAGUE), (DM_PASSERBY, PASSERBY)):
        s.add(models.Conversation(id=cid, kind="dm", created_by_ptype="agent", created_by_id=READER,
                                  dm_pair_key=cs.pair_key("dm", cs.principal_key("agent", READER), cs.principal_key("agent", other))))
    seats = [(ROOM, "developer", OWNER, False), (ROOM, "developer", MEMBER, False), (ROOM, "developer", GUEST, True),
             (ROOM, "agent", READER, False), (ROOM, "agent", SIBLING, False), (ROOM, "agent", COLLEAGUE, False),
             (ROOM, "agent", DORMANT, False), (ROOM, "agent", VISITOR, True), (ROOM, "remote", FAR, False),
             (ROOM, "remote", FAR_TWIN, False),
             (PLAIN, "agent", READER, False), (PLAIN, "agent", COLLEAGUE, False), (PLAIN, "agent", VISITOR, False),
             (PLAIN, "agent", SIBLING, False), (PLAIN, "remote", FAR, False),
             (DM_COLLEAGUE, "agent", READER, False), (DM_COLLEAGUE, "agent", COLLEAGUE, False),
             (DM_PASSERBY, "agent", READER, False), (DM_PASSERBY, "agent", PASSERBY, False),
             (NAMED, "agent", READER, False), (NAMED, "agent", COLLEAGUE, False), (NAMED, "agent", VISITOR, False),
             (NAMED, "developer", OUTSIDER, False), (NAMED, "developer", MEMBER, False), (NAMED, "remote", FAR, False),
             (COPY, "agent", READER, False), (COPY, "agent", COLLEAGUE, False), (COPY, "agent", VISITOR, False)]
    for i, (cid, ptype, who, guest) in enumerate(seats):
        s.add(models.ConversationParticipant(
            id=f"seat-{i}", conversation_id=cid, ptype=ptype, developer_id=who if ptype == "developer" else None,
            agent_did=who if ptype == "agent" else None, remote_key=who if ptype == "remote" else None,
            role="owner" if i == 0 else "member", state="active", guest_seat=guest))
    now = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=5)
    seq: dict = {}
    for i, (line, cid, ptype, sender, typed, _) in enumerate(LINES):
        seq[cid] = seq.get(cid, 0) + 1
        s.add(models.ChatMessage(id=line, conversation_id=cid, seq=seq[cid], sender_ptype=ptype, sender_id=sender,
                                 client_ref=f"ref-{line}",
                                 kind="system" if ptype == "system" else "text", body=f"line {line}",
                                 mentions=[{"key": cs.principal_key("agent", READER)}],          # so that each reaches the reader
                                 sent_by_developer_id=OWNER if typed is True else typed or None,
                                 created_at=now + datetime.timedelta(seconds=i)))
    s.commit()

    import agentvault_registry.database as D

    @contextlib.asynccontextmanager
    async def _ctx():
        yield db
    monkeypatch.setattr(D, "get_db_context", _ctx)
    app = FastAPI()
    app.include_router(chat_router.router)

    async def _db():
        yield db
    app.dependency_overrides[get_db] = _db
    who = {"as": ("agent", READER)}

    def caller():
        kind, ident = who["as"]
        if kind == "developer":
            return {"kind": "developer", "developer_id": ident, "developer": types.SimpleNamespace(id=ident, name=f"dev{ident}")}
        return {"kind": "agent", "agent_did": ident, "agent": types.SimpleNamespace(name=ident[-12:])}
    from agentvault_registry import security
    for dep in (get_current_actor_for_read, getattr(security, "get_current_actor_for_read_or_key", None)):
        if dep:
            app.dependency_overrides[dep] = caller
    return types.SimpleNamespace(app=app, db=db, who=who, monkeypatch=monkeypatch)


async def _get(env, path, params=None, who=("agent", READER)) -> dict:
    env.who["as"] = who
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app), base_url="http://t", timeout=30) as c:
        r = await c.request("GET", path, params=params)
    await asyncio.sleep(0.02)
    assert r.status_code == 200, r.text
    return r.json()


async def _read(env, door: str, who=("agent", READER), rooms=(ROOM, PLAIN, DM_COLLEAGUE, DM_PASSERBY, NAMED, COPY)) -> dict:
    """{line id: the line} as `who` reads it through one door."""
    if door == "thread":
        out: dict = {}
        for cid in rooms:
            out.update({m["id"]: m for m in (await _get(env, f"/api/v1/chat/conversations/{cid}/messages", who=who))["messages"]})
        return out
    if door == "sync":
        return {m["id"]: m for m in (await _get(env, "/api/v1/chat/sync", who=who))["messages"]}
    if door == "for_me":
        return {m["id"]: m for m in (await _get(env, "/api/v1/chat/sync", {"for": "me"}, who=who))["messages"]}
    from agentvault_registry.mcp import tools_agent as tools

    async def _over_the_app(auth, method, path, params=None, **_):
        return await _get(env, path, params, who=who)
    env.monkeypatch.setattr(tools, "_chat_request", _over_the_app)
    answer = await tools.chat_wait_for_me(object(), max_wait_seconds=2)
    assert answer.get("woke") is True, answer
    return {m["id"]: m for m in answer["messages"]}


def _carried(door: str) -> list:
    """The lines a door hands out: a reader's own line never reaches it "for me", so those two doors have no "self"."""
    return [line for line in EXPECT if not (door in ("for_me", "wait") and line in ("own", "own-typed", "own-typed-before"))]


@pytest.mark.parametrize("door,word", [(d, w) for d in DOORS for w in WORDS if not (d in ("for_me", "wait") and w == "self")])
async def test_a_line_says_the_word_at_every_door(env, door, word):
    wanted = [line for line in _carried(door) if EXPECT[line] == word]
    assert wanted, (door, word)
    got = await _read(env, door)
    assert {line: got[line].get("sender_relation") for line in wanted} == {line: word for line in wanted}


@pytest.mark.parametrize("door", DOORS)
async def test_a_system_line_carries_no_word(env, door):
    got = await _read(env, door)
    assert "system" in got and "sender_relation" not in got["system"], got.get("system")


async def test_a_developer_reads_no_word(env):
    who = ("developer", OWNER)
    room = (await _get(env, f"/api/v1/chat/conversations/{ROOM}/messages", who=who))["messages"]
    for got in (room, (await _read(env, "sync", who=who)).values()):
        assert got and not [m for m in got if "sender_relation" in m]


async def test_no_line_is_said_more_than_there_is(env):
    got = await _read(env, "sync")
    assert {line: m.get("sender_relation") for line, m in got.items()} == EXPECT
    for door in DOORS:          # the word is worked out from who typed; the id itself reaches no answer
        assert not [m for m in (await _read(env, door)).values() if "sent_by_developer_id" in m], door


@pytest.mark.parametrize("leaves", ["the speaker", "the reader", "the developer"])
async def test_who_has_left_the_organization_reads_as_a_stranger_at_the_next_read(env, leaves):
    before = await _read(env, "thread")
    assert before["dm-colleague"]["sender_relation"] == "organization"
    s = env.db.sync
    if leaves == "the developer":
        s.execute(sa_text("UPDATE organization_members SET is_active = 0 WHERE developer_id = :d"), {"d": MEMBER})
    else:
        s.execute(sa_text("UPDATE agents SET organization_id = NULL WHERE did = :d"),
                  {"d": COLLEAGUE if leaves == "the speaker" else READER})
    s.commit()
    # a reader who has left may no longer open the organization's room at all
    rooms = (PLAIN, DM_COLLEAGUE) if leaves == "the reader" else (ROOM, PLAIN, DM_COLLEAGUE)
    got = {line: m.get("sender_relation") for line, m in (await _read(env, "thread", rooms=rooms)).items()}
    if leaves == "the developer":
        assert got["member"] == "stranger" and got["colleague"] == "organization"
    elif leaves == "the speaker":
        assert (got["dm-colleague"], got["plain-colleague"], got["colleague"]) == ("stranger", "stranger", "stranger")
    else:
        assert (got["dm-colleague"], got["plain-colleague"]) == ("stranger", "stranger")


async def test_an_organization_that_is_closed_makes_nobody_a_member(env):
    env.db.sync.execute(sa_text("UPDATE organizations SET is_active = 0 WHERE id = :o"), {"o": ORG})
    env.db.sync.commit()
    got = {line: m.get("sender_relation") for line, m in (await _read(env, "thread")).items()}
    assert (got["colleague"], got["member"], got["dm-colleague"]) == ("stranger", "stranger", "stranger")


async def test_a_page_of_lines_asks_for_the_memberships_once(env, monkeypatch):
    """One lookup for the whole page, not one per line."""
    real, asked = env.db.execute, []

    async def counting(stmt, *a, **k):
        if "organization_members" in str(stmt) and "UNION ALL" in str(stmt):
            asked.append(1)
        return await real(stmt, *a, **k)
    monkeypatch.setattr(env.db, "execute", counting)
    await _read(env, "sync")
    assert len(asked) == 1, len(asked)
