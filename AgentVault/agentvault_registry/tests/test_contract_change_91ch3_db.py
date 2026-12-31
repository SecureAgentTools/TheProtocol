"""V0691 91-CH3: new parts, sums and a deadline that both sides sign, through the routes, against a REAL Postgres (ORGS_TEST_DB) and the
ledger double of test_contract_units_move_once_v0686_db. The contract: 100 in three parts, one handed in (50), two still to do (30, 20)."""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import uuid
from contextlib import asynccontextmanager
from decimal import Decimal

import pytest
from fastapi import HTTPException

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from agentvault_registry.background_tasks import contract_reaper as reaper  # noqa: E402
from agentvault_registry.routers import contracts_v2 as v2  # noqa: E402
from agentvault_registry.services import acceptance, contract_change, contract_settlement as cs  # noqa: E402
from tests.test_contract_units_move_once_v0686_db import _events, _no, _run, _sql, ledger  # noqa: E402,F401
from tests.test_mirrored_contract_v0686_db import (AUTHOR, POSTER, WORKER, _agent, _contract, _request, _rows, mk,  # noqa: E402,F401
                                                   v2_cancel_by_poster, v2_cancel_by_worker, _record)
from tests.test_contract_ways_91ch2_db import _give_back, _let_go  # noqa: E402
from tests.test_ruling_parts_91ch2_db import _rule  # noqa: E402

KEEP2, KEEP3 = {"seq": 2, "amount": "30"}, {"seq": 3, "amount": "20"}
MORE = [{"seq": 2, "amount": "40"}, KEEP3, {"title": "one more thing", "amount": "5"}]      # 15 more
LESS = [{"seq": 2, "amount": "10"}]                                                        # 40 less


async def _work(mk, *, first="submitted") -> str:
    cid = await _contract(mk, "in_progress", first)
    await _sql(mk, "UPDATE contract_milestones SET amount = 50 WHERE contract_id = :c", c=cid)
    for seq, amount in ((2, 30), (3, 20)):
        await _sql(mk, "INSERT INTO contract_milestones (id, contract_id, seq, title, amount, status) "
                       "VALUES (:i, :c, :s, :t, :a, 'pending')", i="ctm_" + uuid.uuid4().hex[:24], c=cid, s=seq, t=f"part {seq}", a=amount)
    await _sql(mk, "UPDATE contracts SET deadline = now() + interval '10 days' WHERE id = :c", c=cid)
    return cid


@pytest.fixture(autouse=True)
def no_records(monkeypatch):
    """The sides' track records are not this file's matter, and their tables are not in its database."""
    from agentvault_registry.services import track_record

    async def none(db, dids):
        return {}
    monkeypatch.setattr(track_record, "compact_track_records", none)


async def _propose(db, cid, who, parts, deadline=None):
    body = v2.ProposeIn(kind="terms", terms={"parts": parts, **({"deadline": deadline} if deadline else {})})
    return await v2.propose_contract(cid, body, _request(), agent=await _agent(db, who), db=db)


async def _sign(db, cid, n, digest, who):
    return await v2.sign_contract_proposal(cid, n, v2.SignIn(digest=digest), _request(), agent=await _agent(db, who), db=db)


async def _read(db, cid, who=POSTER):
    return await v2.get_contract_v2(cid, request=None, actor={"kind": "agent", "agent_did": who}, db=db)


async def _hand_in(db, cid, seq):
    return await v2.submit_milestone(cid, seq, v2.SubmitIn(deliverable={"uri": "x"}), _request(), agent=await _agent(db, WORKER), db=db)


async def _release(db, cid, seq=1):
    return await v2.release_milestone(cid, seq, v2.ReleaseIn(), _request(), agent=await _agent(db, POSTER), db=db)


async def _more_time(db, cid, seq, until):
    return await v2.more_time_v2(cid, seq, v2.work_steps.UntilIn(until=until), _request(), agent=await _agent(db, POSTER), db=db)


async def _parts(mk, cid) -> list:
    return [(m["seq"], m["status"], str(Decimal(m["amount"]).normalize())) for m in (await _rows(mk, cid))["milestones"]]


async def _total(mk, cid) -> Decimal:
    return Decimal((await _rows(mk, cid))["contract"][0]["total_amount"])


async def _state(mk, cid, n=1):
    async with mk() as db:
        return await contract_change.state_of(db, cid, n)


async def _age(mk, cid, minutes) -> None:
    await _sql(mk, "UPDATE contract_changes SET created_at = created_at - make_interval(mins => CAST(:m AS INTEGER)), checked_at = NULL "
                   "WHERE contract_id = :c", m=minutes, c=cid)


async def _reaper(mk, monkeypatch) -> None:
    """The reaper's whole round, as it runs."""
    @asynccontextmanager
    async def session():
        async with mk() as db:
            yield db
    monkeypatch.setattr(reaper, "get_db_context", session)
    await reaper._sweep_once()


async def _held(mk, cid) -> Decimal:
    async with mk() as db:
        return await cs.still_held(db, await cs.load_contract(db, cid))


def _later(days) -> str:
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=days)).replace(microsecond=0).isoformat()


