"""V0691 91-BD on a REAL Postgres through the routes' own functions (asyncpg): every collateral of a bid has one way back.

  1. An order that runs out releases a collateral that lies at the bidder's home there, and pays none of it from this escrow.
  2. Whatever ends a bid writes its collateral down as going back before anything is sent: an answer lost at the award is not sent
     twice when the order lapses; a return that fails at a cancel stays on its way, the notice says so, and the sweep finishes it.
  3. The worker's collateral is asked of the ledger before it is sent.
  4. A raise keeps the ten places of the order's row, so a lost answer is counted.
  5. A raise refused because another is on its way gives a permit back no budget.

Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...). Skipped, never silently passed.
"""
from __future__ import annotations

import datetime as dt
import os
from decimal import Decimal

import pytest

if not os.environ.get("FIRMS_TEST_DB"):
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.routers import guild as G  # noqa: E402
from agentvault_registry.services import spend_taken, work_steps  # noqa: E402
from agentvault_registry.services.guild_escrow import GuildEscrowError, stake_leg  # noqa: E402
from tests.test_guild_awarded_price_90gp_db import (  # noqa: E402,F401  (`world` and `ledger` are that file's fixtures)
    AWAY, D, OTHER, POSTER, WORKER, _agent_in, _bid, _events, _post, _row, ledger, world,
)

_REFUND_ALL = G._refund_all_stakes      # that file's `ledger` puts a stand-in in its place
HOME = "https://away.example"
BACK, BACK_OTHER = stake_leg("stake_refund", WORKER), stake_leg("stake_refund", OTHER)


@pytest.fixture()
def stakes(ledger, monkeypatch):
    """The ledger with each deposit under its own leg's name, the returns as they are, and a bidder's home that is told: `home_says`
    False, it is not reached. `lose`: a deposit moves and its answer is lost."""
    ledger.home, ledger.home_says, ledger.lose = [], True, False

    async def deposit(did, amount, oid, leg="hold", **k):
        ledger.legs.append((did, D(str(amount)), oid, leg))
        if ledger.lose:
            raise GuildEscrowError(503, "the answer was lost")

    async def home(db, url, oid, did, action):
        ledger.home.append((url, did, action))
        return ledger.home_says
    monkeypatch.setattr(G.guild_escrow, "escrow_deposit", deposit)
    monkeypatch.setattr(G, "_refund_all_stakes", _REFUND_ALL)
    monkeypatch.setattr(G, "_notify_home_stake", home)
    return ledger


async def _sql(maker, q, **params):
    async with maker() as s:
        await s.execute(text(q), params)
        await s.commit()


async def _states(maker, oid):
    async with maker() as s:
        return dict((await s.execute(text("SELECT bidder_did, stake_status FROM guild_bids WHERE order_id=:o"), {"o": oid})).all())


async def _award(maker, oid, bid_id):
    async with maker() as s:
        return await G.award(oid, G.AwardIn(bid_id=bid_id), await _agent_in(s, POSTER), s)


async def _cancel(maker, oid):
    async with maker() as s:
        return await G.cancel(oid, await _agent_in(s, POSTER), s, body=None)


async def _sweep_returns(maker):
    """Half an hour later (what lies here is due after two minutes, what lies at a bidder's registry after thirty): the sweep of
    what is on its way back."""
    from agentvault_registry.background_tasks import guild_order_reaper
    await _sql(maker, "UPDATE guild_bids SET stake_returning_at = now() - interval '31 minutes' WHERE stake_status = 'returning'")
    async with maker() as s:
        return await guild_order_reaper._finish_returning_stakes(s)


async def _sweep_all(maker, monkeypatch):
    from agentvault_registry.background_tasks import guild_order_reaper as R
    monkeypatch.setattr(R, "AsyncSessionLocal", maker)

    async def quiet(db):
        return 0
    for name in ("_sweep_other_networks", "_sweep_stuck_money_states", "_sweep_owed_splits", "_sweep_abandoned_submitted"):
        monkeypatch.setattr(R, name, quiet)
    await R._sweep_once()


