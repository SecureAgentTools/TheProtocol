"""V0691 91-CH on a REAL PostgreSQL: a round of changes on a delivery, for orders and contracts (services/work_steps).

The payer says what should change and until when. While that time runs nobody ends the work over the other's head; the worker
hands in again or says that it stays. The routes themselves are called. The world is 90-HA's (skipped without ORGS_TEST_DB).
"""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

# the skip stands under this file's own name: the peer module below skips at its import, and CI counts a skip by the file it names
if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402
from tests.test_hand_in_again_90ha_db import (ATTESTOR, POSTER, WORKER, _agreed_contract, _award, _fail, _hand_in, _order, _part, _refusal,  # noqa: E402,F401
                                              _row, _submit_part, _verify, heard, poster, w, worker)
from agentvault_registry import models  # noqa: E402
from agentvault_registry.background_tasks import guild_order_reaper  # noqa: E402
from agentvault_registry.routers import contracts as legacy  # noqa: E402
from agentvault_registry.routers import contracts_v2 as v2  # noqa: E402
from agentvault_registry.routers import disputes  # noqa: E402
from agentvault_registry.routers import guild as g  # noqa: E402
from agentvault_registry.routers import org_commission as oc  # noqa: E402
from agentvault_registry.routers import organizations as orgs  # noqa: E402
from agentvault_registry.services import contract_live_card  # noqa: E402
from agentvault_registry.services import contract_settlement as cs  # noqa: E402
from agentvault_registry.services import guild_live_card  # noqa: E402
from agentvault_registry.services import guild_contract_mirror as mirror  # noqa: E402
from agentvault_registry.services import hand_again  # noqa: E402
from agentvault_registry.services import guild_reputation  # noqa: E402
from agentvault_registry.services import work_steps  # noqa: E402

def _in(**kw):
    return dt.datetime.now(dt.timezone.utc) + dt.timedelta(**kw)


async def _ask(w, oid="gwo_h1", until=None, words="Name the sources.", delivery=None, who=poster):
    async with w.mk() as s:
        return await g.ask_changes(oid, work_steps.ChangesIn(words=words, until=until or w.soon + dt.timedelta(days=2), delivery=delivery),
                                   agent=who, db=s)


async def _stays(w, oid="gwo_h1", who=worker):
    async with w.mk() as s:
        return await g.changes_stay(oid, agent=who, db=s)


async def _more(w, until, oid="gwo_h1", who=poster):
    async with w.mk() as s:
        return await g.more_time(oid, work_steps.UntilIn(until=until), agent=who, db=s)


async def _round(w, oid="gwo_h1", number=1):
    return await _row(w, "SELECT words, answer, answered_by, until, held, digest FROM work_steps WHERE work=:o AND number=:n",
                      o=oid, n=number)


async def _row_of(w, oid="gwo_h1"):
    return await _row(w, "SELECT status, delivery_no, again_until, again_by, round_no, deadline FROM guild_work_orders WHERE id=:o", o=oid)


async def _read(w, reader, oid="gwo_h1"):
    async with w.mk() as s:
        return (await g.order_detail(oid, db=s, dev=None, reader=reader))["order"]


async def _delivered(w, oid="gwo_h1"):
    await _award(w, oid)
    await _hand_in(w, oid, {"report": "v1"})


async def test_an_ask_opens_a_round_and_its_date_becomes_the_orders_date(w):
    await _delivered(w)
    until = w.soon + dt.timedelta(days=2)
    out = await _ask(w, until=until)
    assert (out["round"], out["of"], out["delivery"], out["status"]) == (1, 3, 1, "submitted")
    o = await _row_of(w)
    assert (o["status"], o["round_no"], o["again_by"]) == ("submitted", 1, "payer")
    assert o["again_until"] == until and o["deadline"] == until
    step = await _round(w)
    assert step["words"] == "Name the sources." and step["answer"] is None and step["until"] == until and step["held"] == 5
    assert step["digest"].startswith("sha256:")
    event = await _row(w, "SELECT actor_did, payload FROM guild_order_events WHERE order_id='gwo_h1' AND event_type='changes_asked'")
    assert event["actor_did"] == POSTER and event["payload"]["round"] == 1 and "Name the sources." not in str(event["payload"])
    code, why = await _refusal(_verify(w, "gwo_h1", False))
    assert code == 409 and why == work_steps.waits_sentence(until)
    assert (await _order(w, "gwo_h1"))["status"] == "submitted"
    seen = await _read(w, {"kind": "agent", "agent_did": WORKER})
    assert [(c["round"], c["words"], c["answer"]) for c in seen["changes"]] == [(1, "Name the sources.", None)]
    assert seen["again_by"] == "payer" and seen["round_no"] == 1
    assert "changes" not in await _read(w, None)          # the order is public, the words are not


