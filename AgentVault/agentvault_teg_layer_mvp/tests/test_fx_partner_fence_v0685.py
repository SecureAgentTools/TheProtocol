"""V0685 85-B2: a frame of a partner root reaches this TEG on the two FX routes, and on nothing else.

TEG_FX_PARTNERS names the trust domains of a partner root's frames (core/partner_fence). Then:
  - a certificate of a named domain is refused on every route but GET fx/reserve and POST fx/move: by the middleware
    before any route runs, and by the one certificate reader (no identity off those routes), the two-phase routes
    included, in every scope and licence mode;
  - on the FX pair it is a peer in every TEG_ADMIN_SCOPE_MODE: named in TEG_FX_PEERS, its shape rule and its cap enforced;
  - a request that carried its certificate never authenticates by the shared admin key;
  - while any partner is named, a certificate counts only when a CA of its own trust domain in this TEG's trust bundle
    signed it directly, so a partner root's CA cannot speak for this frame's domain or a same-root frame's;
  - its moves and reads need a fresh LIVE copy of the registry's partner list naming it (core/licence_gate): a kept copy,
    a stale one, a missing list or an error refuses it.
Unset, nothing changes: the same requests read as before (the controls).

The certificates are real (CAs and leaves minted here, a trust bundle written to a temporary SVID_CERT_DIR), through the
real reader with this frame's terminator marker. RED on 1ab4754e6: there is no partner fence, the reader accepts a partner
on any route and a partner-signed certificate naming this frame's domain, scope mode off lets an unnamed partner reach
the FX routes, the shared key passes beside a partner certificate, and the licence copy has no partner list.
"""
from __future__ import annotations

import datetime
import json
import os
import time
import urllib.parse

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request

from teg_core_service.core import fx_peers
from teg_core_service.core import internal_auth as ia
from teg_core_service.core import licence_gate as lg

try:
    from teg_core_service.core import partner_fence as pf
except ImportError:   # RED on the tip before this change: there is no such module
    pf = None

SECRET = "test-only-marker-0123456789-abcdefghijkl"   # a made-up value of the right shape, never a real secret
KEY = "a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718"   # a made-up admin key of a real key's shape
OWN, PEER, PARTNER, OTHER_PARTNER = ("sandbox-a.theprotocol.cloud", "sandbox-b.theprotocol.cloud",
                                     "partner-x.example", "partner-y.example")
OWN_REG = f"spiffe://{OWN}/service/sbx-alpha-registry"
OWN_TEG = f"spiffe://{OWN}/service/teg-layer"
PEER_REG = f"spiffe://{PEER}/service/sbx-beta-registry"
PARTNER_REG = f"spiffe://{PARTNER}/service/registry"
RESERVE, MOVE = "/api/v1/admin/fx/reserve", "/api/v1/admin/fx/move"
OFF_ROUTES = (("POST", "/api/v1/cross-teg/prepare"), ("POST", "/api/v1/cross-teg/commit"),
              ("POST", "/api/v1/cross-teg/lock-async"), ("GET", "/api/v1/admin/treasury/info"),
              ("GET", "/api/v1/admin/fx/move/some-key"), ("POST", "/api/v1/admin/fx/reserve"),
              ("GET", "/api/v1/admin/fx/move"), ("POST", "/api/v1/tokenomics/lock"), ("GET", "/health"))


# ------------------------------------------------------------------------------------------------ certificates
def _name(cn):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _ca(td, cn=None, signer=None):
    """A CA certificate naming `td` in its URI SAN (as SPIRE's CAs do); self-signed unless `signer` = (cert, key)."""
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.datetime.now(datetime.timezone.utc)
    issuer_cert, issuer_key = signer if signer else (None, key)
    builder = (x509.CertificateBuilder().subject_name(_name(cn or f"ca {td}"))
               .issuer_name(issuer_cert.subject if issuer_cert else _name(cn or f"ca {td}"))
               .public_key(key.public_key()).serial_number(x509.random_serial_number())
               .not_valid_before(now - datetime.timedelta(minutes=5)).not_valid_after(now + datetime.timedelta(days=2))
               .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
               .add_extension(x509.SubjectAlternativeName([x509.UniformResourceIdentifier(f"spiffe://{td}")]),
                              critical=False)
               .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False))
    return builder.sign(issuer_key, hashes.SHA256()), key


