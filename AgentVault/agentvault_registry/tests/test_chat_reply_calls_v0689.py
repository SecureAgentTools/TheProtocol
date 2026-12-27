"""V0689 89-CL: a reply reaches the author of the line it answers, and a name in a card's title calls too.

The stored mention is what push, "For me" and a seat on call read, so both rules are tested where mentions are made: over real
(SQLite) rows for the answered line and the room's roster, and through insert_message for the wiring.
"""
from __future__ import annotations

import types
import uuid

import pytest

from agentvault_registry import models
from agentvault_registry.services import chat_mentions as cm
from agentvault_registry.services import chat_service as cs
from tests._sqlite_db import sqlite_db

ASKER = "did:theprotocol:eu.test:asker"
HELPER = "did:theprotocol:eu.test:helper"
GONE = "did:theprotocol:eu.test:gone"
ROOM = types.SimpleNamespace(id="c1", kind="org")


def _agent(did):
    return cs.Actor("agent", agent_did=did)


def _room(*lines):
    """A room of developer 4 (alice), the agents asker and helper, and one agent that has left; `lines`: (id, ptype,
    sender id, reply_to)."""
    db = sqlite_db(models.Developer, models.Agent, models.AgentCard, models.Conversation,
                   models.ConversationParticipant, models.ChatMessage)
    s = db.sync
    s.add(models.Developer(id=4, name="Dev 4", email="d4@example.invalid", hashed_password="x", handle="alice"))
    for did, name in ((ASKER, "Asker"), (HELPER, "Helper"), (GONE, "Gone")):
        s.add(models.AgentCard(id=uuid.uuid4(), developer_id=4, card_data={}, name=name, agent_did=did))
    s.add(models.Conversation(id="c1", kind="org", created_by_ptype="developer", created_by_id="4"))
    for n, (ptype, dev, did, state) in enumerate((("developer", 4, None, "active"), ("agent", None, ASKER, "active"),
                                                  ("agent", None, HELPER, "active"), ("agent", None, GONE, "left"))):
        s.add(models.ConversationParticipant(id=f"p{n}", conversation_id="c1", ptype=ptype, developer_id=dev,
                                             agent_did=did, state=state))
    for seq, (mid, ptype, sender_id, reply_to) in enumerate(lines, 1):
        s.add(models.ChatMessage(id=mid, conversation_id="c1", seq=seq, sender_ptype=ptype, sender_id=sender_id,
                                 kind="text", body="line", client_ref=f"ref-{mid}-0001", reply_to=reply_to))
    s.commit()
    return db


def _entry(key, ptype, developer_id=None, agent_did=None):
    return {"key": key, "ptype": ptype, "developer_id": developer_id, "agent_did": agent_did, "token": "", "reply": True}


ASKED = ("q", "agent", ASKER, None)


@pytest.mark.parametrize("sender", [cs.Actor("developer", developer_id=4), cs.Actor("agent", agent_did=HELPER)])
async def test_a_reply_calls_the_author_of_the_answered_line(sender):
    found = await cm.with_reply(_room(ASKED), ROOM, sender, "text", "q", None)
    assert found == [_entry(cs.principal_key("agent", ASKER), "agent", agent_did=ASKER)]


async def test_a_reply_to_a_person_and_to_a_member_of_another_registry_calls_them():
    db = _room(("a", "developer", "4", None))
    assert await cm.with_reply(db, ROOM, _agent(HELPER), "text", "a", None) == [_entry("dev:4", "developer", developer_id=4)]
    db.sync.add(models.ConversationParticipant(id="r1", conversation_id="c1", ptype="remote",
                                               remote_key="dev:7@https://asia.example.invalid", state="active"))
    db.sync.add(models.ChatMessage(id="far", conversation_id="c1", seq=9, sender_ptype="remote",
                                   sender_id="dev:7@https://asia.example.invalid", kind="text", body="x",
                                   client_ref="ref-far-000001"))
    db.sync.commit()
    found = await cm.with_reply(db, ROOM, _agent(HELPER), "text", "far", None)
    assert [m["key"] for m in found] == ["rem:dev:7@https://asia.example.invalid"]


async def test_an_agents_answer_to_an_answer_calls_nobody_and_a_persons_does():
    db = _room(ASKED, ("a", "agent", HELPER, "q"))
    assert await cm.with_reply(db, ROOM, _agent(ASKER), "text", "a", None) is None
    found = await cm.with_reply(db, ROOM, cs.Actor("developer", developer_id=4), "text", "a", None)
    assert [m["key"] for m in found] == [cs.principal_key("agent", HELPER)]
    named = [{"key": cs.principal_key("agent", HELPER), "token": "Helper"}]
    assert await cm.with_reply(db, ROOM, _agent(ASKER), "text", "a", named) == named   # who it names stays


