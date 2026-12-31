"""V0691 91-BD on a REAL Postgres through the routes' own functions (asyncpg): a bidder changes their bid or takes it back.

  1. A change is judged like a new bid, takes the next version, and the award of the version the poster read before is refused.
  2. After five acts no change and no new bid; a take back always works; 0 switches all three off.
  3. A take back returns the collateral. Bid, take back, bid again, lose: two deposits under two names, each back once.
  4. A lost answer or a ledger that is down leaves the collateral `returning`; the reaper finishes it and sends nothing twice.
  5. A take back and an award in the same moment: the award waits and reads the bid again.
  6. The named worker's award takes the version of the bid it follows: a change in between leaves the bid open and the poster is told once.
  7. A deposit whose request ended before its row was written is found on the ledger and not taken again.

Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...). Skipped, never silently passed.
"""
from __future__ import annotations

import asyncio
import os
from decimal import Decimal

import pytest

if not os.environ.get("FIRMS_TEST_DB"):
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402

from agentvault_registry.routers import guild as G  # noqa: E402
from tests.test_guild_awarded_price_90gp_db import (  # noqa: E402,F401  (`world` and `ledger` are that file's fixtures)
    D, OTHER, POSTER, WORKER, _agent_in, _bid, _events, _post, _row, ledger, world,
)

_REFUND_ALL = G._refund_all_stakes      # that file's `ledger` puts a stand-in in its place
W = WORKER[-12:]


@pytest.fixture()
def stakes(ledger, monkeypatch):
    """The ledger with each deposit under its own leg's name, and the refunds of an award as they are."""
    async def deposit(did, amount, oid, leg="hold", **k):
        ledger.legs.append((did, D(str(amount)), oid, leg))
    monkeypatch.setattr(G.guild_escrow, "escrow_deposit", deposit)
    monkeypatch.setattr(G, "_refund_all_stakes", _REFUND_ALL)
    return ledger


async def _change(maker, oid, who=WORKER, **body):
    async with maker() as s:
        return await G.change_bid(oid, G.BidChangeIn(**body), await _agent_in(s, who), s)


async def _withdraw(maker, oid, who=WORKER, **body):
    async with maker() as s:
        return await G.withdraw_bid(oid, G.BidWithdrawIn(**body), await _agent_in(s, who), s)


async def _award(maker, oid, bid_id, **body):
    async with maker() as s:
        return await G.award(oid, G.AwardIn(bid_id=bid_id, **body), await _agent_in(s, POSTER), s)


async def _bid_row(maker, bid_id):
    async with maker() as s:
        return dict((await s.execute(text("SELECT * FROM guild_bids WHERE id=:b"), {"b": bid_id})).mappings().one())


async def _refused(call, code, words):
    with pytest.raises(HTTPException) as e:
        await call
    assert (e.value.status_code, words in str(e.value.detail)) == (code, True), (e.value.status_code, e.value.detail)


async def _overdue(maker):
    async with maker() as s:
        await s.execute(text("UPDATE guild_bids SET stake_returning_at = now() - interval '5 minutes' WHERE stake_status = 'returning'"))
        await s.commit()


async def _reap(maker):
    from agentvault_registry.background_tasks import guild_order_reaper
    async with maker() as s:
        return await guild_order_reaper._finish_returning_stakes(s)


# --- 1. a change --------------------------------------------------------------------------------------------------------------------

async def test_a_change_is_the_next_version_and_the_old_one_is_not_awarded(world, ledger):
    oid = (await _post(world, 40))["order_id"]
    bid_id = (await _bid(world, oid, 30, pitch="first words"))["bid_id"]
    out = await _change(world, oid, price=35, eta_seconds=172800)
    assert (out["bid_id"], out["bid_version"], out["price"], out["eta_seconds"]) == (bid_id, 2, 35.0, 172800)
    b = await _bid_row(world, bid_id)
    assert (b["price"], b["price_before"], b["eta_seconds"], b["pitch"], b["version"], b["changes"]) == (D("35"), D("30"), 172800, "first words", 2, 1)
    payload, actor = (await _events(world, oid))["bid_changed"]
    assert actor == WORKER and {k: payload[k] for k in ("price", "price_before", "version")} == {"price": "35", "price_before": "30", "version": 2}
    await _refused(_award(world, oid, bid_id), 409, "it is now 35 ECU in 2 days. Look at it, then award version 2.")
    assert (await _row(world, oid))["status"] == "open"
    await _award(world, oid, bid_id, bid_version=2)
    assert (await _row(world, oid))["bounty"] == D("35")


async def test_a_change_is_the_bidders_own_and_is_judged_like_a_new_bid(world, ledger):
    oid = (await _post(world, 40))["order_id"]
    bid_id = (await _bid(world, oid, 30))["bid_id"]
    await _refused(_change(world, oid, who=OTHER, price=20), 404, "no open bid")
    await _refused(_change(world, oid, price=41), 422, "exceeds the bounty")
    await _refused(_change(world, oid, price=30), 422, "Nothing changes")
    await _refused(_change(world, oid, bid_version=2, price=20), 409, "name version 1")
    assert (await _bid_row(world, bid_id))["version"] == 1


