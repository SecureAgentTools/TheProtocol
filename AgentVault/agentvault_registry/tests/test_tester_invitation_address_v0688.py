"""V0688 87-FU: the federation tester's invitation names the right network's bundle address.

An invitation carries the SENDER's bundle address and the receiving network dials it. The tester sent a network its own address, which a
registry whose way out runs over the same bridge as its own published port cannot dial: the one row failed there. Now a registry with an
active peer asks that peer's address, read from the peer's own card; its own only when it has no active peer, or none whose card can be
read; and the row says which one was asked. BASE (f7c4f65a0): always the registry's own.
"""
from __future__ import annotations

import datetime
import http.server
import ipaddress
import json
import ssl
import threading
from typing import Any, Dict

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from agentvault_registry.api_tests.contracts import earned_ad_federation as F
from tests.test_tester_reds_v0679 import Bag, parse, peers, run

OWN = "https://own.example:8443/bundle"
THEIRS = "https://peer-b.example:8443/bundle"


def cards(by_url: Dict[str, Any]):
    asked = []

    async def card_of(base_url: str):
        asked.append(base_url)
        return by_url.get(base_url), f"{base_url}: a stand-in's answer"
    card_of.asked = asked
    return card_of


def card(endpoint: str) -> Dict[str, Any]:
    return {"identity": {"trust_domain": "x"}, "federation": {"spire_bundle_endpoint": endpoint}}


def test_an_active_peer_is_asked_for_its_address_from_its_own_card():
    bag = Bag(peers(3, **{"2": {"status": "ACTIVE", "base_url": "https://peer-b.example", "peer_type": "frame", "name": "Peer B"}}))
    got, which = run(F._bundle_address(bag, parse, OWN, cards({"https://peer-b.example": card(THEIRS)})))
    assert got == THEIRS
    assert "active peer Peer B" in which and "its card" in which


def test_a_frame_peer_is_asked_before_another_kind_of_peer():
    bag = Bag(peers(3, **{"1": {"status": "ACTIVE", "base_url": "https://reg-a.example", "peer_type": "registry", "name": "A"},
                          "3": {"status": "ACTIVE", "base_url": "https://frame-c.example", "peer_type": "frame", "name": "C"}}))
    c = cards({"https://reg-a.example": card("https://a.example/bundle"), "https://frame-c.example": card(THEIRS)})
    got, _ = run(F._bundle_address(bag, parse, OWN, c))
    assert got == THEIRS and c.asked == ["https://frame-c.example"]


def test_no_active_peer_asks_its_own_and_says_so():
    bag = Bag(peers(3))
    got, which = run(F._bundle_address(bag, parse, OWN, cards({})))
    assert got == OWN and "it has no active peer" in which


def test_a_fixture_peer_on_the_reserved_host_is_never_asked():
    bag = Bag(peers(2, **{"1": {"status": "ACTIVE"}, "2": {"status": "ACTIVE"}}))
    c = cards({})
    got, which = run(F._bundle_address(bag, parse, OWN, c))
    assert got == OWN and c.asked == [] and "no active peer" in which


def test_peers_whose_card_cannot_be_read_leave_it_with_its_own_and_say_how_many():
    bag = Bag(peers(3, **{"1": {"status": "ACTIVE", "base_url": "https://p1.example"}, "2": {"status": "ACTIVE", "base_url": "https://p2.example"}}))
    got, which = run(F._bundle_address(bag, parse, OWN, cards({"https://p1.example": {"unrelated": 1}})))
    assert got == OWN and "none of its 2 active peers" in which


def test_a_peer_card_naming_no_https_address_is_not_used():
    bag = Bag(peers(2, **{"1": {"status": "ACTIVE", "base_url": "https://p1.example"}}))
    got, _ = run(F._bundle_address(bag, parse, OWN, cards({"https://p1.example": card("http://insecure.example/bundle")})))
    assert got == OWN


def test_the_invitation_names_that_address_and_its_row_says_which_one_was_asked(monkeypatch):
    sent: Dict[str, Any] = {}

    async def rpc(tool, args, jwt=None, timeout=20):
        return True, {"card": {"spire_bundle_endpoint": OWN}}, "200"

    async def step(rpc_, parse_, tool, tier, args, jwt, outcomes, **kw):
        sent.update(args)
        outcomes[tool] = {"args_used": {}}
        return False, {}
    monkeypatch.setattr(F, "step", step)
    monkeypatch.setattr(F, "effect_unmeasured", lambda o, t, why: None)

    async def theirs(bag_, parse_, own, card_of=None):
        return THEIRS, "the active peer B's, read from its card"
    monkeypatch.setattr(F, "_bundle_address", theirs)

    class Bag2:
        developer_jwt = "j"
    outcomes: Dict[str, dict] = {}
    run(F._invitation(rpc, lambda b: b.get("card", b), Bag2(), outcomes, {}))
    assert sent["bundle_endpoint_url"] == THEIRS, "the invitation names the peer's address, not the registry's own"
    assert outcomes["theprotocol_createFrameInvitation"]["args_used"]["bundle_address_asked"].startswith("the active peer B's")


