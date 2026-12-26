"""V0686 86-TX on a REAL PostgreSQL: how the payouts promised to payees on a partner root's frame end, with and without their payment
(services/cross_root_reservations), and what the treaty's own steps do with them (services/partner_treaty, the licence cycle, the partners page):

  - once a cycle each partner frame's ledger hears what this frame holds and what it gave up; its answer ends what it paid or closed, and how
    the treaty stands there ends the rest only when that ledger says that it ended, or when the end it named has passed;
  - whatever it cannot tell ends nothing; a row that opened while the list was on its way stays; a swap that paid wins over every other end;
    ledgers that are silent cost the pass its limit once, however many they are; of an answer only the numbers this build knows are kept;
  - neither side of a treaty that winds down severs early while a promise is open in either direction, or a payout's outcome not known; a sever
    gives the room back before it cuts the trust, takes a payment that ledger confirms with that last answer, ends every other promise in its
    own transaction and says to this frame's ledger that the treaty ended;
  - the partners page shows the room of both directions, each in its own unit, and the ledger reads the switches with the partner list;
  - migration 0324 makes what the models name, twice without harm, and its downgrade keeps the payments' columns.

The world is the one of test_a2a_cross_root_v0686_db. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import os
from decimal import Decimal
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import federation_licence as fl, partner_treaty as pt  # noqa: E402
from tests._treaty_ledgers import OWN_BASE, lost_after  # noqa: E402
from tests.test_a2a_cross_root_v0686_db import (  # noqa: E402,F401  (frame, mk and world are fixtures)
    CREDIT_LOST, L, NOTHING_MOVED, PAID_TEN, PAYEE, PAYER, R, _ask, _given, _letter, _now, _row, _rows, _settle, _sweep, _token, _units, _unknown, _verify,
    _write, crr, frame, mk, world, xr)
from tests.test_federation_partner_roots_v0685_db import BFTD, BTD, FTD, GTD, _app, _call, _migration_runner  # noqa: E402

LISTS = "/api/v1/admin/fx/reservations"
P = models.PeerRegistry


async def _said(w):
    """What the partner frame's ledger last said, as this frame keeps it."""
    async with w.mk() as db:
        return await db.get(L, BFTD)


async def _states(w):
    return [(r.state, r.reason) for r in await _rows(w)]


# --- the pass --------------------------------------------------------------------------------------------------------------------------------


async def test_the_pass_names_what_is_held_and_what_was_given_up(world):
    w = world
    (_, kept), (_, gone) = await _given(w), await _given(w, "4")
    async with w.mk() as db:
        await xr.given_up(db, gone)
        await db.commit()
    keep, drop = (await _row(w, kept)).id, (await _row(w, gone)).id
    said = await crr.ledger_pass()
    assert said == {BFTD: {"asked": True, "ok": True, "paid": 0, "closed": 0, "confirmed": 1}}, said
    assert w.theirs.asked_for(LISTS) == [{"close": [drop], "holds": [keep]}] and w.theirs.open_rows() == [keep]
    assert (await _row(w, gone)).told_at is not None and (await _row(w, kept)).state == "open"
    one = await _said(w)
    assert (one.treaty_state, one.treaty_until, one.last_error) == ("active", None, None)
    assert (one.numbers["cap"], one.numbers["reserved"], one.numbers["reserved_by_act"]) == (
        "500", "5.25", {"a2a": {"open": 1, "amount": "5.25"}}), "its numbers, in its unit, without what was given up"
    await crr.ledger_pass()
    assert w.theirs.asked_for(LISTS)[-1] == {"close": [], "holds": [keep]}, "what it confirmed is not sent again"


async def test_the_short_pass_sends_only_what_was_given_up(world):
    """The sweep's, every minute: it never names the whole list, and asks no ledger that has nothing to hear."""
    w = world
    _t, tid = await _given(w)
    assert await crr.ledger_pass(whole=False) == {} and w.theirs.asked_for(LISTS) == []
    async with w.mk() as db:
        await xr.given_up(db, tid)
        await db.commit()
    await crr.ledger_pass(whole=False)
    assert w.theirs.asked_for(LISTS) == [{"close": [(await _row(w, tid)).id], "holds": None}] and w.theirs.open_rows() == []
    # one that ledger did not confirm in ten minutes waits for the whole pass
    _t, old = await _given(w)
    rid = (await _row(w, old)).id
    await _write(w, R, R.id == rid, state="ended", reason="the payment was released", ended_at=_now() - dt.timedelta(seconds=crr.ASKED_SECONDS + 5))
    assert await crr.ledger_pass(whole=False) == {} and w.theirs.open_rows() == [rid]
    await crr.ledger_pass()
    assert w.theirs.open_rows() == [] and (await _row(w, old)).told_at is not None


async def test_nobody_is_asked_while_no_act_is_on_and_nothing_is_held(world, monkeypatch):
    w = world
    monkeypatch.setenv("TREATY_A2A_MODE", "off")
    async with w.mk() as db:   # a frame of this network: between two of them there are no reservations
        db.add(P(owner_developer_id=1, name="Sister Frame", base_url="https://sister.example.org:8443", status="ACTIVE", trust_domain="sister.example.org",
                 admin_contact_email="ops@example.org", discovery_auth_info={}, licence_state="licensed", licence_checked_at=_now()))
        await db.commit()
    assert await crr.ledger_pass() == {} and w.theirs.asked == [] and await _said(w) is None
    monkeypatch.setenv("TREATY_A2A_MODE", "on")
    said = await crr.ledger_pass()
    assert list(said) == [BFTD] and said[BFTD]["ok"] is True
    assert w.theirs.asked_for(LISTS) == [{"close": [], "holds": []}], "switched on, it asks for the numbers"
    assert (await _said(w)).numbers["room"] == "500"


@pytest.mark.parametrize("treaty", [{"state": "unknown", "until": None, "why": "this worker's copy of the lists is old"}, {"state": "", "until": None},
                                    {"state": "over"}, None, "ended"])
async def test_a_ledger_that_cannot_tell_how_the_treaty_stands_ends_nothing(world, treaty):
    w = world
    _t, tid = await _given(w)
    rid = (await _row(w, tid)).id
    w.theirs.script_path = LISTS
    w.theirs.script = [w.theirs.say(200, {"room": w.theirs.room(), "reservations": {rid: {"state": "open"}}, "treaty": treaty})]
    said = await crr.ledger_pass()
    row, one = await _row(w, tid), await _said(w)
    assert said[BFTD]["closed"] == 0 and row.state == "open", said
    assert one.treaty_state is None and one.said_at is not None
    if isinstance(treaty, dict) and treaty.get("why"):
        assert one.treaty_why == treaty["why"], "the partners page shows the reason"
    w.theirs.end_treaty()   # the real end still closes it
    w.theirs.rows[rid].state = "open"
    said = await crr.ledger_pass()
    row = await _row(w, tid)
    assert said[BFTD]["closed"] == 1 and row.state == "ended" and row.reason.startswith(f"the treaty has ended on {BFTD}: "), row.reason
    assert row.told_at is not None and (await _said(w)).treaty_state == "ended"


