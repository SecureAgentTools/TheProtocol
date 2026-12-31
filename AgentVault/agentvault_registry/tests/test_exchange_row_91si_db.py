"""91-SI: an exchange that is cut in the middle ends by itself, on a real Postgres.

The exchange is the real one (POST /cross-registry-transfer to a network with another unit, under a kept key, as the route runs it), its row
is in the real list (services/open_transfers, rail "fx"), and the job that ends a cut one is the real one, as is the FX keeper that refunds.
The two ledgers are one script of moves by idempotency key (as a TEG keeps them: one execution per key); a "cut" is a process that ends
there, so nothing after it runs.

Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://..., its name starting with test_).
"""
from __future__ import annotations

import asyncio
import inspect
import os
import types
import uuid
from decimal import Decimal

import pytest

if not os.environ.get("FIRMS_TEST_DB"):
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from datetime import datetime, timezone  # noqa: E402

import httpx  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402

from agentvault_registry import event_emitter  # noqa: E402
from agentvault_registry.background_tasks import fx_router_keeper, open_transfer_sweeper as sweeper  # noqa: E402
from agentvault_registry.event_emitter import EventEmitter  # noqa: E402
from agentvault_registry.routers import teg_integration as ti  # noqa: E402
from agentvault_registry.services import fx_held_close, open_transfers, spend_taken, transfer_records  # noqa: E402
from agentvault_registry.services import payout_outcome as po  # noqa: E402
from tests._doubles import keeper_sessions  # noqa: E402
from tests.test_open_transfers_90hs_db import (FREE, HELD, AMOUNT, RECEIVER, SENDER, counted, old_enough, press, rig, rows,  # noqa: E402,F401
                                               world)
from tests.peer_address_stub import address_is_shown  # noqa: E402

YOUNG = 301
LOCAL = "http://teg-layer:8080"
DEST = "https://teg-sbx-b.example:8443"


class Cut(BaseException):
    """The process ends here: no handler of the request runs after it (a killed container)."""


class Ledger:
    """Both ledgers: the moves by key (one execution per key), and what each step does: "ok" (default), "refuse", "lost" (moved, the
    answer lost), "silent" (no answer, nothing moved), "cut_before", "cut_after"."""

    def __init__(self):
        self.moves, self.does, self.asked, self.seen_rows = {}, {}, [], []

    async def move(self, base, admin_key, *, from_did, to_did, amount, reason, idem_key, **kw):
        self.asked.append((reason, idem_key))
        does = self.does.get(reason, "ok")
        if does == "cut_before":
            raise Cut()
        if idem_key not in self.moves:
            if does == "refuse":
                return httpx.Response(400, json={"detail": "insufficient funds"})
            if does == "silent":
                raise httpx.ReadTimeout("no answer")
            self.moves[idem_key] = (base, from_did, to_did, Decimal(str(amount)), reason)
        if does == "cut_after":
            raise Cut()
        if does == "lost":
            raise httpx.ReadTimeout("no answer")
        return httpx.Response(200, json={"transaction_id": f"tx-{reason}"})

    def net(self, did):
        """What one account gained over all moves."""
        return sum((a if to == did else -a if frm == did else Decimal(0)) for _b, frm, to, a, _r in self.moves.values())

    def reasons(self):
        return sorted(m[4] for m in self.moves.values())


class Emitter:
    """The store's emitter: one event per idempotency key, `takes` False when the store neither takes nor queues."""

    def __init__(self):
        self.received, self.takes = [], True

    def _record(self, method, args, kwargs):
        bound = inspect.signature(method).bind(self, *args, **kwargs)
        bound.apply_defaults()
        self.received.append({k: v for k, v in bound.arguments.items() if k != "self"})

    def emit_background(self, *args, **kwargs):
        self._record(EventEmitter.emit_background, args, kwargs)

    async def emit(self, *args, **kwargs):
        if not self.takes:
            return False
        self._record(EventEmitter.emit, args, kwargs)
        return True

    def keys(self, event_type):
        return [e["idempotency_key"] for e in self.received if e["event_type"] == event_type]


@pytest.fixture()
async def fx(rig, monkeypatch):
    """The rig of the two-phase sends, with a receiver on a network of another unit and both ledgers as one script."""
    async with rig.maker() as db:      # one letter per swap: migration 0085's index, which the models do not carry
        await db.execute(text("CREATE UNIQUE INDEX ux_fx_route_dead_letters_route_id ON fx_route_dead_letters (route_id)"))
        await db.commit()
    ledger, emitter = Ledger(), Emitter()
    rig.ledger, rig.emitter, rig.unreadable = ledger, emitter, set()
    keeper_sessions(monkeypatch, rig.maker)
    monkeypatch.setattr(event_emitter, "get_event_emitter", lambda: emitter)

    async def _ccy(db, target_peer=None):
        return "SBXB"

    async def _price(db, *, amount_in, **k):
        return ti.FxPrice("fixed", Decimal("2"), Decimal("0.5"), amount_in * 2 - Decimal("0.5"), Decimal("0"), "none", None)

    async def _dest(teg_id, reg_id, **kw):
        return DEST

    async def _leg(base, key, keyed=True):
        if base in rig.unreadable:
            return {"answer": "unreadable", "why": "the TEG answered 502"}
        move = ledger.moves.get(key)
        if move is None or move[0] != base:
            return {"answer": "not_run", "executions": []}
        return {"answer": "moved", "executions": [{"transaction_id": f"tx-{move[4]}", "status": "completed"}]}

    async def _store(key, around):
        return {"answer": "recorded" if key in ledger.moves else "none", "events": []}

    monkeypatch.setattr(ti, "_resolve_peer_currency", _ccy)
    monkeypatch.setattr(ti, "_fx_enabled", lambda: True)
    monkeypatch.setattr(ti, "_fx_price", _price)
    monkeypatch.setattr(ti, "_fx_teg_move", ledger.move)
    monkeypatch.setattr(ti, "_resolve_dest_teg_mtls_base", _dest)
    address_is_shown(monkeypatch, ti)
    monkeypatch.setattr(fx_held_close, "read_teg_leg", _leg)
    monkeypatch.setattr(fx_held_close, "read_store_leg", _store)
    monkeypatch.setenv("TEG_API_BASE_URL", LOCAL)
    return rig


async def one(fx, sql, **params):
    async with fx.maker() as db:
        return (await db.execute(text(sql), params)).mappings().all()


async def letters(fx):
    return await one(fx, "SELECT route_id, phase, status, amount, currency, origin_did, closed_by, close_evidence FROM "
                         "fx_route_dead_letters")


async def cut(fx, reason="fx_swap_lock", how="cut_after", key="key-1"):
    """One press that ends at a step, and the beat of its claim gone with the process."""
    fx.ledger.does[reason] = how
    with pytest.raises(Cut):
        await press(fx, key=key)
    fx.ledger.does.clear()
    for k in [k for k in fx.redis.data if k.endswith(":beat")]:
        fx.redis.data.pop(k)


