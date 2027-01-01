"""90-ER: an erased line is wiped on every registry that has the room. Two registries on a REAL Postgres, through their real routes:
the host's queue delivers to the other's federation route (the harness of test_room_join_states_v0670_db).

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE."""
from __future__ import annotations

import datetime
import os
import uuid
from types import SimpleNamespace

import pytest

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from tests.test_room_join_states_v0670_db import (  # noqa: E402,F401  (`two` is the harness's fixture)
    ADA, ADA_KEY, HOME, HOST, LEAD, MAX, MOD, _ask_from_home, _call, _drain, _say, two,
)

from sqlalchemy import select, text  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import chat_erase, chat_fed_events as fev  # noqa: E402
from agentvault_registry.services import chat_federation as fed  # noqa: E402
from agentvault_registry.services import chat_service as cs  # noqa: E402

WORD = "zyxmarker"
NOTICES = ("CREATE TABLE notification_log (id bigserial PRIMARY KEY, developer_id integer NOT NULL, type_key varchar(80) NOT NULL, "
           "message text, created_at timestamptz NOT NULL DEFAULT now())",
           "CREATE TABLE notification_feed (id bigserial PRIMARY KEY, developer_id integer NOT NULL, type_key varchar(80) NOT NULL, "
           "body text, created_at timestamptz NOT NULL DEFAULT now())")
OLD_EVENTS = ("edit", "delete", "reaction", "pin", "room")           # what a registry of an earlier release knows


@pytest.fixture
async def pair(two, monkeypatch):
    """Ada, who lives on the other registry, is a member of the lead's room; both registries have the notice tables."""
    for maker in (two.host, two.home):
        async with maker() as db:
            for ddl in NOTICES:
                await db.execute(text(ddl))
            await db.commit()
    head = await _ask_from_home(two)
    r = await _call(two, "host", MOD, "POST", f"/api/v1/chat/rooms/{two.room}/act", json={"action": "accept", "member": ADA_KEY})
    assert r.status_code == 200, r.text
    await _drain(two)
    two.copy = head["conversation_id"]
    pushed = []
    monkeypatch.setattr(cs, "deliver", lambda conv_id, kind, payload, *a, **k: pushed.append((conv_id, payload.get("body"))))
    two.pushed = pushed
    return two


async def _lines(maker, conv_id):
    async with maker() as db:
        return (await db.execute(select(models.ChatMessage).where(models.ChatMessage.conversation_id == conv_id,
                                                                 models.ChatMessage.kind == "text")
                                 .order_by(models.ChatMessage.seq))).scalars().all()


async def _copy_of(w, line):
    async with w.host() as db:
        seq = (await db.get(models.ChatMessage, line["id"])).seq
    async with w.home() as db:
        return (await db.execute(select(models.ChatMessage).where(
            models.ChatMessage.conversation_id == w.copy, models.ChatMessage.remote_seq == seq))).scalars().one_or_none()


async def _words_left(maker):
    """Where the word still stands on one registry: the tables a line's words travel through."""
    out = []
    async with maker() as db:
        for table in ("chat_messages", "chat_message_edits", "chat_federation_outbox", "conversations", "notification_log"):
            n = (await db.execute(text(f"SELECT count(*) FROM {table} t WHERE CAST(t.* AS text) LIKE '%{WORD}%'"))).scalar_one()
            if n:
                out.append(table)
    return out


async def _erase(w, registry, who, conv, message_id, reason="secret"):
    return await _call(w, registry, who, "POST", f"/api/v1/chat/conversations/{conv}/messages/{message_id}/erase", json={"reason": reason})


async def _edit(w, who, line, body):
    r = await _call(w, "host", who, "PUT", f"/api/v1/chat/conversations/{w.room}/messages/{line['id']}", json={"body": body})
    assert r.status_code == 200, r.text


async def _history(w, line):
    r = await _call(w, "host", LEAD, "GET", f"/api/v1/chat/conversations/{w.room}/messages/{line['id']}/history")
    assert r.status_code == 200, r.text
    return r.json()


