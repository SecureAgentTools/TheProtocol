"""V0677 77-A11 (order gwo_f6b156c4bb0c7c6acaa74ecb; DESIGN_2026-11-25_AGREED_TESTS.md, part A11): an organization's compliance pack requires an agreed
test on its own Guild orders at or above an amount (the rule `agreed_tests`), without a database.

  - the checker: agreed_tests takes order_amount (an amount from 0 to 1e9, the frame's currency; 0: every order) and a mode, nothing else;
  - the decision: an order at or above the amount with no agreed test is refused under enforce and counted under shadow; an order with a test, or under
    the amount, passes; the lowest enforced amount binds, then the lowest shadow one;
  - the ceiling: the rule acts at most as the agreed tests' own switch lets them (GUILD_ACCEPTANCE_MODE off: nothing; shadow: counted only; on: as the
    pack says), the four older rules are untouched by it, and the organization page and the signed report state the mode the rule acts at;
  - off is byte-inert: with either switch off the award's gate reads nothing (a database that fails on any touch);
  - the gate sits in the Guild's award (both organization doors award through it), after the bid is read and before the claim, and moves nothing.
The rule on a real database: test_pack_agreed_tests_v0677_db.py. Red before: agreed_tests is outside the allowed set and the gate does not exist.
"""
from __future__ import annotations

import inspect
from decimal import Decimal as Dec

import pytest
from fastapi import HTTPException

from agentvault_registry.services import compliance_packs as cp
from agentvault_registry.services import content_changes as cc
from agentvault_registry.services import pack_rules as pr


@pytest.fixture(autouse=True)
def _switches(monkeypatch):
    for k in ("COMPLIANCE_PACKS_MODE", "GUILD_ACCEPTANCE_MODE", "QUANTUM_WORKLOADS_MODE", "AUDIT_LOG_RETENTION_DAYS"):
        monkeypatch.delenv(k, raising=False)


def packs_of(*bodies):
    return {"compliance_packs": {f"p{i}": {"agreed_tests": b} for i, b in enumerate(bodies)}}


# ── the checker ──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_checker_takes_agreed_tests_with_an_order_amount_and_a_mode(monkeypatch):
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    assert "agreed_tests" in cp.RULES
    assert cp.check_pack("supervisor", {"rules": {"agreed_tests": {"order_amount": 5000, "mode": "enforce"}}}) == {
        "agreed_tests": {"order_amount": 5000, "mode": "enforce"}}
    assert cp.check_pack("supervisor", {"rules": {"agreed_tests": {"order_amount": 0}}}) == {
        "agreed_tests": {"order_amount": 0, "mode": "shadow"}}                       # 0: every order; a rule voted with no mode reads shadow
    # the content-change checker, the way a proposal meets it (the route's 422)
    v = cc.check_content("compliance_pack", "supervisor", {"rules": {"agreed_tests": {"order_amount": 2500.5}, "reporting": {"interval_days": 30}}},
                         org_id="org-1")
    assert v["ok"] is True and v["after"]["agreed_tests"] == {"order_amount": 2500.5, "mode": "shadow"}


@pytest.mark.parametrize("body,bit", [
    ({"order_amount": -1}, "order_amount"),
    ({"order_amount": "lots"}, "order_amount"),
    ({"order_amount": True}, "order_amount"),
    ({"order_amount": 1_000_000_001}, "order_amount"),
    ({"order_amount": 10, "kinds": ["ci"]}, "kinds"),                                 # a sub-rule outside its set
    ({}, "at least one of order_amount"),
    ({"mode": "enforce"}, "at least one of order_amount"),                           # a mode alone is no rule
    ({"order_amount": 10, "mode": "on"}, "mode"),
])
def test_an_agreed_tests_rule_outside_its_set_is_refused_naming_the_field(monkeypatch, body, bit):
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "shadow")
    with pytest.raises(cp.PackRefused) as e:
        cp.check_pack("supervisor", {"rules": {"agreed_tests": body}})
    assert "(rules.agreed_tests" in e.value.sentence and bit in e.value.sentence, e.value.sentence
    assert "a pack takes" not in e.value.sentence, e.value.sentence                  # the rule's own refusal, never "outside the allowed set" for the rule



BEFORE_THE_RULE = ("data_residency", "retention", "approval_thresholds", "reporting")       # the closed set as it stood on V0676 (b953b8e10)


