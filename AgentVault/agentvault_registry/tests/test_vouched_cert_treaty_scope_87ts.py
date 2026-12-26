"""87-TS: the operator-lane aliases (operator-self/logs, operator-self/restart, the IRONHAND proxies) meet the SAME reader as every other door of the
federation lane BEFORE the route's own licence check.

The treaty suite's doors found that a certificate of a partner root, presented on the federation lane, was stopped on those aliases by a missing
licence header (401 "X-Federation-License header required") and not by the treaty: a partner holding any operator's licence would have been judged by
the route's own check alone. `core/mtls_auth.require_vouched_peer_cert` now asks `get_client_spiffe_id` (the binding to a CA of the certificate's own
trust domain, the trust set, the treaty's route list: the same order and the same words as every other door) once `binding_on()` says so, and parses
nothing while nothing is held, opted in to or partnered.

The gap a second reader would have left (session-lead, 2026-12-20): the gateway verifies against ONE flat bundle with every federated root in it, so a
partner root's CA can sign a certificate that NAMES OUR trust domain; nginx says SUCCESS, the name is not a partner's, and a reader that only looked at
the name would have gone on to the licence check. The controls below sign exactly that.

Controls: a certificate naming our own operator but signed by the partner's CA, with a valid licence, is refused 401 "not signed by a CA of its own
trust domain" and the handler never runs, with a partner row and with only a hold; our own operator's certificate signed by our own CA passes while a
partner is there; a partner's own certificate gets the treaty's 403; nothing is parsed while nothing is held.
"""
from __future__ import annotations

import datetime as dt
import time
import urllib.parse

import pytest
from cryptography import x509
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from agentvault_registry.core import mtls_auth as ma

UTC = dt.timezone.utc
OWN_TD = "sandbox-a.example"
PARTNER_TD = "nt-b.example"
OWN_ID = f"spiffe://{OWN_TD}/service/operator-registry"
PARTNER_ID = f"spiffe://{PARTNER_TD}/service/registry"
MARKER = "test-only-marker-0123456789-abcdefghijkl"
ROUTE = "/api/v1/federation/operator-self/logs"
LICENCE = {"X-Federation-License": "tp_fed_a_valid_looking_licence"}


def _name(cn):
    return x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "SPIFFE"), x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _ca(name, td):
    k = ec.generate_private_key(ec.SECP256R1(), default_backend())
    now = dt.datetime.now(UTC)
    c = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(k.public_key()).serial_number(x509.random_serial_number())
         .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=3650))
         .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
         .add_extension(x509.SubjectAlternativeName([x509.UniformResourceIdentifier(f"spiffe://{td}")]), critical=False)
         .sign(k, hashes.SHA256(), default_backend()))
    return k, c


def _leaf(ca_key, ca_cert, uri):
    k = ec.generate_private_key(ec.SECP256R1(), default_backend())
    now = dt.datetime.now(UTC)
    return (x509.CertificateBuilder().subject_name(_name("workload")).issuer_name(ca_cert.subject).public_key(k.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=30))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.UniformResourceIdentifier(uri)]), critical=False)
            .sign(ca_key, hashes.SHA256(), default_backend()))


def _headers(cert, **extra):
    pem = cert.public_bytes(serialization.Encoding.PEM).decode()
    h = {"X-SSL-Client-Cert": urllib.parse.quote(pem, safe=""), "X-SSL-Client-Verify": "SUCCESS", ma.PROXY_MARKER_HEADER: MARKER}
    h.update(extra)
    return h


@pytest.fixture
def cas():
    return {"own": _ca(_name("own-root"), OWN_TD), "partner": _ca(_name("partner-root"), PARTNER_TD)}


