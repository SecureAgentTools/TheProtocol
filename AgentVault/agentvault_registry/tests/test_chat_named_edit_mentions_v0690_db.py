"""V0690: a name added by an edit is one item of the bell's Mentions group, and it is the edited line, on a REAL Postgres.

89-CL's edit calls the newly named with a line of the room's own ("room.named"), and the edited line keeps the new names too. The group showed that
line's text ("room.named") with no sender, and while the edited line was unread as well it showed the same edit twice. Wanted: one item per edit,
with the edited line's text, author, id and number, counted once, whether or not the edited line was read before. On a copy, whose ids are its own,
the edited line is found by the host's number for it.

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

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import chat_mentions as cm  # noqa: E402
from agentvault_registry.services import chat_service as cs  # noqa: E402

NOW = dt.datetime.now(dt.timezone.utc)
HOST = "https://host.example:8443"
BO = cs.Actor("developer", developer_id=2, display_name="Bo")
BO_ENTRY = {"key": BO.key, "ptype": "developer", "developer_id": 2, "agent_did": None, "aliases": [("name", "Bo")]}


@pytest.fixture()
async def maker(monkeypatch):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    assert urlparse(PG).path.lstrip("/").startswith("test_"), "name a database whose name starts with test_"
    engine = create_async_engine(PG)
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
        await c.run_sync(models.Base.metadata.create_all)
        await c.execute(text("ALTER TABLE organizations ADD COLUMN IF NOT EXISTS chat_enabled BOOLEAN DEFAULT true"))
    m = async_sessionmaker(engine, expire_on_commit=False)
    async with m() as s:
        for did, name in ((1, "Ingrid"), (2, "Bo")):
            s.add(models.Developer(id=did, name=name, email=f"{name}@example.invalid", hashed_password="x", is_verified=True,
                                   profile_visibility="public", admin_treasury=False, admin_support=False, admin_enforcement=False,
                                   admin_federation=False, admin_platform=False, agents_unlisted_by_default=False, is_suspended=False,
                                   provisioning_months_total=0, created_at=NOW, updated_at=NOW))
        await s.commit()

    async def _roster(db, conversation_id, **k):
        return [BO_ENTRY]
    monkeypatch.setattr(cm, "mention_roster", _roster)
    monkeypatch.setattr(cs, "deliver", lambda *a, **k: None)
    yield m
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
    await engine.dispose()


async def _room(s, *, read_seq, last_seq=1, host=None):
    s.add(models.Conversation(id="r1", kind="room", title="Release work", created_by_ptype="developer", created_by_id="1", last_seq=last_seq,
                              last_message_at=NOW, host_registry=host, remote_ref="far-1" if host else None))
    await s.flush()
    for pid, dev, mark in (("p1", 1, last_seq), ("p2", 2, read_seq)):
        s.add(models.ConversationParticipant(id=pid, conversation_id="r1", ptype="developer", developer_id=dev, state="active",
                                             role="owner" if dev == 1 else "member", last_read_seq=mark))


def _line(mid, seq, body, *, mentions=None, **more):
    return models.ChatMessage(id=mid, conversation_id="r1", seq=seq, sender_ptype="developer", sender_id="1", kind="text", body=body,
                              mentions=mentions, client_ref=f"ref-{mid}", created_at=NOW - dt.timedelta(hours=1), **more)


async def _edit_names_bo(maker):
    """The edited line and the room's line that calls who the edit named, made by the two functions the edit uses."""
    async with maker() as s:
        line = await s.get(models.ChatMessage, "e1")
        conv = await s.get(models.Conversation, "r1")
        called = await cm.newly_named(s, conv, line, "@Bo look again", "dev:1")
        assert [m["key"] for m in called] == [BO.key]
        line.body = "@Bo look again"
        await s.commit()
        await cm.say_named(s, conv, line, called, "dev:1", "Ingrid", 1)


async def _bell(maker):
    async with maker() as s:
        return await cs.unread_mention_items(s, BO)


@pytest.mark.parametrize("read_seq", [1, 0], ids=["the edited line was read", "the edited line is unread"])
async def test_the_edit_is_one_item_and_it_is_the_edited_line(maker, read_seq):
    async with maker() as s:
        await _room(s, read_seq=read_seq)
        s.add(_line("e1", 1, "look"))
        await s.commit()
    await _edit_names_bo(maker)
    got = await _bell(maker)
    assert got["total"] == 1, got
    (item,) = got["mentions"]
    assert (item["id"], item["seq"], item["sender"], item["preview"]) == ("e1", 1, "Ingrid", "@Bo look again"), item
    assert item["read_to"] == 2, item                  # the call's own number: "Mark all read" moves the mark past it
    async with maker() as s:
        await s.execute(text("UPDATE conversation_participants SET last_read_seq = :n WHERE id = 'p2'"), {"n": item["read_to"]})
        await s.commit()
    assert await _bell(maker) == {"mentions": [], "total": 0, "available": True}


async def test_an_edited_line_that_was_taken_back_calls_nobody(maker):
    async with maker() as s:
        await _room(s, read_seq=1)
        s.add(_line("e1", 1, "look"))
        await s.commit()
    await _edit_names_bo(maker)
    async with maker() as s:
        (await s.get(models.ChatMessage, "e1")).deleted_at = NOW
        await s.commit()
    assert await _bell(maker) == {"mentions": [], "total": 0, "available": True}


def _call(seq, number, message_id="the-hosts-own-id"):
    """The calling line as a copy stores it: ids of its own, the host's id and number for the edited line in its card."""
    return models.ChatMessage(id="c-call", conversation_id="r1", seq=seq, sender_ptype="system", sender_id="room-named", kind="system",
                              body="room.named", client_ref="named-x-1", origin_registry=HOST, remote_seq=number + 1, created_at=NOW,
                              card={"by_name": "Ingrid", "action": "named", "target_name": "Bo", "message_id": message_id,
                                    "message_seq": number}, mentions=[{"key": BO.key}])


async def test_on_a_copy_the_edited_line_is_found_by_the_hosts_number(maker):
    async with maker() as s:
        await _room(s, read_seq=1, last_seq=2, host=HOST)
        s.add(_line("copy-e", 1, "@Bo look again", origin_registry=HOST, remote_seq=7))   # a copy keeps no new names on the line
        s.add(_call(2, 7))
        await s.commit()
    got = await _bell(maker)
    assert got["total"] == 1, got
    (item,) = got["mentions"]
    assert (item["id"], item["seq"], item["preview"]) == ("copy-e", 1, "@Bo look again"), item


async def test_a_copy_without_the_edited_line_says_who_and_never_the_lines_own_word(maker):
    async with maker() as s:
        await _room(s, read_seq=0, last_seq=1, host=HOST)
        s.add(_call(1, 7))
        await s.commit()
    got = await _bell(maker)
    (item,) = got["mentions"]
    assert (item["id"], item["sender"], item["preview"]) == ("c-call", "Ingrid", ""), item


async def test_a_number_that_is_none_breaks_nothing(maker):
    async with maker() as s:
        await _room(s, read_seq=0, last_seq=1, host=HOST)
        line = _call(1, 7)
        line.card = {**line.card, "message_seq": "seven"}
        s.add(line)
        await s.commit()
    got = await _bell(maker)
    assert got["total"] == 1 and got["available"], got