async def test_the_date_of_a_round_and_its_words_are_bounded(w):
    await _delivered(w)
    for until, say in ((_in(hours=2), "at least 24 hours away"), (w.soon - dt.timedelta(days=1), "may not lie before"),
                       (w.soon + dt.timedelta(days=31), "at most 30 days after")):
        code, why = await _refusal(_ask(w, until=until))
        assert code == 422 and say in why, why
    code, why = await _refusal(_ask(w, words="   "))
    assert code == 422 and why.startswith("Say what should change")
    assert (await _row_of(w))["round_no"] == 0
    code, why = await _refusal(_ask(w, who=worker))
    assert code == 403


async def test_the_worker_hands_in_again_during_a_round_even_with_the_same_content(w):
    await _delivered(w)
    await _ask(w)
    out = await _hand_in(w, "gwo_h1", {"report": "v1"}, 2)
    assert out["delivery"] == 2 and "hand_in_again" not in out
    o = await _row_of(w)
    assert (o["delivery_no"], o["again_by"], o["round_no"]) == (2, None, 1)
    step = await _round(w)
    assert (step["answer"], step["answered_by"]) == ("handed_in", WORKER)
    await _verify(w, "gwo_h1", False, 2)
    assert (await _order(w, "gwo_h1"))["status"] == "disputed"


async def test_it_stays_hands_the_answer_back_to_the_poster(w):
    await _delivered(w)
    assert (await _refusal(_stays(w)))[1] == "No changes are asked for at the moment."
    await _ask(w)
    assert (await _refusal(_stays(w, who=poster)))[0] == 403
    out = await _stays(w)
    assert out["answer"] == "stays"
    o = await _row_of(w)
    assert o["again_by"] is None and o["again_until"] <= _in(seconds=1)
    assert (await _round(w))["answer"] == "stays"
    await _verify(w, "gwo_h1", False)
    assert (await _order(w, "gwo_h1"))["status"] == "disputed"


async def test_three_rounds_and_then_accept_or_reject(w, monkeypatch):
    await _delivered(w)
    for n in (1, 2, 3):
        assert (await _ask(w, until=w.soon + dt.timedelta(days=2 + n)))["round"] == n
        await _stays(w)
    code, why = await _refusal(_ask(w, until=w.soon + dt.timedelta(days=9)))
    assert (code, why) == (409, "Changes were asked 3 times: accept the delivery or reject it.")
    monkeypatch.setenv("WORK_CHANGES_MAX", "0")
    code, why = await _refusal(_ask(w, until=w.soon + dt.timedelta(days=9)))
    assert code == 409 and why.startswith("This registry takes no round of changes")


async def test_a_second_ask_waits_for_the_first(w):
    await _delivered(w)
    await _ask(w)
    code, why = await _refusal(_ask(w, until=w.soon + dt.timedelta(days=4)))
    assert code == 409 and why.startswith("Changes are already asked until")


async def test_a_date_that_passes_uses_the_round_up(w):
    await _delivered(w)
    await _ask(w)
    async with w.mk() as s:
        await s.execute(text("UPDATE guild_work_orders SET again_until = now() - interval '1 hour' WHERE id='gwo_h1'"))
        await s.commit()
    assert (await _refusal(_hand_in(w, "gwo_h1", {"report": "v2"}, 2)))[0] == 409
    await _verify(w, "gwo_h1", False)
    assert (await _order(w, "gwo_h1"))["status"] == "disputed"


async def test_a_failed_test_does_not_take_the_place_of_the_round(w):
    await _delivered(w)
    until = w.soon + dt.timedelta(days=2)
    await _ask(w, until=until)
    await _fail(w, "gwo_h1")
    o = await _row_of(w)
    assert o["again_by"] == "payer" and o["again_until"] == until
    await _stays(w)
    assert (await _row_of(w))["again_by"] is None


async def test_accepting_what_lies_there_pays_and_closes_the_round(w, monkeypatch):
    async def paid(*a, **k):
        return None
    monkeypatch.setattr(g, "_payout_with_royalty", paid)
    await _delivered(w)
    await _fail(w, "gwo_h1", outcome="passed")          # the agreed test has to have passed for an accept
    await _ask(w)
    out = await _verify(w, "gwo_h1", True)
    assert out["status"] == "settled"
    assert (await _round(w))["answer"] == "accepted"


async def test_more_time_moves_the_date_of_an_order_in_work_and_of_an_open_round(w):
    await _award(w, "gwo_h1")
    later = w.soon + dt.timedelta(days=5)
    assert (await _more(w, later))["until"] == later.isoformat()
    assert (await _row_of(w))["deadline"] == later
    assert (await _refusal(_more(w, w.soon)))[0] == 422
    assert (await _refusal(_more(w, later + dt.timedelta(days=91))))[0] == 422
    assert (await _refusal(_more(w, later + dt.timedelta(days=1), who=worker)))[0] == 403
    await _hand_in(w, "gwo_h1", {"report": "v1"})
    assert (await _refusal(_more(w, later + dt.timedelta(days=1))))[1] == "There is no time running that could be extended."
    await _ask(w, until=later + dt.timedelta(days=2))
    further = later + dt.timedelta(days=4)
    await _more(w, further)
    o = await _row_of(w)
    assert (o["again_until"], o["deadline"], o["again_by"]) == (further, further, "payer")
    assert (await _round(w))["until"] == further


