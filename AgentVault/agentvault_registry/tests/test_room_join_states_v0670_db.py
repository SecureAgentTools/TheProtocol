"""V0670 70-C7 (order gwo_3a94e549): joining a room reads right, on the host and on a copy, on a REAL Postgres through the REAL
routes, two registries side by side.

His reports (work room, 2026-11-21, with his screenshot): on Shenzhen's copy of the work room, his own request to join showed
the banner meant for a stranger's direct message (Accept and Decline) above "You are not in this room"; the room sat in his
active list and his requests at once; on EU nothing told the moderators that someone was waiting; and the accept line named the
acting agent by the tail of its DID.

What this pins:
  1. the joiner's own request is its own: it cannot accept itself (neither by the accept route nor by posting, which is how a
     reply accepts a direct message's request), a second join while pending says it is still pending and writes nothing, and
     it may withdraw;
  2. the moderators see it: one line in the room that names the joiner and its home (the room's operators decide on it), and
     an entry in their requests;
  3. one pending state: it cannot post, reads no line of the room, and is listed under requests only, on the host and on the
     joiner's copy;
  4. a room's action line names an acting agent by its card's name, never its DID;
  5. the host delivers a room's lines only to homes with an active seat, plus the one line that tells a pending, refused,
     removed or banned seat its outcome.

Two registries in one throwaway database, a schema each (host `a.example`, home `b.example`), each with the real chat and
federation-chat routers; each registry's federation client reaches the other's app in-process (the transport is the only
stand-in, as are the relay's bookkeeping in Redis and the live push).

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import contextvars
import os
import uuid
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

HOST, HOME = "https://a.example", "https://b.example"
LEAD_AGENT = "did:theprotocol:a.example:8db7b75e-6d87-4a1e-b530-42effe5787ab"     # developer 1's agent, a moderator
ADA_KEY = f"ada@{HOME}"                           # the member on the other registry: her handle, as her home states it
WHO = contextvars.ContextVar("registry", default=HOST)   # which registry the code is running as
ATTACHMENTS_DDL = (
    "CREATE TABLE chat_attachments (id varchar(36) PRIMARY KEY, conversation_id varchar(36) NOT NULL, "
    "uploader_key varchar(255) NOT NULL, filename varchar(255) NOT NULL, mime varchar(120) NOT NULL, bytes bigint NOT NULL, "
    "sha256 varchar(64) NOT NULL, storage_path varchar(500) NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), "
    "deleted_at timestamptz, CONSTRAINT uq_chat_attachment_conv_sha UNIQUE (conversation_id, sha256))")


def _as_registry(app, base):
    async def wrapped(scope, receive, send):
        token = WHO.set(base)
        try:
            await app(scope, receive, send)
        finally:
            WHO.reset(token)
    return wrapped


def _dev(i, name):
    return {"kind": "developer", "developer": SimpleNamespace(id=i, name=name, handle=name, email=f"{name}@example.org")}


def _agent(did):
    return {"kind": "agent", "agent_did": did, "agent": SimpleNamespace(did=did)}


def _app(mk, base, caller, member):
    """A registry's real chat routes: `caller["peer"]` is the federation caller its mTLS gate names, `member["as"]` the
    principal its console routes serve (switched between calls)."""
    from fastapi import FastAPI
    from agentvault_registry import database
    from agentvault_registry.core.federation_auth import require_peer_registry_identity
    from agentvault_registry.errors import register_error_handlers
    from agentvault_registry.routers import chat, chat_federation as fedroute
    from agentvault_registry.security import get_current_actor_for_read, get_current_actor_for_read_or_key
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(chat.router)
    app.include_router(fedroute.router)

    async def get_db():
        async with mk() as s:
            yield s
    app.dependency_overrides[database.get_db] = get_db
    app.dependency_overrides[require_peer_registry_identity] = lambda: caller["peer"]
    app.dependency_overrides[get_current_actor_for_read_or_key] = lambda: member["as"]
    app.dependency_overrides[get_current_actor_for_read] = lambda: member["as"]
    return _as_registry(app, base)


@pytest.fixture
async def two(monkeypatch):
    cs._LOCAL_RL.clear()      # no Redis here: the in-process counts (the strangers' daily limit among them) start at none
    base = create_async_engine(URL)
    async with base.begin() as conn:
        for schema in ("host", "home"):
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
            await conn.execute(text(f"CREATE SCHEMA {schema}"))
    await base.dispose()
    engines, makers = {}, {}
    for schema in ("host", "home"):
        eng = create_async_engine(URL, connect_args={"server_settings": {"search_path": schema}})
        async with eng.begin() as conn:
            await conn.run_sync(models.Base.metadata.create_all)
            # columns only migrations create (no model): the list reads them
            await conn.execute(text("ALTER TABLE organizations ADD COLUMN chat_enabled boolean NOT NULL DEFAULT true"))
            await conn.execute(text("ALTER TABLE organizations ADD COLUMN chat_open_policy varchar(32) DEFAULT 'owner_admin'"))
            await conn.execute(text(ATTACHMENTS_DDL))       # a table only migration 0161 creates
            # a person's contact rule (migration 0160): an invitation reads it (V0690 90-RM)
            await conn.execute(text("ALTER TABLE developers ADD COLUMN contact_policy varchar(16) NOT NULL DEFAULT 'open', "
                                    "ADD COLUMN contact_price numeric(24,8), ADD COLUMN contact_currency varchar(12), "
                                    "ADD COLUMN contact_purse_did varchar(255), ADD COLUMN genesis jsonb"))
        engines[schema], makers[schema] = eng, async_sessionmaker(eng, expire_on_commit=False)
    host_mk, home_mk = makers["host"], makers["home"]

    async with host_mk() as db:
        for i, name in ((1, "lead"), (2, "joan"), (3, "max")):
            db.add(models.Developer(id=i, name=name, email=f"{name}@example.org", hashed_password="x", handle=name,
                                    is_verified=True))
        await db.flush()
        db.add(models.Agent(did=LEAD_AGENT, client_id="lead-agent", hashed_client_secret="x", creator_developer_id=1,
                            status="active"))
        db.add(models.AgentCard(id=uuid.uuid4(), agent_did=LEAD_AGENT, developer_id=1, name="session-lead",
                                description="the lead", card_data={"name": "session-lead"}, is_active=True))
        await db.commit()
        room = await rooms.create_room(db, cs.Actor("developer", developer_id=1, display_name="lead"), "Work room", None,
                                       "request")
        room_id = room.id
        # the lead's agent and max are members already; the agent is a moderator
        db.add(models.ConversationParticipant(conversation_id=room_id, ptype="agent", agent_did=LEAD_AGENT,
                                              role="moderator", state="active"))
        db.add(models.ConversationParticipant(conversation_id=room_id, ptype="developer", developer_id=3,
                                              role="member", state="active"))
        await db.commit()
    async with home_mk() as db:
        for i, name in ((5, "ada"), (6, "bo")):
            db.add(models.Developer(id=i, name=name, email=f"{name}@example.org", hashed_password="x", handle=name,
                                    is_verified=True))
        await db.commit()

    callers = {"host": {"peer": HOME}, "home": {"peer": HOST}}
    members = {"host": {"as": _dev(1, "lead")}, "home": {"as": _dev(5, "ada")}}
    apps = {"http://host.test": _app(host_mk, HOST, callers["host"], members["host"]),
            "http://home.test": _app(home_mk, HOME, callers["home"], members["home"])}

    async def _target(db, base_url):
        t = "http://host.test" if base_url.rstrip("/") == HOST else "http://home.test"
        return t, {"transport": httpx.ASGITransport(app=apps[t]), "base_url": t}, {}

    def _client(target, kwargs):
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=apps[target]), base_url=target)

    async def _caller_is(db, peer, url):
        return bool(peer) and bool(url) and peer.rstrip("/") == url.rstrip("/")

    async def _nothing(*a, **k):
        return None

    async def _yes(*a, **k):
        return True

    async def _no(*a, **k):
        return False
    spawned = []

    def _spawn(coro, what=None):
        spawned.append(coro)
    monkeypatch.setattr(fed, "self_base_url", lambda: WHO.get())
    monkeypatch.setattr(fed, "federation_enabled", lambda: True)
    monkeypatch.setattr(fed, "federation_target", _target)
    monkeypatch.setattr(fed, "peer_client", _client)
    monkeypatch.setattr(fed, "caller_is", _caller_is)
    monkeypatch.setattr(fed, "assert_peer_allowed", _nothing)
    monkeypatch.setattr(fed, "fed_rate_ok", _yes)
    monkeypatch.setattr(fed, "_record_relay", _nothing)
    monkeypatch.setattr(fed, "_we_relayed", _no)
    monkeypatch.setattr(fed, "wake_after_commit", lambda db: None)
    monkeypatch.setattr(cs, "deliver", lambda *a, **k: None)
    monkeypatch.setattr(cs, "spawn", _spawn)
    from agentvault_registry.security_oauth import audit_logger as _al
    monkeypatch.setattr(_al.SecurityAuditor, "log_event", _nothing)
    w = SimpleNamespace(host=host_mk, home=home_mk, room=room_id, apps=apps, callers=callers, members=members,
                        spawned=spawned)
    yield w
    for c in spawned:
        c.close()
    for eng in engines.values():
        await eng.dispose()
    base = create_async_engine(URL)   # the schemas this fixture built go when it ends: a later test on this database must not meet their tables
    async with base.begin() as conn:
        for schema in ("host", "home",):
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
    await base.dispose()


# ── helpers ───────────────────────────────────────────────────────────────────────────────────────────────────────────
async def _call(w, registry, who, method, path, **kw):
    """One request to a registry's real routes, as `who` (a principal dict)."""
    app = "http://host.test" if registry == "host" else "http://home.test"
    w.members[registry]["as"] = who
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=w.apps[app]), base_url=app) as c:
        return await c.request(method, path, **kw)


