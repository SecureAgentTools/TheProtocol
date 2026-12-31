"""V0691 91-BD on a REAL Postgres through the routes' own functions (asyncpg): the poster of an open order raises what it pays or moves its
date later.

  1. A raise escrows the difference under its own name, grows the amount once and is written into the history. It only goes up.
  2. The limit per payment and the approval judge the new amount; the day counts what is added.
  3. One raise at a time. A lost answer of the ledger: the raise stays on the way and nothing is sent again; the reaper counts it once, or
     closes it when the ledger has nothing after ten minutes. A refused deposit closes it at once and counts nothing.
  4. A raise and an award in the same moment: either the winner's order includes the raise, or the raise goes back whole.
  5. Units that arrive after the reaper closed the raise go back.
  6. Extend moves the date later only, within 30 days, and moves no units.
  7. An order that expires or is cancelled after a raise refunds the raised amount.

Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...). Skipped, never silently passed.
"""
from __future__ import annotations

import asyncio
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
from agentvault_registry.services import work_steps  # noqa: E402
from agentvault_registry.services.guild_escrow import GuildEscrowError  # noqa: E402
from tests.test_guild_awarded_price_90gp_db import (  # noqa: E402,F401  (`world` and `ledger` are that file's fixtures)
    D, OTHER, POSTER, WORKER, _agent_in, _bid, _events, _post, _row, ledger, world,
)


@pytest.fixture()
def money(ledger, monkeypatch):
    """The ledger with each deposit under its own leg's name. `refuse`: the next deposit takes nothing; `lose`: it moves and its answer is
    lost; `drop`: it gets no answer and moves nothing."""
    ledger.refuse, ledger.lose, ledger.drop = False, False, False

    async def deposit(did, amount, oid, leg="hold", **k):
        if ledger.refuse:
            raise GuildEscrowError(402, "insufficient balance")
        if ledger.drop:
            raise GuildEscrowError(503, "no answer")
        ledger.legs.append((did, D(str(amount)), oid, leg))
        if ledger.lose:
            raise GuildEscrowError(503, "the answer was lost")
    monkeypatch.setattr(G.guild_escrow, "escrow_deposit", deposit)
    return ledger


async def _raise(maker, oid, bounty, who=POSTER):
    async with maker() as s:
        return await G.raise_order(oid, work_steps.RaiseIn(bounty=bounty), await _agent_in(s, who), s)


async def _extend(maker, oid, until, who=POSTER):
    async with maker() as s:
        return await G.extend_order(oid, work_steps.ExtendIn(until=until), await _agent_in(s, who), s)


async def _award(maker, oid, bid_id, **body):
    async with maker() as s:
        return await G.award(oid, G.AwardIn(bid_id=bid_id, **body), await _agent_in(s, POSTER), s)


async def _refused(call, code, words):
    with pytest.raises(HTTPException) as e:
        await call
    assert (e.value.status_code, words in str(e.value.detail)) == (code, True), (e.value.status_code, e.value.detail)


async def _raises(maker, oid):
    async with maker() as s:
        return [(r["raise_no"], r["amount"], r["state"]) for r in (await s.execute(text(
            "SELECT raise_no, amount, state FROM guild_order_raises WHERE order_id=:o ORDER BY raise_no"), {"o": oid})).mappings().all()]


async def _age(maker, minutes):
    """The reaper looks at a raise two minutes after it was last asked about, and closes one only ten minutes after it was made."""
    async with maker() as s:
        await s.execute(text("UPDATE guild_order_raises SET created_at = created_at - make_interval(mins => :m), "
                             "checked_at = checked_at - make_interval(mins => :m)"), {"m": minutes})
        await s.commit()


async def _reap(maker):
    from agentvault_registry.background_tasks import guild_order_reaper
    async with maker() as s:
        return await guild_order_reaper._finish_raises(s)


# --- 1. a raise ---------------------------------------------------------------------------------------------------------------------

