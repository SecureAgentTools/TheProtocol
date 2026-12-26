"""V0688 87-FU2 Part A, group (g): the places that dial an address another party named, and the probes of a peer row.

Seven of these dial an address that is a peer row's, or a callback bound to an ACTIVE peer row by parsed scheme, host and
port: their mode is "operator", so the outbound guard's address decision does not apply (a same-host peer is dialled on a
private address; a sandbox operator's name resolves to 172.16.x.x) and only the answer is bounded. The three whose
address is a field somebody typed or declared, bound to no peer row (the target an administrator typed for an outbound
invitation, the finalize address an invitation declared, an OAuth trust entry's JWKS address) are "guarded": the guard decides every resolved address and pins the connection to a checked one,
and the answer is bounded as well.

The finalize callback is driven against real TLS stub peers (a server certificate for a DNS name, the SVID pair presented
on the mTLS leg): an answer over the cap on a leg fails that leg and the next leg is tried; an answer inside the cap
completes as before; the error recorded names the class of refusal and no word the peer wrote.
"""
from __future__ import annotations

import datetime
import gzip
import ipaddress
import json
import socket
import ssl
from types import SimpleNamespace

import httpx
import pytest
from prometheus_client import REGISTRY

from agentvault_registry.core import outbound_guard, peer_reader
from agentvault_registry.background_tasks import reactor_peer_url_self_heal as heal
from agentvault_registry.routers import federation_disputes as fd, federation_topology as topo, frame_invitations as fi
from agentvault_registry.services import frame_trust_manager as ftm, oauth_peer_verify as opv, registry_logos as rl
from agentvault_registry.services import card_icons as ci
from tests import _peer_reader_fakes as fakes
from tests.test_peer_reader_v0688 import Server, ok_json, raw

SECRET_WORDS = "PEERWROTETHIS-g7c1"
NAME = "finalize-peer.example.org"        # not a special-use name: the guard decides it like any public name


def _refused(site, reason="too_large"):
    return REGISTRY.get_sample_value("peer_answer_refused_total", {"site": site, "reason": reason}) or 0.0


def _answer(body):
    async def handler(path, writer, server):
        writer.write(ok_json(body))
        await writer.drain()
    return handler


@pytest.fixture(autouse=True)
def rig(monkeypatch):
    for cls in peer_reader.CLASSES:
        monkeypatch.delenv(f"PEER_READER_{cls}_MAX_BYTES", raising=False)
        monkeypatch.delenv(f"PEER_READER_{cls}_TOTAL_SECONDS", raising=False)
    monkeypatch.setenv("PEER_READER_A1_MAX_BYTES", "2000")
    monkeypatch.setenv("PEER_READER_D1_MAX_BYTES", "2000")
    monkeypatch.delenv(outbound_guard.SANDBOX_PRIVATE_ENV, raising=False)


# --- the probe of a peer row's candidate address (operator) -------------------------------------------------------------

async def test_the_self_heal_probe_reads_the_status_inside_the_cap_and_names_a_refusal_over_it():
    before = _refused("peer_url_self_heal_probe")
    async with Server(_answer({"agent_cards": []})) as srv:
        assert await heal._probe_one({}, srv.url) == (srv.url, 200, None)       # a loopback peer is dialled: the address is the row's
    async with Server(_answer({"pad": SECRET_WORDS + "x" * 6000})) as srv:
        assert await heal._probe_one({}, srv.url) == (srv.url, None, "PeerAnswerRefused")
    assert _refused("peer_url_self_heal_probe") == before + 1


# --- the callbacks of a slash (operator: under an ACTIVE peer's base URL) -----------------------------------------------

class _Peers:
    """The ACTIVE peers' base addresses, as the query for them answers."""

    def __init__(self, *bases):
        self.bases = bases

    async def execute(self, query):
        return SimpleNamespace(all=lambda: [(b,) for b in self.bases])


async def test_the_decision_callback_is_delivered_on_a_2xx_and_a_refusal_names_no_word_of_the_answer():
    settlement = SimpleNamespace(callback_url="")
    async with Server(_answer({"ok": True})) as srv:
        settlement.callback_url = srv.url + "/cb"
        assert await fd._tell_origin(settlement, {"settlement_id": "s1"}, "approve", _Peers(srv.url)) == (True, "HTTP 200")
        assert srv.paths == ["/cb"]
    before = _refused("slash_callback_decision")
    async with Server(_answer({"pad": SECRET_WORDS + "y" * 6000})) as srv:
        settlement.callback_url = srv.url + "/cb"
        delivered, how = await fd._tell_origin(settlement, {"settlement_id": "s1"}, "approve", _Peers(srv.url))
    assert delivered is False and how == "it could not be reached: PeerAnswerRefused" and SECRET_WORDS not in how
    assert _refused("slash_callback_decision") == before + 1


