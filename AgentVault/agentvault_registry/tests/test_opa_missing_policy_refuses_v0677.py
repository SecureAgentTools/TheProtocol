"""V0677 77-OC (session-tester's 76-OP finding): under enforce, a policy the OPA sidecar does not hold failed open. The sidecar answered
{} (no `result`: the rule was never loaded, as agentvault/audit/allow on every frame but Sandbox Regulator on 2026-11-25), shadow_check saw no
boolean and returned Python's decision, so the act was allowed with its OPA half silently absent.

Pinned:
  - enforce, the sidecar answers with no result, Python allows: refused with OpaPolicyNotLoaded (HTTP 503, the policy named), counted
    (opa_policy_undefined_total, mode enforce), logged once a minute per policy
  - enforce, no result, Python denies: denied as before (no 503 in place of the usual refusal)
  - enforce, the sidecar does not answer (no body: a restart, a timeout): Python's decision as before (a restart must not refuse every request)
  - enforce, a boolean answer: Python AND OPA as before; shadow, no result: Python's decision, counted with mode shadow, nothing refused
RED on v0676/cut 32b68bce0: the enforce case returns True (allowed); OpaPolicyNotLoaded does not exist.
"""
from __future__ import annotations

import asyncio
import logging

import pytest

from agentvault_registry import opa_client
from agentvault_registry import opa_shadow


@pytest.fixture
def opa(monkeypatch):
    state = {"body": {}, "cause": None}

    async def query_opa(path, input_data):
        return state["body"]
    monkeypatch.setattr(opa_client, "query_opa", query_opa)
    monkeypatch.setattr(opa_client, "last_error_cause", lambda: state["cause"])
    monkeypatch.setenv("OPA_ENABLED", "true")
    monkeypatch.setenv("OPA_ENFORCE", "true")
    monkeypatch.setattr(opa_shadow, "_UNDEFINED_LOGGED", {}, raising=False)
    return state


def _count(policy, mode):
    c = getattr(opa_shadow, "OPA_POLICY_UNDEFINED_TOTAL", None)
    return c.labels(policy=policy, mode=mode)._value.get() if c is not None else None


def _outcome(*args):
    """what shadow_check did: ('returned', value) or ('raised', the exception)"""
    try:
        return "returned", asyncio.run(opa_shadow.shadow_check(*args))
    except Exception as e:  # noqa: BLE001
        return "raised", e


def test_enforce_no_result_and_python_allows_is_refused_503_naming_the_policy(opa):
    opa["body"] = {}                                       # the sidecar answered: no rule at this path
    before = _count("agentvault/audit/allow", "enforce") or 0
    how, what = _outcome("agentvault/audit/allow", {"x": 1}, True, "audit.read")
    assert how == "raised", f"a policy the sidecar does not hold was {how}: {what!r} (allowed on Python alone)"
    assert type(what).__name__ == "OpaPolicyNotLoaded" and what.status_code == 503
    assert "agentvault/audit/allow" in what.detail and what.detail.startswith("opa_policy_not_loaded")
    assert _count("agentvault/audit/allow", "enforce") == before + 1


def test_enforce_no_result_and_python_denies_stays_a_denial(opa):
    opa["body"] = {"decision_id": "x"}                     # an answer, still no result
    assert asyncio.run(opa_shadow.shadow_check("agentvault/admin/allow", {}, False, "flag")) is False


def test_enforce_a_sidecar_that_did_not_answer_keeps_pythons_decision(opa):
    opa["body"], opa["cause"] = None, "transport"          # no body: unreachable, a restart, a timeout
    assert asyncio.run(opa_shadow.shadow_check("agentvault/admin/allow", {}, True, "flag")) is True


@pytest.mark.parametrize("opa_says,python,expect", [(True, True, True), (False, True, False), (True, False, False)])
def test_enforce_a_boolean_answer_is_python_and_opa(opa, opa_says, python, expect):
    opa["body"] = {"result": opa_says}
    assert asyncio.run(opa_shadow.shadow_check("agentvault/agent/allow", {}, python, "agent")) is expect


def test_shadow_no_result_refuses_nothing_and_is_counted(opa, monkeypatch):
    monkeypatch.setenv("OPA_ENFORCE", "false")
    opa["body"] = {}
    before = _count("agentvault/developer/allow", "shadow") or 0

    async def go():
        r = await opa_shadow.shadow_check("agentvault/developer/allow", {}, True, "dev")
        await asyncio.gather(*list(opa_shadow._SHADOW_TASKS))
        return r
    assert asyncio.run(go()) is True
    assert _count("agentvault/developer/allow", "shadow") == before + 1


def test_the_line_is_written_once_a_minute_per_policy(opa, monkeypatch, caplog):
    opa["body"] = {}
    clock = {"t": 1000.0}
    if hasattr(opa_shadow, "time"):
        monkeypatch.setattr(opa_shadow.time, "monotonic", lambda: clock["t"])
    caplog.set_level(logging.WARNING, logger="agentvault_registry.opa_shadow")

    def refuse():
        how, what = _outcome("agentvault/audit/allow", {}, True, "audit.read")
        assert how == "raised" and type(what).__name__ == "OpaPolicyNotLoaded", (how, what)
    refuse(); refuse()
    clock["t"] += 61
    refuse()
    lines = [r for r in caplog.records if "not loaded on this registry's sidecar" in r.getMessage()]
    assert len(lines) == 2