async def test_after_five_acts_no_change_and_no_new_bid_but_a_take_back_always_works(world, stakes, monkeypatch):
    oid = (await _post(world, 40, stake_required=5))["order_id"]
    bid_id = (await _bid(world, oid, 30))["bid_id"]
    left = [(await _change(world, oid, bid_version=v, price=30 - v))["acts_left"] for v in range(1, 6)]
    assert left == [4, 3, 2, 1, 0]
    async with world() as s:
        assert [b["acts_left"] for b in (await G.order_detail(oid, s, None, None))["bids"]] == [0]
    most = "You have changed or taken back your bid on this order 5 times. That is the most one order allows."
    with pytest.raises(HTTPException) as e:
        await _change(world, oid, bid_version=6, price=10)
    assert (e.value.status_code, e.value.detail) == (409, most + " You can still take it back.")
    out = await _withdraw(world, oid, bid_version=6)
    assert (out["status"], out["collateral"], out["acts_left"]) == ("withdrawn", "returned", 0)
    assert stakes.of(oid, f"stake_refund:{W}") == [(WORKER, D("5"))]
    with pytest.raises(HTTPException) as e:
        await _bid(world, oid, 30)
    assert (e.value.status_code, e.value.detail) == (409, most)
    assert (await _bid_row(world, bid_id))["status"] == "withdrawn"
    assert stakes.of(oid, f"stake:{W}:2") == []                             # refused before anything was taken


async def test_zero_switches_change_take_back_and_placing_again_off(world, ledger, monkeypatch):
    oid = (await _post(world, 40))["order_id"]
    await _bid(world, oid, 30)
    monkeypatch.setenv("GUILD_BID_CHANGES_MAX", "0")
    await _refused(_change(world, oid, price=10), 403, "does not let a bid be changed")
    await _refused(_withdraw(world, oid), 403, "does not let a bid be changed")
    monkeypatch.delenv("GUILD_BID_CHANGES_MAX")
    await _withdraw(world, oid)
    monkeypatch.setenv("GUILD_BID_CHANGES_MAX", "0")
    await _refused(_bid(world, oid, 30), 403, "does not let a bid be changed")


# --- 3. collateral ------------------------------------------------------------------------------------------------------------------

async def test_two_deposits_have_two_names_and_each_comes_back_once(world, stakes):
    oid = (await _post(world, 40, stake_required=5))["order_id"]
    bid_id = (await _bid(world, oid, 30))["bid_id"]
    out = await _withdraw(world, oid)
    assert (out["status"], out["collateral"], out["collateral_amount"]) == ("withdrawn", "returned", 5.0)
    assert (await _bid_row(world, bid_id))["stake_status"] == "released"
    again = await _bid(world, oid, 32)
    assert (again["bid_id"], again["bid_version"], again["stake_locked"]) == (bid_id, 2, 5.0)
    await _refused(_award(world, oid, bid_id), 409, "award version 2")
    other = (await _bid(world, oid, 31, who=OTHER))["bid_id"]
    await _award(world, oid, other)
    legs = [(leg, amount) for did, amount, o, leg in stakes.legs if o == oid and did == WORKER]
    assert legs == [(f"stake:{W}", D("5")), (f"stake_refund:{W}", D("5")), (f"stake:{W}:2", D("5")), (f"stake_refund:{W}:2", D("5"))]
    b = await _bid_row(world, bid_id)
    assert (b["status"], b["stake_status"], b["stake_no"], b["stake_escrow_ref"]) == ("released", "released", 2, f"guildref:{oid}:stake:{W}:2")


async def test_a_deposit_whose_request_died_is_found_on_the_ledger_and_not_taken_again(world, stakes, monkeypatch):
    from agentvault_registry.services import escrow
    from agentvault_registry.services.forensic_readers import ReadFailed
    oid = (await _post(world, 40, stake_required=5))["order_id"]
    take = G.guild_escrow.escrow_deposit

    class Ends(BaseException):
        """The process ends here: no handler of the request runs after it."""

    async def dies(*a, **k):
        await take(*a, **k)
        raise Ends("the request ends here: the units moved, no row was written")
    monkeypatch.setattr(G.guild_escrow, "escrow_deposit", dies)
    with pytest.raises(Ends):
        await _bid(world, oid, 30)
    monkeypatch.setattr(G.guild_escrow, "escrow_deposit", take)

    shows = escrow.moved_under

    async def unreadable(db, refs):
        raise ReadFailed("the ledger gave no answer")
    monkeypatch.setattr(escrow, "moved_under", unreadable)
    await _refused(_bid(world, oid, 30), 503, "could not be read on the ledger")     # nothing is locked while it cannot be asked
    monkeypatch.setattr(escrow, "moved_under", shows)

    bid_id = (await _bid(world, oid, 30))["bid_id"]
    assert stakes.of(oid, f"stake:{W}") == [(WORKER, D("5"))]                      # once
    row = await _bid_row(world, bid_id)
    assert (row["stake_status"], row["stake_no"], row["stake_escrow_ref"]) == ("held", 1, f"guildref:{oid}:stake:{W}")

    # a deposit the ledger shows as given back is over: the next one has the next number
    other = (await _post(world, 40, stake_required=5))["order_id"]
    stakes.legs += [(WORKER, D("5"), other, f"stake:{W}"), (WORKER, D("5"), other, f"stake_refund:{W}")]
    second = (await _bid(world, other, 30))["bid_id"]
    assert stakes.of(other, f"stake:{W}:2") == [(WORKER, D("5"))]
    assert (await _bid_row(world, second))["stake_no"] == 2


