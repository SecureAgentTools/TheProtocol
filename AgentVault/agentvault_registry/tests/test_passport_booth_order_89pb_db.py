"""89-PB: a passport buy whose units change currency names its order.

The booth's credit on the venue's ledger carries no reference, only the credit's key. The id of the swap that pays an order is
made from the order and the account that pays, so the venue works that key out itself and reads its own rows; no new field, no
change to the TEG. Both sides run against a real Postgres (the venue's orders; the lock the booth holds). The TEG is a stand-in.

RED before: the venue never read the booth's credit (the order stayed `funding`), and the booth ran every send under a new id, so
a second press moved the units again. Skipped unless ORGS_TEST_DB names a throwaway database.
"""
from __future__ import annotations

import asyncio
import os
import sys
import uuid
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # F8's harness sits beside this file

from agentvault_registry.routers import teg_integration as ti  # noqa: E402
from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import exchange_passport as ep  # noqa: E402
from agentvault_registry.services import forensic_readers as fr  # noqa: E402
from agentvault_registry.services import fx_held_close  # noqa: E402
from agentvault_registry.services.forensic_outflow import FX_RESERVE  # noqa: E402
from agentvault_registry.services.fx_leg_keys import leg_key  # noqa: E402
from tests._doubles import no_open_transfers  # noqa: E402
from test_passport_funding_f8_v0688_db import (  # noqa: E402,F401
    BUYER, age, credits, enforce, expire, funded, late, put, status, sweep, world,
)
from test_payout_outcome import _Resp, _nobody_in_quarantine, no_wait  # noqa: E402,F401

HOLDER = "did:theprotocol:rosa.example:holder-1"
MALLORY = "did:theprotocol:rosa.example:mallory"


def booth_row(order_id, payer, amount, *, tid=None, status_="completed", sender=FX_RESERVE, receiver=None):
    """The venue ledger's row of the booth's credit for `payer`'s send for the order."""
    mark = f"fxref:{leg_key(ep.order_swap_id(order_id, payer), 'leg2-credit')}"
    return {"transaction_id": tid or f"tx-{order_id}-{payer[-7:]}", "status": status_, "attached_message": mark, "sender": sender,
            "receiver": receiver or ep.GATEWAY_DID, "amount": amount}


def paid(world_, rows):
    world_.teg.booth = list(rows)


def by_key(monkeypatch, rows, unreadable=False):
    """The TEG's read of one key, as it answers it (the reserve under its alias); returns the keys asked."""
    asked = []

    async def read(base, key):
        asked.append(key)
        if unreadable:
            return {"answer": "unreadable", "why": "the TEG answered 503"}
        got = [{"transaction_id": r["transaction_id"], "status": r["status"], "amount": r["amount"], "to_did": r["receiver"],
                "from_did": "@fx_reserve" if r["sender"] == FX_RESERVE else r["sender"]}
               for r in rows if r["attached_message"] == f"fxref:{key}"]
        return {"answer": "moved" if got else "not_run", "executions": got}
    monkeypatch.setattr(fx_held_close, "read_teg_leg", read)
    return asked


async def pay_with_a_payer(world_, oid, payer):
    async with world_.maker() as db:
        await db.execute(text("UPDATE exchange_orders SET payer_did = :p WHERE id = :i"), {"p": payer, "i": oid})
        await db.commit()


# ── the venue ────────────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_the_booths_credit_opens_the_order_its_buyer_paid(world, enforce):
    await put(world, "o1")
    paid(world, [booth_row("o1", BUYER, "100")])
    assert await sweep(world) == 1
    assert (await status(world, "o1"))[0] == "open" and funded(world) == ["ord-o1:dep"]
    assert world.teg.booth_calls[0]["attached_messages"] == [booth_row("o1", BUYER, "100")["attached_message"]]


async def test_the_holder_who_paid_for_a_walletless_buyer_is_read_too(world, enforce):
    await put(world, "o1")
    await pay_with_a_payer(world, "o1", HOLDER)
    paid(world, [booth_row("o1", HOLDER, "100")])
    assert await sweep(world) == 1 and (await status(world, "o1"))[0] == "open"