async def test_the_copy_is_wiped_and_the_host_says_so(pair, monkeypatch):
    heard = []

    async def _hear(conv_id, kind, payload, recipients, name, *, sender_owner_dev_id=None, event="", wake=True):
        heard.append((conv_id, event, payload.get("body"), (payload.get("erased") or {}).get("by")))

    monkeypatch.setattr(cs, "fan_out_card_update", _hear)
    line = await _say(pair, MAX, f"{WORD} first")
    await _edit(pair, MAX, line, f"{WORD} second")
    await _drain(pair)
    assert (await _copy_of(pair, line)).body == f"{WORD} second" and "chat_message_edits" in await _words_left(pair.home)

    heard.clear()
    r = await _erase(pair, "host", MAX, pair.room, line["id"])
    assert r.status_code == 200, r.text
    assert r.json()["copies"] == [{"registry": HOME, "state": "waiting"}]
    assert (await _drain(pair))["failed"] == 0
    assert (pair.copy, "chat.message_deleted", None, "author") in heard, heard    # the copy's members hear it live
    assert await _words_left(pair.host) == [] and await _words_left(pair.home) == []
    copy = await _copy_of(pair, line)
    assert (copy.body, copy.erased_as, copy.erase_reason, copy.deleted_at is not None) == (None, "author", "secret", True)
    assert (await _history(pair, line))["erased"]["copies"] == [{"registry": HOME, "state": "erased"}]
    assert (await _drain(pair))["considered"] == 0                     # nothing is sent twice


async def test_a_copy_that_was_away_gets_the_mark_and_never_a_word(pair):
    line = await _say(pair, MAX, f"{WORD} not delivered yet")
    await _edit(pair, MAX, line, f"{WORD} nor this")
    assert (await _erase(pair, "host", LEAD, pair.room, line["id"], reason="insult")).status_code == 200
    pair.pushed.clear()
    drained = await _drain(pair)
    assert (drained["failed"], drained["dead"]) == (0, 0), drained
    copy = await _copy_of(pair, line)
    assert (copy.body, copy.erased_as, copy.erase_reason, copy.mentions) == (None, "owner", "insult", None)
    async with pair.home() as db:
        assert (await db.get(models.Conversation, pair.copy)).last_preview == ""
    assert await _words_left(pair.home) == []
    assert not [p for p in pair.pushed if p[0] == pair.copy], "a line erased on the way was pushed as a new one"


async def test_a_registry_of_an_earlier_release_takes_the_line_back_and_the_mark_says_so(pair, monkeypatch):
    line = await _say(pair, MAX, f"{WORD} on an old copy")
    await _drain(pair)
    monkeypatch.setattr(fev, "EVENT_TYPES", OLD_EVENTS)          # the real receive_event answers 422 for what it does not know
    assert (await _erase(pair, "host", MAX, pair.room, line["id"])).status_code == 200
    first = await _drain(pair)
    assert (first["dead"], first["delivered"]) == (0, 0), first
    assert (await _history(pair, line))["erased"]["copies"] == [{"registry": HOME, "state": "waiting"}]
    second = await _drain(pair)
    assert (second["delivered"], second["dead"]) == (1, 0), second
    copy = await _copy_of(pair, line)
    assert copy.deleted_at is not None and copy.erased_at is None
    assert "chat_message_edits" in await _words_left(pair.home), "an old registry keeps the text of a line taken back"
    assert (await _history(pair, line))["erased"]["copies"] == [{"registry": HOME, "state": "taken_back"}]


async def test_an_edit_that_still_waited_does_not_hold_back_the_take_back(pair, monkeypatch):
    line = await _say(pair, MAX, f"{WORD} delivered")
    await _drain(pair)
    await _edit(pair, MAX, line, f"{WORD} an edit still waiting")
    monkeypatch.setattr(fev, "EVENT_TYPES", OLD_EVENTS)
    assert (await _erase(pair, "host", MAX, pair.room, line["id"])).status_code == 200
    for _ in range(3):
        drained = await _drain(pair)
        assert drained["dead"] == 0, drained
    copy = await _copy_of(pair, line)
    assert copy.deleted_at is not None, "the take-back did not arrive behind the emptied edit"
    assert copy.body == f"{WORD} delivered"                             # the emptied edit changed nothing there
    assert (await _history(pair, line))["erased"]["copies"] == [{"registry": HOME, "state": "taken_back"}]


