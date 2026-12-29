"""V0687 87-TG on a REAL PostgreSQL: an order whose spec names an automatic test (routers/guild, services/funds_hold).

  - this registry pays such an order by its own record of the test, whatever the deliverable says of one, and a hand-in cannot bring a result;
  - it pays once: an answer of the ledger that was lost is asked for before the order is paid again, by its poster or after a hold;
  - a worker on a partner network is never paid this way: its payment goes through the room that was kept for it.

The world: tests/_treaty_guild.py. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import datetime as dt
import os
from decimal import Decimal

import pytest

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from agentvault_registry import models  # noqa: E402
from agentvault_registry.routers import guild  # noqa: E402
from agentvault_registry.services import funds_hold  # noqa: E402
from tests import _treaty_guild as g  # noqa: E402
from tests._treaty_guild import NEIGHBOUR, POSTER, WORKER, guild_world  # noqa: E402,F401
from tests.test_a2a_cross_root_v0686_db import frame, mk, world  # noqa: E402,F401  (fixtures)

D = Decimal
TEST = "eval_bounty://1/0.5\nfind it"
RESULT = {"eval_bounty_passed": True, "eval_bounty_score": 1}


@pytest.fixture
def w(guild_world, monkeypatch):
    """Automatic tests are switched on, and this one measures 0.9."""
    async def measured(suite_id, candidate_did):
        return 0.9
    monkeypatch.setenv("FORGE_ENABLED", "true")
    monkeypatch.setattr(guild, "_run_bounty_eval", measured)
    return guild_world


async def held(w, *, ended: bool) -> None:
    """The poster's funds are held, or were until yesterday."""
    now = dt.datetime.now(dt.timezone.utc)
    async with w.mk() as db:
        db.add(models.AgentFundsHold(
            teg_hold_id="h-1", agent_did=POSTER, purse_did=POSTER, source="admin", mode="enforce", reason="a review", placed_by=1, place_presence="device",
            place_act_id="act-1", placed_at=now - dt.timedelta(days=3), expires_at=now + dt.timedelta(days=4)))
        await db.commit()
    if ended:
        await hold_ends(w)


async def hold_ends(w) -> None:
    await g.sql(w, "UPDATE agent_funds_holds SET released_at = now() - interval '1 day', teg_released_at = now() - interval '1 day', release_reason = 'resolved'")


async def after_a_hold(w) -> int:
    """One round of the hold's worker: how many such orders it settled."""
    async with w.mk() as db:
        out = await funds_hold.redrive_waiting(db)
    await g._idle()
    return out["eval_bounties"]


async def taken(w, spec: str = TEST) -> str:
    """An order of ours that a neighbour was awarded."""
    oid = await g.post(w, spec=spec)
    bid = await g.here(w, "POST", f"/api/v1/guild/orders/{oid}/bids", {"price": 10}, agent=NEIGHBOUR)
    await g.award(w, oid, bid["bid_id"])
    return oid


async def hand_in(w, oid: str, status: int = 200, **deliverable):
    return await g.here(w, "POST", f"/api/v1/guild/orders/{oid}/submit", {"deliverable": {"text": "done", **deliverable}}, agent=NEIGHBOUR, status=status)


POSTER_ACCEPTS, MERGE_SETTLES, HOLD_ENDS = "its poster accepts", "its code change is merged", "a hold of its poster ends"


@pytest.mark.parametrize("who", [POSTER_ACCEPTS, MERGE_SETTLES, HOLD_ENDS])
async def test_the_ledger_is_asked_before_a_passed_test_is_paid_again(w, who):
    if who == HOLD_ENDS:
        await held(w, ended=False)
    oid = await taken(w)
    w.own.script_path, w.own.script = g.PAYOUT, [g.leg_lost_after(w.own)]
    if who == HOLD_ENDS:
        assert "funds_hold" in await hand_in(w, oid) and w.own.out_of(oid) == {}, "it waits for the hold"
        await hold_ends(w)
        assert await after_a_hold(w) == 0
    else:
        assert (await hand_in(w, oid))["status"] == "submitted"
    assert (await g.order(w, oid))["status"] == "submitted" and w.own.out_of(oid) == {NEIGHBOUR: D("9.75")}, "paid, and this registry did not hear it"
    w.own.forgets = True        # a day later
    if who == POSTER_ACCEPTS:
        assert (await g.verify(w, oid))["status"] == "settled"
    elif who == MERGE_SETTLES:
        async with w.mk() as db:
            assert (await guild.settle_submitted_order(db, oid, actor="code-change:1", via="governed_code"))["status"] == "settled"
    else:
        assert await after_a_hold(w) == 1
    assert (await g.order(w, oid))["status"] == "settled" and w.own.out_of(oid) == {NEIGHBOUR: D("9.75")}
    assert w.own.accounts[NEIGHBOUR] == D("9.75")


async def test_while_the_ledger_can_not_be_asked_such_an_order_waits(w):
    oid = await taken(w)
    w.own.script_path, w.own.script = g.PAYOUT, [g.leg_lost_after(w.own)]
    await hand_in(w, oid)
    w.own.forgets, w.own.readable = True, False
    with pytest.raises(Exception, match="TEG"):
        await g.verify(w, oid, status=None)
    assert (await g.order(w, oid))["status"] == "settling" and w.own.out_of(oid) == {NEIGHBOUR: D("9.75")}
    w.own.readable = True
    await g.later(w, oid, 3600)
    await g.reaper(w)
    assert (await g.order(w, oid))["status"] == "settled" and w.own.out_of(oid) == {NEIGHBOUR: D("9.75")}


@pytest.mark.parametrize("worker", [NEIGHBOUR, WORKER])
async def test_what_a_deliverable_says_of_a_test_pays_nobody(w, worker):
    """Whoever hands in: a result it brings is refused, and one that stands in a deliverable from before is no record."""
    await held(w, ended=True)
    if worker == NEIGHBOUR:
        oid = await taken(w, spec="From English to French.")
        refused = await hand_in(w, oid, 422, **RESULT)
    else:
        oid = await g.awarded(w)
        refused = await g.submit(w, oid, status=422, deliverable={"text": "done", **RESULT})
    assert "eval_bounty_score and eval_bounty_passed" in refused["detail"]
    assert (await g.order(w, oid))["status"] == "awarded"
    await (hand_in(w, oid) if worker == NEIGHBOUR else g.submit(w, oid))
    await g.sql(w, "UPDATE guild_work_orders SET deliverable = deliverable || '{\"eval_bounty_passed\": true, \"eval_bounty_score\": 1}' WHERE id = :o", o=oid)
    before = g.units(w)
    assert await after_a_hold(w) == 0
    assert (await g.order(w, oid))["status"] == "submitted" and w.own.out_of(oid) == {} and g.units(w) == before


async def test_an_automatic_test_pays_nobody_on_another_network(w):
    """Not even by this registry's own record: the one way its units leave for another network is the room kept there."""
    await held(w, ended=True)
    oid = await g.delivered(w)
    async with w.mk() as db:
        await guild._keep_passing_score(db, oid, WORKER, 0.9)
    assert (await g.kinds(w, oid))[-1] == "eval_bounty_scored"
    assert await after_a_hold(w) == 0
    assert (await g.order(w, oid))["status"] == "submitted" and w.own.out_of(oid) == {} and g.units(w) == g.POSTED
    await g.verify(w, oid)
    assert g.units(w) == g.PAID
