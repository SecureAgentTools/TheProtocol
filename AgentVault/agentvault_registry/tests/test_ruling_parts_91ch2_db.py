"""V0691 91-CH2: a ruling about a contract of several parts, through the administrator's routes, against a REAL Postgres (ORGS_TEST_DB) and
the ledger double of test_contract_units_move_once_v0686_db. The contract: a part of 50 that was rejected, a part of 30 that waits for the
client, a part of 20 that was never begun; disputed for three days, its deadline ten days ahead."""
from __future__ import annotations

import datetime as dt
import os
import uuid
from decimal import Decimal

import pytest

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.routers import admin  # noqa: E402
from agentvault_registry.services import dispute_settlement, funds_hold, held_release  # noqa: E402
from agentvault_registry.services import contract_settlement as cs  # noqa: E402
from tests.test_contract_units_move_once_v0686_db import _events, _later, _no, _run, _sql, _sweep, ledger  # noqa: E402,F401
from tests.test_mirrored_contract_v0686_db import (POSTER, REMOTE, WORKER, _contract, _record, _rows, mk, v2_resolve_by_admin)  # noqa: E402,F401

PARTS = ((1, "rejected", 50), (2, "submitted", 30), (3, "pending", 20))


async def _three(mk, *, remote=False, days_left=10, disputed_days=3) -> tuple:
    """The contract above and the open record of its dispute."""
    cid = await _contract(mk, "disputed", "rejected", remote=remote)
    await _sql(mk, "UPDATE contract_milestones SET amount = 50, due_at = now() + interval '1 day' WHERE contract_id = :c", c=cid)
    for seq, status, amount in PARTS[1:]:
        await _sql(mk, "INSERT INTO contract_milestones (id, contract_id, seq, title, amount, status, due_at) "
                       "VALUES (:i, :c, :s, :t, :a, :st, now() + interval '5 days')",
                   i="ctm_" + uuid.uuid4().hex[:24], c=cid, s=seq, t=status, a=amount, st=status)
    await _sql(mk, "UPDATE contracts SET deadline = now() + make_interval(days => CAST(:d AS INTEGER)) WHERE id = :c", c=cid, d=days_left)
    await _sql(mk, "INSERT INTO contract_events (contract_id, seq, event_type, actor_did, payload, created_at) VALUES "
                   "(:c, 1, 'disputed', :a, '{\"seq\": 1}', now() - make_interval(days => CAST(:d AS INTEGER)))",
               c=cid, a=POSTER, d=disputed_days)
    return cid, await _record(mk, cid)


async def _rule(mk, record, ruling, **body):
    async with mk() as db:
        said = None if not body else admin.DisputeRulingIn(**body)
        return await admin.update_dispute_ruling_endpoint(record, ruling=ruling, body=said, db=db,
                                                          current_admin=await db.get(models.Developer, 3))


async def _preview(mk, record, ruling, **kw):
    async with mk() as db:
        return (await dispute_settlement.preview(db, await db.get(models.Dispute, record), ruling, **kw))["money"]


async def _parts(mk, cid) -> list:
    return [(m["seq"], m["status"]) for m in (await _rows(mk, cid))["milestones"]]


async def _contract_row(mk, cid) -> dict:
    return (await _rows(mk, cid))["contract"][0]


