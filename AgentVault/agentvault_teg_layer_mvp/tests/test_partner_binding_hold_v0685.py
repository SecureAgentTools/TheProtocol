"""V0685 85-B3X: this TEG binds every forwarded certificate before a partner root's frame's bundle reaches its trust
bundle, and a missing view never refuses this frame's own services.

Before its registry imports the bundle of a frame of a partner root, the registry keeps a hold for that frame's trust
domain here (POST /api/v1/admin/licence/partner-hold; core/partner_hold). Then:
  - a trust domain held turns the binding on with no partner named or reported, so a certificate that a CA filed under
    the partner's trust domain signed for this frame's own trust domain is refused while that CA sits in the trust bundle;
  - a held trust domain is fenced like a partner root's frame;
  - once armed (the lifespan arms each worker before it serves), a worker binds before its first good read of the holds
    and whenever its last good read began more than stale_seconds() ago; a failed read keeps the last copy; a process
    that was never armed reads as before (the control);
  - a hold keeps the first time of each trust domain, two holds at once both stay, and a hold whose write keeps failing
    gives up;
  - the route keeps the holds, reads them again at once and answers how long every worker needs to honour them; the GET
    answers what this worker holds and whether it binds; the POST moves no unit (core/ledger_gate classifies it);
  - without the registry's view, a certificate of this frame's own trust domain counts under the CA of that trust domain
    that signed this TEG's own SVID, or under a CA a live view listed for it (kept with the copy); a certificate of any
    other trust domain does not count.
The stop list (core/partner_stop) keeps both stops when two first stops meet, and gives up when its write keeps failing.

The certificates and the environment are test_fx_partner_fence_v0685's. RED on f27432be1: there are no holds, the binding
is on only while a partner is named or reported, without the view every certificate is refused, and a stop whose write
keeps failing retries without end."""
from __future__ import annotations

import json
import os
import re
import sys

import pytest
from cryptography.hazmat.primitives import hashes
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from teg_core_service.core import internal_auth as ia                               # noqa: E402
from teg_core_service.core import licence_gate as lg                                # noqa: E402
from teg_core_service.core import partner_fence as pf                               # noqa: E402
from teg_core_service.core import partner_stop as ps                                # noqa: E402
from test_fx_partner_fence_v0685 import (  # noqa: E402,F401  (_env is the shared autouse fixture)
    CAS, OWN, OWN_REG, OWN_TEG, PARTNER, PEER, PEER_REG, VIEW, _ca, _env, _leaf, _payload, _pem, _request, _signed)

try:
    from teg_core_service.core import partner_hold as ph                            # noqa: E402
except ImportError:   # RED on the tip before this change: there is no such module
    ph = None

TREASURY = "/api/v1/admin/treasury/info"
OTHER = "pframe-two.example"
HOLD = "/api/v1/admin/licence/partner-hold"


def _fp(cert):
    return cert.fingerprint(hashes.SHA256()).hex()


def _m():
    assert ph is not None, "there is no core/partner_hold"
    return ph


def _bundle(env, *certs):
    """The trust bundle file as the cert writer leaves it (a newer mtime, so the TEG reads it again)."""
    path = env / "bundle.0.pem"
    path.write_bytes(b"".join(_pem(c) for c in certs))
    st = os.stat(path)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))


# the partner root's CA that names this frame's trust domain, imported with the partner's bundle (filed under PARTNER)
PUBLISHED = _ca(OWN, cn="a CA the partner's bundle carries for this frame's domain")


@pytest.fixture(autouse=True)
def _holds():
    saved = dict(ph._STATE) if ph else None
    if ph:
        ph._STATE.update(held={}, read_started=0.0, ever_read=False, last_error="", armed=False)
        ph._WARNED.clear()
    yield
    if ph:
        ph._STATE.clear()
        ph._STATE.update(saved)
        ph._WARNED.clear()