def _leaf(uris, ca):
    ca_cert, ca_key = ca
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.datetime.now(datetime.timezone.utc)
    return (x509.CertificateBuilder().subject_name(_name("workload")).issuer_name(ca_cert.subject)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5)).not_valid_after(now + datetime.timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.UniformResourceIdentifier(u) for u in uris]),
                           critical=False)
            .sign(ca_key, hashes.SHA256()))


def _pem(cert):
    return cert.public_bytes(serialization.Encoding.PEM)


CAS = {td: _ca(td) for td in (OWN, PEER, PARTNER, OTHER_PARTNER)}
OUTSIDER = _ca("outsider.example")        # a CA that is in no bundle of this TEG
# V0685 85-B3X: the registry's view of the trust bundles, each CA under the trust domain it names (as SPIRE files them)
VIEW = {td: frozenset({CAS[td][0].fingerprint(hashes.SHA256()).hex()}) for td in CAS}
INTERMEDIATE = _ca(OWN, cn="intermediate", signer=CAS[OWN])


def _signed(uri, ca_td=None):
    return _leaf([uri], CAS[ca_td or fx_peers.domain_of(uri)])


def _headers(cert, vouched=True):
    h = {"X-SSL-Client-Cert": urllib.parse.quote(_pem(cert).decode())}
    if vouched:
        h.update({"X-SSL-Client-Verify": "SUCCESS", ia.PROXY_MARKER_HEADER: SECRET})
    return h


def _request(cert, method="POST", path=MOVE, vouched=True, token=None):
    h = _headers(cert, vouched)
    if token:
        h["Authorization"] = f"Bearer {token}"
    raw = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in h.items()]
    return Request({"type": "http", "method": method, "path": path, "raw_path": path.encode(), "query_string": b"",
                    "headers": raw})


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    (tmp_path / "bundle.0.pem").write_bytes(b"".join(_pem(CAS[td][0]) for td in (OWN, PEER, PARTNER, OTHER_PARTNER)))
    monkeypatch.setenv("SVID_CERT_DIR", str(tmp_path))
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", OWN)
    monkeypatch.setenv("TEG_OWN_SPIFFE_ID", OWN_TEG)
    monkeypatch.setenv("TRUSTED_SPIFFE_DOMAINS", f"{OWN},{PEER},{PARTNER},{OTHER_PARTNER}")
    monkeypatch.setenv("TEG_PROXY_TRUST_SECRET", SECRET)
    monkeypatch.setenv("TEG_MTLS_REQUIRED", "true")
    monkeypatch.setenv("TEG_FX_PEERS", f"{PEER}=100,{PARTNER}=50")
    monkeypatch.setenv("TEG_FX_PARTNERS", PARTNER)
    for name in ("TEG_ADMIN_SCOPE_MODE", "TEG_PEER_ADMIN_ROUTES", "TEG_LOCAL_OTHER_ADMIN_ROUTES",
                 "TEG_FEDERATION_LICENCE_MODE", "TEG_PARTNER_LIST_MAX_AGE_SECONDS", "TEG_LICENCE_REFRESH_SECONDS"):
        monkeypatch.delenv(name, raising=False)
    saved = dict(lg._STATE)
    lg._STATE.update(mode="off", local="", refused=frozenset(), verdicts={}, loaded_at=0.0, last_error="",
                     partner=frozenset(), partner_read_at=0.0, binding=frozenset(), bundle_view=dict(VIEW),
                     own_cas=frozenset())
    lg._WARNED.clear()
    yield tmp_path
    lg._STATE.clear()
    lg._STATE.update(saved)
    lg._WARNED.clear()


def _module():
    assert pf is not None, "there is no core/partner_fence"
    return pf


# ------------------------------------------------------------------------------------------------ the list
def test_the_list_reads_trust_domains_and_never_names_this_frame(monkeypatch):
    m = _module()
    monkeypatch.setenv("TEG_FX_PARTNERS", f" Partner-X.example , spiffe://{OTHER_PARTNER}/, {OWN}, ,a.example/path")
    assert m.domains() == frozenset({PARTNER, OTHER_PARTNER}), m.domains()
    assert m.is_partner(PARTNER_REG) and not m.is_partner(OWN_REG) and not m.is_partner(PEER_REG)
    monkeypatch.delenv("TEG_FX_PARTNERS")
    assert m.domains() == frozenset() and not m.is_partner(PARTNER_REG)


