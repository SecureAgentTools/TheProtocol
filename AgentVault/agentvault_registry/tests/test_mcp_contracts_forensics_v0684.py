"""V0684 84-PR: V0683's forensic inbox, swarm scanner and money-trace tools get their contracts in the MCP tester.

V0683's lifecycle sweep had eight reds from them: six called with no arguments ("missing a required argument") and two
reads with "contract gap: no expect_keys AND no outputSchema.required". Each contract is driven through the tester's own
judge here, and every refusal it pins is read from the source that raises it, so a reworded refusal fails this file and
not a sweep.
"""
from __future__ import annotations

import ast
import json
import pathlib

import pytest

from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as F
from agentvault_registry.api_tests.contracts.mcp_contracts import MCP_CONTRACTS, McpFixtureBag, get_contract
from agentvault_registry.mcp.server_admin import ADMIN_TOOL_SCHEMAS, _admin_result_payload

SRC = pathlib.Path(F.__file__).resolve().parents[3]
_BAG = McpFixtureBag(sentinel_did="did:theprotocol:test", sentinel_jwt="x")
_ZERO = "00000000-0000-0000-0000-000000000000"
_SCHEMAS = {s["name"]: s["inputSchema"] for s in ADMIN_TOOL_SCHEMAS}

TOOLS = ["getForensicFindings", "setForensicFindingState", "getSwarmScannerSettings", "setSwarmScannerSettings",
         "addSwarmExclusion", "removeSwarmExclusion", "adminForensicOutflow", "adminForensicMadeWhole"]

# tool -> (the source that raises its refusal, the words in that source)
REFUSALS = {
    "setForensicFindingState": ("routers/admin_health.py", "no finding has that key"),
    "setSwarmScannerSettings": ("services/swarm_detect.py", "is not one of the scanner's settings"),
    "addSwarmExclusion": ("routers/admin_health.py", "an agent is named by its DID"),
    "removeSwarmExclusion": ("routers/admin_health.py", "no exclusion has that id"),
    "adminForensicOutflow": ("services/forensic_outflow.py", "on this frame's TEG"),
}


def _name(tool):
    return f"theprotocol_{tool}"


def _dispatched(raw):
    """The envelope the admin server answers with for a tool that returned `raw`."""
    return {"jsonrpc": "2.0", "id": 1, "result": _admin_result_payload(raw)}


def _judge(tool, raw, code="200"):
    envelope = _dispatched(raw)
    ok = F._wrapped_http_status(envelope) is None
    if not ok:
        code = str(F._wrapped_http_status(envelope))
    return F._evaluate_contract({"name": _name(tool)}, get_contract(_name(tool)), ok, code, envelope, _BAG,
                                has_explicit_contract=True)


@pytest.mark.parametrize("tool", TOOLS)
def test_each_tool_has_a_contract_that_satisfies_its_schema(tool):
    assert _name(tool) in MCP_CONTRACTS, "no contract: the sweep calls it with no arguments"
    contract = MCP_CONTRACTS[_name(tool)]
    assert contract.tier == "admin"
    missing = [k for k in _SCHEMAS[_name(tool)].get("required", []) if k not in contract.arguments]
    assert missing == []


@pytest.mark.parametrize("tool", sorted(REFUSALS))
def test_every_pinned_refusal_is_in_the_source_that_raises_it(tool):
    path, words = REFUSALS[tool]
    assert words in (SRC / path).read_text(encoding="utf-8")
    assert any(words in m for m in MCP_CONTRACTS[_name(tool)].expect_error_message_contains)


REFUSED = {
    "setForensicFindingState": (404, '{"detail": "no finding has that key"}'),
    "setSwarmScannerSettings": (422, '{"detail": "\'phase6_no_such_section\' is not one of the scanner\'s settings"}'),
    "addSwarmExclusion": (422, '{"detail": "an agent is named by its DID"}'),
    "removeSwarmExclusion": (404, '{"detail": "no exclusion has that id"}'),
}