async def job(fx):
    """The round that comes once the exchange is old enough: its row and, with it, the kept claim of its key. What an earlier round
    read was read half a minute before."""
    await old_enough(fx, YOUNG)
    async with fx.maker() as db:
        await db.execute(text("UPDATE open_transfers SET asked_at = asked_at - make_interval(secs => 30)"))
        await db.execute(text("UPDATE idempotency_kept SET created_at = now() - make_interval(secs => :s) WHERE state = 'claimed'"),
                         {"s": YOUNG})
        await db.commit()
    await sweeper.sweep_once()


async def twice(fx):
    """Two rounds that read the same: what gives units back, or calls them not moved, needs both."""
    await job(fx)
    await job(fx)


async def keeper(fx):
    async with fx.maker() as db:
        return await fx_router_keeper.FxRouterKeeper()._refund_held_swaps(db, 3)


# ── the request ends its own row ──────────────────────────────────────────────────────────────────────────────────────

async def test_the_row_stands_before_the_first_leg_and_goes_after_the_record(fx):
    at_the_lock = []
    real = fx.ledger.move

    async def _move(base, key, **kw):
        if kw["reason"] == "fx_swap_lock":
            at_the_lock.extend(await rows(fx))
        return await real(base, key, **kw)
    fx.ledger.move = _move
    ti._fx_teg_move = _move
    out = await press(fx)
    assert out.status == "completed" and out.credited_amount == "2.5"
    [row] = at_the_lock
    assert (row.rail, row.payer_did, row.amount, row.transfer_id) == ("fx", SENDER, AMOUNT, out.transfer_id)
    assert row.send["net"] == "2.5" and row.send["dest_currency"] == "SBXB" and row.send["target_teg_id"] == "teg-sbx-b"
    assert row.key_slot, "the caller's key is on the row"
    assert await rows(fx) == []
    assert fx.emitter.keys("FxSwapSettled") == [f"FxSwapSettled:{out.transfer_id}"]
    assert await counted(fx) == HELD
    assert (await press(fx))["transfer_id"] == out.transfer_id, "the key answers with the same exchange"


@pytest.mark.parametrize("reason", ["fx_swap_lock", "fx_swap_credit"])
async def test_a_refusal_ends_the_row_and_gives_back_what_was_counted(fx, reason):
    fx.ledger.does[reason] = "refuse"
    with pytest.raises(HTTPException) as e:
        await press(fx)
    assert "(no funds moved)" in str(e.value.detail)
    assert await rows(fx) == [] and await letters(fx) == []
    assert await counted(fx) == FREE
    assert fx.ledger.net(SENDER) == 0


@pytest.mark.parametrize("reason", ["fx_swap_lock", "fx_swap_credit"])
async def test_an_unknown_leg_leaves_the_letter_and_takes_the_row_with_it(fx, reason):
    fx.ledger.does[reason] = "silent"
    with pytest.raises(HTTPException) as e:
        await press(fx)
    assert e.value.status_code == 502
    assert [(x["phase"], x["currency"]) for x in await letters(fx)] == [("swap_unknown", ti._local_frame_currency())]
    assert await rows(fx) == [], "the letter owns the exchange now"
    assert await counted(fx) == HELD, "an outcome that is not known stays counted"


async def test_a_letter_that_cannot_be_written_leaves_the_row_for_the_job(fx):
    async with fx.maker() as db:
        await db.execute(text("ALTER TABLE fx_route_dead_letters RENAME TO away"))
        await db.commit()
    fx.ledger.does["fx_swap_credit"] = "silent"
    with pytest.raises(HTTPException):
        await press(fx)
    fx.ledger.does.clear()
    [row] = await rows(fx)
    async with fx.maker() as db:
        await db.execute(text("ALTER TABLE away RENAME TO fx_route_dead_letters"))
        await db.commit()
    await twice(fx)
    assert [(x["route_id"], x["phase"]) for x in await letters(fx)] == [(row.transfer_id, "swap_refundable")]
    assert await rows(fx) == []


async def test_a_row_that_cannot_be_written_starts_nothing(fx, monkeypatch):
    async def _broken(**kw):
        raise RuntimeError("the list cannot be written")
    monkeypatch.setattr(open_transfers, "write", _broken)
    with pytest.raises(HTTPException) as e:
        await press(fx)
    assert e.value.status_code == 503 and "(no funds moved)" in e.value.detail
    assert fx.ledger.asked == [] and await counted(fx) == FREE


# ── a process that ends in the middle ─────────────────────────────────────────────────────────────────────────────────

async def test_cut_before_the_lock_nothing_was_sent(fx):
    await cut(fx, how="cut_before")
    [row] = await rows(fx)
    assert await counted(fx) == HELD
    with pytest.raises(HTTPException) as e:
        await press(fx)
    assert e.value.status_code == 409, "until the job ends it, the key says that the outcome is not known"
    await job(fx)
    assert [(x.transfer_id, x.said) for x in await rows(fx)] == [(row.transfer_id, "nothing_owed")], "one read ends nothing"
    assert await counted(fx) == HELD and fx.told == []
    await job(fx)
    assert await rows(fx) == [] and await letters(fx) == []
    assert await counted(fx) == FREE and fx.ledger.moves == {}
    assert [(kind, title) for kind, _dids, title in fx.told] == [("money.send_not_sent", "Nothing was sent")]
    assert (await press(fx)).status == "completed", "the key is free again"


async def test_cut_between_the_lock_and_the_credit_the_keeper_returns_the_units(fx):
    await cut(fx, "fx_swap_lock", "cut_after")
    assert fx.ledger.net(SENDER) == -Decimal(AMOUNT)
    [row] = await rows(fx)
    await job(fx)
    assert [x.said for x in await rows(fx)] == ["refundable"] and await letters(fx) == [], "one read gives nothing back"
    assert await counted(fx) == HELD
    await job(fx)
    [letter] = await letters(fx)
    assert (letter["route_id"], letter["phase"], letter["status"], letter["closed_by"]) == (
        row.transfer_id, "swap_refundable", "pending", "system:fx_open")
    assert letter["origin_did"] == SENDER and letter["close_evidence"]["legs"]["lock"]["teg"]["answer"] == "moved"
    assert await rows(fx) == [] and await counted(fx) == FREE
    assert fx.told == [], "the payer hears of it when the units are back"
    await keeper(fx)
    await keeper(fx)
    await job(fx)
    assert fx.ledger.net(SENDER) == 0 and fx.ledger.reasons() == ["fx_swap_lock", "fx_swap_refund"]
    assert [(kind, title) for kind, _dids, title in fx.told] == [("money.send_not_sent", "Your send did not arrive")]
    assert [(x["status"], x["phase"]) for x in await letters(fx)] == [("refunded", "swap_refundable")]
    assert (await press(fx)).status == "completed", "the key is free again"


