"""V0686 86-CL: getChatLinkPy and listBacklog get their answers described in the MCP tester.

The tool test of the night of 2026-12-19 failed on the chat link's new download tool, "contract gap: no expect_keys AND no
outputSchema.required": its entry in MCP_CONTRACTS carried a tier and nothing else, and no key had been harvested for a tool that new.
The tool works; the sweep had nothing to hold its answer to, so the pair proof would have failed on it, and every nightly pair after.
listBacklog had no entry at all and read the same way wherever the backlog is on (the tool is listed only there).

The keys are read from the code that builds each answer, and pinned to it here, as for listAuditGrants
(test_mcp_contract_list_audit_grants_v0678.py): a key renamed or added in the code fails this file, not a sweep.
  getChatLinkPy: the `out` dict of mcp/tools_discovery.py get_chat_link_py, which a call fills with the file's facts and then with
                 `preview` (the first lines) or, with full=true, `content`; those two follow the argument, so the contract holds the rest.
  listBacklog:   mcp/tools_backlog.py list_backlog passes the route's answer through, the route (routers/backlog.py) returns
                 services/backlog.py list_items, and list_items returns what _page builds in both of its branches.

Driven through the tester's own judge (flow_mcp_lifecycle._evaluate_contract) with the contract the sweep looks up (get_contract).
"""
from __future__ import annotations

import ast
import json
import pathlib

import pytest

from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as F
from agentvault_registry.api_tests.contracts.mcp_contracts import MCP_CONTRACTS, McpFixtureBag, get_contract

CHAT = "theprotocol_getChatLinkPy"
BACKLOG = "theprotocol_listBacklog"
_BAG = McpFixtureBag(sentinel_did="did:theprotocol:test", sentinel_jwt="x")
PKG = pathlib.Path(F.__file__).resolve().parents[3]          # agentvault_registry/ inside src/ (or the image's package folder)

CHAT_ANSWER = {"filename": "theprotocol-chat.py", "url": "/api/v1/downloads/theprotocol-chat.py", "content_type": "text/x-python",
               "version": "1.0.0", "size_bytes": 52113, "sha256": "ab" * 32}
BACKLOG_ANSWER = {"items": [], "total": 0, "counts": {"state": {}}, "filters": {}, "limit": 5, "offset": 0,
                  "authority": {"governing_here": False}, "protocol_treasury": None}
ANSWERS = {CHAT: CHAT_ANSWER, BACKLOG: BACKLOG_ANSWER}


def _answer(body: dict) -> dict:
    return {"result": {"content": [{"type": "text", "text": json.dumps(body)}]}}


def _judge(tool: str, body: dict):
    return F._evaluate_contract({"name": tool}, get_contract(tool), True, "200", _answer(body), _BAG,
                                has_explicit_contract=tool in MCP_CONTRACTS)


def _tree(*parts: str) -> ast.Module:
    return ast.parse(pathlib.Path(PKG, *parts).read_text(encoding="utf-8"))


def _function(tree: ast.Module, name: str):
    return next(n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name)


def _returns(fn) -> list:
    return [n.value for n in ast.walk(fn) if isinstance(n, ast.Return)]


def _awaited_call(node) -> ast.Call:
    assert isinstance(node, ast.Await) and isinstance(node.value, ast.Call), ast.dump(node)[:120]
    return node.value


def _chat_link_keys() -> tuple[list, list]:
    """(the keys of the `out` dict literal, the keys a call adds to it afterwards: out["x"] = ...) of get_chat_link_py, from its source."""
    fn = _function(_tree("mcp", "tools_discovery.py"), "get_chat_link_py")
    literal = [n.value for n in ast.walk(fn) if isinstance(n, ast.Assign) and isinstance(n.value, ast.Dict)
               and any(isinstance(t, ast.Name) and t.id == "out" for t in n.targets)]
    assert len(literal) == 1, "get_chat_link_py builds its answer in one `out` dict"
    added = [t.slice.value for n in ast.walk(fn) if isinstance(n, ast.Assign) for t in n.targets
             if isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name) and t.value.id == "out" and isinstance(t.slice, ast.Constant)]
    return [k.value for k in literal[0].keys], sorted(added)


