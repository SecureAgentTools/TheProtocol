"""V0669 C6, B2-d (design sessionlogs2026/DESIGN_2026-11-20_B2_MCP_TOOLSETS.md): the main line's code-change rail in MCP.

Seven tools ride the routes of routers/code_changes.py and nothing else: three public reads (the changes, one change, which
registry governs code), the proposer's agent's propose, ballot and withdrawal, and a member developer's review. The vote is
castVote on the change's proposal, so no vote tool is added and the code-session preset lists castVote. RED before: none of
the seven existed (only a line's propose and vote did).
"""
from __future__ import annotations

import asyncio
import inspect

import pytest

from agentvault_registry.mcp import audit as A
from agentvault_registry.mcp import server as S
from agentvault_registry.mcp import tool_categories as tc
from agentvault_registry.mcp import tools_code_changes as T
from agentvault_registry.mcp.auth_bridge import MCPAuthContext
from agentvault_registry.routers import code_changes as R

PUBLIC = {"theprotocol_listCodeChanges", "theprotocol_getCodeChange", "theprotocol_getCodeChangeAuthority"}
AGENT = {"theprotocol_proposeCodeChange", "theprotocol_openCodeChangeBallot", "theprotocol_withdrawCodeChange"}
DEVELOPER = {"theprotocol_reviewCodeChange"}
ALL = PUBLIC | AGENT | DEVELOPER
AGENT_CTX = MCPAuthContext(auth_type="agent", agent_did="did:theprotocol:x:a1", raw_token="agent-token")
DEV_CTX = MCPAuthContext(auth_type="developer", developer_id=7, raw_token="dev-token")


def _schema(name):
    return next(s for s in S.ALL_TOOL_SCHEMAS if s["name"] == name)


def test_the_seven_are_dispatched_listed_and_tiered_as_their_routes_ask():
    assert ALL <= set(S.TOOL_DISPATCH)
    assert {s["name"] for s in S.ALL_TOOL_SCHEMAS} >= ALL
    assert AGENT <= S.TIER2_TOOLS and DEVELOPER <= S.TIER3_TOOLS
    assert not (PUBLIC & (S.TIER2_TOOLS | S.TIER3_TOOLS))
    assert PUBLIC <= A._TIER_1_TOOLS and AGENT <= A._TIER_2_TOOLS and DEVELOPER <= A._TIER_3_TOOLS
    assert {S._tier_key(n) for n in PUBLIC} == {"tier1_public"}
    assert {tc.PUBLIC_TOOL_CATEGORIES[tc.bare_name(n)] for n in ALL} == {"code-governance"}


def test_the_code_session_preset_can_vote_on_a_main_line_change():
    members = tc.PUBLIC_OVERLAY_BUCKETS["code-session"][1]
    assert {tc.bare_name(n) for n in ALL} <= members
    assert {"castVote", "getProposalDetail"} <= members
    assert not ({"voteCodeChange"} & set(tc.PUBLIC_TOOL_CATEGORIES))   # the vote is castVote: no second tool


def test_reads_are_read_only_and_the_withdrawal_is_destructive():
    for n in PUBLIC:
        assert tc.is_read_only(_schema(n)), n
    assert _schema("theprotocol_withdrawCodeChange")["annotations"]["destructiveHint"] is True
    for n in AGENT | DEVELOPER:
        assert not tc.is_read_only(_schema(n)), n


def _props(name):
    return set(_schema(name)["inputSchema"]["properties"]) - {"agent_jwt"}


def test_each_write_takes_exactly_its_routes_body():
    propose_fields = set(R.ProposeIn.model_fields) - {"code_distribution", "room_id"}   # a line's: proposeCodeDistributionChange
    assert _props("theprotocol_proposeCodeChange") == propose_fields
    tool = _schema("theprotocol_proposeCodeChange")["inputSchema"]
    route_required = {k for k, f in R.ProposeIn.model_fields.items() if f.is_required()}
    # every field the route requires is required by the tool or defaulted by it (repository: the main repository, always sent)
    assert set(tool["required"]) | {k for k, v in tool["properties"].items() if "default" in v} >= route_required
    assert set(tool["required"]) <= route_required
    assert _props("theprotocol_reviewCodeChange") - {"code_change_id"} == set(R.ReviewIn.model_fields)
    assert _props("theprotocol_withdrawCodeChange") - {"code_change_id"} == set(R.WithdrawIn.model_fields)
    list_params = set(inspect.signature(R.list_changes).parameters) - {"db", "reader"}
    assert _props("theprotocol_listCodeChanges") == list_params
    # the tool functions take what their schemas list
    for name, fn in (("theprotocol_proposeCodeChange", T.propose_code_change), ("theprotocol_reviewCodeChange", T.review_code_change),
                     ("theprotocol_withdrawCodeChange", T.withdraw_code_change), ("theprotocol_listCodeChanges", T.list_code_changes)):
        assert _props(name) <= set(inspect.signature(fn).parameters), name


