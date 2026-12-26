"""V0688 87-HK: a certificate for a key the agent made itself, and evidence anchors signed with a P-256 key, as far as they
need no database (test_agent_own_key_v0688_db.py has the rest).

- the request (services/agent_certificate.read): the one an agent's certificate is made from is taken, as `cryptography` and
  as openssl write it; any other is a 400 that names the name it should have had, and SPIRE is never asked;
- the certificate that comes back (services/agent_certificate.issued): for that key and that name alone, no CA, nothing more,
  no longer life than asked for;
- the way to SPIRE: the frame runner's operation on a frame, the parent's federation lane on an operator; a runner or a parent
  from before this says so, and nobody makes a key pair instead;
- enable-mtls: the answer holds no private key wherever the agent runs, nothing is written before the certificate is there,
  and a caller without a request is answered as before;
- the operators' route: behind the vouched certificate, for this frame's own trust domain, on the frame that has the SPIRE
  server;
- evidence anchors: an anchor without `alg` is Ed25519, "ES256" is P-256, nothing is guessed, and one signature of the
  anchor's own algorithm is checked whatever key is pinned.
"""
from __future__ import annotations

import asyncio
import base64
import datetime as dt
import inspect
import json
import logging
import re
import socket
from types import SimpleNamespace

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agentvault_registry.core import mtls_auth, parent_lane
from agentvault_registry.core.federation_auth import require_peer_registry_identity
from agentvault_registry.database import get_db
from agentvault_registry.errors import register_error_handlers
from agentvault_registry.routers import agent_mtls
from agentvault_registry.services import agent_certificate as ac
from agentvault_registry.services import agent_spire as ih
from agentvault_registry.services import evidence_anchors as ea
from agentvault_registry.services import spire_ops_client as soc
from tests import _peer_reader_fakes as fakes
from tests._doubles import StrictEmitter
from tests._own_key import BUNDLE, CA, DID, KEY, NAME, US, Runner, certificate, made, pem, uri

POINT = KEY.public_key().public_bytes(Encoding.X962, PublicFormat.CompressedPoint)
# `openssl req -new` with an empty subject, for spiffe://frame.example.org/agent/did-x
OPENSSL = """-----BEGIN CERTIFICATE REQUEST-----
MIIBADCBpgIBADAAMFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAEC9t/B2pMO/8h
cuHq9gbkgkrrr08bHcik/7hlCxhXrOSsuuijD7AtDGeTsJQz886aqr3ZG5jasQNg
U2THgXsC1aBEMEIGCSqGSIb3DQEJDjE1MDMwMQYDVR0RBCowKIYmc3BpZmZlOi8v
ZnJhbWUuZXhhbXBsZS5vcmcvYWdlbnQvZGlkLXgwCgYIKoZIzj0EAwIDSQAwRgIh
AJGCAndotlIeTohZjGBUPHuaKGEM+OVUbPqMPGRvfGToAiEA+DkD1WaptksSM+uZ
pq7k7r3IsJuFfEfC2vgNlqnymQA=
-----END CERTIFICATE REQUEST-----
"""


@pytest.fixture(autouse=True)
def _leave_a_current_event_loop():
    """asyncio.run() leaves the thread without a loop, and another file's get_event_loop() then raises."""
    yield
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())


def der(tag, *parts):
    body = b"".join(parts)
    n = len(body)
    size = (n.bit_length() + 7) // 8
    return bytes([tag]) + (bytes([n]) if n < 128 else bytes([0x80 | size]) + n.to_bytes(size, "big")) + body


def by_hand(body, key=KEY):
    """A request with this body (its content, without the sequence around it), truly signed."""
    body = der(0x30, body)
    algorithm = bytes.fromhex("300a06082a8648ce3d040302")                       # ecdsa-with-SHA256
    whole = der(0x30, body, algorithm, der(0x03, b"\x00" + key.sign(body, ec.ECDSA(hashes.SHA256()))))
    return f"-----BEGIN CERTIFICATE REQUEST-----\n{base64.encodebytes(whole).decode()}-----END CERTIFICATE REQUEST-----\n"


def compressed():
    """The good request, its key written as a compressed point."""
    tbs = made().tbs_certrequest_bytes
    info = KEY.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    short = der(0x30, info[2:23], der(0x03, b"\x00" + POINT))
    assert tbs[1] == 0x81 and tbs.count(info) == 1
    return by_hand(tbs[3:].replace(info, short))


# ── the request ──────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("critical", [True, False])
def test_the_one_request_is_taken_with_its_key(critical):
    request = pem(made(critical=critical))
    public, again = ac.read("\n" + request + "\n", NAME)
    assert public == KEY.public_key() and again == request
    assert ac.read(by_hand(made(critical=critical).tbs_certrequest_bytes[3:]), NAME)[0] == public


def test_a_request_openssl_made_is_taken():
    public, again = ac.read(OPENSSL, "spiffe://frame.example.org/agent/did-x")
    assert again == OPENSSL and isinstance(public.curve, ec.SECP256R1)