async def test_a_part_payment_stays_funding_and_goes_home_after_the_order_expires(world, enforce):
    await put(world, "o1", age_min=120)
    paid(world, [booth_row("o1", BUYER, "60", tid="tx-part")])
    assert await sweep(world) == 0 and (await status(world, "o1"))[0] == "funding"
    await expire(world)
    assert (await status(world, "o1"))[0] == "cancelled"
    await age(world)
    assert await late(world) == 1
    assert [(c.did, c.amount, c.origin, c.ref) for c in await credits(world)] == [(BUYER, Decimal("60"), "unfunded", "unfunded-tx-part")]
    assert await late(world) == 0, "read again, booked once"


async def test_what_the_booth_pays_in_beyond_the_order_goes_home(world, enforce):
    await put(world, "o1")
    paid(world, [booth_row("o1", BUYER, "130")])
    assert await sweep(world) == 1
    assert [(c.did, c.amount, c.origin) for c in await credits(world)] == [(BUYER, Decimal("30"), "surplus")]


async def test_a_foreign_payer_who_names_the_order_funds_nothing_and_is_not_read(world, enforce):
    await put(world, "o1", age_min=120)
    paid(world, [booth_row("o1", MALLORY, "100")])
    assert await sweep(world) == 0 and (await status(world, "o1"))[0] == "funding" and funded(world) == []
    assert booth_row("o1", MALLORY, "100")["attached_message"] not in world.teg.booth_calls[0]["attached_messages"]


@pytest.mark.parametrize("change", [dict(status_="pending"), dict(status_="failed"), dict(sender=MALLORY), dict(receiver=MALLORY)])
async def test_only_a_completed_move_from_the_reserve_to_the_gateway_counts(world, enforce, change):
    await put(world, "o1")
    paid(world, [booth_row("o1", BUYER, "100", **change)])
    assert await sweep(world) == 0 and (await status(world, "o1"))[0] == "funding"


async def test_a_booth_read_that_fails_leaves_the_order_unread(world, enforce):
    await put(world, "o1", age_min=120)
    paid(world, [booth_row("o1", BUYER, "100")])
    world.teg.boom_booth = fr.ReadFailed("the TEG did not answer")
    assert await sweep(world) == 0 and (await status(world, "o1"))[0] == "funding"
    async with world.maker() as db:
        order = (await db.execute(text("SELECT id FROM exchange_orders WHERE id = 'o1'"))).one()
    assert order.id == "o1"
    world.teg.boom_booth = None
    assert await sweep(world) == 1, "read again on the next pass"


async def test_with_the_switch_off_the_venue_reads_no_booth_credit(world):
    await put(world, "o1")
    paid(world, [booth_row("o1", BUYER, "100")])
    await sweep(world)
    assert not getattr(world.teg, "booth_calls", [])


async def test_a_capped_read_is_not_an_empty_one_each_key_is_then_read_by_itself(world, enforce, monkeypatch):
    """Rows that carry the same message (failed sends) can fill the read by message: what it then leaves out is not absent."""
    await put(world, "o1")
    paid(world, [])
    world.teg.truncated = True
    asked = by_key(monkeypatch, [booth_row("o1", BUYER, "100")])
    assert await sweep(world) == 1 and (await status(world, "o1"))[0] == "open"
    assert asked == [booth_row("o1", BUYER, "100")["attached_message"][len("fxref:"):]]


async def test_a_capped_read_whose_key_reads_fail_leaves_the_order_unread(world, enforce, monkeypatch):
    await put(world, "o1", age_min=120)
    paid(world, [])
    world.teg.truncated = True
    by_key(monkeypatch, [], unreadable=True)
    async with world.maker() as db:
        orders = (await db.execute(select(models.ExchangeOrder))).scalars().all()
        assert await ep.arrivals_for(db, orders) == {"o1": None}   # unread, which is never "nothing arrived"
    assert await sweep(world) == 0 and (await status(world, "o1"))[0] == "funding"


# ── the booth ────────────────────────────────────────────────────────────────────────────────────────────────────────────

