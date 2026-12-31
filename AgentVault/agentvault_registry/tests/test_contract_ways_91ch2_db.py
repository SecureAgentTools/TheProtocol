"""V0691 91-CH2: the ways out of a contract's dispute that need no ruling, through the routes, against a REAL Postgres (ORGS_TEST_DB) and the
ledger double of test_contract_units_move_once_v0686_db. The contract is test_ruling_parts_91ch2_db's: a rejected part of 50, a part of 30
that waits for the client, a part of 20 that was never begun."""
from __future__ import annotations

import datetime as dt
import os
from decimal import Decimal

import pytest
from fastapi import HTTPException

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from agentvault_registry import models  # noqa: E402
from agentvault_registry.routers import contracts_v2 as v2  # noqa: E402
from agentvault_registry.services import contract_settlement as cs, work_steps  # noqa: E402
from tests.test_contract_units_move_once_v0686_db import _events, _later, _no, _run, _sql, _sweep, ledger  # noqa: E402,F401
from tests.test_mirrored_contract_v0686_db import (POSTER, WORKER, _agent, _contract, _record, _request, _rows, mk,  # noqa: E402,F401
                                                   v2_cancel_by_poster, v2_reject)
from tests.test_ruling_parts_91ch2_db import _contract_row, _parts, _rule, _three  # noqa: E402


async def _pay(db, cid, seq=1, who=POSTER, **body):
    return await v2.pay_after_dispute(cid, v2.PayAfterIn(seq=seq, **body), _request(), agent=await _agent(db, who), db=db)


async def _let_go(db, cid, who=POSTER, until=None):
    return await v2.let_dispute_go(cid, v2.LetGoIn(until=until), _request(), agent=await _agent(db, who), db=db)


async def _give_back(db, cid, who=WORKER, words=None):
    return await v2.give_back_contract(cid, v2.GiveBackIn(words=words), _request(), agent=await _agent(db, who), db=db)


async def _record_row(mk, record) -> tuple:
    async with mk() as db:
        d = await db.get(models.Dispute, record)
        return d.status, d.ruling, (d.outcome or {}).get("money", {}).get("kind"), (d.outcome or {}).get("reputation"), d.ruled_by


def _soon(days=7) -> str:
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=days)).replace(microsecond=0).isoformat()


# ── pay after all ───────────────────────────────────────────────�

async def test_the_client_pays_the_refused_part_after_all_and_the_contract_goes_on(mk, ledger):
    cid, record = await _three(mk)
    before = await _contract_row(mk, cid)
    out = await _run(mk, _pay, cid)
    assert out["after_dispute"] is True and ledger.paid(cid) == {WORKER: Decimal(50)}, out
    assert await _parts(mk, cid) == [(1, "released"), (2, "submitted"), (3, "pending")]
    after = await _contract_row(mk, cid)
    assert after["status"] == "in_progress"
    moved = (after["deadline"] - before["deadline"]).total_seconds()
    assert 3 * 86400 - 60 < moved < 3 * 86400 + 60, "the deadline moves by the days of the dispute"
    assert await _record_row(mk, record) == ("CLOSED", "DISMISSED", "pay_after_all", [], None)
    assert "pay_after_all" in [e for e, _p in await _events(mk, cid)]
    await _sweep(mk)
    assert ledger.out(cid) == 50
    assert "ruled" not in [e for e, _p in await _events(mk, cid)] and await _no(mk, _pay, cid), "it is paid once"
    assert ledger.out(cid) == 50


async def test_a_second_refused_part_keeps_the_contract_in_its_dispute(mk, ledger):
    cid, record = await _three(mk)
    await _sql(mk, "UPDATE contract_milestones SET status = 'rejected' WHERE contract_id = :c AND seq = 2", c=cid)
    await _run(mk, _pay, cid)
    assert await _parts(mk, cid) == [(1, "released"), (2, "rejected"), (3, "pending")]
    assert (await _contract_row(mk, cid))["status"] == "disputed" and (await _record_row(mk, record))[0] == "OPEN"
    await _run(mk, _pay, cid, 2)
    assert (await _contract_row(mk, cid))["status"] == "in_progress" and (await _record_row(mk, record))[0] == "CLOSED"
    assert ledger.paid(cid) == {WORKER: Decimal(80)}


