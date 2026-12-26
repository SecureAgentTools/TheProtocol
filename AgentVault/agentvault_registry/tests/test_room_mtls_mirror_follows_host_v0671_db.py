"""V0671 71-RM1 (order gwo_2412b1b3; L-O4's finding A, sessionlogs2026/handins_v0671/L-O4.md): a room's agent-mTLS rule reaches a mirror both ways, and a
refusal after a change says "join it again", on a REAL Postgres through the REAL routes, two registries side by side (70-C7's harness).

What the live walk showed (his test cards of 2026-11-21): the owner turned the rule OFF and the Shenzhen copy kept refusing an unenrolled agent with the old
sentence ("this room needs an active mTLS identity: yours is not enrolled"), with nothing saying to rejoin. The copy refused on ITS OWN flag, which it
learns only from a delivery or a join, and the host's deliveries to that peer sat behind one undeliverable row (the host's outbox holds a thread's later rows
behind an earlier one that is backing off), so for hours the only thing that could correct it was a join.

What this pins:
  1. the host answers a peer's question "what is this room's rule now": only a registry that has a seat in the room may ask, and the answer is the rule and
     whether the room is archived;
  2. a copy about to refuse an agent for the rule asks its host first: host OFF and the copy's flag stale ON, the agent is admitted (post and read) and the copy
     follows (red before the change);
  3. host still ON: the copy refuses with the same sentence it always did, and keeps its flag;
  4. the host cannot be reached: the copy refuses, and the sentence says its rule could not be confirmed and to join the room again;
  5. a copy asks only for the agent that would be refused: an enrolled agent costs no question.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import os
import uuid

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from tests.test_room_join_states_v0670_db import (  # noqa: E402,F401  (`two` is the harness's fixture)
    HOME, HOST, LEAD, _agent, _call, two,
)

from sqlalchemy import select, text  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import chat_federation as fed  # noqa: E402

BOT = "did:theprotocol:b.example:7a0ffee0-1111-4222-8333-944445555777"      # an agent of the other registry
BOT_KEY = f"{BOT}@{HOME}"
AS_BOT = _agent(BOT)
STALE = "this room needs an active mTLS identity: yours is not enrolled"


async def _walk(w):
    """The rule ON at the host, the bot (enrolled) seated through its own join, the copy's flag ON; then the bot's identity lapses at
    its home. Returns the copy's conversation id."""
    async with w.home() as db:
        db.add(models.Agent(did=BOT, client_id="bo-bot", hashed_client_secret="x", creator_developer_id=6, status="active", mtls_enabled=True))
        db.add(models.AgentCard(id=uuid.uuid4(), agent_did=BOT, developer_id=6, name="bo-bot", description="bo's agent",
                                card_data={"name": "bo-bot"}, is_active=True))
        await db.commit()
    act = f"/api/v1/chat/rooms/{w.room}/act"
    assert (await _call(w, "host", LEAD, "POST", act, json={"action": "invite", "member": BOT_KEY})).status_code == 200
    join = {"address": f"room:{w.room}@{HOST}"}
    assert (await _call(w, "home", AS_BOT, "POST", "/api/v1/chat/rooms/join", json=join)).status_code == 200
    r = await _call(w, "host", LEAD, "POST", act, json={"action": "mtls", "value": "on"})
    assert r.status_code == 200, r.text
    r = await _call(w, "home", AS_BOT, "POST", "/api/v1/chat/rooms/join", json=join)       # its home vouches: the copy learns the rule
    assert r.status_code == 200 and r.json()["agent_mtls_required"] is True, r.text
    async with w.home() as db:
        conv = (await db.execute(select(models.Conversation).where(models.Conversation.host_registry == HOST))).scalars().first()
        cid = conv.id
        assert conv.agent_mtls_required is True
        await db.execute(text("UPDATE agents SET mtls_enabled = false WHERE did = :d"), {"d": BOT})     # the identity lapses at home
        await db.commit()
    return cid


async def _copy_flag(w, cid):
    async with w.home() as db:
        return bool((await db.execute(select(models.Conversation.agent_mtls_required).where(models.Conversation.id == cid))).scalar())


