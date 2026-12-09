"""V0677 77-A7 (order gwo_c8e0a15a562dcb8d88a68305; DESIGN_2026-11-25_AGREED_TESTS.md, part A7): the offline check of an agreed test
(theprotocol.registry.acceptance): the agreement, the delivery and the verdict, with no network.

tests/fixtures/acceptance_golden.json holds the documents a registry records and serves for one Guild order with an agreed test (the read of
its test, the order as a party reads it, the attestor's published key), made with the REGISTRY's own canonical JSON and agreed-test rules
and a fixed test key. AgentVault's tests/test_acceptance_golden_vector_v0677.py makes the same documents with the registry's own functions
and pins the same values: this file proves the SDK reads what the registry signs. The design's proof for A7: the SDK checks agreement,
delivery and verdict with no network. Each way to tamper fails with its own check; a check the documents given cannot make is said, never
passed. Red before: no module theprotocol.registry.acceptance.

The review of the first pass (session-code's reviewer) found five holes, each pinned below and red on the first pass: a --verdict file's own
verdict_digest stood for the registry's record; an unsigned verdict of a kind the registry recomputes was VALID with nothing anchoring it; a
member that is a list or an object (a kind ["attested"]) raised TypeError; and 20 of the module's rules could be removed with every test green
(a mutation sweep of 43 rules: the members, the type, the params, the checker's shape, the hours, the binding's shape, an empty delivery, the
verdict's type and evidence, the signature's shape and length, the first recorded verdict, the milestone rail, the key forms, the read's forms).
"""
from __future__ import annotations

import builtins
import copy
import hashlib
import json
import pathlib
import socket

import pytest

pytest.importorskip("cryptography")

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

from theprotocol.quantum import receipts  # noqa: E402

GOLDEN = json.loads((pathlib.Path(__file__).parent / "fixtures" / "acceptance_golden.json").read_text(encoding="utf-8"))
READ, ORDER, KEY = GOLDEN["acceptance_read"], GOLDEN["order_read"], GOLDEN["attestor_key"]
AGREEMENT, VERDICT = READ["agreement"]["agreement"], READ["verdicts"][0]["verdict"]
DELIVERABLE = ORDER["order"]["deliverable"]
ATTESTOR = AGREEMENT["checker"]["did"]
# the values AgentVault's tests/test_acceptance_golden_vector_v0677.py pins for the registry's own functions
SPEC_DIGEST = "sha256:dc2e557d018a25efa000c751082b1e1fd7930aabdfa3a12bb6bd836e9599c7c6"
AGREEMENT_DIGEST = "sha256:db2b2cb9b82dd82ce829fdcd4d90eeedd05dbe1ae0ddd56c5066859db703c161"
DELIVERY_DIGEST = "sha256:8ee7a843098663e2fd5e4e50ff68006df1ec2f5a9f6b6cdeb27df0365a0f7854"
VERDICT_DIGEST = "sha256:6047339336ddb660c819470665e7e39fa023ce965c342213ed14d68b6e3ec21e"
SIGNATURE_VALUE = "c8aGrjieL2tsy-mxa67xzVgKLCHEYEcd3VWuTwHkZO8bilE74kC_CrzY9-ApCg9PQolefliNGsHFlznvG0nSAg"
HINT = "pip install 'theprotocol-sdk[verify]'"

EXPECTED_LINES = [
    "ok   the agreement is a theprotocol.acceptance/1 as a registry records it (attested, checked by the agent "
    "did:theprotocol:6f1e3c2a-9b8d-4e7f-a1c2-b3d4e5f60718)",
    "ok   the verdict names this agreement (sha256:db2b2cb9b82dd82c)",
    "ok   the agreement binds this work and its spec (guild_work_order gwo_5e1d2c3b4a5f60718293a4b5)",
    "ok   the verdict names this delivery (sha256:8ee7a843098663e2)",
    "ok   the verdict is a theprotocol.acceptance-verdict/1 (passed)",
    "ok   the verdict names the agreed checker",
    "ok   the checker is neither party of the work",
    "ok   the verdict's Ed25519 signature verifies",
    "ok   it is signed with a key of the agreed checker",
    "ok   the verdict is the one the registry recorded (sha256:6047339336ddb660)",
    "VALID: the agreed checker's verdict on this delivery: the test (attested) PASSED (10 of 10 checked)",
]


def _A():
    from theprotocol.registry import acceptance
    return acceptance


