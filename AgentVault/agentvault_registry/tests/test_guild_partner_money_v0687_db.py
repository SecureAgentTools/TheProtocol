"""V0687 87-TG on a REAL PostgreSQL: the units of Guild work whose worker is on another network (services/guild_cross_root).

  - an award that is not made gives its room back, whatever stopped it;
  - the payment out of the escrow is made once: what was refused leaves the order as it was and says why, what nobody can say yet waits (no clock
    decides it, nobody is paid again), and the registry's own sweep ends what a stopped process left;
  - awarded work is paid also while the treaty winds down, also when plain sends filled the cap meanwhile;
  - at the treaty's end, whichever side ended it, the bounty of work that was not delivered goes back, and delivered work keeps its bounty in escrow
    until an administrator ends it: back to the poster, or to the worker under a new treaty;
  - an administrator's split pays the worker's part over the same one way;
  - a ruling whose payment never arrived stands and counts once: only its payment is made again.

The world: tests/_treaty_guild.py. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import os
from decimal import Decimal
from types import SimpleNamespace

import pytest

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.exc import DBAPIError  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.crud import crud_disputes  # noqa: E402
from agentvault_registry.routers import admin, guild, teg_integration as ti  # noqa: E402
from agentvault_registry.services import (admin_audit, cross_root_reservations as crr, dispute_queue, federation_licence as fl, funds_hold,  # noqa: E402
                                          fx_held_close, guild_cross_root as gcr, guild_settlement, related_party)
from tests import _treaty_guild as g  # noqa: E402
from tests._treaty_guild import BFTD, BTD, GIVEN_BACK, NEIGHBOUR, OTHER, PAID, POSTED, POSTER, TREASURY, WORKER, guild_world  # noqa: E402,F401
from tests._treaty_ledgers import RESERVE, lost_after  # noqa: E402
from tests.test_a2a_cross_root_v0686_db import MOVE, _close, _keeper, _write, frame, mk, world  # noqa: E402,F401  (fixtures)
from tests.test_cross_root_reservations_v0686_db import _settled_in, _step  # noqa: E402

D = Decimal
SILENT = httpx.ReadTimeout("no answer")
ENDS_IT = "The bounty stays in escrow until an administrator of this registry ends the order"
WHO_KNOWS = "That network's ledger confirms it, or an administrator closes it once both ledgers show that it never arrived"


def credits(w, *answers):
    """What the worker's ledger answers to the next payments: None is its own answer."""
    w.theirs.script_path, w.theirs.script = MOVE, list(answers)


def paid_out(w) -> int:
    return len(w.own.moved("fx_swap_lock"))


async def state(w, oid):
    return (await g.order(w, oid))["status"]


async def taken(w, table: str, where: str, value) -> bool:
    """Does another transaction hold this row now?"""
    async with w.mk() as other:
        try:
            await other.execute(text(f"SELECT 1 FROM {table} WHERE {where} = :v FOR UPDATE NOWAIT"), {"v": value})
        except DBAPIError:
            return True
    return False


async def _stops(*a, **kw):
    raise RuntimeError("the process stopped")


# --- the award keeps room -----------------------------------------------------------------------------------------------------------------

async def _not_awarded(w, oid, bid):
    order = await g.order(w, oid)
    assert (order["status"], order["worker_did"], order["cross_root"]) == ("open", None, None) and await g.kinds(w, oid) == ["posted", "bid"]
    assert (await g.row(w, "guild_bids", "id", bid))["status"] == "open" and g.units(w) == POSTED
    assert all(r.state == "ended" for r in await g.reservations(w, oid))


async def test_without_room_there_is_no_award_and_the_refusal_names_the_numbers(guild_world):
    w = guild_world
    oid = await g.post(w)
    bid = await g.bid(w, oid)
    w.theirs.cap = D("10")                                # half of it is for such work, and 10 ECU need 5.25 BCU
    said = (await g.award(w, oid, bid, status=429))["detail"]
    assert "This needs 5.25 of room. The cap here is 10 in 24 hours" in said, said
    assert said.endswith("Asked: 5.25 BCU for 10 ECU, with a margin of 5 %. Nothing was awarded."), said
    await _not_awarded(w, oid, bid)
    w.theirs.cap = D("500")
    await g.award(w, oid, bid)
    assert [r.state for r in await g.reservations(w, oid)] == ["ended", "open"]


async def test_a_ledger_that_does_not_answer_or_was_not_told_yet_gives_no_award_and_is_asked_again(guild_world):
    """After a restart of its registry a ledger refuses partners for a minute or two: that is no end of anything."""
    w = guild_world
    oid = await g.post(w)
    bid = await g.bid(w, oid)
    w.theirs.silent = SILENT
    assert "gave no answer to the request for room (ReadTimeout); try again. Nothing was awarded." in (await g.award(w, oid, bid, status=503))["detail"]
    w.theirs.silent, w.theirs.treaty, w.theirs.why = None, "unknown", "this TEG's copy of its registry's lists is older than 90 seconds"
    assert "older than 90 seconds" in (await g.award(w, oid, bid, status=403))["detail"]
    await _not_awarded(w, oid, bid)
    assert await g.sweep(w) == {}, "nothing is withdrawn for it"
    w.theirs.treaty, w.theirs.why = "active", None
    assert (await g.award(w, oid, bid))["status"] == "awarded"


async def test_a_worker_whose_home_registry_is_not_active_here_is_refused_at_the_award(guild_world):
    w = guild_world
    oid = await g.post(w)
    bid = await g.bid(w, oid)
    await _write(w, models.PeerRegistry, models.PeerRegistry.trust_domain == BFTD, status="SUSPENDED")
    asked = len(w.theirs.asked)
    said = (await g.award(w, oid, bid, status=403))["detail"]
    assert "is not an active frame of a partner root on this registry. Nothing was awarded." in said and len(w.theirs.asked) == asked
    await _not_awarded(w, oid, bid)


async def test_a_bid_that_pays_an_account_on_another_frame_than_its_bidders_is_not_awarded(guild_world):
    w = guild_world
    oid = await g.post(w)
    bid = await g.bid(w, oid, payee_did=g.FIRM, payee_org_id="org-there")
    await g.sql(w, "UPDATE guild_bids SET payee_did_hint = 'did:theprotocol:elsewhere.example:firm' WHERE id = :b", b=bid)
    assert "is not homed where its bidder is" in (await g.award(w, oid, bid, status=None)).json()["detail"]
    assert await state(w, oid) == "open" and w.theirs.rows == {}


@pytest.mark.parametrize("stops", ["the order was cancelled meanwhile", "the treaty winds down meanwhile", "that registry was suspended meanwhile",
                                   "the award broke after its claim"])
async def test_an_award_that_is_not_made_gives_its_room_back(guild_world, monkeypatch, stops):
    w, reserve, record = guild_world, crr.reserve, related_party.record_on_order
    oid = await g.post(w)
    bid = await g.bid(w, oid)

    async def _reserve(db, **kw):
        kept = await reserve(db, **kw)
        assert w.theirs.open_rows() == [kept.id]
        if "cancelled" in stops:
            await g.sql(w, "UPDATE guild_work_orders SET status = 'cancelled' WHERE id = :o", o=oid)
        elif "winds down" in stops:
            await g._withdraw(w, reason="as agreed")
        elif "suspended" in stops:
            await _write(w, models.PeerRegistry, models.PeerRegistry.trust_domain == BFTD, status="SUSPENDED")
        return kept

    async def _record(db, order_id):
        raise RuntimeError("the database went away")
    monkeypatch.setattr(crr, "reserve", _reserve)
    if "broke" in stops:
        monkeypatch.setattr(related_party, "record_on_order", _record)
        with pytest.raises(RuntimeError):
            await g.award(w, oid, bid)
    else:
        said = (await g.award(w, oid, bid, status=None)).json()["detail"]
        assert {"cancelled": "Order is no longer open", "winds down": "it opens no new act", "suspended": "is not an active frame of a partner root"}[
            next(k for k in ("cancelled", "winds down", "suspended") if k in stops)] in said, said
    kept, order = await g.reservation(w, oid), await g.order(w, oid)
    assert (kept.state, kept.reason) == ("ended", "the promise it was asked for was not made") and order["cross_root"] is None and order["worker_did"] is None
    if "suspended" in stops:
        await _write(w, models.PeerRegistry, models.PeerRegistry.trust_domain == BFTD, status="ACTIVE")       # until then nobody calls it
    await g.asked_again(w)
    assert w.theirs.open_rows() == [], "that ledger hears it with the next list"
    if "broke" in stops:
        monkeypatch.setattr(related_party, "record_on_order", record)
        monkeypatch.setattr(crr, "reserve", reserve)
        assert (await g.award(w, oid, bid))["status"] == "awarded"


async def test_a_treaty_does_not_end_between_an_award_and_its_commit(guild_world, monkeypatch):
    """The partner frame's row, which a sever writes, is held from the moment the award has read the treaty."""
    w, record, held = guild_world, related_party.record_on_order, []

    async def _record(db, order_id):
        held.append(await taken(w, "peer_registries", "trust_domain", BFTD))
        return await record(db, order_id)
    monkeypatch.setattr(related_party, "record_on_order", _record)
    await g.awarded(w)
    assert held == [True] and not await taken(w, "peer_registries", "trust_domain", BFTD)


async def test_two_awards_of_one_order_in_the_same_moment_make_one_and_keep_one_room(guild_world, monkeypatch):
    w = guild_world
    oid = await g.post(w)
    bids = {await g.bid(w, oid): WORKER, await g.bid(w, oid, bidder_did=OTHER): OTHER}
    g.meet(monkeypatch, gcr.Room, "ask_for_bid")
    said = await g.at_once(w, *(("POST", f"/api/v1/guild/orders/{oid}/award", {"bid_id": b}) for b in bids))
    assert sorted(r.status_code for r in said) == [200, 409], [r.text for r in said]
    order, rows = await g.order(w, oid), [r for r in await g.reservations(w, oid) if r.state == "open"]
    assert [r.payee_did for r in rows] == [order["worker_did"]] == [bids[order["awarded_bid_id"]]] and w.theirs.open_rows() == [rows[0].id]


async def test_a_firm_of_the_partners_frame_is_paid_for_the_work_of_its_member(guild_world):
    w = guild_world
    oid = await g.post(w)
    await g.award(w, oid, await g.bid(w, oid, payee_did=g.FIRM, payee_org_id="org-there"))
    assert (await g.reservation(w, oid)).payee_did == g.FIRM
    await g.submit(w, oid)
    assert (await g.verify(w, oid))["payee"] == g.FIRM
    assert (w.theirs.accounts[g.FIRM], w.theirs.accounts[WORKER]) == (D("4.850625"), D("0"))