async def test_a_member_of_the_copy_asks_the_host_for_their_own_line(pair):
    async with pair.home() as db:
        before = len(await _lines(pair.home, pair.copy))
    r = await _call(pair, "home", ADA, "POST", f"/api/v1/chat/conversations/{pair.copy}/messages",
                    json={"kind": "text", "body": f"{WORD} from the other registry", "client_ref": f"ref-{uuid.uuid4().hex}"})
    assert r.status_code == 201, r.text
    await _drain(pair)
    mine = (await _lines(pair.home, pair.copy))[before]
    theirs = await _say(pair, MAX, f"{WORD} not hers")
    await _drain(pair)
    not_hers = await _copy_of(pair, theirs)

    refused = await _erase(pair, "home", ADA, pair.copy, not_hers.id)
    assert refused.status_code == 403, refused.text
    assert (await _copy_of(pair, theirs)).body == f"{WORD} not hers"

    r = await _erase(pair, "home", ADA, pair.copy, mine.id, reason="personal_data")
    assert r.status_code == 200, r.text
    assert (r.json()["message"]["body"], r.json()["message"]["erased"]["by"], r.json()["copies"]) == (None, "author", [])
    at_host = [m for m in await _lines(pair.host, pair.room) if m.sender_id == ADA_KEY]
    assert [(m.body, m.erased_as, m.erase_reason) for m in at_host] == [(None, "author", "personal_data")]
    await _drain(pair)                                           # the host's own event comes back and changes nothing
    async with pair.home() as db:
        records = (await db.execute(select(models.ChatMessage).where(models.ChatMessage.id == mine.id))).scalars().one()
    assert (records.body, records.erased_as, records.erase_reason) == (None, "author", "personal_data")
    assert (await _erase(pair, "home", ADA, pair.copy, mine.id)).status_code == 409


async def test_a_muted_member_and_an_archived_room_do_not_keep_a_line(pair):
    r = await _call(pair, "home", ADA, "POST", f"/api/v1/chat/conversations/{pair.copy}/messages",
                    json={"kind": "text", "body": f"{WORD} then muted", "client_ref": f"ref-{uuid.uuid4().hex}"})
    assert r.status_code == 201, r.text
    await _drain(pair)
    mine = [m for m in await _lines(pair.home, pair.copy) if m.body == f"{WORD} then muted"][0]
    for maker, conv in ((pair.host, pair.room), (pair.home, pair.copy)):
        async with maker() as db:
            await db.execute(text("UPDATE conversations SET archived_at = now() WHERE id = :c"), {"c": conv})
            await db.execute(text("UPDATE conversation_participants SET can_post = false WHERE conversation_id = :c"), {"c": conv})
            await db.commit()
    r = await _erase(pair, "home", ADA, pair.copy, mine.id)
    assert r.status_code == 200, r.text
    assert [m.body for m in await _lines(pair.host, pair.room) if m.sender_id == ADA_KEY] == [None]


async def test_a_host_of_an_earlier_release_is_said_so(pair, monkeypatch):
    r = await _call(pair, "home", ADA, "POST", f"/api/v1/chat/conversations/{pair.copy}/messages",
                    json={"kind": "text", "body": f"{WORD} stays", "client_ref": f"ref-{uuid.uuid4().hex}"})
    assert r.status_code == 201, r.text
    await _drain(pair)
    mine = [m for m in await _lines(pair.home, pair.copy) if m.body == f"{WORD} stays"][0]

    async def _unknown(db, req, peer):
        raise cs.ChatError(422, "a resident may ask for: edit, delete, reaction, pin (not 'erase')")

    monkeypatch.setattr(fev, "host_apply_relayed", _unknown)
    r = await _erase(pair, "home", ADA, pair.copy, mine.id)
    assert r.status_code == 409 and "take your line back" in r.text, r.text
    assert [m.body for m in await _lines(pair.home, pair.copy) if m.id == mine.id] == [f"{WORD} stays"]


