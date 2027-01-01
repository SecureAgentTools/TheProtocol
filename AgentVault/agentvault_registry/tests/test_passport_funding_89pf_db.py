"""89-PF: what a passport buy sent beyond its order goes back to whoever paid, and a walletless buyer's holder is on the record (REAL Postgres).

Built on F8's harness (tests/test_passport_funding_f8_v0688_db.py: the TEG stand-in, the mover recorder, orders and credits on real tables).

  surplus   units that arrived for an order that opened, beyond its escrow, are booked back in the transaction that opens it
            (`surplus-<order id>`, origin `surplus`, to the buyer's home registry), once; a send after the open is booked under
            `surplus-<order id>-late-<total>` for what no earlier credit holds; `arrived = escrow moved + credits` for every order;
            nothing is booked in off or shadow (shadow counts and names it); the credit counts in the sweep's reserve at once
  payer     a relay's `payer_did` is kept only for an account of the relaying registry (422 in enforce, dropped and counted in shadow, never
            read in off); the order counts what the TEG recorded as sent by the buyer OR the payer, and nothing from anyone else; a named
            payer that sent nothing gets nothing; every credit booked for the order (unfunded, surplus, the refund of what is left)
            is owed to the payer, with the buyer's home; an order with no payer books to its buyer as before
  rule      the venue's answer to a relay states its own TEG's fee rule only while the switch is not off, kept a minute, the last answer
            for ten when the TEG cannot be read, and none when it never could

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import logging
import os
import sys
import time
from decimal import Decimal

import pytest

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # F8's harness sits beside this file

from agentvault_registry.services import exchange_passport as ep  # noqa: E402
from agentvault_registry.services import forensic_readers as fr  # noqa: E402
from test_passport_funding_f8_v0688_db import (  # noqa: E402,F401
    BUYER, HOME, STRANGER, Teg, age, count, credits, enforce, expire, funded, late, put, row, status, sweep, world)

HOLDER = "did:theprotocol:rosa.example:holder-1"
CCY = os.getenv("FRAME_CURRENCY", "AVT")
RULE = {"rate_pct": "0.5", "places": 6, "rounding": "ROUND_HALF_EVEN"}


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    ep._LATE_SURPLUS_LAST[0] = 0.0
    ep._LATE_SURPLUS_CURSOR[0] = None
    ep._SURPLUS_SEEN.clear()
    ep._FEE_RULE[0], ep._FEE_RULE[1] = 0.0, None
    monkeypatch.delenv("EXCHANGE_PASSPORT_RESERVE_REPAT", raising=False)


@pytest.fixture
def shadow(monkeypatch):
    monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", "shadow")


async def payer(w, oid, did=HOLDER):
    async with w.maker() as db:
        await db.execute(text("UPDATE exchange_orders SET payer_did = :p WHERE id = :i"), {"p": did, "i": oid})
        await db.commit()


async def account(w, oid, arrived, transfer_ids=()):
    async with w.maker() as db:
        o = (await db.execute(text("SELECT id, status, escrow_amount, reject_reason FROM exchange_orders WHERE id = :i"), {"i": oid})).one()
        order = type("O", (), {"id": o[0], "status": o[1], "escrow_amount": o[2], "reject_reason": o[3]})()
        got = await ep.funding_account(db, order, D(arrived), transfer_ids)
    return {k: (D(str(v)) if k != "opened" else v) for k, v in got.items()}


async def late_surplus(w, mode="enforce"):
    async with w.maker() as db:
        return await ep.book_late_surplus(db, mode, force=True)


def amounts(rows):
    return [(c[0], c[3], c[4], c[6]) for c in rows]


def D(x):
    return Decimal(x)


# ── surplus at the open ─────────────────────────────────────────────────────────────────────────────────────────────────
async def test_enforce_what_arrived_beyond_the_escrow_is_booked_back_when_the_order_opens(world, enforce):
    await put(world, "o1", escrow="100")
    world.serve([row("t1", "o1", credited="103")])
    before = count(ep._SURPLUS, "enforce", "open")
    assert await sweep(world) == 1
    assert funded(world) == ["ord-o1:dep"] and world.gw.moves[0][2] == D("100")
    got = await credits(world)
    assert got == [(BUYER, HOME, CCY, D("3.000000000000000000"), "surplus", "pending", "surplus-o1")]
    assert count(ep._SURPLUS, "enforce", "open") == before + 1
    # the count: what arrived is what moved to the escrow plus what is booked back, and no leg was added for the surplus
    assert D("103") == world.gw.moves[0][2] + got[0][3] and len(world.gw.moves) == 1
    assert await account(world, "o1", "103") == {"opened": True, "arrived": D("103"), "escrow": D("100"), "surplus": D("3"),
                                                 "unfunded": D("0"), "unaccounted": D("0")}


async def test_an_order_whose_market_was_delisted_while_it_waited_ends_when_its_deposit_lands(world, enforce):
    """89-LH: a delisting leaves a waiting order; the sweep that moves its deposit cancels it, and the refund round returns it."""
    await put(world, "o1", escrow="100")
    world.serve([row("t1", "o1", credited="103")])
    async with world.maker() as db:
        await db.execute(text("UPDATE exchange_listings SET status = 'delisted' WHERE id = 'L1'"))
        await db.commit()
    assert await sweep(world) == 1
    assert tuple(await status(world, "o1")) == ("cancelled", "delisted")
    assert funded(world) == ["ord-o1:dep"]
    assert [(c[3], c[4]) for c in await credits(world)] == [(D("3.000000000000000000"), "surplus")]


async def test_enforce_an_order_that_arrived_exactly_books_no_surplus(world, enforce):
    await put(world, "o1", escrow="100")
    world.serve([row("t1", "o1", credited="100")])
    assert await sweep(world) == 1 and await credits(world) == []


async def test_enforce_the_surplus_of_a_buy_with_two_sends_is_their_sum_over_the_escrow(world, enforce):
    await put(world, "o1", escrow="100")
    world.serve([row("t1", "o1", credited="60"), row("t2", "o1", credited="45.5")])
    assert await sweep(world) == 1
    assert amounts(await credits(world)) == [(BUYER, D("5.500000000000000000"), "surplus", "surplus-o1")]


async def test_enforce_the_surplus_is_booked_once_however_often_it_is_asked(world, enforce):
    await put(world, "o1", escrow="100")
    world.serve([row("t1", "o1", credited="103")])
    assert await sweep(world) == 1
    assert await sweep(world) == 0
    async with world.maker() as db:
        o = (await db.execute(text("SELECT id, agent_did, escrow_amount, payer_did FROM exchange_orders WHERE id='o1'"))).one()
        order = type("O", (), {"id": o[0], "agent_did": o[1], "escrow_amount": o[2], "payer_did": o[3]})()
        assert await ep.book_surplus(db, order, D("103"), "open") == D("0")
        assert await ep.book_surplus(db, order, D("103"), "late") == D("0")
        await db.commit()
    assert amounts(await credits(world)) == [(BUYER, D("3.000000000000000000"), "surplus", "surplus-o1")]


async def test_enforce_a_buyer_with_no_known_home_books_no_surplus_and_the_order_still_opens(world, enforce, caplog):
    await put(world, "o1", escrow="100", home=None)
    world.serve([row("t1", "o1", credited="103")])
    with caplog.at_level(logging.WARNING, logger=ep.logger.name):
        assert await sweep(world) == 1
    assert await credits(world) == [] and any("no known home registry" in r.getMessage() for r in caplog.records)


async def test_off_and_shadow_book_no_surplus_shadow_counts_and_names_it(world, monkeypatch, caplog):
    await put(world, "o1", escrow="100")
    world.serve([row("t1", "o1", credited="103")])
    assert await sweep(world) == 1 and await credits(world) == [] and world.teg.calls == []         # off: nothing read, nothing booked
    monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", "shadow")
    await put(world, "o2", escrow="100")
    world.serve([row("t2", "o2", credited="104")])
    before = count(ep._SURPLUS, "shadow", "open")
    with caplog.at_level(logging.WARNING, logger=ep.logger.name):
        assert await sweep(world) == 1
    assert await credits(world) == [] and count(ep._SURPLUS, "shadow", "open") == before + 1
    assert any("shadow" in r.getMessage() and "o2" in r.getMessage() and "beyond its escrow" in r.getMessage() for r in caplog.records)
    await sweep(world)
    assert count(ep._SURPLUS, "shadow", "open") == before + 1, "named once per order"


async def test_enforce_the_surplus_counts_in_the_reserve_at_once(world, enforce, monkeypatch):
    """A gateway that holds only what two orders need less the first one's surplus opens the first and leaves the second for later: the
    surplus is owed back, so it is no float for the order behind it."""
    monkeypatch.setenv("EXCHANGE_PASSPORT_RESERVE_REPAT", "true")
    world.gw.balance = Decimal("200")
    await put(world, "o1", escrow="100", age_min=50)
    await put(world, "o2", escrow="100", age_min=40, buyer="did:theprotocol:rosa.example:buyer-2")
    world.serve([row("t1", "o1", credited="150"), row("t2", "o2", credited="100", sender="did:theprotocol:rosa.example:buyer-2")])
    assert await sweep(world) == 1
    assert funded(world) == ["ord-o1:dep"] and (await status(world, "o2"))[0] == "funding"
    assert amounts(await credits(world)) == [(BUYER, D("50.000000000000000000"), "surplus", "surplus-o1")]


async def test_enforce_the_surplus_is_reserved_only_when_the_repat_reserve_is_on(world, enforce):
    """The reserve is one switch's decision, in this cycle and in the next ones: with it off the sweep reserves nothing for a credit it
    booked, exactly as it reserves nothing for any other credit still owed."""
    world.gw.balance = Decimal("200")
    await put(world, "o1", escrow="100", age_min=50)
    await put(world, "o2", escrow="100", age_min=40, buyer="did:theprotocol:rosa.example:buyer-2")
    world.serve([row("t1", "o1", credited="150"), row("t2", "o2", credited="100", sender="did:theprotocol:rosa.example:buyer-2")])
    assert await sweep(world) == 2 and funded(world) == ["ord-o1:dep", "ord-o2:dep"]


# ── surplus after the open ──────────────────────────────────────────────────────────────────────────────────────────────
async def test_late_a_send_after_the_open_is_booked_for_what_no_earlier_credit_holds(world, enforce):
    await put(world, "o1", escrow="100")
    world.serve([row("t1", "o1", credited="103")])
    assert await sweep(world) == 1
    assert await late_surplus(world) == 0 and len(await credits(world)) == 1               # nothing new arrived
    world.serve([row("t1", "o1", credited="103"), row("t2", "o1", credited="2")])
    assert await late_surplus(world) == 1
    assert await late_surplus(world) == 0, "the same total books nothing twice"
    world.serve([row("t1", "o1", credited="103"), row("t2", "o1", credited="2"), row("t3", "o1", credited="1.25")])
    assert await late_surplus(world) == 1
    got = amounts(await credits(world))
    assert got == [(BUYER, D("3.000000000000000000"), "surplus", "surplus-o1"),
                   (BUYER, D("2.000000000000000000"), "surplus", "surplus-o1-late-105"),
                   (BUYER, D("1.250000000000000000"), "surplus", "surplus-o1-late-106.25")]
    assert sum(c[1] for c in got) == D("106.25") - D("100"), "arrived = escrow + every credit"


async def test_the_account_names_units_nobody_has_booked_yet_and_the_units_of_a_never_opened_order(world, enforce):
    await put(world, "o1", escrow="100")
    world.serve([row("t1", "o1", credited="103")])
    assert await sweep(world) == 1
    assert (await account(world, "o1", "105"))["unaccounted"] == D("2"), "a top-up that arrived and no pass has read yet"
    world.serve([row("t1", "o1", credited="103"), row("t2", "o1", credited="2")])
    assert await late_surplus(world) == 1
    assert (await account(world, "o1", "105"))["unaccounted"] == D("0")
    world.gw.balance = Decimal("0")
    await put(world, "o2", escrow="100")
    world.serve([row("t9", "o2", credited="60")])
    assert await expire(world) == 1
    await age(world)
    assert await late(world) == 1
    got = await account(world, "o2", "60", ["t9"])
    assert got["opened"] is False and got["unfunded"] == D("60") and got["unaccounted"] == D("0")
    assert (await account(world, "o2", "60"))["unaccounted"] == D("60"), "without the transfer it names, the credit is not found"


async def test_enforce_two_overlapping_surplus_bookings_for_one_order_book_one_after_the_other(world, enforce):
    """The late total is in the credit's ref, so two passes with different totals would both pass the ref's uniqueness; the lock per order
    makes the second read what the first booked (8 then 2, never 8 and 10 against a surplus of 10)."""
    import asyncio
    from types import SimpleNamespace
    await put(world, "o1", escrow="100", status="open", age_min=30)
    order = SimpleNamespace(id="o1", agent_did=BUYER, escrow_amount=D("100"), payer_did=None)
    async with world.maker() as db1, world.maker() as db2:
        assert await ep.book_surplus(db1, order, D("108"), "late") == D("8")                   # not committed: it holds the order's lock
        second = asyncio.ensure_future(ep.book_surplus(db2, order, D("110"), "late"))
        await asyncio.sleep(0.6)
        assert not second.done(), "the second waits for the first"
        await db1.commit()
        assert await asyncio.wait_for(second, 10) == D("2")
        await db2.commit()
    got = amounts(await credits(world))
    assert got == [(BUYER, D("8.000000000000000000"), "surplus", "surplus-o1-late-108"),
                   (BUYER, D("2.000000000000000000"), "surplus", "surplus-o1-late-110")]


async def test_late_an_order_opened_before_enforce_books_its_whole_surplus_under_the_late_ref(world, monkeypatch):
    await put(world, "o1", escrow="100")
    assert await sweep(world) == 1                                                       # off: opened by the pool
    monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", "enforce")
    world.serve([row("t1", "o1", credited="104")])
    assert await late_surplus(world) == 1
    assert amounts(await credits(world)) == [(BUYER, D("4.000000000000000000"), "surplus", "surplus-o1-late-104")]


async def test_late_the_pass_reads_only_the_orders_that_are_open(world, enforce):
    await put(world, "o1", escrow="100", status="open", age_min=30)                       # opened, recent: read
    await put(world, "o2", escrow="100", status="open", age_min=60 * 25)                  # opened more than 24 hours ago: not read
    await put(world, "o3", escrow="100", status="cancelled", reason=ep.PASSPORT_STALE_REASON, age_min=30)   # never opened: the other pass's
    await put(world, "o4", escrow="100", status="funding", age_min=30)                    # not opened yet: the sweep's
    await put(world, "o5", escrow="100", status="cancelled", reason="cancelled by the buyer", age_min=30)  # ended after it opened: its refund's
    await put(world, "o6", escrow="100", status="cancelled", reason="delisted", age_min=30)  # ended before it opened: no escrow moved to measure against
    await put(world, "o7", escrow="100", status="partial", age_min=30)                    # opened, part filled: read
    world.serve([row(f"t{i}", f"o{i}", credited="110") for i in range(1, 8)])
    assert await late_surplus(world) == 2
    assert sorted(c[6] for c in await credits(world)) == ["surplus-o1-late-110", "surplus-o7-late-110"]


async def test_late_shadow_only_says_what_it_would_book(world, shadow, caplog):
    await put(world, "o1", escrow="100", status="open", age_min=30)
    world.serve([row("t1", "o1", credited="104")])
    before = count(ep._SURPLUS, "shadow", "late")
    with caplog.at_level(logging.WARNING, logger=ep.logger.name):
        assert await late_surplus(world, "shadow") == 0
    assert await credits(world) == [] and count(ep._SURPLUS, "shadow", "late") == before + 1


async def test_late_a_read_that_fails_books_nothing_and_the_next_pass_books_it(world, enforce):
    await put(world, "o1", escrow="100", status="open", age_min=30)
    world.serve([row("t1", "o1", credited="104")], boom=fr.ReadFailed("the TEG answered HTTP 503"))
    assert await late_surplus(world) == 0 and await credits(world) == []
    world.serve([row("t1", "o1", credited="104")])
    ep._LATE_SURPLUS_CURSOR[0] = None
    assert await late_surplus(world) == 1


async def test_the_expiry_runs_the_late_surplus_pass_on_its_own_every_five_minutes_at_most(world, enforce):
    await put(world, "o1", escrow="100", status="open", age_min=30)
    world.serve([row("t1", "o1", credited="104")])
    ep._LATE_SURPLUS_LAST[0] = 0.0
    await expire(world)
    assert [c[6] for c in await credits(world)] == ["surplus-o1-late-104"]
    world.serve([row("t1", "o1", credited="104"), row("t2", "o1", credited="1")])
    await expire(world)
    assert len(await credits(world)) == 1, "throttled: the pass ran a moment ago"
    ep._LATE_SURPLUS_LAST[0] = time.monotonic() - ep.LATE_ARRIVAL_EVERY_SEC - 1
    await expire(world)
    assert len(await credits(world)) == 2


# ── a walletless buyer's holder ─────────────────────────────────────────────────────────────────────────────────────────
async def test_enforce_the_holders_send_funds_the_order_and_the_surplus_goes_back_to_the_holder(world, enforce):
    await put(world, "o1", escrow="100")
    await payer(world, "o1")
    world.serve([row("t1", "o1", credited="103", sender=HOLDER)])
    assert await sweep(world) == 1
    assert amounts(await credits(world)) == [(HOLDER, D("3.000000000000000000"), "surplus", "surplus-o1")]
    assert (await credits(world))[0][1] == HOME, "with the buyer's home registry"


async def test_enforce_a_send_from_the_holder_funds_nothing_for_an_order_that_named_no_payer(world, enforce):
    """F8's gap, as it stands for an order whose relay named nobody: the holder's send is not counted and nothing is booked."""
    await put(world, "o1", escrow="100")
    world.serve([row("t1", "o1", credited="103", sender=HOLDER)])
    assert await sweep(world) == 0 and (await status(world, "o1"))[0] == "funding"
    assert await expire(world) == 1 and await credits(world) == []


async def test_enforce_a_named_payer_that_sent_nothing_gets_nothing(world, enforce):
    await put(world, "o1", escrow="100")
    await payer(world, "o1")
    world.serve([row("t9", "o1", credited="103", sender=STRANGER), row("t8", "other", credited="103", sender=HOLDER)])
    assert await sweep(world) == 0 and (await status(world, "o1"))[0] == "funding"
    assert await expire(world) == 1
    await age(world)
    assert await late(world) == 0 and await credits(world) == [], "nothing the TEG did not record as sent by the buyer or the payer for this reference"


async def test_enforce_the_buyers_own_send_still_counts_when_a_payer_is_named(world, enforce):
    await put(world, "o1", escrow="100")
    await payer(world, "o1")
    world.serve([row("t1", "o1", credited="100", sender=BUYER)])
    assert await sweep(world) == 1 and await credits(world) == []


async def test_enforce_part_paid_by_the_holder_and_cancelled_books_back_to_the_holder(world, enforce):
    world.gw.balance = Decimal("0")
    await put(world, "o1", escrow="100")
    await payer(world, "o1")
    world.serve([row("t1", "o1", credited="60", sender=HOLDER)])
    assert await expire(world) == 1
    await age(world)
    assert await late(world) == 1
    assert [(c[0], c[1], c[3], c[4], c[6]) for c in await credits(world)] == [(HOLDER, HOME, D("60.000000000000000000"), "unfunded", "unfunded-t1")]


@pytest.mark.parametrize("mode, owner", [("enforce", HOLDER), ("shadow", BUYER), (None, BUYER)])
async def test_the_refund_of_what_an_order_left_is_owed_to_the_payer_in_enforce_and_to_the_buyer_otherwise(world, monkeypatch, mode, owner):
    from agentvault_registry.services import exchange_service as svc
    if mode:
        monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", mode)
    for oid, named in (("o1", True), ("o2", False)):
        await put(world, oid, escrow="100", status="cancelled", reason="cancelled by the buyer", age_min=30)
        if named:
            await payer(world, oid)

    async def move(src, dst, amount, kind, key):
        world.gw.moves.append((src, dst, Decimal(str(amount)), kind, key))
        return {"ok": True}
    monkeypatch.setitem(vars(svc.mover), "move", move)   # not setattr: its undo leaves the bound method on the instance, past which a later test's patch of the class never reaches
    async with world.maker() as db:
        assert await svc.refund_terminal_buys(db) == 2
    assert {c[6]: c[0] for c in await credits(world)} == {"refund-o1": owner, "refund-o2": BUYER}
    assert all(c[1] == HOME and c[4] == "refund" for c in await credits(world))


# ── the relay: the payer and the rule ─────────────────────────────────────────────────────────────────────────────────────
PEER = "spiffe://rosa.example/registry/rosa-registry"


async def relay(w, payer_did, mode, monkeypatch, buyer=BUYER, rule=RULE, price="10", ref=None):
    from decimal import Decimal as _D

    async def participant(db, did, dev_card_env=None):
        await db.execute(text("INSERT INTO exchange_participants (agent_did, home_registry, verification_source, compliance_status, market_maker) "
                              "VALUES (:d, :h, 'dev_card', 'verified', false) ON CONFLICT (agent_did) DO NOTHING"), {"d": did, "h": HOME})

    async def gateway(db):
        return ep.GATEWAY_DID

    async def venue_open(db):
        return None

    async def stated(self, timeout=None):
        if rule is None:
            raise fr.ReadFailed("the TEG answered HTTP 404")
        return dict(rule)
    monkeypatch.setattr(ep, "ensure_foreign_participant", participant)
    monkeypatch.setattr(ep, "ensure_gateway", gateway)
    monkeypatch.setattr(ep.svc, "_require_venue_open", venue_open)
    monkeypatch.setattr(Teg, "cross_fee_rule", stated, raising=False)
    if mode:
        monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", mode)
    async with w.maker() as db:
        await db.execute(text("UPDATE exchange_listings SET status='trading', approved=true WHERE id='L1'"))
        await db.commit()
    async with w.maker() as db:
        body = {"agent_did": buyer, "listing": "L1", "side": "buy", "qty": 2, "price": price, "dev_card": None}
        if payer_did is not None:
            body["payer_did"] = payer_did
        if ref is not None:
            body["order_ref"] = ref
        out = await ep.accept_federated_order(db, PEER, body)
        stored = (await db.execute(text("SELECT payer_did FROM exchange_orders WHERE id = :i"), {"i": out["order_id"]})).scalar()
    return out, stored


async def test_a_relay_made_again_under_its_reference_answers_the_same_order(world, monkeypatch):
    """92-UK2: the home registry lost the answer and relays again. Another reference, or none, is another order."""
    first, _ = await relay(world, None, "off", monkeypatch, ref="a1" * 12)
    again, _ = await relay(world, None, "off", monkeypatch, ref="a1" * 12)
    other, _ = await relay(world, None, "off", monkeypatch, ref="b2" * 12)
    unnamed, _ = await relay(world, None, "off", monkeypatch)
    assert again["order_id"] == first["order_id"] and again["required_amount"] == first["required_amount"], (first, again)
    assert len({first["order_id"], other["order_id"], unnamed["order_id"]}) == 3


async def test_a_reference_whose_order_ended_or_moved_on_makes_no_second_send(world, monkeypatch):
    """A cancelled order's reference is free again; an order that is already open is refused, so the home sends nothing."""
    first, _ = await relay(world, None, "off", monkeypatch, ref="c3" * 12)
    async with world.maker() as db:
        await db.execute(text("UPDATE exchange_orders SET status = 'cancelled' WHERE id = :i"), {"i": first["order_id"]})
        await db.commit()
    second, _ = await relay(world, None, "off", monkeypatch, ref="c3" * 12)
    assert second["order_id"] != first["order_id"]
    async with world.maker() as db:
        await db.execute(text("UPDATE exchange_orders SET status = 'open' WHERE id = :i"), {"i": second["order_id"]})
        await db.commit()
    with pytest.raises(ep.PassportError) as said:
        await relay(world, None, "off", monkeypatch, ref="c3" * 12)
    assert said.value.status_code == 409 and second["order_id"] in str(said.value.detail)