@pytest.fixture
def imported(_env, monkeypatch):
    """No partner is named or reported yet; the partner's bundle is in the trust bundle and SPIRE filed it under
    PARTNER, with a CA among it that names this frame's own trust domain."""
    monkeypatch.delenv("TEG_FX_PARTNERS")
    _bundle(_env, *(c for c, _ in CAS.values()), PUBLISHED[0])
    lg._STATE["bundle_view"] = {**VIEW, PARTNER: VIEW[PARTNER] | {_fp(PUBLISHED[0])}}
    assert pf.domains() == frozenset()
    return _env


@pytest.fixture
def hold_db():
    from teg_core_service.database.models import SystemConfig
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SystemConfig.__table__.create(engine)
    maker = sessionmaker(bind=engine, autoflush=False)
    yield maker
    engine.dispose()


def _keep(maker, value):
    from teg_core_service.database.models import SystemConfig
    with maker() as db:
        row = db.query(SystemConfig).filter(SystemConfig.key == _m().STORE_KEY).first()
        if row is None:
            db.add(SystemConfig(key=_m().STORE_KEY, value=value))
        else:
            row.value = value
        db.commit()


# ------------------------------------------------------------------------------------------------ the binding
def test_a_trust_domain_held_binds_a_partner_signed_certificate_for_this_frame(imported):
    m = _m()
    forged = _leaf([OWN_REG], PUBLISHED)
    # the control: with nothing held and no partner named, nothing binds (what the import used to meet)
    assert ia.extract_spiffe_from_request(_request(forged, "GET", TREASURY)) == OWN_REG
    m._STATE.update(held={PARTNER: 1000.0}, ever_read=True, read_started=9e12)
    assert pf.binding_on() is True
    why = f"the CA that signed this certificate names {OWN} but is not in the trust bundle SPIRE holds for {OWN}"
    assert pf.issuer_refusal(forged) == why
    req = _request(forged, "GET", TREASURY)
    assert ia.extract_spiffe_from_request(req) is None and getattr(req.state, "partner_refused", "") == why
    # this frame's own services and a same-root frame, under their own CAs, still count
    assert ia.extract_spiffe_from_request(_request(_signed(OWN_REG), "GET", TREASURY)) == OWN_REG
    assert ia.extract_spiffe_from_request(_request(_signed(PEER_REG), "GET", TREASURY)) == PEER_REG
    # and the held trust domain is fenced like a partner root's frame
    assert pf.is_partner_domain(PARTNER) and PARTNER in pf.domains()


def test_once_armed_a_worker_binds_before_its_first_read_and_when_its_copy_goes_stale(imported, hold_db):
    m = _m()
    forged = _leaf([OWN_REG], PUBLISHED)
    assert m.binding_held() is False and pf.issuer_refusal(forged) is None, "a process never armed bound"
    m.arm()
    assert m.stale() is True and pf.binding_on() is True, "an armed worker that never read the holds did not bind"
    assert pf.issuer_refusal(forged) is not None
    assert pf.issuer_refusal(_signed(OWN_REG)) is None
    assert m.read_once(session_factory=hold_db, now=lambda: 1000.0) is True
    assert m.held_domains() == frozenset()
    assert m.binding_held(now=lambda: 1000.0 + m.stale_seconds()) is False
    assert m.binding_held(now=lambda: 1000.1 + m.stale_seconds()) is True, "a stale copy did not bind"

    def broken():
        raise RuntimeError("database away")
    _keep(hold_db, json.dumps({PARTNER: 900.0}))
    assert m.read_once(session_factory=hold_db, now=lambda: 1001.0) is True and m.held_domains() == {PARTNER}
    assert m.read_once(session_factory=broken, now=lambda: 1002.0) is False
    assert m.held_domains() == {PARTNER} and m._STATE["read_started"] == 1001.0, "a failed read changed the copy"
    assert "database away" in m.status(now=lambda: 1002.0)["last_error"]


def test_the_read_period_is_bounded_and_the_stale_time_is_two_periods_and_a_second(monkeypatch):
    m = _m()
    assert (m.read_seconds(), m.stale_seconds()) == (2.0, 5.0)
    for value, want in (("0.1", 1.0), ("100", 30.0), ("soon", 2.0), ("7", 7.0)):
        monkeypatch.setenv("TEG_PARTNER_HOLD_READ_SECONDS", value)
        assert m.read_seconds() == want, value
    assert m.stale_seconds() == 15.0


