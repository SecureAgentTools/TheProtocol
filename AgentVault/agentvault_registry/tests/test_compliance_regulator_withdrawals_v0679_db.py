"""V0679 79-CDW: the compliance check `regulator_withdrawals` on a REAL Postgres (services/compliance_check_regulator_withdrawals).

As DESIGN_2026-11-28_COMPLIANCE_POLL.md sections 3.3 and 6 ask:
  - one test per state against the check's own source: the certificates held here (held_certificates) and the regulator's signed
    withdrawal list, pulled over the federation lane and verified as a push is (regulatory_certificates.verify_withdrawal_list);
  - the act (marking it withdrawn, as a push does) only in enforcing; dry_run records the reading and nothing else;
  - a withdrawn certificate stops covering a REGAUTH act once enforcing marks it (regulatory_auth.certificate_cover);
  - an unreadable list, an unverified one above all, never acts and is never read as "nothing withdrawn";
  - every 30 minutes (Q6), each regulator's list pulled once per cycle; a control: mode off reads nothing.
The lists are real ones, signed with an Ed25519 key whose public half the held certificates carry; only the dial is a double.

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

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

REG = "reg.example"
KEY = Ed25519PrivateKey.generate()
OTHER_KEY = Ed25519PrivateKey.generate()
A, B = "a" * 64, "b" * 64
ACTION = "payments.settle"


def _list(withdrawn, *, key=KEY, issuer=REG, kind=None):
    from agentvault_registry.services import federation_licence as fl
    from agentvault_registry.services import regulatory_certificates as rc
    doc = {"kind": kind or rc.LIST_KIND, "issuer": issuer, "iat": 1795000000,
           "withdrawn": [{"hash": h, "subject": "eu.example", "at": "2026-11-28T10:00:00+00:00"} for h in withdrawn]}
    return fl.sign_jws(doc, key, kid=fl.jwk_thumbprint(fl.public_jwk_of(key)), typ=rc.LIST_TYP)


class _Emitter:
    def __init__(self):
        self.received = []

    async def emit(self, **kw):
        self.received.append(kw)


@pytest.fixture
async def w(monkeypatch):
    from agentvault_registry import event_emitter
    from agentvault_registry.models import (Base, Developer, HeldCertificate, PeerRegistry, REGISTRY_STATE_SINGLETON_ID,
                                            RegistryOperatingState)
    from agentvault_registry.services import federation_licence as fl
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
                                     compliance_check_modes={"regulator_withdrawals": "dry_run"}))
        owner = Developer(name="admin", email="admin@frame.example", hashed_password="x", is_verified=True)
        s.add(owner)
        await s.flush()
        s.add(PeerRegistry(owner_developer_id=owner.id, name="Sandbox Regulator", base_url="https://reg.test:8443", status="ACTIVE",
                           peer_type="frame", admin_contact_email="admin@reg.example", discovery_auth_info={}, trust_domain=REG,
                           licence_state="licensed"))
        for h in (A, B):
            s.add(HeldCertificate(hash=h, issuer_trust_domain=REG, issuer_name="Sandbox Regulator", jws="x." + h,
                                  issuer_key=fl.public_jwk_of(KEY), expires_at=now + dt.timedelta(days=90),
                                  payload={"domain": "payments", "jurisdiction": "DE", "permitted_actions": [ACTION],
                                           "subject": {"trust_domain": fl.local_trust_domain(), "name": "Certified Frame"}}))   # V0679 79-OPC
        await s.commit()
    monkeypatch.setenv("REGISTRY_NAME", "Certified Frame")
    em = _Emitter()
    monkeypatch.setattr(event_emitter, "get_event_emitter", lambda: em)
    monkeypatch.setenv("REGULATORY_CERTIFICATES_MODE", "enforce")
    pulls = []
    answer = {"v": (200, {"list": _list([])})}

    async def _fetch(db, peer_name):
        pulls.append(peer_name)
        return answer["v"]
    monkeypatch.setattr(rc, "fetch_withdrawal_list", _fetch)
    yield SimpleNamespace(mk=mk, em=em, pulls=pulls, answer=answer, rc=rc, now=now)
    await engine.dispose()


async def _mode(w, master="dry_run", check="dry_run"):
    async with w.mk() as s:
        await s.execute(text("UPDATE registry_operating_state SET compliance_enforcement_mode = :m, compliance_check_modes = "
                             "CAST(:c AS JSONB)"), {"m": master, "c": '{"regulator_withdrawals": "%s"}' % check})
        await s.commit()


async def _cycle(w, *, due=True, when=None):
    from agentvault_registry.services import compliance_checks as cc
    async with w.mk() as s:
        master = (await s.execute(text("SELECT compliance_enforcement_mode FROM registry_operating_state"))).scalar_one()
        if due:
            await s.execute(text("UPDATE registry_operating_state SET compliance_check_last_cycles = '{}'::jsonb"))
            await s.commit()
        return (await cc.run_checks(s, master, now=when or cc._now())).get("regulator_withdrawals")


async def _readings(w):
    async with w.mk() as s:
        rows = (await s.execute(text("SELECT * FROM compliance_check_readings WHERE check_name = 'regulator_withdrawals'"))).mappings().all()
    return {r["subject_id"]: dict(r) for r in rows}


async def _held(w, h):
    async with w.mk() as s:
        return (await s.execute(text("SELECT withdrawn_at, withdrawn_reason FROM held_certificates WHERE hash = :h"), {"h": h})).one()


async def _cover(w):
    from agentvault_registry.services import regulatory_auth as ra
    async with w.mk() as s:
        c, _mode_ = await ra.certificate_cover(s, ACTION, {"authority_frame": REG})
    return c.hash if c is not None else None


# ── one test per state, against its own source ───────────────────────────────────────────────────────────────────────────────


async def test_ok_a_live_certificate_its_verified_list_does_not_name_and_the_list_is_pulled_once_per_regulator(w):
    out = await _cycle(w)
    r = await _readings(w)
    assert {h: r[h]["state"] for h in (A, B)} == {A: "ok", B: "ok"}, {h: r[h]["could_not_read"] for h in (A, B)}
    assert r[A]["saw"]["regulator_row"] == "Sandbox Regulator" and r[A]["saw"]["withdrawn_on_list"] == 0 and r[A]["saw"]["list_iat"]
    assert w.pulls == ["Sandbox Regulator"], "two certificates of one regulator: its list pulled once in the cycle"
    assert out["counts"]["ok"] == 2


async def test_drift_in_dry_run_is_a_reading_and_no_more_the_certificate_still_covers(w):
    w.answer["v"] = (200, {"list": _list([A])})
    out = await _cycle(w)
    r = await _readings(w)
    assert r[A]["state"] == "drift" and r[A]["saw"]["withdrawn_at_regulator"] == "2026-11-28T10:00:00+00:00"
    assert r[A]["saw"]["act"] == "enforcing marks it withdrawn here" and r[B]["state"] == "ok"
    assert out["counts"]["would_act"] == 1 and out["counts"]["acted"] == 0
    assert tuple(await _held(w, A)) == (None, None), "dry_run writes no record but the reading"
    assert await _cover(w) == A, "while it is not marked it still covers the act (the gap this check closes)"
    assert [e["event_type"] for e in w.em.received].count("ComplianceCheckDrift") == 1


async def test_enforcing_marks_it_withdrawn_as_a_push_does_and_it_stops_covering_the_act_then_leaves_the_check(w):
    await _mode(w, "enforcing", "enforcing")
    w.answer["v"] = (200, {"list": _list([A, B])})
    assert await _cover(w) in (A, B)
    out = await _cycle(w)
    assert out["counts"]["acted"] == 2
    for h in (A, B):
        at, reason = await _held(w, h)
        assert at is not None and reason == "on the regulator's withdrawal list, read by the compliance poll"
    assert await _cover(w) is None, "a withdrawn certificate covers no act"
    await _cycle(w)
    r = await _readings(w)
    assert r[A]["state"] == "not_applicable" and r[A]["previous_state"] == "drift" and r[A]["saw"]["withdrawn_here_at"]
    assert "ComplianceCheckCleared" in [e["event_type"] for e in w.em.received]
    w.pulls.clear()
    await _cycle(w)
    assert w.pulls == [], "a certificate that left the check is not read again: nothing to pull"


async def test_a_switch_from_dry_run_to_enforcing_marks_a_drift_already_recorded(w):
    w.answer["v"] = (200, {"list": _list([A])})
    await _cycle(w)
    await _mode(w, "enforcing", "enforcing")
    out = await _cycle(w)
    assert out["counts"]["acted"] == 1 and (await _held(w, A))[0] is not None


async def test_unreadable_a_list_that_does_not_verify_is_refused_and_never_read_as_nothing_withdrawn_even_in_enforcing(w):
    await _mode(w, "enforcing", "enforcing")
    for bad, how in (
        (_list([A], key=OTHER_KEY), "refused: the list does not verify with the key this regulator's certificates carry"),
        (_list([A], issuer="other.example"), "refused: not this regulator's withdrawal list"),
        ("not-a-jws", "refused: not a withdrawal list"),
    ):
        w.answer["v"] = (200, {"list": bad})
        out = await _cycle(w)
        r = await _readings(w)
        assert r[A]["state"] == "unreadable" and r[A]["could_not_read"] == f"the regulator's withdrawal list (Sandbox Regulator): {how}"
        assert out["counts"]["acted"] == 0 and (await _held(w, A))[0] is None, "an unreadable list never acts"


async def test_unreadable_a_list_that_did_not_answer_and_a_regulator_that_is_no_peer(w):
    cases = (((409, {"code": "no_role"}), "answered HTTP 409 (no_role)"), ((0, {"code": "unreachable"}), "did not answer over the federation lane"),
             ((200, {"detail": "x"}), "answered HTTP 200 with no list"))
    for answer, how in cases:
        w.answer["v"] = answer
        await _cycle(w)
        assert (await _readings(w))[A]["could_not_read"] == f"the regulator's withdrawal list (Sandbox Regulator): {how}"
    async with w.mk() as s:
        await s.execute(text("UPDATE peer_registries SET status = 'INACTIVE'"))
        await s.commit()
    await _cycle(w)
    r = (await _readings(w))[A]
    assert r["state"] == "unreadable" and r["could_not_read"] == f"the regulator's peer row: no ACTIVE frame row of this registry is {REG}"


async def test_not_applicable_withdrawn_here_already_or_expired(w):
    async with w.mk() as s:
        await s.execute(text("UPDATE held_certificates SET withdrawn_at = now(), withdrawn_reason = 'on the regulator''s withdrawal list' "
                             "WHERE hash = :h"), {"h": A})
        await s.commit()
    await _cycle(w)
    assert A not in await _readings(w), "a certificate withdrawn here before any reading is not read at all"
    w.answer["v"] = (200, {"list": _list([B])})
    await _cycle(w)
    async with w.mk() as s:
        await s.execute(text("UPDATE held_certificates SET expires_at = now() - interval '1 minute' WHERE hash = :h"), {"h": B})
        await s.commit()
    await _cycle(w)
    r = (await _readings(w))[B]
    assert r["state"] == "not_applicable" and r["saw"]["why"] == "expired" and r["previous_state"] == "drift"


# ── cadence, the control, where it runs ──────────────────────────────────────────────────────────────────────────────────────


async def test_every_thirty_minutes(w):
    from agentvault_registry.services import compliance_checks as cc
    from agentvault_registry.services.compliance_check_regulator_withdrawals import RegulatorWithdrawalsCheck
    assert cc.interval_of(RegulatorWithdrawalsCheck()) == 1800
    t0 = dt.datetime(2026, 11, 28, 12, 0, tzinfo=dt.timezone.utc)
    await _cycle(w, when=t0)
    assert len(w.pulls) == 1
    assert await _cycle(w, due=False, when=t0 + dt.timedelta(minutes=20)) is None and len(w.pulls) == 1, "not due: nothing read"
    await _cycle(w, due=False, when=t0 + dt.timedelta(minutes=31))
    assert len(w.pulls) == 2


async def test_mode_off_reads_nothing_and_it_does_not_run_where_certificates_are_off(w, monkeypatch):
    await _mode(w, "enforcing", "off")
    w.answer["v"] = (200, {"list": _list([A])})
    out = await _cycle(w)
    assert out["skipped"] == "its mode is off" and w.pulls == [] and await _readings(w) == {}
    await _mode(w, "enforcing", "enforcing")
    monkeypatch.setenv("REGULATORY_CERTIFICATES_MODE", "off")
    out = await _cycle(w)
    assert out["skipped"] == "REGULATORY_CERTIFICATES_MODE is off: this registry accepts no regulatory certificate"
    assert w.pulls == [] and (await _held(w, A))[0] is None


# ── the lane: the GET beside the push, and the push unchanged ────────────────────────────────────────────────────────────────


async def test_the_push_verifies_with_the_same_rule_as_before(w):
    from agentvault_registry.services import regulatory_certificates as rc
    async with w.mk() as s:
        for bad, code in ((_list([A], key=OTHER_KEY), "signature"), (_list([A], issuer="other.example"), "malformed"), ("x", "malformed")):
            with pytest.raises(rc.CertRefusal) as e:
                await rc.receive_withdrawals(s, f"spiffe://{REG}/service/registry", {"list": bad})
            assert (e.value.status, e.value.code) == (403, code)
        assert await rc.receive_withdrawals(s, f"spiffe://{REG}/service/registry", {"list": _list([A])}) == {"withdrawn": 1}
    assert tuple(await _held(w, A))[1] == "on the regulator's withdrawal list"


async def test_a_long_list_still_verifies_on_the_push_and_on_the_pull(w):
    """A list grows with every certificate a regulator withdrew: under the certificate's 16 KiB cap it stopped verifying at about a hundred
    withdrawals and every one of them stayed live. Lists take the list cap (federation_licence.LIST_PARSE_MAX)."""
    from agentvault_registry.services import regulatory_certificates as rc
    many = _list([f"{i:064x}" for i in range(200)] + [A])
    assert len(many) > 16384
    w.answer["v"] = (200, {"list": many})
    await _cycle(w)
    assert (await _readings(w))[A]["state"] == "drift"
    async with w.mk() as s:
        assert await rc.receive_withdrawals(s, f"spiffe://{REG}/service/registry", {"list": many}) == {"withdrawn": 1}


def test_the_list_is_served_over_the_federation_lane_beside_the_push():
    from agentvault_registry.core.federation_auth import require_peer_registry_identity
    from agentvault_registry.routers import regulatory_certificates as r
    from agentvault_registry.services import regulatory_certificates as rc
    routes = {(m, x.path): x for x in r.router.routes for m in getattr(x, "methods", ())}
    get = routes[("GET", rc.WITHDRAWALS_PATH)]
    assert ("POST", rc.WITHDRAWALS_PATH) in routes
    deps = [d.call for d in get.dependant.dependencies]
    assert require_peer_registry_identity in deps, "the pull rides the federation identity, as the push does"