async def _seat(mk, conv_id, **where):
    async with mk() as db:
        q = select(models.ConversationParticipant).where(models.ConversationParticipant.conversation_id == conv_id)
        for k, v in where.items():
            q = q.where(getattr(models.ConversationParticipant, k) == v)
        return (await db.execute(q)).scalars().first()


async def _lines(mk, conv_id):
    async with mk() as db:
        return (await db.execute(select(models.ChatMessage).where(models.ChatMessage.conversation_id == conv_id)
                                 .order_by(models.ChatMessage.seq))).scalars().all()


async def _say(w, who, body):
    r = await _call(w, "host", who, "POST", f"/api/v1/chat/conversations/{w.room}/messages",
                    json={"kind": "text", "body": body, "client_ref": f"ref-{uuid.uuid4().hex}"})
    assert r.status_code == 201, r.text
    return r.json()["message"]


async def _queued_for(mk, conv_id, peer=HOME):
    """The host's outbox rows for one peer, by the line each carries (its body, or room.<act> for an act's row)."""
    async with mk() as db:
        rows = (await db.execute(select(models.ChatFederationOutbox).where(
            models.ChatFederationOutbox.conversation_id == conv_id,
            models.ChatFederationOutbox.peer_base_url == peer).order_by(models.ChatFederationOutbox.seq))).scalars().all()
    return [str((r.payload.get("message") or {}).get("body")) for r in rows]


