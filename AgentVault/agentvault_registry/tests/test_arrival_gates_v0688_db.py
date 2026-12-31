"""V0688 88-LN: between registries only what arrived. A peer registry's request is a claim; this frame pays out and emits only from what its
own ledger holds of the transfer (the TEG's completed receiving row, read through FrameReaders.arrived).

  balance sync   POST /cross-teg-balance-sync emitted TokensTransferred and the receive anchor from the sender and the amount in the peer's body;
                 now from the TEG's own record of that transfer (its sender, its receiver, its amount), none when the TEG holds no completed row
                 of it, or to another account, or cannot be read. The idempotency key (xfer-<transfer id>) is the sender's own and stays.
  route hop      POST /fx/route-hop paid from the frame's transit account whatever the body said, and a hop presented twice paid twice (a refund
                 went to the origin again). Now: a first hop is paid only when the ledger holds the route's ingress credit at the local @fx_router
                 and it covers the amount; the origin it refunds is the account that credit came from, not the body's; the route's claim is
                 taken once (the route id), a repeat from the same peer gets the first answer back and moves nothing, a repeat while the first
                 runs, or from another peer, is refused. A hop after a conversion (post_conversion) arrives through the FX swap and is not read
                 against an ingress row, but takes the same claim. Migration 0330 (the claims table and its downgrade).

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import asyncio
import importlib.util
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

from agentvault_registry import event_emitter, models  # noqa: E402
from agentvault_registry.routers import teg_integration as ti  # noqa: E402
from agentvault_registry.services import forensic_readers  # noqa: E402
from tests._agent_names import some  # noqa: E402
from tests._doubles import BackgroundEmitter, keeper_sessions  # noqa: E402

MIGRATION = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0330_fx_route_hop_claims.py"
ROUTER = "did:theprotocol:gateway-router"
ORIGIN = "did:theprotocol:op.frame:origin-agent"
LIAR = "did:theprotocol:op.frame:somebody-else"
ROUTE = "5d1a9a40-1f3c-4a0e-bb52-0b3f3d2f0001"
PEER = "registry-op-a"


def migration():
    spec = importlib.util.spec_from_file_location("m0330", MIGRATION)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_migration(sync_conn, which):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    with Operations.context(MigrationContext.configure(sync_conn)):
        getattr(migration(), which)()


class Arrivals:
    """FrameReaders.arrived with the TEG's answer chosen by the test; records what was asked."""
    def __init__(self):
        self.rows, self.fail, self.asked = [], False, []

    async def read(self, **kw):
        self.asked.append(kw)
        if self.fail:
            raise forensic_readers.ReadFailed("the TEG did not answer")
        return list(self.rows)


def arrival(tid=ROUTE, sender=ORIGIN, receiver=ROUTER, amount="100", credited="99.5", memo=None, teg="teg-op-a"):
    return {"transfer_id": tid, "sender": sender, "source_teg_id": teg, "receiver": receiver, "amount": amount, "credited": credited,
            "fee": "0.5", "memo": memo, "initiated_at": None, "completed_at": None}


class Engine:
    """The route engine, replaced: what the gate hands it, and what it answers."""
    def __init__(self):
        self.calls, self.answer, self.raises, self.gate = [], {"status": "delivered", "credited_amount": "99.5"}, None, None

    async def __call__(self, db, **kw):
        self.calls.append(kw)
        if self.gate is not None:
            await self.gate.wait()
        if self.raises is not None:
            raise self.raises
        return dict(self.answer)


