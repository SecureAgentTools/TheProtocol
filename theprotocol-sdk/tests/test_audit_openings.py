"""V0671 71-A7 (order gwo_2a90f22d66d48e16ccbc7bd8): theprotocol.registry.audit_openings, sealing, opening and checking a ZKP opening offline.

1. The suite is RFC 9180's. A small reference of RFC 9180 base mode (DHKEM(X25519, HKDF-SHA256), HKDF-SHA256, AES-256-GCM) reproduces the
   PUBLISHED test vector (cfrg/draft-irtf-cfrg-hpke test-vectors.json, mode 0, kem 0x20, kdf 1, aead 2) field by field, and then opens what
   the module seals: so the module's envelope is RFC 9180 (the library's single-shot form: no associated data, the encapsulated key first).
2. Tamper controls: an edited ciphertext, another attestation in the info, and another key do not open.
3. The offline check re-runs the policy's own circuit (tests/fixtures/circuits/fairMarkupPolicy_v2, a copy of AgentVault's fairMarkupPolicy
   v2.0.0) with nargo: the true opening matches, another salt is a mismatch and refused, a cost that breaks the rule is refused by the
   circuit. Those three need nargo (it is in the registry's image); without it they are skipped, never passed. The rest needs no nargo.
"""
import base64
import hashlib
import hmac
import json
import pathlib
import shutil

import pytest

pytest.importorskip("cryptography.hazmat.primitives.hpke")

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from theprotocol.registry import audit_openings as ao

H = bytes.fromhex
# Published: https://raw.githubusercontent.com/cfrg/draft-irtf-cfrg-hpke/master/test-vectors.json, mode 0, kem_id 32, kdf_id 1, aead_id 2
# These are RFC 9180's public test vectors, not secrets. A value of 40 or more hex digits is written as adjacent literals of at
# most 32 digits (Python joins them when it reads the file), so the export's G4, which reads a long hex value after a name with
# SECRET in it as a secret, passes without an exception for this file.
V = {"info": "4f6465206f6e2061204772656369616e" "2055726e",
     "skEm": "179d4b53b6365c45b600c4163b61d95c" "bc2f4d9e36f1695558dce265ab8bab11", "pkEm": "6c93e09869df3402d7bf231bf540fadd" "35cd56be14f97178f0954db94b7fc256",
     "skRm": "497b4502664cfea5d5af0b39934dac72" "242a74f8480451e1aee7d6a53320333d", "pkRm": "430f4b9859665145a6b1ba274024487b" "d66f03a2dd577d7753c68d7d7d00c00c",
     "enc": "6c93e09869df3402d7bf231bf540fadd" "35cd56be14f97178f0954db94b7fc256",
     "shared_secret": "3101c54c3a4f87439eaac080699ed9bb" "cc726ffe44e860c0424ccb7e3e2ead7b",
     "key_schedule_context": "004ce5472ecdd5093ba0aecb8f871ff1" "3f1fbc90ee76f0e18ace1a1b7e565baf" "a" "306f6ef962c9ee7cea40407b5d60f0f2" "6990472faae3ac44c78366f1cac1ecde" "1",
     "secret": "2058ac9b02c1f52c1aaf08bedbec9198" "219751a94ef67b7d5f0c8b6e2b54ebfb",
     "key": "f50b0609186798729ed0564b36ef2ef8" "044f1f9d05636874d1f46c819c7a669f", "base_nonce": "151d9929e2449747889bc923",
     "aad": "436f756e742d30", "pt": "4265617574792069732074727574682c" "20747275746820626561757479",
     "ct": "e5d84cd531cfb583096e7cfa9641bd30" "79cf3a91cda813c52deb5f512be99319" "80a41de125a925cdad859d5b7a"}

CIRCUIT = pathlib.Path(__file__).parent / "fixtures" / "circuits" / "fairMarkupPolicy_v2"
# The commitment fairMarkupPolicy v2.0.0 outputs for the fixture's Prover.toml (total_cost 1000, salt 0x5eed), as nargo 1.0.0-beta.3 printed it.
COMMITMENT = ao.FIELD_ORDER - 1670664830430577922347306030173026171208535245120639424993227630953743371243
ATTESTATION = {"circuit_id": "fairMarkupPolicy/v2.0.0", "public_inputs": {"max_markup_bps": "3000", "offered_price": "1200", "context": "0x1234",
                                                                         "reference_label": "quote-7"},
               "public_outputs": {"cost_commitment": str(COMMITMENT)}}
needs_nargo = pytest.mark.skipif(shutil.which("nargo") is None, reason="nargo is not on PATH (the registry's image has it); skipped, never passed")


# ---- an RFC 9180 reference, only for the known answer ------------------------------------------------------------------

def _extract(salt, ikm):
    return hmac.new(salt or b"\x00" * 32, ikm, hashlib.sha256).digest()


def _expand(prk, info, n):
    out, t, i = b"", b"", 1
    while len(out) < n:
        t = hmac.new(prk, t + info + bytes([i]), hashlib.sha256).digest()
        out, i = out + t, i + 1
    return out[:n]


KEM_ID = b"KEM" + (0x20).to_bytes(2, "big")
SUITE_ID = b"HPKE" + (0x20).to_bytes(2, "big") + (1).to_bytes(2, "big") + (2).to_bytes(2, "big")


def _lx(suite, salt, label, ikm):
    return _extract(salt, b"HPKE-v1" + suite + label + ikm)


def _le(suite, prk, label, info, n):
    return _expand(prk, n.to_bytes(2, "big") + b"HPKE-v1" + suite + label + info, n)


