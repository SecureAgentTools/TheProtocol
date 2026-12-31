"""91-SR: a payment through another network that is cut at a gateway ends by itself, on a real Postgres.

The route engine of a gateway is the real one (claim, then _fx_route_hop_execute_inner), its legs stand in the real list
(services/open_transfers, rail "delivery"), and the job that ends a cut one is the real one (background_tasks/open_transfer_sweeper),
as is the FX keeper that delivers a parked route again. The ledger is a script: what it holds, and what each send does: "ok"
(default), "refuse", "silent", "cut_before", "cut_after". A "cut" is a process that ends there, so nothing after it runs.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import pathlib
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import database, event_emitter, models  # noqa: E402
from agentvault_registry.background_tasks import fx_router_keeper as fk, open_transfer_sweeper as sweeper  # noqa: E402
from agentvault_registry.routers import teg_integration as ti  # noqa: E402
from agentvault_registry.services import open_transfers  # noqa: E402
from tests._doubles import BackgroundEmitter  # noqa: E402
from tests.peer_address_stub import address_is_shown  # noqa: E402

MIGRATION = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0330_fx_route_hop_claims.py"
ROUTER = "did:theprotocol:fx-router-sbxb"
ORIGIN = "did:theprotocol:payer-1"
FAR = "did:theprotocol:far.example:payee-1"
ROUTE = "5d1a9a40-1f3c-4a0e-bb52-0b3f3d2f91a1"
PEER = "registry-op-a"
EGRESS = f"fxroute:{ROUTE}:egress"


class Cut(BaseException):
    """The process ends here: no handler of the request runs after it (a killed container)."""


def _run_0330(conn):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    spec = importlib.util.spec_from_file_location("m0330_91sr", MIGRATION)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    with Operations.context(MigrationContext.configure(conn)):
        mod.upgrade()


class Ledger:
    """This registry's ledger: the two-phase sends by their ids and the local moves by their transaction ids."""

    def __init__(self):
        self.sends, self.moves, self.closed, self.does, self.unread = {}, {}, set(), {}, False
        self.stands = []          # the rows of the list as they were when each send left
        self.asked_ids, self.late = [], []

    async def note_list(self):
        async with database.AsyncSessionLocal() as db:
            self.stands.append([(r.rail, r.transfer_id, dict(r.send)) for r in (await db.execute(select(models.OpenTransfer))).scalars()])

    async def two_phase(self, client, url, json=None, **kw):     # noqa: A002
        leg = json["memo"].split(" ")[0]
        does = self.does.get(leg, "ok")
        await self.note_list()
        if does == "cut_before":
            raise Cut()
        if does == "refuse":
            return httpx.Response(402, json={"detail": "insufficient funds"})
        if does == "silent":
            raise httpx.ReadTimeout("no answer")
        self.sends[json["transfer_id"]] = (json["source_agent_id"], json["target_agent_id"], Decimal(json["amount"]), leg)
        if does == "cut_after":
            raise Cut()
        return httpx.Response(200, json={"transaction_hash": f"hash-{leg}"})

    async def local(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        leg = body["message"].split(" ")[0]
        does = self.does.get(leg, "ok")
        await self.note_list()
        tid = body["transaction_id"]
        if does == "cut_before":
            self.late.append((tid, body))     # this send may still arrive, later
            self.asked_ids.append(tid)
            raise Cut()
        self.asked_ids.append(tid)
        if tid in self.closed:     # the real ledger's words: it keeps a closed id for good
            return httpx.Response(409, json={"detail": "move_id_closed: this transaction id is closed and nothing moves under it"})
        self.moves[tid] = (ROUTER, body["receiver_agent_id"], Decimal(body["amount"]), leg)
        if does == "cut_after":
            raise Cut()
        return httpx.Response(200, json={"transaction_id": tid})

    async def record(self, transfer_id):
        if self.unread:
            return {}
        return {"transfer_id": transfer_id, "outcome": "arrived" if transfer_id in self.sends else "no_record"}

    async def outcome(self, transaction_id, sender, receiver, amount, fee, *, close):
        if self.unread:
            return "unread", {}
        if transaction_id in self.moves:
            return "moved", {}
        if not close:
            return "none", {}
        self.closed.add(transaction_id)
        return "never", {}

    def legs(self):
        return sorted([m[3] for m in self.sends.values()] + [m[3] for m in self.moves.values()])


@pytest.fixture
async def w(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
        await c.run_sync(models.Base.metadata.create_all)
        await c.run_sync(_run_0330)
        await c.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ux_fx_route_dead_letters_route_id ON fx_route_dead_letters (route_id)"))
    mk = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(database, "AsyncSessionLocal", mk)
    ledger, emitter, events = Ledger(), BackgroundEmitter(), []
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **k: real(transport=httpx.MockTransport(ledger.local)))

    async def token(*a, **k):
        return "tok"

    async def emit(*a):
        events.append(a)

    async def where(db, did):
        return ("teg-far", "registry-far") if did == FAR else (None, None)

    async def none(*a, **k):
        return None

    async def url(reg):
        return "https://teg-far.example:8443"

    class Pooled:
        async def post(self, *a, **k):
            return httpx.Response(200, json={})

    monkeypatch.setattr(ti, "_LEDGER_TAKES_IDS", True)      # not what an earlier test's ledger answered
    for name, value in (("_get_teg_client", lambda: Pooled()), ("_teg_post_with_retry", ledger.two_phase), ("ledger_record", ledger.record),
                        ("ledger_move_outcome", ledger.outcome), ("ledger_takes_ids", lambda: _true()), ("get_teg_token_for_agent", token),
                        ("_resolve_target_teg_url", url), ("_emit_cross_registry_events", emit), ("_resolve_receiver_registry", where),
                        ("_fx_route_find_active_peer", none), ("_partner_route_refusal", none), ("_resolve_peer_currency", none),
                        ("_fx_route_local_router_did", lambda: ROUTER), ("_local_frame_currency", lambda: "SBXB"),
                        ("_get_local_teg_id", lambda: "teg-here"), ("_get_local_registry_id", lambda: "registry-here"),
                        ("_fx_leg_resolve_delays", lambda: ()), ("_XREG_SETTLED_AFTER_S", -3600)):
        monkeypatch.setattr(ti, name, value)
    address_is_shown(monkeypatch, ti)
    monkeypatch.setattr(event_emitter, "get_event_emitter", lambda: emitter)
    async with mk() as s:
        dev = models.Developer(name="d", email="d@example.org", hashed_password="x", is_verified=True)
        s.add(dev)
        await s.flush()
        for did, client in ((ROUTER, "c-router"), ("did:theprotocol:here:payee-2", "c-near")):
            s.add(models.Agent(did=did, client_id=client, hashed_client_secret="h", creator_developer_id=dev.id, status="active"))
        await s.commit()
    yield SimpleNamespace(mk=mk, ledger=ledger, emitter=emitter, events=events, near="did:theprotocol:here:payee-2", mp=monkeypatch)
    await engine.dispose()


async def _true():
    return True


async def all_of(w, sql, **p):
    async with w.mk() as s:
        return (await s.execute(text(sql), p)).mappings().all()


async def rows(w):
    return await all_of(w, "SELECT transfer_id, rail, amount, receiver_did, said, send, message FROM open_transfers ORDER BY message")


async def letters(w):
    return await all_of(w, "SELECT route_id, phase, status, amount, origin_did FROM fx_route_dead_letters")


async def deliveries(w):
    return await all_of(w, "SELECT route_id, receiver_did, amount, kind FROM fx_route_deliveries")


async def claim(w):
    [row] = await all_of(w, "SELECT settled_at, status_code, answer FROM fx_route_hop_claims WHERE route_id = :r", r=ROUTE)
    return row


async def hop(w, receiver=FAR, post_conversion=False, amount="100"):
    """What a presentation does once its arrival is checked: the claim with what it asks, then the engine (routers: fx_route_hop)."""
    async with w.mk() as db:
        await ti._fx_hop_claim(db, ROUTE, PEER, asked={"final_receiver_did": receiver, "amount": amount, "origin_did": ORIGIN,
                                                       "origin_teg_id": "teg-origin", "origin_registry_id": "registry-origin",
                                                       "post_conversion": post_conversion})
        return await ti._fx_route_hop_execute_inner(
            db, route_id=ROUTE, final_receiver_did=receiver, amount=amount, hop_budget=4, origin_did=ORIGIN, origin_frame="op.frame",
            memo="", origin_teg_id="teg-origin", origin_registry_id="registry-origin", post_conversion=post_conversion)


async def cut(w, leg=EGRESS, how="cut_after", **kw):
    w.ledger.does[leg] = how
    with pytest.raises(Cut):
        await hop(w, **kw)
    w.ledger.does.clear()


async def job(w):
    """The round that comes once nothing of the request can still be at work: every row and claim is made old, then one sweep."""
    async with w.mk() as s:
        await s.execute(text("UPDATE open_transfers SET sent_at = now() - interval '301 seconds', asked_at = NULL"))
        await s.execute(text("UPDATE fx_route_hop_claims SET claimed_at = now() - interval '301 seconds'"))
        await s.commit()
    await sweeper.sweep_once()


# ── a request that ends its own leg ───────────────────────────────────────────────────────────────────────────────────

async def test_a_leg_stands_in_the_list_before_it_leaves_and_goes_after_its_record(w):
    out = await hop(w)
    assert out["status"] == "settled" and out["credited_amount"] == "99.500000"
    [[(rail, row_id, send)]] = w.ledger.stands
    assert (rail, row_id) == ("delivery", open_transfers.route_row_id(ROUTE, "egress"))
    assert send["leg_id"] in w.ledger.sends and send["kind"] == "egress" and send["target_teg_id"] == "teg-far" and send["leg_ends"]
    assert await rows(w) == []
    assert [(d["route_id"], d["receiver_did"], d["kind"]) for d in await deliveries(w)] == [(ROUTE, FAR, "egress")]


async def test_a_delivery_inside_this_network_has_its_row_and_its_id(w):
    out = await hop(w, receiver=w.near)
    assert out["status"] == "settled" and out["dest_teg"] == "local"
    assert await rows(w) == [] and [d["kind"] for d in await deliveries(w)] == ["egress-local"]


# ── a gateway that is cut ─────────────────────────────────────────────────────────────────────────────────────────────

async def units_back(w):
    """What the keeper does later: the route's letter returns the units; the next round of the job then ends the claim."""
    assert (await claim(w))["settled_at"] is None, "not converted and not back yet: the route has not ended"
    async with w.mk() as s:
        await s.execute(text("UPDATE fx_route_dead_letters SET status = 'refunded' WHERE route_id = :r"), {"r": ROUTE})
        await s.commit()
    await job(w)
    done = await claim(w)
    assert done["status_code"] == 409 and ti._FX_COMPENSATED_MARK in done["answer"]["detail"], done


async def test_cut_after_the_delivery_left_the_job_writes_it_and_the_claim_answers_settled(w):
    await cut(w)
    [row] = await rows(w)
    assert row["rail"] == "delivery" and (await claim(w))["settled_at"] is None and await deliveries(w) == []
    await job(w)
    assert await rows(w) == []
    assert [(d["route_id"], d["kind"], d["amount"]) for d in await deliveries(w)] == [(ROUTE, "egress", Decimal("99.5"))]
    assert len(w.events) == 1 and w.events[0][1] == FAR, "the leg's own event, once"
    assert [e["event_type"] for e in w.emitter.received] == [], "nothing else is said to the store"
    done = await claim(w)
    assert done["status_code"] == 200 and done["answer"]["status"] == "settled" and done["answer"]["credited_amount"] == "99.5"
    assert await letters(w) == []
    async with w.mk() as db:          # the sender asks again: it gets that answer, and nothing runs
        again = await ti._fx_hop_replay(db, ROUTE, PEER)
    assert again is not None and len(w.ledger.sends) == 1


@pytest.mark.parametrize("post_conversion", [False, True])
async def test_cut_before_the_delivery_left_the_claim_ends_parked(w, post_conversion):
    await cut(w, how="cut_before", post_conversion=post_conversion)
    await job(w)
    assert await rows(w) == [] and await deliveries(w) == []
    assert [(x["phase"], x["amount"], x["origin_did"]) for x in await letters(w)] == (
        [] if post_conversion else [("pre_conversion", Decimal("100"), ORIGIN)]), "units that were not converted go back to their origin"
    if post_conversion:
        done = await claim(w)
        assert done["status_code"] == 409 and "was cut here before it was delivered" in done["answer"]["detail"]
    else:
        await units_back(w)


async def test_while_the_ledger_cannot_be_read_the_row_and_the_claim_wait(w):
    await cut(w)
    w.ledger.unread = True
    await job(w)
    assert [r["rail"] for r in await rows(w)] == ["delivery"] and (await claim(w))["settled_at"] is None
    assert await letters(w) == []


async def test_a_letter_that_cannot_be_written_leaves_the_claim_unfinished(w):
    await cut(w, how="cut_before")
    async with w.mk() as s:
        await s.execute(text("ALTER TABLE fx_route_dead_letters ADD CONSTRAINT nothing_new CHECK (phase <> 'pre_conversion')"))
        await s.commit()
    await job(w)
    assert (await claim(w))["settled_at"] is None, "never an ended claim without its letter"
    async with w.mk() as s:
        await s.execute(text("ALTER TABLE fx_route_dead_letters DROP CONSTRAINT nothing_new"))
        await s.commit()
    await job(w)
    assert [x["phase"] for x in await letters(w)] == ["pre_conversion"]
    await units_back(w)


@pytest.mark.parametrize("how,kinds", [("cut_after", ["egress-local"]), ("cut_before", [])])
async def test_a_local_delivery_is_asked_by_its_id_and_never_sent_by_the_job(w, how, kinds):
    await cut(w, leg=f"fxroute:{ROUTE}:egress-local", how=how, receiver=w.near)
    [row] = await rows(w)
    assert row["send"]["local"] and row["send"]["move_id"]
    sent_before = dict(w.ledger.moves)
    await job(w)
    assert w.ledger.moves == sent_before
    assert await rows(w) == [] and [d["kind"] for d in await deliveries(w)] == kinds
    assert [x["phase"] for x in await letters(w)] == ([] if kinds else ["pre_conversion"])
    if kinds:
        assert (await claim(w))["status_code"] == 200
    else:
        assert w.ledger.closed == {row["send"]["move_id"]}, "a send that comes late finds its id closed"
        await units_back(w)


async def test_a_refund_that_is_cut_is_read_and_noted_and_nothing_is_refunded_twice(w):
    w.ledger.does[EGRESS] = "refuse"
    w.ledger.does[f"fxroute:{ROUTE}:refund"] = "cut_after"
    with pytest.raises(Cut):
        await hop(w)
    w.ledger.does.clear()
    assert [(r["send"]["kind"]) for r in await rows(w)] == ["refund"]
    await job(w)
    assert await rows(w) == [] and await letters(w) == [] and await deliveries(w) == []
    done = await claim(w)
    assert done["status_code"] == 409 and ti._FX_COMPENSATED_MARK in done["answer"]["detail"]
    assert w.ledger.legs() == [f"fxroute:{ROUTE}:refund"]


async def test_a_refund_that_never_left_becomes_a_letter(w):
    w.ledger.does[EGRESS] = "refuse"
    w.ledger.does[f"fxroute:{ROUTE}:refund"] = "cut_before"
    with pytest.raises(Cut):
        await hop(w)
    w.ledger.does.clear()
    await job(w)
    assert await rows(w) == [] and [x["phase"] for x in await letters(w)] == ["pre_conversion"] and w.ledger.legs() == []


async def test_a_request_that_comes_back_after_the_claim_was_ended_sends_nothing(w):
    async with w.mk() as db:
        await ti._fx_hop_claim(db, ROUTE, PEER, asked={"origin_did": ORIGIN, "amount": "100", "post_conversion": False,
                                                       "origin_teg_id": "teg-origin", "origin_registry_id": "registry-origin"})
    await job(w)                      # the request is slow; the job takes it for gone
    assert [x["phase"] for x in await letters(w)] == ["pre_conversion"]
    async with w.mk() as db:
        with pytest.raises(HTTPException):
            await ti._fx_route_hop_execute_inner(
                db, route_id=ROUTE, final_receiver_did=FAR, amount="100", hop_budget=4, origin_did=ORIGIN, origin_frame="op.frame",
                memo="", origin_teg_id="teg-origin", origin_registry_id="registry-origin")
    assert w.ledger.legs() == [], "neither the delivery nor a second refund leaves"
    assert await rows(w) == [] and [x["phase"] for x in await letters(w)] == ["pre_conversion"]


async def test_a_late_exchange_after_the_return_letter_is_refused(w):
    async with w.mk() as db:
        await ti._fx_hop_claim(db, ROUTE, PEER, asked={"origin_did": ORIGIN, "amount": "100", "post_conversion": False})
    await job(w)
    assert [x["phase"] for x in await letters(w)] == ["pre_conversion"] and (await claim(w))["settled_at"] is None
    with pytest.raises(RuntimeError):      # the units are being returned: the slow request converts nothing now
        await open_transfers.write(send={"transfer_id": ti.route_swap_id(ROUTE), "expires_at": open_transfers.NEVER_ENDS, "claim": ROUTE},
                                   payer_did=ROUTER, actor_did=None, receiver_did="did:theprotocol:far-router", amount="100",
                                   message=f"fxroute:{ROUTE}:fxcore", taken=None, key=None, rail=open_transfers.RAIL_EXCHANGE, claim=ROUTE)
    assert await rows(w) == []


async def test_a_claim_that_is_young_is_left_to_its_request(w):
    async with w.mk() as db:
        await ti._fx_hop_claim(db, ROUTE, PEER, asked={})
    await sweeper.sweep_once()
    assert (await claim(w))["settled_at"] is None


# ── the exchange of a route ───────────────────────────────────────────────────────────────────────────────────────────

async def exchange_row(w):
    """The row the gateway's exchange writes before its first leg (rail "fx"), for the claimed route."""
    async with w.mk() as db:
        await ti._fx_hop_claim(db, ROUTE, PEER, asked={"origin_did": ORIGIN, "amount": "100", "post_conversion": False})
    swap = ti.route_swap_id(ROUTE)
    await open_transfers.write(send={"transfer_id": swap, "expires_at": open_transfers.NEVER_ENDS, "claim": ROUTE, "route": ROUTE},
                               payer_did=ROUTER, actor_did=None, receiver_did="did:theprotocol:far-router", amount="100",
                               message=f"fxroute:{ROUTE}:fxcore", taken=None, key=None, rail=open_transfers.RAIL_EXCHANGE, claim=ROUTE)
    return swap


async def test_an_exchange_that_was_made_is_noted_on_the_claim_with_its_rows_end(w):
    swap = await exchange_row(w)
    await job(w)
    assert (await claim(w))["settled_at"] is None, "while the exchange is out the claim waits"
    await open_transfers.close(swap)
    assert (await claim(w))["answer"]["converted"] is True
    await job(w)
    assert (await claim(w))["status_code"] == 409 and await letters(w) == [], "converted units are not returned as they came"


async def test_an_exchange_that_moved_nothing_leaves_the_units_to_be_returned(w):
    swap = await exchange_row(w)
    await open_transfers.close_nothing_moved(swap)
    await job(w)
    assert [x["phase"] for x in await letters(w)] == ["pre_conversion"]


async def letter(w, route, phase, status="pending"):
    async with w.mk() as s:
        s.add(models.FxRouteDeadLetter(route_id=route, origin_did=ROUTER, amount="100", currency="SBXB", parked_at_did="@fx_reserve",
                                       phase=phase, status=status))
        await s.commit()


async def held_exchange(w):
    """The gateway's exchange of the claimed route is held: its row is gone, the letter owns it."""
    await exchange_row(w)
    async with w.mk() as s:
        await s.execute(text("DELETE FROM open_transfers"))
        await s.commit()
    await letter(w, ti.route_swap_id(ROUTE), "swap_unknown")


async def letter_ends(w, status):
    async with w.mk() as s:
        await s.execute(text("UPDATE fx_route_dead_letters SET status = :s"), {"s": status})
        await s.commit()


@pytest.mark.parametrize("end,returned", [("closed", True), ("delivered", False)], ids=["the lock is back", "the exchange was made"])
async def test_a_claim_stays_open_while_its_exchange_is_held_and_ends_with_the_letter(w, end, returned):
    await held_exchange(w)
    await job(w)
    assert (await claim(w))["settled_at"] is None and len(await letters(w)) == 1, "nothing is said of a route that has not ended"
    await letter_ends(w, end)
    await job(w)
    back = [x["phase"] for x in await letters(w) if x["route_id"] == ROUTE]
    assert back == (["pre_conversion"] if returned else []), "converted units are not returned as they came"
    if returned:
        await units_back(w)
    else:
        assert (await claim(w))["status_code"] == 409


@pytest.mark.parametrize("held", [True, False], ids=["its exchange is held", "another refusal"])
async def test_the_door_does_not_end_a_claim_whose_exchange_is_held(w, held):
    async def engine(db, **kw):
        if held:
            await letter(w, ti.route_swap_id(ROUTE), "swap_unknown")
        raise HTTPException(status_code=502, detail="held for a ledger read" if held else "refused")

    w.mp.setattr(ti, "_fx_route_hop_execute", engine)
    w.mp.setattr(ti, "_fx_route_enabled", lambda: True)
    request = ti.FxRouteHopRequest(route_id=ROUTE, final_receiver_did=FAR, amount="100", hop_budget=4, origin_did=ORIGIN,
                                   origin_frame="op.frame", memo="", origin_teg_id="teg-origin", origin_registry_id="registry-origin",
                                   post_conversion=True)
    call = getattr(ti.fx_route_hop, "__wrapped__", ti.fx_route_hop)
    async with w.mk() as db:
        with pytest.raises(HTTPException) as e:
            await call(request, None, PEER, db)
    # a route whose exchange is held has not ended, and the door says so; any other refusal of a converted route is its answer
    assert (e.value.status_code, ti.HOP_NOT_ENDED in str(e.value.detail)) == ((409, True) if held else (502, False))
    assert ((await claim(w))["settled_at"] is None) is held


async def test_a_lock_that_has_to_come_back_first_is_waited_for(w):
    await exchange_row(w)
    async with w.mk() as s:
        await s.execute(text("DELETE FROM open_transfers"))
        await s.commit()
    await letter(w, ti.route_swap_id(ROUTE), "swap_refundable")
    await job(w)
    assert (await claim(w))["settled_at"] is None and len(await letters(w)) == 1
    async with w.mk() as s:
        await s.execute(text("UPDATE fx_route_dead_letters SET status = 'refunded'"))
        await s.commit()
    await job(w)
    assert sorted((x["route_id"] == ROUTE, x["phase"]) for x in await letters(w)) == [(False, "swap_refundable"), (True, "pre_conversion")]
    await units_back(w)


async def test_the_list_refuses_a_second_send_of_an_open_leg(w):
    async def write():
        await open_transfers.write(send={"transfer_id": open_transfers.route_row_id(ROUTE, "egress"), "expires_at": open_transfers.NEVER_ENDS},
                                   payer_did=ROUTER, actor_did=None, receiver_did=FAR, amount="1", message=EGRESS, taken=None, key=None,
                                   rail=open_transfers.RAIL_DELIVERY)
    await write()
    with pytest.raises(RuntimeError):
        await write()
    async with w.mk() as db:
        assert await open_transfers.open_for_route(db, ROUTE, ROUTER) and not await open_transfers.open_for_route(db, ROUTE[:-1], ROUTER)


# ── the keeper that delivers a parked route again ─────────────────────────────────────────────────────────────────────
PAYING = "registry-paying"


class Writers:
    def __init__(self):
        self.held = {}

    async def set(self, key, value, nx=False, ex=None):
        if nx and key in self.held:
            return None
        self.held[key] = value
        return True

    async def delete(self, key):
        self.held.pop(key, None)


class Paying:
    """The frame that paid: its parked row for the route, and every claim and word this frame sends it."""

    def __init__(self, receiver):
        self.receiver, self.calls, self.hears = receiver, [], True

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, url, params=None):
        return httpx.Response(200, json={"rows": [{"route_id": ROUTE, "receiver_did": self.receiver, "amount": "100", "currency": "SBXB",
                                                   "origin_did": ORIGIN, "memo": ""}]})

    async def post(self, url, json=None):     # noqa: A002
        step = url.rsplit("/", 1)[1]
        if step == "parked-resolve" and not self.hears:
            raise httpx.ReadTimeout("no answer")
        self.calls.append((step, json.get("outcome"), json.get("resolution_tx"), json.get("credited")))
        return httpx.Response(200, json={})


