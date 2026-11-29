"""V0677 77-A3b (order gwo_b7e05450b4aa02b8b5ac7f78; DESIGN_2026-11-25_AGREED_TESTS.md, "a test names its own control"): the registry's half.

A ci agreement may name the tests to run on the delivered commit and their control (how those same tests must fail). The host checker
runs both and signs the record's second version (theprotocol.acceptance-ci-evidence/2); the registry checks its shape, that its outcome
follows from it by the rule and that its reason is the rule's words, and keeps verifying the first version for an agreement without tests.
One shared vector (tests/fixtures/acceptance_ci_vector_v2_v0677.json, the same bytes as the stack's scripts/codecheck/ copy) pins the
canonical form, the signature, the rule and its words in both repositories.

  passed       the tests pass on the commit and fail under the control
  no_control   a test passes under the control too: not a pass (a ci verdict's outcome only)
  one byte     a verdict with one byte changed no longer verifies, and evidence with one byte changed is not its verdict's
"""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import pathlib

import pytest

from agentvault_registry.services import acceptance as acc
from agentvault_registry.services import acceptance_ci as ci
from agentvault_registry.services import quantum_receipts as qr

VECTOR_PATH = pathlib.Path(__file__).resolve().parent / "fixtures" / "acceptance_ci_vector_v2_v0677.json"
# the same literal pins the stack's copy (scripts/codecheck/test_code_change_check_tests.py)
VECTOR_SHA256 = "b2b4fcd95c067d545542a56f1dbcc57808729f5dc8aa034837fdcd29d0bf4e47"


def _vector():
    return json.loads(VECTOR_PATH.read_text(encoding="utf-8"))


def _row(deliverable):
    return {"status": "submitted", "deliverable": deliverable, "submitted_at": dt.datetime(2026, 11, 28, 6, 0, tzinfo=dt.timezone.utc)}


def test_the_rule_and_its_words_on_the_shared_vector():
    v = _vector()
    params = v["rule_params"]
    assert ci.params_problems(params) == [] and ci.has_tests(params)
    assert {c["outcome"] for c in v["rule_cases"]} == {"passed", "failed", "could_not_check", ci.NO_CONTROL}
    for case in v["rule_cases"]:
        assert ci.evidence_problems(params, case["evidence"]) == [], case["name"]
        assert ci.outcome_of(params, case["evidence"]) == (case["outcome"], case["reasons"]), case["name"]


def test_the_shared_vector_is_the_one_both_repositories_pin_and_signs_byte_for_byte(monkeypatch):
    raw = VECTOR_PATH.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == VECTOR_SHA256, "the vector changed: change it in both repositories, and both pins"
    v = json.loads(raw.decode("utf-8"))
    key = qr._crypto()[0].Ed25519PrivateKey.from_private_bytes(bytes.fromhex(v["test_key_seed_hex"]))
    assert qr.digest_of(v["agreement"]) == v["agreement_digest"] == v["verdict_unsigned"]["agreement_digest"]
    assert qr.digest_of(v["evidence"]) == v["evidence_digest"] == v["verdict_unsigned"]["evidence_digest"]
    assert ci.commit_digest(v["agreement_digest"], v["evidence"]["commit"]) == v["commit_digest"]
    signed = acc.sign_verdict(v["verdict_unsigned"], key)
    assert signed == v["verdict_signed"], "the registry's signature over the vector is the host checker's, byte for byte"
    assert hashlib.sha256(acc.signed_bytes(signed)).hexdigest() == v["signed_bytes_sha256"]
    monkeypatch.setenv("CODE_CHANGES_CHECKER_PUBLIC_KEY", v["public_key_b64"])
    assert acc.signature_problem(v["verdict_signed"], [acc._host_checker_jwk()]) is None
    assert ci.verdict_problem(v["agreement"], v["verdict_signed"], v["evidence"], "guild_work_order", _row(v["deliverable"])) is None


def test_one_byte_changed_and_the_record_fails(monkeypatch):
    v = _vector()
    monkeypatch.setenv("CODE_CHANGES_CHECKER_PUBLIC_KEY", v["public_key_b64"])
    jwk = [acc._host_checker_jwk()]
    for member in ("reason", "agreement_digest", "delivery_digest", "evidence_digest", "signed_at"):
        changed = copy.deepcopy(v["verdict_signed"])
        s = changed[member]
        changed[member] = s[:-1] + ("0" if s[-1] != "0" else "1")
        assert acc.signature_problem(changed, jwk) == "the signature does not verify", member
    ev = copy.deepcopy(v["evidence"])
    t = sorted(ev["under_control"])[0]
    ev["under_control"][t] = "passed"          # one state changed: the evidence is no longer the one the verdict names
    assert ci.verdict_problem(v["agreement"], v["verdict_signed"], ev, "guild_work_order", _row(v["deliverable"])) == \
        "evidence_digest is not the digest of the evidence filed beside the verdict"