@pytest.fixture
async def w(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
        await c.run_sync(models.Base.metadata.create_all)
        await c.run_sync(run_migration, "upgrade")
    mk = async_sessionmaker(engine, expire_on_commit=False)
    keeper_sessions(monkeypatch, mk)
    arrivals, eng, emitter = Arrivals(), Engine(), BackgroundEmitter()
    async def arrived(_frame_readers, **kw):
        return await arrivals.read(**kw)
    monkeypatch.setattr(forensic_readers.FrameReaders, "arrived", arrived)
    monkeypatch.setattr(ti, "_fx_route_hop_execute", eng)
    monkeypatch.setattr(ti, "_fx_route_enabled", lambda: True)
    monkeypatch.setattr(ti, "_fx_route_local_router_did", lambda: ROUTER)
    monkeypatch.setattr(event_emitter, "get_event_emitter", lambda: emitter)
    async with mk() as s:
        dev = models.Developer(name="d", email="d@example.org", hashed_password="x", is_verified=True)
        s.add(dev)
        await s.flush()
        receiver = models.Agent(did=some(), client_id="c-recv", hashed_client_secret="h", creator_developer_id=dev.id, status="active")
        s.add(receiver)
        await s.commit()
        receiver_did = receiver.did
    yield SimpleNamespace(mk=mk, arrivals=arrivals, engine=eng, emitter=emitter, receiver=receiver_did, mp=monkeypatch)
    await engine.dispose()


# ── the balance sync ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
async def sync(w, body, transfer="tx-1"):
    real = httpx.AsyncClient
    w.mp.setattr(httpx, "AsyncClient", lambda **_: real(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"balance": "12.5"}))))

    async def token(*a, **k):
        return "tok"
    w.mp.setattr(ti, "get_teg_token_for_agent", token)
    call = getattr(ti.cross_teg_balance_sync, "__wrapped__", ti.cross_teg_balance_sync)
    async with w.mk() as s:
        return await call({"agent_did": w.receiver, "transfer_id": transfer, **body}, db=s, _peer_identity=PEER)


def kinds(w):
    return [(e["event_type"], e.get("idempotency_key")) for e in w.emitter.received]


async def test_the_event_names_what_the_ledger_holds_not_what_the_peer_says(w):
    w.arrivals.rows = [arrival("tx-1", sender=ORIGIN, receiver=w.receiver, amount="100")]
    out = await sync(w, {"sender_did": LIAR, "amount": "999999"})
    assert out["status"] == "synced" and out["event"] == "emitted", out
    moved = next(e for e in w.emitter.received if e["event_type"] == "TokensTransferred")
    assert moved["data"]["from"] == ORIGIN and moved["data"]["to"] == w.receiver and moved["data"]["amount"] == "100", moved
    assert moved["aggregate_id"] == ORIGIN and moved["idempotency_key"] == "xfer-tx-1", moved           # the sender's own key: the store dedups
    assert ("CrossRegistryTransferCompleted", "cross_reg_recv_resolve:tx-1") in kinds(w)
    assert w.arrivals.asked == [{"transfer_ids": ["tx-1"]}], w.arrivals.asked


async def test_a_body_with_no_amount_still_emits_from_the_record(w):
    w.arrivals.rows = [arrival("tx-1", receiver=w.receiver)]
    out = await sync(w, {"sender_did": LIAR})
    assert out["event"] == "emitted" and [k for k, _ in kinds(w)].count("TokensTransferred") == 1, (out, kinds(w))


async def test_no_completed_row_no_event_and_the_balance_is_still_read(w):
    out = await sync(w, {"sender_did": LIAR, "amount": "999999"})
    assert out["status"] == "synced" and out["event"] == "no_arrival_record" and "new_balance" not in out, out
    async with w.mk() as s:
        held = (await s.execute(select(models.Agent.liquid_balance).where(models.Agent.did == w.receiver))).scalar_one()
    assert held == Decimal("12.5"), held
    assert w.emitter.received == [], w.emitter.received


async def test_a_row_to_another_account_is_no_arrival_here(w):
    w.arrivals.rows = [arrival("tx-1", receiver="did:theprotocol:someone-else")]
    out = await sync(w, {"sender_did": LIAR, "amount": "1"})
    assert w.emitter.received == [] and out["event"] == "arrived_to_another_account", (out, w.emitter.received)


