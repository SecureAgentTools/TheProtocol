"""V0679 79-CDL: the compliance check `licence` on a REAL Postgres (services/compliance_check_licence; notify only, Q2).

As DESIGN_2026-11-28_COMPLIANCE_POLL.md section 6 asks of every check:
  - one test per state (ok, drift, soon, unreadable, not_applicable), each against the check's own named source: the peer rows' licence
    columns and their cached cards' certificate, this frame's `held` certificate, an operator's installed `held` and `held_operator`;
  - the act (one notice per transition, never an act on the peer) only in enforcing; dry_run records the reading and nothing else;
  - an unreadable source never acts;
  - a control: the check's mode off reads nothing.
The certificates are real ones (services/federation_licence.sign_jws over build_payload) stored by the licence cycle's own writer
(store_cert), so the check reads exactly what the cycle leaves.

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

# The clock the seeded rows are "checked at": set per test (`_clock`), never at import. Taken at import, it aged with the run: under xdist this
# file ran about 20 minutes after it was imported, every seeded row was past the five-minute stale floor, and 8 of 12 tests read unreadable
# (the V0679 trial cut's red, 22:08Z). Alone the file passed.
NOW: dt.datetime = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
KEY = Ed25519PrivateKey.generate()


@pytest.fixture(autouse=True)
def _clock():
    global NOW
    NOW = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    yield NOW


def _cert(td, *, days, type_="frame", name=None):
    from agentvault_registry.services import federation_licence as fl
    p = fl.build_payload(type_=type_, sub={"trust_domain": td, "name": name or td}, iss={"trust_domain": "genesis.example", "kid": "k1"},
                         plan="community", network="genesis.example", days=days, now=NOW - dt.timedelta(days=1))
    return fl.sign_jws(p, KEY, kid="k1")


class _Emitter:
    def __init__(self):
        self.received = []

    async def emit(self, **kw):
        self.received.append(kw)


@pytest.fixture
async def w(monkeypatch, _clock):
    from agentvault_registry import event_emitter
    from agentvault_registry.background_tasks import push_notify
    from agentvault_registry.models import Base, Developer, PeerRegistry, REGISTRY_STATE_SINGLETON_ID, RegistryOperatingState
    from agentvault_registry.services import compliance_check_licence as lc
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as s:
        s.add(RegistryOperatingState(id=REGISTRY_STATE_SINGLETON_ID, compliance_enforcement_mode="dry_run",
                                     compliance_check_modes={"licence": "dry_run"}))
        owner = Developer(name="admin", email="admin@frame.example", hashed_password="x", is_verified=True)
        s.add(owner)
        await s.flush()
        ids = {}
        for name, td, st in (("asia", "asia.example", "licensed"), ("op-lisbon", "eu.example", "same-domain"), ("legacy", None, None)):
            p = PeerRegistry(owner_developer_id=owner.id, name=name, base_url=f"https://{name}.test:8443", status="ACTIVE", peer_type="frame",
                             admin_contact_email=f"admin@{name}.example", discovery_auth_info={}, trust_domain=td, licence_state=st,
                             licence_reason=("a licence the genesis signed" if st == "licensed" else None),
                             licence_checked_at=(NOW if st else None),
                             cached_registry_card=({"federation": {"licence": {"certificate": _cert(td, days=365)}}} if st == "licensed" else None))
            s.add(p)
            await s.flush()
            ids[name] = p.id
        await s.commit()
    em = _Emitter()
    monkeypatch.setattr(event_emitter, "get_event_emitter", lambda: em)
    notices = []

    async def _audience(type_key, **kw):
        notices.append((type_key, kw))
        return 1
    monkeypatch.setattr(push_notify, "notify_audience", _audience)
    spawned = []
    monkeypatch.setattr(push_notify, "spawn_notice", spawned.append)   # awaited after each cycle (_cycle)
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "enforce")
    monkeypatch.delenv("OPERATOR_DID", raising=False)
    monkeypatch.setattr(lc, "cycle_seconds", lambda: 30)

    async def _no_summary():
        return {"available": False}
    from agentvault_registry.services import federation_licence as fl
    monkeypatch.setattr(fl, "read_summary", _no_summary)
    yield SimpleNamespace(mk=mk, em=em, notices=notices, ids=ids, lc=lc, fl=fl, spawned=spawned)
    await engine.dispose()


async def _held(w, td, *, days, state, role="held", checked=None, reason="the genesis's list names it", type_="frame"):
    checked = NOW if checked is None else checked          # the test's clock at the call, never the one bound when this was defined
    async with w.mk() as s:
        row = await w.fl.store_cert(s, w.fl.load_cert(_cert(td, days=days, type_=type_)), role=role)
        row.state, row.state_reason, row.checked_at = state, reason, checked
        await s.commit()


async def _peer(w, name, **cols):
    from agentvault_registry.models import PeerRegistry
    async with w.mk() as s:
        p = await s.get(PeerRegistry, w.ids[name])
        for k, v in cols.items():
            setattr(p, k, v)
        await s.commit()


async def _mode(w, master="dry_run", check="dry_run"):
    async with w.mk() as s:
        await s.execute(text("UPDATE registry_operating_state SET compliance_enforcement_mode = :m, compliance_check_modes = "
                             "CAST(:c AS JSONB)"), {"m": master, "c": '{"licence": "%s"}' % check})
        await s.commit()


async def _cycle(w, when=None):
    from agentvault_registry.services import compliance_checks as cc
    async with w.mk() as s:
        master = (await s.execute(text("SELECT compliance_enforcement_mode FROM registry_operating_state"))).scalar_one()
        await s.execute(text("UPDATE registry_operating_state SET compliance_check_last_cycles = '{}'::jsonb"))   # due every call
        await s.commit()
        out = (await cc.run_checks(s, master, now=when or cc._now())).get("licence")
    while w.spawned:
        await w.spawned.pop(0)
    return out


async def _readings(w):
    async with w.mk() as s:
        rows = (await s.execute(text("SELECT * FROM compliance_check_readings WHERE check_name = 'licence' "
                                     "ORDER BY subject_kind, subject_id"))).mappings().all()
    return {(r["subject_kind"], r["subject_id"]): dict(r) for r in rows}


def _peer_key(w, name):
    return ("peer", str(w.ids[name]))


# ── one test per state, each against its own source ──────────────────────────────────────────────────────────────────────────


async def test_ok_a_passing_peer_verdict_read_recently_and_this_frame_s_own_licence(w):
    await _held(w, "eu.example", days=365, state="genesis")
    out = await _cycle(w)
    r = await _readings(w)
    asia = r[_peer_key(w, "asia")]
    assert asia["state"] == "ok" and asia["saw"]["state"] == "licensed" and asia["saw"]["trust_domain"] == "asia.example"
    assert asia["saw"]["expires_at"] and asia["saw"]["reason"] == "a licence the genesis signed", "the cached card's exp, the verdict's reason"
    own = r[("held", "network")]
    assert own["state"] == "ok" and own["saw"]["state"] == "genesis" and own["saw"]["role"] == "held"
    assert own["saw"]["cycle_summary"] == "none in the last two hours", "the cycle summary is said, never made a cause"
    assert out["counts"]["ok"] == 2 and w.notices == []


async def test_not_applicable_this_frame_s_own_trust_domain_and_a_peer_with_none(w):
    await _held(w, "eu.example", days=365, state="genesis")
    await _cycle(w)
    r = await _readings(w)
    assert r[_peer_key(w, "op-lisbon")]["state"] == "not_applicable"
    assert r[_peer_key(w, "op-lisbon")]["saw"]["why"] == "this frame's own trust domain: not a crossing"
    assert r[_peer_key(w, "legacy")]["state"] == "not_applicable"
    assert "no trust domain" in r[_peer_key(w, "legacy")]["saw"]["why"]


async def test_drift_a_refused_peer_verdict_names_its_state_and_reason_and_keeps_what_it_read_before(w):
    await _held(w, "eu.example", days=365, state="genesis")
    await _cycle(w)
    await _peer(w, "asia", licence_state="revoked", licence_reason="the genesis's list revokes it")
    out = await _cycle(w)
    a = (await _readings(w))[_peer_key(w, "asia")]
    assert a["state"] == "drift" and a["saw"]["state"] == "revoked" and a["saw"]["reason"] == "the genesis's list revokes it"
    assert a["previous_state"] == "ok" and a["previous_saw"]["state"] == "licensed", "a drift keeps the reading before it"
    assert out["counts"]["would_act"] == 1 and w.notices == [], "dry_run: the reading and its event, no notice"
    assert [e["event_type"] for e in w.em.received].count("ComplianceCheckDrift") == 1


async def test_drift_this_frame_s_own_verdict_refused_and_a_frame_holding_none(w):
    out = await _cycle(w)
    own = (await _readings(w))[("held", "network")]
    assert own["state"] == "drift" and own["saw"] == {"state": "unlicensed", "reason": "holds no network licence", "role": "held"}
    await _held(w, "eu.example", days=365, state="expired", reason="the certificate expired")
    await _cycle(w)
    own = (await _readings(w))[("held", "network")]
    assert own["state"] == "drift" and own["saw"]["state"] == "expired", "a refused verdict (here expired) stays the row it is"
    assert out["counts"]["drift"] == 1


async def test_soon_a_passing_licence_inside_the_warning_window(w, monkeypatch):
    await _held(w, "eu.example", days=12, state="genesis")
    await _peer(w, "asia", cached_registry_card={"federation": {"licence": {"certificate": _cert("asia.example", days=20)}}})
    await _cycle(w)
    r = await _readings(w)
    assert r[("held", "network")]["state"] == "soon" and r[("held", "network")]["saw"]["warn_days"] == 30
    assert r[_peer_key(w, "asia")]["state"] == "soon", "the peer's exp comes from its cached card's certificate"
    monkeypatch.setenv("COMPLIANCE_LICENCE_WARN_DAYS", "7")
    await _cycle(w)
    r = await _readings(w)
    assert r[("held", "network")]["state"] == "ok" and r[_peer_key(w, "asia")]["state"] == "ok"


async def test_unreadable_a_stale_or_absent_clock_and_an_unverified_verdict_never_act_even_in_enforcing(w):
    await _mode(w, "enforcing", "enforcing")
    await _held(w, "eu.example", days=365, state="genesis", checked=NOW - dt.timedelta(minutes=6))
    await _peer(w, "asia", licence_state="unverified", licence_reason="the network root is not trusted here yet")
    out = await _cycle(w)
    r = await _readings(w)
    own = r[("held", "network")]
    assert own["state"] == "unreadable"
    assert own["could_not_read"] == f"the licence cycle: has not checked this frame's licence since {(NOW - dt.timedelta(minutes=6)).isoformat()}"
    asia = r[_peer_key(w, "asia")]
    assert asia["state"] == "unreadable"
    assert asia["could_not_read"] == "the licence verdict: unverified (the network root is not trusted here yet)", "its reason, verbatim"
    await _peer(w, "asia", licence_checked_at=None, licence_state="licensed")
    await _cycle(w)
    assert (await _readings(w))[_peer_key(w, "asia")]["could_not_read"] == "the licence cycle: has not reached asia"
    assert out["counts"]["acted"] == 0 and w.notices == [], "an unreadable source never acts"


async def test_a_renewal_with_a_passing_verdict_is_said_once_and_is_not_drift(w):
    await _held(w, "eu.example", days=365, state="genesis")
    await _cycle(w)
    await _peer(w, "asia", licence_hash="f" * 64)
    async with w.mk() as s:   # the cycle wrote the old hash first; now a renewal
        await s.execute(text("UPDATE compliance_check_readings SET saw = jsonb_set(saw, '{hash}', to_jsonb(CAST(:h AS TEXT))) "
                             "WHERE check_name = 'licence' AND subject_id = :id"), {"h": "0" * 16, "id": str(w.ids["asia"])})
        await s.commit()
    await _cycle(w)
    a = (await _readings(w))[_peer_key(w, "asia")]
    assert a["state"] == "ok" and a["saw"]["hash"] == "f" * 16 and a["saw"]["renewed_from"] == "0" * 16
    await _cycle(w)
    a = (await _readings(w))[_peer_key(w, "asia")]
    assert "renewed_from" not in a["saw"], "said once"


# ── the act: notify only, one notice per transition, only in enforcing ───────────────────────────────────────────────────────────


async def test_enforcing_one_notice_on_the_change_to_drift_none_while_it_stays_and_one_when_it_passes_again(w):
    await _mode(w, "enforcing", "enforcing")
    await _held(w, "eu.example", days=365, state="genesis")
    await _cycle(w)
    assert w.notices == []
    await _peer(w, "asia", licence_state="suspended", licence_reason="the genesis suspended it")
    out = await _cycle(w)
    assert out["counts"]["acted"] == 1
    ((key, kw),) = w.notices
    assert key == "compliance.licence_changed" and "asia" in kw["title"] and "suspended" in kw["message"]
    assert "the genesis suspended it" in kw["message"] and "nothing else was done" in kw["message"]
    await _cycle(w)
    assert len(w.notices) == 1, "the same drift again: no second notice"
    await _peer(w, "asia", licence_state="licensed", licence_reason="a licence the genesis signed")
    out = await _cycle(w)
    assert len(w.notices) == 2 and "passes again" in w.notices[1][1]["title"] and out["counts"]["acted"] == 1
    assert "ComplianceCheckCleared" in [e["event_type"] for e in w.em.received]
    async with w.mk() as s:   # never an act on the peer: its row is what the licence cycle wrote, untouched
        st = (await s.execute(text("SELECT status, licence_state FROM peer_registries WHERE id = :i"), {"i": w.ids["asia"]})).one()
    assert tuple(st) == ("ACTIVE", "licensed")


async def test_dry_run_never_notifies_a_drift_nor_its_clearing(w):
    # the readings are asserted at every step: a run in which every reading is unreadable (a stale clock) notifies nothing either, so
    # "no notice" alone proves nothing about dry_run
    await _held(w, "eu.example", days=365, state="genesis")
    out = await _cycle(w)
    assert (await _readings(w))[_peer_key(w, "asia")]["state"] == "ok" and out["counts"]["ok"] == 2
    await _peer(w, "asia", licence_state="invalid", licence_reason="the card's signed hash does not match the certificate it carries")
    out = await _cycle(w)
    a = (await _readings(w))[_peer_key(w, "asia")]
    assert a["state"] == "drift" and a["saw"]["state"] == "invalid" and out["counts"]["would_act"] == 1
    await _peer(w, "asia", licence_state="licensed")
    out = await _cycle(w)
    a = (await _readings(w))[_peer_key(w, "asia")]
    assert a["state"] == "ok" and a["previous_state"] == "drift"
    assert w.notices == [] and out["counts"]["acted"] == 0
    assert all(r["state"] != "unreadable" for r in (await _readings(w)).values()), "every source was read"


# ── the control and where it runs ────────────────────────────────────────────────────────────────────────────────────────────────


async def test_mode_off_reads_nothing(w):
    await _mode(w, "enforcing", "off")
    await _peer(w, "asia", licence_state="revoked")
    out = await _cycle(w)
    assert out == {"mode": "off", "skipped": "its mode is off", "at": out["at"]}
    assert await _readings(w) == {} and w.notices == []


async def test_a_frame_with_federation_licence_mode_off_does_not_run_it(w, monkeypatch):
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "off")
    out = await _cycle(w)
    assert out["skipped"] == "FEDERATION_LICENCE_MODE is off: the licence cycle writes no verdict here"
    assert await _readings(w) == {}


async def test_an_operator_reads_only_its_installed_licences_on_their_clock(w, monkeypatch):
    monkeypatch.setenv("OPERATOR_DID", "did:theprotocol:op-lisbon")
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "off")   # an operator follows its frame with no env of its own
    out = await _cycle(w)
    r = await _readings(w)
    assert set(r) == {("held", "network"), ("held", "operator")}, "an operator holds no peer verdicts: no peer is read"
    assert r[("held", "operator")]["could_not_read"] == "the licence cycle's install: has installed no held_operator certificate here"
    assert out["counts"]["unreadable"] == 2
    await _held(w, "eu.example", days=365, state="licensed", reason="the frame's verdict: a licence the genesis signed")
    await _held(w, "eu.example", days=365, state="revoked", role="held_operator", type_="operator", reason="the frame's list revokes it")
    await _cycle(w)
    r = await _readings(w)
    assert r[("held", "network")]["state"] == "ok"
    assert r[("held", "operator")]["state"] == "drift" and r[("held", "operator")]["saw"]["reason"] == "the frame's list revokes it"
    async with w.mk() as s:
        await s.execute(text("UPDATE federation_licence_certs SET checked_at = :t WHERE role = 'held'"), {"t": NOW - dt.timedelta(minutes=6)})
        await s.commit()
    await _cycle(w)
    net = (await _readings(w))[("held", "network")]
    assert net["state"] == "unreadable" and net["could_not_read"].startswith("the licence cycle's install: has not installed a licence since ")