async def test_cut_between_the_credit_and_the_record_the_exchange_is_recorded(fx):
    await cut(fx, "fx_swap_credit", "cut_after")
    [row] = await rows(fx)
    assert fx.emitter.keys("FxSwapSettled") == []
    await job(fx)
    await job(fx)
    assert fx.emitter.keys("FxSwapSettled") == [f"FxSwapSettled:{row.transfer_id}"]
    record = next(e["data"] for e in fx.emitter.received if e["event_type"] == "FxSwapSettled")
    assert (record["amount_in"], record["amount_out"], record["fee"], record["dest_currency"]) == (AMOUNT, "2.5", "0.5", "SBXB")
    assert await rows(fx) == [] and await letters(fx) == []
    assert await counted(fx) == HELD
    assert [(kind, title) for kind, _dids, title in fx.told] == [("money.send_arrived", "Your send arrived")]
    out = await press(fx)
    assert (out["status"], out["transfer_id"], out["credited_amount"], out["transaction_hash"]) == (
        "completed", row.transfer_id, "2.5", "tx-fx_swap_lock")
    assert fx.ledger.reasons() == ["fx_swap_credit", "fx_swap_lock"], "nothing moved twice"


async def test_cut_after_the_refund_of_a_refused_credit_nothing_is_owed(fx):
    fx.ledger.does["fx_swap_credit"] = "refuse"
    await cut(fx, "fx_swap_refund", "cut_after")
    assert len(await rows(fx)) == 1
    await twice(fx)
    assert await rows(fx) == [] and await letters(fx) == []
    assert await counted(fx) == FREE and fx.ledger.net(SENDER) == 0


async def test_the_job_leaves_a_young_exchange_alone(fx):
    await cut(fx, "fx_swap_lock", "cut_after")
    await old_enough(fx, 200)          # older than a two-phase send's two minutes, younger than an exchange's five
    await sweeper.sweep_once()
    assert len(await rows(fx)) == 1 and await letters(fx) == []


async def test_a_leg_that_cannot_be_read_waits_and_the_round_goes_on(fx):
    await cut(fx, "fx_swap_lock", "cut_after")
    fx.unreadable.add(DEST)
    await cut(fx, "fx_swap_lock", "cut_before", key="key-2")
    await twice(fx)
    [row] = await rows(fx)
    assert row.said == "unknown", "the one whose lock moved waits for the other ledger"
    assert await counted(fx) == (Decimal(AMOUNT), 1, 1, 1), "the other one, which never locked, gave back"
    fx.unreadable.clear()
    await twice(fx)
    assert await rows(fx) == [] and [x["phase"] for x in await letters(fx)] == ["swap_refundable"]


async def test_the_record_the_store_did_not_take_is_written_by_the_job_and_nobody_is_told(fx):
    fx.emitter.takes = False
    out = await press(fx)
    assert out.status == "completed"
    [row] = await rows(fx)
    assert row.said == "answered"
    fx.emitter.takes = True
    await job(fx)
    assert fx.emitter.keys("FxSwapSettled") == [f"FxSwapSettled:{out.transfer_id}"] and await rows(fx) == []
    assert fx.told == [] and await counted(fx) == HELD


# ── a late attempt: the ledger commits after its caller gave up ──────────────────────────────────────────────────────

async def test_the_credit_that_lands_between_two_rounds_ends_it_as_sent(fx):
    await cut(fx, "fx_swap_lock", "cut_after")
    [row] = await rows(fx)
    await job(fx)
    credit = ti.swap_leg_keys(row.transfer_id)["credit"]
    fx.ledger.moves[credit] = (DEST, "@fx_reserve", row.receiver_did, Decimal("2.5"), "fx_swap_credit")
    await job(fx)
    await job(fx)
    assert await rows(fx) == [] and await letters(fx) == [] and await counted(fx) == HELD
    assert fx.emitter.keys("FxSwapSettled") == [f"FxSwapSettled:{row.transfer_id}"]
    assert [title for _kind, _dids, title in fx.told] == ["Your send arrived"]
    await keeper(fx)
    assert "fx_swap_refund" not in fx.ledger.reasons()


async def test_the_lock_that_lands_between_two_rounds_is_read_twice_before_it_is_returned(fx):
    await cut(fx, how="cut_before")
    [row] = await rows(fx)
    await job(fx)
    lock = ti.swap_leg_keys(row.transfer_id)["lock"]
    fx.ledger.moves[lock] = (LOCAL, SENDER, "@fx_reserve", Decimal(AMOUNT), "fx_swap_lock")
    await job(fx)
    assert [x.said for x in await rows(fx)] == ["refundable"] and await letters(fx) == []
    await job(fx)
    assert await rows(fx) == [] and [x["phase"] for x in await letters(fx)] == ["swap_refundable"]
    await keeper(fx)
    assert fx.ledger.net(SENDER) == 0


async def test_whoever_paid_for_the_payer_is_the_one_told(fx):
    """An agent that pays from its organization's account: the letter's payer is that account, the word goes to the agent."""
    agent = "did:theprotocol:sbx-a.example:clerk-91si"
    await cut(fx, "fx_swap_lock", "cut_after")
    async with fx.maker() as db:
        await db.execute(text("UPDATE open_transfers SET actor_did = :a"), {"a": agent})
        await db.commit()
    await twice(fx)
    [letter] = await letters(fx)
    assert letter["origin_did"] == SENDER and letter["close_evidence"]["tell"] == agent
    await keeper(fx)
    assert [(dids, title) for _kind, dids, title in fx.told] == [([agent], "Your send did not arrive")]


# ── what else must hold ──────────────────────────────────────────────────────────────────────────────────────────────

async def test_a_second_send_of_the_same_order_takes_the_cut_rows_place(rig):
    """Only a passport order's send comes under a standing row's id, after the ledger showed no lock under it."""
    swap_id = str(uuid.uuid4())
    async with rig.maker() as db:
        first = await ti.enforce_agent_spend(db, SENDER, "1.5")
        second = await ti.enforce_agent_spend(db, SENDER, "1.5")
        await db.commit()
    send = {"transfer_id": swap_id, "expires_at": open_transfers.NEVER_ENDS}
    for n, taken in enumerate((first, second), 1):
        await open_transfers.write(send=dict(send), payer_did=SENDER, actor_did=SENDER, receiver_did="did:x:r", amount="1.5", message="m",
                                   taken=taken, key={"key_scope": "s", "key_slot": f"slot-{n}", "key_cache": f"cache-{n}",
                                                     "key_hash": "h"}, rail=open_transfers.RAIL_EXCHANGE)
    [row] = await rows(rig)
    assert row.key_slot == "slot-2"
    assert await counted(rig) == (Decimal("1.5"), 1, 1, 1), "one order, counted once"


async def test_the_sweep_of_the_version_before_leaves_the_new_rail_standing(fx):
    """V0690 asks every row that is not "local" for a two-phase send; its rule says "nothing moved" only after the row's end time."""
    await cut(fx, "fx_swap_lock", "cut_after")
    [row] = await rows(fx)
    assert row.ends_at.year == 9999
    for said in ({"transfer_id": row.transfer_id, "outcome": "no_record"}, {"transfer_id": row.transfer_id, "outcome": "nothing"}):
        assert ti.record_outcome(said, row.ends_at.isoformat()) == "not_known"


