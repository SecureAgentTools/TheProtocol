"""V0689 89-CL: a name that comes in by an edit calls once.

A waiting reader reads new lines only, so the edit keeps the new names beside the old ones and the room says one line that names
them; that line wakes, pushes and stands in "For me" as any line that names somebody.
"""
from __future__ import annotations

import datetime
import types

from agentvault_registry import models
from agentvault_registry.services import chat_mentions as cm
from agentvault_registry.services import chat_service as cs

SCOUT = "did:theprotocol:eu.test:scout"
THEO = "did:theprotocol:eu.test:theo"
ROOM = types.SimpleNamespace(id="c1", kind="org", host_registry=None, last_seq=9, archived_at=None)


def _agent_entry(did, name):
    return {"key": cs.principal_key("agent", did), "ptype": "agent", "developer_id": None, "agent_did": did,
            "aliases": [("did", did), ("name", name)]}


def _msg(body="first words", mentions=None):
    return models.ChatMessage(id="m1", conversation_id="c1", seq=4, sender_ptype="developer", sender_id="4", kind="text",
                              body=body, mentions=mentions, client_ref="ref-m1-000001",
                              created_at=datetime.datetime(2026, 12, 26, 17, 5, tzinfo=datetime.timezone.utc))


def _roster(monkeypatch):
    async def _r(db, conversation_id, **k):
        return [_agent_entry(SCOUT, "Scout"), _agent_entry(THEO, "Theo")]
    monkeypatch.setattr(cm, "mention_roster", _r)


def _names(found):
    return [m["token"] for m in found]


async def test_a_name_that_comes_by_an_edit_is_new_once(monkeypatch):
    _roster(monkeypatch)
    msg = _msg()
    assert _names(await cm.newly_named(None, ROOM, msg, "@Scout look", "dev:4")) == ["Scout"]
    assert [m["token"] for m in msg.mentions] == ["Scout"]
    assert await cm.newly_named(None, ROOM, msg, "@Scout look again", "dev:4") == []
    assert await cm.newly_named(None, ROOM, msg, "no names now", "dev:4") == []
    assert await cm.newly_named(None, ROOM, msg, "@Scout back", "dev:4") == []          # taken out and put back: once
    assert _names(await cm.newly_named(None, ROOM, msg, "@Scout and @Theo", "dev:4")) == ["Theo"]
    assert [m["token"] for m in msg.mentions] == ["Scout", "Theo"]


async def test_the_editor_and_a_direct_chat_are_not_called(monkeypatch):
    _roster(monkeypatch)
    assert await cm.newly_named(None, ROOM, _msg(), "@Scout", cs.principal_key("agent", SCOUT)) == []
    dm = types.SimpleNamespace(id="c1", kind="dm")
    assert await cm.newly_named(None, dm, _msg(), "@Scout", "dev:4") == []


class _Db:
    def __init__(self):
        self.added, self.commits = [], 0

    def add(self, o):
        self.added.append(o)

    async def commit(self):
        self.commits += 1


def _edit_stubs(monkeypatch, msg, conv=ROOM, db=None):
    from agentvault_registry.services import chat_edits as ce
    from agentvault_registry.services import chat_fed_events as fev
    said = []

    async def _target(db, conversation_id, message_id, actor):
        return conv, types.SimpleNamespace(state="active"), msg

    async def _zero(*a, **k):
        return 0

    async def _none(*a, **k):
        return None

    def _call(conversation_id, message_id, new, editor_key, editor_name, rev):
        said.append((conversation_id, message_id, [x["token"] for x in new], editor_key, editor_name, rev, db and db.commits))

        async def _later():
            pass
        return _later()
    monkeypatch.setattr(cs, "_change_target", _target)
    monkeypatch.setattr(cs, "_edit_revs", _zero)
    monkeypatch.setattr(cs, "room_posting_gate", _none)
    monkeypatch.setattr(cs, "stated_name", _none)
    monkeypatch.setattr(ce, "refusal", lambda *a, **k: None)
    monkeypatch.setattr(fev, "publish", _none)
    monkeypatch.setattr(fev, "local_actor_key", _none)
    monkeypatch.setattr(cm, "call_named", _call)
    monkeypatch.setattr(cs, "spawn", lambda coro, what=None: coro.close())
    return said


async def test_an_edit_that_names_somebody_new_calls_them_after_it_is_stored(monkeypatch):
    _roster(monkeypatch)
    msg, db = _msg(), _Db()
    said = _edit_stubs(monkeypatch, msg, db=db)
    actor = cs.Actor("developer", developer_id=4, display_name="Dev Four")
    out, conv, changed = await cs.edit_message(db, "c1", "m1", actor, "@Theo please")
    assert changed is True and [m["token"] for m in out["mentions"]] == ["Theo"]
    assert said == [("c1", "m1", ["Theo"], "dev:4", "Dev Four", 1, 1)]
    await cs.edit_message(db, "c1", "m1", actor, "@Theo please, today")
    assert len(said) == 1                                        # the name is not new: no second call


async def test_control_an_edit_without_a_new_name_says_nothing(monkeypatch):
    _roster(monkeypatch)
    msg = _msg()
    said = _edit_stubs(monkeypatch, msg)
    await cs.edit_message(_Db(), "c1", "m1", cs.Actor("developer", developer_id=4), "other words")
    assert said == []


async def test_the_rooms_line_names_only_the_new_ones_and_is_delivered(monkeypatch):
    posted, delivered = [], []

    async def _insert(db, conv, my_row, sender, kind, body, card, client_ref, reply_to=None, **k):
        posted.append((sender.ptype, kind, body, card, client_ref, reply_to, k.get("rail_author"), k.get("rail_mentions")))
        return types.SimpleNamespace(id="line"), False

    async def _recipients(db, conv, sender):
        return [{"key": sender.key + "-others", "ptype": "developer"}]
    monkeypatch.setattr(cs, "insert_message", _insert)
    monkeypatch.setattr(cs, "serialize_message", lambda m: {"id": m.id, "kind": "system"})
    monkeypatch.setattr(cs, "recipients_snapshot", _recipients)
    monkeypatch.setattr(cs, "deliver", lambda *a, **k: delivered.append(a))
    new = [{"key": cs.principal_key("agent", THEO), "token": "Theo"}]
    await cm.say_named(None, ROOM, _msg(), new, "dev:4", "Dev Four", 2)
    (ptype, kind, body, card, ref, reply_to, rail, mentions), = posted
    assert (ptype, kind, body, rail, reply_to, ref) == ("system", "system", "room.named", True, None, "named-m1-2")
    assert mentions == new
    assert card == {"by": "dev:4", "by_name": "Dev Four", "action": "named", "target_name": "Theo", "message_id": "m1",
                    "message_seq": 4, "at": "2026-12-26T17:05:00+00:00"}
    assert delivered[0][3][0]["key"] == "dev:4-others" and delivered[0][4] == "Dev Four"


async def test_a_call_that_cannot_be_posted_leaves_the_edit_alone(monkeypatch):
    async def _broken(*a, **k):
        raise RuntimeError("no database")
    monkeypatch.setattr(cs, "insert_message", _broken)
    assert await cm.say_named(None, ROOM, _msg(), [{"key": "dev:5", "token": "x"}], "dev:4", "Dev", 1) is None


def test_the_line_reads_as_a_sentence_in_a_list_and_a_push():
    card = {"by_name": "Dev Four", "action": "named", "target_name": "Theo"}
    assert cs._system_sentence("room.named", card, "Room") == "Dev Four named Theo in an earlier message"