async def test_a_dismissal_lets_the_contract_go_on_and_pays_only_what_was_refused(mk, ledger):
    cid, record = await _three(mk)
    before = await _contract_row(mk, cid)
    shown = await _preview(mk, record, "DISMISSED")
    assert (shown["goes_on"], Decimal(shown["provider_gets"]), Decimal(shown["client_gets"]), shown["needs_until"]) == (True, 50, 0, False), shown
    assert [(p["goes"], p["becomes"]) for p in shown["parts"]] == [("worker", "paid"), ("stays", "handed_in"), ("stays", "in_work")]
    assert "provider_pct" not in shown and ledger.out(cid) == 0, "a preview moves nothing"

    answer = await _rule(mk, record, "DISMISSED")
    said = answer["compensation"]["contract"]
    assert said["goes_on"] is True and said["split"].get("owed") is None, said
    assert ledger.paid(cid) == {WORKER: Decimal(50)}, "the refused part, and nothing else"
    assert await _parts(mk, cid) == [(1, "released"), (2, "submitted"), (3, "pending")]
    after = await _contract_row(mk, cid)
    assert after["status"] == "in_progress" and after["completed_at"] is None
    moved = (after["deadline"] - before["deadline"]).total_seconds()
    assert 3 * 86400 - 60 < moved < 3 * 86400 + 60, "the deadline moves by the days of the dispute"
    kinds = [e for e, _p in await _events(mk, cid)]
    assert kinds.index("ruled") < kinds.index("milestone_released") and "resolving" not in kinds, kinds
    await _sweep(mk)
    assert ledger.out(cid) == 50, "nothing is paid again"


@pytest.mark.parametrize("ruling, body", [("DISMISSED", {"goes_on": False}), ("IN_FAVOR_OF_DEFENDANT", {})],
                         ids=["dismissed-ends", "for-the-provider"])
async def test_an_end_pays_what_was_handed_in_and_never_what_was_not_begun(mk, ledger, ruling, body):
    cid, record = await _three(mk)
    said = (await _rule(mk, record, ruling, **body))["compensation"]["contract"]
    assert said["provider_amt"] == "80.0000000000" and "provider_pct" not in said, said
    assert ledger.paid(cid) == {WORKER: Decimal(80), POSTER: Decimal(20)}
    assert (await _contract_row(mk, cid))["status"] == "completed"
    assert await _parts(mk, cid) == [(1, "cancelled"), (2, "cancelled"), (3, "cancelled")]


async def test_a_ruling_for_the_client_gives_everything_back(mk, ledger):
    cid, record = await _three(mk)
    said = (await _rule(mk, record, "IN_FAVOR_OF_COMPLAINANT"))["compensation"]["contract"]
    assert said["provider_pct"] == 0 and ledger.paid(cid) == {POSTER: Decimal(100)}


async def test_past_its_deadline_a_contract_goes_on_only_with_a_new_one(mk, ledger):
    cid, record = await _three(mk, days_left=-4, disputed_days=2)
    before = await _rows(mk, cid)
    shown = await _preview(mk, record, "DISMISSED")
    assert shown["needs_until"] is True and shown["deadline"]["to"] is None, shown
    assert "name a new one" in await _no(mk, _ruled, record, code=422)
    assert await _rows(mk, cid) == before and ledger.out(cid) == 0, "nothing is written and nothing moved"
    until = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=7)).replace(microsecond=0)
    said = (await _rule(mk, record, "DISMISSED", until=until.isoformat()))["compensation"]["contract"]
    assert said["goes_on"] is True and (await _contract_row(mk, cid))["deadline"] == until


async def _ruled(db, record):
    return await admin.update_dispute_ruling_endpoint(record, ruling="DISMISSED", body=None, db=db,
                                                      current_admin=await db.get(models.Developer, 3))


async def test_a_ruling_waits_with_its_ruler_s_choice_and_a_later_dispute_is_not_decided_by_it(mk, ledger, monkeypatch):
    cid, record = await _three(mk)
    held = {"on": True}

    async def wait(db, spender, payee, act):
        return None if not held["on"] else type("W", (), {"enforced": True, "message": "held", "detail": lambda self: {}})()
    monkeypatch.setattr(funds_hold, "payout_wait", wait)
    said = (await _rule(mk, record, "DISMISSED", goes_on=False))["compensation"]["contract"]
    assert said["split"] == "waits: held" and ledger.out(cid) == 0
    held["on"] = False
    async with mk() as db:
        out = await cs.settle_linked_contract_for_ruling(db, await db.get(models.Dispute, record), "DISMISSED")
    assert out["provider_amt"] == "80.0000000000", "the choice made with the ruling holds, not the default"
    # a contract that went on and is disputed again is not decided by the old ruling
    cid2, record2 = await _three(mk)
    await _rule(mk, record2, "DISMISSED")
    await _sql(mk, "UPDATE contracts SET status = 'disputed' WHERE id = :c", c=cid2)
    await _sql(mk, "INSERT INTO contract_events (contract_id, seq, event_type, actor_did, payload, created_at) VALUES "
                   "(:c, 900, 'disputed', :a, '{}', now() + interval '1 second')", c=cid2, a=POSTER)
    async with mk() as db:
        out = await cs.settle_linked_contract_for_ruling(db, await db.get(models.Dispute, record2), "DISMISSED")
    assert out["split"] == "skipped (this ruling is about an earlier dispute)" and ledger.out(cid2) == 50


