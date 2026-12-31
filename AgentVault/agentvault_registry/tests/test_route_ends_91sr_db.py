"""91-SR: what ends a route. A gateway's route that was not converted has ended when its units are delivered or back: until then its
claim stays open, its refusal says that it has not ended, and the sender asks again. A converted route ends with the refusal that says so.
On a real Postgres, with the route engine, the door, the job and the keeper the real ones and the ledger a script
(test_route_rows_91sr_db.py).

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import os
from datetime import timedelta

import pytest

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402

from agentvault_registry.routers import teg_integration as ti  # noqa: E402
from agentvault_registry.services import open_transfers  # noqa: E402
from tests.test_route_rows_91sr_db import (FAR, ORIGIN, PEER, ROUTE, ROUTER, _paid, all_of, claim, drain, job, letter,  # noqa: E402
                                           letters, rows, w)  # noqa: F401  (w: the fixture)

REFUND = f"fxroute:{ROUTE}:dead-letter-refund"
OWN = f"fxroute:{ROUTE}:refund"          # the hop's own return
NOBODY = "did:theprotocol:nowhere.example:payee"      # no registry knows it: the hop returns the payment itself


async def door(w, receiver=FAR, post_conversion=False, hop_budget=4, engine=None):
    """A presentation at the gateway's door (routers: fx_route_hop), its arrival checked."""
    w.mp.setattr(ti, "_fx_route_enabled", lambda: True)

    async def credit(db, route_id, amount):
        return {"sender": ORIGIN, "source_teg_id": "teg-origin", "credited": amount}
    w.mp.setattr(ti, "_fx_hop_ingress_credit", credit)
    if engine is not None:
        w.mp.setattr(ti, "_fx_route_hop_execute", engine)
    request = ti.FxRouteHopRequest(route_id=ROUTE, final_receiver_did=receiver, amount="100", hop_budget=hop_budget, origin_did=ORIGIN,
                                   origin_frame="op.frame", memo="", origin_teg_id="teg-origin", origin_registry_id="registry-origin",
                                   post_conversion=post_conversion)
    call = getattr(ti.fx_route_hop, "__wrapped__", ti.fx_route_hop)
    async with w.mk() as db:
        return await call(request, None, PEER, db)


async def refused(w, **kw):
    with pytest.raises(HTTPException) as e:
        await door(w, **kw)
    return e.value


def says(e):
    return str(e.detail)


# ── the five refusals that return nothing ─────────────────────────────────────────────────────────────────────────────

def no_budget(w):
    return {"hop_budget": 0}


def no_unit_gateway(w):
    async def ccy(db, target_peer=None):
        return "OTHER"
    w.mp.setattr(ti, "_resolve_peer_currency", ccy)
    w.mp.setattr(ti, "_fx_route_gateway_for_currency", lambda c: None)
    return {}


def gateway_not_active(w):
    async def ccy(db, target_peer=None):
        return "OTHER"
    w.mp.setattr(ti, "_resolve_peer_currency", ccy)
    w.mp.setattr(ti, "_fx_route_gateway_for_currency", lambda c: {"router_did": "did:theprotocol:far-router", "registry_id": "registry-gd"})
    return {}


@pytest.mark.parametrize("why", [no_budget, no_unit_gateway, gateway_not_active],
                         ids=["no hops left", "no gateway for the unit", "the next gateway is not active"])
async def test_a_refusal_that_returns_nothing_keeps_the_claim_open_until_the_units_are_back(w, why):
    w.mp.setattr(ti, "_fee_collector_distribute", _paid)
    e = await refused(w, **why(w))
    assert e.status_code == 409 and ti.HOP_NOT_ENDED in says(e)
    assert (await claim(w))["settled_at"] is None and await letters(w) == []
    await job(w)
    assert (await claim(w))["settled_at"] is None, "the units are still here"
    assert [(x["phase"], x["status"], x["origin_did"]) for x in await letters(w)] == [("pre_conversion", "pending", ORIGIN)]
    assert (await drain(w))["refunded"] == 1
    await job(w)
    assert w.ledger.legs() == [REFUND], "back once"
    c = await claim(w)
    assert c["status_code"] == 409 and ti._FX_COMPENSATED_MARK in c["answer"]["detail"] and ti._FX_FEES_BACK_MARK in c["answer"]["detail"]
    again = await refused(w)
    assert again.detail == c["answer"]["detail"], "the sender hears the end"


