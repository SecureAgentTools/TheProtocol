"""V0682 82-S1: the TEG's tokenomics lock and unlock take this frame's own identities only.

POST /api/v1/tokenomics/lock and /unlock move units between an agent's liquid and locked balance for the registry's
staking (and the slash path's force-unstake). They admitted any internal service identity of ANY trusted domain: a peer
frame's registry or TEG, or another operator of this domain, could lock or unlock any agent here (an early unstake
without the cooldown, or the release of a cross-frame transfer's escrow while it is in flight, since the locked balance
is shared). Their only callers are this TEG's own registry. They now follow the admin routes' relation rule
(core/internal_auth.caller_relation): only the relation "own" passes (the same trust domain and the same owner); while
this TEG's own identity is unreadable, the caller's trust domain must be SPIRE_TRUST_DOMAIN's. TEG_ADMIN_SCOPE_MODE
applies as on the admin routes: shadow logs and allows, off skips the rule.

Through FastAPI on the real tokenomics router; the certificates are real (minted here) and arrive the way this frame's
terminator forwards them; the database is a double that records any use, so a refusal is proven to come before any
read or write. RED on v0681/cut3 (3ccdaaf61): every peer and sibling below reaches the database, and shadow logs nothing
(5 failed); the controls (the own registry on a frame and on an operator, its own domain while this TEG's identity is
unreadable, an unvouched certificate) pass on both.
"""
from __future__ import annotations

import datetime
import logging
import urllib.parse

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi import FastAPI
from fastapi.testclient import TestClient

from teg_core_service.api.v1 import endpoints_tokenomics as ep
from teg_core_service.core import internal_auth as ia
from teg_core_service.database.db_session import get_db

MARKER = "X-TEG-Proxy-Auth"
SECRET = "test-only-marker-0123456789-abcdefghijkl"   # a made-up value of the right shape, never a real secret
A, B = "eu.test", "asia.test"
FRAME_TEG = f"spiffe://{A}/service/teg-layer"
FRAME_REG = f"spiffe://{A}/service/eu-registry"
OP_TEG = f"spiffe://{A}/operator/amsterdam/svid-writer"
OP_REG = f"spiffe://{A}/operator/amsterdam/registry"
SIBLING_OP_REG = f"spiffe://{A}/operator/lisbon/registry"
PEER_REG = f"spiffe://{B}/service/asia-registry"
PEER_TEG = f"spiffe://{B}/service/teg-layer"
AGENT = "did:theprotocol:eu.test:lock-owner"
ROUTES = ("/api/v1/tokenomics/lock", "/api/v1/tokenomics/unlock")


class TouchedDatabase(Exception):
    pass


class RecordingDB:
    """Any use of the session is a step towards moving units: record it and stop."""

    def __init__(self):
        self.used = []

    def rollback(self):
        """Releasing the session's locks reads and writes nothing (V0688 88-OS)."""

    def __getattr__(self, name):
        self.used.append(name)
        raise TouchedDatabase(name)


