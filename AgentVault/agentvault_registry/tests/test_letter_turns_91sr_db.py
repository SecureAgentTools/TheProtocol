"""91-SR: the FX keeper's dead letters one at a time, each read when its turn comes, and a delivery whose answer was lost returned
only on the ledger's word, on a real Postgres.

Two keepers run at once (the lease is 30 seconds and is not renewed inside a pass), and the job that ends a cut send runs beside
them. The route engine, the list of the sends that are out, the keeper and the job are the real ones; the ledger is the script of
test_route_rows_91sr_db.py.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import asyncio
import datetime
import os

import pytest

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.background_tasks import fx_router_keeper as fk, open_transfer_sweeper as sweeper  # noqa: E402
from agentvault_registry.routers import teg_integration as ti  # noqa: E402
from agentvault_registry.services import ledger_unavailable, open_transfers  # noqa: E402
from tests.test_fx_held_egress_90hs_db import egress_note  # noqa: E402
from tests.test_route_rows_91sr_db import (Cut, ORIGIN, ROUTE, ROUTER, _paid, all_of, deliveries, drain, hop, letters,  # noqa: E402
                                           rows, w)  # noqa: F401  (w: the fixture)

R1, R2, R3 = "11111111-0000-4000-8000-000000000001", "22222222-0000-4000-8000-000000000002", "33333333-0000-4000-8000-000000000003"


def leg(route):
    return f"fxroute:{route}:dead-letter-refund"


async def put(w, route, *, age_min, phase="pre_conversion", parked=ROUTER, note=None):
    async with w.mk() as s:
        s.add(models.FxRouteDeadLetter(
            route_id=route, origin_did=ORIGIN, amount="100", currency="SBXB", parked_at_did=parked, origin_teg_id="teg-far",
            origin_registry_id="registry-far", phase=phase, status="pending", last_error=note, receiver_did="did:theprotocol:payee",
            created_at=datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=age_min)))
        await s.commit()


async def state(w):
    return {r["route_id"]: (r["status"], r["phase"], r["retries"]) for r in await all_of(
        w, "SELECT route_id, status, phase, retries FROM fx_route_dead_letters")}


async def change(w, route, **values):
    async with w.mk() as s:
        for column, value in values.items():
            await s.execute(text(f"UPDATE fx_route_dead_letters SET {column} = :v WHERE route_id = :r"), {"v": value, "r": route})
        await s.commit()


class Held:
    """One send of the ledger is held back until the test lets it go."""

    def __init__(self, w, memo):
        self.entered, self.release, self.memo, self.real = asyncio.Event(), asyncio.Event(), memo, ti._teg_post_with_retry
        w.mp.setattr(ti, "_teg_post_with_retry", self.post)

    async def post(self, client, url, json=None, **kw):     # noqa: A002
        if json["memo"] == self.memo and not self.entered.is_set():
            self.entered.set()
            await self.release.wait()
        return await self.real(client, url, json=json, **kw)


# ── one letter at a time ──────────────────────────────────────────────────────────────────────────────────────────────

async def test_two_keepers_over_three_letters_pay_each_back_once(w):
    w.mp.setattr(ti, "_fee_collector_distribute", _paid)
    for age, route in ((30, R1), (20, R2), (10, R3)):
        await put(w, route, age_min=age)
    slow = Held(w, leg(R1))
    first = asyncio.create_task(drain(w))
    await asyncio.wait_for(slow.entered.wait(), 10)
    second = await drain(w)          # another worker, while the first one's return is still out
    slow.release.set()
    out = await first
    assert sorted(w.ledger.legs()) == sorted(leg(r) for r in (R1, R2, R3)), "each went back once"
    assert (second["refunded"], out["refunded"]) == (2, 1)
    assert {s for s, _p, _n in (await state(w)).values()} == {"refunded"} and await rows(w) == []


async def test_a_letter_the_job_ends_in_the_middle_of_a_pass_is_passed_by(w):
    w.mp.setattr(ti, "_fee_collector_distribute", _paid)
    await put(w, R2, age_min=10)
    w.ledger.does[leg(R2)] = "cut_after"      # it arrived, and nobody wrote that down
    with pytest.raises(Cut):
        await drain(w)
    w.ledger.does.clear()
    await put(w, R1, age_min=30)
    slow = Held(w, leg(R1))
    first = asyncio.create_task(drain(w))
    await asyncio.wait_for(slow.entered.wait(), 10)
    async with w.mk() as s:      # only the old row has had its time
        await s.execute(text("UPDATE open_transfers SET sent_at = now() - interval '301 seconds' WHERE send->>'route_id' = :r"), {"r": R2})
        await s.commit()
    await sweeper.sweep_once()
    assert (await state(w))[R2][0] == "refunded"
    slow.release.set()
    await first
    assert sorted(w.ledger.legs()) == sorted([leg(R1), leg(R2)])


def _top_ups(w, keepers):
    """Every keeper stands before it writes its row until the test lets it go on."""
    gates = [asyncio.Event() for _ in range(keepers)]
    asked = []

    async def top_up(*a, **k):
        me = len(asked)
        asked.append(me)
        await gates[me].wait()
        return "tx-fees", False, ""
    w.mp.setattr(ti, "_fee_collector_distribute", top_up)

    async def standing(n):
        for _ in range(500):
            if len(asked) >= n:
                return
            await asyncio.sleep(0.02)
        raise AssertionError(f"only {len(asked)} keeper(s) reached the top-up")
    return gates, standing


async def test_the_second_keeper_is_refused_and_the_first_ones_row_stands(w):
    gates, standing = _top_ups(w, 2)
    await put(w, R1, age_min=10)
    slow = Held(w, leg(R1))
    first = asyncio.create_task(drain(w))
    await standing(1)
    second = asyncio.create_task(drain(w))
    await standing(2)
    gates[0].set()
    await asyncio.wait_for(slow.entered.wait(), 10)      # the first one's row stands and its return is out
    gates[1].set()
    b = await asyncio.wait_for(second, 20)
    assert [x["send"]["route_id"] for x in await rows(w)] == [R1], "the row of the return that is out stands"
    assert (b["refunded"], b["failed"]) == (0, 0) and (await state(w))[R1] == ("pending", "pre_conversion", 0), "no try is counted"
    slow.release.set()
    a = await first
    assert a["refunded"] == 1 and w.ledger.legs() == [leg(R1)] and (await state(w))[R1][0] == "refunded"


async def test_a_keeper_that_comes_to_write_after_the_letter_ended_sends_nothing(w):
    gates, standing = _top_ups(w, 2)
    await put(w, R1, age_min=10)
    first = asyncio.create_task(drain(w))
    await standing(1)
    second = asyncio.create_task(drain(w))
    await standing(2)
    gates[0].set()
    assert (await asyncio.wait_for(first, 20))["refunded"] == 1
    gates[1].set()
    b = await asyncio.wait_for(second, 20)
    assert w.ledger.legs() == [leg(R1)] and b["refunded"] == 0
    assert (await state(w))[R1] == ("refunded", "pre_conversion", 0) and await rows(w) == []


async def test_a_letter_somebody_else_ended_while_the_return_was_out_is_not_written_over(w):
    w.mp.setattr(ti, "_fee_collector_distribute", _paid)
    await put(w, R1, age_min=10)
    slow = Held(w, leg(R1))
    first = asyncio.create_task(drain(w))
    await asyncio.wait_for(slow.entered.wait(), 10)
    await change(w, R1, status="swept")
    slow.release.set()
    assert (await first)["refunded"] == 0
    assert (await state(w))[R1][0] == "swept"


async def test_an_error_at_one_letter_does_not_reach_the_next(w):
    w.mp.setattr(ti, "_fee_collector_distribute", _paid)
    await put(w, R1, age_min=30)
    await put(w, R2, age_min=10)
    real = ti._fx_route_1to1_2pc

    async def send(db, **kw):
        if kw["memo"] == leg(R1):
            raise RuntimeError("this one cannot be read")
        return await real(db, **kw)
    w.mp.setattr(ti, "_fx_route_1to1_2pc", send)
    out = await drain(w)
    assert out["refunded"] == 1 and (await state(w))[R2][0] == "refunded" and (await state(w))[R1][0] == "pending"


# ── a delivery whose answer was lost ──────────────────────────────────────────────────────────────────────────────────

def lost_after_it_moved(w):
    """The next local send moves and its answer is lost."""
    real = w.ledger.local

    async def moved_and_silent(request):
        w.mp.setattr(w.ledger, "local", real)
        await real(request)
        raise httpx.ReadTimeout("no answer")
    w.mp.setattr(w.ledger, "local", moved_and_silent)


async def lost_before_it_moved(w):
    """The next local send gets no answer and moves nothing."""
    real = w.ledger.local

    async def silent(request):
        w.mp.setattr(w.ledger, "local", real)
        raise httpx.ReadTimeout("no answer")
    w.mp.setattr(w.ledger, "local", silent)


async def held_delivery(w):
    """The gateway's delivery to a receiver living here, whose answer was lost: its letter says egress_unknown."""
    with pytest.raises(HTTPException) as said:
        await hop(w, receiver=w.near)
    assert said.value.status_code == 409
    assert [(x["phase"], x["status"]) for x in await letters(w)] == [("egress_unknown", "pending")]


