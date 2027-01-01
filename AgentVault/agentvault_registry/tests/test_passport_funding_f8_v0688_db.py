"""F8: the sweep, the expiry and the late-arrival pass of a passport venue, against orders on a REAL PostgreSQL.

The TEG is a stand-in that answers as the TEG's own read does (the rows of the window that carry a reference from one of the senders
named for it, and a read that matches more than its cap of 100 rows fails as capped), the mover is a recorder and the gateway's balance is
a number the test sets; everything else is the venue's own code on its own tables.

  off      the pool decides as before and nothing is read (byte-inert), whatever word the switch holds that is not shadow or enforce
  shadow   the pool decides as before; the read is counted and logged beside the decision; a failed read changes nothing
  enforce  an order opens only when what arrived for it covers it and the pool still covers the move; part payment funds nothing, two sends
           add up, another order's reference or another sender's send funds nothing, a failed or capped read funds nothing, 101 dust
           transfers from an account not named for the order cannot push its own send out of the read
  expiry   an order that is cancelled with units arrived for it books them back to ITS BUYER (never the sending router), once
  late     the same for what arrives after the cancellation, for 24 hours, every five minutes at most, never twice

RED before: no funding_mode, no arrivals_for, no book_unfunded, no book_late_arrivals. Skipped unless ORGS_TEST_DB names a throwaway
database it may WIPE.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from decimal import Decimal

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import exchange_passport as ep  # noqa: E402
from agentvault_registry.services import forensic_readers as fr  # noqa: E402

BUYER = "did:theprotocol:rosa.example:buyer-1"
BUYER2 = "did:theprotocol:rosa.example:buyer-2"
STRANGER = "did:theprotocol:rosa.example:stranger"
ROUTER = "did:theprotocol:eu.example:fx-router"
HOME = "registry-rosa"
CAP = 100
# the credits table as migrations 0091 and 0097 make it (the model's create_all leaves out the server defaults the venue's raw INSERT relies on)
CREDITS_SQL = """
CREATE TABLE exchange_gateway_credits (
    id BIGSERIAL PRIMARY KEY, did VARCHAR(120) NOT NULL, home_registry VARCHAR(128), currency VARCHAR(8) NOT NULL DEFAULT 'BVT',
    amount NUMERIC(36,18) NOT NULL, origin VARCHAR(24) NOT NULL, ref VARCHAR(128) NOT NULL UNIQUE, status VARCHAR(16) NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0, rearm_count INTEGER NOT NULL DEFAULT 0, tx_ref VARCHAR(128),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(), paid_at TIMESTAMPTZ)