UNTOUCHED = [(1, "submitted", "5E+1"), (2, "pending", "3E+1"), (3, "pending", "2E+1")]


# ── more units, fewer units ──────────────────────────────────────────────

async def test_a_raise_is_set_aside_when_the_other_side_signs_and_only_then_holds(mk, ledger):
    cid = await _work(mk)
    made = (await _run(mk, _propose, cid, POSTER, MORE))["proposal"]
    assert made["kind"] == "terms" and made["waits_for"] == "worker" and made["held"] is None, made
    assert await _parts(mk, cid) == UNTOUCHED and ledger.rows == []
    assert "Your side proposed this" in await _no(mk, _sign, cid, 1, made["digest"], POSTER, code=403)
    out = await _run(mk, _sign, cid, 1, made["digest"], WORKER)
    assert out["proposal"]["answer"] == "signed", out
    assert await _parts(mk, cid) == [(1, "submitted", "5E+1"), (2, "pending", "4E+1"), (3, "pending", "2E+1"), (4, "pending", "5")]
    assert await _total(mk, cid) == Decimal(115) == await _held(mk, cid)
    assert ledger.took(cid) == Decimal(15) and ledger.paid(cid) == {} and await _state(mk, cid) == "counted"
    said = [p for e, p in await _events(mk, cid) if e == "terms_changed"]
    assert said == [{"number": 1, "before": "100", "total": "115"}], said
    await _run(mk, _sign, cid, 1, made["digest"], WORKER)      # the same signature again
    assert len(ledger.rows) == 1 and await _total(mk, cid) == Decimal(115)


async def test_less_work_holds_at_once_and_the_difference_goes_back_once(mk, ledger):
    cid = await _work(mk)
    made = (await _run(mk, _propose, cid, WORKER, LESS))["proposal"]
    await _run(mk, _sign, cid, 1, made["digest"], POSTER)
    assert await _parts(mk, cid) == [(1, "submitted", "5E+1"), (2, "pending", "1E+1"), (3, "cancelled", "2E+1")]
    assert await _total(mk, cid) == Decimal(60) == await _held(mk, cid)
    assert ledger.paid(cid) == {POSTER: Decimal(40)} and ledger.took(cid) == 0 and await _state(mk, cid) == "returned"
    await _run(mk, _sign, cid, 1, made["digest"], POSTER)
    assert ledger.paid(cid) == {POSTER: Decimal(40)}


async def test_only_the_dates_change_and_no_unit_moves(mk, ledger):
    cid = await _work(mk)
    until = _later(20)
    made = (await _run(mk, _propose, cid, WORKER, [{**KEEP2, "due_at": _later(15)}, KEEP3], until))["proposal"]
    await _run(mk, _sign, cid, 1, made["digest"], POSTER)
    row = (await _rows(mk, cid))["contract"][0]
    assert row["deadline"] == dt.datetime.fromisoformat(until) and await _parts(mk, cid) == UNTOUCHED
    assert ledger.rows == [] and await _state(mk, cid) == "counted"


# ── the ledger does not answer ───────────────────────────────────────────

async def _dispute(db, cid, who):
    return await v2.dispute_contract_v2(cid, v2.DisputeIn(reason="late"), _request(), agent=await _agent(db, who), db=db)


async def _split(db, cid):
    body = v2.ProposeIn(kind="split", terms={"to_worker": "40", "to_payer": "60"})
    return await v2.propose_contract(cid, body, _request(), agent=await _agent(db, WORKER), db=db)


async def test_two_signatures_at_the_same_moment_set_the_units_aside_once(mk, ledger):
    cid = await _work(mk)
    made = (await _run(mk, _propose, cid, POSTER, MORE))["proposal"]
    got = await asyncio.gather(*(_run(mk, _sign, cid, 1, made["digest"], WORKER) for _ in range(2)), return_exceptions=True)
    refused = [g for g in got if isinstance(g, BaseException)]
    assert len(refused) <= 1 and all(isinstance(g, HTTPException) and g.status_code == 409 for g in refused), got
    assert len(ledger.rows) == 1 and ledger.took(cid) == Decimal(15) and await _total(mk, cid) == Decimal(115)
    assert await _state(mk, cid) == "counted"


async def test_what_the_limits_counted_is_given_back_when_nothing_moved(mk, ledger, monkeypatch):
    from agentvault_registry.services import spend_taken
    back: list = []

    async def limits(db, did, amount, **_):
        return spend_taken.Taken(day=[1])

    async def uncount(taken):
        back.append("the hours")

    async def give_back(taken, error):
        back.append("all of it")
    monkeypatch.setattr(v2, "enforce_agent_spend", limits)
    monkeypatch.setattr(spend_taken, "uncount", uncount)
    monkeypatch.setattr(spend_taken, "give_back_if_nothing_moved", give_back)
    cid = await _work(mk)      # the client's signature does not stand: a part was handed in since
    made = (await _run(mk, _propose, cid, WORKER, MORE))["proposal"]
    await _run(mk, _hand_in, cid, 2)
    assert contract_change.CHANGED in await _no(mk, _sign, cid, 1, made["digest"], POSTER)
    assert back == ["the hours"], back
    back.clear()
    cid = await _work(mk)      # the ledger takes nothing
    made = (await _run(mk, _propose, cid, WORKER, MORE))["proposal"]
    ledger.ends["change1"] = ["refused"]
    await _no(mk, _sign, cid, 1, made["digest"], POSTER, code=402)
    assert back == ["all of it"], back
    back.clear()
    cid = await _work(mk)      # it holds: what was counted stays counted
    made = (await _run(mk, _propose, cid, WORKER, MORE))["proposal"]
    await _run(mk, _sign, cid, 1, made["digest"], POSTER)
    assert back == [], back


