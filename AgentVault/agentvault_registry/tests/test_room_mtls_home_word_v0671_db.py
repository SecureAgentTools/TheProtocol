"""V0671 71-RM2 (order gwo_86d41856; L-O4's finding B, sessionlogs2026/handins_v0671/L-O4.md): a room's HOST never relies on a remote agent's home alone for the
agent's mTLS identity, on a REAL Postgres through the REAL routes, two registries side by side (70-C7's harness).

What the walk showed: an agent's identity was revoked at its home; the EU host's seat list still read the seat active and the census's mtls column read None for
every remote seat; only the home refused the post (it vouches for its own agents). A home that vouches loosely, or a post that carries a stale word, would be admitted.

What this pins:
  1. the home answers a host's question "what is your agent's word now" for the agents it has seated in that host's rooms, and for no other (a registry with no
     seat of that agent, an agent that is not the home's: no answer for it);
  2. in a room that asks for agent mTLS, a relayed post of a remote agent is checked with the home itself, not only with the word the post carries: the home
     says the identity lapsed and the post carries "enrolled" (the home lying, or a stale claim): refused at the host (red before the change);
  3. a live identity still posts; a home that cannot be asked leaves the post's own word standing (an outage at one registry does not silence its agents);
  4. the room's operators see each remote agent seat's state in the members list (active, lapsed, or unknown when the home cannot be asked).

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
    HOME, HOST, LEAD, MAX, _agent, _call, two,
)

from sqlalchemy import text  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import chat_federation as fed  # noqa: E402

BOT = "did:theprotocol:b.example:5e0ffee0-1111-4222-8333-944445555888"      # an agent of the other registry
BOT_KEY = f"{BOT}@{HOME}"
AS_BOT = _agent(BOT)
OTHER = "did:theprotocol:b.example:aaaaaaaa-1111-4222-8333-944445555999"    # an agent of the home that holds no seat in the host's room
PEER_PATH = "/api/v1/federation/chat/agents/mtls"


@pytest.fixture(autouse=True)
def _rule_on_here(monkeypatch):
    monkeypatch.setenv("CHAT_ROOM_MTLS_ENABLED", "true")
    fed._WORD_ASKED.clear()                                              # the host's short memory of the homes' active words, empty for each test


async def _room_with_bot(w, enrolled=True):
    """The rule ON at the host, the bot (enrolled) seated through its own join."""
    async with w.home() as db:
        for did, on in ((BOT, enrolled), (OTHER, True)):
            db.add(models.Agent(did=did, client_id=f"c-{did[-4:]}", hashed_client_secret="x", creator_developer_id=6, status="active", mtls_enabled=on))
            db.add(models.AgentCard(id=uuid.uuid4(), agent_did=did, developer_id=6, name=f"agent-{did[-4:]}", description="d",
                                    card_data={"name": did[-4:]}, is_active=True))
        await db.commit()
    act = f"/api/v1/chat/rooms/{w.room}/act"
    join = {"address": f"room:{w.room}@{HOST}"}
    assert (await _call(w, "host", LEAD, "POST", act, json={"action": "invite", "member": BOT_KEY})).status_code == 200
    assert (await _call(w, "home", AS_BOT, "POST", "/api/v1/chat/rooms/join", json=join)).status_code == 200
    assert (await _call(w, "host", LEAD, "POST", act, json={"action": "mtls", "value": "on"})).status_code == 200
    r = await _call(w, "home", AS_BOT, "POST", "/api/v1/chat/rooms/join", json=join)        # its home vouches: the seat is active under the rule
    assert r.status_code == 200, r.text


async def _lapse(w):
    async with w.home() as db:
        await db.execute(text("UPDATE agents SET mtls_enabled = false WHERE did = :d"), {"d": BOT})
        await db.commit()


async def _relay(w, enrolled_claim=True):
    """The home's relayed post, as the home would send it: the word in the post says what the claim says."""
    return await _call(w, "host", LEAD, "POST", "/api/v1/federation/chat/relay-send",
                       json={"conversation_ref": w.room, "sender_key": BOT_KEY, "sender_display": "bot", "kind": "text", "body": "a line",
                             "client_ref": f"ref-{uuid.uuid4().hex}", "sender_mtls": {"enrolled": enrolled_claim, "revoked_at": None}})