async def paying(w, receiver=FAR):
    frame = Paying(receiver)
    async with w.mk() as s:
        dev = (await s.execute(select(models.Developer))).scalars().first()
        s.add(models.PeerRegistry(name=PAYING, base_url="http://paying:8000", status="ACTIVE", owner_developer_id=dev.id,
                                  admin_contact_email="p@example.org", discovery_auth_info={}))
        await s.commit()

    async def client(peer):
        return frame, "http://paying:8000"

    async def origins(_keeper, db):
        return [(await db.execute(select(models.PeerRegistry))).scalars().first()]

    async def writers():
        return frame.writers
    frame.writers = Writers()
    w.mp.setenv("FX_REMOTE_RECOVERY_MODE", "keeper")
    w.mp.setattr(fk, "peer_client", client)
    w.mp.setattr(fk.FxRouterKeeper, "_origin_peers", origins)
    w.mp.setattr("agentvault_registry.background_tasks.leader.get_redis", writers)
    return frame


async def recover(w):
    keeper = fk.FxRouterKeeper()
    async with w.mk() as db:
        return await keeper._process_remote_parked(db, None)


@pytest.mark.parametrize("still", ["claim", "row", "swap letter"])
async def test_a_route_still_in_hand_here_is_not_claimed_for_a_second_delivery(w, still):
    frame = await paying(w)
    if still == "claim":
        async with w.mk() as db:
            await ti._fx_hop_claim(db, ROUTE, PEER, asked={})
    elif still == "row":
        await open_transfers.write(send={"transfer_id": open_transfers.route_row_id(ROUTE, "egress"), "expires_at": open_transfers.NEVER_ENDS},
                                   payer_did=ROUTER, actor_did=None, receiver_did=FAR, amount="100", message=EGRESS, taken=None, key=None,
                                   rail=open_transfers.RAIL_DELIVERY)
    else:
        await letter(w, ti.route_swap_id(ROUTE), "swap_unknown")
    out = await recover(w)
    assert out["offered"] == 1 and out["recovered"] == 0 and frame.calls == [] and w.ledger.legs() == []