# --- the payment --------------------------------------------------------------------------------------------------------------------------

async def test_awarded_work_is_paid_also_when_plain_sends_filled_the_cap_since(guild_world):
    w = guild_world
    oid, late = await g.delivered(w), await g.post(w)
    bid = await g.bid(w, late)
    sent = w.theirs.move({"idempotency_key": "sends", "from_did": RESERVE, "to_did": OTHER, "amount": "494.75", "reason": "fx_swap_credit"})
    assert sent.status_code == 200 and w.theirs.room()["room"] == "0"
    assert (await g.award(w, late, bid, status=429)) and (await g.verify(w, oid))["status"] == "settled"
    assert w.theirs.accounts[WORKER] == D("4.850625") and w.theirs.out == D("494.75") + D("4.875"), "out of the room kept for it, beyond the sends"


async def test_a_payment_that_was_refused_leaves_the_order_as_it_was_and_says_why(guild_world):
    w = guild_world
    oid = await g.delivered(w)
    w.theirs.cap = D("4")                                                                     # the partner lowered its cap since the award
    said = (await g.verify(w, oid, status=409))["detail"]
    assert said.startswith("Nothing was paid, and the order is submitted as before: ") and "cap on this TEG's FX reserve is 4" in said and ENDS_IT not in said
    kept = await g.reservation(w, oid)
    assert (kept.state, kept.swap_id) == ("open", None) and "cap on this TEG's FX reserve is 4" in kept.last_refusal
    assert await state(w, oid) == "submitted" and g.units(w) == POSTED and paid_out(w) == 1
    assert (await g.trail(w, oid))[-1][0::2] == ("payout_failed", {"error": said.removeprefix("Nothing was paid, and the order is submitted as before: ").rstrip("."),
                                                                    "moved": "nothing"})
    w.theirs.cap = D("500")
    assert (await g.verify(w, oid))["status"] == "settled" and g.units(w) == PAID


@pytest.mark.parametrize("second", ["in the same moment", "when the first is through"])
async def test_two_acceptances_that_both_read_the_delivered_order_pay_once(guild_world, monkeypatch, second):
    """Neither claims the order for its payment before both have read it."""
    w = guild_world
    oid = await g.delivered(w)
    claim, came, both, through = guild._claim_payment, [], asyncio.Event(), asyncio.Event()

    async def _claim(*args, **kwargs):
        came.append(1)
        if len(came) == 1:
            await asyncio.wait_for(both.wait(), 30)
        else:
            both.set()
            if second != "in the same moment":
                await asyncio.wait_for(through.wait(), 30)
        return await claim(*args, **kwargs)
    monkeypatch.setattr(guild, "_claim_payment", _claim)
    accepts = [asyncio.ensure_future(g.ask(w, "POST", f"/api/v1/guild/orders/{oid}/verify", {"accept": True, "stars": 5})) for _ in range(2)]
    await asyncio.wait(accepts, return_when=asyncio.FIRST_COMPLETED)
    through.set()
    said = await asyncio.gather(*accepts)
    await g._idle()
    assert sorted(r.status_code for r in said) == [200, 409], [r.text for r in said]
    assert g.units(w) == PAID and paid_out(w) == 1 and (await g.kinds(w, oid)).count("settled") == 1


async def test_a_payment_whose_outcome_nobody_knows_waits_for_it_and_is_never_made_again(guild_world):
    """That ledger made it, and its answer was lost."""
    w = guild_world
    oid = await g.delivered(w)
    credits(w, lost_after(w.theirs), SILENT, SILENT)
    said = (await g.verify(w, oid, status=502))["detail"]
    kept, units = await g.reservation(w, oid), g.units(w)
    assert said == (f"The payment of Guild order {oid} is not confirmed: a payment to the worker's network ran (swap {kept.swap_id}) and its outcome is not "
                    f"known yet. {WHO_KNOWS}. The order stays `settling` until then. Do not pay the worker another way.")
    assert (await state(w, oid), kept.state) == ("settling", "open") and (await g.kinds(w, oid))[-1] == "settling"
    assert "Order is settling" in (await g.verify(w, oid, status=409))["detail"]
    assert "Order is settling, not disputed" in (await g.resolve(w, oid, 1, status=409))["detail"]
    assert "its outcome is not known yet" in (await g.end_held(w, oid, "returned", status=409))["detail"]
    async with w.mk() as db:         # nor does any step that asks for itself take it for a payment that was not made
        assert not await gcr.put_back(db, oid, await gcr.claim_of(db, oid), why="refused", actor="reaper")
        with pytest.raises(HTTPException) as no:
            await gcr.take_back(db, oid, "the order was cancelled")
        assert no.value.status_code == 409 and "its outcome is not known yet" in no.value.detail
        with pytest.raises(guild_settlement.Waits) as waits:
            await guild_settlement.still_held(db, await guild._load(db, oid))
        assert kept.swap_id in waits.value.why
    await g.later(w, oid, 5 * 86400)
    credits(w)
    await g.reaper(w)
    assert (await state(w, oid), g.units(w), paid_out(w)) == ("settling", units, 1), "no clock disputes it, refunds it or pays it again"
    await g.asked_again(w)                                                                    # that ledger's list says that it was paid
    assert (await g.reservation(w, oid)).reason == "paid" and await g.sweep(w) == {"settled": 1}
    assert (await g.kinds(w, oid))[-3:] == ["settling", "verified", "settled"] and (await g.says(w, oid, "verified"))["stars"] == 4
    end = await g.says(w, oid, "settled")
    assert (end["payout"], end["fee"], end["payee"], end["fx_route_id"]) == ("9.75", "0.25", WORKER, kept.swap_id) or D(end["payout"]) == D("9.75")
    order = await g.order(w, oid)
    assert (order["status"], order["fee_charged"], g.units(w), paid_out(w)) == ("settled", D("0.25"), units, 1)
    assert len(w.there.asked_for("/api/v1/federation/guild/work-credential")) == 1 and await g.sweep(w) == {}


FIRST, CREDIT, WAY_BACK = "at its first step, on this registry's ledger", "at its credit, on the other one", "on its way back, refused by the other one"
LISTS = "/api/v1/admin/fx/reservations"


async def _silent(w, oid, stopped, ask=None):
    """The payment of this order (an acceptance, or what `ask` asks for) stops here without an answer. Returns its reservation."""
    if stopped == CREDIT:
        credits(w, SILENT, SILENT, SILENT)
    else:
        w.own.script_path, w.own.script = MOVE, [SILENT] * 3
    if stopped == WAY_BACK:
        w.own.script.insert(0, None)
        w.theirs.cap = D("4")
    await (ask or g.verify)(w, oid, status=502)
    w.own.script, w.theirs.script, w.theirs.cap = [], [], D("500")
    return (await g.reservations(w, oid))[-1]


async def _closed(w, monkeypatch, ran, stopped):
    """An administrator closes it once both ledgers show that it never arrived, and its units are back in escrow."""
    letter = models.FxRouteDeadLetter.route_id == ran.swap_id
    if stopped == FIRST:
        await _write(w, models.FxRouteDeadLetter, letter, created_at=crr.utc_now() - dt.timedelta(seconds=301))
        assert (await _close(w, monkeypatch, letter))["outcome"] == "nothing_owed"
        return
    assert (await _close(w, monkeypatch, letter))["outcome"] == "refundable" and await g.sweep(w) == {}, "its units are still on their way back"
    assert (await _keeper(w))["refunded"] == 1


async def _waits(w, oid):
    return (await g.here(w, "GET", f"/api/v1/guild/orders/{oid}"))["order"]["waits_for_administrator"]


async def _no_change(_w):
    pass


async def _switch_closes(_w):
    os.environ["TREATY_GUILD_MODE"] = "closing"      # the world set it, and takes it back


MEANWHILE = {"the treaty runs": _no_change, "this side ends the treaty": lambda w: _we_wind_down(w), "the other side ends it": lambda w: _they_wind_down(w),
             "the switch is closing": _switch_closes}


@pytest.mark.parametrize("meanwhile", MEANWHILE)
@pytest.mark.parametrize("stopped", [FIRST, CREDIT, WAY_BACK])
async def test_a_payment_that_never_arrived_is_made_again_from_the_room_the_award_kept(guild_world, monkeypatch, stopped, meanwhile):
    """Also while no new room is given. The payment before it can not arrive late any more."""
    w = guild_world
    oid = await g.delivered(w)
    await MEANWHILE[meanwhile](w)
    ran = await _silent(w, oid, stopped)
    tried = w.theirs.asked_for(MOVE)[-1:]
    await _closed(w, monkeypatch, ran, stopped)
    assert g.units(w) == POSTED
    async with w.mk() as db:
        assert [ref async for ref, _why in crr.came_back(db, "a2a")] == [], "each act hears of its own payments"
    assert await g.sweep(w) == {"put_back": 1} and await state(w, oid) == "submitted"
    said = await g.says(w, oid, "payout_failed")
    assert said["moved"] == "nothing" and ran.swap_id in said["error"], said
    *over, kept = await g.reservations(w, oid)
    assert (kept.state, kept.swap_id, kept.treaty_until) == ("open", None, ran.treaty_until) and w.theirs.open_rows() == [kept.id]
    promised = ("reference", "partner_root", "partner_frame", "payee_did", "wallet_did", "amount", "currency", "reserved_amount", "reserved_currency", "cross_root")
    assert [getattr(kept, name) for name in promised] == [getattr(ran, name) for name in promised]
    if stopped == CREDIT:
        assert [(r.id, r.state, r.swap_id, r.reason) for r in over] == [
            (ran.id, "ended", None, f"closed by the ledger of {BFTD}: its room goes on as {kept.id}")] and kept.opened_at is not None
        late = w.theirs.answer("POST", MOVE, tried[0])
        assert late.status_code == 403 and f"is closed (its room goes on as {kept.id})" in late.json()["message"], late.text
    else:
        assert over == [] and kept.id == ran.id, "that ledger holds no credit that could still run"
    assert await _waits(w, oid) is None and await _queue(w) == []
    assert "stands, so it is decided as always: its poster" in (await g.end_held(w, oid, "returned", status=409))["detail"]
    assert (await g.verify(w, oid))["status"] == "settled" and g.units(w)[:4] == PAID[:4] and paid_out(w) == (1 if stopped == FIRST else 2)
    assert (await g.reservations(w, oid))[-1].reason == "paid" and w.theirs.open_rows() == [] and await g.sweep(w) == {}


