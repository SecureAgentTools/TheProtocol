"""V0677 77-OI (order gwo_24baeb7443c4454e438f7d7d): the five shadow invariants' own answers, from the stack's
identity-fabric/policies/agentvault_invariants_shadow.rego through an opa binary (the sidecars' own version, 1.21.0).

For each invariant a violating case is refused by the policy and an allowed case allowed, on the exact inputs the call sites build
(opa_invariants.approval_input, mandate_input, ...). O2's named routes equal the routes the regulator's own clients call
(services/regulatory_certificates.FEDERATION_PATH and WITHDRAWALS_PATH, services/audit_passport.FEDERATION_PATH), and each is a POST route
this registry mounts: a new client route cannot appear unnamed, and a named route cannot outlive its client.
Skipped unless OPA_VERIFIER_BIN names an opa binary and OPA_VERIFIER_POLICY_DIR the stack's identity-fabric/policies directory.
"""
from __future__ import annotations

import json
import os
import subprocess

import pytest

BIN = os.environ.get("OPA_VERIFIER_BIN")
POLICY_DIR = os.environ.get("OPA_VERIFIER_POLICY_DIR")
if not (BIN and POLICY_DIR):
    pytest.skip("needs an opa binary (OPA_VERIFIER_BIN) and the stack's identity-fabric/policies (OPA_VERIFIER_POLICY_DIR). "
                "Skipped, never silently passed.", allow_module_level=True)

from agentvault_registry import opa_invariants as oi  # noqa: E402


def ask(rule: str, data):
    r = subprocess.run([BIN, "eval", "-d", POLICY_DIR, "-I", "--format", "json", f"data.agentvault.invariants.{rule}"],
                       input=json.dumps(data), capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    out = json.loads(r.stdout)
    return out["result"][0]["expressions"][0]["value"] if out.get("result") else None


def test_every_invariant_the_registry_asks_is_a_rule_of_the_policy():
    for name in oi.INVARIANTS:
        assert isinstance(ask(name, {}), bool), f"{name} is not a rule of package agentvault.invariants"
        assert ask(name, {}) is False, f"{name} is default-deny: an empty input is refused"


def test_o1_the_asker_and_a_key_never_decide():
    assert ask("approval_decider_ok", oi.approval_input(credential="session", asker_developer_id=3, decider_developer_id=1)) is True
    assert ask("approval_decider_ok", oi.approval_input(credential="session", asker_developer_id=None, decider_developer_id=1)) is True
    assert ask("approval_decider_ok", oi.approval_input(credential="session", asker_developer_id=3, decider_developer_id=3)) is False
    assert ask("approval_decider_ok", oi.approval_input(credential="api_key", asker_developer_id=None, decider_developer_id=1)) is False


def test_o2_a_regulator_writes_only_its_named_routes():
    def asked(is_reg, method, route):
        return ask("regulator_caller_write_ok", {"caller_is_regulator": is_reg, "method": method, "route": route})
    assert asked(True, "POST", "/api/v1/federation/regulatory-certificates") is True
    assert asked(True, "GET", "/api/v1/federation/agent-cards") is True
    assert asked(False, "DELETE", "/api/v1/federation/peers/{peer_id}") is True
    assert asked(True, "POST", "/api/v1/federation/code-passport/{act}") is False
    assert asked(True, "PUT", "/api/v1/federation/regulatory-certificates") is False, "a named route is named with its method"


def test_o2_the_named_routes_are_the_regulators_clients_and_this_registry_mounts_each():
    from agentvault_registry.routers import audit_grants, regulatory_certificates
    from agentvault_registry.services import audit_passport
    from agentvault_registry.services import regulatory_certificates as rc
    named = {tuple(x) for x in ask("regulator_write_routes", {})}
    assert named == {("POST", rc.FEDERATION_PATH), ("POST", rc.WITHDRAWALS_PATH), ("POST", audit_passport.FEDERATION_PATH)}, named
    from agentvault_registry.core import regulator_writes
    assert named == set(regulator_writes.named_writes()), "V0682 82-O2: the policy and the mode's gate name the same writes"
    mounted = {(m, r.path) for router in (regulatory_certificates.router, audit_grants.router) for r in router.routes
               for m in getattr(r, "methods", ())}
    assert named <= mounted, named - mounted


def test_o3_an_operator_never_issues():
    assert ask("issuance_ok", {"holds_operator_licence": False}) is True
    assert ask("issuance_ok", {"holds_operator_licence": True}) is False


@pytest.mark.parametrize("limits, amount, currency, ok", [
    ({"max_per_tx": "50", "currency": "ECU"}, "50", "ECU", True),
    ({"max_per_tx": "50", "currency": "ECU"}, "50.000001", "ECU", False),
    ({"max_per_tx": "50", "currency": "ECU"}, "5", "ACU", False),
    ({"max_per_tx": "fifty"}, "5", None, False),          # a limit nobody can read refuses (mandate_limits_refuse says so too)
    ({"max_per_tx": "50"}, None, None, True),            # a limit the action does not carry does not apply
    ({}, "1000000", "ECU", True),
    ({"currency": "ECU"}, "5", "ecu", True),
])
def test_o4_the_policy_answers_as_the_mandates_own_limits_do(limits, amount, currency, ok):
    from agentvault_registry.services.liability import mandate_limits_refuse
    assert (mandate_limits_refuse(limits, amount=amount, currency=currency) == []) is ok, "the case states Python's own rule"
    assert ask("mandate_payment_ok", oi.mandate_input(limits, amount=amount, currency=currency)) is ok


def test_o5_an_answer_needs_its_row():
    assert ask("audit_read_logged_ok", {"log_row_exists": True}) is True
    assert ask("audit_read_logged_ok", {"log_row_exists": False}) is False