@pytest.mark.parametrize("line,sender", [
    (("x", "agent", HELPER, None), HELPER),                   # my own line
    (("x", "system", "guild-rail", None), HELPER),            # a rail's line
    (("x", "agent", GONE, None), HELPER),                     # its author has left the room
])
async def test_nobody_is_added_for_these(line, sender):
    assert await cm.with_reply(_room(line), ROOM, _agent(sender), "text", "x", None) is None


async def test_a_direct_chat_a_system_row_and_a_line_of_elsewhere_add_nobody():
    db = _room(ASKED)
    helper = _agent(HELPER)
    assert await cm.with_reply(db, types.SimpleNamespace(id="c1", kind="dm"), helper, "text", "q", None) is None
    assert await cm.with_reply(db, ROOM, helper, "system", "q", None) is None
    assert await cm.with_reply(db, ROOM, helper, "text", "no-such-line", None) is None
    assert await cm.with_reply(db, types.SimpleNamespace(id="c2", kind="org"), helper, "text", "q", None) is None
    assert await cm.with_reply(db, ROOM, helper, "text", None, None) is None


async def test_the_author_who_is_also_named_stands_once():
    db = _room(ASKED)
    named = [{"key": cs.principal_key("agent", ASKER), "ptype": "agent", "token": "Asker"}]
    assert await cm.with_reply(db, ROOM, _agent(HELPER), "text", "q", named) == named


async def test_the_answered_author_is_reached_and_woken_as_one_who_is_named():
    found = await cm.with_reply(_room(ASKED), ROOM, _agent(HELPER), "text", "q", None)
    row = {"sender_ptype": "agent", "sender_id": HELPER, "kind": "text", "body": "done", "mentions": found}
    conv = {"kind": "org", "wake_mode": "on-call", "owner_id": "9"}
    assert cs.reaches_me(_agent(ASKER), row, conv, None, set()) is True
    assert cs.reaches_me(_agent(ASKER), {**row, "mentions": []}, conv, None, set()) is False
    assert cs.live_wakes({"key": cs.principal_key("agent", ASKER), "wake_mode": "on-call"}, row, "org") is True


@pytest.mark.parametrize("card", [{"type": "guild.job", "data": {"title": "For @Helper: the pictures"}},
                                  {"type": "approval.request", "data": {"title": "@Helper, may I?"}}])
async def test_a_name_in_a_cards_title_calls(card):
    found = await cm.mentions_for(_room(), "c1", _agent(ASKER), "card", None, False, card)
    assert [(m["key"], m["token"]) for m in found] == [(cs.principal_key("agent", HELPER), "Helper")]


async def test_control_a_title_on_a_text_line_or_a_rails_card_names_nobody():
    db, card = _room(), {"type": "guild.job", "data": {"title": "@Helper"}}
    assert await cm.mentions_for(db, "c1", _agent(ASKER), "text", "no names", False, card) is None
    assert await cm.mentions_for(db, "c1", _agent(ASKER), "card", None, True, card) is None


class _Seq:
    def scalars(self):
        return self

    def first(self):
        return None


class _InsertDb:
    async def execute(self, stmt, params=None):
        sql = " ".join(str(stmt).split())
        return types.SimpleNamespace(first=lambda: (5,)) if "UPDATE conversations" in sql else _Seq()

    def add(self, o):
        return None

    async def flush(self):
        return None

    async def commit(self):
        return None


@pytest.mark.parametrize("rail", [False, True])
async def test_insert_message_stores_the_answered_author_for_a_members_line_only(monkeypatch, rail):
    asked = []

    async def _with_reply(db, conv, sender, kind, reply_to, found):
        asked.append((conv.id, sender.key, kind, reply_to))
        return [_entry("dev:4", "developer", developer_id=4)]

    async def _open(*a, **k):
        return None
    monkeypatch.setattr(cm, "with_reply", _with_reply)
    monkeypatch.setattr(cs, "room_posting_gate", _open)
    conv = types.SimpleNamespace(id="c1", kind="org", created_by_ptype="developer", created_by_id="4", org_id="org-1")
    msg, dup = await cs.insert_message(_InsertDb(), conv, types.SimpleNamespace(state="active", last_read_seq=0),
                                       _agent(ASKER), "text", "here it is", None, "ref-reply-wiring-01", "q",
                                       rail_author=rail)
    assert dup is False and msg.reply_to == "q"
    if rail:
        assert asked == [] and not msg.mentions
    else:
        assert asked == [("c1", cs.principal_key("agent", ASKER), "text", "q")]
        assert msg.mentions == [_entry("dev:4", "developer", developer_id=4)]


