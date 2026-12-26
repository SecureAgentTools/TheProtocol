"""87-TS stage 3: the treaty suite's flow. Offered only between two networks that hold an active treaty, both roots named as test roots by this
console (so never on production); the tester's target fit says so with the reason; the result is one page whose exit code is 0 only when nothing
failed and nothing is unmeasured.

RED before: no `flow_treaty_suite_complete`, no `treaty-pair` need, no `relation.offered`.
"""
from __future__ import annotations

import copy
import importlib

import pytest

from agentvault_registry.api_tests.federation_suite.treaty import relation as rel
from agentvault_registry.api_tests.federation_suite.treaty import report as rp
from agentvault_registry.api_tests.federation_suite.treaty import runner as tr
from agentvault_registry.routers import admin_api_test as aat
from agentvault_registry.routers import mcp_tester as mt
from agentvault_registry.services import mcp_tester_targets as tt

A_ROOT, B_ROOT = "alpha.example.org", "partner.example.org"


def _card(root: str, partner: str = "", treaty_state: str = "active", opt_in: str = "active", tier_td: str = ""):
    return {"identity": {"trust_domain": tier_td or root},
            "federation": {"licence": {"network": root,
                                       "treaties": [{"partner_root": partner, "state": treaty_state}] if partner else [],
                                       "partner_opt_ins": [{"partner_root": partner, "state": opt_in}] if partner else []}}}


def test_offered_between_two_networks_with_an_active_treaty_and_both_roots_named():
    a, b = _card(A_ROOT, B_ROOT), _card(B_ROOT, A_ROOT)
    ok, why = rel.offered(a, b, [A_ROOT, B_ROOT])
    assert ok, why


def test_not_offered_inside_one_network():
    a, b = _card(A_ROOT), _card(A_ROOT, tier_td="beta.example.org")
    ok, why = rel.offered(a, b, [A_ROOT, B_ROOT])
    assert not ok and "not offered" in why


def test_not_offered_when_a_root_is_not_named_as_a_test_root_which_is_production():
    a, b = _card(A_ROOT, B_ROOT), _card(B_ROOT, A_ROOT)
    ok, why = rel.offered(a, b, [A_ROOT])                      # the partner's root is not a test root here
    assert not ok and B_ROOT in why
    ok2, why2 = rel.offered(a, b, [])
    assert not ok2 and "no test root" in why2


def test_not_offered_when_the_treaty_is_not_active_on_both_cards():
    a, b = _card(A_ROOT, B_ROOT), _card(B_ROOT, A_ROOT, treaty_state="severed")
    assert not rel.offered(a, b, [A_ROOT, B_ROOT])[0]
    c = _card(B_ROOT, A_ROOT, opt_in="severed")
    assert not rel.offered(a, c, [A_ROOT, B_ROOT])[0]
    assert not rel.offered(a, None, [A_ROOT, B_ROOT])[0]


def test_the_tester_says_per_target_whether_the_treaty_suite_fits_and_why_not():
    mk_t = lambda treaty: tt.Target(key="alpha", name="Alpha", url="http://a", trust_domain=A_ROOT, kind="frame", sandbox=True, sandbox_why="ok",
                                   treaty=treaty, treaty_why="its network holds an active treaty with the test root" if treaty
                                   else "its network holds no active treaty with a test root (partner.example.org)")
    fits, _ = tt.fits("treaty-pair", mk_t(True), [])
    assert fits
    fits, why = tt.fits("treaty-pair", mk_t(False), [])
    assert not fits and "no treaty with a test root" in why
    assert "treaty-pair" in tt.NEEDS_SENTENCE
    op = tt.Target(key="op", name="Op", url="http://o", trust_domain=A_ROOT, kind="operator", sandbox=True, sandbox_why="ok", treaty=True)
    assert not tt.fits("treaty-pair", op, [])[0]


def test_a_target_proof_reads_the_treaty_from_its_own_card():
    ok, why = tt.treaty_proof(_card(A_ROOT, B_ROOT), [A_ROOT, B_ROOT])
    assert ok, why
    ok, why = tt.treaty_proof(_card(A_ROOT, B_ROOT), [A_ROOT])
    assert not ok


def test_the_flow_is_registered_where_the_tester_looks():
    assert mt._SUPPORTED_FLOWS["flow_treaty_suite_complete"]
    assert mt._FLOW_NEEDS["flow_treaty_suite_complete"] == "treaty-pair"
    src = open(aat.__file__, encoding="utf-8").read()
    assert '"flow_treaty_suite_complete": ("flow_treaty_suite", "test_treaty_suite_flow")' in src
    mod = importlib.import_module("agentvault_registry.api_tests.categories.flow_treaty_suite.test_flow_treaty_suite")
    assert hasattr(mod.TestFlowTreatySuite, "test_treaty_suite_flow") and hasattr(mod.TestFlowTreatySuite, "test_treaty_suite_rows_flow")


