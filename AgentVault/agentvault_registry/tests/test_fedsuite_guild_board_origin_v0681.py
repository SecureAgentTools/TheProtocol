"""V0681 80-GB: the federation suite's network-board check judges each direction of the pair, and only the pair.

EU's MCP tester run of 2026-12-01 03:05Z (archive 20261201T031139Z_..._a9cefc857d1c4251.json) failed
`guild_network_board_surfaces_remote_orders_with_origin_currency` after 13 tries: the check took the FIRST row on
sandbox-A's network board that sandbox-A's own list lacked, and that row was Sandbox Gallery's demo order
(gwo_6f216d43, "Tag the spring catalogue (demo)", SBXG), a third peer the board lists before Sandbox Beta. Its origin is
in neither frame's list, so the check had nothing to compare and polled to the end of its budget. The board itself was
right (Gallery's order in Gallery's unit). The check now compares, per direction, the peer's open orders with the
viewer's board, and counts rows from outside the pair without comparing them.

These drive the check through a one-attempt rig with canned MCP answers in the run's shape.
"""
from __future__ import annotations

import asyncio
import os
import re

import pytest

from agentvault_registry.api_tests.federation_suite.rig import AssertionResult, PreconditionUnmet
from agentvault_registry.api_tests.federation_suite.tests import test_guild_contracts_disputes as T


@pytest.fixture(autouse=True)
def _leave_a_current_event_loop():
    yield
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())


def _o(oid, cur, host=None):
    o = {"id": oid, "currency": cur, "status": "open", "title": f"order {oid}"}
    if host:
        o["host_name"] = host
    return o


GALLERY = _o("gwo_6f216d436eb4", "SBXG", "sandbox-g")
A_OWN = [_o(f"gwo_a{i}", "SBXA") for i in range(4)]
B_OWN = [_o(f"gwo_b{i}", "SBXB") for i in range(7)]


def _on_board(orders, host):
    return [dict(o, host_name=host) for o in orders]


class _Mcp:
    def __init__(self, answers):
        self.answers = answers

    async def call(self, tool, args):
        return self.answers[tool]


class _Rig:
    """assert_within runs the predicate ONCE; each frame's MCP answers are canned."""

    def __init__(self, frames):
        self.frames = frames
        self.budget = None

    def mcp(self, label):
        return _Mcp(self.frames[label])

    async def assert_within(self, *, budget_sec, predicate, description, poll_interval_sec=1.0, capture_state=None):
        self.budget = budget_sec
        ok = await predicate()
        return AssertionResult(passed=bool(ok), description=description, budget_sec=budget_sec, elapsed_sec=0.0,
                               polling_attempts=1, last_state=capture_state() if capture_state else None)


def _frames(a_local, a_board, b_local, b_board):
    return {"sandbox-A": {"guildListOrders": {"orders": a_local}, "guildNetworkBoard": {"orders": a_board, "peers_polled": 5}},
            "sandbox-B": {"guildListOrders": {"orders": b_local}, "guildNetworkBoard": {"orders": b_board, "peers_polled": 5}}}


def _run(frames):
    rig = _Rig(frames)
    return asyncio.run(T.test_guild_remote_orders(rig)), rig


def test_the_runs_shape_passes_and_counts_gallerys_order_without_comparing_it():
    """EU's 2026-12-01 run: Gallery's order first on sandbox-A's board, then Beta's; Alpha's orders and Gallery's on
    sandbox-B's. Red on 6073f7fd5 ("remote order has no origin row to compare currency against"); green now."""
    r, _ = _run(_frames(A_OWN, [GALLERY] + _on_board(B_OWN, "Sandbox Beta"),
                        B_OWN, _on_board(A_OWN, "Sandbox Alpha") + [GALLERY]))
    assert r.passed, r.last_state
    dirs = r.last_state["directions"]
    assert dirs["sandbox-B -> sandbox-A"]["reached"] == 7 and dirs["sandbox-A -> sandbox-B"]["reached"] == 4
    seen = {(x["seen_on"], x["id"], x["host"], x["currency"]) for x in r.last_state["outside_pair"]}
    assert seen == {(v, GALLERY["id"], "sandbox-g", "SBXG") for v in ("sandbox-A", "sandbox-B")}
    assert r.last_state["measured"] == 2