@pytest.fixture
def lane(monkeypatch, tmp_path, cas):
    """A one-route app behind the guard (the handler records that it ran), the gateway's flat bundle with BOTH roots in it, and the peer rows 'read a
    moment ago' (no database is asked). `holds(partner_row=..., hold=...)` says what this frame holds."""
    monkeypatch.setenv("REGISTRY_PROXY_TRUST_SECRET", MARKER)
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", OWN_TD)
    monkeypatch.setattr(ma, "TRUSTED_SPIFFE_DOMAINS", [OWN_TD, PARTNER_TD])
    monkeypatch.setattr(ma, "_PEER_TRUST_READ_AT", time.monotonic())
    monkeypatch.setattr(ma, "PEER_TRUST_TTL_SECONDS", 3600.0)
    monkeypatch.setattr(ma, "CERT_CHAIN_MODE", "enforce")
    bundle = tmp_path / "bundle.pem"
    bundle.write_bytes(b"".join(c[1].public_bytes(serialization.Encoding.PEM) for c in cas.values()))
    monkeypatch.setattr(ma, "_bundle_path", lambda: str(bundle))
    monkeypatch.setitem(ma._BUNDLE_CACHE, "key", None)
    view = {}
    for c in cas.values():
        for td in ma._spiffe_trust_domains(c[1]):
            view.setdefault(td, []).append(c[1])
    monkeypatch.setattr(ma, "_federated_cas_by_domain", lambda: {td: tuple(v) for td, v in view.items()}, raising=False)
    ran = []
    app = FastAPI()

    @app.get(ROUTE, dependencies=[Depends(ma.require_vouched_peer_cert)])
    async def logs():
        ran.append(1)
        return {"ran": True}

    class Lane:
        client = TestClient(app)
        calls = ran

        @staticmethod
        def holds(partner_row=False, hold=False):
            monkeypatch.setattr(ma, "_PARTNER_TRUST_DOMAINS", frozenset({PARTNER_TD}) if partner_row else frozenset())
            monkeypatch.setattr(ma, "_PARTNER_BINDING_DOMAINS", frozenset({PARTNER_TD}) if partner_row else frozenset())
            monkeypatch.setattr(ma, "_BINDING_HOLDS", frozenset({PARTNER_TD}) if hold else frozenset())
    return Lane


def test_a_certificate_naming_our_operator_but_signed_by_the_partners_ca_is_refused_by_the_binding_and_the_handler_never_runs(lane, cas):
    lane.holds(partner_row=True)
    forged = _leaf(*cas["partner"], OWN_ID)                                    # the gateway's flat bundle verifies it: SUCCESS
    r = lane.client.get(ROUTE, headers=_headers(forged, **LICENCE))
    assert r.status_code == 401 and "not signed by a CA of its own trust domain" in r.text, (r.status_code, r.text)
    assert lane.calls == []


def test_the_same_with_only_a_hold_and_no_partner_row(lane, cas):
    lane.holds(hold=True)                                                      # a hold or an opt-in binds before any partner row exists
    r = lane.client.get(ROUTE, headers=_headers(_leaf(*cas["partner"], OWN_ID), **LICENCE))
    assert r.status_code == 401 and "not signed by a CA of its own trust domain" in r.text and lane.calls == []


def test_our_own_operators_certificate_signed_by_our_own_ca_passes_while_a_partner_is_there(lane, cas):
    for kw in ({"partner_row": True}, {"hold": True}):
        lane.holds(**kw)
        r = lane.client.get(ROUTE, headers=_headers(_leaf(*cas["own"], OWN_ID), **LICENCE))
        assert r.status_code == 200 and r.json() == {"ran": True}, (kw, r.text)
    assert lane.calls == [1, 1]


def test_a_partners_own_certificate_gets_the_treaty_403_and_the_handler_never_runs(lane, cas):
    lane.holds(partner_row=True)
    r = lane.client.get(ROUTE, headers=_headers(_leaf(*cas["partner"], PARTNER_ID), **LICENCE))
    assert r.status_code == 403, r.text
    assert f"{PARTNER_TD} is a frame of a partner root" in r.text and "not GET " + ROUTE in r.text
    assert lane.calls == []                                                    # the route (and so its licence lookup) did not run


