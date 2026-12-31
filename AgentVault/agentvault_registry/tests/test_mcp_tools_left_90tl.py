"""90-TL (V0691): eighteen MCP tools that no caller could use left the list; their routes stay.

Their routes take only another registry's federation identity or an operator's licence, or nobody at all. Each left
with everything that belonged to it: name, schema, handler, category, audit tier, route limits and the tester's entries.
For one release a call of one of the names is answered at every door with one sentence (mcp/tools_left.py): that it has
left the list, who its route is for, and what to use instead where there is something. That a tool at such a route
does not come back unseen is tests/test_mcp_tool_requests_meet_their_routes.py::test_tools_at_peer_routes_only_shrink
(its list of allowed ones is empty, and stays short, each with its reason).

Here as well: the two tool texts that said what their route does not do (reportBundle's reasons, claimPendingAchievements'
check of whose agent it is), and the doc pages that gave a number of tools of their own.
"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import pytest
from starlette.requests import Request

from agentvault_registry.mcp import (audit, route_constraints, server, server_admin, tool_categories, tool_metadata,
                                     tools_gateway)
from agentvault_registry.mcp.tools_left import LEFT, left_sentence

EIGHTEEN = ("blockFederationAgent unblockFederationAgent crossTegBalanceSync federationSyncRequest "
            "getFederationPolicyCompliance getFederationSyncStatusDev listFederationAgentCards listFederationRegistryCards "
            "federationSlashRequest federationSlashConfirmation ironhandRegisterAgentProxy ironhandDeleteAgentProxy "
            "federationCliAudit cloudOperatorSelfRestart getCloudOperatorSelfLogs listPublicOperatorApplications "
            "submitOnboardRegister resolveTegDispute").split()
FULL = ["theprotocol_" + n for n in EIGHTEEN]
UNKNOWN = "theprotocol_noSuchToolEver90tl"
DOCS = (Path(__file__).resolve().parents[1] / "src" / "agentvault_registry" / "static" / "new_registry_frontend" / "src"
        / "assets" / "docs")


def _names(schemas):
    return {s.get("name") for s in schemas if isinstance(s, dict)}


PUBLIC_SCHEMAS = _names(server.ALL_TOOL_SCHEMAS)
ADMIN_SCHEMAS = _names(server_admin.ADMIN_TOOL_SCHEMAS)


def test_the_list_that_left_is_the_eighteen_of_the_order():
    assert len(EIGHTEEN) == 18 == len(set(EIGHTEEN))
    assert set(LEFT) == set(EIGHTEEN)


@pytest.mark.parametrize("full", FULL)
def test_none_is_listed_dispatched_or_kept_in_a_table(full):
    bare = full.removeprefix("theprotocol_")
    assert full not in PUBLIC_SCHEMAS and full not in ADMIN_SCHEMAS
    assert full not in server.TOOL_DISPATCH and full not in server_admin.ADMIN_TOOL_DISPATCH
    assert full not in server.TIER2_TOOLS and full not in server.TIER3_TOOLS
    assert full not in audit._TIER_2_TOOLS and full not in audit._TIER_3_TOOLS
    assert bare not in tool_categories.PUBLIC_TOOL_CATEGORIES and bare not in tool_categories.ADMIN_TOOL_CATEGORIES
    assert full not in route_constraints.ROUTE_CONSTRAINTS
    assert bare not in tool_metadata.TASK_TOOLS_PUBLIC and bare not in tool_metadata.TASK_TOOLS_ADMIN
    assert bare not in tool_metadata.ANNOTATION_OVERRIDES and full not in tool_metadata.ANNOTATION_OVERRIDES
    from agentvault_registry.api_tests.contracts import who_may_rows
    from agentvault_registry.api_tests.contracts.mcp_contracts import MCP_CONTRACTS
    assert full not in MCP_CONTRACTS
    assert not any(bare in table or full in table for table in vars(who_may_rows).values() if isinstance(table, dict))


@pytest.mark.parametrize("bare", EIGHTEEN)
def test_each_sentence_says_that_it_left_who_its_route_is_for_and_what_to_use(bare):
    said = left_sentence(bare)
    assert said == left_sentence("theprotocol_" + bare), "the bare and the prefixed name get the same sentence"
    assert said.startswith(f"theprotocol_{bare} has left the list of tools: ")
    assert said.endswith(".") and ". " not in said, "one sentence"
    assert chr(0x2013) not in said and chr(0x2014) not in said
    who, instead = LEFT[bare]
    assert who in said and (not instead or instead in said)
    for named in re.findall(r"theprotocol_\w+", said)[1:]:
        assert named in PUBLIC_SCHEMAS or named in ADMIN_SCHEMAS, f"{bare}'s sentence names {named}, which is no tool"


def test_any_other_name_gets_no_sentence():
    for name in (UNKNOWN, "getMyBalance", "theprotocol_getMyBalance", "", None, 7, "theprotocol_"):
        assert left_sentence(name) is None, name


def _req(path, body):
    raw = json.dumps(body).encode()

    async def receive():
        return {"type": "http.request", "body": raw, "more_body": False}
    return Request({"type": "http", "method": "POST", "path": path, "query_string": b"",
                    "headers": [(b"content-type", b"application/json"), (b"authorization", b"Bearer phase6-token")]},
                   receive)


def _call(handler, path, tool):
    resp = asyncio.run(handler(_req(path, {"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                                            "params": {"name": tool, "arguments": {}}})))
    return json.loads(resp.body)


@pytest.mark.parametrize("name", FULL + EIGHTEEN[:2])
def test_the_public_tools_call_says_it(name):
    out = _call(server.handle_rpc, "/mcp/rpc", name)
    assert out["error"]["code"] == -32601
    assert out["error"]["message"] == left_sentence(name)


@pytest.mark.parametrize("name", FULL + EIGHTEEN[:2])
def test_the_admin_tools_call_says_it(name):
    out = _call(server_admin.handle_admin_rpc, "/mcp/admin/rpc", name)
    assert out["error"]["code"] == -32601
    assert out["error"]["message"] == left_sentence(name)


@pytest.mark.parametrize("name", FULL)
def test_the_internal_door_says_it(name):
    with pytest.raises(ValueError) as e:
        asyncio.run(server._handle_tools_call(name, {}, token=None))
    assert str(e.value) == left_sentence(name)


@pytest.mark.parametrize("name", FULL + EIGHTEEN)
def test_invoke_tool_says_it_on_both_surfaces(name):
    for dispatch in (server.TOOL_DISPATCH, server_admin.ADMIN_TOOL_DISPATCH):
        with pytest.raises(ValueError) as e:
            tools_gateway.unwrap_invoke({"name": name, "arguments": {}}, dispatch)
        assert str(e.value) == left_sentence(name)


def test_describe_tools_says_it_beside_not_found_on_both_surfaces():
    for schemas, admin in ((server.ALL_TOOL_SCHEMAS, False), (server_admin.ADMIN_TOOL_SCHEMAS, True)):
        names = ["crossTegBalanceSync", "theprotocol_federationCliAudit", UNKNOWN, "theprotocol_getMyBalance"]
        out = asyncio.run(tools_gateway.describe_tools(schemas, is_admin=admin, names=names))
        assert [n for n in out["not_found"] if n in names[:3]] == names[:3]
        assert out.get("left_the_list") == {n: left_sentence(n) for n in names[:2]}


def test_an_unknown_tool_is_answered_as_before_at_every_door():
    assert _call(server.handle_rpc, "/mcp/rpc", UNKNOWN)["error"]["message"].startswith("Tool not found: ")
    assert _call(server_admin.handle_admin_rpc, "/mcp/admin/rpc", UNKNOWN)["error"]["message"].startswith("Tool not found: ")
    with pytest.raises(ValueError, match="^Unknown tool: "):
        asyncio.run(server._handle_tools_call(UNKNOWN, {}, token=None))
    with pytest.raises(ValueError, match="unknown tool"):
        tools_gateway.unwrap_invoke({"name": UNKNOWN}, server.TOOL_DISPATCH)
    out = asyncio.run(tools_gateway.describe_tools(server.ALL_TOOL_SCHEMAS, is_admin=False, names=[UNKNOWN]))
    assert out == {"tools": [], "not_found": [UNKNOWN]}


def _schema(name):
    return next(s for s in server.ALL_TOOL_SCHEMAS if s.get("name") == name)


def test_report_bundle_names_the_reasons_its_route_takes():
    from agentvault_registry.routers.bundles import REPORT_REASON_CODES
    s = _schema("theprotocol_reportBundle")
    assert s["inputSchema"]["properties"]["reason"]["enum"] == sorted(REPORT_REASON_CODES)
    said = set(re.findall(r"[a-z]+", s["description"].split("reason is one of", 1)[1].split(";", 1)[0])) - {"or"}
    assert said == set(REPORT_REASON_CODES)


def test_claim_pending_achievements_says_the_route_refuses_an_agent_not_yours():
    said = _schema("theprotocol_claimPendingAchievements")["description"]
    assert "one of your own agents (agent_did; any other is refused, 403)" in said and "as given" not in said
    import inspect
    from agentvault_registry.routers import achievements
    assert "agent_did must name one of your own agents" in inspect.getsource(achievements), "the route's own refusal"


def test_the_doc_names_the_task_tools_the_public_server_has():
    page = (DOCS / "oracle" / "12_mcp.md").read_text(encoding="utf-8")
    line = next(l for l in page.split("\n") if "On the public server they are" in l)
    named = set(re.findall(r"`(\w+)`", line.split("On the public server they are", 1)[1].split(";", 1)[0]))
    assert named == set(tool_metadata.TASK_TOOLS_PUBLIC)


FIXED_COUNT = re.compile(r"\b\d{3,}\+?\*{0,2} (?:public |admin |MCP )?tools\b", re.I)


def test_no_doc_page_gives_a_number_of_tools_of_its_own():
    """The generated reference page states the number (`N tools in M groups`); every other page points to it."""
    pages = [p for p in DOCS.rglob("*.md") if "reference" not in p.relative_to(DOCS).parts]
    assert len(pages) > 50, "the probe must find the doc pages"
    found = [f"{p.relative_to(DOCS)}: {m.group(0)}" for p in pages for m in FIXED_COUNT.finditer(p.read_text(encoding="utf-8"))]
    assert not found, found
    assert FIXED_COUNT.search("the public server lists **446 tools**") and FIXED_COUNT.search("about 450 tools on")
    generated = (DOCS / "reference" / "mcp-tools.md").read_text(encoding="utf-8")
    assert re.search(r"\b\d+ tools in \d+ groups\b", generated), "the generated figure"
