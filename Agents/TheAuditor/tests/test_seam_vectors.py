"""V0677 77-S3: the seam's rules against its golden vectors (CONTRACT_2026-11-25_SEAM_VERDICT.md §5).

What these pin:
- every file in theprotocol-sdk/tests/fixtures/seam/ reads, through src/auditor/seam.py, as exactly its expected moves and
  body (the SDK's check_seam passes the same files; a file changed changes both);
- every file is what tests/seam_cases.py makes from its case, and every case holds its expectation written by hand from the
  contract: neither a file nor the rules can change alone;
- the signed case re-signs byte for byte under its test key, verifies under its JWKS, and one changed byte fails;
- the directory missing fails, never skips (the auditor job allows one skip, by name).
AUDITOR_TREE points the suite at another checkout of Agents/TheAuditor (a base run).
"""
import base64
import hashlib
import importlib
import importlib.util
import json
import os
import sys

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TREE = os.getenv("AUDITOR_TREE") or HERE
STACK = os.path.dirname(os.path.dirname(HERE))
FIXTURES = os.path.join(STACK, "theprotocol-sdk", "tests", "fixtures", "seam")


def _purge():
    for name in [n for n in sys.modules if n == "src" or n.startswith("src.")]:
        del sys.modules[name]


@pytest.fixture()
def seam(monkeypatch):
    _purge()
    monkeypatch.syspath_prepend(TREE)
    yield importlib.import_module("src.auditor.seam")
    _purge()