def _pem(uri: str) -> str:
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.datetime.now(datetime.timezone.utc)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "workload")])
    cert = (x509.CertificateBuilder()
            .subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.UniformResourceIdentifier(uri)]), critical=False)
            .sign(key, hashes.SHA256()))
    return cert.public_bytes(serialization.Encoding.PEM).decode()


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("TRUSTED_SPIFFE_DOMAINS", f"{A},{B}")
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", A)
    monkeypatch.setenv("TEG_PROXY_TRUST_SECRET", SECRET)
    monkeypatch.setenv("TEG_MTLS_REQUIRED", "true")
    for name in ("TEG_ADMIN_SCOPE_MODE", "TEG_OWN_SPIFFE_ID"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setitem(ia._OWN_ID, "value", None)
    monkeypatch.setitem(ia._OWN_ID, "read_at", 0.0)
    monkeypatch.setenv("SVID_CERT_DIR", "/nonexistent-v0682")   # no own SVID unless TEG_OWN_SPIFFE_ID names one


@pytest.fixture
def client():
    db = RecordingDB()

    def _db():
        yield db

    app = FastAPI()
    app.include_router(ep.router, prefix="/api/v1/tokenomics")
    app.dependency_overrides[get_db] = _db
    return TestClient(app, raise_server_exceptions=False), db


def _post(c, route, caller):
    headers = {"X-SSL-Client-Cert": urllib.parse.quote(_pem(caller)), "X-SSL-Client-Verify": "SUCCESS", MARKER: SECRET,
               "X-Service-Token": "unused-under-mtls", "X-Agent-DID": AGENT}
    return c.post(route, json={"agent_did": AGENT, "amount": "5"}, headers=headers)


def _refused(c, db, caller):
    for route in ROUTES:
        r = _post(c, route, caller)
        assert r.status_code == 403, (caller, route, r.status_code, r.text[:200])
    assert db.used == [], f"{caller} reached the database: {db.used}"


def _admitted(c, db, caller):
    """Past the identity check: the route reached the database (the double stops it there)."""
    for route in ROUTES:
        before = len(db.used)
        r = _post(c, route, caller)
        assert r.status_code != 403, (caller, route, r.text[:200])
        assert len(db.used) > before, f"{caller} on {route} never reached the database"


def test_on_a_frame_teg_a_peer_frames_registry_and_teg_are_refused(client, monkeypatch):
    monkeypatch.setenv("TEG_OWN_SPIFFE_ID", FRAME_TEG)
    c, db = client
    _refused(c, db, PEER_REG)
    _refused(c, db, PEER_TEG)


def test_on_a_frame_teg_an_operator_of_its_domain_is_refused(client, monkeypatch):
    monkeypatch.setenv("TEG_OWN_SPIFFE_ID", FRAME_TEG)
    c, db = client
    _refused(c, db, OP_REG)


def test_on_an_operator_teg_its_parent_frame_a_sibling_and_a_peer_are_refused(client, monkeypatch):
    monkeypatch.setenv("TEG_OWN_SPIFFE_ID", OP_TEG)
    c, db = client
    _refused(c, db, FRAME_REG)
    _refused(c, db, SIBLING_OP_REG)
    _refused(c, db, PEER_REG)


def test_while_this_tegs_identity_is_unreadable_a_peer_frame_is_still_refused(client):
    c, db = client
    assert ia.own_spiffe_id() is None
    _refused(c, db, PEER_REG)


def test_control_the_own_registry_passes_on_a_frame_and_on_an_operator(client, monkeypatch):
    c, db = client
    monkeypatch.setenv("TEG_OWN_SPIFFE_ID", FRAME_TEG)
    _admitted(c, db, FRAME_REG)
    monkeypatch.setenv("TEG_OWN_SPIFFE_ID", OP_TEG)
    _admitted(c, db, OP_REG)


def test_control_while_this_tegs_identity_is_unreadable_its_own_domain_passes(client):
    c, db = client
    _admitted(c, db, FRAME_REG)


def test_shadow_logs_a_peer_and_allows_it_and_off_skips_the_rule(client, monkeypatch, caplog):
    monkeypatch.setenv("TEG_OWN_SPIFFE_ID", FRAME_TEG)
    c, db = client
    monkeypatch.setenv("TEG_ADMIN_SCOPE_MODE", "shadow")
    with caplog.at_level(logging.WARNING):
        _admitted(c, db, PEER_REG)
    assert any("WOULD-DENY" in rec.getMessage() and PEER_REG in rec.getMessage() for rec in caplog.records)
    monkeypatch.setenv("TEG_ADMIN_SCOPE_MODE", "off")
    _admitted(c, db, PEER_REG)


def test_control_an_unvouched_certificate_is_no_identity(client, monkeypatch):
    monkeypatch.setenv("TEG_OWN_SPIFFE_ID", FRAME_TEG)
    c, db = client
    headers = {"X-SSL-Client-Cert": urllib.parse.quote(_pem(FRAME_REG)), "X-SSL-Client-Verify": "SUCCESS",
               "X-Service-Token": "unused", "X-Agent-DID": AGENT}            # no terminator marker
    for route in ROUTES:
        assert c.post(route, json={"agent_did": AGENT, "amount": "5"}, headers=headers).status_code == 403
    assert db.used == []