async def test_the_hosts_event_that_comes_first_is_not_applied_twice(pair, monkeypatch):
    """The host's queue can reach the copy while the member's own request is still waiting for the host's answer."""
    r = await _call(pair, "home", ADA, "POST", f"/api/v1/chat/conversations/{pair.copy}/messages",
                    json={"kind": "text", "body": f"{WORD} twice", "client_ref": f"ref-{uuid.uuid4().hex}"})
    assert r.status_code == 201, r.text
    await _drain(pair)
    mine = [m for m in await _lines(pair.home, pair.copy) if m.body == f"{WORD} twice"][0]
    relay, records, real = fev.relay_change, [], chat_erase._record

    async def _relay_then_the_event(db, conv, actor, message, etype, **fields):
        answer = await relay(db, conv, actor, message, etype, **fields)
        await _drain(pair)
        return answer

    async def _count(db, msg, **kw):
        records.append((msg.conversation_id, kw["actor_type"]))
        await real(db, msg, **kw)

    monkeypatch.setattr(fev, "relay_change", _relay_then_the_event)
    monkeypatch.setattr(chat_erase, "_record", _count)
    r = await _erase(pair, "home", ADA, pair.copy, mine.id, reason="mistake")
    assert r.status_code == 200, r.text
    assert (r.json()["message"]["body"], r.json()["message"]["erased"]["reason"]) == (None, "mistake")
    assert [c for c in records if c[0] == pair.copy] == [(pair.copy, "registry")], records


async def test_an_administrators_erase_names_nobody_on_the_other_registry(pair):
    line = await _say(pair, MAX, f"{WORD} for the administrator")
    await _drain(pair)
    root = {"kind": "developer", "developer": SimpleNamespace(id=9, name="root", handle="root", email="root@example.org", is_admin=True)}
    r = await _erase(pair, "host", root, pair.room, line["id"], reason="insult")
    assert r.status_code == 200, r.text
    await _drain(pair)
    copy = await _copy_of(pair, line)
    assert (copy.body, copy.erased_as, copy.erased_by) == (None, "admin", "https://a.example")


async def test_a_person_asks_the_host_in_their_own_agents_name(pair, monkeypatch):
    """The host knows such a line by the agent, so the agent is who has to ask for it there; the person is who is recorded."""
    agent, mid = "did:theprotocol:b.example:0000000b-0000-4000-8000-00000000000b", str(uuid.uuid4())
    asked, records, real = [], [], chat_erase._record
    async with pair.home() as db:
        db.add(models.Agent(did=agent, client_id="ada-agent", hashed_client_secret="x", creator_developer_id=5, status="active"))
        conv = await db.get(models.Conversation, pair.copy)
        db.add(models.ChatMessage(id=mid, conversation_id=pair.copy, seq=int(conv.last_seq or 0) + 1, sender_ptype="agent",
                                  sender_id=agent, kind="text", body=f"{WORD} by Ada's agent", client_ref=mid,
                                  created_at=cs.message_clock()))
        await db.commit()

    async def _relay(db, conv, actor, message, etype, **fields):
        asked.append((actor.ptype, actor.sender_id, etype, fields.get("reason")))
        return {"message": {"erased": {"by": "author", "at": cs.message_clock().isoformat(), "reason": "secret"}}}

    async def _count(db, msg, **kw):
        records.append((kw["actor_type"], str(kw["actor_id"]), kw.get("for_agent")))
        await real(db, msg, **kw)

    monkeypatch.setattr(fev, "relay_change", _relay)
    monkeypatch.setattr(chat_erase, "_record", _count)
    r = await _erase(pair, "home", ADA, pair.copy, mid)
    assert r.status_code == 200, r.text
    assert asked == [("agent", agent, "erase", "secret")]
    assert records == [("developer", "5", agent)]