async def test_a_ledger_that_cannot_tell_ends_a_row_whose_named_end_has_passed(world):
    w = world
    _t, tid = await _given(w)
    rid = (await _row(w, tid)).id
    await _write(w, R, R.id == rid, treaty_until=_now() - dt.timedelta(seconds=1))
    w.theirs.script_path = LISTS
    w.theirs.script = [w.theirs.say(200, {"room": w.theirs.room(), "reservations": {rid: {"state": "open"}}, "treaty": {"state": "unknown"}})]
    said = await crr.ledger_pass()
    row = await _row(w, tid)
    assert said[BFTD]["closed"] == 1 and (row.state, row.reason) == ("ended", f"the end of the treaty that {BFTD} named has passed")


async def test_a_row_that_ended_while_the_list_was_on_its_way_is_named_by_the_next(world, monkeypatch):
    """It was asked for when the list was written, and that ledger knew nothing of it yet: its ask may still arrive there."""
    from agentvault_registry.routers import teg_integration as ti
    w = world
    _t, tid = await _given(w)
    rid = (await _row(w, tid)).id
    await _write(w, R, R.id == rid, state="asked")
    kept = w.theirs.rows.pop(rid)
    real = ti._partner_teg_post

    async def _ends_meanwhile(base, path, body, **kw):
        out = await real(base, path, body, **kw)
        assert await crr.end(rid, "the ledger gave no answer in time")
        return out
    monkeypatch.setattr(ti, "_partner_teg_post", _ends_meanwhile)
    await crr.ledger_pass()
    assert (await _row(w, tid)).told_at is None, "that ledger said nothing about its end"
    monkeypatch.setattr(ti, "_partner_teg_post", real)
    w.theirs.rows[rid] = kept   # the ask arrived after all
    await crr.ledger_pass(whole=False)
    assert w.theirs.asked_for(LISTS)[-1]["close"] == [rid] and w.theirs.open_rows() == [] and (await _row(w, tid)).told_at is not None


async def test_a_row_that_opened_while_the_list_was_on_its_way_stays_open(world, monkeypatch):
    """Asked when the list was written, open when the answer arrives: that ledger may not have known it yet."""
    from agentvault_registry.routers import teg_integration as ti
    w = world
    (_, held), (_, late) = await _given(w), await _given(w, "4")
    late_id = (await _row(w, late)).id
    await _write(w, R, R.id == late_id, state="asked")
    real = ti._partner_teg_post

    async def _opens_meanwhile(base, path, body, **kw):
        out = await real(base, path, body, **kw)
        await _write(w, R, R.id == late_id, state="open")
        return out
    monkeypatch.setattr(ti, "_partner_teg_post", _opens_meanwhile)
    w.theirs.rows.clear()   # that ledger knows neither
    await crr.ledger_pass()
    assert (await _row(w, late)).state == "open", "placed and committed while the list was read there"
    row = await _row(w, held)
    assert (row.state, row.reason) == ("ended", f"closed by the ledger of {BFTD}: it keeps none under this id")
    monkeypatch.setattr(ti, "_partner_teg_post", real)
    await crr.ledger_pass()
    assert (await _row(w, late)).state == "ended", "open at the read and still unknown there: it has no room"


async def test_a_row_nobody_committed_is_given_back_after_ten_minutes(world):
    w = world
    (_, young), (_, old) = await _given(w), await _given(w, "4")
    for tid in (young, old):
        await _write(w, R, R.reference == tid, state="asked")
    await _write(w, R, R.reference == old, created_at=_now() - dt.timedelta(seconds=crr.ASKED_SECONDS + 5))
    await crr.ledger_pass()
    (sent,) = w.theirs.asked_for(LISTS)
    assert sent == {"close": [(await _row(w, old)).id], "holds": [(await _row(w, young)).id]}, "one younger is named as held"
    row = await _row(w, old)
    assert (row.state, row.reason, row.told_at is not None) == ("ended", "its act was never committed", True)
    assert (await _row(w, young)).state == "asked"


async def test_a_swap_is_taken_off_the_row_it_is_on_and_no_other_is(world):
    w = world
    _t, tid = await _given(w)
    rid = (await _row(w, tid)).id
    await _write(w, R, R.id == rid, swap_id="swap-2", swap_at=_now())
    assert await crr.free(rid, "swap-1", "it moved nothing") is False
    row = await _row(w, tid)
    assert (row.swap_id, row.last_refusal) == ("swap-2", None), "the one that runs now stays"
    assert await crr.free(rid, "swap-2", "it moved nothing (no funds moved)") is True
    row = await _row(w, tid)
    assert (row.swap_id, row.swap_at, row.last_refusal, row.state) == (None, None, "it moved nothing", "open")


async def test_a_row_whose_act_commits_in_that_moment_keeps_its_room(world, monkeypatch):
    """Read as never committed and opened before it was given back: it stays, and that ledger hears that it is held."""
    w = world
    _t, tid = await _given(w)
    rid = (await _row(w, tid)).id
    await _write(w, R, R.id == rid, state="asked", created_at=_now() - dt.timedelta(seconds=crr.ASKED_SECONDS + 5))
    real = crr.end

    async def _opens_first(one, reason, **kw):
        await _write(w, R, R.id == one, state="open")
        return await real(one, reason, **kw)
    monkeypatch.setattr(crr, "end", _opens_first)
    await crr.ledger_pass()
    assert (await _row(w, tid)).state == "open" and w.theirs.open_rows() == [rid]
    assert w.theirs.asked_for(LISTS) == [{"close": [], "holds": [rid]}]


async def test_a_wind_down_that_names_its_end_and_then_gives_no_answer_ends_when_that_end_has_passed(world):
    w = world
    _t, tid = await _given(w)
    until = (_now() + dt.timedelta(hours=2)).replace(microsecond=0)
    w.theirs.wind_down(until)
    await crr.ledger_pass()
    assert (await _row(w, tid)).treaty_until == until and (await _said(w)).treaty_until == until
    w.theirs.wind_down(None)   # right after a withdrawal a worker there may answer without it
    await crr.ledger_pass()
    assert (await _row(w, tid)).treaty_until == until and (await _said(w)).treaty_until == until, "the end named last stays known"
    silent = httpx.ReadTimeout("no answer")
    w.theirs.script_path, w.theirs.script = LISTS, [silent]
    said = await crr.ledger_pass()
    assert said[BFTD] == {"asked": True, "ok": False, "error": "no answer (ReadTimeout)", "closed": 0}, said
    assert (await _row(w, tid)).state == "open" and (await _said(w)).last_error == "no answer (ReadTimeout)"
    await _write(w, R, R.reference == tid, treaty_until=_now() - dt.timedelta(seconds=1))
    w.theirs.script = [w.theirs.say(403, {"message": "fx/reservations: not a peer of this TEG"})]   # after its sever it answers nobody
    said = await crr.ledger_pass()
    row = await _row(w, tid)
    assert said[BFTD]["closed"] == 1 and (row.state, row.reason) == ("ended", f"the end of the treaty that {BFTD} named has passed")


