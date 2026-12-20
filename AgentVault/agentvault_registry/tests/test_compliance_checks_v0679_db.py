"""V0679 79-CD0: the compliance poll's shared frame (services/compliance_checks.py), on a REAL Postgres.

The design (sessionlogs2026/DESIGN_2026-11-28_COMPLIANCE_POLL.md section 1): after today's policy_hash check, the poll's cycle runs a list of
small check classes, each in its own mode. 79-CD0 registers none, so these tests register fakes that state exactly what each subject reads.

  - with no check registered nothing is read, and policy_hash's events and the cycle summary are the ones they always were (pinned here);
  - a reading is stored as the latest per (check, subject); a change of state emits ONE event, an unchanged reading none, a first quiet
    reading none; a drift says what it read before;
  - unreadable is never ok and never drift: a read that raises is that subject's unreadable reading, naming how it failed; the shape and
    the table both refuse a could_not_read on a readable state and an unreadable one without it;
  - a check acts only in enforcing: dry_run counts what it would do, off reads nothing, the master off reads nothing;
  - one check failing never costs the cycle or another check; a check that does not run here reads nothing and says why;
  - the mode route sets one check's mode (policy_hash and an unknown name refused) and the checks route lists policy_hash first.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import os
import pathlib
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

MIGRATION = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0302_compliance_check_readings.py"
T0 = dt.datetime(2026, 11, 28, 9, 0, tzinfo=dt.timezone.utc)


@pytest.fixture
async def mk():
    from agentvault_registry.models import Base, REGISTRY_STATE_SINGLETON_ID, RegistryOperatingState
    from tests import _audit_log_table
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
        await _audit_log_table.make(conn)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        s.add(RegistryOperatingState(id=REGISTRY_STATE_SINGLETON_ID, compliance_enforcement_mode="dry_run"))
        await s.commit()
    yield maker
    await engine.dispose()


class _Emitter:
    """The event emitter's double: every emit is recorded in `received`, and the tests assert on it."""

    def __init__(self):
        self.received = []

    async def emit(self, **kw):
        self.received.append(kw)


@pytest.fixture
def events(monkeypatch):
    from agentvault_registry import event_emitter
    e = _Emitter()
    monkeypatch.setattr(event_emitter, "get_event_emitter", lambda: e)
    return e


def _cc():
    from agentvault_registry.services import compliance_checks as cc
    return cc


class FakeCheck:
    """A check whose subjects and readings the test states: `plan` maps a subject id to (state, saw, could_not_read) or to an exception."""

    def __init__(self, name, plan, *, here=(True, ""), subjects_raise=None, act_name="noted"):
        self.name, self.plan, self.here, self.subjects_raise, self.act_name = name, dict(plan), here, subjects_raise, act_name
        self.reads, self.acts = [], []

    def runs_here(self):
        return self.here

    async def subjects(self, db):
        if self.subjects_raise:
            raise self.subjects_raise
        cc = _cc()
        return [cc.Subject("peer", sid, f"peer {sid}") for sid in self.plan]

    async def read(self, db, subject):
        cc = _cc()
        self.reads.append(subject.id)
        p = self.plan[subject.id]
        if isinstance(p, Exception):
            raise p
        if callable(p):                  # a read that answers with a Reading the test builds (about another subject or check)
            return p(subject)
        state, saw, cnr = p
        return cc.Reading(self.name, subject, state, saw, cnr)

    async def act(self, db, reading, *, changed):
        self.acts.append((reading.subject.id, changed))
        return self.act_name


async def _set_modes(mk, **modes):
    from agentvault_registry.models import REGISTRY_STATE_SINGLETON_ID, RegistryOperatingState
    async with mk() as s:
        row = await s.get(RegistryOperatingState, REGISTRY_STATE_SINGLETON_ID)
        row.compliance_check_modes = dict(modes)
        await s.commit()


async def _rows(mk, check):
    async with mk() as s:
        return {r["subject_id"]: dict(r) for r in (await s.execute(text(
            "SELECT * FROM compliance_check_readings WHERE check_name = :c"), {"c": check})).mappings().all()}


async def _cycle(mk, checks, master="dry_run", now=T0):
    async with mk() as s:
        return await _cc().run_checks(s, master, checks=checks, now=now)


def _types(events):
    return [(e["event_type"], e["data"]["subject"]["id"]) for e in events.received]