class Ledger:
    """The two TEGs as the booth sees them: every leg that answers 200 is kept under its key, and the read of a key says what is there."""

    def __init__(self, unreadable=False, hold=None):
        self.executions, self.posted, self.unreadable, self.hold = {}, [], unreadable, hold
        self.locking = asyncio.Event()     # set when a source lock has arrived here (and waits on `hold`, when there is one)
        self.lose_lock = False             # the source lock's answer is lost and the move never ran
        self.credit_status = 200           # what the destination's credit answers

    async def get(self, url, headers=None, timeout=None):
        if self.unreadable:
            return _Resp(503, {"detail": "no"})
        got = self.executions.get(url.rsplit("/", 1)[-1], [])
        return _Resp(200, {"executions": got, "moved": any(x["status"] == "completed" for x in got),
                           "in_flight": any(x["status"] == "pending" for x in got)})

    async def post(self, url, json=None, headers=None, timeout=None):
        if url.endswith("/admin/fx/move/outcome"):     # 91-SI: what became of one key is asked so
            return await self.get(f"{url}/{json['idempotency_key']}", headers=headers, timeout=timeout)
        leg, key = json["reason"], json["idempotency_key"]
        if self.hold is not None and leg == "fx_swap_lock":
            self.locking.set()
            await self.hold.wait()
        if self.lose_lock and leg == "fx_swap_lock":
            raise httpx.ReadTimeout("no answer")
        if self.credit_status != 200 and leg == "fx_swap_credit":
            return _Resp(self.credit_status, {"detail": "a different move under a used key"})
        self.posted.append((leg, key))
        self.executions.setdefault(key, []).append({"transaction_id": f"tx-{len(self.posted)}", "status": "completed",
                                                    "from_did": json["from_did"], "to_did": json["to_did"], "amount": json["amount"]})
        return _Resp(200, {"status": "completed", "transaction_id": f"tx-{len(self.posted)}"})


@pytest.fixture
def booth(monkeypatch, no_wait, _nobody_in_quarantine):  # noqa: F811
    monkeypatch.setenv("FX_ENABLED", "true")
    monkeypatch.setenv("FX_RATE_MODE", "fixed")
    monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", "shadow")
    monkeypatch.setattr(ti, "_fx_rate", lambda a, b: Decimal("1"))

    async def _base(*a, **k):
        return "https://dest-teg.example:8443"

    async def _pct(*a, **k):
        return None

    async def _dl(db, **kw):
        state.held.append(kw)
    monkeypatch.setattr(ti, "_resolve_dest_teg_mtls_base", _base)
    monkeypatch.setattr(ti, "_resolve_peer_fx_pool_pct", _pct)
    monkeypatch.setattr(ti, "_emit_fx_event", lambda kind, **k: state.events.append(kind))
    real_dead_letter = ti._record_fx_dead_letter
    monkeypatch.setattr(ti, "_record_fx_dead_letter", _dl)
    no_open_transfers(monkeypatch)      # 91-SI: the exchange's row; its own database tests are in test_exchange_row_91si_db.py
    state = SimpleNamespace(ledger=Ledger(), events=[], held=[], real_dead_letter=real_dead_letter)
    monkeypatch.setattr(ti, "_get_teg_client", lambda: state.ledger)

    async def press(order_id=None, *, sender=BUYER, message=None, amount="2.0", db=None):
        req = ti.CrossRegistryTransferRequest(receiver_did=ep.GATEWAY_DID, amount=amount,
                                              message=f"agdep:{order_id}" if message is None else message)
        return await ti._fx_cross_currency_swap(
            xfer_req=req, current_agent=SimpleNamespace(did=sender), sender_did=sender, target_teg_id="teg-b",
            target_registry_id="sbx-beta", target_peer=None, source_currency="SBXA", dest_currency="SBXB", db=db)
    state.press = press
    return state


def oid():
    return str(uuid.uuid4())


async def test_the_booth_and_the_venue_work_out_the_same_key(booth):
    order_id = oid()
    out = await booth.press(order_id)
    assert out.transfer_id == ep.order_swap_id(order_id, BUYER)
    credit = dict(booth.ledger.posted)["fx_swap_credit"]
    venue = ep.exchange_credit_marks(SimpleNamespace(id=order_id, agent_did=BUYER, payer_did=None))
    assert venue == {f"fxref:{credit}": BUYER}