# --- the peer probe of the topology page (operator, no redirect) --------------------------------------------------------

class _Db:
    def __init__(self, peer):
        self.peer = peer

    async def execute(self, query):
        return SimpleNamespace(scalar_one_or_none=lambda: self.peer)


async def test_the_peer_probe_reads_a_redirect_as_an_answer_and_never_follows_it():
    async def handler(path, writer, server):
        writer.write(raw("302 Found", {"Location": server.url + "/followed", "Content-Length": 0}))
        await writer.drain()
    async with Server(handler) as srv:
        out = await topo.peer_probe(1, _Db(SimpleNamespace(base_url=srv.url)))
    assert out["ok"] is True and out["status_code"] == 302 and out["url"].endswith("/health")
    assert srv.paths == ["/health"], "the Location was not followed, and the first answer that reads ok ends the probe"


async def test_the_peer_probe_over_the_cap_reads_as_unreachable_and_counts_each_candidate():
    before = _refused("peer_probe")
    async with Server(_answer({"pad": SECRET_WORDS + "z" * 6000})) as srv:
        out = await topo.peer_probe(1, _Db(SimpleNamespace(base_url=srv.url)))
    assert out["ok"] is False and out["error"] == "All probe endpoints unreachable" and SECRET_WORDS not in json.dumps(out)
    assert _refused("peer_probe") == before + 2             # /health and the base URL


# --- a trust entry's JWKS (guarded: an administrator's typed address, bound to no peer row) --------------------------------

def _public_name_on_loopback(monkeypatch):
    """The guard decides the name as it decides any name; the lookup answers a loopback address and loopback is let
    through for the stub only: the one seam in the guard's own decision."""
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))])
    monkeypatch.setattr(outbound_guard, "_refusal_here", lambda ip, allow_private=False: None)


async def test_a_jwks_inside_the_cap_is_read_and_one_over_it_is_a_failed_fetch_naming_no_word_of_it(monkeypatch):
    _public_name_on_loopback(monkeypatch)
    opv.clear_cache()
    jwks = {"keys": [{"kty": "OKP", "crv": "Ed25519", "x": "AAAA"}]}
    async with Server(_answer(jwks)) as srv:
        assert await opv.fetch_peer_jwks(f"http://{NAME}:{srv.port}/jwks") == jwks
    opv.clear_cache()
    before = _refused("oauth_peer_jwks")
    async with Server(_answer({"keys": [{"kty": "OKP", "x": SECRET_WORDS + "q" * 6000}]})) as srv:
        with pytest.raises(opv.PeerTokenError) as e:
            await opv.fetch_peer_jwks(f"http://{NAME}:{srv.port}/jwks")
    assert SECRET_WORDS not in str(e.value) and _refused("oauth_peer_jwks") == before + 1
    opv.clear_cache()


async def test_a_jwks_address_on_the_registrys_own_network_is_refused_by_the_guard_and_never_dialled():
    opv.clear_cache()
    labels = {"site": "oauth_peer_jwks", "reason": "loopback"}
    before = REGISTRY.get_sample_value("registry_outbound_refused_total", labels) or 0.0
    async with Server(_answer({"keys": [{"kty": "OKP", "x": "AAAA"}]})) as srv:
        with pytest.raises(opv.PeerTokenError):
            await opv.fetch_peer_jwks(srv.url + "/jwks")        # a typed address cannot make the registry read its own network
        assert srv.paths == []
    assert (REGISTRY.get_sample_value("registry_outbound_refused_total", labels) or 0.0) == before + 1
    opv.clear_cache()


# --- the trust bundle dial: bounded here, the address decision stays in _dial_checked ----------------------------------

