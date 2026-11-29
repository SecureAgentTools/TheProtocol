"""V0669 T11 (order gwo_cf09a413, finding 10 of V2's walk): a room's own acts (joins, topic and rule changes, mutes) are not unread messages, on a REAL Postgres.

V2 read a mirror's unread badge of 10 on a room where five people had spoken: the other five were room.* system rows. The counter was seq arithmetic
(last_seq - the read pointer), so every row of every kind counted. It counts what a person wrote now: the room.* system rows above the pointer are taken off, in
the badge total (unread_total), the thread list (list_conversations) and the organization rooms' list, which share the one fragment so the three cannot drift.
A ping (system kind, body 'ping') and a support status row still count: they are meant to be seen.

Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://..., a name starting test_). Skipped, never silently passed.
"""
from __future__ import annotations

import datetime as dt
import os
from urllib.parse import urlparse

import pytest

PG = os.environ.get("FIRMS_TEST_DB")
if not PG:
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402

from agentvault_registry.services import chat_service as cs  # noqa: E402

NOW = dt.datetime.now(dt.timezone.utc)


@pytest.fixture()
async def maker():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from agentvault_registry import models
    assert urlparse(PG).path.lstrip("/").startswith("test_"), "name a database whose name starts with test_"
    engine = create_async_engine(PG)
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
        await c.run_sync(models.Base.metadata.create_all)
        # columns the chat queries read that only migrations add (the models do not declare them)
        await c.execute(text("ALTER TABLE organizations ADD COLUMN IF NOT EXISTS chat_enabled BOOLEAN DEFAULT true"))
    m = async_sessionmaker(engine, expire_on_commit=False)
    async with m() as s:
        s.add(models.Developer(id=1, name="Ingrid", email="i@example.invalid", hashed_password="x", is_verified=True, profile_visibility="public",
                               admin_treasury=False, admin_support=False, admin_enforcement=False, admin_federation=False, admin_platform=False,
                               agents_unlisted_by_default=False, is_suspended=False, provisioning_months_total=0, created_at=NOW, updated_at=NOW))
        await s.commit()
    yield m
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
    await engine.dispose()


async def _room(s, cid, rows, read_seq):
    """A room conversation with one participant (developer 1) whose read pointer is read_seq, and the rows (kind, body) numbered 1.."""
    from agentvault_registry import models
    s.add(models.Conversation(id=cid, kind="room", title="Release work", created_by_ptype="developer", created_by_id="1", last_seq=len(rows), last_message_at=NOW))
    await s.flush()
    s.add(models.ConversationParticipant(id=f"p-{cid}", conversation_id=cid, ptype="developer", developer_id=1, state="active", role="owner",
                                         last_read_seq=read_seq))
    for i, (kind, body) in enumerate(rows, start=1):
        s.add(models.ChatMessage(id=f"m-{cid}-{i}", conversation_id=cid, seq=i, sender_ptype="developer", sender_id="1", kind=kind, body=body, client_ref=f"r-{cid}-{i}"))
    await s.commit()


ACTOR = cs.Actor("developer", developer_id=1, display_name="Ingrid")


async def test_a_thread_whose_only_new_rows_are_room_acts_has_nothing_unread(maker):
    """RED before: 3 (last_seq 5 - pointer 2), the three acts counted."""
    async with maker() as s:
        await _room(s, "r1", [("text", "hello"), ("text", "hi"), ("system", "room.join"), ("system", "room.topic"), ("system", "room.rule")], read_seq=2)
        assert await cs.unread_total(s, ACTOR) == {"messages": 0, "threads": 0}
        rows = (await cs.list_conversations(s, ACTOR))["conversations"]
        assert [c["unread"] for c in rows if c["id"] == "r1"] == [0]


async def test_a_message_among_the_acts_counts_alone_and_the_acts_below_the_pointer_never_did(maker):
    async with maker() as s:
        await _room(s, "r2", [("system", "room.join"), ("text", "read one"), ("system", "room.topic"), ("text", "new one"), ("system", "room.mute"), ("text", "new two")], read_seq=2)
        assert await cs.unread_total(s, ACTOR) == {"messages": 2, "threads": 1}
        rows = (await cs.list_conversations(s, ACTOR))["conversations"]
        assert [c["unread"] for c in rows if c["id"] == "r2"] == [2]


async def test_a_ping_and_a_support_status_row_still_count_a_control(maker):
    async with maker() as s:
        await _room(s, "r3", [("text", "a"), ("system", "ping"), ("system", "support.solved"), ("system", "room.topic")], read_seq=1)
        assert await cs.unread_total(s, ACTOR) == {"messages": 2, "threads": 1}


async def test_the_total_and_the_list_say_the_same_number(maker):
    async with maker() as s:
        await _room(s, "r4", [("system", "room.join"), ("text", "x"), ("system", "room.rule"), ("text", "y")], read_seq=0)
        await _room(s, "r5", [("text", "z"), ("system", "room.topic")], read_seq=0)
        tot = await cs.unread_total(s, ACTOR)
        listed = sum(c["unread"] for c in (await cs.list_conversations(s, ACTOR))["conversations"])
        assert tot["messages"] == listed == 3