async def test_paying_after_all_is_refused_before_anything_moves(mk, ledger):
    cid, record = await _three(mk)
    before = await _rows(mk, cid)
    assert "Only the client" in await _no(mk, _pay, cid, 1, WORKER, code=403)
    assert "about part 1" in await _no(mk, _pay, cid, 2)

    async def other_delivery(db):
        return await _pay(db, cid, delivery=2)
    assert "newer delivery" in await _no(mk, other_delivery)
    assert await _rows(mk, cid) == before and ledger.rows == [] and (await _record_row(mk, record))[0] == "OPEN"
    await _rule(mk, record, "IN_FAVOR_OF_COMPLAINANT")
    assert await _no(mk, _pay, cid), "a ruled dispute is the ruling's"


async def test_past_its_deadline_paying_after_all_names_a_new_one(mk, ledger):
    cid, _record_id = await _three(mk, days_left=-4, disputed_days=2)
    assert "name a new one" in await _no(mk, _pay, cid, code=422)
    assert ledger.rows == []
    until = _soon()

    async def pay_until(db):
        return await _pay(db, cid, until=until)
    await _run(mk, pay_until)
    assert (await _contract_row(mk, cid))["deadline"] == dt.datetime.fromisoformat(until)


async def test_a_payment_to_another_registry_that_did_not_go_through_is_finished_by_pressing_again(mk, ledger):
    cid = await _contract(mk, "disputed", "rejected", remote=True)
    record = await _record(mk, cid)
    ledger.ends["transfer"] = ["failed"]
    assert "settle failed" in await _no(mk, _pay, cid, code=502)
    assert (await _contract_row(mk, cid))["status"] == "in_progress" and await _parts(mk, cid) == [(1, "submitted")]
    assert (await _record_row(mk, record))[0] == "CLOSED" and ledger.out(cid) == ledger.took(cid)
    out = await _run(mk, _pay, cid)
    assert out["after_dispute"] is True and await _parts(mk, cid) == [(1, "released")]
    assert ledger.out(cid) - ledger.took(cid) == 100 and len(ledger.transfers) == 1


# ── let it go ───────────────────────────────────────────────�

async def test_the_client_lets_its_rejection_go_once_for_a_delivery(mk, ledger):
    cid, record = await _three(mk)
    out = await _run(mk, _let_go, cid)
    assert out["status"] == "in_progress" and "until" not in out
    assert await _parts(mk, cid) == [(1, "submitted"), (2, "submitted"), (3, "pending")] and ledger.rows == []
    assert await _record_row(mk, record) == ("CLOSED", "DISMISSED", "let_go", [], None)
    # rejected again: the same delivery is not let go twice
    await _sql(mk, "UPDATE contracts SET status = 'disputed' WHERE id = :c", c=cid)
    await _sql(mk, "UPDATE contract_milestones SET status = 'rejected' WHERE contract_id = :c AND seq = 1", c=cid)
    await _sql(mk, "INSERT INTO contract_events (contract_id, seq, event_type, actor_did, payload) VALUES (:c, 700, 'disputed', :a, '{}')",
               c=cid, a=POSTER)
    assert "let go once already" in await _no(mk, _let_go, cid)
    assert (await _contract_row(mk, cid))["status"] == "disputed"


async def test_only_the_side_the_dispute_protects_lets_it_go_and_only_the_client_names_a_date(mk, ledger):
    cid, record = await _three(mk)
    assert "protects" in await _no(mk, _let_go, cid, WORKER), "the rejection protects the client"
    # the provider's own complaint, about the delivery that waits
    await _sql(mk, "UPDATE contract_milestones SET status = 'submitted' WHERE contract_id = :c AND seq = 1", c=cid)
    await _sql(mk, "UPDATE contract_events SET actor_did = :a WHERE contract_id = :c AND event_type = 'disputed'", c=cid, a=WORKER)
    await _sql(mk, "UPDATE disputes SET complainant_did = :a, defendant_did = :d WHERE contract_ref = :c", c=cid, a=WORKER, d=POSTER)
    assert "protects" in await _no(mk, _let_go, cid)

    async def with_a_date(db):
        return await _let_go(db, cid, WORKER, _soon())
    assert "Only the client names" in await _no(mk, with_a_date, code=422)
    assert (await _record_row(mk, record))[0] == "OPEN"
    await _run(mk, _let_go, cid, WORKER)
    assert (await _contract_row(mk, cid))["status"] == "in_progress" and (await _record_row(mk, record))[0] == "CLOSED"