"""


class Teg:
    """The TEG's reads as the registry asks them: the total per reference (no cap), a page of the rows of one reference after a transfer id,
    and the older read by exact memo (shadow's measurement of other senders). `boom` fails every read by reference, `boom_refs` the one
    call that names one of those references (a heavy reference), `boom_memos` the memo read."""
    def __init__(self, rows=(), boom=None, boom_memos=None, boom_refs=(), page=CAP, hang=False):
        self.data, self.boom, self.boom_memos, self.boom_refs, self.page, self.calls = list(rows), boom, boom_memos, set(boom_refs), page, []
        self.hang = hang      # every read waits for the timeout it was given (15 s when it was given none), then fails as a timeout does

    async def _hung(self, kw):
        if self.hang:
            await asyncio.sleep(kw.get("timeout") or 15.0)
            raise fr.ReadFailed("the TEG did not answer in time")

    def _hits(self, ref, senders):
        return {r["transfer_id"]: r for r in self.data if ep._carries(r["memo"], ref) and r["sender"] in set(senders)}

    @staticmethod
    def _credited(r):
        try:
            v = Decimal(str(r["credited"]))
        except Exception:  # noqa: BLE001
            return Decimal("0")
        return v if v.is_finite() and v > 0 else Decimal("0")

    async def arrived(self, **kw):
        self.calls.append(kw)
        await self._hung(kw)
        if self.boom_memos:
            raise self.boom_memos
        return [r for r in self.data if r["memo"] in kw["memos"]]

    async def arrived_totals(self, **kw):
        self.calls.append(dict(kw, read="totals"))
        await self._hung(kw)
        if self.boom:
            raise self.boom
        if self.boom_refs & {r["ref"] for r in kw["references"]}:
            raise fr.ReadFailed("the TEG answered HTTP 503")
        out = {}
        for r in kw["references"]:
            hits = self._hits(r["ref"], r["senders"])
            out[r["ref"]] = (len(hits), sum((self._credited(h) for h in hits.values()), Decimal("0")))
        return out

    async def arrived_page(self, **kw):
        self.calls.append(dict(kw, read="page"))
        await self._hung(kw)
        if self.boom or kw["ref"] in self.boom_refs:
            raise self.boom or fr.ReadFailed("the TEG answered HTTP 503")
        hits = sorted((t for t in self._hits(kw["ref"], kw["senders"]) if t > kw["after"]))
        return [self.rows_by_tid(t) for t in hits[:self.page]], len(hits) > self.page

    legs: dict = {}        # attached message -> the statuses of the TEG's rows that carry it (the deposit leg the mover made)
    boom_legs = None

    booth: tuple = ()      # (89-PB) the ledger's rows of the booth's credits (attached message `fxref:<key>`)
    boom_booth = None
    truncated = False      # (89-PB) the read by message reached its cap

    async def rows_read(self, **kw):
        got = await self.rows(**kw)
        return got, {"messages_truncated": self.truncated}

    async def rows(self, **kw):
        if all(m.startswith("fxref:") for m in kw["attached_messages"]):  # (89-PB) the booth's credits, kept apart from the other reads
            self.booth_calls = getattr(self, "booth_calls", []) + [dict(kw)]
            await self._hung(kw)
            if self.boom_booth:
                raise self.boom_booth
            return [r for r in self.booth if r["attached_message"] in kw["attached_messages"]]
        self.calls.append(dict(kw, read="rows"))
        await self._hung(kw)
        if self.boom_legs:
            raise self.boom_legs
        return [{"transaction_id": f"leg-{i}", "status": st, "attached_message": m}
                for m in kw["attached_messages"] for i, st in enumerate(self.legs.get(m, []))]

    def rows_by_tid(self, tid):
        return next(r for r in self.data if r["transfer_id"] == tid)


def row(tid, oid, credited="100", sender=BUYER, memo=None):
    return {"kind": "cross", "transfer_id": tid, "sender": sender, "memo": f"agdep:{oid}" if memo is None else memo, "credited": credited}


class Gateway:
    def __init__(self):
        self.balance = Decimal("1000000")
        self.moves = []


@pytest.fixture
async def world(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        await conn.execute(text("DROP TABLE exchange_gateway_credits"))
        await conn.execute(text(CREDITS_SQL))
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as db:
        db.add(models.Developer(id=1, name="owner", email="owner@example.org", hashed_password="x", handle="owner", is_verified=True))
        await db.flush()
        await db.execute(text("INSERT INTO organizations (id, name, slug, owner_id, is_active, settings, treasury_agent_did, created_at, "
                              "updated_at) VALUES ('org-f8', 'Firm F8', 'firm-f8', 1, true, '{}'::jsonb, 'did:theprotocol:f8:t', now(), now())"))
        db.add(models.ExchangeListing(id="L1", organization_id="org-f8", symbol="F8A", display_name="F8A", total_shares=1000,
                                      treasury_agent_did="did:theprotocol:f8:t", ipo_price=Decimal("1"), ipo_float=100, created_by_dev=1))
        await db.commit()

    gw = Gateway()

    async def balance():
        return gw.balance

    async def move(src, dst, amount, kind, key):
        gw.moves.append((src, dst, Decimal(str(amount)), kind, key))
        return {"ok": True}

    monkeypatch.setenv("EXCHANGE_PASSPORT_ENABLED", "true")
    monkeypatch.delenv("EXCHANGE_PASSPORT_RESERVE_REPAT", raising=False)
    monkeypatch.delenv("AGORA_PASSPORT_FUNDING_MODE", raising=False)
    monkeypatch.setenv("FX_ROUTER_DID", ROUTER)
    monkeypatch.delenv("FX_ROUTE_GATEWAY_REGISTRY_ID", raising=False)
    monkeypatch.delenv("FX_ROUTE_GATEWAY_ROUTER_DID", raising=False)
    monkeypatch.setattr(ep, "gateway_balance", balance)
    monkeypatch.setitem(vars(ep.svc.mover), "move", move)   # not setattr: its undo leaves the bound method on the instance, past which a later test's patch of the class never reaches
    ep._UNKNOWN_FUNDING_MODES.clear()
    ep._SHADOW_SEEN.clear()
    ep._OTHER_SENDER_SEEN.clear()
    ep._LATE_ARRIVAL_LAST[0] = 0.0
    ep._BOOK_CURSOR.clear()
    ep._SWEEP_CURSOR[0] = None
    ep._HELD_SEEN.clear()
    ep._LATE_CURSOR[0] = None

    class W:
        pass
    w = W()
    w.maker, w.gw, w.teg = maker, gw, None

    def serve(rows=(), boom=None, boom_memos=None, legs=None, boom_legs=None, **kw):
        w.teg = Teg(rows, boom, boom_memos, **kw)
        w.teg.legs, w.teg.boom_legs = dict(legs or {}), boom_legs
        monkeypatch.setattr(fr, "FrameReaders", lambda db: w.teg)
        return w.teg

    w.serve = serve
    serve()
    yield w
    await engine.dispose()


async def put(w, oid, buyer=BUYER, escrow="100", age_min=45, status="funding", reason=None, updated_min=None, home=HOME, cid=None):
    async with w.maker() as db:
        await db.execute(text(
            "INSERT INTO exchange_orders (id, listing_id, agent_did, side, order_type, price, qty, remaining, escrow_amount, escrow_refunded, "
            "matched_notional, status, tif, post_only, client_order_id, reject_reason, created_at, updated_at) VALUES (:id, 'L1', :buyer, "
            "'buy', 'limit', 10, 10, 10, :esc, 0, 0, :st, 'gtc', false, :cid, :why, now() - make_interval(mins => :age), "
            "now() - make_interval(mins => :upd))"),
            {"id": oid, "buyer": buyer, "esc": Decimal(escrow), "st": status, "cid": cid or f"passport:{oid}", "why": reason, "age": age_min,
             "upd": age_min if updated_min is None else updated_min})
        if home:
            await db.execute(text(
                "INSERT INTO exchange_participants (agent_did, home_registry, verification_source, compliance_status, market_maker) "
                "VALUES (:d, :h, 'dev_card', 'verified', false) ON CONFLICT (agent_did) DO NOTHING"), {"d": buyer, "h": home})
        await db.commit()


async def status(w, oid):
    async with w.maker() as db:
        return (await db.execute(text("SELECT status, reject_reason FROM exchange_orders WHERE id = :i"), {"i": oid})).one()


async def credits(w):
    async with w.maker() as db:
        return (await db.execute(text(
            "SELECT did, home_registry, currency, amount, origin, status, ref FROM exchange_gateway_credits ORDER BY ref"))).all()


async def sweep(w):
    async with w.maker() as db:
        return await ep.sweep_foreign_funding(db)


async def expire(w):
    async with w.maker() as db:
        return await ep.expire_stale_funding(db)


async def late(w, mode="enforce", force=True):
    async with w.maker() as db:
        return await ep.book_late_arrivals(db, mode, force=force)


async def age(w, minutes=11):
    """Time since the cancellations: the late pass reads an order only LATE_BOOK_DELAY (10 minutes) after it was cancelled, and the expiry
    books nothing itself."""
    async with w.maker() as db:
        await db.execute(text("UPDATE exchange_orders SET updated_at = updated_at - make_interval(mins => :m) WHERE status = 'cancelled'"),
                         {"m": minutes})
        await db.commit()


def funded(w):
    return [m[4] for m in w.gw.moves]


def count(counter, *labels):
    return counter.labels(*labels)._value.get()


# ── off: the pool decides, as before, and nothing is read ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("word", [None, "", "off", "Enforce", "enforced", "true", "on"])
async def test_off_the_pool_decides_and_nothing_is_read(world, monkeypatch, word):
    if word is not None:
        monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", word)
    await put(world, "o1")
    assert await sweep(world) == 1
    assert funded(world) == ["ord-o1:dep"] and (await status(world, "o1"))[0] == "open"
    assert world.teg.calls == []
    assert world.gw.moves[0][:4] == (ep.GATEWAY_DID, ep.svc.EXCHANGE_ESCROW_SENTINEL, Decimal("100"), "passport_deposit")


async def test_off_an_order_the_pool_cannot_cover_stays_and_expires_with_nothing_booked(world):
    world.gw.balance = Decimal("10")
    await put(world, "o1", age_min=45)
    world.serve([row("t1", "o1", credited="100")])
    assert await sweep(world) == 0 and (await status(world, "o1"))[0] == "funding"
    assert await expire(world) == 1
    assert (await status(world, "o1"))[0] == "cancelled" and await credits(world) == [] and world.teg.calls == []


# ── shadow: the pool decides, the read is only counted ───────────────────────────────────────────────────────────────────
async def test_shadow_funds_what_the_pool_covers_even_when_nothing_arrived_and_says_so(world, monkeypatch, caplog):
    monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", "shadow")
    await put(world, "o1")
    before = count(ep._DECISIONS, "shadow", "covers", "short")
    with caplog.at_level(logging.WARNING, logger=ep.logger.name):
        assert await sweep(world) == 1
    assert funded(world) == ["ord-o1:dep"]
    assert count(ep._DECISIONS, "shadow", "covers", "short") == before + 1
    assert any("shadow" in r.getMessage() and "o1" in r.getMessage() and "enforce would not fund" in r.getMessage() for r in caplog.records)


async def test_shadow_with_the_send_arrived_counts_it_and_funds_as_the_pool_does(world, monkeypatch):
    monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", "shadow")
    await put(world, "o1")
    world.serve([row("t1", "o1")])
    before = count(ep._DECISIONS, "shadow", "covers", "arrived")
    assert await sweep(world) == 1
    assert count(ep._DECISIONS, "shadow", "covers", "arrived") == before + 1


@pytest.mark.parametrize("boom", [fr.ReadFailed("the TEG answered HTTP 500"), fr.ReadFailed("the TEG's list of arrivals reached its cap"),
                                  RuntimeError("anything else")])
async def test_shadow_a_failed_or_capped_read_changes_nothing(world, monkeypatch, boom):
    monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", "shadow")
    await put(world, "o1")
    await put(world, "o2")
    world.serve(boom=boom)
    before = count(ep._DECISIONS, "shadow", "covers", "unread")
    assert await sweep(world) == 2
    assert funded(world) == ["ord-o1:dep", "ord-o2:dep"]
    assert count(ep._DECISIONS, "shadow", "covers", "unread") == before + 2


async def test_shadow_the_pool_short_is_short_whatever_arrived(world, monkeypatch):
    monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", "shadow")
    world.gw.balance = Decimal("10")
    await put(world, "o1")
    world.serve([row("t1", "o1")])
    assert await sweep(world) == 0 and (await status(world, "o1"))[0] == "funding"


async def test_shadow_books_nothing_back_and_only_says_so(world, monkeypatch, caplog):
    monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", "shadow")
    world.gw.balance = Decimal("0")
    await put(world, "o1")
    world.serve([row("t1", "o1", credited="60")])
    before = count(ep._UNFUNDED, "shadow", "late")
    assert await expire(world) == 1
    assert (await status(world, "o1"))[0] == "cancelled" and await credits(world) == []
    await age(world)
    with caplog.at_level(logging.WARNING, logger=ep.logger.name):
        await late(world, mode="shadow")
    assert await credits(world) == []
    assert count(ep._UNFUNDED, "shadow", "late") == before + 1
    assert any("enforce would book it back to " + BUYER in r.getMessage() for r in caplog.records)


# ── shadow measures what enforce would not count ───────────────────────────────────────────────────────────────────────────
PRINCIPAL = "did:theprotocol:rosa.example:principal-1"


def other(world_counter):
    return ep._OTHER_SENDER.labels(world_counter)._value.get()


async def test_shadow_a_principals_send_for_a_subagents_order_is_counted_once_named_and_changes_nothing(world, monkeypatch, caplog):
    monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", "shadow")
    world.gw.balance = Decimal("0")                    # the pool cannot cover it: the order stays in funding and is read again
    await put(world, "o1")
    world.serve([row("t1", "o1", credited="99.5", sender=PRINCIPAL)])
    before = other("same_home")
    with caplog.at_level(logging.WARNING, logger=ep.logger.name):
        assert await sweep(world) == 0 and await sweep(world) == 0
    assert other("same_home") == before + 1
    assert (await status(world, "o1"))[0] == "funding" and funded(world) == []
    named = [r.getMessage() for r in caplog.records if "enforce would not count it" in r.getMessage()]
    assert len(named) == 1 and PRINCIPAL in named[0] and "o1" in named[0] and "t1" in named[0]
    refs = [c for c in world.teg.calls if c.get("references")]
    memos = [c for c in world.teg.calls if c.get("memos")]
    assert len(refs) == 2 and len(memos) == 2 and all(c["memos"] == ["agdep:o1"] for c in memos)


async def test_shadow_an_order_whose_own_send_arrived_is_not_read_again_for_other_senders(world, monkeypatch):
    monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", "shadow")
    await put(world, "o1")
    world.serve([row("t1", "o1")])
    assert await sweep(world) == 1
    assert [bool(c.get("memos")) for c in world.teg.calls] == [False]


async def test_shadow_the_other_sender_read_failing_changes_no_funding(world, monkeypatch):
    monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", "shadow")
    await put(world, "o1")
    world.serve([], boom_memos=fr.ReadFailed("the TEG answered HTTP 500"))
    assert await sweep(world) == 1 and funded(world) == ["ord-o1:dep"]


@pytest.mark.parametrize("word", ["enforce", None])
async def test_only_shadow_reads_for_other_senders(world, monkeypatch, word):
    if word:
        monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", word)
    world.gw.balance = Decimal("0")
    await put(world, "o1")
    world.serve([row("t1", "o1", credited="99.5", sender=PRINCIPAL)])
    before = other("same_home")
    await sweep(world)
    assert not [c for c in world.teg.calls if c.get("memos")] and other("same_home") == before


async def test_enforce_a_principals_send_funds_nothing_and_books_nothing_back(world, enforce):
    """The known gap, pinned as it stands: a send from an account not named for the order is invisible to enforce (the walletless subagent)."""
    world.gw.balance = Decimal("0")
    await put(world, "o1")
    world.serve([row("t1", "o1", credited="99.5", sender=PRINCIPAL)])
    assert await sweep(world) == 0 and (await status(world, "o1"))[0] == "funding"
    assert await expire(world) == 1 and await credits(world) == []


# ── enforce: what arrived decides ────────────────────────────────────────────────────────────────────────────────────────
@pytest.fixture
def enforce(monkeypatch):
    monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", "enforce")


async def test_enforce_an_order_opens_when_its_own_send_arrived(world, enforce):
    await put(world, "o1")
    world.serve([row("t1", "o1")])
    assert await sweep(world) == 1
    assert funded(world) == ["ord-o1:dep"] and (await status(world, "o1"))[0] == "open"
    assert world.gw.moves[0][2] == Decimal("100")


async def test_enforce_a_pool_that_covers_is_not_enough_without_a_send_that_names_the_order(world, enforce):
    await put(world, "o1")
    world.serve([])
    assert await sweep(world) == 0 and funded(world) == [] and (await status(world, "o1"))[0] == "funding"


async def test_enforce_a_send_without_the_reference_funds_nothing(world, enforce):
    await put(world, "o1")
    world.serve([row("t1", "o1", memo="")])
    assert await sweep(world) == 0 and funded(world) == []


async def test_enforce_a_send_naming_another_order_funds_nothing_of_this_one(world, enforce):
    await put(world, "o1")
    await put(world, "o2")
    world.serve([row("t1", "o2")])
    assert await sweep(world) == 1
    assert funded(world) == ["ord-o2:dep"]
    assert (await status(world, "o1"))[0] == "funding" and (await status(world, "o2"))[0] == "open"


async def test_enforce_part_payment_funds_nothing_and_the_rest_arriving_later_completes_it(world, enforce):
    await put(world, "o1")
    world.serve([row("t1", "o1", credited="60")])
    assert await sweep(world) == 0 and funded(world) == []
    world.serve([row("t1", "o1", credited="60"), row("t2", "o1", credited="40")])
    assert await sweep(world) == 1 and funded(world) == ["ord-o1:dep"]


async def test_enforce_two_sends_add_up(world, enforce):
    await put(world, "o1")
    world.serve([row("t1", "o1", credited="30"), row("t2", "o1", credited="70")])
    assert await sweep(world) == 1 and funded(world) == ["ord-o1:dep"]


async def test_enforce_the_same_transfer_twice_is_one_transfer(world, enforce):
    await put(world, "o1")
    world.serve([row("t1", "o1", credited="60"), row("t1", "o1", credited="60")])
    assert await sweep(world) == 0 and funded(world) == []


async def test_enforce_a_second_sender_naming_the_reference_funds_nothing(world, enforce):
    await put(world, "o1")
    world.serve([row("t1", "o1", sender=STRANGER), row("t2", "o1", credited="30", sender=BUYER)])
    assert await sweep(world) == 0 and funded(world) == []
    assert [s for r in world.teg.calls[0]["references"] for s in r["senders"]] == [BUYER, ROUTER]


async def test_enforce_the_sweep_run_twice_opens_the_order_once(world, enforce):
    await put(world, "o1")
    world.serve([row("t1", "o1")])
    assert await sweep(world) == 1 and await sweep(world) == 0
    assert funded(world) == ["ord-o1:dep"]


@pytest.mark.parametrize("boom", [fr.ReadFailed("the TEG answered HTTP 500"),
                                  fr.ReadFailed("the TEG's list of arrivals reached its cap: narrow the window"), RuntimeError("x")])
async def test_enforce_a_failed_or_capped_read_funds_nothing_this_cycle(world, enforce, boom):
    await put(world, "o1")
    world.serve([row("t1", "o1")], boom=boom)
    assert await sweep(world) == 0 and funded(world) == [] and (await status(world, "o1"))[0] == "funding"
    world.serve([row("t1", "o1")])
    assert await sweep(world) == 1, "the next cycle's read opens it"


async def test_enforce_what_arrived_still_needs_the_pool_to_cover_the_move(world, enforce):
    world.gw.balance = Decimal("10")
    await put(world, "o1")
    world.serve([row("t1", "o1")])
    assert await sweep(world) == 0 and funded(world) == [] and (await status(world, "o1"))[0] == "funding"
    world.gw.balance = Decimal("1000")
    assert await sweep(world) == 1


async def test_enforce_an_fx_buys_last_leg_from_this_frames_router_opens_the_order(world, enforce):
    await put(world, "o1")
    world.serve([row("t1", "o1", credited="97.5", sender=ROUTER, memo="fxroute:r1:egress-local agdep:o1")])
    assert await sweep(world) == 0, "97.5 is short of 100"
    world.serve([row("t1", "o1", credited="100", sender=ROUTER, memo="fxroute:r1:egress-local agdep:o1")])
    assert await sweep(world) == 1 and funded(world) == ["ord-o1:dep"]


async def test_enforce_101_dust_transfers_from_an_account_not_named_cannot_push_the_send_out_of_the_read(world, enforce):
    await put(world, "o1")
    dust = [row(f"d{i}", "o1", credited="0.000001", sender=STRANGER) for i in range(CAP + 1)]
    world.serve(dust + [row("t1", "o1")])
    assert await sweep(world) == 1 and funded(world) == ["ord-o1:dep"]


async def test_enforce_101_tiny_sends_naming_one_order_are_summed_and_hold_back_no_other_order(world, enforce):
    """101 sends of a millionth naming one order (by its buyer, or by anyone through an FX route) used to fail the whole read: the sweep, the
    expiry and the late pass then did nothing for the other nine. The total is summed in the TEG's query, with no row cap."""
    for i in range(10):
        await put(world, f"o{i}", age_min=60 - i)
    dust = [row(f"d{i}", "o0", credited="0.000001") for i in range(CAP + 1)]
    world.serve(dust + [row(f"t{i}", f"o{i}") for i in range(1, 10)])
    assert await sweep(world) == 9
    assert funded(world) == [f"ord-o{i}:dep" for i in range(1, 10)]
    assert (await status(world, "o0"))[0] == "funding", "101 millionths are not 100"
    assert len([c for c in world.teg.calls if c.get("read") == "totals"]) == 1, "one read for the ten orders"
    world.serve(dust + [row("t0", "o0")])
    assert await sweep(world) == 1 and funded(world)[-1] == "ord-o0:dep", "the dust adds to the send, it does not push it out"


async def test_enforce_a_reference_the_tegs_read_fails_on_leaves_only_its_own_order_unread(world, enforce):
    for i in range(10):
        await put(world, f"o{i}", age_min=60 - i)
    world.serve([row(f"t{i}", f"o{i}") for i in range(10)], boom_refs={"agdep:o0"})
    before = count(ep._DECISIONS, "enforce", "covers", "unread")
    assert await sweep(world) == 9
    assert funded(world) == [f"ord-o{i}:dep" for i in range(1, 10)] and (await status(world, "o0"))[0] == "funding"
    assert count(ep._DECISIONS, "enforce", "covers", "unread") == before + 1
    world.serve([row("t0", "o0")])
    assert await sweep(world) == 1


async def test_enforce_a_batch_funds_exactly_the_orders_whose_sends_arrived_oldest_first(world, enforce):
    for i, age in enumerate((90, 80, 70, 60)):
        await put(world, f"o{i}", age_min=age)
    world.serve([row("t3", "o3"), row("t1", "o1")])
    assert await sweep(world) == 2
    assert funded(world) == ["ord-o1:dep", "ord-o3:dep"]
    assert [(await status(world, f"o{i}"))[0] for i in range(4)] == ["funding", "open", "funding", "open"]


async def test_enforce_a_surplus_opens_the_order_for_its_escrow_only(world, enforce):
    await put(world, "o1", escrow="100")
    world.serve([row("t1", "o1", credited="150")])
    assert await sweep(world) == 1
    # the order opens for its escrow only; (89-PF) what arrived beyond it is booked back to the buyer, in the transaction that opens it
    assert world.gw.moves[0][2] == Decimal("100")
    assert [(c[0], c[3], c[4], c[6]) for c in await credits(world)] == [(BUYER, Decimal("50.000000000000000000"), "surplus", "surplus-o1")]


async def test_enforce_the_orders_of_two_buyers_read_each_its_own_senders(world, enforce):
    await put(world, "o1", buyer=BUYER)
    await put(world, "o2", buyer=BUYER2)
    world.serve([row("t1", "o1", sender=BUYER2), row("t2", "o2", sender=BUYER2)])
    assert await sweep(world) == 1 and funded(world) == ["ord-o2:dep"]


# ── enforce: units that arrived for an order that never opened go back to its buyer ─────────────────────────────────────────
async def test_enforce_an_order_that_expires_with_part_paid_books_it_back_to_its_buyer_once(world, enforce):
    world.gw.balance = Decimal("0")
    await put(world, "o1")
    world.serve([row("t1", "o1", credited="60")])
    assert await expire(world) == 1
    assert (await status(world, "o1"))[0] == "cancelled"
    assert await credits(world) == [], "the expiry books nothing itself"
    assert await late(world) == 0 and await credits(world) == [], "and the pass right behind it does not read an order cancelled seconds ago"
    await age(world)
    assert await late(world) == 1
    got = await credits(world)
    assert got == [(BUYER, HOME, os.getenv("FRAME_CURRENCY", "AVT"), Decimal("60.000000000000000000"), "unfunded", "pending", "unfunded-t1")]
    assert world.gw.moves == [], "the units already sit at the gateway: no leg is added"
    assert await expire(world) == 0 and await credits(world) == got
    assert await late(world) == 0 and await credits(world) == got


async def test_enforce_the_expiry_reads_nothing_and_an_order_is_read_for_a_book_back_only_ten_minutes_after_its_cancellation(world, enforce):
    """A sweep's mover call can still be in flight when the expiry cancels the order and can land after any leg check made then: the book-back
    waits LATE_BOOK_DELAY, and every read of the order comes after it."""
    world.gw.balance = Decimal("0")
    await put(world, "o1")
    world.serve([row("t1", "o1", credited="60")])
    assert await expire(world) == 1
    assert await credits(world) == [] and world.teg.calls == [], "the expiry made no read and booked nothing"
    assert await late(world) == 0 and world.teg.calls == [], "an order cancelled seconds ago is not read"
    await age(world, 9)
    assert await late(world) == 0 and world.teg.calls == [] and await credits(world) == [], "nor one cancelled nine minutes ago"
    await age(world, 2)
    assert await late(world) == 1 and [c["read"] for c in world.teg.calls][:1] == ["totals"]
    assert [c[6] for c in await credits(world)] == ["unfunded-t1"]


async def test_enforce_an_fx_buy_that_never_opened_is_credited_to_the_buyer_not_the_router(world, enforce):
    world.gw.balance = Decimal("0")
    await put(world, "o1")
    world.serve([row("t1", "o1", credited="97.5", sender=ROUTER, memo="fxroute:r1:egress agdep:o1")])
    assert await expire(world) == 1
    await age(world)
    assert await late(world) == 1
    assert [(c[0], c[3], c[6]) for c in await credits(world)] == [(BUYER, Decimal("97.500000000000000000"), "unfunded-t1")]


async def test_enforce_an_order_that_expires_with_nothing_arrived_books_nothing(world, enforce):
    await put(world, "o1")
    world.serve([row("t9", "other-order")])
    assert await expire(world) == 1 and await credits(world) == []
    assert (await status(world, "o1"))[1] == ep.PASSPORT_STALE_REASON


async def test_enforce_what_arrived_from_a_sender_not_named_is_not_booked_to_anyone(world, enforce):
    await put(world, "o1")
    world.serve([row("t1", "o1", credited="60", sender=STRANGER)])
    assert await expire(world) == 1 and await credits(world) == []


async def test_enforce_a_buyer_with_no_known_home_is_cancelled_and_nothing_is_booked(world, enforce, caplog):
    await put(world, "o1", home=None)
    world.serve([row("t1", "o1", credited="60")])
    assert await expire(world) == 1
    await age(world)
    with caplog.at_level(logging.WARNING, logger=ep.logger.name):
        await late(world)
    assert (await status(world, "o1"))[0] == "cancelled" and await credits(world) == []
    assert any("no known home" in r.getMessage() for r in caplog.records)


async def test_a_book_back_whose_read_failed_books_nothing_and_gives_the_units_back_once_the_read_works(world, enforce):
    await put(world, "o1")
    world.serve([row("t1", "o1", credited="60")], boom=fr.ReadFailed("the TEG answered HTTP 500"))
    assert await expire(world) == 1
    assert (await status(world, "o1"))[0] == "cancelled" and await credits(world) == []
    await age(world)
    assert await late(world) == 0 and await credits(world) == []
    world.serve([row("t1", "o1", credited="60")])
    assert await late(world) == 1
    assert [c[6] for c in await credits(world)] == ["unfunded-t1"]
    assert await late(world) == 0 and len(await credits(world)) == 1


async def test_expiry_off_reads_nothing_and_books_nothing(world):
    world.gw.balance = Decimal("0")
    await put(world, "o1")
    world.serve([row("t1", "o1", credited="60")])
    assert await expire(world) == 1 and world.teg.calls == [] and await credits(world) == []


async def test_enforce_a_transfer_id_of_the_tegs_full_width_fits_the_credits_ref_column(world, enforce):
    tid = "f0e1d2c3-b4a5-4687-9a0b-c1d2e3f4a5b6"
    assert len(tid) == 36 and len("unfunded-" + tid) <= 128
    await put(world, "o1")
    world.serve([row(tid, "o1", credited="60")])
    assert await expire(world) == 1
    await age(world)
    assert await late(world) == 1
    assert [c[6] for c in await credits(world)] == [f"unfunded-{tid}"]


# ── the late arrivals ───────────────────────────────────────────────────────────────────────────────────────────────────────
async def test_late_an_arrival_after_the_cancellation_is_booked_to_the_buyer_once(world, enforce):
    world.gw.balance = Decimal("0")
    await put(world, "o1")
    assert await expire(world) == 1 and await credits(world) == []
    world.serve([row("t7", "o1", credited="100", sender=ROUTER, memo="fxroute:r9:recovery agdep:o1")])
    await age(world)
    assert await late(world) == 1
    assert [(c[0], c[1], c[3], c[4], c[5], c[6]) for c in await credits(world)] == [
        (BUYER, HOME, Decimal("100.000000000000000000"), "unfunded", "pending", "unfunded-t7")]
    assert await late(world) == 0 and len(await credits(world)) == 1
    assert world.gw.moves == []


async def test_late_a_transfer_booked_before_is_not_booked_again_and_a_later_one_is(world, enforce):
    world.gw.balance = Decimal("0")
    await put(world, "o1")
    world.serve([row("t1", "o1", credited="60")])
    assert await expire(world) == 1
    await age(world)
    assert await late(world) == 1 and [c[6] for c in await credits(world)] == ["unfunded-t1"]
    world.serve([row("t1", "o1", credited="60"), row("t2", "o1", credited="40")])
    assert await late(world) == 1
    assert [c[6] for c in await credits(world)] == ["unfunded-t1", "unfunded-t2"]


async def test_late_the_expiry_runs_the_pass_on_its_own_every_five_minutes_at_most(world, enforce):
    world.gw.balance = Decimal("0")
    await put(world, "o1", age_min=45, status="cancelled", reason=ep.PASSPORT_STALE_REASON, updated_min=10)
    world.serve([row("t1", "o1", credited="60")])
    await expire(world)
    assert [c[6] for c in await credits(world)] == ["unfunded-t1"]
    first = len(world.teg.calls)
    world.serve([row("t1", "o1", credited="60"), row("t2", "o1", credited="40")])
    await expire(world)
    assert world.teg.calls == [], "a second pass inside five minutes reads nothing"
    assert first >= 1
    ep._LATE_ARRIVAL_LAST[0] = 0.0
    await expire(world)
    assert [c[6] for c in await credits(world)] == ["unfunded-t1", "unfunded-t2"]


async def test_late_only_orders_this_expiry_cancelled_in_the_last_24_hours_are_read(world, enforce):
    await put(world, "old", status="cancelled", reason=ep.PASSPORT_STALE_REASON, age_min=3000, updated_min=25 * 60)
    await put(world, "other", status="cancelled", reason="cancelled by its owner", age_min=60, updated_min=30)
    await put(world, "plain", status="cancelled", reason=None, age_min=60, updated_min=30)
    await put(world, "funding", status="funding", age_min=5)
    world.serve([row("t1", "old"), row("t2", "other"), row("t3", "plain"), row("t4", "funding")])
    assert await late(world) == 0 and await credits(world) == [] and world.teg.calls == []
    await put(world, "fresh", status="cancelled", reason=ep.PASSPORT_STALE_REASON, age_min=120, updated_min=23 * 60)
    world.serve([row("t5", "fresh", credited="5")])
    assert await late(world) == 1 and [c[6] for c in await credits(world)] == ["unfunded-t5"]


async def test_late_the_pass_is_throttled_unless_forced(world, enforce):
    await put(world, "o1", status="cancelled", reason=ep.PASSPORT_STALE_REASON, age_min=60, updated_min=30)
    world.serve([row("t1", "o1", credited="5")])
    assert await late(world, force=False) == 1
    n = len(world.teg.calls)
    world.serve([row("t1", "o1", credited="5"), row("t2", "o1", credited="6")])
    assert await late(world, force=False) == 0 and world.teg.calls == []
    assert n >= 1
    assert await late(world, force=True) == 1


async def test_late_shadow_only_says_what_it_would_book(world, caplog):
    await put(world, "o1", status="cancelled", reason=ep.PASSPORT_STALE_REASON, age_min=60, updated_min=30)
    world.serve([row("t1", "o1", credited="5")])
    before = count(ep._UNFUNDED, "shadow", "late")
    with caplog.at_level(logging.WARNING, logger=ep.logger.name):
        assert await late(world, mode="shadow") == 0
    assert await credits(world) == [] and count(ep._UNFUNDED, "shadow", "late") == before + 1
    assert any("after it was cancelled" in r.getMessage() for r in caplog.records)


async def test_late_a_read_that_fails_leaves_the_orders_for_the_next_pass(world, enforce):
    await put(world, "o1", status="cancelled", reason=ep.PASSPORT_STALE_REASON, age_min=60, updated_min=30)
    world.serve([row("t1", "o1", credited="5")], boom=fr.ReadFailed("the TEG answered HTTP 500"))
    assert await late(world) == 0 and await credits(world) == []
    world.serve([row("t1", "o1", credited="5")])
    assert await late(world) == 1


# ── a reference many sends name is booked back page by page ─────────────────────────────────────────────────�
async def test_the_book_back_gives_every_transfer_of_a_reference_over_several_passes_once_each(world, enforce):
    await put(world, "o1")
    world.serve([row(f"t{i:03d}", "o1", credited="0.5") for i in range(250)], page=100)
    assert await expire(world) == 1
    assert await credits(world) == []
    await age(world)
    assert await late(world) == 200 and len(await credits(world)) == 200, "two pages of 100 in the first pass"
    assert await late(world) == 50 and len(await credits(world)) == 250 and "o1" not in ep._BOOK_CURSOR, "the last page ends the walk"
    assert await late(world) == 0 and len(await credits(world)) == 250, "the next walk reads it all again and books nothing twice"
    assert {c[0] for c in await credits(world)} == {BUYER} and sum(c[3] for c in await credits(world)) == Decimal("125")


# ── shadow's reads never delay the funding; the enforce sweep reaches every funding order in turn ─────────────────────────────────────────�
async def test_shadow_a_read_that_hangs_never_delays_the_funding(world, monkeypatch):
    """The read used to run before the funding loop, so a TEG that answered slowly ate the cycle's budget and shadow funded less than off."""
    monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", "shadow")
    for i in range(3):
        await put(world, f"o{i}", age_min=50 - i)
    world.serve([], hang=True)
    t0 = time.monotonic()
    async with world.maker() as db:
        assert await ep.sweep_foreign_funding(db, deadline=t0 + 2.0) == 3
    assert funded(world) == ["ord-o0:dep", "ord-o1:dep", "ord-o2:dep"]
    assert time.monotonic() - t0 < 3.0, "the hung read is cut at the end of the cycle's budget"
    assert world.teg.calls and all(c["timeout"] <= 2.0 for c in world.teg.calls)
    assert count(ep._DECISIONS, "shadow", "covers", "unread") >= 3, "the decisions are counted after the loop, with the read unread"


async def test_shadow_with_no_time_left_starts_no_read_and_still_funds(world, monkeypatch):
    monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", "shadow")
    await put(world, "o1")
    world.serve([row("t1", "o1")])
    async with world.maker() as db:
        assert await ep.sweep_foreign_funding(db, deadline=time.monotonic() + 0.2) == 1
    assert funded(world) == ["ord-o1:dep"] and world.teg.calls == []


async def test_enforce_ten_old_orders_whose_deposits_never_landed_do_not_hold_a_newer_funded_one_back(world, enforce):
    for i in range(10):
        await put(world, f"old{i}", age_min=80 - i)
    await put(world, "new", age_min=5)
    world.serve([row("t-new", "new")])
    assert await sweep(world) == 0 and funded(world) == [], "the first cycle reads the ten oldest"
    assert await sweep(world) == 1 and funded(world) == ["ord-new:dep"], "the next one reaches the newer order"
    assert (await status(world, "new"))[0] == "open" and (await status(world, "old0"))[0] == "funding"


async def test_enforce_the_scan_wraps_and_an_old_order_whose_deposit_lands_later_is_reached(world, enforce):
    for i in range(12):
        await put(world, f"o{i:02d}", age_min=90 - i)
    world.serve([])
    assert await sweep(world) == 0
    world.serve([row("t0", "o00")])
    assert await sweep(world) == 1 and funded(world) == ["ord-o00:dep"]
    assert (await status(world, "o00"))[0] == "open"


async def test_off_still_takes_the_oldest_ten_in_order(world):
    for i in range(12):
        await put(world, f"o{i:02d}", age_min=90 - i)
    assert await sweep(world) == 10 and funded(world) == [f"ord-o{i:02d}:dep" for i in range(10)]


# ── no book-back after the deposit moved ───────────────────────────────────────────────────────────────�
LEG = "exref:ord-o1:dep"


async def test_nothing_is_booked_when_the_deposit_leg_exists_and_the_order_is_named_for_a_hand_read(world, enforce, caplog):
    """A sweep whose mover call outlasted its lease moved the deposit while the expiry cancelled the order: the units that arrived are in
    the escrow, and a credit to the buyer as well would pay twice."""
    world.gw.balance = Decimal("0")
    await put(world, "o1")
    world.serve([row("t1", "o1", credited="60")], legs={LEG: ["completed"]})
    held = count(ep._HELD, "deposit_moved")
    assert await expire(world) == 1
    assert (await status(world, "o1"))[0] == "cancelled" and await credits(world) == []
    await age(world)
    with caplog.at_level(logging.WARNING, logger=ep.logger.name):
        assert await late(world) == 0
    assert await credits(world) == [] and count(ep._HELD, "deposit_moved") > held
    named = [r.getMessage() for r in caplog.records if "read it by hand" in r.getMessage()]
    assert len(named) == 1 and "o1" in named[0] and LEG in named[0], named
    with caplog.at_level(logging.WARNING, logger=ep.logger.name):
        assert await late(world) == 0 and await credits(world) == [], "and the next pass books nothing either"
    assert len([r for r in caplog.records if "read it by hand" in r.getMessage()]) == 1, "named once"


async def test_a_mover_call_in_flight_at_the_cancellation_lands_its_leg_later_and_nothing_is_booked(world, enforce):
    """The sweep's mover call for the order is still running when the expiry cancels it; its leg lands about 40 s later. The expiry books
    nothing, no read of the order happens until ten minutes after the cancellation, and that read finds the leg."""
    world.gw.balance = Decimal("0")
    await put(world, "o1")
    world.serve([row("t1", "o1", credited="60")], legs={})
    assert await expire(world) == 1
    assert await credits(world) == [] and world.teg.calls == [], "no leg exists yet, and the expiry has read nothing and booked nothing"
    assert await late(world) == 0 and await credits(world) == [] and world.teg.calls == [], "40 s on: still not read"
    world.teg.legs[LEG] = ["completed"]                                                    # the mover's leg lands
    await age(world)
    assert await late(world) == 0 and await credits(world) == [], "the book-back after the delay finds the leg and books nothing"
    assert world.gw.moves == []


async def test_a_failed_deposit_leg_is_not_a_deposit_and_the_units_go_back(world, enforce):
    world.gw.balance = Decimal("0")
    await put(world, "o1")
    world.serve([row("t1", "o1", credited="60")], legs={LEG: ["failed"]})
    assert await expire(world) == 1
    await age(world)
    assert await late(world) == 1
    assert [c[6] for c in await credits(world)] == ["unfunded-t1"]


@pytest.mark.parametrize("status_", ["pending", "completed", "reversed"])
async def test_late_the_deposit_leg_stops_the_book_back_in_any_state_but_failed(world, status_):
    await put(world, "o1", status="cancelled", reason=ep.PASSPORT_STALE_REASON, age_min=60, updated_min=30)
    world.serve([row("t1", "o1", credited="60")], legs={LEG: [status_]})
    assert await late(world, mode="enforce") == 0 and await credits(world) == []


async def test_an_unreadable_deposit_leg_books_nothing_and_the_next_pass_does(world, enforce):
    await put(world, "o1", status="cancelled", reason=ep.PASSPORT_STALE_REASON, age_min=60, updated_min=30)
    world.serve([row("t1", "o1", credited="60")], boom_legs=fr.ReadFailed("the TEG answered HTTP 500"))
    before = count(ep._HELD, "unreadable")
    assert await late(world) == 0 and await credits(world) == [] and count(ep._HELD, "unreadable") == before + 1
    world.serve([row("t1", "o1", credited="60")])
    assert await late(world) == 1 and [c[6] for c in await credits(world)] == ["unfunded-t1"]


async def test_the_leg_is_read_only_when_something_is_to_be_booked(world, enforce):
    await put(world, "o1", status="cancelled", reason=ep.PASSPORT_STALE_REASON, age_min=60, updated_min=30)
    world.serve([row("t1", "o1", credited="60")])
    assert await late(world) == 1
    world.serve([row("t1", "o1", credited="60")])
    assert await late(world) == 0
    assert [c["read"] for c in world.teg.calls] == ["totals", "page"], "everything is booked already: no leg read"


async def test_a_sweep_that_finds_its_order_cancelled_after_the_move_names_it(world, enforce, monkeypatch, caplog):
    await put(world, "o1")
    world.serve([row("t1", "o1")])
    orig = ep.svc.mover.move

    async def move_while_the_expiry_cancels(*a, **k):
        out = await orig(*a, **k)
        async with world.maker() as d2:
            await d2.execute(text("UPDATE exchange_orders SET status = 'cancelled' WHERE id = 'o1'"))
            await d2.commit()
        return out
    monkeypatch.setattr(ep.svc.mover, "move", move_while_the_expiry_cancels)
    with caplog.at_level(logging.WARNING, logger=ep.logger.name):
        assert await sweep(world) == 0
    assert any("o1" in r.getMessage() and LEG in r.getMessage() and "read it by hand" in r.getMessage() for r in caplog.records)


# ── the late pass reads every cancellation of the day in turn ───────────────────────────────────────────�
async def test_late_every_cancellation_of_the_day_is_read_in_turn_not_only_the_fifty_oldest(world, enforce):
    """120 cancellations; the one cancelled last is beyond the fifty oldest, which were the only ones the pass ever read. A delivery
    that comes an hour after its cancellation is booked back within three passes."""
    for i in range(119):
        await put(world, f"c{i:03d}", status="cancelled", reason=ep.PASSPORT_STALE_REASON, age_min=700, updated_min=600 - i)
    await put(world, "c119", status="cancelled", reason=ep.PASSPORT_STALE_REASON, age_min=100, updated_min=61)
    world.serve([row("t-late", "c119", credited="25")])
    assert await late(world) == 0 and await late(world) == 0, "the first two passes read the oldest hundred"
    assert await credits(world) == []
    assert await late(world) == 1, "the third reaches it"
    assert [(c[0], c[6]) for c in await credits(world)] == [(BUYER, "unfunded-t-late")]
    assert await late(world) == 0 and len(await credits(world)) == 1, "the fourth wraps to the oldest, and books nothing twice"


async def test_late_the_walk_wraps_to_the_oldest_and_reads_one_order_per_pass_when_there_are_few(world, enforce):
    for i in range(3):
        await put(world, f"c{i}", status="cancelled", reason=ep.PASSPORT_STALE_REASON, age_min=300, updated_min=200 - i)
    world.serve([])
    assert await late(world) == 0
    world.serve([row("t0", "c0", credited="5"), row("t2", "c2", credited="6")])
    assert await late(world) == 2, "three orders are one pass: all of them, every pass"


# ── a funding send the buyer's registry refused cancels the venue order ─────────────────────────────────
PEER = "spiffe://rosa.example/registry/registry-rosa"
TAIL = PEER.split("/")[-1][:20]
RELAYED = f"passport:{TAIL}:ab12cd34"


async def notice(w, oid, agent=BUYER, peer=PEER):
    async with w.maker() as db:
        return await ep.cancel_on_buyer_notice(db, peer, oid, agent)


async def order_row(w, oid):
    async with w.maker() as db:
        return (await db.execute(text("SELECT status, reject_reason, escrow_amount, escrow_refunded FROM exchange_orders WHERE id = :i"),
                                 {"i": oid})).one()


async def test_notice_the_order_is_cancelled_with_nothing_held_and_its_own_reason(world, enforce):
    await put(world, "n1", cid=RELAYED)
    assert await notice(world, "n1") is True
    st, why, esc, refunded = await order_row(world, "n1")
    assert (st, why) == ("cancelled", ep.PASSPORT_SEND_REFUSED_REASON) and refunded == esc, "no escrow was held, so no refund leg fires"
    assert world.gw.moves == [] and await credits(world) == []
    assert await notice(world, "n1") is False, "a second notice finds it cancelled and changes nothing"
    assert (await order_row(world, "n1"))[1] == ep.PASSPORT_SEND_REFUSED_REASON


async def test_notice_it_reaches_the_order_the_sweep_would_have_held_back(world, enforce):
    """Ten old unfunded orders, each cancelled by its buyer's notice, no longer stand in front of a newer funded one."""
    for i in range(10):
        await put(world, f"old{i}", age_min=40 + i, cid=f"{RELAYED}-{i}")   # one reference each: the index allows one row per name
    await put(world, "new", age_min=5, cid=RELAYED)
    world.serve([row("tn", "new", credited="100")])
    for i in range(10):
        assert await notice(world, f"old{i}") is True
    assert await sweep(world) == 1 and funded(world) == ["ord-new:dep"] and (await status(world, "new"))[0] != "funding"


@pytest.mark.parametrize("why", ["another_agent", "another_peer", "not_a_passport_order", "opened", "cancelled_already", "unknown",
                                 "no_agent_named", "order_of_the_peers_prefix_only"])
async def test_notice_it_changes_only_a_funding_order_of_that_agent_relayed_by_that_peer(world, enforce, why):
    kw = {"cid": RELAYED}
    agent, peer, oid = BUYER, PEER, "m1"
    if why == "another_agent":
        agent = BUYER2
    elif why == "another_peer":
        peer = "spiffe://asia.example/registry/registry-asia"
    elif why == "not_a_passport_order":
        kw = {"cid": "plain-client-order"}
    elif why == "opened":
        kw["status"] = "open"
    elif why == "cancelled_already":
        kw.update(status="cancelled", reason="cancelled by its owner")
    elif why == "unknown":
        oid = "nothing-here"
    elif why == "no_agent_named":
        agent = ""
    elif why == "order_of_the_peers_prefix_only":
        kw = {"cid": f"passport:{TAIL}x:ab12cd34"}    # a longer name that only begins like the caller's
    if oid == "m1":
        await put(world, "m1", **kw)
    before = await order_row(world, "m1") if oid == "m1" else None
    assert await notice(world, oid, agent=agent, peer=peer) is False
    if before is not None:
        assert await order_row(world, "m1") == before


async def test_notice_what_arrives_later_for_a_cancelled_order_is_booked_back_to_its_buyer_once(world, enforce):
    """A send reported refused can still have gone through (a late success): the units come home, as for an expired order."""
    await put(world, "n2", cid=RELAYED)
    assert await notice(world, "n2") is True
    world.serve([row("t-n2", "n2", credited="60")])
    assert await late(world) == 0 and await credits(world) == [], "not before the book-back delay"
    await age(world)
    assert await late(world) == 1
    assert [(c[0], c[3], c[4], c[6]) for c in await credits(world)] == [(BUYER, Decimal("60"), "unfunded", "unfunded-t-n2")]
    assert await late(world) == 0 and len(await credits(world)) == 1


async def test_notice_the_deposit_leg_check_still_holds_a_late_booking_back(world, enforce):
    await put(world, "n3", cid=RELAYED)
    assert await notice(world, "n3") is True
    world.serve([row("t-n3", "n3", credited="60")], legs={"exref:ord-n3:dep": ["completed"]})
    await age(world)
    held = count(ep._HELD, "deposit_moved")
    assert await late(world) == 0 and await credits(world) == []
    assert count(ep._HELD, "deposit_moved") > held, "the leg was looked for and found"


async def test_notice_the_venues_route_cancels_only_on_a_failed_notice_and_an_old_notice_is_unchanged(world, enforce):
    from agentvault_registry.routers import exchange_federation as ef
    await put(world, "r1", cid=RELAYED)
    await put(world, "r2", cid=f"{RELAYED}-2")
    async with world.maker() as db:
        plain = ef.FundedNotice(order_id="r1", sent_amount="100", send_tx_id="tx")           # the shape V0687 sends
        out = await ef.federated_order_funded(plain, PEER, db)
        assert out["ok"] is True and "cancelled" not in out and (await order_row(world, "r1"))[0] == "funding"
        out = await ef.federated_order_funded(ef.FundedNotice(order_id="r1", failed=False, agent_did=BUYER), PEER, db)
        assert (await order_row(world, "r1"))[0] == "funding", "failed false is no cancellation"
        out = await ef.federated_order_funded(ef.FundedNotice(order_id="r1", failed=True), PEER, db)
        assert out == {"ok": True, "order_id": "r1", "cancelled": False}, "no agent named: nothing happens"
        out = await ef.federated_order_funded(ef.FundedNotice(order_id="r1", failed=True, agent_did=BUYER), PEER, db)
        assert out == {"ok": True, "order_id": "r1", "cancelled": True}
    assert (await order_row(world, "r1"))[0] == "cancelled" and (await order_row(world, "r2"))[0] == "funding"