@pytest.fixture()
def sent(monkeypatch):
    calls = []

    async def chat_request(auth, method, path, json_body=None, params=None, op_name="", timeout=None):
        calls.append(("auth", auth.raw_token, method, path, json_body))
        return {"ok": True}
    monkeypatch.setattr(T, "_chat_request", chat_request)

    class _Resp:
        status_code = 200
        text = "{}"

        def json(self):
            return {"code_changes": []}

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, params=None, headers=None):
            calls.append(("public", url.replace(T.REGISTRY_SELF_URL, ""), params, (headers or {}).get("Authorization")))
            return _Resp()
    monkeypatch.setattr(T, "mcp_http_client", lambda **k: _Client())
    return calls


def test_each_tool_rides_its_route(sent, monkeypatch):
    monkeypatch.setattr(T, "get_mcp_bearer", lambda: None)
    run = asyncio.run
    run(T.list_code_changes(state="balloting", limit=5))
    run(T.get_code_change("cc_1"))
    run(T.get_code_change_authority())
    run(T.propose_code_change(AGENT_CTX, "t", "p", ["a/b.md"], branch="me/fork:fix", commit="c" * 40))
    run(T.open_code_change_ballot(AGENT_CTX, "cc_1"))
    run(T.withdraw_code_change(AGENT_CTX, "cc_1", reason="done"))
    run(T.review_code_change(DEV_CTX, "cc_1", "changes", "c" * 40, findings="f"))
    assert sent == [
        ("public", "/api/v1/code-changes", {"state": "balloting", "limit": 5}, None),
        ("public", "/api/v1/code-changes/cc_1", {}, None),
        ("public", "/api/v1/code-changes-authority", {}, None),
        ("auth", "agent-token", "POST", "/api/v1/code-changes",
         {"title": "t", "problem": "p", "paths": ["a/b.md"], "repository": "theprotocol/AgentVault", "branch": "me/fork:fix",
          "commit": "c" * 40}),
        ("auth", "agent-token", "POST", "/api/v1/code-changes/cc_1/ballot", None),
        ("auth", "agent-token", "POST", "/api/v1/code-changes/cc_1/withdraw", {"reason": "done"}),
        ("auth", "dev-token", "POST", "/api/v1/code-changes/cc_1/reviews", {"verdict": "changes", "commit": "c" * 40, "findings": "f"}),
    ]


def test_a_public_read_carries_the_callers_credential_when_one_came(sent, monkeypatch):
    monkeypatch.setattr(T, "get_mcp_bearer", lambda: "reader-token")
    asyncio.run(T.get_code_change("cc_9"))
    assert sent[-1] == ("public", "/api/v1/code-changes/cc_9", {}, "Bearer reader-token")   # a reader reads its own vote


def test_the_wrong_credential_or_a_missing_id_is_refused_before_any_request(sent):
    from agentvault_registry.mcp.auth_bridge import MCPAuthError
    with pytest.raises(MCPAuthError):
        asyncio.run(T.propose_code_change(DEV_CTX, "t", "p", ["a"]))
    with pytest.raises(MCPAuthError):
        asyncio.run(T.review_code_change(AGENT_CTX, "cc_1", "approve", "c" * 40))
    assert asyncio.run(T.get_code_change(""))["error"] == "code_change_id is required"
    assert asyncio.run(T.review_code_change(DEV_CTX, "cc_1", "lgtm", "c" * 40))["error"] == "verdict is approve or changes"
    assert sent == []


def test_every_new_tool_has_a_lifecycle_contract_and_the_reads_earn_a_success():
    from agentvault_registry.api_tests.contracts.mcp_contracts import MCP_CONTRACTS
    for n in ALL:
        assert n in MCP_CONTRACTS, n
    for n in PUBLIC:
        assert MCP_CONTRACTS[n].expect_status == "success", n
    for n in AGENT | DEVELOPER:
        c = MCP_CONTRACTS[n]
        assert c.expect_status == "error_4xx" and c.success_path_unmeasured, n