async def test_a_contracts_round_holds_the_client_and_moves_what_comes_after(w):
    await _agreed_contract(w)
    later = _in(days=40)
    async with w.mk() as s:
        s.add(models.ContractMilestone(id="ctm_h2", contract_id="ctr_h1", seq=2, title="part two", amount=1, status="pending", due_at=later))
        await s.commit()
    await _submit_part(w, {"report": "v1"})
    before = await _row(w, "SELECT deadline FROM contracts WHERE id='ctr_h1'")
    until = w.soon + dt.timedelta(days=3)
    async with w.mk() as s:
        out = await v2.ask_changes_v2("ctr_h1", 1, work_steps.ChangesIn(words="Add the totals.", until=until), request=None,
                                      agent=poster, db=s)
    assert (out["round"], out["delivery"]) == (1, 1)
    part = await _row(w, "SELECT again_until, again_by, round_no, due_at FROM contract_milestones WHERE contract_id='ctr_h1' AND seq=1")
    assert (part["again_by"], part["round_no"]) == ("payer", 1) and part["again_until"] == until and part["due_at"] == until
    second = await _row(w, "SELECT due_at FROM contract_milestones WHERE contract_id='ctr_h1' AND seq=2")
    deadline = (await _row(w, "SELECT deadline FROM contracts WHERE id='ctr_h1'"))["deadline"]
    cost = dt.timedelta(days=3)          # the new date is three days past the date the work had
    assert abs(second["due_at"] - later - cost) < dt.timedelta(minutes=1)
    assert abs(deadline - before["deadline"] - cost) < dt.timedelta(minutes=1)

    async with w.mk() as s:
        read = await v2.get_contract_v2("ctr_h1", request=None, actor={"kind": "agent", "agent_did": WORKER}, db=s)
    assert [c["words"] for c in read["milestones"][0]["changes"]] == ["Add the totals."] and "changes" not in read["milestones"][1]

    async with w.mk() as s:
        code, why = await _refusal(v2.reject_milestone("ctr_h1", 1, v2.RejectIn(), None, agent=poster, db=s))
    assert (code, why) == (409, work_steps.waits_sentence(until))
    async with w.mk() as s:
        code, why = await _refusal(v2.dispute_as(s, "ctr_h1", POSTER, "not good enough"))
    assert (code, why) == (409, work_steps.waits_sentence(until))
    async with w.mk() as s:
        code, why = await _refusal(v2.cancel_as(s, "ctr_h1", POSTER))
    assert (code, why) == (409, work_steps.waits_sentence(until))
    async with w.mk() as s:
        code, why = await _refusal(legacy.mark_contract_failed("ctr_h1", legacy.ContractMarkFailed(reason="x"), db=s, current_agent=poster))
    assert (code, why) == (409, work_steps.waits_sentence(until))
    assert (await _part(w))["status"] == "submitted"

    done = await _submit_part(w, {"report": "v2"}, 2)
    assert done["delivery"] == 2
    assert (await _round(w, "ctr_h1"))["answer"] == "handed_in"
    async with w.mk() as s:
        await v2.reject_milestone("ctr_h1", 1, v2.RejectIn(delivery=2), None, agent=poster, db=s)
    assert (await _part(w))["status"] == "rejected"


async def test_the_provider_of_a_contract_may_still_open_a_dispute_and_say_it_stays(w):
    await _agreed_contract(w)
    await _submit_part(w, {"report": "v1"})
    async with w.mk() as s:
        await v2.ask_changes_v2("ctr_h1", 1, work_steps.ChangesIn(words="Again.", until=w.soon + dt.timedelta(days=3)), request=None,
                                agent=poster, db=s)
    async with w.mk() as s:
        out = await v2.changes_stay_v2("ctr_h1", 1, request=None, agent=worker, db=s)
    assert out["answer"] == "stays"
    async with w.mk() as s:
        await v2.ask_changes_v2("ctr_h1", 1, work_steps.ChangesIn(words="Once more.", until=w.soon + dt.timedelta(days=4)), request=None,
                                agent=poster, db=s)
    async with w.mk() as s:
        out = await v2.dispute_as(s, "ctr_h1", WORKER, "the ask is unfair")
    assert out["status"] == "disputed"


