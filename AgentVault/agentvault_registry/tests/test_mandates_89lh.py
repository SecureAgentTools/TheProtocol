"""89-LH: what a mandate and a standing consent may say, without a database.

A mandate and a consent name only acts the gate asks about (the list is read against every call of the gate); a mandate's
limits are the two that are asked; a consent covers only when a confirmation wrote it and it ends within 30 days.
"""
from __future__ import annotations

import ast
import datetime as dt
import pathlib

import pytest
from pydantic import ValidationError

from agentvault_registry.routers import liability as api
from agentvault_registry.services import liability as liab

SRC = pathlib.Path(liab.__file__).resolve().parents[1]
AGENT = "did:theprotocol:test:agent-89lh"
NOW = dt.datetime.now(dt.timezone.utc)


def _asked_at_the_calls() -> dict:
    """{file:line -> the act the gate is asked about}, for every call of check_liability_gate in the registry."""
    found = {}
    for path in SRC.rglob("*.py"):
        if "static" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "attr", None) or getattr(node.func, "id", None)
            if name != "check_liability_gate":
                continue
            act = node.args[2] if len(node.args) > 2 else next((k.value for k in node.keywords if k.arg == "needed"), None)
            assert isinstance(act, ast.Constant), f"{path.name}:{node.lineno}: the act is not written out"
            found[f"{path.name}:{node.lineno}"] = act.value
    return found


def test_the_acts_a_mandate_may_name_are_the_ones_the_gate_is_asked_about():
    calls = _asked_at_the_calls()
    assert len(calls) >= 5, calls                       # the walk finds them
    assert set(calls.values()) == set(liab.ASKED_ACTS), calls
    assert liab.ASKED_ACTS <= liab.DELEGATABLE_BASE     # any developer may underwrite them


@pytest.mark.parametrize("limits,says", [
    ({"budget": 5}, "budget"),
    ({"max_per_txx": 5}, "max_per_txx"),
    ({"auto_ceiling": {"max_per_tx": "5"}}, "standing consent"),
    ({"max_per_tx": "much"}, "max_per_tx"),
    ({"max_per_tx": -1}, "max_per_tx"),
    ({"max_per_tx": "NaN"}, "max_per_tx"),
    ({"max_per_tx": True}, "max_per_tx"),
    ({"currency": ""}, "currency"),
    ({"currency": "  "}, "currency"),
])
def test_a_limit_nothing_reads_is_refused_when_the_mandate_is_signed(limits, says):
    with pytest.raises(ValidationError) as e:
        api.MandateCreateIn(agent_did=AGENT, scope=["a2a.pay"], totp_code="123456", limits=limits)
    assert says in str(e.value)


def test_the_two_limits_are_kept_as_written():
    body = api.MandateCreateIn(agent_did=AGENT, scope=["a2a.pay"], totp_code="123456", limits={"max_per_tx": "12.50", "currency": "AVT"})
    assert body.limits.model_dump(exclude_none=True) == {"max_per_tx": "12.50", "currency": "AVT"}
    body = api.MandateCreateIn(agent_did=AGENT, scope=["a2a.pay"], totp_code="123456", limits={"max_per_tx": 0})
    assert body.limits.model_dump(exclude_none=True) == {"max_per_tx": 0}


@pytest.mark.parametrize("model,body", [
    (api.MandateCreateIn, {"agent_did": AGENT, "scope": ["a2a.pay"], "totp_code": "123456", "max_per_tx": 5}),
    (api.CeilingIn, {"scope": "a2a.pay", "max_per_tx": "1", "currency": "AVT", "forever": True}),
])
def test_an_unknown_field_is_refused(model, body):
    with pytest.raises(ValidationError):
        model(**body)


def _consent(**over):
    return {"auto_ceiling": {"scope": "a2a.pay", "max_per_tx": "10", "currency": "AVT", "granted_by_decision": "lch_1",
                             "decays_at": (NOW + dt.timedelta(hours=1)).isoformat(), **over}}


def _covers(limits):
    return liab.ceiling_covers(limits, needed="a2a.pay", amount="5", currency="AVT", now=NOW)


def test_a_consent_a_confirmation_wrote_covers_and_no_other_does():
    assert _covers(_consent()) == (True, "covered_by_ceiling:10")
    limits = _consent()
    del limits["auto_ceiling"]["granted_by_decision"]
    assert _covers(limits) == (False, "not_granted_by_a_confirmation")


@pytest.mark.parametrize("cap", ["Infinity", "NaN"])
def test_a_cap_that_is_not_a_finite_number_covers_nothing(cap):
    assert _covers(_consent(max_per_tx=cap)) == (False, "unparseable")


def test_a_consent_that_ends_later_than_thirty_days_covers_nothing():
    assert _covers(_consent(decays_at=(NOW + dt.timedelta(hours=719)).isoformat()))[0] is True
    assert _covers(_consent(decays_at=(NOW + dt.timedelta(hours=721)).isoformat())) == (False, "decay_too_far")