async def test_without_an_answer_and_without_a_named_end_a_row_stays(world):
    w = world
    _t, tid = await _given(w)
    w.theirs.silent = httpx.ConnectError("refused")
    for _ in range(3):
        assert (await crr.ledger_pass())[BFTD]["closed"] == 0
    assert (await _row(w, tid)).state == "open"
    one = await _said(w)
    assert one.tried_at is not None and one.last_error == "no answer (ConnectError)" and one.said_at is not None, "the page names both times"
    w.theirs.silent, w.theirs.script_path = None, LISTS
    w.theirs.script = [w.theirs.say(503, {"message": "the ledger is starting", "reservations": {(await _row(w, tid)).id: {"state": "unknown"}}})]
    assert (await crr.ledger_pass())[BFTD]["error"] == "HTTP 503: the ledger is starting"
    assert (await _row(w, tid)).state == "open", "an error is no answer, whatever it carries"
    before = await _said(w)
    for body in ({"room": {"room": "7"}}, {"room": {"room": "7"}, "reservations": ["all of them"]}, ["no object"]):   # and one that says nothing of them is none
        w.theirs.script = [w.theirs.say(200, body)]
        said = (await crr.ledger_pass())[BFTD]
        assert (said["ok"], said["error"][:9]) == (False, "HTTP 200:"), said
    after = await _said(w)
    assert (after.said_at, after.numbers) == (before.said_at, before.numbers) and (await _row(w, tid)).state == "open"


async def test_a_treaty_that_reads_active_again_forgets_the_end_it_had_named(world):
    w = world
    _t, tid = await _given(w)
    w.theirs.wind_down(_now() + dt.timedelta(hours=2))
    await crr.ledger_pass()
    w.theirs.treaty, w.theirs.until, w.theirs.why = "active", None, None
    await crr.ledger_pass()
    assert (await _row(w, tid)).treaty_until is None and (await _said(w)).treaty_until is None and (await _said(w)).treaty_state == "active"


async def test_a_frame_that_is_not_active_here_is_not_asked(world):
    w = world
    _t, tid = await _given(w)
    await _write(w, P, P.trust_domain == BFTD, status="INACTIVE")
    said = await crr.ledger_pass()
    assert said == {BFTD: {"asked": False, "ok": False, "error": "not dialled: no ACTIVE partner row", "closed": 0}}, said
    assert w.theirs.asked_for(LISTS) == [] and (await _row(w, tid)).state == "open"


async def test_a_failure_with_one_frame_does_not_cost_the_others(world, monkeypatch):
    w = world
    await _given(w)
    real = crr._tell

    async def _tell(one, *, whole):
        if one == "a-frame.example.net":
            raise RuntimeError("boom")
        return await real(one, whole=whole)

    async def _both(db):
        return ["a-frame.example.net", BFTD]
    monkeypatch.setattr(crr, "_tell", _tell)
    monkeypatch.setattr(crr, "_dialable", _both)
    said = await crr.ledger_pass()
    assert said["a-frame.example.net"] == {"error": "RuntimeError"} and said[BFTD]["ok"] is True


async def test_ledgers_that_are_silent_are_asked_side_by_side_and_cost_the_pass_one_limit(world, monkeypatch):
    w = world
    await _given(w)
    real, silent, waiting, most = crr._tell, [f"{one}-frame.example.net" for one in "abcxyz"], set(), [0]

    async def _tell(one, *, whole):
        if one not in silent:
            return await real(one, whole=whole)
        waiting.add(one)
        most[0] = max(most[0], len(waiting))
        try:
            await asyncio.sleep(600)
        finally:
            waiting.discard(one)

    async def _all(db):
        return [BFTD, *silent]
    monkeypatch.setattr(crr, "_tell", _tell)
    monkeypatch.setattr(crr, "_dialable", _all)
    monkeypatch.setattr(crr, "PASS_SECONDS", 2.0)
    said = await asyncio.wait_for(crr.ledger_pass(), 60)
    assert most[0] == len(silent), "each has the whole limit, and the pass waits for it once"
    assert said[BFTD]["ok"] is True and {one: said[one]["error"] for one in silent} == {one: "no answer in 2 seconds" for one in silent}, said
    async with w.mk() as db:
        assert (await db.get(L, silent[0])).last_error == "no answer in 2 seconds", "and the partners page says so"


async def test_of_an_answer_only_the_numbers_this_build_knows_are_kept(world, monkeypatch):
    w = world
    _t, tid = await _given(w)
    (rid,), treaty = w.theirs.open_rows(), {"state": "active", "until": None, "why": None}

    def _answers(room):
        w.theirs.script_path, w.theirs.script = LISTS, [w.theirs.say(200, {"room": room, "reservations": {rid: {"state": "open"}}, "treaty": treaty})]
    _answers({**w.theirs.room(), "currency": "another", "note": "x" * 50_000, "moved": "1e9", "work_moved": 12, "reserved": "9" * 31, "reserved_by_act": {
        "a2a": {"open": 1, "amount": "5.25", "note": "x"}, "guild": {"open": "many", "amount": "1"}, "contracts": "none",
        "audit_grants": {"open": 2, "amount": "-1"}, "another": {"open": 3, "amount": "3"}}})
    assert (await crr.ledger_pass())[BFTD]["ok"] is True
    kept = {"window_hours": 24, "cap": "500", "moved": None, "work_moved": None, "reserved": None, "room": "494.75",
            "reserved_by_act": {"a2a": {"open": 1, "amount": "5.25"}, "audit_grants": {"open": 2, "amount": None}}}
    assert (await _said(w)).numbers == kept
    assert (await _page(w, monkeypatch))[BFTD]["outbound"]["numbers"] == {"currency": "BCU", **kept}, "the unit is the one this frame knows"
    for room, numbers in (({"window_hours": True, "reserved_by_act": []}, {**dict.fromkeys(kept), "reserved_by_act": {}}), ("none", None), (None, None)):
        _answers(room)
        assert (await crr.ledger_pass())[BFTD]["ok"] is True and (await _said(w)).numbers == numbers


async def test_a_list_that_would_be_cut_is_not_sent_as_the_whole_one(world, monkeypatch):
    """A cut list would close what it leaves out."""
    w = world
    await _given(w), await _given(w, "4")
    monkeypatch.setattr(crr, "MAX_IDS", 1)
    assert (await crr.ledger_pass())[BFTD] == {"asked": False} and len(w.theirs.open_rows()) == 2
    assert {s for s, _why in await _states(w)} == {"open"}


async def test_what_that_ledger_closed_ends_with_its_reason_in_one_line(world):
    w = world
    _t, tid = await _given(w)
    rid = (await _row(w, tid)).id
    w.theirs.rows[rid].state, w.theirs.rows[rid].reason = "closed", "an administrator\nended it \x07 " + "x" * 600
    await crr.ledger_pass()
    row = await _row(w, tid)
    assert row.state == "ended" and row.reason.startswith(f"closed by the ledger of {BFTD}: an administrator ended it xxx")
    assert len(row.reason) <= 400 and row.reason.isprintable()


