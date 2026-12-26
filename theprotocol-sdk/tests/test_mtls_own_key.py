"""87-HK: a certificate for a key that stays the agent's, over real TLS: the registry is sent a certificate request."""
from __future__ import annotations

import asyncio
import os
import stat

import pytest
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa

from registry_tls import Registry, private_pem
from theprotocol import keys
from theprotocol.mtls import IronhandClient, IronhandError, IronhandUnavailableError
from theprotocol.proxy.identity import Identity
from theprotocol.proxy.plugins import Retry
from theprotocol.proxy.registry import RegistryClient


@pytest.fixture
def registry(tmp_path, monkeypatch):
    r = Registry(tmp_path / "registry")
    monkeypatch.setenv("SSL_CERT_FILE", r.root_file)
    yield r
    r.hold.set()
    r.close()


@pytest.fixture
def own():
    return ec.generate_private_key(ec.SECP256R1())


def identity(registry, tmp_path, **kw):
    return Identity(registry.url, "did:x", "client", "secret", mtls_dir=str(tmp_path / "certs"), **kw)


def on_disk(iron):
    return x509.load_pem_x509_certificate(open(iron.svid_path, "rb").read())


# ── the agent's own key ──────────────────────────────────────────────────────────────────────────────────────────────

async def test_the_registry_is_sent_a_request_and_never_sees_the_key(registry, tmp_path, own):
    iron = IronhandClient(registry.url, cert_dir=str(tmp_path / "certs"), private_key=private_pem(own))
    e = await iron.enroll("jwt")
    assert e.delivery == "inline" and e.has_files and e.spiffe_id == registry.name
    # the first request names nobody, because nobody has said the name yet: it is refused with the right one, and asked again
    first, second = (x509.load_pem_x509_csr(a["csr"].encode()) for a in registry.asked)
    assert len(first.extensions) == 0 and first.subject == second.subject == x509.Name([])
    assert [list(x.value) for x in second.extensions] == [[x509.UniformResourceIdentifier(registry.name)]]
    assert all(set(a) == {"csr"} and "PRIVATE" not in a["csr"] for a in registry.asked)
    assert on_disk(iron).public_key() == own.public_key()
    assert open(iron.key_path).read() == private_pem(own) and stat.S_IMODE(os.stat(iron.key_path).st_mode) == 0o600
    await iron.enroll("jwt")                            # a renewal reads the name off its certificate and asks once
    assert len(registry.asked) == 3 and len(registry.issued) == 2
    again = IronhandClient(registry.url, cert_dir=str(tmp_path / "certs"), private_key=private_pem(own))
    await again.enroll("jwt")                           # and so does the next start
    assert len(registry.asked) == 4


@pytest.mark.parametrize("answer,said", [
    (lambda a: a, "it made a key pair of its own"),                         # an older release reads no request: it sends a key pair
    (lambda a: {**a, "delivery": "workload_api", "svid": None}, "it sent the agent to the host's SPIRE agent"),     # and this to an agent on its own host
])
async def test_an_older_registry_is_named_as_one_and_nothing_is_written(registry, tmp_path, own, answer, said):
    registry.takes_requests, registry.alter = False, answer
    iron = IronhandClient(registry.url, cert_dir=str(tmp_path / "certs"), private_key=private_pem(own))
    with pytest.raises(IronhandUnavailableError, match=f"does not take a certificate request: {said}.*. Nothing was written. Its release has to be V0688") as e:
        await iron.enroll("jwt")
    assert e.value.delivery == "no_request" and not (tmp_path / "certs").exists() and iron.last_enrollment is None
    task = iron.start_auto_rotate("jwt", check_interval=0.01)
    with pytest.raises(IronhandUnavailableError):       # a settled answer: it is not asked for again and again
        await asyncio.wait_for(task, 5)