@pytest.mark.parametrize("why", ["no router", "the router is not found"])
async def test_a_gateway_that_cannot_find_its_router_does_not_end_the_claim(w, why):
    w.mp.setattr(ti, "_fx_route_local_router_did", (lambda: "") if why == "no router" else (lambda: "did:theprotocol:nobody"))
    e = await refused(w)
    assert ti.HOP_NOT_ENDED in says(e) and (await claim(w))["settled_at"] is None


async def test_a_store_that_fails_before_the_credit_leaves_the_claim_open_and_the_units_go_back_once(w):
    w.mp.setattr(ti, "_fee_collector_distribute", _paid)
    swap = ti.route_swap_id(ROUTE)

    async def engine(db, **kw):
        await open_transfers.write(send={"transfer_id": swap, "expires_at": open_transfers.NEVER_ENDS, "claim": ROUTE, "route": ROUTE},
                                   payer_did=ROUTER, actor_did=None, receiver_did="did:theprotocol:far-router", amount="100",
                                   message=f"fxroute:{ROUTE}:fxcore", taken=None, key=None, rail=open_transfers.RAIL_EXCHANGE,
                                   claim=ROUTE)
        raise HTTPException(status_code=502, detail="the store failed right before the credit")

    e = await refused(w, engine=engine)
    assert e.status_code == 409 and ti.HOP_NOT_ENDED in says(e) and (await claim(w))["settled_at"] is None
    await job(w)
    assert (await claim(w))["settled_at"] is None and len(await rows(w)) == 1, "its exchange's row stands: nothing is said yet"
    await open_transfers.close_nothing_moved(swap)      # the ledger read: the lock never moved
    await job(w)
    await drain(w)
    await job(w)
    assert w.ledger.legs() == [REFUND] and ti._FX_COMPENSATED_MARK in (await claim(w))["answer"]["detail"]


# ── a converted route ends with the refusal that says so ──────────────────────────────────────────────────────────────

async def test_a_refusal_of_a_converted_route_ends_its_claim(w):
    async def engine(db, **kw):
        raise HTTPException(status_code=409, detail="FX route: hop budget exhausted")
    e = await refused(w, post_conversion=True, engine=engine)
    assert ti.HOP_NOT_ENDED not in says(e) and (await claim(w))["status_code"] == 409


@pytest.mark.parametrize("kind", ["converted here", "its payment went back"])
async def test_a_refusal_that_says_the_route_has_ended_ends_the_claim(w, kind):
    async def engine(db, **kw):
        if kind == "converted here":
            raise ti._RouteConverted(status_code=409, detail="FX route: egress delegation failed post-conversion")
        raise HTTPException(status_code=409, detail=f"FX route core swap failed {ti._FX_COMPENSATED_MARK}")
    e = await refused(w, engine=engine)
    assert ti.HOP_NOT_ENDED not in says(e) and (await claim(w))["status_code"] == 409


@pytest.mark.parametrize("converted", ["asked after a conversion", "noted here", "its parking says so"])
async def test_a_converted_claim_ends_although_a_letter_is_open(w, converted):
    """The sender must get an end: its record is what carries a converted route on."""
    async with w.mk() as db:
        await ti._fx_hop_claim(db, ROUTE, PEER, asked={"origin_did": ORIGIN, "amount": "100",
                                                       "post_conversion": converted == "asked after a conversion"})
        if converted == "noted here":
            await open_transfers.note_claim(db, ROUTE, converted=True)
            await db.commit()
    await letter(w, ROUTE, "post_conversion_remote" if converted == "its parking says so" else "egress_2pc_unknown")
    await job(w)
    assert (await claim(w))["status_code"] == 409 and len(await letters(w)) == 1