def _golden_key():
    return Ed25519PrivateKey.from_private_bytes(hashlib.sha256(GOLDEN["seed_phrase"].encode()).digest())


def _resign(verdict, key=None):
    """A verdict signed again (by the golden test key unless another is given), as the registry's sign_verdict does."""
    return _A().sign_verdict(verdict, key or _golden_key())


def _signed_with(verdict, algorithm="Ed25519", extra=None, key=None):
    """A verdict signed as sign_verdict signs it, but with its signature's algorithm or members as given (the value still verifies)."""
    key = key or _golden_key()
    out = {k: v for k, v in verdict.items() if k != "signature"}
    out["signature"] = {"algorithm": algorithm, "public_key": _A().sign_verdict(verdict, key)["signature"]["public_key"], **(extra or {})}
    out["signature"]["value"] = receipts._b64url(key.sign(_A().signed_bytes(out)))
    return out


def _check(**over):
    A = _A()
    args = dict(agreement=copy.deepcopy(AGREEMENT), delivery=copy.deepcopy(DELIVERABLE), verdict=copy.deepcopy(VERDICT),
                checker_keys=[KEY["public_key_jwk"]], work=A.work_of_order(ORDER)[0], agreement_digest=AGREEMENT_DIGEST,
                verdict_digest=VERDICT_DIGEST)
    args.update(over)
    return A.verify_acceptance(**args)


def test_the_registrys_own_documents_verify_offline_and_say_passed():
    r = _check()
    assert r.ok and r.passed and r.outcome == "passed" and r.kind == "attested", r.lines()
    assert [c.id for c in r.checks] == list(_A().CHECK_IDS)
    assert all(c.ok is True for c in r.checks), r.lines()
    assert r.digests == {"agreement": AGREEMENT_DIGEST, "delivery": DELIVERY_DIGEST, "verdict": VERDICT_DIGEST}
    assert _A().spec_digest_of({"title": ORDER["order"]["title"], "spec": ORDER["order"]["spec"]}) == SPEC_DIGEST
    assert VERDICT["signature"]["value"] == SIGNATURE_VALUE
    assert r.lines() == EXPECTED_LINES


def test_the_canonical_json_is_the_registrys_own_byte_for_byte():
    A = _A()
    assert A.canonical is receipts.canonical and A.digest_of is receipts.digest_of     # the file both repositories pin by its SHA-256
    assert A.signed_bytes(VERDICT) == b"theprotocol.acceptance-verdict/1\n" + receipts.canonical(
        {**VERDICT, "signature": {k: v for k, v in VERDICT["signature"].items() if k != "value"}})


def _other_order():
    work = _A().work_of_order(ORDER)[0]
    return {**work, "ref": "gwo_000000000000000000000001"}


