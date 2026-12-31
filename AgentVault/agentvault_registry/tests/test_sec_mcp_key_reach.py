"""D6-514 (2026-10-16): a key scoped to MCP reaches the REST API only through MCP (and a paired phone's push route).

A paired phone's key carries the scope 'mcp:tools' (§POCKETPAIR), as an MCP OAuth client's does: the scope that names the
public MCP tools. It narrowed only the admin gates and key minting; presented to any other REST route directly it carried
the account's whole developer authority (list and revoke keys, reset an agent's credentials, every developer route).
Now a key holding an MCP scope ('mcp:tools' or 'mcp:admin', and not '*') reaches a REST route when the registry's own
MCP server relays the call (the X-MCP-Relay proof, an HMAC of the key under API_KEY_SECRET that the tools' httpx
client adds: mcp/auth_bridge.mcp_http_client), or when its scope names the route for direct use (POST
/api/v1/devices/register, the paired phone's push registration). Everything else answers 403. Keys without an MCP
scope keep their reach. Each case marked BASE fails on 7140a4a6.

Corrected for SEC-10 (2026-10-17): the push registration's direct allowance belongs to the phone's own scope
'pocket:device' (a phone is paired with ['mcp:tools', 'pocket:device']), no longer to 'mcp:tools', which every MCP
OAuth connector's key holds too (tests/test_sec10_phone_key_scope.py).

Through FastAPI on real routes (GET /api/v1/auth/api-keys, POST /api/v1/devices/register, POST
/api/v1/onboard/agents/{did}/reset-credentials over X-Api-Key, and POST /mcp/rpc relaying to GET /api/v1/auth/api-keys
in-process); only the database (the key and developer lookups, the key list) is replaced.
"""
from __future__ import annotations

import ast
import contextlib
import pathlib
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agentvault_registry import security
from agentvault_registry.crud import developer as developer_crud
from agentvault_registry.database import get_db
from agentvault_registry.errors import register_error_handlers

KEY = "avreg_" + "m" * 43
OTHER_KEY = "avreg_" + "n" * 43
SRC = pathlib.Path(security.__file__).resolve().parent


def _dev():
    return SimpleNamespace(id=7, email="d@example.test", name="D", is_admin=False, admin_support=False,
                           admin_treasury=False, admin_enforcement=False, admin_federation=False, admin_platform=False,
                           must_change_password=False, is_suspended=False, deleted_at=None, deletion_status=None,
                           two_fa_enabled=False, is_verified=True, token_version=0, hashed_password="x")


class _Session:
    async def execute(self, *a, **k):    # the key list: none
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))

    async def commit(self):
        pass

    async def rollback(self):
        pass


@pytest.fixture()
def rig(monkeypatch):
    state = SimpleNamespace(scopes=["mcp:tools"])

    async def _by_key(*a, **k):
        return _dev()

    async def _row(*a, **k):
        return SimpleNamespace(id=42, scopes=state.scopes)
    monkeypatch.setattr(developer_crud, "get_developer_by_plain_api_key", _by_key)
    monkeypatch.setattr(developer_crud, "get_developer_by_id_strict", _by_key)
    monkeypatch.setattr(developer_crud, "get_api_key_row_by_plain_key", _row)

    from agentvault_registry.mcp import server as S
    from agentvault_registry.routers import auth_secure, device_push, onboarding
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(auth_secure.router, prefix="/api/v1")
    app.include_router(device_push.router)
    app.include_router(onboarding.router, prefix="/api/v1")
    app.include_router(S.router, prefix="/mcp")
    app.dependency_overrides[get_db] = lambda: _Session()
    state.app, state.client = app, TestClient(app, raise_server_exceptions=False)
    return state


def _keys(rig, key=KEY, **headers):
    return rig.client.get("/api/v1/auth/api-keys", headers={"Authorization": f"Bearer {key}", **headers})


