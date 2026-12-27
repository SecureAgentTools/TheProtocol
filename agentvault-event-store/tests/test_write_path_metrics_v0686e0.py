"""86-E0 (ES-0): the event store's write path is measured: the batch transaction, the write step, the pool's checkout wait
and the consumer's lag.

WHY THIS EXISTS. The event store design (sessionlogs2026/handins_v0686/86-ES_DESIGN.md) ties every "when do we change
something" to a number, and the write path had none: the HTTP histogram's first bucket is 0.1 s (every write passes it),
the consumer's batch transaction, the insert, the pool's wait and the consumer's lag were not timed at all. Each series
below is read by a trigger of that design (the batch p95 against 250 ms, the lag against 5 s, the insert p95 as the table
grows, the pool wait).

What these tests pin, each against the real function with a fake database or broker:
  - a committed batch observes its transaction once, and its bulk insert once, with real durations; a batch that FAILS
    observes neither (it is redelivered, and must not read as a fast one); a batch whose rows were all duplicates still did a
    transaction and is observed;
  - the single-event write (the append route without Kafka) observes its add and commit as step=direct;
  - the pool: a checkout that has to wait for a free connection is observed with the wait, a free one with microseconds, and
    the store's engine really uses the timing pool class (the sizing defaults are pinned by
    test_pool_defaults_under_max_connections.py);
  - after a committed batch the consumer observes each record's age per topic and sets the records behind;
  - the append route observes its publish step, after the broker's acknowledgement and never on a failed publish (source);
  - the consumer calls the lag read right after the commit, and never from inside the failure path (source);
  - a metric that cannot be written never fails a batch;
  - the five series carry the names the design and the hand-in give.

No real database or broker: the session, the broker and the lockdown row are fakes. Run: python -m pytest tests/test_write_path_metrics_v0686e0.py -q
"""
import asyncio
import ast
import os
import sys
import threading
import time
from collections import namedtuple
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://ci:ci@127.0.0.1:1/ci")

from prometheus_client import REGISTRY, generate_latest  # noqa: E402

TP = namedtuple("TP", "topic partition")


def _sample(name, **labels):
    return REGISTRY.get_sample_value(name, labels or None) or 0.0


class _Delta:
    """The change in a series between now and later (the registry is process-wide and tests share it)."""

    def __init__(self, name, **labels):
        self.name, self.labels = name, labels
        self.before = _sample(name, **labels)

    def __call__(self):
        return _sample(self.name, **self.labels) - self.before


# ---------------------------------------------------------------------------- fakes for the batch transaction

class _Result:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return self._rows


class FakeSession:
    """The consumer's session: the advisory locks and the bulk insert answer after their own delay, as a database does."""

    def __init__(self, inserted, insert_delay=0.03, commit_delay=0.06, insert_error=None, lock_delay=0.04):
        self.inserted, self.insert_delay, self.commit_delay, self.insert_error = inserted, insert_delay, commit_delay, insert_error
        self.lock_delay, self.lock_calls = lock_delay, 0
        self.sync_session = SimpleNamespace(autoflush=True)
        self.committed = self.rolled_back = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def execute(self, stmt, params=None):
        if "pg_advisory_xact_lock" in str(stmt):
            self.lock_calls += 1
            await asyncio.sleep(self.lock_delay)     # taking a lock a busy batch waits for costs time too
            return _Result([])
        await asyncio.sleep(self.insert_delay)
        if self.insert_error:
            raise self.insert_error
        return _Result(self.inserted)

    async def commit(self):
        await asyncio.sleep(self.commit_delay)
        self.committed = True

    async def rollback(self):
        self.rolled_back = True


def _event(key, n=0):
    return {
        "id": f"00000000-0000-0000-0000-{n:012d}", "event_type": "LedgerBalanceChanged", "aggregate_id": f"ledger-{key}",
        "aggregate_type": "Ledger", "idempotency_key": key, "source_service": "teg", "version": 1,
        "timestamp": "2026-12-14T10:00:00+00:00", "metadata": {},
        "data": {"txid": n, "net": "0", "kind": "transfer", "entries": [
            {"agent_did": f"did:a{n}", "delta_liquid": "-1", "delta_staked": "0"},
            {"agent_did": f"did:b{n}", "delta_liquid": "1", "delta_staked": "0"}]},
    }


