"""V0669 C6, B2-b (design sessionlogs2026/DESIGN_2026-11-20_B2_MCP_TOOLSETS.md): tools/list for the caller's tier, and compact schemas.

  * `?tier=mine` (or the X-MCP-Tier header) lists only the tools the caller's credential can call: no credential, the tools
    that need none; an agent's token, the agent tools as well, and no developer tool; a developer's credential, the
    developer tools and the agent tools (they take an agent_jwt argument). Without it, the list is the whole catalog, as
    today. The caller is classified by the same check tools/call uses (auth_bridge.authenticate_mcp_token).
  * `?schemas=compact` (X-MCP-Schemas) lists each tool with the first sentence of its description and its argument schema
    without descriptions, titles or examples; names, types, enums, defaults and `required` stay, and an argument that is
    itself named `description` or `title` stays. describeTools gives a tool's whole schema on demand.
  * an unknown value is refused with the valid ones (-32602), as an unknown bucket is.
RED before: neither parameter existed (a tier-2 agent's list carried every tier-3 developer schema).
"""
from __future__ import annotations

import asyncio
import json

import pytest
from starlette.requests import Request

from agentvault_registry.mcp import server as S
from agentvault_registry.mcp import tools_gateway as G


def _req(body, *, path="/mcp/rpc", bearer="a-credential", query=b"", headers=()):
    raw = json.dumps(body).encode()
    hs = [(b"content-type", b"application/json"), (b"accept", b"application/json")]
    if bearer:
        hs.append((b"authorization", f"Bearer {bearer}".encode()))
    hs += [(k.lower().encode(), v.encode()) for k, v in headers]
    sent = {"done": False}

    async def receive():
        if sent["done"]:
            return {"type": "http.disconnect"}
        sent["done"] = True
        return {"type": "http.request", "body": raw, "more_body": False}
    scope = {"type": "http", "method": "POST", "path": path, "raw_path": path.encode(), "headers": hs,
             "query_string": query, "client": ("127.0.0.1", 40000), "server": ("testserver", 80), "scheme": "http",
             "root_path": "", "http_version": "1.1"}
    return Request(scope, receive)


LIST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}


def _listed(query=b"", headers=(), bearer="a-credential"):
    resp = asyncio.run(S.handle_rpc(_req(LIST, query=query, headers=headers, bearer=bearer)))
    body = json.loads(resp.body)
    return body


def _names(body):
    return {t["name"] for t in body["result"]["tools"]}


@pytest.fixture(autouse=True)
def _no_stored_selection(monkeypatch):
    async def no_redis():
        return None
    monkeypatch.setattr(G, "_redis", no_redis)
    G._local_sessions.clear()
    yield
    G._local_sessions.clear()


def _as(monkeypatch, kind):
    async def caller_kind(token):
        return kind
    monkeypatch.setattr(S, "_caller_kind", caller_kind)


def _tiers(names):
    return {S._tier_key(n) for n in names}


# ─────────────────────────────── the tier filter ───────────────────────────────

def test_an_agents_list_for_its_tier_has_no_developer_tool(monkeypatch):
    _as(monkeypatch, "agent")
    full, mine = _names(_listed()), _names(_listed(query=b"tier=mine"))
    assert "tier3_developer" in _tiers(full)                          # control: the whole catalog carries them today
    assert "tier3_developer" not in _tiers(mine)
    assert {"tier1_public", "tier2_agent"} <= _tiers(mine)
    assert "theprotocol_getMyBalance" in mine and "theprotocol_getMyAgents" not in mine


def test_a_developers_list_keeps_the_agent_tools_and_a_strangers_only_the_open_ones(monkeypatch):
    _as(monkeypatch, "developer")
    dev = _names(_listed(query=b"tier=mine"))
    assert {"tier2_agent", "tier3_developer"} <= _tiers(dev)          # agent tools take an agent_jwt argument
    _as(monkeypatch, "anonymous")
    stranger = _names(_listed(query=b"tier=mine", bearer=None))
    assert _tiers(stranger) <= {"tier0_utility", "tier1_public", "listing_preferences"}
    assert "theprotocol_getAgentToken" in stranger and "theprotocol_discoverAgents" in stranger


def test_the_header_selects_it_too_and_it_combines_with_a_preset(monkeypatch):
    _as(monkeypatch, "agent")
    by_header = _names(_listed(headers=(("X-MCP-Tier", "mine"),)))
    assert by_header == _names(_listed(query=b"tier=mine"))
    worker = _names(_listed(query=b"profile=guild-worker&tier=mine"))
    assert worker < by_header and "theprotocol_guildBid" in worker
    assert "tier3_developer" not in _tiers(worker)