@pytest.mark.parametrize("meanwhile", ["the treaty runs", "the other side ends it"])
async def test_a_ledger_of_the_version_before_keeps_no_room_for_it_and_the_order_says_so(guild_world, monkeypatch, meanwhile):
    w = guild_world
    w.theirs.lets_room_go_on = False
    oid = await g.delivered(w)
    await MEANWHILE[meanwhile](w)
    ran = await _silent(w, oid, CREDIT)
    await _closed(w, monkeypatch, ran, CREDIT)
    assert await g.sweep(w) == {"put_back": 1} and await state(w, oid) == "submitted" and g.units(w) == POSTED
    over = await g.reservation(w, oid)
    why = (f"closed by the ledger of {BFTD}: released by its frame; the payment under it never arrived, and that ledger runs a version that keeps no room "
           f"for another one")
    assert (over.state, over.swap_id, over.reason, w.theirs.open_rows()) == ("ended", None, why, [])
    assert await _waits(w, oid) == f"the room kept for it has ended ({why})" and await _queue(w) == [(oid, "guild", ["returned", "paid"])]
    said = (await g.verify(w, oid, status=409))["detail"]
    assert "keeps no room for another one" in said and ENDS_IT in said
    if meanwhile == "the treaty runs":
        assert (await g.end_held(w, oid, "paid"))["status"] == "settled" and g.units(w) == PAID
    else:
        assert "until then the bounty can only go back" in (await g.end_held(w, oid, "paid", status=409))["detail"]
        assert (await g.end_held(w, oid, "returned"))["status"] == "cancelled" and g.units(w) == GIVEN_BACK


@pytest.mark.parametrize("says", ["its room goes on as", "that ledger runs a version that keeps no room", "the treaty with its frame has ended here"])
async def test_the_question_about_a_payment_is_asked_again_when_its_answer_was_lost(guild_world, monkeypatch, says):
    """That ledger closed the room, and its next list says no more than that."""
    w, goes_on = guild_world, says.startswith("its room")
    w.theirs.lets_room_go_on = not says.startswith("that ledger")
    oid = await g.delivered(w)
    ran = await _silent(w, oid, CREDIT)

    def _and_no_answer(body):
        w.theirs.settle_list(body)
        raise SILENT
    w.theirs.script_path, w.theirs.script = LISTS, [_and_no_answer]
    with pytest.raises(fx_held_close.CloseRefused, match="gave no answer"):
        await _close(w, monkeypatch)
    await (_they_sever if says.startswith("the treaty") else g.asked_again)(w)
    assert ((over := await g.reservation(w, oid)).state, over.swap_id) == ("ended", ran.swap_id) and await g.sweep(w) == {}
    await _closed(w, monkeypatch, ran, CREDIT)
    assert await g.sweep(w) == {"put_back": 1}
    rows = await g.reservations(w, oid)
    assert rows[0].reason.startswith(f"closed by the ledger of {BFTD}: ") and says in rows[0].reason
    assert [r.state for r in rows[1:]] == (["open"] if goes_on else [])
    waits = await _waits(w, oid)
    assert (waits is None) if goes_on else (says in waits and "goes on as" not in waits), waits
    if goes_on:
        assert (await g.verify(w, oid))["status"] == "settled" and g.units(w) == PAID


async def test_no_second_payment_starts_before_the_first_one_is_closed(guild_world):
    """The room goes on with the answer of the other ledger; the units of the payment before it may still be on their way back."""
    w = guild_world
    oid = await g.delivered(w)
    ran = await _silent(w, oid, CREDIT)
    for _ in range(2):
        said = await crr.credit_of_swap(ran.swap_id)
        first, kept = await g.reservations(w, oid)
        assert (said["answer"], said["goes_on_as"], first.state, first.swap_id, kept.state) == ("not_run", kept.id, "ended", ran.swap_id, "open")
    async with w.mk() as db:
        with pytest.raises(HTTPException) as no:
            await crr.payable(db, "guild", oid, payee_did=WORKER, wallet_did=TREASURY, amount=D("9.75"), actor_did=POSTER)
        assert no.value.status_code == 409 and f"ran before (swap {ran.swap_id}) and its outcome is not known yet" in no.value.detail
        with pytest.raises(gcr.NotKnown):
            await gcr.made(db, oid)
        with pytest.raises(HTTPException, match="its outcome is not known yet"):
            await gcr.take_back(db, oid, "the order was cancelled")
    assert await state(w, oid) == "settling" and await g.sweep(w) == {} and paid_out(w) == 1


async def test_the_end_of_the_treaty_that_was_named_last_stays_known_on_a_room_that_goes_on(guild_world):
    """Right after a withdrawal that ledger may answer that its treaty winds down, and not until when."""
    w, until = guild_world, (crr.utc_now() + dt.timedelta(hours=2)).replace(microsecond=0)
    oid = await g.delivered(w)
    ran = await _silent(w, oid, CREDIT)
    w.theirs.wind_down(until)
    await g.asked_again(w)
    w.theirs.wind_down(None)
    assert (await crr.credit_of_swap(ran.swap_id))["answer"] == "not_run"
    assert [(r.state, r.treaty_until) for r in await g.reservations(w, oid)] == [("ended", until), ("open", until)]


@pytest.mark.parametrize("asked", ["before the treaty ends", "after it"])
@pytest.mark.parametrize("ending", [1, 2], ids=["the other side severs it", "its time is over"])
async def test_no_payment_is_made_from_that_room_after_the_treatys_end(guild_world, monkeypatch, ending, asked):
    w, (over, why) = guild_world, ENDINGS[ending]
    oid = await g.delivered(w)
    ran = await _silent(w, oid, CREDIT)
    if asked == "after it":
        await over(w)
    await _closed(w, monkeypatch, ran, CREDIT)
    if asked != "after it":
        await over(w)
    assert await g.sweep(w) == {"put_back": 1} and await state(w, oid) == "submitted" and g.units(w) == POSTED
    rows, severed = await g.reservations(w, oid), over is _they_sever
    # a severed treaty leaves nothing that could go on; past its time the room of delivered work stays on both ledgers until it is severed
    assert [r.state for r in rows] == (["ended"] if severed and asked == "after it" else ["ended", "ended"] if severed else ["ended", "open"])
    assert w.theirs.open_rows() == ([] if severed else [rows[-1].id])
    waits = await _waits(w, oid)
    assert waits is not None and ("has ended" in waits if severed else waits.startswith(why)) and "keeps no room" not in waits, waits
    assert ENDS_IT in (await g.verify(w, oid, status=409))["detail"] and paid_out(w) == 1
    assert await _queue(w) == [(oid, "guild", ["returned", "paid"])]
    assert (await g.end_held(w, oid, "returned"))["status"] == "cancelled" and g.units(w) == GIVEN_BACK


@pytest.mark.parametrize("stopped, when", [(FIRST, "before"), (CREDIT, "before"), (WAY_BACK, "before"), (CREDIT, "while that ledger answers")])
async def test_no_room_goes_on_that_this_registry_ended(guild_world, monkeypatch, stopped, when):
    """Its treaty is over here: what became of the payment is asked, and no room is kept for another one."""
    w, says = guild_world, crr._rows_say
    oid = await g.delivered(w)
    ran = await _silent(w, oid, stopped)

    async def _and_the_treaty_ended_here(*answer):
        await crr.end_frames([BFTD], "this frame's treaty is severed")
        return await says(*answer)
    if when == "before":
        await _we_sever(w)
    else:
        monkeypatch.setattr(crr, "_rows_say", _and_the_treaty_ended_here)
    asked = len(w.theirs.asked_for(LISTS))
    await _closed(w, monkeypatch, ran, stopped)
    if when == "before":
        assert all("renew" not in body for body in w.theirs.asked_for(LISTS)[asked:]) and w.theirs.open_rows() == []
    assert await g.sweep(w) == {"put_back": 1} and await state(w, oid) == "submitted" and g.units(w) == POSTED
    over = await g.reservation(w, oid)
    assert (over.state, over.swap_id) == ("ended", None) and "severed" in over.reason and "severed" in await _waits(w, oid)
    assert (await g.end_held(w, oid, "returned"))["status"] == "cancelled" and g.units(w) == GIVEN_BACK


async def test_a_payment_that_was_claimed_and_never_began_waits_for_its_decision_again(guild_world):
    w = guild_world
    oid = await g.delivered(w)
    async with w.mk() as db:
        await guild._claim_payment(db, oid, POSTER, {"payout": "9.75", "fee": "0.25", "payee": WORKER, "stars": 4})
        await db.commit()
    assert await g.sweep(w) == {} and await state(w, oid) == "settling", "it may begin in this moment"
    await g.later(w, oid, crr.SWAP_SECONDS + 1)
    assert await g.sweep(w) == {"put_back": 1}
    assert await g.says(w, oid, "payout_failed") == {"error": "its payment was claimed and never began", "moved": "nothing"}
    assert (await g.verify(w, oid))["status"] == "settled" and g.units(w) == PAID


async def test_a_claim_is_taken_back_only_for_the_payment_it_was_made_for(guild_world, monkeypatch):
    """Its step may have stood still while the order was claimed anew. The order is held by each question, so nothing is decided between it and what follows."""
    w, sent, held = guild_world, crr.sent, []
    oid = await g.delivered(w)

    async def claimed():
        async with w.mk() as db:
            seq = await guild._claim_payment(db, oid, POSTER, {})
            await db.commit()
        return gcr.Claim("settling", seq)

    async def stands(claim):
        async with w.mk() as db:
            why = await gcr._still(oid, claim)(db)
            assert await taken(w, "guild_work_orders", "id", oid)
            return why

    async def _sent(db, act, reference):
        held.append(await taken(w, "guild_work_orders", "id", oid))
        return await sent(db, act, reference)

    async def back(claim):
        async with w.mk() as db:
            return await gcr.put_back(db, oid, claim, why="refused", actor=POSTER)
    first = await claimed()
    monkeypatch.setattr(crr, "sent", _sent)
    assert await stands(first) is None and await back(first) and await state(w, oid) == "submitted"
    second = await claimed()
    assert "was decided in another way" in await stands(first) and not await back(first) and await state(w, oid) == "settling"
    assert await stands(second) is None and await back(second) and held == [True] * 3