async def test_a_raise_escrows_the_difference_and_grows_the_amount_once(world, money):
    oid = (await _post(world, 40))["order_id"]
    await _refused(_raise(world, oid, 40), 422, "names a higher amount")
    await _refused(_raise(world, oid, 30), 422, "names a higher amount")
    await _refused(_raise(world, oid, 50, who=OTHER), 403, "Only the poster")
    out = await _raise(world, oid, 50)
    assert (out["bounty"], out["added"]) == (50.0, 10.0), out
    assert (await _row(world, oid))["bounty"] == D("50")
    assert money.of(oid, "raise:1") == [(POSTER, D("10"))]
    payload, actor = (await _events(world, oid))["raised"]
    assert actor == POSTER and payload == {"added": "10", "bounty_before": "40", "bounty": "50"}, payload
    assert await _raises(world, oid) == [(1, D("10"), "counted")]
    await _raise(world, oid, 55)
    assert money.of(oid, "raise:2") == [(POSTER, D("5"))] and (await _row(world, oid))["bounty"] == D("55")


async def test_a_refused_deposit_raises_nothing(world, money):
    oid = (await _post(world, 40))["order_id"]
    money.refuse = True
    await _refused(_raise(world, oid, 50), 402, "Escrow failed")
    assert (await _row(world, oid))["bounty"] == D("40")
    assert await _raises(world, oid) == [(1, D("10"), "closed")]
    money.refuse = False
    await _raise(world, oid, 50)                                   # the next one has the next number
    assert money.of(oid, "raise:2") == [(POSTER, D("10"))]


# --- 2. the poster's limits ---------------------------------------------------------------------------------------------------------

async def test_the_limit_per_payment_judges_the_new_amount_and_the_day_counts_what_is_added(world, money, monkeypatch):
    monkeypatch.setenv("AGENT_RBAC_MODE", "enforce")
    async with world() as s:
        s.add(models.AgentSpendPolicy(agent_did=POSTER, max_per_tx=D("45"), max_per_day=D("100"), counterparty_mode="any"))
        await s.commit()
    oid = (await _post(world, 40))["order_id"]
    await _refused(_raise(world, oid, 46), 403, "per_tx_cap_exceeded")          # 6 more, but the order would pay 46
    assert money.of(oid, "raise:1") == []
    await _raise(world, oid, 45)
    async with world() as s:
        counted = [r for r, in (await s.execute(text(
            "SELECT amount FROM agent_spend_admitted WHERE agent_did=:d ORDER BY id"), {"d": POSTER})).all()]
    assert counted == [D("40"), D("5")], counted


async def test_the_approval_for_a_raise_says_both_numbers_and_pays_nothing_else(world, money, monkeypatch):
    from agentvault_registry.services import spend_approvals
    monkeypatch.setenv("AGENT_RBAC_MODE", "enforce")
    monkeypatch.setattr("agentvault_registry.database.get_async_session_maker", lambda: world)      # the step-up's own session
    told = []

    async def notify(developer_id, approval_id, title, message, priority="high"):
        told.append(message)
    monkeypatch.setattr(spend_approvals, "_notify", notify)
    async with world() as s:
        s.add(models.AgentSpendPolicy(agent_did=POSTER, require_approval_above=D("30"), counterparty_mode="any"))
        await s.commit()

    async def asked():
        async with world() as s:
            return [tuple(r) for r in (await s.execute(text(
                "SELECT amount, about, status FROM agent_spend_approvals ORDER BY created_at, id"))).all()]

    oid = (await _post(world, 20))["order_id"]                                  # below the threshold: nothing is asked
    words = 'raises its open order "A task" from 20 to 50 ECU: 30 ECU leave now'
    await _refused(_raise(world, oid, 50), 403, "approval_pending")
    assert await asked() == [(D("50"), words, "pending")] and words in told[-1], (await asked(), told)

    await _refused(_post(world, 50), 403, "approval_pending")                   # a post asks for itself, without words, as before
    assert [(a, w) for a, w, _ in await asked()] == [(D("50"), words), (D("50"), None)] and "asks to spend 50" in told[-1], told

    async with world() as s:
        await s.execute(text("UPDATE agent_spend_approvals SET status='approved', resolved_at=now(), "
                             "expires_at=now() + interval '10 minutes' WHERE about IS NOT NULL"))
        await s.commit()
    await _refused(_post(world, 50), 403, "approval_pending")                   # the yes to the raise is not a yes to a post of 50
    assert (await _raise(world, oid, 50))["bounty"] == 50.0
    assert [status for _, w, status in await asked() if w] == ["consumed"]


