"""V0667 D7 (order gwo_0f317438b7dfc6dfacd3e9b7; DESIGN_2026-11-15_DISTRIBUTIONS.md section 7): a compliance pack, a regulator's rules as policy WITHIN THE ALLOWED SET.

A pack is a content change of kind `compliance_pack` (services/content_changes): proposed, checked by our checker, voted by the line's deciders and applied to the organization's own space
(organizations.settings.compliance_packs[<name>]) exactly as any other content change is, and undone in one step. What a pack may say is a closed set; a rule outside it, a sub-rule outside it, a value
outside its range, is refused by the checker before any vote:

  data_residency       {"regions": [region code, ...]}                  1 to 20 codes, each `de` or `de-by` shaped (lowercase letters, an optional subdivision)
  retention            {"audit_log_days": 90..the frame's cap, "chat_message_days": 1..3650}      at least one (V0673 73-P1: the cap below)
  approval_thresholds  {"payment_amount": 0..1e9, "contract_amount": 0..1e9}           at least one; the frame's currency; 0 = every one needs approval
  reporting            {"interval_days": 7 | 30 | 90 | 365, "label": text up to 100}   at least one
  agreed_tests         {"order_amount": 0..1e9}                                        V0677 77-A11: the organization's own Guild orders at or above it carry an
                                                                                       agreed test (services/acceptance); the frame's currency; 0 = every order;
                                                                                       taken only while agreed tests are shadow or on (rules_taken)

The pack is the organization's DECLARATION: its own policy values, stored, voted on by the line's deciders and carried in the signed release report (services/distribution_report). In V0667 no rail read it;
since V0673 the rails read a stored pack only through services/pack_rules, each rail its own order (73-P2 onward), and a test pins the files that may read
organizations.settings.compliance_packs. Never a rule about code, money rails, identity or federation: those are the protected set (D6).

V0673 73-P1 (order gwo_7391033ce6873b33b6b47f4f; DESIGN_2026-11-21_COMPLIANCE_PACKS_ACT.md sections 3.1, 3.3 and 6): the modes, the frame's switch and its cap.
  - each rule may carry "mode": "shadow" (the rule logs and counts what it would do) or "enforce" (it does it); the checker stores the mode it read, shadow when
    absent, and a pack stored before P1 (no mode) reads as shadow (rule_mode);
  - the frame's switch COMPLIANCE_PACKS_MODE (off | shadow | enforce, default off; an unknown value reads as off): off and no rule acts; a rule's effective
    mode is the lower of the frame's and its own (effective_mode);
  - the checker refuses a value the frame cannot honor: retention.audit_log_days is a MAXIMUM the organization's own audit rows are kept (his answer 1), so a
    value above the frame's audit retention (AUDIT_LOG_RETENTION_DAYS, 365 by default: the privacy policy's 12 months, section 4.8, the value the daily
    audit_retention_worker deletes on) is refused at proposal, naming the cap.
The readers of a stored pack live in services/pack_rules (P1 adds the reader; each rail that calls it is its own order, P2 onward).

V0677 77-A11 (order gwo_f6b156c4bb0c7c6acaa74ecb; DESIGN_2026-11-25_AGREED_TESTS.md, part A11): agreed_tests, and a rule's own ceiling. agreed_tests is part of
agreed tests, so it acts at most as their switch lets them (GUILD_ACCEPTANCE_MODE, services/acceptance.mode: off, shadow, on read as off, shadow, enforce): off and
it does nothing (the design's never-do 6), shadow and it only counts. A rule's effective mode is then the lowest of the frame's, its own and its ceiling
(effective_mode_for); every other rule's ceiling is enforce, so for them it is exactly effective_mode. While agreed tests are off a pack does not take the
rule at all (rules_taken): the checker answers, sentence for sentence, as it did before the rule existed (A1's own routes answer 403 then), and the
organization page lists it only where a pack already carries it or its rows are in the window (services/pack_rules.compliance_view).
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional

PACK_NAME = re.compile(r"^[a-z][a-z0-9-]{1,39}$")
REGION = re.compile(r"^[a-z]{2}(-[a-z0-9]{2,12})?$")
RULES = ("data_residency", "retention", "approval_thresholds", "reporting", "agreed_tests")   # V0677 77-A11: agreed_tests
INTERVALS = (7, 30, 90, 365)
LABEL_MAX = 100
REGIONS_MAX = 20
RETENTION = {"audit_log_days": (90, 3650), "chat_message_days": (1, 3650)}
THRESHOLDS = ("payment_amount", "contract_amount")
THRESHOLD_MAX = 1_000_000_000
RULE_MODES = ("shadow", "enforce")                  # V0673 73-P1: a rule's own mode, voted with the pack
DEFAULT_RULE_MODE = "shadow"                       # a rule without one, and every pack stored before P1
FRAME_MODES = ("off", "shadow", "enforce")         # COMPLIANCE_PACKS_MODE, lowest first
AUDIT_CAP_DEFAULT = 365                            # AUDIT_LOG_RETENTION_DAYS's default in background_tasks/audit_retention_worker (the privacy policy's 12 months)


def frame_mode(env: Optional[Dict[str, str]] = None) -> str:
    """The frame's COMPLIANCE_PACKS_MODE: off (the default, and any value it does not know), shadow or enforce."""
    raw = ((env if env is not None else os.environ).get("COMPLIANCE_PACKS_MODE") or "off").strip().lower()
    return raw if raw in FRAME_MODES else "off"