async def test_a_raise_whose_answer_is_lost_holds_once_the_ledger_is_asked_and_nothing_ends_before(mk, ledger, monkeypatch):
    cid = await _work(mk)
    made = (await _run(mk, _propose, cid, POSTER, MORE))["proposal"]
    ledger.ends["change1"] = ["lost"]
    assert "outcome not known" in await _no(mk, _sign, cid, 1, made["digest"], WORKER, code=502)
    assert await _parts(mk, cid) == UNTOUCHED and await _total(mk, cid) == Decimal(100) and await _state(mk, cid) == "sent"
    for act, args in ((_release, (cid,)), (v2_cancel_by_poster, (cid,)), (_hand_in, (cid, 2)), (_more_time, (cid, 2, _later(30))),
                      (_dispute, (cid, POSTER)), (_dispute, (cid, WORKER)), (_give_back, (cid,)), (_split, (cid,))):
        assert "still being set aside" in await _no(mk, act, *args), act.__name__
    deadline = (await _rows(mk, cid))["contract"][0]["deadline"]
    await _sql(mk, "UPDATE contracts SET deadline = now() - interval '30 days' WHERE id = :c", c=cid)
    await _reaper(mk, monkeypatch)      # past its deadline: the sweep leaves it until the raise is settled
    assert (await _rows(mk, cid))["contract"][0]["status"] == "in_progress"
    await _sql(mk, "UPDATE contracts SET deadline = :d WHERE id = :c", c=cid, d=deadline)
    try:
        await _rule(mk, await _record(mk, cid), "IN_FAVOR_OF_COMPLAINANT")      # a ruling on a complaint beside the work
    except HTTPException:
        pass
    assert ledger.paid(cid) == {} and (await _rows(mk, cid))["contract"][0]["status"] == "in_progress" and await _state(mk, cid) == "sent"
    assert "still being set aside" in await _no(mk, _sign, cid, 1, made["digest"], WORKER)
    await _reaper(mk, monkeypatch)      # not two minutes old: the ledger is not asked yet
    assert await _state(mk, cid) == "sent"
    await _age(mk, cid, 3)
    await _reaper(mk, monkeypatch)
    assert await _state(mk, cid) == "counted" and await _total(mk, cid) == Decimal(115) and ledger.took(cid) == Decimal(15)
    assert len(ledger.rows) == 1
    await _run(mk, _release, cid)


async def test_a_raise_that_never_arrived_ends_after_ten_minutes_and_the_old_terms_hold(mk, ledger, monkeypatch):
    cid = await _work(mk)
    made = (await _run(mk, _propose, cid, POSTER, MORE))["proposal"]
    ledger.ends["change1"] = ["unanswered"]
    await _no(mk, _sign, cid, 1, made["digest"], WORKER, code=502)
    await _age(mk, cid, 3)
    await _reaper(mk, monkeypatch)
    assert await _state(mk, cid) == "sent"
    await _age(mk, cid, 8)
    await _reaper(mk, monkeypatch)
    assert await _state(mk, cid) == "closed" and await _parts(mk, cid) == UNTOUCHED and ledger.rows == []
    assert (await _run(mk, _read, cid))["proposals"][0]["answer"] == "ended"
    await _run(mk, _release, cid)


@pytest.mark.parametrize("proposer,signer,said", [(POSTER, WORKER, "cannot"), (WORKER, POSTER, "old terms hold")])
async def test_a_raise_the_ledger_refuses_ends_the_proposal_and_keeps_the_old_terms(mk, ledger, proposer, signer, said):
    cid = await _work(mk)
    made = (await _run(mk, _propose, cid, proposer, MORE))["proposal"]
    ledger.ends["change1"] = ["refused"]
    assert said in await _no(mk, _sign, cid, 1, made["digest"], signer, code=402)
    assert await _state(mk, cid) == "closed" and await _parts(mk, cid) == UNTOUCHED and await _total(mk, cid) == Decimal(100)
    assert (await _run(mk, _read, cid))["proposals"][0]["answer"] == "ended"
    assert "answered already" in await _no(mk, _sign, cid, 1, made["digest"], signer)
    await _run(mk, _release, cid)


@pytest.mark.parametrize("ends,paid_at_once", [("broken", {}), ("lost", {POSTER: Decimal(40)})])
async def test_what_was_to_go_back_and_did_not_is_sent_by_the_reaper_once(mk, ledger, monkeypatch, ends, paid_at_once):
    cid = await _work(mk)
    made = (await _run(mk, _propose, cid, WORKER, LESS))["proposal"]
    ledger.ends["change_back1"] = [ends]
    await _run(mk, _sign, cid, 1, made["digest"], POSTER)
    assert await _total(mk, cid) == Decimal(60) and await _state(mk, cid) == "returning" and ledger.paid(cid) == paid_at_once
    ledger.forget()      # a day later the ledger's keys are gone, its rows are not
    for _round in range(2):
        await _age(mk, cid, 3)
        await _reaper(mk, monkeypatch)
    assert await _state(mk, cid) == "returned" and ledger.paid(cid) == {POSTER: Decimal(40)}


