"""89-MT3: what the run history stores of an answer.

An answer can carry anything a registry holds and the history keeps every row for weeks, so both rules sit at the one
place a row is slimmed for storage (routers/mcp_tester.py). A row that passed or was skipped: the SHAPE (field names,
types, yes and no), never a text. A FAILED row: its evidence, with addresses withheld and personal fields as "str".
"""
from __future__ import annotations

import json

import pytest

from agentvault_registry.routers import mcp_tester

ADDRESS = "someone.real@example.org"
NAME = "Ada Lovelace"
ANSWER = {
    "total": 2,
    "success": False,
    "next": None,
    "developers": [{"email": ADDRESS, "name": NAME, "is_admin": True, "agent_count": 3}],
    "by_owner": {ADDRESS: 4, "did:theprotocol:x_at_example_org": 1},
    "note": "",
}


def _row(healthy, data=None, error=None, skip=None):
    return {"name": "n", "authRequired": "admin", "healthy": healthy, "expected_failure": False, "statusCode": 200,
            "error": error, "responseData": {"tool": "theprotocol_getAdminDevelopers",
                                             "result_excerpt": ANSWER if data is None else data,
                                             "skip_reason": skip}}


@pytest.mark.parametrize("healthy", [True, False])
def test_no_text_of_an_answer_is_stored(healthy):
    stored = json.dumps(mcp_tester._slim_row(_row(healthy)))
    for leaked in (ADDRESS, NAME, "someone", "Lovelace", "x_at_example_org"):
        assert leaked not in stored, leaked


def test_the_shape_stays():
    ex = mcp_tester._slim_row(_row(True))["response_excerpt"]
    assert ex["total"] == "int" and ex["success"] is False and ex["next"] is None and ex["note"] == ""
    assert ex["developers"] == [{"email": "str", "name": "str", "is_admin": True, "agent_count": "int"}]
    assert sorted(ex["by_owner"].values()) == ["int", "int"]


def test_a_shape_a_row_already_wrote_is_not_lost():
    ex = mcp_tester._slim_row(_row(True, data={"a": "dict(12 keys)", "b": "list(3)", "c": "str", "d": "null"}))
    assert ex["response_excerpt"] == {"a": "dict(12 keys)", "b": "list(3)", "c": "str", "d": "null"}


def test_an_address_in_a_rows_own_sentence_is_withheld():
    r = mcp_tester._slim_row(_row(False, error=f"HTTP 409: {ADDRESS} exists already"))
    assert ADDRESS not in r["error"] and "exists already" in r["error"]
    r = mcp_tester._slim_row(_row(False, skip=f"no account for {ADDRESS}"))
    assert ADDRESS not in r["skip_reason"] and r["skip_reason"].startswith("no account for")


def test_the_emission_check_still_reads_a_call_that_did_no_work():
    row = mcp_tester._slim_row(_row(True, data={"success": False, "errors": ["Missing agent data"]}))
    assert "success=false" in mcp_tester._did_no_work(row)


def test_an_unreadable_answer_stores_its_type_only():
    ex = mcp_tester._truncate_response_excerpt({"a": {1, 2}})
    assert ex == {"a": "set"}


EVIDENCE = {
    "examples": ["AgentHeartbeat", "BalanceCorrected"],
    "p95_ms": 812.5,
    "state": "refusing",
    "detail": f"{ADDRESS} exists already",
    "answer_text": json.dumps({"developers": [{"email": ADDRESS, "display_name": NAME}]}),
    "developers": [{"email": ADDRESS, "name": NAME, "firstName": "Ada", "latitude": 52.5, "email_verified": True}],
    "event": {"event_type": "TokensTransferred", "data": {"amount": "1"}},
}


def test_a_failed_row_keeps_its_evidence():
    ex = mcp_tester._slim_row(_row(False, data=EVIDENCE))["response_excerpt"]
    assert ex["examples"] == ["AgentHeartbeat", "BalanceCorrected"] and ex["p95_ms"] == 812.5
    assert ex["state"] == "refusing" and ex["detail"].endswith("exists already")
    assert ex["developers"] == [{"email": "str", "name": "str", "firstName": "str", "latitude": "str",
                                 "email_verified": True}]
    assert ex["event"]["data"]["amount"] == "1"
    stored = json.dumps(ex)
    for leaked in (ADDRESS, NAME, "Lovelace"):
        assert leaked not in stored, leaked


@pytest.mark.parametrize("healthy, skipped", [(True, False), (False, True)])
def test_a_passed_or_skipped_row_keeps_no_evidence(healthy, skipped):
    row = _row(healthy, data=EVIDENCE)
    row["expected_failure"] = skipped
    ex = mcp_tester._slim_row(row)["response_excerpt"]
    assert ex["examples"] == ["str", "str"] and ex["p95_ms"] == "float" and ex["state"] == "str"