SIGNED = made()
_at = bytearray(SIGNED.public_bytes(Encoding.DER))
_at[_at.index(b"/agent/") + 8] ^= 1                                              # one letter of the name, after signing
OTHERS = {
    "another agent's name": (pem(made((uri(NAME[:-1] + "2"),))), "does not name this agent alone"),
    "a service's name": (pem(made((uri(NAME.split("/agent/")[0] + "/service/registry"),))), "does not name this agent alone"),
    "two names": (pem(made((uri(NAME), uri(NAME + "2")))), "does not name this agent alone"),
    "the name twice": (pem(made((uri(NAME), uri(NAME)))), "does not name this agent alone"),
    "a host name beside it": (pem(made((uri(NAME), x509.DNSName("registry.example.org")))), "does not name this agent alone"),
    "the name as a host name": (pem(made((x509.DNSName(NAME),))), "does not name this agent alone"),
    "no name": (pem(made(())), "does not name this agent alone"),
    "a subject": (pem(made(subject=[(NameOID.COMMON_NAME, "registry")])), "asks for more than the agent's name"),
    "a CA's request": (pem(made(more=[x509.BasicConstraints(ca=True, path_length=None)])), "asks for more than the agent's name"),
    "a use of its own": (pem(made(more=[x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CODE_SIGNING])])), "asks for more than the agent's name"),
    "an attribute more": (pem(made(word=b"let me in")), "asks for more than the agent's name"),
    "a P-384 key": (pem(made(key=ec.generate_private_key(ec.SECP384R1()))), "not a P-256 key"),
    "an RSA key": (pem(made(key=rsa.generate_private_key(public_exponent=65537, key_size=2048))), "not a P-256 key"),
    "an Ed25519 key": (pem(made(key=ed25519.Ed25519PrivateKey.generate())), "not a P-256 key"),
    "a compressed key": (compressed(), "not a P-256 key"),
    "signed with SHA-384": (pem(made(digest=hashes.SHA384())), "signature does not hold"),
    "changed after signing": (pem(x509.load_der_x509_csr(bytes(_at))), "signature does not hold"),
    "signed by another key": (by_hand(made().tbs_certrequest_bytes[3:], ec.generate_private_key(ec.SECP256R1())), "signature does not hold"),
    "no request": ("hello", "cannot be read"),
    "nothing": ("", "cannot be read"),
    "letters PEM does not have": (pem(made()).replace("M", "é", 1), "cannot be read"),
    "a certificate": ("-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n", "cannot be read"),
    "no text": (7, "not one PEM certificate request"),
    "a list": ([pem(made())], "not one PEM certificate request"),
    "a long one": (pem(made()) + " " * ac.MAX_REQUEST_CHARS, "not one PEM certificate request"),
}


@pytest.mark.parametrize("what", list(OTHERS))
def test_any_other_request_is_refused_with_the_name_it_should_have(what):
    csr, why = OTHERS[what]
    with pytest.raises(ac.RequestRefused) as e:
        ac.read(csr, NAME)
    assert e.value.status_code == 400 and why in e.value.detail and NAME in e.value.detail
    assert e.value.context == {"expected_spiffe_id": NAME}


def test_the_key_is_named_as_keygen_prints_it():
    """The P-256 key whose secret is the number 0x0102...1f20: theprotocol-sdk names it the same (tests/test_proxy_anchors.py)."""
    public = ec.derive_private_key(int.from_bytes(bytes(range(1, 33)), "big"), ec.SECP256R1()).public_key()
    assert ac.describe(public) == {"alg": "ES256", "key_id": "d284f0626fd0836c", "public_key": "AlFcPW6545a5BNP+yn9U/c0MwemXvzddylFa0KbDtANf"}


# ── the certificate that comes back ──────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("over", [{}, {"basic": False}, {"ttl": 60}, {"ttl": 655}])
def test_the_certificate_that_was_asked_for_is_handed_on(over):
    chain = certificate(**over) + BUNDLE
    assert ac.issued(chain, NAME, KEY.public_key(), 600).public_key() == KEY.public_key()


# each made in its test: a certificate lives for minutes, a whole suite runs for longer
NOT_THAT_ONE = {
    "another key": (lambda: certificate(key=ec.generate_private_key(ec.SECP256R1())), "for another key"),
    "the bundle before it": (lambda: BUNDLE + certificate(), "for another key"),
    "another agent's name": (lambda: certificate((uri(NAME + "2"),)), "another name"),
    "two names": (lambda: certificate((uri(NAME), uri(NAME + "2"))), "another name"),
    "a host name beside it": (lambda: certificate((uri(NAME), x509.DNSName("registry.example.org"))), "another name"),
    "no name": (lambda: certificate(()), "another name"),
    "a name in its subject": (lambda: certificate(subject=US + [(NameOID.COMMON_NAME, "registry")]), "another name"),
    "a CA's": (lambda: certificate(ca=True), "a CA's"),
    "a constraint more": (lambda: certificate(more=[x509.NameConstraints([x509.DNSName("example.org")], None)]), "nobody asked for"),
    "a longer life": (lambda: certificate(ttl=700), "lives longer"),
    "nothing": (lambda: "", "cannot be read"),
    "no text": (lambda: None, "cannot be read"),
    "a broken one": (lambda: "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n", "cannot be read"),
}


@pytest.mark.parametrize("what", list(NOT_THAT_ONE))
def test_any_other_certificate_is_kept_back(what):
    chain, why = NOT_THAT_ONE[what]
    with pytest.raises(RuntimeError, match=why):
        ac.issued(chain(), NAME, KEY.public_key(), 600)


# ── the way to SPIRE ─────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def runner(monkeypatch):
    r = Runner()
    monkeypatch.setattr(soc, "call", r.call)
    monkeypatch.setenv(ih.IRONHAND_MODE_ENV, "runner")
    return r


@pytest.mark.parametrize("mode", ["runner", "local"])
def test_a_frame_has_it_signed_by_its_runner(monkeypatch, runner, mode):
    monkeypatch.setenv(ih.IRONHAND_MODE_ENV, mode)
    monkeypatch.setattr(ih, "_get_docker_client", lambda: pytest.fail("the docker path was taken: it would make a key pair"))
    request = pem(made())
    out = ih.sign_agent_request(DID, request, 600)
    assert runner.asked == [("spire_x509_sign", {"spiffe_id": NAME, "ttl": 600, "csr": request})]
    assert set(out) == {"spiffe_id", "svid_pem", "bundle_pem", "ttl_seconds", "expires_at", "ttl_capped_by_ca", "own_key"}
    assert out["spiffe_id"] == NAME and out["ttl_seconds"] == 600 and out["ttl_capped_by_ca"] is False
    assert out["own_key"] == ac.describe(KEY.public_key())
    assert 580 < (dt.datetime.fromisoformat(out["expires_at"]) - dt.datetime.now(dt.timezone.utc)).total_seconds() <= 600


def test_a_shorter_life_is_said(runner):
    runner.answer = {"rc": 0, "svid_pem": certificate(ttl=300), "bundle_pem": BUNDLE}
    assert ih.sign_agent_request(DID, pem(made()), 600)["ttl_capped_by_ca"] is True


def test_a_refused_request_reaches_nobody(runner):
    with pytest.raises(ac.RequestRefused):
        ih.sign_agent_request(DID, pem(made(())), 600)
    assert runner.asked == []