async def _drain(w):
    """The host's outbox, delivered to the home's real route."""
    token = WHO.set(HOST)
    try:
        async with w.host() as db:
            return await fed.drain_outbox(db)
    finally:
        WHO.reset(token)


async def _lanes(w, registry, who):
    out = {}
    for lane in ("active", "requests"):
        r = await _call(w, registry, who, "GET", f"/api/v1/chat/conversations?state={lane}")
        assert r.status_code == 200, r.text
        out[lane] = r.json()["conversations"]
    return out


JOAN, MAX, LEAD, ADA = _dev(2, "joan"), _dev(3, "max"), _dev(1, "lead"), _dev(5, "ada")
MOD = _agent(LEAD_AGENT)


# ── 1. the joiner's own request is its own ───────────────────────────────────────────────────────────────────────────
async def test_a_pending_joiner_cannot_accept_its_own_request_through_the_accept_route(two):
    r = await _call(two, "host", JOAN, "POST", f"/api/v1/chat/rooms/{two.room}/join")
    assert r.status_code == 200 and r.json()["state"] == "pending", r.text
    r = await _call(two, "host", JOAN, "POST", f"/api/v1/chat/conversations/{two.room}/accept")
    assert r.status_code == 403, r.text
    assert "moderators" in r.text
    assert (await _seat(two.host, two.room, developer_id=2)).state == "pending"