@pytest.fixture()
def cases_mod(monkeypatch):
    _purge()
    monkeypatch.syspath_prepend(TREE)
    spec = importlib.util.spec_from_file_location("seam_cases", os.path.join(HERE, "tests", "seam_cases.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    yield mod
    _purge()


def _files():
    return sorted(f for f in os.listdir(FIXTURES) if f.endswith(".json")) if os.path.isdir(FIXTURES) else []


def _key(m):
    return json.dumps(m, sort_keys=True)


def test_the_vectors_are_there_and_a_missing_directory_fails():
    assert os.path.isdir(FIXTURES), f"the seam's golden vectors are missing: {FIXTURES}"
    assert len(_files()) >= 42, _files()


def test_every_vector_reads_as_its_expected_moves_and_body(seam):
    files = _files()
    assert files
    for name in files:
        with open(os.path.join(FIXTURES, name), encoding="utf-8") as fh:
            case = json.load(fh)
        moves, body = seam.run_vector(case)
        assert sorted(map(_key, moves)) == sorted(map(_key, case["expected"]["moves"])), name
        assert body == case["expected"]["body"], name


def test_every_vector_is_its_case_and_every_case_holds_its_hand_expectation(cases_mod):
    built = {}
    for c in cases_mod.cases():
        built[c["case"]] = cases_mod.build(c)          # raises when the rules and the hand expectation differ
    assert sorted(f"{n}.json" for n in built) == _files(), "a vector without its case, or a case without its file"
    for n, f in built.items():
        with open(os.path.join(FIXTURES, f"{n}.json"), encoding="utf-8") as fh:
            assert json.load(fh) == json.loads(json.dumps(f)), f"{n}.json is not what its case makes"


def test_a_case_whose_rules_result_differs_from_its_hand_expectation_is_refused(cases_mod):
    c = next(c for c in cases_mod.cases() if c["case"] == "fx_changed_credit")
    c["_hand"]["moves"][0]["class"] = "matched"
    with pytest.raises(ValueError, match="moves"):
        cases_mod.build(c)


def _b64u_dec(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def test_the_signed_vector_verifies_and_re_signs_byte_for_byte(seam, monkeypatch):
    with open(os.path.join(FIXTURES, "signed_verdict.json"), encoding="utf-8") as fh:
        case = json.load(fh)
    row, jwks = case["row"], case["jwks"]
    key = next(k for k in jwks["keys"] if k["kid"] == row["kid"])
    raw = _b64u_dec(key["x"])
    assert hashlib.sha256(raw).hexdigest()[:16] == row["kid"]
    assert hashlib.sha256(row["payload"].encode()).hexdigest() == row["digest"]
    Ed25519PublicKey.from_public_bytes(raw).verify(_b64u_dec(row["signature"]), row["payload"].encode())
    payload = json.loads(row["payload"])
    assert payload["chain_index"] == 0 and payload["prev_digest"] is None and payload["mode"] == "shadow"
    body = {k: v for k, v in payload.items() if k not in ("chain_index", "prev_digest", "mode")}
    body["invariants"] = {k: v for k, v in payload["invariants"].items() if k != "reserves_match_their_moves"}
    assert body == case["expected"]["body"]
    # re-signed under the test key, the row is the same bytes (Ed25519 is deterministic)
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from src.auditor import attest
    k = attest.AttestKey(Ed25519PrivateKey.from_private_bytes(bytes.fromhex(case["test_seed_hex"])))
    again = attest.canonical_json(seam.full_payload(case["expected"]["body"], chain_index=0, prev_digest=None, mode="shadow",
                                                    reserves_match={f["frame"]: None for f in payload["frames"]}))
    assert again == row["payload"] and k.sign(again) == row["signature"] and k.kid == row["kid"]


def test_one_changed_byte_fails_the_signature():
    with open(os.path.join(FIXTURES, "signed_verdict.json"), encoding="utf-8") as fh:
        case = json.load(fh)
    row = case["row"]
    raw = _b64u_dec(case["jwks"]["keys"][0]["x"])
    changed = row["payload"].replace('"verdict":"ok"', '"verdict":"ko"')
    assert changed != row["payload"]
    with pytest.raises(InvalidSignature):
        Ed25519PublicKey.from_public_bytes(raw).verify(_b64u_dec(row["signature"]), changed.encode())


def test_the_small_parts(seam):
    assert seam.fmt_dec(seam.Decimal("100.000000000000000000")) == "100"
    assert seam.fmt_dec(seam.Decimal("1E+2")) == "100" and seam.fmt_dec(seam.Decimal("-0E-18")) == "0"
    assert seam.fmt_dec(seam.Decimal("10.50")) == "10.5"
    assert seam.parse_time("2026-11-26T09:00:00Z") == seam.parse_time("2026-11-26T09:00:00+00:00")
    assert seam.fmt_time(seam.parse_time("2026-11-26T09:00:00+00:00")) == "2026-11-26T09:00:00.000000Z"
    assert not seam.is_v5("did:theprotocol:x") and not seam.is_v5(None) and not seam.is_v5("12345678-1234-4234-8234-123456789abc")
    assert seam.is_v5(seam.leg_key("s", "leg1-lock"))
    assert seam.pair_name("eu.theprotocol.cloud", "ASIA.theprotocol.cloud") == "asia.theprotocol.cloud~eu.theprotocol.cloud"
    with pytest.raises(ValueError):
        acc = seam.FrameAccumulator("a", 0)
        acc.add({"seq": 2, "event_type": "LedgerBalanceChanged", "timestamp": "2026-11-26T09:00:00Z", "data": {}})
        acc.add({"seq": 2, "event_type": "LedgerBalanceChanged", "timestamp": "2026-11-26T09:00:00Z", "data": {}})


def test_the_leg_key_is_the_booths_derivation(seam):
    """The booth's own derivation (AgentVault services/fx_leg_keys.py, pinned there to the booth): uuid5 over the URL namespace."""
    import uuid
    assert seam.leg_key("a151d11b-5e42-4f8d-a13a-145d211c2344", "leg2-credit") == str(
        uuid.uuid5(uuid.NAMESPACE_URL, "fx:a151d11b-5e42-4f8d-a13a-145d211c2344:leg2-credit"))
