"""V0670 70-C11 (order gwo_62dbbe6e): a seat that leaves a room reads it only up to the line where it left, on a REAL Postgres
through the REAL routes, two registries side by side.

Found on 70-C7's tip and on V0669 production (work room seq 139): a member removed (or banned, declined, withdrawn, or one who
left) on the room's own registry still read every later line of the room there: the thread, search and files. Now a stopped
seat reads the room up to and including the line that stopped it; a seat that was never let in reads only the line that decided
it (its refusal, or its own withdrawal), and an invitation it declined leaves it nothing; rejoining makes it a member again, which
reads what any member reads. The same on a copy: a home that keeps receiving the room for another of its members does not show
its stopped member the lines after its stop. A stopped or waiting seat reads no board and no current member list either.
Migration 0246 records the stop on the seat (stopped_seq, stopped_waiting); a seat stopped before it is read up to the room's
last line at the migration.

Two registries in one throwaway database, a schema each (host `a.example`, home `b.example`), each with the real chat and
federation-chat routers; each registry's federation client reaches the other's app in-process (the transport is the only
stand-in, as are the relay's bookkeeping in Redis and the live push). The migration runs in a schema of its own.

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
from agentvault_registry.services import chat_media  # noqa: E402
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
async def two(monkeypatch, tmp_path):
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
    monkeypatch.setattr(chat_media, "DATA_ROOT", tmp_path)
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


BO = _dev(6, "bo")
BO_KEY = f"bo@{HOME}"


async def _page(w, registry, who, conv_id):
    r = await _call(w, registry, who, "GET", f"/api/v1/chat/conversations/{conv_id}/messages")
    assert r.status_code == 200, r.text
    return r.json()


def _said(page):
    """What a page shows, line by line: a text line's body, a room act's row, a file by its name."""
    out = []
    for m in page["messages"]:
        if m["kind"] == "card" and (m.get("card") or {}).get("type") == "media":
            out.append("file:" + str(m["card"]["data"].get("name")))
        else:
            out.append(str(m["body"]))
    return out


async def _member(w, key, who):
    """`who` (developer `key` on the host) is invited and takes the invitation: a member."""
    r = await _call(w, "host", LEAD, "POST", f"/api/v1/chat/rooms/{w.room}/act", json={"action": "invite", "member": key})
    assert r.status_code == 200, r.text
    r = await _call(w, "host", who, "POST", f"/api/v1/chat/conversations/{w.room}/accept")
    assert r.status_code == 200 and r.json()["my_state"] == "active", r.text


async def _file(w, who, name, text_=b"# a file\n"):
    """`who` uploads a file and posts its card in the room; answers the attachment id."""
    r = await _call(w, "host", who, "POST", f"/api/v1/chat/conversations/{w.room}/attachments",
                    files={"file": (name, text_ + name.encode(), "text/markdown")})
    assert r.status_code == 201, r.text
    att = r.json()
    r = await _call(w, "host", who, "POST", f"/api/v1/chat/conversations/{w.room}/messages",
                    json={"kind": "card", "card": att["card"], "client_ref": f"ref-{uuid.uuid4().hex}"})
    assert r.status_code == 201, r.text
    return att["attachment_id"]


async def _act(w, action, member):
    r = await _call(w, "host", MOD, "POST", f"/api/v1/chat/rooms/{w.room}/act", json={"action": action, "member": member})
    assert r.status_code == 200, r.text


async def _found(w, who, q, conv_id=None, registry="host"):
    r = await _call(w, registry, who, "GET", f"/api/v1/chat/conversations/{conv_id or w.room}/search?q={q}")
    assert r.status_code == 200, r.text
    return [m["body"] for m in r.json()["results"]]


# ── a member that stops reads up to and including its stopping line ──────────────────────────────────────────────────
async def test_a_removed_member_reads_up_to_its_removal_and_no_later_line_search_or_file(two):
    await _member(two, "dev:2", JOAN)
    await _say(two, MAX, "before the removal")
    before = await _file(two, MAX, "before.md")
    await _act(two, "remove", "dev:2")
    after_line = await _say(two, MAX, "after the removal")
    after = await _file(two, MAX, "after.md")
    shown = _said(await _page(two, "host", JOAN, two.room))
    assert shown[-1] == "room.remove" and "before the removal" in shown and "file:before.md" in shown
    assert "after the removal" not in shown and "file:after.md" not in shown
    assert await _found(two, JOAN, "removal") == ["before the removal"]
    assert (await _call(two, "host", JOAN, "GET", f"/api/v1/chat/attachments/{before}")).status_code == 200
    assert (await _call(two, "host", JOAN, "GET", f"/api/v1/chat/attachments/{after}")).status_code == 404
    for tail in ("history", "card/history"):                       # a later line's edits and card updates
        r = await _call(two, "host", JOAN, "GET", f"/api/v1/chat/conversations/{two.room}/messages/{after_line['id']}/{tail}")
        assert r.status_code == 404, (tail, r.text)
    # a member reads all of it: the control
    member = _said(await _page(two, "host", MAX, two.room))
    assert "after the removal" in member and "file:after.md" in member
    assert (await _call(two, "host", MAX, "GET", f"/api/v1/chat/attachments/{after}")).status_code == 200


@pytest.mark.parametrize("how", ["ban", "leave"])
async def test_a_banned_member_and_one_that_left_read_up_to_their_stop(two, how):
    await _member(two, "dev:2", JOAN)
    await _say(two, MAX, "before the stop")
    if how == "ban":
        await _act(two, "ban", "dev:2")
    else:
        r = await _call(two, "host", JOAN, "POST", f"/api/v1/chat/conversations/{two.room}/leave")
        assert r.status_code == 200 and r.json()["my_state"] == "left", r.text
    await _say(two, MAX, "after the stop")
    shown = _said(await _page(two, "host", JOAN, two.room))
    assert "before the stop" in shown and "after the stop" not in shown
    assert shown[-1] == ("room.ban" if how == "ban" else "before the stop")
    assert await _found(two, JOAN, "stop") == ["before the stop"]


# ── a seat never let in reads only the line that decided it ──────────────────────────────────────────────────────────
async def test_a_declined_request_reads_only_its_decline(two):
    await _call(two, "host", JOAN, "POST", f"/api/v1/chat/rooms/{two.room}/join")
    await _say(two, MAX, "said while joan waits")
    await _act(two, "decline", "dev:2")
    await _say(two, MAX, "said after the decline")
    assert _said(await _page(two, "host", JOAN, two.room)) == ["room.decline"]
    assert await _found(two, JOAN, "said") == []


async def test_a_withdrawn_request_reads_only_its_withdrawal(two):
    await _call(two, "host", JOAN, "POST", f"/api/v1/chat/rooms/{two.room}/join")
    await _say(two, MAX, "said while joan waits")
    r = await _call(two, "host", JOAN, "POST", f"/api/v1/chat/conversations/{two.room}/leave")
    assert r.status_code == 200, r.text
    await _say(two, MAX, "said after she withdrew")
    assert _said(await _page(two, "host", JOAN, two.room)) == ["room.withdraw"]


async def test_a_declined_invitation_reads_nothing(two):
    await _say(two, MAX, "said before the invitation")
    await _call(two, "host", LEAD, "POST", f"/api/v1/chat/rooms/{two.room}/act", json={"action": "invite", "member": "dev:2"})
    r = await _call(two, "host", JOAN, "POST", f"/api/v1/chat/conversations/{two.room}/decline")
    assert r.status_code == 200, r.text
    await _say(two, MAX, "said after she declined")
    assert _said(await _page(two, "host", JOAN, two.room)) == []


# ── rejoining reads as a member; the board and the member list ───────────────────────────────────────────────────────
async def test_rejoining_reads_what_any_member_reads(two):
    await _member(two, "dev:2", JOAN)
    await _act(two, "remove", "dev:2")
    await _say(two, MAX, "said while joan is out")
    await _member(two, "dev:2", JOAN)
    shown = _said(await _page(two, "host", JOAN, two.room))
    assert "said while joan is out" in shown
    assert await _found(two, JOAN, "while") == ["said while joan is out"]


async def test_a_stopped_or_waiting_seat_reads_no_board_and_no_current_member_list(two):
    async with two.host() as db:                                       # the room belongs to an organization: it has a board
        db.add(models.Organization(id="org-room", name="Room Org", slug="room-org", owner_id=1, is_active=True, settings={}))
        await db.flush()
        await db.execute(text("UPDATE conversations SET org_id = 'org-room', board = CAST(:b AS jsonb) WHERE id = :c"),
                         {"b": '{"text": "the plan", "rev": 1}', "c": two.room})
        await db.commit()
    await _member(two, "dev:2", JOAN)
    await _act(two, "remove", "dev:2")
    info = (await _call(two, "host", JOAN, "GET", f"/api/v1/chat/rooms/{two.room}")).json()
    assert info["my_state"] == "left" and info["members"] == [] and info["member_count"] == 0
    assert (await _call(two, "host", JOAN, "GET", f"/api/v1/chat/conversations/{two.room}/board")).status_code == 403
    # a waiting seat: the same
    async with two.host() as db:
        db.add(models.Developer(id=9, name="wes", email="wes@example.org", hashed_password="x", handle="wes", is_verified=True))
        await db.commit()
    await _call(two, "host", _dev(9, "wes"), "POST", f"/api/v1/chat/rooms/{two.room}/join")
    assert (await _call(two, "host", _dev(9, "wes"), "GET", f"/api/v1/chat/conversations/{two.room}/board")).status_code == 403
    # a member reads both: the control
    assert (await _call(two, "host", MAX, "GET", f"/api/v1/chat/conversations/{two.room}/board")).status_code == 200
    assert len((await _call(two, "host", MAX, "GET", f"/api/v1/chat/rooms/{two.room}")).json()["members"]) >= 3


# ── on a copy ─────────────────────────────────────────────────────────────────────────────────────────────────────────
async def _home_member(w, who, key):
    """`who` of the home asks from its copy, a moderator accepts, the accept reaches the home: a member there."""
    r = await _call(w, "home", who, "POST", "/api/v1/chat/rooms/join", json={"address": f"room:{w.room}@{HOST}"})
    assert r.status_code == 200, r.text
    await _act(w, "accept", key)
    await _drain(w)
    return r.json()["conversation_id"]


async def test_on_a_copy_a_removed_member_reads_up_to_its_removal_while_another_member_reads_on(two):
    copy_id = await _home_member(two, BO, BO_KEY)
    assert await _home_member(two, ADA, ADA_KEY) == copy_id
    await _say(two, MAX, "said to both")
    await _act(two, "remove", ADA_KEY)
    await _say(two, MAX, "said after ada left")
    await _drain(two)
    ada = _said(await _page(two, "home", ADA, copy_id))
    bo = _said(await _page(two, "home", BO, copy_id))
    assert "said after ada left" in bo                                # the home keeps receiving the room, for bo
    assert "said to both" in ada and ada[-1] == "room.remove" and "said after ada left" not in ada
    assert await _found(two, ADA, "said", conv_id=copy_id, registry="home") == ["said to both"]


async def test_on_a_copy_a_declined_request_reads_only_its_decline(two):
    copy_id = await _home_member(two, BO, BO_KEY)
    r = await _call(two, "home", ADA, "POST", "/api/v1/chat/rooms/join", json={"address": f"room:{two.room}@{HOST}"})
    assert r.status_code == 200 and r.json()["state"] == "pending", r.text
    await _say(two, MAX, "said while ada waits")
    await _act(two, "decline", ADA_KEY)
    await _say(two, MAX, "said after the decline")
    await _drain(two)
    assert _said(await _page(two, "home", ADA, copy_id)) == ["room.decline"]
    assert "said after the decline" in _said(await _page(two, "home", BO, copy_id))


async def test_on_a_copy_a_member_that_leaves_reads_up_to_its_leaving(two):
    copy_id = await _home_member(two, BO, BO_KEY)
    await _home_member(two, ADA, ADA_KEY)
    await _say(two, MAX, "said before ada leaves")
    await _drain(two)
    r = await _call(two, "home", ADA, "POST", f"/api/v1/chat/conversations/{copy_id}/leave")
    assert r.status_code == 200 and r.json()["my_state"] == "left", r.text
    await _say(two, MAX, "said after ada left")
    await _drain(two)
    ada = _said(await _page(two, "home", ADA, copy_id))
    assert ada[-1] == "said before ada leaves" and "said after ada left" not in ada


async def test_on_a_copy_the_hosts_own_members_still_follow_the_hosts_word(two):
    """A control for the copy's seats: the host's members on the copy (remote seats there) follow each delivery, a removal
    included, as before."""
    copy_id = await _home_member(two, BO, BO_KEY)
    await _say(two, MAX, "max is here")
    await _drain(two)
    assert (await _seat(two.home, copy_id, remote_key=f"max@{HOST}")).state == "active"
    await _act(two, "remove", "dev:3")
    await _drain(two)
    assert (await _seat(two.home, copy_id, remote_key=f"max@{HOST}")).state == "left"


# ── migration 0246, down and up on a real database ───────────────────────────────────────────────────────────────────
async def test_migration_0246_down_and_up_and_its_backfill():
    import importlib.util
    import pathlib
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    from sqlalchemy import inspect
    path = next((pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions").glob("0246_*.py"))
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    assert mig.down_revision == "0245_room_logo"
    base = create_async_engine(URL)
    async with base.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS mig CASCADE"))
        await conn.execute(text("CREATE SCHEMA mig"))
    await base.dispose()
    eng = create_async_engine(URL, connect_args={"server_settings": {"search_path": "mig"}})

    async def run(fn):
        async with eng.begin() as conn:
            def go(sync_conn):
                with Operations.context(MigrationContext.configure(sync_conn)):
                    getattr(mig, fn)()
            await conn.run_sync(go)

    async def cols():
        async with eng.connect() as conn:
            return await conn.run_sync(lambda c: {x["name"] for x in inspect(c).get_columns("conversation_participants")})
    try:
        async with eng.begin() as conn:
            await conn.run_sync(models.Base.metadata.create_all)
        assert {"stopped_seq", "stopped_waiting"} <= await cols()
        await run("downgrade")
        assert not ({"stopped_seq", "stopped_waiting"} & await cols())
        async with eng.begin() as conn:                                # a room and a direct message with seats before 0246
            await conn.execute(text(
                "INSERT INTO conversations (id, kind, title, created_by_ptype, created_by_id, last_seq) VALUES "
                "('r1', 'room', 'a room', 'developer', '1', 7), ('d1', 'dm', NULL, 'developer', '1', 4)"))
            await conn.execute(text(
                "INSERT INTO conversation_participants (id, conversation_id, ptype, remote_key, role, state) VALUES "
                "('p1', 'r1', 'remote', 'a@https://x.example', 'member', 'left'), "
                "('p2', 'r1', 'remote', 'b@https://x.example', 'member', 'active'), "
                "('p3', 'd1', 'remote', 'c@https://x.example', 'member', 'left')"))
        await run("upgrade")
        assert {"stopped_seq", "stopped_waiting"} <= await cols()
        async with eng.connect() as conn:
            got = {r[0]: (r[1], r[2]) for r in (await conn.execute(text(
                "SELECT id, stopped_seq, stopped_waiting FROM conversation_participants ORDER BY id"))).all()}
        # a room's seat that had already left reads up to the room's last line at the migration; nothing else is touched
        assert got == {"p1": (7, False), "p2": (None, False), "p3": (None, False)}
    finally:
        async with eng.begin() as conn:
            await conn.execute(text("DROP SCHEMA IF EXISTS mig CASCADE"))
        await eng.dispose()