async def test_a_missed_deadline_is_let_go_with_a_new_one(mk, ledger):
    cid, record = await _three(mk, days_left=-2, disputed_days=1)
    await _sql(mk, "UPDATE contract_milestones SET status = 'pending' WHERE contract_id = :c", c=cid)
    await _sql(mk, "UPDATE contract_events SET actor_did = 'reaper' WHERE contract_id = :c AND event_type = 'disputed'", c=cid)
    before = await _rows(mk, cid)
    assert "name a new one" in await _no(mk, _let_go, cid, code=422)
    assert await _rows(mk, cid) == before and (await _record_row(mk, record))[0] == "OPEN"
    until = _soon()
    out = await _run(mk, _let_go, cid, POSTER, until)
    assert out["status"] == "agreed" and dt.datetime.fromisoformat(out["until"]) == dt.datetime.fromisoformat(until), out
    assert (await _contract_row(mk, cid))["deadline"] == dt.datetime.fromisoformat(until)


# ── give the work back ─────────────────────────────────────────────�

async def test_the_provider_gives_the_work_back_out_of_a_dispute(mk, ledger):
    cid, record = await _three(mk)
    assert "Only the provider" in await _no(mk, _give_back, cid, POSTER, code=403)
    assert "disputed" in await _no(mk, v2_cancel_by_poster, cid), "the client cannot cancel out of a dispute"
    out = await _run(mk, _give_back, cid)
    assert (out["status"], out["back"]) == ("cancelled", "100"), out
    assert ledger.paid(cid) == {POSTER: Decimal(100)}
    assert await _parts(mk, cid) == [(1, "cancelled"), (2, "cancelled"), (3, "cancelled")]
    assert await _record_row(mk, record) == ("CLOSED", "DISMISSED", "given_back", [], None)
    assert [p.get("given_back") for e, p in await _events(mk, cid) if e == "cancelled"] == [True]


async def test_work_given_back_says_so_when_the_reaper_finishes_the_refund(mk, ledger):
    cid = await _contract(mk, "in_progress", "pending")
    ledger.ends["refund"] = ["unanswered"]
    with pytest.raises(HTTPException):
        await _run(mk, _give_back, cid)
    for statement in ("UPDATE contract_events SET created_at = created_at - interval '1 day' WHERE contract_id = :c",):
        await _sql(mk, statement, c=cid)
    await _sweep(mk)
    assert ledger.paid(cid) == {POSTER: Decimal(100)}
    assert [p.get("given_back") for e, p in await _events(mk, cid) if e == "cancelled"] == [True]


async def test_a_ruled_dispute_is_not_left_by_a_side(mk, ledger):
    cid, record = await _three(mk)
    await _sql(mk, "UPDATE disputes SET ruling = 'IN_FAVOR_OF_DEFENDANT', status = 'CLOSED', ruled_at = now() WHERE id = :i", i=record)
    before = await _rows(mk, cid)
    for act in (_pay, _let_go, _give_back):
        assert "is ruled" in await _no(mk, act, cid)
    assert await _rows(mk, cid) == before and ledger.rows == []


async def test_a_rejection_inside_the_providers_own_dispute_is_let_go_by_neither(mk, ledger):
    cid, record = await _three(mk)     # part 1 rejected
    await _sql(mk, "UPDATE contract_events SET actor_did = :a WHERE contract_id = :c AND event_type = 'disputed'", c=cid, a=WORKER)
    before = await _rows(mk, cid)
    assert "Both sides have complained" in await _no(mk, _let_go, cid, WORKER)
    assert "Both sides have complained" in await _no(mk, _let_go, cid)
    assert await _rows(mk, cid) == before and (await _record_row(mk, record))[0] == "OPEN"