def test_an_agreement_names_its_tests_with_their_control_and_each_shape_is_checked():
    base = {k: v for k, v in _vector()["rule_params"].items() if k not in ci.TEST_PARAMS}
    t = "agentvault_registry/tests/test_x_v0677.py::test_y"
    good = [{"kind": "base"}, {"kind": "paths", "paths": ["agentvault_registry/src/agentvault_registry/services/"]},
            {"kind": "patch", "path": "agentvault_registry/tests/fixtures/mutation.patch"}]
    for control in good:
        assert ci.params_problems({**base, "tests": [t], "control": control}) == [], control
    assert ci.params_problems(base) == [], "a ci agreement without tests is the first version's, as before"
    bad = {
        "tests alone": {**base, "tests": [t]},
        "a control alone": {**base, "control": {"kind": "base"}},
        "no test": {**base, "tests": [], "control": {"kind": "base"}},
        "a test file that is not python": {**base, "tests": ["docs/x.md::y"], "control": {"kind": "base"}},
        "a test outside the tree": {**base, "tests": ["../x/test_y.py::t"], "control": {"kind": "base"}},
        "one test twice": {**base, "tests": [t, t], "control": {"kind": "base"}},
        "21 tests": {**base, "tests": [f"agentvault_registry/tests/test_{i}.py::t" for i in range(21)], "control": {"kind": "base"}},
        "a shell word in a test id": {**base, "tests": [t + "; rm -rf /"], "control": {"kind": "base"}},
        "an unknown control": {**base, "tests": [t], "control": {"kind": "revert"}},
        "a base control naming more": {**base, "tests": [t], "control": {"kind": "base", "paths": ["x/"]}},
        "a paths control holding the test's own file": {**base, "tests": [t], "control": {"kind": "paths", "paths": ["agentvault_registry/tests/"]}},
        "a patch outside the tree": {**base, "tests": [t], "control": {"kind": "patch", "path": "../m.patch"}},
    }
    for name, params in bad.items():
        assert ci.params_problems(params), name


def test_each_version_of_the_record_belongs_to_its_own_agreement():
    v = _vector()
    params, first = v["rule_params"], {k: x for k, x in v["rule_params"].items() if k not in ci.TEST_PARAMS}
    second_ev = v["evidence"]
    first_ev = {k: x for k, x in second_ev.items() if k not in ("tests", "control", "under_control", "runner_image")}
    first_ev["type"] = ci.EVIDENCE_TYPE
    assert ci.evidence_problems(first, first_ev) == [] and ci.evidence_problems(params, first_ev), "the first version for tests"
    assert ci.evidence_problems(first, second_ev), "the second version for an agreement without tests"
    for name, change in {
        "another control than the agreed one": {"control": {"kind": "paths", "paths": ["agentvault_registry/src/"]}},
        "a test the agreement does not name": {"tests": {**second_ev["tests"], "agentvault_registry/tests/test_z.py::t": "passed"}},
        "an unknown state": {"under_control": {k: "skipped" for k in second_ev["under_control"]}},
        "an image named by a tag": {"runner_image": "agentvault2-registry-a:v0677"},
    }.items():
        assert ci.evidence_problems(params, {**second_ev, **change}), name
    no_facts = next(c["evidence"] for c in v["rule_cases"] if c["evidence"]["commit"] is None)
    assert ci.evidence_problems(params, {**no_facts, "tests": {sorted(second_ev["tests"])[0]: "passed"}}), "no commit, yet a test ran"


def test_no_control_is_a_ci_verdicts_outcome_only_and_the_gate_takes_it_for_no_pass():
    assert "no_control" in acc.CI_OUTCOMES and "no_control" not in acc.OUTCOMES
    src = pathlib.Path(acc.__file__).read_text()
    assert 'allowed = CI_OUTCOMES if agreement["agreement"]["kind"] == "ci" else OUTCOMES' in src
    gate = src[src.index("async def settlement_gate"):]
    gate = gate[:gate.index("\nasync def ", 10)]
    assert 'v.get("outcome") == "passed"' in gate and '"no_control"' not in gate, "only passed passes: no_control is refused as failed"


@pytest.mark.parametrize("kind", ["attested", "schema"])
def test_any_other_kind_refuses_no_control(kind, monkeypatch):
    """file_verdict reads the agreement's kind before the outcome: an attestor's no_control is refused as an unknown outcome."""
    import asyncio
    from types import SimpleNamespace

    async def _row_of(db, rail, ref, seq, lock=False):
        return {"status": "submitted", "deliverable": {"text": "x"}}

    async def _recorded(db, rail, ref, seq):
        return {"agreement": {"kind": kind, "checker": {"kind": "agent", "did": "did:theprotocol:eu:a"}}, "agreement_digest": "sha256:" +
                "a" * 64}, []
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    monkeypatch.setattr(acc, "work_row", _row_of)
    monkeypatch.setattr(acc, "recorded", _recorded)
    verdict = {"type": acc.VERDICT_TYPE, "outcome": "no_control", "agreement_digest": "sha256:" + "a" * 64}
    with pytest.raises(acc.AcceptanceRefusal) as e:
        asyncio.run(acc.file_verdict(SimpleNamespace(), rail="guild_work_order", ref="gwo_x", seq=None, verdict=verdict, actor_did=None))
    assert e.value.status_code == 422 and "one of passed, failed, could_not_check" in e.value.sentence


def test_the_orders_copy_of_a_no_control_verdict_reads_no_control_never_not_measured():
    """The order's acceptance_state (the copy lists and filters read) says what the verdict says: no_control is no pass, and never
    'not measured', which would read as the poster's own check deciding."""
    assert [acc.copied_state(o) for o in ("passed", "failed", "no_control", "could_not_check")] == \
        ["passed", "failed", "no_control", "not_measured"]
    src = pathlib.Path(acc.__file__).read_text()
    assert src.count("state=copied_state(") == 2 and '.get(verdict["outcome"], "not_measured")' not in src