@pytest.mark.parametrize("answer,kind,why", [
    ({"rc": 1, "stderr": "failed to verify CSR signature"}, RuntimeError, "no certificate signed .*failed to verify CSR signature"),
    (soc.SpireOpsUnavailable("no frame runner operator socket at /x"), soc.SpireOpsUnavailable, "no frame runner operator socket"),
    (soc.SpireOpsUnavailable("the frame runner refused spire_x509_sign: unknown op 'spire_x509_sign'; this socket serves ..."),
     RuntimeError, "older than this registry .*updated and started again"),
    ({"rc": 0, "svid_pem": certificate((uri(NAME + "2"),)), "bundle_pem": BUNDLE}, RuntimeError, "another name"),
    ({"rc": 0, "svid_pem": certificate(), "bundle_pem": ""}, RuntimeError, "without the trust bundle"),
    ({"rc": 0}, RuntimeError, "cannot be read"),
])
def test_a_runner_that_signs_nothing_says_why(runner, answer, kind, why):
    runner.answer = answer
    with pytest.raises(RuntimeError, match=why) as e:
        ih.sign_agent_request(DID, pem(made()), 600)
    assert type(e.value) is kind


LANE, CONSOLE = "https://parent.example.invalid:18443", "https://console.example.invalid"


@pytest.fixture
def parent(monkeypatch):
    """The frame above an operator: answers[url prefix] is (status, body) or an exception; returns what was asked of it."""
    asked, answers = [], {}

    def handler(request):
        asked.append((str(request.url), json.loads(request.content)))
        a = next(v for k, v in answers.items() if str(request.url).startswith(k))
        if isinstance(a, Exception):
            raise a
        return httpx.Response(a[0], json=a[1]) if not isinstance(a[1], str) else httpx.Response(a[0], text=a[1])

    monkeypatch.setattr(ih.peer_reader, "peer_request_sync", fakes.sync_stand_in(handler))
    monkeypatch.setenv(ih.IRONHAND_MODE_ENV, "proxy")
    monkeypatch.setattr(soc, "call", lambda *a, **k: pytest.fail("an operator has no frame runner"))
    monkeypatch.setattr(parent_lane, "cached_origin", lambda: LANE)
    monkeypatch.setattr(parent_lane, "client_verify", lambda url: True)
    monkeypatch.setenv("CENTRAL_REGISTRY_URL", CONSOLE)
    return asked, answers


def test_an_operator_asks_its_frame_on_the_federation_lane(parent):
    asked, answers = parent
    answers[LANE] = (200, {"svid_pem": certificate(), "bundle_pem": BUNDLE, "spiffe_id": "spiffe://said/by/the/parent", "ttl_seconds": 5})
    request = pem(made())
    out = ih.sign_agent_request(DID, request, 600)
    assert asked == [(LANE + "/api/v1/federation/ironhand/sign-agent-proxy", {"agent_did": DID, "ttl_seconds": 600, "csr": request})]
    assert (out["spiffe_id"], out["ttl_seconds"], out["own_key"]) == (NAME, 600, ac.describe(KEY.public_key()))


@pytest.mark.parametrize("answer,why", [
    ((403, {"detail": "This agent belongs to another registry"}), r"no certificate signed \(403\): This agent belongs to another registry$"),
    ((503, "upstream says no"), r"no certificate signed \(503\): upstream says no$"),
    ((200, {"svid_pem": certificate(key=CA), "bundle_pem": BUNDLE}), "for another key"),
    ((200, {"svid_pem": certificate()}), "without the trust bundle"),
    ((200, {}), "cannot be read"),
])
def test_what_the_frame_answers_is_checked_and_passed_on(parent, answer, why):
    parent[1][LANE] = answer
    with pytest.raises(RuntimeError, match=why):
        ih.sign_agent_request(DID, pem(made()), 600)
    assert len(parent[0]) == 1


@pytest.mark.parametrize("lane,why", [
    ((404, {"detail": "Not Found"}), r"does not serve this \(404\): its release has to be V0688 or later$"),
    ((405, {"detail": "Method Not Allowed"}), r"does not serve this \(405\): its release has to be V0688 or later$"),
    (httpx.ConnectError("refused"), "cannot be reached: ConnectError$"),
    (httpx.ReadTimeout("slow"), "cannot be reached: ReadTimeout$"),
])
def test_an_older_frame_and_one_out_of_reach_are_told_apart_and_no_console_is_asked(parent, lane, why):
    asked, answers = parent
    answers[LANE], answers[CONSOLE] = lane, (200, {"svid_pem": certificate(), "bundle_pem": BUNDLE})
    with pytest.raises(RuntimeError, match=why):
        ih.sign_agent_request(DID, pem(made()), 600)
    assert [url for url, _ in asked] == [LANE + "/api/v1/federation/ironhand/sign-agent-proxy"]


@pytest.mark.parametrize("missing", ["cached_origin", "client_verify"])
def test_without_a_way_to_its_frame_an_operator_says_so_and_asks_nobody(parent, monkeypatch, missing):
    monkeypatch.setattr(parent_lane, missing, lambda *a: None)
    with pytest.raises(RuntimeError, match="no way yet to the frame that owns the SPIRE server: it needs that frame's federation address"):
        ih.sign_agent_request(DID, pem(made()), 600)
    assert parent[0] == []


# ── enable-mtls ──────────────────────────────────────────────────────────────────────────────────────────────────

OUTSIDE, INSIDE = "100.64.0.9", "10.0.0.7"                                     # what the registry reads as outside, and as its own network
WHO = inspect.signature(agent_mtls.enable_mtls).parameters["current_agent"].default.dependency
ENROLLED = dict(mtls_enabled=True, spiffe_id=NAME, mtls_enrolled_at=dt.datetime(2026, 12, 20, tzinfo=dt.timezone.utc))


