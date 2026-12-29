"""87-TS stage 1: every check of the federation suite that uses both sides carries one mark for the case "two networks with a treaty",
the relation is read from the two public cards, and the report never counts what could not be measured as passed.

RED before the build: `federation_suite/treaty` does not exist. The control tests show each guard failing once: a check without a
mark, a mark naming no check, a mark outside the five, a not-measured line counted as passed.
"""
from __future__ import annotations

import copy

import pytest

from agentvault_registry.api_tests.federation_suite import runner as runner_mod
from agentvault_registry.api_tests.federation_suite.decorator import REGISTRY
from agentvault_registry.api_tests.federation_suite.rig import SANDBOX_REGISTRIES
from agentvault_registry.api_tests.federation_suite.treaty import marks as mk
from agentvault_registry.api_tests.federation_suite.treaty import relation as rel
from agentvault_registry.api_tests.federation_suite.treaty import report as rp


@pytest.fixture(scope="module")
def specs():
    runner_mod._discover_tests()
    return list(REGISTRY)


@pytest.fixture(scope="module")
def marks():
    return mk.load_marks()


def test_every_check_that_uses_both_sides_has_a_mark_and_no_mark_names_a_missing_check(specs, marks):
    p = mk.problems(specs, SANDBOX_REGISTRIES, marks)
    assert p == {"unmarked": [], "unknown": [], "invalid": []}, (
        "a check that uses both sides needs a mark in api_tests/federation_suite/treaty/treaty_marks.json "
        "(own, works, refused, one_network or not_measured, with a reason): " + str(p))


def test_the_marks_file_is_not_empty_and_every_mark_has_a_sentence_for_a_reason(marks):
    assert len(marks) >= 200
    assert all(len(v["reason"].split()) >= 4 for v in marks.values()), "a reason is a sentence, not a word"


def test_a_check_without_a_mark_is_found(specs, marks):
    both = [mk.check_id(s) for s in mk.both_sided(specs, SANDBOX_REGISTRIES, marks)]
    victim = next(c for c in both if c in marks and mk.uses_both_sides(next(s for s in specs if mk.check_id(s) == c), SANDBOX_REGISTRIES))
    without = {k: v for k, v in marks.items() if k != victim}
    assert mk.problems(specs, SANDBOX_REGISTRIES, without)["unmarked"] == [victim]


def test_a_mark_that_names_no_check_is_found(specs, marks):
    extra = dict(marks, **{"nowhere/no_such_check": {"mark": "own", "reason": "names a check that does not exist"}})
    assert mk.problems(specs, SANDBOX_REGISTRIES, extra)["unknown"] == ["nowhere/no_such_check"]


def test_a_mark_outside_the_five_or_without_a_reason_is_found(specs, marks):
    victim = sorted(marks)[0]
    bad = copy.deepcopy(marks)
    bad[victim] = {"mark": "works_mostly", "reason": "a mark the suite does not know"}
    assert mk.problems(specs, SANDBOX_REGISTRIES, bad)["invalid"] == [victim]
    bad[victim] = {"mark": "own", "reason": "  "}
    assert mk.problems(specs, SANDBOX_REGISTRIES, bad)["invalid"] == [victim]


def test_the_two_run_as_they_are_marks_are_the_only_ones_a_check_is_run_under(specs, marks):
    parts = mk.split([s for s in specs if mk.check_id(s) in marks], marks)
    assert set(mk.RUN_AS_THEY_ARE) == {"works", "own"}
    assert len(parts["works"]) == 1, "works counts only what really crosses the border: the plain payment"
    assert mk.check_id(parts["works"][0]) == "value_events/value_events_cross_registry_transfer_is_evented"
    assert sum(len(v) for v in parts.values()) == len(marks)


def test_no_chat_check_is_marked_as_working_between_two_networks(marks):
    chat = {k: v for k, v in marks.items() if k.startswith("chat_federation/")}
    assert "works" not in {v["mark"] for v in chat.values()}
    refused = [k for k, v in chat.items() if v["mark"] == "refused"]
    # 12, and since 90-MV point 1 the three room-door flows (room_doors_invitations, room_doors_links_and_search, room_doors_owners),
    # and since point 4 the erase flow (room_doors_erase)
    assert len(refused) == 16, "the 16 checks that send something to the other network are the refused ones"
    # the other two read what the registry says about itself (a lane parameter, the registry's own threads)
    assert {v["mark"] for k, v in chat.items() if k not in refused} == {"own"}


