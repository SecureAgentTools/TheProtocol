"""V0690 90-MZ point 2: every tool of the administrators' server refuses a caller who is no administrator, before the tool runs.

Offline, through the server's own entry (mcp/server_admin.handle_admin_rpc; the streamable, SSE and legacy transports all hand
their body to it). Every tool's function is replaced by a sentinel that records being called. Three callers who are no
administrator (no token, a person without the flag, an agent) call each tool with no arguments (an empty set passes the type
check, so the answer is the gate's): each is refused with -32001, the sentinel never runs, and the refusal writes its row in the
tools' record under the account refused (83-MA). An administrator reaches every sentinel: the probe sees a call that gets through.
The task path refuses as the plain one and makes no task. adminRequest is the one tool the server lets through to the tool: it
refuses a caller without a token of its own, and with one it carries that token, so the route decides with the caller's own
right. The server's only open tool is its sign-in step (api_tests/contracts/who_may_rows.NOT_JUDGED).
Live, only one tool per group runs (90-MZ), so that no alert rings over hundreds of refusals.
RED on the code before: no test called every tool of the administrators' server as somebody who is no administrator.
"""
from __future__ import annotations

import json
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional

import pytest
from starlette.requests import Request

from agentvault_registry.api_tests.contracts import who_may_rows as WM
from agentvault_registry.mcp import server_admin as SA
from agentvault_registry.mcp import tools_admin, tools_gateway
from agentvault_registry.mcp.auth_bridge import MCPAuthContext
from agentvault_registry.mcp.tool_metadata import task_tools

PERSON = MCPAuthContext(auth_type="developer", developer_id=7, is_admin=False, raw_token="jwt-person-not-admin")
AGENT = MCPAuthContext(auth_type="agent", agent_did="did:theprotocol:sbx:agent-of-the-person", agent_id=3,
                       raw_token="jwt-agent-of-the-person")
ADMIN = MCPAuthContext(auth_type="developer", developer_id=1, is_admin=True, raw_token="jwt-admin")
BY_TOKEN = {c.raw_token: c for c in (PERSON, AGENT, ADMIN)}
CALLERS = {"no token": None, "a person without the flag": PERSON, "an agent": AGENT}
GATED = sorted(set(SA.ADMIN_TOOL_DISPATCH) - set(SA.ADMIN_NO_AUTH_TOOLS) - {"theprotocol_adminRequest", tools_gateway.INVOKE_TOOL})
# the sign-in step, and the gateway's three reads of the catalog (what tools/list already shows without a token)
OPEN = {"theprotocol_adminGetDeveloperToken", tools_gateway.SEARCH_TOOL, tools_gateway.DESCRIBE_TOOL,
        tools_gateway.LIST_TOOLSETS_TOOL}


def _request(body: Dict[str, Any], token: Optional[str]) -> Request:
    raw = json.dumps(body).encode()
    headers = [(b"content-type", b"application/json")]
    if token:
        headers.append((b"authorization", f"Bearer {token}".encode()))
    scope = {"type": "http", "method": "POST", "path": "/mcp-admin/rpc", "raw_path": b"/mcp-admin/rpc", "headers": headers,
             "client": ("127.0.0.1", 40000), "query_string": b"", "server": ("registry", 8000), "scheme": "http"}

    async def receive():
        return {"type": "http.request", "body": raw, "more_body": False}
    return Request(scope, receive)


class Server:
    """The administrators' server with every tool a sentinel, the sign-in read from BY_TOKEN, the record kept in a list."""

    def __init__(self, monkeypatch):
        self.ran: List[str] = []
        self.audits: List[Dict[str, Any]] = []
        self.tasks: List[str] = []
        for name in list(SA.ADMIN_TOOL_DISPATCH):
            async def sentinel(*_a, __name=name, **_kw):
                self.ran.append(__name)
                return {"ok": True, "tool": __name}
            monkeypatch.setitem(SA.ADMIN_TOOL_DISPATCH, name, sentinel)

        async def authenticate(token, _db):
            return BY_TOKEN.get(token, MCPAuthContext())

        @asynccontextmanager
        async def no_db():
            yield None

        async def record(**kw):
            self.audits.append(kw)

        async def create_task(_ctx, _ttl, tool):
            self.tasks.append(tool)
            return {"taskId": "t-1", "status": "working"}

        monkeypatch.setattr(SA, "authenticate_mcp_token", authenticate)
        monkeypatch.setattr(SA, "get_db_context", no_db)
        monkeypatch.setattr(SA, "emit_mcp_audit", record)
        monkeypatch.setattr(SA.mcp_tasks, "create_task", create_task)
        monkeypatch.setattr(SA.mcp_tasks, "spawn", lambda *_a, **_k: None)

    async def call(self, tool: str, who: Optional[MCPAuthContext], arguments=None, task=None) -> Dict[str, Any]:
        params: Dict[str, Any] = {"name": tool, "arguments": arguments or {}}
        if task is not None:
            params["task"] = task
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
        answer = await SA.handle_admin_rpc(_request(body, who.raw_token if who else None))
        return json.loads(answer.body)


@pytest.fixture()
def server(monkeypatch):
    return Server(monkeypatch)


