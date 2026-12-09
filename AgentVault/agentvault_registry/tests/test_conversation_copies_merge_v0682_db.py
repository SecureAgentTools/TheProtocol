"""V0682 82-DP: migration 0308 merges the copies a registry already holds of one thread, then makes (host_registry,
remote_ref) unique.

Before 82-DP a resident's join and the host's first delivery could each make a copy of one room (the sandbox holds such a
pair from 2026-11-14: the join's copy with the joiner's seat and no message, the delivery's with every message). The key
cannot be added over them, and a registry that holds some must still boot, so 0308 first merges each such thread into the
copy with the most messages: messages, seats and every row that references a copy (every foreign key to conversations.id)
move to it, a row that repeats one it holds does not, and the emptied copy is deleted.

Seeded here on a REAL Postgres, with the key dropped (the migration's downgrade) so the copies can exist: a room held in two
copies with its messages, members and side rows split between them (one host line delivered to both), the sandbox's shape
(an empty copy beside the one the deliveries filled, the joiner since removed), a thread held once and a room hosted here.
RED before 82-DP: there is no migration 0308.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import logging
import os
import pathlib
import uuid
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

MIGRATION = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0308_conversation_copy_unique.py"
A = "https://a.example"
OWNER, SEVEN, NINE = f"dev:1@{A}", f"dev:7@{A}", f"dev:9@{A}"
T0 = dt.datetime(2026, 11, 14, 3, 34, tzinfo=dt.timezone.utc)


def _migration():
    spec = importlib.util.spec_from_file_location("m0308", MIGRATION)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run(sync_conn, fn):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    with Operations.context(MigrationContext.configure(sync_conn)):
        fn()


def _at(seconds):
    return T0 + dt.timedelta(seconds=seconds)


def _copy(m, ref, created, last_seq, last_at=None, preview=None, host=A, kind="room"):
    return m.Conversation(id=str(uuid.uuid4()), kind=kind, title=f"copy of {ref}", created_by_ptype="remote", created_by_id=OWNER,
                          host_registry=host, remote_ref=ref, last_seq=last_seq, last_message_at=last_at, last_preview=preview,
                          created_at=created)


def _line(m, conv, seq, remote_seq, body, at, kind="text"):
    return m.ChatMessage(id=str(uuid.uuid4()), conversation_id=conv.id, seq=seq, sender_ptype="remote", sender_id=OWNER,
                         kind=kind, body=body, client_ref=f"ref-{remote_seq}-0123456789", remote_seq=remote_seq,
                         origin_registry=A, created_at=at)


def _seat(m, conv, **kw):
    return m.ConversationParticipant(id=str(uuid.uuid4()), conversation_id=conv.id, role=kw.pop("role", "member"), **kw)


class _Lines(logging.Handler):
    """The migration's own log lines (the app's logging setup does not pass them to pytest's handler)."""

    def __init__(self):
        super().__init__(logging.INFO)
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