async def test_the_bundle_client_bounds_the_answer_and_the_guard_still_sits_on_top_of_it(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.215.14", port))])
    served = []

    def handler(request):
        served.append(request.method)
        return httpx.Response(200, content=(SECRET_WORDS + "b" * 6000).encode())
    monkeypatch.setattr(ftm.peer_reader, "client", fakes.stand_in(handler))
    ok, err = await ftm.FrameTrustManager().probe_bundle_endpoint("https://bundle.example.org/bundle")
    assert ok is False and SECRET_WORDS not in (err or "") and "Connection failed" in err
    assert served == ["HEAD", "GET"], "the HEAD and the GET each reached the peer through the guard and were each refused at the cap"


async def test_the_bundle_client_is_the_operator_mode_reader_and_follows_no_redirect(monkeypatch):
    made = []
    monkeypatch.setattr(ftm.peer_reader, "client", fakes.stand_in(lambda request: httpx.Response(200), made))
    async with ftm._bundle_client(5) as c:
        assert isinstance(c, peer_reader.PeerClient) and c.follow_redirects is False
    assert made[0]["site"] == "frame_trust_bundle" and made[0]["cls"] == "D1" and made[0]["mode"] == "operator"
    assert made[0]["verify"] is False


# --- a peer's logo ----------------------------------------------------------------------------------------------------

async def test_a_compressed_logo_that_inflates_past_the_cap_is_refused_and_never_returned(monkeypatch):
    bomb = gzip.compress(b"\0" * 3_000_000)
    monkeypatch.setattr(rl.peer_reader, "client", fakes.stand_in(lambda r: httpx.Response(200, content=bomb, headers={"content-encoding": "gzip"})))
    with pytest.raises(ci.IconUnavailable) as e:
        await rl.fetch_from_peer(("https://p.example.org", {}, {}))
    assert e.value.reason in ("too_large", "unreachable")


# --- the finalize callback over real TLS (guarded) ----------------------------------------------------------------------

def _pki(tmp_path):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    def key():
        return ec.generate_private_key(ec.SECP256R1())

    def name(cn):
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    now = datetime.datetime.now(datetime.timezone.utc)

    def issue(subject_key, subject, issuer_key, issuer, *, ca=False, eku=None, san=None):
        b = (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer).public_key(subject_key.public_key())
             .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(minutes=5))
             .not_valid_after(now + datetime.timedelta(hours=1))
             .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True))
        b = b.add_extension(x509.SubjectKeyIdentifier.from_public_key(subject_key.public_key()), critical=False)
        b = b.add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_key.public_key()), critical=False)
        if ca:
            b = b.add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False,
                                              data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                              crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
        if eku:
            b = b.add_extension(x509.ExtendedKeyUsage([eku]), critical=False)
        if san:
            b = b.add_extension(x509.SubjectAlternativeName(san), critical=False)
        return b.sign(issuer_key, hashes.SHA256())

    def pem(path, obj, private=False):
        data = (obj.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                  serialization.NoEncryption()) if private else obj.public_bytes(serialization.Encoding.PEM))
        path.write_bytes(data)
        return str(path)
    ca_key, srv_key, cli_key = key(), key(), key()
    ca = issue(ca_key, name("finalize-test-ca"), ca_key, name("finalize-test-ca"), ca=True)
    srv = issue(srv_key, name("peer"), ca_key, name("finalize-test-ca"), eku=ExtendedKeyUsageOID.SERVER_AUTH,
                san=[x509.DNSName(NAME), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))])
    cli = issue(cli_key, name("client"), ca_key, name("finalize-test-ca"), eku=ExtendedKeyUsageOID.CLIENT_AUTH)
    return {"ca": pem(tmp_path / "ca.pem", ca), "srv_cert": pem(tmp_path / "srv.pem", srv),
            "srv_key": pem(tmp_path / "srv.key", srv_key, True), "cli_cert": pem(tmp_path / "cli.pem", cli),
            "cli_key": pem(tmp_path / "cli.key", cli_key, True)}


def _server_ctx(files, require_client_cert):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(files["srv_cert"], files["srv_key"])
    ctx.load_verify_locations(files["ca"])
    ctx.verify_mode = ssl.CERT_REQUIRED if require_client_cert else ssl.CERT_NONE
    return ctx


def _client_ctx(files):
    return ssl.create_default_context(cafile=files["ca"])


@pytest.fixture
def stub_peers(tmp_path, monkeypatch):
    """The guard decides the name finalize-peer.example.org as it decides any name (resolve, check, pin, SNI); the lookup
    answers a loopback address and loopback is let through for these stubs only: the one seam in the guard's own decision."""
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))])
    monkeypatch.setattr(outbound_guard, "_refusal_here", lambda ip, allow_private=False: None)
    return _pki(tmp_path)


def _legs(monkeypatch, files, mtls_port, public_port):
    legs = [("mtls", f"https://{NAME}:{mtls_port}/finalize", {"verify": _client_ctx(files), "cert": (files["cli_cert"], files["cli_key"])}),
            ("public", f"https://{NAME}:{public_port}/finalize", {"verify": _client_ctx(files)})]
    monkeypatch.setattr(fi, "_finalize_targets", lambda *a, **k: legs)


def _inv():
    return SimpleNamespace(id="inv-1", initiator_nonce="n" * 32, initiator_federation_endpoint_url=f"https://{NAME}:1")


async def test_an_answer_inside_the_cap_on_the_mtls_leg_completes_the_finalize_as_before(stub_peers, monkeypatch):
    files = stub_peers
    async with Server(_answer({"status": "completed"}), _server_ctx(files, True)) as mtls, \
            Server(_answer({"status": "never asked"}), _server_ctx(files, False)) as public:
        _legs(monkeypatch, files, mtls.port, public.port)
        ok, err, data = await fi._post_bilateral_finalize(_inv(), "PEM", "tp_fed_" + "a" * 64)
    assert (ok, err, data) == (True, "", {"status": "completed"})
    assert mtls.paths == ["/finalize"] and public.paths == []