async def test_a_second_delivery_stands_in_the_list_and_goes_when_the_paying_frame_has_heard(w):
    frame = await paying(w)
    out = await recover(w)
    assert out["recovered"] == 1, out
    [[(rail, row_id, send)]] = w.ledger.stands
    assert (rail, row_id, send["kind"], send["origin_peer"]) == ("delivery", open_transfers.route_row_id(ROUTE, "recovery"), "recovery",
                                                                  PAYING)
    assert await rows(w) == [] and [c[0] for c in frame.calls] == ["parked-claim", "parked-resolve"]


async def test_a_second_delivery_inside_this_network_has_its_row_too(w):
    frame = await paying(w, receiver=w.near)
    out = await recover(w)
    assert out["recovered"] == 1, out
    [[(rail, row_id, send)]] = w.ledger.stands
    assert (rail, row_id, send["kind"], send["local"]) == ("delivery", open_transfers.route_row_id(ROUTE, "recovery"), "recovery", True)
    assert await rows(w) == [] and [c[0] for c in frame.calls] == ["parked-claim", "parked-resolve"]


@pytest.mark.parametrize("how,word", [("cut_after", "swept"), ("cut_before", "released")])
async def test_a_keeper_that_is_cut_is_ended_by_the_job_and_the_paying_frame_hears_it(w, how, word):
    frame = await paying(w)
    w.ledger.does[f"fxroute:{ROUTE}:recovery"] = how
    with pytest.raises(Cut):
        await recover(w)
    w.ledger.does.clear()
    assert [r["send"]["kind"] for r in await rows(w)] == ["recovery"] and [c[0] for c in frame.calls] == ["parked-claim"]
    frame.hears = False
    await job(w)
    assert [r["said"] for r in await rows(w)] == ["not_told"], "the row stays until the paying frame has heard"
    frame.hears = True
    await job(w)
    assert await rows(w) == []
    [_claim, told] = frame.calls
    assert told[:2] == ("parked-resolve", word)
    if word == "swept":
        assert told[2] in w.ledger.sends and told[3] == "99.5"
        assert [(d["kind"], d["amount"]) for d in await deliveries(w)] == [("recovery", Decimal("99.5"))]
    else:
        assert await deliveries(w) == [] and w.ledger.legs() == []