async def test_an_exchange_is_not_given_back_by_hand(fx):
    await cut(fx, "fx_swap_lock", "cut_after")
    [row] = await rows(fx)
    async with fx.maker() as db:
        with pytest.raises(HTTPException) as e:
            await ti.open_transfer_return.__wrapped__(None, row.transfer_id, ti.OpenTransferReturnIn(reason="by hand"), db,
                                                      types.SimpleNamespace(id=1))
    assert e.value.status_code == 409 and "exchange" in e.value.detail


async def test_a_partner_network_that_cannot_be_read_decides_only_what_the_lock_says(fx, monkeypatch):
    from agentvault_registry.services import cross_root_reservations

    async def _no_word(swap_id):
        return None
    monkeypatch.setattr(cross_root_reservations, "credit_of_swap", _no_word)
    at = __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
    swap = str(uuid.uuid4())
    keys = ti.swap_leg_keys(swap)

    async def outcome():
        legs = await fx_held_close.read_exchange(swap, at, dest_teg_id="t", dest_registry_id="r", dest_partner=True)
        return fx_held_close.decide("credit", legs)[0]
    assert await outcome() == "nothing_owed", "no lock: no credit was tried"
    fx.ledger.moves[keys["lock"]] = (LOCAL, SENDER, "@fx_reserve", Decimal("1"), "fx_swap_lock")
    assert await outcome() == "unknown", "locked: only the partner's ledger knows of the credit"
    fx.ledger.moves[keys["refund"]] = (LOCAL, "@fx_reserve", SENDER, Decimal("1"), "fx_swap_refund")
    assert await outcome() == "nothing_owed", "refunded: the partner had refused the credit"


async def test_one_leg_at_its_longest_is_shorter_than_the_jobs_wait(monkeypatch):
    """Added up from the leg's own timeouts, pauses and tries, every try a connection that times out. The job's wait starts anew right
    before the credit (the request looks at its row then), so the lock and the credit are each a leg of their own."""
    spent = []

    class Silent:
        async def post(self, url, *, json, headers, timeout):
            spent.append(timeout)          # a connection that times out: sent again twice
            raise httpx.ConnectTimeout("no connection")

    async def _pause(seconds):
        spent.append(seconds)
    monkeypatch.delenv("FX_LEG_RESOLVE_DELAYS", raising=False)
    monkeypatch.setattr(ti, "_get_teg_client", lambda: Silent())
    monkeypatch.setattr(ti.asyncio, "sleep", _pause)
    for key in ("", "k"):          # a partner root's ledger, and this network's own
        del spent[:]
        said, _r, _why = await ti._fx_move_until_known(DEST, key, from_did="a", to_did="b", amount="1", reason="x", idem_key="k")
        assert said == "refused" and len([x for x in spent if x >= 10]) == 12, (said, spent)
        assert sum(spent) < min(fx_held_close.YOUNG_SECONDS, sweeper.OLD_EXCHANGE_S), sum(spent)


# ── 91-SI: what else decides before the job gives anything back ──────────────────────────────────────────────────────

def _around(fx, monkeypatch, before=None, after=None):
    """The ledger's move with something happening before or after the leg of this reason."""
    real = fx.ledger.move

    async def _move(base, key, **kw):
        if before and kw["reason"] == before[0]:
            await before[1]()
        out = await real(base, key, **kw)
        if after and kw["reason"] == after[0]:
            await after[1]()
        return out
    monkeypatch.setattr(ti, "_fx_teg_move", _move)


async def _do(fx, sql, **params):
    async with fx.maker() as db:
        await db.execute(text(sql), params)
        await db.commit()


@pytest.mark.parametrize("how", ["gone", "unwritable"])
async def test_no_credit_leaves_once_the_row_is_gone(fx, monkeypatch, how):
    async def _end():
        if how == "gone":          # the job has ended it
            await _do(fx, "DELETE FROM open_transfers")
        else:
            async def _broken(transfer_id):
                raise RuntimeError("the list cannot be written")
            monkeypatch.setattr(open_transfers, "touch", _broken)
    _around(fx, monkeypatch, after=("fx_swap_lock", _end))
    with pytest.raises(HTTPException) as e:
        await press(fx)
    assert e.value.status_code == 502 and ti.OUTCOME_UNKNOWN in str(e.value.detail)
    assert fx.ledger.reasons() == ["fx_swap_lock"], "nothing was sent to the other side"


async def test_the_row_is_young_again_right_before_the_credit(fx, monkeypatch):
    seen = []

    async def _age():
        await _do(fx, "UPDATE open_transfers SET sent_at = now() - interval '900 seconds', said = 'unknown', asked_at = now()")

    async def _look():
        seen.extend(await rows(fx))
    _around(fx, monkeypatch, before=("fx_swap_credit", _look), after=("fx_swap_lock", _age))
    assert (await press(fx)).status == "completed"
    [row] = seen
    assert (datetime.now(timezone.utc) - row.sent_at).total_seconds() < 60 and row.said is None and row.asked_at is None


@pytest.mark.parametrize("how,word", [("cut_after", "refundable"), ("cut_before", "nothing_owed")])
async def test_two_rounds_within_a_moment_give_nothing_back(fx, how, word):
    await cut(fx, "fx_swap_lock", how)
    await job(fx)
    [first] = await rows(fx)
    await old_enough(fx, YOUNG)
    await sweeper.sweep_once()
    [row] = await rows(fx)
    assert (row.said, row.asked_at) == (word, first.asked_at), "the first read keeps its time"
    assert await letters(fx) == [] and await counted(fx) == HELD and fx.told == []


async def test_a_row_made_young_after_the_round_chose_it_is_left(fx):
    await cut(fx, "fx_swap_lock", "cut_after")
    [row] = await rows(fx)
    await old_enough(fx, YOUNG)
    assert await open_transfers.touch(row.transfer_id)
    await sweeper._one(row.transfer_id)
    await sweeper._one(row.transfer_id)
    assert [x.said for x in await rows(fx)] == [None] and await letters(fx) == []


@pytest.mark.parametrize("later", ["unreadable", "gone"])
async def test_no_later_read_takes_back_that_the_caller_had_the_answer(fx, later):
    fx.emitter.takes = False
    out = await press(fx)
    moves = dict(fx.ledger.moves)
    if later == "unreadable":
        fx.unreadable.add(DEST)
    else:
        fx.ledger.moves.clear()          # a ledger that no longer shows its legs
    await twice(fx)
    await twice(fx)
    [row] = await rows(fx)
    assert row.said == "answered" and await letters(fx) == [] and await counted(fx) == HELD
    fx.unreadable.clear()
    fx.ledger.moves.update(moves)
    fx.emitter.takes = True
    await job(fx)
    assert fx.emitter.keys("FxSwapSettled") == [f"FxSwapSettled:{out.transfer_id}"] and await rows(fx) == [] and fx.told == []


async def test_the_exchange_of_a_route_is_not_ended_as_arrived(fx):
    await cut(fx, "fx_swap_credit", "cut_after")
    await _do(fx, """UPDATE open_transfers SET message = 'fxroute:r-91si:fxcore', send = jsonb_set(send, '{route}', '"r-91si"')""")
    await twice(fx)
    await twice(fx)
    [row] = await rows(fx)
    assert row.said == "route_waits" and fx.emitter.keys("FxSwapSettled") == [] and fx.told == []
    assert await counted(fx) == HELD


