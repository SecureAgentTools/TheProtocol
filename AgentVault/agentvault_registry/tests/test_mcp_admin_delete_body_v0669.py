"""V0669 C6 (gwo_9e712b4f): the admin bridge's adminRequest sends a DELETE's body.

It called client.delete(url, params=..., headers=...), which has no body, so a DELETE whose route reads one answered 422
through the bridge while the same call over REST worked: DELETE /api/v1/admin/developers/{id} takes confirm_email in its
body (session-lead, room seq 6182: the walk account could not be soft-deleted through the bridge). RED before: the body
never reached the request.
"""
from __future__ import annotations

import asyncio

from agentvault_registry.mcp import tools_admin as ta
from agentvault_registry.mcp.auth_bridge import MCPAuthContext


class _Resp:
    status_code = 200
    text = "{}"

    def json(self):
        return {"ok": True}


class _Client:
    sent = []

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def request(self, method, url, **kw):
        _Client.sent.append((method, url, kw.get("json"), kw.get("params")))
        return _Resp()

    async def get(self, url, **kw):
        return await self.request("GET", url, **kw)

    async def delete(self, url, **kw):
        return await self.request("DELETE", url, **kw)

    async def post(self, url, **kw):
        return await self.request("POST", url, **kw)

    async def put(self, url, **kw):
        return await self.request("PUT", url, **kw)

    async def patch(self, url, **kw):
        return await self.request("PATCH", url, **kw)


ADMIN = MCPAuthContext(auth_type="developer", developer_id=1, is_admin=True, raw_token="admin-token")


def _send(monkeypatch, method, body=None, params=None):
    monkeypatch.setattr(ta.httpx, "AsyncClient", _Client)
    _Client.sent.clear()
    out = asyncio.run(ta.admin_request(ADMIN, method, "/api/v1/admin/developers/21", body=body, params=params))
    assert out.get("ok") is True, out
    return _Client.sent


def test_a_delete_carries_its_body(monkeypatch):
    sent = _send(monkeypatch, "DELETE", body={"confirm_email": "walk@example.org"})
    assert sent == [("DELETE", f"{ta.REGISTRY_SELF_URL}/api/v1/admin/developers/21", {"confirm_email": "walk@example.org"}, None)]


def test_control_a_delete_without_a_body_sends_none_and_a_post_is_unchanged(monkeypatch):
    assert _send(monkeypatch, "DELETE", params={"reason": "x"})[0][2:] == (None, {"reason": "x"})
    assert _send(monkeypatch, "POST", body={"a": 1})[0][0::2] == ("POST", {"a": 1})


def test_the_tools_schema_says_a_delete_takes_a_body_too():
    schema = next(s for s in ta.ADMIN_TOOL_SCHEMAS if s["name"] == "theprotocol_adminRequest")
    assert "DELETE" in schema["inputSchema"]["properties"]["body"]["description"]
