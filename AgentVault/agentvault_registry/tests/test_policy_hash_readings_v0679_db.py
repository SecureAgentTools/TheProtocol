"""V0679 79-CDQ: policy_hash's readings, and an unanswered peer is unreadable and a notice, never a quarantine, on a REAL Postgres.

His Q1 (DESIGN_2026-11-28_COMPLIANCE_POLL_V2.md): no answer is not proof of misconduct. The poll cycle runs for real
(background_tasks/compliance_poller.CompliancePoller._poll_cycle) against a peer whose answer the test states:
  - every poll records policy_hash's reading about the peer in compliance_check_readings: ok, drift (with what it read), or unreadable
    naming how the poll failed; a change of state emits one event;
  - three unanswered polls in a row: unreadable, ONE notice to the frame's admins at the third, and no quarantine, even in enforcing with
    FEDERATION_ENFORCEMENT_ACTIVE on; no dry-run drift "would quarantine" either;
  - a hash mismatch keeps its act exactly as before: in enforcing with the env flag on it quarantines with the same arguments; in dry_run
    it emits ComplianceDryRunDrift;
  - the cycle is recorded as policy_hash's last cycle, and the checks route counts its readings.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import contextlib
import os
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

STORED = "a" * 64
OTHER = "b" * 64


class _Emitter:
    """The event emitter's double: every emit is recorded in `received`."""

    def __init__(self):
        self.received = []

    async def emit(self, **kw):
        self.received.append(kw)


@pytest.fixture
async def world(monkeypatch):
    from agentvault_registry import event_emitter
    from agentvault_registry.background_tasks import compliance_poller as cp
    from agentvault_registry.background_tasks import push_notify
    from agentvault_registry.models import (Base, Developer, FederatedRegistryCompliance, PeerRegistry, REGISTRY_STATE_SINGLETON_ID,
                                            RegistryOperatingState)
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        s.add(RegistryOperatingState(id=REGISTRY_STATE_SINGLETON_ID, compliance_enforcement_mode="dry_run"))
        owner = Developer(name="admin", email="admin@frame.example", hashed_password="x", is_verified=True)
        s.add(owner)
        await s.flush()
        peer = PeerRegistry(owner_developer_id=owner.id, name="asia", base_url="https://asia.test:8443", status="ACTIVE", peer_type="frame",
                            admin_contact_email="admin@asia.example", discovery_auth_info={})
        s.add(peer)
        await s.flush()
        s.add(FederatedRegistryCompliance(peer_registry_id=peer.id, policy_json={}, policy_hash=STORED, policy_version=2,
                                          federation_status="federated", compliance_score=100.0, drift_events_count=0,
                                          consecutive_poll_failures=0, admitted_by="compliance_poller:first_sight"))
        await s.commit()
        peer_id = peer.id

    @contextlib.asynccontextmanager
    async def _ctx():
        async with maker() as s:
            yield s
    monkeypatch.setattr(cp, "get_db_context", _ctx)
    em = _Emitter()
    monkeypatch.setattr(event_emitter, "get_event_emitter", lambda: em)
    monkeypatch.setattr(cp, "get_event_emitter", lambda: em)
    notices = []

    async def _audience(type_key, **kw):
        notices.append((type_key, kw))
        return 1
    monkeypatch.setattr(push_notify, "notify_audience", _audience)
    monkeypatch.setattr(push_notify, "spawn_notice", lambda coro: __import__("asyncio").get_event_loop().create_task(coro))
    poller = cp.CompliancePoller()
    quarantines = []

    async def _quarantine(**kw):
        quarantines.append(kw)
    monkeypatch.setattr(poller._monitor, "trigger_quarantine", _quarantine)
    answers = []

    async def _fetch(p):
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a
    monkeypatch.setattr(poller, "_fetch_policy_compliance", _fetch)
    yield SimpleNamespace(maker=maker, poller=poller, em=em, notices=notices, quarantines=quarantines, answers=answers, peer_id=peer_id,
                          cp=cp)
    await engine.dispose()


async def _mode(w, mode):
    async with w.maker() as s:
        await s.execute(text("UPDATE registry_operating_state SET compliance_enforcement_mode = :m"), {"m": mode})
        await s.commit()