@pytest.mark.parametrize("scopes,want,says", [
    (["*"], 200, None),                                     # control: a full key
    (["read:public"], 403, "does not know (read:public)"),  # 90-SM3, turned round: it reached everything its person reaches
    (["keys:manage"], 200, None),                           # 90-SM3: one of the three routes its scope names
    (["mcp:tools", "keys:manage"], 200, None),
    (["mcp:tools"], 403, "scoped to MCP"),                  # BASE: 200 (a paired phone's key listed the account's keys)
    (["mcp:admin", "mcp:tools"], 403, "scoped to MCP"),     # BASE: 200 (an MCP OAuth admin key, presented directly)
    (["mcp:tools", "read:public"], 403, "does not know (read:public)"),   # BASE: 200
    (["pocket:device"], 403, "paired phone's"),
    (["keys:manage", "made:up", "read:public"], 403, "does not know (made:up, read:public)"),
])
def test_a_direct_call_reaches_what_the_scope_allows(rig, scopes, want, says):
    rig.scopes = scopes
    r = _keys(rig)
    assert r.status_code == want, (scopes, r.status_code, r.text)
    if says:
        assert says in r.text, r.text


# ── 90-SM3 (DESIGN_90SM.md C19): the scopes of a key are a list ──────────────────────────────────────────────────────
def _routes_of(router, prefix="/api/v1"):
    from fastapi.routing import APIRoute
    for route in router.routes:
        if isinstance(route, APIRoute):
            for method in sorted(route.methods):
                yield method, prefix + route.path


def test_a_keys_manage_key_reaches_its_three_routes_and_no_other_route_of_the_router():
    from agentvault_registry.routers import auth_secure
    three = {("POST", "/api/v1/auth/api-keys"), ("GET", "/api/v1/auth/api-keys"), ("DELETE", "/api/v1/auth/api-keys/{key_id}")}
    seen = set()
    for method, template in _routes_of(auth_secure.router):
        path = "/".join("17" if p.startswith("{") else p for p in template.split("/"))
        why = security.mcp_key_route_refusal(["keys:manage"], KEY, method, path, None)
        if (method, template) in three:
            assert why is None, (method, template, why)
            seen.add((method, template))
        else:
            assert why and "keys:manage" in why, (method, template, why)
    assert seen == three, seen
    assert len(list(_routes_of(auth_secure.router))) >= 16          # the router's routes, counted: the walk is not empty
    # a part of the path is one part: neither none nor two
    for path in ("/api/v1/auth/api-keys/17/x", "/api/v1/auth/api-keys/", "/api/v1/auth/api-keys/17/"):
        method_ok = path.rstrip("/") == "/api/v1/auth/api-keys/17"
        assert (security.mcp_key_route_refusal(["keys:manage"], KEY, "DELETE", path, None) is None) == method_ok, path
    assert security.mcp_key_route_refusal(["keys:manage"], KEY, "PUT", "/api/v1/auth/api-keys/17", None)
    # a part written {name} is one part that says something, also between two others
    assert security._names_route(("GET", "/a/{id}/b"), "GET", "/a/7/b")
    assert not security._names_route(("GET", "/a/{id}/b"), "GET", "/a//b")
    assert not security._names_route(("GET", "/a/{id}/b"), "GET", "/a/7/8/b")


def test_a_keys_manage_key_revokes_a_key_and_is_refused_on_another_route(rig):
    rig.scopes = ["keys:manage"]
    gone = rig.client.delete("/api/v1/auth/api-keys/17", headers={"Authorization": f"Bearer {KEY}"})
    assert gone.status_code != 403, gone.text                                  # past the credential (the key is not found)
    r = rig.client.post("/api/v1/onboard/agents/did:theprotocol:test:x/reset-credentials", json={},
                        headers={"X-Api-Key": KEY})
    assert r.status_code == 403 and "keys:manage" in r.text, r.text            # turned round: it reached this before