async def test_a_press_that_cannot_pay_is_refused_before_any_gate(mk, ledger, monkeypatch):
    cid, _record_id = await _three(mk, days_left=-4, disputed_days=2)
    asked: list = []

    async def gate(*a, **k):
        asked.append(a)
    from agentvault_registry.services import acceptance
    monkeypatch.setattr(acceptance, "settlement_gate", gate)
    assert "name a new one" in await _no(mk, _pay, cid, code=422)
    assert asked == [] and ledger.rows == []


async def test_a_ruling_counts_also_where_no_step_says_when_the_dispute_began(mk, ledger):
    cid, record = await _three(mk)
    await _sql(mk, "DELETE FROM contract_events WHERE contract_id = :c AND event_type = 'disputed'", c=cid)
    await _sql(mk, "UPDATE disputes SET ruling = 'IN_FAVOR_OF_DEFENDANT', status = 'CLOSED', ruled_at = now() WHERE id = :i", i=record)
    for act in (_let_go, _give_back):
        assert "is ruled" in await _no(mk, act, cid)
    assert ledger.rows == []


# ── a split both sides sign ───────────────────────────────────────

async def _propose(db, cid, who=WORKER, to_worker="40", to_payer="60"):
    body = v2.ProposeIn(kind="split", terms={"to_worker": to_worker, "to_payer": to_payer})
    return await v2.propose_contract(cid, body, _request(), agent=await _agent(db, who), db=db)


async def _sign(db, cid, n, digest, who=POSTER):
    return await v2.sign_contract_proposal(cid, n, v2.SignIn(digest=digest), _request(), agent=await _agent(db, who), db=db)


async def _decline(db, cid, n, who=POSTER):
    return await v2.decline_contract_proposal(cid, n, _request(), v2.DeclineIn(words="no"), agent=await _agent(db, who), db=db)


async def _take_back(db, cid, n, who=WORKER):
    return await v2.take_back_contract_proposal(cid, n, _request(), agent=await _agent(db, who), db=db)


async def test_a_split_the_provider_proposes_and_the_client_signs_ends_the_contract_and_pays_once(mk, ledger):
    cid, record = await _three(mk)
    made = (await _run(mk, _propose, cid))["proposal"]
    assert made["held"] == "100" and made["by"] == "worker" and made["waits_for"] == "payer" and made["number"] == 1, made
    assert "Your side proposed this" in await _no(mk, _sign, cid, 1, made["digest"], WORKER, code=403)
    assert "Another proposal" in await _no(mk, _sign, cid, 1, "sha256:other")
    assert ledger.rows == []
    out = await _run(mk, _sign, cid, 1, made["digest"])
    assert out["status"] == "completed" and out["to_worker"] == "40" and out["to_payer"] == "60", out
    paid = ledger.paid(cid)
    assert paid[POSTER] == Decimal(60) and paid[WORKER] == Decimal(40) - Decimal(out["fee"]) and set(paid) == {POSTER, WORKER}, paid
    assert await _parts(mk, cid) == [(1, "cancelled"), (2, "cancelled"), (3, "cancelled")]
    assert (await _contract_row(mk, cid))["status"] == "completed"
    assert await _record_row(mk, record) == ("CLOSED", "DISMISSED", "signed_split", [], None)
    events = [e for e, _p in await _events(mk, cid)]
    assert [e for e in events if e in ("proposed", "resolving", "split_signed", "resolved")] == ["proposed", "resolving",
                                                                                               "split_signed", "resolved"], events
    assert await _run(mk, _sign, cid, 1, made["digest"]) == out
    await _later(mk, cid, 120)
    await _sweep(mk)
    assert ledger.paid(cid) == paid


@pytest.mark.parametrize("finisher", ["the same signature", "the reaper"])
async def test_a_signed_split_whose_payment_stopped_is_finished_once(mk, ledger, finisher):
    cid, _record_id = await _three(mk)
    made = (await _run(mk, _propose, cid))["proposal"]
    ledger.ends["resolve_client"] = ["broken"]
    assert "not confirmed" in await _no(mk, _sign, cid, 1, made["digest"], code=502)
    assert (await _contract_row(mk, cid))["status"] == "completed" and ledger.paid(cid).get(POSTER) is None
    if finisher == "the reaper":
        await _later(mk, cid, 120)
        await _sweep(mk)
    else:
        assert (await _run(mk, _sign, cid, 1, made["digest"]))["status"] == "completed"
    paid = ledger.paid(cid)
    assert paid[POSTER] == Decimal(60) and Decimal(39) < paid[WORKER] <= Decimal(40), paid
    await _later(mk, cid, 120)
    await _sweep(mk)
    assert ledger.paid(cid) == paid


