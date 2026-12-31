"""V0682 82-DP: a line still waiting to reach another registry reads as waiting to its sender, and the outbox's waiting
rows and the time the oldest was queued are published for the stack's warning rule.

The host stores a room's line and queues one outbox row per registry its other members live on; the leader delivers
them. While a row waits (the far side down, a row backing off, a row held behind one that is), its sender saw the line
exactly as one that had arrived. Now a page of the thread marks the reader's own lines this registry hosts with the
registries they have not reached yet (`delivery_waiting`, their names); and the outbox worker publishes how many rows
wait (chat_federation_outbox_waiting_rows) and when the oldest of them was queued
(chat_federation_outbox_oldest_waiting_unixtime, 0 when none waits), which monitoring/prometheus_alerts.yml reads.

Driven through two registries' real chat routes on a REAL Postgres (the v0670 harness: the room's host and the home
of a member of the other registry). RED before 82-DP: no field on the page, no gauges.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from tests.test_room_join_states_v0670_db import (  # noqa: E402,F401  (`two` is the harness's fixture)
    HOST, LEAD, MAX, MOD, WHO, ADA_KEY, _ask_from_home, _call, _drain, _say, two,
)

from sqlalchemy import select, update  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import chat_federation as fed  # noqa: E402

O = models.ChatFederationOutbox


async def _ada_in(w):
    """The member of the other registry asks and a moderator lets her in; what that queued is delivered."""
    await _ask_from_home(w)
    r = await _call(w, "host", MOD, "POST", f"/api/v1/chat/rooms/{w.room}/act", json={"action": "accept", "member": ADA_KEY})
    assert r.status_code == 200, r.text
    assert (await _drain(w))["delivered"] >= 1


async def _page(w, who):
    r = await _call(w, "host", who, "GET", f"/api/v1/chat/conversations/{w.room}/messages")
    assert r.status_code == 200, r.text
    return {m["id"]: m for m in r.json()["messages"]}


async def _row(w, line):
    async with w.host() as db:
        return (await db.execute(select(O).where(O.conversation_id == w.room, O.seq == int(line["seq"]),
                                                 O.event_id.is_(None)))).scalars().one()


async def _set(w, row_id, **values):
    async with w.host() as db:
        await db.execute(update(O).where(O.id == row_id).values(**values))
        await db.commit()


def _gauge(name):
    from prometheus_client import REGISTRY
    return REGISTRY.get_sample_value(name)


async def test_the_senders_own_line_reads_waiting_until_the_host_delivers_it(two):
    await _ada_in(two)
    line = await _say(two, MAX, "said while ada's registry is away")
    mine = (await _page(two, MAX))[line["id"]]
    assert mine.get("delivery_waiting") == ["b.example"], mine.get("delivery_waiting")
    # only its sender reads it so: another member of the room reads the line as any other
    assert not (await _page(two, LEAD))[line["id"]].get("delivery_waiting")
    assert (await _drain(two))["delivered"] == 1
    assert not (await _page(two, MAX))[line["id"]].get("delivery_waiting"), "delivered: nothing waits"


async def test_a_line_whose_rows_all_arrived_or_were_dropped_does_not_wait_and_one_given_up_still_does(two):
    await _ada_in(two)
    earlier = await _say(two, MAX, "an earlier line, delivered")
    assert (await _drain(two))["delivered"] == 1
    line = await _say(two, MAX, "a line the worker gave up on")
    row = await _row(two, line)
    await _set(two, row.id, attempts=fed.MAX_ATTEMPTS, last_error="HTTP 503")
    page = await _page(two, MAX)
    assert not page[earlier["id"]].get("delivery_waiting")
    assert page[line["id"]].get("delivery_waiting") == ["b.example"], "given up, it has still not arrived: it waits for an admin"
    await _set(two, row.id, dropped_at=row.created_at, drop_reason="the member left")
    assert not (await _page(two, MAX))[line["id"]].get("delivery_waiting"), "an admin dropped it: nothing waits any more"


async def test_the_waiting_rows_and_the_time_the_oldest_was_queued_are_published(two):
    from agentvault_registry.background_tasks import chat_federation_outbox as ob
    await _ada_in(two)
    async with two.host() as db:
        await ob.publish_waiting(db)
    assert _gauge("chat_federation_outbox_waiting_rows") == 0
    assert _gauge("chat_federation_outbox_oldest_waiting_unixtime") == 0, "nothing waits: 0, never the time of a delivered row"
    first = await _say(two, MAX, "first")
    second = await _say(two, MAX, "second")
    third = await _say(two, MAX, "third")
    r1, r2, r3 = await _row(two, first), await _row(two, second), await _row(two, third)
    await _set(two, r1.id, dropped_at=r1.created_at, drop_reason="dropped by an admin")      # a dropped row waits no more
    async with two.host() as db:
        await ob.publish_waiting(db)
    assert _gauge("chat_federation_outbox_waiting_rows") == 2
    assert _gauge("chat_federation_outbox_oldest_waiting_unixtime") == pytest.approx(r2.created_at.timestamp(), abs=0.001)
    assert r3.created_at >= r2.created_at


async def test_the_leaders_cycle_publishes_them_after_its_drain(two, monkeypatch):
    from agentvault_registry.background_tasks import chat_federation_outbox as ob
    await _ada_in(two)
    line = await _say(two, MAX, "the far side answers 503")

    async def _down(target, kwargs, headers, payload):
        return False, "HTTP 503"
    monkeypatch.setattr(fed, "_post_envelope", _down)
    monkeypatch.setattr(ob, "async_session_factory", two.host)
    token = WHO.set(HOST)
    try:
        await ob._drain_once()
    finally:
        WHO.reset(token)
    row = await _row(two, line)
    # 91-QR: a 503 is silence: no try is counted, the line waits and comes again later
    assert row.attempts == 0 and row.delivered_at is None and row.last_error == "HTTP 503", row.last_error
    assert row.next_attempt_at > row.created_at, "the drain tried it once and it backs off"
    assert _gauge("chat_federation_outbox_waiting_rows") == 1
    assert _gauge("chat_federation_outbox_oldest_waiting_unixtime") == pytest.approx(row.created_at.timestamp(), abs=0.001)