async def test_a_pending_joiner_cannot_post_its_way_in(two):
    await _call(two, "host", JOAN, "POST", f"/api/v1/chat/rooms/{two.room}/join")
    r = await _call(two, "host", JOAN, "POST", f"/api/v1/chat/conversations/{two.room}/messages",
                    json={"kind": "text", "body": "let me in", "client_ref": "ref-joan-0001-abcdef"})
    assert r.status_code == 403, r.text
    assert "moderators" in r.text
    assert (await _seat(two.host, two.room, developer_id=2)).state == "pending"
    assert [m.body for m in await _lines(two.host, two.room)].count("let me in") == 0


async def test_an_invitation_is_still_taken_by_the_invitee_itself(two):
    r = await _call(two, "host", LEAD, "POST", f"/api/v1/chat/rooms/{two.room}/act",
                    json={"action": "invite", "member": "dev:2"})
    assert r.status_code == 200, r.text
    r = await _call(two, "host", JOAN, "POST", f"/api/v1/chat/conversations/{two.room}/accept")
    assert r.status_code == 200 and r.json()["my_state"] == "active", r.text


async def test_a_second_join_while_pending_says_it_is_still_pending_and_writes_nothing(two):
    first = await _call(two, "host", JOAN, "POST", f"/api/v1/chat/rooms/{two.room}/join")
    seat = await _seat(two.host, two.room, developer_id=2)
    again = await _call(two, "host", JOAN, "POST", f"/api/v1/chat/rooms/{two.room}/join")
    assert again.status_code == 200, again.text
    assert again.json()["state"] == "pending" and again.json()["still_pending"] is True
    assert first.json().get("still_pending") is not True
    after = await _seat(two.host, two.room, developer_id=2)
    assert (after.id, after.state, after.role, after.joined_at) == (seat.id, "pending", "member", seat.joined_at)
    assert [m.body for m in await _lines(two.host, two.room)].count("room.ask") == 1      # one line for one request


async def test_the_joiner_withdraws_its_request_and_the_room_says_so(two):
    await _call(two, "host", JOAN, "POST", f"/api/v1/chat/rooms/{two.room}/join")
    r = await _call(two, "host", JOAN, "POST", f"/api/v1/chat/conversations/{two.room}/leave")
    assert r.status_code == 200 and r.json()["my_state"] == "left", r.text
    last = (await _lines(two.host, two.room))[-1]
    assert last.body == "room.withdraw" and last.card["target"] == "dev:2" and last.card["target_name"] == "joan"
    lanes = await _lanes(two, "host", LEAD)
    assert two.room not in [c["id"] for c in lanes["requests"]]          # nobody waits any more


# ── 2. the moderators see it ──────────────────────────────────────────────────────────────────────────────────────────
async def test_a_request_to_join_is_one_line_in_the_room_naming_the_joiner(two):
    await _call(two, "host", JOAN, "POST", f"/api/v1/chat/rooms/{two.room}/join")
    asks = [m for m in await _lines(two.host, two.room) if m.body == "room.ask"]
    assert len(asks) == 1
    assert asks[0].kind == "system"
    assert asks[0].card["target"] == "dev:2" and asks[0].card["target_name"] == "joan"
    assert not asks[0].card.get("value")                                  # a joiner of this registry: no home named
    page = (await _call(two, "host", MAX, "GET", f"/api/v1/chat/conversations/{two.room}/messages")).json()
    assert [m["body"] for m in page["messages"]].count("room.ask") == 1   # every member reads it