TAMPERED = {
    "the agreement changed": (lambda: dict(agreement={**AGREEMENT, "verdict_within_hours": 47}), "agreement_digest", None),
    "the registry recorded another agreement": (lambda: dict(agreement_digest="sha256:" + "0" * 64), "agreement_digest", None),
    "the delivery changed": (lambda: dict(delivery={"uri": DELIVERABLE["uri"] + "?v=2"}), "delivery", None),
    "the verdict's outcome changed": (lambda: dict(verdict={**VERDICT, "outcome": "failed"}), "signature", None),
    "signed by another key": (lambda: dict(verdict=_resign(VERDICT, Ed25519PrivateKey.generate())), "checker_key", None),
    "no key of the checker given": (lambda: dict(checker_keys=[]), "checker_key", None),
    "a verdict for another agreement": (lambda: dict(verdict=_resign({**VERDICT, "agreement_digest": "sha256:" + "1" * 64})),
                                        "agreement_digest", None),
    "another order": (lambda: dict(work=_other_order()), "binding", None),
    "the spec changed after": (lambda: dict(work={**_A().work_of_order(ORDER)[0], "spec": ORDER["order"]["spec"] + "!"}), "binding", None),
    "the attestor is the worker": (lambda: dict(work={**_A().work_of_order(ORDER)[0], "worker_did": ATTESTOR}), "independent", None),
    "the verdict names another checker": (lambda: dict(verdict=_resign({**VERDICT, "checker": {"kind": "agent", "did": "did:x:other"}})),
                                          "checker", None),
    "the registry recorded another verdict": (lambda: dict(verdict_digest="sha256:" + "2" * 64), "verdict_digest", None),
    "an agreement that pays on a pass": (lambda: dict(agreement={**AGREEMENT, "on_pass": "pay"}), "agreement", None),
    "a kind off the list": (lambda: dict(agreement={**AGREEMENT, "kind": "signed_claim"}), "agreement", None),
    "an outcome off the list": (lambda: dict(verdict=_resign({**VERDICT, "outcome": "passed_mostly"})), "verdict", None),
    # the rules the first pass left untested (each removed, every test stayed green: the review's mutation sweep)
    "an agreement with a member of its own": (lambda: dict(agreement={**AGREEMENT, "note": "x"}), "agreement", "its members are"),
    "an agreement of another type": (lambda: dict(agreement={**AGREEMENT, "type": "theprotocol.acceptance/2"}), "agreement",
                                     "type is theprotocol.acceptance/1"),
    "params that are no object": (lambda: dict(agreement={**AGREEMENT, "params": []}), "agreement", "params is an object"),
    "an attested test checked by the registry": (lambda: dict(agreement={**AGREEMENT, "checker": {"kind": "registry"}}), "agreement",
                                                 "a attested test is checked by agent"),
    "a checker that names a key of its own": (lambda: dict(agreement={**AGREEMENT, "checker": {**AGREEMENT["checker"],
                                                                                            "public_key": KEY["public_key_jwk"]}}),
                                              "agreement", "is checked by agent"),
    "an attestor named by no did": (lambda: dict(agreement={**AGREEMENT, "checker": {"kind": "agent", "did": ATTESTOR[len("did:"):]}}),
                                    "agreement", "is checked by agent"),
    "a verdict time of no hours": (lambda: dict(agreement={**AGREEMENT, "verdict_within_hours": 0}), "agreement", "verdict_within_hours"),
    "a verdict time past 720 hours": (lambda: dict(agreement={**AGREEMENT, "verdict_within_hours": 721}), "agreement",
                                      "verdict_within_hours"),
    "a verdict time that is a truth value": (lambda: dict(agreement={**AGREEMENT, "verdict_within_hours": True}), "agreement",
                                             "verdict_within_hours"),
    "a verdict time written as text": (lambda: dict(agreement={**AGREEMENT, "verdict_within_hours": "48"}), "agreement",
                                       "verdict_within_hours"),
    "a binding without its spec digest": (lambda: dict(agreement={**AGREEMENT, "binding": {k: v for k, v in AGREEMENT["binding"].items()
                                                                                             if k != "spec_digest"}}),
                                          "agreement", "the binding is"),
    "a binding on another rail": (lambda: dict(agreement={**AGREEMENT, "binding": {**AGREEMENT["binding"], "rail": "contract"}}), "agreement",
                                  "the binding is"),
    "an order's binding with a milestone number": (lambda: dict(agreement={**AGREEMENT, "binding": {**AGREEMENT["binding"], "seq": 1}}),
                                                   "agreement", "the binding is"),
    "an empty delivery": (lambda: dict(delivery={}, verdict=_resign({**VERDICT, "delivery_digest": receipts.digest_of({})})), "delivery",
                          "a non-empty JSON object"),
    "a verdict of another type": (lambda: dict(verdict=_resign({**VERDICT, "type": "theprotocol.acceptance-verdict/2"})), "verdict",
                                  "type is theprotocol.acceptance-verdict/1"),
    "a verdict with no evidence": (lambda: dict(verdict=_resign({k: v for k, v in VERDICT.items() if k != "evidence_digest"})), "verdict",
                                   "evidence_digest"),
    "an evidence digest that is no sha256": (lambda: dict(verdict=_resign({**VERDICT, "evidence_digest": "md5:" + "0" * 32})), "verdict",
                                             "evidence_digest"),
    "a signature on another algorithm": (lambda: dict(verdict=_signed_with(VERDICT, algorithm="EdDSA")), "signature",
                                         "the signature is {algorithm: Ed25519"),
    "a signature with a member of its own": (lambda: dict(verdict=_signed_with(VERDICT, extra={"kid": "k1"})), "signature",
                                             "the signature is {algorithm: Ed25519"),
    "a signature value of another length": (lambda: dict(verdict={**VERDICT, "signature": {**VERDICT["signature"],
                                                                                           "value": receipts._b64url(b"\0" * 63)}}),
                                            "signature", "not an Ed25519 signature"),
}