# ── policy_hash stays as it was ───────────────────────────────────────────────────────────────────────────────────

async def test_with_no_check_registered_nothing_is_read_and_the_cycle_summary_is_the_one_it_always_was(mk, events, monkeypatch):
    cc = _cc()
    assert [c.name for c in cc.CHECKS] == ["licence", "regulator_withdrawals", "residency", "audit_grants", "regulator_certificates", "regulator_binding"], "each check is its own order, registered in build order"
    monkeypatch.setattr(cc, "CHECKS", [])   # with none registered the frame reads nothing and the summary is the old one
    async with mk() as s:
        assert await cc.run_checks(s, "enforcing") == {}
    from agentvault_registry.background_tasks import compliance_poller as cp
    monkeypatch.setattr(cp, "get_event_emitter", lambda: events)
    poller = cp.CompliancePoller.__new__(cp.CompliancePoller)
    await poller._emit_cycle_summary(T0, "dry_run", peers_polled=5, drifts=0, would_quarantine=0, failures=0, skipped=None, checks={})
    (summary,) = events.received
    assert summary["event_type"] == "CompliancePollCycleCompleted"
    assert set(summary["data"]) == {"started_at", "completed_at", "duration_ms", "mode", "enforcement_env_flag", "peers_polled",
                                    "drifts_detected", "would_quarantine_count", "poll_failures", "skipped_reason"}, \
        "with no check registered the summary carries exactly its old keys"
    events.received.clear()
    await poller._emit_cycle_summary(T0, "dry_run", peers_polled=5, drifts=0, would_quarantine=0, failures=0, skipped=None,
                                     checks={"x": {"mode": "dry_run"}})
    assert events.received[0]["data"]["checks"] == {"x": {"mode": "dry_run"}}


async def test_policy_hash_events_are_pinned(events, monkeypatch):
    """policy_hash's dry-run drift, byte for byte as before 79-CD0 (its quarantine and unreachable_3x paths are untouched)."""
    from agentvault_registry.background_tasks import compliance_poller as cp
    from agentvault_registry.core.base_network_params import DriftSeverity
    monkeypatch.setattr(cp, "get_event_emitter", lambda: events)
    poller = cp.CompliancePoller.__new__(cp.CompliancePoller)
    peer = SimpleNamespace(id=7, name="asia", base_url="https://asia.test")
    comp = SimpleNamespace(policy_version=2, policy_json={"policy_source": "amended"})
    await poller._emit_dry_run_drift(peer=peer, compliance=comp, check=SimpleNamespace(stored_hash="a" * 64, fetched_hash="b" * 64),
                                     severity=DriftSeverity.HIGH, grace_hours=24, mode="dry_run", trigger="hash_mismatch",
                                     fetched={"policy_version": 3, "policy_source": "amended"})
    (e,) = events.received
    assert e["event_type"] == "ComplianceDryRunDrift" and e["aggregate_id"] == "7" and e["aggregate_type"] == "FederatedRegistry"
    assert e["data"] == {"peer_registry_id": 7, "peer_name": "asia", "peer_url": "https://asia.test", "trigger": "hash_mismatch",
                         "severity": DriftSeverity.HIGH.value, "what_would_happen": "quarantine_with_24h_grace",
                         "would_fire_in_enforcing_mode": True, "mode_at_detection": "dry_run",
                         "enforcement_env_flag": cp.settings.FEDERATION_ENFORCEMENT_ACTIVE, "stored_hash": "a" * 64,
                         "fetched_hash": "b" * 64, "stored_version": 2, "stored_source": "amended", "fetched_version": 3,
                         "fetched_source": "amended"}
    src = pathlib.Path(cp.__file__).read_text(encoding="utf-8")
    # V0679 79-CDQ (Q1 decided): an unanswered peer is an unreadable reading and a notice; the dry-run drift above is the mismatch's alone
    assert 'trigger="unreachable_3x"' not in src, "an unanswered poll never reads as a drift that would quarantine"


# ── readings and events ───────────────────────────────────────────────────────────────────────────────────────────