async def test_a_payment_that_was_made_before_its_process_stopped_settles_the_order_as_it_was_accepted(guild_world, monkeypatch):
    w, settle = guild_world, guild._settle_paid
    oid = await g.delivered(w)
    monkeypatch.setattr(guild, "_settle_paid", _stops)
    with pytest.raises(RuntimeError):
        await g.verify(w, oid, stars=2)
    assert await state(w, oid) == "settling" and g.units(w) == PAID
    monkeypatch.setattr(guild, "_settle_paid", settle)
    assert await g.sweep(w) == {"settled": 1} and await state(w, oid) == "settled"
    assert (await g.says(w, oid, "verified"))["stars"] == 2 and (await g.kinds(w, oid)).count("settled") == 1 and g.units(w) == PAID


async def test_the_sweep_and_the_acceptance_never_both_write_the_end(guild_world, monkeypatch):
    w, pays = guild_world, guild._pay_crossing
    oid = await g.delivered(w)

    async def _pays(db, o, claim, **kw):
        crossed = await pays(db, o, claim, **kw)
        async with w.mk() as own:
            assert (await gcr.reconcile(own))["settled"] == 1
        return crossed
    monkeypatch.setattr(guild, "_pay_crossing", _pays)
    assert (await g.verify(w, oid))["status"] == "settled"
    assert await g.kinds(w, oid) == ["posted", "bid", "awarded", "submitted", "settling", "verified", "settled"]
    assert [e["event_type"] for e in w.emitter.received].count("GuildOrderSettled") == 1


async def test_the_checks_ask_about_the_poster_and_the_awards_decision_counts_at_the_payment(guild_world, monkeypatch):
    from agentvault_registry.services import regulated_transfers as rt
    w, asked, checked = guild_world, [], []
    frame_of, committed = ti._partner_frame, rt.check_commitment

    async def _frame(db, **kw):
        asked.append(kw["actor_did"])
        return await frame_of(db, **kw)

    async def _committed(db, **kw):
        checked.append((kw["sender_did"], kw["payee_did"], kw["amount"]))
        return await committed(db, **kw)
    monkeypatch.setattr(ti, "_partner_frame", _frame)
    monkeypatch.setattr(rt, "check_commitment", _committed)
    oid = await g.post(w)
    bid = await g.bid(w, oid)
    assert set(asked) == {WORKER} and checked == [], "the bid is its bidder's own act"
    asked.clear()
    await g.award(w, oid, bid)
    await g.submit(w, oid)
    assert checked == [(POSTER, WORKER, D(10))] and set(asked) == {POSTER}

    async def _no_longer(*a, **kw):
        raise HTTPException(403, detail="the poster's profile changed since")
    monkeypatch.setattr(rt, "check_commitment", _no_longer)
    assert (await g.verify(w, oid))["status"] == "settled" and set(asked) == {POSTER}, "never the escrow's own account"


# --- the treaty's end ---------------------------------------------------------------------------------------------------------------------

async def _we_wind_down(w):
    await g.winds_down_here(w)


async def _they_wind_down(w):
    w.theirs.wind_down(g._now() + dt.timedelta(days=3))
    await g.asked_again(w)


async def _we_sever(w):
    await g.severed_here(w)


async def _they_sever(w):
    w.theirs.end_treaty()
    await g.asked_again(w)


async def _their_time_is_over(w):
    w.theirs.wind_down(g._now() - dt.timedelta(seconds=1))
    await g.asked_again(w)


ENDINGS = [(_we_sever, f"the treaty with {BTD} has ended"), (_they_sever, f"the treaty with {BTD} has ended on its side"),
           (_their_time_is_over, f"the treaty with {BTD} ended at ")]


@pytest.mark.parametrize("winds_down", [_we_wind_down, _they_wind_down])
async def test_awarded_work_is_delivered_and_paid_while_the_treaty_winds_down(guild_world, winds_down):
    w = guild_world
    oid = await g.awarded(w)
    await winds_down(w)
    assert await g.sweep(w) == {} and await state(w, oid) == "awarded"
    await g.submit(w, oid)
    assert (await g.verify(w, oid))["status"] == "settled"
    # a ledger that winds down takes no move but the one that was kept room for, so its own fee stays in its reserve
    assert g.units(w) == (PAID if winds_down is _we_wind_down else (*PAID[:4], PAID[4] + PAID[5], D("0")))


async def test_a_treaty_that_winds_down_waits_for_open_work_and_then_ends_early(guild_world):
    """The licence cycle ends it before its date once nothing is open under it: not while an award stands, nor while delivered work waits."""
    w = guild_world
    oid = await g.awarded(w)
    await g.winds_down_here(w)
    for step in (g.submit, g.verify):
        said = (await _step(w, now=_settled_in(60)))[BTD]
        assert (said["state"], said["open_items"]) == (fl.TREATY_DRAINING, {"a2a": 0, "guild": 1})
        await step(w, oid)
    assert await state(w, oid) == "settled" and (await _step(w, now=_settled_in(60)))[BTD]["to"] == fl.TREATY_SEVERED


@pytest.mark.parametrize("over_first", ["theirs", "ours"])
async def test_when_both_sides_withdraw_the_earlier_end_counts(guild_world, over_first):
    w = guild_world
    oid = await g.delivered(w)
    await g.winds_down_here(w)
    w.theirs.wind_down(g._now() + (dt.timedelta(days=90) if over_first == "ours" else -dt.timedelta(minutes=1)))
    await g.asked_again(w)
    if over_first == "ours":
        await g.sql(w, "UPDATE federation_partner_opt_ins SET drain_started_at = drain_started_at - interval '30 days' WHERE partner_trust_domain = :t", t=BTD)
    said = (await g.verify(w, oid, status=409))["detail"]
    assert said.startswith(f"This payment can no longer be made: the treaty with {BTD} ended at ") and ENDS_IT in said
    assert (await g.kinds(w, oid))[-2:] == ["submitted", "payout_failed"] and g.units(w) == POSTED, "it was never claimed"


async def test_a_treaty_that_ends_while_a_payment_is_on_its_way_stops_it_and_an_administrator_ends_the_order(guild_world, monkeypatch):
    w, payout = guild_world, ti.partner_escrow_payout
    oid = await g.delivered(w)

    async def _late(db, **kw):
        await g.severed_here(w)
        return await payout(db, **kw)
    monkeypatch.setattr(ti, "partner_escrow_payout", _late)
    said = (await g.verify(w, oid, status=None)).json()["detail"]
    assert said.startswith("Nothing was paid, and the order is submitted as before: ") and ENDS_IT in said
    assert (await g.kinds(w, oid))[-2:] == ["settling", "payout_failed"] and g.units(w) == POSTED
    assert (await g.end_held(w, oid, "returned"))["status"] == "cancelled" and g.units(w) == GIVEN_BACK


@pytest.mark.parametrize("ends, why", ENDINGS)
async def test_at_the_treatys_end_undelivered_work_ends_and_delivered_work_keeps_its_bounty_in_escrow(guild_world, ends, why):
    w = guild_world
    undone, done, argued, waiting = await g.awarded(w), await g.delivered(w), await g.disputed(w), await g.post(w)
    bid = await g.bid(w, waiting)
    assert await _queue(w) == [], "as long as a room can pay them"
    await ends(w)
    assert {oid for oid, _act, _endings in await _queue(w)} == {done, argued}, "undelivered work waits for no administrator"
    assert await g.sweep(w) == {"returned": 1, "withdrawn": 1}
    end = await g.says(w, undone, "cancelled")
    assert await state(w, undone) == "cancelled" and w.own.out_of(undone) == {POSTER: D(10)} and (end["via"], end["from"]) == ("treaty_ended", "awarded")
    assert end["reason"].startswith(why) and end["reason"].endswith(", and the work was not handed in: the bounty returned")
    assert (await g.row(w, "guild_bids", "id", bid))["status"] == "withdrawn" and await state(w, waiting) == "open"
    gone = await g.says(w, waiting, "bid_withdrawn")
    assert (gone["bid_id"], gone["bidder"]) == (bid, WORKER) and gone["why"].startswith(why)
    said = (await g.verify(w, done, status=None)).json()["detail"]
    assert ENDS_IT in said, said
    assert ENDS_IT not in said or "a treaty with that network runs" in said
    assert "needs a treaty that runs" in (await g.resolve(w, argued, 0.5, status=409))["detail"]
    for oid in (done, argued):
        await g.later(w, oid, 60 * 86400)
        await g.sql(w, "UPDATE guild_work_orders SET submitted_at = submitted_at - interval '60 days' WHERE id = :o", o=oid)
    await g.reaper(w)
    assert (await state(w, done), await state(w, argued)) == ("submitted", "disputed") and w.own.out_of(done) == w.own.out_of(argued) == {}
    assert paid_out(w) == 0 and w.theirs.accounts[WORKER] == 0 and await g.sweep(w) == {}
    assert len(w.theirs.open_rows()) == (2 if ends is _their_time_is_over else 0), "room that was kept for delivered work is not given up by a date"


async def test_a_refusal_after_a_restart_is_no_end(guild_world):
    """Their ledger was not told yet how the treaty stands: the work is neither returned nor held, and its payment is asked for again."""
    w = guild_world
    undone, done, waiting = await g.awarded(w), await g.delivered(w), await g.post(w)
    await g.bid(w, waiting)
    w.theirs.treaty, w.theirs.why = "unknown", "this TEG's copy of its registry's lists is older than 90 seconds"
    await g.asked_again(w)
    assert await g.sweep(w) == {} and (await state(w, undone), await state(w, waiting)) == ("awarded", "open")
    said = (await g.verify(w, done, status=409))["detail"]
    assert "older than 90 seconds" in said and ENDS_IT not in said and await state(w, done) == "submitted"
    assert "stands, so it is decided as always: its poster" in (await g.end_held(w, done, "returned", status=409))["detail"]
    w.theirs.treaty, w.theirs.why = "active", None
    assert (await g.verify(w, done))["status"] == "settled"