def _row(ev):
    return SimpleNamespace(
        id=ev["id"], event_type=ev["event_type"], aggregate_id=ev["aggregate_id"], aggregate_type=ev["aggregate_type"],
        data=ev["data"], event_metadata=ev["metadata"], timestamp=datetime(2026, 12, 14, 10, tzinfo=timezone.utc),
        version=1, source_service="teg", idempotency_key=ev["idempotency_key"])


@pytest.fixture()
def consumer(monkeypatch):
    from src.services import kafka_consumer
    from src.services import lockdown_state

    async def unlocked(*a, **kw):
        return False

    monkeypatch.setattr(lockdown_state.GLOBAL_LOCKDOWN, "is_locked", unlocked)

    fallback = []

    async def process_message(ed):
        fallback.append(ed)
        return None

    monkeypatch.setattr(kafka_consumer, "_process_message", process_message)
    kafka_consumer._fallback_calls = fallback
    return kafka_consumer


def _use_session(monkeypatch, session):
    from src.database import connection
    monkeypatch.setattr(connection, "AsyncSessionLocal", lambda: session)


def test_red_a_committed_batch_observes_its_transaction_and_its_insert(consumer, monkeypatch):
    events = [_event("k1", 1), _event("k2", 2)]
    session = FakeSession([_row(e) for e in events])
    _use_session(monkeypatch, session)
    txn = _Delta("eventstore_kafka_batch_transaction_seconds_count")
    txn_sum = _Delta("eventstore_kafka_batch_transaction_seconds_sum")
    ins = _Delta("eventstore_write_step_seconds_count", step="insert")
    ins_sum = _Delta("eventstore_write_step_seconds_sum", step="insert")

    stored = asyncio.run(consumer._process_batch(events))

    assert len(stored) == 2 and session.committed
    assert txn() == 1 and ins() == 1, "one batch is one transaction and one insert"
    # the transaction holds every lock statement it issued, the insert and the commit; the insert alone only the insert
    assert session.lock_calls >= 1
    expected = session.lock_calls * session.lock_delay + session.insert_delay + session.commit_delay
    assert txn_sum() >= expected - 0.015, f"the transaction starts at its first statement and ends after the commit: {txn_sum()} of {expected}"
    # the insert step holds neither a lock statement nor the commit: beside it the transaction still has time for all of them. Compared with
    # the transaction's own time, not with a clock bound: a busy machine stretches both
    beside = session.lock_calls * session.lock_delay + session.commit_delay
    assert 0.025 <= ins_sum() <= txn_sum() - beside + 0.015, f"the insert step is the insert statement alone: {ins_sum()} of {txn_sum()}"


def test_red_a_failed_batch_observes_neither(consumer, monkeypatch):
    events = [_event("k3", 3)]
    session = FakeSession([], insert_error=RuntimeError("deadlock detected"))
    _use_session(monkeypatch, session)
    txn = _Delta("eventstore_kafka_batch_transaction_seconds_count")
    ins = _Delta("eventstore_write_step_seconds_count", step="insert")

    asyncio.run(consumer._process_batch(events))

    assert session.rolled_back and not session.committed
    assert consumer._fallback_calls == events, "the failure path still redelivers per event, as before"
    assert txn() == 0 and ins() == 0, "a batch that failed must not read as a fast one"
    # THE CONTROL: the same fake, without the error, is observed (so the zero above is the failure, not a dead probe)
    ok = FakeSession([_row(events[0])])
    _use_session(monkeypatch, ok)
    asyncio.run(consumer._process_batch(events))
    assert txn() == 1 and ins() == 1


def test_red_a_batch_of_redelivered_keys_still_did_a_transaction(consumer, monkeypatch):
    events = [_event("dup", 4), _event("dup", 4)]            # the same key twice, and the insert stores nothing (ON CONFLICT)
    session = FakeSession([])
    _use_session(monkeypatch, session)
    txn = _Delta("eventstore_kafka_batch_transaction_seconds_count")
    batches = _Delta("eventstore_kafka_consumer_batches_total")

    stored = asyncio.run(consumer._process_batch(events))

    assert stored == [] and session.committed
    assert txn() == 1, "a transaction that locked, inserted and committed is a transaction, stored or not"
    assert batches() == 0, "the existing batch counter still counts only batches that stored something"