@pytest.mark.parametrize("value", ["[1, 2]", '"a string"', "not json"])
def test_a_hold_list_that_cannot_be_read_fails_the_read_and_keeps_the_copy(hold_db, value):
    m = _m()
    _keep(hold_db, json.dumps({"PARTNER-X.example": 5, "q.example": "when"}))
    assert m.read_once(session_factory=hold_db, now=lambda: 10.0) is True
    assert m._STATE["held"] == {PARTNER: 5.0, "q.example": 0.0}, "an entry whose time cannot be read was dropped"
    _keep(hold_db, value)
    assert m.read_once(session_factory=hold_db, now=lambda: 11.0) is False
    assert m._STATE["held"] == {PARTNER: 5.0, "q.example": 0.0} and m._STATE["read_started"] == 10.0


# ------------------------------------------------------------------------------------------------ the holds
def test_a_hold_keeps_the_first_time_and_names_only_trust_domains(hold_db):
    m = _m()
    db = hold_db()
    assert m.hold(db, [PARTNER.upper()], now=lambda: 1000.0) == {PARTNER: 1000.0}
    assert m.hold(db, [f"spiffe://{PARTNER}/", OTHER], now=lambda: 2000.0) == {PARTNER: 1000.0, OTHER: 2000.0}
    assert m.valid_domains([PARTNER, f"spiffe://{OTHER}/"]) is None
    assert m.valid_domains([]) and m.valid_domains([f"p{i}.example" for i in range(m.MAX_DOMAINS + 1)])
    for bad in ("not a domain!", "a..b.example", "-x.example", "partner-x.example/path"):
        assert m.valid_domains([bad]), bad


def test_two_first_holds_at_once_both_stay_and_a_write_that_keeps_failing_gives_up(hold_db):
    from teg_core_service.database.models import SystemConfig
    m = _m()
    db, other = hold_db(), hold_db()
    real = db.commit
    commits = []

    def commit():
        commits.append(1)
        if len(commits) == 1:   # another worker kept its first hold between this one's read and its write
            other.add(SystemConfig(key=m.STORE_KEY, value=json.dumps({OTHER: 500.0})))
            other.commit()
        return real()
    db.commit = commit
    assert m.hold(db, [PARTNER], now=lambda: 1000.0) == {PARTNER: 1000.0, OTHER: 500.0}
    assert len(commits) == 2

    stuck = hold_db()
    tries = []

    def fail():
        tries.append(1)
        raise IntegrityError("INSERT", {}, Exception("duplicate key"))
    stuck.commit = fail
    with pytest.raises(IntegrityError):
        m.hold(stuck, [PEER], now=lambda: 1.0)
    assert len(tries) == 4, f"a write that keeps failing was tried {len(tries)} times"


def test_ready_in_is_the_whole_wait_for_a_trust_domain_held_just_now_and_none_for_an_old_one():
    m = _m()
    wait = m.stale_seconds() + 0.5
    assert m.ready_in({PARTNER: 1000.0}, [PARTNER], committed_at=1000.2) == wait
    assert m.ready_in({PARTNER: 1000.0}, [PARTNER], committed_at=1000.0 + m.stale_seconds() + 29) == wait
    assert m.ready_in({PARTNER: 1000.0}, [PARTNER], committed_at=1000.0 + m.stale_seconds() + 31) == 0.0
    assert m.ready_in({PARTNER: 1.0, OTHER: 1000.0}, [PARTNER, OTHER], committed_at=1000.5) == wait
    assert m.ready_in({}, [PARTNER], committed_at=5.0) == wait, "a trust domain the map does not hold got no wait"


