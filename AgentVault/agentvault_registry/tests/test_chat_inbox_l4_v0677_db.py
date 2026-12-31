"""V0677 77-L4: the chat link's inbox on a REAL Postgres: the lines per seat and the caller's approvals to use.

The lines use the unread badge's own rule (chat_service.unread_total), one row per seat: the read mark, a room's own acts
not counted, a muted seat left out, a copy of a room hosted on another registry included with the host's line numbers.
The sum over the seats is pinned to the badge, so the two can never drift. The approvals to use are the caller's own,
approved, unused and unexpired, and nobody else's.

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

from agentvault_registry.services import chat_inbox as ci  # noqa: E402
from agentvault_registry.services import chat_service as cs  # noqa: E402

NOW = dt.datetime.now(dt.timezone.utc)

# 91-MT: a deadline is read at its use, so a run longer than its offset cannot outlive it (NOW stays the one instant of the past rows)
def _now():
    return dt.datetime.now(dt.timezone.utc)

AGENT = "did:theprotocol:eu.test:runner-agent"
DEV = cs.Actor("developer", developer_id=1, display_name="Ingrid")
AG = cs.Actor("agent", agent_did=AGENT, display_name="runner")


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


async def _room(s, cid, rows, read_seq, *, seat=("developer", 1), host=None, muted=False, remote_from=None):
    """A room with one seat and its rows (kind, body) numbered 1..; `host` makes it a copy of a room hosted elsewhere,
    whose rows carry the host's numbers from `remote_from` up."""
    from agentvault_registry import models
    s.add(models.Conversation(id=cid, kind="room", title=f"Room {cid}", created_by_ptype="developer", created_by_id="1",
                              last_seq=len(rows), last_message_at=NOW, host_registry=host))
    await s.flush()
    ptype, who = seat
    s.add(models.ConversationParticipant(id=f"p-{cid}", conversation_id=cid, ptype=ptype, state="active", role="member",
                                         developer_id=who if ptype == "developer" else None,
                                         agent_did=who if ptype == "agent" else None, last_read_seq=read_seq, muted=muted))
    for i, (kind, body) in enumerate(rows, start=1):
        s.add(models.ChatMessage(id=f"m-{cid}-{i}", conversation_id=cid, seq=i, sender_ptype="developer", sender_id="2", kind=kind,
                                 body=body, client_ref=f"r-{cid}-{i}",
                                 remote_seq=(remote_from + i - 1) if remote_from is not None else None))
    await s.commit()


async def test_lines_per_seat_use_the_read_mark_and_sum_to_the_badge(maker):
    """RED before: no inbox module. Two rooms: a local one read up to 1 of 4 (one room act among the new rows), and a
    copy of a room hosted elsewhere read up to 2 of 5; a muted room waits on nobody, as the badge says."""
    async with maker() as s:
        await _room(s, "local", [("text", "a"), ("text", "b"), ("system", "room.topic"), ("text", "c")], read_seq=1)
        await _room(s, "copy", [("text", "h1"), ("text", "h2"), ("text", "h3"), ("text", "h4"), ("system", "room.join")], read_seq=2,
                    host="https://asia.example.invalid", remote_from=40)
        await _room(s, "quiet", [("text", "x"), ("text", "y")], read_seq=0, muted=True)
        got = await ci.seat_lines(s, DEV)
        by = {x["conversation_id"]: x for x in got["seats"]}
        assert set(by) == {"local", "copy"}
        assert by["local"]["unread"] == 2 and by["local"]["read_mark"] == 1
        assert [n["seq"] for n in by["local"]["newest"]] == [4, 2]                  # the room act (seq 3) is not a line
        assert by["copy"]["host_registry"] == "https://asia.example.invalid"
        assert by["copy"]["unread"] == 2
        assert [n["host_seq"] for n in by["copy"]["newest"]] == [43, 42]           # the host numbers the lines
        assert by["copy"]["seat"] == {"ptype": "developer", "developer_id": 1}
        assert (got["messages"], got["threads"]) == (4, 2)
        assert await cs.unread_total(s, DEV) == {"messages": got["messages"], "threads": got["threads"]}


async def test_an_agent_reads_only_its_own_seats(maker):
    async with maker() as s:
        await _room(s, "mine", [("text", "a"), ("text", "@runner b")], read_seq=0, seat=("agent", AGENT), host="https://eu.example.invalid", remote_from=7)
        await _room(s, "theirs", [("text", "a")], read_seq=0)
        got = await ci.seat_lines(s, AG)
        assert [x["conversation_id"] for x in got["seats"]] == ["mine"]
        assert got["seats"][0]["seat"] == {"ptype": "agent", "agent_did": AGENT}
        assert await cs.unread_total(s, AG) == {"messages": got["messages"], "threads": got["threads"]}


async def test_nothing_waiting_is_an_empty_list_that_was_read(maker):
    async with maker() as s:
        await _room(s, "read", [("text", "a")], read_seq=1)
        got = await ci.seat_lines(s, DEV)
        assert got["seats"] == [] and got["messages"] == 0 and "read_failed" not in got


async def _approval(s, aid, *, agent=None, dev=None, status="approved", consumed=False, expires_in=3600):
    from agentvault_registry import models
    s.add(models.ChatApproval(id=aid, conversation_id="room-a", client_ref=f"c-{aid}", title=f"Act {aid}", facts={"a": aid},
                              facts_digest="0" * 64, status=status, requester_agent_did=agent, requester_developer_id=dev,
                              expires_at=_now() + dt.timedelta(seconds=expires_in),
                              decided_at=NOW if status != "pending" else None,
                              consumed_at=NOW if consumed else None))


async def test_approvals_to_use_are_mine_approved_unused_and_unexpired(maker):
    async with maker() as s:
        await _room(s, "room-a", [("text", "a")], read_seq=1)
        await _approval(s, "apr_use", agent=AGENT)
        await _approval(s, "apr_used", agent=AGENT, consumed=True)
        await _approval(s, "apr_old", agent=AGENT, expires_in=-60)
        await _approval(s, "apr_wait", agent=AGENT, status="pending")
        await _approval(s, "apr_denied", agent=AGENT, status="denied")
        await _approval(s, "apr_other", agent="did:theprotocol:eu.test:someone-else")
        await _approval(s, "apr_dev", dev=1)
        await s.commit()
        got = await ci.approvals_to_use(s, AG)
        assert [i["id"] for i in got["items"]] == ["apr_use"]
        dev = await ci.approvals_to_use(s, DEV)
        assert [i["id"] for i in dev["items"]] == ["apr_dev"]


async def test_the_whole_inbox_for_an_agent_names_no_approval_to_decide(maker):
    async with maker() as s:
        await _room(s, "mine", [("text", "a")], read_seq=0, seat=("agent", AGENT))
        actor = {"kind": "agent", "agent_did": AGENT, "agent": type("A", (), {"did": AGENT, "name": "runner"})()}
        got = await ci.inbox(s, actor)
        assert got["for"] == {"ptype": "agent", "agent_did": AGENT}
        assert got["lines"]["messages"] == 1
        assert got["approvals_to_decide"]["applies"] is False
        assert "items" in got["approvals_to_use"]
