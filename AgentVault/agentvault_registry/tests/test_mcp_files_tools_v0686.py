"""V0686 86-FX: the two MCP admin tools of Administration > Files (mcp/tools_files.py).

  * each tool is wired in every place an admin tool lives: its schema, the dispatch table, its category, read-only;
  * listRegistryFiles sends each filter to GET /api/v1/admin/files as the route names it (a repeated kind and state), with
    the caller's token, and refuses a kind or state the route does not know before it sends anything; the summary tool
    reads GET /api/v1/admin/files/summary; a developer who is not an admin is refused;
  * each tool's tester contract passes on the answer the route gives and fails on an answer that lost a key, the filter
    echo or a day; its keys are the ones services/admin_files.py returns.

RED on 60a86699b: mcp/tools_files.py does not exist.
"""
from __future__ import annotations

import ast
import asyncio
import pathlib

import httpx
import pytest
from fastapi import FastAPI, Request

from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as F
from agentvault_registry.api_tests.contracts.mcp_contracts import MCP_CONTRACTS, McpFixtureBag, get_contract
from agentvault_registry.mcp import tools_files as T
from agentvault_registry.mcp.auth_bridge import MCPAuthContext, MCPAuthError
from agentvault_registry.mcp.server_admin import ADMIN_TOOL_DISPATCH, ADMIN_TOOL_SCHEMAS, _admin_result_payload
from agentvault_registry.mcp.tool_categories import get_category
from agentvault_registry.mcp.tool_metadata import derive_annotations

SRC = pathlib.Path(T.__file__).resolve().parents[1]
ADMIN = MCPAuthContext(auth_type="developer", developer_id=3, is_admin=True, raw_token="admin-jwt")
MEMBER = MCPAuthContext(auth_type="developer", developer_id=5, is_admin=False, raw_token="member-jwt")
TOOLS = {"listRegistryFiles": T.list_registry_files, "getRegistryFilesSummary": T.get_registry_files_summary}
_BAG = McpFixtureBag(sentinel_did="did:theprotocol:test", sentinel_jwt="x")


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


@pytest.fixture
def seen(monkeypatch):
    """A registry that records each request the tools send and answers as the routes would."""
    calls = []
    app = FastAPI()

    @app.get("/api/v1/admin/files")
    async def files(request: Request):
        calls.append(("list", request.query_params.multi_items(), request.headers.get("authorization")))
        return {"items": [], "total": 0, "total_bytes": 0, "limit": 5, "offset": 0, "next_offset": None,
                "sort": "size", "order": "desc", "filters": {"kind": ["card_image", "org_logo"]}}

    @app.get("/api/v1/admin/files/summary")
    async def summary(request: Request):
        calls.append(("summary", request.query_params.multi_items(), request.headers.get("authorization")))
        return {"kinds": {}, "tree": []}

    monkeypatch.setattr(T, "REGISTRY_SELF_URL", "http://registry.test")
    monkeypatch.setattr(T, "mcp_http_client", lambda **k: httpx.AsyncClient(transport=httpx.ASGITransport(app=app), **k))
    return calls


@pytest.mark.parametrize("tool", sorted(TOOLS))
def test_each_tool_is_wired_where_an_admin_tool_lives(tool):
    name = f"theprotocol_{tool}"
    assert ADMIN_TOOL_DISPATCH[name] is TOOLS[tool]
    assert sum(1 for s in ADMIN_TOOL_SCHEMAS if s["name"] == name) == 1
    assert get_category(name, is_admin=True) == "fleet-ops"
    assert derive_annotations(name).get("readOnlyHint") is True
    assert MCP_CONTRACTS[name].tier == "admin" and MCP_CONTRACTS[name].excerpt_shape_only is True


def test_the_list_sends_each_filter_as_the_route_names_it(seen):
    out = _run(T.list_registry_files(ADMIN, kind=["chat", "bundle"], state=["relayed"], uploader="dev:7", place="org:o-1",
                                     type="image/", size_min=0, size_max=900, since="2026-12-01", until="2026-12-14",
                                     q="report", sort="size", order="asc", limit=20, offset=40))
    assert out["filters"] == {"kind": ["card_image", "org_logo"]}
    (what, params, auth), = seen
    assert what == "list" and auth == "Bearer admin-jwt"
    assert params == [("kind", "chat"), ("kind", "bundle"), ("state", "relayed"), ("uploader", "dev:7"), ("place", "org:o-1"),
                      ("type", "image/"), ("size_min", "0"), ("size_max", "900"), ("since", "2026-12-01"),
                      ("until", "2026-12-14"), ("q", "report"), ("sort", "size"), ("order", "asc"), ("limit", "20"),
                      ("offset", "40")]


def test_the_list_leaves_an_unknown_kind_or_state_to_the_route(seen):
    """The route refuses it in the same words and writes its audit row (test_admin_files_v0686_db): no refusal here that the
    route would not record."""
    _run(T.list_registry_files(ADMIN, kind=["avatar"], state="lost"))
    (what, params, _auth), = seen
    assert what == "list" and params[:2] == [("kind", "avatar"), ("state", "lost")]