# ------------------------------------------------------------------------------------------------ the route
@pytest.fixture
def route(monkeypatch, hold_db):
    from teg_core_service.api.v1 import endpoints_licence as el
    from teg_core_service.core.security import verify_admin_token
    from teg_core_service.database.db_session import get_db
    monkeypatch.setattr(_m(), "_session_factory", lambda: hold_db)
    db = hold_db()
    app = FastAPI()
    app.include_router(el.router, prefix="/api/v1/admin")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[verify_admin_token] = lambda: True
    return TestClient(app, raise_server_exceptions=False)


def test_the_route_keeps_the_holds_reads_them_again_and_answers_the_wait(route, monkeypatch):
    m = _m()
    monkeypatch.delenv("TEG_FX_PARTNERS")
    r = route.post(HOLD, json={"trust_domains": [PARTNER.upper()]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body["held"]) == {PARTNER} and body["ready_in"] == m.stale_seconds() + 0.5, body
    assert body["binding_on"] is True and body["stale_seconds"] == m.stale_seconds()
    assert m.held_domains() == {PARTNER}, "the route did not read the holds again"
    r = route.get(HOLD)
    assert r.status_code == 200, r.text
    assert set(r.json()["held"]) == {PARTNER} and r.json()["binding_on"] is True and r.json()["stale"] is False


@pytest.mark.parametrize("payload", [{"trust_domains": []}, {"trust_domains": ["not a domain!"]},
                                     {"trust_domains": [f"p{i}.example" for i in range(65)]}, {}])
def test_the_route_refuses_anything_but_trust_domains(route, payload):
    r = route.post(HOLD, json=payload)
    assert r.status_code == 422, r.text
    assert _m().held_domains() == frozenset()


def test_the_hold_route_moves_no_unit_and_is_no_peer_route():
    from teg_core_service.core import ledger_gate
    assert ("POST", HOLD) in ledger_gate.NO_VALUE
    assert "partner-hold" not in ia._PEER_ADMIN_ROUTES_DEFAULT


def test_the_lifespan_arms_the_check_and_reads_the_holds_before_the_teg_serves():
    """The one place a worker is armed: before the lifespan's yield (a source check; the arming itself is tested above)."""
    import importlib.util
    src = open(importlib.util.find_spec("teg_core_service.main").origin, encoding="utf-8").read()
    body = src[src.index("async def lifespan("):]
    body = body[:body.index("\n    yield")]
    assert re.search(r"partner_hold\.arm\(\)", body), "the lifespan does not arm the hold check"
    assert re.search(r"partner_hold\.read_once", body) and re.search(r"partner_hold\.read_loop\(\)", body)


# ------------------------------------------------------------------------------------------------ without the view
def test_without_the_view_this_frames_own_certificates_count_under_the_ca_that_signed_its_own_svid(_env, monkeypatch):
    lg._STATE["bundle_view"] = None
    lg._STATE["own_cas"] = frozenset()
    _bundle(_env, *(c for c, _ in CAS.values()), PUBLISHED[0])
    (_env / "svid.0.pem").write_bytes(_pem(_signed(OWN_TEG)))
    assert ia.extract_spiffe_from_request(_request(_signed(OWN_REG), "GET", TREASURY)) == OWN_REG
    assert pf.issuer_refusal(_leaf([OWN_REG], PUBLISHED)) == (
        f"the CA that signed this certificate names {OWN} but is not in the trust bundle SPIRE holds for {OWN}")
    assert pf.issuer_refusal(_signed(PEER_REG)) == (
        f"this TEG holds no view of its trust bundles by trust domain from its registry, so no certificate of {PEER} "
        f"can be bound to its root")
    (_env / "svid.0.pem").unlink()
    assert pf.issuer_refusal(_signed(OWN_REG)) == (
        f"this TEG holds no view of its trust bundles by trust domain from its registry, and no CA of {OWN} that "
        f"signed its own SVID, so no certificate of {OWN} can be bound to its root")


def test_an_own_svid_signed_by_a_ca_of_another_trust_domain_lends_no_ca(_env, monkeypatch):
    lg._STATE["bundle_view"] = None
    lg._STATE["own_cas"] = frozenset()
    _bundle(_env, *(c for c, _ in CAS.values()), PUBLISHED[0])
    (_env / "svid.0.pem").write_bytes(_pem(_leaf([OWN_TEG], CAS[PEER])))     # signed by a same-root frame's CA
    assert pf.own_ca_fingerprints(pf._bundle_cas()) == frozenset()
    assert pf.issuer_refusal(_signed(OWN_REG)) == (
        f"this TEG holds no view of its trust bundles by trust domain from its registry, and no CA of {OWN} that "
        f"signed its own SVID, so no certificate of {OWN} can be bound to its root")
    # a TEG that names no trust domain of its own lends none, whichever CA signed its SVID
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", "")
    monkeypatch.setenv("TEG_OWN_SPIFFE_ID", "")
    (_env / "svid.0.pem").write_bytes(_pem(_signed(OWN_TEG)))
    st = os.stat(_env / "svid.0.pem")
    os.utime(_env / "svid.0.pem", ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    assert pf.own_ca_fingerprints(pf._bundle_cas()) == frozenset(), "a TEG with no trust domain lent one"


def test_a_live_view_leaves_this_frames_own_cas_behind_and_the_kept_copy_carries_them(_env, monkeypatch, hold_db):
    lg._STATE["bundle_view"] = None
    lg._STATE["own_cas"] = frozenset()
    own_fp = _fp(CAS[OWN][0])
    assert lg.apply_payload({**_payload(), "bundle_domains": {OWN: [own_fp], PEER: sorted(VIEW[PEER])}}, now=1.0)
    assert lg.own_cas() == {own_fp}
    lg._STATE["bundle_view"] = None    # e.g. a worker whose next live answer is still to come
    assert ia.extract_spiffe_from_request(_request(_signed(OWN_REG), "GET", TREASURY)) == OWN_REG
    assert ia.extract_spiffe_from_request(_request(_signed(PEER_REG), "GET", TREASURY)) is None
    kept = lg._content()
    assert kept["own_cas"] == [own_fp] and "bundle_domains" not in kept
    # a TEG started again takes the CAs back from the copy it kept (and never a view)
    monkeypatch.setattr(lg, "_session_factory", lambda: hold_db)
    assert lg.save_copy({**kept, "bundle_domains": {OWN: ["f" * 64]}})
    lg._STATE.update(loaded_at=0.0, own_cas=frozenset(), bundle_view=None)
    assert lg.load_stored_verdicts(now=lambda: 5.0) is True
    assert lg.own_cas() == {own_fp} and lg.bundle_view() is None, "the kept copy did not bring the own CAs back"
    assert ia.extract_spiffe_from_request(_request(_signed(OWN_REG), "GET", TREASURY)) == OWN_REG
    # and a live view replaces them
    assert lg.apply_payload({**_payload(), "bundle_domains": {OWN: ["e" * 64]}}, now=6.0)
    assert lg.own_cas() == {"e" * 64}


# ------------------------------------------------------------------------------------------------ the stop's merge
@pytest.fixture
def stop_db(hold_db):
    return hold_db


def test_two_first_stops_at_once_both_stay_and_a_stop_whose_write_keeps_failing_gives_up(stop_db):
    from teg_core_service.database.models import SystemConfig
    db, other = stop_db(), stop_db()
    real = db.commit
    commits = []

    def commit():
        commits.append(1)
        if len(commits) == 1:   # another worker kept its first stop between this one's read and its write
            other.add(SystemConfig(key=ps.STORE_KEY, value=json.dumps({OTHER: 99999.0})))
            other.commit()
        return real()
    db.commit = commit
    kept = ps.stop(db, [PARTNER], 60, now=lambda: 1000.0)
    assert kept == {PARTNER: 1000.0 + ps.floor_seconds(), OTHER: 99999.0}, kept
    assert len(commits) == 2

    stuck = stop_db()
    tries = []

    def fail():
        tries.append(1)
        raise IntegrityError("INSERT", {}, Exception("duplicate key"))
    stuck.commit = fail
    with pytest.raises(IntegrityError):
        ps.stop(stuck, [PEER], 60, now=lambda: 1.0)
    assert len(tries) == 4, f"a stop whose write keeps failing was tried {len(tries)} times"
