"""91-DL: what a deleted account and its agents wrote is erased too, by the account-deletion worker (services/account_erasure),
on a real Postgres built by the migrations. The room, its people and the search of every column are 90-ER's.
Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://..., its name starting test_).
"""
from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace

import pytest

PG = os.environ.get("FIRMS_TEST_DB")
if not PG:
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from sqlalchemy import text  # noqa: E402

from tests.test_chat_erase_90er_db import (AGENT, ANN, BO, BOT, FAR, WORD, _found, _say, _write_the_file,  # noqa: E402,F401
                                           _write_the_line, maker)
from agentvault_registry import models  # noqa: E402
from agentvault_registry.background_tasks import account_deletion_worker as worker_module  # noqa: E402
from agentvault_registry.services import account_erasure, chat_erase, chat_fed_events as fev  # noqa: E402
from agentvault_registry.services import chat_federation as fed  # noqa: E402
from agentvault_registry.services import chat_service as cs  # noqa: E402

TREASURY = "did:theprotocol:orgtreasury-91dl"       # an organization's account that Bo made: not Bo's


async def _gone(maker, developer=2):
    async with maker() as db:
        await db.execute(text("UPDATE developers SET deletion_status = 'anonymized' WHERE id = :d"), {"d": developer})
        await db.commit()


async def _rows(maker, sql, **params):
    async with maker() as db:
        return [tuple(r) for r in (await db.execute(text(sql), params)).all()]


async def _marks(maker, *ids):
    found = dict((r[0], r[1:]) for r in await _rows(
        maker, "SELECT id, erased_at IS NOT NULL, erased_as, erase_reason, erased_by FROM chat_messages WHERE id = ANY(:i)",
        i=list(ids)))
    return [found[i] for i in ids]


async def _seats(maker):
    return dict(await _rows(maker, "SELECT id, state FROM conversation_participants WHERE conversation_id = 'room-90er'"))


async def test_no_word_of_a_deleted_accounts_lines_stays(maker, tmp_path):
    line = await _write_the_line(maker, tmp_path)
    file_line = await _write_the_file(maker)
    bots = await _say(maker, BOT, f"the agent's {WORD} line")
    assert {"chat_messages", "chat_message_edits", "files"} <= await _found(maker, tmp_path)
    await _gone(maker)
    counts = await account_erasure.run()
    assert counts["erasure_lines"] == 3 and counts["erasure_failed"] == 0, counts
    assert await _found(maker, tmp_path) == set()
    for erased, as_, reason, by in await _marks(maker, line, file_line, bots):
        assert erased and as_ == "author" and reason == "personal_data" and by in ("dev:2", f"agt:{AGENT}"), (erased, as_, reason, by)
    actors = await _rows(maker, "SELECT DISTINCT actor_type, actor_id FROM security_audit_logs WHERE action = 'chat.message_erased'")
    assert actors == [("system", "account_deletion_worker:2")], actors
    (queued,), = await _rows(maker, "SELECT count(*) FROM chat_federation_outbox WHERE CAST(payload AS text) LIKE '%\"erase\"%'")
    assert queued == 3, queued                   # the other registry of the thread is told of each
    again = await account_erasure.run()
    assert not any(again.values()), again


async def test_what_is_not_theirs_and_what_is_a_record_stays(maker):
    anns = await _say(maker, ANN, "Ann's own line")
    card = await _say(maker, BO, "soon a card")
    async with maker() as db:              # an approval card: the record of a decision (no client can post one)
        await db.execute(text("UPDATE chat_messages SET kind = 'card', body = NULL, "
                              "card = '{\"v\": 1, \"type\": \"approval.request\", \"data\": {}}' WHERE id = :i"), {"i": card})
        db.add(models.Agent(did=TREASURY, client_id="c-91dl-t", hashed_client_secret="x", creator_developer_id=2, status="active"))
        db.add(models.ConversationParticipant(id="p-treasury", conversation_id="room-90er", ptype="agent", agent_did=TREASURY,
                                              role="member", state="active"))
        await db.commit()
    treasury = await _say(maker, cs.Actor("agent", agent_did=TREASURY, display_name="Firm", sent_with="agent"), "the firm's line")
    mine = await _say(maker, BO, "Bo's line")
    await _gone(maker)
    counts = await account_erasure.run()
    assert counts["erasure_lines"] == 1, counts
    assert [m[0] for m in await _marks(maker, anns, card, treasury, mine)] == [False, False, False, True]
    seats = await _seats(maker)
    assert seats["p-bo"] == "left" and seats["p-bot"] == "left", seats
    assert seats["p-ann"] == "active" and seats["p-treasury"] == "active", seats
    assert await _rows(maker, "SELECT count(*) FROM chat_messages WHERE conversation_id = 'room-90er'") == [(4,)]      # no line about it


