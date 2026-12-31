"""91-QR: the lines of a room wait for a registry that does not answer, on a REAL Postgres, with the host's real drain.

  1. silence counts toward nothing, the gap to the next try grows with the line's age, and a silent registry is asked once in a pass;
  2. any other answer counts as it did;
  3. after 14 days (CHAT_FEDERATION_SILENCE_DAYS) a line is set aside and an administrator can send it again; an erase keeps its 90;
  4. when the registry answers, or calls here with a checked certificate, everything that waits for it is due at once, in its order;
  5. one alarm for one cause: after six hours the lines of a silent registry leave the oldest waiting line's gauge and are counted
     apart; the delivery page says since when it is silent.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import datetime as dt
import os
import uuid

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from tests.test_room_join_states_v0670_db import HOME, _drain, two  # noqa: E402,F401  (`two` is the harness's fixture)
from tests.test_silent_registry_91qr import Store  # noqa: E402

from sqlalchemy import select, text  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import chat_delivery, silence  # noqa: E402
from agentvault_registry.services import chat_federation as fed  # noqa: E402

AWAY = (False, "no answer: ConnectTimeout: timed out")
OTHER_ROOM = "room-two"


@pytest.fixture()
def store(monkeypatch):
    kept = Store()

    async def _store():
        return kept
    monkeypatch.setattr(silence, "_store", _store)
    monkeypatch.delenv("CHAT_FEDERATION_SILENCE_DAYS", raising=False)
    fed._CALLERS_LOOKED_AT.clear()
    return kept


async def _queue(w, seq, *, room=None, age_s=0, peer=HOME, payload=None, attempts=0):
    made = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=age_s)
    async with w.host() as db:
        db.add(models.ChatFederationOutbox(id=str(uuid.uuid4()), conversation_id=room or w.room, seq=seq, peer_base_url=peer,
                                           payload=payload or {"message": {"seq": seq}}, attempts=attempts, created_at=made,
                                           next_attempt_at=made))
        await db.commit()


def _far(monkeypatch, answers):
    """The far side: `answers` is one answer for every line, or by seq. Returns the seqs it was sent, in order."""
    sent = []

    async def _post(target, kwargs, headers, payload):
        n = int(payload["message"]["seq"])
        sent.append(n)
        return answers if isinstance(answers, tuple) else answers.get(n, (True, "HTTP 200"))

    async def _target(db, base):
        return "http://home.test", {}, {}
    monkeypatch.setattr(fed, "_post_envelope", _post)
    monkeypatch.setattr(fed, "federation_target", _target)
    return sent


async def _row(w, seq, room=None):
    async with w.host() as db:
        return (await db.execute(select(models.ChatFederationOutbox).where(
            models.ChatFederationOutbox.conversation_id == (room or w.room),
            models.ChatFederationOutbox.seq == seq))).scalars().one()


async def _due_again(w):
    """Let the clock pass: every waiting line's next try is now."""
    async with w.host() as db:
        await db.execute(text("UPDATE chat_federation_outbox SET next_attempt_at = now() - interval '1 second' "
                              "WHERE delivered_at IS NULL AND dropped_at IS NULL"))
        await db.commit()


def _gap(row):
    return (row.next_attempt_at - dt.datetime.now(dt.timezone.utc)).total_seconds()


async def test_a_silent_peer_is_asked_once_in_a_pass_and_nothing_is_counted(two, store, monkeypatch):
    await _queue(two, 3, age_s=600)
    await _queue(two, 4, age_s=500)
    await _queue(two, 5, room=OTHER_ROOM, age_s=40)
    sent = _far(monkeypatch, AWAY)
    out = await _drain(two)
    assert sent == [3], sent
    first, second, other = await _row(two, 3), await _row(two, 4), await _row(two, 5, OTHER_ROOM)
    assert [r.attempts for r in (first, second, other)] == [0, 0, 0]
    assert first.last_error.startswith("no answer: ") and second.last_error is None and other.last_error is None
    assert 280 <= _gap(first) <= 301 and 230 <= _gap(second) <= 251 and 10 <= _gap(other) <= 21, "half of its own age"
    assert list(await silence.silent_since()) == [HOME]
    assert (out["delivered"], out["dead"]) == (0, 0)


async def test_the_gap_is_at_most_an_hour_and_thirteen_silent_tries_do_not_end_a_line(two, store, monkeypatch):
    await _queue(two, 3, age_s=3 * 86400)
    sent = _far(monkeypatch, AWAY)
    for _ in range(13):
        await _due_again(two)
        await _drain(two)
    row = await _row(two, 3)
    assert len(sent) == 13 and row.attempts == 0 and row.dropped_at is None
    assert 3590 <= _gap(row) <= 3601