# -- 89-IA: the card is read where a plain client can read it, through a real HTTPS server --------------------------------

def _certificate(name: str, issuer=None, ca: bool = False):
    """(key, certificate) for 127.0.0.1: self-signed, or signed by `issuer` = (key, certificate)."""
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.datetime.now(datetime.timezone.utc)
    b = (x509.CertificateBuilder().subject_name(subject).public_key(key.public_key())
         .issuer_name(issuer[1].subject if issuer else subject).serial_number(x509.random_serial_number())
         .not_valid_before(now - datetime.timedelta(minutes=5)).not_valid_after(now + datetime.timedelta(hours=1))
         .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
         .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
         .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key((issuer[0] if issuer else key).public_key()),
                        critical=False)
         .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=ca, crl_sign=ca, content_commitment=False,
                                      key_encipherment=False, data_encipherment=False, key_agreement=False,
                                      encipher_only=False, decipher_only=False), critical=True))
    if not ca:
        b = b.add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
    return key, b.sign(issuer[0] if issuer else key, hashes.SHA256())


@pytest.fixture()
def doors(tmp_path, monkeypatch):
    """Two real HTTPS servers on this host that answer the card: a public door whose certificate chains to the only
    authority the client trusts, and a federation door with a certificate nobody signed."""
    ca = _certificate("test authority", ca=True)
    (tmp_path / "ca.pem").write_bytes(ca[1].public_bytes(serialization.Encoding.PEM))
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "ca.pem"))
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    servers = []

    def serve(who: str, signed_by_the_authority: bool, body: bytes, status: int = 200) -> int:
        key, cert = _certificate(who, issuer=ca if signed_by_the_authority else None)
        (tmp_path / f"{who}.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))

        class Door(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(status if self.path == F.CARD_PATH else 404)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        class Server(http.server.ThreadingHTTPServer):
            def handle_error(self, request, client_address):
                pass                                    # a client that refuses the certificate is the point
        srv = Server(("127.0.0.1", 0), Door)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(tmp_path / f"{who}.pem")
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        return srv.server_address[1]
    yield serve
    for srv in servers:
        srv.shutdown()
        srv.server_close()


def _peer_at(port: int) -> Any:
    return Bag(peers(2, **{"1": {"status": "ACTIVE", "base_url": f"https://127.0.0.1:{port}", "peer_type": "frame",
                                 "name": "Peer B"}}))


def test_the_card_is_read_at_the_public_door_and_not_at_the_federation_door(doors, monkeypatch):
    body = json.dumps(card(THEIRS)).encode()
    federation = doors("federation", False, body)
    monkeypatch.setattr(F, "PUBLIC_PORT", doors("public", True, body), raising=False)
    got, which = run(F._bundle_address(_peer_at(federation), parse, OWN))
    assert got == THEIRS, which
    assert "active peer Peer B" in which


def test_a_public_door_with_an_untrusted_certificate_is_not_read_and_the_row_says_what_it_answered(doors, monkeypatch):
    body = json.dumps(card(THEIRS)).encode()
    federation = doors("federation", False, body)
    public = doors("public", False, body)
    monkeypatch.setattr(F, "PUBLIC_PORT", public, raising=False)
    got, which = run(F._bundle_address(_peer_at(federation), parse, OWN))
    assert got == OWN, "certificate checking stays on"
    assert f"https://127.0.0.1:{public}{F.CARD_PATH}" in which and "CERTIFICATE_VERIFY_FAILED" in which


@pytest.mark.parametrize("status,body,answered", [(404, b"{}", "HTTP 404, no card"), (200, b"[1]", "HTTP 200, no card"),
                                                  (200, b"not json", "JSONDecodeError"),
                                                  (200, json.dumps({"federation": {}}).encode(), "names no https")],
                         ids=["404", "not-an-object", "not-json", "no-address"])
def test_every_unreadable_card_is_said_with_its_answer(doors, monkeypatch, status, body, answered):
    monkeypatch.setattr(F, "PUBLIC_PORT", doors("public", True, body, status), raising=False)
    got, which = run(F._bundle_address(_peer_at(1), parse, OWN))
    assert got == OWN and answered in which and "none of its 1 active peers" in which, which


@pytest.mark.parametrize("base_url,url", [
    ("https://peer.example:8443", "https://peer.example/.well-known/registry-card.json"),
    ("https://peer.example/", "https://peer.example/.well-known/registry-card.json"),
    ("https://[2001:db8::1]:8443", "https://[2001:db8::1]/.well-known/registry-card.json")])
def test_the_public_address_of_a_peers_host(base_url, url):
    assert F._public_card_url(base_url) == url
