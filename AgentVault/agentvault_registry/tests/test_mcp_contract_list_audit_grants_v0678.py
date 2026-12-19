"""V0678 78-AG (Guild gwo_658dae39b2b024ff79b5b48a): listAuditGrants gets its contract in the MCP tester.

V0677's MCP lifecycle sweep (run 8fa5bc3539254336, sbx-alpha's console) had one failure: theprotocol_listAuditGrants, "contract gap:
no expect_keys AND no outputSchema.required". The tester had nothing to hold the answer to: no entry in MCP_CONTRACTS, no harvested
keys, no output schema. The route (GET /api/v1/audit-grants, routers/audit_grants.list_mine) declares no response model; its answer is
what services/audit_grants.list_for returns, so the contract's keys are read from that return, and pinned to it here: a key renamed
there fails this file, not a sweep.

Driven through the tester's own judge (flow_mcp_lifecycle._evaluate_contract) with the contract the sweep looks up (get_contract).
"""
from __future__ import annotations

import ast
import json
import pathlib

from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as F
from agentvault_registry.api_tests.contracts.mcp_contracts import MCP_CONTRACTS, McpFixtureBag, get_contract

TOOL = "theprotocol_listAuditGrants"
_BAG = McpFixtureBag(sentinel_did="did:theprotocol:test", sentinel_jwt="x")
SERVICE = pathlib.Path(F.__file__).resolve().parents[3] / "services" / "audit_grants.py"


def _answer(body: dict) -> dict:
    return {"result": {"content": [{"type": "text", "text": json.dumps(body)}]}}


def _judge(body: dict):
    return F._evaluate_contract({"name": TOOL}, get_contract(TOOL), True, "200", _answer(body), _BAG,
                                has_explicit_contract=TOOL in MCP_CONTRACTS)


def _list_for_keys() -> list:
    """The keys of the dict services/audit_grants.list_for returns, read from its source."""
    tree = ast.parse(SERVICE.read_text(encoding="utf-8"))
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "list_for")
    returns = [n.value for n in ast.walk(fn) if isinstance(n, ast.Return) and isinstance(n.value, ast.Dict)]
    assert len(returns) == 1, "list_for returns one dict"
    return [k.value for k in returns[0].keys]


def test_the_sweep_holds_a_real_answer_to_its_keys():
    assert _judge({"about_me": [], "held": [{"id": "agr_1"}], "partner_homes": []}) == (True, None)


def test_an_answer_missing_a_key_is_refused_by_name():
    ok, why = _judge({"about_me": []})
    assert ok is False and "missing keys" in why and "held" in why


def test_the_keys_are_the_ones_the_service_returns():
    assert _list_for_keys() == ["about_me", "held", "partner_homes"]
    assert list(MCP_CONTRACTS[TOOL].expect_keys) == _list_for_keys()


def test_the_contract_asks_the_tier_the_server_gives_the_tool():
    from agentvault_registry.mcp import audit
    assert MCP_CONTRACTS[TOOL].tier == "3" and TOOL in audit._TIER_3_TOOLS