async def test_the_host_judges_a_residents_request_by_itself(pair, monkeypatch):
    r = await _call(pair, "home", ADA, "POST", f"/api/v1/chat/conversations/{pair.copy}/messages",
                    json={"kind": "text", "body": f"{WORD} to judge", "client_ref": f"ref-{uuid.uuid4().hex}"})
    assert r.status_code == 201, r.text
    await _drain(pair)
    line = [m for m in await _lines(pair.host, pair.room) if m.sender_id == ADA_KEY][-1]

    async def _ask(reason):
        async with pair.host() as db:
            conv = await db.get(models.Conversation, pair.room)
            msg = await chat_erase._locked(db, conv.id, line.id)
            with pytest.raises(cs.ChatError) as refused:
                await chat_erase.erase_for_member(db, conv, msg, ADA_KEY, reason)
        return refused.value.status_code

    assert await _ask("because I say so") == 422

    async def _open(db, conv, msg):
        return True

    monkeypatch.setattr(chat_erase, "disputed", _open)
    assert await _ask("secret") == 409
    assert [m.body for m in await _lines(pair.host, pair.room) if m.id == line.id] == [f"{WORD} to judge"]


def test_a_hosts_word_outside_the_two_lists_is_not_stored():
    mark = chat_erase.wire_mark({"as": "somebody else", "reason": "the password was hunter2", "at": None}, "https://a.example")
    assert (mark["as_"], mark["reason"]) == ("admin", "other")


def test_only_an_unknown_event_turns_into_a_take_back():
    payload = {"event": {"type": "erase", "message_seq": 4}}
    assert chat_erase.taken_back_instead(payload, "503: the registry is restarting") is None
    assert chat_erase.taken_back_instead(payload, "422: unknown event type 'erase'")["event"] == \
        {"type": "delete", "message_seq": 4, "was": "erase"}
    assert chat_erase.taken_back_instead({"event": {"type": "edit"}}, "422: unknown event type 'erase'") is None


async def test_a_line_its_author_no_longer_sees_is_still_theirs_to_erase(pair):
    r = await _call(pair, "home", ADA, "POST", f"/api/v1/chat/conversations/{pair.copy}/messages",
                    json={"kind": "text", "body": f"{WORD} out of sight", "client_ref": f"ref-{uuid.uuid4().hex}"})
    assert r.status_code == 201, r.text
    await _drain(pair)
    mine = [m for m in await _lines(pair.home, pair.copy) if m.body == f"{WORD} out of sight"][0]
    async with pair.host() as db:
        seat = (await db.execute(select(models.ConversationParticipant).where(
            models.ConversationParticipant.conversation_id == pair.room, models.ConversationParticipant.remote_key == ADA_KEY))).scalars().first()
        seat.hidden_before_seq = 10_000
        await db.commit()
    r = await _erase(pair, "home", ADA, pair.copy, mine.id)
    assert r.status_code == 200, r.text
    assert [m.body for m in await _lines(pair.host, pair.room) if m.sender_id == ADA_KEY] == [None]


async def test_a_line_that_arrives_after_its_erase_is_stored_as_the_mark(pair):
    line = await _say(pair, MAX, f"{WORD} late")
    r = await _erase(pair, "host", MAX, pair.room, line["id"], reason="mistake")
    assert r.status_code == 200, r.text
    async with pair.host() as db:        # the erase event is held back: what the copy stores comes from the line's own delivery
        await db.execute(text("UPDATE chat_federation_outbox SET next_attempt_at = now() + interval '1 day' "
                              "WHERE payload->'event'->>'type' = 'erase'"))
        await db.commit()
    await _drain(pair)
    copy = await _copy_of(pair, line)
    assert (copy.body, copy.erased_as, copy.erase_reason) == (None, "author", "mistake")
    async with pair.home() as db:
        assert (await db.get(models.Conversation, pair.copy)).last_preview == ""


async def test_a_line_older_than_a_copys_first_member_is_not_sent_there(two, monkeypatch):
    for maker in (two.host, two.home):
        async with maker() as db:
            for ddl in NOTICES:
                await db.execute(text(ddl))
            await db.commit()
    monkeypatch.setattr(cs, "deliver", lambda *a, **k: None)
    old = await _say(two, MAX, f"{WORD} before anybody of the other registry was here")
    head = await _ask_from_home(two)
    r = await _call(two, "host", MOD, "POST", f"/api/v1/chat/rooms/{two.room}/act", json={"action": "accept", "member": ADA_KEY})
    assert r.status_code == 200, r.text
    await _drain(two)
    two.copy = head["conversation_id"]
    assert await _copy_of(two, old) is None
    r = await _erase(two, "host", MAX, two.room, old["id"])
    assert r.status_code == 200 and r.json()["copies"] == [], r.text
    new = await _say(two, MAX, "a new line after the erase")
    await _drain(two)
    assert await _copy_of(two, new) is not None, "the room stands still on the other registry"