def test_red_a_metric_that_cannot_be_written_never_fails_a_batch(consumer, monkeypatch):
    events = [_event("k5", 5)]
    session = FakeSession([_row(events[0])])
    _use_session(monkeypatch, session)

    class Broken:
        def observe(self, *a, **kw):
            raise OSError("metrics directory full")

        def labels(self, **kw):
            return self

    # the consumer takes both series by name from the metric module (raising=True: on the base the names do not exist)
    monkeypatch.setattr(consumer, "KAFKA_BATCH_TRANSACTION_SECONDS", Broken())
    monkeypatch.setattr(consumer, "WRITE_STEP_SECONDS", Broken())

    stored = asyncio.run(consumer._process_batch(events))
    assert len(stored) == 1 and session.committed and not session.rolled_back, "a broken metric failed the batch"


# ---------------------------------------------------------------------------- the single-event write

def test_red_the_single_event_write_observes_its_add_and_commit_as_direct(monkeypatch):
    from src.services import event_store as es
    from src.services import lockdown_state
    from src.models.events import Event

    async def unlocked(*a, **kw):
        return False

    monkeypatch.setattr(lockdown_state.GLOBAL_LOCKDOWN, "is_locked", unlocked)
    monkeypatch.setattr(es, "DOUBLE_ENTRY_ENABLED", False)

    class Db:
        def __init__(self):
            self.committed = False

        async def execute(self, stmt):
            return SimpleNamespace(scalar_one_or_none=lambda: None)

        def add(self, obj):
            pass

        async def commit(self):
            await asyncio.sleep(0.03)
            self.committed = True

    db = Db()
    n = _Delta("eventstore_write_step_seconds_count", step="direct")
    s = _Delta("eventstore_write_step_seconds_sum", step="direct")
    ev = Event(id="00000000-0000-0000-0000-000000000009", event_type="TokensIssued", aggregate_id="did:x",
               aggregate_type="Agent", data={}, metadata={}, timestamp=datetime(2026, 12, 14, tzinfo=timezone.utc),
               version=1, source_service="test", idempotency_key="direct-1")

    out = asyncio.run(es.EventStore(db).append_event(ev))

    assert out.idempotency_key == "direct-1" and db.committed
    assert n() == 1 and s() >= 0.025, (n(), s())


# ---------------------------------------------------------------------------- the pool

def test_red_a_checkout_that_waits_for_a_connection_is_observed_with_its_wait():
    from sqlalchemy.pool import QueuePool
    from src.database.connection import TimedCheckoutMixin

    class Raw:
        def rollback(self):
            pass

        def close(self):
            pass

    class Pool(TimedCheckoutMixin, QueuePool):
        pass

    pool = Pool(lambda: Raw(), pool_size=1, max_overflow=0, timeout=5)
    n = _Delta("eventstore_db_pool_checkout_seconds_count")
    s = _Delta("eventstore_db_pool_checkout_seconds_sum")

    first = pool.connect()                    # takes the only connection
    t0 = time.perf_counter()
    threading.Timer(0.3, first.close).start()   # and gives it back after 0.3 s
    second = pool.connect()                   # waits for it
    waited = time.perf_counter() - t0
    second.close()

    assert n() == 2, "both checkouts are observed"
    assert waited >= 0.25, waited
    assert s() >= 0.25, f"the wait was not in the series: sum {s()}"
    # THE CONTROL: a checkout that finds a free connection is quick, so the sum above is the wait and not the setup
    n2, s2 = _Delta("eventstore_db_pool_checkout_seconds_count"), _Delta("eventstore_db_pool_checkout_seconds_sum")
    pool.connect().close()
    assert n2() == 1 and s2() < 0.1


def test_red_the_stores_engine_uses_the_timing_pool():
    from sqlalchemy.pool import AsyncAdaptedQueuePool
    from src.database import connection

    pool = connection.engine.pool
    assert isinstance(pool, connection.TimedAsyncAdaptedQueuePool)
    assert isinstance(pool, AsyncAdaptedQueuePool), "the timing class still pools as before"
    assert (pool.size(), pool._max_overflow) == (connection._pool_size, connection._max_overflow)


# ---------------------------------------------------------------------------- the lag

def _msgs(topic, offsets, age_s):
    now_ms = time.time() * 1000.0
    return TP(topic, 0), [SimpleNamespace(offset=o, timestamp=now_ms - age_s * 1000.0) for o in offsets]


def test_red_a_committed_batch_observes_each_records_age_and_the_records_behind(consumer):
    tp, msgs = _msgs("theprotocol.events.financial", [100, 101, 102], age_s=3.0)

    class Consumer:
        def highwater(self, tp_):
            return 110            # the broker holds up to offset 109

    n = _Delta("eventstore_kafka_consumer_lag_seconds_count", topic="theprotocol.events.financial")
    s = _Delta("eventstore_kafka_consumer_lag_seconds_sum", topic="theprotocol.events.financial")

    consumer._observe_lag({tp: msgs}, Consumer())

    assert n() == 3
    assert 8.5 <= s() <= 10.5, f"three records of about 3 s each: {s()}"
    assert _sample("eventstore_kafka_consumer_lag_records", topic="theprotocol.events.financial") == 7   # 110 - 103