async def test_units_that_arrive_when_the_change_cannot_hold_any_more_go_back(mk, ledger, monkeypatch):
    cid = await _work(mk)
    made = (await _run(mk, _propose, cid, POSTER, MORE))["proposal"]
    ledger.ends["change1"] = ["lost"]
    await _no(mk, _sign, cid, 1, made["digest"], WORKER, code=502)
    await _sql(mk, "UPDATE contracts SET deadline = now() + interval '40 days' WHERE id = :c", c=cid)      # the work is another one now
    await _age(mk, cid, 3)
    await _reaper(mk, monkeypatch)
    assert await _state(mk, cid) == "returned" and ledger.paid(cid) == {POSTER: Decimal(15)} and ledger.took(cid) == Decimal(15)
    assert await _parts(mk, cid) == UNTOUCHED and await _total(mk, cid) == Decimal(100)
    assert (await _run(mk, _read, cid))["proposals"][0]["answer"] == "ended"


async def test_a_raise_whose_new_test_cannot_be_agreed_any_more_gives_the_units_back(mk, ledger, monkeypatch):
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    doc = {"kind": "schema", "params": {"schema": {"type": "object"}}, "checker": {"kind": "registry"}}
    cid = await _work(mk)
    made = (await _run(mk, _propose, cid, POSTER, [KEEP2, KEEP3, {"title": "tested", "amount": "5", "test": doc}]))["proposal"]
    ledger.ends["change1"] = ["lost"]
    await _no(mk, _sign, cid, 1, made["digest"], WORKER, code=502)
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "off")
    await _age(mk, cid, 3)
    await _reaper(mk, monkeypatch)
    assert await _state(mk, cid) == "returned" and ledger.paid(cid) == {POSTER: Decimal(5)} and await _parts(mk, cid) == UNTOUCHED
    assert (await _run(mk, _read, cid))["proposals"][0]["answer"] == "ended"
    await _run(mk, _release, cid)


# ── a contract that began with 0 units ──────────────────────────────────────

async def _free(mk, status) -> str:
    """Agreed for 0 units: nothing was ever set aside and the contract names no escrow. Two parts, the first handed in where work began."""
    cid = await _contract(mk, status, "submitted" if status == "in_progress" else "pending")
    await _sql(mk, "UPDATE contracts SET total_amount = 0, escrow_ref = NULL, agreed_at = now() - interval '2 hours', "
                   "deadline = now() + interval '10 days' WHERE id = :c", c=cid)
    await _sql(mk, "UPDATE contract_milestones SET amount = 0 WHERE contract_id = :c", c=cid)
    await _sql(mk, "INSERT INTO contract_milestones (id, contract_id, seq, title, amount, status) VALUES (:i, :c, 2, 'part 2', 0, 'pending')",
               i="ctm_" + uuid.uuid4().hex[:24], c=cid)
    return cid


@pytest.mark.parametrize("state,parts", [("agreed", [{"seq": 1, "amount": "0"}, {"seq": 2, "amount": "10"}]),
                                         ("in_progress", [{"seq": 2, "amount": "10"}])])
@pytest.mark.parametrize("end", ["release", "give_back"])
async def test_a_raise_on_a_contract_of_0_units_is_held_for_it(mk, ledger, monkeypatch, state, parts, end):
    cid = await _free(mk, state)
    made = (await _run(mk, _propose, cid, POSTER, parts))["proposal"]
    await _run(mk, _sign, cid, 1, made["digest"], WORKER)
    assert await _held(mk, cid) == Decimal(10)
    await _reaper(mk, monkeypatch)
    row = (await _rows(mk, cid))["contract"][0]
    assert (row["status"], row["provider_did"]) == (state, WORKER), row
    if end == "release":
        if state == "agreed":       # parts are handed in in their order
            await _run(mk, _hand_in, cid, 1)
        await _run(mk, _hand_in, cid, 2)
        await _run(mk, _release, cid, 2)
        assert ledger.paid(cid) == {WORKER: Decimal(10)}
    else:
        await _run(mk, v2_cancel_by_worker, cid)
        assert ledger.paid(cid) == {POSTER: Decimal(10)}


# ── what was judged and what is signed are the same, and its dates lie ahead ──

async def test_a_part_handed_in_between_the_limits_and_the_lock_keeps_the_proposal_out(mk, ledger, monkeypatch):
    cid = await _work(mk)
    real = v2._terms_gate

    async def gate(db, c, *a, **k):
        judged = await real(db, c, *a, **k)      # judged as 50 for the 50 that are open: nothing added
        await _run(mk, _hand_in, c["id"], 2)     # the part that stays at 30 now, so the same terms would add 30
        return judged
    monkeypatch.setattr(v2, "_terms_gate", gate)
    assert contract_change.CHANGED in await _no(mk, _propose, cid, POSTER, [{"seq": 3, "amount": "50"}])
    assert (await _run(mk, _read, cid))["proposals"] == []


