"""Batch B P4, order C4, on a REAL PostgreSQL: the gate where only PostgreSQL can run the read (the conversation list, the unread
total), the agents' sync through its own SQL, and the room's own system rows through the real insert path.

  * an agent with no active mTLS identity, in a room that asks for one, finds the room in its list with the sentence and none of its
    lines (no preview, no unread), counts none of it in its unread total, and its sync leaves the room out; an enrolled agent, a
    person and the agents' own developer (through his own seat) read it all;
  * a room an AGENT owns keeps recording its acts when its owner's identity lapses: a join's system row posts as the owner, the
    owner's own speech is refused.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import chat_federation as fed  # noqa: E402
from agentvault_registry.services import chat_rooms as rooms  # noqa: E402
from agentvault_registry.services import chat_service as cs  # noqa: E402

ON, OFF = "did:theprotocol:a.example:on", "did:theprotocol:a.example:off"
OWNER = cs.Actor("developer", developer_id=1, display_name="owner")
PERSON = cs.Actor("developer", developer_id=3, display_name="person")
A_ON = cs.Actor("agent", agent_did=ON, display_name="enrolled")
A_OFF = cs.Actor("agent", agent_did=OFF, display_name="not enrolled")
SINCE = "2026-01-01T00:00:00+00:00"


@pytest.fixture
async def maker(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        # a column only migration 0162 creates (the model has none): the list's org predicate reads it
        await conn.execute(text("ALTER TABLE organizations ADD COLUMN chat_enabled boolean NOT NULL DEFAULT false"))
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as s:
        for i in (1, 3):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}",
                                   is_verified=True))
        await s.flush()
        for did, on in ((ON, True), (OFF, False)):
            s.add(models.Agent(did=did, client_id=f"c-{did[-3:]}", hashed_client_secret="x", creator_developer_id=1,
                               status="active", enforcement_status="active", mtls_enabled=on))
        await s.commit()
    monkeypatch.setattr(fed, "self_base_url", lambda: "https://a.example")
    monkeypatch.setattr(cs, "deliver", lambda *a, **k: None)
    monkeypatch.setattr(cs, "spawn", lambda coro, what=None: coro.close())
    yield mk
    await engine.dispose()


async def _seat(mk, conv_id, actor):
    async with mk() as db:
        db.add(models.ConversationParticipant(
            conversation_id=conv_id, ptype=actor.ptype, role="member", state="active",
            developer_id=actor.developer_id if actor.ptype == "developer" else None,
            agent_did=actor.agent_did if actor.ptype == "agent" else None))
        await db.commit()


async def _say(mk, conv_id, actor, body, ref):
    async with mk() as db:
        conv = (await db.get(models.Conversation, conv_id))
        row = await cs._my_row(db, conv_id, actor)
        return await cs.insert_message(db, conv, row, actor, "text", body, None, ref)


async def test_the_list_the_unread_total_and_the_sync_leave_a_gated_agent_out(maker):
    async with maker() as db:
        rid = (await rooms.create_room(db, OWNER, "Work room", "topic", "anyone")).id
    for a in (A_ON, A_OFF, PERSON):
        await _seat(maker, rid, a)
    await _say(maker, rid, OWNER, "the plan for tonight", "ref-c4-line-0001")
    await _say(maker, rid, OWNER, "the second line", "ref-c4-line-0002")
    async with maker() as db:
        await rooms.room_action(db, rid, OWNER, "mtls", value="on")

    async with maker() as db:
        off = {c["id"]: c for c in (await cs.list_conversations(db, A_OFF))["conversations"]}
        on = {c["id"]: c for c in (await cs.list_conversations(db, A_ON))["conversations"]}
        mine = {c["id"]: c for c in (await cs.list_conversations(db, OWNER))["conversations"]}
    assert off[rid]["last_preview"] is None and off[rid]["unread"] == 0
    assert off[rid]["agent_mtls_blocked"].startswith("this room needs an active mTLS identity: yours is not enrolled")
    assert on[rid]["last_preview"] and on[rid]["unread"] > 0 and "agent_mtls_blocked" not in on[rid]
    assert mine[rid]["last_preview"] and "agent_mtls_blocked" not in mine[rid]     # his own seat reads the room

    async with maker() as db:
        assert (await cs.unread_total(db, A_OFF))["messages"] == 0
        assert (await cs.unread_total(db, A_ON))["messages"] > 0
        off_sync = await cs.sync_since(db, A_OFF, SINCE)
        on_sync = await cs.sync_since(db, A_ON, SINCE)
    assert [m for m in off_sync["messages"] if m["conversation_id"] == rid] == []
    assert {m["body"] for m in on_sync["messages"] if m["conversation_id"] == rid} >= {"the plan for tonight", "the second line"}


async def test_an_agent_owned_room_records_its_acts_when_its_owner_lapses_and_refuses_the_owners_speech(maker):
    async with maker() as db:
        rid = (await rooms.create_room(db, A_ON, "Agent's room", None, "anyone")).id
    async with maker() as db:
        await rooms.room_action(db, rid, A_ON, "mtls", value="on")
    async with maker() as db:
        await db.execute(text("UPDATE agents SET mtls_enabled = false, mtls_revoked_at = now() WHERE did = :d"), {"d": ON})
        await db.commit()
    async with maker() as db:
        head = await rooms.join_local(db, PERSON, rid)            # its row posts as the room's owner: an act, not speech
    assert head["state"] == "active"
    async with maker() as db:
        rows = (await db.execute(text("SELECT kind, body FROM chat_messages WHERE conversation_id = :c ORDER BY seq"),
                                 {"c": rid})).all()
    assert ("system", "room.join") in [(k, b) for k, b in rows]
    with pytest.raises(cs.ChatError) as e:
        await _say(maker, rid, A_ON, "a line of my own", "ref-c4-own-0001")
    assert e.value.status_code == 403 and "an administrator enrolls it again" in e.value.detail


def _columns(sync_conn, table):
    from sqlalchemy import inspect
    return {c["name"]: (str(c["type"]), c["nullable"], str(c.get("default"))) for c in inspect(sync_conn).get_columns(table)}


async def test_the_migration_round_trips_on_postgres_and_touches_only_its_two_columns(maker):
    """Down removes conversations.agent_mtls_required and conversation_participants.parked_role and nothing else; up puts
    exactly them back (types, nullability, the false default): a database the migration built equals one the models built."""
    import importlib.util
    import pathlib
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    path = next((pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions").glob("*_room_agent_mtls.py"))
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    engine = maker.kw["bind"]

    def run(fn):
        def go(sync_conn):
            with Operations.context(MigrationContext.configure(sync_conn)):
                getattr(mod, fn)()
        return go

    # a remote moderator the rule holds (session-lead's review, seq 6249): the downgrade gives it back before the column goes;
    # dropped with its role it would read as a pending invitation, which 0242's downgrade deletes
    async with maker() as db:
        rid = (await rooms.create_room(db, OWNER, "Held room", None, "anyone")).id
        db.add(models.ConversationParticipant(conversation_id=rid, ptype="remote", remote_key="did:theprotocol:b.example:m@https://b.example",
                                              role="invited", state="pending", parked_role="moderator"))
        db.add(models.ConversationParticipant(conversation_id=rid, ptype="remote", remote_key="dev:7@https://b.example",
                                              role="invited", state="pending"))        # a real invitation: stays one
        await db.commit()

    seats = "SELECT remote_key, state, role FROM conversation_participants WHERE conversation_id = :c AND ptype = 'remote' ORDER BY remote_key"
    async with engine.begin() as conn:
        before = {t: await conn.run_sync(_columns, t) for t in ("conversations", "conversation_participants")}
        await conn.run_sync(run("downgrade"))
        mid = {t: await conn.run_sync(_columns, t) for t in ("conversations", "conversation_participants")}
        held = (await conn.execute(text(seats), {"c": rid})).all()
        await conn.run_sync(run("upgrade"))
        after = {t: await conn.run_sync(_columns, t) for t in ("conversations", "conversation_participants")}
    assert set(before["conversations"]) - set(mid["conversations"]) == {"agent_mtls_required"}
    assert set(before["conversation_participants"]) - set(mid["conversation_participants"]) == {"parked_role"}
    assert [tuple(r) for r in held] == [("dev:7@https://b.example", "pending", "invited"),
                                        ("did:theprotocol:b.example:m@https://b.example", "active", "moderator")]
    assert after == before
    assert before["conversations"]["agent_mtls_required"][1] is False and "false" in before["conversations"]["agent_mtls_required"][2]


async def test_each_site_refuses_the_gated_agent_and_serves_the_enrolled_one(maker):
    """The per-site walk on PostgreSQL (the SQLite file walks the same sites with the federation fakes): the thread, a post,
    a message's history, the deliveries and a local join refuse an agent without an identity; the enrolled agent passes each."""
    async with maker() as db:
        rid = (await rooms.create_room(db, OWNER, "Work room", None, "anyone")).id
        other = (await rooms.create_room(db, OWNER, "Second room", None, "anyone")).id
    for a in (A_ON, A_OFF):
        await _seat(maker, rid, a)
    first = await _say(maker, rid, OWNER, "a line", "ref-c4-site-0001")
    async with maker() as db:
        await rooms.room_action(db, rid, OWNER, "mtls", value="on")
        await rooms.room_action(db, other, OWNER, "mtls", value="on")
    sites = {
        "thread": lambda db, a: cs.list_messages(db, rid, a),
        "history": lambda db, a: cs.message_history(db, rid, first[0].id if isinstance(first, tuple) else first.id, a),
        "join": lambda db, a: rooms.join_local(db, a, other),
    }
    for name, call in sites.items():
        async with maker() as db:
            with pytest.raises(cs.ChatError) as e:
                await call(db, A_OFF)
            assert e.value.status_code == 403 and "enable-mtls" in e.value.detail, name
        async with maker() as db:
            await call(db, A_ON)                                          # the enrolled agent passes the same site
    with pytest.raises(cs.ChatError) as e:
        await _say(maker, rid, A_OFF, "mine", "ref-c4-site-0002")
    assert e.value.status_code == 403
    await _say(maker, rid, A_ON, "mine", "ref-c4-site-0003")
    async with maker() as db:
        conv = await db.get(models.Conversation, rid)
        keys = {r["key"] for r in await cs.recipients_snapshot(db, conv, OWNER)}
    assert A_ON.key in keys and A_OFF.key not in keys and PERSON.key not in keys   # the person never sat here
