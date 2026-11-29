"""V0677 77-B4 (DESIGN_2026-11-25_BACKLOG_TAB.md, part B4): the Backlog's six MCP tools.

  routes    each tool calls the registry's own backlog route, and nothing else, with the body the route reads
  tiers     the two reads are public (tier 1), the four acts a developer's (tier 3), in the three places: the dispatch, the server's tier
            sets and the audit's
  listing   listed only where CODE_BACKLOG_ENABLED is on; an unlisted tool still executes and its route refuses
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from agentvault_registry.mcp import tools_backlog as T

ITEM = "bli_" + "0" * 24
NAMES = ("listBacklog", "getBacklogItem", "proposeBacklogItem", "raiseBacklogHand", "scheduleBacklogItem", "dropBacklogItem")
ACTS = ("proposeBacklogItem", "raiseBacklogHand", "scheduleBacklogItem", "dropBacklogItem")


def run(c):
    return asyncio.run(c)


@pytest.fixture
def calls(monkeypatch):
    seen = []

    async def _chat(auth, method, path, json_body=None, params=None, op_name="", timeout=None):
        seen.append((method, path, json_body, op_name))
        return {"ok": True}

    async def _public(path, params=None, op_name=""):
        seen.append(("GET", path, {k: v for k, v in (params or {}).items() if v is not None}, op_name))
        return {"ok": True}
    monkeypatch.setattr(T, "_chat_request", _chat)
    monkeypatch.setattr(T, "_public", _public)
    return seen


DEV = SimpleNamespace(auth_type="developer_jwt", raw_token="t", developer_id=1, agent_did=None)


def test_each_tool_calls_its_own_route_with_the_body_the_route_reads(calls, monkeypatch):
    monkeypatch.setattr(T, "require_developer_auth", lambda auth: None)
    run(T.list_backlog(scope="protocol", state="scheduled"))
    run(T.get_backlog_item(ITEM))
    run(T.propose_backlog_item(DEV, scope="protocol", title="t", problem="p", proof="pr", kind="test", size="S", suggested_bounty=5))
    run(T.raise_backlog_hand(DEV, ITEM))
    run(T.schedule_backlog_item(DEV, ITEM, bounty=7))
    run(T.drop_backlog_item(DEV, ITEM, reason="done elsewhere"))
    assert calls == [
        ("GET", "/api/v1/backlog", {"scope": "protocol", "state": "scheduled", "limit": 50, "offset": 0}, "listBacklog"),
        ("GET", f"/api/v1/backlog/{ITEM}", {}, "getBacklogItem"),
        ("POST", "/api/v1/backlog", {"scope": "protocol", "title": "t", "problem": "p", "proof": "pr", "kind": "test", "size": "S",
                                     "suggested_bounty": 5}, "proposeBacklogItem"),
        ("POST", f"/api/v1/backlog/{ITEM}/hands", None, "raiseBacklogHand"),
        ("POST", f"/api/v1/backlog/{ITEM}/schedule", {"bounty": "7"}, "scheduleBacklogItem"),
        ("POST", f"/api/v1/backlog/{ITEM}/drop", {"reason": "done elsewhere"}, "dropBacklogItem"),
    ]


def test_an_item_id_and_a_drops_reason_are_asked_before_any_call(calls, monkeypatch):
    monkeypatch.setattr(T, "require_developer_auth", lambda auth: None)
    assert "item_id" in run(T.get_backlog_item(""))["error"]
    assert "item_id" in run(T.schedule_backlog_item(DEV, " "))["error"]
    assert "reason" in run(T.drop_backlog_item(DEV, ITEM, reason=" "))["error"]
    assert calls == []


def test_the_acts_need_a_developer_credential(calls):
    from agentvault_registry.mcp.auth_bridge import MCPAuthContext, MCPAuthError
    for ctx in (MCPAuthContext(), MCPAuthContext(auth_type="agent", agent_did="did:theprotocol:eu:a", raw_token="t")):
        for make in (lambda: T.propose_backlog_item(ctx, scope="protocol", title="t", problem="p", proof="pr", kind="test", size="S"),
                     lambda: T.raise_backlog_hand(ctx, ITEM), lambda: T.schedule_backlog_item(ctx, ITEM),
                     lambda: T.drop_backlog_item(ctx, ITEM, reason="r")):
            with pytest.raises(MCPAuthError):
                run(make())
    assert calls == []


def test_the_two_reads_are_public_and_the_four_acts_a_developers_in_the_three_places():
    from agentvault_registry.mcp import audit, server, tool_categories
    full = {f"theprotocol_{n}" for n in NAMES}
    acts = {f"theprotocol_{n}" for n in ACTS}
    reads = full - acts
    assert full <= set(server.TOOL_DISPATCH)
    assert acts <= server.TIER3_TOOLS and not (acts & server.TIER2_TOOLS) and acts <= server.AUTH_REQUIRED_TOOLS
    assert not (reads & (server.TIER2_TOOLS | server.TIER3_TOOLS | server.AUTH_REQUIRED_TOOLS))
    assert acts <= audit._TIER_3_TOOLS and reads <= audit._TIER_1_TOOLS
    assert {n: tool_categories.PUBLIC_TOOL_CATEGORIES[n] for n in NAMES} == {n: "code-governance" for n in NAMES}
    advertised = {s["name"] for s in server.ALL_TOOL_SCHEMAS}
    assert full <= advertised
    for s in T.BACKLOG_PUBLIC_TOOL_SCHEMAS + T.BACKLOG_DEVELOPER_TOOL_SCHEMAS:
        assert set(s["inputSchema"].get("required", [])) <= set(s["inputSchema"]["properties"]), s["name"]


def test_listed_only_where_the_backlog_is_on(monkeypatch):
    from agentvault_registry.mcp import tool_switches as sw
    schemas = T.BACKLOG_PUBLIC_TOOL_SCHEMAS + T.BACKLOG_DEVELOPER_TOOL_SCHEMAS
    monkeypatch.delenv("CODE_BACKLOG_ENABLED", raising=False)
    assert sw.filter_listed(schemas) == []
    monkeypatch.setenv("CODE_BACKLOG_ENABLED", "true")
    assert [s["name"] for s in sw.filter_listed(schemas)] == [f"theprotocol_{n}" for n in NAMES]