async def _staked(maker, *bidders):
    oid = (await _post(maker, 40, stake_required=2, deadline_seconds=86400))["order_id"]
    return oid, [(await _bid(maker, oid, 30, who=who))["bid_id"] for who in bidders]


async def _far_bid(maker, oid, held_at=f"remote:{HOME}"):
    await _sql(maker, "INSERT INTO guild_bids (order_id, bidder_did, price, status, stake_amount, stake_escrow_ref, stake_status, "
                      "home_registry_url) VALUES (:o, :d, 30, 'open', 2, :r, 'held', :h)", o=oid, d=AWAY, r=held_at, h=HOME)


def _refunds(money, oid):
    return [(did, amount, leg) for did, amount, o, leg in money.legs if o == oid and leg.startswith("stake_refund")]


# --- 1. an order that runs out ----------------------------------------------------------------------------------------------------

async def test_an_order_that_runs_out_releases_what_lies_at_the_bidders_home_there(world, stakes, monkeypatch):
    oid, _ = await _staked(world, WORKER)
    await _far_bid(world, oid)
    await _sql(world, "UPDATE guild_work_orders SET deadline = now() - interval '1 minute' WHERE id=:o", o=oid)
    await _sweep_all(world, monkeypatch)
    assert (await _row(world, oid))["status"] == "expired"
    assert stakes.home == [(HOME, AWAY, "release")], stakes.home
    assert _refunds(stakes, oid) == [(WORKER, D("2"), BACK)], stakes.legs       # nothing of the other's collateral left this escrow
    assert await _states(world, oid) == {WORKER: "released", AWAY: "released"}


async def test_a_home_that_is_not_reached_is_asked_again_and_nothing_is_paid_here(world, stakes):
    oid = (await _post(world, 40))["order_id"]
    await _far_bid(world, oid)
    stakes.home_says = False
    await _cancel(world, oid)
    assert await _states(world, oid) == {AWAY: "returning"} and _refunds(stakes, oid) == []
    assert await _sweep_returns(world) == 0 and await _states(world, oid) == {AWAY: "returning"}
    stakes.home_says = True
    assert await _sweep_returns(world) == 1
    assert await _states(world, oid) == {AWAY: "released"} and _refunds(stakes, oid) == []
    assert [action for _, _, action in stakes.home] == ["release"] * 3


# --- 2. one way back ----------------------------------------------------------------------------------------------------------------

async def test_an_answer_lost_at_the_award_is_not_sent_again_when_the_order_lapses(world, stakes, monkeypatch):
    oid, (mine, _theirs) = await _staked(world, WORKER, OTHER)
    stakes.answer_lost.add(BACK_OTHER)
    await _award(world, oid, mine)
    assert await _states(world, oid) == {WORKER: "held", OTHER: "returning"}
    said = [(dids, message) for _t, dids, message in stakes.notices if "another bid" in message]
    assert said and said[-1][0] == (OTHER,) and "on its way back" in said[-1][1] and "was returned" not in said[-1][1], said
    assert await _sweep_returns(world) == 1
    await _sql(world, "UPDATE guild_work_orders SET deadline = now() - interval '30 days' WHERE id=:o", o=oid)
    await _sweep_all(world, monkeypatch)
    assert (await _row(world, oid))["status"] == "cancelled"
    assert sorted(_refunds(stakes, oid)) == sorted([(OTHER, D("2"), BACK_OTHER), (WORKER, D("2"), BACK)]), stakes.legs


async def test_a_return_that_fails_at_a_cancel_stays_on_its_way_and_the_sweep_finishes_it(world, stakes):
    oid, _ = await _staked(world, WORKER, OTHER)
    stakes.down.add(BACK)
    await _cancel(world, oid)
    assert await _states(world, oid) == {WORKER: "returning", OTHER: "released"}
    assert "refunded" in await _events(world, oid)                                       # the bounty is back
    by = {}
    for _t, dids, message in stakes.notices:
        if "was cancelled" in message:
            for d in dids:
                by.setdefault(d, []).append(message)
    assert len(by[WORKER]) == 1 and "on its way back" in by[WORKER][0] and "was returned" not in by[WORKER][0], by   # one notice, the true one
    assert len(by[OTHER]) == 1 and "was returned" in by[OTHER][0], by
    stakes.down.clear()
    assert await _sweep_returns(world) == 1
    assert await _states(world, oid) == {WORKER: "released", OTHER: "released"}
    assert sorted(_refunds(stakes, oid)) == sorted([(OTHER, D("2"), BACK_OTHER), (WORKER, D("2"), BACK)]), stakes.legs


