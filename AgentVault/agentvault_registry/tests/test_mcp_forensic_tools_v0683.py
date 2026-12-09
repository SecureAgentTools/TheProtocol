"""V0683 83-TR: the outflow walk's and the made-whole verdict's admin tools: wired once on the admin server only, sending
their routes with the caller's token, refusing a non-admin and a wrong kind before any call."""
from __future__ import annotations

import asyncio

import httpx
import pytest

from agentvault_registry.mcp import tools_forensics as T
from agentvault_registry.mcp.auth_bridge import MCPAuthContext, MCPAuthError

ADMIN = {"theprotocol_adminForensicOutflow", "theprotocol_adminForensicMadeWhole"}
ADM = MCPAuthContext(auth_type="developer", developer_id=1, is_admin=True, raw_token="admin-jwt")
DEV = MCPAuthContext(auth_type="developer", developer_id=7, raw_token="dev-jwt")


class _Client:
    def __init__(self, calls, status, body):
        self.calls, self.status, self.body = calls, status, body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, json=None, headers=None):
        self.calls.append((url, json, headers.get("Authorization")))
        return httpx.Response(self.status, json=self.body, request=httpx.Request("POST", url))


def _record(monkeypatch, status=200, body=None):
    calls = []
    monkeypatch.setattr(T, "mcp_http_client", lambda timeout=None: _Client(calls, status, body or {"nodes": []}))
    return calls


def test_each_tool_is_wired_once_on_the_admin_server_only():
    from agentvault_registry.mcp import server, server_admin, tool_categories as tc
    admin_names = [t["name"] for t in server_admin.ADMIN_TOOL_SCHEMAS]
    names = [t["name"] for t in server.ALL_TOOL_SCHEMAS]
    by = {t["name"]: t for t in server_admin.ADMIN_TOOL_SCHEMAS}
    for n in ADMIN:
        assert admin_names.count(n) == 1 and n in server_admin.ADMIN_TOOL_DISPATCH, n
        assert n not in server.TOOL_DISPATCH and n not in names
        assert tc.get_category(n, is_admin=True) == "enforcement-security"
        assert by[n]["annotations"]["readOnlyHint"] is True and by[n]["annotations"].get("destructiveHint", False) is False
        assert "reason" in by[n]["inputSchema"]["required"]


def test_each_tool_sends_its_route_with_the_admins_token(monkeypatch):
    calls = _record(monkeypatch)
    asyncio.run(T.admin_forensic_outflow(ADM, reason="a refund case", anchor="tx-1", hops=3))
    asyncio.run(T.admin_forensic_made_whole(ADM, reason="a refund case", anchor="rid", kind="route_id",
                                            peer_sides=[{"frame": "beta.test"}]))
    (u1, b1, t1), (u2, b2, t2) = calls
    assert u1.endswith("/api/v1/admin/forensics/outflow") and b1 == {"reason": "a refund case", "kind": "transaction_id",
                                                                     "anchor": "tx-1", "hops": 3}
    assert u2.endswith("/api/v1/admin/forensics/made-whole") and b2["peer_sides"] == [{"frame": "beta.test"}]
    assert t1 == t2 == "Bearer admin-jwt"


def test_a_refusal_reaches_the_caller_as_a_sentence(monkeypatch):
    _record(monkeypatch, status=503, body={"detail": "the query could not be recorded, so it was not run"})
    out = asyncio.run(T.admin_forensic_outflow(ADM, reason="a refund case", anchor="tx-1"))
    assert out["error"].startswith("HTTP 503") and "could not be recorded" in out["error"]


def test_a_non_admin_and_a_wrong_kind_are_refused_before_any_call(monkeypatch):
    calls = _record(monkeypatch)
    with pytest.raises(MCPAuthError):
        asyncio.run(T.admin_forensic_outflow(DEV, reason="a refund case", anchor="tx-1"))
    assert "kind must be one of" in asyncio.run(T.admin_forensic_made_whole(ADM, reason="a refund case", anchor="x",
                                                                            kind="wallet"))["error"]
    assert "name an anchor" in asyncio.run(T.admin_forensic_outflow(ADM, reason="a refund case"))["error"]
    assert calls == []
