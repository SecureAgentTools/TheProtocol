"""V0671 71-A6 (order gwo_2ac6c541618daff094397732): the offline check of an audit grant's evidence bundle (theprotocol.registry.audit_evidence).

tests/fixtures/audit_evidence_golden.json was made by the REGISTRY's own code (AgentVault services/audit_evidence.py, attestation_signer.py and
audit_grants.answer_digest) with a fixed test key: this file proves the SDK reads what the registry signs. The design's acceptance (section 7,
row A6): a tampered bundle fails offline. Each way to tamper fails with its own reason; nothing needs a network.
"""
import copy
import hashlib
import json
import pathlib

import pytest

pytest.importorskip("cryptography")

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from theprotocol.registry import EvidenceResult, make_audit_evidence_bundle, verify_audit_evidence
from theprotocol.registry import audit_evidence as ae

GOLDEN = json.loads((pathlib.Path(__file__).parent / "fixtures" / "audit_evidence_golden.json").read_text(encoding="utf-8"))
KEY = GOLDEN["pubkey_b64"]
# The same vector AgentVault's tests/test_audit_evidence_v0671_db.py pins for the registry's copy of the rule.
GOLDEN_LEAVES = [{"i": 0, "read": "account", "answer_sha256": "a" * 64}, {"i": 1, "read": "account", "answer_sha256": "b" * 64},
                 {"i": 2, "read": "transactions", "answer_sha256": None}]
GOLDEN_ROOT = "27e58dd4b5ef46a35101856436226ebd0d901c82e735b60023265144b3028e6b"


def _bundle():
    return make_audit_evidence_bundle(copy.deepcopy(GOLDEN["manifest"]), copy.deepcopy(GOLDEN["answers"]))


def test_the_registrys_own_bundle_verifies_offline():
    r = verify_audit_evidence(_bundle(), KEY)
    assert isinstance(r, EvidenceResult) and r.ok, r
    assert r.grant_id == "agr_golden" and r.reads == 2


def test_the_merkle_rule_is_the_registrys():
    assert ae.merkle_root(GOLDEN_LEAVES) == GOLDEN_ROOT
    assert ae.merkle_root([]) == hashlib.sha256(b"").hexdigest()
    assert ae.merkle_root(GOLDEN["manifest"]["reads"]) == GOLDEN["manifest"]["merkle_root"]


def test_an_answer_changed_reordered_or_missing_fails():
    b = _bundle()
    answers = [json.loads(x) for x in b["answers_jsonl"].splitlines()]
    answers[1]["data"]["agents"] = 30
    changed = make_audit_evidence_bundle(b["manifest"], answers)
    assert verify_audit_evidence(changed, KEY).reason == "answer"
    swapped = make_audit_evidence_bundle(b["manifest"], list(reversed(GOLDEN["answers"])))
    assert verify_audit_evidence(swapped, KEY).reason == "answer"
    short = make_audit_evidence_bundle(b["manifest"], GOLDEN["answers"][:1])
    assert verify_audit_evidence(short, KEY).reason == "count"


def test_an_edited_manifest_fails_its_signature():
    for edit in (lambda m: m["reads"][0].__setitem__("answer_sha256", "0" * 64),
                 lambda m: m["reads"].pop(),
                 lambda m: m["grant"].__setitem__("scope_kind", "frame_money"),
                 lambda m: m.__setitem__("merkle_root", "0" * 64)):
        b = _bundle()
        edit(b["manifest"])
        r = verify_audit_evidence(b, KEY)
        assert not r.ok and r.reason == "signature", r


def test_a_resigned_manifest_with_a_wrong_root_fails_the_root_and_another_key_fails():
    other = Ed25519PrivateKey.generate()
    other_b64 = __import__("base64").b64encode(other.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
    m = copy.deepcopy(GOLDEN["manifest"])
    m["merkle_root"] = "0" * 64
    m["signature"] = ""
    m["signature"] = __import__("base64").b64encode(other.sign(ae.canonical(m))).decode()
    assert verify_audit_evidence(make_audit_evidence_bundle(m, GOLDEN["answers"]), other_b64).reason == "root"
    assert verify_audit_evidence(_bundle(), other_b64).reason == "signature"


def test_not_a_bundle_never_raises():
    for bad in (None, [], {"kind": "something"}, {"kind": ae.BUNDLE_KIND, "manifest": None}, {"kind": ae.BUNDLE_KIND, "manifest": {"kind": ae.MANIFEST_KIND}}):
        r = verify_audit_evidence(bad, KEY)
        assert not r.ok and r.reason in ("kind", "malformed", "signature"), (bad, r)
    assert verify_audit_evidence(_bundle(), "not base64").reason == "malformed"


def test_the_command_line(tmp_path, capsys):
    p = tmp_path / "bundle.json"
    p.write_text(json.dumps(_bundle()))
    assert ae.main([str(p), KEY]) == 0 and "VALID" in capsys.readouterr().out
    b = _bundle()
    b["answers_jsonl"] = b["answers_jsonl"].replace('"agents":3', '"agents":4')
    p.write_text(json.dumps(b))
    assert ae.main([str(p), KEY]) == 1 and "NOT VALID: answer" in capsys.readouterr().out