async def test_a_line_under_an_open_dispute_goes_once_the_dispute_has_ended(maker):
    other = "did:theprotocol:sbx.example:other-91dl"
    card = await _say(maker, BOT, "the order stands here")
    since = await _say(maker, BOT, "after the card")
    async with maker() as db:
        await db.execute(text(
            "INSERT INTO guild_work_orders (id, poster_did, title, bounty, currency, fee_bps, status, award_to_intended, "
            "announce_conversation_id, announce_message_id) VALUES ('gwo_91dl', :p, 'work', 10, 'AVT', 0, 'disputed', false, "
            "'room-90er', :m)"), {"p": other, "m": card})
        db.add(models.Dispute(status="OPEN", complainant_did=other, defendant_did=AGENT, guild_order_id="gwo_91dl"))
        await db.commit()
    await _gone(maker)
    counts = await account_erasure.run()
    assert counts["erasure_lines"] == 0 and counts["erasure_failed"] == 0, counts
    assert [m[0] for m in await _marks(maker, card, since)] == [False, False]
    assert (await _seats(maker))["p-bot"] == "active"           # the seat stays while a line of theirs is left
    async with maker() as db:
        await db.execute(text("UPDATE disputes SET status = 'CLOSED'"))
        await db.commit()
    counts = await account_erasure.run()
    assert counts["erasure_lines"] == 2, counts
    assert [m[0] for m in await _marks(maker, card, since)] == [True, True]
    assert (await _seats(maker))["p-bot"] == "left"


async def test_one_line_that_fails_does_not_stop_the_next(maker, monkeypatch):
    first, second = await _say(maker, BO, "one"), await _say(maker, BO, "two")
    await _gone(maker)
    real = chat_erase._wipe

    async def broken(db, conv, msg, **k):
        if msg.id == first:
            raise RuntimeError("this one cannot be written")
        await real(db, conv, msg, **k)
    monkeypatch.setattr(chat_erase, "_wipe", broken)
    counts = await account_erasure.run()
    assert counts["erasure_lines"] == 1 and counts["erasure_failed"] == 1, counts
    assert [m[0] for m in await _marks(maker, first, second)] == [False, True]
    assert (await _seats(maker))["p-bo"] == "active"
    monkeypatch.setattr(chat_erase, "_wipe", real)
    assert (await account_erasure.run())["erasure_lines"] == 1


async def test_more_lines_than_one_round_go_in_one_pass_and_no_more_than_the_most(maker, monkeypatch):
    ids = [await _say(maker, BO, f"line {i}") for i in range(5)]
    await _gone(maker)
    monkeypatch.setattr(account_erasure, "ROUND", 2)
    monkeypatch.setattr(account_erasure, "MOST", 4)
    assert (await account_erasure.run())["erasure_lines"] == 4
    assert [m[0] for m in await _marks(maker, *ids)] == [True, True, True, True, False]       # oldest first
    assert (await account_erasure.run())["erasure_lines"] == 1


async def test_a_host_that_does_not_answer_is_asked_again(maker, monkeypatch):
    mine = await _say(maker, BO, f"{WORD} in a thread held elsewhere")
    await _gone(maker)
    async with maker() as db:
        await db.execute(text("UPDATE conversations SET host_registry = :h, remote_ref = 'far-room' WHERE id = 'room-90er'"), {"h": FAR})
        await db.execute(text("UPDATE chat_messages SET remote_seq = seq WHERE id = :i"), {"i": mine})
        await db.commit()
    asked = []

    async def silent(db, conv, actor, message, etype, **k):
        asked.append((actor.ptype, etype, k.get("reason")))
        raise cs.ChatError(502, "the thread's host registry could not be reached; nothing was changed")
    monkeypatch.setattr(fev, "relay_change", silent)
    counts = await account_erasure.run()
    assert counts["erasure_lines"] == 0 and counts["erasure_failed"] == 1 and asked == [("developer", "erase", "personal_data")], (
        counts, asked)
    assert [m[0] for m in await _marks(maker, mine)] == [False]
    assert (await _seats(maker))["p-bo"] == "active"            # the seat is needed to ask again

    async def yes(db, conv, actor, message, etype, **k):
        return {"message": {"erased": {}}}
    monkeypatch.setattr(fev, "relay_change", yes)
    assert (await account_erasure.run())["erasure_lines"] == 1
    assert [m[0] for m in await _marks(maker, mine)] == [True]