def rule_mode(body: Any) -> str:
    """A stored rule's own mode: shadow unless it says enforce (a pack stored before V0673 carries none, and reads as shadow)."""
    m = body.get("mode") if isinstance(body, dict) else None
    return m if m in RULE_MODES else DEFAULT_RULE_MODE


def effective_mode(body: Any, frame: Optional[str] = None) -> str:
    """The lower of the frame's mode and the rule's: off, shadow or enforce. The frame is sovereign: off on the frame and no rule acts."""
    f = frame if frame in FRAME_MODES else frame_mode()
    return FRAME_MODES[min(FRAME_MODES.index(f), FRAME_MODES.index(rule_mode(body)))]


def rule_ceiling(rule: str) -> str:
    """V0677 77-A11: the most a rule may do apart from the frame's switch. enforce for every rule but agreed_tests, which acts at most as agreed tests' own
    switch lets them: GUILD_ACCEPTANCE_MODE off (the default, and any word it does not know), shadow or on reads as off, shadow or enforce. Read through
    services/acceptance.mode, the function the agreed-test routes and gate refuse on."""
    if rule != "agreed_tests":
        return "enforce"
    from . import acceptance
    return {"shadow": "shadow", "on": "enforce"}.get(acceptance.mode(), "off")


def rules_taken() -> tuple:
    """V0677 77-A11: the rules a pack takes on this frame now, in the closed set's order: every rule whose ceiling is not off (agreed_tests only while agreed
    tests are shadow or on). While they are off this is the set as it stood before the rule, and so is every sentence the checker says."""
    return tuple(r for r in RULES if rule_ceiling(r) != "off")


def effective_mode_for(rule: str, body: Any, frame: Optional[str] = None) -> str:
    """V0677 77-A11: what `rule` acts at: the lowest of the frame's mode, the rule's own and the rule's ceiling (rule_ceiling). For every rule but
    agreed_tests this is effective_mode; the organization page and the signed report state it, so a rule is never shown acting above what it does."""
    m, c = effective_mode(body, frame), rule_ceiling(rule)
    return FRAME_MODES[min(FRAME_MODES.index(m), FRAME_MODES.index(c))]


def frame_caps(env: Optional[Dict[str, str]] = None) -> Dict[str, int]:
    """The values this frame can honor, by the rule's field: the audit retention the daily worker deletes on (AUDIT_LOG_RETENTION_DAYS, 365 by default)."""
    raw = (env if env is not None else os.environ).get("AUDIT_LOG_RETENTION_DAYS")
    try:
        cap = int(raw) if raw not in (None, "") else AUDIT_CAP_DEFAULT
    except (TypeError, ValueError):
        cap = AUDIT_CAP_DEFAULT
    return {"audit_log_days": max(1, cap)}


class PackRefused(Exception):
    def __init__(self, sentence: str) -> None:
        super().__init__(sentence)
        self.sentence = sentence


