"""D6-202 (V0666 docs package, gwo_3e8149aa1bbcfaab7f7c4300, session-tester): the point-in-time balance reads the ledger
the way the projection does.

GET /api/v1/projections/balance/{did}/at/{timestamp} replayed only the typed events and never read LedgerBalanceChanged.
On a store under single_writer (every running store: EU, ASIA, both sandbox frames and Frame A, measured 2026-10-25) the
typed events are audit-only and LedgerBalanceChanged is the one balance writer (materialized_balances.sql), so the
historical answer disagreed with the projection. Now it applies the same rule as the trigger:
  - every LedgerBalanceChanged entry for the agent up to the moment (delta_liquid, delta_staked), always;
  - the typed events only where the store is not under single_writer (a fresh store's default, the standalone kit).
No database here (the store's two reads are faked); the SQL of the two reads is tests/test_ledger_deltas_sql.py, its own
runner against a throwaway Postgres. Red on master a6c508ce (no LedgerBalanceChanged applied; the store asked nothing).

Run: python -m pytest tests/test_balance_at_timestamp_single_writer.py -q
"""
import asyncio
import datetime
import os
import sys
from decimal import Decimal
from pathlib import Path

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://ci:ci@127.0.0.1:1/ci")

import pytest  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.models.events import Event  # noqa: E402
from src.services import materialized_projections, projections  # noqa: E402

A = "did:theprotocol:eu.theprotocol.cloud:00000000-0000-4000-8000-00000000000a"
T0 = datetime.datetime(2026, 11, 15, 12, 0, tzinfo=datetime.timezone.utc)


def _run(c):
    return asyncio.run(c)


class _Store:
    """The two reads the point-in-time balance asks of the store, and the typed history."""

    def __init__(self, events, single_writer, deltas):
        self.events, self.sw, self.deltas, self.db = events, single_writer, deltas, None
        self.asked = []

    async def get_events_involving_agent(self, did):
        return [e for e in self.events if e.aggregate_id == did or e.data.get("to") == did]

    async def single_writer(self):
        self.asked.append("single_writer")
        return self.sw

    async def ledger_deltas(self, did, until):
        self.asked.append(("ledger_deltas", did, until))
        rows = [d for d in self.deltas if d[0] <= until]
        return (sum((d[1] for d in rows), Decimal(0)), sum((d[2] for d in rows), Decimal(0)), len(rows),
                max((d[0] for d in rows), default=None))


def _typed():
    # a typed history that, applied, would give 100 liquid: audit-only on a single-writer store
    return [Event(id="t1", event_type="TokensIssued", aggregate_id=A, data={"amount": "100"}, source_service="registry",
                  timestamp=T0)]


DELTAS = [(T0 + datetime.timedelta(minutes=1), Decimal("40"), Decimal("0")),
          (T0 + datetime.timedelta(minutes=2), Decimal("-10"), Decimal("10")),
          (T0 + datetime.timedelta(minutes=30), Decimal("500"), Decimal("0"))]          # after the moment asked


@pytest.fixture(autouse=True)
def _replay(monkeypatch):
    monkeypatch.setattr(materialized_projections, "MATERIALIZED_ENABLED", False)

    async def _no_fetch():
        return None
    monkeypatch.setattr(projections, "_refresh_skip_policies", _no_fetch)
    monkeypatch.setattr(projections, "_skip_policy_cache_ts", float("inf"))
    monkeypatch.setattr(projections, "_skip_in_projection", set())
    projections.invalidate_balance_cache()
    yield
    projections.invalidate_balance_cache()


def test_a_single_writer_store_answers_from_the_ledger_changes_up_to_the_moment():
    store = _Store(_typed(), True, DELTAS)
    at = _run(projections.ProjectionService(store).get_balance_at_timestamp(A, T0 + datetime.timedelta(minutes=5)))
    assert (at.liquid_balance, at.staked_balance) == (Decimal("30"), Decimal("10"))   # the typed 100 is audit-only
    assert ("ledger_deltas", A, T0 + datetime.timedelta(minutes=5)) in store.asked
    assert at.last_event_timestamp == T0 + datetime.timedelta(minutes=2)


def test_a_store_without_single_writer_applies_both_as_its_trigger_does():
    store = _Store(_typed(), False, DELTAS[:1])
    at = _run(projections.ProjectionService(store).get_balance_at_timestamp(A, T0 + datetime.timedelta(minutes=5)))
    assert (at.liquid_balance, at.staked_balance) == (Decimal("140"), Decimal("0"))


def test_before_any_change_the_balance_is_zero():
    store = _Store(_typed(), True, DELTAS)
    at = _run(projections.ProjectionService(store).get_balance_at_timestamp(A, T0 - datetime.timedelta(minutes=1)))
    assert (at.liquid_balance, at.staked_balance) == (Decimal("0"), Decimal("0"))