async def test_enforce_a_relay_naming_an_account_of_the_relaying_registry_keeps_the_payer(world, monkeypatch):
    out, stored = await relay(world, HOLDER, "enforce", monkeypatch)
    assert stored == HOLDER and out["receive_fee_rule"] == RULE and out["required_amount"] == "20.000000000000000000"


@pytest.mark.parametrize("bad", ["did:theprotocol:asia.example:someone", "did:theprotocol:legacy-no-issuer", "not-a-did", "did:theprotocol:rosa.example:" + "x" * 120])
async def test_enforce_a_payer_that_is_not_of_the_relaying_registry_refuses_the_relay_before_an_order_exists(world, monkeypatch, bad):
    with pytest.raises(ep.PassportError) as e:
        await relay(world, bad, "enforce", monkeypatch)
    assert e.value.status_code == 422
    async with world.maker() as db:
        assert (await db.execute(text("SELECT count(*) FROM exchange_orders"))).scalar() == 0


async def test_enforce_a_payer_equal_to_the_buyer_is_no_payer(world, monkeypatch):
    out, stored = await relay(world, BUYER, "enforce", monkeypatch)
    assert stored is None


async def test_shadow_keeps_an_acceptable_payer_and_drops_an_unacceptable_one_with_a_count(world, monkeypatch):
    before_named, before_dropped = count(ep._PAYER, "shadow", "named"), count(ep._PAYER, "shadow", "dropped")
    out, stored = await relay(world, HOLDER, "shadow", monkeypatch)
    assert stored == HOLDER and out["receive_fee_rule"] == RULE
    out, stored = await relay(world, "did:theprotocol:asia.example:someone", "shadow", monkeypatch)
    assert stored is None and out["order_id"]
    assert count(ep._PAYER, "shadow", "named") == before_named + 1 and count(ep._PAYER, "shadow", "dropped") == before_dropped + 1