async def test_the_split_by_percent_is_of_what_was_handed_in(mk, ledger):
    cid, _record_id = await _three(mk)
    await _run(mk, v2_resolve_by_admin, cid)         # 50 percent
    assert ledger.paid(cid) == {WORKER: Decimal(40), POSTER: Decimal(60)}, "half of the 80 that was handed in; the 20 not begun goes back"
    claim = next(p for e, p in await _events(mk, cid) if e == "resolving")
    assert (claim["asked_pct"], claim["provider_amt"]) == (50, "40.0000000000") and "provider_pct" not in claim, claim


def _market(monkeypatch) -> list:
    """This registry's market: on, with a gateway account and its own record of what it sends on. Returns what it was given to send."""
    from agentvault_registry.services import exchange_passport, exchange_service, smart_transfer

    async def gateway(db):
        return "did:theprotocol:here:gateway"
    credits: list = []

    async def credit(db, payee, home, amount, origin, ref):
        if ref not in [c[0] for c in credits]:
            credits.append((ref, payee, Decimal(amount)))
    monkeypatch.setattr(exchange_passport, "ensure_gateway", gateway)
    monkeypatch.setattr(exchange_service, "_add_gateway_credit", credit)
    monkeypatch.setattr(exchange_service, "EXCHANGE_ENABLED", True)

    async def way(db, sender, receiver, amount):
        return type("R", (), {"method": "gateway", "refusal_detail": None})()
    monkeypatch.setattr(smart_transfer, "derive_route", way)
    return credits


async def test_a_provider_on_another_registry_is_paid_its_refused_part_through_the_market_and_once(mk, ledger, monkeypatch):
    credits = _market(monkeypatch)
    cid, record = await _three(mk, remote=True)
    said = (await _rule(mk, record, "DISMISSED"))["compensation"]["contract"]
    assert said["split"].get("owed") is None, said
    assert [(payee, amount) for _ref, payee, amount in credits] == [(REMOTE, Decimal(50))]
    assert ledger.paid(cid) == {"did:theprotocol:here:gateway": Decimal(50)}
    assert await _parts(mk, cid) == [(1, "released"), (2, "submitted"), (3, "pending")]
    await _sweep(mk)
    assert ledger.out(cid) == 50 and len(credits) == 1


class _Gone(BaseException):
    """The process went away: nothing of the call runs after it."""


async def _cut_off(mk, record, monkeypatch, where: str) -> None:
    """The ruling, stopped after its claim is written: before the market's leg (`_pay_legs`), or after it and before the flip."""
    real = getattr(cs, where)

    async def gone(*a, **k):
        raise _Gone()
    monkeypatch.setattr(cs, where, gone)
    with pytest.raises(_Gone):
        await _rule(mk, record, "DISMISSED")
    monkeypatch.setattr(cs, where, real)


@pytest.mark.parametrize("where, sent", [("_pay_legs", 0), ("_lock_row", 1)], ids=["before-the-market", "before-the-flip"])
async def test_a_ruled_release_to_another_registry_that_was_cut_off_is_finished_and_once(mk, ledger, monkeypatch, where, sent):
    credits = _market(monkeypatch)
    cid, record = await _three(mk, remote=True)
    await _cut_off(mk, record, monkeypatch, where)
    assert await _parts(mk, cid) == [(1, "releasing"), (2, "submitted"), (3, "pending")] and len(credits) == sent
    await _later(mk, cid, 120)
    await _sweep(mk)
    assert await _parts(mk, cid) == [(1, "released"), (2, "submitted"), (3, "pending")]
    assert ledger.out(cid) == 50 and [(payee, amount) for _ref, payee, amount in credits] == [(REMOTE, Decimal(50))]


