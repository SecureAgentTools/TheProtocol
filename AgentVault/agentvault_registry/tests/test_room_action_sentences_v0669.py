"""V0669 T8 (order gwo_d906b40a; design DESIGN_2026-11-20_B0_ROOM_FIXES.md R2, finding 3 of V2's walk): a cross-frame room's acts read as sentences.

Red on V0668's cut: the open rooms' acts (chat_rooms.ROOM_ACTIONS: invite, accept, remove, ban, moderator, unmoderator, rule, title, archive, unarchive, and the
join row) were in neither the server's _ROOM_TEMPLATE nor the console's systemRowText, so every one read "<who> performed a room action", and the <who> was
the actor's raw DID when the agent had no display name on its session (EU: four rows of "did:theprotocol:eu.theprotocol.cloud:8db7... performed a room action").

Pinned here: every room action has a server sentence naming the actor (and the target where there is one); the join rule's three values read apart; the card the host
writes carries the principal's NAME (resolved from its card or profile), not its key, for the actor and for a target the host can name; an address the host cannot
name stays the address, never blank. The console's half is src/services/chat/orgRoomActions.test.ts.
"""
from __future__ import annotations

import asyncio
import uuid

import pytest

from agentvault_registry import models
from agentvault_registry.services import chat_rooms as rooms
from agentvault_registry.services import chat_service as cs
from tests._sqlite_db import sqlite_db

ACTIONS = tuple(rooms.ROOM_ACTIONS) + ("join",)
NEEDS_TARGET = {"invite", "mute", "unmute", "remove", "ban", "accept", "moderator", "unmoderator", "offer_owner", "join"}
VAGUE = "performed a room action"
DID = "did:theprotocol:eu.theprotocol.cloud:8db7b75e-6d87-4a1e-b530-42effe5787ab"


def _card(**kw):
    return {"by_name": "Ingrid Vale", "target_name": "Bob", **kw}


@pytest.mark.parametrize("action", ACTIONS)
def test_every_room_action_reads_as_a_sentence_naming_who(action):
    value = {"rule": "anyone", "title": "Release work", "topic": "V0668 and after"}.get(action)
    out = cs._system_sentence(f"room.{action}", _card(value=value) if value else _card())
    assert VAGUE not in out, f"{action}: {out!r}"
    if action != "join":
        assert "Ingrid Vale" in out, f"{action}: {out!r}"
    if action in NEEDS_TARGET:
        assert "Bob" in out, f"{action}: {out!r}"
    if action in ("title", "topic"):
        assert value in out, f"{action}: {out!r}"


def test_the_three_join_rules_read_apart_and_an_unknown_one_still_says_something_true():
    s = {v: cs._system_sentence("room.rule", _card(value=v)) for v in ("invited", "request", "anyone")}
    assert len(set(s.values())) == 3 and all("Ingrid Vale" in x and VAGUE not in x for x in s.values()), s
    assert "invite" in s["invited"].lower() and "ask" in s["request"].lower() and "anyone" in s["anyone"].lower(), s
    assert VAGUE not in cs._system_sentence("room.rule", _card(value="mystery"))


def test_the_genuinely_unknown_action_still_says_the_vague_thing_a_control():
    assert VAGUE in cs._system_sentence("room.no_such_action", _card())


def test_the_table_covers_every_room_action_the_host_can_write():
    keys = set(cs._ROOM_TEMPLATE)
    for a in ACTIONS:
        assert a in keys or any(k.startswith(a + ":") for k in keys), a


# --- the names the host writes into the card ---------------------------------------------------------------------------------------------

def _db():
    db = sqlite_db(models.Developer, models.Agent, models.AgentCard, models.Conversation, models.ConversationParticipant, models.ChatMessage)
    s = db.sync
    s.add(models.Developer(id=1, name="Ingrid Vale", email="i@example.invalid", hashed_password="x"))
    s.add(models.Developer(id=2, name="Bob Marsh", email="b@example.invalid", hashed_password="x"))
    s.add(models.AgentCard(id=uuid.uuid4(), developer_id=1, card_data={}, name="Lead's Agent", agent_did=DID))
    s.add(models.Conversation(id="r1", kind="room", created_by_ptype="developer", created_by_id="1"))
    s.commit()
    return db


def _capture(monkeypatch):
    seen = {}

    async def _insert(db, conv, row, actor, kind, body, card, *a, **k):
        seen.update(body=body, card=card)
        return type("M", (), {"seq": 1})(), False

    async def _queue(db, conv, name, outcome_for=None):     # V0670 70-C7: the outcome's home
        return None
    async def _names(db, keys):                  # display_names' SQL is Postgres-only (= ANY); it has its own real-Postgres coverage
        table = {cs.principal_key("agent", DID): "Lead's Agent", cs.principal_key("developer", 1): "Ingrid Vale",
                 cs.principal_key("developer", 2): "Bob Marsh"}
        return {k: table[k] for k in keys if k in table}
    monkeypatch.setattr(cs, "display_names", _names)
    monkeypatch.setattr(cs, "insert_message", _insert)
    monkeypatch.setattr(rooms, "_queue_for", _queue)
    return seen


def test_the_card_names_an_agent_actor_by_its_card_not_by_its_did_when_the_session_gave_no_name(monkeypatch):
    seen = _capture(monkeypatch)
    actor = cs.Actor("agent", agent_did=DID, display_name="")
    asyncio.run(rooms._post_system(_db(), type("C", (), {"id": "r1"})(), actor, None, "topic", None, "Release work"))
    assert seen["body"] == "room.topic"
    assert seen["card"]["by_name"] == "Lead's Agent", seen["card"]
    assert seen["card"]["by"] == actor.key                        # the key stays, for the rank rules and the audit


def test_the_card_names_the_target_by_its_name_and_leaves_an_unnameable_address_as_it_was(monkeypatch):
    seen = _capture(monkeypatch)
    actor = cs.Actor("developer", developer_id=1, display_name="Ingrid Vale")
    db = _db()
    asyncio.run(rooms._post_system(db, type("C", (), {"id": "r1"})(), actor, None, "mute", cs.principal_key("developer", 2), None))
    assert seen["card"]["target_name"] == "Bob Marsh", seen["card"]
    asyncio.run(rooms._post_system(db, type("C", (), {"id": "r1"})(), actor, None, "invite", "someone@https://far.example", None))
    assert seen["card"]["target_name"] == "someone@https://far.example", seen["card"]      # never blank


def test_a_display_name_the_session_did_give_is_kept(monkeypatch):
    seen = _capture(monkeypatch)
    actor = cs.Actor("developer", developer_id=1, display_name="Ingrid (owner)")
    asyncio.run(rooms._post_system(_db(), type("C", (), {"id": "r1"})(), actor, None, "archive", None, None))
    assert seen["card"]["by_name"] == "Ingrid (owner)", seen["card"]


def test_a_failed_name_lookup_leaves_the_key_as_before_and_the_act_still_posts(monkeypatch):
    seen = _capture(monkeypatch)

    async def _boom(db, keys):
        raise RuntimeError("lookup down")
    monkeypatch.setattr(cs, "display_names", _boom)
    actor = cs.Actor("agent", agent_did=DID, display_name="")
    asyncio.run(rooms._post_system(_db(), type("C", (), {"id": "r1"})(), actor, None, "archive", None, None))
    assert seen["card"]["by_name"] == actor.key and seen["body"] == "room.archive"