class Registry:
    """enable-mtls behind its route and the error handlers, with everything it writes recorded."""

    def __init__(self, monkeypatch, runner):
        self.runner, self.emitter, self.wrote, self.address, self.found = runner, StrictEmitter(), [], OUTSIDE, "e-1"
        self.agent = SimpleNamespace(did=DID, status="active", mtls_enabled=False, spiffe_id=None, mtls_enrolled_at=None, mtls_revoked_at=None)
        for name, value in (("local_container_exists_for_agent", lambda did: False), ("_parent_fingerprint_for_self", lambda: "f" * 40),
                            ("check_agent_spire_entry", lambda did: self.found), ("_inline_svid_enabled", lambda: True), ("_inline_svid_ttl", lambda: 600),
                            ("_effective_client_ip", lambda request: self.address), ("mint_agent_svid", self.mint),
                            ("register_agent_spire_entry", self.entry), ("_patch_agent_card_mtls", self.card)):
            monkeypatch.setattr(agent_mtls, name, value)
        monkeypatch.setattr(agent_mtls.agent_own_key, "note", self.note)
        from agentvault_registry import event_emitter
        from agentvault_registry.background_tasks import reactor_helpers

        async def quiet(*a, **k):
            return None
        monkeypatch.setattr(event_emitter, "get_event_emitter", lambda: self.emitter)
        monkeypatch.setattr(reactor_helpers, "dispatch_webhook_for_agents", quiet)
        app = FastAPI()
        register_error_handlers(app)
        app.include_router(agent_mtls.router)
        app.dependency_overrides[WHO] = lambda: self.agent
        app.dependency_overrides[get_db] = lambda: self
        self.client = TestClient(app, raise_server_exceptions=False)

    async def commit(self):
        self.wrote.append("commit")

    async def refresh(self, agent, names):
        assert agent is self.agent and {"mtls_enabled", "spiffe_id", "mtls_revoked_at", "status"} <= set(names)

    async def execute(self, statement, params=None):
        """Asked for the agent's own keys: none is held and none was released (test_agent_key_sign_in_v0688_db.py has the others)."""
        assert params["d"] == DID and ("agent_own_keys" in str(statement) or str(statement).endswith("FOR UPDATE"))
        return SimpleNamespace(first=lambda: None)

    async def note(self, db, did, issued):
        assert db is self and did == DID
        self.wrote.append(("key", (issued or {}).get("own_key")))
        return True

    async def card(self, *a, **k):
        self.wrote.append("card")

    def entry(self, did, **k):
        self.wrote.append("entry")
        return NAME

    def mint(self, did, ttl_seconds):
        return {"spiffe_id": NAME, "svid_pem": "CERT", "key_pem": "THEIRS", "bundle_pem": BUNDLE, "ttl_seconds": ttl_seconds,
                "ttl_capped_by_ca": False, "expires_at": "2026-12-20T05:30:00+00:00"}

    def ask(self, csr=None, **kw):
        return self.client.post("/api/v1/agent/enable-mtls", **({"json": {"csr": csr}} if csr is not None else kw))


@pytest.fixture
def registry(monkeypatch, runner):
    return Registry(monkeypatch, runner)


OWN = ac.describe(KEY.public_key())


@pytest.mark.parametrize("address,where", [(OUTSIDE, "external"), (INSIDE, "onbox")])
def test_a_first_enrollment_with_a_request(registry, address, where):
    registry.address = address
    r = registry.ask(pem(made()))
    d = r.json()
    assert r.status_code == 200 and (d["status"], d["delivery"], d["deployment"]) == ("enrolled", "inline", where)
    assert set(d["svid"]) == {"spiffe_id", "svid_pem", "bundle_pem", "own_key", "ttl_seconds", "ttl_capped_by_ca", "expires_at"}
    assert d["svid"]["own_key"] == OWN and "PRIVATE KEY" not in r.text and "key_pem" not in r.text
    assert "docker_label" not in d and "socket_path" not in d and "has not seen your private key" in d["instructions"]
    assert registry.wrote == ["entry", "card", ("key", OWN), "commit"]
    assert (registry.agent.mtls_enabled, registry.agent.spiffe_id) == (True, NAME)
    assert registry.emitter.received == [{"_method": "emit_agent_mtls_enrolled", "agent_did": DID, "spiffe_id": NAME,     # as before, no key in it
                                          "enrolled_at": registry.agent.mtls_enrolled_at}]
    assert len(registry.runner.asked) == 1 and registry.runner.held_up == [False]          # once, and never on the event loop


@pytest.mark.parametrize("address", [OUTSIDE, INSIDE])
def test_a_renewal_with_a_request(registry, address):
    registry.address = address
    vars(registry.agent).update(ENROLLED)
    d = registry.ask(pem(made())).json()
    assert (d["status"], d["delivery"]) == ("already_enrolled", "inline") and "key_pem" not in d["svid"]
    assert registry.wrote == [("key", OWN), "commit"] and registry.runner.held_up == [False] and registry.emitter.received == []


@pytest.mark.parametrize("enrolled", [{}, ENROLLED])
@pytest.mark.parametrize("csr", [pem(made(())), pem(made((uri(NAME + "2"),))), "", "hello", 7, {"a": 1}],
                         ids=["no name", "another agent's name", "nothing", "no request", "a number", "an object"])
def test_a_request_that_is_not_the_agents_is_a_400_with_the_right_name(registry, enrolled, csr):
    """What the SDK reads: it may ask once without a name, and takes the right one from this answer."""
    vars(registry.agent).update(enrolled)
    before = dict(vars(registry.agent))
    r = registry.ask(csr)
    d = r.json()
    assert r.status_code == 400 and d["type"] == "https://docs.theprotocol.cloud/errors/certificate_request_refused"
    assert d["error"]["type"] == "certificate_request_refused" and d["error"]["context"] == {"expected_spiffe_id": NAME}
    assert registry.wrote == registry.runner.asked == registry.emitter.received == [] and vars(registry.agent) == before


# the last: a SPIRE entry that is not found. The runner was silent when it was asked for, or this is an operator's registry,
# which cannot read the entries of its frame: the agent's record says that it is enrolled
BY_THE_RECORD = ({}, "e-1", "not_enrolled"), (ENROLLED, "e-1", "already_enrolled"), (ENROLLED, None, "already_enrolled")


@pytest.mark.parametrize("enrolled,found,status", BY_THE_RECORD)
@pytest.mark.parametrize("address", [OUTSIDE, INSIDE])
def test_where_certificates_are_not_given_out_inline(monkeypatch, registry, enrolled, found, status, address):
    monkeypatch.setattr(agent_mtls, "_inline_svid_enabled", lambda: False)
    registry.address, registry.found = address, found
    vars(registry.agent).update(enrolled)
    d = registry.ask(pem(made())).json()
    assert (d["status"], d["delivery"]) == (status, "unavailable") and "svid" not in d and "socket_path" not in d
    assert "comes no other way" in d["instructions"] and "outside this registry's host" not in json.dumps(d)
    assert d["spiffe_id"] == (NAME if enrolled else None) and ("Not enrolled" in d["message"]) == (not enrolled)
    assert registry.wrote == registry.runner.asked == registry.emitter.received == []


