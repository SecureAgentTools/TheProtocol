"""87-TS --life (the doors and the refusals with every act off, after the treaty was ended, and after it was opened again): the parts of it that
run inside the registry. The partners page is read into the numbers that must come back; the ended phase expects every row REFUSED, the plain
payment included, and does not need the treaty to read active; the state phase reads the page and runs no row.

The control tests show each guard failing once: a payment that still works after the end, a refusal without a reason, a cap that changed, a
switch that came back different, a page that could not be read, a flow that does not know the phase.
"""
from __future__ import annotations

import copy

import pytest

from agentvault_registry.api_tests.federation_suite.treaty import life
from agentvault_registry.api_tests.federation_suite.treaty import refused as rf
from agentvault_registry.api_tests.federation_suite.treaty import relation as rel
from agentvault_registry.api_tests.federation_suite.treaty import report as rp
from agentvault_registry.api_tests.federation_suite.treaty import rows as rows_mod
from agentvault_registry.api_tests.federation_suite.treaty import runner as tr
from agentvault_registry.api_tests.federation_suite.treaty.sides import Answer

from tests.test_treaty_suite_flow_87ts import A_ROOT, B_ROOT, _card
from tests.test_treaty_suite_rows_87ts import _ctx, _row


def _page(root="partner.example.org", treaty="active", acts=None, cap="100", shares=None, reserved="0", reservations=(), root_state="active"):
    acts = acts or {"guild": "off", "contracts": "off", "a2a": "on", "audit_grants": "on"}
    return {
        "roots": [{"trust_domain": root, "state": root_state}, {"trust_domain": "old.example.org", "state": "revoked"}],
        "opt_ins": [
            {"trust_domain": "old.example.org", "treaty": "severed", "opted_in_at": "2026-12-13T07:25:51+00:00", "frames": [], "acts": []},
            {"trust_domain": root, "treaty": treaty, "opted_in_at": "2026-12-20T05:32:03+00:00", "open_dead_letter_count": 0,
             "frames": [{"trust_domain": root, "fx_cap": cap,
                         "inbound": {"currency": "PTN", "window_hours": 24, "cap": cap, "moved": "8.9", "reserved": "0", "room": "91", "open": []},
                         "outbound": {"numbers": {"currency": "SBXA", "cap": cap, "reserved": reserved, "moved": "5", "window_hours": 24, "reserved_by_act": {}},
                                      "shares": shares or {"work_pct": "50", "a2a_pct": "20"}, "reservations": list(reservations)}}],
             "acts": [{"act": k, "mode": v} for k, v in acts.items()]},
        ],
    }


def test_the_page_is_read_into_the_numbers_that_must_come_back():
    s = life.state_of(_page(), "partner.example.org")
    assert s["error"] is None and s["treaty"] == "active" and s["root"] == "active"
    assert s["acts"] == {"guild": "off", "contracts": "off", "a2a": "on", "audit_grants": "on"}
    assert s["caps"]["partner.example.org"]["fx_cap"] == "100" and s["caps"]["partner.example.org"]["window_hours"] == 24
    assert s["shares"]["partner.example.org"] == {"work_pct": "50", "a2a_pct": "20"}


def test_an_older_severed_entry_of_the_same_root_never_hides_the_active_one():
    p = _page()
    p["opt_ins"].insert(0, {"trust_domain": "partner.example.org", "treaty": "severed", "opted_in_at": "2026-12-30T00:00:00+00:00", "frames": [], "acts": []})
    assert life.entry_for(p, "partner.example.org")["treaty"] == "active"
    assert life.entry_for(_page(treaty="severed"), "partner.example.org")["treaty"] == "severed", "with no active one the newest entry answers"


def test_a_page_that_cannot_be_read_or_holds_no_entry_says_so_and_is_never_equal_to_anything():
    assert life.state_of(None, "partner.example.org")["error"]
    assert "no opt-in entry" in life.state_of(_page(), "someone.else.example.org")["error"]
    ok = {"A": life.state_of(_page(), "partner.example.org")}
    bad = {"A": life.state_of(None, "partner.example.org")}
    assert life.differences(ok, bad) and "not comparable" in life.differences(ok, bad)[0]
    assert life.differences(bad, bad) and "not comparable" in life.differences(bad, bad)[0], "two unreadable pages are not 'the same'"


def test_a_standing_network_that_comes_back_the_same_has_no_differences_and_what_was_only_used_is_not_compared():
    before = {"A": life.state_of(_page(), "partner.example.org")}
    after = {"A": life.state_of(_page(reserved="3"), "partner.example.org")}
    after["A"]["caps"]["partner.example.org"]["fx_cap"] = "100"
    assert life.differences(before, after) == []