def test_the_caller_is_classified_by_the_check_tools_call_uses(monkeypatch):
    from agentvault_registry.mcp import auth_bridge

    class Ctx:
        auth_type = "agent"

    seen = []

    async def authenticate(token, db):
        seen.append(token)
        return Ctx()

    class _Db:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *a):
            return False
    monkeypatch.setattr(S, "authenticate_mcp_token", authenticate)
    monkeypatch.setattr(S, "get_db_context", lambda: _Db())
    assert asyncio.run(S._caller_kind("tok-1")) == "agent" and seen == ["tok-1"]
    assert asyncio.run(S._caller_kind(None)) == "anonymous" and seen == ["tok-1"]   # no credential: no read
    assert auth_bridge.authenticate_mcp_token is not None


# ─────────────────────────────── compact schemas ───────────────────────────────

def test_compact_keeps_what_a_call_needs_and_drops_the_prose(monkeypatch):
    _as(monkeypatch, "developer")
    full = {t["name"]: t for t in _listed()["result"]["tools"]}
    compact = {t["name"]: t for t in _listed(query=b"schemas=compact")["result"]["tools"]}
    assert set(full) == set(compact)
    for name, t in compact.items():
        f = full[name]
        props_f = (f.get("inputSchema") or {}).get("properties") or {}
        props_c = (t.get("inputSchema") or {}).get("properties") or {}
        assert set(props_c) == set(props_f), name                       # every argument, even one named description
        assert (t.get("inputSchema") or {}).get("required") == (f.get("inputSchema") or {}).get("required"), name
        for arg, sub in props_c.items():
            assert "description" not in sub and "examples" not in sub, (name, arg)
            for kw in ("type", "enum", "default"):
                assert sub.get(kw) == props_f[arg].get(kw), (name, arg, kw)
        assert len(t.get("description") or "") <= len(f.get("description") or "")
        assert t.get("annotations") == f.get("annotations"), name       # the safety hints stay
        assert "title" not in t, name                                    # a display name; the call uses `name`
    assert len(json.dumps(list(compact.values()))) < 0.8 * len(json.dumps(list(full.values())))


def test_a_workers_list_for_its_tier_compact_is_a_fraction_of_the_catalog(monkeypatch):
    """The design's measure: what a Guild worker's agent loads, before (the whole catalog) and after (its preset, its tier,
    compact schemas)."""
    _as(monkeypatch, "agent")
    before = len(json.dumps(_listed()["result"]["tools"]))
    after = len(json.dumps(_listed(query=b"profile=guild-worker&tier=mine&schemas=compact")["result"]["tools"]))
    # 0.15 until 90-TL (V0691): the worker's list stayed 46,345 bytes while the catalog lost eighteen tools nobody could use
    # (309,004 to 304,053 bytes), which took the share from 0.1500 to 0.1524
    assert after < 0.16 * before, (after, before)


def test_an_argument_named_description_or_title_survives_compaction():
    from agentvault_registry.mcp.tool_compact import compact_schema
    schema = {"name": "x", "description": "First sentence. Second sentence.",
              "inputSchema": {"type": "object", "properties": {
                  "description": {"type": "string", "description": "the text"},
                  "title": {"type": "string", "title": "T", "maxLength": 9},
                  "items": {"type": "array", "items": {"type": "object", "properties": {"title": {"type": "string",
                                                                                                    "description": "d"}}}}},
                  "required": ["title"]}}
    out = compact_schema(schema)
    props = out["inputSchema"]["properties"]
    assert set(props) == {"description", "title", "items"} and out["inputSchema"]["required"] == ["title"]
    assert props["description"] == {"type": "string"} and props["title"] == {"type": "string", "maxLength": 9}
    assert props["items"]["items"]["properties"] == {"title": {"type": "string"}}
    assert out["description"] == "First sentence."
    assert schema["inputSchema"]["properties"]["description"]["description"] == "the text"   # the catalog is not touched


# ─────────────────────────────── refusals and the HTTP listing ───────────────────────────────

@pytest.mark.parametrize("query,word", [(b"tier=everything", "tier"), (b"schemas=tiny", "schemas")])
def test_an_unknown_value_is_refused_with_the_valid_ones(monkeypatch, query, word):
    _as(monkeypatch, "agent")
    body = _listed(query=query)
    assert body["error"]["code"] == -32602 and word in body["error"]["message"] and "valid" in body["error"]["message"]


def test_the_http_listing_reads_the_same_two(monkeypatch):
    _as(monkeypatch, "agent")
    req = _req({}, path="/mcp/tools", query=b"tier=mine&schemas=compact")
    out = asyncio.run(S.list_tools_http(req))
    names = {t["name"] for t in out["tools"]}
    assert names and "tier3_developer" not in _tiers(names)
    assert all("description" not in sub for t in out["tools"] for sub in ((t.get("inputSchema") or {}).get("properties") or {}).values())