async def test_a_change_of_state_emits_one_event_an_unchanged_reading_none_and_a_drift_says_what_it_read_before(mk, events):
    await _set_modes(mk, fake="dry_run")
    fake = FakeCheck("fake", {"a": ("ok", {"verdict": "licensed"}, None), "b": ("drift", {"verdict": "revoked"}, None),
                              "c": ("unreadable", {}, "the licence cycle: no reading since 2026-11-27T09:00Z")})
    out = await _cycle(mk, [fake])
    assert out["fake"]["counts"]["ok"] == 1 and out["fake"]["counts"]["drift"] == 1 and out["fake"]["counts"]["unreadable"] == 1
    assert _types(events) == [("ComplianceCheckDrift", "b"), ("ComplianceCheckUnreadable", "c")], "a first quiet reading emits nothing"
    events.received.clear()
    await _cycle(mk, [fake], now=T0 + dt.timedelta(hours=6))
    assert events.received == [], "an unchanged reading emits nothing"
    rows = await _rows(mk, "fake")
    assert rows["b"]["since"] == T0 and rows["b"]["at"] == T0 + dt.timedelta(hours=6), "since stays, at moves"
    fake.plan.update(a=("drift", {"verdict": "expired"}, None), b=("ok", {"verdict": "licensed"}, None))
    await _cycle(mk, [fake], now=T0 + dt.timedelta(hours=12))
    got = {e["data"]["subject"]["id"]: e for e in events.received}
    assert sorted(_types(events)) == [("ComplianceCheckCleared", "b"), ("ComplianceCheckDrift", "a")]
    drift = got["a"]["data"]
    assert drift["previous"] == {"state": "ok", "saw": {"verdict": "licensed"}, "could_not_read": None,
                                 "at": (T0 + dt.timedelta(hours=6)).isoformat()}, "a drift says what it read before"
    assert drift["saw"] == {"verdict": "expired"} and drift["since"] == (T0 + dt.timedelta(hours=12)).isoformat()
    assert "it was ok" in drift["sentence"] and "expired" in drift["sentence"] and "because" not in drift["sentence"]
    assert got["b"]["data"]["previous"]["state"] == "drift"
    rows = await _rows(mk, "fake")
    assert (rows["a"]["previous_state"], rows["a"]["previous_saw"]) == ("ok", {"verdict": "licensed"})


async def test_unreadable_is_never_ok_and_never_drift(mk, events):
    cc = _cc()
    subj = cc.Subject("peer", "x")
    with pytest.raises(cc.ReadingError):
        cc.Reading("fake", subj, "unreadable", {}, None)
    with pytest.raises(cc.ReadingError):
        cc.Reading("fake", subj, "ok", {}, "the licence cycle: stale")
    with pytest.raises(cc.ReadingError):
        cc.Reading("fake", subj, "drift", {}, "the list: HTTP 502")
    with pytest.raises(cc.ReadingError):
        cc.Reading("fake", subj, "fine", {})
    await _set_modes(mk, fake="enforcing")
    fake = FakeCheck("fake", {"a": RuntimeError("the peer said no"), "b": ("ok", {"n": 1}, None)})
    out = await _cycle(mk, [fake])
    rows = await _rows(mk, "fake")
    assert rows["a"]["state"] == "unreadable" and rows["a"]["could_not_read"] == "the check's read: raised RuntimeError", \
        "a read that raises is unreadable, naming how it failed and never the message (a cause)"
    assert out["fake"]["counts"]["unreadable"] == 1 and out["fake"]["counts"]["ok"] == 1
    assert fake.acts == [], "an unreadable reading never acts, even in enforcing"
    assert _types(events) == [("ComplianceCheckUnreadable", "a")]
    async with mk() as s:   # the table holds the rule too
        with pytest.raises(IntegrityError):
            await s.execute(text("INSERT INTO compliance_check_readings (check_name, subject_kind, subject_id, state, saw, could_not_read, "
                                 "since, at) VALUES ('fake', 'peer', 'z', 'ok', '{}', 'a source: HTTP 502', now(), now())"))
            await s.commit()
    async with mk() as s:
        with pytest.raises(IntegrityError):
            await s.execute(text("INSERT INTO compliance_check_readings (check_name, subject_kind, subject_id, state, saw, since, at) "
                                 "VALUES ('fake', 'peer', 'y', 'unreadable', '{}', now(), now())"))
            await s.commit()