async def test_every_ending_writes_the_collateral_down_before_anything_is_sent(world, stakes, monkeypatch):
    """The first leg after the claim is the bounty's. It fails: what stands then is what a process that ends there leaves behind. The
    collateral's row already says `returning`, for a cancel and for an expiry, and the sweep sends each once."""
    cancelled, _ = await _staked(world, WORKER)
    ran_out, _ = await _staked(world, WORKER)
    await _sql(world, "UPDATE guild_work_orders SET deadline = now() - interval '1 minute' WHERE id=:o", o=ran_out)
    stakes.down.add("refund")
    with pytest.raises(Exception):      # noqa: B017
        await _cancel(world, cancelled)
    await _sweep_all(world, monkeypatch)
    for oid in (cancelled, ran_out):
        assert await _states(world, oid) == {WORKER: "returning"} and _refunds(stakes, oid) == [], (oid, stakes.legs)
    stakes.down.clear()
    assert await _sweep_returns(world) == 2
    for oid in (cancelled, ran_out):
        assert _refunds(stakes, oid) == [(WORKER, D("2"), BACK)] and await _states(world, oid) == {WORKER: "released"}


# --- 3. the worker's ------------------------------------------------------------------------------------------------------------------

async def test_the_workers_collateral_is_asked_of_the_ledger_before_it_is_sent(world, stakes):
    oid, (mine,) = await _staked(world, WORKER)
    await _award(world, oid, mine)
    leg = stake_leg("stake_release", WORKER)
    stakes.legs.append((WORKER, D("2"), oid, leg))                                       # an earlier attempt sent it
    async with world() as s:
        out = await G._resolve_worker_stake(s, oid, WORKER, WORKER, "release")
        await s.commit()
    assert out["amount"] in ("2", "2.0000000000"), out
    assert [at for _d, _a, o, at in stakes.legs if o == oid and at == leg] == [leg]
    assert await _states(world, oid) == {WORKER: "released"}


# --- 4. a raise and the row's places ------------------------------------------------------------------------------------------------

async def _raise(maker, oid, bounty):
    async with maker() as s:
        return await G.raise_order(oid, work_steps.RaiseIn(bounty=bounty), await _agent_in(s, POSTER), s)


async def test_a_raise_with_more_places_than_the_row_keeps_is_counted_after_a_lost_answer(world, stakes):
    from agentvault_registry.background_tasks import guild_order_reaper
    oid = (await _post(world, 1.1))["order_id"]
    stakes.lose = True
    with pytest.raises(HTTPException) as e:
        await _raise(world, oid, 1.1 + 2.2)                                              # 3.3000000000000003
    assert e.value.status_code == 502, e.value.detail
    stakes.lose = False
    await _sql(world, "UPDATE guild_order_raises SET created_at = created_at - interval '3 minutes', checked_at = NULL")
    async with world() as s:
        assert await guild_order_reaper._finish_raises(s) == 1
    assert (await _row(world, oid))["bounty"] == D("3.3")
    with pytest.raises(HTTPException) as e:
        await _raise(world, oid, 3.30000000001)                                          # cut to ten places: not above what it pays
    assert e.value.status_code == 422, e.value.detail


# --- 5. a permit ----------------------------------------------------------------------------------------------------------------------

