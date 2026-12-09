"""V0679 78-HS: the forensic search reads one movement's record by its reference, and says which filters it applied.

The TEG's outbox puts the movement's reference on LedgerBalanceChanged as `ref` (V0677 77-S1: an fx/move leg's own idempotency key). A
registry closing a held swap dead letter reads each leg's record by that key next to the TEG's own answer, so the search takes `ref`
(data->>'ref'). It echoes the filters it applied: an older store answers a `ref` it does not know with a 200 and every event of the
window, and only the echo lets a reader tell that apart from a filtered answer.

The statement the route builds is compiled here (the Postgres dialect, the values bound), through the route's own function.
Run with pytest from the event store's directory.
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@localhost/z")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy.dialects import postgresql  # noqa: E402

from src.routers import forensics  # noqa: E402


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
            self.sql.append(str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})))
        return _Rows()


def _search(**kw):
    db = _Db()
    args = dict(start=None, end=None, event_type=None, aggregate_id=None, transaction_id=None, kind=None, source_service=None,
                idempotency_prefix=None, ref=None, parties=None, limit=200, offset=0, order="desc", db=db, auth={})
    args.update(kw)
    out = asyncio.run(forensics.search(**args))
    return out, [s for s in db.sql if "FROM events" in s]


def test_a_ref_filters_on_the_events_ref_and_is_echoed():
    out, sql = _search(event_type="LedgerBalanceChanged", ref="3f6b0c4e-leg1-lock")
    assert len(sql) == 1 and "(events.data ->> 'ref') = '3f6b0c4e-leg1-lock'" in sql[0], sql
    assert "events.event_type = 'LedgerBalanceChanged'" in sql[0]
    assert out["applied_filters"] == {"event_type": "LedgerBalanceChanged", "ref": "3f6b0c4e-leg1-lock"}


def test_without_a_ref_the_statement_is_the_one_it_always_was():
    out, sql = _search(event_type="LedgerBalanceChanged")
    assert "'ref'" not in sql[0], sql
    assert out["applied_filters"] == {"event_type": "LedgerBalanceChanged"}


def test_every_filter_given_is_echoed_and_none_other():
    out, _sql = _search(event_type="A,B", aggregate_id="agg", transaction_id="tx", kind="mint", source_service="teg",
                        idempotency_prefix="fx-", ref="r")
    assert out["applied_filters"] == {"event_type": "A,B", "aggregate_id": "agg", "transaction_id": "tx", "kind": "mint",
                                      "source_service": "teg", "idempotency_prefix": "fx-", "ref": "r"}
    assert _search()[0]["applied_filters"] == {}
