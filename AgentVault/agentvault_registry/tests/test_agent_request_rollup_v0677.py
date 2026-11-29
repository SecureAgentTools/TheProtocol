"""V0677 77-HB7: the agent_requests rollup and prune, its rules without a database (the real-Postgres run is the _db file).

  - the retention: 31 days by default, never under the floor of 8 (the week's reading and today keep their rows);
  - the prune's cutoff: the retention's, never later than the start of the newest rolled day; none while nothing is rolled;
  - the statements: the rollup is an upsert on (agent_id, date) over a UTC day; the prune is one bounded DELETE, oldest first;
  - the worker starts and stops with the registry.
RED before: no module.
"""
from __future__ import annotations

import asyncio
import os
import pathlib
from datetime import date, datetime, timezone

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://ci:ci@localhost:5432/ci")
os.environ.setdefault("API_KEY_SECRET", "ci-dummy-secret-0123456789abcdef")

import pytest  # noqa: E402

from agentvault_registry.background_tasks import agent_request_rollup as rr  # noqa: E402


@pytest.mark.parametrize("value,expected", [(None, 31), ("45", 45), ("8", 8), ("3", 8), ("0", 8), ("junk", 31)])
def test_the_retention_has_a_floor(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("AGENT_REQUESTS_RETENTION_DAYS", raising=False)
    else:
        monkeypatch.setenv("AGENT_REQUESTS_RETENTION_DAYS", value)
    assert rr.retention_days() == expected


class _Db:
    def __init__(self, newest):
        self.newest = newest

    async def execute(self, stmt, params=None):
        newest = self.newest

        class R:
            def scalar_one(self):
                return newest
        return R()


@pytest.mark.parametrize("newest,expected", [
    (None, None),                                                         # nothing rolled: nothing may go
    (date(2026, 11, 27), datetime(2026, 10, 28, tzinfo=timezone.utc)),   # rolled to yesterday: the retention's cutoff
    (date(2026, 10, 19), datetime(2026, 10, 19, tzinfo=timezone.utc)),   # a backlog: only days before the newest rolled day
], ids=["none-rolled", "caught-up", "backlog"])
def test_the_prune_never_passes_the_rollup(monkeypatch, newest, expected):
    monkeypatch.delenv("AGENT_REQUESTS_RETENTION_DAYS", raising=False)
    assert asyncio.run(rr.prune_cutoff(_Db(newest), date(2026, 11, 28))) == expected


@pytest.mark.parametrize("value,expected", [(None, False), ("", False), ("false", False), ("junk", False), ("true", True),
                                            ("1", True), ("on", True)])
def test_the_prune_is_off_unless_set(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("AGENT_REQUESTS_PRUNE_ENABLED", raising=False)
    else:
        monkeypatch.setenv("AGENT_REQUESTS_PRUNE_ENABLED", value)
    assert rr.prune_enabled() is expected


def test_by_default_a_cycle_rolls_up_and_deletes_nothing(monkeypatch):
    """session-lead's review of caef577a3: the prune deletes production rows (about 1.68 million on EU the first day), so it
    runs only when switched on; a cycle with the switch unset never calls it."""
    monkeypatch.delenv("AGENT_REQUESTS_PRUNE_ENABLED", raising=False)
    calls = []

    async def rollup(db, today):
        calls.append("rollup")
        return {"rolled_from": "2026-11-01", "rolled_to": "2026-11-27", "rows": 5}

    async def prune(db, today):
        raise AssertionError("the prune ran with its switch unset")
    monkeypatch.setattr(rr, "rollup_once", rollup)
    monkeypatch.setattr(rr, "prune_once", prune)
    out = asyncio.run(rr.cycle_once(now=datetime(2026, 11, 28, 12, tzinfo=timezone.utc), db=object()))
    assert calls == ["rollup"] and out["prune"]["deleted"] == 0 and out["prune"]["enabled"] is False


def test_the_statements():
    roll = " ".join(str(rr.ROLLUP_SQL).split())
    assert "ON CONFLICT (agent_id, date) DO UPDATE" in roll and "(created_at AT TIME ZONE 'UTC')::date" in roll
    assert "created_at >= :d0 AND created_at < :d1" in roll
    prune = " ".join(str(rr.PRUNE_SQL).split())
    assert prune.startswith("DELETE FROM agent_requests WHERE id IN (")
    assert "created_at < :cutoff ORDER BY created_at ASC LIMIT :batch" in prune
    assert "agent_daily_stats" not in prune and "agent_metrics" not in prune, "the rollup and the totals are never deleted"


def test_the_worker_starts_and_stops_with_the_registry():
    main = (pathlib.Path(rr.__file__).resolve().parents[1] / "main.py").read_text()
    assert "asyncio.create_task(start_agent_request_rollup_worker())" in main
    assert "await stop_agent_request_rollup_worker()" in main