@pytest.mark.parametrize("first,second,counted", [(4, None, 4), (4, 2, 2), (None, 5, 5), (None, None, None)])
async def test_the_last_stars_given_on_any_part_count_when_the_contract_completes(w, monkeypatch, first, second, counted):
    rated = []

    async def fold(db, relation, client, provider, stars, amount):
        rated.append(stars)

    async def paid(*a, **k):
        return None
    monkeypatch.setattr(guild_reputation, "fold_if_scored", fold)
    monkeypatch.setattr(cs, "_pay_legs", paid)
    async with w.mk() as s:
        await s.execute(text("UPDATE contracts SET status='agreed', escrow_ref='escrow-test', total_amount=6 WHERE id='ctr_h1'"))
        s.add(models.ContractMilestone(id="ctm_h2", contract_id="ctr_h1", seq=2, title="part two", amount=1, status="pending"))
        await s.commit()
    answers = []
    for seq, stars in ((1, first), (2, second)):
        async with w.mk() as s:
            await v2.submit_as(s, "ctr_h1", seq, WORKER, {"report": f"part {seq}"})
        async with w.mk() as s:
            answers.append(await v2.release_milestone("ctr_h1", seq, v2.ReleaseIn(stars=stars), None, agent=poster, db=s))
    assert [a["completed"] for a in answers] == [False, True]
    assert ("note" in answers[0]) is (first is not None) and "note" not in answers[1]
    assert rated == ([] if counted is None else [counted])


async def test_the_read_says_when_the_payment_would_be_refused_and_why(w, monkeypatch):
    await _delivered(w)
    who = {"kind": "agent", "agent_did": POSTER}
    assert "pay_refused" not in await _read(w, who)
    await _fail(w, "gwo_h1")
    assert (await _read(w, who))["pay_refused"] == {"code": "test_failed"}
    code, why = await _refusal(_verify(w, "gwo_h1", True))
    assert code == 409 and why.startswith("acceptance_verdict_failed")
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "shadow")          # the gate only logs here: the button stays
    assert "pay_refused" not in await _read(w, who)
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    await _hand_in(w, "gwo_h1", {"report": "v2"}, 2)
    assert "pay_refused" not in await _read(w, who)


async def test_a_contracts_part_says_it_too(w):
    await _agreed_contract(w)
    await _submit_part(w, {"report": "v1"})

    async def part():
        async with w.mk() as s:
            read = await v2.get_contract_v2("ctr_h1", request=None, actor={"kind": "agent", "agent_did": POSTER}, db=s)
        return read["milestones"][0]
    assert "pay_refused" not in await part()
    await _fail(w, "ctr_h1", "contract_milestone", 1)
    assert (await part())["pay_refused"] == {"code": "test_failed"}


async def test_the_read_offers_a_round_only_while_the_ask_would_be_taken(w, monkeypatch):
    await _delivered(w)
    who = {"kind": "agent", "agent_did": POSTER}
    assert (await _read(w, who))["may_ask"] == {"left": 3, "of": 3}
    assert "may_ask" not in await _read(w, {"kind": "agent", "agent_did": "did:theprotocol:someone-else"})
    await _ask(w)
    assert "may_ask" not in await _read(w, who)          # one is open
    await _stays(w)
    assert (await _read(w, who))["may_ask"] == {"left": 2, "of": 3}
    monkeypatch.setenv("WORK_CHANGES_MAX", "0")
    assert "may_ask" not in await _read(w, who)


async def test_a_contracts_part_offers_its_rounds_the_same_way(w, monkeypatch):
    await _agreed_contract(w)
    await _submit_part(w, {"report": "v1"})

    async def part():
        async with w.mk() as s:
            read = await v2.get_contract_v2("ctr_h1", request=None, actor={"kind": "agent", "agent_did": POSTER}, db=s)
        return read["milestones"][0]
    assert (await part())["may_ask"] == {"left": 3, "of": 3}
    monkeypatch.setenv("WORK_CHANGES_MAX", "0")
    assert "may_ask" not in await part()


async def test_each_step_of_a_round_reaches_the_one_who_has_to_act(w, heard):
    await _delivered(w)
    until = w.soon + dt.timedelta(days=2)
    await _ask(w, until=until)
    got = await heard.lines(WORKER, "asks for changes")
    assert len(got) == 1 and f"Hand it in again by {work_steps.stamp(until)}, or say that it stays." in got[0], got
    assert ("work.changes_asked", (WORKER,)) in w.told
    await _stays(w)
    assert len(await heard.lines(POSTER, "stays as it is")) == 1
    assert ("work.changes_stays", (POSTER,)) in w.told
    await _ask(w, until=until + dt.timedelta(days=1))
    further = until + dt.timedelta(days=3)
    await _more(w, further)
    got = await heard.lines(WORKER, "More time for")
    assert len(got) == 1 and f"Now until {work_steps.stamp(further)}." in got[0], got


async def test_the_two_sides_of_a_contract_hear_it_too(w, heard):
    await _agreed_contract(w)
    await _submit_part(w, {"report": "v1"})
    until = w.soon + dt.timedelta(days=3)
    async with w.mk() as s:
        await v2.ask_changes_v2("ctr_h1", 1, work_steps.ChangesIn(words="Add the totals.", until=until), request=None, agent=poster, db=s)
    got = await heard.lines(WORKER, "asks for changes")
    assert len(got) == 1 and work_steps.stamp(until) in got[0] and "Add the totals." not in got[0], got
    async with w.mk() as s:
        await v2.changes_stay_v2("ctr_h1", 1, request=None, agent=worker, db=s)
    assert len(await heard.lines(POSTER, "stays as it is")) == 1
    assert ("work.changes_stays", (POSTER,)) in w.told and ("work.changes_asked", (WORKER,)) in w.told