def test_the_agents_line_names_which_ask_was_decided():
    from agentvault_registry.services import step_notices
    facts = {"id": "spa_1", "bounty": "50", "currency": "ECU", "about": 'raises its open order "A task" from 40 to 50 ECU: 10 ECU leave now'}
    said = step_notices.sentence("S3", facts)
    assert said.startswith("Your spend request of 50 ECU was refused. It is the one that raises its open order") and "10 ECU leave now." in said, said
    assert "It is the one" not in step_notices.sentence("S3", {**facts, "about": None})


def test_the_words_of_a_raise_carry_one_cut_line_of_the_title():
    said = G._raise_words("A\nvery\t long\x07 title " + "x" * 80, D("40"), D("50"), D("10"), "ECU")
    assert said.startswith('raises its open order "A very long title x') and said.endswith('…" from 40 to 50 ECU: 10 ECU leave now'), said
    assert len(said) <= 200 and said.isprintable(), said


# --- 3. one at a time, and a lost answer --------------------------------------------------------------------------------------------

async def test_a_lost_answer_stays_on_the_way_and_the_reaper_counts_it_once(world, money):
    oid = (await _post(world, 40))["order_id"]
    money.lose = True
    await _refused(_raise(world, oid, 50), 502, "Do not send it again")
    money.lose = False
    assert (await _row(world, oid))["bounty"] == D("40") and await _raises(world, oid) == [(1, D("10"), "sent")]
    async with world() as s:
        assert (await G.order_detail(oid, s, None, None))["order"]["raise_pending"] == "10"
    await _refused(_raise(world, oid, 60), 409, "is on the way already")
    assert await _reap(world) == 0                                 # asked a moment ago
    await _age(world, 3)
    assert await _reap(world) == 1
    assert (await _row(world, oid))["bounty"] == D("50") and await _raises(world, oid) == [(1, D("10"), "counted")]
    await _age(world, 30)
    assert await _reap(world) == 0 and (await _row(world, oid))["bounty"] == D("50")
    assert money.of(oid, "raise:1") == [(POSTER, D("10"))]         # one deposit


async def test_a_deposit_the_ledger_never_saw_is_closed_after_ten_minutes(world, money):
    oid = (await _post(world, 40))["order_id"]
    money.drop = True
    await _refused(_raise(world, oid, 50), 502, "Do not send it again")
    money.drop = False
    await _age(world, 3)
    assert await _reap(world) == 0 and await _raises(world, oid) == [(1, D("10"), "sent")]     # not before ten minutes
    await _age(world, 8)
    assert await _reap(world) == 1 and await _raises(world, oid) == [(1, D("10"), "closed")]
    payload, _ = (await _events(world, oid))["raise_ended"]
    assert (payload["why"], payload["back"]) == ("not_taken", False), payload
    await _raise(world, oid, 50)
    assert (await _row(world, oid))["bounty"] == D("50")