async def test_while_the_switch_is_off_the_sweep_only_writes_down_what_became_of_a_payment(guild_world, monkeypatch):
    w, settle = guild_world, guild._settle_paid
    undone, paid, never, waiting = await g.awarded(w), await g.delivered(w), await g.delivered(w), await g.post(w)
    await g.bid(w, waiting)
    monkeypatch.setattr(guild, "_settle_paid", _stops)
    with pytest.raises(RuntimeError):
        await g.verify(w, paid)
    monkeypatch.setattr(guild, "_settle_paid", settle)
    async with w.mk() as db:
        await guild._claim_payment(db, never, POSTER, {"payout": "9.75", "fee": "0.25", "payee": WORKER, "stars": 4})
        await db.commit()
    await g.later(w, never, crr.SWAP_SECONDS + 1)
    await g.severed_here(w)
    monkeypatch.setenv("TREATY_GUILD_MODE", "off")
    asked, units = (len(w.theirs.asked), len(w.there.asked)), g.units(w)
    assert await g.sweep(w) == {"settled": 1, "put_back": 1}
    assert [await state(w, o) for o in (undone, paid, never, waiting)] == ["awarded", "settled", "submitted", "open"]
    assert g.units(w) == units and (len(w.theirs.asked), len(w.there.asked)) == asked, "nothing moved, and nobody was asked"
    monkeypatch.setenv("TREATY_GUILD_MODE", "closing")
    assert await g.sweep(w) == {"returned": 1, "withdrawn": 1} and await state(w, undone) == "cancelled"


async def test_a_poster_who_accepted_is_not_silent_because_the_payment_was_refused(guild_world, monkeypatch):
    """A delivery without a word from its poster is disputed after a week. Who accepted it and could not pay has given one, and while the switch is off
    nobody can."""
    w = guild_world
    tried, alone = await g.delivered(w), await g.delivered(w)
    w.theirs.cap = D("4")
    await g.verify(w, tried, status=409)
    for oid in (tried, alone):
        await g.sql(w, "UPDATE guild_work_orders SET submitted_at = submitted_at - interval '8 days' WHERE id = :o", o=oid)
    monkeypatch.setenv("TREATY_GUILD_MODE", "off")
    await g.reaper(w)
    assert (await state(w, tried), await state(w, alone)) == ("submitted", "submitted")
    monkeypatch.setenv("TREATY_GUILD_MODE", "closing")
    await g.reaper(w)
    assert (await state(w, tried), await state(w, alone)) == ("submitted", "disputed")
    await g.later(w, tried, 8 * 86400)
    await g.reaper(w)
    assert await state(w, tried) == "disputed", "a week after the last try it is a silent poster's"


REFUSED_BEFORE = {
    "its worker's registry is not active here": "UPDATE peer_registries SET status = 'SUSPENDED' WHERE trust_domain = :t",
    "its worker's registry was not checked lately": "UPDATE peer_registries SET licence_checked_at = now() - interval '2 days' WHERE trust_domain = :t",
    "its card is not here": "UPDATE peer_registries SET cached_registry_card = NULL WHERE trust_domain = :t"}


@pytest.mark.parametrize("why", REFUSED_BEFORE)
async def test_a_payment_refused_before_it_began_is_on_the_orders_trail_too(guild_world, why):
    """Nothing is claimed for it, so only the refused acceptance itself says that the poster gave its word."""
    w = guild_world
    tried, alone = await g.delivered(w), await g.delivered(w)
    await g.sql(w, REFUSED_BEFORE[why], t=BFTD)
    said = (await g.verify(w, tried, status=None)).json()["detail"]
    assert await g.kinds(w, tried) == ["posted", "bid", "awarded", "submitted", "payout_failed"] and await state(w, tried) == "submitted"
    assert (await g.trail(w, tried))[-1] == ("payout_failed", POSTER, {"error": said.rstrip(".")[:300], "moved": "nothing"})
    for oid in (tried, alone):
        await g.sql(w, "UPDATE guild_work_orders SET submitted_at = submitted_at - interval '8 days' WHERE id = :o", o=oid)
    await g.reaper(w)
    assert (await state(w, tried), await state(w, alone)) == ("submitted", "disputed")


async def test_a_refused_payment_is_written_on_a_delivered_orders_trail_only(guild_world):
    """The order may have been decided while the payment was asked for, and a preview asks for nobody."""
    w = guild_world
    oid, waits = await g.disputed(w), await g.delivered(w)
    before = await g.kinds(w, oid)
    await g.sql(w, REFUSED_BEFORE["its card is not here"], t=BFTD)
    async with w.mk() as db:
        await gcr._refused(db, oid, "no", POSTER)
        await gcr._refused(db, "gwo_000000000000000000000000", "no", POSTER)
        with pytest.raises(HTTPException, match="signed registry card is missing"):
            await gcr.payable(db, await g.order(w, waits), amount=D("9.75"), actor_did=POSTER, noted=False)
    assert await g.kinds(w, oid) == before and (await g.kinds(w, waits))[-1] == "submitted"


async def test_a_trail_that_can_not_be_written_hides_no_refusal(guild_world, monkeypatch):
    w = guild_world
    oid = await g.delivered(w)
    await g.sql(w, REFUSED_BEFORE["its card is not here"], t=BFTD)
    monkeypatch.setattr(guild, "_audit", _stops)
    assert "signed registry card is missing" in (await g.verify(w, oid, status=409))["detail"] and (await g.kinds(w, oid))[-1] == "submitted"


async def test_while_this_registrys_own_ledger_does_not_answer_no_award_ends(guild_world):
    """A refund is claimed before its units move, so the sweep asks the ledger first."""
    w = guild_world
    oid = await g.awarded(w)
    await g.severed_here(w)
    w.own.readable = False
    assert await g.sweep(w) == {} and await state(w, oid) == "awarded"
    w.own.readable = True
    assert await g.sweep(w) == {"returned": 1} and g.units(w) == GIVEN_BACK


async def test_an_emergency_withdrawal_stops_a_payment_before_the_first_unit_leaves(guild_world):
    """From the moment it is made, not from the sever on."""
    w = guild_world
    oid = await g.delivered(w)
    await g._withdraw(w, reason="at once", emergency=True)
    said = (await g.verify(w, oid, status=None)).json()["detail"]
    assert ENDS_IT in said and await state(w, oid) == "submitted" and g.units(w) == POSTED and paid_out(w) == 0


async def test_a_hand_in_after_the_award_ended_is_refused(guild_world):
    w = guild_world
    oid = await g.awarded(w)
    w.theirs.end_treaty()
    await g.asked_again(w)
    await g.reaper(w)
    assert "Order is cancelled" in (await g.submit(w, oid, status=409))["detail"] and g.units(w) == GIVEN_BACK


async def test_of_a_hand_in_and_the_end_of_its_award_in_the_same_moment_one_counts(guild_world, monkeypatch):
    w, deliver = guild_world, guild._deliver
    late, early = await g.awarded(w), await g.delivered(w)

    async def _late(db, oid, *a):
        await g.sql(w, "UPDATE guild_work_orders SET status = 'cancelled' WHERE id = :o", o=oid)
        return await deliver(db, oid, *a)
    monkeypatch.setattr(guild, "_deliver", _late)
    assert (await g.submit(w, late, status=409))["detail"] == "The order is no longer awarded; nothing was handed in"
    assert await state(w, late) == "cancelled" and (await g.kinds(w, late))[-1] == "awarded"
    async with w.mk() as db:
        with pytest.raises(HTTPException) as no:
            await gcr._return(db, early, "the treaty is over")
    assert "The order changed in this moment" in no.value.detail and await state(w, early) == "submitted" and w.own.out_of(early) == {}


async def test_under_a_new_treaty_a_withdrawn_bid_is_placed_again_with_its_new_terms(guild_world):
    w = guild_world
    oid, over = await g.post(w), await g.post(w)
    bid, other = await g.bid(w, oid, price=9), await g.bid(w, over)
    mine = (await g.here(w, "POST", f"/api/v1/guild/orders/{oid}/bids", {"price": 8}, agent=NEIGHBOUR))["bid_id"]
    await g.here(w, "POST", f"/api/v1/guild/orders/{over}/cancel", {"reason": "not needed any more"})
    was = await g.row(w, "guild_bids", "id", bid)
    await g.severed_here(w)
    assert await g.sweep(w) == {"withdrawn": 1}
    assert (await g.row(w, "guild_bids", "id", mine))["status"] == "open", "a bid of this network stands"
    assert (await g.row(w, "guild_bids", "id", other))["status"] == "open" and "bid_withdrawn" not in await g.kinds(w, over), "that order is over"
    assert "not open" in (await g.award(w, oid, bid, status=404))["detail"]
    await g.a_new_treaty(w)
    assert await g.bid(w, oid, price=7, pitch="again", payee_did=g.FIRM, payee_org_id="org-there") == bid
    row = await g.row(w, "guild_bids", "id", bid)
    assert (row["status"], row["price"], row["pitch"], row["home_root"]) == ("open", D(7), "again", BTD)
    assert (was["payee_did_hint"], row["payee_did_hint"], row["on_behalf_of_org_id"]) == (None, g.FIRM, "org-there") and row["created_at"] > was["created_at"]
    assert "already has a live bid" in (await g.bid(w, oid, price=6, status=409))["detail"]
    assert "award version 2" in (await g.award(w, oid, bid, status=409))["detail"]     # 91-BD: placed again, it is another version
    assert (await g.award(w, oid, bid, bid_version=2))["status"] == "awarded"


async def test_an_award_that_ends_for_its_own_reason_gives_the_room_back(guild_world):
    """The poster takes the order back after the work deadline, or it lapses."""
    w = guild_world
    for back in ("poster", "lapse"):
        oid = await g.awarded(w)
        await g.sql(w, "UPDATE guild_work_orders SET deadline = now() - interval '30 days', awarded_at = now() - interval '40 days' WHERE id = :o", o=oid)
        if back == "poster":
            await g.here(w, "POST", f"/api/v1/guild/orders/{oid}/cancel", {"reason": "no word from the worker"})
        else:
            await g.reaper(w)
        kept = await g.reservation(w, oid)
        assert await state(w, oid) == "cancelled" and kept.state == "ended" and kept.reason, back
        await g.sweep(w)
        assert w.theirs.open_rows() == [] and g.units(w) == GIVEN_BACK, back


# --- an administrator's split -------------------------------------------------------------------------------------------------------------

# of 10 ECU the worker gets 6 (3 BCU, 0.015 of it a fee there) and the poster 4; a ruling takes no fee here
SPLIT = (D("1000"), D("994"), D("5006"), D("2.985"), D("4997"), D("0.015"))


async def _record(w, oid):
    row = await g.row(w, "disputes", "guild_order_id", oid)
    return row["status"], row["ruling"], row["ruled_by"]