async def test_the_administrators_return_is_not_for_a_leg_of_a_route(w):
    await cut(w)
    [row] = await rows(w)
    call = getattr(ti.open_transfer_return, "__wrapped__", ti.open_transfer_return)
    async with w.mk() as db:
        with pytest.raises(HTTPException) as e:
            await call(None, row["transfer_id"], ti.OpenTransferReturnIn(reason="stuck for long"), db, SimpleNamespace(id=1))
    assert e.value.status_code == 409 and "job" in e.value.detail


# ── 91-SR: an id that is used again is never closed; whoever reads asks what is open first ──────────────────

LOCAL_LEG = f"fxroute:{ROUTE}:egress-local"


async def test_after_a_conversion_a_delivery_read_as_not_made_is_made_again_under_its_id(w):
    await cut(w, leg=LOCAL_LEG, how="cut_before", receiver=w.near, post_conversion=True)
    await job(w)
    assert await rows(w) == [] and w.ledger.closed == set() and await letters(w) == []
    assert (await claim(w))["status_code"] == 409
    frame = await paying(w, receiver=w.near)
    out = await recover(w)
    assert out["recovered"] == 1, out
    assert w.ledger.legs() == [LOCAL_LEG] and len(set(w.ledger.asked_ids)) == 1, "one move by its id"
    assert [c[1] for c in frame.calls if c[0] == "parked-resolve"] == ["swept"]