async def test_units_that_arrive_after_the_reaper_closed_the_raise_go_back(world, money, monkeypatch):
    oid = (await _post(world, 40))["order_id"]
    take = G.guild_escrow.escrow_deposit

    async def slow(*a, **k):
        await _age(world, 11)
        assert await _reap(world) == 1                             # the reaper finds nothing yet and closes it
        await take(*a, **k)
    monkeypatch.setattr(G.guild_escrow, "escrow_deposit", slow)
    await _refused(_raise(world, oid, 50), 409, "went back to you")
    assert (await _row(world, oid))["bounty"] == D("40") and await _raises(world, oid) == [(1, D("10"), "returned")]
    assert money.of(oid, "raise_back:1") == [(POSTER, D("10"))]


# --- 4. the same moment -------------------------------------------------------------------------------------------------------------

async def test_an_award_between_the_deposit_and_the_count_sends_the_raise_back(world, money, monkeypatch):
    oid = (await _post(world, 40))["order_id"]
    bid_id = (await _bid(world, oid, 30))["bid_id"]
    take = G.guild_escrow.escrow_deposit

    async def awarded_meanwhile(did, amount, o, leg="hold", **k):
        await take(did, amount, o, leg, **k)
        if leg.startswith("raise:"):
            await _award(world, o, bid_id)
    monkeypatch.setattr(G.guild_escrow, "escrow_deposit", awarded_meanwhile)
    await _refused(_raise(world, oid, 50), 409, "went back to you")
    row = await _row(world, oid)
    assert (row["status"], row["bounty"]) == ("awarded", D("30"))
    assert await _raises(world, oid) == [(1, D("10"), "returned")]
    assert money.of(oid, "raise_back:1") == [(POSTER, D("10"))]


async def test_an_award_waits_for_a_raise_being_counted_and_pays_the_rest_of_the_new_amount(world, money, monkeypatch):
    oid = (await _post(world, 40))["order_id"]
    bid_id = (await _bid(world, oid, 30))["bid_id"]
    holding, go = asyncio.Event(), asyncio.Event()
    written = G._audit

    async def held(db, o, seq, etype, *a):
        await written(db, o, seq, etype, *a)
        if etype == "raised":
            holding.set()
            await go.wait()
    monkeypatch.setattr(G, "_audit", held)
    raising = asyncio.create_task(_raise(world, oid, 50))
    await asyncio.wait_for(holding.wait(), 10)
    award = asyncio.create_task(_award(world, oid, bid_id))
    done, _ = await asyncio.wait({award}, timeout=1.5)
    assert not done, "the award did not wait for the order's row"
    go.set()
    assert (await asyncio.wait_for(raising, 10))["bounty"] == 50.0
    out = await asyncio.wait_for(award, 10)
    assert (out["bounty"], out["posted_bounty"], out["returned"]) == (30.0, 50.0, 20.0), out


async def test_a_return_that_did_not_answer_is_finished_by_the_reaper_and_sent_once(world, money, monkeypatch):
    oid = (await _post(world, 40))["order_id"]
    bid_id = (await _bid(world, oid, 30))["bid_id"]
    take = G.guild_escrow.escrow_deposit
    money.answer_lost.add("raise_back:1")

    async def awarded_meanwhile(did, amount, o, leg="hold", **k):
        await take(did, amount, o, leg, **k)
        if leg.startswith("raise:"):
            await _award(world, o, bid_id)
    monkeypatch.setattr(G.guild_escrow, "escrow_deposit", awarded_meanwhile)
    await _refused(_raise(world, oid, 50), 409, "on its way back")
    assert await _raises(world, oid) == [(1, D("10"), "returning")]
    await _age(world, 3)
    assert await _reap(world) == 1
    assert await _raises(world, oid) == [(1, D("10"), "returned")]
    assert money.of(oid, "raise_back:1") == [(POSTER, D("10"))]


# --- 6. extend ----------------------------------------------------------------------------------------------------------------------

