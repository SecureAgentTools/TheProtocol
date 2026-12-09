"""V0682 82-S3 (F6): the ledger's forensic search, trace and scan answer only this frame's own services; export stays open.

The forensic routes (src/routers/forensics.py) took the events router's authentication as it was, so every caller it
admits was answered: a peer frame's registry or TEG through the terminator, an operator of this frame, a registered
federation operator, a licence. Export (/api/v1/events/export) already gives a peer what replication needs; search,
trace and scan gave query power over this whole ledger that nobody decided to give. They answer only this frame's own
services now (es_auth.is_origin: the internal key, or an origin certificate of this frame's own trust domain through
its terminator), and refuse the others with a 403 that points at export.

Through FastAPI on the real events and forensics routers (only the database replaced), callers presented as this
frame's terminator presents them. RED on the V0681 stack cut (cf9482e9): every refusal (the forensic routes answered
200 to an operator, a peer frame's service, a registered federation operator and a licence). Controls: the internal
key and an origin certificate are answered on all three routes; export still answers a peer frame's service and an
operator; a certificate the terminator did not vouch for is still refused at authentication.
Run: python -m pytest tests/test_forensics_own_frame_only_v0682.py -q   (needs pytest, httpx and cryptography)
"""
import datetime
import hashlib
import os
import re
import sys
from pathlib import Path
from urllib.parse import quote

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://ci:ci@127.0.0.1:1/ci")

import pytest  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from src import internal_key  # noqa: E402
from src.database.connection import get_db  # noqa: E402
from src.models.federation_operator import FederationOperator  # noqa: E402
from src.routers import events, forensics  # noqa: E402

MARKER = "forensics-test-proxy-marker-not-a-secret-00000"   # test fixture, longer than the 32 characters a marker needs
KEY = "forensics-test-internal-key-not-a-secret"
EU, ASIA = "eu.theprotocol.cloud", "asia.theprotocol.cloud"
ORIGIN = f"spiffe://{EU}/service/eu-registry"                     # this frame's own registry
ASIA_REGISTRY = f"spiffe://{ASIA}/service/asia-registry"           # a peer frame's service
AMS_WRITER = f"spiffe://{EU}/operator/amsterdam/svid-writer"       # an operator of this frame
ASIA_INDEXER = f"spiffe://{ASIA}/service/asia-indexer"            # a registered federation operator
AMS_LIC, ASIA_FRAME_ROW, INDEXER_ROW, PORTO_LIC = "ams-lic-0001", "asia-frame-0001", "indexer-row-0001", "porto-lic-0001"
PORTO_KEY = "forensics-test-porto-licence-key-not-a-secret"
ROUTES = ["/api/v1/forensics/search", "/api/v1/forensics/trace/tx-0001", "/api/v1/forensics/scan"]
EXPORT = "/api/v1/events/export?since_seq=0&limit=5"

_CERTS = {}


def _escaped_cert(spiffe_id: str) -> str:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "forensics-test")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=1)).not_valid_after(now + datetime.timedelta(hours=1))
        .add_extension(x509.SubjectAlternativeName([x509.UniformResourceIdentifier(spiffe_id)]), critical=False)
        .sign(key, hashes.SHA256())
    )
    return quote(cert.public_bytes(serialization.Encoding.PEM).decode())


def through_terminator(spiffe_id: str, marker: str = MARKER) -> dict:
    """What this frame's TLS terminator forwards for a client certificate it verified."""
    if spiffe_id not in _CERTS:
        _CERTS[spiffe_id] = _escaped_cert(spiffe_id)
    return {"X-SSL-Client-Verify": "SUCCESS", "X-SSL-Client-Cert": _CERTS[spiffe_id], "X-ES-Proxy-Auth": marker}


def _row(id_, name, spiffe_id, hash_=None):
    return FederationOperator(id=id_, operator_name=name, license_key_hash=hash_ or hashlib.sha256(id_.encode()).hexdigest(),
                              spiffe_id=spiffe_id, status="active", max_events_per_minute=1000, bayesian_discount=1.0)


class _Result:
    def __init__(self, one=None, tuples=()):
        self._one, self._tuples = one, list(tuples)

    def scalar_one_or_none(self):
        return self._one

    def scalar_one(self):
        return 0

    def fetchall(self):
        return list(self._tuples)

    def scalars(self):
        return self

    def all(self):
        return []