def _number(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _only(rule: str, body: Any, allowed: List[str]) -> Dict[str, Any]:
    """The rule's body without its mode, once its keys are inside the allowed set (V0673 73-P1: `mode` is allowed on every rule, never alone)."""
    if not isinstance(body, dict) or not any(k != "mode" for k in body):
        raise PackRefused(f"{rule} is an object with at least one of {', '.join(allowed)} (rules.{rule})")
    extra = sorted(k for k in body if k not in allowed and k != "mode")
    if extra:
        raise PackRefused(f"{rule}.{extra[0]} is outside the allowed set: {rule} takes {', '.join(allowed)} and mode (rules.{rule}.{extra[0]})")
    if "mode" in body and body["mode"] not in RULE_MODES:
        raise PackRefused(f"a rule's mode is {' or '.join(RULE_MODES)} ({DEFAULT_RULE_MODE} when absent) (rules.{rule}.mode)")
    return {k: v for k, v in body.items() if k != "mode"}


def check_pack(target: Any, content: Dict[str, Any], caps: Optional[Dict[str, int]] = None) -> Dict[str, Any]:
    """The rules of a pack that passes the allowed set (as it will be stored, each rule with its mode), or PackRefused naming the rule and the field,
    never a value. V0673 73-P1: a value above the frame's cap (frame_caps, or `caps`) is refused naming the cap."""
    caps = frame_caps() if caps is None else caps
    if not isinstance(target, str) or not PACK_NAME.match(target):
        raise PackRefused("a pack's name is lowercase letters, digits and '-', 2 to 40 characters, starting with a letter (name)")
    extra = sorted(k for k in content if k != "rules")
    if extra:
        raise PackRefused(f"unknown field {extra[0]!r}: a pack takes rules (field)")
    rules = content.get("rules")
    taken = rules_taken()                                  # V0677 77-A11: agreed_tests only while agreed tests are shadow or on
    if not isinstance(rules, dict) or not rules:
        raise PackRefused(f"rules is an object with at least one of {', '.join(taken)} (rules)")
    out: Dict[str, Any] = {}
    for rule, body in rules.items():
        if rule not in taken:
            raise PackRefused(f"{rule} is outside the allowed set: a pack takes {', '.join(taken)} (rules.{rule})")
        if rule == "data_residency":
            _only(rule, body, ["regions"])
            regions = body["regions"] if "regions" in body else None
            if (not isinstance(regions, list) or not 1 <= len(regions) <= REGIONS_MAX
                    or not all(isinstance(r, str) and REGION.match(r) for r in regions)):
                raise PackRefused(f"regions is 1 to {REGIONS_MAX} region codes such as de or de-by (rules.data_residency.regions)")
            out[rule] = {"regions": list(regions)}
        elif rule == "retention":
            values = _only(rule, body, list(RETENTION))
            for k, v in values.items():
                lo, hi = RETENTION[k]
                if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
                    raise PackRefused(f"{k} is a whole number of days from {lo} to {hi} (rules.retention.{k})")
                cap = caps.get(k)
                if cap is not None and v > cap:
                    raise PackRefused(f"{k} is at most {cap} days on this frame: the audit retention its privacy policy publishes (section 4.8), "
                                      f"which a pack can shorten for the organization's own rows, never lengthen (rules.retention.{k})")
            out[rule] = dict(values)
        elif rule == "approval_thresholds":
            values = _only(rule, body, list(THRESHOLDS))
            for k, v in values.items():
                n = _number(v)
                if n is None or not 0 <= n <= THRESHOLD_MAX:
                    raise PackRefused(f"{k} is an amount from 0 to {THRESHOLD_MAX} (rules.approval_thresholds.{k})")
            out[rule] = dict(values)
        elif rule == "agreed_tests":
            # V0677 77-A11: the amount at or above which the organization's own Guild orders carry an agreed test (0: every order)
            values = _only(rule, body, ["order_amount"])
            n = _number(values["order_amount"])
            if n is None or not 0 <= n <= THRESHOLD_MAX:
                raise PackRefused(f"order_amount is an amount from 0 to {THRESHOLD_MAX} (rules.agreed_tests.order_amount)")
            out[rule] = dict(values)
        else:
            values = _only(rule, body, ["interval_days", "label"])
            if "interval_days" in values and (not isinstance(values["interval_days"], int) or isinstance(values["interval_days"], bool) or values["interval_days"] not in INTERVALS):
                raise PackRefused(f"interval_days is one of {', '.join(str(i) for i in INTERVALS)} (rules.reporting.interval_days)")
            if "label" in values and (not isinstance(values["label"], str) or not values["label"].strip() or len(values["label"]) > LABEL_MAX):
                raise PackRefused(f"label is 1 to {LABEL_MAX} characters (rules.reporting.label)")
            out[rule] = dict(values)
        out[rule]["mode"] = rule_mode(body)                # V0673 73-P1: the mode it was voted with, shadow when absent
    return out