async def test_an_answer_over_the_cap_fails_the_leg_and_the_next_leg_completes_it(stub_peers, monkeypatch, caplog):
    files = stub_peers
    before = _refused("frame_finalize_callback")
    async with Server(_answer({"pad": SECRET_WORDS + "m" * 6000}), _server_ctx(files, True)) as mtls, \
            Server(_answer({"status": "completed"}), _server_ctx(files, False)) as public:
        _legs(monkeypatch, files, mtls.port, public.port)
        ok, err, data = await fi._post_bilateral_finalize(_inv(), "PEM", None)
    assert (ok, err, data) == (True, "", {"status": "completed"})
    assert mtls.paths == ["/finalize"] and public.paths == ["/finalize"], "the mtls leg was asked first and refused; the public leg landed"
    assert _refused("frame_finalize_callback") == before + 1
    assert SECRET_WORDS not in caplog.text


async def test_an_answer_over_the_cap_on_every_leg_is_a_failed_finalize_naming_no_word_of_the_answer(stub_peers, monkeypatch, caplog):
    files = stub_peers
    before = _refused("frame_finalize_callback")
    body = {"pad": SECRET_WORDS + "n" * 6000}
    async with Server(_answer(body), _server_ctx(files, True)) as mtls, Server(_answer(body), _server_ctx(files, False)) as public:
        _legs(monkeypatch, files, mtls.port, public.port)
        ok, err, data = await fi._post_bilateral_finalize(_inv(), "PEM", None)
    assert ok is False and data is None and err.startswith("public leg error:") and SECRET_WORDS not in err
    assert SECRET_WORDS not in caplog.text and _refused("frame_finalize_callback") == before + 2


async def test_a_refusal_with_a_status_still_records_the_status_and_the_first_words_as_before(stub_peers, monkeypatch):
    files = stub_peers

    async def conflict(path, writer, server):
        body = b'{"detail": "nonce mismatch"}'
        writer.write(raw("409 Conflict", {"Content-Type": "application/json", "Content-Length": len(body)}, body))
        await writer.drain()
    async with Server(conflict, _server_ctx(files, True)) as mtls, Server(conflict, _server_ctx(files, False)) as public:
        _legs(monkeypatch, files, mtls.port, public.port)
        ok, err, data = await fi._post_bilateral_finalize(_inv(), "PEM", None)
    assert ok is False and err == 'public leg HTTP 409: {"detail": "nonce mismatch"}' and data is None


async def test_the_mtls_leg_presents_the_svid_pair_and_the_guard_pins_the_checked_address(stub_peers, monkeypatch):
    """The server REQUIRES a client certificate: the leg only lands when the pair the call site built reached the connection, and
    only when the TLS name was the URL's host (the guard connected to the checked address and kept the name in SNI)."""
    files = stub_peers
    async with Server(_answer({"status": "completed"}), _server_ctx(files, True)) as mtls, \
            Server(_answer({"status": "x"}), _server_ctx(files, False)) as public:
        legs = [("mtls", f"https://{NAME}:{mtls.port}/finalize", {"verify": _client_ctx(files)})]      # no pair
        monkeypatch.setattr(fi, "_finalize_targets", lambda *a, **k: legs)
        ok, err, _ = await fi._post_bilateral_finalize(_inv(), "PEM", None)
        assert ok is False and err.startswith("mtls leg error:") and mtls.paths == []
        _legs(monkeypatch, files, mtls.port, public.port)
        ok, err, data = await fi._post_bilateral_finalize(_inv(), "PEM", None)
    assert ok is True and mtls.paths == ["/finalize"]


async def test_a_finalize_address_the_guard_refuses_is_never_dialled(tmp_path, monkeypatch):
    """No seam this time: the address is a loopback one, as an invitation could declare it. Neither leg reaches the server."""
    files = _pki(tmp_path)
    async with Server(_answer({"status": "completed"}), _server_ctx(files, False)) as srv:
        legs = [("mtls", f"https://127.0.0.1:{srv.port}/finalize", {"verify": _client_ctx(files)}),
                ("public", f"https://localhost:{srv.port}/finalize", {"verify": _client_ctx(files)})]
        monkeypatch.setattr(fi, "_finalize_targets", lambda *a, **k: legs)
        before = REGISTRY.get_sample_value("registry_outbound_refused_total", {"site": "frame_finalize_callback", "reason": "loopback"}) or 0.0
        ok, err, data = await fi._post_bilateral_finalize(_inv(), "PEM", None)
    assert ok is False and data is None and "public leg error:" in err
    assert srv.paths == []
    assert (REGISTRY.get_sample_value("registry_outbound_refused_total", {"site": "frame_finalize_callback", "reason": "loopback"}) or 0.0) == before + 1