@pytest.mark.parametrize("first_try", ["gone", "arrives late"])
async def test_a_second_delivery_that_is_cut_before_it_left_is_released_and_made_once(w, first_try):
    frame = await paying(w, receiver=w.near)
    w.ledger.does[LOCAL_LEG] = "cut_before"
    with pytest.raises(Cut):
        await recover(w)
    w.ledger.does.clear()
    await job(w)
    assert await rows(w) == [] and w.ledger.closed == set()
    assert [c[1] for c in frame.calls if c[0] == "parked-resolve"] == ["released"]
    if first_try == "arrives late":
        [(tid, body)] = w.ledger.late
        w.ledger.moves[tid] = (ROUTER, body["receiver_agent_id"], Decimal(body["amount"]), LOCAL_LEG)
    out = await recover(w)
    assert out["recovered"] == 1, out
    assert w.ledger.legs() == [LOCAL_LEG] and len(set(w.ledger.asked_ids)) == 1


def between_two_reads(w, then):
    """`then` runs once, right after whichever of the reads of a route's state comes first: a request that is slow but alive."""
    done = []

    def wrap(owner, name):
        real = getattr(owner, name)

        async def read(*a, **k):
            out = await real(*a, **k)
            if not done:
                done.append(name)
                await then()
            return out
        w.mp.setattr(owner, name, read)
    for owner, name in ((open_transfers, "open_for_route"), (ti, "_fx_route_already_delivered"), (ti, "_fx_route_unfinished_here")):
        wrap(owner, name)
    return done


