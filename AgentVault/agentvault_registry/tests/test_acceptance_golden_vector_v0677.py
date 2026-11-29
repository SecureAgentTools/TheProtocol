"""V0677 77-A7 (order gwo_c8e0a15a562dcb8d88a68305; DESIGN_2026-11-25_AGREED_TESTS.md, part A7): one golden vector for the offline check.

The SDK checks an agreed test with no network (theprotocol.registry.acceptance in the stack's theprotocol-sdk): the agreement's digest, the
delivery's digest, the binding to the order and its spec, and the checker's Ed25519 signature over the verdict. Its test fixture
(tests/fixtures/acceptance_golden.json there) holds the documents a registry records for one order, made with a fixed test key. This test
makes the same documents with the REGISTRY's own functions (services/acceptance.py: normalized, spec_digest, delivery_digest, sign_verdict,
signature_problem; services/quantum_receipts.py: canonical, digest_of) and pins every value, so a change of the registry's rules that the
SDK would not follow fails here, and the SDK's test pins the same values on its side (the audit evidence checker's pattern, V0671 71-A6).
"""
from __future__ import annotations

import hashlib

from agentvault_registry.services import acceptance as acc
from agentvault_registry.services import quantum_receipts as qr

SEED_PHRASE = b"theprotocol.acceptance golden vector, V0677 77-A7: a test key, never a real checker's"
ORDER_ID = "gwo_5e1d2c3b4a5f60718293a4b5"
ATTESTOR = "did:theprotocol:6f1e3c2a-9b8d-4e7f-a1c2-b3d4e5f60718"
TITLE = "Translate the attached text to German"
SPEC = "A complete German translation of the attached text; an independent reviewer checks it against the original."
DELIVERABLE = {"uri": "https://example.org/work/translation-de.md"}
EVIDENCE = "sha256:" + hashlib.sha256(b"the reviewer's notes on the translation").hexdigest()
NAMED = {"kind": "attested", "checker": {"kind": "agent", "did": ATTESTOR}, "verdict_within_hours": 48}

# the values the SDK's fixture carries (theprotocol-sdk tests/test_acceptance_offline.py pins the same)
SPEC_DIGEST = "sha256:dc2e557d018a25efa000c751082b1e1fd7930aabdfa3a12bb6bd836e9599c7c6"
AGREEMENT_DIGEST = "sha256:db2b2cb9b82dd82ce829fdcd4d90eeedd05dbe1ae0ddd56c5066859db703c161"
DELIVERY_DIGEST = "sha256:8ee7a843098663e2fd5e4e50ff68006df1ec2f5a9f6b6cdeb27df0365a0f7854"
VERDICT_DIGEST = "sha256:6047339336ddb660c819470665e7e39fa023ce965c342213ed14d68b6e3ec21e"
SIGNATURE_VALUE = "c8aGrjieL2tsy-mxa67xzVgKLCHEYEcd3VWuTwHkZO8bilE74kC_CrzY9-ApCg9PQolefliNGsHFlznvG0nSAg"
PUBLIC_KEY_X = "6MVeFfszEC52uM8M_YWyVscj4SITc_Bli64BTcYiEpA"


def _key():
    ed25519, _s, _i = qr._crypto()
    return ed25519.Ed25519PrivateKey.from_private_bytes(hashlib.sha256(SEED_PHRASE).digest())


def _documents():
    order = {"id": ORDER_ID, "title": TITLE, "spec": SPEC, "deliverable": DELIVERABLE}
    binding = {"rail": "guild_work_order", "ref": ORDER_ID, "seq": None, "spec_digest": acc.spec_digest("guild_work_order", order)}
    agreement = acc.normalized(NAMED, binding)
    verdict = acc.sign_verdict({"type": acc.VERDICT_TYPE, "agreement_digest": qr.digest_of(agreement),
                                "delivery_digest": acc.delivery_digest("guild_work_order", order), "outcome": "passed",
                                "evidence_digest": EVIDENCE, "checker": {"kind": "agent", "did": ATTESTOR},
                                "signed_at": "2026-11-25T18:00:00+00:00"}, _key())
    return order, agreement, verdict


def test_the_registrys_own_functions_make_the_vector_the_sdk_pins():
    order, agreement, verdict = _documents()
    assert acc.check_agreement(NAMED) == []                                  # the poster's agreement, as named, is one the registry takes
    assert acc.spec_digest("guild_work_order", order) == SPEC_DIGEST
    assert agreement["binding"]["spec_digest"] == SPEC_DIGEST and agreement["on_pass"] == "gate" and agreement["params"] == {}
    assert qr.digest_of(agreement) == AGREEMENT_DIGEST
    assert acc.delivery_digest("guild_work_order", order) == DELIVERY_DIGEST == qr.digest_of(DELIVERABLE)
    assert verdict["signature"]["value"] == SIGNATURE_VALUE                   # Ed25519 is deterministic: one key, one message, one value
    assert verdict["signature"]["public_key"] == {"kty": "OKP", "crv": "Ed25519", "x": PUBLIC_KEY_X}
    assert qr.digest_of(verdict) == VERDICT_DIGEST
    assert acc.signature_problem(verdict, [qr.public_jwk(_key())]) is None


def test_the_signed_bytes_are_the_prefix_and_the_canonical_json_without_the_value():
    _o, _a, verdict = _documents()
    unsigned = {**verdict, "signature": {k: v for k, v in verdict["signature"].items() if k != "value"}}
    assert acc.signed_bytes(verdict) == b"theprotocol.acceptance-verdict/1\n" + qr.canonical(unsigned)
    assert qr.canonical({"b": 1, "a": "é"}) == '{"a":"é","b":1}'.encode("utf-8")   # keys sorted, no spaces, UTF-8


def test_one_changed_byte_anywhere_is_caught_by_the_registrys_own_check():
    order, agreement, verdict = _documents()
    assert acc.signature_problem({**verdict, "outcome": "failed"}, [qr.public_jwk(_key())]) == "the signature does not verify"
    assert qr.digest_of({**agreement, "verdict_within_hours": 47}) != verdict["agreement_digest"]
    assert acc.delivery_digest("guild_work_order", {"deliverable": {"uri": DELIVERABLE["uri"] + " "}}) != verdict["delivery_digest"]
    other = acc.spec_digest("guild_work_order", {**order, "spec": SPEC + "."})
    assert other != agreement["binding"]["spec_digest"]