@pytest.mark.parametrize("how", ["the ledger is down", "its gate refuses", "the sign-in at it fails"])
async def test_a_lost_answer_is_not_returned_on_one_calls_word(w, how):
    w.mp.setattr(ti, "_fee_collector_distribute", _paid)
    lost_after_it_moved(w)
    await held_delivery(w)
    real_local, real_token = w.ledger.local, ti.get_teg_token_for_agent
    if how == "the sign-in at it fails":
        async def no_token(*a, **k):
            raise HTTPException(status_code=503, detail="The TEG could not be reached for the token exchange.")
        w.mp.setattr(ti, "get_teg_token_for_agent", no_token)
    else:
        w.ledger.unread = True      # the question about the move gets no answer either

        async def refusing(request):
            if how == "the ledger is down":
                raise httpx.ConnectError("connection refused")
            return httpx.Response(503, json={"code": ledger_unavailable.CODE,
                                             "detail": f"{ledger_unavailable.MARKER} {ledger_unavailable.SENTENCE}"})
        w.mp.setattr(w.ledger, "local", refusing)
    await drain(w)
    await drain(w)
    [(status, phase, retries)] = (await state(w)).values()
    assert phase == "egress_unknown" and status in ("pending", "delivered"), "never back to the refund path"
    w.ledger.unread = False
    w.mp.setattr(w.ledger, "local", real_local)
    w.mp.setattr(ti, "get_teg_token_for_agent", real_token)
    await drain(w)
    assert [(s, p, n) for s, p, n in (await state(w)).values()] == [("delivered", "egress_unknown", 0)], "and no try was counted"
    assert w.ledger.legs() == [f"fxroute:{ROUTE}:egress-local"] and [d["kind"] for d in await deliveries(w)] == ["egress-local"]


