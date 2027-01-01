"""91-DL: the names beside what stays of a deleted account, between two registries on a REAL Postgres, through their real routes
(the harness of test_room_join_states_v0670_db).

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE."""
from __future__ import annotations

import os

import pytest

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from tests.test_chat_erase_copies_90er_db import pair  # noqa: E402,F401  (Ada of the other registry in the lead's room)
from tests.test_room_join_states_v0670_db import (  # noqa: E402,F401  (`two` is the harness's fixture)
    ADA, ADA_KEY, HOME, HOST, LEAD, MAX, WHO, _call, _drain, _say, _seat, two,
)

from sqlalchemy import text  # noqa: E402

from agentvault_registry import database, models  # noqa: E402
from agentvault_registry.services import account_erasure, chat_fed_events as fev  # noqa: E402
from agentvault_registry.services import chat_federation as fed  # noqa: E402
from agentvault_registry.services import chat_service as cs  # noqa: E402


@pytest.fixture
async def guild_work(pair):
    """The Guild's work elsewhere has no model (migrations 0332 and 0372 make it); the erasure's words step reads it."""
    async with pair.home() as db:
        await db.execute(text("CREATE TABLE IF NOT EXISTS guild_remote_work (id BIGSERIAL PRIMARY KEY, order_id VARCHAR(40) NOT NULL, "
                              "host_registry VARCHAR(500) NOT NULL, bidder_did VARCHAR(255) NOT NULL, words_taken_at TIMESTAMPTZ)"))
        await db.commit()


async def _as_home(w, monkeypatch, coro):
    """A worker of the other registry: its database, its own address."""
    monkeypatch.setattr(database, "AsyncSessionLocal", w.home)
    token = WHO.set(HOME)
    try:
        return await coro
    finally:
        WHO.reset(token)


async def _rename(maker, developer, name):
    async with maker() as db:
        await db.execute(text("UPDATE developers SET name = :n WHERE id = :d"), {"n": name, "d": developer})
        await db.commit()


async def test_the_host_shows_the_deleted_accounts_present_name(pair, guild_work, monkeypatch):
    async def relayed(*a):              # the harness keeps no relay record; with it a line that comes back is its sender's own
        return True
    monkeypatch.setattr(fed, "_we_relayed", relayed)
    said = await _call(pair, "home", ADA, "POST", f"/api/v1/chat/conversations/{pair.copy}/messages",
                       json={"kind": "text", "body": "Ada's line", "client_ref": "ref-ada-91dl-1"})
    assert said.status_code == 201, said.text
    await _drain(pair)
    assert (await _seat(pair.host, pair.room, remote_key=ADA_KEY)).display_name == "ada"
    async with pair.home() as db:
        await db.execute(text("UPDATE developers SET name = 'deleted-5', deletion_status = 'anonymized', anonymized_at = now() "
                              "WHERE id = 5"))
        await db.commit()
    pair.spawned.clear()
    counts = await _as_home(pair, monkeypatch, account_erasure.run())
    assert counts["erasure_lines"] == 1 and counts["erasure_seats"] == 1 and counts["erasure_failed"] == 0, counts
    seat = await _seat(pair.host, pair.room, remote_key=ADA_KEY)
    assert seat.display_name == "deleted-5" and seat.state == "active", (seat.display_name, seat.state)      # said by the erase
    async with pair.host() as db:                      # as if the erase had not carried it: the leave says it too
        row = await db.get(models.ConversationParticipant, seat.id)
        row.display_name = "ada"
        await db.commit()
    for coro in list(pair.spawned):
        if "announce_state_to_host" in getattr(coro, "__qualname__", ""):
            pair.spawned.remove(coro)
            await _as_home(pair, monkeypatch, coro)
    seat = await _seat(pair.host, pair.room, remote_key=ADA_KEY)
    assert (seat.display_name, seat.state) == ("deleted-5", "left")


async def test_an_agents_seat_keeps_its_own_name_at_an_erase(pair):
    """An owner who erases their agent's line states their own name with it (90-ER)."""
    key = f"did:theprotocol:b.example:agent-91dl@{HOME}"
    async with pair.host() as db:
        db.add(models.ConversationParticipant(conversation_id=pair.room, ptype="remote", remote_key=key, role="member",
                                              state="active", display_name="Ada's agent"))
        await db.commit()
        conv = await cs._get_conversation(db, pair.room)
        seq = int(conv.last_seq or 0) + 1
        db.add(models.ChatMessage(id="m-agent-91dl", conversation_id=pair.room, seq=seq, sender_ptype="remote", sender_id=key,
                                  kind="text", body="the agent's line", client_ref="ref-agent-91dl"))
        conv.last_seq = seq
        await db.commit()
    async with pair.host() as db:
        await fev.host_apply_relayed(db, {"conversation_ref": pair.room, "actor_key": key, "actor_display": "Ada",
                                          "type": "erase", "message_seq": seq, "reason": "mistake"}, HOME)
    assert (await _seat(pair.host, pair.room, remote_key=key)).display_name == "Ada's agent"


async def test_a_copy_takes_the_new_name_from_an_event_as_from_a_line(pair, monkeypatch):
    mine = await _say(pair, MAX, "a line of max")
    await _drain(pair)
    key = f"max@{HOST}"
    before = (await _seat(pair.home, pair.copy, remote_key=key)).display_name
    await _rename(pair.host, 3, "Max Renamed")
    r = await _call(pair, "host", MAX, "PUT", f"/api/v1/chat/conversations/{pair.room}/messages/{mine['id']}", json={"body": "edited"})
    assert r.status_code == 200, r.text
    await _drain(pair)
    after = (await _seat(pair.home, pair.copy, remote_key=key)).display_name
    assert (before, after) == ("max", "Max Renamed")


async def test_a_line_that_came_back_without_its_relay_record_is_erased_on_both_sides(pair, guild_work, monkeypatch):
    """This harness keeps no relay record, so Ada's own line is a stranger's on her registry's copy."""
    said = await _call(pair, "home", ADA, "POST", f"/api/v1/chat/conversations/{pair.copy}/messages",
                       json={"kind": "text", "body": "zyx Ada wrote this", "client_ref": "ref-ada-91dl-2"})
    assert said.status_code == 201, said.text
    await _drain(pair)

    async def lines(maker, conv_id):
        async with maker() as db:
            return [tuple(r) for r in (await db.execute(text(
                "SELECT sender_ptype, body, erased_at IS NOT NULL FROM chat_messages WHERE conversation_id = :c AND kind = 'text'"),
                {"c": conv_id})).all()]
    assert await lines(pair.home, pair.copy) == [("remote", "zyx Ada wrote this", False)]
    async with pair.home() as db:
        await db.execute(text("UPDATE developers SET name = 'deleted-5', deletion_status = 'anonymized', anonymized_at = now() "
                              "WHERE id = 5"))
        await db.commit()
    counts = await _as_home(pair, monkeypatch, account_erasure.run())
    assert counts["erasure_lines"] == 1 and counts["erasure_failed"] == 0, counts
    assert await lines(pair.host, pair.room) == [("remote", None, True)]
    assert await lines(pair.home, pair.copy) == [("remote", None, True)]