# ------------------------------------------------------------------------------------------------ the reader
@pytest.mark.parametrize("method,path", OFF_ROUTES)
def test_a_partner_is_no_identity_off_the_two_fx_routes(method, path):
    req = _request(_signed(PARTNER_REG), method, path)
    assert ia.extract_spiffe_from_request(req) is None, f"{method} {path}: a partner frame read as an identity"
    assert "partner root" in (getattr(req.state, "partner_refused", "") or ""), method + " " + path


def test_a_partner_is_an_identity_on_the_two_fx_routes_and_a_same_root_peer_everywhere():
    for method, path in (("GET", RESERVE), ("POST", MOVE), ("POST", MOVE + "/")):
        assert ia.extract_spiffe_from_request(_request(_signed(PARTNER_REG), method, path)) == PARTNER_REG, path
    for method, path in OFF_ROUTES:   # the control: a same-root peer and this frame's own registry as before
        assert ia.extract_spiffe_from_request(_request(_signed(PEER_REG), method, path)) == PEER_REG
        assert ia.extract_spiffe_from_request(_request(_signed(OWN_REG), method, path)) == OWN_REG


def test_the_fence_holds_in_every_licence_and_scope_mode(monkeypatch):
    lg.apply_payload({"mode": "off", "local_trust_domain": OWN, "verdicts": {}, "refused": []}, now=1.0)
    for licence in ("off", "observe", "enforce", "follow"):
        for scope in ("off", "shadow", "enforce"):
            monkeypatch.setenv("TEG_FEDERATION_LICENCE_MODE", licence)
            monkeypatch.setenv("TEG_ADMIN_SCOPE_MODE", scope)
            assert ia.extract_spiffe_from_request(_request(_signed(PARTNER_REG), "POST",
                                                           "/api/v1/cross-teg/prepare")) is None, (licence, scope)


def test_without_a_partner_named_every_certificate_reads_as_before(monkeypatch):
    monkeypatch.delenv("TEG_FX_PARTNERS")
    for method, path in OFF_ROUTES:
        assert ia.extract_spiffe_from_request(_request(_signed(PARTNER_REG), method, path)) == PARTNER_REG
    # nor is any certificate bound to its root: a certificate no CA of its domain signed still reads as before
    forged = _leaf([OWN_REG], CAS[PARTNER])
    assert ia.extract_spiffe_from_request(_request(forged, "GET", "/api/v1/admin/treasury/info")) == OWN_REG


# ------------------------------------------------------------------------------------------------ the root binding
def test_a_partner_root_cannot_sign_for_this_frame_or_a_same_root_frame():
    for uri in (OWN_REG, OWN_TEG, PEER_REG, f"spiffe://{OTHER_PARTNER}/service/registry"):
        req = _request(_leaf([uri], CAS[PARTNER]), "GET", "/api/v1/admin/treasury/info")
        assert ia.extract_spiffe_from_request(req) is None, f"a partner CA's certificate read as {uri}"
        assert "signed this certificate directly" in (getattr(req.state, "partner_refused", "") or "")
    # the controls: each domain's own CA
    assert ia.extract_spiffe_from_request(_request(_signed(OWN_REG), "GET", "/api/v1/admin/treasury/info")) == OWN_REG
    assert ia.extract_spiffe_from_request(_request(_signed(PEER_REG), "POST", MOVE)) == PEER_REG


def test_a_certificate_the_bundle_cannot_bind_does_not_count():
    behind_intermediate = _leaf([OWN_REG], INTERMEDIATE)
    assert ia.extract_spiffe_from_request(_request(behind_intermediate, "POST", MOVE)) is None
    assert ia.extract_spiffe_from_request(_request(_leaf([OWN_REG], OUTSIDER), "POST", MOVE)) is None
    two_names = _leaf([OWN_REG, PEER_REG], CAS[OWN])
    req = _request(two_names, "POST", MOVE)
    assert ia.extract_spiffe_from_request(req) is None
    assert "no single SPIFFE trust domain" in (getattr(req.state, "partner_refused", "") or "")


