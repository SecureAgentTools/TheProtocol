"""V0688 87-KS: what an agent's own key signs for its registry (theprotocol.own_key): the sign-in, the proof the key is handed over
with, and the registry's time, read from the one refusal that names it."""
from __future__ import annotations

import base64
import json
import time

import httpx
import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from registry_tls import private_pem, refusal
from theprotocol import keys, own_key

DID, HERE = "did:theprotocol:registry.test:5b1e0c7a", "https://registry.test"


def a_key(number=None):
    """(the private key, as theprotocol.keys opens it); `number` makes the same one each time."""
    private = ec.derive_private_key(number, ec.SECP256R1()) if number else ec.generate_private_key(ec.SECP256R1())
    return private, keys.open_key(private_pem(private))


def unpadded(part):
    raw = base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))
    assert base64.urlsafe_b64encode(raw).rstrip(b"=").decode() == part
    return raw


def parts(statement, private):
    """(header, claims) of a compact JWS that this key signed."""
    head, body, tail = statement.split(".")
    signature = unpadded(tail)
    assert len(signature) == 64
    der = encode_dss_signature(int.from_bytes(signature[:32], "big"), int.from_bytes(signature[32:], "big"))
    private.public_key().verify(der, f"{head}.{body}".encode(), ec.ECDSA(hashes.SHA256()))
    return json.loads(unpadded(head)), json.loads(unpadded(body))


def test_the_sign_in_is_a_form_with_one_signed_statement():
    private, key = a_key()
    form = own_key.sign_in(key, registry=HERE + "/", agent=DID, at=1_766_250_000.9)
    assert set(form) == {"grant_type", "client_assertion_type", "client_assertion"}
    assert form["grant_type"] == "client_credentials"
    assert form["client_assertion_type"] == "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
    header, claims = parts(form["client_assertion"], private)
    assert header == {"alg": "ES256", "typ": "JWT", "kid": own_key.key_id(key)}
    assert len(claims.pop("jti")) >= 32
    assert claims == {"iss": DID, "sub": DID, "aud": "https://registry.test/api/v1/auth/agent/token", "iat": 1_766_250_000,
                      "exp": 1_766_250_120}
    with pytest.raises(InvalidSignature):
        parts(form["client_assertion"], a_key()[0])


def test_each_statement_has_an_id_of_its_own_and_the_time_it_is_made_at():
    private, key = a_key()
    before = int(time.time())
    made = [parts(own_key.sign_in(key, registry=HERE, agent="agent-1234")["client_assertion"], private)[1] for _ in range(2)]
    assert made[0]["jti"] != made[1]["jti"]
    assert all(before <= c["iat"] <= time.time() and c["exp"] - c["iat"] == own_key.LIFE and c["sub"] == "agent-1234" for c in made)


def test_the_proof_carries_the_public_half_alone_and_is_for_the_hand_over():
    number = next(n for n in range(1, 5000) if ec.derive_private_key(n, ec.SECP256R1()).public_key().public_numbers().x < 1 << 248)
    private, key = a_key(number)                        # its x begins with a zero byte, which is written too
    header, claims = parts(own_key.proof(key, registry=HERE, agent=DID, at=1_766_250_000), private)
    assert (header["alg"], header["typ"], set(header)) == ("ES256", "own-key+jwt", {"alg", "typ", "jwk"})
    assert claims["aud"] == "https://registry.test/api/v1/agent/own-key" and claims["iss"] == claims["sub"] == DID
    jwk, numbers = header["jwk"], private.public_key().public_numbers()
    assert set(jwk) == {"kty", "crv", "x", "y"} and (jwk["kty"], jwk["crv"]) == ("EC", "P-256")
    assert [len(unpadded(jwk[half])) for half in "xy"] == [32, 32]
    assert [int.from_bytes(unpadded(jwk[half]), "big") for half in "xy"] == [numbers.x, numbers.y]


def test_a_keys_id_is_the_one_the_agents_page_shows():      # what a registry names this key by
    assert own_key.key_id(a_key(1)[1]) == "5baff89de7de5c1d"


@pytest.mark.parametrize("written,address", [
    ("https://registry.test", "https://registry.test"),
    (" HTTPS://Registry.TEST:443/ ", "https://registry.test"),
    ("http://localhost:80", "http://localhost"),
    ("http://127.0.0.1:8150", "http://127.0.0.1:8150"),
    ("https://registry.test:8443/", "https://registry.test:8443"),
    ("http://registry.test:443", "http://registry.test:443"),
    ("https://host.test/a/registry/", "https://host.test/a/registry"),
    ("https://[2001:DB8::1]:8443", "https://[2001:db8::1]:8443"),
])
def test_an_address_is_written_one_way(written, address):
    assert own_key.address(written) == address
    private, key = a_key()
    assert parts(own_key.sign_in(key, registry=written, agent=DID)["client_assertion"], private)[1]["aud"] == address + own_key.SIGN_IN


@pytest.mark.parametrize("written", ["", "registry.test", "ftp://registry.test", "https://", "https://registry.test:http"])
def test_what_is_no_address_is_not_signed_for(written):
    _, key = a_key()
    for made in (lambda: own_key.address(written), lambda: own_key.sign_in(key, registry=written, agent=DID),
                 lambda: own_key.proof(key, registry=written, agent=DID)):
        with pytest.raises(ValueError):
            made()


def test_the_registrys_time_is_read_from_the_refusal_that_names_it(monkeypatch, request):
    monkeypatch.setenv("TZ", "Asia/Tokyo")              # the registry says UTC, wherever this box stands
    time.tzset()
    request.addfinalizer(lambda: (monkeypatch.undo(), time.tzset()))

    def told(kind="signed_request_time", **context):
        return own_key.registry_time(httpx.Response(401, json=refusal("/", "The time of the signed request is refused.", kind, context, status=401)))
    assert told(registry_time="2026-12-20T17:32:31Z") == 1_797_787_951.0
    assert told("signed_request_address", registry_time="2026-12-20T17:32:31Z") is None
    for no_time in ({}, {"registry_time": None}, {"registry_time": "soon"}, {"registry_time": 1_797_787_951}):
        assert told(**no_time) is None
    for answer in (httpx.Response(200, json={"access_token": "t"}), httpx.Response(502, text="<html>Bad Gateway</html>"),
                   httpx.Response(401, json={"detail": "Invalid client credentials"}), httpx.Response(401, json=["no"]),
                   httpx.Response(422, json={"error": "signed_request_time"})):
        assert own_key.registry_time(answer) is None


@pytest.mark.parametrize("other", [ed25519.Ed25519PrivateKey.generate, lambda: rsa.generate_private_key(65537, 2048)], ids=["Ed25519", "RSA"])
def test_another_kind_of_key_is_no_agents_own(other):
    pem = other().private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    key = keys.open_key(pem)
    for made in (own_key.sign_in, own_key.proof):
        with pytest.raises(keys.KeyUnavailable, match="an agent's own key is a P-256 key"):
            made(key, registry=HERE, agent=DID)