def test_a_frame_without_a_runner_and_a_runner_that_is_silent_are_told_apart(monkeypatch, tmp_path):
    path = str(tmp_path / "s.sock")
    monkeypatch.setenv("FRAME_RUNNER_OPERATOR_SOCKET", path)
    with pytest.raises(soc.RunnerMissing, match="no frame runner operator socket"):
        soc.x509_sign(spiffe_id=NAME, ttl=600, csr="x")
    with socket.socket(socket.AF_UNIX) as s:                # the file a runner leaves behind when it ends
        s.bind(path)
    with pytest.raises(soc.RunnerSilent, match="did not answer spire_x509_sign"):
        soc.x509_sign(spiffe_id=NAME, ttl=600, csr="x")


OLDER = ("the frame that owns the SPIRE server had no certificate signed (503): this frame's runner is older than this registry and signs "
         "no certificate request yet: it has to be updated and started again, which its operator does once for all of its agents")


@pytest.mark.parametrize("enrolled,found,status", BY_THE_RECORD)
@pytest.mark.parametrize("answer,error,advice", [
    ({"rc": 1, "stderr": "SPIRE said no"}, "SPIRE said no", None), (RuntimeError(OLDER), OLDER, None),
    (soc.RunnerMissing("no frame runner operator socket at /x"), "no frame runner operator socket", "--with-runner"),
    (soc.RunnerSilent("the frame runner at /x did not answer spire_x509_sign"), "did not answer", "which gave no answer just now"),
    (soc.SpireOpsUnavailable("the frame runner refused spire_x509_sign: ttl: 5"), "refused spire_x509_sign: ttl: 5", None),
])
def test_a_certificate_that_is_not_issued_leaves_nothing_behind(registry, enrolled, found, status, answer, error, advice, caplog):
    registry.runner.answer, registry.found = answer, found
    vars(registry.agent).update(enrolled)
    before = dict(vars(registry.agent))
    with caplog.at_level(logging.ERROR, logger=agent_mtls.logger.name):
        d = registry.ask(pem(made())).json()
    assert (d["status"], d["delivery"]) == (status, "mint_failed") and "svid" not in d
    # the agent is told that no certificate was issued and under which error id; the reason (the runner's own words, what the
    # frame that owns the SPIRE server answered) is in the registry's log under that id and goes no further
    said = re.fullmatch(r"No certificate was issued \(error id ([0-9a-f]{12})\)", d["error"])
    assert said and any(said[1] in r.getMessage() and error in r.getMessage() for r in caplog.records)
    assert advice is not None or error not in json.dumps(d)
    # what it means for the agent, or what its operator can do; whether asking again helps is for the reason to say
    means = "The one the agent holds is good until it ends" if enrolled else "no certificate was signed for this request, so nothing was recorded"
    assert (advice or means) in d["message"] + " " + d.get("instructions", "") and "Retry" not in json.dumps(d)
    assert d["spiffe_id"] == (NAME if enrolled else None) and ("Not enrolled" in d["message"]) == (not enrolled)
    assert (d["deployment"], d["deployment_signal"]) == ("external", "public_network_source") and len(registry.runner.asked) == 1
    assert ("frame-down" in json.dumps(d)) == (advice == "--with-runner")       # nobody stands a frame up anew for a runner's restart
    assert registry.wrote == registry.emitter.received == [] and vars(registry.agent) == before


@pytest.mark.parametrize("enrolled", [{}, ENROLLED], ids=["first enrollment", "renewal"])
def test_an_agent_that_asked_for_a_key_pair_is_not_told_why_none_was_made_either(registry, monkeypatch, caplog, enrolled):
    """The registry's own mint says what went wrong in words that belong in its log: the runner's, the host's."""
    reason = "docker exec spire-server: permission denied on /var/run/spire/private/api.sock"

    def broken(did, ttl_seconds):
        raise RuntimeError(reason)
    monkeypatch.setattr(agent_mtls, "mint_agent_svid", broken)
    vars(registry.agent).update(enrolled)
    with caplog.at_level(logging.ERROR, logger=agent_mtls.logger.name):
        r = registry.ask(json={})
    d = r.json()
    assert r.status_code == 200 and d["delivery"] == "mint_failed" and "svid" not in d
    said = re.fullmatch(r"No certificate was issued \(error id ([0-9a-f]{12})\)", d["error"])
    assert said and any(said[1] in m.getMessage() and reason in m.getMessage() for m in caplog.records)
    assert "permission denied" not in json.dumps(d) and "api.sock" not in json.dumps(d)


@pytest.mark.parametrize("change,answer", [
    ({"status": "suspended"}, "Agent must be active to enroll (current status: suspended)"),
    ({"status": "revoked"}, "Agent must be active to enroll (current status: revoked)"),
    ({"mtls_revoked_at": dt.datetime(2026, 12, 23, tzinfo=dt.timezone.utc)}, "An administrator revoked this agent's mTLS identity"),
])
def test_a_renewal_hands_nothing_out_to_an_agent_stopped_while_its_certificate_was_made(registry, change, answer):
    """The agent was admitted and its request was answered by the frame; an administrator stopped it or revoked its identity in
    between, and what the renewal hangs on is read again, with the row locked, before anything is written or handed out."""
    vars(registry.agent).update(ENROLLED)

    async def meanwhile(agent, names):
        vars(agent).update(change)
    registry.refresh = meanwhile
    r = registry.ask(pem(made()))
    assert r.status_code == 403 and answer in r.text and "CERTIFICATE" not in r.text and "svid" not in r.text
    assert len(registry.runner.asked) == 1 and registry.wrote == [] and registry.emitter.received == []


def test_a_renewal_of_an_agent_that_is_still_active_is_answered(registry):
    """The control for the one above: the same re-read, and nothing changed."""
    vars(registry.agent).update(ENROLLED)
    seen = []

    async def unchanged(agent, names):
        seen.append(sorted(names))
    registry.refresh = unchanged
    d = registry.ask(pem(made())).json()
    assert (d["status"], d["delivery"]) == ("already_enrolled", "inline") and len(seen) == 1 and "status" in seen[0]
    assert registry.wrote == [("key", OWN), "commit"]