async def test_a_reading_about_another_subject_or_check_is_unreadable_and_leaves_the_other_row_alone(mk, events):
    """session-lead's review of 79-CD0: record() stores under the reading's OWN check and subject, so without the guard a check reading A
    that answered about B would overwrite B's row (an ok over B's drift, a Cleared for a peer it never read) and, in enforcing, act on B."""
    cc = _cc()
    await _set_modes(mk, fake="dry_run")
    first = FakeCheck("fake", {"b": ("drift", {"verdict": "revoked"}, None)})
    await _cycle(mk, [first])
    events.received.clear()
    await _set_modes(mk, fake="enforcing")
    wrong = FakeCheck("fake", {"a": lambda subject: cc.Reading("fake", cc.Subject("peer", "b", "peer b"), "drift", {"verdict": "x"})})
    out = await _cycle(mk, [wrong], now=T0 + dt.timedelta(hours=6))
    rows = await _rows(mk, "fake")
    assert rows["a"]["state"] == "unreadable"
    assert rows["a"]["could_not_read"] == "the check: answered a reading that is not about this check and subject"
    assert (rows["b"]["state"], rows["b"]["saw"], rows["b"]["at"]) == ("drift", {"verdict": "revoked"}, T0), "B's row is untouched"
    assert wrong.acts == [] and out["fake"]["counts"]["acted"] == 0, "nothing acts"
    assert _types(events) == [("ComplianceCheckUnreadable", "a")], "no event about B, which this cycle never read"
    events.received.clear()
    other = FakeCheck("fake", {"c": lambda subject: cc.Reading("othercheck", subject, "drift", {"verdict": "x"})})
    await _cycle(mk, [other], now=T0 + dt.timedelta(hours=12))
    rows = await _rows(mk, "fake")
    assert rows["c"]["state"] == "unreadable"
    assert rows["c"]["could_not_read"] == "the check: answered a reading that is not about this check and subject"
    assert await _rows(mk, "othercheck") == {}, "no row is written for the other check"
    assert other.acts == [] and _types(events) == [("ComplianceCheckUnreadable", "c")]


# ── modes and acts ────────────────────────────────────────────────────────────────────────────────────────────────

async def test_a_check_acts_only_in_enforcing_dry_run_counts_what_it_would_do_and_off_reads_nothing(mk, events):
    plan = {"a": ("drift", {"verdict": "revoked"}, None)}
    dry = FakeCheck("fake", plan)
    await _set_modes(mk, fake="dry_run")
    out = await _cycle(mk, [dry])
    assert dry.acts == [] and out["fake"]["counts"]["would_act"] == 1 and out["fake"]["counts"]["acted"] == 0
    enf = FakeCheck("fake", plan)
    await _set_modes(mk, fake="enforcing")
    out = await _cycle(mk, [enf], now=T0 + dt.timedelta(hours=6))
    assert enf.acts == [("a", False)], "the drift was already there: changed is False"
    assert out["fake"]["counts"]["acted"] == 1
    off = FakeCheck("other", {"a": ("drift", {}, None)})
    await _set_modes(mk)            # absent = off
    out = await _cycle(mk, [off])
    assert off.reads == [] and out["other"]["skipped"] == "its mode is off" and await _rows(mk, "other") == {}
    master_off = FakeCheck("fake", plan)
    await _set_modes(mk, fake="enforcing")
    async with mk() as s:
        assert await _cc().run_checks(s, "off", checks=[master_off]) == {}
    assert master_off.reads == [] and master_off.acts == [], "the master off reads nothing"


async def test_one_check_failing_never_costs_another_and_a_check_that_does_not_run_here_reads_nothing(mk, events):
    await _set_modes(mk, broken="dry_run", away="dry_run", fine="dry_run")
    broken = FakeCheck("broken", {"a": ("ok", {}, None)}, subjects_raise=ConnectionError("x"))
    away = FakeCheck("away", {"a": ("ok", {}, None)}, here=(False, "REGULATORY_CERTIFICATES_MODE is off"))
    fine = FakeCheck("fine", {"a": ("ok", {"n": 1}, None), "b": ValueError("y")})
    out = await _cycle(mk, [broken, away, fine])
    assert out["broken"]["error"] == "listing its subjects raised ConnectionError"
    assert out["away"]["skipped"] == "REGULATORY_CERTIFICATES_MODE is off" and away.reads == []
    assert out["fine"]["counts"]["ok"] == 1 and out["fine"]["counts"]["unreadable"] == 1
    from agentvault_registry.models import REGISTRY_STATE_SINGLETON_ID, RegistryOperatingState
    async with mk() as s:
        cycles = (await s.get(RegistryOperatingState, REGISTRY_STATE_SINGLETON_ID)).compliance_check_last_cycles
    assert set(cycles) == {"broken", "away", "fine"} and cycles["fine"]["at"] == T0.isoformat()