async def test_a_request_that_finishes_while_the_claim_is_being_ended_is_not_returned(w):
    await cut(w)
    [row] = await rows(w)

    async def finishes():
        async with w.mk() as db:
            await ti._record_fx_delivery(db, route_id=ROUTE, receiver_did=FAR, amount="99.5", currency="SBXB", kind="egress",
                                         tx_id="t-1")
        await open_transfers.close(row["transfer_id"])
    done = between_two_reads(w, finishes)
    assert await ti._fx_hop_claim_end(ROUTE) == "delivered" and done
    assert await letters(w) == []


async def test_a_request_that_finishes_between_the_keepers_reads_is_not_delivered_again(w):
    frame = await paying(w)
    await open_transfers.write(send={"transfer_id": open_transfers.route_row_id(ROUTE, "egress"), "route_id": ROUTE,
                                     "expires_at": open_transfers.NEVER_ENDS}, payer_did=ROUTER, actor_did=None, receiver_did=FAR,
                               amount="100", message=EGRESS, taken=None, key=None, rail=open_transfers.RAIL_DELIVERY)

    async def finishes():
        async with w.mk() as db:
            await ti._record_fx_delivery(db, route_id=ROUTE, receiver_did=FAR, amount="99.5", currency="SBXB", kind="egress",
                                         tx_id="t-1")
        await open_transfers.close(open_transfers.route_row_id(ROUTE, "egress"))
    done = between_two_reads(w, finishes)
    out = await recover(w)
    assert done and out["recovered"] == 0 and w.ledger.legs() == [], out
    assert [c[1] for c in frame.calls if c[0] == "parked-resolve"] == ["delivered"]


async def test_a_text_does_not_make_a_row_a_routes(w):
    async with w.mk() as db:
        await ti._fx_hop_claim(db, ROUTE, PEER, asked={"origin_did": ORIGIN, "amount": "100", "post_conversion": False})
    somebody = "did:theprotocol:somebody"
    await open_transfers.write(send={"transfer_id": "their-own", "expires_at": open_transfers.NEVER_ENDS}, payer_did=somebody,
                               actor_did=None, receiver_did=FAR, amount="1", message=f"fxroute:{ROUTE}:fxcore", taken=None, key=None,
                               rail=open_transfers.RAIL_EXCHANGE)
    async with w.mk() as db:
        assert not await open_transfers.open_for_route(db, ROUTE, ROUTER)
    await open_transfers.close("their-own")
    assert "converted" not in (await claim(w))["answer"], "nobody's claim is marked by a text"
    await open_transfers.write(send={"transfer_id": "a-routes", "route": ROUTE, "expires_at": open_transfers.NEVER_ENDS},
                               payer_did=somebody, actor_did=None, receiver_did=FAR, amount="1", message=f"fxroute:{ROUTE}:fxcore",
                               taken=None, key=None, rail=open_transfers.RAIL_EXCHANGE)
    async with w.mk() as db:
        assert await open_transfers.open_for_route(db, ROUTE, ROUTER), "the list itself says the route"


# ── 91-SR: the keeper's return of a letter's units has a row ──────────────────

async def parked_letter(w):
    async with w.mk() as s:
        s.add(models.FxRouteDeadLetter(route_id=ROUTE, origin_did=ORIGIN, amount="100", currency="SBXB", parked_at_did=ROUTER,
                                       origin_teg_id="teg-far", origin_registry_id="registry-far", phase="pre_conversion",
                                       status="pending"))
        await s.commit()


async def drain(w):
    w.mp.setenv("FX_ROUTER_DID", ROUTER)
    async with w.mk() as db:
        return await fk.FxRouterKeeper()._process_dead_letters(db, SimpleNamespace(dead_letter_max_retries=8))


REFUND_LEG = f"fxroute:{ROUTE}:dead-letter-refund"


async def test_the_keepers_return_stands_in_the_list_and_goes_as_its_letter_ends(w):
    w.mp.setattr(ti, "_fee_collector_distribute", _paid)
    await parked_letter(w)
    out = await drain(w)
    assert out["refunded"] == 1, out
    [[(rail, row_id, send)]] = w.ledger.stands
    assert (rail, row_id, send["kind"]) == ("delivery", open_transfers.route_row_id(ROUTE, "dead-letter-refund"), "dead-letter-refund")
    assert await rows(w) == [] and [x["status"] for x in await letters(w)] == ["refunded"]


@pytest.mark.parametrize("how,status,legs", [("cut_after", "refunded", 1), ("cut_before", "pending", 0)])
async def test_a_return_that_is_cut_is_read_and_never_sent_twice(w, how, status, legs):
    w.mp.setattr(ti, "_fee_collector_distribute", _paid)
    await parked_letter(w)
    w.ledger.does[REFUND_LEG] = how
    with pytest.raises(Cut):
        await drain(w)
    w.ledger.does.clear()
    await drain(w)
    assert w.ledger.legs() == [REFUND_LEG] * legs and [x["status"] for x in await letters(w)] == ["pending"], "left while its row is open"
    await job(w)
    assert await rows(w) == [] and [x["status"] for x in await letters(w)] == [status]
    out = await drain(w)
    assert w.ledger.legs() == [REFUND_LEG], out
    assert [x["status"] for x in await letters(w)] == ["refunded"]