def _any_cert():
    return _ca(_name("x"), "x.example")[1]


def test_while_nothing_is_held_nothing_is_parsed(lane, monkeypatch):
    lane.holds()

    def boom(*_a, **_k):
        raise AssertionError("the certificate was parsed although nothing is held, opted in to or partnered")
    monkeypatch.setattr(ma, "extract_spiffe_id_from_cert", boom)
    monkeypatch.setattr(ma, "issuer_binding_refusal", boom)
    r = lane.client.get(ROUTE, headers=dict(_headers(_any_cert()), **{"X-SSL-Client-Cert": "-----BEGIN%20CERTIFICATE-----"}))     # not even a certificate
    assert r.status_code == 200 and lane.calls == [1]


def test_an_unreadable_certificate_while_a_partner_is_held_is_refused_by_the_main_reader(lane):
    lane.holds(partner_row=True)
    r = lane.client.get(ROUTE, headers=dict(_headers(_any_cert()), **{"X-SSL-Client-Cert": "-----BEGIN%20CERTIFICATE-----"}))
    assert r.status_code == 401 and lane.calls == [], r.text


def test_the_vouching_still_comes_first(lane, cas):
    lane.holds(partner_row=True)
    own = _leaf(*cas["own"], OWN_ID)
    for headers in ({}, _headers(own, **{ma.PROXY_MARKER_HEADER: "wrong" * 10}), _headers(own, **{"X-SSL-Client-Verify": "FAILED:x"})):
        r = lane.client.get(ROUTE, headers=headers)
        assert r.status_code == 401 and ma.OPERATOR_LANE_REFUSAL in r.text and lane.calls == []      # not the treaty's 403: nobody vouched


def test_the_real_aliases_carry_the_guard_so_a_partner_never_reaches_their_licence_check(lane, cas, monkeypatch):
    """The routers' own aliases, with the real handlers: a partner's certificate is refused by the treaty on every one of them, and a forged one
    (our name, the partner's CA) by the binding."""
    from agentvault_registry.core.mainframe_gate import require_mainframe_only
    from agentvault_registry.database import get_db
    from agentvault_registry.routers import agent_mtls, cloud_operators
    lane.holds(partner_row=True)
    app = FastAPI()
    app.include_router(cloud_operators.federation_router)
    app.include_router(agent_mtls.federation_router)

    async def _no_db():
        yield None

    async def _mainframe():
        return None
    app.dependency_overrides[get_db] = _no_db
    app.dependency_overrides[require_mainframe_only] = _mainframe
    c = TestClient(app)
    for method, path in (("GET", "/api/v1/federation/operator-self/logs"), ("POST", "/api/v1/federation/operator-self/restart"),
                         ("POST", "/api/v1/federation/ironhand/register-agent-proxy"), ("POST", "/api/v1/federation/ironhand/mint-agent-proxy"),
                         ("POST", "/api/v1/federation/ironhand/delete-agent-proxy")):
        body = {"json": {}} if method == "POST" else {}
        r = c.request(method, path, headers=_headers(_leaf(*cas["partner"], PARTNER_ID), **LICENCE), **body)
        assert r.status_code == 403 and "is a frame of a partner root" in r.text, (method, path, r.status_code, r.text[:200])
        r = c.request(method, path, headers=_headers(_leaf(*cas["partner"], OWN_ID), **LICENCE), **body)
        assert r.status_code == 401 and "not signed by a CA of its own trust domain" in r.text, (method, path, r.status_code, r.text[:200])
        own = c.request(method, path, headers=_headers(_leaf(*cas["own"], OWN_ID)), **body)
        assert own.status_code != 403 or "partner root" not in own.text, (method, path)       # our own operator is not the treaty's business
