"""V0679 79-CDC: the compliance check `regulator_certificates` on a REAL Postgres (services/compliance_check_regulator_certificates).

As DESIGN_2026-11-28_COMPLIANCE_POLL.md sections 3.2 and 6 ask:
  - one test per state against the check's own source: the certificates this registry issued (issued_certificates) and its subject's one
    peer row (its card's signature verdict, its pull clock and the certificates the card carries);
  - the act (the regulator's own decision repeated: deliver again, push the withdrawal list again) only in enforcing, counted every drift
    cycle; dry_run records the reading only;
  - an unreadable source never acts;
  - a control: the check's mode off reads nothing; no regulator role held reads nothing; REGULATOR_ROLE_ENABLED off does not run it.
The wire (regulatory_certificates.send, the federation lane) is the one double; the delivery and the list are the module's own.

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

JA, JB, JW = "eyJhIjoxfQ.eyJjZXJ0IjoiQSJ9.c2lnQQ", "eyJhIjoxfQ.eyJjZXJ0IjoiQiJ9.c2lnQg", "eyJhIjoxfQ.eyJjZXJ0IjoiVyJ9.c2lnVw"


def _h(j):
    from agentvault_registry.services import federation_licence as fl
    return fl.licence_hash(j)


class _Emitter:
    def __init__(self):
        self.received = []

    async def emit(self, **kw):
        self.received.append(kw)


@pytest.fixture
async def w(monkeypatch):
    from agentvault_registry import event_emitter
    from agentvault_registry.models import Base, Developer, IssuedCertificate, PeerRegistry, REGISTRY_STATE_SINGLETON_ID, RegistryOperatingState
    from agentvault_registry.services import regulatory_certificates as rc
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    now = dt.datetime.now(dt.timezone.utc)
    async with mk() as s:
        s.add(RegistryOperatingState(id=REGISTRY_STATE_SINGLETON_ID, compliance_enforcement_mode="dry_run",
                                     compliance_check_modes={"regulator_certificates": "dry_run"}))
        dev = Developer(name="official", email="official@reg.example", hashed_password="x", is_verified=True)
        s.add(dev)
        await s.flush()
        p = PeerRegistry(owner_developer_id=dev.id, name="Sandbox Beta", base_url="https://beta.test:8443", status="ACTIVE", peer_type="frame",
                         admin_contact_email="admin@beta.example", discovery_auth_info={}, trust_domain="beta.example",
                         card_signature_verified=True, card_last_pulled_at=now,
                         cached_registry_card={"compliance": {"regulatory_certificates": [JA, JW]}})
        s.add(p)
        for j, withdrawn in ((JA, None), (JB, None), (JW, now - dt.timedelta(hours=2))):
            s.add(IssuedCertificate(hash=_h(j), subject_trust_domain="beta.example", subject_name="Sandbox Beta", jws=j, approval_id="apr_1",
                                    payload={"domain": "payments", "jurisdiction": "DE"}, issued_at=now - dt.timedelta(hours=3),
                                    expires_at=now + dt.timedelta(days=90), delivered_at=now - dt.timedelta(hours=3), withdrawn_at=withdrawn,
                                    delivery_error=("502 unreachable: peer 'Sandbox Beta' unreachable" if j == JB else None)))
        await s.commit()
        pid = p.id
    em = _Emitter()
    monkeypatch.setattr(event_emitter, "get_event_emitter", lambda: em)
    monkeypatch.setenv("REGULATOR_ROLE_ENABLED", "true")
    sent = []

    async def _send(db, peer_name, path, body):
        sent.append((peer_name, path, sorted(body)))
        return 200, {}
    monkeypatch.setattr(rc, "send", _send)

    async def _own_role(db):
        return SimpleNamespace(jws="LICENCE-JWS"), {"jurisdiction": "DE"}
    monkeypatch.setattr(rc, "_own_role", _own_role)

    async def _list(db):
        return "SIGNED-LIST"
    monkeypatch.setattr(rc, "withdrawal_list", _list)
    from agentvault_registry.services import compliance_check_licence as lc
    monkeypatch.setattr(lc, "cycle_seconds", lambda: 30)
    yield SimpleNamespace(mk=mk, em=em, sent=sent, pid=pid, now=now, rc=rc)
    await engine.dispose()


async def _mode(w, master="dry_run", check="dry_run"):
    async with w.mk() as s:
        await s.execute(text("UPDATE registry_operating_state SET compliance_enforcement_mode = :m, compliance_check_modes = "
                             "CAST(:c AS JSONB)"), {"m": master, "c": '{"regulator_certificates": "%s"}' % check})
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
        return (await cc.run_checks(s, master)).get("regulator_certificates")


async def _readings(w):
    async with w.mk() as s:
        rows = (await s.execute(text("SELECT * FROM compliance_check_readings WHERE check_name = 'regulator_certificates'"))).mappings().all()
    return {r["subject_id"]: dict(r) for r in rows}


# ── one test per state ───────────────────────────────────────────────────────────────────────────────────────────────────────


async def test_ok_drift_and_a_withdrawal_not_taken_in_dry_run_are_readings_and_no_more(w):
    out = await _cycle(w)
    r = await _readings(w)
    assert r[_h(JA)]["state"] == "ok" and r[_h(JA)]["saw"]["on_card"] is True
    b = r[_h(JB)]
    assert b["state"] == "drift" and b["saw"]["change"] == "live here and not on its subject's card"
    assert b["saw"]["delivery_error"] == "502 unreachable: peer 'Sandbox Beta' unreachable", "the delivery's own recorded outcome"
    assert r[_h(JW)]["state"] == "drift" and r[_h(JW)]["saw"]["change"] == "withdrawn here and still on its subject's card"
    assert out["counts"]["would_act"] == 2 and w.sent == [], "dry_run sends nothing"
    assert [e["event_type"] for e in w.em.received].count("ComplianceCheckDrift") == 2, "one event per drift: not a private check"


async def test_a_card_pulled_too_soon_after_the_issue_or_the_withdrawal_is_ok_pending(w):
    async with w.mk() as s:
        await s.execute(text("UPDATE issued_certificates SET issued_at = :t WHERE hash = :h"), {"t": w.now - dt.timedelta(seconds=10), "h": _h(JB)})
        await s.execute(text("UPDATE issued_certificates SET withdrawn_at = :t WHERE hash = :h"), {"t": w.now - dt.timedelta(seconds=10), "h": _h(JW)})
        await s.commit()
    await _cycle(w)
    r = await _readings(w)
    assert r[_h(JB)]["state"] == "ok" and r[_h(JB)]["saw"]["pending"] == "the card was pulled within a sync cycle of the issue"
    assert r[_h(JW)]["state"] == "ok" and r[_h(JW)]["saw"]["pending"] == "the card was pulled within a sync cycle of the withdrawal"


async def test_unreadable_never_acts_even_in_enforcing(w):
    await _mode(w, "enforcing", "enforcing")
    cases = ((dict(card_signature_verified=False), "the subject's registry card: its signature is not verified here"),
             (dict(card_signature_verified=True, card_last_pulled_at=dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=11)),
              "the subject's registry card: last pulled "),
             (dict(card_last_pulled_at=None), "the subject's registry card: never pulled"),
             (dict(status="INACTIVE", card_last_pulled_at=dt.datetime.now(dt.timezone.utc)),
              "the subject's peer row: no ACTIVE peer row here is the certified frame beta.example"))
    for cols, how in cases:
        await _peer(w, **cols)
        out = await _cycle(w)
        r = (await _readings(w))[_h(JB)]
        assert r["state"] == "unreadable" and r["could_not_read"].startswith(how), (cols, r["could_not_read"])
        assert out["counts"]["acted"] == 0
    assert w.sent == []


async def test_a_card_at_its_certificate_cap_without_this_one_is_unreadable_not_drift(w):
    others = [f"eyJ4IjoxfQ.eyJuIjp7aX19.{i:04d}" for i in range(w.rc.MAX_ON_CARD)]
    await _peer(w, cached_registry_card={"compliance": {"regulatory_certificates": others}})
    await _cycle(w)
    r = (await _readings(w))[_h(JB)]
    assert r["state"] == "unreadable" and "it carries its first 10 certificates and not this one" in r["could_not_read"]


async def test_not_applicable_an_expired_certificate_leaves_the_check(w):
    await _cycle(w)
    async with w.mk() as s:
        await s.execute(text("UPDATE issued_certificates SET expires_at = now() - interval '1 minute' WHERE hash = :h"), {"h": _h(JB)})
        await s.commit()
    await _cycle(w)
    r = (await _readings(w))[_h(JB)]
    assert r["state"] == "not_applicable" and r["saw"]["why"] == "expired" and r["previous_state"] == "drift"


# ── the act ──────────────────────────────────────────────────────────────────────────────────────────────────────────────────


async def test_enforcing_delivers_a_missing_certificate_again_and_pushes_the_list_again_every_drift_cycle(w):
    await _mode(w, "enforcing", "enforcing")
    out = await _cycle(w)
    assert out["counts"]["acted"] == 2
    assert sorted(w.sent) == sorted([("Sandbox Beta", w.rc.FEDERATION_PATH, ["certificate", "licence"]),
                                     ("Sandbox Beta", w.rc.WITHDRAWALS_PATH, ["list"])])
    async with w.mk() as s:
        row = (await s.execute(text("SELECT delivered_at, delivery_error FROM issued_certificates WHERE hash = :h"), {"h": _h(JB)})).one()
    assert row[1] is None and row[0] is not None, "the delivery's own record says it landed"
    w.sent.clear()
    out = await _cycle(w)                                   # the card has not changed: the decision is repeated, counted again
    assert out["counts"]["acted"] == 2 and len(w.sent) == 2
    await _peer(w, cached_registry_card={"compliance": {"regulatory_certificates": [JA, JB]}})
    w.sent.clear()
    out = await _cycle(w)
    r = await _readings(w)
    assert r[_h(JB)]["state"] == "ok" and r[_h(JW)]["state"] == "ok" and out["counts"]["acted"] == 0 and w.sent == []


# ── the control and where it runs ────────────────────────────────────────────────────────────────────────────────────────────


async def test_mode_off_no_role_and_the_role_switch_off_read_nothing(w, monkeypatch):
    await _mode(w, "enforcing", "off")
    out = await _cycle(w)
    assert out["skipped"] == "its mode is off" and await _readings(w) == {}
    await _mode(w, "enforcing", "enforcing")

    async def _no_role(db):
        raise w.rc.CertRefusal(409, "no_role", "this registry's frame licence carries no regulator role: it certifies nothing")
    monkeypatch.setattr(w.rc, "_own_role", _no_role)
    out = await _cycle(w)
    assert out["counts"] == {**{s: 0 for s in ("ok", "drift", "soon", "unreadable", "not_applicable")}, "acted": 0, "would_act": 0, "act_failed": 0}
    assert await _readings(w) == {} and w.sent == []
    monkeypatch.setenv("REGULATOR_ROLE_ENABLED", "false")
    out = await _cycle(w)
    assert out["skipped"] == "REGULATOR_ROLE_ENABLED is off: this registry issues no regulatory certificate"