@pytest.mark.parametrize("acceptance", [None, "off", "bogus"])
def test_while_agreed_tests_are_off_the_checker_answers_exactly_as_before_the_rule(monkeypatch, acceptance):
    """The design's never-do 6 at the proposal: with GUILD_ACCEPTANCE_MODE off a pack cannot take agreed_tests (A1's own routes answer 403 then), and
    every sentence the checker says is the one it said before this part: the closed set it names is the four rules."""
    if acceptance is not None:
        monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", acceptance)
    four = ", ".join(BEFORE_THE_RULE)
    assert cp.rules_taken() == BEFORE_THE_RULE
    with pytest.raises(cp.PackRefused) as e:
        cp.check_pack("supervisor", {"rules": {"agreed_tests": {"order_amount": 10, "mode": "enforce"}}})
    assert e.value.sentence == f"agreed_tests is outside the allowed set: a pack takes {four} (rules.agreed_tests)", e.value.sentence
    with pytest.raises(cp.PackRefused) as e:
        cp.check_pack("supervisor", {"rules": {}})
    assert e.value.sentence == f"rules is an object with at least one of {four} (rules)", e.value.sentence
    v = None
    with pytest.raises(cc.ContentRefused) as e:                                            # the content-change checker, the way a proposal meets it
        v = cc.check_content("compliance_pack", "supervisor", {"rules": {"agreed_tests": {"order_amount": 10}}}, org_id="org-1")
    assert v is None and "outside the allowed set" in str(e.value)
    assert cp.check_pack("supervisor", {"rules": {"reporting": {"interval_days": 30}}}) == {"reporting": {"interval_days": 30, "mode": "shadow"}}


@pytest.mark.parametrize("acceptance", ["shadow", "on"])
def test_with_agreed_tests_shadow_or_on_a_pack_takes_the_rule(monkeypatch, acceptance):
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", acceptance)
    assert cp.rules_taken() == BEFORE_THE_RULE + ("agreed_tests",)
    assert cp.check_pack("supervisor", {"rules": {"agreed_tests": {"order_amount": 10}}}) == {"agreed_tests": {"order_amount": 10, "mode": "shadow"}}

# ── the decision ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _d(settings, amount, has_test=False, frame="enforce"):
    d = pr.agreed_tests_decision(settings, Dec(str(amount)), has_test, frame=frame)
    return None if d is None else (d.outcome, d.pack, d.threshold)


def test_an_order_at_or_above_the_amount_without_a_test_is_refused_under_enforce_and_counted_under_shadow(monkeypatch):
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    s = packs_of({"order_amount": 1000, "mode": "enforce"})
    assert _d(s, 1000) == ("refused", "p0", Dec("1000"))                           # at the amount: refused (at or above, as approval_thresholds)
    assert _d(s, 5000) == ("refused", "p0", Dec("1000"))
    assert _d(s, "999.99") is None                                                  # under the amount: passes
    assert _d(s, 5000, has_test=True) is None                                       # it carries an agreed test: passes
    assert _d(s, 5000, frame="shadow") == ("would_refuse", "p0", Dec("1000"))       # the frame's shadow only counts
    assert _d(s, 5000, frame="off") is None                                         # the frame's off decides nothing
    assert _d(packs_of({"order_amount": 1000}), 5000) == ("would_refuse", "p0", Dec("1000"))   # a rule voted with no mode reads shadow
    assert _d(packs_of({"order_amount": 0, "mode": "enforce"}), "0.01") == ("refused", "p0", Dec("0"))   # 0: every order
    assert _d({}, 5000) is None and _d({"compliance_packs": {"p": {"retention": {"audit_log_days": 90}}}}, 5000) is None


def test_the_lowest_enforced_amount_binds_then_the_lowest_shadow_one(monkeypatch):
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    s = {"compliance_packs": {"a-strict": {"agreed_tests": {"order_amount": 5000, "mode": "enforce"}},
                              "b-watch": {"agreed_tests": {"order_amount": 100, "mode": "shadow"}},
                              "c-strict": {"agreed_tests": {"order_amount": 2000, "mode": "enforce"}}}}
    assert _d(s, 3000) == ("refused", "c-strict", Dec("2000"))
    assert _d(s, 9000) == ("refused", "c-strict", Dec("2000"))
    assert _d(s, 500) == ("would_refuse", "b-watch", Dec("100"))                   # no enforced amount reached: the shadow one counts it
    assert _d(s, 50) is None


# ── the ceiling: the agreed tests' own switch ────────────────────────────────────────────────────────────────────────────────────────────────────