async def test_a_certificate_that_is_not_for_our_key_and_our_name_is_written_nowhere(registry, tmp_path, own):
    iron = IronhandClient(registry.url, cert_dir=str(tmp_path / "certs"), private_key=private_pem(own))
    other = ec.generate_private_key(ec.SECP256R1()).public_key()

    def svid(**kw):
        return lambda answer: {**answer, "svid": {**answer["svid"], **kw}}
    for alter, said in ((svid(svid_pem=registry.ca.issue(other, uris=[registry.name])), "made a key pair of its own"),
                        (svid(key_pem=private_pem(own)), "made a key pair of its own"),
                        (svid(svid_pem=registry.ca.issue(own.public_key(), uris=["spiffe://frame.example.org/agent/another"])), "the certificate is for"),
                        (svid(svid_pem="nothing"), "no certificate that can be read"),
                        (lambda a: {**a, "delivery": "courier", "svid": None}, "It answered with delivery courier")):
        registry.alter = alter
        with pytest.raises((IronhandUnavailableError, IronhandError), match=said):
            await iron.enroll("jwt")
        assert not (tmp_path / "certs").exists(), said
    registry.alter = lambda a: a
    assert (await iron.enroll("jwt")).has_files


async def test_a_name_the_registry_keeps_refusing_is_asked_for_twice_and_no_more(registry, tmp_path, own, monkeypatch):
    iron = IronhandClient(registry.url, cert_dir=str(tmp_path / "certs"), private_key=private_pem(own))
    real = iron._request_for
    monkeypatch.setattr(iron, "_request_for", lambda name: real("spiffe://frame.example.org/agent/another"))
    with pytest.raises(IronhandError, match="does not name this agent"):
        await iron.enroll("jwt")
    assert len(registry.asked) == 2


@pytest.mark.parametrize("make", [ed25519.Ed25519PrivateKey.generate, lambda: rsa.generate_private_key(65537, 2048)], ids=["Ed25519", "RSA"])
async def test_only_a_p256_key_makes_a_request(registry, tmp_path, make):
    iron = IronhandClient(registry.url, cert_dir=str(tmp_path / "certs"), private_key=private_pem(make()))
    with pytest.raises(keys.KeyUnavailable, match="an agent's certificate is for a P-256 key"):
        await iron.enroll("jwt")
    assert registry.asked == []


async def test_a_key_under_a_password_stays_under_it_on_the_disk(registry, tmp_path, own):
    from cryptography.hazmat.primitives import serialization as s
    sealed = own.private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.BestAvailableEncryption(b"for this key")).decode()
    who = identity(registry, tmp_path, private_key=sealed, key_password="for this key")
    await who.ensure_svid()
    assert "ENCRYPTED" in open(who.client_cert()[1]).read()
    client = RegistryClient(who)
    await client.call("GET", "/call")
    assert registry.calls("/call")[0].public_key() == own.public_key()
    await client.aclose()
    assert sealed in who.secrets() and "for this key" in who.secrets()


# ── the calls after a renewal ────────────────────────────────────────────────────────────────────────────────────────

async def test_after_a_renewal_the_calls_come_with_the_new_certificate(registry, tmp_path, own):
    who = identity(registry, tmp_path, private_key=private_pem(own))
    client = RegistryClient(who)
    for n in range(3):
        await who.iron.enroll(await who.token())
        assert (await client.call("GET", f"/call/{n}")).status_code == 200
        assert (await client.call("GET", f"/call/{n}")).status_code == 200
        assert [c.serial_number for c in registry.calls(f"/call/{n}")] == [registry.issued[n].serial_number] * 2
    await client.aclose()


async def test_a_key_that_cannot_be_used_now_is_a_retry_with_its_reason(registry, tmp_path, own, monkeypatch):
    who = identity(registry, tmp_path, private_key=private_pem(own))
    await who.ensure_svid()
    client = RegistryClient(who)

    def away(*a, **k):
        raise keys.KeyUnavailable("no TPM answers here")
    monkeypatch.setattr("theprotocol.proxy.registry.load_cert_chain", away)
    with pytest.raises(Retry, match="the proxy's certificate cannot be used now: no TPM answers here"):
        await client.call("GET", "/call")
    monkeypatch.undo()
    monkeypatch.setenv("SSL_CERT_FILE", registry.root_file)
    assert (await client.call("GET", "/call")).status_code == 200
    await client.aclose()
