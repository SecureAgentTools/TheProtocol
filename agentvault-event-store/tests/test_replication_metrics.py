"""V0677 77-S2 (C): replication says how it is doing, per peer frame, in /metrics and in /projections/cross-frame-audit.

Before this order replication had no metric at all, and the cross-frame audit only counted copied rows: a peer whose
copy stopped, fell behind or kept failing to store looked the same as a healthy one (the seam's discovery, 2026-11-25).

  1. four series, labelled by the peer's frame id only:
       eventstore_replication_store_failures_total      batches fetched that could not be stored (the position stayed)
       eventstore_replication_position_seq              the peer seq the copy holds up to (the replication position)
       eventstore_replication_last_stored_batch_unixtime when a fetched batch was last stored
       eventstore_replication_lag_seconds               now minus the newest stored event's own timestamp
  2. one turn of the poll loop with the store failing counts a failure, keeps the position and reports the lag growing
     from the last stored event; with the store succeeding it reports the batch's top, the stored time and the lag;
  3. the rule for the per-peer facts (src/services/replication_facts.py, pure);
  4. /projections/cross-frame-audit gains a `replication` key per peer row (every existing key unchanged): the
     position and the newest event's time come from the peer row, which every worker reads; the failures and the
     stored time from what the polling worker shares in Redis (this worker's own when no REDIS_URL is set, null when
     Redis is set but cannot be read: a count nobody could read is not 0). No peer URL is published.

Run:  python tests/test_replication_metrics.py   (or python -m pytest on it)
Needs no database and no Redis: the session is a fake. DATABASE_URL only has to be set for the import (nothing connects).
"""
import asyncio
import importlib
import importlib.util
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]


def _import(name):
    os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@127.0.0.1:1/none")
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    return importlib.import_module(name)