def test_a_key_is_made_with_the_scopes_on_the_list_only(rig, monkeypatch):
    from agentvault_registry.routers import auth_secure
    from fastapi import HTTPException

    async def _reached(*a, **k):
        raise HTTPException(status_code=418, detail="reached the mint")
    monkeypatch.setattr(auth_secure.developer_crud, "create_api_key", _reached)
    rig.scopes = ["*"]

    def make(scopes):
        return rig.client.post("/api/v1/auth/api-keys", json={"key_name": "x", "scopes": scopes},
                               headers={"Authorization": f"Bearer {KEY}"})
    for scopes in (["*"], ["mcp:tools"], ["mcp:tools", "pocket:device"], ["keys:manage"], ["mcp:admin", "mcp:tools"]):
        assert make(scopes).status_code == 418, scopes
    # an empty list makes a key that opens nothing: refused; a bare string (the key name) and a left-out field keep full authority
    r = make([])
    assert r.status_code == 422 and r.json()["detail"] == security.KEY_NEEDS_A_SCOPE, (r.status_code, r.text)
    assert security.KEY_NEEDS_A_SCOPE == "A key needs at least one scope. Leave the field out for full authority."
    for body in ("x", {"key_name": "x"}):
        r = rig.client.post("/api/v1/auth/api-keys", json=body, headers={"Authorization": f"Bearer {KEY}"})
        assert r.status_code == 418, (body, r.status_code, r.text)
    assert security.key_scopes_refusal(None) is None
    for scopes, named in ((["read:public"], "read:public"), (["mcp:tools", "MCP:TOOLS"], "MCP:TOOLS"), ([" mcp:tools"], " mcp:tools")):
        r = make(scopes)
        assert r.status_code == 422, (scopes, r.status_code, r.text)
        assert f"does not know the scope {named}" in r.text and "*, mcp:tools, mcp:admin, pocket:device, keys:manage" in r.text
    assert security.key_scopes_refusal(["read:public"]) == (
        "This registry does not know the scope read:public. The scopes of a key are a list: "
        "*, mcp:tools, mcp:admin, pocket:device, keys:manage.")
    assert security.KEY_SCOPES == ("*", "mcp:tools", "mcp:admin", "pocket:device", "keys:manage")


def test_a_key_with_a_scope_off_the_list_is_no_mcp_credential(rig, monkeypatch):
    assert not security.key_reaches_mcp(["mcp:tools", "read:public"]) and security.key_reaches_mcp(["mcp:tools", "keys:manage"])
    _routed_through(monkeypatch, rig.app)
    rig.scopes = ["mcp:tools", "read:public"]
    body = _mcp_keys(rig, monkeypatch)
    result = body.get("result") or {}
    assert body.get("error") or result.get("isError"), body
    assert (result.get("structuredContent") or {}).get("api_keys") is None, body


async def test_the_route_is_the_path_the_router_matched_not_the_url(monkeypatch):
    """A key's route is read from scope["path"] (as middleware/request_facts.py reads it), never from the URL."""
    from fastapi import HTTPException

    async def _scopes(db, plain_key):
        return ["keys:manage"], 42
    monkeypatch.setattr(security, "presented_key_scopes", _scopes)

    def request(scope_path, url_path):
        return SimpleNamespace(method="GET", scope={"path": scope_path}, url=SimpleNamespace(path=url_path), headers={})
    await security._publish_presented_key(None, KEY, request("/api/v1/auth/api-keys", "/api/v1/agents"))
    with pytest.raises(HTTPException) as e:
        await security._publish_presented_key(None, KEY, request("/api/v1/agents", "/api/v1/auth/api-keys"))
    assert e.value.status_code == 403


def test_the_relay_proof_is_the_mcp_servers_and_names_one_key(rig):
    assert _keys(rig, **{security.MCP_RELAY_HEADER: security.mcp_relay_proof(KEY)}).status_code == 200    # control
    assert _keys(rig, **{security.MCP_RELAY_HEADER: security.mcp_relay_proof(OTHER_KEY)}).status_code == 403
    assert _keys(rig, **{security.MCP_RELAY_HEADER: "0" * 64}).status_code == 403


def test_a_paired_phone_still_registers_its_push_device(rig):
    # 422 from the route's own rail check = past the credential (the handler ran); 403 = refused at the credential
    rig.scopes = ["mcp:tools", "pocket:device"]   # SEC-10: the phone's own scope carries the push registration
    r = rig.client.post("/api/v1/devices/register", json={"platform": "android", "rail": "pigeon", "target": "x"},
                        headers={"Authorization": f"Bearer {KEY}"})
    assert r.status_code == 422 and "rail must be one of" in r.text, r.text      # control, both trees