# ── the relation, read from the two public cards ─────────────────────────────────────────────────────────

def _card(td, root, treaties=(), opt_ins=()):
    return {"identity": {"trust_domain": td},
            "federation": {"licence": {"network": root, "treaties": [dict(partner_root=p, state=s) for p, s in treaties],
                                       "partner_opt_ins": [dict(partner_root=p, state=s) for p, s in opt_ins]}}}


def test_two_frames_of_one_network_are_one_network():
    a, b = _card("a.example", "root.example"), _card("b.example", "root.example")
    assert rel.relation(a, b)[0] == rel.ONE_NETWORK


def test_two_roots_are_two_networks_and_the_sentence_names_both():
    a, b = _card("a.example", "a.example"), _card("b.example", "b.example")
    r, why = rel.relation(a, b)
    assert r == rel.TWO_NETWORKS and "a.example" in why and "b.example" in why


def test_a_card_that_names_no_root_is_not_guessed():
    assert rel.relation(_card("a.example", ""), _card("b.example", "b.example"))[0] == rel.UNKNOWN
    assert rel.relation(None, None)[0] == rel.UNKNOWN


def test_a_treaty_is_active_only_when_both_cards_say_so():
    a = _card("a.example", "a.example", [("b.example", "active")], [("b.example", "active")])
    b = _card("b.example", "b.example", [("a.example", "active")], [("a.example", "active")])
    assert rel.treaty_between(a, b)[0] == "active"
    b_off = _card("b.example", "b.example", [("a.example", "active")], [("a.example", "severed")])
    st, why = rel.treaty_between(a, b_off)
    assert st == "not_active" and "severed" in why
    a_revoked = _card("a.example", "a.example", [("b.example", "revoked")], [("b.example", "active")])
    assert rel.treaty_between(a_revoked, b)[0] == "not_active"


def test_the_flow_is_offered_only_with_an_active_treaty_to_a_test_root():
    a = _card("a.example", "a.example", [("b.example", "active")])
    assert rel.treaty_with_test_root(a, ["b.example"])[0] is True
    assert rel.treaty_with_test_root(a, ["other.example"])[0] is False
    assert rel.treaty_with_test_root(a, [])[0] is False, "no test root named, nothing is offered"
    ended = _card("a.example", "a.example", [("b.example", "revoked")])
    assert rel.treaty_with_test_root(ended, ["b.example"])[0] is False
    assert rel.treaty_with_test_root(_card("a.example", ""), ["b.example"])[0] is False


# ── the report ────────────────────────────────────────────────────────────────────────────────────────────

def _v(outcome, mark="", **kw):
    return rp.Verdict(id=kw.pop("id", "c/x"), kind=kw.pop("kind", "check"), outcome=outcome, mark=mark, **kw)


def test_the_counts_put_a_passed_check_under_its_mark():
    vs = [_v("passed", "own"), _v("passed", "own"), _v("passed", "works"), _v("refused_as_expected"), _v("one_network"),
          _v("failed", expected="403", got="200"), _v("not_measured", reason="no operator")]
    assert rp.counts(vs) == {"works": 1, "own": 2, "refused_as_expected": 1, "one_network": 1, "failed": 1, "not_measured": 1}


def test_a_not_measured_line_is_never_counted_as_passed_and_the_exit_code_is_not_zero():
    assert rp.exit_code([_v("passed", "own"), _v("not_measured", reason="x")]) == 1
    assert rp.counts([_v("not_measured")])["works"] == 0 and rp.counts([_v("not_measured")])["own"] == 0


def test_the_exit_code_is_zero_only_when_nothing_failed_and_nothing_is_unmeasured():
    assert rp.exit_code([_v("passed", "own"), _v("refused_as_expected"), _v("one_network")]) == 0
    assert rp.exit_code([_v("failed", expected="403", got="200")]) == 1


def test_the_page_puts_the_counts_first_then_each_failure_with_expected_and_came():
    vs = [_v("passed", "own"), _v("failed", id="door/GET /x", kind="door", expected="403", got="200 {...}")]
    page = rp.render(vs, header={"relation": "two networks"})
    assert page.index("works 0 | own 1") < page.index("FAILURES (1)")
    assert "expected: 403" in page and "came:     200" in page and page.rstrip().endswith("exit code 1")


def test_an_unmarked_check_is_named_on_the_page():
    page = rp.render([_v("passed", "own")], header={}, problems={"unmarked": ["c/new_check"], "unknown": [], "invalid": []})
    assert "c/new_check" in page and "has no mark" in page
