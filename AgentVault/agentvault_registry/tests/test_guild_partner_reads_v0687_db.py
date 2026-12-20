"""V0687 87-TG on a REAL PostgreSQL: what this registry says of Guild work whose worker is on another network to the pages that show it.

  - every list of orders, an order's own read, its bids and the work desk name the worker's network; work inside this network names none;
  - a delivered order says that only an administrator can end it from the moment its worker can not be paid any more, with the reason, and not
    before; an order of this network never asks;
  - the preview of a ruling names the network the worker's part goes to, and none when nothing goes there;
  - the partners page counts the awarded work that is not paid yet on either side's board, and a side that could not be read is no number;
  - the card in the order's room is drawn again when a payment did not go through and when a bid ended with its treaty.

The world: tests/_treaty_guild.py. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import os
from decimal import Decimal

import pytest

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.core.mainframe_gate import require_mainframe_only  # noqa: E402
from agentvault_registry.routers import work_items as desk_routes  # noqa: E402
from agentvault_registry.security import get_current_developer_optional  # noqa: E402
from agentvault_registry.services import dispute_settlement, guild_cross_root, guild_live_card  # noqa: E402
from tests import _treaty_guild as g  # noqa: E402
from tests._treaty_guild import BFTD, BTD, NEIGHBOUR, THEIRS, WORKER, guild_world  # noqa: E402,F401
from tests.test_a2a_cross_root_v0686_db import frame, mk, world  # noqa: E402,F401  (fixtures)
from tests.test_guild_partner_money_v0687_db import SILENT, _their_time_is_over, _they_sever, _we_sever, credits  # noqa: E402

D = Decimal
PARTNERS = "/api/v1/admin/federation/partners"
REFRESH_SOON = guild_live_card.refresh_soon          # the world answers for it: no order of its other tests names a room


async def _at_home(w) -> str:
    """An order awarded to an agent of this registry."""
    oid = await g.post(w)
    mine = (await g.here(w, "POST", f"/api/v1/guild/orders/{oid}/bids", {"price": 8}, agent=NEIGHBOUR))["bid_id"]
    await g.award(w, oid, mine)
    return oid


async def _detail(w, oid: str) -> dict:
    return await g.here(w, "GET", f"/api/v1/guild/orders/{oid}")


async def test_every_list_of_orders_names_the_workers_network(guild_world, monkeypatch):
    w = guild_world
    there, here = await g.awarded(w), await _at_home(w)
    named = {there: BTD, here: None}
    for path in ("/api/v1/guild/orders?status_filter=awarded", "/api/v1/guild/mine", "/api/v1/guild/owned", "/api/v1/admin/guild/orders"):
        rows = (await g.here(w, "GET", path))["orders"]
        assert {r["id"]: r["worker_home_root"] for r in rows} == named, path
    read = await _detail(w, there)
    assert (read["order"]["cross_root"]["home_root"], read["bids"][0]["home_root"], read["bids"][0]["home_registry_url"]) == (BTD, BTD, THEIRS)
    read = await _detail(w, here)
    assert (read["order"]["cross_root"], read["bids"][0]["home_root"]) == (None, None)

    async def _reader():
        async with w.mk() as db:
            return await db.get(models.Developer, g.ADMIN)
    monkeypatch.setenv("WORK_ITEMS_ENABLED", "true")
    w.app.include_router(desk_routes.router)
    w.app.dependency_overrides[get_current_developer_optional] = _reader
    items = {i["order_id"]: i["parties"]["provider"] for i in (await g.here(w, "GET", "/api/v1/work-items?scope=mine"))["items"]}
    assert items[there]["did"] == WORKER and items[there]["home"]["network"] == BTD and items[there]["home"]["here"] is False
    assert items[here]["home"]["here"] is True and "network" not in items[here]["home"], "work inside this network reads as before"


@pytest.mark.parametrize("ends, why", [
    (_we_sever, f"the room kept for it has ended (the treaty with {BTD} is severed)"),
    (_they_sever, f"the room kept for it has ended (closed by the ledger of {BFTD}: the treaty with its frame has ended here)"),
    (_their_time_is_over, f"the treaty with {BTD} ended at ")])
async def test_delivered_work_says_from_when_on_only_an_administrator_can_end_it(guild_world, ends, why):
    w = guild_world
    undone, done, argued = await g.awarded(w), await g.delivered(w), await g.disputed(w)

    async def says(oid):
        order = (await _detail(w, oid))["order"]
        return order.get("waits_for_administrator", "not asked")
    assert [await says(o) for o in (undone, done, argued)] == ["not asked", None, None], "while its room can pay the worker"
    await ends(w)
    for oid in (done, argued):
        assert (await says(oid)).startswith(why), await says(oid)
    await g.sweep(w)
    assert [await says(o) == "not asked" for o in (undone, done, argued)] == [True, False, False], "undelivered work ended by itself"
    await g.end_held(w, done, "returned")
    assert await says(done) == "not asked" and (await g.order(w, done))["status"] == "cancelled"


async def test_delivered_work_without_any_room_says_so(guild_world):
    w = guild_world
    oid = await g.delivered(w)
    await g.sql(w, "DELETE FROM cross_root_reservations WHERE reference = :o", o=oid)
    assert (await _detail(w, oid))["order"]["waits_for_administrator"] == "no room is kept for it on the worker's home ledger"


async def test_delivered_work_inside_this_network_asks_nobody(guild_world):
    w = guild_world
    oid = await _at_home(w)
    await g.here(w, "POST", f"/api/v1/guild/orders/{oid}/submit", {"deliverable": {"text": "done"}}, agent=NEIGHBOUR)
    asked = len(w.theirs.asked)
    order = (await _detail(w, oid))["order"]
    assert order["status"] == "submitted" and "waits_for_administrator" not in order and len(w.theirs.asked) == asked


async def test_the_preview_of_a_ruling_names_the_network_the_workers_part_goes_to(guild_world, monkeypatch):
    w = guild_world
    oid = await g.disputed(w)

    async def money(share):
        async with w.mk() as db:
            record = (await db.execute(select(models.Dispute).where(models.Dispute.guild_order_id == oid))).scalars().one()
            return (await dispute_settlement.preview(db, record, "DISMISSED", D(share)))["money"]
    shown = await money("0.6")
    assert (shown["moves"], D(shown["worker_gets"]), D(shown["poster_gets"])) == (True, D(6), D(4))
    assert (shown["worker_home"], shown["worker_network"]) == (THEIRS, BTD)
    shown = await money("0")
    assert (shown["worker_home"], shown["worker_network"]) == (None, None), "nothing goes there"
    monkeypatch.setenv("TREATY_GUILD_MODE", "off")
    shown = await money("0.6")
    assert shown["moves"] is False and "TREATY_GUILD_MODE" in shown["why"] and (await g.reservation(w, oid)).last_refusal is None, "only looked at"


async def _counted(w) -> dict:
    w.app.dependency_overrides[require_mainframe_only] = lambda: None
    (treaty,) = (await g.here(w, "GET", PARTNERS))["opt_ins"]
    return treaty["guild_work"]


async def test_the_partners_page_counts_the_work_of_both_sides(guild_world):
    w = guild_world

    def theirs(**entry):
        w.own.peers = [{"trust_domain": BFTD, "cap": "500", "used": "0", **entry}]

    def held(act):
        return {"reservation_id": f"crr_{act}", "act": act, "payee_did": NEIGHBOUR, "amount": "5", "placed_at": "2026-12-19T12:00:00+00:00"}
    assert await _counted(w) == {"here": 0, "there": 0}
    first = await g.awarded(w)
    await g.awarded(w)
    await _at_home(w)
    theirs(open=[held("guild"), held("a2a"), held("guild"), held("guild")])
    assert await _counted(w) == {"here": 2, "there": 3}, "orders of this network and payments of another act are no Guild work of the treaty"
    await g.submit(w, first)
    await g.verify(w, first)
    assert await _counted(w) == {"here": 1, "there": 3}, "paid work is over"
    theirs(open=None, error="the moves could not be read")
    assert await _counted(w) == {"here": 1, "there": None}, "a list that could not be read is no number"
    theirs()
    assert await _counted(w) == {"here": 1, "there": 0}, "a ledger that keeps no reservations yet holds none"
    w.own.silent = SILENT
    assert await _counted(w) == {"here": 1, "there": None}, "nor is one that does not answer"
    async with w.mk() as db:
        assert (await guild_cross_root.count_here(db, BTD), await guild_cross_root.count_here(db, "another.example.com")) == (1, 0)


async def test_delivered_work_is_counted_until_an_administrator_ended_it(guild_world):
    w = guild_world
    oid = await g.delivered(w)
    await g.awarded(w)
    await g.severed_here(w)
    await g.sweep(w)
    assert (await g.order(w, oid))["status"] == "submitted" and await _counted(w) == {"here": 1, "there": 0}, "undelivered work is over with the treaty"
    await g.end_held(w, oid, "returned")
    assert await _counted(w) == {"here": 0, "there": 0}


async def test_work_whose_payment_nobody_knows_is_still_counted(guild_world):
    w = guild_world
    oid = await g.delivered(w)
    credits(w, SILENT, SILENT, SILENT)
    await g.verify(w, oid, status=502)
    assert (await g.order(w, oid))["status"] == "settling" and (await _counted(w))["here"] == 1


async def test_the_rooms_card_follows_a_payment_that_did_not_go_through_and_a_bid_that_ended(guild_world, monkeypatch):
    w = guild_world
    drawn = []

    async def _drawn(order_id, seq):
        drawn.append((order_id, seq))
    monkeypatch.setattr(guild_live_card, "refresh", _drawn)
    monkeypatch.setattr(guild_live_card, "refresh_soon", REFRESH_SOON)

    async def card(oid):
        """What the card says now, and whether it was asked for after the order's newest event."""
        async with w.mk() as db:
            db.add(models.Conversation(id="room", kind="room", created_by_ptype="agent", created_by_id=g.POSTER))
            await db.flush()
            await db.execute(text("UPDATE guild_work_orders SET announce_conversation_id = 'room' WHERE id = :o"), {"o": oid})
            data = (await guild_live_card.render(db, oid))["card"]["data"]
            newest = (await db.execute(text("SELECT max(seq) FROM guild_order_events WHERE order_id = :o"), {"o": oid})).scalar_one()
        return data["status"], data["bids"], (oid, newest) in drawn

    oid = await g.delivered(w)
    w.theirs.cap = D("4")                                    # the worker's network lowered its cap since the award
    await g.verify(w, oid, status=409)
    assert await g.kinds(w, oid) == ["posted", "bid", "awarded", "submitted", "settling", "payout_failed"]
    assert await card(oid) == ("submitted", 1, True)

    open_to_all = await g.post(w)
    await g.bid(w, open_to_all)
    await g.here(w, "POST", f"/api/v1/guild/orders/{open_to_all}/bids", {"price": 8}, agent=NEIGHBOUR)
    assert await card(open_to_all) == ("open", 2, True)
    await g.severed_here(w)
    await g.sweep(w)
    assert (await g.kinds(w, open_to_all))[-1] == "bid_withdrawn" and await card(open_to_all) == ("open", 1, True)