def test_an_unreadable_bundle_binds_nothing(_env):
    (_env / "bundle.0.pem").unlink()
    assert ia.extract_spiffe_from_request(_request(_signed(OWN_REG), "POST", MOVE)) is None
    (_env / "bundle.0.pem").write_bytes(b"not a certificate")
    assert ia.extract_spiffe_from_request(_request(_signed(OWN_REG), "POST", MOVE)) is None


def test_a_new_bundle_is_read_when_the_file_changes(_env):
    m = _module()
    assert ia.extract_spiffe_from_request(_request(_signed(OWN_REG), "POST", MOVE)) == OWN_REG
    rotated = _ca(OWN, cn="rotated")
    (_env / "bundle.0.pem").write_bytes(_pem(rotated[0]) + _pem(CAS[PARTNER][0]))
    lg._STATE["bundle_view"] = {**VIEW, OWN: VIEW[OWN] | {rotated[0].fingerprint(hashes.SHA256()).hex()}}
    st = os.stat(_env / "bundle.0.pem")
    os.utime(_env / "bundle.0.pem", ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    assert ia.extract_spiffe_from_request(_request(_signed(OWN_REG), "POST", MOVE)) is None, "the old CA still binds"
    assert ia.extract_spiffe_from_request(_request(_leaf([OWN_REG], rotated), "POST", MOVE)) == OWN_REG
    assert m.issuer_refusal(_leaf([OWN_REG], rotated)) is None


def test_an_unvouched_certificate_is_still_ignored():
    assert ia.extract_spiffe_from_request(_request(_signed(PARTNER_REG), "POST", MOVE, vouched=False)) is None
    assert ia.extract_spiffe_from_request(_request(_signed(OWN_REG), "POST", MOVE, vouched=False)) is None


# ------------------------------------------------------------------------------------------------ the admin check
def _caller(cert, method, path, token=None):
    req = _request(cert, method, path, token=token)
    return req, ia.resolve_internal_caller(req, token=token or "", route=path)


@pytest.mark.parametrize("scope", ["off", "shadow", "enforce"])
def test_a_partner_is_a_peer_whose_fx_rules_hold_in_every_scope_mode(monkeypatch, scope):
    monkeypatch.setenv("TEG_ADMIN_SCOPE_MODE", scope)
    req, got = _caller(_signed(PARTNER_REG), "POST", MOVE)
    assert got == ("mtls", PARTNER_REG)
    assert req.state.teg_caller == {"relation": "peer", "spiffe": PARTNER_REG}, req.state.teg_caller
    assert fx_peers.peer_of(req) == (PARTNER, fx_peers.named()[PARTNER])
    # a partner that TEG_FX_PEERS does not name reaches no FX route, whatever the scope mode
    monkeypatch.setenv("TEG_FX_PEERS", f"{PEER}=100")
    with pytest.raises(HTTPException) as e:
        _caller(_signed(PARTNER_REG), "GET", RESERVE)
    assert e.value.status_code == 403 and "not an FX peer" in str(e.value.detail)


def test_the_control_a_same_root_peer_keeps_the_scope_mode(monkeypatch):
    monkeypatch.setenv("TEG_FX_PEERS", f"{PARTNER}=50")
    monkeypatch.setenv("TEG_ADMIN_SCOPE_MODE", "off")
    req, got = _caller(_signed(PEER_REG), "GET", RESERVE)
    assert got == ("mtls", PEER_REG) and fx_peers.peer_of(req) is None   # off: unscoped, as before
    monkeypatch.setenv("TEG_ADMIN_SCOPE_MODE", "shadow")
    assert _caller(_signed(PEER_REG), "GET", RESERVE)[1] == ("mtls", PEER_REG)   # shadow: logged, let through


def test_a_partner_shape_and_cap_rule_never_only_logs(monkeypatch):
    monkeypatch.setenv("TEG_ADMIN_SCOPE_MODE", "shadow")
    m = _module()
    assert fx_peers._enforcing(PARTNER) is True and fx_peers._enforcing(PEER) is False
    with pytest.raises(Exception) as e:
        fx_peers.refuse_shape((PARTNER, fx_peers.named()[PARTNER]), "into the reserve")
    assert getattr(e.value, "status_code", None) == 403
    fx_peers.refuse_shape((PEER, fx_peers.named()[PEER]), "into the reserve")   # the control: shadow only logs
    assert m.is_partner_domain(PARTNER)


def test_a_partner_certificate_never_rides_the_shared_key(monkeypatch):
    monkeypatch.setenv("TEG_MTLS_REQUIRED", "false")
    monkeypatch.setattr(ia, "_admin_key", lambda: KEY)
    for cert, path in ((_signed(PARTNER_REG), "/api/v1/admin/treasury/info"),       # fenced off the FX routes
                       (_leaf([OWN_REG], CAS[PARTNER]), "/api/v1/admin/treasury/info"),   # a partner signing for us
                       (_leaf([f"spiffe://{PARTNER}/workload/x"], CAS[PARTNER]), MOVE)):  # no internal class
        with pytest.raises(HTTPException) as e:
            _caller(cert, "GET", path, token=KEY)
        assert e.value.status_code == 403 and "partner rule" in str(e.value.detail), (path, e.value.detail)
    # the control: the key alone, and the key beside a same-root peer's certificate the scope refuses, as before
    req = Request({"type": "http", "method": "GET", "path": "/api/v1/admin/treasury/info", "raw_path": b"/",
                   "query_string": b"", "headers": []})
    assert ia.resolve_internal_caller(req, token=KEY, route="/api/v1/admin/treasury/info") == ("key", "shared-key")


# ------------------------------------------------------------------------------------------------ the middleware
def _fenced_app():
    m = _module()
    app = FastAPI()
    seen = []

    @app.api_route("/{path:path}", methods=["GET", "POST"])
    async def anything(path: str):
        seen.append("/" + path)
        return {"ran": "/" + path}

    app.add_middleware(m.PartnerFence)
    return app, seen


def test_the_middleware_answers_403_before_any_route_runs():
    app, seen = _fenced_app()
    client = TestClient(app, raise_server_exceptions=False)
    for method, path in OFF_ROUTES:
        r = client.request(method, path, headers=_headers(_signed(PARTNER_REG)))
        assert r.status_code == 403 and "partner root" in r.json()["detail"], (method, path, r.status_code, r.text)
    assert seen == [], f"a fenced request reached a route: {seen}"
    for method, path in (("GET", RESERVE), ("POST", MOVE)):
        assert client.request(method, path, headers=_headers(_signed(PARTNER_REG))).status_code == 200
    # the controls: a same-root peer, this frame's own registry, no certificate, an unvouched one, no partner named
    for headers in (_headers(_signed(PEER_REG)), _headers(_signed(OWN_REG)), {}, _headers(_signed(PARTNER_REG), False)):
        assert client.post("/api/v1/cross-teg/prepare", headers=headers).status_code == 200


def test_the_middleware_passes_everything_without_a_partner_named(monkeypatch):
    monkeypatch.delenv("TEG_FX_PARTNERS")
    app, seen = _fenced_app()
    client = TestClient(app, raise_server_exceptions=False)
    assert client.post("/api/v1/cross-teg/prepare", headers=_headers(_signed(PARTNER_REG))).status_code == 200
    assert seen == ["/api/v1/cross-teg/prepare"]


def test_the_middleware_closes_a_partner_websocket():
    m = _module()
    sent = []

    async def app(scope, receive, send):   # pragma: no cover  (must not run)
        sent.append("app")

    async def send(msg):
        sent.append(msg)

    async def receive():
        return {"type": "websocket.connect"}

    import asyncio
    raw = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in _headers(_signed(PARTNER_REG)).items()]
    asyncio.run(m.PartnerFence(app)({"type": "websocket", "path": "/ws", "headers": raw}, receive, send))
    assert sent == [{"type": "websocket.close", "code": 1008}], sent