async def test_their_questions_answers_and_the_words_of_bids_that_were_not_awarded_go(maker):
    other = "did:theprotocol:sbx.example:other-91dl"
    async with maker() as db:
        db.add(models.GuildWorkOrder(id="gwo_mine", poster_did=AGENT, title="mine", bounty=1, currency="AVT", status="settled"))
        db.add(models.GuildWorkOrder(id="gwo_theirs", poster_did=other, title="theirs", bounty=1, currency="AVT", status="settled"))
        await db.flush()
        db.add(models.GuildOrderQuestion(order_id="gwo_theirs", asker_did=AGENT, question=f"{WORD} asked by the agent",
                                         answer="their answer"))
        db.add(models.GuildOrderQuestion(order_id="gwo_mine", asker_did=other, question="their question",
                                         answer=f"{WORD} answered by the agent", answered_by_did=AGENT))
        db.add(models.GuildBid(order_id="gwo_theirs", bidder_did=AGENT, price=1, pitch=f"{WORD} lost pitch", status="declined"))
        db.add(models.GuildBid(order_id="gwo_mine", bidder_did=other, price=1, pitch="another's pitch", status="declined"))
        db.add(models.GuildWorkOrder(id="gwo_won", poster_did=other, title="won", bounty=1, currency="AVT", status="settled"))
        await db.flush()
        db.add(models.GuildBid(order_id="gwo_won", bidder_did=AGENT, price=1, pitch="the awarded pitch", status="awarded"))
        await db.commit()
    await _gone(maker)
    counts = await account_erasure.run()
    assert (counts["erasure_questions"], counts["erasure_answers"], counts["erasure_pitches"]) == (1, 1, 1), counts
    assert await _rows(maker, "SELECT order_id, question, answer FROM guild_order_questions ORDER BY order_id") == [
        ("gwo_mine", "their question", None), ("gwo_theirs", None, "their answer")]
    assert await _rows(maker, "SELECT order_id, pitch FROM guild_bids ORDER BY order_id") == [
        ("gwo_mine", "another's pitch"), ("gwo_theirs", None), ("gwo_won", "the awarded pitch")]
    events = await _rows(maker, "SELECT order_id, event_type FROM guild_order_events ORDER BY order_id")
    assert events == [("gwo_mine", "question_withdrawn"), ("gwo_theirs", "question_withdrawn")], events


async def test_the_workers_cycle_erases_after_its_anonymizations(maker, monkeypatch):
    done = []

    async def scanned(self):
        done.append("anonymized")
        return {"anonymized": 0, "failed": 0, "drain_failures": 0, "drain_owed": 0, "avt_forfeited": "0"}

    async def erased():
        done.append("erased")
        return {"erasure_lines": 0}

    async def stop_here(_seconds):
        raise asyncio.CancelledError

    async def leader(_name):
        return True
    from agentvault_registry.background_tasks import leader as leader_module
    monkeypatch.setattr(worker_module.AccountDeletionWorker, "_scan_and_anonymize", scanned)
    monkeypatch.setattr(account_erasure, "run", erased)
    monkeypatch.setattr(leader_module, "try_acquire_leadership", leader)
    monkeypatch.setattr(worker_module.asyncio, "sleep", stop_here)
    await worker_module.AccountDeletionWorker().run_forever()
    assert done == ["anonymized", "erased"], done


async def test_at_a_host_of_an_earlier_release_the_line_is_taken_back_and_waits(maker, monkeypatch):
    mine = await _say(maker, BO, "in a thread held elsewhere")
    await _gone(maker)
    async with maker() as db:
        await db.execute(text("UPDATE conversations SET host_registry = :h, remote_ref = 'far-room' WHERE id = 'room-90er'"), {"h": FAR})
        await db.execute(text("UPDATE chat_messages SET remote_seq = seq WHERE id = :i"), {"i": mine})
        await db.commit()
    asked = []

    async def old(db, conv, actor, message, etype, **k):
        asked.append(etype)
        if etype == "erase":
            raise cs.ChatError(409, chat_erase.OLD_HOST)
        return {}
    monkeypatch.setattr(fev, "relay_change", old)
    counts = await account_erasure.run()
    assert asked == ["erase", "delete"] and counts["erasure_lines"] == 0 and counts["erasure_failed"] == 0, (asked, counts)
    assert [m[0] for m in await _marks(maker, mine)] == [False]
    assert (await _seats(maker))["p-bo"] == "active"            # asked again once that registry can erase


