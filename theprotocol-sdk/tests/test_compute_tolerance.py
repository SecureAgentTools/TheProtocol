"""V0683 83-PH (M4): numeric-tolerance/v1.0 in the SDK (theprotocol.compute.tolerance) and a registry's tolerance verdict
checked offline (theprotocol.registry.acceptance).

theprotocol.compute.tolerance is byte for byte the registry's services/numeric_tolerance.py (both pin its SHA-256), so a
poster's own check and the registry's verdict are the same code. A registry's tolerance verdict carries no signature
(the registry checked it); one that passes or fails names the committed opening as its evidence, and with the opening the
poster keeps, its outcome is recomputed here. Red before: no package theprotocol.compute, and the offline check did not
know the kind tolerance.
"""
from __future__ import annotations

import hashlib
import json
import pathlib

import pytest

from theprotocol.compute import tolerance as nt

PINNED = "022ff5c6d516f008b694ea6a50976d0493ea4e2030fcf1ffa71e5cd24d69d320"
REGISTRY_COPY = (pathlib.Path(__file__).resolve().parents[2] / "AgentVault" / "agentvault_registry" / "src"
                 / "agentvault_registry" / "services" / "numeric_tolerance.py")
SALT = "5a" * 16
PARAMS = {"template": "numeric-tolerance/v1.0", "metric": "linf", "epsilon": "1/100", "scale": 3, "items": 4,
          "checked": {"count": 2, "min_passed": 2}}
TRUTH = [["0.500"], ["1.250"], ["2.000"], ["3.125"]]
CLOSE = [["0.500"], ["1.255"], ["2.000"], ["3.120"]]        # the checked outputs within epsilon / 2
OFF = [["0.500"], ["1.270"], ["2.000"], ["3.125"]]          # one checked output twice epsilon off
OPENING = {"checked": [{"index": 1, "reference": ["1.250"]}, {"index": 3, "reference": ["3.125"]}], "salt": SALT}


def _A():
    from theprotocol.registry import acceptance
    return acceptance


def _docs(outputs, outcome, *, evidence=None, opening=OPENING):
    """An agreement as the registry records it, the delivery, and the registry's own verdict on it
    (services/acceptance.record_registry_verdict: no signature, the registry the checker) with its recorded digest."""
    A = _A()
    params = dict(PARAMS, opening_digest=nt.digest_of(opening))
    agreement = {"type": A.AGREEMENT_TYPE, "kind": "tolerance", "params": params, "checker": {"kind": "registry"},
                 "on_pass": "gate", "verdict_within_hours": 72,
                 "binding": {"rail": "guild_work_order", "ref": "gwo_compute_1", "seq": None,
                             "spec_digest": A.spec_digest_of({"title": "A batch", "spec": "Run the batch"})}}
    delivery = {"outputs": outputs}
    verdict = {"type": A.VERDICT_TYPE, "agreement_digest": A.digest_of(agreement), "delivery_digest": A.digest_of(delivery),
               "outcome": outcome, "evidence_digest": evidence or params["opening_digest"], "checker": {"kind": "registry"},
               "signed_at": "2026-12-07T16:00:00+00:00", "reason": "2 of 2 checked outputs within linf 1/100"}
    return agreement, delivery, verdict, A.digest_of(verdict)


def _check(agreement, delivery, verdict, vd, **over):
    return _A().verify_acceptance(agreement, delivery, verdict, checker_keys=[], verdict_digest=vd, **over)


def test_the_package_carries_the_registrys_bytes():
    assert hashlib.sha256(pathlib.Path(nt.__file__).read_bytes()).hexdigest() == PINNED


def test_the_package_copy_is_the_registrys_where_it_is_checked_out():
    if not REGISTRY_COPY.exists():
        pytest.skip("the AgentVault checkout beside this SDK does not carry it yet; the digest pin above still holds the bytes")
    assert REGISTRY_COPY.read_bytes() == pathlib.Path(nt.__file__).read_bytes()


def test_a_poster_commits_to_the_opening_and_checks_a_delivery_with_it():
    params = dict(PARAMS, opening_digest=nt.digest_of(OPENING))
    assert nt.params_problems(params) == [] and nt.opening_problems(params, OPENING) == []
    assert nt.outcome(params, OPENING, {"outputs": CLOSE})[0] == "passed"
    assert nt.outcome(params, OPENING, {"outputs": OFF})[0] == "failed"
    assert nt.rung_of(params) == 2