def _v(outcome, mark="", kind="check", id="c/x"):
    return rp.Verdict(id, kind, outcome, mark=mark, reason="why" if outcome == rp.NOT_MEASURED else "", got="came" if outcome == rp.FAILED else "")


def test_the_flow_result_is_green_only_when_nothing_failed_and_nothing_is_unmeasured():
    ok = tr._flow_result([_v(rp.PASSED, "works"), _v(rp.PASSED, "own"), _v(rp.REFUSED_AS_EXPECTED, kind="row"), _v(rp.ONE_NETWORK)],
                         header={"relation": "two networks"}, problems={})
    assert ok["success"] and ok["flow_values"]["exit_code"] == 0
    assert ok["flow_values"]["summary"]["counts"] == {"works": 1, "own": 1, "refused_as_expected": 1, "one_network": 1, "failed": 0, "not_measured": 0}
    bad = tr._flow_result([_v(rp.PASSED, "works"), _v(rp.FAILED, "works")], header={}, problems={})
    assert not bad["success"] and bad["flow_values"]["exit_code"] == 1 and bad["flow_values"]["summary"]["failed"] == 1
    unmeasured = tr._flow_result([_v(rp.PASSED, "works"), _v(rp.NOT_MEASURED)], header={}, problems={})
    assert not unmeasured["success"] and unmeasured["flow_values"]["summary"]["skipped"] == 1
    assert "NOT MEASURED (1)" in unmeasured["flow_values"]["report"] and unmeasured["flow_values"]["report"].index("works 1") < 200


def test_the_fixtures_values_ride_the_run_record_in_a_row_that_is_never_counted():
    values = {"A": {"values": {"account_name": "treatysuite-a-person-0123456789"}, "not_made": {}}, "B": {"values": {}, "not_made": {"org_id": "x"}}}
    data = rp.Verdict("fixtures/values", rp.DATA, rp.PASSED, extra={"fixtures": values})
    res = tr._flow_result([_v(rp.PASSED, "works"), _v(rp.REFUSED_AS_EXPECTED, kind="row"), data], header={}, problems={})
    assert res["success"] and res["total_steps"] == 2 and res["successful_steps"] == 2
    assert res["flow_values"]["summary"]["total"] == 2 and res["flow_values"]["summary"]["counts"] == {
        "works": 1, "own": 0, "refused_as_expected": 1, "one_network": 0, "failed": 0, "not_measured": 0}
    row = [r for r in res["results"] if r["responseData"]["kind"] == rp.DATA]
    assert len(row) == 1 and row[0]["healthy"] and row[0]["responseData"]["extra"]["fixtures"] == values, "the host reads the values from the stored row"
    assert "fixtures/values" not in res["flow_values"]["report"]
    # a data row never turns a run red or green by itself: with a failed check beside it the run stays red, with only data it counts nothing
    assert not tr._flow_result([_v(rp.FAILED, "works"), data], header={}, problems={})["success"]
    assert rp.counts([data]) == {k: 0 for k in rp.COUNT_KEYS} and rp.exit_code([data]) == 0


def test_an_unmarked_check_makes_the_run_red_and_is_named_on_the_page():
    res = tr._flow_result([_v(rp.PASSED, "works")], header={}, problems={"unmarked": ["cat/new_check"], "unknown": [], "invalid": []})
    assert not res["success"]
    assert "cat/new_check" in res["flow_values"]["report"] and "no mark" in res["flow_values"]["report"]


def test_a_run_that_did_not_start_counts_nothing_as_passed():
    res = tr._refusal("the registries are of one network")
    assert not res["success"] and res["flow_values"]["summary"]["passed"] == 0 and "NOT run" in res["error"]


class _Outcome:
    def __init__(self, state, **kw):
        self.state = state
        self.skip_reason = kw.get("skip_reason")
        self.skip_code = kw.get("skip_code")
        self.failure_detail = kw.get("failure_detail")
        self.error_repr = kw.get("error_repr")


class _Spec:
    category, name = "value_events", "x"


def test_a_checks_outcome_maps_to_its_verdict_and_a_vacuous_pass_is_not_measured():
    s = _Spec()
    assert tr._outcome_verdict(s, _Outcome("passed"), "works").outcome == rp.PASSED
    assert tr._outcome_verdict(s, _Outcome("failed", failure_detail="no event"), "own").outcome == rp.FAILED
    assert tr._outcome_verdict(s, _Outcome("errored", error_repr="boom"), "own").outcome == rp.FAILED
    v = tr._outcome_verdict(s, _Outcome("vacuous"), "own")
    assert v.outcome == rp.NOT_MEASURED and "nothing" in v.reason
    v = tr._outcome_verdict(s, _Outcome("skipped", skip_reason="transport lost", skip_code="transport_lost"), "own")
    assert v.outcome == rp.NOT_MEASURED and "transport_lost" in v.reason
