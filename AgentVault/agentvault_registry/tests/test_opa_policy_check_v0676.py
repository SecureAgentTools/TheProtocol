"""V0676 76-OP (session-lead's finding, work room 2026-11-25 13:05Z: sbx-alpha's registry logged `[OPA-SHADOW] policy=agentvault/audit/allow opa=null
cause=no_result`): an OPA sidecar answers only the policies it LOADED, `opa run --server` never re-reads its directory, and the rolls never wrote new
policy files into a running frame's directory. Measured 2026-11-25 with the registry's own client on every registry of the host: EU, ASIA, the four
production operators, sbx-alpha, sbx-beta and both sandbox operators hold 13 of the 14 paths the registry asks its sidecar; agentvault/audit/allow
is defined nowhere on them (Sandbox Regulator, stood up from the V0675 stack cut, holds 14 of 14).

Pinned (agentvault_registry/opa_policy_check.py):
  - the paths are the ones the sidecar's client is asked (the first argument of shadow_check and query_opa, read from the registry's own source),
    never a hand list, and never the verifier's rules (layer C evaluates its own policy file with `opa eval`, no sidecar)
  - a sidecar holds a path when a module it loaded declares that package and that rule (both rule-head shapes OPA answers)
  - a missing path is named and fails (exit 1); OPA switched off, an unreachable sidecar or a refused read is NOT MEASURED (exit 2), never "held"
RED on the cut (2d4aec2e7): the module does not exist.
"""
from __future__ import annotations

import asyncio

import pytest

from agentvault_registry import opa_client
from agentvault_registry import opa_policy_check as opc


def _module(pkg, rules, ref_heads=False, file=None):
    path = [{"type": "var", "value": "data"}] + [{"type": "string", "value": p} for p in pkg.split(".")]
    heads = [({"ref": [{"type": "var", "value": r}]} if ref_heads else {"name": r}) for r in rules]
    return {"id": f"/policies/{file or pkg}.rego", "ast": {"package": {"path": path}, "rules": [{"head": h} for h in heads]}}


ALL = {"result": [
    _module("agentvault.admin", ["allow", "deny_reason"]), _module("agentvault.agent", ["allow"]), _module("agentvault.developer", ["allow"]),
    _module("agentvault.audit", ["allow"], ref_heads=True),
    _module("agentvault.invariants", ["write_allowed", "bulk_blast_radius_ok", "flag_pairing_ok", "contract_settlement_ok", "venue_order_ok",
                                      "fiat_flow_ok", "peer_value_transfer_ok", "mint_allowed", "trust_domain_bound", "liability_composition_ok"],
            ref_heads=True),
    # V0677 77-OI: the five shadow invariants, a second file of the same package (agentvault_invariants_shadow.rego), as the sidecar lists it
    _module("agentvault.invariants", ["approval_decider_ok", "regulator_caller_write_ok", "regulator_write_routes", "issuance_ok",
                                      "mandate_payment_ok", "audit_read_logged_ok"], ref_heads=True, file="agentvault_invariants_shadow"),
]}
WITHOUT_AUDIT = {"result": [m for m in ALL["result"] if "audit" not in m["id"]]}


class _Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


class _Client:
    def __init__(self, resp=None, exc=None):
        self.resp, self.exc, self.urls = resp, exc, []

    async def get(self, url):
        self.urls.append(url)
        if self.exc:
            raise self.exc
        return self.resp


def _use(monkeypatch, client, enabled=True):
    monkeypatch.setenv("OPA_ENABLED", "true" if enabled else "false")
    monkeypatch.setenv("OPA_URL", "https://opa:8181")

    async def get_client():
        return client
    monkeypatch.setattr(opa_client, "get_client", get_client)

    async def close_client():
        return None
    monkeypatch.setattr(opa_client, "close_client", close_client)


def test_the_paths_are_the_sidecar_clients_calls():
    asked = opc.client_policy_paths()
    for p in ("agentvault/admin/allow", "agentvault/agent/allow", "agentvault/developer/allow", "agentvault/audit/allow",
              "agentvault/invariants/write_allowed", "agentvault/invariants/flag_pairing_ok", "agentvault/invariants/liability_composition_ok"):
        assert p in asked, p
    # V0677 77-OI: the shadow invariants' observations are the sidecar client's calls too (observe_invariant, observe_invariant_later)
    for n in ("approval_decider_ok", "regulator_caller_write_ok", "issuance_ok", "mandate_payment_ok", "audit_read_logged_ok"):
        assert f"agentvault/invariants/{n}" in asked, n
    # the verifier's rules are evaluated by its own `opa eval`, never asked of the sidecar
    assert not [p for p in asked if p.startswith("agentvault/verifier/")]
    assert "agentvault/jurisdiction/profile_coherent" not in asked
    assert asked == sorted(set(asked))


def test_held_reads_both_rule_head_shapes():
    held, modules = opc.held_policy_paths(ALL)
    assert "agentvault/audit/allow" in held and "agentvault/admin/allow" in held
    assert "agentvault/invariants/mint_allowed" in held
    assert "agentvault.audit" in modules


def test_every_asked_path_held_passes(monkeypatch):
    client = _Client(_Resp(200, ALL))
    _use(monkeypatch, client)
    r = asyncio.run(opc.check())
    assert r["status"] == "held", r
    assert r["missing"] == [] and r["held"] == len(r["asked"])
    assert client.urls == ["https://opa:8181/v1/policies"]
    assert opc.exit_code(r) == 0


def test_a_missing_policy_is_named_and_fails(monkeypatch):
    _use(monkeypatch, _Client(_Resp(200, WITHOUT_AUDIT)))
    r = asyncio.run(opc.check())
    assert r["status"] == "missing"
    assert r["missing"] == ["agentvault/audit/allow"]
    assert opc.exit_code(r) == 1
    assert "agentvault/audit/allow" in opc.verdict_line(r)


@pytest.mark.parametrize("client,enabled,why", [
    (_Client(_Resp(200, ALL)), False, "OPA_ENABLED"),
    (_Client(exc=ConnectionError("refused")), True, "did not answer"),
    (_Client(_Resp(403, {})), True, "403"),
])
def test_off_unreachable_or_refused_is_not_measured(monkeypatch, client, enabled, why):
    _use(monkeypatch, client, enabled=enabled)
    r = asyncio.run(opc.check())
    assert r["status"] == "not_measured", r
    assert why in r["reason"]
    assert opc.exit_code(r) == 2
