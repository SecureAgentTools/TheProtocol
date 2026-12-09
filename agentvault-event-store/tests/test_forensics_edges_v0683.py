"""V0683 83-TR: POST /api/v1/forensics/edges, the store's half of the registry's outflow walk, and its four indexes.

What the route must do, each checked on the statement it sends (compiled with the Postgres dialect, the values bound):
  senders    an account's events by aggregate_id, of the edge types (old and new names), inside the party's window,
             oldest first, the per-party limit plus one (the one past it says truncated)
  receivers  an account's events by data.to, the same way
  ids        each id field on its own partial index: the field IS NOT NULL (the index's predicate, so the planner can use
             it) and IN the ids; no ORDER BY in SQL (it would turn the lookup into a scan of the timestamp index); the
             answer grouped by id, oldest first
  refusals   an unknown id field, more than 100 ids in a field, more than 50 parties, a window over 31 days and an empty
             request are refused before any statement runs; a caller that is not this frame's own service is refused (403)
  isolation  a party whose read fails is named with its error (a statement timeout as "timeout") and the next is still read
  indexes    the model declares the four partial expression indexes, and migrations/004 builds the same four CONCURRENTLY

Through FastAPI on the real router, as this frame's own registry calls it: through the frame's TLS terminator with its
own certificate (an origin caller; the registry's store client presents the frame's SVID, routers/admin_health and
es_ssl_helper). The internal key alone reads by GET only under EVENTSTORE_MTLS_REQUIRED (es_auth.internal_key_may_change),
so it cannot POST here: a control keeps that. RED on the stack's V0682 master (f5325ea2): the route answers 405 and the
model has none of the four indexes.
Run: python -m pytest tests/test_forensics_edges_v0683.py -q   (needs pytest and httpx)
"""
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://ci:ci@127.0.0.1:1/ci")

import pytest  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.dialects import postgresql  # noqa: E402
from sqlalchemy.schema import CreateIndex  # noqa: E402

from src import internal_key  # noqa: E402
from src.database.connection import get_db  # noqa: E402
from src.models.db_models import EventModel  # noqa: E402
from src.routers import events, forensics  # noqa: E402

KEY = "edges-test-internal-key-not-a-secret"
ORIGIN = {"auth_type": "mtls", "operator": "origin", "spiffe_id": "spiffe://eu.theprotocol.cloud/service/eu-registry"}
A = "did:theprotocol:eu.theprotocol.cloud:aaaaaaaa-0000-4000-8000-00000000000a"
B = "did:theprotocol:eu.theprotocol.cloud:bbbbbbbb-0000-4000-8000-00000000000b"
EDGES = "/api/v1/forensics/edges"
W = {"since": "2026-12-01T00:00:00Z", "until": "2026-12-02T00:00:00Z"}
FIELDS = ("to", "transfer_id", "swap_id", "route_id")


class _Ev:
    def __init__(self, i, data, ts="2026-12-01T10:00:00+00:00"):
        self.id = f"00000000-0000-4000-8000-{i:012d}"
        self.event_type, self.aggregate_id, self.aggregate_type = "TokensTransferred", A, "agent"
        self.data, self.event_metadata = data, {}
        self.timestamp = datetime.fromisoformat(ts)
        self.version, self.source_service, self.idempotency_key, self.seq = 1, "registry", f"k-{i}", i


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def scalars(self):
        return self

    def all(self):
        return self.rows


class _Savepoint:
    """Postgres: a failed statement aborts its transaction, and every later statement fails until a rollback; rolling
    back to a savepoint ends that. The fake keeps that, so a read without its savepoint poisons the reads after it."""

    def __init__(self, db):
        self.db = db

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if exc_type is not None:
            self.db.aborted = False
        return False


class _Db:
    def __init__(self):
        self.sql, self.answers, self.fail_on, self.aborted = [], [], set(), False

    def begin_nested(self):
        return _Savepoint(self)

    async def execute(self, stmt, params=None):
        sql = " ".join(str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})).split()) \
            if hasattr(stmt, "compile") else str(stmt)
        self.sql.append(sql)
        if self.aborted:
            raise RuntimeError("current transaction is aborted, commands ignored until end of transaction block")
        if "FROM events" in sql:
            n = len(self.ledger())
            if n in self.fail_on:
                self.aborted = True
                raise RuntimeError("canceling statement due to statement timeout")
            return _Rows(self.answers.pop(0) if self.answers else [])
        return _Rows([])

    def ledger(self):
        return [s for s in self.sql if "FROM events" in s]


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setattr(internal_key, "_CURRENT", KEY)
    monkeypatch.setattr(internal_key, "_PREVIOUS", "")
    monkeypatch.setattr(events, "MTLS_REQUIRED", True)
    db = _Db()
    app = FastAPI()
    app.include_router(forensics.router)

    async def _get_db():
        yield db

    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[events.verify_event_auth] = lambda: ORIGIN
    with TestClient(app) as client:
        yield client, db, app


def _post(client, body):
    return client.post(EDGES, json=body)


def test_red_a_sender_is_read_by_aggregate_on_the_edge_types_in_its_window_oldest_first(store):
    client, db, _ = store
    db.answers = [[_Ev(1, {"to": B, "amount": "5"}), _Ev(2, {"to": B, "amount": "6"})]]
    r = _post(client, {"senders": [{"did": A, **W}], "limit": 1})
    assert r.status_code == 200, r.text
    sql = db.ledger()
    assert len(sql) == 1, db.sql
    s = sql[0]
    assert f"events.aggregate_id = '{A}'" in s, s
    for name in ("'TokensTransferred'", "'UnitsTransferred'", "'FxSwapSettled'", "'FxRouteRefunded'",
                 "'CrossFrameTransferSettled'", "'CrossRegistryTransferCompleted'", "'TransactionFeeCollected'"):
        assert name in s, (name, s)
    assert "events.timestamp >= '2026-12-01 00:00:00+00:00'" in s and "events.timestamp <= '2026-12-02 00:00:00+00:00'" in s, s
    assert s.endswith("ORDER BY events.timestamp ASC, events.id ASC LIMIT 2"), s
    body = r.json()
    party = body["senders"][0]
    assert party["did"] == A and party["truncated"] is True and len(party["events"]) == 1, party
    assert body["applied"]["senders"] == 1 and body["applied"]["limit"] == 1


