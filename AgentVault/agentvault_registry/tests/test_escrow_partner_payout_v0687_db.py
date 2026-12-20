"""V0687 87-TG on a REAL PostgreSQL: a payout to a payee on a partner root's frame straight out of this registry's escrow
(routers/teg_integration.partner_escrow_payout, services/cross_root_reservations):

  - the units go from the escrow's account through the swap to the payee, from the room kept when the work was promised. No wallet is asked for
    them, at the promise or at the payment; the checks ask about the poster, and no rule that the award decided is asked again;
  - what a payout sends stands on its reservation with the swap's id, so what comes back later, and what the escrow still holds, is that amount
    and not the whole promise;
  - units that did not arrive go back to the escrow's account: at once when that ledger refuses them, by the keeper once an administrator
    closed a swap whose outcome was not known;
  - a payment made under an earlier promise, or one whose outcome is not known, stands against giving the units back and against a second
    promise; what is given back pays nobody any more, whichever of the two comes first;
  - the act's own last question is asked with the swap's id: a payout whose order was decided another way meanwhile is not made;
  - migration 0325 makes what the models name, twice without harm, keeps every amount, and its downgrade keeps the columns.

RED on the base: there is no partner_escrow_payout there. The world is the one of test_a2a_cross_root_v0686_db. Skipped unless ORGS_TEST_DB
names a throwaway database it may WIPE.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import inspect
import os
from decimal import Decimal
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.config import settings  # noqa: E402
from agentvault_registry.routers import teg_integration as ti  # noqa: E402
from tests._treaty_ledgers import COLLECTOR, RESERVE, lost_after  # noqa: E402
from tests.test_a2a_cross_root_v0686_db import (  # noqa: E402,F401  (frame, mk and world are fixtures)
    LISTS, MOVE, PAYEE, PAYER, R, _close, _keeper, _letter, _now, _rows, _write, crr, frame, mk, world)
from tests.test_federation_partner_roots_v0685_db import BFTD, FTD, _migration_runner  # noqa: E402

TREASURY = settings.TEG_SYSTEM_TREASURY_DID
OID, ACT = "gwo_" + "a1" * 12, "guild"
D = Decimal


@pytest.fixture
async def escrow(world, monkeypatch):
    """That world, with Guild work switched on on both sides, the poster's units in escrow and nothing left in the poster's wallet."""
    w = world
    monkeypatch.setenv("TREATY_GUILD_MODE", "on")
    w.theirs.acts_on = {"a2a", "guild"}
    w.own.accounts.update({TREASURY: D("1000"), PAYER: D("0")})
    await _write(w, models.Agent, models.Agent.did == PAYER, liquid_balance=D("0"))
    return w


async def _room(w, oid=OID, amount="10", *, opened=True):
    async with w.mk() as db:
        kept = await crr.reserve(db, act=ACT, reference=oid, payee_did=PAYEE, wallet_did=TREASURY, amount=D(amount), actor_did=PAYER)
        if opened:
            await crr.open_in(db, kept.id)
            await db.commit()
    return kept.id


async def _pay(w, oid=OID, amount="9.95", **kw):
    async with w.mk() as db:
        return await ti.partner_escrow_payout(db, act=ACT, reference=oid, payee_did=PAYEE, amount=D(amount), payer_did=PAYER, actor_did=PAYER, **kw)


async def _no(w, *a, code=409, what=_pay, **kw) -> str:
    with pytest.raises(HTTPException) as e:
        await what(w, *a, **kw)
    assert e.value.status_code == code, e.value.detail
    return str(e.value.detail)


async def _take_back(w, oid=OID, why="the order was cancelled"):
    async with w.mk() as db:
        said = await crr.take_back(db, ACT, oid, why)
        await db.commit()
    return said


async def _sent(w, oid=OID):
    async with w.mk() as db:
        got = await crr.sent(db, ACT, oid)
    return got.paid, got.swap_id, got.under_way, got.gone


def _units(w):
    """(the escrow's, the poster's, our reserve's, the payee's, their reserve's and their fee collector's units)."""
    return tuple(w.own.accounts[a] for a in (TREASURY, PAYER, RESERVE)) + tuple(w.theirs.accounts[a] for a in (PAYEE, RESERVE, COLLECTOR))


NOTHING_MOVED = (D("1000"), D("0"), D("5000"), D("0"), D("5000"), D("0"))
PAID = (D("990.05"), D("0"), D("5009.95"), D("4.950125"), D("4995.025"), D("0.024875"))   # 9.95 ECU at 1:2, 0.5 % of it a fee
CREDIT_LOST = PAID[:4] + (D("4995.049875"), D("0"))                                        # the fee leg follows a known credit only
SILENT = httpx.ReadTimeout("no answer")


# --- the payment ---------------------------------------------------------------------------------------------------------------------------


async def test_a_payout_goes_from_the_escrow_to_the_payee_in_its_own_unit(escrow, monkeypatch):
    w = escrow
    monkeypatch.delenv("API_KEY_SECRET")            # it is no request of this registry to itself: nothing has to be marked
    rid = await _room(w)
    (row,) = await _rows(w)
    assert (row.act, row.reference, row.payee_did, row.wallet_did, row.state) == ("guild", OID, PAYEE, TREASURY, "open")
    assert (row.amount, row.reserved_amount, row.reserved_currency, row.swap_amount) == (D("10"), D("5.25"), "BCU", None)
    assert w.theirs.rows[rid].act == "guild" and _units(w) == NOTHING_MOVED
    assert await _sent(w) == (D("0"), None, D("0"), D("0"))

    out = await _pay(w)
    (row,) = await _rows(w)
    assert _units(w) == PAID, "the poster's own account takes no part"
    assert (row.state, row.reason, row.swap_id, row.amount, row.swap_amount) == ("ended", "paid", out.transfer_id, D("10"), D("9.95"))
    (lock,) = w.own.moved("fx_swap_lock")
    assert (lock["from_did"], lock["to_did"]) == (TREASURY, RESERVE) and row.transaction_id == lock["transaction_id"] == out.transaction_hash
    (credit,) = w.theirs.moved("fx_swap_credit")
    assert credit["reservation_id"] == rid and out.cross_root == row.cross_root
    (event,) = [e for e in w.events if e.type == "FxSwapSettled"]
    assert event.data["sender_did"] == TREASURY and event.data["escrow"] == {"act": "guild", "reference": OID, "payer": PAYER}
    assert await _sent(w) == (D("9.95"), None, D("0"), D("9.95"))
    said = await _no(w)
    assert "was paid already" in said and "no funds moved" not in said and _units(w) == PAID


async def test_the_swaps_event_names_what_an_escrow_paid_and_no_other_swaps_does(monkeypatch):
    from agentvault_registry import event_emitter
    received, real = [], inspect.signature(event_emitter.EventEmitter.emit_background)
    monkeypatch.setattr(event_emitter, "get_event_emitter",
                        lambda: SimpleNamespace(emit_background=lambda **kw: received.append(real.bind(None, **kw).arguments["data"])))
    same = dict(swap_id="s-1", sender_did=TREASURY, receiver_did=PAYEE, amount_in=D("9.95"), source_currency="ECU", amount_out_net=D("4.95"),
                fee=D("0.02"), dest_currency="BCU", rate=D("0.5"), source_frame=FTD, dest_frame=BFTD, source_teg="a", dest_teg="b")
    ti._emit_fx_event("FxSwapSettled", **same)
    ti._emit_fx_event("FxSwapSettled", **same, escrow={"act": "guild", "reference": OID, "payer": PAYER})
    assert len(received) == 2
    plain, named = received[0], received[1]
    assert named == {**plain, "escrow": {"act": "guild", "reference": OID, "payer": PAYER}} and "escrow" not in plain


async def test_an_amount_with_ten_decimals_is_promised_and_paid_to_the_last_one(escrow):
    """A bounty has ten; a payout that asks more than its reservation is refused, so the reservation may not be rounded."""
    w, bounty = escrow, "10.0000000004"
    await _room(w, amount=bounty)
    assert (await _rows(w))[0].amount == D(bounty)
    await _pay(w, amount=bounty)
    assert w.own.accounts[TREASURY] == D("1000") - D(bounty) and (await _rows(w))[0].swap_amount == D(bounty)


async def test_the_checks_ask_about_the_poster_and_the_awards_decision_is_not_asked_again(escrow, monkeypatch):
    from agentvault_registry.services import federation_license_gate as gate, regulated_transfers as rt
    w, asked, acts = escrow, [], []
    quarantined = gate.quarantined_registry

    async def _quarantine(db, registry_id, *, context, actor_agent_did=None):
        asked.append((context, actor_agent_did))
        assert await quarantined(db, registry_id) is None

    async def _fx(db, request, *, actor=""):
        acts.append(actor)
        raise HTTPException(status_code=403, detail="the fx act is not allowed (no funds moved)")
    monkeypatch.setattr(gate, "assert_registry_not_quarantined", _quarantine)
    monkeypatch.setattr(rt, "check_fx_dispatch", _fx)
    await _room(w)
    async with w.mk() as db:
        await ti.partner_escrow_payout(db, act=ACT, reference=OID, payee_did=PAYEE, amount=D("9.95"), payer_did=PAYER, actor_did="did:theprotocol:org-agent")
    assert [a for a in asked if a[0] == "cross_registry_transfer"] == [("cross_registry_transfer", PAYER), ("cross_registry_transfer", "did:theprotocol:org-agent")]
    assert [a for a in asked if a[0] == "fx_swap"] == [("fx_swap", PAYER)]
    assert not [a for a in asked if a[1] == TREASURY] and acts == [] and _units(w) == PAID


async def test_the_escrow_pays_only_what_was_promised_to_its_payee_and_while_the_switch_is_on_or_closing(escrow, monkeypatch):
    w = escrow
    assert "No reservation is kept for Guild work" in await _no(w)
    rid = await _room(w, opened=False)
    assert "was never confirmed" in await _no(w)
    async with w.mk() as db:
        await crr.open_in(db, rid)
        await db.commit()
    assert "is for 10 ECU, and the payout asks 10.0000000001" in await _no(w, amount="10.0000000001", code=403)
    await _write(w, R, R.id == rid, wallet_did=PAYER)
    assert "another wallet" in await _no(w, code=403)
    await _write(w, R, R.id == rid, wallet_did=TREASURY)
    monkeypatch.setenv("TREATY_GUILD_MODE", "off")
    said = await _no(w, code=403)
    assert said == ("Guild work with another network is switched off on this registry (TREATY_GUILD_MODE): the payment waits (no funds moved)")
    (row,) = await _rows(w)
    assert (row.state, row.swap_id) == ("open", None) and row.last_refusal.startswith("Guild work with another network is switched off")
    assert _units(w) == NOTHING_MOVED
    monkeypatch.setenv("TREATY_GUILD_MODE", "closing")
    await _pay(w)
    assert _units(w) == PAID


# --- units that did not arrive ---------------------------------------------------------------------------------------------------------------


async def test_a_refused_payout_returns_to_the_escrow_and_can_be_made_again(escrow):
    w = escrow
    rid = await _room(w)
    w.theirs.cap = D("4")
    said = await _no(w)
    assert "source refunded" in said and "(no funds moved)" in said and _units(w) == NOTHING_MOVED
    (row,) = await _rows(w)
    assert (row.state, row.swap_id, row.swap_at, row.swap_amount) == ("open", None, None, None) and "the cap" in row.last_refusal
    (event,) = [e for e in w.events if e.type == "FxSwapRefunded"]
    assert event.data["escrow"] == {"act": "guild", "reference": OID, "payer": PAYER}
    assert await _sent(w) == (D("0"), None, D("0"), D("0"))
    w.theirs.cap = D("500")
    await _pay(w)
    assert _units(w) == PAID and w.theirs.rows[rid].state == "paid"


async def _unknown(w, *, carried_out=False, amount="9.95"):
    """A payout whose credit gets no answer at all; `carried_out`: that ledger made the move all the same."""
    rid = await _room(w)
    w.theirs.script_path, w.theirs.script = MOVE, [lost_after(w.theirs) if carried_out else SILENT, SILENT, SILENT]
    said = await _no(w, amount=amount, code=502)
    assert "(outcome not known)" in said
    return rid


async def test_a_payout_that_never_arrived_is_returned_to_the_escrow_by_the_keeper_with_what_it_sent(escrow, monkeypatch):
    """Not with the whole promise: the fee the payout left out stayed in the escrow."""
    w = escrow
    await _unknown(w)
    letter = await _letter(w)
    assert (letter.origin_did, letter.amount, letter.swap_stage) == (TREASURY, D("9.95"), "credit")
    assert (await _close(w, monkeypatch))["outcome"] == "refundable"
    assert (await _keeper(w))["refunded"] == 1 and _units(w) == NOTHING_MOVED
    (refund,) = w.own.moved("fx_swap_refund")
    assert (refund["from_did"], refund["to_did"], D(refund["amount"])) == (RESERVE, TREASURY, D("9.95"))


class _Stopped(BaseException):
    """The process ended here."""


@pytest.mark.parametrize("written, returned", [("with what it sent", "9.95"), ("by an image that does not write it", "10")])
async def test_a_payout_that_left_no_word_is_recorded_with_what_it_sent(escrow, monkeypatch, written, returned):
    """The process stopped between the two legs. A quarter of an hour later the swap is recorded for the administrators, and closed it returns
    exactly that; where no amount stands beside the swap, the whole promise was sent."""
    w = escrow

    def _stop(body):
        raise _Stopped()
    rid = await _room(w)
    w.theirs.script_path, w.theirs.script = MOVE, [_stop]
    with pytest.raises(_Stopped):
        await _pay(w, amount=returned)
    (row,) = await _rows(w)
    assert (row.swap_amount, row.state) == (D(returned), "open") and row.swap_id and w.own.accounts[TREASURY] == D("1000") - D(returned)
    assert await _sent(w) == (D("0"), row.swap_id, D(returned), D(returned))
    if written != "with what it sent":
        await _write(w, R, R.id == rid, swap_amount=None)
        assert await _sent(w) == (D("0"), row.swap_id, D("10"), D("10"))
    await _write(w, R, R.id == rid, swap_at=_now() - dt.timedelta(minutes=16))
    await crr.ledger_pass(whole=False)
    letter = await _letter(w)
    assert (letter.route_id, letter.origin_did, letter.amount, letter.swap_stage) == (row.swap_id, TREASURY, D(returned), "credit")
    assert (await _close(w, monkeypatch))["outcome"] == "refundable"
    assert (await _keeper(w))["refunded"] == 1 and _units(w) == NOTHING_MOVED


# --- giving the units back ---------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("opened", [True, False])
async def test_what_is_given_back_pays_nobody_any_more(escrow, opened):
    w = escrow
    rid = await _room(w, opened=opened)
    assert await _take_back(w) is None
    (row,) = await _rows(w)
    assert (row.state, row.reason, row.told_at) == ("ended", "the order was cancelled", None), "and that ledger hears it with the next list"
    assert "has ended (the order was cancelled)" in await _no(w) and _units(w) == NOTHING_MOVED
    await crr.ledger_pass()
    assert w.theirs.asked_for(LISTS)[-1]["close"] == [rid] and w.theirs.rows[rid].state == "closed"
    assert await _take_back(w) is None, "asked twice"
    async with w.mk() as db:
        with pytest.raises(HTTPException) as late:     # an award that was still under way
            await crr.open_in(db, rid)
    assert late.value.status_code == 409


async def test_a_payment_that_was_made_or_may_have_been_stands_against_giving_back(escrow, monkeypatch):
    w = escrow
    await _unknown(w, carried_out=True)
    (row,) = await _rows(w)
    said = await _take_back(w)
    assert said == (f"A payout of Guild work {OID} to another network ran (swap {row.swap_id}) and its outcome is not known yet: its units may "
                    f"be with the payee")
    assert (await _rows(w))[0].state == "open", "nothing was ended"
    await crr.ledger_pass()
    assert (await _rows(w))[0].reason == "paid" and _units(w) == CREDIT_LOST
    assert await _take_back(w) == f"Guild work {OID} was paid to another network already (9.95)"
    assert await _sent(w) == (D("9.95"), None, D("0"), D("9.95"))


@pytest.mark.parametrize("ended", ["paid", "not known"])
async def test_a_second_promise_waits_for_what_the_first_one_sent(escrow, ended):
    """A treaty that ended closes the room; a new one may keep room for the same work, but not while units of it are on their way."""
    w = escrow
    if ended == "paid":
        await _room(w)
        await _pay(w)
    else:
        await _unknown(w)
        await _write(w, R, R.reference == OID, state="ended", reason="its treaty is severed")
    units, before = _units(w), len(w.theirs.rows)
    said = await _no(w, what=_room)
    assert ("was paid to another network already" in said) is (ended == "paid") and ("its outcome is not known yet" in said) is (ended != "paid"), said
    assert len(await _rows(w)) == 1 and len(w.theirs.rows) == before and _units(w) == units, "nobody was asked"


async def test_a_second_promise_is_kept_once_the_first_one_ended_with_nothing_sent(escrow):
    w = escrow
    first = await _room(w)
    said = await _no(w, what=_room)
    assert said == (f"Room for Guild work {OID} is being asked for right now, or is kept already. Nothing was changed; try again in a few minutes")
    assert await _take_back(w, why="the treaty ended") is None
    second = await _room(w)
    assert second != first
    await _pay(w)
    rows = {r.id: r for r in await _rows(w)}
    assert (rows[first].reason, rows[second].reason) == ("the treaty ended", "paid") and _units(w) == PAID
    assert await _sent(w) == (D("9.95"), None, D("0"), D("9.95"))


async def test_two_promises_for_one_order_at_the_same_moment_keep_room_once(escrow):
    w = escrow
    got = await asyncio.gather(*(_room(w) for _ in range(4)), return_exceptions=True)
    assert len([g for g in got if isinstance(g, str)]) == 1, got
    assert all(isinstance(g, HTTPException) and g.status_code == 409 for g in got if not isinstance(g, str)), got
    assert len(w.theirs.open_rows()) == 1


@pytest.mark.parametrize("first", ["the return", "the payout"])
async def test_of_a_return_and_a_payout_at_the_same_moment_one_is_made(escrow, monkeypatch, first):
    """The reservation's row decides: a return claims it in its own transaction, a payout with its swap's id."""
    w, price, reached, go = escrow, ti._fx_price, asyncio.Event(), asyncio.Event()
    await _room(w)
    move = ti._fx_move_until_known

    async def _slow_price(db, **kw):
        if first == "the return":
            reached.set()
            await go.wait()
        return await price(db, **kw)

    async def _slow_move(base, key, **leg):
        if first == "the payout" and leg["reason"] == "fx_swap_lock":
            reached.set()
            await go.wait()
        return await move(base, key, **leg)
    monkeypatch.setattr(ti, "_fx_price", _slow_price)
    monkeypatch.setattr(ti, "_fx_move_until_known", _slow_move)
    paying = asyncio.create_task(_pay(w))
    await asyncio.wait_for(reached.wait(), 20)
    said = await _take_back(w)
    go.set()
    if first == "the return":
        assert said is None
        with pytest.raises(HTTPException) as no:
            await paying
        assert no.value.status_code == 409 and "it has just ended" in no.value.detail and _units(w) == NOTHING_MOVED
    else:
        assert "its outcome is not known yet" in said
        await paying
        assert _units(w) == PAID and (await _rows(w))[0].reason == "paid"


async def test_a_payout_that_begins_while_a_return_decides_waits_for_it(escrow, monkeypatch):
    w, rows_of, paying = escrow, crr._rows_of, []
    await _room(w)

    async def _read(db, act, reference, **kw):
        rows = await rows_of(db, act, reference, **kw)
        if not paying:                      # the return has read them and has not decided yet
            paying.append(asyncio.create_task(_pay(w)))
            await asyncio.wait(paying, timeout=1)
        return rows
    monkeypatch.setattr(crr, "_rows_of", _read)
    assert await _take_back(w) is None
    with pytest.raises(HTTPException) as no:
        await paying[0]
    assert no.value.status_code == 409 and _units(w) == NOTHING_MOVED, no.value.detail


# --- the act's own last question -------------------------------------------------------------------------------------------------------------


async def test_a_payout_whose_order_was_decided_another_way_is_not_made(escrow):
    w, asked = escrow, []
    await _room(w)

    async def _changed(db):
        asked.append((await db.execute(select(R.state))).scalar_one())
        return "The order was decided another way meanwhile"
    said = await _no(w, still=_changed)
    assert said == "The order was decided another way meanwhile (no funds moved)" and asked == ["open"], "asked once, with a session of its own"
    (row,) = await _rows(w)
    assert (row.state, row.swap_id, row.swap_amount, row.last_refusal) == ("open", None, None, "The order was decided another way meanwhile")

    async def _broken(db):
        raise OSError("no database")
    said = await _no(w, still=_broken, code=503)
    assert "could not be written (OSError)" in said and "(no funds moved)" in said and _units(w) == NOTHING_MOVED

    async def _stands(db):
        return None
    await _pay(w, still=_stands)
    assert _units(w) == PAID


async def test_what_the_act_locks_for_its_question_stays_locked_until_the_swaps_id_is_written(escrow):
    """So whoever decides the order another way does it before, and is seen, or after, and then finds the payout."""
    w, order = escrow, []
    await _room(w)
    async with w.mk() as db:
        db.add(models.GuildWorkOrder(id=OID, title="a report", poster_did=PAYER, bounty=D("10"), currency="ECU", status="settling"))
        await db.commit()
    locked, other = asyncio.Event(), None

    async def _decide():
        async with w.mk() as db:
            await db.execute(text("UPDATE guild_work_orders SET status = 'disputed' WHERE id = :o"), {"o": OID})
            order.append("decided")
            said = await crr.take_back(db, ACT, OID, "decided another way")
            await (db.rollback() if said else db.commit())
            return said

    async def _still(db):
        nonlocal other
        status = (await db.execute(text("SELECT status FROM guild_work_orders WHERE id = :o FOR UPDATE"), {"o": OID})).scalar_one()
        other = asyncio.create_task(_decide())
        locked.set()
        await asyncio.sleep(0.5)
        order.append("asked")
        return None if status == "settling" else "decided"
    await _pay(w, still=_still)
    said = await asyncio.wait_for(other, 20)
    assert order == ["asked", "decided"] and said and _units(w) == PAID


# --- an agent's own payments stay as they were ---------------------------------------------------------------------------------------------------


async def test_an_agents_wallet_is_still_asked_and_a_swaps_whole_amount_still_stands_beside_it(escrow):
    w = escrow

    async def _a2a(w, amount):
        async with w.mk() as db:
            kept = await crr.reserve(db, act="a2a", reference="apt_1", payee_did=PAYEE, wallet_did=PAYER, amount=D(amount), actor_did=PAYER)
            await crr.open_in(db, kept.id)
            await db.commit()
            return kept.id
    assert "Insufficient balance: 0 ECU available" in await _no(w, "10", what=_a2a, code=402)
    await _write(w, models.Agent, models.Agent.did == PAYER, liquid_balance=D("10"))
    await _room(w, amount="100")                 # what the escrow promised is no promise of this wallet
    await _a2a(w, "10")
    assert {(r.act, r.wallet_did) for r in await _rows(w)} == {("guild", TREASURY), ("a2a", PAYER)}


# --- the migration ---------------------------------------------------------------------------------------------------------------------------


async def test_migration_0325_makes_what_the_models_name_and_keeps_every_amount(mk):
    name = "0325_guild_cross_root"
    ours = "(('guild_bids', 'home_root'), ('guild_work_orders', 'cross_root'), ('cross_root_reservations', 'amount'), ('cross_root_reservations', 'swap_amount'))"
    columns = ("SELECT table_name, column_name, data_type, character_maximum_length, numeric_precision, numeric_scale, is_nullable, column_default "
               f"FROM information_schema.columns WHERE table_schema = 'public' AND (table_name, column_name) IN {ours} ORDER BY 1, 2")
    engine = create_async_engine(URL)

    async def _do(*statements):
        async with engine.begin() as c:
            for s in statements:
                await c.execute(text(s))

    async def _read(sql=columns):
        async with engine.connect() as c:
            return [tuple(r) for r in (await c.execute(text(sql))).all()]

    async def _run(fn):
        async with engine.begin() as c:
            await c.run_sync(_migration_runner(name, fn))
    amounts = "SELECT reference, amount FROM cross_root_reservations ORDER BY reference"
    try:
        named = await _read()
        assert [c[:2] for c in named] == [("cross_root_reservations", "amount"), ("cross_root_reservations", "swap_amount"),
                                          ("guild_bids", "home_root"), ("guild_work_orders", "cross_root")]
        await _do("ALTER TABLE guild_bids DROP COLUMN home_root", "ALTER TABLE guild_work_orders DROP COLUMN cross_root",
                  "ALTER TABLE cross_root_reservations DROP COLUMN swap_amount", "ALTER TABLE cross_root_reservations ALTER COLUMN amount TYPE NUMERIC(30, 6)",
                  "INSERT INTO cross_root_reservations (id, act, reference, partner_root, partner_frame, payee_did, wallet_did, amount, currency, "
                  "reserved_amount, reserved_currency, cross_root, state, created_at) VALUES "
                  "('crr_1', 'a2a', 'apt_1', 'r', 'f', 'p', 'w', 12.345678, 'ECU', 6, 'BCU', '{}', 'open', now())")
        assert [c[:2] for c in await _read()] == [("cross_root_reservations", "amount")]
        for _ in range(2):
            await _run("upgrade")
        assert await _read() == named and await _read(amounts) == [("apt_1", D("12.345678"))]
        await _do("UPDATE cross_root_reservations SET amount = 12.3456789012")
        await _run("downgrade")
        assert await _read() == named and await _read(amounts) == [("apt_1", D("12.3456789012"))], "the downgrade keeps the columns and what stands in them"
    finally:
        await engine.dispose()