class Store:
    """federation_operators as objects (the operator-standing read, the lookups by SPIFFE id and licence hash); every
    other statement, the ledger's included, finds nothing."""

    def __init__(self, rows):
        self.rows = rows
        self.ledger_reads = 0

    async def execute(self, stmt, params=None):
        try:
            sql = str(stmt.compile(compile_kwargs={"literal_binds": True}))
        except Exception:  # noqa: BLE001  a statement literal binds cannot render is read as written
            sql = str(stmt)
        sql = " ".join(sql.split())
        if "FROM events" in sql:
            self.ledger_reads += 1
        if sql.startswith("SELECT federation_operators.spiffe_id, federation_operators.operator_name, "
                          "federation_operators.status, federation_operators.max_events_per_minute"):
            return _Result(tuples=[(r.spiffe_id, r.operator_name, r.status, r.max_events_per_minute) for r in self.rows])
        m = re.search(r"WHERE federation_operators\.(spiffe_id|id|license_key_hash) = '([^']*)'", sql)
        if not m:
            return _Result()
        col, val = m.groups()
        return _Result(one=next((r for r in self.rows if getattr(r, col) == val), None))

    def add(self, obj):
        self.rows.append(obj)

    async def commit(self):
        pass


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setattr(internal_key, "_CURRENT", KEY)
    monkeypatch.setattr(internal_key, "_PREVIOUS", "")
    monkeypatch.setattr(events, "MTLS_REQUIRED", True)
    monkeypatch.setattr(events, "PROXY_TRUST_SECRET", MARKER)
    monkeypatch.setenv("TRUSTED_SPIFFE_DOMAINS", f"{EU},{ASIA}")
    monkeypatch.setenv("KNOWN_INTERNAL_SERVICES", "eu-registry,asia-registry")
    monkeypatch.setenv("ES_OWN_TRUST_DOMAIN", EU)
    events._OPERATOR_STANDING.clear()   # the verdict cache is per process
    db = Store([
        _row(AMS_LIC, "amsterdam", AMS_WRITER),
        _row(ASIA_FRAME_ROW, "ASIA", f"spiffe://{ASIA}"),
        _row(INDEXER_ROW, "asia-indexer", ASIA_INDEXER),
        _row(PORTO_LIC, "porto", None, hash_=hashlib.sha256(PORTO_KEY.encode()).hexdigest()),
    ])
    app = FastAPI()
    app.include_router(events.router)
    app.include_router(forensics.router)

    async def _db():
        yield db

    app.dependency_overrides[get_db] = _db
    with TestClient(app) as client:
        yield client, db


def _refused_as_not_own(r) -> None:
    assert r.status_code == 403, (r.status_code, r.text)
    assert r.json()["detail"] == forensics.OWN_FRAME_ONLY, r.text


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("caller", [AMS_WRITER, ASIA_REGISTRY, ASIA_INDEXER],
                         ids=["an operator of this frame", "a peer frame's service", "a registered federation operator"])
def test_red_a_caller_that_is_not_this_frames_own_service_is_refused(store, route, caller):
    client, db = store
    r = client.get(route, headers=through_terminator(caller))
    _refused_as_not_own(r)
    assert db.ledger_reads == 0, "the ledger was read for a caller that is refused"


@pytest.mark.parametrize("route", ROUTES)
def test_red_a_licence_is_refused(store, monkeypatch, route):
    client, db = store
    monkeypatch.setattr(events, "MTLS_REQUIRED", False)     # the licence path answers only on a store configured so
    r = client.get(route, headers={"X-Federation-License": PORTO_KEY})
    _refused_as_not_own(r)
    assert db.ledger_reads == 0


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("how", ["the internal key", "an origin certificate"])
def test_control_this_frames_own_services_are_answered(store, route, how):
    client, db = store
    headers = {"X-Internal-Key": KEY} if how == "the internal key" else through_terminator(ORIGIN)
    r = client.get(route, headers=headers)
    assert r.status_code == 200, (r.status_code, r.text)
    assert db.ledger_reads >= 1


@pytest.mark.parametrize("caller", [ASIA_REGISTRY, AMS_WRITER], ids=["a peer frame's service", "an operator of this frame"])
def test_control_export_still_answers_a_peer_and_an_operator(store, caller):
    client, _db = store
    r = client.get(EXPORT, headers=through_terminator(caller))
    assert r.status_code == 200, (r.status_code, r.text)
    assert r.json() == []


def test_control_a_certificate_the_terminator_did_not_vouch_for_is_refused_at_authentication(store):
    client, db = store
    r = client.get(ROUTES[0], headers=through_terminator(ORIGIN, marker="not-the-terminators-marker-0000000000"))
    assert r.status_code in (401, 403), (r.status_code, r.text)
    assert db.ledger_reads == 0