@pytest.mark.parametrize("name", sorted(TAMPERED))
def test_each_way_to_tamper_fails_with_its_own_check(name):
    over, check_id, words = TAMPERED[name]
    r = _check(**over())
    assert not r.ok and not r.passed, r.lines()
    assert r.check(check_id).ok is False, (name, r.lines())
    assert r.lines()[-1].startswith("NOT VALID") and check_id in r.lines()[-1]
    if words:
        assert words in r.check(check_id).detail, (name, r.check(check_id).detail)


def test_a_failed_verdict_is_valid_and_says_failed():
    r = _check(verdict=_resign({**VERDICT, "outcome": "failed", "reason": "two paragraphs are missing"}), verdict_digest=None)
    assert r.ok and not r.passed and r.outcome == "failed", r.lines()
    assert r.lines()[-1].startswith("VALID: the agreed checker's verdict on this delivery: the test (attested) FAILED")


def test_a_check_the_documents_given_cannot_make_is_said_never_passed():
    r = _check(work=None, verdict_digest=None)
    assert r.ok, r.lines()
    for cid in ("binding", "independent", "verdict_digest"):
        assert r.check(cid).ok is None, cid
    assert r.lines()[-1] == ("VALID: the agreed checker's verdict on this delivery: the test (attested) PASSED (7 of 10 checked; not "
                             "checked: binding, independent, verdict_digest)")


def _registry_kind(kind, params, outcome="passed", delivery=None):
    """An agreement the registry recomputes itself (schema, hash_match) and its own verdict on `delivery`: no signature, the registry the
    checker (services/acceptance.record_registry_verdict), and its digest as the registry records it."""
    A = _A()
    agreement = {**AGREEMENT, "kind": kind, "params": params, "checker": {"kind": "registry"}}
    verdict = {k: v for k, v in VERDICT.items() if k != "signature"}
    verdict.update(agreement_digest=A.digest_of(agreement), checker={"kind": "registry"}, outcome=outcome,
                   delivery_digest=A.digest_of(delivery if delivery is not None else DELIVERABLE))
    return agreement, verdict, A.digest_of(verdict)


def test_a_registry_recomputed_verdict_counts_only_as_the_one_the_registry_recorded():
    """It carries no signature, so nothing but the registry's record anchors it: beside the recorded digest it is the registry's own verdict;
    without it, it is NOT valid (the first pass called it valid: review finding 2)."""
    agreement, verdict, vd = _registry_kind("schema", {"schema": {"type": "object"}})
    r = _check(agreement=agreement, verdict=verdict, checker_keys=[], agreement_digest=None, verdict_digest=vd)
    assert r.ok and r.passed, r.lines()
    assert r.check("signature").ok is None and r.check("checker_key").ok is None and r.check("independent").ok is True
    assert "the registry's own" in r.check("signature").detail
    assert r.lines()[-1].startswith("VALID: the registry's own verdict on this delivery: the test (schema) PASSED")
    unanchored = _check(agreement=agreement, verdict=verdict, checker_keys=[], agreement_digest=None, verdict_digest=None)
    assert not unanchored.ok and not unanchored.passed and unanchored.check("verdict_digest").ok is False, unanchored.lines()
    assert "counts only as the one the registry recorded" in unanchored.check("verdict_digest").detail
    forged = _check(agreement=agreement, verdict={**verdict, "outcome": "failed"}, checker_keys=[], agreement_digest=None, verdict_digest=vd)
    assert not forged.ok and forged.check("verdict_digest").ok is False, forged.lines()


def test_a_hash_match_outcome_is_recomputed_from_the_delivery():
    """hash_match passes exactly when the delivery's digest is the one the agreement commits (DESIGN_2026-11-25_AGREED_TESTS.md, rung 1;
    services/acceptance_recompute.verdict_of): offline the outcome is recomputed, so a read that says otherwise is not valid."""
    A = _A()
    committed = A.digest_of(DELIVERABLE)
    for delivery, truth in ((DELIVERABLE, "passed"), ({"uri": DELIVERABLE["uri"] + "?v=2"}, "failed")):
        for outcome in ("passed", "failed", "could_not_check"):
            agreement, verdict, vd = _registry_kind("hash_match", {"delivery_digest": committed}, outcome=outcome, delivery=delivery)
            r = _check(agreement=agreement, delivery=delivery, verdict=verdict, checker_keys=[], agreement_digest=None, verdict_digest=vd)
            assert r.ok is (outcome == truth), (truth, outcome, r.lines())
            assert r.check("verdict").ok is (outcome == truth), (truth, outcome, r.lines())
            if outcome != truth:
                assert f"gives {truth}" in r.check("verdict").detail, r.check("verdict").detail
    for params in ({}, {"delivery_digest": "sha256:nothex"}, {"delivery_digest": committed, "also": 1}):
        agreement, verdict, vd = _registry_kind("hash_match", params)
        r = _check(agreement=agreement, verdict=verdict, checker_keys=[], agreement_digest=None, verdict_digest=vd)
        assert r.check("agreement").ok is False and "commits {delivery_digest" in r.check("agreement").detail, (params, r.lines())
    agreement, verdict, vd = _registry_kind("schema", {"schema": []})
    r = _check(agreement=agreement, verdict=verdict, checker_keys=[], agreement_digest=None, verdict_digest=vd)
    assert r.check("agreement").ok is False and "{schema: an object}" in r.check("agreement").detail, r.lines()