# ── the routes ────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_the_mode_route_sets_one_checks_mode_and_the_checks_route_lists_policy_hash_first(mk, events, monkeypatch):
    cc = _cc()
    from agentvault_registry.routers import consul_admin as ca
    monkeypatch.setattr(ca, "get_event_emitter", lambda: events)
    fake = FakeCheck("fake", {"a": ("drift", {"verdict": "revoked"}, None), "b": ("ok", {}, None)})
    monkeypatch.setattr(cc, "CHECKS", [fake])
    admin = SimpleNamespace(email="admin@test.invalid", id=1)
    async with mk() as s:
        out = await ca.set_mode(ca.EnforcementModeWrite(mode="dry_run", reason="the frame's first check", check="fake"), s, admin)
    assert out.check_modes == {"fake": "dry_run"} and out.mode == "dry_run", "the master is untouched"
    (changed,) = [e for e in events.received if e["event_type"] == "ComplianceEnforcementModeChanged"]
    assert changed["data"]["check"] == "fake" and (changed["data"]["previous_mode"], changed["data"]["new_mode"]) == ("off", "dry_run")
    from fastapi import HTTPException
    for check, code in (("policy_hash", 400), ("nobody", 404)):
        async with mk() as s:
            with pytest.raises(HTTPException) as e:
                await ca.set_mode(ca.EnforcementModeWrite(mode="enforcing", reason="should be refused", check=check), s, admin)
        assert e.value.status_code == code, (check, e.value.detail)
    await _cycle(mk, [fake])
    async with mk() as s:
        view = await ca.list_checks(s)
    assert [c.name for c in view.checks] == ["policy_hash", "fake"] and view.master_mode == "dry_run"
    ph, row = view.checks
    assert ph.built_in and ph.mode == "dry_run" and ph.readings_route.endswith("/overview")
    assert row.mode == "dry_run" and row.counts["drift"] == 1 and row.counts["ok"] == 1 and row.last_cycle["at"] == T0.isoformat()
    assert [r["subject"]["id"] for r in row.subjects] == ["a"], "only the readings in drift, soon or unreadable are listed"
    assert row.subjects[0]["sentence"].startswith("peer a: read verdict")


# ── the migration ─────────────────────────────────────────────────────────────────────────────────────────────────

async def test_migration_0302_builds_what_the_models_declare_and_takes_it_back(mk):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    spec = importlib.util.spec_from_file_location("m0302", MIGRATION)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.revision == "0302_compliance_check_readings" and len(mod.revision) <= 32
    assert (MIGRATION.parent / f"{mod.down_revision}.py").is_file(), mod.down_revision

    async def shape(conn):
        cols = (await conn.execute(text(
            "SELECT table_name, column_name, data_type, is_nullable, column_default FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND (table_name = 'compliance_check_readings' OR (table_name = 'registry_operating_state' "
            "AND column_name LIKE 'compliance_check_%')) ORDER BY 1, 2"))).all()
        cons = (await conn.execute(text(
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid = 'compliance_check_readings'::regclass "
            "ORDER BY 1"))).all()
        idx = (await conn.execute(text("SELECT indexname FROM pg_indexes WHERE schemaname = current_schema() "
                                       "AND tablename = 'compliance_check_readings' ORDER BY 1"))).all()
        return [tuple(r) for r in cols], [tuple(r) for r in cons], [r[0] for r in idx]

    def run(sync_conn, fn):
        with Operations.context(MigrationContext.configure(sync_conn)):
            fn()

    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        from_models = await shape(conn)
        await conn.run_sync(run, mod.downgrade)
        assert (await conn.execute(text("SELECT to_regclass('compliance_check_readings')"))).scalar() is None
        await conn.run_sync(run, mod.upgrade)
        from_migration = await shape(conn)
    await engine.dispose()
    assert from_migration == from_models, (from_migration, from_models)