async def test_another_payer_gets_another_key(booth):
    order_id = oid()
    mine = await booth.press(order_id)
    theirs = await booth.press(order_id, sender=MALLORY)
    assert mine.transfer_id != theirs.transfer_id
    assert booth.events == ["FxSwapSettled", "FxSwapSettled"]


@pytest.mark.parametrize("message", ["rent", "agdep:not-an-id", "for agdep:11111111-1111-1111-1111-111111111111 thanks"])
async def test_a_send_that_does_not_name_one_order_runs_under_a_new_id(booth, message):
    first, second = await booth.press(message=message), await booth.press(message=message)
    assert first.transfer_id != second.transfer_id and len(booth.ledger.posted) == 6  # lock, credit, fee twice


async def test_with_the_switch_off_an_order_send_runs_under_a_new_id(booth, monkeypatch):
    monkeypatch.delenv("AGORA_PASSPORT_FUNDING_MODE")
    order_id = oid()
    first, second = await booth.press(order_id), await booth.press(order_id)
    assert first.transfer_id != second.transfer_id != ep.order_swap_id(order_id, BUYER)


@pytest.mark.parametrize("amount", ["2.0", "5.0"])
async def test_a_second_press_moves_nothing_and_puts_no_second_event(booth, amount):
    order_id = oid()
    await booth.press(order_id)
    posted = list(booth.ledger.posted)
    with pytest.raises(HTTPException) as e:
        await booth.press(order_id, amount=amount)
    assert e.value.status_code == 409 and "already paid" in e.value.detail and ti.NO_FUNDS_MOVED in e.value.detail
    assert booth.ledger.posted == posted and booth.events == ["FxSwapSettled"]


async def test_a_ledger_that_cannot_be_read_moves_nothing(booth):
    booth.ledger.unreadable = True
    with pytest.raises(HTTPException) as e:
        await booth.press(oid())
    assert e.value.status_code == 503 and ti.NO_FUNDS_MOVED in e.value.detail and booth.ledger.posted == []


async def test_a_send_that_only_failed_before_may_run(booth):
    order_id = oid()
    key = leg_key(ep.order_swap_id(order_id, BUYER), "leg1-lock")
    booth.ledger.executions[key] = [{"transaction_id": "old", "status": "failed", "from_did": BUYER, "to_did": "@fx_reserve",
                                     "amount": "2.0"}]
    assert (await booth.press(order_id)).status == "completed"


async def test_two_presses_at_once_one_moves_and_the_other_is_told(world, booth):  # (world first: it clears the switch booth sets)
    order_id = oid()
    booth.ledger.hold = asyncio.Event()
    async with world.maker() as first_db, world.maker() as second_db:
        first = asyncio.ensure_future(booth.press(order_id, db=first_db))
        await asyncio.wait_for(booth.ledger.locking.wait(), 15)  # the first holds the order's lock and waits for its source lock
        with pytest.raises(HTTPException) as e:
            await booth.press(order_id, db=second_db)
        assert e.value.status_code == 409 and "right now" in e.value.detail and booth.ledger.posted == []
        booth.ledger.hold.set()
        assert (await first).status == "completed"
        with pytest.raises(HTTPException) as again:
            await booth.press(order_id, db=second_db)
        assert "already paid" in again.value.detail
    assert [leg for leg, _ in booth.ledger.posted] == ["fx_swap_lock", "fx_swap_credit", "fx_swap_fee"]
    assert booth.events == ["FxSwapSettled"]


async def one_row_per_route(world_):
    """Migration 0085's unique index, which the recorder's ON CONFLICT needs and the model's create_all leaves out."""
    async with world_.maker() as db:
        await db.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ux_fx_route_dead_letters_route_id ON fx_route_dead_letters (route_id)"))
        await db.commit()


async def held_rows(world_, swap_id):
    async with world_.maker() as db:
        return (await db.execute(text("SELECT amount FROM fx_route_dead_letters WHERE route_id = :r"), {"r": swap_id})).all()