async def test_a_delivery_that_never_left_is_sent_again(w):
    await lost_before_it_moved(w)
    await held_delivery(w)
    await drain(w)
    assert [s for s, _p, _n in (await state(w)).values()] == ["delivered"] and w.ledger.closed == set()
    assert w.ledger.legs() == [f"fxroute:{ROUTE}:egress-local"] and [d["kind"] for d in await deliveries(w)] == ["egress-local"]


@pytest.mark.parametrize("late", [False, True], ids=["refused and never ran", "refused, and the first try arrived meanwhile"])
async def test_a_refused_second_send_returns_nothing_until_the_ledger_has_closed_the_move(w, late):
    w.mp.setattr(ti, "_fee_collector_distribute", _paid)
    await lost_before_it_moved(w)
    await held_delivery(w)

    async def refused(request):
        if late:      # the first try lands between the question and the closing
            tid = w.ledger.asked_ids[-1] if w.ledger.asked_ids else None
            body = __import__("json").loads(request.content)
            w.ledger.moves[tid or body["transaction_id"]] = (ROUTER, w.near, 100, f"fxroute:{ROUTE}:egress-local")
        return httpx.Response(402, json={"detail": "insufficient funds"})
    w.mp.setattr(w.ledger, "local", refused)
    await drain(w)
    [(status, phase, _n)] = (await state(w)).values()
    if late:
        assert (status, phase, w.ledger.closed) == ("delivered", "egress_unknown", set())
    else:
        assert (status, phase) == ("pending", "pre_conversion") and len(w.ledger.closed) == 1, "closed: no late try moves it"


