"""V0687 87-EV: the breakdown of the settlement position names what moved the units by the ledger's codes.

The breakdown counts the ledger's events by their `kind`, over the whole history, and every answer of this auditor is public: it
says one of the ledger's codes for each of them, whatever release stored the event (`treasury_other` for a reason that is no
code). These tests pin that in the latest answer, the history and the live socket, that every event stays counted and the sum
stays the position, and that the tables here are the ones the event store keeps for its own public stream.
"""
import asyncio
import importlib.util
import json
import os
import sqlite3

import pytest

# the fake database of the composition's reads, and an audit with every other source fixed
from test_transit_refresh_backs_off_v0686ab import TREE, _result_rows, main, world  # noqa: F401 (main and world are fixtures)

TYPED = "asked by Iris on the phone"
FRAME = {"id": "f1", "url": "http://store.invalid", "currency": "ECU"}
# what a store's events may say: reasons in words, the same code before two ids, a code, and the moves without a tag
STORED = [{"kind": f"treasury_{TYPED}", "events": 2, "net_to_balances": -7.5},
          {"kind": "treasury_guild_escrow", "events": 3, "net_to_balances": -3.0},
          {"kind": "treasury_allocation:a1", "events": 1, "net_to_balances": -0.5},
          {"kind": "treasury_allocation:b2", "events": 1, "net_to_balances": -0.25},
          {"kind": "transfer_settlement", "events": 9, "net_to_balances": 1.25},
          {"kind": f"treasury_rcv_{TYPED}", "events": 1, "net_to_balances": 2.0},
          {"kind": "treasury_Pilot float, second part", "events": 1, "net_to_balances": 13.0}]
SHOWN = [{"kind": "treasury_guild_escrow", "events": 3, "net_to_balances": -3.0},
         {"kind": "treasury_allocation", "events": 2, "net_to_balances": -0.75},
         {"kind": "transfer_settlement", "events": 9, "net_to_balances": 1.25},
         {"kind": "treasury_rcv_other", "events": 1, "net_to_balances": 2.0},
         {"kind": "treasury_other", "events": 3, "net_to_balances": 5.5}]


@pytest.fixture()
def lk(main):  # noqa: F811
    return main.ledger_kinds