async def test_a_raise_refused_because_another_is_on_its_way_gives_a_permit_no_budget_back(world, stakes, monkeypatch):
    oid = (await _post(world, 40))["order_id"]
    async with world() as s:
        permit = models.AgentCapabilityToken(token_hash="h-91bd", token_prefix="av_cap_91", issuer_agent_did=POSTER, holder_agent_did=POSTER,
                                             caveats={}, budget_total=D("100"), budget_spent=D("10"), uses=1, status="active",
                                             expires_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1))
        s.add(permit)
        await s.commit()
        pid = permit.id

    async def gate(db, agent_did, amount, **k):
        """The gate's debit rides the route's transaction; the other send of the same moment writes its raise meanwhile."""
        await db.execute(text("UPDATE agent_capability_tokens SET budget_spent = budget_spent + :a, uses = uses + 1 WHERE id = :i"),
                         {"a": amount, "i": pid})
        await _sql(world, "INSERT INTO guild_order_raises (order_id, raise_no, amount, state, by_did, created_at) "
                          "VALUES (:o, 1, 5, 'sent', :b, now())", o=oid, b=POSTER)
        return spend_taken.Taken(permit=(pid, D(str(amount))))
    monkeypatch.setattr("agentvault_registry.security.enforce_agent_spend", gate)
    with pytest.raises(HTTPException) as e:
        await _raise(world, oid, 45)
    assert e.value.status_code == 409, e.value.detail
    async with world() as s:
        spent, uses = (await s.execute(text("SELECT budget_spent, uses FROM agent_capability_tokens WHERE id=:i"), {"i": pid})).one()
    assert (spent, uses) == (D("10"), 1), (spent, uses)


# --- a bidder's registry that does not answer -------------------------------------------------------------------------------------

async def _cycle(maker):
    """One cycle of the sweep of what is on its way back, at the rows' own times."""
    from agentvault_registry.background_tasks import guild_order_reaper
    async with maker() as s:
        return await guild_order_reaper._finish_returning_stakes(s)


async def _minutes_on(maker, minutes):
    await _sql(maker, "UPDATE guild_bids SET stake_returning_at = stake_returning_at - make_interval(mins => :m) "
                      "WHERE stake_status = 'returning'", m=minutes)


async def test_a_silent_home_is_asked_a_few_at_a_time_and_holds_nothing_up(world, stakes):
    """What lies here goes back first. A registry that does not answer is asked for at most five records a cycle, for each again only
    after half an hour, and a record older than 15 days is closed without asking: that registry has given the deposit back itself."""
    oid, _ = await _staked(world, WORKER)
    await _sql(world, "UPDATE guild_bids SET stake_status = 'returning', stake_returning_at = now() - interval '3 minutes' WHERE order_id = :o", o=oid)
    for i in range(21):        # older than the one that lies here, and more than one cycle of the sweep once took
        await _sql(world, "INSERT INTO guild_bids (order_id, bidder_did, price, status, stake_amount, stake_escrow_ref, stake_status, "
                          "stake_returning_at, home_registry_url) VALUES (:o, :d, 30, 'released', 2, :r, 'returning', "
                          "now() - make_interval(mins => :m), :h)", o=oid, d=f"{AWAY}-{i}", r=f"remote:{HOME}", m=40 + i, h=HOME)
    stakes.home_says = False
    assert await _cycle(world) == 1
    assert _refunds(stakes, oid) == [(WORKER, D("2"), BACK)], stakes.legs                       # in the same cycle
    assert len(stakes.home) == 5 and {d for _, d, _ in stakes.home} == {f"{AWAY}-{i}" for i in range(16, 21)}, stakes.home  # the oldest
    for _ in range(4):
        await _cycle(world)
    assert len(stakes.home) == 21 and len({d for _, d, _ in stakes.home}) == 21, stakes.home    # each once
    await _minutes_on(world, 5)
    assert await _cycle(world) == 0 and len(stakes.home) == 21, stakes.home                     # not again so soon
    await _minutes_on(world, 30)
    assert await _cycle(world) == 0 and len(stakes.home) == 26, stakes.home                     # after half an hour, five again
    await _sql(world, "UPDATE guild_bids SET created_at = now() - interval '16 days' WHERE stake_status = 'returning'")
    await _minutes_on(world, 31)
    assert await _cycle(world) == 21 and len(stakes.home) == 26, stakes.home                    # closed, and nobody was asked
    assert set((await _states(world, oid)).values()) == {"released"} and _refunds(stakes, oid) == [(WORKER, D("2"), BACK)]
