"""90-KL: a reply in a room another registry holds shows its quoted line on the copy. The holding registry names the answered line
by its own number (`message.reply_to_seq`), the copy finds its own line by it. Two registries on a REAL Postgres, through their
real routes (the harness of test_room_join_states_v0670_db).

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE."""
from __future__ import annotations

import os
import uuid

import pytest

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from sqlalchemy import text  # noqa: E402

from agentvault_registry.services import chat_service as cs  # noqa: E402
from tests.test_chat_erase_copies_90er_db import NOTICES, _copy_of, _queue  # noqa: E402
from tests.test_room_join_states_v0670_db import (ADA, ADA_KEY, MAX, MOD, _ask_from_home, _call, _drain, _say, two)  # noqa: E402,F401


async def _join(w, said_before=None):
    """Ada, of the other registry, joins the room; with `said_before`, a line is said first and returned."""
    for maker in (w.host, w.home):
        async with maker() as db:
            for ddl in NOTICES:
                await db.execute(text(ddl))
            await db.commit()
    old = await _say(w, MAX, said_before) if said_before else None
    head = await _ask_from_home(w)
    r = await _call(w, "host", MOD, "POST", f"/api/v1/chat/rooms/{w.room}/act", json={"action": "accept", "member": ADA_KEY})
    assert r.status_code == 200, r.text
    await _drain(w)
    w.copy = head["conversation_id"]
    return old


@pytest.fixture
def pushed(monkeypatch):
    lines = []
    monkeypatch.setattr(cs, "deliver", lambda conv_id, kind, payload, *a, **k: lines.append((conv_id, payload)))
    return lines


async def _reply(w, registry, who, conv_id, body, to):
    r = await _call(w, registry, who, "POST", f"/api/v1/chat/conversations/{conv_id}/messages",
                    json={"kind": "text", "body": body, "client_ref": f"ref-{uuid.uuid4().hex}", "reply_to": to})
    assert r.status_code in (200, 201), r.text
    return r.json().get("message") or r.json()


async def _copy_page(w):
    r = await _call(w, "home", ADA, "GET", f"/api/v1/chat/conversations/{w.copy}/messages")
    assert r.status_code == 200, r.text
    return {m["body"]: m for m in r.json()["messages"]}


async def test_a_reply_shows_the_line_it_answers_on_the_copy(two, pushed):
    await _join(two)
    first = await _say(two, MAX, "the question")
    await _drain(two)
    answer = await _reply(two, "host", MAX, two.room, "the answer", first["id"])
    assert answer["reply_to"] == first["id"]
    assert await _queue(two, "SELECT payload->'message'->>'reply_to_seq' FROM chat_federation_outbox WHERE seq = :q AND event_id IS NULL",
                        q=answer["seq"]) == [(str(first["seq"]),)]
    await _drain(two)
    quoted = (await _copy_of(two, first)).id
    assert (await _copy_of(two, answer)).reply_to == quoted
    assert (await _copy_page(two))["the answer"]["reply_to"] == quoted
    assert [p.get("reply_to") for c, p in pushed if c == two.copy and p.get("body") == "the answer"] == [quoted]


async def test_the_reply_of_the_other_registrys_own_member_is_quoted_on_both(two, pushed):
    await _join(two)
    first = await _say(two, MAX, "the question")
    await _drain(two)
    quoted = (await _copy_of(two, first)).id
    await _reply(two, "home", ADA, two.copy, "from the other side", quoted)
    await _drain(two)
    assert (await _copy_page(two))["from the other side"]["reply_to"] == quoted
    assert await _queue(two, "SELECT reply_to FROM chat_messages WHERE body = 'from the other side'") == [(first["id"],)]


async def test_a_line_the_copy_does_not_hold_stays_without_a_quote(two, pushed):
    old = await _join(two, said_before="said before anybody of the other registry was here")
    await _reply(two, "host", MAX, two.room, "an answer to the old line", old["id"])
    await _drain(two)
    assert (await _copy_page(two))["an answer to the old line"]["reply_to"] is None


@pytest.mark.parametrize("junk", ['"7"', "-1", "true", "99999999999999999999"])
async def test_a_number_that_is_none_is_passed_over_and_the_line_arrives(two, pushed, junk):
    await _join(two)
    first = await _say(two, MAX, "the question")
    await _drain(two)
    answer = await _reply(two, "host", MAX, two.room, "the answer", first["id"])
    await _queue(two, "UPDATE chat_federation_outbox SET payload = jsonb_set(payload::jsonb, '{message,reply_to_seq}', "
                      "CAST(:j AS jsonb)) WHERE seq = :q AND event_id IS NULL", j=junk, q=answer["seq"])
    await _drain(two)
    assert (await _copy_page(two))["the answer"]["reply_to"] is None