async def test_a_contracts_proposal_is_declined_taken_back_or_lost_to_a_ruling(mk, ledger):
    cid, record = await _three(mk)
    await _run(mk, _propose, cid)
    assert "take it back" in await _no(mk, _decline, cid, 1, WORKER, code=403)
    assert (await _run(mk, _decline, cid, 1))["ok"] is True
    second = (await _run(mk, _propose, cid))["proposal"]
    assert (await _run(mk, _take_back, cid, second["number"]))["ok"] is True
    assert await _no(mk, _sign, cid, second["number"], second["digest"])
    third = (await _run(mk, _propose, cid))["proposal"]
    assert "Less is held" in await _no(mk, _propose, cid, WORKER, "90", "20")
    assert await _no(mk, _propose, cid, WORKER, "10", "10", code=422)
    await _rule(mk, record, "IN_FAVOR_OF_DEFENDANT", goes_on=False)
    assert await _no(mk, _sign, cid, third["number"], third["digest"])
    assert "split_signed" not in [e for e, _p in await _events(mk, cid)]


async def test_the_client_of_a_provider_elsewhere_proposes_only_where_its_registry_takes_it(mk, ledger, monkeypatch):
    cid, _record_id = await _three(mk, remote=True)
    takes: list = []

    async def steps_of(db, home):
        return tuple(takes)
    monkeypatch.setattr(work_steps, "home_steps", steps_of)
    assert "takes no proposal yet" in await _no(mk, _propose, cid, POSTER)
    takes.append("proposals")
    assert (await _run(mk, _propose, cid, POSTER))["proposal"]["waits_for"] == "worker"
    assert ledger.rows == []


async def test_a_contract_let_go_before_its_record_is_filed_leaves_no_open_record(mk, ledger, monkeypatch):
    cid = await _contract(mk, "in_progress", "submitted")
    real = v2._file_ddr

    async def between(db, *a):
        await _run(mk, _let_go, cid)
        return await real(db, *a)
    monkeypatch.setattr(v2, "_file_ddr", between)
    rid = int((await _run(mk, v2_reject, cid))["ddr_dispute_id"])
    assert await _record_row(mk, rid) == ("CLOSED", "DISMISSED", "let_go", [], None)
    row = await _contract_row(mk, cid)
    assert row["status"] == "in_progress" and row["dispute_id"] is None


# ── what the contract and its copy show ───────────────────────────

@pytest.fixture
def no_records(monkeypatch):
    """The sides' track records are not this file's matter, and their tables are not in its database."""
    from agentvault_registry.services import track_record

    async def none(db, dids):
        return {}
    monkeypatch.setattr(track_record, "compact_track_records", none)


async def _seen(db, cid, who=POSTER):
    return await v2.get_contract_v2(cid, request=None, actor={"kind": "agent", "agent_did": who}, db=db)


async def test_the_contract_and_its_copy_show_what_waits_and_what_each_side_can_do(mk, ledger, no_records):
    from agentvault_registry.services import contract_views
    cid, _record_id = await _three(mk)
    before = await _run(mk, _seen, cid)
    assert set(before["ways"]["payer"]) >= {"let_go", "propose"} and set(before["ways"]["worker"]) == {"give_back", "propose"}, before["ways"]
    assert before["proposals"] == [] and before["ended_as"] is None
    made = (await _run(mk, _propose, cid))["proposal"]
    for who in (POSTER, WORKER):
        shown = (await _run(mk, _seen, cid, who))["proposals"]
        assert [(p["number"], p["by"], p["waits_for"], p["answer"]) for p in shown] == [(1, "worker", "payer", None)], shown
    view = await _run(mk, contract_views.agreed_of, cid)
    assert contract_views.well_formed(view) and view["proposals"][0]["digest"] == made["digest"] and view["ways"] == before["ways"], view
    assert contract_views.detail_of_replica(view)["proposals"] == view["proposals"]
    await _run(mk, _sign, cid, 1, made["digest"])
    done = await _run(mk, _seen, cid, WORKER)
    assert done["ended_as"] == "both" and done["ways"] == {"payer": {}, "worker": {}} and done["proposals"][0]["answer"] == "signed", done
    after = await _run(mk, contract_views.agreed_of, cid)
    assert after["ended_as"] == "both" and after["proposals"][0]["answer"] == "signed", after