# --- what became of a swap wins ----------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("ended_by", ["the sever", "that ledger"])
async def test_a_payment_made_while_its_reservation_ended_reads_paid(world, ended_by):
    """The treaty ends between the two legs' answer and the row's last write: the row reads paid, names the transaction, and the token settles."""
    from agentvault_registry.routers import teg_integration as ti
    w = world
    token, tid = await _given(w)
    await _verify(w, token)
    real = ti._fx_cross_currency_swap

    async def _swap(*a, **kw):
        out = await real(*a, **kw)
        if ended_by == "the sever":
            await crr.end_frames([BFTD], "the treaty with it is severed", told=True)
        else:
            (row,) = await _rows(w)
            w.theirs.rows[row.id].state, w.theirs.rows[row.id].reason = "closed", "the treaty has ended"
            await crr.ledger_pass()
        assert (await _row(w, tid)).state == "ended" and (await _row(w, tid)).reason != "paid"
        return out
    ti_swap = ti._fx_cross_currency_swap
    ti._fx_cross_currency_swap = _swap
    try:
        await _settle(w, token)
    finally:
        ti._fx_cross_currency_swap = ti_swap
    row = await _row(w, tid)
    (lock,) = w.own.moved("fx_swap_lock")
    assert (row.state, row.reason, row.transaction_id) == ("ended", "paid", lock["transaction_id"])
    assert (await _token(w, tid)).status == "settled" and _units(w) == PAID_TEN


async def test_a_payment_written_down_while_the_list_was_on_its_way_stays_as_it_was_written(world, monkeypatch):
    """Its settlement ended the row between the list and the answer, and the answer says the same."""
    from agentvault_registry.routers import teg_integration as ti
    w = world
    _t, tid = await _given(w)
    rid, paid_at = (await _row(w, tid)).id, _now() - dt.timedelta(seconds=30)
    await _write(w, R, R.id == rid, swap_id="swap-1", swap_at=paid_at)
    w.theirs.rows[rid].state = "paid"
    real = ti._partner_teg_post

    async def _paid_meanwhile(base, path, body, **kw):
        out = await real(base, path, body, **kw)
        assert await crr.end(rid, crr.PAID, told=True, transaction_id="tx-1")
        await _write(w, R, R.id == rid, ended_at=paid_at)
        return out
    monkeypatch.setattr(ti, "_partner_teg_post", _paid_meanwhile)
    said = (await crr.ledger_pass())[BFTD]
    row = await _row(w, tid)
    assert (said["paid"], said["closed"], said["confirmed"]) == (0, 0, 0), said
    assert (row.reason, row.ended_at, row.transaction_id, row.swap_id) == ("paid", paid_at, "tx-1", "swap-1")


async def test_a_row_that_ended_while_its_swap_ran_is_asked_about_once_more(world):
    """The treaty ends there while the credit is in flight and its answer is lost: the next list asks what became of it, and paid settles it."""
    w = world
    token, tid = await _given(w)
    await _verify(w, token)
    rid = (await _row(w, tid)).id
    silent = httpx.ReadTimeout("no answer")
    w.theirs.script_path, w.theirs.script = "/api/v1/admin/fx/move", [lost_after(w.theirs), silent, silent]
    await _settle(w, token)
    w.theirs.end_treaty()
    w.theirs.rows[rid].state = "taken"
    await crr.ledger_pass()
    row = await _row(w, tid)
    assert row.state == "ended" and row.reason.startswith("the treaty has ended on ") and row.told_at is None
    assert (await _token(w, tid)).status == "settling"
    await crr.ledger_pass(whole=False)
    assert (await _row(w, tid)).told_at is None, "still in flight: it is asked again"
    w.theirs.rows[rid].state = "paid"
    await _sweep(w), await _sweep(w)
    row = await _row(w, tid)
    assert (row.state, row.reason, row.told_at is not None) == ("ended", "paid", True) and (await _token(w, tid)).status == "settled"
    assert w.theirs.asked_for(LISTS)[-1] == {"close": [rid], "holds": None} and _units(w) == CREDIT_LOST
    asked = len(w.theirs.asked)
    await _sweep(w)
    assert len(w.theirs.asked) == asked, "and then no more"


async def test_a_row_that_ledger_closed_under_a_payout_is_asked_about_once_more(world):
    """It may have closed the row while the payout was on its way there: the next list names it again, and paid wins."""
    w = world
    token, tid = await _given(w)
    await _verify(w, token)
    rid = (await _row(w, tid)).id
    silent = httpx.ReadTimeout("no answer")
    w.theirs.script_path, w.theirs.script = "/api/v1/admin/fx/move", [lost_after(w.theirs), silent, silent]
    await _settle(w, token)
    w.theirs.rows[rid].state, w.theirs.rows[rid].reason = "closed", "an administrator ended it"
    await crr.ledger_pass()
    row = await _row(w, tid)
    assert (row.state, row.reason, row.told_at) == ("ended", f"closed by the ledger of {BFTD}: an administrator ended it", None)
    w.theirs.rows[rid].state = "paid"
    await crr.ledger_pass(whole=False)
    row = await _row(w, tid)
    assert w.theirs.asked_for(LISTS)[-1] == {"close": [rid], "holds": None}
    assert (row.state, row.reason, row.told_at is not None) == ("ended", "paid", True)


async def test_what_was_given_up_is_not_asked_of_a_frame_that_cannot_be_dialled(world):
    w = world
    _t, tid = await _given(w)
    async with w.mk() as db:
        await xr.given_up(db, tid)
        await db.commit()
    await _write(w, P, P.trust_domain == BFTD, status="INACTIVE")
    assert await crr.ledger_pass() == {} == await crr.ledger_pass(whole=False) and w.theirs.asked_for(LISTS) == []


async def test_that_ledgers_paid_counts_only_for_a_swap_this_frame_ran(world, caplog):
    """A move under a reservation this frame never ran a swap for is not this payment: the row ends as closed, loudly, and settles nothing."""
    w = world
    token, tid = await _given(w)
    rid = (await _row(w, tid)).id
    w.theirs.rows[rid].state, w.theirs.rows[rid].key = "paid", "somebody-elses-move"
    await crr.ledger_pass()
    row = await _row(w, tid)
    assert row.state == "ended" and row.reason != "paid" and "none was made from here" in row.reason
    assert any("no payout of it ran here" in r.getMessage() for r in caplog.records)
    await _sweep(w)
    assert (await _token(w, tid)).status == "authorized" and (await _verify(w, token))["valid"] is False


async def test_that_ledgers_paid_of_a_reservation_that_was_given_up_is_heard_once_and_changes_nothing(world, caplog):
    w = world
    _t, tid = await _given(w)
    rid = (await _row(w, tid)).id
    async with w.mk() as db:
        await xr.given_up(db, tid)
        await db.commit()
    w.theirs.rows[rid].state, w.theirs.rows[rid].key = "paid", "somebody-elses-move"
    for _ in range(2):
        await crr.ledger_pass()
    row = await _row(w, tid)
    assert (row.state, row.reason, row.told_at is not None) == ("ended", "the payment was released", True)
    assert len([r for r in caplog.records if "no payout of it was made here" in r.getMessage()]) == 1