RANK = ("off", "shadow", "enforce")
CEILING = {"off": "off", "shadow": "shadow", "on": "enforce"}                          # GUILD_ACCEPTANCE_MODE's words, as a pack rule's modes


@pytest.mark.parametrize("acceptance", [None, "off", "bogus", "shadow", "on", " ON "])
@pytest.mark.parametrize("frame", ["off", "shadow", "enforce"])
@pytest.mark.parametrize("own", [None, "shadow", "enforce"])
def test_the_rule_acts_at_most_as_the_agreed_tests_switch_lets_them(monkeypatch, acceptance, frame, own):
    if acceptance is not None:
        monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", acceptance)
    ceiling = CEILING.get((acceptance or "off").strip().lower(), "off")
    want = RANK[min(RANK.index(frame), RANK.index(ceiling), RANK.index(own or "shadow"))]        # the lowest of the three
    body = {"order_amount": 10, **({"mode": own} if own else {})}
    assert cp.rule_ceiling("agreed_tests") == ceiling
    assert cp.effective_mode_for("agreed_tests", body, frame) == want
    got = _d(packs_of(body), 10, frame=frame)
    assert (got[0] if got else None) == {"off": None, "shadow": "would_refuse", "enforce": "refused"}[want]


def test_the_spot_cases_of_the_ceiling(monkeypatch):
    body = {"order_amount": 10, "mode": "enforce"}
    assert cp.effective_mode_for("agreed_tests", body, "enforce") == "off"                     # agreed tests off (unset): the rule does nothing
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "shadow")
    assert cp.effective_mode_for("agreed_tests", body, "enforce") == "shadow"                  # agreed tests in shadow: the rule only counts
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    assert cp.effective_mode_for("agreed_tests", body, "enforce") == "enforce"


def test_the_four_older_rules_keep_the_lower_of_the_frames_and_their_own_whatever_the_agreed_tests_switch(monkeypatch):
    n = 0
    for acceptance in ("off", "shadow", "on"):
        monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", acceptance)
        for rule in ("data_residency", "retention", "approval_thresholds", "reporting"):
            assert cp.rule_ceiling(rule) == "enforce"
            for frame in cp.FRAME_MODES:
                for own in (None, "shadow", "enforce"):
                    body = {} if own is None else {"mode": own}
                    assert cp.effective_mode_for(rule, body, frame) == cp.effective_mode(body, frame)
                    n += 1
    assert n == 3 * 4 * 3 * 3


def test_the_organization_page_and_the_signed_report_state_the_mode_the_rule_acts_at(monkeypatch):
    from agentvault_registry.services import pack_report
    body = {"order_amount": 10, "mode": "enforce"}
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "shadow")
    view = {r["rule"]: r["packs"] for r in pr.rules_view(packs_of(body), "enforce")}
    assert view["agreed_tests"] == [{"pack": "p0", "own_mode": "enforce", "effective_mode": "shadow", "values": {"order_amount": 10}}]
    assert pack_report.rules_section({"agreed_tests": body}, "enforce") == [{"rule": "agreed_tests", "mode": "enforce", "effective": "shadow"}]
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    assert pack_report.rules_section({"agreed_tests": body}, "enforce") == [{"rule": "agreed_tests", "mode": "enforce", "effective": "enforce"}]
    assert [e.mode for e in pr.rule_entries(packs_of(body), "agreed_tests", frame="enforce")] == ["enforce"]



def test_while_agreed_tests_are_off_the_page_lists_the_four_rules_unless_a_pack_carries_agreed_tests(monkeypatch):
    body = {"order_amount": 10, "mode": "enforce"}
    other = {"compliance_packs": {"p0": {"reporting": {"interval_days": 30}}}}
    assert [r["rule"] for r in pr.rules_view(other, "enforce")] == list(BEFORE_THE_RULE)     # off: the page as it was before this part
    assert [r["rule"] for r in pr.rules_view({}, "enforce")] == list(BEFORE_THE_RULE)
    view = {r["rule"]: r["packs"] for r in pr.rules_view(packs_of(body), "enforce")}       # a pack stored while they were on: shown, honestly off
    assert list(view) == list(BEFORE_THE_RULE) + ["agreed_tests"]
    assert view["agreed_tests"] == [{"pack": "p0", "own_mode": "enforce", "effective_mode": "off", "values": {"order_amount": 10}}]
    assert [r["rule"] for r in pr.rules_view({}, "enforce", rules=["agreed_tests"])] == list(BEFORE_THE_RULE) + ["agreed_tests"]   # rows in the window
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "shadow")
    assert [r["rule"] for r in pr.rules_view({}, "enforce")] == list(BEFORE_THE_RULE) + ["agreed_tests"]

