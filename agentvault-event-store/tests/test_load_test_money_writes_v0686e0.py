"""86-E0 (ES-0): the money-write load test's driver runs only against the restored copy, and sends only events that net to zero.

The driver (scripts/load_test_money_writes.py) feeds the store's own batch code at rising rates. What these tests pin, with no
database and no broker:
  - it REFUSES a database that carries no `e0_copy_marker` table (a live store has none), before it spawns any worker or writes
    anything, and refuses a copy whose supply delta is not 0 before the run;
  - every event it generates nets to zero (a net-zero transfer in the TEG outbox's shape, two entries or three with the fee
    collector), is keyed, and a seeded generator repeats itself, so the copy's supply delta stays 0;
  - its quantile helpers read a histogram the way Prometheus does (the same interpolation, the +Inf bucket answering the last
    finite bound), so the store's own series and the client-side timings can be compared.

Run: python -m pytest tests/test_load_test_money_writes_v0686e0.py -q   (in the store image, with pytest)
"""
import asyncio
import importlib.util
import os
import random
import sys
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://ci:ci@127.0.0.1:1/ci")


def _driver():
    spec = importlib.util.spec_from_file_location("load_test_money_writes", ROOT / "scripts" / "load_test_money_writes.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


D = _driver()


def test_every_generated_event_nets_to_zero_and_is_keyed():
    rnd = random.Random(7)
    accounts = [f"did:a{i}" for i in range(300)]
    senders = accounts[:100]
    seen_keys, three, hot = set(), 0, 0
    for n in range(2000):
        ev = D.make_event("t", n, accounts, senders, rnd)
        entries = ev["data"]["entries"]
        assert len(entries) in (2, 3)
        assert sum(Decimal(e["delta_liquid"]) for e in entries) == 0, entries
        assert all(e["delta_staked"] == "0" for e in entries)
        assert ev["event_type"] == "LedgerBalanceChanged" and ev["idempotency_key"] == ev["aggregate_id"]
        assert ev["idempotency_key"] not in seen_keys
        seen_keys.add(ev["idempotency_key"])
        assert ev["data"]["kind"] == "transfer" and Decimal(ev["data"]["net"]) == 0
        three += len(entries) == 3
        hot += any(e["agent_did"] in D.HOT_ACCOUNTS for e in entries)
        sender, receiver = entries[0]["agent_did"], entries[1]["agent_did"]
        assert sender != receiver
        assert sender in senders
    assert 400 < three < 900, f"about a third carry the fee collector: {three}"
    assert hot >= three, "the hot system accounts sit in every three-entry event and in some others"


def test_the_generator_repeats_itself_for_a_seed():
    accounts = [f"did:a{i}" for i in range(50)]
    a = [D.make_event("r", n, accounts, accounts[:20], random.Random(3))["data"]["entries"] for n in range(5)]
    b = [D.make_event("r", n, accounts, accounts[:20], random.Random(3))["data"]["entries"] for n in range(5)]
    assert a == b


def test_histogram_quantile_reads_like_prometheus():
    buckets = {0.1: 10, 0.5: 60, 1.0: 90, float("inf"): 100}
    assert D.hist_quantile(buckets, 0.5) == pytest.approx(0.1 + 0.4 * (50 - 10) / (60 - 10))
    assert D.hist_quantile(buckets, 0.95) == 1.0, "a rank in the +Inf bucket answers the last finite bound"
    assert D.hist_quantile({0.1: 0, float("inf"): 0}, 0.5) is None
    assert D.quantile([1.0, 2.0, 3.0, 4.0], 0.5) == 2.5 and D.quantile([], 0.5) is None
    assert D.quantile(list(map(float, range(101))), 0.95) == pytest.approx(95.0)


class FakeSession:
    def __init__(self, marker):
        self.marker = marker

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        if "e0_copy_marker" in sql:
            if self.marker is None:
                raise RuntimeError('relation "e0_copy_marker" does not exist')
            return SimpleNamespace(scalar_one_or_none=lambda: self.marker)
        return SimpleNamespace(scalar_one=lambda: 0)


def _run_orchestrate(monkeypatch, marker, delta):
    from src.database import connection
    spawned = []
    monkeypatch.setattr(connection, "AsyncSessionLocal", lambda: FakeSession(marker))
    monkeypatch.setattr(D.subprocess, "Popen", lambda *a, **k: spawned.append(a) or (_ for _ in ()).throw(AssertionError("a worker was spawned")))

    async def supply_delta(session):
        return Decimal(delta), 0

    monkeypatch.setattr(D, "supply_delta", supply_delta)
    args = SimpleNamespace(ladder="10", extra="", seconds=1, warmup=0, workers=1, readers=0, batch_size=10, drain_max=1,
                           stop_after_trips=False, run="t", out=None)
    with pytest.raises(SystemExit) as e:
        asyncio.run(D.orchestrate(args))
    assert not spawned
    return e.value.code


def test_a_database_without_the_copy_marker_is_refused_before_anything_runs(monkeypatch, capsys):
    assert _run_orchestrate(monkeypatch, None, "0") == 3
    assert "e0_copy_marker" in capsys.readouterr().err


def test_a_copy_whose_supply_delta_is_not_zero_is_refused(monkeypatch, capsys):
    assert _run_orchestrate(monkeypatch, "a copy of sbx-alpha", "0.5") == 4
    assert "delta" in capsys.readouterr().err
