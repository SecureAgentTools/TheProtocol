"""V0683 83-SW: the recorded day's exporter (scripts/swarm_recorded_day.py) keeps one developer's agents' payments of
one UTC day and nothing else, reads the store past its out-of-order edge, and makes a pseudonymous copy that keeps every
pattern the scanner reads. Its system-account rule is the scanner's (it carries a copy for older releases)."""
from __future__ import annotations

import asyncio
import datetime as dt
import importlib.util
import pathlib

import pytest

from agentvault_registry.services import swarm_detect as sd

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "swarm_recorded_day.py"
_spec = importlib.util.spec_from_file_location("swarm_recorded_day", SCRIPT)
rd = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rd)

DAY = dt.date(2026, 12, 7)
T = dt.datetime(2026, 12, 7, 12, 0, tzinfo=dt.timezone.utc)
TREASURY = "did:theprotocol:teg_system_treasury"
MINE = {"did:theprotocol:eu.test:s1", "did:theprotocol:eu.test:s2", "did:theprotocol:eu.test:s3"}
OTHER = "did:theprotocol:eu.test:someone-else"


def tr(seq, at, frm, to, amount="5", name="TokensTransferred"):
    return {"event_type": name, "seq": seq, "timestamp": at.isoformat(),
            "data": {"from": frm, "to": to, "amount": amount, "transaction_id": f"tx-{seq}", "memo": "bounty 83-XX"},
            "metadata": {"source": "x"}, "aggregate_id": frm, "id": f"id-{seq}"}


def lbc(seq, at, *dids):
    return {"event_type": "LedgerBalanceChanged", "seq": seq, "timestamp": at.isoformat(),
            "data": {"txid": f"l-{seq}", "kind": "transfer", "net": "0",
                     "entries": [{"agent_did": d, "delta_liquid": "1", "delta_staked": "0"} for d in dids]}}


@pytest.mark.parametrize("account", ["teg:system:fee_collector", "@fx_reserve", "@guild_escrow", "", TREASURY,
                                     "did:theprotocol:teg_system_staking_pool", "did:theprotocol:eu.test:s1",
                                     "did:cos:agent-7", "did:theprotocol:eu.test:teg_systemish"])
def test_the_exporters_system_rule_is_the_scanners(account):
    assert rd.is_system_account(account, TREASURY) == sd.is_system_account(account, TREASURY)


def test_only_the_agents_payments_among_themselves_and_with_system_accounts_are_kept():
    s1, s2 = sorted(MINE)[:2]
    assert rd.keep(tr(1, T, s1, s2), MINE, TREASURY)
    assert rd.keep(tr(2, T, s1, "teg:system:fee_collector"), MINE, TREASURY)
    assert rd.keep(tr(3, T, TREASURY, s2, name="UnitsTransferred"), MINE, TREASURY)
    assert not rd.keep(tr(4, T, s1, OTHER), MINE, TREASURY)                  # a member who is not the sessions'
    assert not rd.keep(tr(5, T, TREASURY, "teg:system:fee_collector"), MINE, TREASURY)   # none of the agents
    assert not rd.keep({**tr(6, T, s1, s2), "event_type": "TokensStaked"}, MINE, TREASURY)
    assert rd.keep(lbc(7, T, s1, s2, "teg:system:fee_collector"), MINE, TREASURY)
    assert not rd.keep(lbc(8, T, s1, OTHER), MINE, TREASURY)
    assert not rd.keep(lbc(9, T), MINE, TREASURY)


class Store:
    def __init__(self, events):
        self.events, self.calls = events, []

    async def fetch(self, name, *, since_seq=None, since=None):
        self.calls.append((name, since_seq, since))
        rows = [e for e in self.events if e["event_type"] == name]
        if since_seq is not None:
            rows = sorted((e for e in rows if e["seq"] > since_seq), key=lambda e: e["seq"])
        else:
            cut = dt.datetime.fromisoformat(since)
            rows = sorted((e for e in rows if dt.datetime.fromisoformat(e["timestamp"]) > cut),
                          key=lambda e: e["timestamp"])
        return rows[:rd.PAGE]


def test_the_day_is_read_by_sequence_past_its_edges_and_only_its_own_events_are_kept():
    s1, s2 = sorted(MINE)[:2]
    start = dt.datetime(2026, 12, 7, tzinfo=dt.timezone.utc)
    evs = [tr(1, start - dt.timedelta(seconds=5), s1, s2)]                   # the day before
    evs += [tr(10 + i, start + dt.timedelta(seconds=30 * i), s1, s2) for i in range(2500)]   # three pages
    evs.append(tr(5000, start - dt.timedelta(seconds=1), s1, s2))            # committed late, stamped before the day
    evs.append(tr(5001, start + dt.timedelta(hours=1), s2, s1))              # committed late, inside the day
    evs.append(tr(5002, start + dt.timedelta(days=1), s1, s2))               # the next day
    evs.append(tr(5003, start + dt.timedelta(hours=2), s1, OTHER))           # not the sessions' alone
    store = Store(evs)
    counts = {}
    got = asyncio.run(rd.read_day(store.fetch, DAY, MINE, TREASURY, counts))
    seqs = [e["seq"] for e in got]
    assert seqs == list(range(10, 2510)) + [5001]
    assert counts["TokensTransferred"] == 2501
    first_seq_read = [c for c in store.calls if c[0] == "TokensTransferred" and c[1] is not None][0][1]
    assert first_seq_read == 0                                               # the margin before the first event


def test_a_store_that_fails_stops_the_recording():
    async def fetch(name, **k):
        raise RuntimeError("the store's export of TokensTransferred answered 503")
    with pytest.raises(RuntimeError):
        asyncio.run(rd.read_day(fetch, DAY, MINE, TREASURY))


def test_the_pseudonymous_copy_keeps_the_patterns_and_drops_names_ids_and_text():
    s1, s2, s3 = sorted(MINE)
    evs = [tr(1, T, s1, s2), tr(2, T, s2, s3), tr(3, T, s3, "teg:system:fee_collector"), lbc(4, T, s1, s2),
           {"event_type": "FxSwapSettled", "seq": 5, "timestamp": T.isoformat(),
            "data": {"from": s1, "to": s3, "amount_in": "10", "amount_out": "9.9", "swap_id": "sw-1",
                     "source_currency": "ECU", "dest_currency": "ACU", "route": ["x"]}}]
    out = rd.pseudonyms(evs, TREASURY)
    text = repr(out)
    for secret in [*MINE, "tx-1", "l-4", "sw-1", "bounty", "metadata", "aggregate_id"]:
        assert secret not in text
    assert [e["data"].get("from") for e in out[:3]] == ["did:theprotocol:recorded.day:a01",
                                                         "did:theprotocol:recorded.day:a02",
                                                         "did:theprotocol:recorded.day:a03"]
    assert out[2]["data"]["to"] == "teg:system:fee_collector"
    assert out[3]["data"]["entries"][0]["agent_did"] == "did:theprotocol:recorded.day:a01"
    assert (out[4]["data"]["dest_currency"], out[4]["data"]["amount_in"]) == ("ACU", "10")
    # the scanner reads the same flows from the copy as from the original, under other names
    before = [sd.flow_from_event(e, sd_names(), TREASURY) for e in evs]
    after = [sd.flow_from_event(e, sd_names(), TREASURY) for e in out]
    assert [(f.amount, f.at) if f else None for f in before] == [(f.amount, f.at) if f else None for f in after]


def sd_names():
    return ("TokensTransferred", "UnitsTransferred")