@pytest.fixture
async def world():
    from agentvault_registry import models as m
    mig = _migration()
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(m.Base.metadata.create_all)
        await conn.run_sync(_run, mig.downgrade)          # the key off, as on a registry before 0308
    maker = async_sessionmaker(engine, expire_on_commit=False)
    w = SimpleNamespace(engine=engine, maker=maker, mig=mig, m=m)
    async with maker() as s:
        s.add(m.Developer(id=5, name="ada", email="ada@example.org", hashed_password="x"))
        # ── room-1, held twice: the copy with more lines (d) and an older one with fewer (j), one host line in both ──
        d = _copy(m, "room-1", _at(1), 4, _at(300), "five")
        j = _copy(m, "room-1", _at(0), 3, _at(360), "six")
        s.add_all([d, j])
        await s.flush()
        d_lines = [_line(m, d, 1, 1, "one", _at(10)), _line(m, d, 2, 2, "two", _at(20)), _line(m, d, 3, 3, "three", _at(30)),
                   _line(m, d, 4, 5, "five", _at(300))]
        j_four, j_two, j_six = (_line(m, j, 1, 4, "four", _at(40)), _line(m, j, 2, 2, "two", _at(21)),
                                _line(m, j, 3, 6, "six", _at(360)))
        s.add_all(d_lines + [j_four, j_two, j_six])
        s.add_all([
            _seat(m, d, ptype="developer", developer_id=5, state="active", last_read_seq=4),
            _seat(m, d, ptype="remote", remote_key=OWNER, state="active"),
            _seat(m, d, ptype="remote", remote_key=SEVEN, state="active"),
            _seat(m, j, ptype="developer", developer_id=5, state="active", last_read_seq=3),
            _seat(m, j, ptype="remote", remote_key=NINE, state="active", last_read_seq=3, hidden_before_seq=1),
        ])
        await s.flush()
        s.add_all([
            m.ChatPin(conversation_id=j.id, message_id=j_four.id, pinned_by_ptype="remote", pinned_by_id=OWNER),
            m.ChatReaction(conversation_id=j.id, message_id=j_six.id, word="ack", actor_ptype="remote", actor_id=SEVEN),
            m.ChatReaction(conversation_id=j.id, message_id=j_two.id, word="ack", actor_ptype="remote", actor_id=NINE),
            m.ChatRoomRole(conversation_id=d.id, role="moderator", member_key=f"rem:{SEVEN}", position=1),
            m.ChatRoomRole(conversation_id=j.id, role="moderator", member_key=f"rem:{SEVEN}", position=1),
            m.ChatRoomRole(conversation_id=j.id, role="moderator", member_key=f"rem:{NINE}", position=2),
            m.ChatRoomLogo(conversation_id=d.id, content_type="image/png", data=b"d", sha256="d" * 64, size=1),
            m.ChatRoomLogo(conversation_id=j.id, content_type="image/png", data=b"j", sha256="j" * 64, size=1),
        ])
        await s.flush()
        order_id = "gwo_" + uuid.uuid4().hex[:24]
        s.add(m.GuildWorkOrder(id=order_id, poster_did="did:theprotocol:a.example:poster", title="an order announced in the room",
                               bounty=10, currency="ECU", announce_conversation_id=j.id))
        # ── room-2, the sandbox's 2026-11-14 shape: the join's copy (empty, the joiner active) and the deliveries' copy
        # (every line, the joiner since removed at the last one) ──
        e = _copy(m, "room-2", _at(0), 0)
        f = _copy(m, "room-2", _at(1), 2, _at(50), "removed")
        s.add_all([e, f])
        await s.flush()
        s.add_all([_line(m, f, 1, 1, "joined", _at(1), kind="system"), _line(m, f, 2, 2, "removed", _at(50), kind="system"),
                   _seat(m, e, ptype="developer", developer_id=5, state="active"),
                   _seat(m, f, ptype="developer", developer_id=5, state="left", stopped_seq=2),
                   _seat(m, f, ptype="remote", remote_key=OWNER, state="active")])
        # ── a thread held once, and a room hosted here: neither is touched ──
        once = _copy(m, "room-3", _at(0), 1, _at(5), "only")
        local = m.Conversation(id=str(uuid.uuid4()), kind="room", title="hosted here", created_by_ptype="developer",
                               created_by_id="5", last_seq=0)
        s.add_all([once, local])
        await s.flush()
        s.add_all([_line(m, once, 1, 1, "only", _at(5)),
                   _seat(m, once, ptype="developer", developer_id=5, state="active", last_read_seq=1),
                   _seat(m, local, ptype="developer", developer_id=5, state="active", role="owner")])
        await s.commit()
    w.ids = SimpleNamespace(d=d.id, j=j.id, e=e.id, f=f.id, once=once.id, local=local.id, order=order_id,
                            d_lines=[x.id for x in d_lines], j_four=j_four.id, j_two=j_two.id, j_six=j_six.id)
    lines, level = _Lines(), mig.log.level
    mig.log.addHandler(lines)
    mig.log.setLevel(logging.INFO)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(_run, mig.upgrade)
    finally:
        mig.log.removeHandler(lines)
        mig.log.setLevel(level)
    w.log = "\n".join(lines.lines)
    yield w
    await engine.dispose()


async def _rows(w, sql, **params):
    async with w.engine.connect() as c:
        return (await c.execute(text(sql), params)).all()


async def _bodies(w, conv_id):
    from agentvault_registry.services import chat_service as cs
    async with w.maker() as s:
        page = await cs.list_messages(s, conv_id, cs.Actor("developer", developer_id=5, display_name="ada"), limit=50)
    return [x.get("body") for x in page.get("messages") or []]


async def test_each_thread_keeps_one_copy_the_one_with_the_most_lines(world):
    w, i = world, world.ids
    copies = await _rows(w, "SELECT remote_ref, id FROM conversations WHERE remote_ref IS NOT NULL ORDER BY remote_ref")
    assert copies == [("room-1", i.d), ("room-2", i.f), ("room-3", i.once)], copies
    assert await _rows(w, "SELECT id FROM conversations WHERE remote_ref IS NULL") == [(i.local,)], "a room hosted here is not touched"
    assert "merged 2 thread(s)" in w.log and "2 copies deleted" in w.log, w.log