@pytest.mark.parametrize("meanwhile", ["its units came back", "it was paid"])
async def test_a_swap_that_ends_in_that_moment_gets_no_letter(world, monkeypatch, meanwhile):
    """The pass had found it without a word for longer than any swap runs; its own end comes before the letter is written."""
    from agentvault_registry.routers import teg_integration as ti
    w = world
    _t, tid = await _given(w)
    rid = (await _row(w, tid)).id
    await _write(w, R, R.id == rid, swap_id="swap-1", swap_at=_now() - dt.timedelta(minutes=16))
    real = ti._rows_of_trust_domain

    async def _ends_first(db, td):
        if meanwhile == "it was paid":
            await crr.end(rid, crr.PAID, told=True)
        else:
            await crr.free(rid, "swap-1", "the account takes nothing now")
        return await real(db, td)
    monkeypatch.setattr(ti, "_rows_of_trust_domain", _ends_first)
    await crr.ledger_pass(whole=False)
    row = await _row(w, tid)
    assert (row.reason, row.swap_id) == (("paid", "swap-1") if meanwhile == "it was paid" else (None, None))
    async with w.mk() as db:
        assert (await db.execute(text("SELECT count(*) FROM fx_route_dead_letters"))).scalar() == 0


async def test_the_rows_that_were_paid_do_not_stand_before_a_stopped_swap(world, monkeypatch):
    """A pass looks at so many rows; the ones that were paid, every payment ever made, are not among them."""
    w = world
    (_, paid), (_, stopped) = await _given(w), await _given(w)
    for tid, swap, minutes, more in ((paid, "swap-1", 60, {"state": "ended", "reason": "paid", "told_at": _now()}), (stopped, "swap-2", 20, {})):
        await _write(w, R, R.reference == tid, swap_id=swap, swap_at=_now() - dt.timedelta(minutes=minutes), **more)
    monkeypatch.setattr(crr, "PAGE_ROWS", 1)
    await crr.ledger_pass(whole=False)
    assert (await _letter(w)).route_id == "swap-2"


async def test_when_a_settlement_began_is_kept_until_its_swap_begins(world):
    w = world
    _t, tid = await _given(w)
    rid, began = (await _row(w, tid)).id, _now() - dt.timedelta(minutes=5)
    await crr.settling(rid)
    assert (await _row(w, tid)).swap_at > _now() - dt.timedelta(seconds=30)
    await _write(w, R, R.id == rid, swap_id="swap-1", swap_at=began)
    await crr.settling(rid)
    assert (await _row(w, tid)).swap_at == began, "the time its letter is written by"


async def test_a_swap_writes_its_own_start_over_that_of_the_settlement(world, monkeypatch):
    """The quarter of an hour until its letter counts from its first leg, however long the price took."""
    w, real, long_ago = world, crr.settling, _now() - dt.timedelta(minutes=5)

    async def _settling(rid):
        await real(rid)
        await _write(w, R, R.id == rid, swap_at=long_ago)
    monkeypatch.setattr(crr, "settling", _settling)
    _t, tid = await _unknown(w, carried_out=False)
    row = await _row(w, tid)
    assert row.swap_id and row.swap_at > _now() - dt.timedelta(minutes=2)


async def test_a_payment_that_reads_paid_here_is_confirmed_once(world, caplog):
    """Its settlement could not put the row away, so that ledger has not been told: the next list names it, and its `paid` is no news."""
    w = world
    _t, tid = await _given(w)
    rid = (await _row(w, tid)).id
    await _write(w, R, R.id == rid, state="ended", reason="paid", swap_id="swap-1", swap_at=_now(), ended_at=_now())
    w.theirs.rows[rid].state, w.theirs.rows[rid].key = "paid", "its-credit"
    for _ in range(2):
        await crr.ledger_pass(whole=False)
    row = await _row(w, tid)
    assert (row.reason, row.told_at is not None) == ("paid", True) and w.theirs.asked_for(LISTS) == [{"close": [rid], "holds": None}]
    assert [r for r in caplog.records if r.levelname == "ERROR"] == []


async def test_the_transaction_is_named_over_a_paid_that_came_from_the_list(world):
    w = world
    _t, tid = await _given(w)
    rid = (await _row(w, tid)).id
    await _write(w, R, R.id == rid, state="ended", reason="paid", swap_id="sw-1")
    assert await crr.end(rid, "paid", transaction_id="tx-of-the-first-leg") is True
    assert (await _row(w, tid)).transaction_id == "tx-of-the-first-leg"
    assert await crr.end(rid, "paid", transaction_id="another") is False and await crr.end(rid, "the payment is expired") is False
    assert ((await _row(w, tid)).reason, (await _row(w, tid)).transaction_id) == ("paid", "tx-of-the-first-leg")


@pytest.mark.parametrize("ended", ["refused", "paid"])
async def test_a_swap_that_ends_after_its_letter_was_written_ends_the_letter_too(world, monkeypatch, ended):
    """Its process stood still for longer than any swap runs, and then went on. An open letter holds off the treaty's early end."""
    from agentvault_registry.routers import teg_integration as ti
    w, real, before = world, ti._fx_cross_currency_swap, []
    token, tid = await _given(w)
    await _verify(w, token)
    if ended == "refused":
        w.theirs.cap = Decimal("4")

    async def _open_letters():
        async with w.mk() as db:
            return len(await pt.open_dead_letters(db, BTD))

    async def _late(*a, starting, **kw):
        async def _stands_still():
            await starting()
            await _write(w, R, R.reference == tid, swap_at=_now() - dt.timedelta(seconds=crr.SWAP_SECONDS + 1))
            await crr.ledger_pass(whole=False)
            before.append(((await _letter(w)).status, await _open_letters()))
        return await real(*a, starting=_stands_still, **kw)
    monkeypatch.setattr(ti, "_fx_cross_currency_swap", _late)
    await _settle(w, token)
    monkeypatch.setattr(ti, "_fx_cross_currency_swap", real)
    await _sweep(w)
    letter, row, auth = await _letter(w), await _row(w, tid), await _token(w, tid)
    assert before == [("pending", 1)] and letter.resolved_at is not None and await _open_letters() == 0
    if ended == "paid":
        assert (letter.status, row.reason, auth.status) == ("delivered", "paid", "settled") and _units(w) == PAID_TEN
        return
    assert (letter.status, letter.closed_by, letter.closed_at is not None) == ("closed", "the swap itself", True)
    assert letter.closed_reason and letter.closed_reason in row.last_refusal and "fx/move" in letter.closed_reason
    assert (row.state, row.swap_id, row.swap_at, auth.status) == ("open", None, None, "consumed") and _units(w) == NOTHING_MOVED
    w.theirs.cap = Decimal("500")
    await _settle(w, token)
    assert (await _token(w, tid)).status == "settled" and _units(w) == PAID_TEN, "it is made when there is room again"


# --- the treaty's own steps ----------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def steps(world, monkeypatch):
    """The sever's outside, in the order it happens: what their ledger is asked, the SPIRE entries deleted, the events."""
    from agentvault_registry.routers import frame_invitations as fi
    w, order = world, []
    real = w.theirs.answer

    def _answer(method, path, body):
        order.append(("their ledger", path, body))
        return real(method, path, body)

    async def _revoke(manager, td):
        order.append(("spire", td))
        ok = SimpleNamespace(ok=True, message="ok")
        return ok, ok

    async def _emitted(rows, ptd, sentence, spire, now):
        return None
    w.theirs.answer = _answer
    monkeypatch.setattr(fi, "revoke_spire_federation", _revoke)
    monkeypatch.setattr(pt, "_emit_severed", _emitted)
    monkeypatch.setattr("agentvault_registry.services.frame_trust_manager.get_frame_trust_manager", lambda: object())
    return order


