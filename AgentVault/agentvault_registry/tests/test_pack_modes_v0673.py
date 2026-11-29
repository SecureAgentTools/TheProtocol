"""V0673 73-P1 (order gwo_7391033ce6873b33b6b47f4f; DESIGN_2026-11-21_COMPLIANCE_PACKS_ACT.md sections 3.1, 3.3 and 6): the packs' modes, the frame's switch, the checker's caps.

Pinned: a 3650-day audit retention is refused at proposal naming the frame's 365-day cap (his answer 1: audit_log_days is a maximum); the cap is the daily audit worker's own value;
each rule is stored with its mode (shadow when absent) and a pack stored before V0673 reads as shadow; a rule's effective mode is the lower of the frame's and its own, and the frame's
off (the default, and any value it does not know) reads nothing. RED before: no mode, no switch, no cap (3650 passed), no reader. The DB half is test_pack_modes_v0673_db.py.
"""
from __future__ import annotations

import pytest

from agentvault_registry.services import compliance_packs as cp
from agentvault_registry.services import content_changes as cc
from agentvault_registry.services import pack_rules as pr


@pytest.fixture(autouse=True)
def _frame(monkeypatch):
    for k in ("COMPLIANCE_PACKS_MODE", "AUDIT_LOG_RETENTION_DAYS"):
        monkeypatch.delenv(k, raising=False)


def _refused(rules, caps=None):
    with pytest.raises(cp.PackRefused) as e:
        cp.check_pack("eu-retention", {"rules": rules}, caps)
    return e.value.sentence


def test_a_3650_day_audit_retention_is_refused_naming_the_frames_cap():
    s = _refused({"retention": {"audit_log_days": 3650}})
    assert "at most 365 days on this frame" in s and "privacy policy" in s and s.endswith("(rules.retention.audit_log_days)"), s
    with pytest.raises(cc.ContentRefused) as e:                                   # the content-change checker, the way a proposal meets it (422 at the route)
        cc.check_content("compliance_pack", "eu-retention", {"rules": {"retention": {"audit_log_days": 3650}}}, org_id="org-1")
    assert "at most 365 days on this frame" in e.value.sentence
    assert cp.check_pack("eu-retention", {"rules": {"retention": {"audit_log_days": 365}}})["retention"]["audit_log_days"] == 365   # the cap itself passes


def test_the_cap_is_the_frames_audit_retention_the_daily_worker_deletes_on(monkeypatch):
    from agentvault_registry.background_tasks import audit_retention_worker as w
    for raw in (None, "365", "180", "730", "", "not-a-number", "-5"):
        if raw is None:
            monkeypatch.delenv("AUDIT_LOG_RETENTION_DAYS", raising=False)
        else:
            monkeypatch.setenv("AUDIT_LOG_RETENTION_DAYS", raw)
        assert cp.frame_caps()["audit_log_days"] == w.retention_days(), raw
    monkeypatch.setenv("AUDIT_LOG_RETENTION_DAYS", "180")
    assert "at most 180 days" in _refused({"retention": {"audit_log_days": 200}})
    monkeypatch.setenv("AUDIT_LOG_RETENTION_DAYS", "730")
    assert cp.check_pack("eu-retention", {"rules": {"retention": {"audit_log_days": 700}}})["retention"]["audit_log_days"] == 700


def test_chat_retention_has_no_frame_cap_the_privacy_policy_publishes_none():
    assert cp.check_pack("eu-retention", {"rules": {"retention": {"chat_message_days": 3650}}})["retention"]["chat_message_days"] == 3650


def test_each_rule_is_stored_with_its_mode_shadow_when_absent():
    out = cp.check_pack("eu-retention", {"rules": {"approval_thresholds": {"payment_amount": 100, "mode": "enforce"}, "reporting": {"interval_days": 30}}})
    assert out == {"approval_thresholds": {"payment_amount": 100, "mode": "enforce"}, "reporting": {"interval_days": 30, "mode": "shadow"}}