@pytest.mark.parametrize("parts,deadline,path", [
    (MORE, "later", "{deadline}"),
    ([{"seq": 2, "amount": "40", "due_at": "later"}, KEEP3], None, "{parts,0,due_at}"),
    ([KEEP2, KEEP3, {"title": "one more thing", "amount": "5", "due_at": "later"}], None, "{parts,2,due_at}")],
    ids=["the-deadline", "a-parts-date", "a-new-parts-date"])
async def test_a_date_that_has_passed_since_the_proposal_is_not_signed(mk, ledger, parts, deadline, path):
    cid = await _work(mk)
    soon = _later(3)
    parts = [{**p, **({"due_at": soon} if "due_at" in p else {})} for p in parts]
    made = (await _run(mk, _propose, cid, POSTER, parts, soon if deadline else None))["proposal"]
    await _sql(mk, "UPDATE work_steps SET terms = jsonb_set(terms, CAST(:p AS TEXT[]), to_jsonb(CAST(:d AS TEXT))) "
                   "WHERE work = :c AND kind = 'terms'", c=cid, p=path.strip("{}").split(","), d=_later(-1))
    assert contract_change.PASSED in await _no(mk, _sign, cid, 1, made["digest"], WORKER)
    assert ledger.rows == [] and await _parts(mk, cid) == UNTOUCHED


async def test_a_date_that_stays_is_signed_though_it_has_passed(mk, ledger):
    cid = await _work(mk)
    await _sql(mk, "UPDATE contract_milestones SET due_at = now() - interval '1 day' WHERE contract_id = :c AND seq = 3", c=cid)
    made = (await _run(mk, _propose, cid, POSTER, MORE))["proposal"]
    await _run(mk, _sign, cid, 1, made["digest"], WORKER)
    assert await _total(mk, cid) == Decimal(115)


# ── as at the accept, where units are added ─────────────────────────────────

def _accept_gates(monkeypatch) -> list:
    from agentvault_registry.services import enforcement_propagation as ep, reputation_bond as rb
    asked: list = []

    async def gate(db, did, *, site, **_):
        asked.append((did, site))
    monkeypatch.setattr(rb, "gate", gate)
    monkeypatch.setattr(ep, "gate", gate)
    return asked


async def test_the_provider_who_takes_on_more_meets_the_gates_of_an_accept(mk, ledger, monkeypatch):
    asked = _accept_gates(monkeypatch)
    twice = [(WORKER, "contract_accept")] * 2
    cid = await _work(mk)
    made = (await _run(mk, _propose, cid, WORKER, MORE))["proposal"]
    assert asked == twice, asked
    asked.clear()
    await _run(mk, _sign, cid, 1, made["digest"], POSTER)
    assert asked == [], "the client's signature is not the provider's act"
    cid = await _work(mk)
    made = (await _run(mk, _propose, cid, POSTER, MORE))["proposal"]
    assert asked == []
    await _run(mk, _sign, cid, 1, made["digest"], WORKER)
    assert asked == twice, asked
    asked.clear()
    cid = await _work(mk)
    await _run(mk, _propose, cid, WORKER, LESS)
    assert asked == [], "nothing is added"


async def test_a_provider_the_gates_refuse_takes_on_no_more(mk, ledger, monkeypatch):
    from agentvault_registry.services import reputation_bond as rb
    cid = await _work(mk)
    made = (await _run(mk, _propose, cid, POSTER, MORE))["proposal"]

    async def refused(db, did, **_):
        raise HTTPException(403, detail="no bond")
    monkeypatch.setattr(rb, "gate", refused)
    await _no(mk, _sign, cid, 1, made["digest"], WORKER, code=403)
    await _no(mk, _propose, cid, WORKER, MORE, code=403)
    assert ledger.rows == [] and await _parts(mk, cid) == UNTOUCHED


async def test_the_hand_that_proposed_for_the_client_is_asked_about_again_at_the_signature(mk, ledger, monkeypatch):
    cid = await _work(mk)
    _hand_of(monkeypatch, [POSTER])
    made = (await _run(mk, _propose, cid, AUTHOR, MORE))["proposal"]
    await _sql(mk, "UPDATE agents SET enforcement_status = 'suspended' WHERE did = :d", d=AUTHOR)
    try:
        assert contract_change.STOPPED in await _no(mk, _sign, cid, 1, made["digest"], WORKER)
        assert ledger.rows == [] and await _parts(mk, cid) == UNTOUCHED
    finally:      # the people are made once for the whole file
        await _sql(mk, "UPDATE agents SET enforcement_status = 'active' WHERE did = :d", d=AUTHOR)
    await _run(mk, _sign, cid, 1, made["digest"], WORKER)
    assert await _total(mk, cid) == Decimal(115)


