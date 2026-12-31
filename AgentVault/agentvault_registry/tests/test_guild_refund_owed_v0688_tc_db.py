"""V0688 87-TC part 2 on a REAL PostgreSQL: a Guild refund that was claimed stays owed until the units are back, and a tested order asks the ledger before its
bounty is given back (routers/guild, background_tasks/guild_order_reaper).

  - the claim of a cancel, an expiry or a returned bounty comes before the money; a transfer that failed afterwards used to leave the order `cancelled`
    with the units in the escrow and nobody to finish it. The reaper now asks the ledger what it shows under the refund's reference and sends what is
    missing (and every stake that was still held), and only then is the `refunded` event written;
  - an order with an automatic test that the ledger shows as paid is not returned: the refund would send the same units a second time.

The world: tests/_treaty_guild.py. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import os
from decimal import Decimal

import httpx
import pytest
from fastapi import HTTPException

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from agentvault_registry.routers import guild  # noqa: E402
from tests import _treaty_guild as g  # noqa: E402
from tests._treaty_guild import NEIGHBOUR, POSTER, WORKER, guild_world  # noqa: E402,F401  (fixture)
from tests.test_a2a_cross_root_v0686_db import frame, mk, world  # noqa: E402,F401  (fixtures)
from tests.test_guild_automatic_test_v0687_db import hand_in, taken, w  # noqa: E402,F401  (w: automatic tests are on, and this one measures 0.9)

D = Decimal
NO_ANSWER = httpx.ReadTimeout("the ledger gave no answer")


async def cancel(w, oid: str, *, status=200):
    return await g.here(w, "POST", f"/api/v1/guild/orders/{oid}/cancel", {"reason": "not needed any more"}, status=status)


async def refund_fails_then(w, *, answer=NO_ANSWER):
    """The next leg out of the escrow gets `answer` (an exception raised before it moves, or the ledger's carrying it out and losing the answer)."""
    w.own.script_path, w.own.script = g.PAYOUT, [answer]


async def cancelled_and_not_refunded(w, **post) -> str:
    oid = await g.post(w, **post)
    await refund_fails_then(w)
    out = await cancel(w, oid, status=None)
    assert out.status_code >= 400 or out.status_code == 200, out.text
    return oid


async def stake_status(w, oid: str) -> str:
    return (await g.row(w, "guild_bids", "order_id", oid))["stake_status"]


async def reaper_after(w, oid: str, seconds: int = 3600) -> None:
    await g.later(w, oid, seconds)
    await g.reaper(w)


# -- the claim stays owed -------------------------------------------------------------------------------------------------------------------

async def test_a_cancel_whose_refund_did_not_go_through_is_finished_by_the_sweep(guild_world):
    w = guild_world
    oid = await g.post(w)
    await refund_fails_then(w)
    with pytest.raises(Exception):      # noqa: B017  (the cancel's own request fails with what the ledger did not do)
        await cancel(w, oid)
    assert (await g.order(w, oid))["status"] == "cancelled" and "refunded" not in await g.kinds(w, oid), "claimed, and not written down as paid"
    assert w.own.accounts[POSTER] == D(990) and w.own.out_of(oid) == {}
    await g.reaper(w)
    assert w.own.accounts[POSTER] == D(990), "a claim that is minutes old is not the reaper's yet: its poster's request may still be on its way"
    await reaper_after(w, oid)
    assert w.own.accounts[POSTER] == D(1000) and w.own.out_of(oid) == {POSTER: D(10)}
    assert "refunded" in await g.kinds(w, oid) and (await g.order(w, oid))["status"] == "cancelled"
    await reaper_after(w, oid)
    assert w.own.accounts[POSTER] == D(1000) and w.own.out_of(oid) == {POSTER: D(10)}, "and it went back once"


async def test_a_refund_the_ledger_carried_out_and_whose_answer_was_lost_is_not_sent_again(guild_world):
    w = guild_world
    oid = await g.post(w)
    await refund_fails_then(w, answer=g.leg_lost_after(w.own))
    with pytest.raises(Exception):      # noqa: B017
        await cancel(w, oid)
    assert w.own.out_of(oid) == {POSTER: D(10)} and "refunded" not in await g.kinds(w, oid), "the units are back, and this registry did not hear it"
    w.own.forgets = True            # a day later the ledger no longer knows the leg's key; its rows keep the reference
    await reaper_after(w, oid)
    assert w.own.out_of(oid) == {POSTER: D(10)} and w.own.accounts[POSTER] == D(1000), "asked first: nothing is sent a second time"
    assert "refunded" in await g.kinds(w, oid)


async def test_while_the_ledger_can_not_be_asked_nothing_is_sent_and_the_refund_stays_owed(guild_world):
    w = guild_world
    oid = await g.post(w)
    await refund_fails_then(w)
    with pytest.raises(Exception):      # noqa: B017
        await cancel(w, oid)
    w.own.readable = False
    await reaper_after(w, oid)
    assert w.own.out_of(oid) == {} and w.own.accounts[POSTER] == D(990) and "refunded" not in await g.kinds(w, oid)
    w.own.readable = True
    await g.reaper(w)
    assert w.own.out_of(oid) == {POSTER: D(10)} and "refunded" in await g.kinds(w, oid)


async def test_an_expiry_whose_refund_did_not_go_through_is_finished_the_same_way(guild_world):
    w = guild_world
    oid = await g.post(w)
    await g.sql(w, "UPDATE guild_work_orders SET deadline = now() - interval '1 hour' WHERE id = :o", o=oid)
    await refund_fails_then(w)
    await g.reaper(w)
    assert (await g.order(w, oid))["status"] == "expired" and "refunded" not in await g.kinds(w, oid) and w.own.accounts[POSTER] == D(990)
    await reaper_after(w, oid)
    assert w.own.out_of(oid) == {POSTER: D(10)} and "refunded" in await g.kinds(w, oid)


async def _bid_with_a_held_stake(w, oid: str, amount: int = 5) -> str:
    """The neighbour bid on the order and its stake is held; the name of the stake's leg on the ledger."""
    await g.here(w, "POST", f"/api/v1/guild/orders/{oid}/bids", {"price": 10}, agent=NEIGHBOUR)
    await g.sql(w, "UPDATE guild_bids SET stake_status = 'held', stake_amount = :a, stake_escrow_ref = 'local' WHERE order_id = :o", a=amount, o=oid)
    return f"stake_refund:{NEIGHBOUR[-12:]}"


async def test_a_stake_the_ledger_shows_as_sent_is_not_sent_again_and_its_record_is_brought_up_to_date(guild_world):
    w = guild_world
    oid = await g.post(w)
    leg = await _bid_with_a_held_stake(w, oid)
    w.own.other("POST", g.PAYOUT, {"target_agent_id": NEIGHBOUR, "amount": "5", "reference_id": f"guildref:{oid}:{leg}", "reason": "guild_refund"})
    assert w.own.out_of(oid) == {NEIGHBOUR: D(5)}, "an earlier attempt sent the stake and did not write it down"
    await refund_fails_then(w)
    with pytest.raises(Exception):      # noqa: B017
        await cancel(w, oid)
    w.own.forgets = True            # a day later
    await reaper_after(w, oid)
    assert w.own.out_of(oid) == {NEIGHBOUR: D(5), POSTER: D(10)}, "the bounty was missing and is sent; the stake is not sent a second time"
    # 91-BD: the stake's own sweep, two minutes on: the ledger shows it as sent, so only its record is brought up to date
    await g.sql(w, "UPDATE guild_bids SET stake_returning_at = now() - interval '5 minutes' WHERE order_id = :o", o=oid)
    await g.reaper(w)
    assert w.own.out_of(oid) == {NEIGHBOUR: D(5), POSTER: D(10)}, "still once"
    assert await stake_status(w, oid) == "released" and "refunded" in await g.kinds(w, oid)


async def test_a_stake_that_could_not_be_sent_stays_on_its_way_until_it_is(guild_world):
    """91-BD: the stake has a state of its own. The cancel writes it down as on its way back before anything is sent; the refund's record
    speaks of the bounty, and the stake's own sweep finishes the stake, asked first and sent once."""
    w = guild_world
    oid = await g.post(w)
    await _bid_with_a_held_stake(w, oid)
    w.own.script_path, w.own.script = g.PAYOUT, [NO_ANSWER, None, NO_ANSWER]     # the cancel's refund; the sweep's goes through, the stake does not
    with pytest.raises(Exception):      # noqa: B017
        await cancel(w, oid)
    assert await stake_status(w, oid) == "returning" and w.own.out_of(oid) == {}
    await reaper_after(w, oid)
    assert w.own.out_of(oid) == {POSTER: D(10)} and "refunded" in await g.kinds(w, oid), "the bounty is back"

    async def two_minutes_on():
        await g.sql(w, "UPDATE guild_bids SET stake_returning_at = now() - interval '5 minutes' WHERE order_id = :o", o=oid)
        await g.reaper(w)
    await two_minutes_on()
    assert await stake_status(w, oid) == "returning" and w.own.out_of(oid) == {POSTER: D(10)}, "no answer: it stays on its way"
    await two_minutes_on()
    assert w.own.out_of(oid) == {POSTER: D(10), NEIGHBOUR: D(5)} and await stake_status(w, oid) == "released"
    await two_minutes_on()
    assert w.own.out_of(oid) == {POSTER: D(10), NEIGHBOUR: D(5)}, "once"


async def test_a_refund_that_is_written_down_and_a_claim_older_than_the_window_are_left_alone(guild_world):
    w = guild_world
    done = await g.post(w)
    await cancel(w, done)
    old = await g.post(w)
    await refund_fails_then(w)
    with pytest.raises(Exception):      # noqa: B017
        await cancel(w, old)
    await g.sql(w, "UPDATE guild_work_orders SET settled_at = now() - interval '40 days' WHERE id = :o", o=old)
    before = g.units(w)
    await reaper_after(w, done, 40 * 86400)
    await reaper_after(w, old, 40 * 86400)
    assert g.units(w) == before and w.own.out_of(old) == {}, "the sweep reads the last GUILD_OWED_REFUND_DAYS days; an older claim is for an administrator"
    assert (await g.kinds(w, done)).count("refunded") == 1 and "refunded" not in await g.kinds(w, old), "and the record of a refund that was written is not written twice"


# -- a tested order that was paid is not returned -------------------------------------------------------------------------------------------

async def test_a_bounty_is_not_returned_for_an_order_whose_test_was_paid_and_its_posters_acceptance_ends_it_as_settled(w):
    oid = await taken(w)
    w.own.script_path, w.own.script = g.PAYOUT, [g.leg_lost_after(w.own)]
    assert (await hand_in(w, oid))["status"] == "submitted"
    assert w.own.out_of(oid) == {NEIGHBOUR: D("9.75")} and (await g.order(w, oid))["status"] == "submitted", "paid, and this registry did not hear it"
    w.own.forgets = True
    before = g.units(w)
    async with w.mk() as db:
        with pytest.raises(HTTPException) as refused:
            await guild.return_order_bounty(db, oid, actor="admin:1", via="treaty_held", reason="the treaty is over")
    assert refused.value.status_code == 409 and "already shows the payment" in refused.value.detail and "Nothing was returned" in refused.value.detail
    assert (await g.order(w, oid))["status"] == "submitted" and g.units(w) == before and w.own.out_of(oid) == {NEIGHBOUR: D("9.75")}
    assert "its poster's acceptance ends it as settled" in refused.value.detail
    assert (await g.verify(w, oid))["status"] == "settled" and w.own.out_of(oid) == {NEIGHBOUR: D("9.75")}, "the acceptance asks the ledger first, as before"


async def test_while_the_ledger_can_not_be_asked_the_bounty_of_a_tested_order_is_not_returned(w):
    oid = await taken(w)
    w.own.script_path, w.own.script = g.PAYOUT, [g.leg_lost_after(w.own)]
    await hand_in(w, oid)
    w.own.forgets, w.own.readable = True, False
    async with w.mk() as db:
        with pytest.raises(HTTPException) as refused:
            await guild.return_order_bounty(db, oid, actor="admin:1", via="treaty_held", reason="the treaty is over")
    assert refused.value.status_code == 503 and "was not returned" in refused.value.detail
    assert (await g.order(w, oid))["status"] == "submitted", "nothing was claimed"


async def test_a_tested_order_the_ledger_shows_nothing_for_and_an_order_without_a_test_are_returned_as_before(w):
    tested = await taken(w)
    w.own.script_path, w.own.script = g.PAYOUT, [NO_ANSWER]
    await hand_in(w, tested)                                                # its test passes; its payment gets no answer, and nothing moves
    await g.sql(w, "UPDATE guild_work_orders SET status = 'submitted' WHERE id = :o AND status = 'settling'", o=tested)
    assert (await g.order(w, tested))["status"] == "submitted" and w.own.out_of(tested) == {}
    async with w.mk() as db:
        out = await guild.return_order_bounty(db, tested, actor="admin:1", via="treaty_held", reason="the treaty is over")
    assert out["status"] == "cancelled" and w.own.out_of(tested) == {POSTER: D(10)}
    plain = await g.delivered(w)
    async with w.mk() as db:
        assert (await guild.return_order_bounty(db, plain, actor="admin:1", via="treaty_held", reason="the treaty is over"))["status"] == "cancelled"


# -- the second try of a settle that stopped asks the ledger about the worker's stake too -------------------------------------------------------

async def _settling_with_the_payout_out_and_a_held_stake(w) -> str:
    """The poster's accept sent the payout and lost its answer: the order is `settling`, the worker's stake (5) is still held."""
    oid = await taken(w)
    await g.sql(w, "UPDATE guild_bids SET stake_status = 'held', stake_amount = 5, stake_escrow_ref = 'local' WHERE order_id = :o", o=oid)
    w.own.script_path, w.own.script = g.PAYOUT, [g.leg_lost_after(w.own)]
    await hand_in(w, oid)
    w.own.forgets, w.own.readable = True, False         # a day later the ledger no longer knows the key, and it can not be read now
    with pytest.raises(Exception, match="TEG"):
        await g.verify(w, oid, status=None)
    w.own.readable = True
    assert (await g.order(w, oid))["status"] == "settling" and w.own.out_of(oid) == {NEIGHBOUR: D("9.75")}
    return oid


async def test_a_stake_the_ledger_shows_as_released_is_not_released_again_by_the_second_try_of_a_settle(w):
    oid = await _settling_with_the_payout_out_and_a_held_stake(w)
    leg = f"stake_release:{NEIGHBOUR[-12:]}"
    w.own.other("POST", g.PAYOUT, {"target_agent_id": NEIGHBOUR, "amount": "5", "reference_id": f"guildref:{oid}:{leg}", "reason": "guild_settle"})
    await reaper_after(w, oid)
    assert (await g.order(w, oid))["status"] == "settled" and await stake_status(w, oid) == "released"
    assert w.own.out_of(oid) == {NEIGHBOUR: D("14.75")}, "the payout and the stake went out once each"


async def test_a_stake_that_could_not_be_released_makes_the_second_try_wait_and_does_not_bring_the_order_before_an_administrator(w):
    oid = await _settling_with_the_payout_out_and_a_held_stake(w)
    w.own.script_path, w.own.script = g.PAYOUT, [NO_ANSWER]          # the stake's leg gets no answer
    await reaper_after(w, oid)
    assert (await g.order(w, oid))["status"] == "settling" and await stake_status(w, oid) == "held", "waits, as it does for the payout"
    assert "disputed" not in await g.kinds(w, oid) and w.own.out_of(oid) == {NEIGHBOUR: D("9.75")}
    await g.reaper(w)
    assert (await g.order(w, oid))["status"] == "settled" and await stake_status(w, oid) == "released"
    assert w.own.out_of(oid) == {NEIGHBOUR: D("14.75")}