# ── the gate ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

class _NoTouch:
    """A database that records ANY touch, and fails it: the gate under a switch that is off reads nothing at all. The touch is RECORDED, because the
    gate's own fail-open path catches the failure (an exception alone would be swallowed and the test could not fail)."""
    def __init__(self):
        self.touched = []

    def __getattr__(self, name):
        self.touched.append(name)
        raise AssertionError(f"the gate touched the database ({name}) with a switch off")


ORDER = {"id": "gwo_a11", "poster_did": "did:a:treasury", "bounty": Dec("5000"), "currency": "ECU"}


@pytest.mark.parametrize("packs,acceptance", [(None, "on"), ("off", "on"), ("enforce", None), ("enforce", "off"), ("enforce", "bogus"),
                                              ("off", "off")])
async def test_with_either_switch_off_the_gate_reads_nothing(monkeypatch, packs, acceptance):
    if packs is not None:
        monkeypatch.setenv("COMPLIANCE_PACKS_MODE", packs)
    if acceptance is not None:
        monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", acceptance)

    opened = []

    async def no_session():
        opened.append(1)
        raise AssertionError("the gate opened a session with a switch off")
    monkeypatch.setattr(pr, "_isolated", no_session)
    db = _NoTouch()
    assert await pr.agreed_tests_gate(db, order=ORDER, rail="guild award", actor="did:a:treasury") is None
    assert db.touched == [] and opened == [], (db.touched, opened)


class _Nested:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class _Db:
    def begin_nested(self):
        return _Nested()


def _world(monkeypatch, *, settings, agreement=None, org_fails=False, quantum=None, reads_fail=(), reads=None):
    """`agreement`: A1's agreement on the order (services/acceptance.recorded); `quantum`: a quantum acceptance test on it (services/quantum_acceptance
    .recorded); `reads_fail`: which of the two reads raise ("acceptance", "quantum"); `reads`: a list that records which reads were made."""
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "enforce")
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    org = {"id": "org-1", "name": "Firm A", "settings": settings, "owner_id": 1}
    reads = [] if reads is None else reads

    async def poster(db, did):
        if org_fails:
            raise RuntimeError("the read failed")
        return org if did == ORDER["poster_did"] else None
    monkeypatch.setattr(pr, "org_of_poster", poster)
    rows = []

    async def record(**kw):
        rows.append(kw)
    monkeypatch.setattr(pr, "_record_tests_decision", record)
    from agentvault_registry.services import acceptance as acc

    async def recorded(db, rail, ref, seq=None):
        assert (rail, ref) == ("guild_work_order", ORDER["id"])                      # the order's own agreement, never another's
        reads.append("acceptance")
        if "acceptance" in reads_fail:
            raise RuntimeError("the agreement could not be read")
        return (agreement, [])
    monkeypatch.setattr(acc, "recorded", recorded)
    from agentvault_registry.services import quantum_acceptance as qa

    async def q_recorded(db, rail, ref, seq=None):
        assert (rail, ref) == ("guild_work_order", ORDER["id"])                      # quantum's test on this order, never another's
        reads.append("quantum")
        if "quantum" in reads_fail:
            raise RuntimeError("the quantum agreement could not be read")
        return (quantum, None)
    monkeypatch.setattr(qa, "recorded", q_recorded)
    return rows


async def test_an_enforced_refusal_names_the_rule_the_pack_and_both_amounts(monkeypatch):
    rows = _world(monkeypatch, settings=packs_of({"order_amount": 1000, "mode": "enforce"}))
    with pytest.raises(HTTPException) as e:
        await pr.agreed_tests_gate(_Db(), order=ORDER, rail="guild award", actor="did:a:treasury")
    d = e.value.detail
    assert e.value.status_code == 403 and d.startswith("compliance_test_required:"), d
    for words in ("Firm A's compliance pack 'p0'", "agreed_tests.order_amount", "at or above 1000 ECU", "5000 ECU", "before the first bid", "cancel it"):
        assert words in d, (words, d)
    assert e.value.context == {"compliance": {"rule": "agreed_tests", "field": "order_amount", "pack": "p0", "threshold": "1000", "amount": "5000",
                                              "currency": "ECU", "order_id": "gwo_a11", "tests_counted": ["theprotocol.acceptance/1"]}}
    assert [(r["d"].outcome, r["order_id"]) for r in rows] == [("refused", "gwo_a11")]   # the decision is recorded before the refusal