async def _step(w, **kw):
    import time
    async with w.mk() as db:
        out = await pt.treaty_step(db, partners=await fl.partner_roots(db, root=w.f.root, now_ts=int(time.time())), **kw)
        await db.commit()
    return out


async def _withdraw(w, **kw):
    async with w.mk() as db:
        row = await fl.withdraw_partner(db, trust_domain=BTD, by=1, **kw)
        await db.commit()
    return row


def _settled_in(seconds):
    return _now() + dt.timedelta(seconds=pt.settle_seconds() + seconds)


async def test_a_sever_gives_the_room_back_before_it_cuts_the_trust_and_ends_every_promise(world, steps):
    w = world
    (token, tid), (_, gone) = await _given(w), await _given(w, "4")
    async with w.mk() as db:
        await xr.given_up(db, gone)   # given up and not told yet
        await db.commit()
    held, owed = (await _row(w, tid)).id, (await _row(w, gone)).id
    steps.clear()
    await _withdraw(w, reason="at once", emergency=True)
    out = await _step(w)
    assert out[BTD]["to"] == fl.TREATY_SEVERED, out
    assert steps[0] == ("their ledger", LISTS, {"close": [held, owed], "holds": None}), steps
    assert [s[0] for s in steps] == ["their ledger"] + ["spire"] * (len(steps) - 1) and len(steps) >= 2
    assert w.theirs.open_rows() == []
    row = await _row(w, tid)
    assert (row.state, row.reason) == ("ended", f"the treaty with {BTD} is severed") and row.told_at is not None
    async with w.mk() as db:
        report = (await fl.newest_opt_ins(db))[BTD].sever_report
    assert (report["reservations_ended"], report["reservations_given_back"]) == (1, {BFTD: "HTTP 200"}), report
    said = await _verify(w, token)
    assert said["valid"] is False and f"the treaty with {BTD} is severed" in said["error"] and said["status"] == "authorized"


@pytest.mark.parametrize("trouble", ["", "the database is away", "a refusal"])
async def test_the_last_answer_before_a_sever_settles_what_that_ledger_paid(world, steps, monkeypatch, trouble):
    """The credit was made and its answer lost. After the sever that ledger cannot be asked any more."""
    w = world
    (token, tid), (_, other) = await _unknown(w, carried_out=True), await _given(w, "4")
    rid, held = (await _row(w, tid)).id, (await _row(w, other)).id
    real = crr._rows_say

    async def _away(*a, **k):
        raise OSError("no database")
    monkeypatch.setattr(crr, "_rows_say", _away if trouble == "the database is away" else real)
    if trouble == "a refusal":   # what it says of the rows beside a refusal is no answer to the list
        w.theirs.script_path, w.theirs.script = LISTS, [w.theirs.say(503, {"message": "busy", "reservations": {
            rid: {"state": "paid", "reason": None, "move": w.theirs.rows[rid].key}}})]
    steps.clear()
    await _withdraw(w, reason="at once", emergency=True)
    assert (await _step(w))[BTD]["to"] == fl.TREATY_SEVERED
    ((_who, path, body),) = [s for s in steps if s[0] == "their ledger"]
    assert (path, sorted(body["close"]), body["holds"]) == (LISTS, sorted((rid, held)), None), "asked once"
    row, ended = await _row(w, tid), f"the treaty with {BTD} is severed"
    assert (row.state, row.reason) == ("ended", ended if trouble else "paid") and (await _row(w, other)).reason == ended
    async with w.mk() as db:
        report = (await fl.newest_opt_ins(db))[BTD].sever_report
    assert (report["reservations_ended"], report["reservations_given_back"]) == (
        2 if trouble else 1, {BFTD: "HTTP 503" if trouble == "a refusal" else "HTTP 200"}), report
    await _sweep(w)
    letter = await _letter(w)
    assert ((await _token(w, tid)).status, letter.status) == (("settling", "pending") if trouble else ("settled", "delivered"))
    assert _units(w) == CREDIT_LOST


@pytest.mark.parametrize("trouble", ["no answer", "never ends", "unreadable"])
async def test_a_ledger_that_is_not_reached_costs_the_sever_nothing(world, steps, monkeypatch, trouble):
    from agentvault_registry.routers import teg_integration as ti
    w = world
    _t, tid = await _given(w)
    if trouble == "no answer":
        w.theirs.silent = httpx.ConnectError("refused")
    elif trouble == "never ends":
        async def _hangs(*a, **k):
            await asyncio.sleep(3600)
        monkeypatch.setattr(ti, "_partner_teg_post", _hangs)
        real = crr.give_back_before_sever
        monkeypatch.setattr(crr, "give_back_before_sever", lambda db, frames: real(db, frames, timeout=0.2))
    else:
        async def _boom(*a, **k):
            raise RuntimeError("the rows could not be read")
        monkeypatch.setattr(crr, "_held", _boom)
    await _withdraw(w, emergency=True)
    out = await asyncio.wait_for(_step(w), 20)
    assert out[BTD]["to"] == fl.TREATY_SEVERED and out[BTD]["spire_left"] == [], out
    assert (await _row(w, tid)).state == "ended" and ("spire", BFTD) in steps
    async with w.mk() as db:
        report = (await fl.newest_opt_ins(db))[BTD].sever_report
    assert report["reservations_ended"] == 1
    assert report["reservations_given_back"] == {"no answer": {BFTD: "no answer (ConnectError)"}, "never ends": {BFTD: "no answer (TimeoutError)"},
                                                 "unreadable": {}}[trouble]


async def test_a_sever_with_nothing_held_asks_nobody_and_its_report_says_nothing_of_it(world, steps):
    w = world
    await _withdraw(w, emergency=True)
    out = await _step(w)
    assert out[BTD]["to"] == fl.TREATY_SEVERED and [s for s in steps if s[0] == "their ledger"] == []
    async with w.mk() as db:
        report = (await fl.newest_opt_ins(db))[BTD].sever_report
    assert not [k for k in report if "reservation" in k], report


async def test_a_promise_made_in_the_moment_of_the_sever_ends_at_the_next_step(world, steps):
    w = world
    _t, tid = await _given(w)
    await _withdraw(w, emergency=True)
    await _step(w)
    await _write(w, R, R.reference == tid, state="open", reason=None, ended_at=None, told_at=None)   # committed as the sever committed
    out = await _step(w)
    assert out[BTD]["reservations_ended"] == 1, out
    assert ((await _row(w, tid)).state, (await _row(w, tid)).reason) == ("ended", f"the treaty with {BTD} is severed")
    assert BTD not in await _step(w), "then no more"