async def test_a_ledger_that_cannot_be_read_emits_nothing(w):
    w.arrivals.fail = True
    out = await sync(w, {"sender_did": LIAR, "amount": "1"})
    assert w.emitter.received == [] and out["event"] == "arrival_not_readable", (out, w.emitter.received)


async def test_a_row_that_names_no_sender_gets_the_anchor_and_no_transfer_event(w):
    w.arrivals.rows = [arrival("tx-1", sender="unknown", receiver=w.receiver)]
    out = await sync(w, {"sender_did": LIAR, "amount": "5"})
    assert out["event"] == "sender_not_recorded" and kinds(w) == [("CrossRegistryTransferCompleted", "cross_reg_recv_resolve:tx-1")], (out, kinds(w))


async def test_a_notification_with_no_transfer_id_emits_nothing(w):
    out = await sync(w, {"sender_did": LIAR, "amount": "5"}, transfer="unknown")
    assert w.emitter.received == [] and out["event"] == "no_transfer_id" and w.arrivals.asked == [], (out, w.arrivals.asked)


# ── the route hop ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def hop_request(**kw):
    body = dict(route_id=ROUTE, final_receiver_did="did:theprotocol:far:receiver", amount="99.5", hop_budget=4, origin_did=LIAR,
                origin_frame="op.frame", memo="", origin_teg_id="teg-liar", origin_registry_id="registry-op-a", post_conversion=False)
    body.update(kw)
    return ti.FxRouteHopRequest(**body)


async def hop(w, peer=PEER, **kw):
    call = getattr(ti.fx_route_hop, "__wrapped__", ti.fx_route_hop)
    async with w.mk() as s:
        return await call(hop_request(**kw), None, peer, s)


def ingress(route=ROUTE, **kw):
    return arrival(memo=f"fxroute:{route}:ingress", **kw)


async def claims(w):
    async with w.mk() as s:
        return [tuple(r) for r in (await s.execute(text("SELECT route_id, presenter, status_code, settled_at IS NOT NULL FROM fx_route_hop_claims"))).all()]


async def refused(coro, code):
    with pytest.raises(HTTPException) as e:
        await asyncio.wait_for(coro, 15)                      # a refusal that never comes fails the test instead of hanging it
    assert e.value.status_code == code, (e.value.status_code, e.value.detail)
    return e.value.detail


async def test_a_first_hop_is_paid_from_the_credit_the_ledger_holds_and_refunds_the_account_it_came_from(w):
    w.arrivals.rows = [ingress()]
    out = await hop(w)
    assert out == {"status": "delivered", "credited_amount": "99.5"}
    assert len(w.engine.calls) == 1
    call = w.engine.calls[0]
    assert call["origin_did"] == ORIGIN and call["origin_teg_id"] == "teg-op-a", call            # the ledger's account, not the body's
    assert call["presenter"] == PEER and call["amount"] == "99.5" and call["post_conversion"] is False
    asked = w.arrivals.asked[0]
    assert asked["receiver"] == ROUTER and asked["memos"] == [f"fxroute:{ROUTE}:ingress"], asked  # this route's ingress, to this frame's router
    assert await claims(w) == [(ROUTE, PEER, 200, True)]


async def test_a_hop_the_ledger_holds_no_credit_of_moves_nothing(w):
    detail = await refused(hop(w), 409)
    assert "no credit of this route" in detail and "(no funds moved)" in detail, detail
    assert w.engine.calls == [] and await claims(w) == []                                      # no claim: the same route can be presented again


async def test_a_credit_smaller_than_the_amount_asked_moves_nothing(w):
    w.arrivals.rows = [ingress(credited="99.499999")]
    await refused(hop(w), 409)
    assert w.engine.calls == [] and await claims(w) == []
    w.arrivals.rows = [ingress(credited="99.5")]
    assert (await hop(w))["status"] == "delivered"                                              # exactly the amount is enough