def test_the_teg_mounts_the_fence_inside_the_host_check_and_outside_the_ledger_gate():
    m = _module()
    from teg_core_service.core.ledger_gate import LedgerGate
    from teg_core_service.core.trusted_hosts import TrustedHostsGate
    from teg_core_service.main import app
    classes = [mw.cls for mw in app.user_middleware]
    assert m.PartnerFence in classes, [getattr(c, "__name__", c) for c in classes]
    assert classes[-1] is LedgerGate and classes[-2] is m.PartnerFence, [getattr(c, "__name__", c) for c in classes]
    assert classes.index(TrustedHostsGate) < classes.index(m.PartnerFence)


# ------------------------------------------------------------------------------------------------ the partner list
def _payload(partner=(PARTNER,), refused=()):
    return {"mode": "enforce", "local_trust_domain": OWN, "verdicts": {PARTNER: "partner"}, "refused": list(refused),
            "partner": list(partner)}


@pytest.mark.asyncio
async def test_a_partner_passes_only_on_a_fresh_live_list_naming_it(monkeypatch):
    assert hasattr(lg, "partner_refusal"), "the licence copy has no partner list"
    assert "not read" in lg.partner_refusal(PARTNER_REG)
    clock = {"t": 1000.0}

    async def good():
        return _payload()

    assert await lg.refresh_once(fetch=good, now=lambda: clock["t"]) is True
    assert lg.partner_refusal(PARTNER_REG, now=lambda: clock["t"] + 10) is None
    assert lg.partner_refusal(PARTNER, now=lambda: clock["t"] + 10) is None
    assert "no active partner" in lg.partner_refusal(f"spiffe://{OTHER_PARTNER}/service/registry",
                                                     now=lambda: clock["t"] + 10)
    assert "s old" in lg.partner_refusal(PARTNER_REG, now=lambda: clock["t"] + 181)
    monkeypatch.setenv("TEG_PARTNER_LIST_MAX_AGE_SECONDS", "30")
    assert "s old" in lg.partner_refusal(PARTNER_REG, now=lambda: clock["t"] + 121), "the floor is two refresh periods"
    assert lg.partner_refusal(PARTNER_REG, now=lambda: clock["t"] + 119) is None

    async def boom():
        raise OSError("registry unreachable")

    assert await lg.refresh_once(fetch=boom) is False   # a failed read keeps the copy until it is too old
    assert lg.partner_refusal(PARTNER_REG, now=lambda: clock["t"] + 60) is None

    async def without():
        return {k: v for k, v in _payload().items() if k != "partner"}

    assert await lg.refresh_once(fetch=without, now=lambda: clock["t"] + 70) is True
    assert "no active partner" in lg.partner_refusal(PARTNER_REG, now=lambda: clock["t"] + 71), \
        "an answer without the list (a registry before it) lists no partner"