async def test_one_part_of_the_pass_that_fails_leaves_the_others(maker, monkeypatch):
    mine = await _say(maker, BO, "a line")
    await _gone(maker)

    async def broken(counts):
        raise RuntimeError("the orders could not be read")
    monkeypatch.setattr(account_erasure, "_guild_words", broken)
    counts = await account_erasure.run()
    assert counts["erasure_failed"] == 1 and counts["erasure_lines"] == 1 and counts["erasure_seats"] == 2, counts
    assert [m[0] for m in await _marks(maker, mine)] == [True]


async def _gone_since(maker, days, developer=2):
    async with maker() as db:
        await db.execute(text("UPDATE developers SET deletion_status = 'anonymized', anonymized_at = now() - make_interval(days => :n) "
                              "WHERE id = :d"), {"n": days, "d": developer})
        await db.commit()


async def _held_at(maker, *ids, host=FAR):
    """The room is another registry's: a copy here, its lines known there by their place."""
    async with maker() as db:
        await db.execute(text("UPDATE conversations SET host_registry = :h, remote_ref = 'far-room' WHERE id = 'room-90er'"), {"h": host})
        await db.execute(text("UPDATE chat_messages SET remote_seq = seq WHERE id = ANY(:i)"), {"i": list(ids)})
        await db.commit()


def _answers(monkeypatch, status=None, asked=None):
    """The host's answer to every request: yes, or a refusal with this status."""
    async def relay(db, conv, actor, message, etype, **k):
        if asked is not None:
            asked.append((conv.id, actor.display_name, etype))
        if status:
            raise cs.ChatError(status, "the host's sentence")
        return {"message": {"erased": {}}}
    monkeypatch.setattr(fev, "relay_change", relay)


async def test_a_line_at_another_registry_is_followed_by_a_rest(maker, monkeypatch):
    ids = [await _say(maker, BO, f"line {i}") for i in range(3)]
    await _gone(maker)
    await _held_at(maker, *ids)
    _answers(monkeypatch)
    rests = []

    async def rest(seconds):
        rests.append(seconds)
    monkeypatch.setattr(account_erasure, "asyncio", SimpleNamespace(sleep=rest))
    assert (await account_erasure.run())["erasure_lines"] == 3
    assert rests == [account_erasure.REST_ELSEWHERE] * 3 and 60 / account_erasure.REST_ELSEWHERE <= 120, rests


async def test_a_host_that_is_silent_is_asked_once_for_all_its_threads(maker, monkeypatch):
    first = await _say(maker, BO, "in one thread")
    await _gone(maker)
    await _held_at(maker, first)
    async with maker() as db:
        db.add(models.Conversation(id="far-two", kind="room", title="Another", created_by_ptype="developer", created_by_id="1",
                                   host_registry=FAR, remote_ref="far-two-ref", last_seq=1))
        await db.flush()
        db.add(models.ConversationParticipant(id="p-bo2", conversation_id="far-two", ptype="developer", developer_id=2,
                                              role="member", state="active"))
        db.add(models.ChatMessage(id="m-far-two", conversation_id="far-two", seq=1, remote_seq=1, sender_ptype="developer",
                                  sender_id="2", kind="text", body="in the other", client_ref="ref-far-two"))
        await db.commit()
    asked = []
    _answers(monkeypatch, 502, asked)
    counts = await account_erasure.run()
    assert len(asked) == 1 and counts["erasure_failed"] == 1 and counts["erasure_lines"] == 0, (asked, counts)


@pytest.mark.parametrize("how", ["does not answer", "is no partner any more"])
async def test_after_90_days_this_copy_does_without_a_host_that(maker, monkeypatch, how):
    ids = [await _say(maker, BO, f"{WORD} {i}") for i in range(3)]
    await _held_at(maker, *ids)
    asked = []
    if how == "does not answer":
        _answers(monkeypatch, 502, asked)
    else:
        _answers(monkeypatch, 403, asked)

        async def none(db, base):
            raise cs.ChatError(403, "not an active federation peer")
        monkeypatch.setattr(fed, "federation_target", none)
    await _gone_since(maker, 89)
    assert (await account_erasure.run())["erasure_lines"] == 0
    assert [m[0] for m in await _marks(maker, *ids)] == [False] * 3 and (await _seats(maker))["p-bo"] == "active"
    asked.clear()
    await _gone_since(maker, 91)
    counts = await account_erasure.run()
    assert counts["erasure_lines"] == 3 and counts["erasure_failed"] == 0 and counts["erasure_seats"] == 2, counts      # Bo and Bo's agent
    assert len(asked) == 1, asked                                     # asked once, then not again in this pass
    assert [m[1:3] for m in await _marks(maker, *ids)] == [("author", "personal_data")] * 3
    assert (await _seats(maker))["p-bo"] == "left"
    actors = await _rows(maker, "SELECT DISTINCT actor_id FROM security_audit_logs WHERE action = 'chat.message_erased'")
    assert actors == [("account_deletion_worker:2",)], actors


