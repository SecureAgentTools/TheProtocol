"""V0688 87-TC (the ledger part): the partner fence refuses a forwarded certificate that is not bound to the root it names, on EVERY route.

core/internal_auth's one reader of X-SSL-Client-Cert binds a certificate to a CA of its own trust domain (core/partner_fence.issuer_refusal), but a route that reads
no certificate itself never asks: /health and /metrics. The fence judged the name in the certificate only, so a certificate signed by a partner root's CA that
names THIS frame's own trust domain passed there. While the binding is on, the fence now asks the same question first, before any route runs. This frame's own
Prometheus certificate (its own CA) and every certificate that binds are untouched.

The certificates, the trust bundle and the environment are test_fx_partner_fence_v0685's. RED before this change: the first test reads 200 on both routes."""
from __future__ import annotations

import os
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from teg_core_service.core import partner_fence as pf                               # noqa: E402
from test_fx_partner_fence_v0685 import (  # noqa: E402,F401  (_env is the shared autouse fixture)
    CAS, MOVE, OWN, OWN_REG, PARTNER, PARTNER_REG, PEER, PEER_REG, _env, _fenced_app, _headers, _leaf, _signed)

PROMETHEUS = f"spiffe://{OWN}/service/prometheus"
ROUTES = ("/health", "/metrics", "/api/v1/cross-teg/prepare")


def _scope(cert, path="/metrics", method="GET"):
    raw = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in _headers(cert).items()]
    return {"type": "http", "method": method, "path": path, "headers": raw}


@pytest.mark.parametrize("named,reg", [(OWN, OWN_REG), (PEER, PEER_REG)], ids=["this frame", "a same-root frame"])
def test_a_certificate_of_a_partner_roots_ca_that_names_another_trust_domain_reaches_no_route(named, reg):
    app, seen = _fenced_app()
    client = TestClient(app, raise_server_exceptions=False)
    cert = _leaf([reg], CAS[PARTNER])                                         # the partner root's CA signed it; it names `named`
    for path in ROUTES:
        r = client.get(path, headers=_headers(cert))
        assert r.status_code == 403 and f"no CA of {named} in this TEG's trust bundle signed this certificate directly" in r.json()["detail"], (path, r.status_code, r.text)
    assert seen == [], f"a certificate that binds to no CA of its own root reached a route: {seen}"
    why = pf.fenced_route(_scope(cert))
    assert why and "signed this certificate directly" in why, "fenced_route says the same, as before"


def test_this_frames_own_prometheus_and_every_certificate_that_binds_pass():
    app, seen = _fenced_app()
    client = TestClient(app, raise_server_exceptions=False)
    for who in (PROMETHEUS, OWN_REG, PEER_REG):
        for path in ROUTES:
            assert client.get(path, headers=_headers(_signed(who))).status_code == 200, (who, path)
    assert client.post(MOVE, headers=_headers(_signed(PARTNER_REG))).status_code == 200, "the partner's own certificate on an FX route, as before"
    assert len(seen) == 3 * len(ROUTES) + 1
    assert pf.fenced_route(_scope(_signed(PROMETHEUS))) is None
    assert client.get("/metrics").status_code == 200, "no certificate at all: the route's own rule decides"


def test_a_partner_frame_on_a_route_that_is_not_an_fx_route_is_still_refused_for_its_route_not_its_root():
    app, seen = _fenced_app()
    client = TestClient(app, raise_server_exceptions=False)
    r = client.get("/metrics", headers=_headers(_signed(PARTNER_REG)))
    assert r.status_code == 403 and "is a frame of a partner root" in r.json()["detail"] and "signed this certificate" not in r.json()["detail"], r.text
    assert seen == []


def test_nothing_is_asked_while_the_binding_is_off(monkeypatch):
    monkeypatch.delenv("TEG_FX_PARTNERS")
    app, seen = _fenced_app()
    client = TestClient(app, raise_server_exceptions=False)
    cert = _leaf([OWN_REG], CAS[PARTNER])
    assert client.get("/metrics", headers=_headers(cert)).status_code == 200 and seen == ["/metrics"]
    assert pf.fenced_route(_scope(cert)) is None


def test_a_hold_on_a_trust_domain_binds_every_route_too_with_no_partner_named(monkeypatch):
    monkeypatch.delenv("TEG_FX_PARTNERS")
    monkeypatch.setattr(pf.partner_hold, "binding_held", lambda: True)
    app, seen = _fenced_app()
    client = TestClient(app, raise_server_exceptions=False)
    assert client.get("/health", headers=_headers(_leaf([OWN_REG], CAS[PARTNER]))).status_code == 403 and seen == []
    assert client.get("/health", headers=_headers(_signed(PROMETHEUS))).status_code == 200


def test_an_unvouched_or_unreadable_certificate_is_the_readers_to_decide_as_before():
    app, seen = _fenced_app()
    client = TestClient(app, raise_server_exceptions=False)
    assert client.get("/metrics", headers=_headers(_leaf([OWN_REG], CAS[PARTNER]), vouched=False)).status_code == 200
    assert client.get("/metrics", headers={"X-SSL-Client-Cert": "not a certificate"}).status_code == 200
    assert seen == ["/metrics", "/metrics"]