@pytest.mark.parametrize("answer", ["HTTP 503: away", "HTTP 429: slow down", "HTTP 408: "])
async def test_an_answer_that_is_silence_is_not_counted(two, store, monkeypatch, answer):
    await _queue(two, 3, age_s=100)
    _far(monkeypatch, (False, answer))
    await _drain(two)
    assert (await _row(two, 3)).attempts == 0 and HOME in await silence.silent_since()


@pytest.mark.parametrize("answer", ["HTTP 403: no", "HTTP 500: broke", "this peer is quarantined"])
async def test_every_other_answer_counts_as_before_and_twelve_end_a_line(two, store, monkeypatch, answer):
    await _queue(two, 3, age_s=100, attempts=11)
    _far(monkeypatch, (False, answer))
    await _drain(two)
    row = await _row(two, 3)
    assert row.attempts == 12 and await silence.silent_since() == {}


async def test_after_its_days_a_line_is_set_aside_and_can_be_sent_again(two, store, monkeypatch):
    await _queue(two, 3, age_s=14 * 86400 + 60)
    await _queue(two, 4, age_s=30)
    sent = _far(monkeypatch, AWAY)
    out = await _drain(two)
    row = await _row(two, 3)
    assert row.attempts == fed.MAX_ATTEMPTS and row.dropped_at is None and out["dead"] == 1
    assert row.last_error.startswith("the other registry has not answered for 14 days: no answer:")
    assert sent == [3]
    async with two.host() as db:
        (peer,) = [p for p in chat_delivery.delivery_view(await chat_delivery.read_rows(db), {}, now=dt.datetime.now(dt.timezone.utc))
                   if p["peer_base_url"] == HOME]
        assert (peer["verdict"], peer["given_up"], peer["waiting"]) == ("given_up", 1, 2)
        assert (await db.execute(chat_delivery.retry_stmt(row.id))).rowcount == 1, "an administrator sends it again"
        await db.commit()
    assert (await _row(two, 3)).attempts == fed.MAX_ATTEMPTS - 1


async def test_the_days_are_a_setting(two, store, monkeypatch):
    monkeypatch.setenv("CHAT_FEDERATION_SILENCE_DAYS", "2")
    await _queue(two, 3, age_s=2 * 86400 + 60)
    _far(monkeypatch, AWAY)
    await _drain(two)
    assert (await _row(two, 3)).last_error.startswith("the other registry has not answered for 2 days")


async def test_an_erase_is_tried_for_its_ninety_days(two, store, monkeypatch):
    erase = {"event": {"type": "erase"}, "message": {"seq": 3}}
    await _queue(two, 3, age_s=40 * 86400, payload=erase)
    await _queue(two, 4, room=OTHER_ROOM, age_s=91 * 86400, payload={**erase, "message": {"seq": 4}})
    _far(monkeypatch, AWAY)
    await _drain(two)
    young = await _row(two, 3)
    assert young.dropped_at is None and young.attempts == 0 and 3590 <= _gap(young) <= 3601
    await _due_again(two)
    _far(monkeypatch, {3: (True, "HTTP 200"), 4: AWAY})
    await _drain(two)
    old = await _row(two, 4, OTHER_ROOM)
    assert old.dropped_at is not None and old.drop_reason.startswith("an erase that was not taken in 90 days")


async def test_when_it_answers_everything_that_waits_for_it_is_due_and_goes_in_order(two, store, monkeypatch):
    await _queue(two, 3, age_s=7200)
    await _queue(two, 4, age_s=7100)
    await _queue(two, 5, room=OTHER_ROOM, age_s=7000)
    _far(monkeypatch, AWAY)
    await _drain(two)
    for seq, room in ((3, None), (4, None), (5, OTHER_ROOM)):
        assert _gap(await _row(two, seq, room)) > 3000
    # one line that is new is due, and its answer wakes the rest
    await _queue(two, 9, room="room-three", age_s=1)
    sent = _far(monkeypatch, {})
    await _drain(two)
    assert sent == [9], "the others are not due before the answer"
    assert await silence.silent_since() == {} and await silence.woke_at(HOME) > 0
    for seq, room in ((3, None), (4, None), (5, OTHER_ROOM)):
        assert _gap(await _row(two, seq, room)) <= 1
    await _drain(two)
    assert sent[1:] == [3, 4, 5], sent


# peer rows as they are on a registry: a network as `frame` (an operator's registry knows some only as `discovered`), another
# network's operator as `discovered` with its network's trust domain, an operator of one's own as `cloud_operator` with its
# identity. The lines go to the address without its port.
ROWS = [("Network B", "https://b.example:8443", "frame", "b.example", None),
        ("bop", "https://bop.op.example:8443", "discovered", "b.example", None),
        ("ours", "https://ours.op.example:8443", "cloud_operator", "a.example", "spiffe://a.example/operator/ours/registry"),
        ("Network C", "https://c.example:8443", "discovered", "c.example", None),
        ("Network D", "https://d.example:8443", "discovered", "d.example", None),
        ("dop", "https://dop.op.example:8443", "discovered", "d.example", None)]
