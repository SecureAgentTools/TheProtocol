"""V0682 82-S3 (F8): a forensic scanner that cannot read shows as failing, and its table comes from a migration.

The scanner (background_tasks/forensic_scanner.py) runs its registry rails and the store's detector scan into the Open
Findings inbox. A rail that failed was logged at DEBUG and skipped, a scan that failed likewise, and a scan the store
answered with anything but 200 left no trace at all: the cycle was stamped ok, and the inbox read empty and clean. Now
each source the cycle could not read is logged as a warning and named, the cycle keeps what it read, and it is stamped
an error through the worker vitals with the names. The inbox reads the scanner's state beside its findings: off
(scanner_inactive, from the scanner's own switch) or failing (scanner_failing, with the vitals' reason), and a read of
the table that fails is a 503, never "scanner inactive". The table comes from migration 0306; the cycle no longer
creates it, and a table the scanner already made is kept with its rows.

Through the scanner's real cycle and the base's real loop (leadership granted, the vitals stamp recorded, the store's
scan answered by a recording client) and the real inbox route, on a REAL Postgres built from the models plus 0306.
RED on F7 (053806d02, with 0306 copied in so the fixture can build the table): a cycle with a failed rail and a store
that answered 503, or a store that cannot be reached, is stamped ok and names nothing; the inbox of a scanner that is
off, or failing, says neither; a table that cannot be read reads as an inactive scanner. Controls: the nine real rails
and a store scan answering 200 make a clean cycle (stamped ok, the warn finding kept, the info one skipped); 0306
creates the table and keeps one that exists, rows and all; the inbox of a running scanner whose last cycle was ok
lists its findings and flags nothing.

Skipped unless DISPUTES_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import importlib.util
import os
import pathlib
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

DB = os.environ.get("DISPUTES_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres it may wipe: set DISPUTES_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from alembic.operations import Operations  # noqa: E402
from alembic.runtime.migration import MigrationContext  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from sqlalchemy import inspect, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

MIGRATION = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0306_forensic_findings.py"
COLUMNS = ["acked_at", "acked_by", "amount", "count", "currency", "detail", "finding_key", "first_seen", "frame",
           "last_seen", "severity", "source", "status", "title"]


# V0683 83-SW: the inbox's writer (services/forensic_findings) writes the columns 0312 adds; a registry runs both
SWARM_MIGRATION = MIGRATION.parent / "0312_swarm_findings.py"


def _migration(path=MIGRATION):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


async def _migrate(engine, fn="upgrade", path=MIGRATION):
    mod = _migration(path)

    def go(sync_conn):
        with Operations.context(MigrationContext.configure(sync_conn)):
            getattr(mod, fn)()
    async with engine.begin() as conn:
        await conn.run_sync(go)


@pytest.fixture
async def engine():
    from agentvault_registry.models import Base
    eng = create_async_engine(DB)
    async with eng.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    yield eng
    await eng.dispose()


@pytest.fixture
async def migrated(engine):
    await _migrate(engine)
    await _migrate(engine, path=SWARM_MIGRATION)
    return engine


class _Store:
    """The store's scan, as the scanner's client meets it: a status and findings, or an exception."""

    def __init__(self, status=200, findings=(), raises=None):
        self.status, self.findings, self.raises, self.urls = status, list(findings), raises, []

    def client(self, *a, **k):
        store = self

        class _C:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def get(self, url, headers=None, params=None):
                store.urls.append(url)
                if store.raises:
                    raise store.raises
                return SimpleNamespace(status_code=store.status, json=lambda: {"findings": store.findings})
        return _C()


async def _cycle(monkeypatch, engine, store):
    """One cycle of the real scanner through the base's real loop: (outcome, error, stats) as stamped."""
    from agentvault_registry.background_tasks import _worker_base as wb
    from agentvault_registry.background_tasks import forensic_scanner as fs
    maker = async_sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def db_context():
        async with maker() as s:
            yield s

    async def leader(_key):
        return True

    stamps = []
    scanner = fs.ForensicScanner()
    scanner.cold_start_delay_sec = 0
    scanner.interval_sec = 0

    async def stamp(worker_id, outcome, *, duration_ms=None, error=None, stats=None):
        stamps.append((outcome, error, stats or {}))
        scanner.running = False

    monkeypatch.setenv("FORENSIC_SCANNER_ENABLED", "true")
    monkeypatch.setattr(fs, "get_db_context", db_context)
    monkeypatch.setattr(fs.httpx, "AsyncClient", store.client)
    monkeypatch.setattr(wb, "try_acquire_leadership", leader)
    monkeypatch.setattr(wb._vitals, "stamp", stamp)
    scanner.running = True
    await wb.asyncio.wait_for(scanner._run_loop(), timeout=30)
    assert len(stamps) == 1, stamps
    return stamps[0]


async def _findings(engine):
    async with engine.connect() as conn:
        return sorted(r[0] for r in (await conn.execute(text("SELECT finding_key FROM forensic_findings"))).all())


async def test_a_failed_rail_and_a_refusing_store_make_the_cycle_an_error_that_names_both(monkeypatch, migrated):
    async with migrated.begin() as conn:
        await conn.execute(text("DROP TABLE bridge_transactions CASCADE"))      # one rail's table, gone
    outcome, error, stats = await _cycle(monkeypatch, migrated, _Store(status=503))
    assert outcome == "error", (outcome, error, stats)
    assert "rail bridge_locked" in error and "store scan answered 503" in error, error
    assert stats["failed"] == ["rail bridge_locked: ProgrammingError", "store scan answered 503"], stats