async def test_the_operators_have_it_in_their_requests_and_a_member_does_not(two):
    await _call(two, "host", JOAN, "POST", f"/api/v1/chat/rooms/{two.room}/join")
    for op in (LEAD, MOD):
        lanes = await _lanes(two, "host", op)
        entry = next((c for c in lanes["requests"] if c["id"] == two.room), None)
        assert entry is not None and entry["waiting_joins"] == 1, lanes["requests"]
        assert two.room in [c["id"] for c in lanes["active"]]            # still their room as well
    member = await _lanes(two, "host", MAX)
    assert two.room not in [c["id"] for c in member["requests"]]
    assert two.room in [c["id"] for c in member["active"]]
    # the thread says whom the operators can answer on the request's line, and only to them
    op_page = (await _call(two, "host", MOD, "GET", f"/api/v1/chat/conversations/{two.room}/messages")).json()
    assert op_page["room"]["i_moderate"] is True and op_page["room"]["waiting"] == ["dev:2"]
    member_page = (await _call(two, "host", MAX, "GET", f"/api/v1/chat/conversations/{two.room}/messages")).json()
    assert member_page["room"]["i_moderate"] is False and member_page["room"]["waiting"] == []


async def test_an_operator_declines_a_request(two):
    await _call(two, "host", JOAN, "POST", f"/api/v1/chat/rooms/{two.room}/join")
    r = await _call(two, "host", MOD, "POST", f"/api/v1/chat/rooms/{two.room}/act",
                    json={"action": "decline", "member": "dev:2"})
    assert r.status_code == 200 and r.json()["target_state"] == "left", r.text
    last = (await _lines(two.host, two.room))[-1]
    assert last.body == "room.decline" and last.card["target_name"] == "joan" and last.card["by_name"] == "session-lead"
    lanes = await _lanes(two, "host", JOAN)
    assert two.room not in [c["id"] for c in lanes["requests"] + lanes["active"]]
    # a decline answers a request, never a member or an invitation
    again = await _call(two, "host", MOD, "POST", f"/api/v1/chat/rooms/{two.room}/act",
                        json={"action": "decline", "member": "dev:3"})
    assert again.status_code == 409, again.text
    await _call(two, "host", LEAD, "POST", f"/api/v1/chat/rooms/{two.room}/act", json={"action": "invite", "member": "dev:2"})
    inv = await _call(two, "host", MOD, "POST", f"/api/v1/chat/rooms/{two.room}/act",
                      json={"action": "decline", "member": "dev:2"})
    assert inv.status_code == 409, inv.text


# ── 3. one pending state ──────────────────────────────────────────────────────────────────────────────────────────────
async def test_while_pending_the_joiner_cannot_post_reads_no_line_and_is_listed_under_requests_only(two):
    await _say(two, MAX, "a line before the request")
    joined = (await _call(two, "host", JOAN, "POST", f"/api/v1/chat/rooms/{two.room}/join")).json()
    assert joined["can_post"] is False
    page = (await _call(two, "host", JOAN, "GET", f"/api/v1/chat/conversations/{two.room}/messages")).json()
    assert page["my_state"] == "pending" and page["messages"] == []
    assert page["room"]["my_can_post"] is False and page["room"]["my_role"] == "member"
    assert page["room"]["host_name"]
    info = (await _call(two, "host", JOAN, "GET", f"/api/v1/chat/rooms/{two.room}")).json()
    assert info["my_state"] == "pending" and info["my_can_post"] is False
    lanes = await _lanes(two, "host", JOAN)
    assert [c["id"] for c in lanes["requests"]] == [two.room]
    assert lanes["requests"][0]["my_state"] == "pending" and lanes["requests"][0]["invitation"] is False
    assert lanes["requests"][0]["last_preview"] is None and lanes["requests"][0]["unread"] == 0   # nothing of the room
    assert two.room not in [c["id"] for c in lanes["active"]]


async def test_a_developer_whose_agent_is_a_member_still_reads_its_own_request_under_requests_only(two):
    joan_agent = "did:theprotocol:a.example:0000000a-0000-4000-8000-00000000000a"
    async with two.host() as db:
        db.add(models.Agent(did=joan_agent, client_id="joan-agent", hashed_client_secret="x", creator_developer_id=2,
                            status="active"))
        await db.flush()
        db.add(models.ConversationParticipant(conversation_id=two.room, ptype="agent", agent_did=joan_agent,
                                              role="member", state="active"))
        await db.commit()
    before = await _lanes(two, "host", JOAN)
    assert two.room in [c["id"] for c in before["active"]]               # her agent's room, through her agent
    await _call(two, "host", JOAN, "POST", f"/api/v1/chat/rooms/{two.room}/join")
    lanes = await _lanes(two, "host", JOAN)
    assert two.room in [c["id"] for c in lanes["requests"]]
    assert two.room not in [c["id"] for c in lanes["active"]]