@pytest.mark.parametrize("over", [{"mtls_revoked_at": 1}, {"status": "suspended"}, {**ENROLLED, "mtls_revoked_at": 1}])
def test_who_may_not_enroll_is_refused_as_before(registry, over):
    vars(registry.agent).update(over)
    assert registry.ask(pem(made())).status_code == 403 and registry.runner.asked == [] and registry.wrote == []


@pytest.mark.parametrize("enrolled", [{}, ENROLLED])
@pytest.mark.parametrize("address,delivery", [(OUTSIDE, "inline"), (INSIDE, "workload_api")])
def test_a_caller_without_a_request_is_answered_as_before(registry, enrolled, address, delivery):
    registry.address = address
    said = []
    for kw in ({}, {"json": {}}, {"json": {"csr": None}}, {"json": []}, {"json": "csr"}, {"json": {"other": 1}}, {"content": b"not json"},
               {"content": b"\xff\xfe"}, {"content": b"[" * 100_000}, {"data": {"csr": pem(made())}}):
        vars(registry.agent).update({"mtls_enabled": False, "spiffe_id": None, "mtls_enrolled_at": None, **enrolled})
        registry.wrote.clear()
        r = registry.ask(**kw)
        d = r.json()
        d.pop("enrolled_at")
        said.append(d)
        assert r.status_code == 200 and ("key", None) in registry.wrote, kw           # the key in force, if any, is ended
    assert all(d == said[0] for d in said) and said[0]["delivery"] == delivery
    assert registry.runner.asked == [] and (delivery != "inline" or said[0]["svid"]["key_pem"] == "THEIRS")


def test_the_mcp_tool_hands_the_request_on(monkeypatch, registry):
    from agentvault_registry.mcp import tools_agent
    from agentvault_registry.mcp.auth_bridge import MCPAuthContext
    monkeypatch.setattr(tools_agent, "mcp_http_client", lambda **kw: httpx.AsyncClient(transport=httpx.ASGITransport(app=registry.client.app), **kw))
    agent = MCPAuthContext(auth_type="agent", agent_did=DID, raw_token="t")
    svid = asyncio.run(tools_agent.enable_mtls(agent, csr=pem(made())))["svid"]
    assert svid["own_key"] == OWN and "key_pem" not in svid
    refused = asyncio.run(tools_agent.enable_mtls(agent, csr=pem(made(()))))
    assert set(refused) == {"error"} and "HTTP 400" in refused["error"] and NAME in refused["error"]
    assert asyncio.run(tools_agent.enable_mtls(agent))["svid"]["key_pem"] == "THEIRS"
    takes = next(s for s in tools_agent.AGENT_TOOL_SCHEMAS if s["name"] == "theprotocol_enableMtls")["inputSchema"]
    assert set(takes["properties"]) == {"agent_jwt", "csr"} and "required" not in takes


# ── the operators' route ─────────────────────────────────────────────────────────────────────────────────────────

MARKER = "m" * 20 + "a1b2c3d4e5f6" + "z" * 20
OPERATOR = f"spiffe://{agent_mtls._LOCAL_TRUST_DOMAIN}/operator/lisbon/registry"


@pytest.fixture
def lane(monkeypatch, runner):
    """The frame's side: the route behind its guard; `who` is the peer its certificate names, `denied` what was asked about."""
    monkeypatch.setenv("REGISTRY_PROXY_TRUST_SECRET", MARKER)
    lane = SimpleNamespace(who=OPERATOR, denied=[], runner=runner)

    async def deny(db, did, peer, *op):
        lane.denied.append((did, peer, *op))
    monkeypatch.setattr(agent_mtls, "_deny_if_local_agent", deny)
    monkeypatch.setattr(agent_mtls, "_deny_unless_the_peers", deny)
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(agent_mtls.federation_router)
    app.include_router(agent_mtls.admin_router)
    app.dependency_overrides[require_peer_registry_identity] = lambda: lane.who
    app.dependency_overrides[get_db] = lambda: None
    client = TestClient(app, raise_server_exceptions=False)
    vouched = {"X-SSL-Client-Cert": "-----BEGIN%20CERTIFICATE-----", "X-SSL-Client-Verify": "SUCCESS", mtls_auth.PROXY_MARKER_HEADER: MARKER}
    lane.ask = lambda body, headers=vouched, path="/api/v1/federation/ironhand/sign-agent-proxy": client.post(
        path, content=json.dumps(body), headers={**headers, "Content-Type": "application/json"})
    return lane


def test_an_operator_has_its_agents_request_signed(lane):
    r = lane.ask({"agent_did": DID, "ttl_seconds": 600, "csr": pem(made())})
    assert r.status_code == 200 and "PRIVATE KEY" not in r.text
    assert ac.issued(r.json()["svid_pem"], NAME, KEY.public_key(), 600) and r.json()["bundle_pem"] == BUNDLE
    assert lane.denied == [(DID, OPERATOR, "sign"), (DID, OPERATOR)]
    (op, fields), = lane.runner.asked
    assert (op, fields["spiffe_id"], fields["ttl"]) == ("spire_x509_sign", NAME, 600) and lane.runner.held_up == [False]


@pytest.mark.parametrize("said,ttl", [(None, 1800), ("x", 1800), (5, 60), (86400, 3600), ([], 1800), ("900", 900), (float("inf"), 1800)])
def test_the_frame_bounds_the_life_it_signs(lane, said, ttl):
    assert lane.ask({"agent_did": DID, "ttl_seconds": said, "csr": pem(made())}).status_code == 200
    assert lane.runner.asked[0][1]["ttl"] == ttl


def test_the_route_is_served_to_a_vouched_certificate_alone(lane):
    body = {"agent_did": DID, "csr": pem(made())}
    for headers in ({}, {"X-Federation-License": "tp_fed_x"}):
        r = lane.ask(body, headers)
        assert r.status_code == 401 and mtls_auth.OPERATOR_LANE_REFUSAL in r.text
    assert lane.ask(body, path="/api/v1/admin/ironhand/sign-agent-proxy").status_code == 404
    assert lane.runner.asked == []


@pytest.mark.parametrize("did", [None, 7, "", "agent-1", "did:theprotocol:", "did:theprotocol:a/../../service/registry", "did:theprotocol:a b",
                                 "did:theprotocol:a%2Fb", DID + "\n", "did:theprotocol:" + "a" * 201])