async def test_a_contract_given_back_reads_given_back(mk, ledger, no_records):
    from agentvault_registry.services import contract_views
    cid, _record_id = await _three(mk)
    await _run(mk, _give_back, cid)
    assert (await _run(mk, _seen, cid))["ended_as"] == "given_back"
    assert (await _run(mk, contract_views.agreed_of, cid))["ended_as"] == "given_back"


# ── nothing reaches the gate that would be refused anyway ─────────

async def test_a_wrong_amount_and_a_refused_signature_never_reach_the_hands_gate(mk, ledger, monkeypatch):
    cid, _record_id = await _three(mk)
    asked: list = []

    async def gate(*a, **k):
        asked.append(k.get("ref"))
    monkeypatch.setattr(v2, "_client_hand_gate", gate)
    assert "not an amount" in await _no(mk, _propose, cid, POSTER, "abc", "60", code=422)
    assert asked == []
    made = (await _run(mk, _propose, cid))["proposal"]
    asked.clear()
    assert "Your side proposed this" in await _no(mk, _sign, cid, 1, made["digest"], WORKER, code=403)
    assert "Another proposal" in await _no(mk, _sign, cid, 1, "sha256:other")
    await _run(mk, _decline, cid, 1)
    assert "answered already" in await _no(mk, _sign, cid, 1, made["digest"])
    assert asked == [] and ledger.rows == []


# ── the routes' reads and the pages' case file (DESIGN section 14.7) ──

async def _as_it_stands(mk, cid):
    pass


async def _the_worker_proposes(mk, cid):
    await _run(mk, _propose, cid, POSTER, "10", "90")
    await _run(mk, _propose, cid)


async def _ended_by_both(mk, cid):
    made = (await _run(mk, _propose, cid))["proposal"]
    await _run(mk, _sign, cid, made["number"], made["digest"])


async def _given_back(mk, cid):
    await _run(mk, _give_back, cid)


@pytest.mark.parametrize("case,setup", [
    ("contract disputed by a rejection", _as_it_stands), ("contract disputed, the worker proposes a split", _the_worker_proposes),
    ("contract ended by both", _ended_by_both), ("contract given back", _given_back)])
async def test_the_route_reads_a_contract_as_the_pages_case_file_has_it(mk, ledger, no_records, case, setup):
    from tests.test_ways_cases_91ch2 import shape, the_case
    cid, _record_id = await _three(mk)
    await setup(mk, cid)
    for who in (POSTER, WORKER):
        assert shape(await _run(mk, _seen, cid, who)) == shape(the_case(case)), who


# ── a contract that is paid in full leaves its dispute (V0691 91-CH2) ──

async def _release(db, cid, seq=1, who=POSTER):
    return await v2.release_milestone(cid, seq, v2.ReleaseIn(), _request(), agent=await _agent(db, who), db=db)


async def test_the_release_of_the_last_part_ends_the_dispute_without_a_ruling(mk, ledger):
    cid = await _contract(mk, "disputed", "submitted")
    record = await _record(mk, cid)
    await _run(mk, _release, cid)
    assert (await _contract_row(mk, cid))["status"] == "completed"
    assert await _record_row(mk, record) == ("CLOSED", "DISMISSED", "pay_after_all", [], None)
    assert [e for e, _p in await _events(mk, cid) if e in ("pay_after_all", "released", "completed")][0] == "pay_after_all"
    assert ledger.paid(cid)[WORKER] > 0


async def test_a_release_in_a_dispute_that_leaves_another_part_open_does_not_end_it(mk, ledger):
    cid, record = await _three(mk)
    await _sql(mk, "UPDATE contract_milestones SET status = 'submitted' WHERE contract_id = :c AND seq = 2", c=cid)
    await _run(mk, _release, cid, 2)
    assert (await _contract_row(mk, cid))["status"] == "disputed" and (await _record_row(mk, record))[0] == "OPEN"


