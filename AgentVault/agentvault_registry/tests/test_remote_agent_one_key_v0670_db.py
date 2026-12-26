"""V0670 70-C12 (order gwo_65594449): an invitation and a join name a remote agent the same way (one seat, invited to active), on a
REAL Postgres through the REAL routes, two registries side by side (70-C7's harness: tests/test_room_join_states_v0670_db.py).

Found in L-O4's test room (work room seq 316): the Shenzhen agent held two seats, the invitation under
`agt:did:...@https://shenzhen...` (invited, then left behind) and the member under `did:...@https://shenzhen...`. The wire keys a
remote agent by its bare DID (chat_federation's outbox: `remote_key(p.agent_did, base)`); the invite route passed any key with an
`@` to remote_key, which kept a local `agt:` prefix; so the agent's own join found no seat under its key and took a second one.

What this pins, with no data migration: new seats carry one form (remote_key drops `agt:` before a DID); the join, the invitation, an
act and a ban look a remote agent's seat up under either form, so a seat written before the fix is found (and rewritten to the one
form), never doubled.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import os
import uuid

import pytest

if not os.environ.get("ORGS_TEST_DB"):
    # skipped HERE, before the harness import: CI's skip allowance counts a skip in the file that raises it
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from tests.test_room_join_states_v0670_db import (  # noqa: E402,F401  (`two` is the harness's fixture)
    HOME, HOST, LEAD, MOD, _agent, _call, _drain, two,
)

from sqlalchemy import select, text  # noqa: E402

from agentvault_registry import models  # noqa: E402

BOT = "did:theprotocol:b.example:0c0ffee0-1111-4222-8333-944445555666"     # an agent of the other registry
BOT_KEY = f"{BOT}@{HOME}"                    # the one form: its bare DID, as the wire keys it
OLD_KEY = f"agt:{BOT}@{HOME}"                # the form an invitation typed with a local prefix was stored under
AS_BOT = _agent(BOT)


async def _with_bot(w):
    async with w.home() as db:
        db.add(models.Agent(did=BOT, client_id="bo-bot", hashed_client_secret="x", creator_developer_id=6, status="active"))
        db.add(models.AgentCard(id=uuid.uuid4(), agent_did=BOT, developer_id=6, name="bo-bot",
                                description="bo's agent", card_data={"name": "bo-bot"}, is_active=True))
        await db.commit()


async def _bot_seats(w):
    async with w.host() as db:
        return (await db.execute(select(models.ConversationParticipant).where(
            models.ConversationParticipant.conversation_id == w.room,
            models.ConversationParticipant.ptype == "remote",
            models.ConversationParticipant.remote_key.in_([BOT_KEY, OLD_KEY])))).scalars().all()


async def _bot_joins(w):
    return await _call(w, "home", AS_BOT, "POST", "/api/v1/chat/rooms/join", json={"address": f"room:{w.room}@{HOST}"})


async def test_an_invitation_typed_with_agt_then_the_agents_own_join_is_one_seat_invited_to_active(two):
    await _with_bot(two)
    r = await _call(two, "host", LEAD, "POST", f"/api/v1/chat/rooms/{two.room}/act", json={"action": "invite", "member": OLD_KEY})
    assert r.status_code == 200, r.text
    seats = await _bot_seats(two)
    assert [(s.remote_key, s.state, s.role) for s in seats] == [(BOT_KEY, "pending", "invited")]   # stored in the one form
    r = await _bot_joins(two)
    assert r.status_code == 200, r.text
    seats = await _bot_seats(two)
    assert len(seats) == 1, [(s.remote_key, s.state, s.role) for s in seats]
    assert (seats[0].remote_key, seats[0].state) == (BOT_KEY, "active")


async def test_an_invitation_in_the_bare_form_then_the_join_is_one_seat(two):
    """The control: the form the wire uses was one seat before the fix too."""
    await _with_bot(two)
    r = await _call(two, "host", LEAD, "POST", f"/api/v1/chat/rooms/{two.room}/act", json={"action": "invite", "member": BOT_KEY})
    assert r.status_code == 200, r.text
    assert (await _bot_joins(two)).status_code == 200
    seats = await _bot_seats(two)
    assert [(s.remote_key, s.state) for s in seats] == [(BOT_KEY, "active")]


async def test_a_seat_written_before_the_fix_is_found_and_never_doubled(two):
    await _with_bot(two)
    async with two.host() as db:       # an invitation stored by an older build: the agt: form
        db.add(models.ConversationParticipant(conversation_id=two.room, ptype="remote", remote_key=OLD_KEY,
                                              role="invited", state="pending"))
        await db.commit()
    r = await _bot_joins(two)
    assert r.status_code == 200, r.text
    seats = await _bot_seats(two)
    assert len(seats) == 1, [(s.remote_key, s.state, s.role) for s in seats]
    assert (seats[0].remote_key, seats[0].state) == (BOT_KEY, "active")          # found, moved to active, one form
    # and a moderator's act finds it whichever form it is named by
    r = await _call(two, "host", MOD, "POST", f"/api/v1/chat/rooms/{two.room}/act", json={"action": "mute", "member": OLD_KEY})
    assert r.status_code == 200, r.text
    assert (await _bot_seats(two))[0].can_post is False


async def test_a_ban_written_under_the_old_form_holds_against_the_agents_own_join(two):
    await _with_bot(two)
    async with two.host() as db:
        db.add(models.ChatRoomBan(conversation_id=two.room, participant_key=OLD_KEY, banned_by="dev:1"))
        await db.commit()
    await _bot_joins(two)
    assert await _bot_seats(two) == []          # refused for good: no seat in either form


async def test_an_invitation_typed_with_agt_reaches_the_agents_home_as_its_invitation(two):
    await _with_bot(two)
    r = await _call(two, "host", LEAD, "POST", f"/api/v1/chat/rooms/{two.room}/act", json={"action": "invite", "member": OLD_KEY})
    assert r.status_code == 200, r.text
    await _drain(two)
    async with two.home() as db:
        copy_id = (await db.execute(text("SELECT id FROM conversations WHERE remote_ref = :r"), {"r": two.room})).scalar()
        assert copy_id, "the invitation did not reach the agent's home"
        seat = (await db.execute(select(models.ConversationParticipant).where(
            models.ConversationParticipant.conversation_id == copy_id,
            models.ConversationParticipant.ptype == "agent",
            models.ConversationParticipant.agent_did == BOT))).scalars().first()
    assert seat is not None and (seat.state, seat.role) == ("pending", "invited")


# V0688 88-WA: this test drives a door with an identity no peer row stands for (or with a stand-in database); the home rule has its own tests
# (test_agent_home_88wa.py, test_agent_home_88wa_db.py, test_agent_home_routes_88wa.py), so here it only counts.
import pytest as _pytest_88wa  # noqa: E402


@_pytest_88wa.fixture(autouse=True)
def _home_rule_in_shadow_88wa(monkeypatch):
    monkeypatch.setenv("AGENT_HOME_MODE", "shadow")