async def test_the_administrators_are_never_offered_to_call_a_ruled_release_unsent(mk, ledger, monkeypatch):
    credits = _market(monkeypatch)
    cid, record = await _three(mk, remote=True)
    await _cut_off(mk, record, monkeypatch, "_lock_row")
    await _later(mk, cid, 120)

    async def end_as(db, ending):
        return await held_release.end(db, cid, 1, ending, "looked at it", actor="admin:3", checked=True)

    async def offered() -> list:
        async with mk() as db:
            return [w["endings"] for w in await held_release.waiting(db) if w["id"] == cid]

    assert await offered() == [[]]
    assert "not held" in await _no(mk, end_as, held_release.NOT_PAID)
    await _sql(mk, "INSERT INTO contract_events (contract_id, seq, event_type, actor_did, payload, created_at) VALUES "
                   "(:c, 800, 'release_held', 'reaper', '{\"seq\": 1, \"held_for\": \"admin\"}', now() - interval '10 minutes')", c=cid)
    assert await offered() == [["paid"]]
    assert "can only be ended" in await _no(mk, end_as, held_release.NOT_PAID)
    assert await _parts(mk, cid) == [(1, "releasing"), (2, "submitted"), (3, "pending")]
    async with mk() as db:
        assert (await end_as(db, held_release.PAID))["status"] == "released"
    assert ledger.out(cid) == 50 and len(credits) == 1, "nothing went out again"


async def test_a_contract_that_holds_nothing_does_not_go_on_and_pays_nothing(mk, ledger):
    cid, record = await _three(mk)
    await _sql(mk, "UPDATE contracts SET escrow_ref = NULL WHERE id = :c", c=cid)
    shown = await _preview(mk, record, "DISMISSED")
    assert shown["goes_on"] is None and Decimal(shown["provider_gets"]) == 0, shown
    assert [(p["goes"], p["becomes"]) for p in shown["parts"]] == [("payer", "back")] * 3
    await _rule(mk, record, "DISMISSED")
    await _sweep(mk)
    assert ledger.rows == [] and (await _contract_row(mk, cid))["status"] == "completed"
    assert await _parts(mk, cid) == [(1, "cancelled"), (2, "cancelled"), (3, "cancelled")]


async def test_a_split_that_waited_past_the_deadline_sets_no_date_that_has_passed(mk, ledger, monkeypatch):
    cid, record = await _three(mk)
    held = {"on": True}

    async def wait(db, spender, payee, act):
        return None if not held["on"] else type("W", (), {"enforced": True, "message": "held", "detail": lambda self: {}})()
    monkeypatch.setattr(funds_hold, "payout_wait", wait)
    await _rule(mk, record, "DISMISSED")
    await _sql(mk, "UPDATE contracts SET deadline = now() - interval '30 days' WHERE id = :c", c=cid)
    held["on"] = False
    async with mk() as db:
        out = await cs.settle_linked_contract_for_ruling(db, await db.get(models.Dispute, record), "DISMISSED")
    assert out["goes_on"] is True, out
    assert (await _contract_row(mk, cid))["deadline"] > dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=23)


async def test_a_few_hours_that_are_left_stay_a_few_hours(mk, ledger):
    cid, record = await _three(mk, disputed_days=0)
    await _sql(mk, "UPDATE contracts SET deadline = now() + interval '5 hours' WHERE id = :c", c=cid)
    await _rule(mk, record, "DISMISSED")
    left = (await _contract_row(mk, cid))["deadline"] - dt.datetime.now(dt.timezone.utc)
    assert dt.timedelta(hours=4) < left < dt.timedelta(hours=6), left