async def test_a_split_pays_the_workers_part_under_the_treaty_and_gives_the_rest_back(guild_world):
    w = guild_world
    oid = await g.disputed(w)
    kept = await g.reservation(w, oid)
    said = await g.resolve(w, oid, 0.6)
    assert (said["status"], said["rail"], said["worker_paid"], said["poster_refunded"]) == ("settled", "treaty", 6.0, 4.0), said
    assert g.units(w) == SPLIT and w.own.out_of(oid) == {POSTER: D(4)} and (await g.reservation(w, oid)).id == kept.id
    order, end = await g.order(w, oid), await g.says(w, oid, "settled")
    assert (order["resolved_worker_amt"], order["resolved_poster_amt"]) == (D(6), D(4))
    assert end["rail"] == "treaty" and end["cross_root"] == order["cross_root"] and end["reservation_id"] == kept.id and end["fx_route_id"]
    paid = await g.reservation(w, oid)
    assert (await _record(w, oid))[0] == "CLOSED" and paid.swap_amount == D(6) and order["payout_transfer_id"] == paid.swap_id
    assert "is settled" in (await g.resolve(w, oid, 0.6, status=409))["detail"]
    async with w.mk() as db:         # its room did what it was kept for, and what it paid is no part of the bounty any more
        assert await gcr.lost(db, order) is None and await guild_settlement.still_held(db, order) == D(4)


@pytest.mark.parametrize("share, units", [(0, GIVEN_BACK), (1, (D("1000"), D("990"), D("5010"), D("4.975"), D("4995"), D("0.025")))])
async def test_a_split_that_gives_one_side_everything(guild_world, share, units):
    w = guild_world
    oid = await g.disputed(w)
    await g.resolve(w, oid, share)
    assert g.units(w) == units and await state(w, oid) == "settled" and paid_out(w) == share
    await g.sweep(w)
    assert w.theirs.open_rows() == [] and (await g.reservation(w, oid)).state == "ended", "the room is given back with it"


async def test_a_split_whose_payment_is_refused_is_taken_back(guild_world):
    w = guild_world
    oid = await g.disputed(w)
    w.theirs.cap = D("2")
    said = (await g.resolve(w, oid, 0.6, status=409))["detail"]
    assert said.startswith("Nothing was paid, and the order is disputed as before: ") and await state(w, oid) == "disputed"
    assert (await g.kinds(w, oid))[-2:] == ["resolving", "payout_failed"] and g.units(w) == POSTED and w.own.out_of(oid) == {}
    assert (await _record(w, oid))[0] == "OPEN"
    w.theirs.cap = D("500")
    await g.resolve(w, oid, 0.6)
    assert g.units(w) == SPLIT


async def test_a_split_that_can_not_be_paid_now_is_refused_before_it_is_claimed(guild_world, monkeypatch):
    w = guild_world
    oid = await g.disputed(w)
    monkeypatch.setenv("TREATY_GUILD_MODE", "off")
    assert "switched off on this registry (TREATY_GUILD_MODE)" in (await g.resolve(w, oid, 0.6, status=None)).json()["detail"]
    assert await state(w, oid) == "disputed" and "resolving" not in await g.kinds(w, oid) and g.units(w) == POSTED
    assert (await g.reservation(w, oid)).last_refusal is None, "a ruling is asked about as often as its ruler likes: no payment waits for it"
    await g.resolve(w, oid, 0)
    assert g.units(w) == GIVEN_BACK, "what stays on this network needs no switch"


@pytest.mark.parametrize("meanwhile", ["it was taken back", "another share was decided"])
async def test_a_split_that_stood_still_pays_nothing_once_it_was_decided_anew(guild_world, monkeypatch, meanwhile):
    """Its process goes on after another one has finished the same split without a payment."""
    w, pay_split = guild_world, guild._pay_split
    oid = await g.disputed(w)

    async def stands_still_with(share):
        stood = []

        async def _stands(db, o, claim, *, actor):
            stood.append((o, claim))
            raise RuntimeError("it stands still between its claim and its payment")
        monkeypatch.setattr(guild, "_pay_split", _stands)
        with pytest.raises(RuntimeError):
            await g.resolve(w, oid, share)
        monkeypatch.setattr(guild, "_pay_split", pay_split)
        return stood[0]
    o, claim = await stands_still_with(0.6)
    await g.later(w, oid, 3600)             # so long that the split is asked for again
    w.theirs.cap = D("2")
    assert "the order is disputed as before" in (await g.resolve(w, oid, 0.6, status=409))["detail"]
    w.theirs.cap = D("500")
    if meanwhile == "another share was decided":
        await stands_still_with(0.2)
    async with w.mk() as db:
        with pytest.raises(HTTPException) as no:
            await guild._pay_split(db, o, claim, actor="admin:1")
    assert no.value.status_code == 409 and "was decided in another way" in no.value.detail
    assert g.units(w) == POSTED and w.own.out_of(oid) == {}
    await g.later(w, oid, 3600)
    await g.resolve(w, oid, 0.2)
    assert g.units(w) == (D("1000"), D("998"), D("5002"), D("0.995"), D("4999"), D("0.005")), "2 of 10 ECU, as the split that counts gave them"


async def test_a_split_whose_payment_nobody_knows_waits_and_is_finished_by_the_registry(guild_world, monkeypatch):
    w, payout, sent = guild_world, ti.partner_escrow_payout, []

    async def _payout(db, **kw):
        sent.append(kw["amount"])
        return await payout(db, **kw)
    monkeypatch.setattr(ti, "partner_escrow_payout", _payout)
    oid = await g.disputed(w)
    credits(w, lost_after(w.theirs), SILENT, SILENT)
    said = (await g.resolve(w, oid, 0.6, status=502))["detail"]
    assert said.endswith(f"and its outcome is not known yet. {WHO_KNOWS}."), said
    assert await state(w, oid) == "resolving" and w.own.out_of(oid) == {}, "the poster's part waits for the worker's"
    credits(w)
    await g.resolve(w, oid, 0.6, status=502)
    await g.later(w, oid, 86400)
    await g.reaper(w)
    assert await state(w, oid) == "resolving" and paid_out(w) == 1
    swap_id = (await g.reservation(w, oid)).swap_id
    assert (await _item(w, oid, "held"))["reason_text"] == (f"The order is split, and its payout is not confirmed yet: a payment to the worker's network ran (swap {swap_id}) "
                                                    f"and its outcome is not known yet. {WHO_KNOWS}")
    await g.asked_again(w)
    await g.reaper(w)
    assert await state(w, oid) == "settled" and w.own.out_of(oid) == {POSTER: D(4)} and paid_out(w) == 1 and w.theirs.accounts[WORKER] == D("2.985")
    assert sent == [D(6)], "a payment that was made is not asked for again"
    assert (await _record(w, oid))[0] == "CLOSED"


# --- a ruling whose payment never arrived --------------------------------------------------------------------------------------------------

async def _rule(w, record, ruling, share):
    """The administrators' ruling on a dispute record."""
    async with w.mk() as db:
        return await admin.update_dispute_ruling_endpoint(record, ruling=None, db=db, current_admin=SimpleNamespace(id=g.ADMIN, email="admin@example.org"),
                                                          body=admin.DisputeRulingIn(ruling=ruling, worker_share=share, note="as I see it"))


async def _ruled_and_never_paid(w, monkeypatch, ruling="IN_FAVOR_OF_COMPLAINANT", share=0.6):
    """Ruled on while nobody knew what became of its payment, which never arrived. Returns the order and its dispute record."""
    oid = await g.disputed(w)
    record = (await g.row(w, "disputes", "guild_order_id", oid))["id"]

    async def _ask(w, _oid, status):
        said = (await _rule(w, record, ruling, share))["compensation"]["guild"]
        assert said["order_status"] == "resolving" and said["split"].endswith(f"its outcome is not known yet. {WHO_KNOWS}."), said
    ran = await _silent(w, oid, CREDIT, _ask)
    await _closed(w, monkeypatch, ran, CREDIT)
    assert await g.sweep(w) == {"put_back": 1} and await state(w, oid) == "disputed" and g.units(w) == POSTED
    return oid, record


async def _item(w, oid, *kinds):
    """The order's one line in the administrators' queue, or its one line of these kinds."""
    async with w.mk() as db:
        (one,) = [i for i in (await dispute_queue.queue(db))["items"] if i.get("guild_order_id") == oid and (not kinds or i["kind"] in kinds)]
    return one


async def _as_the_act(w, oid, share, **kw):
    return await g.end_held(w, oid, "paid", **kw)


@pytest.mark.parametrize("ruling, share, units", [("IN_FAVOR_OF_COMPLAINANT", 0.6, SPLIT),
                                                  ("IN_FAVOR_OF_DEFENDANT", 1, (D("1000"), D("990"), D("5010"), D("4.975"), D("4995"), D("0.025")))])
@pytest.mark.parametrize("pays", [_as_the_act, g.resolve], ids=["the act", "the same split"])
async def test_a_ruling_whose_payment_never_arrived_stands_and_counts_once(guild_world, monkeypatch, pays, ruling, share, units):
    w, counted = guild_world, _judged(monkeypatch)
    oid, record = await _ruled_and_never_paid(w, monkeypatch, ruling, share)
    assert counted == [oid]
    one, why = await _item(w, oid), f"it was ruled on (dispute #{record}), and the payment to the worker never arrived"
    assert (one["kind"], one["treaty_act"], one["endings"]) == ("held", "guild", ["paid"]) and one["ruled"] == {"dispute_id": record, "worker_share": str(share)}
    assert one["reason_text"] == f"The work was delivered, and an administrator ends the order: {why}" and await _waits(w, oid) == why
    async with w.mk() as db:
        with pytest.raises(dispute_queue.QueueRefused, match="that ruling stands: only its payment is made again"):
            await dispute_queue.file_record(db, "guild", oid)
    with pytest.raises(HTTPException, match="is already closed"):
        await _rule(w, record, ruling, share)
    said = (await g.resolve(w, oid, 0.5, status=409))["detail"]
    assert f"was ruled on (dispute #{record}) with a worker's share of {share}, and that ruling stands" in said, said
    assert "its worker is paid as it was ruled" in (await g.end_held(w, oid, "returned", status=409))["detail"]
    assert await state(w, oid) == "disputed" and g.units(w) == POSTED
    assert (await pays(w, oid, share))["status"] == "settled" and g.units(w) == units
    assert await _record(w, oid) == ("CLOSED", ruling, g.ADMIN) and counted == [oid] and await _queue(w) == [], "one record, ruled on once"