async def test_shadow_counts_and_lets_the_award_go_on_and_a_test_or_a_smaller_order_passes_unrecorded(monkeypatch):
    rows = _world(monkeypatch, settings=packs_of({"order_amount": 1000, "mode": "shadow"}))
    assert await pr.agreed_tests_gate(_Db(), order=ORDER, rail="guild award", actor="did:a:treasury") is None
    assert [r["d"].outcome for r in rows] == ["would_refuse"]
    rows = _world(monkeypatch, settings=packs_of({"order_amount": 1000, "mode": "enforce"}), agreement={"agreement_digest": "sha256:" + "a" * 64})
    assert await pr.agreed_tests_gate(_Db(), order=ORDER, rail="guild award", actor="did:a:treasury") is None and rows == []
    rows = _world(monkeypatch, settings=packs_of({"order_amount": 9000, "mode": "enforce"}))
    assert await pr.agreed_tests_gate(_Db(), order=ORDER, rail="guild award", actor="did:a:treasury") is None and rows == []


async def test_a_poster_with_no_organization_is_never_asked(monkeypatch):
    rows = _world(monkeypatch, settings=packs_of({"order_amount": 0, "mode": "enforce"}))
    other = {**ORDER, "poster_did": "did:a:stranger"}
    assert await pr.agreed_tests_gate(_Db(), order=other, rail="guild award", actor="did:a:stranger") is None and rows == []


async def test_a_pack_that_cannot_be_read_refuses_under_enforce_and_never_under_shadow(monkeypatch):
    _world(monkeypatch, settings={}, org_fails=True)
    with pytest.raises(HTTPException) as e:
        await pr.agreed_tests_gate(_Db(), order=ORDER, rail="guild award", actor="did:a:treasury")
    assert e.value.status_code == 503 and "could not be read" in e.value.detail and "nothing moved" in e.value.detail
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "shadow")                              # agreed tests only counting: nothing can be refused
    assert await pr.agreed_tests_gate(_Db(), order=ORDER, rail="guild award", actor="did:a:treasury") is None
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "shadow")
    assert await pr.agreed_tests_gate(_Db(), order=ORDER, rail="guild award", actor="did:a:treasury") is None



QUANTUM_TEST = {"acceptance_digest": "sha256:" + "b" * 64, "template": "independent-repeat/v1.0", "rung": 2, "agreement": {}}


@pytest.mark.parametrize("quantum_mode", ["shadow", "on", " ON "])
async def test_an_order_carrying_a_quantum_acceptance_test_passes_while_quantum_workloads_run(monkeypatch, quantum_mode):
    """Quantum's acceptance test (services/quantum_acceptance, agreed on the order's own log before the award) is an agreed test the design names as one
    of the three already built: while QUANTUM_WORKLOADS_MODE is shadow or on (its own gate reads it then) the order carries a test and passes, unrecorded."""
    monkeypatch.setenv("QUANTUM_WORKLOADS_MODE", quantum_mode)
    reads = []
    rows = _world(monkeypatch, settings=packs_of({"order_amount": 1000, "mode": "enforce"}), quantum=QUANTUM_TEST, reads=reads)
    assert await pr.agreed_tests_gate(_Db(), order=ORDER, rail="guild award", actor="did:a:treasury") is None
    assert rows == [] and reads == ["acceptance", "quantum"]
    reads.clear()                                                                          # with A1's agreement, quantum's is never asked
    rows = _world(monkeypatch, settings=packs_of({"order_amount": 1000, "mode": "enforce"}), agreement={"agreement_digest": "sha256:" + "a" * 64},
                  quantum=None, reads=reads)
    assert await pr.agreed_tests_gate(_Db(), order=ORDER, rail="guild award", actor="did:a:treasury") is None and rows == [] and reads == ["acceptance"]