async def test_off_reads_no_payer_states_no_rule_and_asks_the_teg_nothing(world, monkeypatch):
    out, stored = await relay(world, HOLDER, None, monkeypatch)
    assert stored is None and "receive_fee_rule" not in out and world.teg.calls == []


async def test_an_old_relay_without_the_key_behaves_as_f8_in_every_mode(world, monkeypatch):
    for mode in ("shadow", "enforce"):
        out, stored = await relay(world, None, mode, monkeypatch)
        assert stored is None and out["order_id"]


async def test_the_fee_rule_is_kept_a_minute_and_the_last_answer_ten_when_the_teg_cannot_be_read(world, monkeypatch):
    out, _ = await relay(world, None, "enforce", monkeypatch)
    assert out["receive_fee_rule"] == RULE
    out, _ = await relay(world, None, "enforce", monkeypatch, rule=None)
    assert out["receive_fee_rule"] == RULE, "the minute's cache"
    ep._FEE_RULE[0] -= ep.FEE_RULE_CACHE_SEC + 1
    out, _ = await relay(world, None, "enforce", monkeypatch, rule=None)
    assert out["receive_fee_rule"] == RULE, "the last answer stands for ten minutes"
    ep._FEE_RULE[0] -= ep.FEE_RULE_STALE_SEC
    out, _ = await relay(world, None, "enforce", monkeypatch, rule=None)
    assert "receive_fee_rule" not in out, "and no rule at all after that: it is not guessed"


async def test_a_rule_outside_the_bounds_is_not_stated(world, monkeypatch):
    out, _ = await relay(world, None, "enforce", monkeypatch, rule={"rate_pct": "55", "places": 6, "rounding": "ROUND_HALF_EVEN"})
    assert "receive_fee_rule" not in out