async def test_a_return_that_was_refused_leaves_no_row_and_is_tried_again(w):
    w.mp.setattr(ti, "_fee_collector_distribute", _paid)
    await parked_letter(w)
    w.ledger.does[REFUND_LEG] = "refuse"
    await drain(w)
    assert await rows(w) == [] and [(x["phase"], x["status"]) for x in await letters(w)] == [("pre_conversion", "pending")]
    w.ledger.does.clear()
    assert (await drain(w))["refunded"] == 1 and w.ledger.legs() == [REFUND_LEG]


async def test_a_return_with_no_answer_keeps_its_row_and_its_letter(w):
    w.mp.setattr(ti, "_fee_collector_distribute", _paid)
    await parked_letter(w)
    w.ledger.does[REFUND_LEG] = "silent"
    await drain(w)
    assert [r["send"]["kind"] for r in await rows(w)] == ["dead-letter-refund"]
    assert [(x["phase"], x["status"]) for x in await letters(w)] == [("pre_conversion", "pending")]


async def _paid(*a, **k):
    return "tx-fees", False, ""



# ── an operator's route: the origin's side, whose payment goes in through its parent gateway ───────────────────────────

GS = "did:theprotocol:gs.example:fx-router"
FINAL = "did:theprotocol:far.example:payee-9"
PAYER = "did:theprotocol:here:payer-7"
SETTLED = {"status": "settled", "credited_amount": "41.5", "dest_currency": "FARC", "dest_teg": "teg-far", "hops": [{"role": "egress"}]}
RETURNED = {"status": "error", "http_status": 409, "detail": "no such receiver there", "open": False, "compensated": True,
            "not_delivered": True, "dest_currency": "FARC"}
STRANDED = {"status": "error", "http_status": 409, "detail": "refused there", "open": False, "dest_currency": "FARC"}


@pytest.fixture
async def op(w):
    """The operator's side: its parent gateway answers what `said` holds, in turn (the last answer stays); everything a route writes and
    tells is recorded."""
    async with w.mk() as db:
        dev = (await db.execute(select(models.Developer))).scalar_one()
        db.add(models.Agent(did=PAYER, client_id="c-payer", hashed_client_secret="h", creator_developer_id=dev.id, status="active"))
        await db.commit()
    fx = SimpleNamespace(said=[SETTLED], asked=[], events=[], fees=[], told=[], keys=[], gateway="registry-gs", reading=None, open=[])

    async def delegate(url, body):
        fx.asked.append(body)
        fx.open.append(bool(fx.reading is not None and fx.reading.in_transaction()))
        answer = fx.said[0] if len(fx.said) == 1 else fx.said.pop(0)
        if answer is Cut:
            raise Cut()
        return answer

    async def address(db, url, peer=None):
        await db.execute(text("SELECT 1"))          # the real one reads the peer's row
        fx.reading = db
        return SimpleNamespace(peer=None, url=url)

    async def no_refusal(*a, **k):
        return None

    async def fee_back(route_id, payer, amount):
        fx.fees.append((route_id, payer, amount))
        return "fee-tx"

    async def tell(type_key, who, *, title, message):
        fx.told.append((type_key, who, title, message))

    async def settle_sent(**kw):
        fx.keys.append(kw)

    from agentvault_registry.services.idempotency import cache
    for name, value in (("_fx_route_my_gateway", lambda: {"registry_id": fx.gateway, "teg_id": "teg-gs", "router_did": GS,
                                                          "url": "https://gs.example:8443"}),
                        ("_fx_route_delegate", delegate), ("address_for", address), ("_partner_gateway_why", lambda *a: None),
                        ("_fx_route_gateway_refusal", no_refusal), ("_fx_route_fee_back", fee_back),
                        ("_emit_fx_route_event", lambda kind, **kw: fx.events.append((kind, kw)))):
        w.mp.setattr(ti, name, value)
    w.mp.setattr(sweeper, "_tell", tell)
    w.mp.setattr(cache, "settle_sent", settle_sent)

    async def send(amount="100"):
        async with w.mk() as db:
            day = (await db.execute(text("INSERT INTO agent_spend_admitted (agent_did, amount) VALUES (:d, :a) RETURNING id"),
                                    {"d": PAYER, "a": Decimal(amount)})).scalar()
            await db.commit()
            from agentvault_registry.services import spend_taken
            request = SimpleNamespace(state=SimpleNamespace(spend_taken=spend_taken.Taken(day=[day])))
            fx.attempt = SimpleNamespace(row=None, kept_under=lambda: {"key_scope": "xreg", "key_slot": "slot-1",
                                                                        "key_cache": "cache-1", "key_hash": "hash-1"})
            payer = SimpleNamespace(did=PAYER, id=uuid.uuid4(), mtls_enabled=False, spiffe_id=None)
            return await ti._fx_route_origin(db, payer, SimpleNamespace(amount=amount, receiver_did=FINAL, message=""),
                                             request=request, attempt=fx.attempt)

    fx.send = send
    return fx


class ByLeg(dict):
    """What the ledger script does with the leg of this name, whatever the route's id."""

    def get(self, key, default=None):
        return super().get(key.rsplit(":", 1)[-1], default)


async def counted(w):
    return (await all_of(w, "SELECT count(*) AS n FROM agent_spend_admitted"))[0]["n"]


def told(op):
    return [(who, title) for _kind, who, title, _message in op.told]


def route_events(op):
    return [kind for kind, _kw in op.events]


async def test_an_operators_route_has_its_row_before_the_ingress_leaves_and_none_after_its_record(w, op):
    out = await op.send()
    assert (out.status, str(out.credited_amount), out.target_teg) == ("completed", "41.5", "teg-far")
    [[(rail, row_id, send)]] = w.ledger.stands
    assert (rail, row_id) == ("route", open_transfers.route_row_id(out.transfer_id, "ingress"))
    assert send["kind"] == "ingress" and send["leg_id"] in w.ledger.sends and send["onward"]["route_id"] == out.transfer_id
    assert op.attempt.row == row_id                     # a kept answer of the request would name the row
    assert op.asked == [{**send["onward"], "amount": "99.500000"}]
    assert await rows(w) == [] and route_events(op) == ["FxRouteSettled"] and await counted(w) == 1 and op.told == []


