"""Every contract row that expects a success names what it checks (V0689's sandbox run, 2026-12-27, 89-CS's listContracts).

The sweep judges such a row by its keys: the row's own (expect_keys, filled from the harvested shapes by get_contract when
empty), its item keys or a declared lack of a stable shape, else the tool's outputSchema.required. A row with none of them
is a "contract gap" and reads red in every MCP tester night; listContracts did, from V0689 on, after its row was read but
never run. Here such a row is red in the build.
"""
from __future__ import annotations

import inspect
import json
from dataclasses import replace

from agentvault_registry.api_tests.categories.flow_mcp_lifecycle.test_flow_mcp_lifecycle import (
    _evaluate_contract, _schema_required_keys)
from agentvault_registry.api_tests.contracts.mcp_contracts import MCP_CONTRACTS, McpContract, get_contract
from agentvault_registry.api_tests.contracts.mcp_contracts_autogen import MCP_AUTOGEN_CONTRACTS
from agentvault_registry.mcp.server import ALL_TOOL_SCHEMAS
from agentvault_registry.mcp.server_admin import ADMIN_TOOL_SCHEMAS
from agentvault_registry.services import limit_tests


def _tools():
    return {t["name"]: t for t in list(ALL_TOOL_SCHEMAS) + list(ADMIN_TOOL_SCHEMAS)}


def judged_by_nothing(contract: McpContract, tool: dict) -> bool:
    """The sweep's own order of looking (_evaluate_contract): a success row with nothing to hold the answer against."""
    if contract.skip_reason or contract.expect_status != "success":
        return False
    if contract.expect_keys or contract.expect_item_keys or contract.no_stable_shape:
        return False
    return not _schema_required_keys(tool)


def gaps(names, resolve, tools) -> list:
    return sorted(n for n in names if n in tools and judged_by_nothing(resolve(n), tools[n]))


def test_no_success_row_is_judged_by_nothing():
    tools = _tools()
    found = gaps(set(MCP_CONTRACTS) | set(MCP_AUTOGEN_CONTRACTS), get_contract, tools)
    assert found == [], (f"{len(found)} row(s) expect a success and name no key, no item key and no_stable_shape, and the "
                         f"tool declares no outputSchema.required: the sweep reads each as a contract gap: {found}. "
                         "Name the keys the answer carries (expect_keys) in api_tests/contracts/mcp_contracts.py.")


def test_the_rule_is_the_sweeps_own_a_row_without_keys_is_a_gap_there_too():
    tools = _tools()
    name, tool = next((n, t) for n, t in sorted(tools.items()) if not _schema_required_keys(t))
    bare = McpContract(tier="2", expect_status="success")
    assert judged_by_nothing(bare, tool)
    ok, why = _evaluate_contract(tool, bare, True, "200", {"result": {"items": []}}, None, has_explicit_contract=True)
    assert ok is False and "contract gap" in why, (ok, why)
    keyed = replace(bare, expect_keys=["items"])
    assert not judged_by_nothing(keyed, tool)
    ok, why = _evaluate_contract(tool, keyed, True, "200", {"result": {"items": []}}, None, has_explicit_contract=True)
    assert "contract gap" not in str(why), why


def test_the_control_a_row_with_no_keys_is_named():
    tools = _tools()
    name = next(n for n, t in sorted(tools.items()) if not _schema_required_keys(t))
    bare = McpContract(tier="2", expect_status="success")
    assert gaps({name}, lambda n: bare, tools) == [name]
    assert len(tools) > 800, "the tool lists read short: a check over nothing passes"


def test_a_limit_test_row_passes_with_its_keys_or_the_switched_off_sentence_and_nothing_else():
    contract = get_contract("theprotocol_startLimitTest")

    def judged(payload, status="200"):
        body = {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps(payload)}]}}
        return _evaluate_contract(_tools()["theprotocol_startLimitTest"], contract, status == "200", status, body, None,
                                  has_explicit_contract=True)
    opened = {"id": "lt_1", "state": "open", "counts": False, "open_until": "2026-12-30T20:00:00+00:00"}
    off = {"error": "Error: startLimitTest returned HTTP 409: " + contract.switched_off_answer}
    assert contract.switched_off_answer in inspect.getsource(limit_tests.open_test), "the service's own sentence"
    assert judged(opened)[0] and judged(off, "409")[0]
    assert not judged({"id": "lt_1"})[0], "an answer that lacks keys"
    assert not judged({"error": "Error: startLimitTest returned HTTP 409: One test a day counts"}, "409")[0]
    assert not judged({"error": "Error: startLimitTest returned HTTP 500: " + contract.switched_off_answer}, "500")[0]