async def test_a_dismissal_with_no_open_part_completes_the_contract(mk, ledger):
    cid = await _contract(mk, "disputed", "released")
    record = await _record(mk, cid)
    await _rule(mk, record, "DISMISSED")
    assert (await _contract_row(mk, cid))["status"] == "completed", await _events(mk, cid)


# ── the older door out of a dispute (V0691 91-CH2) ──

async def _mark_failed(db, cid, who=WORKER):
    from agentvault_registry.routers import contracts as v1
    return await v1.mark_contract_failed(cid, v1.ContractMarkFailed(reason="I cannot do it"), db=db, current_agent=await _agent(db, who))


async def test_the_older_mark_failed_door_closes_the_record_as_giving_back_does(mk, ledger):
    cid = await _contract(mk, "disputed", "rejected")
    record = await _record(mk, cid)
    await _run(mk, _mark_failed, cid)
    assert (await _contract_row(mk, cid))["status"] == "cancelled"
    assert await _record_row(mk, record) == ("CLOSED", "DISMISSED", "given_back", [], None)
    assert ledger.paid(cid) == {POSTER: Decimal(100)}


async def test_the_older_mark_failed_door_is_shut_once_the_dispute_is_ruled(mk, ledger):
    cid = await _contract(mk, "disputed", "rejected")
    await _record(mk, cid, ruling="IN_FAVOR_OF_DEFENDANT")
    assert "ruled" in await _no(mk, _mark_failed, cid)
    assert ledger.rows == [] and (await _contract_row(mk, cid))["status"] == "disputed"


# ── one side's let-go and the other side's complaint (V0691 91-CH2) ──

async def _complaint(mk, cid, who=WORKER, filed_by="party") -> int:
    async with mk() as db:
        d = models.Dispute(status="OPEN", complainant_did=who, defendant_did=POSTER if who == WORKER else WORKER, evidence=[],
                           contract_ref=cid, reason="filed_by_party", filed_by=filed_by)
        db.add(d)
        await db.commit()
        return int(d.id)


async def test_a_let_go_does_not_close_the_other_sides_complaint(mk, ledger, no_records):
    cid, mine = await _three(mk)
    other = await _complaint(mk, cid)
    assert "other side" in await _no(mk, _let_go, cid, POSTER, _soon(30))
    assert [(await _record_row(mk, r))[0] for r in (mine, other)] == ["OPEN", "OPEN"]
    assert "let_go" not in (await _run(mk, _seen, cid))["ways"]["payer"]


async def test_a_let_go_takes_the_registrys_own_record_with_it(mk, ledger):
    cid, mine = await _three(mk)
    clock = await _complaint(mk, cid, filed_by="system")
    await _run(mk, _let_go, cid, POSTER, _soon(30))
    assert [(await _record_row(mk, r))[0] for r in (mine, clock)] == ["CLOSED", "CLOSED"]


async def test_a_way_out_closes_a_record_filed_after_it_locked_them(mk, ledger):
    from agentvault_registry.services import contract_ways
    cid, mine = await _three(mk)
    async with mk() as db:
        records = await contract_ways.lock_records(db, await cs.load_contract(db, cid))
        late = await _complaint(mk, cid, who=POSTER)
        await contract_ways.close_records(db, records, kind="given_back", by="worker", cid=cid)
        await db.commit()
    assert [(await _record_row(mk, r))[0] for r in (mine, late)] == ["CLOSED", "CLOSED"]


async def test_the_older_complaint_door_hangs_its_record_on_and_keeps_the_first(mk, ledger):
    from agentvault_registry.routers import contracts as v1
    cid, mine = await _three(mk)
    await _sql(mk, "UPDATE contracts SET legacy_ruc_id = 4711, dispute_id = :d WHERE id = :c", d=str(mine), c=cid)
    body = v1.MalpracticeDisputeCreate(contract_id=4711, reason="the work was refused for nothing")
    async with mk() as db:
        out = await v1.create_malpractice_dispute(body, db=db, current_agent=await _agent(db, WORKER))
    said = await _rows(mk, cid)
    assert said["contract"][0]["dispute_id"] == str(mine) and (await _record_row(mk, int(out["dispute_id"])))[0] == "OPEN", out