async def test_a_waiting_seat_searches_no_line_and_reads_no_file_or_card_of_the_room(two):
    said = await _say(two, MAX, "the plan for tonight")
    async with two.host() as db:
        await db.execute(text(
            "INSERT INTO chat_attachments (id, conversation_id, uploader_key, filename, mime, bytes, sha256, storage_path) "
            "VALUES ('att-1', :c, 'dev:3', 'plan.md', 'text/markdown', 4, :h, '/nowhere/plan.md')"),
            {"c": two.room, "h": "0" * 64})
        await db.commit()
    await _call(two, "host", JOAN, "POST", f"/api/v1/chat/rooms/{two.room}/join")
    found = await _call(two, "host", JOAN, "GET", f"/api/v1/chat/conversations/{two.room}/search?q=plan")
    assert found.status_code == 403 and "moderators" in found.text, found.text
    got = await _call(two, "host", JOAN, "GET", "/api/v1/chat/attachments/att-1")
    assert got.status_code == 403 and "moderators" in got.text, got.text
    for tail in ("history", "card/history"):                              # a line's edits, a card's updates
        hist = await _call(two, "host", JOAN, "GET", f"/api/v1/chat/conversations/{two.room}/messages/{said['id']}/{tail}")
        assert hist.status_code == 403 and "moderators" in hist.text, (tail, hist.text)
    up = await _call(two, "host", JOAN, "POST", f"/api/v1/chat/conversations/{two.room}/attachments",
                     files={"file": ("a.md", b"# hi", "text/markdown")})
    assert up.status_code == 403 and "moderators" in up.text, up.text
    # a member reads the same: the control
    ok = await _call(two, "host", MAX, "GET", f"/api/v1/chat/conversations/{two.room}/search?q=plan")
    assert ok.status_code == 200 and len(ok.json()["results"]) == 1, ok.text


# ── 4. an agent's act is named by its card ────────────────────────────────────────────────────────────────────────────
async def test_an_agent_operators_accept_line_names_it_by_its_card_never_its_did(two):
    await _call(two, "host", JOAN, "POST", f"/api/v1/chat/rooms/{two.room}/join")
    r = await _call(two, "host", MOD, "POST", f"/api/v1/chat/rooms/{two.room}/act",
                    json={"action": "accept", "member": "dev:2"})
    assert r.status_code == 200, r.text
    assert r.json()["system_message"]["sender_name"] == "session-lead"
    last = (await _lines(two.host, two.room))[-1]
    assert last.body == "room.accept" and last.card["by_name"] == "session-lead" and last.card["target_name"] == "joan"
    assert last.card["target"] == "dev:2"


# ── the pair: a member of the other registry asks, and the host's deliveries ────────────────────────────────────────
async def _ask_from_home(w):
    r = await _call(w, "home", ADA, "POST", "/api/v1/chat/rooms/join", json={"address": f"room:{w.room}@{HOST}"})
    assert r.status_code == 200, r.text
    return r.json()