# ── the review's seven points ────────────────────────────────────────────────

async def _run_out(w, oid="gwo_h1"):
    """The date of the open round passes."""
    async with w.mk() as s:
        await s.execute(text("UPDATE guild_work_orders SET again_until = now() - interval '1 hour' WHERE id = :o"), {"o": oid})
        await s.execute(text("UPDATE work_steps SET until = now() - interval '1 hour' WHERE work = :o AND answer IS NULL"), {"o": oid})
        await s.commit()


async def test_more_time_leaves_a_round_whose_date_passed_as_it_was(w):
    await _delivered(w)
    first = w.soon + dt.timedelta(days=2)
    await _ask(w, until=first)
    await _run_out(w)
    passed = (await _round(w, number=1))["until"]
    await _ask(w, until=first + dt.timedelta(days=1))
    further = first + dt.timedelta(days=3)
    await _more(w, further)
    assert (await _round(w, number=1))["until"] == passed and (await _round(w, number=2))["until"] == further
    await _hand_in(w, "gwo_h1", {"report": "v2"})
    assert (await _round(w, number=1))["answer"] is None and (await _round(w, number=2))["answer"] == "handed_in"


async def test_after_a_failed_test_a_round_does_not_take_the_same_content_again(w):
    await _delivered(w)
    await _fail(w, "gwo_h1")
    await _ask(w)
    code, why = await _refusal(_hand_in(w, "gwo_h1", {"report": "v1"}, number=2))
    assert (code, why) == (409, hand_again.NOTHING_CHANGED)
    assert (await _row_of(w))["delivery_no"] == 1 and (await _round(w))["answer"] is None


async def test_a_delivery_the_test_passed_may_come_again_in_a_round(w):
    await _delivered(w)
    await _fail(w, "gwo_h1", outcome="passed")
    await _ask(w)
    await _hand_in(w, "gwo_h1", {"report": "v1"}, number=2)
    assert (await _row_of(w))["delivery_no"] == 2


@pytest.mark.parametrize("way", ["spine", "older"])
async def test_the_two_ways_into_a_contract_part_hold_the_same(w, way):
    await _agreed_contract(w)

    async def hand(number=None):
        if way == "spine":
            return await _submit_part(w, {"pr_url": "https://example.org/pr/1"}, number)
        async with w.mk() as s:
            return await legacy.submit_contract_work(
                "ctr_h1", legacy.ContractSubmit(pr_url="https://example.org/pr/1", delivery=number), db=s, current_agent=worker)
    await hand()
    await _fail(w, "ctr_h1", rail="contract_milestone", seq=1)
    async with w.mk() as s:
        await v2.ask_changes_v2("ctr_h1", 1, work_steps.ChangesIn(words="Add the totals.", until=w.soon + dt.timedelta(days=3)),
                                request=None, agent=poster, db=s)
    code, why = await _refusal(hand(2))
    assert (code, why) == (409, hand_again.NOTHING_CHANGED), why
    assert (await _part_times(w))["delivery_no"] == 1


async def _part_times(w):
    return await _row(w, "SELECT status, again_until, again_by, delivery_no FROM contract_milestones WHERE contract_id='ctr_h1' AND seq=1")


async def _contract_round(w):
    return await _row(w, "SELECT answer, answered_by FROM work_steps WHERE work='ctr_h1' AND number=1")


async def test_the_providers_dispute_ends_the_round_and_the_client_may_reject(w):
    await _agreed_contract(w)
    await _submit_part(w, {"report": "v1"})
    async with w.mk() as s:
        await v2.ask_changes_v2("ctr_h1", 1, work_steps.ChangesIn(words="Add the totals.", until=w.soon + dt.timedelta(days=3)),
                                request=None, agent=poster, db=s)
    async with w.mk() as s:
        filed = await v2.dispute_as(s, "ctr_h1", WORKER, "Nothing is missing.")
    part = await _part_times(w)
    assert part["again_by"] is None and part["again_until"] <= dt.datetime.now(dt.timezone.utc)
    assert dict(await _contract_round(w)) == {"answer": "disputed", "answered_by": WORKER}
    async with w.mk() as s:
        read = await v2.get_contract_v2("ctr_h1", request=None, actor={"kind": "agent", "agent_did": POSTER}, db=s)
    assert "hand_in_again" not in read["milestones"][0]
    # point 6: whoever reads the dispute reads the words, with the part they are about
    assert filed["ddr_dispute_id"] is not None
    async with w.mk() as s:
        seen = await disputes.get_dispute(int(filed["ddr_dispute_id"]), actor={"kind": "agent", "agent_did": POSTER}, db=s)
    assert [(c["part"], c["words"], c["answer"]) for c in seen.changes] == [(1, "Add the totals.", "disputed")]
    async with w.mk() as s:
        out = await v2.reject_milestone("ctr_h1", 1, v2.RejectIn(reason="not what was agreed"), request=None, agent=poster, db=s)
    assert out["status"] == "disputed"