@pytest.fixture()
def store():
    """The event store's own module of what its public stream withholds."""
    path = os.path.join(TREE, "..", "..", "agentvault-event-store", "src", "personal_ids.py")
    spec = importlib.util.spec_from_file_location("the_stores_personal_ids", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_tables_are_the_ones_the_event_store_keeps(lk, store):
    assert (lk.LEDGER_KINDS, lk.LEDGER_MOVERS, lk.LEDGER_REASONS) == (store.LEDGER_KINDS, store.LEDGER_MOVERS, store.LEDGER_REASONS)


@pytest.mark.parametrize("kind, told", [
    ("stake_lock", "stake_lock"), ("cross_teg_escrow_release", "cross_teg_escrow_release"), ("unknown", "unknown"),
    ("treasury_guild_escrow", "treasury_guild_escrow"), ("treasury_allocation:8f2a", "treasury_allocation"),
    (f"treasury_{TYPED}", "treasury_other"), (f"treasury_rcv_{TYPED}", "treasury_rcv_other"), (f"fee_dist_{TYPED}", "fee_dist_other"),
    (f"reward_{TYPED}", "reward_other"), (f"exchange_{TYPED}", "exchange_other"), ("treasury_", "treasury_other"),
    (TYPED, "other"), ("", "other"), (None, "other"), (7, "other")])
def test_a_kind_is_told_as_the_ledger_and_the_event_store_name_it(lk, store, kind, told):
    assert lk.ledger_kind(kind) == store.ledger_kind(kind) == told


def test_the_kinds_of_one_code_are_one_row_and_the_sum_stays(lk):
    shown = lk.breakdown(STORED)
    assert shown == SHOWN
    assert sum(r["events"] for r in shown) == sum(r["events"] for r in STORED)
    assert sum(r["net_to_balances"] for r in shown) == sum(r["net_to_balances"] for r in STORED) == 5.0


def test_a_breakdown_of_codes_stays_as_it_is_in_its_own_order(lk):
    rows = [{"kind": "stake_lock", "events": 4, "net_to_balances": 8.0}, {"kind": "treasury_manual", "events": 1, "net_to_balances": -2.0},
            {"kind": "transfer_settlement", "events": None, "net_to_balances": -1.0}]
    assert lk.breakdown(rows) is rows and lk.breakdown([]) == []


def test_the_balancing_line_counts_no_events_and_a_code_beside_it_does_not_give_it_any(lk):
    rows = [{"kind": f"treasury_{TYPED}", "events": 2, "net_to_balances": 1.0}, {"kind": "transfer_settlement", "events": None, "net_to_balances": -4.0}]
    assert lk.breakdown(rows) == [{"kind": "transfer_settlement", "events": None, "net_to_balances": -4.0},
                                  {"kind": "treasury_other", "events": 2, "net_to_balances": 1.0}]


class _Page:
    """A console's socket: it keeps what it is sent and leaves after the welcome."""

    def __init__(self, gone):
        self.sent, self.gone = [], gone

    async def accept(self):
        pass

    async def send_text(self, text):
        self.sent.append(text)

    async def receive_text(self):
        raise self.gone()


@pytest.fixture()
def audited(world, monkeypatch):  # noqa: F811
    """One audit of a ledger whose events hold typed reasons, recorded in the auditor's real database file."""
    m = world.main
    record = m.db.record_audit
    _result_rows(m, monkeypatch, world)
    monkeypatch.setattr(m.db, "record_audit", record)
    asyncio.run(m.db.init_db())
    world.store().rows = STORED
    world.result = asyncio.run(m._do_audit(FRAME))
    return world


def _breakdowns(answer):
    """Every breakdown in an answer, wherever it is."""
    if isinstance(answer, dict):
        for k, v in answer.items():
            yield from [v] if k == "transit_by_kind" else _breakdowns(v)
    elif isinstance(answer, list):
        for v in answer:
            yield from _breakdowns(v)


def test_every_public_answer_says_the_codes_and_the_sum_is_the_position(audited):
    m, page = audited.main, None

    async def ask():
        nonlocal page
        page = _Page(m.WebSocketDisconnect)
        await m.websocket_endpoint(page)
        return {"latest": await m.api_latest(mode=None), "history": await m.api_history(limit=200, frame=None, mode=None)}
    answers = asyncio.run(ask())
    answers["live"] = [json.loads(t) for t in page.sent]
    for name, answer in answers.items():
        found = list(_breakdowns(answer))
        assert found == [SHOWN], name
        assert TYPED not in json.dumps(answer) and "Pilot" not in json.dumps(answer), name
    comp = answers["latest"]["f1"]["extra_data"]["composition"]
    assert comp["reconciled"] is True and sum(r["net_to_balances"] for r in comp["transit_by_kind"]) == comp["transit_net"] == 5.0


def test_an_answer_kept_by_an_earlier_release_is_read_with_the_codes_and_stays_as_it_was_kept(audited):
    m = audited.main
    for extra in ({"composition": {"transit_net": 5.0, "transit_by_kind": STORED}}, {"composition": None}, {"solvency": None}, None, {"cut": "off"}):
        asyncio.run(m.db.record_audit(tokens_issued=1.0, total_circulating=1.0, delta=0.0, status="OK", response_ms=1, frame="f1", extra_data=extra))
    with sqlite3.connect(str(m.db.DB_PATH)) as file:        # a row that cannot be read as JSON is answered as it is
        file.execute("UPDATE audit_history SET extra_data = substr(extra_data, 1, 5) WHERE id = 6")
    rows = asyncio.run(m.api_history(limit=200, frame="f1", mode=None))
    assert [r["id"] for r in rows] == [6, 5, 4, 3, 2, 1] and rows[0]["extra_data"] == '{"cut'
    assert list(_breakdowns(rows)) == [SHOWN, SHOWN] and TYPED not in json.dumps(rows)
    with sqlite3.connect(str(m.db.DB_PATH)) as file:
        (kept,), = file.execute("SELECT extra_data FROM audit_history WHERE id = 2").fetchall()
    assert json.loads(kept)["composition"]["transit_by_kind"] == STORED, "what was kept is not rewritten"