async def test_a_winding_treaty_does_not_sever_early_while_a_promise_is_open_in_either_direction(world, steps):
    w = world
    _t, tid = await _given(w)
    await _withdraw(w)
    out = await _step(w, now=_settled_in(60))
    assert out[BTD] == {"state": fl.TREATY_DRAINING, "open_dead_letters": 0, "open_items": {"a2a": 1}}, out
    async with w.mk() as db:
        await xr.given_up(db, tid)
        await db.commit()
    await _write(w, R, R.reference == tid, swap_id="swap-1", swap_at=_now())
    out = await _step(w, now=_settled_in(60))
    assert out[BTD]["open_items"] == {"a2a": 1}, "ended, and what became of the payout under it is not known"
    await _write(w, R, R.reference == tid, reason="paid")
    one = {"reservation_id": "crr_theirs", "act": "a2a", "payee_did": PAYER, "amount": "3", "placed_at": _now().isoformat()}
    w.own.peers = [{"trust_domain": BFTD.upper(), "cap": "100", "used": "0", "open": [one, *[{**one, "act": "guild"}] * 2, {**one, "act": "contracts"}]},
                   {"trust_domain": "another.example.com", "cap": "100", "used": "0", "open": [one]}]
    out = await _step(w, now=_settled_in(60))
    assert out[BTD]["open_items"] == {"a2a": 1, "guild": 2, "contracts": 1}, "what that frame holds here counts, by act and of this root only"
    w.own.peers = [{"trust_domain": BFTD, "cap": "100", "used": "0", "open": None, "error": "the table could not be read"}]
    out = await _step(w, now=_settled_in(60))
    assert out[BTD]["open_items"] == {"a2a": None, "guild": None, "contracts": None} and out[BTD]["state"] == fl.TREATY_DRAINING, "an unread count never ends it early"
    w.own.peers = [{"trust_domain": BFTD, "cap": "100", "used": "0"}]   # a ledger that keeps no reservations yet
    out = await _step(w, now=_settled_in(60))
    assert out[BTD]["to"] == fl.TREATY_SEVERED and "no open act item" in out[BTD]["why"], out


async def test_an_own_ledger_that_cannot_be_read_holds_the_early_sever_off_and_the_sunset_severs(world, steps):
    w = world
    _t, tid = await _given(w)
    await _withdraw(w)
    w.own.script_path, w.own.script = "/api/v1/admin/fx/peers", [w.own.say(503, {"message": "busy"}) for _ in range(12)]
    assert (await _step(w, now=_settled_in(60)))[BTD]["open_items"] == {"a2a": None, "guild": None, "contracts": None}
    out = await _step(w, now=_now() + dt.timedelta(days=30))
    assert out[BTD]["to"] == fl.TREATY_SEVERED and (await _row(w, tid)).state == "ended", "the sunset ends everything"


async def test_an_emergency_says_to_this_frames_ledger_that_the_treaty_ended(world, steps, monkeypatch):
    from agentvault_registry.routers import federation_licence as route
    asked = []

    async def _stop(tds, **kw):
        asked.append((BFTD in tds, kw))
        return {"asked": True, "ok": True, "trust_domains": sorted(tds)}

    async def _cycle():
        return {}
    monkeypatch.setattr(pt, "stop_on_teg", _stop)
    monkeypatch.setattr(route, "_cycle_now", _cycle)
    for emergency in (False, True):
        async with world.mk() as db:
            await route.partner_withdraw(route.WithdrawBody(trust_domain=BTD, emergency=emergency), db=db, current=SimpleNamespace(id=1))
    assert asked == [(True, {}), (True, {"ended": True})], "while it winds down, what was reserved is still paid"


async def test_this_frames_ledger_hears_whether_a_treaty_winds_down_or_has_ended(world, monkeypatch):
    """After the cycle that moved it: a wind-down leaves what was reserved to be paid, a sever does not."""
    from agentvault_registry.routers import teg_integration as ti
    monkeypatch.setattr(ti, "TEG_API_BASE_URL", world.own.base)
    for to, body in ((fl.TREATY_DRAINING, {"trust_domains": [BFTD]}), (fl.TREATY_SEVERED, {"trust_domains": [BFTD], "ended": True})):
        await pt.after_commit({"treaties": {BTD: {"to": to, "stop": [BFTD]}}})
        assert world.own.asked_for(ti.TEG_API_V1_PREFIX + pt.TEG_STOP_PATH)[-1:] == [body]


async def test_the_licence_cycle_tells_the_ledgers_and_says_so(world, steps, monkeypatch):
    from agentvault_registry.background_tasks import federation_sync as fs
    w, saved = world, []

    async def _fetch(peer, path):
        return 0, {"error": "no network here"}

    async def _save(summary):
        saved.append(dict(summary))
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "off")
    monkeypatch.delenv("OPERATOR_DID", raising=False)
    monkeypatch.setattr(fs, "AsyncSessionLocal", w.mk)
    monkeypatch.setattr(fs, "peer_fetch_json", _fetch)
    monkeypatch.setattr(fl, "save_summary", _save)
    _t, tid = await _given(w)
    out = await fs.licence_cycle()
    assert out["reservations"] == {BFTD: {"asked": True, "ok": True, "paid": 0, "closed": 0, "confirmed": 0}}, out
    assert saved[-1]["reservations"] == out["reservations"], "before it is kept"
    assert w.theirs.asked_for(LISTS)[-1]["holds"] == [(await _row(w, tid)).id]

    async def _boom(**kw):
        raise RuntimeError("no pass")
    monkeypatch.setattr(crr, "ledger_pass", _boom)
    out = await fs.licence_cycle()
    assert "reservations" not in out and any("ledgers were not asked: RuntimeError" in n for n in out["notes"]) and len(saved) == 2


# --- the partners page and the switches the ledger reads --------------------------------------------------------------------------------------------


async def _page(w, monkeypatch):
    from agentvault_registry.routers import federation_licence as route, teg_integration as ti
    monkeypatch.setattr(ti, "TEG_API_BASE_URL", OWN_BASE)
    r = await _call(_app(w.mk, route), "GET", "/api/v1/admin/federation/partners")
    assert r.status_code == 200, r.text
    (opt_in,) = r.json()["opt_ins"]
    return {one["trust_domain"]: one for one in opt_in["frames"]}


async def test_the_partners_page_shows_the_room_of_both_directions(world, monkeypatch):
    w = world
    token, tid = await _given(w)
    over, _released = await _given(w, "4")   # its reservation has ended: the page does not show it
    assert (await _ask(w, "/api/v1/a2a-payment/release", {"token": over})).status_code == 200
    await crr.ledger_pass()
    monkeypatch.setenv("TREATY_A2A_MODE", "off")
    await _verify(w, token)
    await _settle(w, token)
    row, auth, said = await _row(w, tid), await _token(w, tid), await _said(w)
    since = _now().isoformat()
    w.own.peers = [{"trust_domain": BFTD, "cap": "50", "used": "7", "work_moved": "2", "reserved": "3", "room": "40", "open": [
        {"reservation_id": "crr_1", "act": "a2a", "payee_did": PAYER, "amount": "3", "placed_at": since}]}]
    one = (await _page(w, monkeypatch))[BFTD]
    assert (one["fx_cap"], one["fx_used"]) == ("50", "7"), "as before"
    assert one["inbound"] == {"currency": "ECU", "window_hours": 24, "cap": "50", "moved": "7", "work_moved": "2", "reserved": "3", "room": "40",
                              "open": [{"id": "crr_1", "act": "a2a", "payee_did": PAYER, "amount": "3", "since": since}], "error": None}
    assert one["outbound"] == {
        "said_at": said.said_at.isoformat(), "tried_at": said.tried_at.isoformat(), "error": None,
        "numbers": {"currency": "BCU", "window_hours": 24, "cap": "500", "moved": "0", "work_moved": "0", "reserved": "5.25", "room": "494.75",
                    "reserved_by_act": {"a2a": {"open": 1, "amount": "5.25"}}},
        "shares": {"work_pct": "50", "a2a_pct": "20"}, "treaty": {"state": "active", "until": None, "why": None},
        "reservations": [{"id": row.id, "act": "a2a", "reference": tid, "state": "open", "payee_did": PAYEE, "amount": "10", "currency": "ECU",
                          "reserved_amount": "5.25", "reserved_currency": "BCU", "since": row.opened_at.isoformat(),
                          "ends_at": auth.expires_at.isoformat(), "waits": row.last_refusal, "swap_id": None}]}
    assert "the payment waits" in row.last_refusal
    async with w.mk() as db:
        both = await crr.outbound_for_page(db, [BFTD, "second.example.net"])
    assert [len(both[name]["reservations"]) for name in (BFTD, "second.example.net")] == [1, 0], "each frame shows its own"


