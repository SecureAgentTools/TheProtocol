"""90-HA: what a hand-in on work that already has a delivery is, and what is said about it (services/hand_again)."""
from __future__ import annotations

import datetime as dt

import pytest

from agentvault_registry.services import hand_again as ha

NOW = dt.datetime.now(dt.timezone.utc)
AHEAD, PAST = NOW + dt.timedelta(days=3), NOW - dt.timedelta(minutes=1)
OLD, NEW = {"report": "v1"}, {"report": "v2"}


def judge(offered, *, standing_no=1, number=None, again_until=AHEAD, standing=OLD):
    return ha.judge(standing_no=standing_no, standing=standing, offered=offered, number=number, again_until=again_until, closed="closed")


def refused(offered, **kw):
    with pytest.raises(ha.Refused) as no:
        judge(offered, **kw)
    return no.value.sentence


def test_a_new_delivery_is_taken_only_while_the_failed_test_leaves_the_work_open():
    assert judge(NEW) == "new" and judge(NEW, number=2) == "new"
    for until in (None, PAST):
        assert refused(NEW, again_until=until) == "closed"
    assert judge(NEW, again_until=AHEAD.isoformat()) == "new", "a date as text is read too"


def test_the_same_delivery_again_changes_nothing():
    assert judge(OLD) == "done" and judge(OLD, number=1) == "done"
    assert judge(OLD, again_until=None) == "done", "the repeat of a delivery that stands is done, open or not"
    assert refused(OLD, number=2) == "Nothing in it changed since the test failed."
    assert refused(OLD, number=5) == "Delivery 1 stands."


def test_other_content_for_a_number_that_is_taken_is_refused_with_the_number_that_stands():
    assert refused(NEW, number=1) == "Delivery 1 stands. Another one is number 2."
    assert refused(NEW, standing_no=3, number=2) == "Delivery 3 stands. Another one is number 4."


def test_the_last_delivery_the_setting_allows_takes_no_other(monkeypatch):
    assert judge(NEW, standing_no=9) == "new" and refused(NEW, standing_no=10) == "closed"
    monkeypatch.setenv("WORK_DELIVERIES_MAX", "1")
    assert refused(NEW) == "closed" and ha.offer(AHEAD, 1, None) is None, "one delivery, as before"
    monkeypatch.setenv("WORK_DELIVERIES_MAX", "3")
    assert judge(NEW, standing_no=2) == "new" and refused(NEW, standing_no=3) == "closed"
    assert ha.offer(AHEAD, 3, None) is None
    monkeypatch.setenv("WORK_DELIVERIES_MAX", "nonsense")
    assert ha.max_deliveries() == 10


def test_an_answer_says_until_when_and_which_number_comes_next():
    assert ha.offer(AHEAD, 1, "test") == {"until": AHEAD.isoformat(), "number": 2, "by": "test"}
    assert ha.offer(AHEAD, None, None) == {"until": AHEAD.isoformat(), "number": 2, "by": "test"}     # a time from before 91-CH
    assert ha.offer(AHEAD, 1, "payer")["by"] == "payer"      # V0691 91-CH: who left the time
    assert ha.offer(PAST, 1, "payer") is None and ha.offer(None, 1, None) is None


def test_an_act_that_names_no_delivery_means_the_first():
    assert ha.named(None) == 1 and ha.named(3) == 3


def test_the_refusal_of_an_act_on_an_older_delivery_says_when_the_newer_one_came():
    today = NOW.replace(hour=14, minute=2, second=0, microsecond=0)
    assert ha.other_delivery_sentence(2, today) == "A newer delivery came at 14:02 UTC. Look at it first. It is delivery 2."
    before = dt.datetime(2026, 1, 5, 9, 30, tzinfo=dt.timezone.utc)
    assert ha.other_delivery_sentence(2, before) == "A newer delivery came at 05 Jan 09:30 UTC. Look at it first. It is delivery 2."
    assert ha.other_delivery_sentence(2, None) == "Delivery 2 stands. Look at it first."


def test_the_work_date_is_the_orders_deadline_or_the_parts_own_date_else_the_contracts():
    assert ha.work_date("guild_work_order", {"deadline": AHEAD}) == AHEAD
    assert ha.work_date("contract_milestone", {"_milestone": {"due_at": AHEAD}, "deadline": PAST}) == AHEAD
    assert ha.work_date("contract_milestone", {"_milestone": {"due_at": None}, "deadline": PAST}) == PAST
    assert ha.work_date("contract_milestone", {"_milestone": {}, "deadline": None}) is None