@pytest.mark.parametrize("ending", ["returned", "paid"])
async def test_a_ruling_that_was_not_paid_before_the_treaty_ended(guild_world, monkeypatch, ending):
    """Its room is gone with the treaty, so both endings are open again: the bounty goes back, or a new treaty pays it as it was ruled."""
    w, counted = guild_world, _judged(monkeypatch)
    oid, record = await _ruled_and_never_paid(w, monkeypatch)
    await _they_sever(w)
    one = await _item(w, oid)
    assert one["endings"] == ["returned", "paid"] and one["ruled"]["dispute_id"] == record and "never arrived; the room kept for it has ended" in one["reason_text"]
    assert "until then the bounty can only go back" in (await g.end_held(w, oid, "paid", status=409))["detail"]
    if ending == "paid":
        await g.a_new_treaty(w)
    assert (await g.end_held(w, oid, ending))["status"] == "settled" and g.units(w) == (SPLIT if ending == "paid" else GIVEN_BACK)
    assert counted == [oid] and (await _record(w, oid))[1] == "IN_FAVOR_OF_COMPLAINANT"


@pytest.mark.parametrize("meanwhile", [m for m in MEANWHILE if m != "the treaty runs"])
async def test_a_ruling_is_paid_from_the_room_the_award_kept_while_nothing_new_may_start(guild_world, monkeypatch, meanwhile):
    w = guild_world
    oid, _record_id = await _ruled_and_never_paid(w, monkeypatch)
    await MEANWHILE[meanwhile](w)
    kept = (await g.reservations(w, oid))[-1]
    assert (await _item(w, oid))["endings"] == ["paid"] and (await g.end_held(w, oid, "paid"))["status"] == "settled"
    assert (await g.reservations(w, oid))[-1].id == kept.id and g.units(w)[:4] == SPLIT[:4]
    async with w.mk() as db:
        assert await gcr.ruled(db, await guild._load(db, oid)) is None, "it is paid"


async def test_a_ruling_whose_payment_is_refused_is_not_written(guild_world):
    """So its dispute stays open, and the next ruling on it may give another share."""
    w = guild_world
    oid = await g.disputed(w)
    record = (await g.row(w, "disputes", "guild_order_id", oid))["id"]
    w.theirs.cap = D("4")
    with pytest.raises(HTTPException, match="Nothing was paid, and the order is disputed as before"):
        await _rule(w, record, "IN_FAVOR_OF_DEFENDANT", 1)
    assert await _record(w, oid) == ("OPEN", None, None) and "resolving" in await g.kinds(w, oid)
    assert (await _item(w, oid))["kind"] == "dispute" and await _waits(w, oid) is None
    w.theirs.cap = D("500")
    assert (await _rule(w, record, "IN_FAVOR_OF_COMPLAINANT", 0.6))["compensation"]["guild"]["order_status"] == "settled" and g.units(w) == SPLIT


async def test_the_share_of_a_ruling_is_its_own_whatever_was_tried_since(guild_world, monkeypatch):
    w = guild_world
    oid, record = await _ruled_and_never_paid(w, monkeypatch)
    async with w.mk() as db:
        await guild._audit(db, oid, await guild._next_seq(db, oid), "resolving", POSTER, {"via": "treaty_held", "worker_share": "0"})
        await db.commit()
        assert await gcr.ruled(db, await guild._load(db, oid)) == (record, D("0.6"))


async def test_a_ruling_is_paid_again_until_its_payment_arrives(guild_world, monkeypatch):
    w, counted = guild_world, _judged(monkeypatch)
    oid, record = await _ruled_and_never_paid(w, monkeypatch)

    async def _ask(w, oid, status):
        assert "its outcome is not known yet" in (await g.end_held(w, oid, "paid", status=status))["detail"]
    ran = await _silent(w, oid, CREDIT, _ask)
    await _closed(w, monkeypatch, ran, CREDIT)
    assert await g.sweep(w) == {"put_back": 1} and (await _item(w, oid))["ruled"] == {"dispute_id": record, "worker_share": "0.6"}
    credits(w, lost_after(w.theirs), SILENT, SILENT)
    await _ask(w, oid, 502)
    credits(w)
    await g.later(w, oid, 86400)
    await g.asked_again(w)
    await g.reaper(w)
    assert await state(w, oid) == "settled" and counted == [oid] and [r.reason for r in await g.reservations(w, oid)][-1] == crr.PAID
    assert g.units(w)[:4] == SPLIT[:4], "that network's own fee stays in its reserve when the answer was lost; the worker has its part"


async def test_a_dispute_nobody_ruled_on_is_decided_anew_when_its_payment_never_arrived(guild_world, monkeypatch):
    """The Guild's own split writes its ruling when it was paid, so nothing counts yet and any share can follow."""
    w, counted = guild_world, _judged(monkeypatch)
    oid = await g.disputed(w)
    ran = await _silent(w, oid, CREDIT, lambda w, oid, status: g.resolve(w, oid, 1, status=status))
    await _closed(w, monkeypatch, ran, CREDIT)
    assert await g.sweep(w) == {"put_back": 1} and (await _item(w, oid))["kind"] == "dispute" and await _waits(w, oid) is None and counted == []
    assert "its dispute is ruled on" in (await g.end_held(w, oid, "paid", status=409))["detail"]
    await g.resolve(w, oid, 0.6)
    assert g.units(w) == SPLIT and len(counted) == 1


async def test_an_order_of_this_network_gets_its_new_record_as_before(guild_world, monkeypatch):
    w = guild_world
    oid, record = await _ruled_and_never_paid(w, monkeypatch)
    await g.sql(w, "UPDATE guild_work_orders SET cross_root = NULL WHERE id = :o", o=oid)
    async with w.mk() as db:
        assert await gcr.ruled(db, await guild._load(db, oid)) is None and await dispute_queue.file_record(db, "guild", oid) > record


async def test_a_split_after_the_treatys_end_gives_the_poster_everything_or_waits_for_a_new_treaty(guild_world):
    w = guild_world
    first, second = await g.disputed(w), await g.disputed(w)
    await g.severed_here(w)
    await g.sweep(w)
    assert "a split that gives the worker something needs a treaty that runs" in (await g.resolve(w, first, 0.6, status=409))["detail"]
    await g.resolve(w, second, 0)
    assert w.own.out_of(second) == {POSTER: D(10)} and await state(w, first) == "disputed"
    await g.a_new_treaty(w)
    await g.resolve(w, first, 0.6)
    assert [r.state for r in await g.reservations(w, first)] == ["ended", "ended"] and w.own.out_of(first) == {POSTER: D(4)}
    assert w.theirs.accounts[WORKER] == D("2.985") and (await g.reservations(w, first))[-1].reserved_amount == D("5.25"), "room for the whole bounty, as at the award"


async def test_a_split_of_an_order_without_any_room_is_given_its_own(guild_world):
    w = guild_world
    oid = await g.disputed(w)
    await g.sql(w, "DELETE FROM cross_root_reservations WHERE reference = :o", o=oid)
    await g.resolve(w, oid, 0.6)
    assert await state(w, oid) == "settled" and g.units(w) == SPLIT and (await g.reservation(w, oid)).reason == crr.PAID


# --- an administrator ends delivered work ---------------------------------------------------------------------------------------------------

async def _queue(w):
    async with w.mk() as db:
        return [(i["id"], i["treaty_act"], i["endings"]) for i in (await dispute_queue.queue(db))["items"] if i["kind"] == "held"]


def _said(w, kind) -> dict:
    """What the one event of this kind holds. What the administrator typed is on the order's record, in no event."""
    assert "the treaty is over" not in repr(w.emitter.received)
    (event,) = [e["data"] for e in w.emitter.received if e.get("event_type") == kind]
    return event


def _judged(monkeypatch) -> list:
    """The records whose ruling counted for or against somebody."""
    counted, outcome = [], crud_disputes.reputation_manager.record_dispute_outcome

    async def _outcome(db, dispute):
        counted.append(dispute.guild_order_id)
        return await outcome(db, dispute)
    monkeypatch.setattr(crud_disputes.reputation_manager, "record_dispute_outcome", _outcome)
    return counted


@pytest.mark.parametrize("ends, _why", ENDINGS)
@pytest.mark.parametrize("work", [g.delivered, g.disputed])
async def test_delivered_work_goes_back_to_its_poster_by_an_administrators_act(guild_world, monkeypatch, ends, _why, work):
    w, counted = guild_world, _judged(monkeypatch)
    oid = await work(w)
    was = await state(w, oid)
    assert await _queue(w) == []
    await ends(w)
    await g.sweep(w)
    assert await _queue(w) == [(oid, "guild", ["returned", "paid"])]
    said = await g.end_held(w, oid, "returned")
    assert (said["ok"], said["act"], said["reference"], said["ending"]) == (True, "guild", oid, "returned")
    assert g.units(w) == GIVEN_BACK and paid_out(w) == 0 and await _queue(w) == []
    if was == "submitted":
        end = await g.says(w, oid, "cancelled")
        assert (end["via"], end["reason"], end["from"]) == ("treaty_held", "the treaty is over", "submitted") and said["dispute"] is None
        assert set(event := _said(w, "GuildOrderCancelled")) == {"refund", "via"} and event["via"] == "treaty_held"
    else:
        assert (await g.says(w, oid, "resolving"))["via"] == "treaty_held" and await _record(w, oid) == ("CLOSED", "DISMISSED", g.ADMIN)
    assert counted == [], "the work was not judged"
    assert "only delivered work that nobody can pay is ended here" in (await g.end_held(w, oid, "returned", status=409))["detail"]


