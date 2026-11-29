"""V0679 79-CD1: the compliance poll runs on operators, and each check at its own cadence, on a REAL Postgres.

DESIGN_2026-11-28_COMPLIANCE_POLL_V2.md sections 2 and 5, with his answers Q4 (the operators poll) and Q6 (each check at its own cadence;
N3: an operator's master mode stays off until its own admin sets it).
  - the poller starts where IS_CENTRAL_REGISTRY is set or on an operator (OPERATOR_DID); main.py asks compliance_poller.runs_here, and the
    licence drift monitor keeps its central gate;
  - policy_hash runs only where IS_CENTRAL_REGISTRY is set, on its own 6-hour clock; an operator's wake never runs it;
  - a check never runs before its interval; a wake that finds it not due leaves its last cycle as it was; a skip keeps when it last read;
  - the loop sleeps until the next due check, never above the shortest cadence and never below a minute; with no check, 6 hours as before;
  - an operator whose master mode is off reads nothing.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import contextlib
import datetime as dt
import os
import pathlib

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

T0 = dt.datetime(2026, 11, 28, 16, 0, tzinfo=dt.timezone.utc)


@pytest.fixture
async def mk(monkeypatch):
    from agentvault_registry.background_tasks import compliance_poller as cp
    from agentvault_registry.models import Base, REGISTRY_STATE_SINGLETON_ID, RegistryOperatingState
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        s.add(RegistryOperatingState(id=REGISTRY_STATE_SINGLETON_ID))      # the master mode's own default: off
        await s.commit()

    @contextlib.asynccontextmanager
    async def _ctx():
        async with maker() as s:
            yield s
    monkeypatch.setattr(cp, "get_db_context", _ctx)
    monkeypatch.delenv("OPERATOR_DID", raising=False)
    monkeypatch.setattr(cp.settings, "IS_CENTRAL_REGISTRY", False)
    yield maker
    await engine.dispose()


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    from agentvault_registry import event_emitter

    class _E:
        def __init__(self):
            self.received = []

        async def emit(self, **kw):
            self.received.append(kw)
    e = _E()
    monkeypatch.setattr(event_emitter, "get_event_emitter", lambda: e)
    return e


class FakeCheck:
    """A check whose every subject reads ok; `reads` records each read, so a test sees when it ran."""

    def __init__(self, name, interval=None):
        self.name, self.reads = name, []
        if interval is not None:
            self.interval_seconds = interval

    def runs_here(self):
        return True, ""

    async def subjects(self, db):
        from agentvault_registry.services import compliance_checks as cc
        return [cc.Subject("peer", "a")]

    async def read(self, db, subject):
        from agentvault_registry.services import compliance_checks as cc
        self.reads.append(subject.id)
        return cc.Reading(self.name, subject, "ok", {"n": len(self.reads)})

    async def act(self, db, reading, *, changed):
        return None


async def _set(mk, master=None, **modes):
    from agentvault_registry.models import REGISTRY_STATE_SINGLETON_ID, RegistryOperatingState
    async with mk() as s:
        row = await s.get(RegistryOperatingState, REGISTRY_STATE_SINGLETON_ID)
        if master is not None:
            row.compliance_enforcement_mode = master
        row.compliance_check_modes = dict(modes)
        await s.commit()


async def _cycles(mk):
    from agentvault_registry.models import REGISTRY_STATE_SINGLETON_ID, RegistryOperatingState
    async with mk() as s:
        return dict((await s.get(RegistryOperatingState, REGISTRY_STATE_SINGLETON_ID)).compliance_check_last_cycles or {})


async def _run(mk, checks, now, master="dry_run"):
    from agentvault_registry.services import compliance_checks as cc
    async with mk() as s:
        return await cc.run_checks(s, master, checks=checks, now=now)


# ── where the poller starts ───────────────────────────────────────────────────────────────────────────────────────

def test_the_poller_runs_where_central_or_on_an_operator_and_main_asks_runs_here(monkeypatch):
    from agentvault_registry.background_tasks import compliance_poller as cp
    monkeypatch.delenv("OPERATOR_DID", raising=False)
    monkeypatch.setattr(cp.settings, "IS_CENTRAL_REGISTRY", False)
    assert cp.runs_here() is False
    monkeypatch.setenv("OPERATOR_DID", "did:theprotocol:op-test")
    assert cp.runs_here() is True, "an operator polls (Q4)"
    monkeypatch.delenv("OPERATOR_DID")
    monkeypatch.setattr(cp.settings, "IS_CENTRAL_REGISTRY", True)
    assert cp.runs_here() is True
    src = (pathlib.Path(cp.__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8")
    start = src.index("_compliance_poll_runs_here()")
    block = src[start:src.index("Phase 2b", start)]
    assert "start_compliance_poller()" in block and block.index("start_compliance_poller()") < block.index("if settings.IS_CENTRAL_REGISTRY:")
    assert block.index("start_license_drift_monitor()") > block.index("if settings.IS_CENTRAL_REGISTRY:"), "the drift monitor stays central"


# ── cadence ───────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_a_check_never_runs_before_its_interval_and_a_not_due_wake_leaves_its_cycle_as_it_was(mk, quiet):
    await _set(mk, fast="dry_run", slow="dry_run")
    fast, slow = FakeCheck("fast", interval=1800), FakeCheck("slow")          # 30 min and the 6 h default
    out = await _run(mk, [fast, slow], T0)
    assert set(out) == {"fast", "slow"} and fast.reads == ["a"] and slow.reads == ["a"]
    assert quiet.received == [], "a first quiet reading emits nothing"
    out = await _run(mk, [fast, slow], T0 + dt.timedelta(minutes=10))
    assert out == {} and fast.reads == ["a"] and slow.reads == ["a"], "nothing is due ten minutes later"
    assert (await _cycles(mk))["fast"]["at"] == T0.isoformat(), "a wake that finds it not due leaves its last cycle as it was"
    out = await _run(mk, [fast, slow], T0 + dt.timedelta(minutes=30))
    assert set(out) == {"fast"} and fast.reads == ["a", "a"] and slow.reads == ["a"], "the 30-minute check runs at 30 minutes"
    out = await _run(mk, [fast, slow], T0 + dt.timedelta(hours=6))
    assert set(out) == {"fast", "slow"} and slow.reads == ["a", "a"]


async def test_a_skip_keeps_when_the_check_last_read(mk):
    await _set(mk, fast="dry_run")
    fast = FakeCheck("fast", interval=1800)
    await _run(mk, [fast], T0)
    await _set(mk, fast="off")
    await _run(mk, [fast], T0 + dt.timedelta(minutes=5))                      # off: a skip, recorded
    cycles = await _cycles(mk)
    assert cycles["fast"]["skipped"] == "its mode is off" and cycles["fast"]["ran_at"] == T0.isoformat()
    await _set(mk, fast="dry_run")
    assert await _run(mk, [fast], T0 + dt.timedelta(minutes=10)) == {} and fast.reads == ["a"], "switched on again: due at its interval"
    await _run(mk, [fast], T0 + dt.timedelta(minutes=31))
    assert fast.reads == ["a", "a"]


def test_the_next_wake_is_the_earliest_due_check_whose_mode_is_not_off():
    from agentvault_registry.services import compliance_checks as cc
    fast, slow, off = FakeCheck("fast", interval=1800), FakeCheck("slow"), FakeCheck("off", interval=60)
    cycles = {"fast": {"ran_at": T0.isoformat()}, "slow": {"ran_at": T0.isoformat()}}
    now = T0 + dt.timedelta(minutes=5)
    modes = {"fast": "dry_run", "slow": "enforcing"}
    assert cc.next_wake(modes, cycles, now, [fast, slow, off]) == T0 + dt.timedelta(minutes=30)
    assert cc.next_wake({}, cycles, now, [fast, slow]) is None, "every check off: nothing is due"
    assert cc.next_wake({"slow": "dry_run"}, {}, now, [slow]) == now, "a check that never read is due now"
    assert cc.shortest_interval([fast, slow, off]) == 60 and cc.shortest_interval([]) is None
    assert cc.interval_of(FakeCheck("x", interval=5)) == cc.MIN_INTERVAL_SECONDS


async def test_the_loop_sleeps_until_the_next_due_check_and_six_hours_with_none(mk, monkeypatch):
    from agentvault_registry.background_tasks import compliance_poller as cp
    from agentvault_registry.services import compliance_checks as cc
    poller = cp.CompliancePoller()
    monkeypatch.setattr(cc, "CHECKS", [])
    assert await poller._next_sleep(False) == cp.POLL_INTERVAL_SECONDS, "no check: 6 hours, as before"
    fast = FakeCheck("fast", interval=1800)
    monkeypatch.setattr(cc, "CHECKS", [fast])
    await _set(mk, "dry_run", fast="dry_run")
    now = dt.datetime.now(dt.timezone.utc)
    await _run(mk, [fast], now)
    wait = await poller._next_sleep(False)
    assert 1700 <= wait <= 1800, wait
    await _set(mk, "dry_run")                                                   # its mode off: the ceiling (the shortest cadence)
    assert await poller._next_sleep(False) == 1800
    await _set(mk, "dry_run", fast="dry_run")
    async with mk() as s:
        await s.execute(text("UPDATE registry_operating_state SET compliance_check_last_cycles = '{}'::jsonb"))
        await s.commit()
    assert await poller._next_sleep(False) == cp.MIN_WAKE_SECONDS, "due now: never below a minute"


# ── where policy_hash runs, and the operator's master ─────────────────────────────────────────────────────────────

async def test_an_operator_with_its_master_off_reads_nothing_and_never_runs_policy_hash(mk, monkeypatch):
    from agentvault_registry.background_tasks import compliance_poller as cp
    from agentvault_registry.services import compliance_checks as cc
    monkeypatch.setenv("OPERATOR_DID", "did:theprotocol:op-test")
    fast = FakeCheck("fast", interval=1800)
    monkeypatch.setattr(cc, "CHECKS", [fast])
    poller = cp.CompliancePoller()
    polled = []

    async def _hash_cycle():
        polled.append(1)
    monkeypatch.setattr(poller, "_poll_cycle", _hash_cycle)
    await _set(mk, None, fast="dry_run")                                        # the master stays off (N3)
    await poller._wake()
    assert fast.reads == [] and polled == [] and await _cycles(mk) == {}, "the master off reads nothing"
    await _set(mk, "dry_run", fast="dry_run")                                   # its own admin sets it
    await poller._wake()
    assert fast.reads == ["a"] and polled == [], "an operator reads its own checks and never policy_hash"


async def test_where_central_policy_hash_runs_on_its_own_clock_and_the_checks_between(mk, monkeypatch):
    from agentvault_registry.background_tasks import compliance_poller as cp
    from agentvault_registry.services import compliance_checks as cc
    monkeypatch.setattr(cp.settings, "IS_CENTRAL_REGISTRY", True)
    fast = FakeCheck("fast", interval=1800)
    monkeypatch.setattr(cc, "CHECKS", [fast])
    await _set(mk, "dry_run", fast="dry_run")
    poller = cp.CompliancePoller()
    polled = []

    async def _hash_cycle():
        polled.append(1)
    monkeypatch.setattr(poller, "_poll_cycle", _hash_cycle)
    await poller._wake()
    assert polled == [1], "the first wake runs policy_hash's cycle"
    async with mk() as s:
        await s.execute(text("UPDATE registry_operating_state SET compliance_check_last_cycles = '{}'::jsonb"))
        await s.commit()
    await poller._wake()
    assert polled == [1] and fast.reads == ["a"], "policy_hash is not due again: only the due checks run"
    poller._policy_hash_last -= cp.POLL_INTERVAL_SECONDS
    await poller._wake()
    assert polled == [1, 1], "six hours later policy_hash runs again"