async def test_a_held_row_under_the_orders_id_stops_every_later_send(world, booth, monkeypatch):
    """A source lock with no answer is held under the swap's id. A later send under the same id would give the closer of that row a
    second swap's legs to read, and it would give back the first send's amount for the second send's lock."""
    monkeypatch.setattr(ti, "_record_fx_dead_letter", booth.real_dead_letter)
    await one_row_per_route(world)
    order_id = oid()
    booth.ledger.lose_lock = True
    async with world.maker() as db:
        with pytest.raises(HTTPException) as e:
            await booth.press(order_id, db=db)
    assert e.value.status_code == 502 and booth.ledger.posted == []
    assert [r.amount for r in await held_rows(world, ep.order_swap_id(order_id, BUYER))] == [Decimal("2")]
    booth.ledger.lose_lock = False
    async with world.maker() as db:
        with pytest.raises(HTTPException) as again:
            await booth.press(order_id, amount="0.01", db=db)
    assert again.value.status_code == 409 and ti.NO_FUNDS_MOVED in again.value.detail and booth.ledger.posted == []


async def test_the_held_row_is_written_before_the_orders_lock_is_let_go(world, booth, monkeypatch):
    order_id, seen = oid(), []
    await one_row_per_route(world)

    async def probing(db, **kw):
        booth.ledger.lose_lock = False
        async with world.maker() as other:
            try:
                await booth.press(order_id, amount="0.01", db=other)
                seen.append("ran")
            except HTTPException as e:
                seen.append(e.detail)
        await booth.real_dead_letter(db, **kw)
    monkeypatch.setattr(ti, "_record_fx_dead_letter", probing)
    booth.ledger.lose_lock = True
    async with world.maker() as db:
        with pytest.raises(HTTPException):
            await booth.press(order_id, db=db)
    assert len(seen) == 1 and "right now" in seen[0] and booth.ledger.posted == []


async def test_the_orders_lock_outlives_the_databases_idle_timeout(world, booth):
    """The lock's session sits idle in its transaction for the whole leg. The first send runs here on a database that ends such a
    session after 0.7 s; a second send 2 s in must still be refused."""
    engine = create_async_engine(os.environ["ORGS_TEST_DB"], connect_args={"server_settings": {"idle_in_transaction_session_timeout": "700"}})
    order_id = oid()
    booth.ledger.hold = asyncio.Event()
    first_db = async_sessionmaker(engine, expire_on_commit=False)()
    try:
        first = asyncio.ensure_future(booth.press(order_id, db=first_db))
        await asyncio.wait_for(booth.ledger.locking.wait(), 15)
        await asyncio.sleep(2.0)   # well past the timeout
        async with world.maker() as second_db:
            with pytest.raises(HTTPException) as e:
                await asyncio.wait_for(booth.press(order_id, db=second_db), 10)
        assert "right now" in e.value.detail
        booth.ledger.hold.set()
        assert (await first).status == "completed"
    finally:
        booth.ledger.hold.set()
        try:
            await first_db.close()
        except Exception:  # noqa: BLE001  the request's own session is under the same short timeout and may have been ended by it
            pass
        await engine.dispose()


async def test_a_credit_refused_as_another_move_is_held_not_refunded(booth):
    """422: the credit's key already holds a move. Whatever that is, giving the lock back could pay the buyer for units the venue has."""
    booth.ledger.credit_status = 422
    with pytest.raises(HTTPException) as e:
        await booth.press(oid())
    assert e.value.status_code == 502 and [leg for leg, _ in booth.ledger.posted] == ["fx_swap_lock"]
    assert [h["swap_stage"] for h in booth.held] == ["credit"] and booth.events == []


async def test_a_send_that_names_no_order_is_still_refunded_on_that_refusal(booth):
    booth.ledger.credit_status = 422
    with pytest.raises(HTTPException) as e:
        await booth.press(message="rent")
    assert e.value.status_code == 409 and [leg for leg, _ in booth.ledger.posted] == ["fx_swap_lock", "fx_swap_refund"]