async def test_the_row_and_the_letter_keep_the_names_the_credit_was_sent_to(fx, monkeypatch):
    monkeypatch.setattr(ti, "_fx_peer_teg_ids", lambda currency, teg_id, registry_id: ("teg-reserve", "registry-reserve"))
    asked = []

    async def _dest(teg_id, reg_id, **kw):
        asked.append((teg_id, reg_id))
        return DEST
    monkeypatch.setattr(ti, "_resolve_dest_teg_mtls_base", _dest)
    await cut(fx, "fx_swap_lock", "cut_after")
    [row] = await rows(fx)
    assert (row.send["peer_teg_id"], row.send["peer_registry_id"], row.send["target_teg_id"]) == ("teg-reserve", "registry-reserve",
                                                                                                   "teg-sbx-b")
    del asked[:]
    await twice(fx)
    assert set(asked) == {("teg-reserve", "registry-reserve")}, "the job reads where the credit would have gone"
    [letter] = await one(fx, "SELECT dest_teg_id, dest_registry_id FROM fx_route_dead_letters")
    assert (letter["dest_teg_id"], letter["dest_registry_id"]) == ("teg-reserve", "registry-reserve")
    fx.ledger.does["fx_swap_credit"] = "silent"          # and the letter of a request whose credit got no answer
    with pytest.raises(HTTPException):
        await press(fx, key="key-2")
    held = await one(fx, "SELECT dest_teg_id, dest_registry_id FROM fx_route_dead_letters WHERE phase = 'swap_unknown'")
    assert [(x["dest_teg_id"], x["dest_registry_id"]) for x in held] == [("teg-reserve", "registry-reserve")]


@pytest.mark.parametrize("keyed", [True, False])
async def test_a_leg_is_asked_on_the_route_a_peer_may_use_and_the_key_stays_home(monkeypatch, keyed):
    posted = []

    class Ledger_:
        def __init__(self, status):
            self.status = status

        async def post(self, url, *, json, headers, timeout):
            posted.append((url, json, headers))
            return httpx.Response(self.status, json={"moved": False, "in_flight": False, "executions": []})
    monkeypatch.setenv("TEG_ADMIN_API_KEY", "shared")
    for status_code, answer in ((200, "not_run"), (403, "unreadable"), (404, "unreadable")):   # a ledger of the version before
        monkeypatch.setattr(ti, "_get_teg_client", lambda s=status_code: Ledger_(s))
        assert (await fx_held_close.read_teg_leg("https://b.example", "k-1", keyed=keyed))["answer"] == answer
    url, body, headers = posted[0]
    assert url == "https://b.example/api/v1/admin/fx/move/outcome" and body == {"idempotency_key": "k-1"}
    assert headers == ({"Authorization": "Bearer shared"} if keyed else {})


async def test_a_partner_roots_ledger_is_asked_about_the_credit_without_the_key(monkeypatch):
    from agentvault_registry.services import cross_root_reservations
    asked = []

    async def _none(swap_id):
        return None

    async def _checked(td):
        asked.append(("identity", td))
        return "https://partner.example:8443"

    async def _leg(base, key, *, keyed=True):
        asked.append((base, keyed))
        return {"answer": "moved", "executions": []} if base == "https://partner.example:8443" else {"answer": "not_run", "executions": []}

    async def _store(key, around):
        return {"answer": "none", "events": []}
    monkeypatch.setattr(cross_root_reservations, "credit_of_swap", _none)
    monkeypatch.setattr(ti, "_partner_teg_checked", _checked)
    monkeypatch.setattr(fx_held_close, "read_teg_leg", _leg)
    monkeypatch.setattr(fx_held_close, "read_store_leg", _store)
    monkeypatch.setattr(ti, "_did_issuer_td", lambda did: "partner.example" if did else "")
    legs = await fx_held_close.read_exchange(str(uuid.uuid4()), datetime.now(timezone.utc), dest_teg_id="t", dest_registry_id="r",
                                             dest_partner=True, receiver_did="did:theprotocol:partner.example:payee")
    assert legs["credit"]["teg"]["answer"] == "moved"
    assert ("identity", "partner.example") in asked and ("https://partner.example:8443", False) in asked


async def test_an_exchange_whose_text_only_names_a_route_is_an_ordinary_one(fx):
    await cut(fx, "fx_swap_credit", "cut_after")
    await _do(fx, "UPDATE open_transfers SET message = 'fxroute:r-91si:fxcore'")
    await twice(fx)
    assert await rows(fx) == [] and fx.emitter.keys("FxSwapSettled") != []


