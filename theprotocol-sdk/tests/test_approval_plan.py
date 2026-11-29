"""V0678 77-P3: an approval plan's statements checked offline (theprotocol.registry.approval_plan).

tests/fixtures/approval_plan_golden.json was made by the REGISTRY's own code (AgentVault services/chat_approvals.py on
v0678/77-p3-plan-mcp: request_facts, build_statement, build_amendment_statement, build_resume_statement, with a throwaway attestation
key whose private half was deleted): a plan of three steps, its decision, a denied and an approved amendment of step 2, and a resume.
The SDK checks it with the published key alone. The design's P3 proof: one byte changed anywhere is refused, and says where.
"""
from __future__ import annotations

import base64
import copy
import json
import pathlib

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization

from theprotocol.registry import approval_plan as ap
from theprotocol.registry import verify_approval_plan

GOLDEN = json.loads((pathlib.Path(__file__).parent / "fixtures" / "approval_plan_golden.json").read_text())


def _check(g=GOLDEN, **kw):
    return verify_approval_plan(g["facts"], g["decision"], g["pubkey_b64"], amendments=g["amendments"], resumes=g["resumes"], **kw)


def test_the_registrys_own_statements_verify_and_step_2_opens_its_amended_act():
    r = _check()
    assert r and r.reason is None and r.approval_id == GOLDEN["facts"]["approval_id"]
    by = {s["step"]: s for s in r.steps}
    assert by[2]["artifact_sha256"] == GOLDEN["expect_step_2"] and by[2]["amended_from"] == GOLDEN["facts"]["steps"][1]["artifact_sha256"]
    assert by[1]["artifact_sha256"] == GOLDEN["facts"]["steps"][0]["artifact_sha256"] and by[3]["kind"] == "restore"


def test_one_byte_changed_anywhere_is_refused_and_says_where():
    cases = []
    g = copy.deepcopy(GOLDEN)
    h = g["facts"]["steps"][0]["artifact_sha256"]
    g["facts"]["steps"][0]["artifact_sha256"] = h[:-1] + ("e" if h[-1] != "e" else "d")
    cases.append((g, "facts"))                                     # a step's act in the facts: the decision no longer signs them
    g = copy.deepcopy(GOLDEN)
    g["decision"]["title"] = g["decision"]["title"] + "."
    cases.append((g, "signature"))                                 # the decision itself
    g = copy.deepcopy(GOLDEN)
    g["amendments"][1]["new"]["artifact_sha256"] = "f" + g["amendments"][1]["new"]["artifact_sha256"][1:]
    cases.append((g, "signature"))                                 # the approved amendment's new act
    g = copy.deepcopy(GOLDEN)
    g["resumes"][0]["failed_step"]["failure_note"] = "edited"
    cases.append((g, "signature"))                                 # the resume
    for g, reason in cases:
        assert g != GOLDEN                                         # each case really changed a byte
        r = _check(g)
        assert not r and r.reason == reason, (reason, r)


def test_another_key_is_refused():
    other = base64.b64encode(Ed25519PrivateKey.generate().public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
    r = verify_approval_plan(GOLDEN["facts"], GOLDEN["decision"], other, amendments=GOLDEN["amendments"])
    assert not r and r.reason == "signature"


# ── statements signed here, to break one link at a time ──

KEY = Ed25519PrivateKey.generate()
PUB = base64.b64encode(KEY.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()


def _sign(stmt):
    stmt = {**stmt, "signature_alg": "Ed25519", "signature": ""}
    stmt["signature"] = base64.b64encode(KEY.sign(ap.canonical(stmt))).decode()
    return stmt


def _plan():
    facts = {"approval_id": "apr_x", "steps": [{"step": 1, "label": "a", "artifact_sha256": "1" * 64, "kind": "step", "production": False},
                                                {"step": 2, "label": "b", "artifact_sha256": "2" * 64, "kind": "restore", "production": False}]}
    dec = _sign({"type": ap.DECISION_TYPE, "approval_id": "apr_x", "request_digest": ap.digest(facts), "decision": "approved"})
    return facts, dec


def _amend(dec, *, step=1, old="1" * 64, new="9" * 64, decision="approved", decided_at="2026-11-28T06:30:00+00:00", **over):
    base = {"type": ap.AMENDMENT_TYPE, "approval_id": "apr_x", "request_digest": dec["request_digest"],
            "decision_digest": ap.digest(dec), "step": step, "old": {"artifact_sha256": old}, "new": {"label": "a2", "artifact_sha256": new},
            "decision": decision, "decided_at": decided_at}
    base.update(over)
    return _sign(base)


def test_a_denied_amendment_changes_nothing_and_amendments_apply_in_order():
    facts, dec = _plan()
    r = verify_approval_plan(facts, dec, PUB, amendments=[_amend(dec, decision="denied", new="8" * 64, decided_at="2026-11-28T06:10:00+00:00")])
    assert r and r.steps[0]["artifact_sha256"] == "1" * 64
    second = _amend(dec, old="9" * 64, new="7" * 64, decided_at="2026-11-28T06:40:00+00:00")
    r = verify_approval_plan(facts, dec, PUB, amendments=[second, _amend(dec)])          # given out of order, applied in order
    assert r and r.steps[0]["artifact_sha256"] == "7" * 64


def test_a_broken_link_is_refused_by_name():
    facts, dec = _plan()
    other_dec = _sign({**{k: v for k, v in dec.items() if k != "signature"}, "decision": "approved", "note": "another decision"})
    for amendment, words in ((_amend(dec, old="5" * 64), "did not open"),
                             (_amend(dec, step=7), "has not"),
                             (_amend(other_dec), "another decision"),
                             (_amend(dec, approval_id="apr_y"), "another plan")):
        r = verify_approval_plan(facts, dec, PUB, amendments=[amendment])
        assert not r and r.reason == "chain" and words in r.detail, (words, r)


def test_a_decision_that_does_not_approve_or_facts_with_no_steps_are_refused():
    facts, dec = _plan()
    denied = _sign({**{k: v for k, v in dec.items() if k != "signature"}, "decision": "denied"})
    assert verify_approval_plan(facts, denied, PUB).reason == "not_approved"
    assert verify_approval_plan({"approval_id": "apr_x"}, dec, PUB).reason == "not_a_plan"
    assert verify_approval_plan(facts, {**dec, "signature": ""}, PUB).reason == "signature"


def test_the_registrys_read_is_checked_the_same_way():
    read = {"facts": GOLDEN["facts"], "decision": {"statement": GOLDEN["decision"]},
            "plan": {"steps": [{"step": 1, "amendments": []},
                               {"step": 2, "amendments": [{"status": "denied", "statement": GOLDEN["amendments"][0]},
                                                          {"status": "approved", "statement": GOLDEN["amendments"][1]},
                                                          {"status": "pending", "statement": None}]},
                               {"step": 3, "amendments": []}]}}
    r = ap.verify_plan_read(read, GOLDEN["pubkey_b64"])
    assert r and r.steps[1]["artifact_sha256"] == GOLDEN["expect_step_2"]