def test_on_time_reads_the_first_delivery_not_the_last():
    from agentvault_registry.services.track_record import _on_time
    awarded = NOW - dt.timedelta(days=10)
    row = {"eta_seconds": 86400, "awarded_at": awarded, "submitted_at": NOW}
    assert _on_time({**row, "first_submitted_at": awarded + dt.timedelta(hours=2)}) is True
    assert _on_time(row) is False, "an order from before the first delivery was kept reads the delivery that stands"


class _Events:
    """contract_events as the home holds the first relay of a key."""

    def __init__(self, first):
        self.first = first

    async def execute(self, *_a, **_k):
        first = self.first

        class _One:
            def scalar(self):
                return first
        return _One()


@pytest.mark.asyncio
async def test_a_known_key_with_other_content_is_refused_not_called_applied():
    """A provider's registry of an earlier release sends one key for every delivery of a part."""
    from fastapi import HTTPException

    from agentvault_registry.routers.contract_federation import _same_delivery_as_first
    db = _Events({"payload": {"seq": 1, "deliverable": OLD}})
    await _same_delivery_as_first(db, "ctr_1", "k", {"seq": 1, "deliverable": OLD})
    with pytest.raises(HTTPException) as no:
        await _same_delivery_as_first(db, "ctr_1", "k", {"seq": 1, "deliverable": NEW})
    assert no.value.status_code == 409 and "with other content" in no.value.detail


@pytest.mark.asyncio
async def test_a_copy_sends_a_second_delivery_under_its_own_number_and_nothing_to_an_older_home(monkeypatch):
    from fastapi import HTTPException

    from agentvault_registry.routers import contracts_v2 as v2
    sent: list = []
    part: dict = {}

    async def _part(*_a):
        return part

    async def _relay(_db, _rep, _actor, _action, *, cid, payload=None, number=None):
        sent.append((number, payload.get("delivery")))
        return {"ok": True}

    monkeypatch.setattr(v2, "_copy_part", _part)
    monkeypatch.setattr(v2, "_relay_to_home", _relay)
    rep = {"home_registry": "https://home.example.org"}

    async def send(deliverable, number=None):
        return await v2._relay_delivery(None, rep, "did:a:worker", "ctr_1", 1, deliverable, number)

    part = {"seq": 1, "status": "pending"}
    await send(OLD)
    part = {"seq": 1, "status": "submitted", "delivery": 1, "deliverable": OLD}
    await send(NEW)                 # a new one: number 2, in the key
    await send(OLD)                 # the one that stands again: the first delivery's own key
    await send(NEW, number=2)
    assert sent == [(None, None), (2, None), (1, None), (2, 2)]
    part = {"seq": 1, "status": "submitted"}          # a home of an earlier release says no numbers
    with pytest.raises(HTTPException) as no:
        await send(NEW)
    assert no.value.status_code == 409 and "takes no second delivery" in no.value.detail and len(sent) == 4


class _Rows:
    """The two reads of the exclusion: the code rail's states of an order, and whether a quantum test was agreed."""

    def __init__(self, states=(), quantum=False):
        self.states, self.quantum = list(states), quantum

    async def execute(self, sql, *_a, **_k):
        rows = self.states if "code_changes" in str(sql) else ([1] if self.quantum else [])

        class _Result:
            def scalars(self):
                return self

            def all(self):
                return rows

            def first(self):
                return rows[0] if rows else None
        return _Result()


@pytest.mark.asyncio
async def test_no_second_delivery_where_one_verdict_is_all_there_is():
    from agentvault_registry.services.code_changes import SWEEP_OWNED_STATES


    async def excluded(rail="guild_work_order", kind="schema", spec="deliver a report", **db):
        return await ha._not_for(_Rows(**db), rail, "gwo_1", 1, {"spec": spec}, kind)

    assert await excluded() is False and await excluded("contract_milestone") is False
    assert await excluded(kind="tolerance") is True and await excluded("contract_milestone", kind="tolerance") is True
    assert await excluded(quantum=True) is True and await excluded("contract_milestone", quantum=True) is True
    assert await excluded(spec="eval_bounty://7/0.8\nanswer the questions") is True
    assert await excluded(states=["balloting"]) is True, "the code rail still owns it"
    assert "withdrawn" not in SWEEP_OWNED_STATES and await excluded(states=["withdrawn"]) is False


def test_the_home_registry_hands_the_hosts_offer_on_in_its_own_shape():
    from agentvault_registry.services import guild_cross_root as gcr
    offer = {"until": "2026-12-01T00:00:00+00:00", "number": 2}
    assert gcr.their_order({"id": "x", "hand_in_again": {**offer, "more": "not asked for"}}).get("hand_in_again") == offer
    for said in ({"id": "x"}, {"id": "x", "hand_in_again": "yes"}, {"id": "x", "hand_in_again": None}):
        assert "hand_in_again" not in gcr.their_order(said), said