async def test_what_the_page_cannot_read_is_null_and_the_rest_stands(world, monkeypatch):
    w = world
    one = (await _page(w, monkeypatch))[BFTD]
    assert one["inbound"] is None and one["fx_cap"] is None, "this frame's ledger names no cap for it"
    assert one["outbound"]["numbers"] is None and one["outbound"]["reservations"] == [] and one["outbound"]["treaty"] == {
        "state": None, "until": None, "why": None}, "never asked yet"
    w.own.peers = [{"trust_domain": BFTD, "cap": "50", "used": "7"}]
    assert (await _page(w, monkeypatch))[BFTD]["inbound"] is None, "a ledger that keeps no reservations yet"
    w.own.peers = [{"trust_domain": BFTD, "cap": "50", "used": None, "open": None, "error": "the moves could not be read"}]
    inbound = (await _page(w, monkeypatch))[BFTD]["inbound"]
    assert (inbound["open"], inbound["error"], inbound["cap"]) == (None, "the moves could not be read", "50")

    async def _boom(db, frames):
        await db.execute(text("SELECT 1 FROM a_table_that_is_not_there"))
    monkeypatch.setattr(crr, "outbound_for_page", _boom)
    one = (await _page(w, monkeypatch))[BFTD]
    assert one["outbound"] is None and one["inbound"]["cap"] == "50", "one failed read costs neither the page nor its other reads"


async def test_the_ledger_reads_the_switches_and_the_end_with_the_partner_list(world, monkeypatch):
    from agentvault_registry.core import mtls_auth
    from agentvault_registry.routers import federation_licence as route
    from agentvault_registry import database
    w = world
    monkeypatch.setattr(database, "AsyncSessionLocal", w.mk)
    monkeypatch.setattr(mtls_auth, "_PARTNER_BINDING_DOMAINS", frozenset({BFTD}))   # as the peer rows were last read
    monkeypatch.setattr(mtls_auth, "_DRAINING_UNTIL", {})

    async def _snapshot():
        await mtls_auth.refresh_draining_until()
        return mtls_auth.licence_verdicts_snapshot()
    snap = await _snapshot()
    assert (snap["acts_on"], snap["draining_until"]) == (["a2a"], {})
    for mode in ("closing", "off", ""):
        monkeypatch.setenv("TREATY_A2A_MODE", mode)
        assert (await _snapshot())["acts_on"] == [], "only an act that takes new promises is named"
    row = await _withdraw(w)
    ends = row.drain_started_at + dt.timedelta(seconds=row.drain_sunset_seconds)
    snap = await _snapshot()
    assert snap["draining_until"][BFTD] == pytest.approx(ends.timestamp()) and FTD not in snap["draining_until"] and GTD not in snap["draining_until"]

    async def _as_read(*a, **kw):
        return None
    with monkeypatch.context() as m:
        for name in ("refresh_peer_trust_domains", "refresh_binding_holds"):
            m.setattr(mtls_auth, name, _as_read)
        m.setattr(mtls_auth, "_DRAINING_UNTIL", {})
        assert (await route.licence_verdicts())["draining_until"] == snap["draining_until"], "the route reads the ends for each answer"

    async def _unreadable():
        raise RuntimeError("no database")
    await mtls_auth.refresh_draining_until(fetch=_unreadable)
    assert mtls_auth.licence_verdicts_snapshot()["draining_until"] == {}, "a failed read names no end: the other side keeps the one it was told"
    await _snapshot()
    monkeypatch.setattr(mtls_auth, "_PARTNER_BINDING_DOMAINS", frozenset())
    assert (await _snapshot())["draining_until"] == {}, "a frame that holds no partner reads nothing"


# --- the migration -----------------------------------------------------------------------------------------------------------------------------


async def test_migration_0324_makes_what_the_models_name_and_its_downgrade_keeps_the_payments_columns(mk):
    """With the one after it, which adds a column to the reservations and widens another (0325_guild_cross_root)."""
    names, tables = ("0324_cross_root_reservations", "0325_guild_cross_root"), "('cross_root_reservations', 'cross_root_ledgers')"
    added = "('currency', 'payee_home_root', 'cross_root', 'fx_route_id', 'fx_transaction_id')"
    queries = {
        "columns": ("SELECT table_name, column_name, data_type, character_maximum_length, numeric_precision, numeric_scale, is_nullable, column_default "
                    f"FROM information_schema.columns WHERE table_schema = 'public' AND (table_name IN {tables} OR "
                    f"(table_name = 'a2a_payment_authorizations' AND column_name IN {added})) ORDER BY 1, 2"),
        "indexes": f"SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public' AND tablename IN {tables} ORDER BY 1",
        "checks": f"SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE contype = 'c' AND conrelid::regclass::text IN {tables} ORDER BY 1",
        "policy": ("SELECT event_type, emit_from_registry, emit_from_teg, skip_in_projection FROM event_emission_policies "
                   "WHERE event_type = 'A2APaymentSettled'")}
    engine = create_async_engine(URL)

    async def _read():
        async with engine.connect() as c:
            return {what: [tuple(r) for r in (await c.execute(text(sql))).all()] for what, sql in queries.items()}

    async def _run(fn):
        for name in names if fn == "upgrade" else reversed(names):
            async with engine.begin() as c:
                await c.run_sync(_migration_runner(name, fn))
    try:
        named = await _read()
        async with engine.begin() as c:   # the schema of the image before this one
            for table in ("cross_root_reservations", "cross_root_ledgers"):
                await c.execute(text(f"DROP TABLE {table}"))
            for column in ("currency", "payee_home_root", "cross_root", "fx_route_id", "fx_transaction_id"):
                await c.execute(text(f"ALTER TABLE a2a_payment_authorizations DROP COLUMN {column}"))
        assert (await _read())["columns"] == []
        for _ in range(2):
            await _run("upgrade")
        made = await _read()
        await _run("downgrade")
        left = await _read()
        await _run("upgrade")
        again = await _read()
    finally:
        await engine.dispose()
    assert len(named["columns"]) == 37 and len(named["indexes"]) == 7 and len(named["checks"]) == 2, {k: len(v) for k, v in named.items()}
    assert {k: v for k, v in made.items() if k != "policy"} == {k: v for k, v in named.items() if k != "policy"}
    assert made["policy"] == [("A2APaymentSettled", True, False, True)] == left["policy"]
    assert {c[0] for c in left["columns"]} == {"a2a_payment_authorizations"} and len(left["columns"]) == 5 and left["indexes"] == []
    assert again == made