def test_a_registrys_tolerance_verdict_is_recomputed_with_the_opening():
    agreement, delivery, verdict, vd = _docs(CLOSE, "passed")
    r = _check(agreement, delivery, verdict, vd, opening=OPENING)
    assert r.ok and r.passed and r.kind == "tolerance", r.lines()
    assert "recomputed: 2 of 2 checked outputs within" in r.check("verdict").detail, r.lines()
    assert r.check("signature").ok is None and r.check("independent").ok is True
    plain = _check(agreement, delivery, verdict, vd)                 # without the opening: the registry's record anchors it
    assert plain.ok and plain.passed and "recomputed" not in plain.check("verdict").detail, plain.lines()
    unanchored = _A().verify_acceptance(agreement, delivery, verdict, checker_keys=[], opening=OPENING)
    assert not unanchored.ok and unanchored.check("verdict_digest").ok is False, unanchored.lines()


def test_a_verdict_the_opening_contradicts_is_not_valid():
    agreement, delivery, verdict, vd = _docs(OFF, "passed")
    r = _check(agreement, delivery, verdict, vd, opening=OPENING)
    assert not r.ok and r.check("verdict").ok is False, r.lines()
    assert "gives failed" in r.check("verdict").detail
    agreement, delivery, verdict, vd = _docs(OFF, "failed")
    assert _check(agreement, delivery, verdict, vd, opening=OPENING).ok


def test_a_tolerance_verdict_that_passes_or_fails_names_the_committed_opening():
    for outcome in ("passed", "failed"):
        agreement, delivery, verdict, vd = _docs(CLOSE, outcome, evidence="sha256:" + "ab" * 32)
        r = _check(agreement, delivery, verdict, vd)
        assert not r.ok and "names the committed opening" in r.check("verdict").detail, (outcome, r.lines())


def test_an_opening_that_is_not_the_committed_one_fails_the_recompute_it_asked_for():
    agreement, delivery, verdict, vd = _docs(CLOSE, "passed")
    r = _check(agreement, delivery, verdict, vd, opening={**OPENING, "salt": "6b" * 16})
    assert not r.ok and r.check("verdict").ok is False, r.lines()
    assert "not recomputed: the opening given: the opening's digest is not the one committed" in r.check("verdict").detail


def test_a_could_not_check_verdict_stays_valid_and_says_what_the_opening_gives():
    """The registry checks one delivery per opening: a later delivery gets could_not_check, named on that delivery."""
    agreement, delivery, verdict, vd = _docs(CLOSE, "could_not_check", evidence="sha256:" + "cd" * 32)
    r = _check(agreement, delivery, verdict, vd, opening=OPENING)
    assert r.ok and not r.passed and r.outcome == "could_not_check", r.lines()
    assert "with the opening it gives passed" in r.check("verdict").detail


def test_the_agreement_names_the_parameters_of_numeric_tolerance():
    agreement, delivery, verdict, vd = _docs(CLOSE, "passed")
    agreement["params"]["epsilon"] = 0.01
    r = _check(agreement, delivery, verdict, vd)
    assert r.check("agreement").ok is False and "a tolerance test's params.epsilon" in r.check("agreement").detail, r.lines()
    assert _A().CHECKER_OF_KIND["tolerance"] == "registry" and "tolerance" in _A().KINDS
    assert _A().tolerance_outcome(agreement, delivery, OPENING) == (None, "the agreement's parameters are not a tolerance test's")
    assert _A().tolerance_outcome({**agreement, "kind": "hash_match"}, delivery, OPENING) == (None, "not a tolerance test")
    agreement, delivery, verdict, vd = _docs(CLOSE, "passed")
    by_agent = {**agreement, "checker": {"kind": "agent", "did": "did:theprotocol:6f1e3c2a-9b8d-4e7f-a1c2-b3d4e5f60718"}}
    r = _check(by_agent, delivery, {**verdict, "agreement_digest": _A().digest_of(by_agent)}, vd)
    assert r.check("agreement").ok is False and "a tolerance test is checked by registry" in r.check("agreement").detail, r.lines()


def test_the_command_line_takes_the_opening(tmp_path, capsys):
    pytest.importorskip("cryptography")
    A = _A()
    agreement, delivery, verdict, vd = _docs(CLOSE, "passed")
    read = {"agreement": {"agreement": agreement, "agreement_digest": A.digest_of(agreement)},
            "verdicts": [{"verdict": verdict, "verdict_digest": vd}]}
    files = {}
    for name, doc in (("read", read), ("delivery", delivery), ("opening", OPENING), ("wrong", {**OPENING, "salt": "6b" * 16})):
        files[name] = tmp_path / f"{name}.json"
        files[name].write_text(json.dumps(doc), encoding="utf-8")
    base = ["--agreement", str(files["read"]), "--delivery", str(files["delivery"])]
    assert A.main(base + ["--opening", str(files["opening"])]) == 0
    out = capsys.readouterr().out
    assert "recomputed: 2 of 2 checked outputs within" in out and "VALID: the registry's own verdict" in out, out
    assert A.main(base + ["--opening", str(files["wrong"])]) == 1
    assert "not recomputed" in capsys.readouterr().out