def test_the_x_api_key_path_holds_the_same_rule(rig):
    # an invalid body: 422 when the key reaches the route, 403 when it is refused before
    def reset(scopes):
        rig.scopes = scopes
        return rig.client.post("/api/v1/onboard/agents/did:theprotocol:test:x/reset-credentials", json={},
                               headers={"X-Api-Key": KEY}).status_code
    assert reset(["*"]) == 422                 # control
    assert reset(["mcp:tools"]) == 403         # BASE: 422 (a phone's key reached the credential reset)


def test_an_unreadable_scope_reaches_nothing(rig, monkeypatch):
    async def _gone(*a, **k):
        return None
    monkeypatch.setattr(developer_crud, "get_api_key_row_by_plain_key", _gone)
    assert _keys(rig).status_code == 403       # BASE: 200 (D6-715 left it the non-admin routes)


def _routed_through(monkeypatch, app):
    """A tool's call to this registry lands on the test app, in process (the registry's loopback, in miniature)."""
    original = httpx.AsyncClient

    class _Routed(original):
        def __init__(self, *a, **kw):
            kw["transport"] = httpx.ASGITransport(app=app)
            super().__init__(*a, **kw)
    monkeypatch.setattr(httpx, "AsyncClient", _Routed)


def _mcp_keys(rig, monkeypatch):
    from agentvault_registry.mcp import server as S

    @contextlib.asynccontextmanager
    async def _db():
        yield _Session()
    monkeypatch.setattr(S, "get_db_context", _db)
    body = rig.client.post("/mcp/rpc", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                             "params": {"name": "theprotocol_getMyApiKeys", "arguments": {}}},
                           headers={"Authorization": f"Bearer {KEY}"}).json()
    return (body.get("result") or {}).get("structuredContent") or body


def test_the_public_tools_still_work_for_an_mcp_key(rig, monkeypatch):
    _routed_through(monkeypatch, rig.app)
    out = _mcp_keys(rig, monkeypatch)
    assert out.get("api_keys") == [] and not out.get("error"), out          # control, both trees


def test_without_the_relay_proof_the_tools_would_be_refused(rig, monkeypatch):
    from agentvault_registry.mcp import auth_bridge

    async def _no_proof(request):
        return None
    monkeypatch.setattr(auth_bridge, "_add_mcp_relay_proof", _no_proof)
    _routed_through(monkeypatch, rig.app)
    out = _mcp_keys(rig, monkeypatch)
    text = " ".join(c.get("text", "") for c in ((out.get("result") or {}).get("content") or []))
    assert (out.get("result") or {}).get("isError") and "403" in text, out   # the hook is what carries an MCP key


async def test_the_hook_adds_the_proof_only_for_a_key_on_this_registry():
    from agentvault_registry.mcp.auth_bridge import mcp_http_client
    seen = []

    def _record(request):
        seen.append(request.headers.get(security.MCP_RELAY_HEADER))
        return httpx.Response(200, json={})
    async with mcp_http_client(transport=httpx.MockTransport(_record)) as c:
        await c.get("http://localhost:8000/api/v1/x", headers={"Authorization": f"Bearer {KEY}"})
        await c.get("http://localhost:8000/api/v1/x", headers={"Authorization": "Bearer eyJ.a.b"})
        await c.get("https://elsewhere.example/api/v1/x", headers={"Authorization": f"Bearer {KEY}"})
        await c.get("http://localhost:8000/api/v1/x")
    assert seen == [security.mcp_relay_proof(KEY), None, None, None]


def test_every_tool_module_builds_its_clients_with_the_hook():
    for rel in ("mcp/tools_agent.py", "mcp/tools_developer.py", "mcp/tools_discovery.py", "mcp/tools_commons.py",
                "mcp/tools_guild.py"):
        tree = ast.parse((SRC / rel).read_text())
        raw = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
               and n.func.attr == "AsyncClient" and getattr(n.func.value, "id", "") == "httpx"]
        assert not raw, f"{rel}: httpx.AsyncClient at lines {raw}: a call to this registry would carry no relay proof"