async def test_the_clients_owner_is_told_of_a_refused_raise_with_what_was_added(mk, ledger, monkeypatch):
    from agentvault_registry.background_tasks import push_notify
    told: list = []

    async def notify(kind, dids, *, title, message, **_):
        told.append((kind, dids, title, message))
    monkeypatch.setattr(push_notify, "notify_agent_owners", notify)
    cid = await _work(mk)
    made = (await _run(mk, _propose, cid, POSTER, MORE))["proposal"]
    ledger.ends["change1"] = ["refused"]
    await _no(mk, _sign, cid, 1, made["digest"], WORKER, code=402)
    await asyncio.sleep(0)
    (kind, dids, title, message), = told
    assert (kind, dids, title) == ("contract.accept_failed", [POSTER], "Contract raise not set aside"), told
    assert "15 ECU more" in message and "100" not in message, message


async def test_a_raise_under_way_offers_no_ways_and_stands_in_the_administrators_queue(mk, ledger):
    from agentvault_registry.services import dispute_queue, held_release, work_ways
    cid = await _work(mk)
    made = (await _run(mk, _propose, cid, POSTER, MORE))["proposal"]
    ledger.ends["change1"] = ["lost"]
    await _no(mk, _sign, cid, 1, made["digest"], WORKER, code=502)
    for who in (POSTER, WORKER):      # every route refuses them while the units are on their way
        assert (await _run(mk, _read, cid, who))["ways"] == work_ways.nothing(), who
    mine = lambda rows: [w for w in rows if w["id"] == cid]      # noqa: E731
    async with mk() as db:
        assert mine(await held_release.waiting(db)) == [], "it has not waited long"
    await _age(mk, cid, 120)
    async with mk() as db:
        (w,) = mine(await held_release.waiting(db))
    assert (w["what"], w["seq"], w["number"], Decimal(w["amount"]), w["endings"]) == ("change", None, 1, Decimal(15), []), w
    assert dispute_queue.WAITS[("change", False)].startswith("Units of a signed change")


async def test_no_date_of_new_terms_lies_after_the_end_of_the_treaty(mk, ledger, monkeypatch):
    from agentvault_registry.services import work_steps
    ends = [dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=5)]

    async def treaty_end(db, rail, ref, seq):
        return ends[0] if seq == 2 else None
    monkeypatch.setattr(work_steps, "treaty_end", treaty_end)
    cid = await _work(mk)
    for parts, deadline in (([{"seq": 2, "amount": "30", "due_at": _later(8)}, KEEP3], None), ([KEEP2, KEEP3], _later(8))):
        assert "The treaty with the other network ends" in await _no(mk, _propose, cid, POSTER, parts, deadline)
    made = (await _run(mk, _propose, cid, POSTER, [{"seq": 2, "amount": "30", "due_at": _later(3)}, KEEP3], _later(4)))["proposal"]
    ends[0] = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=2)      # it winds down sooner since the proposal
    assert "The treaty with the other network ends" in await _no(mk, _sign, cid, 1, made["digest"], WORKER)
    assert await _parts(mk, cid) == UNTOUCHED and ledger.rows == []


async def test_a_later_date_for_a_part_in_an_open_round_waits_for_the_client(mk, ledger):
    cid = await _work(mk)
    await _sql(mk, "UPDATE contract_milestones SET submitted_at = now(), due_at = now() + interval '1 day', "
                   "again_until = now() + interval '2 days', again_by = 'payer', round_no = 1 WHERE contract_id = :c AND seq = 1", c=cid)
    body = v2.ProposeIn(kind="date", terms={"part": 1, "until": _later(6)})

    async def ask(db):
        return await v2.propose_contract(cid, body, _request(), agent=await _agent(db, WORKER), db=db)
    await _run(mk, ask)
    (one,) = (await _run(mk, _read, cid))["proposals"]
    assert (one["kind"], one["answer"], one["waits_for"]) == ("date", None, "payer"), one


# ── what travels to the other registry ──────────────────────────────────────

async def test_terms_of_more_than_32_kb_are_refused(mk, ledger):
    cid = await _work(mk)
    huge = [KEEP2, KEEP3, {"title": "long", "amount": "1", "terms": {"text": "y" * 33000}}]
    assert "32 KB" in await _no(mk, _propose, cid, POSTER, huge, code=422)


async def test_old_long_proposals_do_not_blank_the_providers_copy(mk, ledger):
    from agentvault_registry.services import contract_views as views
    cid = await _work(mk)
    long = [KEEP2, KEEP3] + [{"title": f"more {i}", "amount": "0", "terms": {"text": "x" * 3000}} for i in range(10)]
    for _ in range(4):      # each replaces the one before
        await _run(mk, _propose, cid, POSTER, long)
    async with mk() as db:
        view = await views.agreed_of(db, cid)
    assert view is not None and len(view["parts"]) == 3, "the provider elsewhere sees the parts"
    assert views.well_formed(view)
    old, newest = view["proposals"][:-1], view["proposals"][-1]
    assert newest["answer"] is None and len(newest["terms"]["parts"]) == 12, "the open one is whole: it is what is signed"
    assert [p["terms"] for p in old] == [{"deadline": newest["terms"]["deadline"], "parts_at_home": True}] * 3, [p["terms"] for p in old]


# ── an agent that acts for a principal ──────────────────────────────────────