async def test_a_store_scan_that_cannot_be_reached_is_named_and_the_rails_findings_are_kept(monkeypatch, migrated):
    async with migrated.begin() as conn:          # one cross-frame transfer locked past its timeout: the rail's finding
        await conn.execute(text(
            "INSERT INTO cross_frame_transfers (id, sender_did, receiver_did, target_frame, amount, status, timeout_at, "
            "idempotency_key) VALUES ('xf-1', 'did:theprotocol:test:a', 'did:theprotocol:test:b', 'asia', 5, 'locked', "
            "now() - interval '1 hour', 'xf-1-key')"))
    import httpx
    outcome, error, stats = await _cycle(monkeypatch, migrated, _Store(raises=httpx.ConnectError("refused")))
    assert outcome == "error" and error == "could not read: store scan: ConnectError", (outcome, error)
    assert stats["failed"] == ["store scan: ConnectError"]
    assert await _findings(migrated) == ["reg:cross_frame_orphan"]


async def test_control_the_real_rails_and_a_store_that_answers_make_a_clean_cycle(monkeypatch, migrated):
    store = _Store(findings=[{"key": "d3_breach", "severity": "warn", "title": "breach events", "count": 2},
                             {"key": "d0_info", "severity": "info", "title": "info only", "count": 9}])
    outcome, error, stats = await _cycle(monkeypatch, migrated, store)
    assert (outcome, error) == ("ok", None), (outcome, error, stats)
    assert stats["open_findings"] == 1 and stats.get("failed", []) == [], stats
    assert await _findings(migrated) == ["es:d3_breach"]
    assert store.urls and store.urls[0].endswith("/api/v1/forensics/scan")


async def test_control_0306_creates_the_table_and_keeps_one_that_exists_rows_and_all(engine):
    def columns(sync_conn):
        return sorted(c["name"] for c in inspect(sync_conn).get_columns("forensic_findings"))
    await _migrate(engine)
    async with engine.connect() as conn:
        assert await conn.run_sync(columns) == COLUMNS
    async with engine.begin() as conn:
        await conn.execute(text("INSERT INTO forensic_findings (finding_key, source, severity, title) "
                                "VALUES ('reg:kept', 'registry', 'warn', 'made before 0306')"))
    await _migrate(engine)                      # the table a scanner made: kept, with its row
    await _migrate(engine, "downgrade")         # the downgrade leaves it too
    assert await _findings(engine) == ["reg:kept"]


async def _inbox(engine):
    from agentvault_registry.routers.admin_health import forensics_findings
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        return await forensics_findings(status=None, db=s, _admin=SimpleNamespace(id=1, email="admin@test"))


def _vitals(monkeypatch, state):
    from agentvault_registry.background_tasks import vitals

    async def read(worker_id):
        # V0683 83-SW: the inbox also reads the swarm scanner's vitals (off here: none)
        assert worker_id in ("forensic_scanner", "swarm_scanner")
        return state if worker_id == "forensic_scanner" else None
    monkeypatch.setattr(vitals, "state", read, raising=False)    # raising=False: the parent has no vitals.state


async def test_the_inbox_of_a_scanner_that_is_off_says_so(monkeypatch, migrated):
    monkeypatch.delenv("FORENSIC_SCANNER_ENABLED", raising=False)
    _vitals(monkeypatch, {})
    body = await _inbox(migrated)
    assert (body["count"], body.get("scanner_inactive"), body.get("scanner_failing")) == (0, True, False), body


async def test_the_inbox_of_a_failing_scanner_says_so_with_the_reason(monkeypatch, migrated):
    monkeypatch.setenv("FORENSIC_SCANNER_ENABLED", "true")
    _vitals(monkeypatch, {"last_outcome": "error", "last_cycle_at": "2026-12-05T03:10:00+00:00", "last_success_at": "",
                          "last_error": "could not read: store scan answered 503"})
    body = await _inbox(migrated)
    assert (body.get("scanner_inactive"), body.get("scanner_failing")) == (False, True), body
    assert body["scanner"]["last_error"] == "could not read: store scan answered 503"
    assert body["scanner"]["last_success_at"] is None


async def test_a_findings_read_that_fails_is_a_503_not_an_inactive_scanner(monkeypatch, migrated):
    monkeypatch.setenv("FORENSIC_SCANNER_ENABLED", "true")
    _vitals(monkeypatch, {"last_outcome": "ok"})
    async with migrated.begin() as conn:
        await conn.execute(text("DROP TABLE forensic_findings"))
    with pytest.raises(HTTPException) as e:
        await _inbox(migrated)
    assert e.value.status_code == 503, e.value.detail


async def test_control_the_inbox_of_a_running_clean_scanner_lists_its_findings(monkeypatch, migrated):
    monkeypatch.setenv("FORENSIC_SCANNER_ENABLED", "true")
    _vitals(monkeypatch, {"last_outcome": "ok", "last_success_at": "2026-12-05T03:10:00+00:00"})
    async with migrated.begin() as conn:
        await conn.execute(text("INSERT INTO forensic_findings (finding_key, source, severity, title, count) "
                                "VALUES ('es:d3_breach', 'eventstore', 'warn', 'breach events', 2)"))
    body = await _inbox(migrated)
    assert [f["finding_key"] for f in body["findings"]] == ["es:d3_breach"]
    assert (body.get("scanner_inactive", False), body.get("scanner_failing", False)) == (False, False), body
