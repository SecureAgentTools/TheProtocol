"""V0682 82-S3 (F11): the forensic search reads the events of named accounts, in the ledger, and says it did.

A registry's audit grant serves the ledger events of one account's agents. It read the oldest 10,000 events of the whole
frame and filtered them itself, so on a busy frame the answer missed every later transaction and still read as complete.
The search takes `parties` now: comma-separated DIDs, an event concerning one of them when its aggregate, data.from,
data.to or data.agent_did is one (the parties the registry's transaction export reads, routers/teg_transactions.py
_event_parties). It is echoed in applied_filters like every filter: a store without it answers the parameter with a 200
and every account's events, and only the echo lets a reader tell that apart. A parties list that names nothing is
refused (it would answer everything under an echo that says it filtered), and so is one naming more than 100. The
search orders by the timestamp and then the event's id, so the pages a reader walks with offset partition a window:
ordered by the timestamp alone, events sharing one can come back in another order on the next page and one is skipped.

Through FastAPI on the real forensics and events routers, as this frame's own registry calls them (the internal key);
the statement the route sends is compiled (the Postgres dialect, the values bound). RED on the V0681 stack cut
(cf9482e9): the cut answers `parties` with a 200, no party clause in its statement and nothing in the echo, and refuses
neither an empty nor an oversized list, and orders by the timestamp alone. Controls: without `parties` the statement has no party clause and the echo no
`parties`; the other filters are echoed as before.
Run: python -m pytest tests/test_forensics_parties_filter_v0682.py -q   (needs pytest and httpx)
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://ci:ci@127.0.0.1:1/ci")

import pytest  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.dialects import postgresql  # noqa: E402

from src import internal_key  # noqa: E402
from src.database.connection import get_db  # noqa: E402
from src.routers import events, forensics  # noqa: E402

KEY = "parties-test-internal-key-not-a-secret"
A = "did:theprotocol:eu.theprotocol.cloud:aaaaaaaa-0000-4000-8000-00000000000a"
B = "did:theprotocol:eu.theprotocol.cloud:bbbbbbbb-0000-4000-8000-00000000000b"
SEARCH = "/api/v1/forensics/search"


class _Rows:
    def scalars(self):
        return self

    def all(self):
        return []


class _Db:
    def __init__(self):
        self.sql = []

    async def execute(self, stmt, params=None):
        if hasattr(stmt, "compile"):
            self.sql.append(" ".join(str(stmt.compile(dialect=postgresql.dialect(),
                                                       compile_kwargs={"literal_binds": True})).split()))
        return _Rows()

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
    with TestClient(app) as client:
        yield client, db


def _get(client, **params):
    return client.get(SEARCH, params=params, headers={"X-Internal-Key": KEY})


def test_red_parties_filters_on_the_events_four_party_fields_and_is_echoed(store):
    client, db = store
    r = _get(client, event_type="TokensTransferred", parties=f"{A},{B}")
    assert r.status_code == 200, r.text
    sql = db.ledger()
    assert len(sql) == 1, db.sql
    for field in ("events.aggregate_id IN (", "(events.data ->> 'from') IN (", "(events.data ->> 'to') IN (",
                  "(events.data ->> 'agent_did') IN ("):
        assert f"{field}'{A}', '{B}')" in sql[0], (field, sql[0])
    assert r.json()["applied_filters"] == {"event_type": "TokensTransferred", "parties": f"{A},{B}"}


def test_red_a_list_with_spaces_and_repeats_is_read_as_its_distinct_accounts(store):
    client, db = store
    r = _get(client, parties=f" {A} ,{B},{A},")
    assert r.status_code == 200, r.text
    assert f"events.aggregate_id IN ('{A}', '{B}')" in db.ledger()[0], db.ledger()


@pytest.mark.parametrize("parties", [",", " , ,", " "], ids=["a comma", "commas and spaces", "a space"])
def test_red_parties_that_names_no_account_is_refused(store, parties):
    client, db = store
    r = _get(client, parties=parties)
    assert r.status_code == 422, (r.status_code, r.text)
    assert db.ledger() == []


def test_red_parties_naming_more_than_100_accounts_is_refused(store):
    client, db = store
    many = ",".join(f"did:theprotocol:eu.theprotocol.cloud:{i:08d}-0000-4000-8000-000000000000" for i in range(101))
    r = _get(client, parties=many)
    assert r.status_code == 422, (r.status_code, r.text)
    assert db.ledger() == []


def test_control_100_accounts_are_read(store):
    client, db = store
    many = ",".join(f"did:theprotocol:eu.theprotocol.cloud:{i:08d}-0000-4000-8000-000000000000" for i in range(100))
    r = _get(client, parties=many)
    assert r.status_code == 200, r.text
    assert len(db.ledger()) == 1


@pytest.mark.parametrize("order", ["desc", "asc"])
def test_red_the_pages_of_a_window_partition_it_the_events_id_breaks_a_tie(store, order):
    client, db = store
    r = _get(client, parties=A, order=order, limit=1000, offset=1000)
    assert r.status_code == 200, r.text
    direction = order.upper()
    assert f"ORDER BY events.timestamp {direction}, events.id {direction} LIMIT 1000 OFFSET 1000" in db.ledger()[0], db.ledger()


def test_control_without_parties_the_statement_has_no_party_clause(store):
    client, db = store
    r = _get(client, event_type="TokensTransferred", aggregate_id=A)
    assert r.status_code == 200, r.text
    sql = db.ledger()[0]
    assert "'from'" not in sql and "'to'" not in sql and "'agent_did'" not in sql, sql
    assert r.json()["applied_filters"] == {"event_type": "TokensTransferred", "aggregate_id": A}