def test_the_open_tools_are_the_sign_in_step_and_the_catalogs_reads():
    assert set(SA.ADMIN_NO_AUTH_TOOLS) == OPEN
    assert "adminGetDeveloperToken" in WM.NOT_JUDGED
    assert len(GATED) > 250, f"{len(GATED)} tools: the dispatch table was not read"


async def test_an_administrator_reaches_every_tool(server):
    missed = []
    for tool in GATED:
        before = len(server.ran)
        got = await server.call(tool, ADMIN)
        if "error" in got or server.ran[before:] != [tool]:
            missed.append(f"{tool}: {got.get('error')}")
    assert not missed, f"{len(missed)} tool(s) an administrator could not reach, so their refusal below proves nothing: {missed[:8]}"


@pytest.mark.parametrize("caller", list(CALLERS))
async def test_every_tool_refuses_who_is_no_administrator_before_it_runs(server, caller):
    who = CALLERS[caller]
    wrong = []
    for tool in GATED:
        got = await server.call(tool, who)
        rows = [a for a in server.audits if a.get("tool_name") == tool]
        server.audits.clear()
        if (got.get("error") or {}).get("code") != -32001:
            wrong.append(f"{tool}: answered {json.dumps(got)[:120]}")
        elif not rows or rows[-1].get("outcome") != "failure":
            wrong.append(f"{tool}: refused without a failure row in the tools' record")
        elif who is not None and rows[-1].get("auth_ctx") is not who:
            wrong.append(f"{tool}: the row does not name the account refused")
    assert server.ran == [], f"{caller}: the tool ran for {len(set(server.ran))} tool(s): {sorted(set(server.ran))[:8]}"
    assert not wrong, f"{caller}: {len(wrong)} tool(s) not refused as they must be: {wrong[:8]}"


@pytest.mark.parametrize("caller", list(CALLERS))
async def test_invoke_tool_keeps_the_inner_tools_refusal(server, caller):
    """invokeTool unwraps before the gate: the tool it names is refused as if it were called by its own name."""
    wrong = [t for t in GATED
             if ((await server.call(tools_gateway.INVOKE_TOOL, CALLERS[caller], {"name": t, "arguments": {}})).get("error")
                 or {}).get("code") != -32001]
    assert server.ran == [] and not wrong, f"{caller}: ran {sorted(set(server.ran))[:6]}, not refused {wrong[:6]}"
    got = await server.call(tools_gateway.INVOKE_TOOL, ADMIN, {"name": GATED[0], "arguments": {}})
    assert "error" not in got and server.ran == [GATED[0]], f"an administrator's invokeTool did not reach {GATED[0]}: {got}"


@pytest.mark.parametrize("caller", list(CALLERS))
async def test_the_task_path_refuses_as_the_plain_one_and_makes_no_task(server, caller):
    tasked = sorted(t for t in GATED if SA.bare_name(t) in task_tools(is_admin=True))
    assert tasked, "no tool of the administrators' server takes a task: the probe reads nothing"
    for tool in tasked:
        got = await server.call(tool, CALLERS[caller], task={"ttl": 60000})
        assert (got.get("error") or {}).get("code") == -32001, f"{caller}, {tool} as a task: {json.dumps(got)[:160]}"
    assert server.tasks == [] and server.ran == [], f"{caller}: tasks {server.tasks[:4]}, tools ran {server.ran[:4]}"


class _Client:
    sent: List[Dict[str, Any]] = []

    def __init__(self, *_a, **_k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_a):
        return False

    async def request(self, method, url, **kw):
        return await self.get(url, **kw)

    async def get(self, url, **kw):
        _Client.sent.append({"url": url, "authorization": (kw.get("headers") or {}).get("Authorization")})

        class _R:
            status_code, headers, text = 403, {"content-type": "application/json"}, '{"detail": "not yours"}'

            def json(self):
                return {"detail": "not yours"}
        return _R()

    post = put = patch = delete = get


@pytest.mark.parametrize("caller", list(CALLERS))
async def test_admin_request_refuses_a_caller_without_a_token_of_its_own(server, monkeypatch, caller):
    monkeypatch.setitem(SA.ADMIN_TOOL_DISPATCH, "theprotocol_adminRequest", tools_admin.admin_request)
    _Client.sent = []
    monkeypatch.setattr(tools_admin.httpx, "AsyncClient", _Client)
    got = await server.call("theprotocol_adminRequest", CALLERS[caller], {"method": "GET", "endpoint": "/api/v1/admin/stats"})
    assert (got.get("error") or {}).get("code") == -32001, json.dumps(got)[:200]
    assert _Client.sent == [], "the call left for the registry"


async def test_admin_request_carries_the_callers_own_token_so_the_route_decides(server, monkeypatch):
    monkeypatch.setitem(SA.ADMIN_TOOL_DISPATCH, "theprotocol_adminRequest", tools_admin.admin_request)
    _Client.sent = []
    monkeypatch.setattr(tools_admin.httpx, "AsyncClient", _Client)
    await server.call("theprotocol_adminRequest", PERSON,
                      {"method": "GET", "endpoint": "/api/v1/admin/stats", "developer_jwt": "jwt-of-the-person-inline"})
    assert [s["authorization"] for s in _Client.sent] == ["Bearer jwt-of-the-person-inline"], _Client.sent