async def test_a_member_of_the_other_registry_asks_and_a_moderator_accepts(two):
    head = await _ask_from_home(two)
    copy_id = head["conversation_id"]
    assert head["state"] == "pending"
    seat = await _seat(two.host, two.room, remote_key=ADA_KEY)
    assert seat.state == "pending"
    ask = [m for m in await _lines(two.host, two.room) if m.body == "room.ask"]
    assert len(ask) == 1 and ask[0].card["target"] == ADA_KEY and ask[0].card["target_name"] == "ada"
    assert ask[0].card["value"] == "b.example"                            # its home, named
    # the copy: one pending state, its own request, nothing to read
    lanes = await _lanes(two, "home", ADA)
    assert [c["id"] for c in lanes["requests"]] == [copy_id] and lanes["active"] == []
    page = (await _call(two, "home", ADA, "GET", f"/api/v1/chat/conversations/{copy_id}/messages")).json()
    assert page["my_state"] == "pending" and page["messages"] == []
    assert page["room"]["my_can_post"] is False and page["room"]["my_role"] == "member"
    assert page["room"]["host_name"] == "a.example"
    # a second ask from the copy says it is still pending, and the host writes nothing
    again = await _ask_from_home(two)
    assert again["state"] == "pending" and again["still_pending"] is True
    assert [m.body for m in await _lines(two.host, two.room)].count("room.ask") == 1
    # nothing of the room reaches her home while she waits
    await _say(two, MAX, "said while ada waits")
    assert await _queued_for(two.host, two.room) == []
    # a moderator accepts: the line reaches her home, and her copy reads active
    r = await _call(two, "host", MOD, "POST", f"/api/v1/chat/rooms/{two.room}/act",
                    json={"action": "accept", "member": ADA_KEY})
    assert r.status_code == 200, r.text
    assert await _queued_for(two.host, two.room) == ["room.accept"]
    out = await _drain(two)
    assert out["delivered"] == 1, out
    assert (await _seat(two.home, copy_id, developer_id=5)).state == "active"
    lanes = await _lanes(two, "home", ADA)
    assert [c["id"] for c in lanes["active"]] == [copy_id] and lanes["requests"] == []
    await _say(two, MAX, "welcome, ada")
    assert (await _queued_for(two.host, two.room))[-1] == "welcome, ada"


async def test_a_removed_a_refused_and_a_banned_seat_hear_only_their_outcome(two):
    copy_id = (await _ask_from_home(two))["conversation_id"]
    await _call(two, "host", MOD, "POST", f"/api/v1/chat/rooms/{two.room}/act", json={"action": "accept", "member": ADA_KEY})
    await _say(two, MAX, "while ada is in")
    r = await _call(two, "host", MOD, "POST", f"/api/v1/chat/rooms/{two.room}/act", json={"action": "remove", "member": ADA_KEY})
    assert r.status_code == 200, r.text
    await _say(two, MAX, "after ada was removed")
    assert await _queued_for(two.host, two.room) == ["room.accept", "while ada is in", "room.remove"]
    await _drain(two)
    assert (await _seat(two.home, copy_id, developer_id=5)).state == "left"
    # she asks again; a moderator refuses: only the refusal reaches her home
    again = await _ask_from_home(two)
    assert again["state"] == "pending" and again.get("still_pending") is not True
    await _say(two, MAX, "while ada asks again")
    r = await _call(two, "host", MOD, "POST", f"/api/v1/chat/rooms/{two.room}/act", json={"action": "decline", "member": ADA_KEY})
    assert r.status_code == 200, r.text
    assert (await _queued_for(two.host, two.room))[3:] == ["room.decline"]
    await _drain(two)
    lines = [m.body for m in await _lines(two.home, copy_id)]
    assert lines == ["room.accept", "while ada is in", "room.remove", "room.decline"]
    # and once more, banned: the ban reaches her home, and the room's next line does not
    await _ask_from_home(two)
    r = await _call(two, "host", MOD, "POST", f"/api/v1/chat/rooms/{two.room}/act", json={"action": "ban", "member": ADA_KEY})
    assert r.status_code == 200, r.text
    await _say(two, MAX, "after the ban")
    assert (await _queued_for(two.host, two.room))[4:] == ["room.ban"]


async def test_an_invitation_reaches_the_invitees_home_as_an_invitation(two):
    r = await _call(two, "host", LEAD, "POST", f"/api/v1/chat/rooms/{two.room}/act", json={"action": "invite", "member": ADA_KEY})
    assert r.status_code == 200, r.text
    assert await _queued_for(two.host, two.room) == ["room.invite"]
    await _drain(two)
    async with two.home() as db:
        copy_id = (await db.execute(text("SELECT id FROM conversations WHERE remote_ref = :r"), {"r": two.room})).scalar()
    seat = await _seat(two.home, copy_id, developer_id=5)
    assert (seat.state, seat.role) == ("pending", "invited")
    page = (await _call(two, "home", ADA, "GET", f"/api/v1/chat/conversations/{copy_id}/messages")).json()
    assert page["my_state"] == "pending" and page["room"]["my_role"] == "invited"
    lanes = await _lanes(two, "home", ADA)
    assert [c["id"] for c in lanes["requests"]] == [copy_id] and lanes["requests"][0]["invitation"] is True
