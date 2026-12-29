"""V0690 90-RT: an agent does in a room what a person can: open, join, find and run it, use its links, change its line.

Each of the six tools is called through its own function, against the real chat router, the real sign-in chain and the
real room services on a real (SQLite) database; the tools' HTTP client is pointed at that router. Only the lookups of
keys, developers and agents and what needs PostgreSQL or another program are replaced.

A developer API key opens a room, joins one (by address or link), looks at a link and finds rooms. The room's acts,
making and taking back a link and changing a line are done signed in or with an agent's own token: a key is told so in
words, and nothing has changed after it.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import inspect
import json
import sys
import types
from types import SimpleNamespace
from urllib.parse import quote

import httpx
import jwt
import pytest
from fastapi import FastAPI

from agentvault_registry import models, security
from agentvault_registry.api_tests.contracts.mcp_contracts import MCP_CONTRACTS
from agentvault_registry.background_tasks import leader
from agentvault_registry.crud import agent as agent_crud
from agentvault_registry.crud import developer as developer_crud
from agentvault_registry.database import get_db
from agentvault_registry.errors import register_error_handlers
from agentvault_registry.mcp import audit, auth_bridge, server, tool_categories, tool_metadata
from agentvault_registry.mcp import tools_agent as ta
from agentvault_registry.routers import chat
from agentvault_registry.services import chat_federation as fed
from agentvault_registry.services import chat_reactions
from agentvault_registry.services import chat_room_links as room_links
from agentvault_registry.services import chat_rooms as rooms
from agentvault_registry.services import chat_service as cs
from tests._sqlite_db import sqlite_db

HOST = "https://a.example"
KEY = "avreg_" + "k" * 40                       # developer 6's key, as an MCP connector holds it (scope mcp:tools)
PERSON = SimpleNamespace(id=6, name="person", email="p@example.test", is_active=True, is_admin=False, is_verified=True,
                         token_version=0, must_change_password=False)
OWNER_DID = "did:theprotocol:a.example:00000000-0000-4000-8000-0000000000aa"   # developer 7's agent
GUEST_DID = "did:theprotocol:a.example:00000000-0000-4000-8000-0000000000bb"   # developer 8's agent
AGENTS = {OWNER_DID: (7, "Owner agent"), GUEST_DID: (8, "Guest agent")}
TOOLS = ("theprotocol_openChatRoom", "theprotocol_joinChatRoom", "theprotocol_findChatRooms", "theprotocol_actInChatRoom",
         "theprotocol_chatRoomLinks", "theprotocol_changeChatMessage")
FUNCTIONS = dict(zip(TOOLS, (ta.chat_open_room, ta.chat_join_room, ta.chat_find_rooms, ta.chat_act_in_room,
                             ta.chat_room_link_tool, ta.chat_change_message)))


def run(coro):
    return asyncio.run(coro)


def _exp():
    return int(dt.datetime.now(dt.timezone.utc).timestamp()) + 600


def agent_token(did):
    return jwt.encode({"sub": did, "type": "agent", "agent_id": "7", "exp": _exp()}, security.SECRET_KEY,
                      algorithm=security.ALGORITHM)


def person_token():
    return jwt.encode({"sub": str(PERSON.id), "tv": 0, "exp": _exp()}, security.SECRET_KEY,
                      algorithm=security.ALGORITHM)


def as_agent(did=OWNER_DID):
    return auth_bridge.MCPAuthContext(auth_type="agent", agent_did=did, agent_id=7, raw_token=agent_token(did))


def as_key():
    return auth_bridge.MCPAuthContext(auth_type="developer", developer_id=PERSON.id, raw_token=KEY)


def as_person():
    return auth_bridge.MCPAuthContext(auth_type="developer", developer_id=PERSON.id, raw_token=person_token())


@pytest.fixture()
def env(monkeypatch):
    cs._LOCAL_RL.clear()

    async def _nothing(*a, **k):
        return None

    async def _zero(*a, **k):
        return 0

    class _Manager:
        async def broadcast_to_subscribers(self, topic, envelope):
            pass

        async def wake_chat(self, keys):
            pass

        async def is_present(self, dev_id):
            return False

    ws = types.ModuleType("agentvault_registry.routers.websocket")
    ws.manager = _Manager()
    pn = types.ModuleType("agentvault_registry.background_tasks.push_notify")
    pn.notify = _zero
    rh = types.ModuleType("agentvault_registry.background_tasks.reactor_helpers")
    rh.dispatch_webhook_for_agents = _zero
    for mod in (ws, pn, rh):
        monkeypatch.setitem(sys.modules, mod.__name__, mod)
    monkeypatch.setattr(leader, "get_redis", _nothing)

    async def _by_key(db, plain_key):
        return PERSON if plain_key == KEY else None

    async def _by_id(db, developer_id):
        return PERSON if developer_id == PERSON.id else None

    async def _scopes(db, plain_key):
        return ["mcp:tools"], 1

    async def _agent(db, did):
        if did not in AGENTS:
            return None
        dev, name = AGENTS[did]
        return SimpleNamespace(did=did, creator_developer_id=dev, name=name, id=7, status="active")

    async def _tv(db, developer_id, tv):
        return True

    async def _not_refused(db, payload, agent):
        return None

    monkeypatch.setattr(developer_crud, "get_developer_by_plain_api_key", _by_key)
    monkeypatch.setattr(developer_crud, "get_developer_by_id_strict", _by_id)
    monkeypatch.setattr(developer_crud, "get_developer_by_id_lean", _by_id)
    monkeypatch.setattr(security, "presented_key_scopes", _scopes)
    monkeypatch.setattr(security, "token_version_current", _tv)
    monkeypatch.setattr(agent_crud, "get_agent_by_did", _agent)
    monkeypatch.setattr(security, "agent_token_refusal", _not_refused)

    async def _names(db, keys):
        return {k: f"name of {k}" for k in (keys or [])}

    async def _owners(db, dids):
        return {d: AGENTS.get(d, (None, None))[0] for d in (dids or [])}
    monkeypatch.setattr(cs, "display_names", _names)
    monkeypatch.setattr(cs, "agent_owner_map", _owners)
    monkeypatch.setattr(fed, "self_base_url", lambda: HOST)

    db = sqlite_db(models.Developer, models.Agent, models.Conversation, models.ConversationParticipant,
                   models.ChatMessage, models.ChatRoomBan, models.ChatRoomLogo, models.ChatRoomInvite,
                   models.ChatMessageEdit, models.ChatPin, models.ChatReaction, models.ChatBlock,
                   models.ChatCardUpdate, models.Organization, models.OrganizationMember,
                   models.ChatFederationOutbox, models.GuildWorkOrder, models.GuildOrderEvent, models.GuildBid)
    db.sync.connection().connection.driver_connection.create_function(
        "now", 0, lambda: dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f"))
    for i in (6, 7, 8):
        db.sync.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x"))
    for i, (did, (dev, name)) in enumerate(AGENTS.items()):
        db.sync.add(models.Agent(did=did, client_id=f"agent-{i}", hashed_client_secret="x", creator_developer_id=dev,
                                 status="active"))
    db.sync.commit()

    app = FastAPI()
    register_error_handlers(app)
    app.include_router(chat.router)

    async def _db():
        yield db
    app.dependency_overrides[get_db] = _db
    calls = []

    async def _seen(request):
        calls.append((request.method, request.url.path))

    real = auth_bridge.mcp_http_client

    def _client(**kwargs):
        kwargs.pop("timeout", None)
        return real(transport=httpx.ASGITransport(app=app), timeout=30, event_hooks={"request": [_seen]})
    monkeypatch.setattr(ta, "mcp_http_client", _client)
    return SimpleNamespace(db=db, app=app, calls=calls)


def q(env, model, **by):
    env.db.sync.expire_all()
    return env.db.sync.query(model).filter_by(**by).all()


def conv(env, cid):
    env.db.sync.expire_all()
    return env.db.sync.get(models.Conversation, cid)


def seat(env, cid, key):
    for p in q(env, models.ConversationParticipant, conversation_id=cid):
        if rooms._key_of_row(p) == key:
            return p
    return None


def opened(auth, title="Tool room", rule="invited", topic=None):
    out = run(ta.chat_open_room(auth, title, topic, rule))
    assert "error" not in out, out
    return out


# ── open ──────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("who,key", [(as_agent, f"agt:{OWNER_DID.lower()}"), (as_key, "dev:6")], ids=["agent", "key"])
def test_opening_a_room(env, who, key):
    out = opened(who(), "A room by tool", "request", "what for")
    assert out["title"] == "A room by tool" and out["topic"] == "what for" and out["join_rule"] == "request"
    assert out["address"].startswith(f"room:{out['conversation_id']}@")
    mine = seat(env, out["conversation_id"], key)
    assert mine is not None and mine.role == "owner"
    assert env.calls == [("POST", "/api/v1/chat/rooms")]


def test_a_room_refused_is_refused_in_the_routes_words(env):
    out = run(ta.chat_open_room(as_agent(), "x", None, "nobody"))
    assert "should match pattern" in out["error"] and out["error"].startswith("openChatRoom returned HTTP 422")
    assert q(env, models.Conversation) == []


# ── join ──────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("who,key", [(lambda: as_agent(GUEST_DID), f"agt:{GUEST_DID.lower()}"), (as_key, "dev:6")],
                         ids=["agent", "key"])
def test_joining_by_address(env, who, key):
    room = opened(as_agent(), rule="anyone")
    out = run(ta.chat_join_room(who(), address=room["address"]))
    assert out.get("conversation_id") == room["conversation_id"], out
    assert seat(env, room["conversation_id"], key).state == "active"


def test_a_room_by_invitation_refuses_an_address_in_the_routes_words(env):
    room = opened(as_agent())
    out = run(ta.chat_join_room(as_key(), address=room["address"]))
    assert out["error"].startswith("joinChatRoom returned HTTP 4") and seat(env, room["conversation_id"], "dev:6") is None


@pytest.mark.parametrize("who,key", [(lambda: as_agent(GUEST_DID), f"agt:{GUEST_DID.lower()}"), (as_key, "dev:6")],
                         ids=["agent", "key"])
def test_looking_at_a_link_and_joining_by_it(env, who, key):
    room = opened(as_agent(), "Linked room", topic="come in")
    made = run(ta.chat_room_link_tool(as_agent(), "make", room["conversation_id"]))
    assert set(made) == {"link_id", "secret", "host_registry", "ends_at"}, made
    seen = run(ta.chat_room_link_tool(who(), "look", secret=made["secret"]))
    assert seen["title"] == "Linked room" and seen["topic"] == "come in", seen
    assert seat(env, room["conversation_id"], key) is None                       # a look seats nobody
    out = run(ta.chat_join_room(who(), secret=made["secret"]))
    assert out.get("conversation_id") == room["conversation_id"], out
    assert seat(env, room["conversation_id"], key).state == "active"
    again = run(ta.chat_join_room(as_agent(GUEST_DID) if key == "dev:6" else as_key(), secret=made["secret"]))
    assert "This link does not work any more" in again["error"]


# ── a whole link, as a person pastes it ──────────────────────────────────────────────────────────────────────────

def pasted(secret, host):
    return f"come in: {host}/#/ourchat?roomlink={secret}&host={quote(host, safe='')}."


@pytest.mark.parametrize("given", ["secret", "address"])
def test_a_whole_link_looks_at_and_joins_a_room_here(env, given):
    room = opened(as_agent(), "Pasted room")["conversation_id"]
    made = run(ta.chat_room_link_tool(as_agent(), "make", room))
    link = pasted(made["secret"], made["host_registry"])
    seen = run(ta.chat_room_link_tool(as_key(), "look", secret=link))
    assert seen.get("title") == "Pasted room", seen
    out = run(ta.chat_join_room(as_key(), **{given: link}))
    assert out.get("conversation_id") == room, out
    assert seat(env, room, "dev:6").state == "active"


@pytest.mark.parametrize("given", ["secret", "address"])
def test_a_whole_link_to_another_registry_goes_there(env, monkeypatch, given):
    asked = []

    async def _ask(db, there, kind, body):                   # the call to the other registry
        asked.append((there, kind, body["secret"]))
        return {"title": "Far room", "room_ref": "r1", "address": f"room:r1@{there}"}

    async def _keep(db, actor, head, there, ref, address):    # the copy kept here
        return {"conversation_id": "mirror-1", "address": address}
    monkeypatch.setattr(room_links, "_ask_host", _ask)
    monkeypatch.setattr(rooms, "keep_copy", _keep)
    secret = "S" * 32
    link = pasted(secret, "https://b.example")
    assert run(ta.chat_room_link_tool(as_agent(), "look", secret=link))["title"] == "Far room"
    out = run(ta.chat_join_room(as_agent(), **{given: link}))
    assert out == {"conversation_id": "mirror-1", "address": "room:r1@https://b.example"}, out
    assert asked == [("https://b.example", "link-look", secret), ("https://b.example", "link-join", secret)]
    run(ta.chat_join_room(as_agent(), host="https://c.example", **{given: link}))     # a given host counts
    assert asked[-1][0] == "https://c.example"


# ── links: list and take back ─────────────────────────────────────────────────────────────────────────────────────

def test_an_owner_lists_and_takes_back_a_link(env):
    room = opened(as_agent())["conversation_id"]
    made = run(ta.chat_room_link_tool(as_agent(), "make", room))
    listed = run(ta.chat_room_link_tool(as_agent(), "list", room))
    assert [x["link_id"] for x in listed["links"]] == [made["link_id"]] and "secret" not in json.dumps(listed)
    assert run(ta.chat_room_link_tool(as_agent(), "take_back", room, link_id=made["link_id"])) == {
        "ok": True, "link_id": made["link_id"]}
    assert run(ta.chat_room_link_tool(as_agent(), "list", room)) == {"links": []}
    assert "This link does not work any more" in run(ta.chat_join_room(as_key(), secret=made["secret"]))["error"]


def test_a_key_lists_but_neither_makes_nor_takes_back(env):
    room = opened(as_key())["conversation_id"]                                    # the key's own room: rank is no reason
    refused = run(ta.chat_room_link_tool(as_key(), "make", room))
    assert refused == {"error": ta.KEY_CANNOT} and q(env, models.ChatRoomInvite) == []
    made = run(ta.chat_room_link_tool(as_person(), "make", room))
    assert [x["link_id"] for x in run(ta.chat_room_link_tool(as_key(), "list", room))["links"]] == [made["link_id"]]
    assert run(ta.chat_room_link_tool(as_key(), "take_back", room, link_id=made["link_id"])) == {"error": ta.KEY_CANNOT}
    (link,) = q(env, models.ChatRoomInvite)
    assert link.revoked_at is None


# ── find ──────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("who", [lambda: as_agent(GUEST_DID), as_key], ids=["agent", "key"])
def test_finding_listed_rooms(env, who):
    room = opened(as_agent(), "Gardeners", rule="anyone")["conversation_id"]
    assert run(ta.chat_find_rooms(who())) == {"rooms": []}
    assert "error" not in run(ta.chat_act_in_room(as_agent(), room, "listed", value="on"))
    (found,) = run(ta.chat_find_rooms(who()))["rooms"]
    assert found["conversation_id"] == room and found["title"] == "Gardeners" and found["join_rule"] == "anyone"
    assert run(ta.chat_find_rooms(who(), "nothing of that name")) == {"rooms": []}
    assert [r["conversation_id"] for r in run(ta.chat_find_rooms(who(), "garden"))["rooms"]] == [room]


# ── the room's acts ───────────────────────────────────────────────────────────────────────────────────────────────

def test_an_agent_runs_its_room(env):
    room = opened(as_agent(), rule="request")["conversation_id"]
    assert "error" not in run(ta.chat_act_in_room(as_agent(), room, "topic", value="the plan"))
    assert conv(env, room).topic == "the plan"
    assert "error" not in run(ta.chat_act_in_room(as_agent(), room, "topic", value=""))
    assert conv(env, room).topic is None                                          # an empty topic takes it away
    assert "error" not in run(ta.chat_act_in_room(as_agent(), room, "invite", member=f"agt:{GUEST_DID}"))
    assert seat(env, room, f"agt:{GUEST_DID.lower()}") is not None


def test_an_act_somebody_may_not_do_is_refused_in_the_routes_words(env):
    room = opened(as_agent(), rule="anyone")["conversation_id"]
    assert "error" not in run(ta.chat_join_room(as_agent(GUEST_DID), address=conv_address(env, room)))
    out = run(ta.chat_act_in_room(as_agent(GUEST_DID), room, "title", value="mine now"))
    assert out["error"].startswith("actInChatRoom returned HTTP 403"), out
    assert conv(env, room).title == "Tool room"


def conv_address(env, cid):
    return rooms.room_address(conv(env, cid))


def test_a_key_cannot_act_in_a_room_and_is_told_why(env):
    room = opened(as_key(), rule="request")["conversation_id"]                    # the key's own room
    for action, value in (("topic", "changed"), ("title", "changed"), ("rule", "anyone"), ("archive", None)):
        assert run(ta.chat_act_in_room(as_key(), room, action, value=value)) == {"error": ta.KEY_CANNOT}, action
    now = conv(env, room)
    assert (now.topic, now.title, now.join_rule, now.archived_at) == (None, "Tool room", "request", None)
    assert "error" not in run(ta.chat_act_in_room(as_person(), room, "topic", value="changed"))   # signed in, it works
    assert conv(env, room).topic == "changed"


def test_a_key_that_is_no_key_hears_the_same_and_nothing_happens(env):
    room = opened(as_key())["conversation_id"]
    stranger = auth_bridge.MCPAuthContext(auth_type="developer", developer_id=6, raw_token="avreg_" + "z" * 40)
    assert run(ta.chat_act_in_room(stranger, room, "topic", value="x")) == {"error": ta.KEY_CANNOT}
    assert conv(env, room).topic is None
    assert run(ta.chat_open_room(stranger, "no"))["error"].startswith("openChatRoom returned HTTP 401")


# ── a line ────────────────────────────────────────────────────────────────────────────────────────────────────────

def _line(env, auth, room, text="the first words"):
    out = run(ta.chat_send_message(auth, body=text, conversation_id=room))
    assert "error" not in out, out
    return out["message"]["id"]


def _the_line(env, mid):
    (m,) = q(env, models.ChatMessage, id=mid)
    return m


@pytest.mark.parametrize("who", [as_agent, as_person], ids=["agent", "person"])
def test_changing_ones_line(env, who):
    room = opened(who())["conversation_id"]
    mid = _line(env, who(), room)

    def change(action, **kw):
        out = run(ta.chat_change_message(who(), room, mid, action, **kw))
        assert "error" not in out, (action, out)
        return out
    change("edit", body="better words")
    assert _the_line(env, mid).body == "better words"
    assert change("react", word="agree")["added"] is True and len(q(env, models.ChatReaction)) == 1
    assert change("unreact", word="agree")["removed"] is True and q(env, models.ChatReaction) == []
    assert change("pin")["added"] is True and len(q(env, models.ChatPin)) == 1
    assert change("unpin")["removed"] is True and q(env, models.ChatPin) == []
    change("take_back")
    assert _the_line(env, mid).deleted_at is not None


def test_a_key_changes_no_line(env):
    room = opened(as_key())["conversation_id"]
    mid = _line(env, as_key(), room)                                              # its own line, written with the key
    run(ta.chat_change_message(as_person(), room, mid, "pin"))
    for action, kw in (("edit", {"body": "other words"}), ("react", {"word": "ack"}), ("unreact", {"word": "ack"}),
                       ("pin", {}), ("unpin", {}), ("take_back", {})):
        assert run(ta.chat_change_message(as_key(), room, mid, action, **kw)) == {"error": ta.KEY_CANNOT}, action
    line = _the_line(env, mid)
    assert line.body == "the first words" and line.deleted_at is None
    assert q(env, models.ChatReaction) == [] and len(q(env, models.ChatPin)) == 1 and q(env, models.ChatMessageEdit) == []


def test_somebody_elses_line_is_refused_in_the_routes_words(env):
    room = opened(as_agent(), rule="anyone")["conversation_id"]
    mid = _line(env, as_agent(), room)
    run(ta.chat_join_room(as_agent(GUEST_DID), address=conv_address(env, room)))
    out = run(ta.chat_change_message(as_agent(GUEST_DID), room, mid, "edit", body="mine"))
    assert out["error"].startswith("changeChatMessage returned HTTP 403"), out
    assert _the_line(env, mid).body == "the first words"


# ── a wrong mixture is answered in words, without a call ──────────────────────────────────────────────────────────

WRONG = [
    (ta.chat_join_room, {}, "one of the two"),
    (ta.chat_join_room, {"address": "room:x@https://a.example", "secret": "s" * 32}, "one of the two"),
    (ta.chat_join_room, {"address": f"{HOST}/#/ourchat?roomlink={'s' * 32}", "secret": "t" * 32}, "one of the two"),
    (ta.chat_join_room, {"address": "room:x@https://a.example", "host": HOST}, "not with an address"),
    (ta.chat_room_link_tool, {"action": "send"}, "make, list, take_back or look"),
    (ta.chat_room_link_tool, {"action": "make"}, "make needs conversation_id"),
    (ta.chat_room_link_tool, {"action": "list"}, "list needs conversation_id"),
    (ta.chat_room_link_tool, {"action": "take_back"}, "take_back needs conversation_id"),
    (ta.chat_room_link_tool, {"action": "take_back", "conversation_id": "c"}, "take_back needs link_id"),
    (ta.chat_room_link_tool, {"action": "look"}, "look needs secret"),
    (ta.chat_act_in_room, {"conversation_id": "", "action": "topic"}, "conversation_id is required"),
    (ta.chat_change_message, {"conversation_id": "c", "message_id": "", "action": "pin"}, "are required"),
    (ta.chat_change_message, {"conversation_id": "c", "message_id": "m", "action": "shred"}, "action must be edit"),
    (ta.chat_change_message, {"conversation_id": "c", "message_id": "m", "action": "erase"}, "erase needs reason"),
    (ta.chat_change_message, {"conversation_id": "c", "message_id": "m", "action": "edit"}, "edit needs body"),
    (ta.chat_change_message, {"conversation_id": "c", "message_id": "m", "action": "edit", "body": "  "},
     "edit needs body"),
    (ta.chat_change_message, {"conversation_id": "c", "message_id": "m", "action": "react"}, "react needs word, one of: ack"),
    (ta.chat_change_message, {"conversation_id": "c", "message_id": "m", "action": "unreact"}, "unreact needs word"),
]


@pytest.mark.parametrize("fn,args,words", WRONG, ids=[f"{f.__name__}-{i}" for i, (f, _a, _w) in enumerate(WRONG)])
def test_a_wrong_mixture_calls_nothing(env, fn, args, words):
    out = run(fn(as_agent(), **args))
    assert words in out["error"], out
    assert env.calls == []


# ── the secret of a link is in no record of the tools ─────────────────────────────────────────────────────────────

def test_the_tools_record_holds_no_secret(env, monkeypatch):
    rows = []

    class _Ctx:
        async def __aenter__(self):
            return SimpleNamespace(commit=_commit)

        async def __aexit__(self, *a):
            return False

    async def _commit():
        return None

    async def _log(**kw):
        rows.append(kw)

    async def _auth(token, db):
        return as_agent(OWNER_DID) if token == "owner" else as_agent(GUEST_DID)
    monkeypatch.setattr(audit, "get_db_context", lambda: _Ctx())
    monkeypatch.setattr(audit.security_auditor, "log_event", _log)
    monkeypatch.setattr(server, "get_db_context", lambda: _Ctx())
    monkeypatch.setattr(server, "authenticate_mcp_token", _auth)

    async def call(tool, token, args):
        """As tools/call does it: dispatch, then the audit row written from what was sent and what was answered."""
        sent = dict(args)
        payload, who = await server._handle_tools_call(tool, dict(args), token)
        await audit._write_audit_row(tool_name=tool, arguments=sent, auth_ctx=who, outcome="success",
                                     result_or_error=payload, latency_ms=1.0, actor_ip=None, user_agent=None,
                                     request_id="r", is_admin_server=False)
        return payload

    async def go():
        room = (await call("theprotocol_openChatRoom", "owner", {"title": "Secret room"}))["structuredContent"]
        made = (await call("theprotocol_chatRoomLinks", "owner",
                           {"action": "make", "conversation_id": room["conversation_id"]}))["structuredContent"]
        secret = made["secret"]
        link = pasted(secret, made["host_registry"])
        sent = await call("theprotocol_sendChatMessage", "owner",                       # sent on, inside a line
                          {"conversation_id": room["conversation_id"], "body": link})
        assert not sent["isError"], sent
        await call("theprotocol_chatRoomLinks", "guest", {"action": "look", "secret": secret})
        joined = await call("theprotocol_joinChatRoom", "guest", {"address": link})     # the whole link as address
        assert not joined["isError"], joined
        await call("theprotocol_joinChatRoom", "owner", {"secret": secret})          # used: refused, and recorded too
        await call("theprotocol_joinChatRoom", "owner", {"secret": link})
        return secret, room["conversation_id"]
    secret, room_id = run(go())
    assert len(secret) >= 16 and len(rows) == 7
    record = json.dumps(rows, default=str)
    assert secret not in record
    assert room_id in record                                                         # the rows say which room
    assert "Secret room" not in record and "come in: " not in record                 # and hold no words of it (90-ER)


@pytest.mark.parametrize("text", ["see #/ourchat?roomlink=" + "A" * 32 + "&host=x",
                                  "/login?redirect=%2Fourchat%3Froomlink%3D" + "A" * 32])
def test_a_link_in_any_text_is_hidden_in_the_record(text):
    assert "A" * 16 not in json.dumps(audit.sanitize_args({"body": text}))


# ── the places a tool stands in ───────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", TOOLS)
def test_a_tool_is_registered_audited_and_takes_its_functions_arguments(name):
    assert server.TOOL_DISPATCH[name] is FUNCTIONS[name]
    assert name in server.TIER2_TOOLS and name in audit._TIER_2_TOOLS and name in server.AUTH_REQUIRED_TOOLS
    assert tool_categories.PUBLIC_TOOL_CATEGORIES[name.removeprefix("theprotocol_")] == "chat"
    (schema,) = [s["inputSchema"] for s in server.ALL_TOOL_SCHEMAS if s["name"] == name]
    params = set(inspect.signature(FUNCTIONS[name]).parameters) - {"auth"}
    assert set(schema["properties"]) - {"agent_jwt"} == params


def test_the_phones_set_and_the_hints():
    phone = tool_categories.PUBLIC_OVERLAY_BUCKETS["pocket"][1]
    assert {"openChatRoom", "joinChatRoom", "findChatRooms", "actInChatRoom"} <= phone
    assert tool_metadata.derive_annotations("findChatRooms")["readOnlyHint"] is True
    for name in ("actInChatRoom", "chatRoomLinks", "changeChatMessage"):
        assert tool_metadata.derive_annotations(name)["destructiveHint"] is True, name
    for name in ("openChatRoom", "joinChatRoom"):
        assert tool_metadata.derive_annotations(name) == {"readOnlyHint": False, "destructiveHint": False,
                                                          "idempotentHint": False, "openWorldHint": False}, name


def test_the_schemas_list_what_the_route_takes():
    (act,) = [s["inputSchema"] for s in server.ALL_TOOL_SCHEMAS if s["name"] == "theprotocol_actInChatRoom"]
    assert act["properties"]["action"]["enum"] == [a for a in rooms.ROOM_ACTIONS if a != "set_logo"]
    (change,) = [s["inputSchema"] for s in server.ALL_TOOL_SCHEMAS if s["name"] == "theprotocol_changeChatMessage"]
    assert change["properties"]["word"]["enum"] == list(chat_reactions.VOCAB)


@pytest.mark.parametrize("name", TOOLS)
@pytest.mark.parametrize("who", [as_key, as_person], ids=["key", "person"])
def test_the_testers_row_says_what_the_route_says(env, name, who):
    """The row's own arguments through the tool and the route: the refusal it names, or the keys it expects."""
    row = MCP_CONTRACTS[name]
    out = run(FUNCTIONS[name](who(), **row.arguments))
    if row.expect_status == "success":
        assert set(row.expect_keys) <= set(out), out
        return
    words = row.expect_error_message_contains
    words = [words] if isinstance(words, str) else list(words)
    assert any(w in out.get("error", "") for w in words), (out, words)