def _hand_of(monkeypatch, principal) -> list:
    """AUTHOR acts for `principal[0]`, as an anchored hand does. Returns what the liability gate was asked: (principal, amount, hand)."""
    asked: list = []

    async def party(db, agent, request):
        return principal[0]

    async def gate(db, did, needed, *, amount=None, acting_hand_did=None, **_):
        asked.append((did, amount, acting_hand_did))
    monkeypatch.setattr(v2, "_party_of_record", party)
    monkeypatch.setattr(v2.liab, "check_liability_gate", gate)
    return asked


@pytest.mark.parametrize("proposer,signer", [(POSTER, WORKER), (WORKER, POSTER)])
async def test_a_hand_that_adds_units_is_asked_for_the_new_total(mk, ledger, monkeypatch, proposer, signer):
    cid = await _work(mk)
    principal = [proposer]
    asked = _hand_of(monkeypatch, principal)
    made = (await _run(mk, _propose, cid, AUTHOR, MORE))["proposal"]
    assert asked == [(proposer, Decimal(115), AUTHOR)], asked
    principal[0] = signer
    asked.clear()
    await _run(mk, _sign, cid, 1, made["digest"], AUTHOR)
    assert asked == [(signer, Decimal(115), AUTHOR)] and await _total(mk, cid) == Decimal(115), asked


async def test_a_hand_that_takes_units_off_asks_for_none(mk, ledger, monkeypatch):
    cid = await _work(mk)
    principal = [WORKER]
    asked = _hand_of(monkeypatch, principal)
    made = (await _run(mk, _propose, cid, AUTHOR, LESS))["proposal"]
    assert asked == []
    principal[0] = POSTER
    await _run(mk, _sign, cid, 1, made["digest"], AUTHOR)
    assert asked == [(POSTER, Decimal(0), AUTHOR)], asked      # the client's hand is asked as before, for no units


async def test_the_providers_hand_on_another_registry_is_asked_before_the_act_is_carried_home(mk, monkeypatch):
    from agentvault_registry.services import contract_views as views
    cid = "ctr_" + uuid.uuid4().hex[:24]
    parts = [{"seq": 1, "amount": "50", "status": "submitted"}, {"seq": 2, "amount": "30", "status": "pending"},
             {"seq": 3, "amount": "20", "status": "pending"}]
    terms = {"from": {"parts": [[2, "30", None], [3, "20", None]], "deadline": None}, "parts": MORE, "deadline": None}
    block = {views.AGREED: {"parts": parts, "proposals": [{"number": 1, "kind": "terms", "by": "payer", "terms": terms}]},
             views.CHECKED: views.checked_mark()}
    await _sql(mk, "INSERT INTO contract_replicas (cid, home_registry, client_did, provider_did, title, currency, total_amount, status, seq, "
                   "digest, payload) VALUES (:c, 'Partner Frame', 'did:theprotocol:there:client', :p, 'Far work', 'ECU', 100, 'in_progress', "
                   "2, :d, CAST(:pl AS JSONB))", c=cid, p=WORKER, d="0" * 64, pl=json.dumps(block))
    carried: list = []

    async def relay(db, rep, actor, action, **_):
        carried.append((action, actor))
        return {"ok": True}
    monkeypatch.setattr(v2, "_relay_to_home", relay)
    asked = _hand_of(monkeypatch, [WORKER])
    await _run(mk, _propose, cid, AUTHOR, MORE)
    await _run(mk, _sign, cid, 1, "sha256:" + "0" * 64, AUTHOR)
    assert asked == [(WORKER, Decimal(115), AUTHOR)] * 2, asked
    assert carried == [("contract.propose", WORKER), ("contract.sign", WORKER)], carried

    async def refused(db, did, needed, **_):
        raise HTTPException(403, detail="no mandate")
    monkeypatch.setattr(v2.liab, "check_liability_gate", refused)
    await _no(mk, _propose, cid, AUTHOR, MORE, code=403)
    await _no(mk, _sign, cid, 1, "sha256:" + "0" * 64, AUTHOR, code=403)
    assert len(carried) == 2


# ── a dropped part is not begun work ────────────────────────────────────────

@pytest.mark.parametrize("way", ["let_go", "dismissed"])
async def test_after_a_dispute_a_contract_with_a_dropped_part_and_nothing_handed_in_reads_agreed(mk, ledger, way):
    cid = await _contract(mk, "disputed", "pending")
    await _sql(mk, "INSERT INTO contract_milestones (id, contract_id, seq, title, amount, status) VALUES (:i, :c, 2, 'dropped', 5, 'cancelled')",
               i="ctm_" + uuid.uuid4().hex[:24], c=cid)
    await _sql(mk, "UPDATE contracts SET deadline = now() + interval '10 days' WHERE id = :c", c=cid)
    await _sql(mk, "INSERT INTO contract_events (contract_id, seq, event_type, actor_did, payload) VALUES (:c, 1, 'disputed', :a, '{}')",
               c=cid, a=POSTER)
    record = await _record(mk, cid)
    if way == "let_go":
        await _run(mk, _let_go, cid)
    else:
        await _rule(mk, record, "DISMISSED")
    assert (await _rows(mk, cid))["contract"][0]["status"] == "agreed"


# ── a signature counts only for what was read ───────────────────────────────