def _page_keys() -> list:
    """The keys of the dict services/backlog.py _page returns, read from its source."""
    returns = [r for r in _returns(_function(_tree("services", "backlog.py"), "_page")) if isinstance(r, ast.Dict)]
    assert len(returns) == 1, "_page returns one dict"
    return [k.value for k in returns[0].keys]


@pytest.mark.parametrize("tool", [CHAT, BACKLOG])
def test_the_sweep_holds_a_real_answer_to_its_keys(tool):
    assert _judge(tool, ANSWERS[tool]) == (True, None)


@pytest.mark.parametrize("tool", [CHAT, BACKLOG])
def test_an_answer_missing_any_one_key_is_refused_by_name(tool):
    for key in ANSWERS[tool]:
        ok, why = _judge(tool, {k: v for k, v in ANSWERS[tool].items() if k != key})
        assert ok is False and "missing keys" in why and key in why, (tool, key, why)


@pytest.mark.parametrize("tool", [CHAT, BACKLOG])
def test_a_refusal_is_not_taken_for_an_answer(tool):
    ok, _why = _judge(tool, {"error": "downloads/theprotocol-chat.py returned HTTP 503: not carried"})
    assert ok is False


def test_the_chat_link_keys_are_the_ones_the_tool_builds():
    always, added = _chat_link_keys()
    assert always == ["filename", "url", "content_type", "version", "size_bytes", "sha256"]
    assert list(MCP_CONTRACTS[CHAT].expect_keys) == always
    assert added == ["content", "preview"], "a key added after the literal follows an argument: decide whether the contract holds it"
    assert not set(added) & set(MCP_CONTRACTS[CHAT].expect_keys)


def test_the_chat_link_answer_holds_with_the_first_lines_or_with_the_whole_file():
    assert _judge(CHAT, {**CHAT_ANSWER, "preview": "#!/usr/bin/env python3\n"}) == (True, None)
    assert _judge(CHAT, {**CHAT_ANSWER, "content": "#!/usr/bin/env python3\n"}) == (True, None)


def test_the_backlog_keys_are_the_ones_the_page_returns():
    assert _page_keys() == ["items", "total", "counts", "filters", "limit", "offset", "authority", "protocol_treasury"]
    assert list(MCP_CONTRACTS[BACKLOG].expect_keys) == _page_keys()


def test_the_backlog_tool_passes_the_page_through_from_route_to_service():
    # the tool returns the route's answer as it came
    tool = _function(_tree("mcp", "tools_backlog.py"), "list_backlog")
    (only,) = _returns(tool)
    call = _awaited_call(only)
    assert getattr(call.func, "id", None) == "_public" and call.args[0].value == "/api/v1/backlog"
    # the route is GET /api/v1/backlog and returns list_items
    routes = _tree("routers", "backlog.py")
    route = next(n for n in ast.walk(routes) if isinstance(n, ast.AsyncFunctionDef) and n.name == "list_backlog" and any(
        isinstance(d, ast.Call) and getattr(d.func, "attr", "") == "get" and d.args and getattr(d.args[0], "value", None) == "/api/v1/backlog"
        for d in n.decorator_list))
    assert "bl.list_items" in ast.unparse(route)
    # list_items returns what _page builds, in both of its branches
    returns = _returns(_function(_tree("services", "backlog.py"), "list_items"))
    assert len(returns) == 2
    assert [_awaited_call(r).func.id for r in returns] == ["_page", "_page"]


def test_each_contract_asks_the_tier_the_server_gives_the_tool():
    from agentvault_registry.mcp import audit
    for tool in (CHAT, BACKLOG):
        assert MCP_CONTRACTS[tool].tier == "1" and tool in audit._TIER_1_TOOLS, tool


def test_the_backlog_tool_is_listed_only_where_the_backlog_is_on():
    """Why a success contract is safe: a target with CODE_BACKLOG_ENABLED off is not shown the tool, so the sweep never calls it."""
    from agentvault_registry.mcp import tool_switches
    assert BACKLOG in tool_switches.NEEDS_CODE_BACKLOG