def test_red_a_receiver_is_read_by_data_to(store):
    client, db, _ = store
    r = _post(client, {"receivers": [{"did": B, **W}]})
    assert r.status_code == 200, r.text
    s = db.ledger()[0]
    assert f"(events.data ->> 'to') = '{B}'" in s and "aggregate_id =" not in s, s
    assert r.json()["receivers"][0]["truncated"] is False


@pytest.mark.parametrize("field", ["transaction_id", "transfer_id", "swap_id", "route_id"])
def test_red_ids_ride_the_partial_index_and_come_back_by_id(store, field):
    client, db, _ = store
    db.answers = [[_Ev(2, {field: "x-2"}, "2026-12-01T11:00:00+00:00"), _Ev(1, {field: "x-1"}),
                   _Ev(3, {field: "x-2"}, "2026-12-01T09:00:00+00:00")]]
    r = _post(client, {"ids": {field: ["x-1", "x-2", "x-3", "x-1"]}})
    assert r.status_code == 200, r.text
    s = db.ledger()[0]
    assert f"(events.data ->> '{field}') IS NOT NULL AND (events.data ->> '{field}') IN ('x-1', 'x-2', 'x-3')" in s, s
    assert "ORDER BY" not in s, s
    got = r.json()["ids"][field]["events"]
    assert [e["seq"] for e in got["x-2"]] == [3, 2] and [e["seq"] for e in got["x-1"]] == [1] and got["x-3"] == [], got


@pytest.mark.parametrize("body,why", [
    ({"ids": {"memo": ["x"], "swap_id": ["s-1"]}}, "an unknown field beside a known one"),
    ({"ids": {"swap_id": [f"s-{i}" for i in range(101)]}}, "more than 100 ids"),
    ({"senders": [{"did": f"did:theprotocol:x:{i}", **W} for i in range(51)]}, "more than 50 senders"),
    ({"senders": [{"did": A, "since": "2026-10-01T00:00:00Z", "until": "2026-12-01T00:00:00Z"}]}, "a window over 31 days"),
    ({}, "nothing named"),
])
def test_red_a_request_out_of_bounds_is_refused_before_any_statement(store, body, why):
    client, db, _ = store
    r = _post(client, body)
    assert r.status_code == 422, (why, r.status_code, r.text)
    assert db.ledger() == [], why


def test_red_a_caller_that_is_not_this_frames_own_service_is_refused(store):
    client, db, app = store
    app.dependency_overrides[events.verify_event_auth] = lambda: {"auth_type": "mtls", "operator": "ASIA",
                                                                  "spiffe_id": "spiffe://asia.example/service/registry"}
    r = _post(client, {"senders": [{"did": A, **W}]})
    assert r.status_code == 403, (r.status_code, r.text)
    assert db.ledger() == []


def test_red_a_party_whose_read_fails_is_named_and_the_next_is_read(store):
    client, db, _ = store
    db.fail_on = {1}
    db.answers = [[_Ev(5, {"to": A})]]
    r = _post(client, {"senders": [{"did": A, **W}, {"did": B, **W}]})
    assert r.status_code == 200, r.text
    first, second = r.json()["senders"]
    assert first == {"did": A, "since": first["since"], "until": first["until"], "error": "timeout"}, first
    assert second["did"] == B and [e["seq"] for e in second["events"]] == [5], second


def test_red_the_model_declares_the_four_partial_indexes():
    names = {ix.name: ix for ix in EventModel.__table__.indexes}
    for f in FIELDS:
        ix = names.get(f"idx_events_data_{f}")
        assert ix is not None, sorted(names)
        ddl = " ".join(str(CreateIndex(ix).compile(dialect=postgresql.dialect())).split())
        assert ddl == f"CREATE INDEX idx_events_data_{f} ON events ((data ->> '{f}')) WHERE (data ->> '{f}') IS NOT NULL", ddl


def test_red_the_hand_run_file_builds_the_same_four_concurrently():
    sql = (ROOT / "migrations" / "004_forensic_edges_indexes.sql").read_text()
    body = " ".join(line for line in sql.splitlines() if not line.lstrip().startswith("--"))
    for f in FIELDS:
        want = (f"CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_events_data_{f} ON events ((data ->> '{f}')) "
                f"WHERE (data ->> '{f}') IS NOT NULL;")
        assert want in " ".join(body.split()), f
    assert not re.search(r"\bBEGIN\b", body), "CONCURRENTLY refuses a transaction block"


def test_control_the_internal_key_alone_reads_by_get_and_cannot_post(store):
    client, db, app = store
    del app.dependency_overrides[events.verify_event_auth]
    r = client.post(EDGES, json={"senders": [{"did": A, **W}]}, headers={"X-Internal-Key": KEY})
    assert r.status_code == 403 and "mtls_required" in r.text, (r.status_code, r.text)
    assert db.ledger() == []
    r = client.get("/api/v1/forensics/search", params={"aggregate_id": A}, headers={"X-Internal-Key": KEY})
    assert r.status_code == 200, r.text
    assert r.json()["applied_filters"] == {"aggregate_id": A}