def test_an_order_shown_in_the_viewers_currency_is_red():
    """The §FOREIGNACT defect the check exists for: Beta's order on Alpha's board in Alpha's unit."""
    shown = _on_board(B_OWN, "Sandbox Beta")
    shown[3] = dict(shown[3], currency="SBXA")
    r, _ = _run(_frames(A_OWN, shown, B_OWN, _on_board(A_OWN, "Sandbox Alpha")))
    assert r.passed is False
    d = r.last_state["directions"]["sandbox-B -> sandbox-A"]
    assert d["mismatched"] == [{"id": "gwo_b3", "on_board": "SBXA", "at_origin": "SBXB"}]
    assert "differs from its origin" in r.last_state["verdict"]


def test_an_order_on_the_board_with_no_currency_is_red():
    shown = _on_board(A_OWN, "Sandbox Alpha")
    shown[0] = dict(shown[0], currency=None)
    r, _ = _run(_frames(A_OWN, _on_board(B_OWN, "Sandbox Beta"), B_OWN, shown))
    assert r.passed is False and r.last_state["directions"]["sandbox-A -> sandbox-B"]["mismatched"]


def test_a_peer_whose_open_orders_never_reach_the_board_is_red_even_beside_a_third_peers_order():
    """Before 80-GB a board showing only a third peer's order read as a missing origin; a board showing nothing
    remote at all read as NOT MEASURED. Both now name the direction that does not reach."""
    r, _ = _run(_frames(A_OWN, [GALLERY], B_OWN, _on_board(A_OWN, "Sandbox Alpha")))
    assert r.passed is False
    assert "sandbox-B -> sandbox-A: none of the peer's 7 open orders is on this board" in r.last_state["verdict"]
    r, _ = _run(_frames(A_OWN, [], B_OWN, _on_board(A_OWN, "Sandbox Alpha")))
    assert r.passed is False and "none of the peer's 7" in r.last_state["verdict"]


def test_one_direction_with_no_peer_order_is_not_measured_and_the_other_is_judged():
    r, _ = _run(_frames([], _on_board(B_OWN, "Sandbox Beta") + [GALLERY], B_OWN, [GALLERY]))
    assert r.passed, r.last_state
    dirs = r.last_state["directions"]
    assert dirs["sandbox-A -> sandbox-B"]["verdict"] == "not measured: the peer has no open order"
    assert r.last_state["measured"] == 1


def test_no_order_on_either_frame_is_a_named_skip():
    with pytest.raises(PreconditionUnmet) as e:
        _run(_frames([], [GALLERY], [], [GALLERY]))
    assert "no guild order posted on either frame" in str(e.value)


def test_the_budget_covers_the_boards_cache_and_one_dial():
    """The reason for 45 s, read from the board's own code: the board answers from a cache of `total_seconds() < N`
    seconds and dials each peer with `cfg["timeout"] = M`; the budget must cover one full cache turn, one dial and two
    polls (2 s apart). Fails, rather than passing by not looking, when those lines are not found."""
    import agentvault_registry
    src = open(os.path.join(os.path.dirname(agentvault_registry.__file__), "routers", "guild.py"), encoding="utf-8").read()
    body = src[src.index('@router.get("/api/v1/guild/network-board"'):]
    ttl = re.search(r'_net_cache\["at"\]\)\.total_seconds\(\) < (\d+(?:\.\d+)?)', body)
    dial = re.search(r'cfg\["timeout"\] = (\d+(?:\.\d+)?)', body)
    assert ttl and dial, "the network board's cache or dial timeout is no longer where this check reads it"
    need = float(ttl.group(1)) + float(dial.group(1)) + 2 * 2.0
    _, rig = _run(_frames(A_OWN, _on_board(B_OWN, "Sandbox Beta"), B_OWN, _on_board(A_OWN, "Sandbox Alpha")))
    assert rig.budget == T._BOARD_BUDGET_SEC >= need, (rig.budget, need)