@pytest.mark.parametrize("earlier", [False, True], ids=["this-release", "earlier-release"])
async def test_a_line_that_was_queued_and_never_arrived_holds_nothing(pair, monkeypatch, earlier):
    line = await _say(pair, MAX, f"{WORD} on its way for good")
    async with pair.host() as db:                              # every try used up before it got there
        await db.execute(text("UPDATE chat_federation_outbox SET attempts = 12 WHERE seq = :q AND event_id IS NULL"),
                         {"q": line["seq"]})
        await db.commit()
    if earlier:
        real = fev.receive_event

        async def _earlier(db, envelope, peer):
            # an earlier release knows no erase, and asks for a change of a line it does not hold to be sent again
            if (envelope.get("event") or {}).get("type") == "delete":
                raise cs.ChatError(503, "the message this event is about has not been delivered here yet")
            return await real(db, envelope, peer)

        monkeypatch.setattr(fev, "receive_event", _earlier)
        monkeypatch.setattr(fev, "EVENT_TYPES", OLD_EVENTS)
    r = await _erase(pair, "host", MAX, pair.room, line["id"])
    assert r.status_code == 200 and r.json()["copies"] == [{"registry": HOME, "state": "waiting"}], r.text
    for _ in range(3):
        await _drain(pair)
    assert (await _history(pair, line))["erased"]["copies"] == [{"registry": HOME, "state": "erased"}]
    new = await _say(pair, MAX, "the room goes on")
    await _drain(pair)
    assert await _copy_of(pair, new) is not None


async def _queue(pair, sql, **params):
    async with pair.host() as db:
        rows = (await db.execute(text(sql), params))
        out = rows.all() if rows.returns_rows else None
        await db.commit()
    return out


async def test_an_erase_waits_for_a_registry_that_is_away_and_gives_up_after_ninety_days(pair, monkeypatch):
    real = fed._post_envelope

    async def _away(target, kwargs, headers, payload):
        if (payload.get("event") or {}).get("type") == "erase":
            return False, "ConnectError: the registry sleeps"
        return await real(target, kwargs, headers, payload)

    mine = "payload->'event'->>'type' = 'erase' AND delivered_at IS NULL AND dropped_at IS NULL"
    line = await _say(pair, MAX, f"{WORD} while they sleep")
    await _drain(pair)
    monkeypatch.setattr(fed, "_post_envelope", _away)
    assert (await _erase(pair, "host", MAX, pair.room, line["id"])).status_code == 200
    for _ in range(12):
        await _queue(pair, f"UPDATE chat_federation_outbox SET next_attempt_at = now() WHERE {mine}")
        await _drain(pair)
    assert await _queue(pair, f"SELECT attempts, next_attempt_at > now() + interval '23 hours' FROM chat_federation_outbox WHERE {mine}") \
        == [(12, True)]
    later = await _say(pair, MAX, "said while the erase still waits")
    await _queue(pair, f"UPDATE chat_federation_outbox SET next_attempt_at = now() WHERE {mine}")   # its daily try, in the same pass
    await _drain(pair)
    assert await _copy_of(pair, later) is not None, "the erase holds the thread"
    assert (await _history(pair, line))["erased"]["copies"] == [{"registry": HOME, "state": "waiting"}]
    monkeypatch.setattr(fed, "_post_envelope", real)                     # it is back the next day
    await _queue(pair, f"UPDATE chat_federation_outbox SET next_attempt_at = now() WHERE {mine}")
    await _drain(pair)
    assert (await _copy_of(pair, line)).body is None
    assert (await _history(pair, line))["erased"]["copies"] == [{"registry": HOME, "state": "erased"}]

    second = await _say(pair, MAX, f"{WORD} nobody ever takes")
    await _drain(pair)
    monkeypatch.setattr(fed, "_post_envelope", _away)
    assert (await _erase(pair, "host", MAX, pair.room, second["id"])).status_code == 200
    await _queue(pair, f"UPDATE chat_federation_outbox SET attempts = 12, next_attempt_at = now(), "
                       f"created_at = now() - interval '91 days' WHERE {mine}")
    await _drain(pair)
    assert (await _history(pair, second))["erased"]["copies"] == [{"registry": HOME, "state": "set_aside"}]