@pytest.mark.parametrize("work", [g.delivered, g.disputed])
async def test_delivered_work_is_paid_by_an_administrators_act_once_a_new_treaty_runs(guild_world, monkeypatch, work):
    w, partner_frame, asked, counted = guild_world, ti._partner_frame, [], _judged(monkeypatch)

    async def _asked(db, **kw):
        asked.append(kw["actor_did"])
        return await partner_frame(db, **kw)
    oid = await work(w)
    was = await state(w, oid)
    await g.sql(w, "UPDATE guild_work_orders SET cross_root = jsonb_set(cross_root, '{treaty}', '\"an older one\"') WHERE id = :o", o=oid)
    monkeypatch.setattr(ti, "_partner_frame", _asked)
    await g.severed_here(w)
    await g.sweep(w)
    assert "can be paid once a treaty with that network runs" in (await g.end_held(w, oid, "paid", status=409))["detail"]
    assert await state(w, oid) == was and g.units(w) == POSTED and len(await g.reservations(w, oid)) == 1
    await g.a_new_treaty(w)
    assert (await g.end_held(w, oid, "paid"))["status"] == "settled"
    whole = (D("1000"), D("990"), D("5010"), D("4.975"), D("4995"), D("0.025"))
    assert g.units(w) == (PAID if was == "submitted" else whole) and [r.state for r in await g.reservations(w, oid)] == ["ended", "ended"]
    end = await g.says(w, oid, "settled")
    assert "verified" not in await g.kinds(w, oid) and end["fx_route_id"] and counted == [], "nobody rated the work"
    assert set(asked) == {WORKER, POSTER}, "whether a treaty runs is asked about the worker, its payment about whose units they are: nothing about who decided"
    assert end["cross_root"] == (await g.order(w, oid))["cross_root"] and end["cross_root"]["treaty"] != "an older one"
    if was == "submitted":
        assert (end["via"], end["reason"]) == ("treaty_held", "the treaty is over") and w.there.asked_for("/api/v1/federation/guild/work-credential") == []
        event = _said(w, "GuildOrderSettled")
        assert event["via"] == "treaty_held" and "reason" not in event and event["fx_route_id"] == end["fx_route_id"]
    else:
        assert await _record(w, oid) == ("CLOSED", "DISMISSED", g.ADMIN) and "note" not in _said(w, "GuildOrderResolved")


@pytest.mark.parametrize("work", [g.delivered, g.disputed])
async def test_an_administrators_payment_that_nobody_knows_is_finished_by_the_registry(guild_world, monkeypatch, work):
    w, counted = guild_world, _judged(monkeypatch)
    oid = await work(w)
    was = await state(w, oid)
    await g.severed_here(w)
    await g.sweep(w)
    await g.a_new_treaty(w)
    credits(w, lost_after(w.theirs), SILENT, SILENT)
    assert "its outcome is not known yet" in (await g.end_held(w, oid, "paid", status=502))["detail"]
    assert "its outcome is not known yet" in (await g.end_held(w, oid, "returned", status=409))["detail"]
    assert await state(w, oid) == {"submitted": "settling", "disputed": "resolving"}[was]
    credits(w)
    await g.later(w, oid, 86400)
    await g.asked_again(w)
    await g.reaper(w)
    assert await state(w, oid) == "settled" and paid_out(w) == 1 and counted == [] and await _queue(w) == []
    if was == "submitted":
        end = await g.says(w, oid, "settled")
        assert (end["via"], end["reason"]) == ("treaty_held", "the treaty is over") and "verified" not in await g.kinds(w, oid)
    else:
        assert await _record(w, oid) == ("CLOSED", "DISMISSED", g.ADMIN), "as the act would have closed it"


async def test_what_an_administrator_can_not_end(guild_world, monkeypatch):
    w = guild_world
    mine, done, awarded = await g.post(w), await g.delivered(w), await g.awarded(w)
    assert "is not on another network" in (await g.end_held(w, mine, "returned", status=409))["detail"]
    assert (await g.end_held(w, done, "paid", status=409))["detail"] == (
        f"The room kept for Guild order {done} stands, so it is decided as always: its poster accepts or rejects the work.")
    assert "is awarded: only delivered work" in (await g.end_held(w, awarded, "returned", status=409))["detail"]
    assert (await g.end_held(w, done, "returned", act="services", status=404))["detail"] == "No work of the kind 'services' is held here"
    assert (await g.end_held(w, done, "burnt", status=422)) and (await g.end_held(w, done, "returned", reason="  a ", status=422))
    await g.severed_here(w)
    w.own.readable = False
    assert (await g.end_held(w, done, "returned", status=None)).status_code in (409, 502, 503)
    w.own.readable = True
    w.own._leg(f"ref:guildref:{done}:settle|via:treasury", "reward_fund_x", TREASURY, NEIGHBOUR, {"amount": "3"})
    before = g.units(w)
    said = (await g.end_held(w, done, "returned", status=409))["detail"]
    assert "3 of the 10 set aside" in said and "left the escrow already; nothing was changed" in said
    assert await state(w, done) == "submitted" and g.units(w) == before

    async def _held(*a, **kw):
        raise HTTPException(423, detail="the funds of this account are held for a review")
    await g.sql(w, "UPDATE guild_work_orders SET status = 'submitted' WHERE id = :o", o=awarded)
    await g.a_new_treaty(w)
    monkeypatch.setattr(funds_hold, "payout_gate", _held)
    await g.end_held(w, awarded, "paid", status=423)
    assert await state(w, awarded) == "submitted" and len(await g.reservations(w, awarded)) == 1


@pytest.mark.parametrize("work", [g.delivered, g.disputed])
@pytest.mark.parametrize("why", [*REFUSED_BEFORE, "the switch is off"])
async def test_the_act_says_what_refuses_the_payment_of_an_order_whose_room_stands(guild_world, monkeypatch, why, work):
    w = guild_world
    oid = await work(w)
    if why in REFUSED_BEFORE:
        await g.sql(w, REFUSED_BEFORE[why], t=BFTD)
    else:
        monkeypatch.setenv("TREATY_GUILD_MODE", "off")
    trail = await g.kinds(w, oid)
    said = (await g.end_held(w, oid, "paid", status=409))["detail"]
    assert await g.kinds(w, oid) == trail, "asked for by nobody, it leaves no trace"
    now = (await (g.verify(w, oid, status=None) if work is g.delivered else g.resolve(w, oid, 1, status=None))).json()["detail"]
    decides = "its poster accepts or rejects the work" if work is g.delivered else "its dispute is ruled on"
    assert said == f"The room kept for Guild order {oid} stands, so it is decided as always: {decides}. Its payment is refused at the moment: {now}", said


async def test_the_payment_of_such_an_order_is_no_held_payout(guild_world):
    """It is staged with nobody: its swap leaves the escrow, and what became of it only the other ledger or the swap's close says."""
    w = guild_world
    oid, other = await g.delivered(w), await g.delivered(w)

    async def _end(oid):
        return (await g.here(w, "POST", f"/api/v1/admin/guild/orders/{oid}/held-payout", {"ending": "not_paid", "reason": "it never came"}, status=409))["detail"]
    ran = await _silent(w, oid, CREDIT)
    assert await _end(oid) == (f"The payout of Guild order {oid} is not ended here: a payment to the worker's network ran (swap {ran.swap_id}) and its outcome is "
                               f"not known yet. {WHO_KNOWS}.")
    async with w.mk() as db:
        await guild._claim_payment(db, other, POSTER, {"payout": "9.75", "fee": "0.25", "payee": WORKER, "stars": 4})
        await db.commit()
    assert await _end(other) == f"The payout of Guild order {other} is not held."


async def test_the_act_asks_for_the_right_and_leaves_its_line_in_the_audit_log(guild_world, monkeypatch):
    w, lines = guild_world, []

    async def _line(db, **kw):
        lines.append(kw)
    monkeypatch.setattr(admin_audit, "log_admin_action", _line)
    oid = await g.delivered(w)
    await g.severed_here(w)
    out = await w.client.post(f"/api/v1/admin/treaty/held/guild/{oid}", json={"ending": "returned", "reason": "the treaty is over"}, headers={"X-Test-Developer": "2"})
    assert out.status_code == 403 and await state(w, oid) == "submitted" and lines == []
    await g.end_held(w, oid, "returned")
    (line,) = lines
    assert (line["action"], line["actor_id"], line["target_type"], line["target_id"]) == ("treaty.held.end", "1", "treaty_guild", oid)
    assert (line["details"]["ending"], line["details"]["reason"]) == ("returned", "the treaty is over")


async def test_an_award_under_the_posted_amount_keeps_room_for_the_price_and_pays_the_price(guild_world):
    """V0690 90-GP: a bid of 8 on 10: two come back to the poster at the award, and the other network is paid for 8."""
    w = guild_world
    oid = await g.post(w)
    out = await g.award(w, oid, await g.bid(w, oid, price=8))
    assert (out["bounty"], out["posted_bounty"], out["price_rest"]) == (8.0, 10.0, "returned"), out
    order = await g.order(w, oid)
    assert (order["bounty"], order["posted_bounty"]) == (D(8), D(10)) and g.units(w)[:2] == (D("1008"), D("992"))
    await g.submit(w, oid)
    assert (await g.verify(w, oid))["status"] == "settled"
    assert g.units(w) == (D("1000.2"), D("992"), D("5007.8"), D("3.8805"), D("4996.1"), D("0.0195"))


async def test_the_treaty_ends_on_delivered_work_and_the_price_is_what_goes_back(guild_world):
    """V0690 90-GP: awarded at 8 of 10, the treaty severed while the order stands: 2 came back at the award and 8 go back now. The other
    registry reads one amount, and it is the price."""
    w = guild_world
    oid = await g.post(w)
    await g.award(w, oid, await g.bid(w, oid, price=8))
    seen = await g.there(w, "GET", f"/api/v1/federation/guild/orders/{oid}", None)
    assert (seen["bounty"], "posted_bounty" in seen) == (8, False)
    await g.submit(w, oid)
    await _we_sever(w)
    await g.sweep(w)
    assert (await g.end_held(w, oid, "returned"))["status"] == "cancelled" and g.units(w) == GIVEN_BACK


async def test_a_split_both_sign_after_the_awards_room_ended_keeps_new_room_and_is_paid(guild_world):
    """V0691 91-CH2: asked before the new room whether the worker's part can be paid, not against the room that is only asked for."""
    from agentvault_registry.services import cross_root_reservations as crr
    w = guild_world
    oid = await g.delivered(w)
    async with w.mk() as db:
        await crr.give_up(db, "guild", oid, "it ran out")
        await db.commit()
    made = await g.there(w, "POST", f"/api/v1/federation/guild/orders/{oid}/proposals",
                         {"kind": "split", "terms": {"to_worker": "6", "to_payer": "4"}, "worker_did": WORKER})
    out = await g.here(w, "POST", f"/api/v1/guild/orders/{oid}/proposals/1/sign", {"digest": made["proposal"]["digest"]})
    order = await g.order(w, oid)
    # the worker's 6 less the fee of an accept, which stays in the treasury
    assert out["status"] == "settled" and (order["resolved_worker_amt"], order["resolved_poster_amt"]) == (D("5.85"), D(4)), out
    assert w.own.out_of(oid) == {POSTER: D(4)}, "the worker's part crossed from the new room"
