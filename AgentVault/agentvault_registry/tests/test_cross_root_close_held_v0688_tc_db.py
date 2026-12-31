"""V0688 87-TC part 2 on a REAL PostgreSQL: a payment to another network whose swap got no answer is asked again by the ledger's pass
(services/cross_root_reservations._close_held_swaps), leg by leg under the swap's own keys, on the same evidence an administrator's close reads
(services/fx_held_close.close_held):

  - a swap whose credit never ran is handed to the keeper once it is ten minutes old, which refunds the payer; the payment is failed and the payer
    has its units back, without an administrator;
  - one whose credit moved is not closed (the delivery's, and that ledger's answer settles the payment); one in flight stays held and is not read
    again for ten minutes;
  - only a swap into a frame of a partner root is read, and only by the whole pass, a few at a time.

The world: tests/test_a2a_cross_root_v0686_db.py (an A2A payment to a payee on a frame of a partner root; the two ledgers stood in for over HTTP).
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import os

import pytest

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402

from agentvault_registry.services import cross_root_reservations as crr, fx_held_close as held  # noqa: E402
from tests.test_a2a_cross_root_v0686_db import (  # noqa: E402,F401  (world, frame and mk are fixtures)
    CREDIT_LOST, NOTHING_MOVED, _keeper, _letter, _row, _sweep, _token, _units, _unknown, frame, mk, world)


@pytest.fixture(autouse=True)
def _agreeing_store(monkeypatch):
    """This frame's event store agrees with its ledger (as in the administrator's close), and no earlier test's reads are remembered."""
    crr._close_tried.clear()
    state = {"w": None}

    async def _store(key, around):
        w = state["w"]
        return {"answer": "recorded" if w is not None and key in w.own.moves else "none"}
    monkeypatch.setattr(held, "read_store_leg", _store)
    yield state
    crr._close_tried.clear()


async def _old(w, minutes: int = 11) -> None:
    async with w.mk() as db:
        await db.execute(text("UPDATE fx_route_dead_letters SET created_at = created_at - make_interval(mins => :m)"), {"m": minutes})
        await db.commit()


async def _pass(w, _agreeing_store):
    _agreeing_store["w"] = w
    return await crr._close_held_swaps()


async def test_a_held_swap_whose_credit_never_ran_is_read_again_and_the_payer_has_its_units_back(world, _agreeing_store):
    w = world
    _token_, tid = await _unknown(w, carried_out=False)
    assert (await _letter(w)).phase == "swap_unknown" and (await _token(w, tid)).status == "settling"
    assert await _pass(w, _agreeing_store) == {"read": 0, "closed": 0, "handed": 0, "waits": 0}, "it is not ten minutes old: nothing is read"
    await _old(w)
    assert await _pass(w, _agreeing_store) == {"read": 1, "closed": 0, "handed": 1, "waits": 0}
    letter = await _letter(w)
    assert letter.phase == "swap_refundable" and letter.closed_by == "the pass of the ledgers", "the keeper has it, and it says who read it"
    assert letter.close_evidence["outcome"] == "refundable" and len(letter.close_evidence["reads"]) == 2, "the evidence was read twice, as for an administrator"
    assert await _pass(w, _agreeing_store) == {"read": 0, "closed": 0, "handed": 0, "waits": 0}, "and is not read once it is the keeper's"
    assert (await _keeper(w))["refunded"] == 1
    await _sweep(w)
    assert (await _token(w, tid)).status == "failed" and _units(w) == NOTHING_MOVED


def _records(monkeypatch) -> list:
    """The exchange records written from a letter's kept terms: (swap, payer, payee, amount, terms)."""
    from agentvault_registry.routers import teg_integration as ti
    made: list = []
    monkeypatch.setattr(ti, "_emit_fx_settled", lambda *a, **k: made.append(a))
    return made


