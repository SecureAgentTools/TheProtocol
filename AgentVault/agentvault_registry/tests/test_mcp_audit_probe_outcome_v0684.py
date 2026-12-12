"""V0684 84-PR: the lifecycle sweep's audit probe expects the outcome its call's own answer earned.

V0683's MCP audit (83-MA) records a tool's ERROR answer as `failure`; the probe still asked for `success` only, so every
admin tool whose contract expects a refusal read "missing audit row": 41 reds on the V0683 sandbox pair, all of them
tools that answered HTTP 404, 422 or 400 and were audited. The probe now reads the same rule from the answer it got.
"""
from __future__ import annotations

import asyncio
import json

import pytest

from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as F
from agentvault_registry.api_tests.contracts.mcp_contracts import McpContract, McpFixtureBag
from agentvault_registry.mcp.audit import answer_failure
from agentvault_registry.mcp.server import _tool_result_payload
from agentvault_registry.mcp.server_admin import _admin_result_payload

TOOL = "theprotocol_approvePeerRegistry"
_BAG = McpFixtureBag(sentinel_did="did:theprotocol:test", sentinel_jwt="x")
_CONTRACT = McpContract(tier="admin", expect_audit_row=True)

REFUSALS = [
    {"error": "Error: HTTP 404: Peer registry not found"},
    {"status_code": 404, "upstream_error": "approve returned HTTP 404", "detail": "not found", "path": "/x"},
]
SUCCESSES = [{"ok": True}, {"items": [], "error": None}, {"error": ""}, {"status_code": 200}]


def _envelope(payload):
    return {"jsonrpc": "2.0", "id": 1, "result": payload}


@pytest.mark.parametrize("raw", REFUSALS + SUCCESSES, ids=lambda v: json.dumps(v)[:60])
@pytest.mark.parametrize("dispatcher", [_admin_result_payload, _tool_result_payload], ids=["admin", "public"])
def test_the_probe_judges_an_answer_the_way_the_audit_does(raw, dispatcher):
    """What the audit records is judged from the dispatcher's own payload, which is also what the caller receives."""
    payload = dispatcher(raw)
    audited = "failure" if answer_failure(raw if dispatcher is _admin_result_payload else payload) else "success"
    assert F._expected_audit_outcomes(_envelope(payload)) == (audited,)


def test_a_dispatcher_refusal_is_a_failure_or_an_error_row():
    envelope = {"jsonrpc": "2.0", "id": 1, "error": {"code": -32602, "message": "Invalid params"}}
    assert F._expected_audit_outcomes(envelope) == ("failure", "error")


@pytest.mark.parametrize("answer", [None, {"_raw": "<html>"}, "nonsense"])
def test_no_readable_answer_keeps_asking_for_success(answer):
    assert F._expected_audit_outcomes(answer) == ("success",)


def _probe(monkeypatch, rows, answer):
    async def _rows(target, tool_name, since_iso, jwt=""):
        return rows

    async def _no_wait(_seconds):
        return None

    monkeypatch.setattr(F, "_query_recent_audit_rows", _rows)
    monkeypatch.setattr(F.asyncio, "sleep", _no_wait)
    return asyncio.run(F._verify_post_call_assertions(
        None, _CONTRACT, TOOL, "2026-12-11T00:00:00+00:00", jwt="j", bag=_BAG, answer=answer))


def _row(outcome):
    return {"outcome": outcome, "target_id": TOOL}


def test_a_refused_call_with_its_failure_row_is_healthy(monkeypatch):
    answer = _envelope(_admin_result_payload(REFUSALS[0]))
    assert _probe(monkeypatch, [_row("failure")], answer) == (True, None)


def test_a_refused_call_audited_as_success_is_red(monkeypatch):
    ok, why = _probe(monkeypatch, [_row("success")], _envelope(_admin_result_payload(REFUSALS[0])))
    assert ok is False and "missing audit row" in why and "failure" in why


def test_a_successful_call_still_needs_a_success_row(monkeypatch):
    answer = _envelope(_admin_result_payload(SUCCESSES[0]))
    assert _probe(monkeypatch, [_row("success")], answer) == (True, None)
    ok, why = _probe(monkeypatch, [_row("failure")], answer)
    assert ok is False and "success" in why


def test_a_call_that_left_no_row_is_red_either_way(monkeypatch):
    ok, why = _probe(monkeypatch, [], _envelope(_admin_result_payload(REFUSALS[1])))
    assert ok is False and "missing audit row" in why


def test_both_sweeps_hand_the_probe_the_answer_they_judged():
    """The helper is no help to a sweep that does not pass it the envelope: both call sites must."""
    import ast
    import pathlib
    tree = ast.parse(pathlib.Path(F.__file__).read_text(encoding="utf-8"))
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and getattr(n.func, "id", "") == "_verify_post_call_assertions"]
    handed = sorted(ast.unparse(k.value) for c in calls for k in c.keywords if k.arg == "answer")
    assert len(calls) == 2 and handed == ["body_a", "rpc_body"]