def test_only_a_live_read_makes_the_list_fresh():
    assert lg.apply_payload(_payload(), now=50.0) is True   # what loading the kept copy does
    assert "not read" in lg.partner_refusal(PARTNER_REG, now=lambda: 51.0)
    assert "partner" not in lg._content(), "the kept copy carries the list"


@pytest.mark.asyncio
async def test_a_read_that_fails_or_does_not_apply_leaves_the_list_as_old_as_it_was():
    async def good():
        return _payload()

    async def malformed():
        return {**_payload(), "partner": PARTNER}   # not a list: the answer does not apply

    async def boom():
        raise OSError("registry unreachable")

    assert await lg.refresh_once(fetch=good, now=lambda: 1000.0) is True
    late = 1000.0 + lg.partner_max_age() + 1
    for fetch in (malformed, boom):
        assert await lg.refresh_once(fetch=fetch, now=lambda: late) is False
        why = lg.partner_refusal(PARTNER_REG, now=lambda: late)
        assert why and "s old" in why, f"{fetch.__name__}: a read that changed nothing made the list fresh: {why}"


def test_a_kept_copy_never_lists_a_partner(monkeypatch):
    kept = json.dumps({**_payload(), "saved_at": "2026-12-12T00:00:00+00:00"})

    class _Q:
        def filter(self, *a):
            return self

        def scalar(self):
            return kept

    class _Db:
        def query(self, *a):
            return _Q()

        def close(self):
            pass

    monkeypatch.setattr(lg, "_session_factory", lambda: (lambda: _Db()))
    assert lg.load_stored_verdicts(now=lambda: 10.0) is True
    assert lg._STATE["partner"] == frozenset() and lg._STATE["partner_read_at"] == 0.0
    assert "not read" in lg.partner_refusal(PARTNER_REG, now=lambda: 11.0)


def test_a_partner_list_of_the_wrong_shape_changes_nothing():
    assert lg.apply_payload(_payload(), now=5.0)
    assert lg.apply_payload({**_payload(), "partner": "partner-x.example"}, now=6.0) is False
    assert lg._STATE["loaded_at"] == 5.0 and lg._STATE["partner"] == frozenset({PARTNER})