async def test_after_a_part_was_handed_in_the_proposal_says_ended_and_is_not_signed(mk, ledger):
    cid = await _work(mk)
    made = (await _run(mk, _propose, cid, POSTER, MORE))["proposal"]
    await _run(mk, _hand_in, cid, 2)
    assert (await _run(mk, _read, cid))["proposals"][0]["answer"] == "ended"
    assert "propose again" in await _no(mk, _sign, cid, 1, made["digest"], WORKER)
    assert ledger.rows == [] and await _total(mk, cid) == Decimal(100)


async def test_after_the_client_gave_more_time_an_older_proposal_is_not_signed(mk, ledger):
    cid = await _work(mk)
    await _sql(mk, "UPDATE contract_milestones SET due_at = now() + interval '3 days' WHERE contract_id = :c AND seq = 2", c=cid)
    made = (await _run(mk, _propose, cid, WORKER, MORE))["proposal"]
    await _run(mk, _more_time, cid, 2, _later(30))
    assert "propose again" in await _no(mk, _sign, cid, 1, made["digest"], POSTER)
    assert ledger.rows == []


async def test_what_a_change_may_not_do(mk, ledger):
    cid = await _work(mk)
    for parts, words in (([{**KEEP2, "title": "other words"}, KEEP3], "keeps its words"), ([KEEP2, KEEP3], "Nothing would change"),
                         ([{"seq": 1, "amount": "50"}], "not handed in"), ([KEEP2, KEEP2], "once"), ([{"amount": "1"}], "title"),
                         ([{**KEEP2, "amount": "-1"}, KEEP3], "at least 0"),
                         ([{**KEEP2, "due_at": _later(-1)}, KEEP3], "lies ahead")):
        assert words in await _no(mk, _propose, cid, POSTER, parts, code=422), words
    await _sql(mk, "UPDATE contracts SET cross_root = '{\"v\": 1}' WHERE id = :c", c=cid)
    assert "only the dates" in await _no(mk, _propose, cid, POSTER, MORE)
    await _sql(mk, "UPDATE contracts SET cross_root = NULL, status = 'disputed' WHERE id = :c", c=cid)
    assert "in work" in await _no(mk, _propose, cid, POSTER, MORE)
    released = await _work(mk, first="released")
    assert "stays" in await _no(mk, _propose, released, POSTER, [], code=422)
    assert ledger.rows == []


async def test_the_ways_offer_new_terms_in_work_and_not_in_a_dispute(mk, ledger):
    cid = await _work(mk)
    ways = (await _run(mk, _read, cid))["ways"]
    assert "terms" in ways["payer"]["propose"]["kinds"] and "terms" in ways["worker"]["propose"]["kinds"], ways
    await _sql(mk, "UPDATE contracts SET status = 'disputed' WHERE id = :c", c=cid)
    ways = (await _run(mk, _read, cid))["ways"]
    assert all("terms" not in s.get("propose", {}).get("kinds", []) for s in ways.values()), ways


# ── the client's limits, and a new part's test ───────────────────────────────

async def test_the_clients_limits_are_asked_for_what_is_added_at_the_clients_own_signature(mk, ledger, monkeypatch):
    asked = []

    async def limits(db, did, amount, **kw):
        asked.append((did, Decimal(amount), Decimal(kw["judged"]), kw["counterparty_did"]))
    monkeypatch.setattr(v2, "enforce_agent_spend", limits)
    cid = await _work(mk)
    made = (await _run(mk, _propose, cid, POSTER, MORE))["proposal"]
    await _run(mk, _sign, cid, 1, made["digest"], WORKER)
    assert asked == [(POSTER, Decimal(15), Decimal(115), WORKER)], "at the client's proposal, and nothing at the provider's signature"
    asked.clear()
    other = await _work(mk)
    made = (await _run(mk, _propose, other, WORKER, MORE))["proposal"]
    assert asked == []
    await _run(mk, _sign, other, 1, made["digest"], POSTER)
    await _run(mk, _sign, other, 1, made["digest"], POSTER)
    assert asked == [(POSTER, Decimal(15), Decimal(115), WORKER)], "once, at the client's signature"
    asked.clear()
    third = await _work(mk)
    await _run(mk, _propose, third, POSTER, LESS)
    assert asked == []


async def test_a_new_part_brings_its_own_test_which_holds_when_the_part_does(mk, ledger, monkeypatch):
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    doc = {"kind": "schema", "params": {"schema": {"type": "object"}}, "checker": {"kind": "registry"}}
    cid = await _work(mk)
    made = (await _run(mk, _propose, cid, POSTER, [KEEP2, KEEP3, {"title": "tested", "amount": "5", "test": doc}]))["proposal"]
    await _run(mk, _sign, cid, 1, made["digest"], WORKER)
    async with mk() as db:
        agreement, _verdicts = await acceptance.recorded(db, "contract_milestone", cid, 4)
    assert agreement and agreement["agreement"]["kind"] == "schema", agreement
    bad = {**doc, "checker": {"kind": "nobody"}}
    assert "test" in await _no(mk, _propose, cid, POSTER, [KEEP2, KEEP3, {"title": "badly", "amount": "1", "test": bad}], code=422)
