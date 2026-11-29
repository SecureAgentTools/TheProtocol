"""V0670 70-C3 (order gwo_7844dc05): the room check of a code or content change reads membership and never seats anyone, on a
REAL Postgres through the REAL proposal route.

services/code_change_card.room_refusal (a code change's room, and a content change's through the same rule) asked
resolve_membership with its auto-join, so the CHECK seated the proposer's agent in the organization's room. It now asks with
seat=False: the proposal still takes the room, and the room's seats are what they were. The proposer's own post in the room is
the act that seats it.

RED before (main 5d5169dcb): the proposal left a conversation_participants row for the proposer's agent.

Skipped unless CODE_DISTRIBUTIONS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import os
import uuid

import pytest

DB = os.environ.get("CODE_DISTRIBUTIONS_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres database it may wipe: set CODE_DISTRIBUTIONS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from sqlalchemy import text  # noqa: E402

from tests.test_content_changes_v0667_db import PROP, world  # noqa: E402,F401  (the routes' own database fixture)

from agentvault_registry.services import chat_service as cs  # noqa: E402
from agentvault_registry.services import content_change_card as ccc  # noqa: E402


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.setattr(cs, "deliver", lambda *a, **k: None)
    monkeypatch.setattr(ccc, "refresh_soon", lambda cid: None)        # the card is the rail's own (its tests); here the check is


async def _proposer_and_room(w):
    """The member's agent as the route names it (did:a:<developer>), a real agent assigned to the line's organization, and the
    organization's room with nobody seated in it."""
    from agentvault_registry.models import Agent, Conversation
    did = f"did:a:{w.devs['member']}"
    async with w.maker() as s:
        s.add(Agent(did=did, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x",
                    creator_developer_id=w.devs["member"], status="active", enforcement_status="active",
                    organization_id=w.org))
        room = Conversation(id=str(uuid.uuid4()), kind="org", title="Lyceum builders", org_id=w.org,
                            created_by_ptype="developer", created_by_id=str(w.devs["owner"]))
        s.add(room)
        await s.commit()
        return did, room.id


async def _seats(w, room):
    async with w.maker() as s:
        return [tuple(r) for r in (await s.execute(text(
            "SELECT ptype, developer_id, agent_did, role, state FROM conversation_participants WHERE conversation_id = :c "
            "ORDER BY ptype, developer_id, agent_did"), {"c": room})).all()]


async def test_a_change_proposed_into_its_organizations_room_seats_nobody(world):
    w = world
    did, room = await _proposer_and_room(w)
    assert await _seats(w, room) == []
    r = await w.call("POST", "/api/v1/content-changes",
                     {**PROP, "kind": "console_text", "target": "landing.tagline", "content": {"text": "Quiet releases."},
                      "room_id": room}, as_="member")
    assert r.status_code in (200, 201), r.text
    async with w.maker() as s:
        named = (await s.execute(text("SELECT announce_conversation_id FROM content_changes WHERE id = :c"),
                                 {"c": r.json()["id"]})).scalar()
    assert named == room
    assert await _seats(w, room) == [], "the check seated the proposer's agent"


async def test_a_muted_seat_still_refuses_the_proposal_a_control(world):
    from agentvault_registry.models import ConversationParticipant
    w = world
    did, room = await _proposer_and_room(w)
    async with w.maker() as s:
        s.add(ConversationParticipant(conversation_id=room, ptype="agent", agent_did=did, role="member", state="active",
                                      can_post=False))
        await s.commit()
    before = await _seats(w, room)
    r = await w.call("POST", "/api/v1/content-changes",
                     {**PROP, "kind": "console_text", "target": "landing.tagline", "content": {"text": "Quiet releases."},
                      "room_id": room}, as_="member")
    assert r.status_code == 422 and "may not post in this room now" in r.text, r.text
    assert await _seats(w, room) == before