async def test_the_home_answers_for_the_agents_it_seated_in_that_hosts_rooms_and_for_no_other(two):
    await _room_with_bot(two)
    two.callers["home"]["peer"] = HOST                                  # the host is the caller of the home's route
    r = await _call(two, "home", LEAD, "POST", PEER_PATH, json={"dids": [BOT, OTHER, "did:theprotocol:b.example:nobody"]})
    assert r.status_code == 200, r.text
    got = r.json()["agents"]
    assert got[BOT.lower()] == {"enrolled": True, "revoked_at": None}
    assert OTHER.lower() not in got and "did:theprotocol:b.example:nobody" not in got       # no seat in that host's room / not an agent here
    two.callers["home"]["peer"] = "https://c.example"                    # a registry that hosts none of the bot's rooms
    r = await _call(two, "home", LEAD, "POST", PEER_PATH, json={"dids": [BOT]})
    assert r.status_code == 200 and r.json()["agents"] == {}, r.text


async def test_a_lapsed_identity_is_refused_at_the_host_even_when_the_post_carries_enrolled(two):
    await _room_with_bot(two)
    await _lapse(two)
    r = await _relay(two, enrolled_claim=True)                           # the home lying, or a stale claim
    assert r.status_code == 403, r.text                                  # red before the change: 200, admitted on the claim
    assert "active mTLS identity" in r.text


async def test_a_live_identity_still_posts(two):
    await _room_with_bot(two)
    r = await _relay(two, enrolled_claim=True)
    assert r.status_code == 201, r.text


async def test_a_home_that_cannot_be_asked_leaves_the_posts_own_word_standing(two, monkeypatch):
    await _room_with_bot(two)
    await _lapse(two)

    async def _silent(*a, **k):
        return None
    monkeypatch.setattr(fed, "ask_home_word", _silent, raising=False)
    r = await _relay(two, enrolled_claim=True)
    assert r.status_code == 201, r.text                                  # the claim stands: an outage at the home does not silence its agents
    r = await _relay(two, enrolled_claim=False)
    assert r.status_code == 403, r.text                                  # and the claim that says no still says no


async def test_the_operators_see_each_remote_agents_state_in_the_members_list(two, monkeypatch):
    await _room_with_bot(two)

    def _mine(r):
        return next(m for m in r.json()["members"] if m["key"] == BOT_KEY)
    r = await _call(two, "host", LEAD, "GET", f"/api/v1/chat/rooms/{two.room}")
    assert r.status_code == 200 and _mine(r).get("mtls") == "active", r.text
    await _lapse(two)
    two.callers["host"]["peer"] = HOME
    from agentvault_registry.services import chat_federation as _f
    _f._WORD_ASKED.clear()                                               # the host's short memory of the home's answers
    r = await _call(two, "host", LEAD, "GET", f"/api/v1/chat/rooms/{two.room}")
    assert _mine(r).get("mtls") == "lapsed", r.text

    async def _silent(*a, **k):
        return None
    monkeypatch.setattr(_f, "ask_home_word", _silent)
    r = await _call(two, "host", LEAD, "GET", f"/api/v1/chat/rooms/{two.room}")
    assert _mine(r).get("mtls") == "unknown", r.text


# V0688 88-WA: this test drives a door with an identity no peer row stands for (or with a stand-in database); the home rule has its own tests
# (test_agent_home_88wa.py, test_agent_home_88wa_db.py, test_agent_home_routes_88wa.py), so here it only counts.
import pytest as _pytest_88wa  # noqa: E402


@_pytest_88wa.fixture(autouse=True)
def _home_rule_in_shadow_88wa(monkeypatch):
    monkeypatch.setenv("AGENT_HOME_MODE", "shadow")