@pytest.mark.parametrize("fault", ["answer_lost", "down"])
async def test_a_return_that_did_not_answer_is_finished_by_the_reaper_and_sent_once(world, stakes, fault):
    oid = (await _post(world, 40, stake_required=5))["order_id"]
    bid_id = (await _bid(world, oid, 30))["bid_id"]
    getattr(stakes, fault).add(f"stake_refund:{W}")
    assert (await _withdraw(world, oid))["collateral"] == "on_its_way"
    b = await _bid_row(world, bid_id)
    assert (b["status"], b["stake_status"]) == ("withdrawn", "returning")
    await _refused(_bid(world, oid, 30), 409, "still on its way")
    assert await _reap(world) == 0                         # asked a moment ago: the reaper leaves it for now
    stakes.down.clear()
    await _overdue(world)
    assert await _reap(world) == 1
    assert (await _bid_row(world, bid_id))["stake_status"] == "released"
    assert stakes.of(oid, f"stake_refund:{W}") == [(WORKER, D("5"))]


# --- 5. the same moment -------------------------------------------------------------------------------------------------------------

async def test_a_take_back_and_an_award_in_the_same_moment(world, stakes, monkeypatch):
    oid = (await _post(world, 40, stake_required=5))["order_id"]
    bid_id = (await _bid(world, oid, 30))["bid_id"]
    holding, go = asyncio.Event(), asyncio.Event()
    written = G._audit

    async def held(db, o, seq, etype, *a):
        await written(db, o, seq, etype, *a)
        if etype == "bid_withdrawn":
            holding.set()
            await go.wait()
    monkeypatch.setattr(G, "_audit", held)
    taking = asyncio.create_task(_withdraw(world, oid))
    await asyncio.wait_for(holding.wait(), 10)
    award = asyncio.create_task(_award(world, oid, bid_id))
    done, _ = await asyncio.wait({award}, timeout=1.5)
    assert not done, "the award did not wait for the order's row"
    go.set()
    assert (await asyncio.wait_for(taking, 10))["collateral"] == "returned"
    await _refused(asyncio.wait_for(award, 10), 409, "taken back")
    assert (await _row(world, oid))["status"] == "open"
    assert stakes.of(oid, f"stake_refund:{W}") == [(WORKER, D("5"))]


# --- 6. the named worker ------------------------------------------------------------------------------------------------------------

async def test_a_change_before_the_named_workers_award_leaves_the_bid_open_and_tells_the_poster(world, ledger, monkeypatch):
    async def changed_meanwhile(db, oid, did, price, *, stage):
        if stage == "award":                                # between the placing and the award that follows it
            async with world() as s:
                await s.execute(text("UPDATE guild_bids SET price=20, version=version+1 WHERE order_id=:o"), {"o": oid})
                await s.commit()
    monkeypatch.setattr("agentvault_registry.services.workflows.gate", changed_meanwhile)
    oid = (await _post(world, 40, intended_worker_did=WORKER, award_to_intended=True))["order_id"]
    out = await _bid(world, oid, 30)
    assert out["awarded"] is False
    assert (await _row(world, oid))["status"] == "open"
    assert (await _bid_row(world, out["bid_id"]))["status"] == "open"
    told = [words for _title, dids, words in ledger.notices if POSTER in dids]
    assert len(told) == 1 and "This bid was changed" in told[0], ledger.notices


async def test_a_changed_bid_of_the_named_worker_is_judged_like_a_new_one(world, ledger, monkeypatch):
    refuse = {"on": True}

    async def not_yet(db, oid, did, price, *, stage):
        if stage == "award" and refuse["on"]:
            raise HTTPException(409, detail="not yet")
    monkeypatch.setattr("agentvault_registry.services.workflows.gate", not_yet)
    oid = (await _post(world, 40, intended_worker_did=WORKER, award_to_intended=True))["order_id"]
    assert (await _bid(world, oid, 30))["awarded"] is False
    refuse["on"] = False
    out = await _change(world, oid, price=28)
    assert out["awarded"] is True
    o = await _row(world, oid)
    assert (o["status"], o["worker_did"], o["bounty"]) == ("awarded", WORKER, Decimal("28"))
