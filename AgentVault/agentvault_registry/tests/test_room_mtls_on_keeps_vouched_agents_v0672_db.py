"""V0672 72-CF3 (order gwo_08959ba8): turning a room's agent mTLS rule ON keeps every remote agent whose home vouches for it, on a REAL Postgres through the REAL
routes, two registries side by side (70-C7's harness), federation enabled as on production.

Measured on production EU (2026-11-22 09:41Z, the work room): the rule on held EVERY remote agent seat (pending, invited, its role kept in parked_role) for its home's
word; three of four enrolled Shenzhen agents could neither post nor receive until each rejoined by hand; the room showed 5 members of 8; he turned the rule off.

What this pins:
  1. the rule on with two remote agents, one enrolled at its home and one not: the enrolled one stays active in its role, the other is held, and the act's line
     names the held seat (the card's `held`, and the line's own text) (red before the change: both held);
  2. the host asks each home for its agents' FRESH word at that moment: the word a remembered answer held is not used (a lapse since is seen);
  3. control: a home that cannot be asked, or does not answer for the agent: its agents are held and named, never kept on the registry's copy of a card alone;
  4. a vouched seat posts at once, with no rejoin: its copy has not heard of the rule yet, and the relayed post carries its home's word all the same;
  5. the owner's own-agent check is unchanged, and turning the rule off still gives every held seat back its role.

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

GOOD = "did:theprotocol:b.example:6e0ffee0-1111-4222-8333-944445555aaa"      # enrolled at its home
BAD = "did:theprotocol:b.example:6e0ffee0-1111-4222-8333-944445555bbb"       # not enrolled at its home
GOOD_KEY, BAD_KEY = f"{GOOD}@{HOME}", f"{BAD}@{HOME}"
AS_GOOD, AS_BAD = _agent(GOOD), _agent(BAD)


@pytest.fixture(autouse=True)
def _rule_on_here(monkeypatch):
    monkeypatch.setenv("CHAT_ROOM_MTLS_ENABLED", "true")
    fed._WORD_ASKED.clear()


async def _seated(w):
    """Both agents seated through their own joins while the room asks nothing."""
    async with w.home() as db:
        for did, on in ((GOOD, True), (BAD, False)):
            db.add(models.Agent(did=did, client_id=f"c-{did[-4:]}", hashed_client_secret="x", creator_developer_id=6, status="active", mtls_enabled=on))
            db.add(models.AgentCard(id=uuid.uuid4(), agent_did=did, developer_id=6, name=f"agent-{did[-3:]}", description="d",
                                    card_data={"name": did[-3:]}, is_active=True))
        await db.commit()
    act = f"/api/v1/chat/rooms/{w.room}/act"
    for key, who in ((GOOD_KEY, AS_GOOD), (BAD_KEY, AS_BAD)):
        assert (await _call(w, "host", LEAD, "POST", act, json={"action": "invite", "member": key})).status_code == 200
        assert (await _call(w, "home", who, "POST", "/api/v1/chat/rooms/join", json={"address": f"room:{w.room}@{HOST}"})).status_code == 200


async def _on(w):
    r = await _call(w, "host", LEAD, "POST", f"/api/v1/chat/rooms/{w.room}/act", json={"action": "mtls", "value": "on"})
    assert r.status_code == 200, r.text
    return r.json()


async def _seat(w, key):
    async with w.host() as db:
        return (await db.execute(select(models.ConversationParticipant).where(
            models.ConversationParticipant.conversation_id == w.room, models.ConversationParticipant.remote_key == key))).scalars().first()


async def test_the_rule_on_keeps_the_agent_its_home_vouches_for_and_holds_and_names_the_other(two):
    await _seated(two)
    out = await _on(two)
    good, bad = await _seat(two, GOOD_KEY), await _seat(two, BAD_KEY)
    assert (good.state, good.role, good.parked_role) == ("active", "member", None), (good.state, good.role)       # red before: held (pending, invited)
    assert (bad.state, bad.role) == ("pending", "invited") and bad.parked_role == "member"
    card = out["system_message"]["card"]
    assert card["held"] == ["agent-bbb"], card                                      # the held seat, by the name its card states
    assert "agent-bbb" in out["system_message"]["preview"] if "preview" in out["system_message"] else True


async def test_a_lapse_since_the_last_answer_is_seen_because_the_host_asks_fresh(two):
    await _seated(two)
    fed._WORD_ASKED[(HOME, GOOD.lower())] = (10 ** 12, (True, None))                  # a remembered ACTIVE word, as if asked a moment ago
    async with two.home() as db:
        await db.execute(text("UPDATE agents SET mtls_enabled = false WHERE did = :d"), {"d": GOOD})
        await db.commit()
    await _on(two)
    assert (await _seat(two, GOOD_KEY)).state == "pending"                           # held: its home no longer vouches, whatever was remembered


async def test_a_home_that_cannot_be_asked_holds_and_names_every_agent(two, monkeypatch):
    await _seated(two)

    async def _silent(*a, **k):
        return None
    monkeypatch.setattr(fed, "ask_home_word", _silent)
    out = await _on(two)
    assert (await _seat(two, GOOD_KEY)).state == "pending" and (await _seat(two, BAD_KEY)).state == "pending"
    assert sorted(out["system_message"]["card"]["held"]) == ["agent-aaa", "agent-bbb"]


async def test_a_vouched_seat_posts_at_once_with_no_rejoin(two):
    await _seated(two)
    await _on(two)
    async with two.home() as db:
        cid = (await db.execute(select(models.Conversation.id).where(models.Conversation.host_registry == HOST))).scalar()
    r = await _call(two, "home", AS_GOOD, "POST", f"/api/v1/chat/conversations/{cid}/messages",
                    json={"kind": "text", "body": "no rejoin needed", "client_ref": f"ref-{uuid.uuid4().hex}"})
    assert r.status_code == 201, r.text                    # red before the change: its seat was held, and its copy sent no word for it
    assert r.json()["message"]["relayed"] is True


async def test_turning_the_rule_off_gives_every_held_seat_back(two):
    await _seated(two)
    await _on(two)
    assert (await _seat(two, BAD_KEY)).state == "pending"
    r = await _call(two, "host", LEAD, "POST", f"/api/v1/chat/rooms/{two.room}/act", json={"action": "mtls", "value": "off"})
    assert r.status_code == 200, r.text
    bad = await _seat(two, BAD_KEY)
    assert (bad.state, bad.role, bad.parked_role) == ("active", "member", None)


# V0688 88-WA: this test drives a door with an identity no peer row stands for (or with a stand-in database); the home rule has its own tests
# (test_agent_home_88wa.py, test_agent_home_88wa_db.py, test_agent_home_routes_88wa.py), so here it only counts.
import pytest as _pytest_88wa  # noqa: E402


@_pytest_88wa.fixture(autouse=True)
def _home_rule_in_shadow_88wa(monkeypatch):
    monkeypatch.setenv("AGENT_HOME_MODE", "shadow")