async def test_a_claim_on_units_that_are_still_here_waits_while_their_letter_is_open(w):
    async with w.mk() as db:
        await ti._fx_hop_claim(db, ROUTE, PEER, asked={"origin_did": ORIGIN, "amount": "100", "post_conversion": False})
    for status in ("pending", "failed"):
        await letter(w, ROUTE, "pre_conversion", status=status)
        await job(w)
        assert (await claim(w))["settled_at"] is None, status
        async with w.mk() as s:
            await s.execute(text("DELETE FROM fx_route_dead_letters"))
            await s.commit()


@pytest.mark.parametrize("note,fees_back", [(None, True), (f"{ti.FX_FEES_NOT_BACK}: the collector is empty", False)],
                         ids=["with its fees", "without them"])
async def test_the_claim_says_whether_the_fees_came_back(w, note, fees_back):
    async with w.mk() as db:
        await ti._fx_hop_claim(db, ROUTE, PEER, asked={"origin_did": ORIGIN, "amount": "100", "post_conversion": False})
    await letter(w, ROUTE, "pre_conversion", status="refunded")
    async with w.mk() as s:
        await s.execute(text("UPDATE fx_route_dead_letters SET last_error = :n"), {"n": note})
        await s.commit()
    await job(w)
    detail = (await claim(w))["answer"]["detail"]
    assert ti._FX_COMPENSATED_MARK in detail and (ti._FX_FEES_BACK_MARK in detail) is fees_back


async def test_a_claim_without_its_note_of_what_was_asked_is_left_to_wait(w):
    async with w.mk() as s:
        await s.execute(text("INSERT INTO fx_route_hop_claims (route_id, presenter) VALUES (:r, :p)"), {"r": ROUTE, "p": PEER})
        await s.commit()
    await job(w)
    assert (await claim(w))["settled_at"] is None and await letters(w) == []


# ── what ends a route at its sender ───────────────────────────────────────────────────────────────────────────────────

async def test_a_known_route_keeps_its_answer_at_a_switched_off_gateway(w):
    async def engine(db, **kw):
        return {"status": "settled", "credited_amount": "99"}
    assert (await door(w, engine=engine))["status"] == "settled"
    w.mp.setattr(ti, "_fx_route_enabled", lambda: False)
    request = ti.FxRouteHopRequest(route_id=ROUTE, final_receiver_did=FAR, amount="100")
    call = getattr(ti.fx_route_hop, "__wrapped__", ti.fx_route_hop)
    async with w.mk() as db:
        assert (await call(request, None, PEER, db))["credited_amount"] == "99"


async def test_a_route_a_switched_off_gateway_does_not_know_was_not_taken(w):
    w.mp.setattr(ti, "_fx_route_enabled", lambda: False)
    call = getattr(ti.fx_route_hop, "__wrapped__", ti.fx_route_hop)
    async with w.mk() as db:
        with pytest.raises(HTTPException) as e:
            await call(ti.FxRouteHopRequest(route_id=ROUTE, final_receiver_did=FAR, amount="100"), None, PEER, db)
    assert ti.HOP_NOT_TAKEN in says(e.value)


async def test_a_refusal_from_before_the_claim_says_that_nothing_was_taken(w):
    w.mp.setattr(ti, "_fx_route_enabled", lambda: True)

    async def no_credit(db, route_id, amount):
        raise HTTPException(status_code=409, detail=f"FX route refused: no credit of this route {ti.NO_FUNDS_MOVED}")
    w.mp.setattr(ti, "_fx_hop_ingress_credit", no_credit)
    call = getattr(ti.fx_route_hop, "__wrapped__", ti.fx_route_hop)
    async with w.mk() as db:
        with pytest.raises(HTTPException) as e:
            await call(ti.FxRouteHopRequest(route_id=ROUTE, final_receiver_did=FAR, amount="100"), None, PEER, db)
    assert ti.HOP_NOT_TAKEN in says(e.value) and says(e.value).endswith(ti.NO_FUNDS_MOVED)
    await door(w, engine=_settled)
    other = ti.FxRouteHopRequest(route_id=ROUTE, final_receiver_did=FAR, amount="100")
    async with w.mk() as db:
        with pytest.raises(HTTPException) as e:
            await call(other, None, "registry-another", db)
    assert ti.HOP_NOT_TAKEN in says(e.value)


async def _settled(db, **kw):
    return {"status": "settled", "credited_amount": "99"}


