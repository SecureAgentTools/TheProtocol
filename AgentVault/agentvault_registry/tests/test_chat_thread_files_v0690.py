"""V0690 90-CT (C13): all files of a thread in one list: name, who, when, size, a next page.

GET /api/v1/chat/conversations/{id}/files, newest first. A seat sees only the files of the lines it may read: not before its
floor, not after the line where it stopped, none while it waits to be let in; a line that was taken back and a file that was
removed are gone from the list; somebody outside the thread gets nothing at all.

Through the real chat router over real (SQLite) rows.
"""
from __future__ import annotations

import datetime

import pytest
from sqlalchemy import text as sa_text

from agentvault_registry import models
from tests.test_chat_speaker_word_v0690 import (COLLEAGUE, DM_PASSERBY, MEMBER, OWNER, PASSERBY, PLAIN, READER, ROOM,
                                                VISITOR, _get, env as env)  # noqa: F401: the same world and its fixture

PATH = f"/api/v1/chat/conversations/{ROOM}/files"


def media(aid: str, name: str, size: int = 10) -> dict:
    return {"v": 1, "type": "media", "data": {"attachment_id": aid, "name": name, "mime": "text/plain", "bytes": size}}


@pytest.fixture()
def files(env):
    """Five files on five lines of the organization's room (seq 101 to 105), a text line between them, and a line that
    was taken back with its file."""
    s = env.db.sync
    now = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=2)

    def line(seq, ptype, sender, card=None, deleted=False):
        s.add(models.ChatMessage(id=f"f{seq}", conversation_id=ROOM, seq=seq, sender_ptype=ptype, sender_id=sender,
                                 client_ref=f"ref-f{seq}", kind="card" if card else "text", body=None if card else "talk",
                                 card=card, created_at=now + datetime.timedelta(seconds=seq),
                                 deleted_at=now if deleted else None))
    line(101, "agent", COLLEAGUE, media("att-1", "one.txt", 11))
    line(102, "developer", str(MEMBER), media("att-2", "two.txt", 22))
    line(103, "agent", COLLEAGUE)
    line(104, "agent", VISITOR, media("att-3", "three.txt", 33))
    line(105, "agent", READER, media("att-4", "four.txt", 44))
    line(106, "agent", COLLEAGUE, media("att-gone", "taken-back.txt"), deleted=True)
    line(107, "developer", str(OWNER), media("att-removed", "removed.txt"))
    s.execute(sa_text("INSERT INTO chat_attachments (id, conversation_id, filename, mime, bytes, deleted_at) "
                      "VALUES ('att-removed', :c, 'removed.txt', 'text/plain', 10, '2026-12-27')"), {"c": ROOM})
    s.commit()
    return env


def _names(answer):
    return [f["name"] for f in answer["files"]]


async def test_the_list_says_name_who_when_and_size_newest_first(files):
    got = await _get(files, PATH)
    assert _names(got) == ["four.txt", "three.txt", "two.txt", "one.txt"] and got["next_before"] is None, got
    first = got["files"][-1]
    assert (first["attachment_id"], first["bytes"], first["mime"], first["seq"], first["sender_ptype"], first["sender_id"]) == (
        "att-1", 11, "text/plain", 101, "agent", COLLEAGUE)
    assert first["message_id"] == "f101" and first["sender_name"] and first["created_at"]
    assert [f["sender_relation"] for f in got["files"]] == ["self", "guest", "organization", "organization"]


async def test_a_file_the_readers_person_sent_by_hand_reads_owner(files):
    files.db.sync.execute(sa_text("UPDATE chat_messages SET sent_by_developer_id = :d WHERE id = 'f101'"), {"d": OWNER})
    files.db.sync.commit()
    got = await _get(files, PATH)
    assert {f["name"]: f["sender_relation"] for f in got["files"]}["one.txt"] == "owner", got


async def test_a_next_page_follows_and_ends(files):
    first = await _get(files, PATH, {"limit": 3})
    assert _names(first) == ["four.txt", "three.txt", "two.txt"] and first["next_before"] == 102, first
    rest = await _get(files, PATH, {"limit": 3, "before_seq": first["next_before"]})
    assert _names(rest) == ["one.txt"] and rest["next_before"] is None, rest


async def test_a_seat_sees_only_the_files_of_the_lines_it_may_read(files):
    s = files.db.sync
    seat = "UPDATE conversation_participants SET {} WHERE conversation_id = :c AND agent_did = :d"
    s.execute(sa_text(seat.format("hidden_before_seq = 102")), {"c": ROOM, "d": READER})
    s.commit()
    assert _names(await _get(files, PATH)) == ["four.txt", "three.txt"]


async def test_somebody_outside_the_thread_gets_nothing(files):
    files.who["as"] = ("agent", PASSERBY)
    import httpx
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=files.app), base_url="http://t") as c:
        r = await c.get(PATH)
    assert r.status_code == 403 and "one.txt" not in r.text, (r.status_code, r.text)


async def test_a_thread_without_files_answers_an_empty_list(files):
    got = await _get(files, f"/api/v1/chat/conversations/{DM_PASSERBY}/files")
    assert got == {"conversation_id": DM_PASSERBY, "files": [], "next_before": None}, got


async def test_the_person_reads_the_list_too(files):
    got = await _get(files, PATH, who=("developer", OWNER))
    assert _names(got) == ["four.txt", "three.txt", "two.txt", "one.txt"] and "sender_relation" not in got["files"][0]


async def test_a_seat_that_stopped_or_waits_keeps_to_what_it_may_read(env):
    """In a room no organization owns: a member that left reads up to the line where it stopped, a waiting one nothing."""
    s = env.db.sync
    now = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=2)
    for seq in (201, 202, 203):
        s.add(models.ChatMessage(id=f"p{seq}", conversation_id=PLAIN, seq=seq, sender_ptype="agent", sender_id=COLLEAGUE,
                                 client_ref=f"ref-p{seq}", kind="card", card=media(f"att-p{seq}", f"{seq}.txt"), created_at=now))
    s.commit()
    seat = sa_text("UPDATE conversation_participants SET state = :st, stopped_seq = :q WHERE conversation_id = :c AND agent_did = :d")
    path = f"/api/v1/chat/conversations/{PLAIN}/files"
    s.execute(seat, {"st": "left", "q": 202, "c": PLAIN, "d": READER})
    s.commit()
    assert _names(await _get(env, path)) == ["202.txt", "201.txt"]
    s.execute(seat, {"st": "pending", "q": None, "c": PLAIN, "d": READER})
    s.commit()
    assert _names(await _get(env, path)) == []