def test_a_did_that_fits_no_certificate_name_is_refused(lane, did):
    r = lane.ask({"agent_did": did, "csr": pem(made())})
    assert r.status_code == 400 and lane.denied == [] and lane.runner.asked == []


@pytest.mark.parametrize("who,mode", [("spiffe://other.example.org/operator/lisbon/registry", "runner"),
                                      ("spiffe://theprotocol.cloud/service/registry-did:theprotocol:x", "runner"), (OPERATOR, "proxy")])
def test_only_the_frame_signs_and_only_for_its_own_trust_domain(monkeypatch, lane, who, mode):
    lane.who = who
    monkeypatch.setenv(ih.IRONHAND_MODE_ENV, mode)
    r = lane.ask({"agent_did": DID, "csr": pem(made())})
    assert r.status_code == 403 and "of its own trust domain" in r.json()["detail"] and lane.runner.asked == []


def test_a_request_the_frame_refuses_and_one_nobody_signs(lane):
    r = lane.ask({"agent_did": DID, "csr": pem(made(()))})
    assert r.status_code == 400 and r.json()["error"]["context"] == {"expected_spiffe_id": NAME} and lane.runner.asked == []
    lane.runner.answer = {"rc": 1, "stderr": "SPIRE said no"}
    r = lane.ask({"agent_did": DID, "csr": pem(made())})
    assert r.status_code == 503 and "SPIRE said no" in r.json()["detail"]


# the three older proxies: the same questions as the signing route, on the federation lane and on the admin path

PROXIES = [("register-agent-proxy", "register", {"parent_fingerprint": "b" * 40}), ("mint-agent-proxy", "mint", {}), ("delete-agent-proxy", "delete", {})]
LANES = ("/api/v1/federation/ironhand/", "/api/v1/admin/ironhand/")


@pytest.fixture
def effects(monkeypatch):
    """What each proxy would have done on the SPIRE server, as (act, did, trust domain)."""
    done = []
    monkeypatch.setattr(agent_mtls, "register_agent_spire_entry", lambda did, **kw: done.append(("register", did, kw.get("trust_domain"))) or "spiffe://x")
    monkeypatch.setattr(agent_mtls, "mint_agent_svid", lambda did, **kw: done.append(("mint", did, kw.get("trust_domain"))) or {"svid_pem": "S", "key_pem": "K"})
    monkeypatch.setattr(agent_mtls, "delete_agent_spire_entry", lambda did, **kw: done.append(("delete", did, kw.get("trust_domain"))) or True)
    return done


@pytest.mark.parametrize("lane_path", LANES)
@pytest.mark.parametrize("path,act,extra", PROXIES)
def test_each_proxy_asks_whose_agent_it_is_before_it_acts(lane, effects, lane_path, path, act, extra):
    r = lane.ask({"agent_did": DID, **extra}, path=lane_path + path)
    assert r.status_code == 200, r.text
    assert lane.denied == [(DID, OPERATOR, act), (DID, OPERATOR)]                 # local agents first, then whose agent it is
    assert effects == [(act, DID, agent_mtls._LOCAL_TRUST_DOMAIN)]


@pytest.mark.parametrize("lane_path", LANES)
@pytest.mark.parametrize("path,act,extra", PROXIES)
@pytest.mark.parametrize("who,mode", [("spiffe://other.example.org/operator/lisbon/registry", "runner"),
                                      ("spiffe://other.example.org/service/registry", "runner"), (OPERATOR, "proxy")])
def test_only_the_frame_serves_a_proxy_and_only_for_its_own_trust_domain(monkeypatch, lane, effects, lane_path, path, act, extra, who, mode):
    lane.who = who
    monkeypatch.setenv(ih.IRONHAND_MODE_ENV, mode)
    r = lane.ask({"agent_did": DID, **extra}, path=lane_path + path)
    assert r.status_code == 403 and "of its own trust domain" in r.json()["detail"]
    assert effects == [] and lane.denied == []


@pytest.mark.parametrize("lane_path", LANES)
@pytest.mark.parametrize("path,act,extra", PROXIES)
def test_a_trust_domain_in_the_body_is_the_callers_own_or_it_is_refused(lane, effects, lane_path, path, act, extra):
    own = agent_mtls._LOCAL_TRUST_DOMAIN
    for named in ("other.example.org", 7, ["x"], "spiffe://other.example.org"):
        r = lane.ask({"agent_did": DID, "trust_domain": named, **extra}, path=lane_path + path)
        assert r.status_code == 403 and "not the caller's own" in r.json()["detail"], (named, r.text)
    assert effects == [] and lane.denied == []
    for named in (own, f" {own.upper()} ", None, ""):
        r = lane.ask({"agent_did": DID, "trust_domain": named, **extra}, path=lane_path + path)
        assert r.status_code == 200, (named, r.text)
    assert effects == [(act, DID, own)] * 4                                                 # every spelling of its own acts in its own


@pytest.mark.parametrize("method,path,served", [
    ("GET", f"/api/v1/agents/{DID}/own-key", 1), ("POST", "/api/v1/agent/enable-mtls", 1),
    ("POST", "/api/v1/federation/ironhand/sign-agent-proxy", 1), ("POST", "/api/v1/admin/ironhand/sign-agent-proxy", 0)])
def test_the_registry_serves_each_path_once_and_signs_on_the_federation_lane_alone(method, path, served):
    from starlette.routing import Match
    from agentvault_registry import main
    scope = {"type": "http", "method": method, "path": path, "headers": [], "root_path": "", "query_string": b""}
    assert [r.matches(scope)[0] for r in main.app.routes].count(Match.FULL) == served


# ── evidence anchors with a P-256 key ────────────────────────────────────────────────────────────────────────────