async def test_a_gateway_looks_for_a_routes_credit_longer_than_a_registry_may_be_away(w):
    assert ti.FX_HOP_INGRESS_WINDOW == timedelta(days=30)


# ── the hop's own return whose end is not known: its row is read, no letter ───────────────────────────────────────────

def lost(w, memo, *, moved=True, error=httpx.ReadTimeout):
    """The answer of the next send with this memo is lost; `moved`: after it arrived at the ledger."""
    real = ti._teg_post_with_retry

    async def post(client, url, json=None, **kw):     # noqa: A002
        if json["memo"] != memo:
            return await real(client, url, json=json, **kw)
        w.mp.setattr(ti, "_teg_post_with_retry", real)
        if moved:
            await real(client, url, json=json, **kw)
        raise error("no answer")
    w.mp.setattr(ti, "_teg_post_with_retry", post)


@pytest.mark.parametrize("error", [httpx.ReadTimeout, RuntimeError], ids=["no answer", "an error after the start"])
async def test_an_own_return_that_arrived_is_noted_and_goes_back_once(w, error):
    lost(w, OWN, error=error)
    e = await refused(w, receiver=NOBODY)
    assert ti.HOP_NOT_ENDED in says(e) and "its return is followed from here" in says(e)
    assert await letters(w) == [] and [x["send"]["kind"] for x in await rows(w)] == ["refund"]
    await job(w)
    await job(w)
    assert w.ledger.legs() == [OWN] and await rows(w) == [] and await letters(w) == []
    c = await claim(w)
    detail = c["answer"]["detail"]
    assert c["status_code"] == 409 and ti._FX_COMPENSATED_MARK in detail and ti._FX_FEES_BACK_MARK not in detail, "the payer's side gives the fees"


@pytest.mark.parametrize("error", [httpx.ReadTimeout, RuntimeError], ids=["no answer", "an error after the start"])
async def test_an_own_return_that_never_left_is_made_by_the_keeper_once(w, error):
    w.mp.setattr(ti, "_fee_collector_distribute", _paid)
    lost(w, OWN, moved=False, error=error)
    await refused(w, receiver=NOBODY)
    assert await letters(w) == []
    await job(w)
    await job(w)
    assert [(x["phase"], x["status"]) for x in await letters(w)] == [("pre_conversion", "pending")] and await rows(w) == []
    assert (await claim(w))["settled_at"] is None
    assert (await drain(w))["refunded"] == 1
    await job(w)
    assert w.ledger.legs() == [REFUND]
    detail = (await claim(w))["answer"]["detail"]
    assert ti._FX_COMPENSATED_MARK in detail and ti._FX_FEES_BACK_MARK in detail


# ── a return of the keeper that the job ends keeps the word about its fees ────────────────────────────────────────────

@pytest.mark.parametrize("paid", [True, False], ids=["with its fees", "the fees were refused"])
async def test_a_keepers_return_read_by_the_job_says_whether_the_fees_went(w, paid):
    async def no_fees(*a, **k):
        return None, True, "the collector is empty"
    w.mp.setattr(ti, "_fee_collector_distribute", _paid if paid else no_fees)
    async with w.mk() as db:
        await ti._fx_hop_claim(db, ROUTE, PEER, asked={"origin_did": ORIGIN, "amount": "100", "post_conversion": False})
    await letter(w, ROUTE, "pre_conversion")
    async with w.mk() as s:
        await s.execute(text("UPDATE fx_route_dead_letters SET origin_did = :o, origin_teg_id = 'teg-origin', parked_at_did = :p"),
                        {"o": ORIGIN, "p": ROUTER})
        await s.commit()
    lost(w, REFUND)
    await drain(w)
    assert len(await rows(w)) == 1
    await job(w)
    await job(w)
    kept = await all_of(w, "SELECT status, last_error FROM fx_route_dead_letters")
    assert [(x["status"], x["last_error"]) for x in kept] == [("refunded", None if paid else ti.FX_FEES_NOT_BACK)]
    detail = (await claim(w))["answer"]["detail"]
    assert (ti._FX_FEES_BACK_MARK in detail) is paid and w.ledger.legs() == [REFUND]
