"""V0679 79-CDA: the compliance check `audit_grants` on a REAL Postgres (services/compliance_check_audit_grants).

As DESIGN_2026-11-28_COMPLIANCE_POLL.md sections 4 and 6 ask:
  - one test per state against the check's own source: the grant (audit_grants) and its home's peer row (status, trust domain, licence
    verdict and its clock, card signature);
  - the act (one notice per transition to the audited side, never a revocation) only in enforcing; dry_run records the reading only;
  - an unreadable source never acts;
  - nothing about a grant leaves this registry: no event for its readings, and the operator's summary carries its mode and last cycle with
    no counts, even with grants in drift;
  - a control: the check's mode off reads nothing, and AUDIT_GRANTS_MODE off does not run it.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import datetime as dt
import os
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

GID, LOCAL = "agr_remote0001", "agr_local00001"


class _Emitter:
    def __init__(self):
        self.received = []

    async def emit(self, **kw):
        self.received.append(kw)


@pytest.fixture
async def w(monkeypatch):
    from agentvault_registry import event_emitter
    from agentvault_registry.background_tasks import push_notify
    from agentvault_registry.models import AuditGrant, Base, Developer, PeerRegistry, REGISTRY_STATE_SINGLETON_ID, RegistryOperatingState
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    now = dt.datetime.now(dt.timezone.utc)
    async with mk() as s:
        s.add(RegistryOperatingState(id=REGISTRY_STATE_SINGLETON_ID, compliance_enforcement_mode="dry_run",
                                     compliance_check_modes={"audit_grants": "dry_run"}))
        dev = Developer(name="ada", email="ada@frame.example", hashed_password="x", is_verified=True)
        s.add(dev)
        await s.flush()
        p = PeerRegistry(owner_developer_id=dev.id, name="asia", base_url="https://asia.test:8443", status="ACTIVE", peer_type="frame",
                         admin_contact_email="admin@asia.example", discovery_auth_info={}, trust_domain="asia.example",
                         licence_state="licensed", licence_reason="a licence the genesis signed", licence_checked_at=now,
                         card_signature_verified=True)
        s.add(p)
        for gid, remote in ((GID, True), (LOCAL, False)):
            s.add(AuditGrant(id=gid, scope_kind="developer", scope_ref=str(dev.id), purpose="the yearly audit", granted_by_developer_id=dev.id,
                             expires_at=now + dt.timedelta(days=10), grantee_developer_id=None if remote else dev.id,
                             grantee_remote_registry="asia" if remote else None, grantee_remote_trust_domain="asia.example" if remote else None,
                             grantee_remote_identity="auditor@asia" if remote else None))
        await s.commit()
        dev_id, pid = dev.id, p.id
    em = _Emitter()
    monkeypatch.setattr(event_emitter, "get_event_emitter", lambda: em)
    notices, spawned = [], []

    async def _notify(type_key, developer_ids, **kw):
        notices.append((type_key, list(developer_ids), kw))
        return 1
    monkeypatch.setattr(push_notify, "notify", _notify)
    monkeypatch.setattr(push_notify, "spawn_notice", spawned.append)
    monkeypatch.setenv("AUDIT_GRANTS_MODE", "on")
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "enforce")
    monkeypatch.delenv("OPERATOR_DID", raising=False)
    from agentvault_registry.services import compliance_check_licence as lc
    monkeypatch.setattr(lc, "cycle_seconds", lambda: 30)
    yield SimpleNamespace(mk=mk, em=em, notices=notices, spawned=spawned, dev_id=dev_id, pid=pid)
    await engine.dispose()


async def _mode(w, master="dry_run", check="dry_run"):
    async with w.mk() as s:
        await s.execute(text("UPDATE registry_operating_state SET compliance_enforcement_mode = :m, compliance_check_modes = "
                             "CAST(:c AS JSONB)"), {"m": master, "c": '{"audit_grants": "%s"}' % check})
        await s.commit()


async def _peer(w, **cols):
    from agentvault_registry.models import PeerRegistry
    async with w.mk() as s:
        p = await s.get(PeerRegistry, w.pid)
        for k, v in cols.items():
            setattr(p, k, v)
        await s.commit()


async def _cycle(w):
    from agentvault_registry.services import compliance_checks as cc
    async with w.mk() as s:
        master = (await s.execute(text("SELECT compliance_enforcement_mode FROM registry_operating_state"))).scalar_one()
        await s.execute(text("UPDATE registry_operating_state SET compliance_check_last_cycles = '{}'::jsonb"))
        await s.commit()
        out = (await cc.run_checks(s, master)).get("audit_grants")
    while w.spawned:
        await w.spawned.pop(0)
    return out


async def _readings(w):
    async with w.mk() as s:
        rows = (await s.execute(text("SELECT * FROM compliance_check_readings WHERE check_name = 'audit_grants'"))).mappings().all()
    return {r["subject_id"]: dict(r) for r in rows}


async def _r(w):
    return (await _readings(w)).get(GID)


# ── one test per state ───────────────────────────────────────────────────────────────────────────────────────────────────────


async def test_ok_the_home_stands_and_a_local_grant_is_not_read(w):
    out = await _cycle(w)
    r = await _readings(w)
    assert set(r) == {GID}, "only grants with a remote grantee"
    assert r[GID]["state"] == "ok" and r[GID]["saw"]["home_row"] == "asia" and r[GID]["saw"]["licence_state"] == "licensed"
    assert out["counts"]["ok"] == 1


async def test_drift_a_home_no_longer_active_or_with_no_row_and_nothing_leaves_the_registry(w):
    await _cycle(w)
    await _peer(w, status="INACTIVE")
    out = await _cycle(w)
    r = await _r(w)
    assert r["state"] == "drift" and r["saw"]["change"] == "its home is no longer an ACTIVE peer (INACTIVE)" and r["previous_state"] == "ok"
    assert out["counts"]["would_act"] == 1 and w.notices == []
    assert not [e for e in w.em.received if str(e.get("event_type", "")).startswith("ComplianceCheck")], \
        "a private check emits no event: an operator's events land on its parent's store"
    async with w.mk() as s:
        await s.execute(text("DELETE FROM peer_registries"))
        await s.commit()
    await _cycle(w)
    assert (await _r(w))["saw"]["change"] == "its home is no peer row of this registry"


async def test_drift_a_refused_licence_and_another_trust_domain(w):
    await _peer(w, licence_state="revoked", licence_reason="the genesis's list revokes it")
    await _cycle(w)
    r = await _r(w)
    assert r["state"] == "drift" and r["saw"]["change"] == "its home's federation licence is revoked"
    assert r["saw"]["licence_reason"] == "the genesis's list revokes it"
    await _peer(w, licence_state="licensed", trust_domain="elsewhere.example")
    await _cycle(w)
    assert (await _r(w))["saw"]["change"] == "the row named asia now carries another trust domain (elsewhere.example)"


async def test_a_frame_renamed_is_the_same_home(w):
    await _peer(w, name="ASIA Frame")
    await _cycle(w)
    r = await _r(w)
    assert r["state"] == "ok" and r["saw"]["home_row"] == "ASIA Frame", "the ACTIVE frame row of the trust domain the grant recorded"


async def test_unreadable_never_acts_even_in_enforcing(w):
    await _mode(w, "enforcing", "enforcing")
    cases = ((dict(licence_state="unverified", licence_reason="the network root is not trusted here yet"),
              "the home's licence verdict: unverified (the network root is not trusted here yet)"),
             (dict(licence_state="licensed", licence_checked_at=dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=6)),
              "the licence cycle: has not reached asia since "),
             (dict(licence_checked_at=None), "the licence cycle: has not reached asia"),
             (dict(licence_checked_at=dt.datetime.now(dt.timezone.utc), card_signature_verified=False),
              "the home's registry card: its signature is not verified here"))
    for cols, how in cases:
        await _peer(w, **cols)
        out = await _cycle(w)
        r = await _r(w)
        assert r["state"] == "unreadable" and r["could_not_read"].startswith(how), (cols, r["could_not_read"])
        assert out["counts"]["acted"] == 0
    assert w.notices == []


async def test_an_operator_reads_no_licence_verdict_and_says_so(w, monkeypatch):
    monkeypatch.setenv("OPERATOR_DID", "did:theprotocol:op-amsterdam")
    await _peer(w, licence_state=None, licence_checked_at=None)
    await _cycle(w)
    r = await _r(w)
    assert r["state"] == "ok" and r["saw"]["licence"] == "not read: this operator writes no peer verdicts"


async def test_not_applicable_a_revoked_or_expired_grant_leaves_the_check(w):
    await _peer(w, status="INACTIVE")
    await _cycle(w)
    async with w.mk() as s:
        await s.execute(text("UPDATE audit_grants SET revoked_at = now() WHERE id = :g"), {"g": GID})
        await s.commit()
    await _cycle(w)
    r = await _r(w)
    assert r["state"] == "not_applicable" and r["saw"]["why"] == "the grant is revoked" and r["previous_state"] == "drift"


# ── the act: a notice to the audited side, never a revocation ────────────────────────────────────────────────────────────────


async def test_enforcing_one_notice_per_transition_to_the_audited_developer_and_the_grant_stays_live(w):
    await _mode(w, "enforcing", "enforcing")
    await _cycle(w)
    await _peer(w, licence_state="suspended", licence_reason="the genesis suspended it")
    out = await _cycle(w)
    assert out["counts"]["acted"] == 1
    ((key, people, kw),) = w.notices
    assert key == "audit.grantee_home_changed" and people == [w.dev_id]
    assert "federation licence is suspended" in kw["message"] and "ending it is your decision" in kw["message"]
    await _cycle(w)
    assert len(w.notices) == 1, "the same drift again: no second notice"
    await _peer(w, licence_state="licensed")
    await _cycle(w)
    assert len(w.notices) == 2 and "stands again" in w.notices[1][2]["title"]
    async with w.mk() as s:
        assert (await s.execute(text("SELECT revoked_at FROM audit_grants WHERE id = :g"), {"g": GID})).scalar_one() is None, \
            "never a revocation on their behalf"


async def test_the_operator_s_summary_carries_no_audit_grants_counts_with_grants_in_drift(w):
    await _peer(w, status="INACTIVE")
    await _cycle(w)
    assert (await _r(w))["state"] == "drift"
    from agentvault_registry.services import compliance_checks as cc
    async with w.mk() as s:
        summary = await cc.summary(s)
    entry = summary["checks"]["audit_grants"]
    assert set(entry) == {"mode", "last_cycle"} and entry["mode"] == "dry_run" and entry["last_cycle"], entry


# ── the control and where it runs ────────────────────────────────────────────────────────────────────────────────────────────


async def test_mode_off_reads_nothing_and_audit_grants_off_does_not_run_it(w, monkeypatch):
    await _mode(w, "enforcing", "off")
    out = await _cycle(w)
    assert out["skipped"] == "its mode is off" and await _readings(w) == {}
    await _mode(w, "enforcing", "enforcing")
    monkeypatch.setenv("AUDIT_GRANTS_MODE", "off")
    out = await _cycle(w)
    assert out["skipped"] == "AUDIT_GRANTS_MODE is off: no audit grant is served here" and await _readings(w) == {}