# An anchor the SDK made with the P-256 key whose secret is the number 0x0102...1f20: theprotocol-sdk's
# tests/test_proxy_anchors.py pins the same one (GOLDEN_ES256), so a change on either side fails a test on that side.
SDK_ES256 = {
    "agent_did": "did:theprotocol:eu.theprotocol.cloud:0f5e2c1a-anchor-vector", "alg": "ES256", "format": "theprotocol-evidence-anchor/1",
    "hash": "9" * 64, "key_id": "d284f0626fd0836c", "machine": {"read_at": "2026-12-07T16:59:58Z", "state": "working"}, "manifest_sha256": "a" * 64,
    "offset_ms": -120, "park": {"at": "2026-12-07T16:59:30Z", "outcome": "requested"}, "public_key": "AlFcPW6545a5BNP+yn9U/c0MwemXvzddylFa0KbDtANf",
    "seq": 42, "sig": "F9R90+T2PUeFpEA7t2HIgpG8B9Hv8DDsQalPbTW3M5C2tpi9duO1GlWdnr4G7YYL7npzL0gQi8rsTlZ1JABrpg==", "written_at": "2026-12-07T17:00:00Z",
}
ED = ed25519.Ed25519PrivateKey.generate()


def b64(raw):
    return base64.b64encode(raw).decode()


def public_of(key):
    pub = key.public_key()
    return b64(pub.public_bytes(Encoding.Raw, PublicFormat.Raw) if isinstance(key, ed25519.Ed25519PrivateKey)
               else pub.public_bytes(Encoding.X962, PublicFormat.CompressedPoint))


def anchor(key=KEY, seq=7, did=DID, **over):
    pub = public_of(key)
    a = {"format": ea.FORMAT, "agent_did": did, "seq": seq, "hash": "0" * 64, "manifest_sha256": "1" * 64, "key_id": ea.key_id_of(pub),
         "written_at": "2026-12-07T10:00:00Z", "offset_ms": 12, **({} if isinstance(key, ed25519.Ed25519PrivateKey) else {"alg": "ES256"}), **over}
    a = {k: v for k, v in a.items() if v is not ...}
    body = ea.canonical(ea.signed_body(a)).encode()
    if isinstance(key, ed25519.Ed25519PrivateKey):
        sig = key.sign(body)
    else:
        r, s = decode_dss_signature(key.sign(body, ec.ECDSA(hashes.SHA256())))
        sig = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    return {**a, "sig": b64(sig), "public_key": pub}


def test_an_anchor_the_sdk_made_with_a_chips_key_is_taken_and_verifies():
    a = dict(SDK_ES256)
    assert ea.check(a) is a and ea.signature_ok(a, a["public_key"]) and ea.key_id_of(a["public_key"]) == a["key_id"]
    assert "alg" in ea.signed_body(a) and ea.alg_of(a["public_key"]) == "ES256"
    for change in ({"offset_ms": 0}, {"seq": 43}, {"sig": b64(base64.b64decode(a["sig"])[:-1] + b"\x00")}, {"sig": b64(bytes(64))}):
        assert not ea.signature_ok({**a, **change}, a["public_key"]), change


def test_both_kinds_of_key_verify_under_themselves_alone():
    other = ec.generate_private_key(ec.SECP256R1())
    for key in (KEY, ED):
        a = anchor(key)
        assert ea.check(a) and ea.signature_ok(a, public_of(key))
        assert not any(ea.signature_ok(a, public_of(k)) for k in (KEY, ED, other) if k is not key)
    assert (ea.alg_of(public_of(KEY)), ea.alg_of(public_of(ED))) == ("ES256", "Ed25519")


@pytest.mark.parametrize("a", [
    anchor(alg=...),                                            # a P-256 key without its name: an anchor without one is Ed25519
    anchor(ED, alg="ES256"), anchor(ED, alg="Ed25519"), anchor(alg="es256"), anchor(alg="RS256"), anchor(alg=None), anchor(alg=["ES256"]),
    {**anchor(), "public_key": b64(KEY.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint))},
    {**anchor(), "sig": b64(KEY.sign(b"x", ec.ECDSA(hashes.SHA256())))},
])
def test_an_algorithm_is_named_exactly_and_never_guessed(a):
    with pytest.raises(ea.AnchorRefused) as e:
        ea.check(a)
    assert e.value.why == "malformed"


def test_a_p256_anchor_without_its_name_or_key_verifies_nothing():
    a = {k: v for k, v in anchor(alg=...).items() if k != "public_key"}
    assert ea.check(a) and not ea.signature_ok(a, public_of(KEY)) and not ea.signature_ok(a, public_of(ED))
    assert not ea.signature_ok(anchor(), b64(b"\x02" + b"\xff" * 32))                       # 33 bytes that are no point of the curve


@pytest.mark.parametrize("key", [KEY, ED])
@pytest.mark.parametrize("pinned", [None, KEY, ED])
def test_one_signature_of_the_anchors_kind_is_checked_whatever_is_pinned(monkeypatch, key, pinned):
    """The token-less route's refusal is one answer for every reason; so is the work behind it."""
    checked, real = [], ea.signature_ok

    def spy(a, pub):
        checked.append((a.get("alg", "Ed25519"), ea.alg_of(pub)))
        return real(a, pub)

    async def in_force(db, did):
        return None if pinned is None else {"key_id": ea.key_id_of(public_of(pinned)), "public_key": public_of(pinned)}

    async def none(*a):
        return 0
    monkeypatch.setattr(ea, "signature_ok", spy)
    monkeypatch.setattr(ea, "key_in_force", in_force)
    monkeypatch.setattr(ea, "_last_seq", none)
    agent = SimpleNamespace(did=DID, status="suspended")
    db = SimpleNamespace(execute=lambda *a: _row(agent))
    monkeypatch.setattr(ea, "_too_soon", none)
    monkeypatch.setattr(ea, "_keep", lambda *a: _row({"taken": True}, True))
    if key is pinned:
        assert asyncio.run(ea.take_signed(db, anchor(key))) == (agent, {"taken": True})
    else:
        with pytest.raises(ea.AnchorRefused, match="not_verified"):
            asyncio.run(ea.take_signed(db, anchor(key)))
    kind = ea.alg_of(public_of(key))
    assert checked == [(kind, kind)]


async def _row(value, plain=False):
    return value if plain else SimpleNamespace(scalar_one_or_none=lambda: value)


@pytest.mark.parametrize("alg", ["Ed25519", "ES256"])
def test_the_stand_in_keys_are_keys(alg):
    """A signature checked against them is really checked: each is a public key of its kind."""
    raw = base64.b64decode(ea._NO_KEY[alg])
    assert len(raw) == ea.KEY_BYTES[alg]
    if alg == "ES256":
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)
    else:
        ed25519.Ed25519PublicKey.from_public_bytes(raw)