async def test_an_order_taken_into_dispute_by_the_reaper_ends_its_round(w):
    await _delivered(w)
    await _ask(w)
    async with w.mk() as s:
        assert await guild_order_reaper._flag_disputed(s, "gwo_h1", POSTER, WORKER, {"reason": "test"}, "submitted")
    o = await _row_of(w)
    assert o["status"] == "disputed" and o["again_by"] is None and o["again_until"] <= dt.datetime.now(dt.timezone.utc)
    step = await _round(w)
    assert (step["answer"], step["answered_by"]) == ("disputed", "reaper")


async def _shown(w, oid="gwo_h1"):
    """The contract an order is shown as, and its one part."""
    return await _row(w, "SELECT c.deadline, m.status, m.due_at, m.again_by, m.again_until, m.round_no FROM guild_work_orders o "
                         "JOIN contracts c ON c.id = o.contract_id JOIN contract_milestones m ON m.contract_id = c.id "
                         "WHERE o.id = :o", o=oid)


async def _show(w, oid="gwo_h1"):
    async with w.mk() as s:
        await mirror.sync_from_order(s, oid)


async def test_the_dates_of_the_contract_an_order_is_shown_as_follow_a_round(w, monkeypatch):
    monkeypatch.setenv("GUILD_MINTS_CONTRACTS", "true")
    await _award(w, "gwo_h1")
    await _show(w)
    further = w.soon + dt.timedelta(days=4)
    await _more(w, further)                                   # while the work is not handed in yet
    shown = await _shown(w)
    assert (shown["status"], shown["due_at"], shown["deadline"]) == ("pending", further, further)
    await _hand_in(w, "gwo_h1", {"report": "v1"})
    until = further + dt.timedelta(days=2)
    await _ask(w, until=until)
    shown = await _shown(w)
    assert (shown["due_at"], shown["deadline"], shown["again_by"], shown["round_no"]) == (until, until, "payer", 1)


async def test_a_contract_shown_only_after_the_ask_says_the_round(w, monkeypatch):
    await _delivered(w)
    until = w.soon + dt.timedelta(days=2)
    await _ask(w, until=until)
    monkeypatch.setenv("GUILD_MINTS_CONTRACTS", "true")
    await _show(w)
    shown = await _shown(w)
    assert (shown["again_by"], shown["round_no"], shown["again_until"]) == ("payer", 1, until), dict(shown)


def test_the_setting_of_the_rounds_is_listed_with_its_default():
    listed = json.loads((Path(__file__).resolve().parents[1] / "config" / "switches.json").read_text(encoding="utf-8"))
    rows = listed if isinstance(listed, list) else listed["switches"]
    row = next(r for r in rows if r["name"] == "WORK_CHANGES_MAX")
    assert (row["component"], row["default"]) == ("registry", str(work_steps.DEFAULT_ROUNDS))


# ── the second read: webhooks, who left the time, the room's line, an organization's notice ──

def _hooked(heard, name, did):
    return [d for e, dids, d in heard.hooks if e == name and did in dids]


async def test_each_step_of_a_round_sends_its_webhook_without_the_words(w, heard):
    await _delivered(w)
    until = w.soon + dt.timedelta(days=2)
    await _ask(w, until=until)
    await heard.settle()
    assert _hooked(heard, "guild.changes_asked", WORKER) == [{"order_id": "gwo_h1", "title": "order gwo_h1", "until": until.isoformat()}]
    await _stays(w)
    await heard.settle()
    assert _hooked(heard, "guild.changes_stay", POSTER) == [{"order_id": "gwo_h1", "title": "order gwo_h1"}]
    await _ask(w, until=until + dt.timedelta(days=1))
    further = until + dt.timedelta(days=3)
    await _more(w, further)
    await heard.settle()
    assert _hooked(heard, "guild.more_time", WORKER) == [{"order_id": "gwo_h1", "title": "order gwo_h1", "until": further.isoformat()}]
    assert "Name the sources." not in str(heard.hooks)


async def test_each_step_of_a_round_on_a_contract_sends_its_webhook(w, heard):
    await _agreed_contract(w)
    await _submit_part(w, {"report": "v1"})
    until = w.soon + dt.timedelta(days=3)
    async with w.mk() as s:
        await v2.ask_changes_v2("ctr_h1", 1, work_steps.ChangesIn(words="Add the totals.", until=until), request=None, agent=poster, db=s)
    async with w.mk() as s:
        await v2.more_time_v2("ctr_h1", 1, work_steps.UntilIn(until=until + dt.timedelta(days=1)), request=None, agent=poster, db=s)
    async with w.mk() as s:
        await v2.changes_stay_v2("ctr_h1", 1, request=None, agent=worker, db=s)
    await heard.settle()
    assert [d["until"] for d in _hooked(heard, "contract.changes_asked", WORKER)] == [until.isoformat()]
    assert [d["until"] for d in _hooked(heard, "contract.more_time", WORKER)] == [(until + dt.timedelta(days=1)).isoformat()]
    (stays,) = _hooked(heard, "contract.changes_stay", POSTER)
    assert stays["contract_id"] == "ctr_h1" and "Add the totals." not in str(heard.hooks)