def test_red_the_lag_read_survives_a_consumer_that_knows_no_high_water_mark(consumer):
    tp, msgs = _msgs("theprotocol.events.system", [5], age_s=0.2)

    class Consumer:
        def highwater(self, tp_):
            return None

    n = _Delta("eventstore_kafka_consumer_lag_seconds_count", topic="theprotocol.events.system")
    consumer._observe_lag({tp: msgs}, Consumer())
    assert n() == 1

    class Raising:
        def highwater(self, tp_):
            raise RuntimeError("no such partition")

    consumer._observe_lag({tp: msgs}, Raising())     # never raises into the consume loop


def _consume_loop_source():
    tree = ast.parse((ROOT / "src" / "services" / "kafka_consumer.py").read_text())
    return next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "_consume_loop")


def test_red_the_consume_loop_reads_the_lag_right_after_the_commit_and_not_in_the_failure_path():
    loop = _consume_loop_source()
    seq = [ast.unparse(n.value) for n in ast.walk(loop) if isinstance(n, ast.Expr)]
    assert "await consumer.commit()" in seq, "the consumer commits after the batch"
    assert "_observe_lag(batch, consumer)" in seq, "the lag is read after a committed batch"
    body = next(n for n in ast.walk(loop) if isinstance(n, ast.Try) and any(
        isinstance(x, ast.Expr) and ast.unparse(x) == "await consumer.commit()" for x in n.body))
    stmts = [ast.unparse(x) for x in body.body]
    assert stmts.index("_observe_lag(batch, consumer)") == stmts.index("await consumer.commit()") + 1
    handler = " ".join(ast.unparse(h) for h in body.handlers)
    assert "_observe_lag" not in handler, "a failed batch is not a lag reading"


def test_red_the_append_route_observes_its_publish_after_the_ack_and_not_on_a_failed_publish():
    tree = ast.parse((ROOT / "src" / "routers" / "events.py").read_text())
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "append_event")
    pub = next(n for n in ast.walk(fn) if isinstance(n, ast.Try) and any(
        "publisher.publish(event_dict)" in ast.unparse(x) for x in n.body))
    stmts = [ast.unparse(x) for x in pub.body]
    i_pub = next(i for i, t in enumerate(stmts) if t == "await publisher.publish(event_dict)")
    assert any("WRITE_STEP_SECONDS.labels(step='publish')" in t for t in stmts[i_pub + 1:]), "no observation after the acknowledgement"
    assert any(t.startswith("_t_pub = time.perf_counter()") for t in stmts[:i_pub]), "the clock starts before the publish"
    assert "WRITE_STEP_SECONDS" not in " ".join(ast.unparse(h) for h in pub.handlers), "a failed publish was observed"
    seen = [n for n in ast.walk(fn) if isinstance(n, ast.Name) and n.id == "WRITE_STEP_SECONDS"]
    assert len(seen) == 1, f"the route observes its publish exactly once, read {len(seen)} uses"


# ---------------------------------------------------------------------------- the names

def test_red_the_series_carry_the_names_the_design_gives():
    text = generate_latest().decode()
    for name, kind in (
        ("eventstore_kafka_batch_transaction_seconds", "histogram"),
        ("eventstore_write_step_seconds", "histogram"),
        ("eventstore_db_pool_checkout_seconds", "histogram"),
        ("eventstore_kafka_consumer_lag_seconds", "histogram"),
        ("eventstore_kafka_consumer_lag_records", "gauge"),
    ):
        assert f"# TYPE {name} {kind}" in text, name
    # the buckets the order asks for: the batch transaction 5 ms to 2.5 s, the write step finer than the HTTP histogram's 0.1 s
    from src import metrics_exporter as m
    assert m.KAFKA_BATCH_TRANSACTION_SECONDS._upper_bounds[0] == 0.005
    assert m.KAFKA_BATCH_TRANSACTION_SECONDS._upper_bounds[-2] == 2.5
    assert m.WRITE_STEP_SECONDS._upper_bounds[0] <= 0.001 and 0.1 in m.WRITE_STEP_SECONDS._upper_bounds