def test_the_check_fails_closed(monkeypatch):
    lg._STATE["partner_read_at"] = 1.0
    lg._STATE["partner"] = None   # an impossible state: the check refuses, it does not raise
    assert lg.partner_refusal(PARTNER_REG, now=lambda: 2.0)
    for odd in (None, "", "spiffe://", 42):
        assert lg.partner_refusal(odd)


def test_the_status_block_names_the_partner_list():
    lg.apply_payload(_payload(), now=5.0)
    s = lg.status()
    assert s["partner"] == [PARTNER] and s["partner_read_seconds_ago"] is None   # a loaded copy is no live read
    lg._STATE["partner_read_at"] = time.monotonic() - 30
    assert 29 <= lg.status()["partner_read_seconds_ago"] <= 60


# ------------------------------------------------------------------------------------------------ what the registry reports
def test_a_partner_the_registry_reports_is_fenced_without_the_env(monkeypatch):
    m = _module()
    monkeypatch.delenv("TEG_FX_PARTNERS")
    other = f"spiffe://{OTHER_PARTNER}/service/registry"
    for state in ({"verdicts": {OTHER_PARTNER: "partner"}}, {"partner": frozenset({OTHER_PARTNER})}):
        lg._STATE.update(verdicts={}, partner=frozenset())
        lg._STATE.update(state)
        assert m.domains() == frozenset({OTHER_PARTNER}) and m.static_domains() == frozenset(), state
        assert ia.extract_spiffe_from_request(_request(_signed(other), "POST", "/api/v1/cross-teg/prepare")) is None
        # and the root binding is on: a reported partner's CA cannot sign for this frame either
        assert ia.extract_spiffe_from_request(_request(_leaf([OWN_REG], CAS[OTHER_PARTNER]), "GET",
                                                       "/api/v1/admin/treasury/info")) is None, state
        assert ia.extract_spiffe_from_request(_request(_signed(OWN_REG), "GET",
                                                       "/api/v1/admin/treasury/info")) == OWN_REG
    # never this frame's own trust domain, whatever the copy says
    lg._STATE.update(verdicts={OWN: "partner"}, partner=frozenset({OWN}))
    assert m.domains() == frozenset()


def test_a_partner_moves_only_when_the_env_names_it_and_the_live_list_is_fresh(monkeypatch):
    m = _module()
    t = time.monotonic()
    lg._STATE.update(partner=frozenset({PARTNER, OTHER_PARTNER}), partner_read_at=t)
    assert m.active_refusal(PARTNER_REG) is None and m.active_refusal(PARTNER) is None
    assert "names on this TEG" in m.active_refusal(f"spiffe://{OTHER_PARTNER}/service/registry")   # reported only
    lg._STATE["partner_read_at"] = t - 10_000
    assert "s old" in m.active_refusal(PARTNER_REG)
    lg._STATE.update(partner=frozenset({OTHER_PARTNER}), partner_read_at=t)
    assert "no active partner" in m.active_refusal(PARTNER_REG)
    for odd in (None, "", "spiffe://"):
        assert m.active_refusal(odd)


def test_the_licence_copy_lets_an_active_named_partner_cross_and_no_other(monkeypatch):
    t = time.monotonic()
    monkeypatch.setenv("TEG_FEDERATION_LICENCE_MODE", "enforce")
    # the registry lists every partner root's frame as refused, and the active ones in its partner list
    lg.apply_payload({**_payload(partner=(PARTNER, OTHER_PARTNER), refused=(PARTNER, OTHER_PARTNER)),
                      "verdicts": {PARTNER: "partner", OTHER_PARTNER: "partner"}}, now=t)
    lg._STATE["partner_read_at"] = t
    assert lg.refusal(PARTNER_REG) is None
    assert ia.extract_spiffe_from_request(_request(_signed(PARTNER_REG), "POST", MOVE)) == PARTNER_REG
    assert lg.refusal(f"spiffe://{OTHER_PARTNER}/service/registry"), "a partner the env does not name crossed"
    lg._STATE["partner_read_at"] = t - 10_000
    assert lg.refusal(PARTNER_REG), "a stale list let a partner cross"
    assert ia.extract_spiffe_from_request(_request(_signed(PARTNER_REG), "POST", MOVE)) is None
    lg._STATE.update(partner=frozenset(), partner_read_at=t)
    assert lg.refusal(PARTNER_REG), "a partner the live list does not hold crossed"
    # the control: the kept copy (no live read) holds no partner, so the refused list holds
    lg._STATE.update(partner=frozenset({PARTNER}), partner_read_at=0.0)
    assert lg.refusal(PARTNER_REG)


