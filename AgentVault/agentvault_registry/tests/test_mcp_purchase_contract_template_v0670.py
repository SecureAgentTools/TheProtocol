"""V0670 70-T2 (Guild gwo_b74a06e10ade0bf3987dcb1d): an MCP tool that buys a contract template.

POST /api/v1/contracts/templates/{tid}/purchase (record-first since V0669: the purchase's record is written pending before the deposit and flipped to
done after the payout; a second call reads "already purchased") had no MCP tool, so no lifecycle could buy one and the V0669 probe went through the
route by hand. The tool, public surface, agent JWT: theprotocol_purchaseContractTemplate. RED before: none of it existed.

Pinned here: the tool is wired in every place a tool is (dispatch, the agent tier, the auth set, the audit tier set, its category, its schema), its
schema is its route's (an id and the agent's token; the route takes no body), it rides exactly that route with the id path-encoded, and a missing id is
refused before any request. The tool's contract and its lifecycle are pinned in tests/test_mcp_contract_template_purchase_lifecycle_v0670.py.
"""
from __future__ import annotations

import asyncio

import pytest

from agentvault_registry.mcp import audit as A
from agentvault_registry.mcp import server as S
from agentvault_registry.mcp import server_admin
from agentvault_registry.mcp import tool_categories as tc
from agentvault_registry.mcp import tool_metadata
from agentvault_registry.mcp import tools_agent as T
from agentvault_registry.mcp.auth_bridge import MCPAuthContext
from agentvault_registry.mcp.tool_aliases import TOOL_ALIASES

NAME = "theprotocol_purchaseContractTemplate"
AGENT_CTX = MCPAuthContext(auth_type="agent", agent_did="did:theprotocol:x:a1", raw_token="agent-token")


def _schema():
    return next(s for s in S.ALL_TOOL_SCHEMAS if s["name"] == NAME)


def test_the_name_was_free_and_the_tool_is_wired_in_every_place_once():
    assert NAME not in TOOL_ALIASES and NAME not in server_admin.ADMIN_TOOL_DISPATCH
    assert [s["name"] for s in S.ALL_TOOL_SCHEMAS].count(NAME) == 1
    assert NAME in S.TOOL_DISPATCH and NAME in S.TIER2_TOOLS and NAME in S.AUTH_REQUIRED_TOOLS and NAME not in S.TIER3_TOOLS
    assert NAME in A._TIER_2_TOOLS and S._tier_key(NAME) == "tier2_agent"
    assert tc.PUBLIC_TOOL_CATEGORIES[tc.bare_name(NAME)] == "contracts"


def test_it_moves_money_so_it_is_no_read_and_it_is_not_a_second_instantiate():
    assert not tc.is_read_only(_schema())
    assert tool_metadata.derive_annotations(NAME)["readOnlyHint"] is False
    assert "purchase" in _schema()["description"].lower() and "once" in _schema()["description"].lower(), "it says it buys once"
    assert _schema()["description"].startswith("DESTRUCTIVE:"), "it opens as the other money-moving contract tools do"
    assert tool_metadata.derive_annotations(NAME)["readOnlyHint"] is False


def test_its_schema_is_its_routes_an_id_and_the_agents_token():
    props = _schema()["inputSchema"]["properties"]
    assert set(props) - {"agent_jwt"} == {"template_id"}
    assert _schema()["inputSchema"]["required"] == ["template_id"]
    assert "maxLength" not in props["template_id"], "the route states no bound on the id, so the schema states none (the route-constraint census)"


@pytest.fixture()
def sent(monkeypatch):
    calls = []

    async def agent_post(auth, path, json_body=None, op_name="", **kw):
        calls.append((auth.raw_token, path, json_body, op_name))
        return {"ok": True, "template_id": "ctpl_x", "price": "0.01"}
    monkeypatch.setattr(T, "_agent_post", agent_post)
    return calls


def test_it_rides_the_purchase_route_with_no_body_and_the_id_path_encoded(sent):
    out = asyncio.run(T.purchase_contract_template(AGENT_CTX, "ctpl_abc"))
    assert out["ok"] is True
    assert sent == [("agent-token", "/api/v1/contracts/templates/ctpl_abc/purchase", None, "purchaseContractTemplate")] or \
        sent == [("agent-token", "/api/v1/contracts/templates/ctpl_abc/purchase", {}, "purchaseContractTemplate")]
    sent.clear()
    asyncio.run(T.purchase_contract_template(AGENT_CTX, "a/b c?d"))
    assert sent[0][1] == "/api/v1/contracts/templates/a%2Fb%20c%3Fd/purchase", "the id is one path segment, never a path"


@pytest.mark.parametrize("missing", ["", None, "  "])
def test_a_missing_id_is_refused_before_any_request(sent, missing):
    out = asyncio.run(T.purchase_contract_template(AGENT_CTX, missing))
    assert "error" in out and "template_id" in out["error"]
    assert sent == []


def test_a_caller_without_an_agent_token_is_refused_by_the_dispatcher_set():
    """The agent tier is what makes the dispatcher swap an inline agent_jwt in and refuse an anonymous caller."""
    assert NAME in S.TIER2_TOOLS and NAME in A._TIER_2_TOOLS