def _facts_module():
    spec = importlib.util.spec_from_file_location("replication_facts", ROOT / "src" / "services" / "replication_facts.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _sample(name, frame):
    from prometheus_client import REGISTRY
    return REGISTRY.get_sample_value(name, {"frame": frame})


# ── 1. the series exist ─────────────────────────────────────────────────────────────────────────────────────────────

def test_the_four_series_exist_with_the_frame_label_only():
    m = _import("src.metrics_exporter")
    want = {
        "REPLICATION_STORE_FAILURES": "eventstore_replication_store_failures",
        "REPLICATION_POSITION": "eventstore_replication_position_seq",
        "REPLICATION_LAST_STORED_BATCH": "eventstore_replication_last_stored_batch_unixtime",
        "REPLICATION_LAG_SECONDS": "eventstore_replication_lag_seconds",
    }
    for attr, name in want.items():
        metric = getattr(m, attr, None)
        assert metric is not None, f"metrics_exporter has no {attr}"
        assert metric._name == name, (attr, metric._name)
        assert tuple(metric._labelnames) == ("frame",), (attr, metric._labelnames)


# ── 2. one turn of the poll loop sets them ─────────────────────────────────────────────────────────────────────────

def _one_turn(frame, store_answer, last_timestamp, events):
    from sqlalchemy.sql.dml import Update
    mod = _import("src.services.cross_frame_replicator")

    class _Row:
        status = "active"
        url = "https://peer.invalid"
        last_seq = 4

    _Row.last_timestamp = last_timestamp

    class _Result:
        def scalar_one_or_none(self):
            return _Row()

    class _Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def execute(self, stmt):
            return None if isinstance(stmt, Update) else _Result()

        async def commit(self):
            return None

    async def _fetch(url, since_seq=0):
        return events

    async def _store(frame_id, evs):
        return store_answer

    async def _stop(_seconds):
        raise asyncio.CancelledError()

    saved = (mod.async_session_maker, mod._fetch_remote_events, mod._store_foreign_events_bulk, asyncio.sleep)
    mod.async_session_maker = lambda: _Session()
    mod._fetch_remote_events = _fetch
    mod._store_foreign_events_bulk = _store
    asyncio.sleep = _stop
    try:
        async def _run():
            try:
                await mod._peer_poll_loop(frame)
            except asyncio.CancelledError:
                pass
        asyncio.run(_run())
    finally:
        mod.async_session_maker, mod._fetch_remote_events, mod._store_foreign_events_bulk, asyncio.sleep = saved


def _iso(dt):
    return dt.isoformat().replace("+00:00", "Z")


def test_a_failed_batch_is_counted_and_the_lag_keeps_growing():
    frame = "metrics-fail.invalid"
    before = _sample("eventstore_replication_store_failures_total", frame) or 0.0
    last_stored_event = datetime.now(timezone.utc) - timedelta(seconds=300)
    fresh = datetime.now(timezone.utc) - timedelta(seconds=5)
    _one_turn(frame, None, last_stored_event, [{"id": "a", "seq": 5, "timestamp": _iso(fresh)}])
    assert (_sample("eventstore_replication_store_failures_total", frame) or 0.0) == before + 1, "a failed batch is counted"
    assert _sample("eventstore_replication_position_seq", frame) == 4, "the position stays where it was"
    assert _sample("eventstore_replication_last_stored_batch_unixtime", frame) is None, "nothing was stored"
    lag = _sample("eventstore_replication_lag_seconds", frame)
    assert lag is not None and 295 <= lag <= 330, f"the lag counts from the last STORED event, not the fetched one: {lag}"


def test_a_stored_batch_sets_the_position_the_time_and_the_lag():
    frame = "metrics-ok.invalid"
    newest = datetime.now(timezone.utc) - timedelta(seconds=120)
    events = [{"id": "a", "seq": 5, "timestamp": _iso(newest - timedelta(seconds=10))},
              {"id": "b", "seq": 7, "timestamp": _iso(newest)}]
    t0 = time.time()
    _one_turn(frame, 2, None, events)
    assert _sample("eventstore_replication_position_seq", frame) == 7
    stored_at = _sample("eventstore_replication_last_stored_batch_unixtime", frame)
    assert stored_at is not None and t0 - 1 <= stored_at <= time.time() + 1, stored_at
    lag = _sample("eventstore_replication_lag_seconds", frame)
    assert lag is not None and 115 <= lag <= 150, lag
    assert _sample("eventstore_replication_store_failures_total", frame) in (None, 0.0)


# ── 3. the pure rule ───────────────────────────────────────────────────────────────────────────────────────────────

def test_lag_is_now_minus_the_newest_stored_event_and_unknown_without_one():
    f = _facts_module()
    now = datetime(2026, 11, 25, 12, 0, 0, tzinfo=timezone.utc)
    assert f.lag_seconds(now, now - timedelta(seconds=42)) == 42.0
    assert f.lag_seconds(now, None) is None, "no stored event: the lag is unknown, not 0"
    assert f.lag_seconds(now, datetime(2026, 11, 25, 11, 59, 0)) == 60.0, "a naive timestamp is UTC"


def test_peer_facts_null_what_could_not_be_read():
    f = _facts_module()
    now = datetime(2026, 11, 25, 12, 0, 0, tzinfo=timezone.utc)
    peers = [SimpleNamespace(frame_id="asia.example", status="active", last_seq=120, url="https://x.invalid",
                             last_timestamp=now - timedelta(seconds=60)),
             SimpleNamespace(frame_id="new.example", status="active", last_seq=0, url="https://y.invalid",
                             last_timestamp=None)]
    out = f.peer_facts(peers, {"asia.example": 3}, {"asia.example": now.timestamp() - 30}, now)
    assert out["asia.example"] == {"status": "active", "position_seq": 120,
                                   "newest_event_at": (now - timedelta(seconds=60)).isoformat(), "lag_seconds": 60.0,
                                   "last_stored_batch_at": (now - timedelta(seconds=30)).isoformat(),
                                   "store_failures": 3}, out["asia.example"]
    assert out["new.example"]["store_failures"] == 0 and out["new.example"]["lag_seconds"] is None
    assert out["new.example"]["last_stored_batch_at"] is None
    unread = f.peer_facts(peers, None, None, now)
    assert unread["asia.example"]["store_failures"] is None and unread["asia.example"]["last_stored_batch_at"] is None
    assert unread["asia.example"]["position_seq"] == 120, "the peer row's own facts do not depend on Redis"
    assert "url" not in str(out), "no peer URL is published"


# ── 4. the cross-frame audit carries them ───────────────────────────────────────────────────────────────────────────

class _R:
    def __init__(self, rows=(), first=None):
        self._rows, self._first = list(rows), first

    def all(self):
        return list(self._rows)

    def fetchall(self):
        return list(self._rows)

    def first(self):
        return self._first

    def scalars(self):
        return self


def _audit(peers):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from decimal import Decimal
    db_mod = _import("src.database.connection")
    projections = _import("src.routers.projections")

    class _Db:
        async def execute(self, stmt, params=None):
            sql = " ".join(str(stmt).split())
            if "FROM cross_frame_peers" in sql:
                return _R(peers)
            if "FROM supply_summary" in sql:
                return _R(first=SimpleNamespace(issued=Decimal("100"), destroyed=Decimal("0"), fees=Decimal("0"),
                                                transit_net=Decimal("0"), circ=Decimal("100"), agent_count=1,
                                                neg_accounts=0, neg_sum=Decimal("0")))
            return _R()

    class _Service:
        async def get_all_balances(self):
            self._last_supply_audit = {"tokens_issued": "100", "tokens_destroyed": "0", "tokens_fees_collected": "0",
                                       "transit_net": "0", "net_supply": "100"}
            return []

    app = FastAPI()
    app.include_router(projections.router)

    async def _get_db():
        yield _Db()

    app.dependency_overrides[db_mod.get_db] = _get_db
    app.dependency_overrides[projections.get_projection_service] = lambda: _Service()
    with TestClient(app) as client:
        return client.get("/api/v1/projections/cross-frame-audit")


def _peers(now):
    return [SimpleNamespace(frame_id="asia.example", status="active", last_seq=120, url="https://peer-url.invalid",
                            last_timestamp=now - timedelta(seconds=60), added_by=None, added_at=now, updated_at=now)]


def test_the_cross_frame_audit_reports_each_peer_and_keeps_every_old_key():
    mod = _import("src.services.cross_frame_replicator")
    os.environ.pop("REDIS_URL", None)
    now = datetime.now(timezone.utc)
    mod._store_failures["asia.example"] = 3
    getattr(mod, "_last_stored_batch_at", {})["asia.example"] = now.timestamp() - 30
    try:
        r = _audit(_peers(now))
    finally:
        mod._store_failures.pop("asia.example", None)
        getattr(mod, "_last_stored_batch_at", {}).pop("asia.example", None)
    assert r.status_code == 200, r.text
    body = r.json()
    for key in ("local_supply", "foreign_frames", "total_foreign_events", "cross_frame_consistent", "checks",
                "fx_invariants", "status"):
        assert key in body, f"an existing key went missing: {key}"
    rep = body.get("replication")
    assert isinstance(rep, dict) and "asia.example" in rep, f"no per-peer replication facts: {sorted(body)}"
    p = rep["asia.example"]
    assert p["position_seq"] == 120 and p["status"] == "active" and p["store_failures"] == 3, p
    assert 55 <= p["lag_seconds"] <= 90 and p["newest_event_at"] and p["last_stored_batch_at"], p
    assert "peer-url.invalid" not in r.text, "the peer's URL must not be published"


def test_failures_read_null_when_redis_is_set_but_cannot_be_read():
    leader = _import("src.leader")
    saved = (os.environ.get("REDIS_URL"), leader._no_redis_url, leader._redis_pool)
    os.environ["REDIS_URL"] = "redis://127.0.0.1:1/0"   # nothing listens there; the connect is refused at once
    leader._no_redis_url, leader._redis_pool = False, None
    try:
        r = _audit(_peers(datetime.now(timezone.utc)))
    finally:
        if saved[0] is None:
            os.environ.pop("REDIS_URL", None)
        else:
            os.environ["REDIS_URL"] = saved[0]
        leader._no_redis_url, leader._redis_pool = saved[1], saved[2]
    assert r.status_code == 200, r.text
    p = r.json().get("replication", {}).get("asia.example")
    assert p is not None, r.text[:300]
    assert p["store_failures"] is None and p["last_stored_batch_at"] is None, f"an unread count is not 0: {p}"
    assert p["position_seq"] == 120, p


if __name__ == "__main__":
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("PASS", name)
            except Exception as e:  # the runner prints every failure and exits non-zero
                failed += 1
                print("FAIL", name, "::", repr(e)[:300])
    sys.exit(1 if failed else 0)