ADDRESSES = [HOME, "https://bop.op.example", "https://ours.op.example", "https://c.example", "https://d.example",
             "https://dop.op.example"]


@pytest.mark.parametrize("caller,woken", [
    ("spiffe://b.example/service/registry", [HOME]),                      # the network's own call is not its operator's
    ("spiffe://else.example/service/frame-registry/b.example", [HOME]),   # its licence
    ("spiffe://b.example/operator/bop/registry", ["https://bop.op.example"]),
    ("spiffe://a.example/operator/ours/registry", ["https://ours.op.example"]),
    ("spiffe://c.example/service/registry", ["https://c.example"]),       # no frame row there, and only one of that domain
    ("spiffe://d.example/service/registry", []),                          # two rows and no network's: nobody is named
    ("spiffe://b.example/operator/nobody/registry", []),
    ("spiffe://else.example/service/registry", []),
    ("spiffe://b.example/service/canary", []),
    ("not-a-certificate", []),
])
async def test_a_call_with_a_checked_certificate_makes_that_registrys_lines_due_and_no_others(two, store, monkeypatch,
                                                                                            caller, woken):
    async with two.host() as db:
        for name, base, kind, td, identity in ROWS:
            db.add(models.PeerRegistry(owner_developer_id=1, name=name, base_url=base, admin_contact_email="ops@example.org",
                                       status="ACTIVE", discovery_auth_info={}, peer_type=kind, trust_domain=td,
                                       spiffe_id=identity))
        await db.commit()
    import agentvault_registry.database as database
    monkeypatch.setattr(database, "get_db_context", two.host)
    for n, address in enumerate(ADDRESSES):
        await _queue(two, 3 + n, age_s=7200, peer=address, room=f"room-{n}")
    _far(monkeypatch, AWAY)
    await _drain(two)
    assert sorted(await silence.silent_since()) == sorted(ADDRESSES)
    await fed.called_by(caller)
    due = [address for n, address in enumerate(ADDRESSES) if _gap(await _row(two, 3 + n, f"room-{n}")) <= 1]
    assert due == woken
    assert sorted(await silence.silent_since()) == sorted(set(ADDRESSES) - set(woken))


async def test_a_caller_is_looked_at_once_a_minute(store, monkeypatch):
    looked = []

    async def _silent():
        looked.append(1)
        return {}
    monkeypatch.setattr(silence, "silent_since", _silent)
    for _ in range(5):
        await fed.called_by("spiffe://b.example/service/registry")
    assert len(looked) == 1
    fed._CALLERS_LOOKED_AT["spiffe://b.example/service/registry"] -= fed.CALLER_LOOK_S + 1
    await fed.called_by("spiffe://b.example/service/registry")
    assert len(looked) == 2


async def test_six_hours_silent_leaves_the_oldest_line_and_is_counted_apart(two, store, monkeypatch):
    from agentvault_registry.background_tasks import chat_federation_outbox as ob
    await _queue(two, 3, age_s=30000)
    await _queue(two, 4, age_s=100, peer="https://c.example")
    store.h[silence.SINCE_KEY] = {HOME: (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=5)).isoformat()}

    async def _age():
        async with two.host() as db:
            n, oldest, silent = await chat_delivery.waiting_totals(db, list(await silence.long_silent()))
            await ob.publish_waiting(db)
        return n, int((dt.datetime.now(dt.timezone.utc) - oldest).total_seconds()), silent

    n, age, silent = await _age()
    assert (n, silent) == (2, 0) and age >= 30000, "five hours: still the chat delivery's own alarm"
    store.h[silence.SINCE_KEY][HOME] = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=7)).isoformat()
    n, age, silent = await _age()
    assert (n, silent) == (2, 1) and 100 <= age < 200
    assert ob.OUTBOX_SILENT_ROWS._value.get() == 1 and ob.OUTBOX_WAITING_ROWS._value.get() == 2


async def test_the_delivery_page_says_since_when_a_registry_is_silent(two, store, monkeypatch):
    await _queue(two, 3, age_s=100)
    async with two.host() as db:
        (before,) = [p for p in await chat_delivery.delivery_by_peer(db, now=dt.datetime.now(dt.timezone.utc))
                     if p["peer_base_url"] == HOME]
    _far(monkeypatch, AWAY)
    await _drain(two)
    async with two.host() as db:
        (after,) = [p for p in await chat_delivery.delivery_by_peer(db, now=dt.datetime.now(dt.timezone.utc))
                    if p["peer_base_url"] == HOME]
    assert before["silent_since"] is None and after["silent_since"].startswith("20")