@pytest.mark.parametrize("act", ["reaction", "pin", "edit", "delete"])
async def test_a_change_of_a_line_older_than_a_copys_first_member_is_not_sent_there(two, monkeypatch, act):
    for maker in (two.host, two.home):
        async with maker() as db:
            for ddl in NOTICES:
                await db.execute(text(ddl))
            await db.commit()
    monkeypatch.setattr(cs, "deliver", lambda *a, **k: None)
    old = await _say(two, MAX, "said before anybody of the other registry was here")
    head = await _ask_from_home(two)
    r = await _call(two, "host", MOD, "POST", f"/api/v1/chat/rooms/{two.room}/act", json={"action": "accept", "member": ADA_KEY})
    assert r.status_code == 200, r.text
    await _drain(two)
    two.copy = head["conversation_id"]
    assert await _copy_of(two, old) is None
    base = f"/api/v1/chat/conversations/{two.room}/messages/{old['id']}"
    if act == "edit":
        await _edit(two, MAX, old, "said before, and changed")
    else:
        who, method, path = {"reaction": (MAX, "PUT", "/reactions/ack"), "pin": (MOD, "PUT", "/pin"), "delete": (MAX, "DELETE", "")}[act]
        r = await _call(two, "host", who, method, base + path)
        assert r.status_code == 200, r.text
    new = await _say(two, MAX, "the next line")
    await _drain(two)
    assert await _copy_of(two, new) is not None, f"after a {act} on an old line the room stands still on the other registry"
    assert await _queue(two, "SELECT payload->'event'->>'type' FROM chat_federation_outbox WHERE event_id IS NOT NULL "
                             "AND payload->'event'->>'message_seq' = :s", s=str(old["seq"])) == []


async def test_a_change_of_a_line_still_on_its_way_follows_it(pair, monkeypatch):
    real = fed._post_envelope

    async def _away(target, kwargs, headers, payload):
        return False, "ConnectError: the registry sleeps"

    monkeypatch.setattr(fed, "_post_envelope", _away)
    line = await _say(pair, MAX, "on its way")
    await _drain(pair)
    r = await _call(pair, "host", MAX, "DELETE", f"/api/v1/chat/conversations/{pair.room}/messages/{line['id']}")
    assert r.status_code == 200, r.text
    monkeypatch.setattr(fed, "_post_envelope", real)
    await _queue(pair, "UPDATE chat_federation_outbox SET next_attempt_at = now() WHERE delivered_at IS NULL")
    await _drain(pair)
    assert (await _copy_of(pair, line)).deleted_at is not None


async def test_a_daily_erase_reads_as_waiting_to_an_administrator_not_as_given_up(pair, monkeypatch):
    from agentvault_registry.services import chat_delivery as cd

    async def _away(target, kwargs, headers, payload):
        return False, "ConnectError: the registry sleeps"

    line = await _say(pair, MAX, f"{WORD} for a sleeping registry")
    await _drain(pair)
    monkeypatch.setattr(fed, "_post_envelope", _away)
    assert (await _erase(pair, "host", MAX, pair.room, line["id"])).status_code == 200
    mine = "payload->'event'->>'type' = 'erase'"
    await _queue(pair, f"UPDATE chat_federation_outbox SET attempts = 12, next_attempt_at = now() + interval '1 day', "
                       f"created_at = now() - interval '3 days' WHERE {mine}")

    async def _read():
        now = datetime.datetime.now(datetime.timezone.utc)
        async with pair.host() as db:
            (peer,) = [p for p in cd.delivery_view(await cd.read_rows(db), {}, now=now) if p["peer_base_url"] == HOME]
            rows = cd.row_states([dict(r) for r in (await db.execute(cd.rows_stmt(HOME, 50))).mappings().all()], now=now)
            totals = await cd.waiting_totals(db)
        status = await _call(pair, "host", MAX, "GET", "/api/v1/chat/federation/status")
        assert status.status_code == 200, status.text
        return peer, rows, totals, status.json()["given_up"]

    peer, rows, (waiting, oldest, _silent), given_up = await _read()
    assert (peer["verdict"], peer["given_up"], peer["waiting"], peer["oldest_waiting_at"], given_up) == ("waiting", 0, 1, None, 0), peer
    assert [(r["state"], r["can_retry"], r["held_by"]) for r in rows] == [("backing_off", True, None)]
    assert (waiting, oldest) == (1, None)
    # the control: an ordinary line past its tries still reads given up, with its age
    await _queue(pair, f"UPDATE chat_federation_outbox SET delivered_at = NULL, attempts = 12, next_attempt_at = now(), "
                       f"created_at = now() - interval '3 days' WHERE event_id IS NULL AND seq = :q", q=line["seq"])
    peer, rows, (waiting, oldest, _silent), given_up = await _read()
    assert (peer["verdict"], peer["given_up"], peer["waiting"], given_up) == ("given_up", 1, 2, 1), peer
    assert sorted(r["state"] for r in rows) == ["backing_off", "given_up"]
    assert waiting == 2 and oldest is not None