@pytest.mark.parametrize("by", ["the pass reads the legs", "the other ledger says paid"])
async def test_a_held_swap_whose_credit_moved_is_closed_as_delivered_with_its_record(world, _agreeing_store, monkeypatch, by):
    w, made, told = world, _records(monkeypatch), []

    async def _told(*a):
        told.append(a)
    monkeypatch.setattr(held, "_tell_end", _told)
    _token_, tid = await _unknown(w, carried_out=True)
    rid = (await _row(w, tid)).id
    w.theirs.rows[rid].state = "paid"
    assert (await _letter(w)).close_evidence["terms"]["net"] and made == []
    if by == "the pass reads the legs":
        await _old(w)
        assert await _pass(w, _agreeing_store) == {"read": 1, "closed": 1, "handed": 0, "waits": 0}
    else:
        await crr.ledger_pass(whole=True)      # the letter is young: the pass applies what that ledger says and reads no leg
    letter = await _letter(w)
    assert letter.status == "delivered", "what the letter was held for is known"
    assert {x[0] for x in made} == {letter.route_id} and made[0][4]["net"]      # one swap, under one key in the store
    assert made[0][4]["tell"] and told == [], "the payer of a payment with room there is the reservation's side's to tell"
    await _sweep(w)
    assert (await _token(w, tid)).status == "settled" and _units(w) == CREDIT_LOST


async def test_a_swap_in_flight_stays_held_is_not_read_again_for_ten_minutes_and_is_handed_over_when_it_can_not_run(world, _agreeing_store):
    w = world
    from tests.test_a2a_cross_root_v0686_db import _given, _settle, _verify
    token, tid = await _given(w)
    await _verify(w, token)
    w.theirs.script_path, w.theirs.script = "/api/v1/admin/fx/move", [w.theirs.leave_pending]
    await _settle(w, token)
    rid = (await _row(w, tid)).id
    await _old(w)
    assert await _pass(w, _agreeing_store) == {"read": 1, "closed": 0, "handed": 0, "waits": 1}, "that ledger has the move in flight"
    assert await _pass(w, _agreeing_store) == {"read": 0, "closed": 0, "handed": 0, "waits": 0}, "and is not asked again at once"
    crr._close_tried.clear()                                  # ten minutes later
    import datetime as dt
    w.theirs.rows[rid].since -= dt.timedelta(minutes=3)       # its process stopped: the move can be nobody's any more
    assert await _pass(w, _agreeing_store) == {"read": 1, "closed": 0, "handed": 1, "waits": 0}
    assert (await _keeper(w))["refunded"] == 1
    await _sweep(w)
    assert (await _token(w, tid)).status == "failed" and _units(w) == NOTHING_MOVED


async def test_only_a_swap_into_a_frame_of_a_partner_root_is_read(world, _agreeing_store):
    w = world
    await _unknown(w, carried_out=False)
    await _old(w)
    async with w.mk() as db:
        await db.execute(text("UPDATE fx_route_dead_letters SET cross_root = NULL"))
        await db.commit()
    assert await _pass(w, _agreeing_store) == {"read": 0, "closed": 0, "handed": 0, "waits": 0}
    assert (await _letter(w)).phase == "swap_unknown", "a swap within this root stays for an administrator, as it did"


async def test_a_pass_reads_a_few_held_swaps_and_the_next_pass_the_others(world, _agreeing_store, monkeypatch):
    w = world
    monkeypatch.setattr(crr, "CLOSE_HELD_BATCH", 1)
    for _ in range(2):
        await _unknown(w, carried_out=False)
    await _old(w)
    first = await _pass(w, _agreeing_store)
    assert first["read"] == 1 and first["handed"] == 1
    second = await _pass(w, _agreeing_store)
    assert second["read"] == 1 and second["handed"] == 1, "the other one: the first is no longer a held swap, and nothing starves behind it"
    assert await _pass(w, _agreeing_store) == {"read": 0, "closed": 0, "handed": 0, "waits": 0}


async def test_the_whole_pass_reads_held_swaps_and_the_short_one_after_an_end_does_not(world, monkeypatch):
    w, seen = world, []

    async def _spy():
        seen.append(1)
        return {}
    monkeypatch.setattr(crr, "_close_held_swaps", _spy)
    await crr.ledger_pass(whole=False)
    assert seen == [], "a short pass tells that ledger what was given up and reads no swap"
    await crr.ledger_pass(whole=True)
    assert seen == [1]