@pytest.mark.parametrize("rules,bit", [
    ({"approval_thresholds": {"mode": "enforce"}}, "rules.approval_thresholds"),        # a mode alone is no rule
    ({"retention": {"audit_log_days": 100, "mode": "strict"}}, "rules.retention.mode"),
    ({"data_residency": {"regions": ["de"], "mode": True}}, "rules.data_residency.mode"),
    ({"reporting": {"interval_days": 30, "modes": "enforce"}}, "rules.reporting.modes"),
])
def test_a_mode_outside_shadow_and_enforce_or_on_its_own_is_refused(rules, bit):
    assert bit in _refused(rules)


def test_the_frames_switch_is_off_by_default_and_for_any_value_it_does_not_know(monkeypatch):
    assert cp.frame_mode() == "off"
    for raw, want in (("shadow", "shadow"), ("ENFORCE", "enforce"), (" enforce ", "enforce"), ("on", "off"), ("true", "off"), ("", "off")):
        monkeypatch.setenv("COMPLIANCE_PACKS_MODE", raw)
        assert cp.frame_mode() == want, raw


@pytest.mark.parametrize("frame,rule,want", [
    ("off", "enforce", "off"), ("off", "shadow", "off"), ("off", None, "off"),
    ("shadow", "enforce", "shadow"), ("shadow", "shadow", "shadow"), ("shadow", None, "shadow"),
    ("enforce", "enforce", "enforce"), ("enforce", "shadow", "shadow"), ("enforce", None, "shadow"), ("enforce", "bogus", "shadow"),
])
def test_a_rules_effective_mode_is_the_lower_of_the_frames_and_its_own(frame, rule, want):
    body = {"payment_amount": 100} if rule is None else {"payment_amount": 100, "mode": rule}
    assert cp.effective_mode(body, frame) == want


OLD = {"compliance_packs": {"supervisor": {"approval_thresholds": {"payment_amount": 100}, "retention": {"audit_log_days": 2555, "chat_message_days": 30}},
                            "board": {"approval_thresholds": {"payment_amount": 50, "mode": "enforce"}}}}


def test_a_pack_stored_before_the_modes_reads_as_shadow_and_never_above_the_frames_cap():
    """A pack voted under V0667 to V0672 carries no mode and may carry an audit retention above today's cap: it reads as shadow, and at the cap."""
    assert pr.rule_entries(OLD, "approval_thresholds", frame="enforce") == [
        pr.RuleEntry("board", {"payment_amount": 50}, "enforce"), pr.RuleEntry("supervisor", {"payment_amount": 100}, "shadow")]
    assert pr.rule_entries(OLD, "retention", frame="enforce") == [pr.RuleEntry("supervisor", {"audit_log_days": 365, "chat_message_days": 30}, "shadow")]


def test_the_frames_off_reads_nothing_and_shadow_lowers_every_rule(monkeypatch):
    assert pr.active() is False and pr.rule_entries(OLD, "approval_thresholds") == []            # the default: off
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "shadow")
    assert pr.active() is True
    assert [e.mode for e in pr.rule_entries(OLD, "approval_thresholds")] == ["shadow", "shadow"]
    assert pr.rule_entries(OLD, "data_residency") == [] and pr.rule_entries({}, "reporting") == [] and pr.rule_entries(None, "reporting") == []


def test_a_settings_value_that_is_not_a_pack_is_never_guessed_into_one():
    odd = {"compliance_packs": {"a": "text", "b": {"approval_thresholds": "lots"}, "c": {"approval_thresholds": {"payment_amount": 1}}}}
    assert pr.rule_entries(odd, "approval_thresholds", frame="enforce") == [pr.RuleEntry("c", {"payment_amount": 1}, "shadow")]
    assert pr.packs_of({"compliance_packs": ["x"]}) == {}
    with pytest.raises(ValueError):
        pr.rule_entries(OLD, "data_sharing", frame="enforce")