@pytest.mark.parametrize("tool", sorted(REFUSED))
def test_the_sweep_holds_a_write_to_its_refusal(tool):
    status, detail = REFUSED[tool]
    raw = {"status_code": status, "upstream_error": f"returned HTTP {status}", "detail": detail, "path": "/x"}
    assert _judge(tool, raw) == (True, None)
    ok, why = _judge(tool, {"ok": True})           # a write that went through would be a mutation the sweep made
    assert ok is False


def test_the_sweeps_writes_aim_only_at_what_cannot_exist():
    """Each write the sweep sends is refused before it changes anything because its target is not there: a real finding,
    section, DID, exclusion or transaction in these arguments would be changed by the sweep."""
    args = {tool: MCP_CONTRACTS[_name(tool)].arguments for tool in TOOLS}
    assert args["setForensicFindingState"]["finding_key"] == "phase6-no-such-finding"
    assert list(args["setSwarmScannerSettings"]["changes"]) == ["phase6_no_such_section"]
    assert not args["addSwarmExclusion"]["value"].startswith("did:")
    assert args["removeSwarmExclusion"]["exclusion_id"] == 999999999
    assert args["adminForensicOutflow"]["anchor"] == args["adminForensicMadeWhole"]["anchor"] == _ZERO
    assert args["adminForensicMadeWhole"]["side_only"] is True


def test_the_outflow_of_a_transaction_that_does_not_exist():
    raw = {"error": f"no transaction {_ZERO} on this frame's TEG", "nodes": []}
    assert _judge("adminForensicOutflow", raw) == (True, None)
    ok, _ = _judge("adminForensicOutflow", {"error": f"not measured: the TEG's read of {_ZERO} failed (x)"})
    assert ok is False


def _returned_dict_keys(path, function):
    tree = ast.parse((SRC / path).read_text(encoding="utf-8"))
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == function)
    returns = [n.value for n in ast.walk(fn) if isinstance(n, ast.Return) and isinstance(n.value, ast.Dict)]
    return [k.value for k in returns[-1].keys]


@pytest.mark.parametrize("tool,path,function", [
    ("getForensicFindings", "routers/admin_health.py", "forensics_findings"),
    ("getSwarmScannerSettings", "mcp/tools_admin.py", "get_swarm_scanner_settings"),
])
def test_a_reads_keys_are_the_ones_the_source_returns(tool, path, function):
    assert list(MCP_CONTRACTS[_name(tool)].expect_keys) == _returned_dict_keys(path, function)


def test_the_findings_inbox_is_refused_by_the_missing_key():
    full = {k: 0 for k in MCP_CONTRACTS[_name("getForensicFindings")].expect_keys}
    assert _judge("getForensicFindings", full) == (True, None)
    del full["swarm"]
    ok, why = _judge("getForensicFindings", full)
    assert ok is False and "swarm" in why


def test_scanner_settings_that_could_not_be_read_are_not_healthy():
    good = {"settings": {"config": {}}, "exclusions": {"exclusions": []}}
    assert _judge("getSwarmScannerSettings", good) == (True, None)
    nested = {"settings": {"status_code": 503, "upstream_error": "returned HTTP 503"}, "exclusions": {"exclusions": []}}
    ok, why = _judge("getSwarmScannerSettings", nested)
    assert ok is False and "side_effect_assert" in why


def test_one_sides_answer_must_have_read_the_teg():
    side = {"reads": {"teg": "ok"}}
    assert _judge("adminForensicMadeWhole", {"side": side, "record": "r"}) == (True, None)
    ok, why = _judge("adminForensicMadeWhole", {"side": {"reads": {"teg": "boom"}}, "record": "r"})
    assert ok is False and "side_effect_assert" in why
    assert _judge("adminForensicMadeWhole", {"record": "r"})[0] is False


def test_the_zero_anchor_pins_agree():
    for tool in ("adminForensicOutflow", "adminForensicMadeWhole"):
        assert MCP_CONTRACTS[_name(tool)].arguments["anchor"] == _ZERO
    assert MCP_CONTRACTS[_name("adminForensicMadeWhole")].arguments["side_only"] is True
    assert json.dumps(MCP_CONTRACTS[_name("setSwarmScannerSettings")].arguments["changes"]) != "{}"