async def test_a_row_without_its_credit_leg_is_not_a_credit(w):
    w.arrivals.rows = [ingress(credited=None)]
    await refused(hop(w), 409)
    assert w.engine.calls == []


async def test_a_credit_of_another_route_or_receiver_is_not_this_routes(w):
    w.arrivals.rows = [arrival(memo="fxroute:other:ingress"), arrival(memo=f"fxroute:{ROUTE}:ingress", receiver="did:theprotocol:other-router")]
    await refused(hop(w), 409)
    assert w.engine.calls == []


async def test_two_credits_of_one_route_are_added_and_must_come_from_one_account(w):
    w.arrivals.rows = [ingress(tid="a", credited="50"), ingress(tid="b", credited="49.5")]
    assert (await hop(w))["status"] == "delivered" and w.engine.calls[0]["origin_did"] == ORIGIN
    other = str(uuid.uuid4())
    w.arrivals.rows = [ingress(other, tid="a", credited="50"), ingress(other, tid="b", credited="49.5", sender=LIAR)]
    detail = await refused(hop(w, route_id=other), 409)
    assert "one account" in detail and len(w.engine.calls) == 1, detail


async def test_a_credit_that_names_no_sender_is_refused(w):
    w.arrivals.rows = [ingress(sender="unknown")]
    await refused(hop(w), 409)
    assert w.engine.calls == []


async def test_a_ledger_that_cannot_be_read_moves_nothing_and_takes_no_claim(w):
    w.arrivals.fail = True
    detail = await refused(hop(w), 503)
    assert "(no funds moved)" in detail and w.engine.calls == [] and await claims(w) == []


async def test_an_amount_that_is_no_number_or_not_positive_moves_nothing(w):
    w.arrivals.rows = [ingress()]
    await refused(hop(w, amount="lots"), 400)
    await refused(hop(w, amount="0"), 409)
    await refused(hop(w, amount="-5"), 409)
    assert w.engine.calls == []


async def test_a_repeat_from_the_same_peer_gets_the_first_answer_and_moves_nothing(w):
    w.arrivals.rows = [ingress()]
    first = await hop(w)
    w.arrivals.rows, w.arrivals.asked = [], []                                                  # the repeat does not even read the ledger
    again = await hop(w)
    assert again == first and len(w.engine.calls) == 1 and w.arrivals.asked == []


async def test_a_repeat_of_a_refused_route_gets_the_same_refusal(w):
    w.arrivals.rows = [ingress()]
    w.engine.raises = HTTPException(status_code=409, detail=f"FX route egress: cannot resolve the receiver {ti._FX_COMPENSATED_MARK}")
    detail = await refused(hop(w), 409)
    again = await refused(hop(w), 409)
    assert again == detail and len(w.engine.calls) == 1, (detail, again)
    assert await claims(w) == [(ROUTE, PEER, 409, True)]


async def test_a_refusal_that_does_not_say_the_payment_went_back_ends_nothing(w):
    w.arrivals.rows = [ingress()]
    w.engine.raises = HTTPException(status_code=409, detail="FX route egress: cannot resolve the receiver")
    first = await refused(hop(w), 409)                      # 91-SR: not delivered and not back: the route has not ended
    again = await refused(hop(w), 409)
    assert ti.HOP_NOT_ENDED in first and ti.HOP_NOT_ENDED in again and len(w.engine.calls) == 1, (first, again)
    assert await claims(w) == [(ROUTE, PEER, None, False)]


async def test_a_route_that_ended_in_an_error_is_not_run_again(w):
    w.arrivals.rows = [ingress()]
    w.engine.raises = RuntimeError("the ledger fell over")
    with pytest.raises(RuntimeError):
        await hop(w)
    # 91-SR: the claim stays unfinished, and the job ends it by what stands here; until then a repeat hears that it has not ended
    assert ti.HOP_NOT_ENDED in await refused(hop(w), 409)
    assert len(w.engine.calls) == 1 and await claims(w) == [(ROUTE, PEER, None, False)]