# ------------------------------------------------------------------------------------------------ the binding list
def _kept_db(kept):
    class _Q:
        def filter(self, *a):
            return self

        def scalar(self):
            return kept

    class _Db:
        def query(self, *a):
            return _Q()

        def close(self):
            pass

    return lambda: (lambda: _Db())


def test_a_partner_frame_the_registry_still_binds_stays_fenced_after_its_row_leaves_active(monkeypatch):
    m = _module()
    monkeypatch.delenv("TEG_FX_PARTNERS")
    t = time.monotonic()
    # the row is SUSPENDED or INACTIVE at the registry: no verdict, no partner list, only the binding list names it
    assert lg.apply_payload({"mode": "off", "local_trust_domain": OWN, "verdicts": {}, "refused": [PARTNER],
                             "partner": [], "binding": [PARTNER]}, now=t) is True
    lg._STATE["partner_read_at"] = t
    assert m.domains() == frozenset({PARTNER}) and m.static_domains() == frozenset()
    assert lg.status()["binding"] == [PARTNER]
    # its root still cannot sign for this frame or a same-root frame
    for uri in (OWN_REG, OWN_TEG, PEER_REG):
        assert ia.extract_spiffe_from_request(_request(_leaf([uri], CAS[PARTNER]), "GET",
                                                       "/api/v1/admin/treasury/info")) is None, uri
    # it reaches no route off the two FX routes, and it moves nothing
    for method, path in OFF_ROUTES:
        assert ia.extract_spiffe_from_request(_request(_signed(PARTNER_REG), method, path)) is None, path
    assert m.active_refusal(PARTNER_REG)
    # the control: this frame's own certificate and a same-root peer's read as before
    assert ia.extract_spiffe_from_request(_request(_signed(OWN_REG), "GET", "/api/v1/admin/treasury/info")) == OWN_REG
    assert ia.extract_spiffe_from_request(_request(_signed(PEER_REG), "POST", "/api/v1/cross-teg/prepare")) == PEER_REG


def test_the_kept_copy_carries_the_binding_list(monkeypatch):
    m = _module()
    monkeypatch.delenv("TEG_FX_PARTNERS")
    assert lg.apply_payload({**_payload(partner=()), "verdicts": {}, "binding": [PARTNER]}, now=5.0)
    kept = lg._content()
    assert kept["binding"] == [PARTNER]
    lg._STATE.update(binding=frozenset(), loaded_at=0.0)
    monkeypatch.setattr(lg, "_session_factory", _kept_db(json.dumps({**kept, "saved_at": "2026-12-12T00:00:00+00:00"})))
    assert lg.load_stored_verdicts(now=lambda: 10.0) is True
    assert lg._STATE["binding"] == frozenset({PARTNER}) and m.domains() == frozenset({PARTNER})


def test_a_binding_list_of_the_wrong_shape_changes_nothing():
    assert lg.apply_payload({**_payload(), "binding": [PARTNER]}, now=5.0)
    assert lg.apply_payload({**_payload(), "binding": PARTNER}, now=6.0) is False
    assert lg._STATE["loaded_at"] == 5.0 and lg._STATE["binding"] == frozenset({PARTNER})
    assert "binding" in lg._STATE["last_error"]


def test_control_an_answer_without_the_binding_list_binds_nothing_more(monkeypatch):
    m = _module()
    monkeypatch.delenv("TEG_FX_PARTNERS")
    assert lg.apply_payload({"mode": "off", "local_trust_domain": OWN, "verdicts": {}, "refused": []}, now=1.0)
    assert lg._STATE["binding"] == frozenset() and m.domains() == frozenset()
    forged = _leaf([OWN_REG], CAS[PARTNER])
    assert ia.extract_spiffe_from_request(_request(forged, "GET", "/api/v1/admin/treasury/info")) == OWN_REG