async def test_the_reader_reads_every_line_of_the_thread_once_in_the_kept_copy(world):
    w, i = world, world.ids
    assert await _bodies(w, i.d) == ["one", "two", "three", "five", "four", "six"], \
        "every host line once: the kept copy's own first, then the other copy's in their host's order (its 'two' was in both)"
    lines = await _rows(w, "SELECT id, seq, remote_seq FROM chat_messages WHERE conversation_id = :c ORDER BY seq", c=i.d)
    assert [x[0] for x in lines[:4]] == i.d_lines and [x[1] for x in lines[:4]] == [1, 2, 3, 4], \
        "the kept copy's own lines keep their numbers, so no reader's place in it moves"
    assert [(x[0], x[1], x[2]) for x in lines[4:]] == [(i.j_four, 5, 4), (i.j_six, 6, 6)], "the moved lines follow, in host order"
    assert await _rows(w, "SELECT last_seq, last_preview FROM conversations WHERE id = :c", c=i.d) == [(6, "six")]
    assert await _rows(w, "SELECT 1 FROM chat_messages WHERE id = :m", m=i.j_two) == [], "the repeated host line is not moved"


async def test_the_sandbox_shape_the_removed_joiner_reads_the_room_whole_to_its_removal(world):
    w, i = world, world.ids
    assert await _bodies(w, i.f) == ["joined", "removed"], "the room reads whole through the copy the deliveries filled"
    seats = await _rows(w, "SELECT state, stopped_seq FROM conversation_participants WHERE conversation_id = :c AND developer_id = 5", c=i.f)
    assert seats == [("left", 2)], "the kept copy's seat stands (the host removed the joiner); the empty copy's stale one is gone"
    assert await _rows(w, "SELECT 1 FROM conversation_participants WHERE conversation_id = :c", c=i.e) == []


async def test_seats_move_once_each_with_their_places_carried(world):
    w, i = world, world.ids
    seats = await _rows(w, "SELECT ptype, developer_id, remote_key, last_read_seq, hidden_before_seq FROM conversation_participants "
                           "WHERE conversation_id = :c ORDER BY ptype, remote_key", c=i.d)
    assert seats == [("developer", 5, None, 4, None), ("remote", None, OWNER, 0, None), ("remote", None, SEVEN, 0, None),
                     ("remote", None, NINE, 6, 5)], seats
    # dev 5 sat in both: the kept copy's seat stands. dev:9 sat only in the other: it moves, its places carried to the moved
    # lines' numbers (read up to its old 3 = 'six', now 6; hidden before its old 1 = 'four', now 5)


async def test_every_row_that_referenced_the_other_copy_now_references_the_kept_one(world):
    w, i = world, world.ids
    assert await _rows(w, "SELECT conversation_id, message_id FROM chat_pins") == [(i.d, i.j_four)]
    assert await _rows(w, "SELECT conversation_id, message_id FROM chat_reactions") == [(i.d, i.j_six)], \
        "the reaction on the moved line moves; the one on the repeated line went with it"
    roles = await _rows(w, "SELECT conversation_id, member_key FROM chat_room_roles ORDER BY member_key")
    assert roles == [(i.d, f"rem:{SEVEN}"), (i.d, f"rem:{NINE}")], "a role held in both is held once; the other moves"
    assert await _rows(w, "SELECT conversation_id, data FROM chat_room_logos") == [(i.d, b"d")], "the kept copy's logo stands"
    assert await _rows(w, "SELECT announce_conversation_id FROM guild_work_orders WHERE id = :o", o=i.order) == [(i.d,)], \
        "a reference that would have been cleared with the deleted copy names the kept one"


async def test_the_untouched_threads_are_as_they_were(world):
    w, i = world, world.ids
    assert await _bodies(w, i.once) == ["only"]
    assert await _rows(w, "SELECT last_seq, last_preview FROM conversations WHERE id = :c", c=i.once) == [(1, "only")]


async def test_after_the_merge_the_database_refuses_a_second_copy(world):
    w = world
    async with w.maker() as s:
        s.add(_copy(w.m, "room-1", _at(9), 0))
        with pytest.raises(IntegrityError):
            await s.commit()
    # this test's own schema: another test in the same database may hold its own conversations table (and key) elsewhere
    idx = await _rows(w, "SELECT indexdef FROM pg_indexes WHERE schemaname = current_schema() "
                         "AND indexname = 'uq_conversations_host_remote_ref'")
    assert len(idx) == 1 and "UNIQUE" in idx[0][0] and "remote_ref IS NOT NULL" in idx[0][0], idx


async def test_a_registry_with_no_second_copy_only_gets_the_key_and_a_rerun_changes_nothing(world):
    w = world
    async with w.engine.begin() as conn:
        counts = await conn.run_sync(lambda c: w.mig.merge_copies(c))
        await conn.run_sync(_run, w.mig.upgrade)
    assert counts == {"threads": 0, "copies": 0, "messages": 0, "seats": 0, "rows": 0, "repeats": 0}
    async with w.engine.begin() as conn:
        await conn.run_sync(_run, w.mig.downgrade)
    assert await _rows(w, "SELECT 1 FROM pg_indexes WHERE schemaname = current_schema() "
                          "AND indexname = 'uq_conversations_host_remote_ref'") == [], \
        "the downgrade drops the key (merged copies stay merged)"