def _claims_0330(conn):
    import importlib.util
    import pathlib

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    path = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0330_fx_route_hop_claims.py"
    spec = importlib.util.spec_from_file_location("m0330_91si", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    with Operations.context(MigrationContext.configure(conn)):
        mod.upgrade()


@pytest.mark.parametrize("given,claim,route", [("claim", "route-91si", "route-91si"), ("route", None, "route-91si")])
async def test_the_row_says_which_claim_and_route_it_was_written_for(fx, monkeypatch, given, claim, route):
    async with fx.maker() as db:
        await (await db.connection()).run_sync(_claims_0330)
        await db.execute(text("INSERT INTO fx_route_hop_claims (route_id, presenter) VALUES ('route-91si', 'registry-op-a')"))
        await db.commit()
    real = ti._fx_cross_currency_swap

    async def _for_a_route(**kw):
        return await real(**{**kw, given: "route-91si"})
    monkeypatch.setattr(ti, "_fx_cross_currency_swap", _for_a_route)
    await cut(fx)
    [row] = await rows(fx)
    assert (row.send["claim"], row.send["route"]) == (claim, route)



# ── a held exchange is closed by the job (91-SI, point 3) ────────────────────

@pytest.fixture()
def held_read(monkeypatch):
    """Which letters the job has read, as a process that has just started."""
    asked = {}
    monkeypatch.setattr(sweeper, "_held_read", asked)
    return asked


async def held_by(fx, reason, how="silent", key="key-1"):
    """One press whose answer on one leg is never known: the exchange is held, its letter old enough for the job."""
    fx.ledger.does[reason] = how
    with pytest.raises(HTTPException) as e:
        await press(fx, key=key)
    assert e.value.status_code in (409, 502)
    fx.ledger.does.clear()
    await _do(fx, "UPDATE fx_route_dead_letters SET created_at = created_at - make_interval(secs => :s)", s=YOUNG)
    [letter] = await letters(fx)
    assert (letter["phase"], letter["status"]) == ("swap_unknown", "pending")
    return letter


def records(fx):
    return [e["data"] for e in fx.emitter.received if e["event_type"] == "FxSwapSettled"]


async def test_a_held_exchange_whose_credit_moved_is_closed_as_made_with_its_record(fx, held_read):
    letter = await held_by(fx, "fx_swap_credit", "lost")
    assert letter["close_evidence"]["terms"]["net"] == "2.5" and fx.emitter.keys("FxSwapSettled") == []
    await sweeper.sweep_once()
    [done] = await letters(fx)
    assert (done["status"], done["closed_by"]) == ("delivered", "system:fx_held")
    assert done["close_evidence"]["outcome"] == "made" and done["close_evidence"]["terms"] == letter["close_evidence"]["terms"]
    assert [(e["event_type"], e["idempotency_key"]) for e in fx.emitter.received] == [("FxSwapSettled", f"FxSwapSettled:{letter['route_id']}")]
    [record] = records(fx)
    assert (record["swap_id"], record["amount_in"], record["amount_out"], record["fee"], record["rate"], record["dest_currency"]) == (
        letter["route_id"], AMOUNT, "2.5", "0.5", "2", "SBXB")
    assert [(kind, title) for kind, _dids, title in fx.told] == [("money.send_arrived", "Your send arrived")]
    held_read.clear()
    await sweeper.sweep_once()
    assert len(records(fx)) == 1 and len(fx.told) == 1, "a closed letter is not read again"
    assert fx.ledger.reasons() == ["fx_swap_credit", "fx_swap_lock"], "nothing moved twice"


async def test_a_held_exchange_whose_lock_never_moved_is_closed_and_said(fx, held_read):
    await held_by(fx, "fx_swap_lock")
    await sweeper.sweep_once()
    [done] = await letters(fx)
    assert (done["status"], done["close_evidence"]["outcome"]) == ("closed", "nothing_owed")
    assert records(fx) == [] and [title for _kind, _dids, title in fx.told] == ["Nothing was sent"]


async def test_a_held_exchange_whose_credit_never_moved_goes_to_the_keeper(fx, held_read):
    await held_by(fx, "fx_swap_credit")
    await sweeper.sweep_once()
    [handed] = await letters(fx)
    assert handed["phase"] == "swap_refundable" and handed["close_evidence"]["tell"] == SENDER
    assert records(fx) == [] and fx.told == [], "the keeper says it, once the units are back"
    assert (await keeper(fx))["refunded"] == 1
    assert fx.ledger.net(SENDER) == 0
    assert [(kind, title) for kind, _dids, title in fx.told] == [("money.send_not_sent", "Your send did not arrive")]


async def test_the_job_leaves_a_young_letter_and_one_into_a_partner_roots_network(fx, held_read):
    await held_by(fx, "fx_swap_credit", "lost")
    await _do(fx, "UPDATE fx_route_dead_letters SET created_at = now()")
    await sweeper.sweep_once()
    assert [x["status"] for x in await letters(fx)] == ["pending"] and held_read == {}
    await _do(fx, "UPDATE fx_route_dead_letters SET created_at = now() - interval '1 hour', cross_root = '{\"treaty\": \"t\"}'")
    await sweeper.sweep_once()
    assert [x["status"] for x in await letters(fx)] == ["pending"] and held_read == {}


async def test_a_letter_that_stays_held_is_read_again_only_after_ten_minutes(fx, held_read, monkeypatch):
    await held_by(fx, "fx_swap_credit", "lost")
    reads, real = [], fx_held_close.close_held

    async def counting(db, row_id, **k):
        reads.append(row_id)
        return await real(db, row_id, **k)

    monkeypatch.setattr(fx_held_close, "close_held", counting)
    fx.unreadable.add(DEST)
    await sweeper.sweep_once()
    await sweeper.sweep_once()
    assert len(reads) == 1 and [x["status"] for x in await letters(fx)] == ["pending"]
    fx.unreadable.clear()
    held_read[reads[0]] = (held_read[reads[0]][0] - sweeper.HELD_AGAIN_S, held_read[reads[0]][1])
    await sweeper.sweep_once()
    assert len(reads) == 2 and [x["status"] for x in await letters(fx)] == ["delivered"]


async def test_a_record_the_store_does_not_take_leaves_the_letter_held(fx, held_read):
    await held_by(fx, "fx_swap_credit", "lost")
    fx.emitter.takes = False
    await sweeper.sweep_once()
    assert [x["status"] for x in await letters(fx)] == ["pending"] and fx.told == []
    fx.emitter.takes = True
    held_read.clear()
    await sweeper.sweep_once()
    assert [x["status"] for x in await letters(fx)] == ["delivered"] and len(records(fx)) == 1


async def test_a_letter_written_without_its_terms_is_closed_without_a_record_and_says_so(fx, held_read):
    await held_by(fx, "fx_swap_credit", "lost")
    await _do(fx, "UPDATE fx_route_dead_letters SET close_evidence = NULL")
    await sweeper.sweep_once()
    [done] = await letters(fx)
    assert done["status"] == "delivered" and done["close_evidence"]["record"].startswith("none")
    assert records(fx) == [] and fx.told == []


# ── 91-SR: the sender's side of a route ──────────────────────────────────────
GD = "registry-sbx-gd"
GDR = "did:theprotocol:sbx-gd.example:fx-router"


@pytest.fixture()
def route(fx, monkeypatch):
    """The exchange's rig as a reserve frame whose receiver sits on a leaf of another reserve frame (GD). `says` is what GD answers to a
    route, in order (the last one stays); `asked` what it was asked."""
    fx.says, fx.gd_asked, fx.streak = [None], [], []

    async def _delegate(url, body):
        fx.gd_asked.append(dict(body))
        return fx.says.pop(0) if len(fx.says) > 1 else fx.says[0]

    async def _peer(db, registry_id):
        return types.SimpleNamespace(trust_domain="sbx-gd.example", base_url="https://gd.example")

    async def _none(*a, **k):
        return None

    async def _no_streak(reg):
        return 0

    async def _streak(reg, *, failed):
        fx.streak.append(failed)
        return int(failed)

    gd = {"registry_id": GD, "router_did": GDR, "teg_id": "teg-sbx-gd", "url": "https://gd.example", "currency": "SBXB"}
    monkeypatch.setattr(ti, "_fx_route_enabled", lambda: True)
    monkeypatch.setattr(ti, "_fx_route_local_router_did", lambda: "did:theprotocol:sbx-a.example:fx-router")
    monkeypatch.setattr(ti, "_fx_route_gateway_for_currency", lambda ccy: gd)
    monkeypatch.setattr(ti, "_fx_route_find_active_peer", _peer)
    monkeypatch.setattr(ti, "_partner_gateway_why", lambda reg, peer: None)
    monkeypatch.setattr(ti, "_fx_route_gd_ledger_refusal", _none)
    monkeypatch.setattr(ti, "_fx_route_gd_address", lambda g, peer: "https://gd.example")
    monkeypatch.setattr(ti, "_fx_egress_breaker_state", _no_streak)
    monkeypatch.setattr(ti, "_fx_egress_breaker_record", _streak)
    monkeypatch.setattr(ti, "_fx_route_delegate", _delegate)
    return fx


SETTLED = {"status": "settled", "credited_amount": "2.5", "dest_currency": "SBXB", "dest_teg": "teg-leaf",
           "hops": [{"role": "egress"}]}
REFUSED = {"status": "error", "http_status": 409, "detail": "no such receiver here", "open": False}


def evs(fx, event_type):
    return [e for e in fx.emitter.received if e["event_type"] == event_type]


async def route_job(fx):
    """A round that comes once the row is old enough and has not been asked for a while."""
    async with fx.maker() as db:
        await db.execute(text("UPDATE open_transfers SET asked_at = NULL WHERE rail = 'route'"))
        await db.commit()
    await job(fx)


async def test_a_route_that_is_answered_leaves_no_row(fx, route):
    fx.says = [SETTLED]
    out = await press(fx)
    assert (out.status, out.credited_amount) == ("completed", "2.5")
    assert await rows(fx) == [] and await letters(fx) == []
    [asked] = fx.gd_asked
    assert (asked["amount"], asked["post_conversion"], asked["final_receiver_did"]) == ("2.5", True, out.receiver_did)
    assert [e["idempotency_key"] for e in evs(fx, "FxRouteSettled")] == [f"FxRouteSettled:{asked['route_id']}"]
    assert len(evs(fx, "FxSwapSettled")) == 1 and fx.streak == [False]
    assert await counted(fx) == HELD


@pytest.mark.parametrize("silence", [None, {"status": "error", "http_status": 502, "detail": "bad gateway", "open": False},
                                     {"status": "error", "http_status": 409, "detail": "has not ended here", "open": True}])
async def test_a_route_without_an_answer_keeps_its_row_and_is_asked_again_until_it_has_one(fx, route, silence):
    fx.says = [silence]
    with pytest.raises(HTTPException) as e:
        await press(fx)
    assert e.value.status_code == 409 and "Do not send it again" in e.value.detail and ti.OUTCOME_UNKNOWN in e.value.detail
    said = transfer_records.refusal_said(e.value.detail)      # a kept answer of it: the units are gone to the payee's side
    assert (said.left, said.transfer_id) == (True, fx.gd_asked[0]["route_id"]) and not po.error_moved_nothing(409, e.value.detail)
    [row] = await rows(fx)
    assert (row.rail, row.send["recorded"], row.said) == ("route", True, None) and await letters(fx) == []
    assert row.send["onward"] == {k: v for k, v in fx.gd_asked[0].items() if k != "amount"}
    assert await counted(fx) == HELD

    await route_job(fx)                       # still silent: nothing changes
    assert [r.rail for r in await rows(fx)] == ["route"] and await letters(fx) == []
    await job(fx)                             # asked a moment ago: not asked again
    assert len(fx.gd_asked) == 2
    fx.says = [SETTLED]
    await route_job(fx)
    assert await rows(fx) == [] and await letters(fx) == []
    asked = fx.gd_asked[0]
    assert fx.gd_asked[-1] == asked, "asked what it was asked the first time, nothing else"
    assert len(evs(fx, "FxRouteSettled")) == 1 and len(evs(fx, "FxSwapSettled")) == 1
    assert [t[2] for t in fx.told] == ["Your send arrived"]
    assert await counted(fx) == HELD
    later = await press(fx)                   # the caller's key answers with the success now, no longer with "no answer"
    assert (later["status"], later["transfer_id"], later["credited_amount"]) == ("completed", asked["route_id"], "2.5")
    assert len(fx.gd_asked) == 3


async def test_a_refusal_the_job_gets_writes_the_letter_that_parks_the_route(fx, route):
    fx.says = [None]
    with pytest.raises(HTTPException):
        await press(fx)
    fx.says = [REFUSED]
    await route_job(fx)
    assert await rows(fx) == [] and fx.told == []
    [letter] = await letters(fx)
    assert (letter["phase"], letter["status"], letter["currency"], letter["amount"]) == (
        "post_conversion_remote", "pending", "SBXB", Decimal("2.5"))
    assert [e["data"]["status"] for e in evs(fx, "FxRouteDeadLettered")] == ["dead_letter"] and fx.streak == [True, True]
    assert await counted(fx) == HELD


async def test_a_refusal_the_request_gets_parks_the_route_at_once(fx, route):
    fx.says = [REFUSED]
    with pytest.raises(HTTPException) as e:
        await press(fx)
    assert e.value.status_code == 409 and "parked at" in e.value.detail
    assert await rows(fx) == [] and [l["phase"] for l in await letters(fx)] == ["post_conversion_remote"]


async def test_cut_while_the_gateway_is_asked_the_job_finishes_and_the_key_gets_the_success(fx, route, monkeypatch):
    async def _cut(url, body):
        fx.gd_asked.append(dict(body))
        raise Cut()

    monkeypatch.setattr(ti, "_fx_route_delegate", _cut)
    with pytest.raises(Cut):
        await press(fx)
    for k in [k for k in fx.redis.data if k.endswith(":beat")]:
        fx.redis.data.pop(k)
    assert [r.rail for r in await rows(fx)] == ["route"]

    async def _answers(url, body):
        fx.gd_asked.append(dict(body))
        return SETTLED

    monkeypatch.setattr(ti, "_fx_route_delegate", _answers)
    await route_job(fx)
    assert await rows(fx) == [] and fx.gd_asked[1] == fx.gd_asked[0]
    again = await press(fx)
    assert again["status"] == "completed" and again["transaction_hash"] == fx.gd_asked[0]["route_id"]
    assert len(fx.gd_asked) == 2 and fx.ledger.reasons() == ["fx_swap_credit", "fx_swap_lock"]


async def test_cut_before_the_row_was_turned_the_job_reads_the_legs_and_goes_on(fx, route, monkeypatch):
    async def _cut(swap_id, record):
        if record is not None:
            await record
        raise Cut()

    monkeypatch.setattr(ti, "_exchange_goes_on", _cut)
    with pytest.raises(Cut):
        await press(fx)
    for k in [k for k in fx.redis.data if k.endswith(":beat")]:
        fx.redis.data.pop(k)
    assert [r.rail for r in await rows(fx)] == ["fx"] and fx.gd_asked == []
    fx.says = [SETTLED]
    await job(fx)                             # the legs say the exchange was made: the row is the route's now
    await route_job(fx)
    assert await rows(fx) == [] and len(fx.gd_asked) == 1
    assert len(evs(fx, "FxRouteSettled")) == 1


async def test_a_held_exchange_of_a_route_that_was_made_goes_on_as_the_route(fx, route, held_read):
    fx.says = [SETTLED]
    letter = await held_by(fx, "fx_swap_credit", "lost")
    assert fx.gd_asked == [] and letter["close_evidence"]["terms"]["onward"]["route_id"]
    await sweeper.sweep_once()                # closed as made: the route's row stands with the letter's end
    [done] = await letters(fx)
    assert (done["status"], done["closed_by"]) == ("delivered", "system:fx_held")
    assert [(r.rail, r.send["recorded"]) for r in await rows(fx)] == [("route", True)] and fx.told == []
    await route_job(fx)
    assert await rows(fx) == [] and fx.gd_asked[0]["route_id"] == letter["close_evidence"]["terms"]["onward"]["route_id"]
    assert len(evs(fx, "FxSwapSettled")) == 1 and len(evs(fx, "FxRouteSettled")) == 1


async def test_a_route_on_its_way_is_not_for_the_administrators_return(fx, route):
    with pytest.raises(HTTPException):
        await press(fx)
    [row] = await rows(fx)
    call = getattr(ti.open_transfer_return, "__wrapped__", ti.open_transfer_return)
    async with fx.maker() as db:
        with pytest.raises(HTTPException) as e:
            await call(None, row.transfer_id, ti.OpenTransferReturnIn(reason="not this way"), db, None)
    assert e.value.status_code == 409 and e.value.detail.startswith("not_open: a route")
    assert len(await rows(fx)) == 1


@pytest.mark.parametrize("answer,unanswered", [
    (None, True), (SETTLED, False), (REFUSED, False), ({"status": "queued"}, True),
    ({"status": "error", "http_status": 409, "detail": "x", "open": True}, True),
    ({"status": "error", "http_status": 408, "detail": "x", "open": False}, True),
    ({"status": "error", "http_status": 425, "detail": "x", "open": False}, True),
    ({"status": "error", "http_status": 429, "detail": "x", "open": False}, True),
    ({"status": "error", "http_status": 500, "detail": "x", "open": False}, True),
    ({"status": "error", "http_status": 503, "detail": "x", "open": False}, True),
    ({"status": "error", "http_status": 400, "detail": "x", "open": False}, False),
])
def test_what_counts_as_no_answer_to_a_route(answer, unanswered):
    assert ti._route_unanswered(answer) is unanswered


# A gateway that converts and forwards: the registry's own account stands for its @fx_router.
HOP = "route-91sr-forwarded-1"
PEER = "spiffe://op.example/registry"
OP_PAYER = "did:theprotocol:op.example:payer"


@pytest.fixture()
def gateway(route, monkeypatch):
    monkeypatch.setattr(ti, "_fx_route_local_router_did", lambda: SENDER)
    return route


async def present(fx, post_conversion=True):
    req = ti.FxRouteHopRequest(route_id=HOP, final_receiver_did=RECEIVER, amount=AMOUNT, hop_budget=4, origin_did=OP_PAYER,
                               origin_frame="op.example", memo="", origin_teg_id="teg-op", origin_registry_id="registry-op",
                               post_conversion=post_conversion)
    call = getattr(ti.fx_route_hop, "__wrapped__", ti.fx_route_hop)
    async with fx.maker() as db:
        return await call(req, None, PEER, db)


async def claim_of(fx):
    [row] = await one(fx, "SELECT settled_at, status_code, answer FROM fx_route_hop_claims WHERE route_id = :r", r=HOP)
    return row


async def claims_job(fx):
    await _do(fx, "UPDATE fx_route_hop_claims SET claimed_at = now() - make_interval(secs => :s)", s=YOUNG)
    await route_job(fx)


async def test_a_forwarded_route_that_is_answered_settles_its_claim_and_leaves_no_row(fx, gateway):
    fx.says = [SETTLED]
    out = await present(fx)
    assert (out["status"], out["credited_amount"]) == ("settled", "2.5") and [h["role"] for h in out["hops"]] == ["fxcore", "egress"]
    assert await rows(fx) == [] and (await claim_of(fx))["status_code"] == 200
    assert await present(fx) == out and len(fx.gd_asked) == 1


async def test_a_forwarded_route_without_an_answer_keeps_claim_and_row_and_the_job_settles_both(fx, gateway):
    fx.says = [None]
    with pytest.raises(HTTPException) as e:
        await present(fx)
    assert e.value.status_code == 502 and ti.HOP_NOT_ENDED in e.value.detail
    [row] = await rows(fx)
    assert (row.rail, row.send["claim"], row.message) == ("route", HOP, f"fxroute:{HOP}:fxcore")
    held = await claim_of(fx)
    assert held["settled_at"] is None and held["answer"]["converted"] is True
    moved = dict(fx.ledger.moves)
    with pytest.raises(HTTPException) as again:          # its sender asks again: not ended, and nothing moves
        await present(fx)
    assert again.value.status_code == 409 and ti.HOP_NOT_ENDED in again.value.detail and fx.ledger.moves == moved

    await claims_job(fx)                                 # still silent: both stand
    assert (await claim_of(fx))["settled_at"] is None and [r.rail for r in await rows(fx)] == ["route"]
    fx.says = [SETTLED]
    await claims_job(fx)
    done = await claim_of(fx)
    assert done["status_code"] == 200 and done["answer"]["credited_amount"] == "2.5"
    assert [h["role"] for h in done["answer"]["hops"]] == ["fxcore", "egress"]
    assert await rows(fx) == [] and await letters(fx) == [] and fx.told == []
    assert await present(fx) == done["answer"]


@pytest.mark.parametrize("post_conversion", [True, False])
async def test_a_forwarded_route_that_is_refused_later_is_parked_once_and_never_returned_to_its_sender(fx, gateway, monkeypatch,
                                                                                                      post_conversion):
    async def _arrived(db, route_id, amount):          # the operator's ingress, as this frame's ledger holds it
        return {"sender": OP_PAYER, "source_teg_id": "teg-op", "credited": amount}

    monkeypatch.setattr(ti, "_fx_hop_ingress_credit", _arrived)
    fx.says = [None]
    with pytest.raises(HTTPException):
        await present(fx, post_conversion)
    fx.says = [REFUSED]
    await claims_job(fx)
    [letter] = await letters(fx)
    assert (letter["phase"], letter["origin_did"], letter["currency"], letter["amount"]) == (
        "post_conversion_remote", OP_PAYER, "SBXB", Decimal("2.5"))
    done = await claim_of(fx)
    assert done["status_code"] == 409 and ti.NOT_DELIVERED not in done["answer"]["detail"]
    assert await rows(fx) == [] and fx.ledger.reasons() == ["fx_swap_credit", "fx_swap_lock"]


async def test_a_route_whose_lock_never_moved_is_not_sent_and_its_payer_hears_it(fx, route):
    await cut(fx, "fx_swap_lock", "cut_before")
    assert [r.rail for r in await rows(fx)] == ["fx"]
    await twice(fx)
    assert await rows(fx) == [] and fx.gd_asked == [] and await counted(fx) == FREE
    assert [t[2] for t in fx.told] == ["Nothing was sent"]


async def test_the_payer_is_told_once_when_somebody_else_closed_the_letter_in_the_same_second(fx, held_read, monkeypatch):
    letter = await held_by(fx, "fx_swap_credit", "lost")
    write = ti._emit_fx_settled

    async def _other_first():          # an administrator closes it between this close's reads and its write, and tells the payer
        await _do(fx, "UPDATE fx_route_dead_letters SET status = 'delivered', closed_at = now(), closed_by = 'developer:1'")
        return True

    def _emit(*a, **k):
        write(*a, **{**k, "wait": False})
        return _other_first()

    monkeypatch.setattr(ti, "_emit_fx_settled", _emit)
    await sweeper.sweep_once()
    [done] = await letters(fx)
    assert (done["status"], done["closed_by"]) == ("delivered", "developer:1") and letter["route_id"] == done["route_id"]
    assert fx.told == []