async def test_the_date_moves_later_only_and_no_units_move(world, money):
    now = dt.datetime.now(dt.timezone.utc)
    oid = (await _post(world, 40, deadline_seconds=86400))["order_id"]
    legs = list(money.legs)
    out = await _extend(world, oid, now + dt.timedelta(days=5))
    assert out["deadline"].startswith((now + dt.timedelta(days=5)).date().isoformat()), out
    await _refused(_extend(world, oid, now + dt.timedelta(days=4)), 422, "later than")
    await _refused(_extend(world, oid, now + dt.timedelta(days=31)), 422, "At most 30 days")
    await _refused(_extend(world, oid, now + dt.timedelta(days=6), who=OTHER), 403, "Only the poster")
    payload, actor = (await _events(world, oid))["extended"]
    assert actor == POSTER and set(payload) == {"until", "before"}, payload
    assert money.legs == legs
    bare = (await _post(world, 40))["order_id"]
    async with world() as s:
        await s.execute(text("UPDATE guild_work_orders SET deadline = NULL WHERE id=:o"), {"o": bare})
        await s.commit()
    await _refused(_extend(world, bare, now + dt.timedelta(days=2)), 409, "no date")


# --- 7. the end of a raised order -----------------------------------------------------------------------------------------------------

def _sweep_that_reads_first(world, monkeypatch, then):
    """The expiry sweep alone, with `then` run between its read of the orders past their date and its claim of them."""
    from agentvault_registry.background_tasks import guild_order_reaper as R
    once = [then]

    def session():
        s = world()
        run = s.execute

        async def execute(statement, *a, **k):
            out = await run(statement, *a, **k)
            if once and "deadline <= now() LIMIT" in str(statement) and "status='open'" in str(statement):
                await once.pop()()
            return out
        s.execute = execute
        return s

    async def quiet(db):
        return 0
    monkeypatch.setattr(R, "AsyncSessionLocal", session)
    for name in ("_sweep_other_networks", "_sweep_stuck_money_states", "_sweep_owed_splits", "_sweep_abandoned_submitted"):
        monkeypatch.setattr(R, name, quiet)
    return R._sweep_once


async def _date(world, oid, sql):
    async with world() as s:
        await s.execute(text(f"UPDATE guild_work_orders SET deadline = {sql} WHERE id=:o"), {"o": oid})
        await s.commit()


async def test_an_expired_order_that_was_raised_after_it_was_read_refunds_the_raised_amount(world, money, monkeypatch):
    oid = (await _post(world, 40, deadline_seconds=86400))["order_id"]
    await _date(world, oid, "now() - interval '1 minute'")

    async def raised_meanwhile():
        await _raise(world, oid, 50)
    await _sweep_that_reads_first(world, monkeypatch, raised_meanwhile)()
    assert (await _row(world, oid))["status"] == "expired"
    assert [a for _d, a in money.of(oid, "refund")] == [D("50")], money.legs


async def test_an_order_extended_after_the_sweep_read_it_does_not_expire(world, money, monkeypatch):
    now = dt.datetime.now(dt.timezone.utc)
    oid = (await _post(world, 40, deadline_seconds=86400))["order_id"]
    await _date(world, oid, "now() - interval '1 minute'")

    async def extended_meanwhile():
        await _extend(world, oid, now + dt.timedelta(days=3))
    await _sweep_that_reads_first(world, monkeypatch, extended_meanwhile)()
    assert (await _row(world, oid))["status"] == "open"
    assert money.of(oid, "refund") == [] and "expired" not in await _events(world, oid), money.legs


async def test_a_cancelled_order_that_was_raised_after_it_was_read_refunds_the_raised_amount(world, money, monkeypatch):
    oid = (await _post(world, 40))["order_id"]
    load, once = G._load, [True]

    async def read_then_raised(db, o):
        row = await load(db, o)
        if once:
            once.pop()
            await _raise(world, oid, 50)
        return row
    monkeypatch.setattr(G, "_load", read_then_raised)
    async with world() as s:
        await G.cancel(oid, await _agent_in(s, POSTER), s, body=None)
    assert not once and (await _row(world, oid))["status"] == "cancelled"
    assert [a for _d, a in money.of(oid, "refund")] == [D("50")], money.legs