@pytest.mark.parametrize("act", ["edit", "delete", "nothing"])
async def test_a_given_up_line_changed_since_is_not_sent_again_as_it_was(pair, monkeypatch, act):
    from agentvault_registry.services import chat_delivery as cd

    async def _away(target, kwargs, headers, payload):
        return False, "ConnectError: the registry sleeps"

    monkeypatch.setattr(fed, "_post_envelope", _away)
    line = await _say(pair, MAX, "as it was first said")
    await _queue(pair, "UPDATE chat_federation_outbox SET attempts = 12 WHERE seq = :q AND event_id IS NULL", q=line["seq"])
    if act == "edit":
        await _edit(pair, MAX, line, "as it reads now")
    elif act == "delete":
        r = await _call(pair, "host", MAX, "DELETE", f"/api/v1/chat/conversations/{pair.room}/messages/{line['id']}")
        assert r.status_code == 200, r.text
    ((row_id,),) = await _queue(pair, "SELECT id FROM chat_federation_outbox WHERE seq = :q AND event_id IS NULL", q=line["seq"])
    async with pair.host() as db:
        if act == "nothing":                       # the control: a line nobody changed is sent again
            assert (await cd.retry_row(db, row_id, actor_id=1))["ok"] is True
        else:
            with pytest.raises(cd.DeliveryRefusal) as e:
                await cd.retry_row(db, row_id, actor_id=1)
            assert (e.value.status, e.value.code) == (409, "line_changed")


async def test_the_memory_is_told_on_both_registries_whether_the_author_erased(pair, monkeypatch):
    """92-M2: only an author's own erasing takes what an account's memory copied from a line, on the host and on a copy."""
    from agentvault_registry.services import memory_store
    told = []

    async def _told(db, *, by_author, **kw):
        told.append(by_author)

    monkeypatch.setattr(memory_store, "line_erased", _told)
    line = await _say(pair, MAX, f"{WORD} the author's own")
    await _drain(pair)
    assert (await _erase(pair, "host", MAX, pair.room, line["id"])).status_code == 200
    await _drain(pair)
    assert told == [True, True], told                    # the host, then the copy

    told.clear()
    other = await _say(pair, MAX, f"{WORD} erased by the room's owner")
    await _drain(pair)
    assert (await _erase(pair, "host", LEAD, pair.room, other["id"], reason="insult")).status_code == 200
    await _drain(pair)
    assert told == [False, False], told

    told.clear()                                         # asked from the copy, in the member's own name
    r = await _call(pair, "home", ADA, "POST", f"/api/v1/chat/conversations/{pair.copy}/messages",
                    json={"kind": "text", "body": f"{WORD} hers", "client_ref": f"ref-{uuid.uuid4().hex}"})
    assert r.status_code == 201, r.text
    await _drain(pair)
    mine = (await _lines(pair.home, pair.copy))[-1]
    assert (await _erase(pair, "home", ADA, pair.copy, mine.id, reason="personal_data")).status_code == 200
    await _drain(pair)
    assert told == [True, True], told