async def _post(w, cid, body="a line"):
    return await _call(w, "home", AS_BOT, "POST", f"/api/v1/chat/conversations/{cid}/messages",
                       json={"kind": "text", "body": body, "client_ref": f"ref-{uuid.uuid4().hex}"})


async def _host_rule_off(w):
    r = await _call(w, "host", LEAD, "POST", f"/api/v1/chat/rooms/{w.room}/act", json={"action": "mtls", "value": "off"})
    assert r.status_code == 200, r.text      # the outbox is NOT drained: the copy has not heard (the walk's state)


@pytest.fixture(autouse=True)
def _rule_on_here(monkeypatch):
    monkeypatch.setenv("CHAT_ROOM_MTLS_ENABLED", "true")


async def test_the_host_answers_its_rule_to_a_registry_with_a_seat_and_to_no_other(two):
    cid = await _walk(two)
    assert cid
    path = f"/api/v1/federation/chat/rooms/{two.room}/rule"
    r = await _call(two, "host", LEAD, "GET", path)             # the caller is HOME: it has the bot's seat
    assert r.status_code == 200 and r.json() == {"room_ref": two.room, "agent_mtls_required": True, "files_stay_on_host": False,
                                                 "no_secrets": True, "archived": False}, r.text     # V0678 77-L7: the host's room rule too
    two.callers["host"]["peer"] = "https://c.example"           # a registry with no seat in this room
    r = await _call(two, "host", LEAD, "GET", path)
    assert r.status_code in (403, 404), r.text
    assert "agent_mtls_required" not in r.text


async def test_host_off_and_the_copy_stale_admits_the_agent_and_the_copy_follows(two):
    cid = await _walk(two)
    await _host_rule_off(two)
    assert await _copy_flag(two, cid) is True                    # stale, as in the walk
    r = await _post(two, cid, "after the rule went off")
    assert r.status_code == 201, r.text                          # red before the change: 403 with the stale sentence
    assert await _copy_flag(two, cid) is False                   # the copy followed its host
    r = await _call(two, "home", AS_BOT, "GET", f"/api/v1/chat/conversations/{cid}/messages")
    assert r.status_code == 200, r.text


async def test_host_still_on_keeps_the_refusal_and_the_copys_flag(two):
    cid = await _walk(two)
    r = await _post(two, cid)
    assert r.status_code == 403 and STALE in r.text, r.text
    assert "join the room again" not in r.text                          # a rule that stands is not a stale one
    assert await _copy_flag(two, cid) is True


async def test_a_host_that_cannot_be_reached_refuses_and_says_to_join_again(two, monkeypatch):
    cid = await _walk(two)
    await _host_rule_off(two)

    async def _unreachable(*a, **k):
        return None
    monkeypatch.setattr(fed, "fetch_host_rule", _unreachable, raising=False)
    r = await _post(two, cid)
    assert r.status_code == 403, r.text
    assert STALE in r.text and "join the room again" in r.text, r.text


async def test_an_enrolled_agent_costs_the_host_no_question(two, monkeypatch):
    cid = await _walk(two)
    async with two.home() as db:
        await db.execute(text("UPDATE agents SET mtls_enabled = true WHERE did = :d"), {"d": BOT})
        await db.commit()
    asked = []

    async def _spy(*a, **k):
        asked.append(1)
        return True
    monkeypatch.setattr(fed, "fetch_host_rule", _spy, raising=False)
    r = await _post(two, cid)
    assert r.status_code == 201, r.text
    assert asked == []


# V0688 88-WA: this test drives a door with an identity no peer row stands for (or with a stand-in database); the home rule has its own tests
# (test_agent_home_88wa.py, test_agent_home_88wa_db.py, test_agent_home_routes_88wa.py), so here it only counts.
import pytest as _pytest_88wa  # noqa: E402


@_pytest_88wa.fixture(autouse=True)
def _home_rule_in_shadow_88wa(monkeypatch):
    monkeypatch.setenv("AGENT_HOME_MODE", "shadow")