async def test_a_gateway_that_says_nothing_is_asked_again_with_the_same_words_until_it_answers(w, op):
    op.said = [None]
    with pytest.raises(HTTPException) as e:
        await op.send()
    assert e.value.status_code == 409 and "Do not send it again" in e.value.detail
    assert not ti._moved_nothing(409, e.value.detail)
    [row] = await rows(w)
    assert (row["rail"], row["send"]["arrived"], row["send"]["net"]) == ("route", True, "99.500000") and route_events(op) == []
    await job(w)
    assert len(await rows(w)) == 1 and route_events(op) == [] and op.told == [] and await counted(w) == 1
    op.said = [SETTLED]
    await job(w)
    assert await rows(w) == [] and route_events(op) == ["FxRouteSettled"] and await counted(w) == 1
    assert len(op.asked) == 3 and op.asked[0] == op.asked[1] == op.asked[2]
    assert w.ledger.legs() == [f"fxroute:{op.asked[0]['route_id']}:ingress"]          # nothing was sent a second time
    [key] = op.keys
    assert key["answer"]["status"] == "completed" and key["answer"]["credited_amount"] == "41.5" and key["transfer_id"] == row["transfer_id"]
    assert told(op) == [(PAYER, "Your send arrived")]
    await job(w)
    assert route_events(op) == ["FxRouteSettled"] and len(op.asked) == 3


async def test_a_return_the_job_hears_of_gives_the_count_and_the_key_back(w, op):
    op.said = [None, RETURNED]
    with pytest.raises(HTTPException):
        await op.send()
    await job(w)
    assert await rows(w) == [] and route_events(op) == ["FxRouteRefunded"] and await counted(w) == 0
    assert [h["role"] for h in op.events[0][1]["hops"]] == ["ingress", "refund", "fee-back"] and len(op.fees) == 1
    assert [k["answer"] for k in op.keys] == [None]
    assert told(op) == [(PAYER, "Your send did not arrive")] and FINAL in op.told[0][3]


async def test_a_refusal_that_returned_nothing_leaves_the_count_and_the_key(w, op):
    op.said = [None, STRANDED]
    with pytest.raises(HTTPException):
        await op.send()
    await job(w)
    assert await rows(w) == [] and route_events(op) == ["FxRouteStranded"] and await counted(w) == 1
    assert op.keys == [] and op.fees == [] and op.told == []


@pytest.mark.parametrize("answer,events,count", [(RETURNED, ["FxRouteRefunded"], 0), (STRANDED, ["FxRouteStranded"], 1)])
async def test_a_refusal_the_request_hears_itself_leaves_no_row(w, op, answer, events, count):
    op.said = [answer]
    with pytest.raises(HTTPException) as e:
        await op.send()
    assert e.value.status_code == 409 and await rows(w) == [] and route_events(op) == events and await counted(w) == count


async def test_an_ingress_that_the_ledger_never_made_is_given_back(w, op):
    w.ledger.does = ByLeg(ingress="silent")
    with pytest.raises(HTTPException) as e:
        await op.send()
    assert e.value.status_code == 409 and ti.OUTCOME_UNKNOWN in e.value.detail and "followed from here" in e.value.detail
    [row] = await rows(w)
    assert not row["send"].get("arrived") and await counted(w) == 1
    await job(w)
    assert await rows(w) == [] and await counted(w) == 0 and op.asked == [] and route_events(op) == []
    assert [k["answer"] for k in op.keys] == [None] and told(op) == [(PAYER, "Nothing was sent")] and FINAL in op.told[0][3]


async def test_an_ingress_cut_after_it_left_is_recorded_and_the_route_goes_on(w, op):
    w.ledger.does = ByLeg(ingress="cut_after")
    with pytest.raises(Cut):
        await op.send()
    w.ledger.does = {}
    assert w.events == [] and op.asked == []
    await job(w)
    assert [(e[0], e[1], e[2]) for e in w.events] == [(PAYER, GS, "100")]
    assert await rows(w) == [] and route_events(op) == ["FxRouteSettled"] and told(op) == [(PAYER, "Your send arrived")]
    assert op.asked[0]["amount"] == "99.500000" and w.ledger.legs() == [f"fxroute:{op.asked[0]['route_id']}:ingress"]


async def test_while_the_ledger_cannot_be_read_the_gateway_is_not_asked(w, op):
    w.ledger.does = ByLeg(ingress="silent")
    with pytest.raises(HTTPException):
        await op.send()
    w.ledger.unread = True
    await job(w)
    assert len(await rows(w)) == 1 and op.asked == [] and await counted(w) == 1 and op.keys == []


async def test_an_ingress_the_ledger_refused_leaves_no_row_and_no_count(w, op):
    w.ledger.does = ByLeg(ingress="refuse")
    with pytest.raises(HTTPException) as e:
        await op.send()
    assert e.value.status_code == 402 and await rows(w) == [] and await counted(w) == 0 and op.asked == []


async def test_cut_while_the_gateway_is_asked_the_job_asks_and_the_route_ends(w, op):
    op.said = [Cut, SETTLED]
    with pytest.raises(Cut):
        await op.send()
    [row] = await rows(w)
    assert row["send"]["arrived"] is True
    await job(w)
    assert await rows(w) == [] and route_events(op) == ["FxRouteSettled"] and op.asked[0] == op.asked[1]


async def test_a_row_of_another_gateway_is_not_asked_and_stays(w, op):
    op.said = [None]
    with pytest.raises(HTTPException):
        await op.send()
    op.gateway, op.said = "registry-other", [SETTLED]
    await job(w)
    assert len(await rows(w)) == 1 and len(op.asked) == 1 and route_events(op) == []


async def test_the_job_ends_its_read_before_the_gateway_is_asked(w, op):
    op.said = [None]
    with pytest.raises(HTTPException):
        await op.send()
    op.open.clear()
    await job(w)
    assert op.open == [False]


async def test_routes_are_asked_about_side_by_side(w, op):
    op.said = [None]
    for _ in range(2):
        with pytest.raises(HTTPException):
            await op.send()
    there, both = [], asyncio.Event()

    async def waits(url, body):
        there.append(body["route_id"])
        if len(there) == 2:
            both.set()
        await asyncio.wait_for(both.wait(), 5)          # one after the other would never see the second
        return SETTLED

    w.mp.setattr(ti, "_fx_route_delegate", waits)
    await job(w)
    assert len(set(there)) == 2 and await rows(w) == []
