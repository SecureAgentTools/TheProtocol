"""90-HS: the admin MCP tool that lists the sends without a known end: wired once, on the admin server only, reading only,
sending its route with the caller's token and refusing a caller who is no administrator. The act that ends one send has
no tool."""
from __future__ import annotations

import asyncio

import httpx
import pytest

from agentvault_registry.mcp import tools_admin as T
from agentvault_registry.mcp.auth_bridge import MCPAuthContext, MCPAuthError

NAME = "theprotocol_adminListOpenTransfers"
ADM = MCPAuthContext(auth_type="developer", developer_id=1, is_admin=True, raw_token="admin-jwt")
DEV = MCPAuthContext(auth_type="developer", developer_id=7, raw_token="dev-jwt")
ROWS = {"count": 1, "rows": [{"transfer_id": "xreg-1", "payer_did": "did:theprotocol:a", "receiver_did": "did:theprotocol:b",
                              "amount": "10", "said": "not answering"}]}


def _record(monkeypatch, status=200, body=None):
    calls = []

    class _Client:
        def __init__(self, **_kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, params=None, headers=None):
            calls.append((url, params, headers.get("Authorization")))
            return httpx.Response(status, json=ROWS if body is None else body, request=httpx.Request("GET", url))

    monkeypatch.setattr(T.httpx, "AsyncClient", _Client)
    return calls


def test_the_list_is_wired_once_on_the_admin_server_only_and_reads_only():
    from agentvault_registry.mcp import server, server_admin, tool_categories as tc
    by = {t["name"]: t for t in server_admin.ADMIN_TOOL_SCHEMAS}
    assert [t["name"] for t in server_admin.ADMIN_TOOL_SCHEMAS].count(NAME) == 1
    assert server_admin.ADMIN_TOOL_DISPATCH[NAME] is T.admin_list_open_transfers
    assert NAME not in server.TOOL_DISPATCH and NAME not in [t["name"] for t in server.ALL_TOOL_SCHEMAS]
    assert by[NAME]["inputSchema"] == {"type": "object", "properties": {}}
    assert by[NAME]["annotations"]["readOnlyHint"] is True
    assert by[NAME]["annotations"].get("destructiveHint", False) is False
    assert tc.get_category(NAME, is_admin=True) == "treasury-economy"


def test_the_act_that_ends_a_send_has_no_tool():
    from agentvault_registry.mcp import server, server_admin
    names = [t["name"] for t in server_admin.ADMIN_TOOL_SCHEMAS] + [t["name"] for t in server.ALL_TOOL_SCHEMAS]
    assert [n for n in names if "opentransfer" in n.lower()] == [NAME]


def test_it_asks_the_route_with_the_admins_token_and_gives_its_answer(monkeypatch):
    calls = _record(monkeypatch)
    assert asyncio.run(T.admin_list_open_transfers(ADM)) == ROWS
    assert len(calls) == 1
    url, params, token = calls[0]
    assert url.endswith("/api/v1/teg/open-transfers") and params is None and token == "Bearer admin-jwt"


def test_a_caller_who_is_no_administrator_is_refused_before_any_call(monkeypatch):
    calls = _record(monkeypatch)
    with pytest.raises(MCPAuthError):
        asyncio.run(T.admin_list_open_transfers(DEV))
    assert calls == []


def test_an_administrator_without_the_treasury_flag_reads_the_routes_refusal(monkeypatch):
    _record(monkeypatch, status=403, body={"detail": "This action needs the treasury admin flag."})
    out = asyncio.run(T.admin_list_open_transfers(ADM))
    assert out["status_code"] == 403 and "treasury admin flag" in out["detail"] and "rows" not in out