def test_the_summary_and_the_refusals(seen, monkeypatch):
    assert _run(T.get_registry_files_summary(ADMIN)) == {"kinds": {}, "tree": []}
    assert seen == [("summary", [("tree", "false")], "Bearer admin-jwt")]      # the tree only when asked: it can be large
    _run(T.get_registry_files_summary(ADMIN, include_tree=True))
    _run(T.get_registry_files_summary(ADMIN, include_tree="true"))
    assert [c[1] for c in seen[1:]] == [[("tree", "true")], [("tree", "true")]]
    schema = next(s for s in ADMIN_TOOL_SCHEMAS if s["name"] == "theprotocol_getRegistryFilesSummary")["inputSchema"]
    assert schema["properties"]["include_tree"] == {"type": "boolean", "default": False,
                                                    "description": schema["properties"]["include_tree"]["description"]}
    for tool in TOOLS.values():
        with pytest.raises(MCPAuthError):
            _run(tool(MEMBER))
    assert len(seen) == 3

    app = FastAPI()

    @app.get("/api/v1/admin/files/summary")
    async def refused():
        from fastapi import HTTPException
        raise HTTPException(status_code=403, detail="Admin flag 'admin_platform' required")
    monkeypatch.setattr(T, "mcp_http_client", lambda **k: httpx.AsyncClient(transport=httpx.ASGITransport(app=app), **k))
    err = _run(T.get_registry_files_summary(ADMIN))["error"]
    assert err.startswith("HTTP 403") and "admin_platform" in err


def _judge(tool, raw):
    envelope = {"jsonrpc": "2.0", "id": 1, "result": _admin_result_payload(raw)}
    ok = F._wrapped_http_status(envelope) is None
    code = "200" if ok else str(F._wrapped_http_status(envelope))
    return F._evaluate_contract({"name": f"theprotocol_{tool}"}, get_contract(f"theprotocol_{tool}"), ok, code, envelope,
                                _BAG, has_explicit_contract=True)


def test_the_list_contract():
    item = {"uid": "card_image:icon", "kind": "card_image"}
    good = {"items": [item, {**item, "uid": "org_logo:o", "kind": "org_logo"}], "total": 2, "total_bytes": 9, "next_offset": None,
            "filters": {"kind": ["card_image", "org_logo"]}}
    assert _judge("listRegistryFiles", good) == (True, None)
    assert _judge("listRegistryFiles", {**good, "filters": {}})[0] is False                    # the route ignored the filter
    assert _judge("listRegistryFiles", {**good, "items": [{**item, "kind": "chat"}]})[0] is False
    del good["total"]
    assert _judge("listRegistryFiles", good)[0] is False


def test_the_summary_contract():
    keys = MCP_CONTRACTS["theprotocol_getRegistryFilesSummary"].expect_keys
    good = {k: {} for k in keys}
    good.update(per_day=[{"day": str(d)} for d in range(30)],
                kinds={k: {} for k in ("chat", "org_logo", "room_logo", "bundle", "card_image")}, tree_included=False)
    assert _judge("getRegistryFilesSummary", good) == (True, None)
    assert _judge("getRegistryFilesSummary", {**good, "per_day": good["per_day"][:29]})[0] is False
    assert _judge("getRegistryFilesSummary", {**good, "tree_included": True, "tree": []})[0] is False   # the tree, unasked
    assert _judge("getRegistryFilesSummary", {**good, "tree": []})[0] is False
    del good["stores"]
    assert _judge("getRegistryFilesSummary", good)[0] is False


def _returned_keys(function):
    """The keys of the dict a service function returns: a returned literal, or the literal it assigns to `out` first."""
    tree = ast.parse((SRC / "services" / "admin_files.py").read_text(encoding="utf-8"))
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == function)
    dicts = [n.value for n in ast.walk(fn) if isinstance(n, ast.Return) and isinstance(n.value, ast.Dict)]
    dicts += [n.value for n in ast.walk(fn) if isinstance(n, ast.Assign) and isinstance(n.value, ast.Dict)
              and any(isinstance(t, ast.Name) and t.id == "out" for t in n.targets)]
    assert dicts, function
    return {k.value for k in dicts[-1].keys if isinstance(k, ast.Constant)}


@pytest.mark.parametrize("tool,function", [("listRegistryFiles", "list_files"), ("getRegistryFilesSummary", "summary")])
def test_a_contracts_keys_are_the_ones_the_service_returns(tool, function):
    assert set(MCP_CONTRACTS[f"theprotocol_{tool}"].expect_keys) <= _returned_keys(function)


def test_the_tools_know_the_kinds_and_states_the_service_knows():
    from agentvault_registry.services import admin_files
    assert T.KINDS == admin_files.KINDS and T.STATES == admin_files.STATES
    schema = next(s for s in ADMIN_TOOL_SCHEMAS if s["name"] == "theprotocol_listRegistryFiles")["inputSchema"]["properties"]
    assert schema["kind"]["items"]["enum"] == list(admin_files.KINDS)
    assert schema["state"]["items"]["enum"] == list(admin_files.STATES)
    assert schema["sort"]["enum"] == list(admin_files.SORTS) and schema["limit"]["maximum"] == admin_files.MAX_LIMIT