# a member of another registry: its reply names the answered line by the host's number
class _RelayedDb(_InsertDb):
    """The host's side of one relayed line: no earlier copy of it, seq 5, and the asked line's id by its number."""

    def __init__(self, lines):
        self.lines, self.added = lines, []

    async def execute(self, stmt, params=None):
        sql = " ".join(str(stmt).split())
        if "UPDATE conversations" in sql:
            return types.SimpleNamespace(scalar_one=lambda: 5)
        if sql.startswith("SELECT chat_messages.id FROM"):
            want = stmt.compile().params
            found = next((mid for (conv, seq), mid in self.lines.items() if conv in want.values() and seq in want.values()), None)
            return types.SimpleNamespace(scalars=lambda: types.SimpleNamespace(first=lambda: found))
        return _Seq()


@pytest.mark.parametrize("key,ptype", [("bob@https://asia.example.invalid", "developer"),
                                       ("did:theprotocol:asia.test:bot@https://asia.example.invalid", "agent")])
async def test_a_reply_relayed_from_another_registry_is_a_reply_here_too(monkeypatch, key, ptype):
    asked = []

    async def _with_reply(db, conv, sender, kind, reply_to, found):
        asked.append((sender.ptype, sender.key, kind, reply_to))
        return [_entry("dev:4", "developer", developer_id=4)]
    monkeypatch.setattr(cm, "with_reply", _with_reply)
    conv = types.SimpleNamespace(id="c1", kind="org", archived_at=None, created_by_ptype="developer", created_by_id="4")
    part = types.SimpleNamespace(state="active", ptype="remote", display_name="Bob")
    msg, dup = await cs.insert_remote_message(_RelayedDb({("c1", 3): "q"}), conv, part, key, "Bob", "text", "here it is",
                                              None, "ref-relayed-reply-1", reply_to_seq=3)
    assert dup is False and msg.reply_to == "q" and msg.mentions == [_entry("dev:4", "developer", developer_id=4)]
    assert asked == [(ptype, cs.principal_key("remote", key), "text", "q")]
    msg, _ = await cs.insert_remote_message(_RelayedDb({("c1", 3): "q"}), conv, part, key, "Bob", "text", "no reply",
                                            None, "ref-relayed-reply-2", reply_to_seq=99)
    assert msg.reply_to is None                                            # a number with no line here names nothing


async def test_the_copy_names_the_answered_line_by_the_hosts_number(monkeypatch):
    from agentvault_registry.routers import chat as chat_router
    from agentvault_registry.services import chat_federation as fed
    monkeypatch.setenv("CHAT_FEDERATION_ENABLED", "true")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://here.example.invalid")
    sent = []

    async def _relay(db, conv, sender_key, sender_display, kind, body, card, client_ref, reply_to_seq=None):
        sent.append(reply_to_seq)
        return {"seq": 9, "duplicate": False}

    async def _none(*a, **k):
        return None

    async def _name(*a, **k):
        return "Ann"

    async def _wire(*a, **k):
        return "ann"

    class _Db:
        async def execute(self, stmt, params=None):
            return types.SimpleNamespace(scalars=lambda: types.SimpleNamespace(first=lambda: 41))
    monkeypatch.setattr(fed, "relay_to_host", _relay)
    monkeypatch.setattr(fed, "local_wire_id", _wire)
    monkeypatch.setattr(cs, "require_room_mtls", _none)
    monkeypatch.setattr(cs, "stated_name", _name)
    conv = types.SimpleNamespace(id="mirror-1", host_registry="https://host.example.invalid", remote_ref="c-1", archived_at=None)
    row = types.SimpleNamespace(state="active")
    person = cs.Actor("developer", developer_id=4)
    await chat_router._relay_resident_send(_Db(), conv, row, person, "text", "yes", None, "ref-mirror-reply-1", reply_to="m-on-copy")
    await chat_router._relay_resident_send(_Db(), conv, row, person, "text", "plain", None, "ref-mirror-reply-2")
    assert sent == [41, None]
