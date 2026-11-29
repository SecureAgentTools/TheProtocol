"""V0679 79-CDS (N1): an operator's compliance checks summary, to its parent frame only, on a REAL Postgres.

  - GET /api/v1/federation/policy-compliance on an operator (routers/federation_sync.get_federation_policy_compliance) answers a
    `checks` summary only to a caller in its own trust domain that is not an operator: its parent frame. The other frame (another trust
    domain), a sibling operator (spiffe://<td>/operator/<slug>) and any caller of a frame get the answer they got before, no `checks` key;
  - the summary: per check its mode, its last cycle and its counts by state, read from compliance_check_readings; `audit_grants` its
    mode and last cycle only, never counts;
  - the frame keeps it from the poll it already makes (background_tasks/compliance_poller), sanitized (services/compliance_checks.
    stored_summary: the known shape only, audit_grants' counts dropped even when a peer sends them), on federated_registry_compliance
    (peer_checks, peer_checks_at, mig 0303); an answer without the key leaves the kept summary as it was; CONSUL's peer row carries it.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import contextlib
import datetime as dt
import os
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

PARENT = "spiffe://eu.example/service/eu-registry"
OTHER_FRAME = "spiffe://asia.example/service/asia-registry"
SIBLING = "spiffe://eu.example/operator/op-lisbon/registry"
T0 = dt.datetime(2026, 11, 28, 15, 2, tzinfo=dt.timezone.utc)


class _Check:
    def __init__(self, name):
        self.name = name
        self.interval_seconds = 1800


@pytest.fixture
async def mk(monkeypatch):
    from agentvault_registry.models import Base, REGISTRY_STATE_SINGLETON_ID, RegistryOperatingState
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        s.add(RegistryOperatingState(id=REGISTRY_STATE_SINGLETON_ID, compliance_enforcement_mode="dry_run",
                                     compliance_check_modes={"licence": "dry_run", "audit_grants": "enforcing"},
                                     compliance_check_last_cycles={"licence": {"ran_at": T0.isoformat()},
                                                                   "audit_grants": {"ran_at": T0.isoformat()}}))
        for i, st in enumerate(("ok", "ok", "drift", "unreadable")):
            await s.execute(text("INSERT INTO compliance_check_readings (check_name, subject_kind, subject_id, subject_name, state, saw, "
                                 "could_not_read, since, at) VALUES ('licence', 'peer', :i, 'p', :st, '{}'::jsonb, :c, now(), now())"),
                            {"i": str(i), "st": st, "c": "the licence cycle: has not reached p" if st == "unreadable" else None})
        await s.execute(text("INSERT INTO compliance_check_readings (check_name, subject_kind, subject_id, subject_name, state, saw, since, at) "
                             "VALUES ('audit_grants', 'grant', 'g1', 'an organization', 'drift', '{}'::jsonb, now(), now())"))
        await s.commit()
    from agentvault_registry.services import compliance_checks as cc
    monkeypatch.setattr(cc, "CHECKS", [_Check("licence"), _Check("audit_grants")])
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", "eu.example")
    monkeypatch.setenv("OPERATOR_DID", "did:theprotocol:op-amsterdam")
    yield maker
    await engine.dispose()


async def _answer(mk, caller):
    from agentvault_registry.routers.federation_sync import get_federation_policy_compliance
    async with mk() as s:
        return await get_federation_policy_compliance(db=s, spiffe_id=caller)


# ── the operator's answer ────────────────────────────────────────────────────────────────────────────────────────────────────


async def test_the_parent_frame_gets_the_summary_counts_only_and_audit_grants_without_counts(mk):
    out = await _answer(mk, PARENT)
    assert {"policy_hash", "policy_version", "policy_source", "registry_did", "timestamp"} <= set(out)
    s = out["checks"]
    assert s["master_mode"] == "dry_run" and s["at"]
    assert s["checks"]["licence"] == {"mode": "dry_run", "last_cycle": T0.isoformat(),
                                      "counts": {"ok": 2, "drift": 1, "soon": 0, "unreadable": 1, "not_applicable": 0}}
    assert s["checks"]["audit_grants"] == {"mode": "enforcing", "last_cycle": T0.isoformat()}, "audit grants: mode and last cycle, no counts"
    assert "could_not_read" not in str(s) and "an organization" not in str(s), "counts only: no subject, no sentence"


async def test_any_other_caller_gets_the_answer_it_got_before_and_no_checks_key(mk, monkeypatch):
    for caller in (OTHER_FRAME, SIBLING, "internal-secret:docker-dev"):
        out = await _answer(mk, caller)
        assert "checks" not in out and out["policy_hash"], caller
    monkeypatch.delenv("OPERATOR_DID")
    assert "checks" not in await _answer(mk, PARENT), "a frame answers no summary: only an operator does, to its parent"


# ── the frame keeps it, sanitized, from the poll it already makes ────────────────────────────────────────────────────────────


@pytest.fixture
async def frame(mk, monkeypatch):
    from agentvault_registry.background_tasks import compliance_poller as cp
    from agentvault_registry.models import Developer, FederatedRegistryCompliance, PeerRegistry
    monkeypatch.delenv("OPERATOR_DID")
    async with mk() as s:
        owner = Developer(name="admin", email="admin@frame.example", hashed_password="x", is_verified=True)
        s.add(owner)
        await s.flush()
        peer = PeerRegistry(owner_developer_id=owner.id, name="op-amsterdam", base_url="https://op-amsterdam.test:8443", status="ACTIVE",
                            peer_type="cloud_operator", admin_contact_email="a@op.example", discovery_auth_info={}, trust_domain="eu.example")
        s.add(peer)
        await s.flush()
        s.add(FederatedRegistryCompliance(peer_registry_id=peer.id, policy_json={}, policy_hash="a" * 64, policy_version=2,
                                          federation_status="federated", compliance_score=100.0, drift_events_count=0,
                                          consecutive_poll_failures=0, admitted_by="compliance_poller:first_sight"))
        await s.commit()
        pid = peer.id

    @contextlib.asynccontextmanager
    async def _ctx():
        async with mk() as s:
            yield s
    monkeypatch.setattr(cp, "get_db_context", _ctx)

    class _Em:
        def __init__(self):
            self.received = []

        async def emit(self, **kw):
            self.received.append(kw)
    em = _Em()
    monkeypatch.setattr(cp, "get_event_emitter", lambda: em)
    from agentvault_registry import event_emitter
    monkeypatch.setattr(event_emitter, "get_event_emitter", lambda: em)
    poller = cp.CompliancePoller()
    answers = []

    async def _fetch(p):
        return answers.pop(0)
    monkeypatch.setattr(poller, "_fetch_policy_compliance", _fetch)
    yield SimpleNamespace(poller=poller, answers=answers, pid=pid, em=em)


async def _kept(mk):
    async with mk() as s:
        return (await s.execute(text("SELECT peer_checks, peer_checks_at FROM federated_registry_compliance"))).one()


def _data(checks=None):
    d = {"policy_hash": "a" * 64, "policy_version": 2, "policy_source": "amended"}
    if checks is not None:
        d["checks"] = checks
    return (d, None)


async def test_the_frame_keeps_the_summary_from_its_poll_sanitized(mk, frame):
    frame.answers.append(_data({"at": "2026-11-28T15:02:00+00:00", "master_mode": "dry_run", "evil": "x", "checks": {
        "licence": {"mode": "dry_run", "last_cycle": "2026-11-28T15:00:00+00:00",
                    "counts": {"ok": 4, "drift": 1, "unreadable": 1, "bogus": 9, "soon": "2", "not_applicable": True}},
        "audit_grants": {"mode": "enforcing", "last_cycle": None, "counts": {"drift": 3}},
        "x" * 65: {"mode": "dry_run"}, "residency": {"mode": "loud", "counts": {"ok": -1}}}}))
    await frame.poller._poll_cycle()
    assert any(e["event_type"] == "CompliancePollCycleCompleted" for e in frame.em.received), "the poll ran its whole cycle"
    kept, at = await _kept(mk)
    assert kept == {"at": "2026-11-28T15:02:00+00:00", "master_mode": "dry_run", "checks": {
        "licence": {"mode": "dry_run", "last_cycle": "2026-11-28T15:00:00+00:00", "counts": {"ok": 4, "drift": 1, "unreadable": 1}},
        "audit_grants": {"mode": "enforcing", "last_cycle": None},
        "residency": {"mode": None, "last_cycle": None, "counts": {}}}}, "the known shape only; audit_grants' counts dropped here too"
    assert at is not None
    frame.answers.append(_data())   # the next answer carries none (an operator rolled back, say): the kept one stays, with its time
    await frame.poller._poll_cycle()
    assert (await _kept(mk)) == (kept, at)


async def test_consul_s_peer_row_and_detail_carry_it(mk, frame):
    frame.answers.append(_data({"at": "2026-11-28T15:02:00+00:00", "master_mode": "dry_run",
                                "checks": {"licence": {"mode": "dry_run", "last_cycle": None, "counts": {"ok": 1}}}}))
    await frame.poller._poll_cycle()
    from agentvault_registry.models import FederatedRegistryCompliance, PeerRegistry
    from agentvault_registry.routers import consul_admin as ca
    async with mk() as s:
        peer = await s.get(PeerRegistry, frame.pid)
        comp = (await s.execute(text("SELECT id FROM federated_registry_compliance"))).scalar_one()
        comp = await s.get(FederatedRegistryCompliance, comp)
        row = ca._peer_only_row(peer, comp)
    assert row.peer_checks["checks"]["licence"]["counts"] == {"ok": 1} and row.peer_checks_at
    assert "peer_checks" in ca.PeerDetail.model_fields and "peer_checks_at" in ca.PeerDetail.model_fields


def test_the_migration_adds_the_two_columns_after_0302():
    import importlib.util
    import pathlib
    p = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0303_peer_compliance_checks.py"
    spec = importlib.util.spec_from_file_location("m0303", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert (m.revision, m.down_revision) == ("0303_peer_compliance_checks", "0302_compliance_check_readings")
    src = p.read_text(encoding="utf-8")
    assert '"peer_checks", postgresql.JSONB()' in src and '"peer_checks_at", sa.DateTime(timezone=True)' in src
