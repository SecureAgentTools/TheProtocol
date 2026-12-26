"""V0688 ANP-KEY: the proof a request carries (services/anp_request_proof) and what a DID document must say for the key to count
(services/anp_did_document). Every refusal has a test that goes through it, and each guard a case that fails without it.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json

import pytest

from agentvault_registry.services import anp_did_document as docs
from agentvault_registry.services import anp_request_proof as rp
from agentvault_registry.services.anp_refusal import AnpRefused
from agentvault_registry.services.did_document_fetch import parse_wba_name
from tests import _anp_support as support

TARGET = "https://registry.example.test/api/v1/anp/register"
NETLOC = "registry.example.test"
DID = "did:wba:did.example.test:agents:one"
KEY_ID = DID + "#key-1"
KEY = support.Ed25519PrivateKey.generate()
OTHER = support.Ed25519PrivateKey.generate()


def run(coro):
    return asyncio.run(coro)


def signed(**kw):
    kw.setdefault("target_uri", TARGET)
    return support.sign_request(kw.pop("key", KEY), kw.pop("key_id", KEY_ID), **kw)


def parse(headers, body=b"", now=None):
    return rp.parse_request_proof(signature_input=[headers["Signature-Input"]] if "Signature-Input" in headers else [],
                                  signature=[headers["Signature"]] if "Signature" in headers else [],
                                  digest=[headers["Content-Digest"]] if "Content-Digest" in headers else [], body=body, now=now)


def holds(proof, key=KEY, target=TARGET, method="POST"):
    return rp.signature_holds(proof, support.public_bytes(key), method=method, targets=[(target, target.split("/", 3)[2])])


def refused(call, status):
    with pytest.raises(AnpRefused) as caught:
        call()
    assert caught.value.status == status, (caught.value.status, caught.value.sentence)
    return caught.value.sentence


# ── the signature ─────────────────────────────────────────────────────────────────────────────────────────

def test_a_request_signed_the_way_the_reference_library_writes_it_is_read_and_holds():
    proof = parse(signed())
    assert (proof.did, proof.key_id, proof.label, len(proof.nonce)) == (DID, KEY_ID, "sig1", 32)
    assert proof.components == ("@method", "@target-uri", "@authority")
    assert holds(proof) is True


def test_the_minimum_the_spec_names_is_taken_and_so_is_a_body_with_its_digest():
    assert holds(parse(signed(authority=False))) is True
    body = b'{"name": "one"}'
    headers = signed(body=body)
    proof = parse(headers, body)
    assert proof.components[-1] == "content-digest" and proof.digest == headers["Content-Digest"] and holds(proof) is True


def test_a_signature_by_another_key_or_for_another_request_does_not_hold():
    proof = parse(signed())
    assert holds(proof, key=OTHER) is False
    assert holds(proof, target="https://other.example.test/api/v1/anp/register") is False     # signed for another registry
    assert holds(proof, target=TARGET + "?x=1") is False and holds(proof, target=TARGET.replace("register", "other")) is False
    assert holds(proof, method="GET") is False
    assert holds(proof, target=TARGET.replace("https", "http")) is False
    assert rp.signature_holds(proof, b"short", method="POST", targets=[(TARGET, NETLOC)]) is False


def test_the_registry_tries_each_address_it_names_for_itself_and_no_other():
    proof = parse(signed())
    both = [("https://api.example.test/api/v1/anp/register", "api.example.test"), (TARGET, NETLOC)]
    assert rp.signature_holds(proof, support.public_bytes(KEY), method="POST", targets=both) is True
    assert rp.signature_holds(proof, support.public_bytes(KEY), method="POST", targets=both[:1]) is False
    assert rp.signature_holds(proof, support.public_bytes(KEY), method="POST", targets=[]) is False


def test_a_changed_parameter_breaks_the_signature_because_the_parameters_are_signed_as_sent():
    headers = signed()
    proof = parse(headers)
    moved = headers["Signature-Input"].replace(f"created={proof.created}", f"created={proof.created + 1}")
    assert moved != headers["Signature-Input"] and holds(parse({**headers, "Signature-Input": moved})) is False
    assert holds(parse({**headers, "Signature-Input": headers["Signature-Input"].replace("#key-1", "#key-2")})) is False


# ── the body ──────────────────────────────────────────────────────────────────────────────────────────────

def test_a_body_needs_its_digest_and_the_digest_must_be_the_bodys():
    body = b'{"name": "one"}'
    headers = signed(body=body)
    refused(lambda: parse(headers, body + b" "), 401)                                         # the body changed after signing
    refused(lambda: parse({k: v for k, v in headers.items() if k != "Content-Digest"}, body), 401)
    refused(lambda: parse({**headers, "Content-Digest": "sha-512=:" + "A" * 86 + "==:"}, body), 401)
    refused(lambda: parse({**headers, "Content-Digest": headers["Content-Digest"] + ", " + headers["Content-Digest"]}, body), 401)


def test_the_digest_is_covered_exactly_when_there_is_a_body():
    body = b"{}"
    refused(lambda: parse(signed(), body), 400)                                               # a body the signature does not cover
    refused(lambda: parse(signed(components=["@method", "@target-uri", "content-digest"]), b""), 400)   # a digest covered with no body


# ── the time ──────────────────────────────────────────────────────────────────────────────────────────────

def test_the_time_window_holds_at_its_edges():
    now = 1_800_000_000
    parse(signed(created=now - 120, expires=now + 100), now=now)                                # exactly 120 s old
    parse(signed(created=now + 30, expires=now + 100), now=now)                                 # exactly 30 s ahead
    parse(signed(created=now, expires=now + 300), now=now)                                      # five minutes
    parse(signed(created=now - 10, expires=now), now=now)                                       # expires now
    refused(lambda: parse(signed(created=now - 121, expires=now + 100), now=now), 401)
    refused(lambda: parse(signed(created=now + 31, expires=now + 100), now=now), 401)
    refused(lambda: parse(signed(created=now, expires=now + 301), now=now), 401)
    refused(lambda: parse(signed(created=now - 10, expires=now - 1), now=now), 401)
    refused(lambda: parse(signed(created=now, expires=now - 5), now=now), 401)


# ── the shape ─────────────────────────────────────────────────────────────────────────────────────────────

def test_no_signature_is_a_401_and_two_signatures_a_400():
    refused(lambda: rp.parse_request_proof(signature_input=[], signature=[], digest=[], body=b""), 401)
    headers = signed()
    refused(lambda: rp.parse_request_proof(signature_input=[headers["Signature-Input"]], signature=[], digest=[], body=b""), 401)
    refused(lambda: rp.parse_request_proof(signature_input=[headers["Signature-Input"]] * 2, signature=[headers["Signature"]], digest=[], body=b""), 400)
    refused(lambda: rp.parse_request_proof(signature_input=[headers["Signature-Input"]], signature=[headers["Signature"]] * 2, digest=[], body=b""), 400)
    other = signed(label="sig2")
    both = headers["Signature-Input"] + ", " + other["Signature-Input"]
    refused(lambda: rp.parse_request_proof(signature_input=[both], signature=[headers["Signature"] + ", " + other["Signature"]], digest=[], body=b""), 400)


@pytest.mark.parametrize("make", [
    lambda: signed(components=["@method", "@target-uri", "content-type"]),                  # a header this registry does not ask for
    lambda: signed(components=["@method", "@target-uri", "@method"]),                       # a component twice
    lambda: signed(components=["@target-uri", "@authority"]),                               # no @method
    lambda: signed(components=["@method", "@authority"]),                                   # no @target-uri
    lambda: signed(components=[]),
    lambda: signed(extra_params=';tag="x"'),                                                # a parameter nobody asked for
    lambda: signed(extra_params=';alg="rsa-pss-sha512"'),                                   # another algorithm
    lambda: signed(extra_params=';alg="ecdsa-p256-sha256"'),
    lambda: signed(extra_params=";created=1"),                                              # a parameter twice
    lambda: signed(extra_params=";flag"),                                                   # a bare parameter
    lambda: signed(extra_params=";sf=:AAAA:"),
    lambda: signed(nonce="short"),
    lambda: signed(nonce="a" * 65),
    lambda: signed(nonce="n" * 15 + "!"),
    lambda: signed(key_id=DID),                                                             # no fragment
    lambda: signed(key_id=DID + "#a#b"),
    lambda: signed(key_id="https://example.test/key#1"),
    lambda: signed(key_id="x"),
])
def test_a_signature_header_in_another_shape_is_refused(make):
    refused(lambda: parse(make()), 400)


def test_an_alg_of_ed25519_is_taken():
    assert parse(signed(extra_params=';alg="ed25519"')).did == DID


def test_a_signature_that_is_not_one_64_byte_signature_is_refused():
    headers = signed()
    label = headers["Signature"].split("=", 1)[0]
    for bad in (f"{label}=:{base64.b64encode(b'x' * 63).decode()}:", f"{label}=:{base64.b64encode(b'x' * 65).decode()}:", f"{label}=:!!!:",
                f"{label}=" + headers["Signature"].split("=", 1)[1][1:-1], "sig9=" + headers["Signature"].split("=", 1)[1], ":x:"):
        refused(lambda: parse({**headers, "Signature": bad}), 400)


def test_times_and_strings_must_be_written_as_what_they_are():
    headers = signed()
    quoted = headers["Signature-Input"].replace("created=", 'created="').replace(";expires", '";expires')
    refused(lambda: parse({**headers, "Signature-Input": quoted}), 400)
    refused(lambda: parse({**headers, "Signature-Input": headers["Signature-Input"].replace(';nonce="', ";nonce=")}), 400)


# ── a request is taken once ───────────────────────────────────────────────────────────────────────────────

class Store:
    def __init__(self):
        self.kept = {}

    async def set(self, key, value, nx=False, ex=None):
        if nx and key in self.kept:
            return None
        self.kept[key] = (value, ex)
        return True


def test_a_nonce_is_taken_once_per_key_and_kept_ten_minutes(monkeypatch):
    store = Store()

    async def have():
        return store
    monkeypatch.setattr(rp, "_redis", have)
    run(rp.claim_nonce(KEY_ID, "n" * 20))
    run(rp.claim_nonce(DID + "#key-2", "n" * 20))                                              # the same number under another key is another
    run(rp.claim_nonce(KEY_ID, "m" * 20))
    assert refused(lambda: run(rp.claim_nonce(KEY_ID, "n" * 20)), 401)
    assert {v[1] for v in store.kept.values()} == {600}


def test_without_a_store_nothing_is_taken(monkeypatch):
    async def none():
        return None

    class Broken:
        async def set(self, *a, **k):
            raise ConnectionError("down")

    async def broken():
        return Broken()
    monkeypatch.setattr(rp, "_redis", none)
    refused(lambda: run(rp.claim_nonce(KEY_ID, "n" * 20)), 503)
    monkeypatch.setattr(rp, "_redis", broken)
    refused(lambda: run(rp.claim_nonce(KEY_ID, "n" * 20)), 503)


# ── the document ──────────────────────────────────────────────────────────────────────────────────────────

NAME = parse_wba_name(DID)


def doc(**kw):
    return support.did_document(DID, KEY, **kw)


def test_a_document_is_read_as_plain_json_and_a_second_key_or_a_bad_value_refuses_it():
    for raw in (b'{"a":1,"a":2}', b'{"a":NaN}', b'{"a":Infinity}', b"[]", b'"x"', b"\xff\xfe", b"", b"{", b"[" * 200000, b'{"a":' * 5000):
        refused(lambda: docs.parse_document(raw), 422)
    assert docs.parse_document(json.dumps(doc()).encode())["id"] == DID


def test_the_document_must_carry_the_name_the_context_and_no_deactivation():
    docs.check_document(doc(), NAME)
    for bad in ({**doc(), "id": DID + "x"}, {**doc(), "id": "did:wba:did.example.test:agents:two"}, {k: v for k, v in doc().items() if k != "id"},
                {**doc(), "deactivated": True}, {**doc(), "deactivated": "true"}, {k: v for k, v in doc().items() if k != "@context"},
                {**doc(), "@context": ["https://example.test/other"]}, {**doc(), "@context": [{"@vocab": "https://example.test/"}]},
                {**doc(), "@context": "https://example.test/other"}, {**doc(), "@context": ["https://www.w3.org/ns/did/v1"] * 20}):
        refused(lambda: docs.check_document(bad, NAME), 422)
    docs.check_document({**doc(), "deactivated": False, "@context": "https://www.w3.org/ns/did/v1"}, NAME)


def test_the_key_of_the_request_is_a_method_of_the_document_listed_for_authentication():
    got = docs.key_from_document(doc(), NAME, KEY_ID)
    assert got.public_bytes == support.public_bytes(KEY) and got.jwk == {"kty": "OKP", "crv": "Ed25519", "x": support.b64url(support.public_bytes(KEY))}
    assert docs.key_from_document(doc(form="jwk"), NAME, KEY_ID).public_bytes == support.public_bytes(KEY)
    relative = {**doc(), "authentication": ["#key-1"]}
    assert docs.key_from_document(relative, NAME, KEY_ID).public_bytes == support.public_bytes(KEY)
    embedded = doc()
    embedded["authentication"] = [embedded["verificationMethod"].pop()]
    assert docs.key_from_document(embedded, NAME, KEY_ID).public_bytes == support.public_bytes(KEY)


def test_a_key_that_is_not_listed_for_authentication_or_not_the_names_is_refused():
    only_listed = {**doc(), "authentication": []}
    refused(lambda: docs.key_from_document(only_listed, NAME, KEY_ID), 401)                  # a method of the document, but not for authentication
    assertion_only = {**doc(), "authentication": [], "assertionMethod": [KEY_ID]}
    refused(lambda: docs.key_from_document(assertion_only, NAME, KEY_ID), 401)
    refused(lambda: docs.key_from_document(doc(), NAME, DID + "#other"), 401)
    refused(lambda: docs.key_from_document({**doc(), "authentication": None}, NAME, KEY_ID), 401)
    foreign = doc()
    foreign["verificationMethod"][0]["controller"] = "did:wba:other.example.test:agents:one"
    refused(lambda: docs.key_from_document(foreign, NAME, KEY_ID), 401)
    no_controller = doc()
    del no_controller["verificationMethod"][0]["controller"]
    refused(lambda: docs.key_from_document(no_controller, NAME, KEY_ID), 401)
    dangling = {**doc(), "verificationMethod": []}
    refused(lambda: docs.key_from_document(dangling, NAME, KEY_ID), 401)


def test_only_an_ed25519_key_in_one_plain_form_is_read():
    def with_method(**changes):
        d = doc()
        d["verificationMethod"][0].update(changes)
        return d
    secp = "z" + support.b58encode(b"\xe7\x01" + b"\x02" + bytes(32))
    for bad in (with_method(publicKeyMultibase=secp),                                           # secp256k1 (the optional k1_ extension)
                with_method(publicKeyMultibase="z" + support.b58encode(b"\xed\x01" + bytes(31))),
                with_method(publicKeyMultibase="u" + support.b58encode(b"\xed\x01" + bytes(32))),
                with_method(publicKeyMultibase="z0OIl"),
                with_method(type="RsaVerificationKey2018"),
                with_method(publicKeyJwk={"kty": "OKP", "crv": "Ed25519", "x": support.b64url(bytes(32))}),            # two forms at once
                with_method(type="Ed25519VerificationKey2018", publicKeyMultibase=None, publicKeyJwk={"kty": "OKP", "crv": "Ed25519", "x": "AAAA"}),
                with_method(type="JsonWebKey", publicKeyMultibase=None, publicKeyJwk={"kty": "EC", "crv": "secp256k1", "x": "AA", "y": "AA"}),
                with_method(type="JsonWebKey", publicKeyMultibase=None, publicKeyJwk={"kty": "RSA", "n": "AA", "e": "AQAB"}),
                with_method(type="JsonWebKey", publicKeyMultibase=None, publicKeyJwk={"kty": "OKP", "crv": "Ed25519", "x": support.b64url(support.public_bytes(KEY)),
                                                                                       "d": support.b64url(bytes(32))}),   # a private key published
                with_method(type="JsonWebKey", publicKeyMultibase=None, publicKeyJwk={"kty": "OKP", "crv": "X25519", "x": support.b64url(bytes(32))}),
                with_method(publicKeyMultibase=None)):
        refused(lambda: docs.key_from_document(bad, NAME, KEY_ID), 422)


# ── the e1_ name: a key bound by its fingerprint, and a document that proves it ─────────────────────────────

E1 = support.e1_did("did.example.test", ["user", "alice"], KEY)
E1_NAME = parse_wba_name(E1)
E1_KEY_ID = E1 + "#key-1"


def e1_doc(**kw):
    return support.with_proof(support.did_document(E1, KEY, **kw), KEY)


def bound(document, key_id=E1_KEY_ID, name=E1_NAME):
    docs.verify_binding(document, name, docs.key_from_document(document, name, key_id))


def test_an_e1_name_is_bound_to_a_key_and_its_document_proves_it():
    bound(e1_doc())
    bound(e1_doc(form="jwk"))
    bound(support.with_proof(support.did_document(E1, KEY, extra_field={"a": [1, "é", None, True]}), KEY))
    bound(support.with_proof({**support.did_document(E1, KEY), "service": [{"id": E1 + "#a", "type": "X", "serviceEndpoint": "https://x.example.test"}]}, KEY))


def test_the_proof_value_is_read_in_the_two_forms_it_is_written_in_and_each_is_checked_the_way_its_form_says():
    bound(support.with_proof(support.did_document(E1, KEY), KEY, form="multibase"))               # ANP-03: z + base58-btc, the context in the options
    bound(support.with_proof(support.did_document(E1, KEY), KEY, form="legacy"))                  # the reference library today: base64url, no context
    legacy = support.with_proof(support.did_document(E1, KEY), KEY, form="legacy")
    # the form is told by how the value is written, and the input is that form's: a value written in one form over the input of the other does not verify
    refused(lambda: bound(support.with_proof(support.did_document(E1, KEY), KEY, form="legacy", written="multibase")), 422)
    refused(lambda: bound(support.with_proof(support.did_document(E1, KEY), KEY, form="multibase", written="legacy")), 422)
    value = legacy["proof"]["proofValue"]
    assert len(value) == 86
    for bad in (value[:-1], value + "A", value + "==", value[:40] + "+" + value[41:], value[:40] + "/" + value[41:], value[:40] + "!" + value[41:], "", "A" * 86 + "\n"):
        refused(lambda: bound({**legacy, "proof": {**legacy["proof"], "proofValue": bad}}), 422)
    refused(lambda: bound({**legacy, "proof": {**legacy["proof"], "proofValue": 12}}), 422)
    refused(lambda: bound({**legacy, "proof": {**legacy["proof"], "proofValue": ["a"]}}), 422)


def test_a_key_that_is_not_the_one_the_name_is_bound_to_is_refused_even_when_it_signs_everything():
    mine = support.did_document(E1, OTHER)                                                       # the name's document with another key in it
    refused(lambda: bound(support.with_proof(mine, OTHER)), 401)
    refused(lambda: bound(e1_doc(), name=parse_wba_name(support.e1_did("did.example.test", ["user", "alice"], OTHER))), 401)


def test_the_proof_must_be_there_be_the_kind_asked_for_and_verify_over_the_whole_document():
    good = e1_doc()
    refused(lambda: bound({k: v for k, v in good.items() if k != "proof"}), 422)
    refused(lambda: bound({**good, "proof": "x"}), 422)
    for change in ({"type": "Ed25519Signature2020"}, {"cryptosuite": "eddsa-rdfc-2022"}, {"proofPurpose": "authentication"},
                   {"verificationMethod": E1 + "#other"}, {"proofValue": "u" + good["proof"]["proofValue"][1:]}, {"proofValue": "z"},
                   {"proofValue": "z" + support.b58encode(bytes(64))}, {"proofValue": "z0OIl"}):
        refused(lambda: bound({**good, "proof": {**good["proof"], **change}}), 422)
    tampered = json.loads(json.dumps(good))
    tampered["verificationMethod"][0]["controller"] = E1
    tampered["service"] = [{"id": E1 + "#x", "type": "X", "serviceEndpoint": "https://elsewhere.example.test"}]
    refused(lambda: bound(tampered), 422)                                                         # a change after the signing is not covered by it
    other_options = json.loads(json.dumps(good))
    other_options["proof"]["created"] = "2026-01-01T00:00:00Z"
    refused(lambda: bound(other_options), 422)                                                    # nor a change of the proof's own options
    not_asserting = support.did_document(E1, KEY)
    not_asserting["assertionMethod"] = []
    refused(lambda: bound(support.with_proof(not_asserting, KEY)), 422)


def test_a_proof_that_names_another_method_than_the_signing_key_is_refused_though_it_verifies_under_the_key():
    document = support.did_document(E1, KEY)
    document["verificationMethod"].append({"id": E1 + "#key-2", "type": "Multikey", "controller": E1, "publicKeyMultibase": support.multikey(OTHER)})
    document["assertionMethod"].append(E1 + "#key-2")
    named_other = support.with_proof(document, KEY, method=E1 + "#key-2")                          # signed by KEY, over options that name key-2
    refused(lambda: bound(named_other), 422)
    bound(support.with_proof(document, KEY, method=E1 + "#key-1"))


def test_a_proof_signed_by_another_key_does_not_verify():
    document = support.did_document(E1, KEY)
    forged = support.with_proof(document, OTHER)
    refused(lambda: bound(forged), 422)


def test_a_name_that_binds_no_key_needs_no_proof():
    for did in (DID, "did:wba:did.example.test"):
        name = parse_wba_name(did)
        document = support.did_document(did, KEY)
        docs.verify_binding(document, name, docs.key_from_document(document, name, did + "#key-1"))


# ── canonical JSON (RFC 8785) ─────────────────────────────────────────────────────────────────────────────

def test_canonical_json_sorts_keys_as_utf_16_and_writes_what_the_rfc_writes():
    assert docs.canonical_json({"b": 2, "a": [1, "x", None, True, False], "": {}}) == b'{"":{},"a":[1,"x",null,true,false],"b":2}'
    assert docs.canonical_json({"\ufb33": 1, "\U0001F600": 2}) == '{"\U0001F600":2,"\ufb33":1}'.encode()     # code point order would put the emoji last
    assert docs.canonical_json("\u0001\u001f\"\\\n\u2028\u00e9") == b'"\\u0001\\u001f\\"\\\\\\n\xe2\x80\xa8\xc3\xa9"'
    assert docs.canonical_json(-7) == b"-7" and docs.canonical_json(2 ** 53 - 1) == str(2 ** 53 - 1).encode()
    for bad in (1.5, 2 ** 53, float("nan"), {1: 2}, {"a": b"x"}, "\ud800", [[[[]]]] * 0 or ("x",), {"a": object()}):
        with pytest.raises((ValueError, TypeError, AttributeError)):
            docs.canonical_json(bad)
    deep = []
    for _ in range(80):
        deep = [deep]
    with pytest.raises(ValueError):
        docs.canonical_json(deep)


def test_the_thumbprint_is_the_rfc_7638_one():
    member = '{"crv":"Ed25519","kty":"OKP","x":"%s"}' % support.b64url(support.public_bytes(KEY))
    assert docs.jwk_thumbprint(support.public_bytes(KEY)) == support.b64url(hashlib.sha256(member.encode()).digest()) == support.thumbprint(KEY)
    assert len(support.thumbprint(KEY)) == 43


# ── a key that signs without a secret, and a value of the wrong kind anywhere in a document ───────────────

SMALL_ORDER = (
    "0100000000000000000000000000000000000000000000000000000000000000",      # the identity
    "ecffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f",      # order 2
    "0000000000000000000000000000000000000000000000000000000000000080",      # order 4
    "0000000000000000000000000000000000000000000000000000000000000000",      # order 4
    "c7176a703d4dd84fba3c0b760d10670f2a2053fa2c39ccc64ec7fd7792ac037a",      # order 8
    "c7176a703d4dd84fba3c0b760d10670f2a2053fa2c39ccc64ec7fd7792ac03fa",
    "26e8958fc2b227b045c3f489f2ef98f0d5dfac05d3c63339b13802886d53fc05",
    "26e8958fc2b227b045c3f489f2ef98f0d5dfac05d3c63339b13802886d53fc85",
)
SECOND_SPELLING = (
    "edffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f",      # y = p
    "eeffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f",      # y = p + 1: the identity written a second way
    "0100000000000000000000000000000000000000000000000000000000000080",      # the identity with the sign bit set on x = 0
    "ecffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff",      # y = p - 1 with the sign bit set on x = 0
    "ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff",
)


def test_a_key_of_small_order_or_in_a_second_spelling_signs_nothing_and_is_taken_nowhere():
    from agentvault_registry.services.ed25519_keys import public_key_accepted
    headers = signed()
    proof = parse(headers)
    forged = proof.__class__(**{**proof.__dict__, "signature": bytes([1]) + bytes(63)})        # the signature that needs no secret
    for hex_key in SMALL_ORDER + SECOND_SPELLING:
        raw = bytes.fromhex(hex_key)
        assert public_key_accepted(raw) is False, hex_key
        assert rp.signature_holds(forged, raw, method="POST", targets=[(TARGET, NETLOC)]) is False, hex_key
        multibase = {**doc()}
        multibase["verificationMethod"] = [{**doc()["verificationMethod"][0], "publicKeyMultibase": "z" + support.b58encode(b"\xed\x01" + raw)}]
        refused(lambda: docs.key_from_document(multibase, NAME, KEY_ID), 422)
        jwk = doc()
        jwk["verificationMethod"] = [{**jwk["verificationMethod"][0], "type": "JsonWebKey", "publicKeyMultibase": None,
                                      "publicKeyJwk": {"kty": "OKP", "crv": "Ed25519", "x": support.b64url(raw)}}]
        refused(lambda: docs.key_from_document(jwk, NAME, KEY_ID), 422)


def test_an_ordinary_key_is_taken_and_the_check_agrees_with_the_library_on_a_hundred_of_them():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from agentvault_registry.services.ed25519_keys import public_key_accepted
    for _ in range(100):
        key = Ed25519PrivateKey.generate()
        raw = support.public_bytes(key)
        assert public_key_accepted(raw) is True
        assert public_key_accepted(raw[:-1]) is False and public_key_accepted(raw + b"\x00") is False
    assert public_key_accepted("a string") is False and public_key_accepted(None) is False
    assert holds(parse(signed())) is True and holds(parse(signed(key=OTHER)), key=OTHER) is True


WRONG_KINDS = [[], {}, [1], {"a": 1}, 0, 1, 1.5, True, False, None, "", "x", ["Multikey"], {"Multikey": 1}, "z", "did:wba:example.com"]


def test_a_value_of_the_wrong_kind_in_a_method_is_a_refusal_and_never_an_exception():
    for field in ("type", "publicKeyMultibase", "publicKeyJwk", "controller", "id"):
        for value in WRONG_KINDS:
            d = doc()
            d["verificationMethod"][0][field] = value
            try:
                docs.key_from_document(d, NAME, KEY_ID)
            except AnpRefused:
                pass
    for form_type in ("JsonWebKey", "Multikey", None, [], {}):
        for field in ("kty", "crv", "x", "d", "y"):
            for value in WRONG_KINDS:
                d = doc()
                method = d["verificationMethod"][0]
                method.update(type=form_type, publicKeyMultibase=None,
                              publicKeyJwk={"kty": "OKP", "crv": "Ed25519", "x": support.b64url(support.public_bytes(KEY)), field: value})
                try:
                    docs.key_from_document(d, NAME, KEY_ID)
                except AnpRefused:
                    pass


def test_a_value_of_the_wrong_kind_anywhere_in_a_document_or_its_proof_is_a_refusal_and_never_an_exception():
    base = e1_doc()
    for field in list(base) + ["extra"]:
        for value in WRONG_KINDS:
            d = {**base, field: value}
            try:
                docs.check_document(d, E1_NAME)
                bound(d)
            except AnpRefused:
                pass
    for field in list(base["proof"]) + ["extra"]:
        for value in WRONG_KINDS:
            d = {**base, "proof": {**base["proof"], field: value}}
            try:
                bound(d)
            except AnpRefused:
                pass