@pytest.mark.parametrize("mutate,word", [
    (dict(acts={"guild": "off", "contracts": "off", "a2a": "off", "audit_grants": "on"}), "acts"),
    (dict(cap="50"), "caps"),
    (dict(shares={"work_pct": "50", "a2a_pct": "10"}), "shares"),
    (dict(treaty="draining"), "treaty"),
    (dict(root_state="revoked"), "root"),
])
def test_each_thing_that_came_back_different_is_named(mutate, word):
    before = {"A": life.state_of(_page(), "partner.example.org")}
    after = {"A": life.state_of(_page(**mutate), "partner.example.org")}
    d = life.differences(before, after)
    assert d and word in d[0], d


def test_open_reservations_are_counted_and_an_unreadable_page_is_none_not_zero():
    assert life.open_reservations(life.state_of(_page(), "partner.example.org")) == 0
    assert life.open_reservations(life.state_of(_page(reserved="2.5"), "partner.example.org")) == 1
    assert life.open_reservations(life.state_of(_page(reservations=[{"id": "r1"}]), "partner.example.org")) == 1
    assert life.open_reservations(life.state_of(None, "partner.example.org")) is None


def test_the_ended_table_is_every_row_of_the_suite_expected_refused_and_no_switch_decides_one():
    plain = rows_mod.table() + rows_mod.payment_rows()
    ended = rows_mod.ended_rows()
    assert [r.id for r in ended] == [r.id for r in plain]
    assert any(r.id.startswith("payment/") for r in ended), "the plain payments, which worked, are in it"
    assert all(r.expect == "refused" and r.act_key is None and r.undo is None for r in ended if r.id not in rows_mod.NOT_AN_ACT)
    assert {r.id for r in ended if r.id in rows_mod.NOT_AN_ACT} == {"guild/board_polls_peers"}      # a reading of the board is no act
    assert all("severed" in " ".join(g for grp in r.words for g in grp) for r in ended if r.id not in rows_mod.NOT_AN_ACT)
    assert any(r.expect == "works" for r in plain), "control: the standing table does carry rows that work"


async def test_a_payment_that_still_works_after_the_end_is_a_failure_and_a_refusal_with_its_reason_passes():
    pay = next(r for r in rows_mod.ended_rows() if r.id == "payment/a_to_b")
    ctx = _ctx({k: "off" for k in life.ACTS})
    ok = Answer(200, '{"status": "completed"}')
    refusal = Answer(403, "nt-b.example is a registry of another network: the treaty with it has ended, nothing was sent")

    async def works(_ctx):
        return ok

    async def refuses(_ctx):
        return refusal
    v = await rf.run_row(ctx, rows_mod.replace(pay, run=works))
    assert v.outcome == rp.FAILED and "WORKS" in v.got, "control: a payment that still works after the end is red"
    v = await rf.run_row(_ctx({k: "off" for k in life.ACTS}), rows_mod.replace(pay, run=refuses))
    assert v.outcome == rp.REFUSED_AS_EXPECTED, v.got


async def test_a_refusal_after_the_end_that_gives_no_reason_is_a_failure():
    pay = next(r for r in rows_mod.ended_rows() if r.id == "payment/b_to_a")

    async def silent(_ctx):
        return Answer(403, "Forbidden")
    v = await rf.run_row(_ctx({k: "off" for k in life.ACTS}), rows_mod.replace(pay, run=silent))
    assert v.outcome == rp.FAILED and "does not say" in v.got


def test_the_ended_phase_is_offered_where_the_cards_no_longer_read_an_active_treaty_and_the_other_phases_are_not():
    a, b = _card(A_ROOT, B_ROOT, treaty_state="ended"), _card(B_ROOT, A_ROOT, treaty_state="ended")
    assert not rel.offered(a, b, [A_ROOT, B_ROOT])[0]
    ok, why = rel.offered(a, b, [A_ROOT, B_ROOT], ended=True)
    assert ok and "after the end" in why
    one = _card(A_ROOT), _card(A_ROOT, tier_td="beta.example.org")
    assert not rel.offered(one[0], one[1], [A_ROOT, B_ROOT], ended=True)[0], "inside one network the life run is not offered, ended or not"
    assert not rel.offered(a, b, [A_ROOT], ended=True)[0], "a root the console does not name as a test root is never offered, ended or not"


async def test_a_phase_the_flow_does_not_know_runs_nothing():
    res = await tr.run_treaty_suite(phase="half_open")
    assert res["success"] is False and "unknown phase" in (res["error"] or "")
    assert res["flow_values"]["summary"]["counts"]["works"] == 0


def test_the_phases_are_the_four_of_the_life_run_and_the_state_read():
    assert tr.PHASES == ("standing", "acts_off", "ended", "reopened", "state")
