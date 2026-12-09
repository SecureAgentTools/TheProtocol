"""V0683 83-GR: the audit policy's clamp (the stack's identity-fabric/policies/agentvault_audit.rego) judged by a real opa (the sidecars' own
version, 1.21.0), on the exact facts serve_read sends (services/audit_grants.policy_input).

On a grid of reads and questions the policy and Python decide alike: a read that takes no question is refused one; a ledger read is refused a
key outside its list, an invalid value, a window or a page over its bound, and a frame-wide scope. A registry older than V0683 sends none of
the question's facts and serves no ledger read: its reads are allowed as before, so the policy can reach the sidecars before the code.
Skipped unless OPA_VERIFIER_BIN names an opa binary and OPA_VERIFIER_POLICY_DIR the stack's identity-fabric/policies directory.
RED on the V0682 policy: it judges no question (a prefix key, a 40-day window and a frame-wide ledger search are all allowed).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
from types import SimpleNamespace

import pytest

BIN = os.environ.get("OPA_VERIFIER_BIN")
POLICY_DIR = os.environ.get("OPA_VERIFIER_POLICY_DIR")
if not (BIN and POLICY_DIR):
    pytest.skip("needs an opa binary (OPA_VERIFIER_BIN) and the stack's identity-fabric/policies (OPA_VERIFIER_POLICY_DIR). "
                "Skipped, never silently passed.", allow_module_level=True)

from agentvault_registry.services import audit_grants as ag  # noqa: E402
from agentvault_registry.services import audit_ledger as al  # noqa: E402

NOW = dt.datetime.now(dt.timezone.utc)
DAY = dt.timedelta(days=1)


def allow(facts):
    r = subprocess.run([BIN, "eval", "-d", POLICY_DIR, "-I", "--format", "json", "data.agentvault.audit.allow"],
                       input=json.dumps(facts), capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    out = json.loads(r.stdout)
    return out["result"][0]["expressions"][0]["value"] if out.get("result") else None


def facts(scope, read, params):
    """What serve_read sends for a live grant, its grantee, an issuer who still holds, the read in the grant's list."""
    try:
        q, valid = al.validate(read, params, NOW), True
    except ag.AuditRefusal:
        q, valid = {}, False
    return ag.policy_input(SimpleNamespace(scope_kind=scope), read, grant_live=True, is_grantee=True, in_scope=True, issuer_holds=True,
                           params=params, question=q, valid=valid), valid


GRID = [
    ("developer", "account", {}, True),
    ("developer", "account", {"limit": "5"}, False),
    ("organization", "members", {"start": NOW.isoformat()}, False),
    ("developer", "ledger_search", {}, True),
    ("organization", "ledger_search", {"start": (NOW - 31 * DAY).isoformat(), "event_type": "TokensTransferred", "limit": "200",
                                       "offset": "10000", "order": "asc"}, True),
    ("developer", "ledger_search", {"start": (NOW - 40 * DAY).isoformat()}, False),
    ("developer", "ledger_search", {"idempotency_prefix": "xfer-"}, False),
    ("developer", "ledger_search", {"limit": "201"}, False),
    ("developer", "ledger_search", {"offset": "10001"}, False),
    ("developer", "ledger_search", {"transaction_id": "tx%"}, False),
    ("developer", "ledger_trace", {"transaction_id": "tx-1"}, True),
    ("developer", "ledger_trace", {}, False),
    ("developer", "ledger_trace", {"transaction_id": "tx-1", "start": NOW.isoformat()}, False),
    ("organization", "ledger_findings", {"start": (NOW - 7 * DAY).isoformat()}, True),
    ("organization", "ledger_findings", {"start": (NOW - 8 * DAY).isoformat()}, False),
    ("organization", "ledger_findings", {"party": "did:x:y"}, False),
]


@pytest.mark.parametrize("scope,read,params,want", GRID)
def test_the_policy_and_python_judge_each_question_alike(scope, read, params, want):
    f, python = facts(scope, read, params)
    assert python is want, (read, params)
    assert allow(f) is want, (read, params, f)


def test_a_registry_older_than_the_question_is_judged_as_before():
    base = {"grant_live": True, "is_grantee": True, "read_in_scope": True, "issuer_holds": True, "method": "GET", "scope_kind": "developer"}
    assert allow(base) is True
    assert allow({**base, "method": "POST"}) is False and allow({**base, "issuer_holds": False}) is False


def test_the_policy_refuses_a_ledger_read_on_a_frame_wide_grant_and_a_fact_python_did_not_check():
    f, _ = facts("frame_money", "ledger_search", {})
    assert allow(f) is False, "the frame-wide scopes get no ledger search"
    f, _ = facts("developer", "ledger_search", {})
    assert allow(f) is True
    for k, v in (("window_seconds", 32 * 86400), ("limit", 201), ("offset", 10001), ("question_valid", False),
                 ("question_keys", ["idempotency_prefix"]), ("read_name", "ledger_scan")):
        assert allow({**f, k: v}) is False, k