async def _reading(w):
    async with w.maker() as s:
        r = (await s.execute(text("SELECT * FROM compliance_check_readings WHERE check_name = 'policy_hash'"))).mappings().all()
    return [dict(x) for x in r]


def _answer(h):
    return ({"policy_hash": h, "policy_version": 3, "policy_source": "amended"}, None)


def _types(w):
    return [e["event_type"] for e in w.em.received if e["event_type"].startswith("Compliance")]


async def _settle():
    import asyncio
    await asyncio.sleep(0)


async def test_every_poll_records_policy_hash_s_reading_about_the_peer(world):
    w = world
    w.answers.append(_answer(STORED))
    await w.poller._poll_cycle()
    (r,) = await _reading(w)
    assert (r["subject_kind"], r["subject_id"], r["subject_name"], r["state"]) == ("peer", str(w.peer_id), "asia", "ok")
    assert r["saw"]["fetched_hash"] == STORED[:16] and r["saw"]["fetched_version"] == 3
    assert "ComplianceCheckDrift" not in _types(w), "a first quiet reading emits nothing"
    w.answers.append(_answer(OTHER))
    await w.poller._poll_cycle()
    (r,) = await _reading(w)
    assert r["state"] == "drift" and r["saw"]["fetched_hash"] == OTHER[:16] and r["saw"]["stored_hash"] == STORED[:16]
    assert r["previous_state"] == "ok", "a drift says what it read before"
    assert _types(w).count("ComplianceCheckDrift") == 1
    from agentvault_registry.services import compliance_checks as cc
    async with w.maker() as s:
        row = await cc.state_row(s)
        cycle = row.compliance_check_last_cycles["policy_hash"]
        assert cycle["mode"] == "dry_run" and cycle["counts"]["drift"] == 1, cycle
        (ph,) = [c for c in await cc.overview(s, master_mode="dry_run", central=True) if c["name"] == "policy_hash"]
    assert ph["counts"]["drift"] == 1 and [x["subject"]["name"] for x in ph["subjects"]] == ["asia"]


async def test_three_unanswered_polls_are_unreadable_and_one_notice_and_never_a_quarantine_even_in_enforcing(world, monkeypatch):
    w = world
    import httpx
    monkeypatch.setattr(w.cp.settings, "FEDERATION_ENFORCEMENT_ACTIVE", True)
    await _mode(w, "enforcing")
    w.answers.extend([(None, "HTTP 503"), httpx.ConnectError("refused"), (None, "HTTP 503"), (None, "HTTP 503")])
    for n in range(1, 5):
        await w.poller._poll_cycle()
        await _settle()
        (r,) = await _reading(w)
        assert r["state"] == "unreadable" and r["saw"] == {"unanswered_in_a_row": n}, r
        assert r["could_not_read"] == ("the peer's policy-compliance endpoint: ConnectError" if n == 2
                                       else "the peer's policy-compliance endpoint: HTTP 503"), "how it failed, never why"
        assert len(w.notices) == (0 if n < 3 else 1), (n, w.notices)
    assert w.notices[0][0] == "compliance.peer_unanswered" and "asia" in w.notices[0][1]["message"]
    assert w.quarantines == [], "an unanswered peer is never quarantined"
    assert _types(w).count("ComplianceCheckUnreadable") == 1, "one event: the change to unreadable"
    assert not [e for e in w.em.received if e["event_type"] == "ComplianceDryRunDrift"], "no drift that would quarantine"


async def test_unanswered_polls_in_dry_run_emit_no_dry_run_drift(world):
    w = world
    w.answers.extend([(None, "HTTP 502")] * 3)
    for _ in range(3):
        await w.poller._poll_cycle()
        await _settle()
    assert not [e for e in w.em.received if e["event_type"] == "ComplianceDryRunDrift"]
    assert len(w.notices) == 1


