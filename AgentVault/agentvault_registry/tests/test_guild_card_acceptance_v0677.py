"""V0677 77-A6 (order gwo_6d3fa0333a4819650fe65a3f; DESIGN_2026-11-25_AGREED_TESTS.md part A6): the room's Guild card carries the
order's agreed test, its kind and where it stands, from the order's own copy (acceptance_kind, acceptance_state, written by
services/acceptance with each test event); every test event is an order event, so the card follows it. An order with none: no key."""
from __future__ import annotations

import inspect

from agentvault_registry.services import chat_live_cards as lc
from agentvault_registry.services import guild_live_card as glc

ORDER = {"id": "gwo_a6card00000000000000000", "title": "Index the ledger", "status": "submitted", "bounty": "10", "currency": "ECU"}


def test_the_card_carries_the_orders_test_and_none_without_one():
    card = lc.guild_order_card({**ORDER, "acceptance_kind": "schema", "acceptance_state": "failed"}, [], bid_count=1)
    assert card["data"]["acceptance"] == {"kind": "schema", "state": "failed"}
    assert lc.validate_guild_live(card["data"]) is None
    assert "acceptance" not in lc.guild_order_card(ORDER, [], bid_count=0)["data"]
    assert "acceptance" not in lc.guild_order_card({**ORDER, "acceptance_kind": "schema", "acceptance_state": "rumoured"}, [], bid_count=0)["data"]
    for state in lc.ACCEPTANCE_STATES:
        data = lc.guild_order_card({**ORDER, "acceptance_kind": "ci", "acceptance_state": state}, [], bid_count=0)["data"]
        assert data["acceptance"]["state"] == state and lc.validate_guild_live(data) is None


def test_a_card_with_a_malformed_test_is_refused():
    base = lc.guild_order_card(ORDER, [], bid_count=0)["data"]
    for bad in ("schema", {"kind": "schema"}, {"kind": "poem", "state": "passed"}, {"kind": "schema", "state": "passed", "by": "me"},
                {"kind": "schema", "state": "won"}):
        assert lc.validate_guild_live({**base, "acceptance": bad}), bad


def test_the_card_reads_the_orders_copy():
    src = inspect.getsource(glc.render)
    assert "acceptance_kind, acceptance_state" in src