def test_the_command_line_refuses_a_forged_unsigned_verdict_with_no_record(tmp_path, capsys):
    """The review's repro: a schema test, a delivery that fails it, and a forged unsigned 'passed', with a bare agreement and no read: the
    first pass printed VALID and exited 0."""
    agreement, verdict, _vd = _registry_kind("schema", {"schema": {"type": "object", "required": ["x"]}}, delivery={"y": 1})
    files = {}
    for name, doc in (("a.json", agreement), ("d.json", {"y": 1}), ("v.json", verdict)):
        files[name] = tmp_path / name
        files[name].write_text(json.dumps(doc), encoding="utf-8")
    rc = _A().main(["--agreement", str(files["a.json"]), "--delivery", str(files["d.json"]), "--verdict", str(files["v.json"])])
    out = capsys.readouterr().out.splitlines()
    assert rc == 1 and out[-1].startswith("NOT VALID") and "verdict_digest" in out[-1], out


def _read_with(*verdicts):
    """The golden read with the verdicts given recorded, in that order, each under its digest."""
    return {**READ, "verdicts": [{"verdict": v, "verdict_digest": receipts.digest_of(v)} for v in verdicts]}


def test_a_verdict_files_own_digest_is_never_taken_for_the_registrys_record(tmp_path, capsys):
    """Review finding 1: a --verdict file wrapped as {verdict, verdict_digest} carried its own digest, which the first pass took for the
    registry's record (`given or recorded`): a verdict the registry never took passed as the recorded one."""
    failed = _resign({**VERDICT, "outcome": "failed", "reason": "two paragraphs are missing"})
    read, order, key = tmp_path / "read.json", tmp_path / "order.json", tmp_path / "key.json"
    read.write_text(json.dumps(_read_with(failed)))                  # the registry recorded FAILED for this delivery
    order.write_text(json.dumps(ORDER))
    key.write_text(json.dumps(KEY))
    wrapped = tmp_path / "wrapped.json"
    wrapped.write_text(json.dumps({"verdict": VERDICT, "verdict_digest": VERDICT_DIGEST}))      # the passed one, with its own digest
    assert _A().main(["--agreement", str(read), "--order", str(order), "--verdict", str(wrapped), "--key", str(key)]) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[-1] == "NOT VALID (9 of 10 checks held): verdict_digest", out
    assert _A().main(["--agreement", str(read), "--order", str(order), "--key", str(key)]) == 3       # the read's own verdict: failed
    capsys.readouterr()
    bare = tmp_path / "agreement.json"
    bare.write_text(json.dumps(AGREEMENT))                             # no read: the record is not known, so it is not checked
    assert _A().main(["--agreement", str(bare), "--order", str(order), "--verdict", str(wrapped), "--key", str(key)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert "--   the verdict is the one the registry recorded (the registry's digest of it was not given)" in out, out
    agreement, verdict, _vd = _registry_kind("schema", {"schema": {"type": "object", "required": ["x"]}}, outcome="failed")
    passed = {**verdict, "outcome": "passed"}
    reg = tmp_path / "reg.json"
    reg.write_text(json.dumps({"mode": "on", "agreement": {"agreement": agreement, "agreement_digest": receipts.digest_of(agreement)},
                               "verdicts": [{"verdict": verdict, "verdict_digest": receipts.digest_of(verdict)}]}))
    forged = tmp_path / "forged.json"
    forged.write_text(json.dumps({"verdict": passed, "verdict_digest": receipts.digest_of(passed)}))
    assert _A().main(["--agreement", str(reg), "--order", str(order), "--verdict", str(forged)]) == 1
    assert capsys.readouterr().out.splitlines()[-1].startswith("NOT VALID")


def test_the_first_verdict_recorded_for_the_delivery_is_the_one_that_counts(files, tmp_path, capsys):
    """One verdict per delivery: the first recorded counts (services/acceptance.verdict_for); a later one, were it ever recorded, does not."""
    failed = _resign({**VERDICT, "outcome": "failed"})
    for first, rc, words in ((VERDICT, 0, "PASSED"), (failed, 3, "FAILED")):
        read = tmp_path / "read.json"
        read.write_text(json.dumps(_read_with(first, failed if first is VERDICT else VERDICT)))
        assert _A().main(["--agreement", str(read), "--order", files["order.json"], "--key", files["attestor-key.json"]]) == rc
        assert f"the test (attested) {words}" in capsys.readouterr().out


def test_the_key_and_the_read_in_each_form_the_registry_serves(files, tmp_path, capsys):
    """The checker's key as a JWK, a list of JWKs, {keys: [...]} or the public-key route's answer; the agreement as the test's read, a
    recorded test_agreed payload {agreement, agreement_digest} (its digest then counts) or the agreement itself."""
    jwk = KEY["public_key_jwk"]
    v = tmp_path / "verdict.json"
    v.write_text(json.dumps(VERDICT))
    payload = tmp_path / "payload.json"
    for key_doc in (jwk, [jwk], {"keys": [jwk]}, KEY):
        k = tmp_path / "k.json"
        k.write_text(json.dumps(key_doc))
        assert _A().main(["--agreement", files["test.json"], "--order", files["order.json"], "--key", str(k)]) == 0, key_doc
        capsys.readouterr()
    payload.write_text(json.dumps(READ["agreement"]))
    assert _A().main(["--agreement", str(payload), "--order", files["order.json"], "--verdict", str(v),
                      "--key", files["attestor-key.json"]]) == 0
    assert "ok   the verdict names this agreement (sha256:db2b2cb9b82dd82c)" in capsys.readouterr().out
    payload.write_text(json.dumps({**READ["agreement"], "agreement_digest": "sha256:" + "0" * 64}))
    assert _A().main(["--agreement", str(payload), "--order", files["order.json"], "--verdict", str(v),
                      "--key", files["attestor-key.json"]]) == 1
    assert "the registry recorded sha256:000000000000000" in capsys.readouterr().out
    none = tmp_path / "none.json"
    none.write_text(json.dumps({"mode": "on", "agreement": None, "verdicts": []}))
    assert _A().main(["--agreement", str(none), "--order", files["order.json"], "--key", files["attestor-key.json"]]) == 1
    assert capsys.readouterr().out == "NOT VALID: the read names no agreed test for this work\n"


def test_a_contract_milestone_binds_its_title_and_terms_and_its_two_parties():
    """The other rail: a milestone's binding is {rail: contract_milestone, ref, seq, spec_digest of {title, terms}} and its parties are the
    client and the provider (services/acceptance.spec_digest and parties)."""
    A = _A()
    terms = {"scope": "the German translation", "pages": 12}
    work = {"rail": "contract_milestone", "ref": "ctr_5e1d2c3b", "seq": 2, "title": "Milestone 2: the translation", "terms": terms,
            "client_did": ORDER["order"]["poster_did"], "provider_did": ORDER["order"]["worker_did"]}
    spec = receipts.digest_of({"title": work["title"], "terms": terms})        # the registry's spec_digest, written out
    agreement = {**AGREEMENT, "binding": {"rail": "contract_milestone", "ref": work["ref"], "seq": 2, "spec_digest": spec}}
    verdict = _resign({**VERDICT, "agreement_digest": A.digest_of(agreement)})
    r = _check(agreement=agreement, verdict=verdict, work=work, agreement_digest=None, verdict_digest=None)
    assert r.ok and r.check("binding").ok is True and r.check("independent").ok is True, r.lines()
    assert r.check("binding").detail == "contract_milestone ctr_5e1d2c3b milestone 2"
    r = _check(agreement=agreement, verdict=verdict, work={**work, "terms": {**terms, "pages": 13}}, agreement_digest=None, verdict_digest=None)
    assert r.check("binding").ok is False, r.lines()
    r = _check(agreement=agreement, verdict=verdict, work={**work, "provider_did": ATTESTOR}, agreement_digest=None, verdict_digest=None)
    assert r.check("independent").ok is False, r.lines()
    r = _check(agreement=agreement, verdict=verdict, work={**work, "seq": 3}, agreement_digest=None, verdict_digest=None)
    assert r.check("binding").ok is False, r.lines()


def test_a_floating_point_number_in_the_delivery_is_refused_as_the_registry_refuses_it():
    r = _check(delivery={"score": 0.5})
    assert r.check("delivery").ok is False and "floating-point" in r.check("delivery").detail


def test_anything_that_is_not_the_documents_is_a_failed_check_never_an_exception():
    A = _A()
    for bad in (None, "x", 7, [], {}):
        r = A.verify_acceptance(bad, bad, bad, checker_keys=bad)
        assert not r.ok and [c.id for c in r.checks] == list(A.CHECK_IDS)


ODD = (["attested"], {"kind": "agent"}, None, 7, True, "x", 0.5, [[["deep"]]], {"a": [{"b": {}}]})


def _member_paths(doc, prefix=()):
    for k, v in doc.items():
        yield prefix + (k,)
        if isinstance(v, dict):
            yield from _member_paths(v, prefix + (k,))


def _set(doc, path, value):
    out = copy.deepcopy(doc)
    at = out
    for k in path[:-1]:
        at = at[k]
    at[path[-1]] = value
    return out


def test_no_member_of_any_document_makes_it_raise():
    """Review finding 3: a member that is a list or an object (a kind ["attested"], a checker kind {...}) raised TypeError from a lookup keyed
    by the document's own value. Every member of the agreement, the verdict, the work and the delivery, replaced by each odd value: a report,
    every check made or said, never an exception."""
    A = _A()
    work = A.work_of_order(ORDER)[0]
    made = 0
    for name, doc in (("agreement", AGREEMENT), ("verdict", VERDICT), ("work", work), ("delivery", DELIVERABLE)):
        for path in _member_paths(doc):
            for odd in ODD:
                r = _check(**{name: _set(doc, path, odd)})
                assert [c.id for c in r.checks] == list(A.CHECK_IDS), (name, path, odd)
                r.lines()
                made += 1
    for keys in ([{"kty": ["OKP"], "crv": {"a": 1}, "x": ["y"]}], {"keys": "x"}, {"public_key_jwk": ["x"]}, [[[KEY]]], "x"):
        assert [c.id for c in _check(checker_keys=keys).checks] == list(A.CHECK_IDS)
    assert made > 250
    deep = []
    for _ in range(5000):                       # deeper than the interpreter's recursion limit: canonical JSON raises RecursionError on it
        deep = [deep]
    for over in (dict(verdict={**VERDICT, "reason": deep}), dict(work={**work, "title": deep}), dict(delivery={"uri": deep}),
                 dict(agreement={**AGREEMENT, "params": {"x": deep}})):
        r = _check(**over)
        assert [c.id for c in r.checks] == list(A.CHECK_IDS) and not r.ok, list(over)


def test_the_command_line_prints_a_check_for_a_document_of_odd_members_never_a_traceback(files, tmp_path, capsys):
    for path, odd in ((("agreement", "agreement", "kind"), ["attested"]), (("agreement", "agreement", "checker", "kind"), ["agent"]),
                      (("verdicts",), [{"verdict": {"delivery_digest": ["x"]}}]), (("verdicts",), 7), (("verdicts",), {"a": 1}),
                      (("agreement", "agreement", "binding"), [1]), (("agreement", "agreement_digest"), ["x"])):
        t = tmp_path / "odd.json"
        t.write_text(json.dumps(_set(READ, path, odd)))
        assert _A().main(["--agreement", str(t), "--order", files["order.json"], "--key", files["attestor-key.json"]]) == 1, path
        assert capsys.readouterr().out.splitlines()[-1].startswith("NOT VALID"), path
    deep = tmp_path / "deep.json"
    deep.write_text("[" * 100000 + "]" * 100000)
    assert _A().main(["--agreement", str(deep), "--order", files["order.json"], "--key", files["attestor-key.json"]]) == 1
    assert capsys.readouterr().out.startswith("NOT VALID")


@pytest.fixture
def files(tmp_path):
    out = {}
    for name, doc in (("test.json", READ), ("order.json", ORDER), ("attestor-key.json", KEY)):
        p = tmp_path / name
        p.write_text(json.dumps(doc), encoding="utf-8")
        out[name] = str(p)
    return out


@pytest.fixture
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("the offline check opened a socket")
    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def test_the_command_line_checks_the_saved_reads_with_no_network(files, capsys, no_network):
    rc = _A().main(["--agreement", files["test.json"], "--order", files["order.json"], "--key", files["attestor-key.json"]])
    assert rc == 0
    assert capsys.readouterr().out.splitlines() == EXPECTED_LINES


def test_the_command_line_takes_a_bare_delivery_and_a_bare_verdict(files, tmp_path, capsys, no_network):
    d, v = tmp_path / "delivery.json", tmp_path / "verdict.json"
    d.write_text(json.dumps(DELIVERABLE))
    v.write_text(json.dumps(VERDICT))
    rc = _A().main(["--agreement", files["test.json"], "--delivery", str(d), "--verdict", str(v), "--key", files["attestor-key.json"]])
    out = capsys.readouterr().out.splitlines()
    assert rc == 0 and out[-1].endswith("PASSED (8 of 10 checked; not checked: binding, independent)"), out


def test_the_command_line_exit_codes_say_valid_failed_and_not_valid(files, tmp_path, capsys):
    failed, bare = tmp_path / "failed.json", tmp_path / "agreement.json"
    failed.write_text(json.dumps(_resign({**VERDICT, "outcome": "failed"})))
    bare.write_text(json.dumps(AGREEMENT))
    assert _A().main(["--agreement", str(bare), "--order", files["order.json"], "--verdict", str(failed),
                      "--key", files["attestor-key.json"]]) == 3
    assert "the test (attested) FAILED" in capsys.readouterr().out
    # beside the registry's read, which recorded the passed verdict for this delivery, the failed one is not the registry's
    assert _A().main(["--agreement", files["test.json"], "--order", files["order.json"], "--verdict", str(failed),
                      "--key", files["attestor-key.json"]]) == 1
    assert capsys.readouterr().out.splitlines()[-1] == "NOT VALID (9 of 10 checks held): verdict_digest"
    tampered = tmp_path / "order2.json"
    tampered.write_text(json.dumps({"order": {**ORDER["order"], "deliverable": {"uri": "https://example.org/other"}}}))
    capsys.readouterr()
    assert _A().main(["--agreement", files["test.json"], "--order", str(tampered), "--key", files["attestor-key.json"]]) == 1
    assert "no verdict for this delivery" in capsys.readouterr().out
    assert _A().main(["--agreement", files["test.json"], "--order", files["order.json"]]) == 1   # no key: checker_key fails
    assert capsys.readouterr().out.splitlines()[-1].startswith("NOT VALID (9 of 10 checks held): checker_key")


def test_a_withheld_deliverable_is_named_as_such(files, tmp_path, capsys):
    withheld = tmp_path / "withheld.json"
    withheld.write_text(json.dumps({"order": {**ORDER["order"], "deliverable": None, "deliverable_withheld": True}}))
    assert _A().main(["--agreement", files["test.json"], "--order", str(withheld), "--key", files["attestor-key.json"]]) == 1
    assert "withheld" in capsys.readouterr().out


def test_without_the_verify_extra_it_says_what_to_install_exactly_as_the_certificate_checker_does(files, capsys, monkeypatch):
    from theprotocol.registry import _needs
    real = builtins.__import__

    def refuse(name, *a, **kw):
        if name == "cryptography" or name.startswith("cryptography."):
            raise ModuleNotFoundError("No module named 'cryptography'", name="cryptography")
        return real(name, *a, **kw)
    monkeypatch.setattr(builtins, "__import__", refuse)
    assert _A().main(["--agreement", files["test.json"], "--order", files["order.json"], "--key", files["attestor-key.json"]]) == 2
    assert capsys.readouterr().out == _needs.MISSING + "\n" and HINT in _needs.MISSING


def test_the_module_reaches_for_no_network_at_all():
    import ast
    import inspect
    tree = ast.parse(inspect.getsource(_A()))
    imported = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | \
               {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert not [m for m in imported if any(w in m for w in ("urllib", "http", "socket", "requests", "ssl"))], imported


def test_the_package_exports_it_and_the_changelog_names_it_in_0_12_0():
    from theprotocol.registry import AcceptanceReport, verify_acceptance
    assert verify_acceptance is _A().verify_acceptance and AcceptanceReport is _A().AcceptanceReport
    readme = (pathlib.Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    changelog = readme.split("\n## Changelog\n", 1)[1]
    head, rest = changelog.split("**0.12.0**", 1)
    # The 0.12.0 wheel on PyPI carries the module (built after V0677), so its entry names it.
    assert "theprotocol.registry.acceptance" in rest.split("\n**", 1)[0] and "theprotocol.registry.acceptance" not in head