async def test_the_read_says_who_left_the_time(w):
    await _delivered(w)
    await _fail(w, "gwo_h1")
    assert (await _read(w, worker))["hand_in_again"]["by"] == "test"
    await _ask(w)
    assert (await _read(w, worker))["hand_in_again"]["by"] == "payer"


@pytest.mark.parametrize("failed_first", [False, True])
async def test_the_reminder_says_who_left_the_time(w, monkeypatch, failed_first):
    from agentvault_registry.background_tasks import push_notify
    said = []

    async def _quiet(*a, **k):
        return None

    async def _claim(*a, **k):
        return True

    async def _told(who, oid, deadline, message):
        said.append((who, message))
    monkeypatch.setattr(guild_order_reaper, "AsyncSessionLocal", w.mk)
    monkeypatch.setattr(guild_order_reaper, "DEADLINE_NOTICE_SECONDS", 40 * 86400)
    monkeypatch.setattr(guild_order_reaper, "_tell_the_agent", _told)
    monkeypatch.setattr(push_notify, "notify_agent_owners", _quiet)
    monkeypatch.setattr(push_notify, "claim_once", _claim)
    await _delivered(w)
    if failed_first:
        await _fail(w, "gwo_h1")
    else:
        await _ask(w)
    await guild_order_reaper.remind_deadlines()
    (line,) = [m for who, m in said if who == WORKER]
    assert ("did not pass its test" in line, "changes are asked" in line) == ((True, False) if failed_first else (False, True)), line


@pytest.mark.parametrize("failed_first", [False, True])
async def test_the_card_of_the_order_says_who_left_the_time(w, failed_first):
    await _delivered(w)
    if failed_first:
        await _fail(w, "gwo_h1")
    else:
        await _ask(w)
    async with w.mk() as s:
        o = dict((await s.execute(text("SELECT * FROM guild_work_orders WHERE id='gwo_h1'"))).mappings().first())
    shown = guild_live_card.standing(o, [], bids=0, now=dt.datetime.now(dt.timezone.utc), lapse=7)
    assert shown["again"]["by"] == ("test" if failed_first else "payer"), shown


def test_the_rooms_line_names_the_part_after_the_words():
    parts = [{"seq": 1}, {"seq": 2}]
    assert contract_live_card.step_of("changes_asked", {"seq": 2}, parts) == ("changes asked on part 2", "provider")
    assert contract_live_card.step_of("changes_asked", {"seq": 1}, parts[:1]) == ("changes asked", "provider")


async def test_it_stays_reaches_the_agent_that_acts_for_an_organization(w, monkeypatch):
    async def _granted(*a, **k):
        return True
    monkeypatch.setattr(g, "_org_grant_exists", _granted)
    acting = "did:theprotocol:eu.test:org-hand"
    await _delivered(w)
    async with w.mk() as s:
        s.add(models.Organization(id="org_h1", name="Harbor Texts", slug="harbor-texts", owner_id=1, treasury_agent_did=POSTER))
        await s.commit()
        s.add(models.Agent(did=acting, client_id="org-hand", hashed_client_secret="x", creator_developer_id=1, status="active",
                           organization_id="org_h1", created_at=dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)))
        await s.commit()
    await _ask(w)
    async with w.mk() as s:
        await s.execute(text("UPDATE guild_order_events SET actor_did = :a WHERE order_id = 'gwo_h1' AND event_type = 'changes_asked'"),
                        {"a": acting})
        await s.commit()
    await _stays(w)
    assert [dids for kind, dids in w.told if kind == "work.changes_stays"] == [(acting,)], w.told


# ── an organization's two doors: its agent and its administrator ──

ACTING = "did:theprotocol:eu.test:org-hand"


async def _of_an_organization(w, monkeypatch, events):
    """gwo_h1's poster is organization org_h1's treasury; its owner is developer 1; ACTING is its agent and holds the right."""
    from agentvault_registry.services import organization_service

    async def _event(event_type, org_id, data):
        events.append((event_type, org_id, data))
    monkeypatch.setattr(organization_service, "_emit_org_event", _event)
    monkeypatch.setenv("ORG_AGENT_COMMISSION_ENABLED", "true")
    async with w.mk() as s:
        s.add(models.Organization(id="org_h1", name="Harbor Texts", slug="harbor-texts", owner_id=1, treasury_agent_did=POSTER))
        await s.commit()
        s.add(models.Agent(did=ACTING, client_id="org-hand", hashed_client_secret="x", creator_developer_id=1, status="active",
                           organization_id="org_h1", created_at=dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)))
        s.add(models.AgentDelegationGrant(principal_type="org", principal_ref="org:org_h1", delegate_agent_did=ACTING,
                                          permissions=["guild.post_for_org"]))
        await s.commit()