async def test_a_repeat_from_another_peer_is_refused_and_told_nothing(w):
    w.arrivals.rows = [ingress()]
    await hop(w)
    detail = await refused(hop(w, peer="registry-other"), 409)
    assert "another registry" in detail and "delivered" not in detail and len(w.engine.calls) == 1


async def test_a_repeat_while_the_first_runs_is_refused_and_pays_once(w):
    w.arrivals.rows = [ingress()]
    w.engine.gate = asyncio.Event()
    first = asyncio.create_task(hop(w))
    for _ in range(100):
        if w.engine.calls:
            break
        await asyncio.sleep(0.02)
    detail = await refused(hop(w), 409)
    assert "has not ended" in detail, detail
    w.engine.gate.set()
    assert (await asyncio.wait_for(first, 15))["status"] == "delivered" and len(w.engine.calls) == 1


async def test_two_first_presentations_at_once_run_the_route_once(w):
    w.arrivals.rows = [ingress()]
    real = ti._fx_hop_replay

    async def slow(*a, **k):
        out = await real(*a, **k)
        await asyncio.sleep(0.3)                                    # both have read "no claim" before either takes it
        return out
    w.mp.setattr(ti, "_fx_hop_replay", slow)
    got = await asyncio.gather(hop(w), hop(w), return_exceptions=True)
    assert sum(isinstance(g, dict) for g in got) == 1 and sum(isinstance(g, HTTPException) and g.status_code == 409 for g in got) == 1, got
    assert len(w.engine.calls) == 1


async def test_a_hop_after_a_conversion_is_not_read_against_an_ingress_row_but_takes_the_claim(w):
    out = await hop(w, post_conversion=True)
    assert out["status"] == "delivered" and w.arrivals.asked == []
    call = w.engine.calls[0]
    assert call["origin_did"] == LIAR and call["post_conversion"] is True and call["origin_teg_id"] == "teg-liar", call     # nothing refunds from here
    assert await hop(w, post_conversion=True) == out and len(w.engine.calls) == 1


async def test_a_disabled_route_takes_no_claim_and_reads_nothing(w):
    w.mp.setattr(ti, "_fx_route_enabled", lambda: False)
    await refused(hop(w), 409)
    assert await claims(w) == [] and w.arrivals.asked == []


async def test_migration_0330_makes_the_table_and_drops_it(w):
    async with w.mk() as s:
        cols = {r[0] for r in (await s.execute(text("SELECT column_name FROM information_schema.columns WHERE table_name='fx_route_hop_claims'"))).all()}
    assert cols == {"route_id", "presenter", "claimed_at", "settled_at", "status_code", "answer"}, cols
    async with w.mk() as s:
        await s.execute(text("INSERT INTO fx_route_hop_claims (route_id, presenter) VALUES ('r1', 'p')"))
        await s.commit()
        with pytest.raises(Exception):
            await s.execute(text("INSERT INTO fx_route_hop_claims (route_id, presenter) VALUES ('r1', 'q')"))      # the route id is the key
        await s.rollback()
    engine = create_async_engine(URL)
    try:
        async with engine.begin() as c:
            await c.run_sync(run_migration, "downgrade")
            gone = (await c.execute(text("SELECT to_regclass('public.fx_route_hop_claims')"))).scalar()
            await c.run_sync(run_migration, "upgrade")
            back = (await c.execute(text("SELECT to_regclass('public.fx_route_hop_claims')"))).scalar()
            await c.run_sync(run_migration, "upgrade")                                                          # twice is no error
    finally:
        await engine.dispose()
    assert gone is None and back == "fx_route_hop_claims"