async def test_a_hash_mismatch_keeps_its_act_exactly_as_before(world, monkeypatch):
    w = world
    monkeypatch.setattr(w.cp.settings, "FEDERATION_ENFORCEMENT_ACTIVE", True)
    await _mode(w, "enforcing")
    w.answers.append(_answer(OTHER))
    await w.poller._poll_cycle()
    (q,) = w.quarantines
    from agentvault_registry.core.base_network_params import DriftSeverity, GRACE_PERIOD_HOURS
    assert q["peer_id"] == w.peer_id and q["severity"] == DriftSeverity.HIGH and q["grace_hours"] == GRACE_PERIOD_HOURS[DriftSeverity.HIGH]
    assert q["reason"] == f"Policy hash mismatch detected by compliance poller. Stored={STORED[:16]}... Fetched={OTHER[:16]}..."
    monkeypatch.setattr(w.cp.settings, "FEDERATION_ENFORCEMENT_ACTIVE", False)   # enforcing, the env flag off: the dry-run drift, as before
    async with w.maker() as s:
        await s.execute(text("UPDATE federated_registry_compliance SET federation_status = 'federated', quarantine_grace_expires = NULL"))
        await s.commit()
    w.answers.append(_answer(OTHER))
    await w.poller._poll_cycle()
    drifts = [e for e in w.em.received if e["event_type"] == "ComplianceDryRunDrift"]
    assert drifts and drifts[-1]["data"]["trigger"] == "hash_mismatch" and len(w.quarantines) == 1


async def test_a_baseline_that_cannot_be_read_is_policy_hash_s_unreadable_reading(world):
    w = world
    async with w.maker() as s:
        await s.execute(text("DELETE FROM federated_registry_compliance"))
        await s.commit()
    w.answers.append((None, "HTTP 404"))
    await w.poller._poll_cycle()
    (r,) = await _reading(w)
    assert r["state"] == "unreadable" and r["could_not_read"] == "the peer's policy-compliance endpoint: HTTP 404"
    assert r["saw"] == {"baseline": "none yet"}


async def test_a_retired_peer_s_reading_is_let_go_once_and_quietly(world):
    """V0691: a peer that is no longer ACTIVE is polled no more, so its last reading is let go; an ACTIVE one stays unreadable."""
    w = world
    from agentvault_registry.models import PeerRegistry
    from agentvault_registry.services import compliance_checks as cc
    async with w.maker() as s:
        first = await s.get(PeerRegistry, w.peer_id)
        s.add(PeerRegistry(owner_developer_id=first.owner_developer_id, name="rosa", base_url="https://rosa.test:8443", status="ACTIVE",
                           peer_type="frame", admin_contact_email="admin@rosa.example", discovery_auth_info={}))
        await s.commit()
    w.answers.extend([(None, "HTTP 503")] * 2)
    await w.poller._poll_cycle()
    assert [r["state"] for r in await _reading(w)] == ["unreadable", "unreadable"]
    async with w.maker() as s:
        await s.execute(text("UPDATE peer_registries SET status = 'INACTIVE' WHERE id = :i"), {"i": w.peer_id})
        await s.commit()
    w.em.received.clear()
    w.answers.append((None, "HTTP 503"))          # the one that is still ACTIVE is polled as before
    await w.poller._poll_cycle()
    await _settle()
    by_name = {r["subject_name"]: r for r in await _reading(w)}
    gone, kept = by_name["asia"], by_name["rosa"]
    assert (gone["state"], gone["saw"], gone["previous_state"]) == ("not_applicable", {"why": "no longer an ACTIVE peer"}, "unreadable")
    assert gone["could_not_read"] is None and kept["state"] == "unreadable"
    async with w.maker() as s:
        (ph,) = [c for c in await cc.overview(s, master_mode="dry_run", central=True) if c["name"] == "policy_hash"]
    assert ph["counts"]["unreadable"] == 1 and [x["subject"]["name"] for x in ph["subjects"]] == ["rosa"]
    assert _types(w).count("ComplianceCheckCleared") == 1 and "ComplianceCheckDrift" not in _types(w)
    w.em.received.clear()
    w.answers.append((None, "HTTP 503"))
    await w.poller._poll_cycle()
    await _settle()
    again = {r["subject_name"]: r for r in await _reading(w)}["asia"]
    assert again["at"] == gone["at"] and "ComplianceCheckCleared" not in _types(w), "once per row"