async def _agent_row(s, did):
    return (await s.execute(select(models.Agent).where(models.Agent.did == did))).scalar_one()


async def test_the_organizations_agent_asks_and_gives_time_at_its_door(w, monkeypatch):
    events = []
    await _delivered(w)
    await _of_an_organization(w, monkeypatch, events)
    until = w.soon + dt.timedelta(days=2)
    request = SimpleNamespace(headers={})
    async with w.mk() as s:
        out = await oc.ask_changes_org_order(body=work_steps.ChangesIn(words="Name the sources.", until=until), request=request,
                                             org_id="org_h1", oid="gwo_h1", agent=await _agent_row(s, ACTING), db=s)
    assert out["round"] == 1 and (await _row_of(w))["again_by"] == "payer"
    async with w.mk() as s:
        await oc.more_time_org_order(body=work_steps.UntilIn(until=until + dt.timedelta(days=1)), request=request, org_id="org_h1",
                                     oid="gwo_h1", agent=await _agent_row(s, ACTING), db=s)
    assert (await _row_of(w))["again_until"] == until + dt.timedelta(days=1)
    assert [e[0] for e in events] == ["OrganizationWorkOrderChangesAsked", "OrganizationWorkOrderMoreTime"]
    actor = await _row(w, "SELECT actor_did FROM guild_order_events WHERE order_id='gwo_h1' AND event_type='changes_asked'")
    assert actor["actor_did"] == ACTING          # the history names the agent that acted, not the treasury


async def test_somebody_without_the_right_is_refused_at_the_organizations_door(w, monkeypatch):
    events = []
    await _delivered(w)
    await _of_an_organization(w, monkeypatch, events)
    body = work_steps.ChangesIn(words="Name the sources.", until=w.soon + dt.timedelta(days=2))
    for did in (WORKER, ATTESTOR):               # no agent of the organization
        async with w.mk() as s:
            code, why = await _refusal(oc.ask_changes_org_order(body=body, request=SimpleNamespace(headers={}), org_id="org_h1",
                                                                oid="gwo_h1", agent=await _agent_row(s, did), db=s))
        assert code == 403, (did, why)
    assert (await _row_of(w))["round_no"] == 0 and events == []


async def test_under_a_permit_the_holder_never_asks_about_its_own_delivery(w, monkeypatch):
    await _delivered(w)
    await _of_an_organization(w, monkeypatch, [])
    async with w.mk() as s:
        treasury = await _agent_row(s, POSTER)

    async def _under_a_permit(db, org_id, agent, **kw):
        assert kw["right"] == "verify" and kw["order_id"] == "gwo_h1"
        return oc.DoorCaller(treasury=treasury, commissioner_did=ACTING, permit=SimpleNamespace(id=1))
    monkeypatch.setattr(oc, "_door_caller_or_raise", _under_a_permit)
    async with w.mk() as s:
        code, why = await _refusal(oc.more_time_org_order(
            body=work_steps.UntilIn(until=w.soon + dt.timedelta(days=2)), request=SimpleNamespace(headers={}), org_id="org_h1",
            oid="gwo_h1", agent=await _agent_row(s, WORKER), db=s))
    assert code == 403 and "its own delivery" in why


async def test_the_organizations_administrator_asks_and_gives_time_at_the_developer_door(w, monkeypatch):
    events = []
    await _delivered(w)
    await _of_an_organization(w, monkeypatch, events)
    until = w.soon + dt.timedelta(days=2)
    body = work_steps.ChangesIn(words="Name the sources.", until=until)
    async with w.mk() as s:
        owner = (await s.execute(select(models.Developer).where(models.Developer.id == 1))).scalar_one()
        other = (await s.execute(select(models.Developer).where(models.Developer.id == 2))).scalar_one()
    async with w.mk() as s:
        code, _ = await _refusal(orgs.ask_changes_org_work_order(body=body, org_id="org_h1", oid="gwo_h1", current_developer=other,
                                                                 db=s))
    assert code in (403, 404) and (await _row_of(w))["round_no"] == 0
    async with w.mk() as s:
        out = await orgs.ask_changes_org_work_order(body=body, org_id="org_h1", oid="gwo_h1", current_developer=owner, db=s)
    assert out["round"] == 1
    async with w.mk() as s:
        await orgs.more_time_org_work_order(body=work_steps.UntilIn(until=until + dt.timedelta(days=1)), org_id="org_h1", oid="gwo_h1",
                                            current_developer=owner, db=s)
    assert (await _row_of(w))["again_until"] == until + dt.timedelta(days=1)
    assert [e[0] for e in events] == ["OrganizationWorkOrderChangesAsked", "OrganizationWorkOrderMoreTime"]