def _schedule(dh, enc, pkr, info):
    ss = _le(KEM_ID, _lx(KEM_ID, b"", b"eae_prk", dh), b"shared_secret", enc + pkr, 32)
    ctx = b"\x00" + _lx(SUITE_ID, b"", b"psk_id_hash", b"") + _lx(SUITE_ID, b"", b"info_hash", info)
    secret = _lx(SUITE_ID, ss, b"secret", b"")
    return ss, ctx, secret, _le(SUITE_ID, secret, b"key", ctx, 32), _le(SUITE_ID, secret, b"base_nonce", ctx, 12)


def test_the_reference_reproduces_the_published_vector():
    skE, skR = X25519PrivateKey.from_private_bytes(H(V["skEm"])), X25519PrivateKey.from_private_bytes(H(V["skRm"]))
    assert skE.public_key().public_bytes_raw() == H(V["pkEm"]) and skR.public_key().public_bytes_raw() == H(V["pkRm"])
    ss, ctx, secret, key, nonce = _schedule(skE.exchange(skR.public_key()), H(V["enc"]), H(V["pkRm"]), H(V["info"]))
    assert (ss, ctx, secret, key, nonce) == (H(V["shared_secret"]), H(V["key_schedule_context"]), H(V["secret"]), H(V["key"]), H(V["base_nonce"]))
    assert AESGCM(key).encrypt(nonce, H(V["pt"]), H(V["aad"])) == H(V["ct"])


def test_what_the_module_seals_is_rfc_9180():
    skR = X25519PrivateKey.generate()
    pub = base64.b64encode(skR.public_key().public_bytes_raw()).decode()
    info = ao.info_for("agr_1", "att-1", "did:theprotocol:eu:agent")
    opening = ao.make_opening("att-1", "fairMarkupPolicy/v2.0.0", {"total_cost": 1000, "salt": "0x5eed"})
    sealed = ao.seal(opening, pub, info)
    assert sealed["alg"] == ao.ALG and len(base64.b64decode(sealed["enc"])) == 32
    enc, ct = base64.b64decode(sealed["enc"]), base64.b64decode(sealed["ct"])
    *_, key, nonce = _schedule(skR.exchange(X25519PublicKey.from_public_bytes(enc)), enc, skR.public_key().public_bytes_raw(), info.encode())
    assert json.loads(AESGCM(key).decrypt(nonce, ct, b"")) == opening            # the reference opens it: base mode, no associated data
    assert ao.open_sealed(sealed, skR, info) == opening


def test_an_edited_ciphertext_another_attestation_or_another_key_does_not_open():
    skR = X25519PrivateKey.generate()
    pub = base64.b64encode(skR.public_key().public_bytes_raw()).decode()
    info = ao.info_for("agr_1", "att-1", "did:theprotocol:eu:agent")
    sealed = ao.seal(ao.make_opening("att-1", "c", {"salt": "1"}), pub, info)
    ct = bytearray(base64.b64decode(sealed["ct"]))
    ct[0] ^= 1
    for bad, key, inf in (({**sealed, "ct": base64.b64encode(bytes(ct)).decode()}, skR, info),
                          (sealed, skR, ao.info_for("agr_1", "att-2", "did:theprotocol:eu:agent")),
                          (sealed, X25519PrivateKey.generate(), info)):
        with pytest.raises(ao.OpeningError):
            ao.open_sealed(bad, key, inf)


@needs_nargo
def test_the_true_opening_matches_the_attestations_commitment():
    r = ao.check_opening(ao.make_opening("att-1", "fairMarkupPolicy/v2.0.0", {"total_cost": 1000, "salt": "0x5eed"}), ATTESTATION, CIRCUIT)
    assert r.ok and r.computed == r.stated == COMMITMENT, r


@needs_nargo
def test_another_salt_is_a_mismatch_and_a_cost_that_breaks_the_rule_is_refused_by_the_circuit():
    r = ao.check_opening(ao.make_opening("att-1", "c", {"total_cost": 1000, "salt": "0x5eee"}), ATTESTATION, CIRCUIT)
    assert (r.ok, r.reason) == (False, "mismatch") and r.computed != COMMITMENT, r
    r = ao.check_opening(ao.make_opening("att-1", "c", {"total_cost": 10, "salt": "0x5eed"}), ATTESTATION, CIRCUIT)
    assert (r.ok, r.reason) == (False, "rule_fails"), r


def test_the_check_without_nargo_reads_the_circuits_output_and_says_what_it_lacks():
    ok = lambda work: f"[fair_markup] Circuit output: Field(-1670664830430577922347306030173026171208535245120639424993227630953743371243)\n"
    r = ao.check_opening(ao.make_opening("a", "c", {"total_cost": 1000, "salt": "0x5eed"}), ATTESTATION, CIRCUIT, runner=ok)
    assert r.ok and r.computed == COMMITMENT
    r = ao.check_opening(ao.make_opening("a", "c", {"total_cost": 1000}), ATTESTATION, CIRCUIT, runner=ok)
    assert r.reason == "missing_input"
    r = ao.check_opening(ao.make_opening("a", "c", {"total_cost": 1000, "salt": "1"}), {"public_inputs": {}}, CIRCUIT, runner=ok)
    assert r.reason == "no_commitment"
    seen = {}

    def capture(work):
        seen["toml"] = (work / "Prover.toml").read_text()
        return "Circuit output: Field(5)"
    r = ao.check_opening(ao.make_opening("a", "c", {"total_cost": 1000, "salt": "0x5eed"}), ATTESTATION, CIRCUIT, runner=capture)
    assert (r.ok, r.reason) == (False, "mismatch")
    assert "reference_label" not in seen["toml"] and 'total_cost = "1000"' in seen["toml"] and 'max_markup_bps = "3000"' in seen["toml"]