async def test_a_rejection_and_the_step_that_says_it_are_one_commit(mk, ledger, monkeypatch):
    cid = await _contract(mk, "in_progress", "submitted")

    async def broken(*a, **kw):
        raise RuntimeError("the step could not be written")
    monkeypatch.setattr(cs, "write_step", broken)
    with pytest.raises(RuntimeError):
        await _run(mk, v2_reject, cid)
    assert (await _contract_row(mk, cid))["status"] == "in_progress" and await _parts(mk, cid) == [(1, "submitted")]


# ── a later date the provider asks for (V0691 91-CH3) ──

def _day(days) -> str:
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=days)).replace(microsecond=0).isoformat()


async def _two_in_time(mk):
    """Part 1 due in 2 days, part 2 in 3, the contract in 10."""
    cid = await _contract(mk, "in_progress", "pending")
    await _sql(mk, "UPDATE contract_milestones SET amount = 50, due_at = now() + interval '2 days' WHERE contract_id = :c", c=cid)
    await _sql(mk, "INSERT INTO contract_milestones (id, contract_id, seq, title, amount, status, due_at) VALUES "
                   "(:i, :c, 2, 'two', 50, 'pending', now() + interval '3 days')", i="ctm_" + cid[4:], c=cid)
    await _sql(mk, "UPDATE contracts SET deadline = now() + interval '10 days' WHERE id = :c", c=cid)
    return cid


async def _ask_date(db, cid, part, until, who=WORKER):
    body = v2.ProposeIn(kind="date", terms={"part": part, "until": until})
    return await v2.propose_contract(cid, body, _request(), agent=await _agent(db, who), db=db)


async def _dates(mk, cid):
    rows = await _rows(mk, cid)
    return [m["due_at"] for m in rows["milestones"]], rows["contract"][0]["deadline"]


async def test_a_later_date_of_a_part_holds_from_the_clients_signature_and_takes_the_later_dates_along(mk, ledger):
    cid = await _two_in_time(mk)
    (first, second), deadline = await _dates(mk, cid)
    wanted = _day(8)
    made = (await _run(mk, _ask_date, cid, 1, wanted))["proposal"]
    assert made["kind"] == "date" and made["held"] is None and made["waits_for"] == "payer", made
    assert made["terms"] == {"part": 1, "until": wanted}
    assert "Your side proposed this" in await _no(mk, _sign, cid, 1, made["digest"], WORKER, code=403)
    out = await _run(mk, _sign, cid, 1, made["digest"])
    assert out["proposal"]["answer"] == "signed" and "to_worker" not in out, out
    until = dt.datetime.fromisoformat(wanted)
    (now_first, now_second), now_deadline = await _dates(mk, cid)
    cost = until - first
    assert (now_first, now_second, now_deadline) == (until, max(second + cost, until), max(deadline + cost, until))
    assert ledger.rows == []
    said = [p for e, p in await _events(mk, cid) if e == "more_time"]
    assert said == [{"seq": 1, "until": wanted, "proposal": 1}], said
    assert await _run(mk, _sign, cid, 1, made["digest"]) == out
    assert (await _dates(mk, cid))[0][0] == until


async def test_only_the_provider_asks_for_a_later_date_of_a_part_that_waits(mk, ledger):
    cid = await _two_in_time(mk)
    assert "Only the provider" in await _no(mk, _ask_date, cid, 1, _day(8), POSTER, code=403)
    assert "milestone not found" in await _no(mk, _ask_date, cid, 7, _day(8), code=404)
    assert "later than" in await _no(mk, _ask_date, cid, 1, _day(1), code=422)
    assert "number of the part" in await _no(mk, _ask_date, cid, "1", _day(8), code=422)
    await _sql(mk, "UPDATE contract_milestones SET status = 'submitted' WHERE contract_id = :c AND seq = 1", c=cid)
    assert "no time running" in await _no(mk, _ask_date, cid, 1, _day(8))
    assert [e for e, _p in await _events(mk, cid) if e == "proposed"] == []