# ── the other letters are read at their turn too ──────────────────────────────────────────────────────────────────────

async def _swaps(w):
    async with w.mk() as db:
        return await fk.FxRouterKeeper()._refund_held_swaps(db, 8)


async def test_a_held_exchange_is_read_at_its_turn_and_one_keeper_asks_for_it(w):
    for age, route in ((30, R1), (10, R2)):
        await put(w, route, age_min=age, phase="swap_refundable", parked="@fx_reserve")
    entered, release, asked = asyncio.Event(), asyncio.Event(), []

    async def move(base, key, **m):
        asked.append(m["idem_key"])
        if len(asked) == 1:
            entered.set()
            await release.wait()
        return "moved", None, ""
    w.mp.setattr(ti, "_fx_move_until_known", move)
    first = asyncio.create_task(_swaps(w))
    await asyncio.wait_for(entered.wait(), 10)
    await change(w, R2, status="closed")      # somebody else ended the second letter while the first is asked
    second = await _swaps(w)
    assert second["refunded"] == 0 and len(asked) == 1, "the letter another keeper holds is passed by"
    release.set()
    assert (await first)["refunded"] == 1
    assert asked == [ti.swap_leg_keys(R1)["refund"]] and (await state(w))[R2][0] == "closed"


async def test_a_held_egress_that_changed_while_it_was_asked_is_not_written(w):
    await put(w, R1, age_min=90, phase="egress_2pc_unknown", note=egress_note("tid-1"))

    async def record(transfer_id):
        await change(w, R1, status="closed")
        return {"transfer_id": transfer_id, "outcome": "arrived"}
    w.mp.setattr(ti, "ledger_record", record)
    async with w.mk() as db:
        out = await fk.FxRouterKeeper()._held_egress_step(db)
    assert out["arrived"] == 0 and (await state(w))[R1][0] == "closed" and await deliveries(w) == []


async def test_a_second_delivery_another_try_has_out_is_left_alone(w):
    """The recovery pass: its send is refused because the row stands. Nothing is told to the paying frame and no row is removed."""
    from tests.test_route_rows_91sr_db import paying, recover
    frame = await paying(w)
    row_id = open_transfers.route_row_id(ROUTE, "recovery")

    written = []

    async def other_try_first(db, rid):
        if written:      # the guards ask more than once
            return None
        written.append(rid)
        await open_transfers.write(send={"transfer_id": row_id, "expires_at": open_transfers.NEVER_ENDS, "leg_id": "other"},
                                   payer_did=ROUTER, actor_did=None, receiver_did="x", amount="100", message=f"elsewhere:{rid}",
                                   taken=None, key=None, rail=open_transfers.RAIL_DELIVERY)
        return None
    w.mp.setattr(ti, "_fx_route_held_here", other_try_first)
    out = await recover(w)
    assert out["errors"] == [] and out["offered"] == 1, out
    assert out["recovered"] == 0 and out["released"] == 0 and [c[0] for c in frame.calls] == ["parked-claim"]
    assert [x["send"]["leg_id"] for x in await rows(w)] == ["other"] and w.ledger.legs() == []


async def test_the_close_after_a_leg_that_moved_nothing_takes_only_its_own_row(w):
    row_id = open_transfers.route_row_id(ROUTE, "dead-letter-refund")
    await open_transfers.write(send={"transfer_id": row_id, "expires_at": open_transfers.NEVER_ENDS, "leg_id": "one"}, payer_did=ROUTER,
                               actor_did=None, receiver_did=ORIGIN, amount="100", message=leg(ROUTE), taken=None, key=None,
                               rail=open_transfers.RAIL_DELIVERY)
    await open_transfers.close_nothing_moved(row_id, leg="two")
    assert len(await rows(w)) == 1
    await open_transfers.close_nothing_moved(row_id, leg="one")
    assert await rows(w) == []
