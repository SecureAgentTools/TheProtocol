"""91-CO part 2, the server's three small things, on a REAL Postgres: a reaction says who set it, the list answers single
rows by id, and the unread count says how many requests wait.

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
AGENT = "did:theprotocol:test.example:scout"
REMOTE_NAMED = "bea@https://other.example"
REMOTE_BARE = "dev:9@https://third.example"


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
        for i, name in ((1, "Ingrid"), (2, "Tom Vale"), (3, "Mira")):
            s.add(models.Developer(id=i, name=name, email=f"d{i}@example.invalid", hashed_password="x", is_verified=True,
                                   profile_visibility="public", admin_treasury=False, admin_support=False, admin_enforcement=False,
                                   admin_federation=False, admin_platform=False, agents_unlisted_by_default=False, is_suspended=False,
                                   provisioning_months_total=0, created_at=NOW, updated_at=NOW))
        await s.flush()
        s.add(models.Agent(did=AGENT, client_id="scout", hashed_client_secret="x", creator_developer_id=2, status="active", created_at=NOW))
        await s.flush()
        s.add(models.AgentCard(developer_id=2, agent_did=AGENT, name="Tide Scout", card_data={"name": "Tide Scout"}))
        await s.commit()
    yield m
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
    await engine.dispose()


async def _thread(s, cid, *members, kind="room", last_seq=1, at=NOW):
    """members: (developer_id, state, role)"""
    from agentvault_registry import models
    s.add(models.Conversation(id=cid, kind=kind, title=cid, created_by_ptype="developer", created_by_id="1", last_seq=last_seq,
                              last_message_at=at))
    await s.flush()
    for dev, state, role in members:
        s.add(models.ConversationParticipant(id=f"p-{cid}-{dev}", conversation_id=cid, ptype="developer", developer_id=dev, state=state,
                                             role=role, last_read_seq=0))
    s.add(models.ChatMessage(id=f"m-{cid}", conversation_id=cid, seq=1, sender_ptype="developer", sender_id="1", kind="text",
                             body="hello", client_ref=f"r-{cid}"))
    await s.commit()


ME = cs.Actor("developer", developer_id=1, display_name="Ingrid")


# ── who reacted ──────────────────────────────────────────────────────────────

async def _react(s, cid, ptype, pid, word="agree", second=0):
    from agentvault_registry import models
    s.add(models.ChatReaction(message_id=f"m-{cid}", conversation_id=cid, word=word, actor_ptype=ptype, actor_id=pid,
                              created_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=second)))


async def test_a_reaction_says_who_in_the_order_they_came(maker):
    from agentvault_registry import models
    async with maker() as s:
        await _thread(s, "w1", (1, "active", "owner"), (2, "active", "member"))
        s.add(models.ConversationParticipant(id="p-w1-rem", conversation_id="w1", ptype="remote", remote_key=REMOTE_NAMED,
                                             display_name="Bea Stern", state="active", role="member"))
        await _react(s, "w1", "agent", AGENT, second=2)
        await _react(s, "w1", "developer", "2", second=1)
        await _react(s, "w1", "remote", REMOTE_BARE, second=4)
        await _react(s, "w1", "remote", REMOTE_NAMED, second=3)
        await _react(s, "w1", "developer", "1", word="look", second=5)
        await s.commit()
        got = (await cs.reaction_summaries(s, "w1", ["m-w1"], {"dev:1"}))["m-w1"]
    by = {r["key"]: r for r in got}
    assert by["agree"]["who"] == ["Tom Vale", "Tide Scout", "Bea Stern", "a member on third.example"]
    assert (by["agree"]["count"], by["agree"]["more"], by["agree"]["mine"]) == (4, 0, False)
    assert by["look"] == {"key": "look", "count": 1, "mine": True, "who": ["Ingrid"], "more": 0}


async def test_the_names_stop_at_twenty_and_the_rest_is_a_number(maker):
    from agentvault_registry import models
    async with maker() as s:
        await _thread(s, "w2", (1, "active", "owner"))
        for i in range(25):
            s.add(models.Developer(id=100 + i, name=f"Guest {i:02d}", email=f"g{i}@example.invalid", hashed_password="x", is_verified=True,
                                   profile_visibility="public", admin_treasury=False, admin_support=False, admin_enforcement=False,
                                   admin_federation=False, admin_platform=False, agents_unlisted_by_default=False, is_suspended=False,
                                   provisioning_months_total=0, created_at=NOW, updated_at=NOW))
        await s.flush()
        for i in range(25):
            await _react(s, "w2", "developer", str(100 + i), second=i)
        await s.commit()
        (got,) = (await cs.reaction_summaries(s, "w2", ["m-w2"], set()))["m-w2"]
    assert got["count"] == 25 and got["more"] == 5
    assert got["who"] == [f"Guest {i:02d}" for i in range(20)]


# ── single rows by id ────────────────────────────────────────────────────────

async def test_the_list_answers_the_rows_asked_for_and_only_those(maker):
    async with maker() as s:
        for cid in ("a", "b", "c"):
            await _thread(s, cid, (1, "active", "owner"))
        got = await cs.list_conversations(s, ME, ids=["a", "c"])
    assert sorted(r["id"] for r in got["conversations"]) == ["a", "c"]
    assert got["by_ids"] is True and got["next_cursor"] is None


async def test_a_strangers_thread_is_left_out_not_refused(maker):
    async with maker() as s:
        await _thread(s, "mine", (1, "active", "owner"))
        await _thread(s, "theirs", (2, "active", "owner"), (3, "active", "member"))
        got = await cs.list_conversations(s, ME, ids=["mine", "theirs", "no-such-thread"])
    assert [r["id"] for r in got["conversations"]] == ["mine"]


async def test_a_row_of_another_lane_is_left_out_and_each_lane_answers_its_own(maker):
    async with maker() as s:
        await _thread(s, "in", (1, "active", "owner"))
        await _thread(s, "ask", (1, "pending", "member"), (2, "active", "owner"), kind="dm")
        active = await cs.list_conversations(s, ME, ids=["in", "ask"])
        asked = await cs.list_conversations(s, ME, state="requests", ids=["in", "ask"])
    assert [r["id"] for r in active["conversations"]] == ["in"]
    assert [r["id"] for r in asked["conversations"]] == ["ask"]


async def test_an_empty_list_of_ids_answers_nothing_and_too_many_are_refused(maker):
    async with maker() as s:
        await _thread(s, "a", (1, "active", "owner"))
        assert (await cs.list_conversations(s, ME, ids=[]))["conversations"] == []
        with pytest.raises(cs.ChatError) as e:
            await cs.list_conversations(s, ME, ids=[f"x{i}" for i in range(21)])
    assert e.value.status_code == 422


# ── how many requests wait ───────────────────────────────────────────────────

async def test_the_count_of_requests_is_the_length_of_the_requests_list(maker):
    async with maker() as s:
        await _thread(s, "open", (1, "active", "owner"))
        await _thread(s, "ask1", (1, "pending", "member"), (2, "active", "owner"), kind="dm")
        await _thread(s, "ask2", (1, "pending", "member"), (3, "active", "owner"), kind="dm")
        await _thread(s, "waiting", (1, "active", "owner"), (2, "pending", "member"))     # somebody waits to be let in
        await _thread(s, "not-mine", (2, "pending", "member"), (3, "active", "owner"), kind="dm")
        listed = (await cs.list_conversations(s, ME, state="requests"))["conversations"]
        assert await cs.requests_count(s, ME) == len(listed) == 3
        assert sorted(r["id"] for r in listed) == ["ask1", "ask2", "waiting"]


async def test_the_route_says_the_three_numbers(maker):
    from agentvault_registry.routers import chat as routes
    async with maker() as s:
        await _thread(s, "open", (1, "active", "owner"))
        await _thread(s, "ask", (1, "pending", "member"), (2, "active", "owner"), kind="dm")
        from types import SimpleNamespace
        me = SimpleNamespace(id=1, name="Ingrid", display_name="Ingrid", handle=None)
        got = await routes.unread_count(actor_dict={"kind": "developer", "developer": me}, db=s)
    assert got == {"messages": 1, "threads": 1, "requests": 1}