@pytest.mark.parametrize("quantum_mode", [None, "off", "bogus"])
async def test_while_quantum_workloads_are_off_a_quantum_test_is_not_read_and_does_not_count(monkeypatch, quantum_mode):
    """Quantum's gate reads nothing while its switch is off, so its test then gates nothing: the rule does not count it, and does not read it."""
    if quantum_mode is not None:
        monkeypatch.setenv("QUANTUM_WORKLOADS_MODE", quantum_mode)
    reads = []
    rows = _world(monkeypatch, settings=packs_of({"order_amount": 1000, "mode": "enforce"}), quantum=QUANTUM_TEST, reads=reads)
    with pytest.raises(HTTPException) as e:
        await pr.agreed_tests_gate(_Db(), order=ORDER, rail="guild award", actor="did:a:treasury")
    assert e.value.status_code == 403 and reads == ["acceptance"] and [r["d"].outcome for r in rows] == ["refused"]
    assert "carries no agreed test (theprotocol.acceptance/1)" in e.value.detail and "quantum" not in e.value.detail, e.value.detail
    assert e.value.context["compliance"]["tests_counted"] == ["theprotocol.acceptance/1"]


async def test_the_refusal_names_the_tests_that_count_on_this_frame(monkeypatch):
    monkeypatch.setenv("QUANTUM_WORKLOADS_MODE", "on")
    _world(monkeypatch, settings=packs_of({"order_amount": 1000, "mode": "enforce"}))
    with pytest.raises(HTTPException) as e:
        await pr.agreed_tests_gate(_Db(), order=ORDER, rail="guild award", actor="did:a:treasury")
    assert "carries no agreed test (theprotocol.acceptance/1, or a quantum acceptance test)" in e.value.detail, e.value.detail
    assert e.value.context["compliance"]["tests_counted"] == ["theprotocol.acceptance/1", "quantum_acceptance"]


@pytest.mark.parametrize("failing,quantum_mode", [("acceptance", None), ("quantum", "on")])
async def test_an_agreement_that_cannot_be_read_refuses_under_an_enforced_amount_and_never_under_a_shadow_one(monkeypatch, failing, quantum_mode):
    """Fail closed once the pack is read: an order an ENFORCED amount reaches, whose agreement (A1's, or quantum's while it runs) cannot be read, is not
    awarded (503, nothing recorded); an order only a SHADOW amount reaches is awarded (a shadow rule can refuse nothing, so a read it missed refuses
    nothing either)."""
    if quantum_mode:
        monkeypatch.setenv("QUANTUM_WORKLOADS_MODE", quantum_mode)
    rows = _world(monkeypatch, settings=packs_of({"order_amount": 1000, "mode": "enforce"}), reads_fail=(failing,))
    with pytest.raises(HTTPException) as e:
        await pr.agreed_tests_gate(_Db(), order=ORDER, rail="guild award", actor="did:a:treasury")
    assert e.value.status_code == 503 and "could not be read" in e.value.detail and "nothing moved" in e.value.detail and rows == []
    shadow_only = {"compliance_packs": {"a-strict": {"agreed_tests": {"order_amount": 9000, "mode": "enforce"}},   # 5000 is under the enforced amount
                                        "b-watch": {"agreed_tests": {"order_amount": 100, "mode": "shadow"}}}}       # only the shadow amount reaches it
    rows = _world(monkeypatch, settings=shadow_only, reads_fail=(failing,))
    assert await pr.agreed_tests_gate(_Db(), order=ORDER, rail="guild award", actor="did:a:treasury") is None and rows == []

def test_the_award_asks_the_rule_after_the_bid_is_read_and_before_the_claim_and_both_organization_doors_award_through_it():
    from agentvault_registry.routers import guild, org_commission, organizations
    src = inspect.getsource(guild._award_bid)
    at = src.index("agreed_tests_gate(")
    assert src.index("Bid not found or not open") < at < src.index("UPDATE guild_work_orders SET status='awarded'"), "between the bid and the claim"
    assert "order=o" in src[at:at + 120]
    assert "_guild._award(" in inspect.getsource(org_commission.award_org_order)           # the agent door
    assert "_guild.award(" in inspect.getsource(organizations.award_org_work_order)        # the developer door (guild.award calls _award)
    assert "await _award(" in inspect.getsource(guild.award) and "await _award_bid(" in inspect.getsource(guild._award)


def test_the_rule_moves_nothing_names_no_test_and_rules_on_nothing():
    src = "".join(inspect.getsource(f) for f in (pr.agreed_tests_gate, pr.agreed_tests_decision, pr._record_tests_decision, pr.org_of_poster,
                                                pr._tests_refusal, pr.order_tests, pr.tests_counted))
    for word in ("escrow", "mover", "/teg/", "_cancel(", "cancel(", "return_order_bounty", "UPDATE ", "DELETE ", ".agree(", "file_verdict",
                 "record_registry_verdict", "dispute"):
        assert word not in src, word
    assert "record_event(" in src                                                       # the one writer of the organization's record