async def test_a_host_that_refuses_has_answered_and_the_line_stays(maker, monkeypatch):
    mine = await _say(maker, BO, "a line under a dispute there")
    await _held_at(maker, mine)
    await _gone_since(maker, 400)

    async def reachable(db, base):
        return "http://far", {}, {}
    monkeypatch.setattr(fed, "federation_target", reachable)
    _answers(monkeypatch, 409)
    counts = await account_erasure.run()
    assert counts["erasure_lines"] == 0 and counts["erasure_failed"] == 1, counts
    assert [m[0] for m in await _marks(maker, mine)] == [False] and (await _seats(maker))["p-bo"] == "active"


async def test_the_public_name_finds_nobody_at_once_and_is_cleared_after_90_days(maker):
    async with maker() as db:
        await db.execute(text("UPDATE developers SET handle = 'bobby' WHERE id = 2"))      # a name long enough to be claimed
        await db.commit()
        assert await cs.resolve_handle(db, "@bobby") == 2
    await _gone_since(maker, 1)
    async with maker() as db:
        assert await cs.resolve_handle(db, "@bobby") is None
        with pytest.raises(cs.ChatError) as e:
            await cs.public_profile(db, "bobby")
        assert e.value.status_code == 404
        with pytest.raises(cs.ChatError) as e:                        # nobody else gets it meanwhile
            await cs.claim_handle(db, 1, "bobby")
        assert e.value.status_code == 409
    assert (await account_erasure.run())["erasure_names"] == 0
    assert await _rows(maker, "SELECT handle FROM developers WHERE id = 2") == [("bobby",)]
    await _gone_since(maker, 91)
    assert (await account_erasure.run())["erasure_names"] == 1
    assert await _rows(maker, "SELECT handle, handle_claimed_at FROM developers WHERE id = 2") == [(None, None)]


async def test_the_name_stays_while_a_thread_elsewhere_still_holds_the_person(maker, monkeypatch):
    mine = await _say(maker, BO, "still there")
    await _held_at(maker, mine)
    await _gone_since(maker, 91)

    async def reachable(db, base):
        return "http://far", {}, {}
    monkeypatch.setattr(fed, "federation_target", reachable)
    _answers(monkeypatch, 409)                   # the host refuses for now, so the seat stays, and the name it is known by
    assert (await account_erasure.run())["erasure_names"] == 0
    assert await _rows(maker, "SELECT handle FROM developers WHERE id = 2") == [("bo",)]


async def test_a_line_that_came_back_without_its_relay_record_goes_too(maker, monkeypatch):
    """On a copy such a line is kept as a stranger's, under the member's own address here (handle, or dev:<id> from before a
    name; an agent's DID). The pass finds it by that address and asks the host under it; nobody else's line is taken."""
    here = "https://here.example:8443"
    mine = {"by name": f"bo@{here}", "by number": f"dev:2@{here}", "the agent's": f"{AGENT}@{here}"}
    others = {"same name elsewhere": f"bo@{FAR}", "another member": f"ann@{here}"}
    async with maker() as db:
        await db.execute(text("UPDATE conversations SET host_registry = :h, remote_ref = 'far-room' WHERE id = 'room-90er'"), {"h": FAR})
        for n, (what, address) in enumerate({**mine, **others}.items(), start=1):
            db.add(models.ChatMessage(id=f"m-back-{n}", conversation_id="room-90er", seq=n, remote_seq=n, sender_ptype="remote",
                                      sender_id=address, kind="text", body=what, client_ref=f"ref-back-{n}"))
        await db.commit()
    asked = []

    async def relay(db, conv, actor, message, etype, **k):
        asked.append(k.get("as_key"))
        return {"message": {"erased": {}}}
    monkeypatch.setattr(fev, "relay_change", relay)
    await _gone(maker)
    counts = await account_erasure.run()
    assert counts["erasure_lines"] == 3 and counts["erasure_failed"] == 0, counts
    assert sorted(asked) == sorted(mine.values()), asked
    assert [m[0] for m in await _marks(maker, *[f"m-back-{n}" for n in range(1, 6)])] == [True, True, True, False, False]
