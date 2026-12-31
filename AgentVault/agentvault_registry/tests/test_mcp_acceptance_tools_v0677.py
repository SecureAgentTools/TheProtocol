"""V0677 77-A7 (order gwo_c8e0a15a562dcb8d88a68305; DESIGN_2026-11-25_AGREED_TESTS.md, part A7): agreed tests in MCP.

Three tools ride the three routes of routers/acceptance.py (77-A1) and nothing else: the poster's agent names the test (tier 2), any agent carries the
agreed checker's signed verdict (tier 2, it counts by its signature), and anyone reads the test and its verdicts (tier 1). Each is wired in the three
places (dispatch and schema, the dispatcher's tier sets, the audit's tier sets), sits in the Guild's bucket, and is LISTED only where
GUILD_ACCEPTANCE_MODE serves it (mcp/tool_switches.py, the quantum reads' pattern): under off, the source default, the listing is what it was before
V0677, and a tool called by its name meets the routes' 403. The MCP tester holds the three to that switch where a target reports it off
(api_tests/contracts/mcp_switches.py) and gives each a contract of its own.
RED before: no module mcp/tools_acceptance.py, no listing switch, no tester switch, no contracts.
"""
from __future__ import annotations

import asyncio
import importlib
import inspect
import json

import httpx
import pytest

from agentvault_registry.mcp import audit as A
from agentvault_registry.mcp import server as S
from agentvault_registry.mcp import tool_categories as tc
from agentvault_registry.mcp import tool_switches as ts
from agentvault_registry.mcp.auth_bridge import MCPAuthContext, MCPAuthError
from agentvault_registry.routers import acceptance as R
from agentvault_registry.services import acceptance as acc

READ, AGREE, VERDICT = "theprotocol_getAcceptanceTest", "theprotocol_agreeAcceptanceTest", "theprotocol_fileAcceptanceVerdict"
AGENT_TOOLS = {AGREE, VERDICT}
ALL = {READ} | AGENT_TOOLS
AGENT_CTX = MCPAuthContext(auth_type="agent", agent_did="did:theprotocol:x:poster", raw_token="agent-token")
DEV_CTX = MCPAuthContext(auth_type="developer", developer_id=7, raw_token="dev-token")
AGREEMENT = {"kind": "attested", "checker": {"kind": "agent", "did": "did:theprotocol:x:attestor"}, "verdict_within_hours": 48}


def _T():
    return importlib.import_module("agentvault_registry.mcp.tools_acceptance")


def _schema(name):
    return next(s for s in S.ALL_TOOL_SCHEMAS if s["name"] == name)


def _listed():
    return {t["name"] for t in asyncio.run(S._handle_tools_list())["tools"]}


def test_the_three_are_dispatched_schemed_and_tiered_in_the_three_places():
    assert ALL <= set(S.TOOL_DISPATCH), sorted(ALL - set(S.TOOL_DISPATCH))
    assert ALL <= {s["name"] for s in S.ALL_TOOL_SCHEMAS}
    assert AGENT_TOOLS <= S.TIER2_TOOLS and AGENT_TOOLS <= S.AUTH_REQUIRED_TOOLS
    assert READ not in S.TIER2_TOOLS | S.TIER3_TOOLS | S.AUTH_REQUIRED_TOOLS          # public, as the route is
    assert {S._tier_key(n) for n in AGENT_TOOLS} == {"tier2_agent"} and S._tier_key(READ) == "tier1_public"
    # the third place: the audit row says what authority a call was made under (never "unknown")
    assert A._tier_for(READ, False) == "1" and {A._tier_for(n, False) for n in AGENT_TOOLS} == {"2"}
    T = _T()
    assert {s["name"] for s in T.ACCEPTANCE_PUBLIC_TOOL_SCHEMAS} == {READ}
    assert {s["name"] for s in T.ACCEPTANCE_AGENT_TOOL_SCHEMAS} == AGENT_TOOLS
    assert S.TOOL_DISPATCH[READ] is T.get_acceptance_test and S.TOOL_DISPATCH[AGREE] is T.agree_acceptance_test
    assert S.TOOL_DISPATCH[VERDICT] is T.file_acceptance_verdict


def test_they_sit_in_the_guilds_bucket_and_its_two_presets():
    assert {tc.PUBLIC_TOOL_CATEGORIES[tc.bare_name(n)] for n in ALL} == {"guild"}
    for preset in ("guild-worker", "code-session"):
        assert {tc.bare_name(n) for n in ALL} <= tc.PUBLIC_OVERLAY_BUCKETS[preset][1], preset


def test_the_read_is_read_only_and_the_two_writes_are_not():
    assert tc.is_read_only(_schema(READ))
    for n in AGENT_TOOLS:
        ann = _schema(n)["annotations"]
        assert not tc.is_read_only(_schema(n)) and ann["destructiveHint"] is False, (n, ann)


@pytest.mark.parametrize("word,listed", [(None, False), ("off", False), ("enforce", False), ("shadow", True), ("on", True)])
def test_listed_only_where_the_switch_serves_them(monkeypatch, word, listed):
    if word is None:
        monkeypatch.delenv("GUILD_ACCEPTANCE_MODE", raising=False)
    else:
        monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", word)
    assert all(ts.listed(n) is listed for n in ALL), word
    names = _listed()
    assert (ALL <= names) if listed else not (ALL & names), word
    said = asyncio.run(S._handle_initialize({}))["instructions"]
    assert f"provides {len(names)} tools" in said                      # the count a client is told is the listing's
    found = asyncio.run(S._gateway_search_tools(query="acceptance", limit=200))
    seen = {t.get("name") for t in found.get("tools", found.get("results", []))}
    assert (ALL <= seen) if listed else not (ALL & seen), (word, seen)
    # listing is what a client is told, never what it may try: an unlisted tool still dispatches by its name
    assert ALL <= set(S.TOOL_DISPATCH)


def test_the_listing_switch_reads_the_function_the_routes_and_the_gate_read():
    src = inspect.getsource(ts.listed)
    assert "acceptance" in src and ".mode()" in src
    assert ts.NEEDS_GUILD_ACCEPTANCE == frozenset(ALL)
    assert inspect.getsource(R.require_acceptance_served).count("acc.mode()") == 1


def _props(name):
    return set(_schema(name)["inputSchema"]["properties"]) - {"agent_jwt"}


def test_each_tool_takes_exactly_its_routes_fields_and_states_their_bounds():
    assert _props(AGREE) == set(R.AgreeIn.model_fields)
    assert _props(VERDICT) == set(R.VerdictIn.model_fields)
    read_params = set(inspect.signature(R.read).parameters) - {"db", "request", "actor", "checker"}   # 91-CH: who asks, not fields
    assert _props(READ) == read_params
    for name, model in ((AGREE, R.AgreeIn), (VERDICT, R.VerdictIn)):
        tool = _schema(name)["inputSchema"]
        route_required = {k for k, f in model.model_fields.items() if f.is_required()}
        defaulted = {k for k, v in tool["properties"].items() if "default" in v}
        assert set(tool["required"]) <= route_required <= set(tool["required"]) | defaulted, name
    route = R.AgreeIn.model_json_schema()["properties"]
    for name in ALL:
        p = _schema(name)["inputSchema"]["properties"]
        assert p["rail"]["enum"] == list(acc.RAILS) == list(route["rail"]["enum"]), name
        assert (p["ref"]["minLength"], p["ref"]["maxLength"]) == (route["ref"]["minLength"], route["ref"]["maxLength"]) == (4, 64), name
        seq = next(b for b in route["seq"]["anyOf"] if b.get("type") == "integer")
        assert (p["seq"]["minimum"], p["seq"]["maximum"]) == (seq["minimum"], seq["maximum"]) == (1, 100), name
    for name, fn in ((AGREE, _T().agree_acceptance_test), (VERDICT, _T().file_acceptance_verdict), (READ, _T().get_acceptance_test)):
        assert _props(name) <= set(inspect.signature(fn).parameters), name


class _Resp:
    def __init__(self, status=200, body=None, ctype="application/json"):
        self.status_code, self._body = status, body if body is not None else {"ok": True}
        self.headers = {"content-type": ctype}
        self.text = json.dumps(self._body)

    def json(self):
        return self._body


class _Calls(list):
    """The requests the tools made, in order; `answers` are handed back to them first (then a plain 200)."""
    answers: list


@pytest.fixture()
def sent(monkeypatch):
    calls, answers = _Calls(), []

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, params=None, headers=None):
            calls.append(("GET", url.replace(T.REGISTRY_SELF_URL, ""), params, None, (headers or {}).get("Authorization")))
            return answers.pop(0) if answers else _Resp(body={"mode": "on", "agreement": None, "verdicts": []})

        async def post(self, url, json=None, headers=None):
            calls.append(("POST", url.replace(T.REGISTRY_SELF_URL, ""), None, json, (headers or {}).get("Authorization")))
            return answers.pop(0) if answers else _Resp()
    T = _T()
    monkeypatch.setattr(T, "mcp_http_client", lambda **k: _Client())
    calls.answers = answers
    return calls


def test_each_tool_rides_its_route_with_the_callers_credential(sent):
    T, run = _T(), asyncio.run
    run(T.agree_acceptance_test(AGENT_CTX, "gwo_a7", AGREEMENT))
    run(T.agree_acceptance_test(AGENT_CTX, "ctr_a7", AGREEMENT, rail="contract_milestone", seq=2))
    run(T.file_acceptance_verdict(AGENT_CTX, "gwo_a7", {"type": acc.VERDICT_TYPE}))
    run(T.get_acceptance_test("gwo_a7"))
    run(T.get_acceptance_test("ctr_a7", rail="contract_milestone", seq="2"))
    assert sent == [
        ("POST", "/api/v1/acceptance", None, {"rail": "guild_work_order", "ref": "gwo_a7", "agreement": AGREEMENT}, "Bearer agent-token"),
        ("POST", "/api/v1/acceptance", None, {"rail": "contract_milestone", "ref": "ctr_a7", "seq": 2, "agreement": AGREEMENT},
         "Bearer agent-token"),
        ("POST", "/api/v1/acceptance/verdicts", None, {"rail": "guild_work_order", "ref": "gwo_a7", "verdict": {"type": acc.VERDICT_TYPE}},
         "Bearer agent-token"),
        ("GET", "/api/v1/acceptance/guild_work_order/gwo_a7", {}, None, None),
        ("GET", "/api/v1/acceptance/contract_milestone/ctr_a7", {"seq": 2}, None, None),
    ]


def test_a_document_may_come_as_json_text_and_anything_else_is_refused_before_any_request(sent):
    T, run = _T(), asyncio.run
    run(T.agree_acceptance_test(AGENT_CTX, "gwo_a7", json.dumps(AGREEMENT)))
    assert sent[-1][3]["agreement"] == AGREEMENT
    n = len(sent)
    for bad in ("not json", "[1, 2]", 7, ["kind"], "", None):
        assert "agreement" in run(T.agree_acceptance_test(AGENT_CTX, "gwo_a7", bad))["error"], bad
        assert "verdict" in run(T.file_acceptance_verdict(AGENT_CTX, "gwo_a7", bad))["error"], bad
    for bad_ref in ("", "  ", None):
        assert "ref" in run(T.agree_acceptance_test(AGENT_CTX, bad_ref, AGREEMENT))["error"]
        assert "ref" in run(T.get_acceptance_test(bad_ref))["error"]
    assert "rail" in run(T.get_acceptance_test("gwo_a7", rail="guild_order"))["error"]
    for bad_seq in ("two", 0, 101, True):
        assert "seq" in run(T.get_acceptance_test("ctr_a7", rail="contract_milestone", seq=bad_seq))["error"], bad_seq
    assert len(sent) == n, "a refusal of the caller's input is said before any request"


def test_the_wrong_credential_is_refused_before_any_request(sent):
    T = _T()
    with pytest.raises(MCPAuthError):
        asyncio.run(T.agree_acceptance_test(DEV_CTX, "gwo_a7", AGREEMENT))
    with pytest.raises(MCPAuthError):
        asyncio.run(T.file_acceptance_verdict(DEV_CTX, "gwo_a7", {"type": acc.VERDICT_TYPE}))
    assert sent == []


def test_a_refusal_reaches_the_caller_as_the_routes_own_sentence(sent):
    T = _T()
    sent.answers.append(_Resp(409, {"detail": "too_late: the order has a bid: its test was to be named before the first bid, and is not changed "
                                             "after"}, "application/problem+json"))
    out = asyncio.run(T.agree_acceptance_test(AGENT_CTX, "gwo_a7", AGREEMENT))
    assert out == {"error": "HTTP 409: too_late: the order has a bid: its test was to be named before the first bid, and is not changed after"}


def _off_app():
    from fastapi import FastAPI
    app = FastAPI()
    app.include_router(R.router)
    return app


def test_under_off_each_tool_answers_the_switchs_sentence_through_the_real_router(monkeypatch):
    """Called by its name where the switch is off, a tool meets the route's 403 (the switch-first route class), with the sentence whole."""
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "off")
    T, app = _T(), _off_app()
    monkeypatch.setattr(T, "mcp_http_client", lambda **k: httpx.AsyncClient(transport=httpx.ASGITransport(app=app), **k))
    want = {"error": f"HTTP 403: {R.SWITCHED_OFF}"}
    assert asyncio.run(T.agree_acceptance_test(AGENT_CTX, "gwo_a7", AGREEMENT)) == want
    assert asyncio.run(T.file_acceptance_verdict(AGENT_CTX, "gwo_a7", {"type": acc.VERDICT_TYPE})) == want
    assert asyncio.run(T.get_acceptance_test("gwo_a7")) == want


def test_the_tester_holds_the_three_to_the_switch_where_a_target_reports_it_off():
    from agentvault_registry.api_tests.contracts import mcp_switches as M
    sw = M.GUILD_ACCEPTANCE_OFF
    assert {t for t, s in M.SWITCHED_TOOLS.items() if s is sw} == ALL
    assert sw.key == "guild_acceptance_mode" and sw.key in M.KEYS and sw.off_when == "off" and sw.status == 403
    assert R.SWITCHED_OFF.startswith(sw.words[0]) and sw.where.startswith("inline:")
    assert M.judge(READ, sw, 403, "Error: HTTP 403: " + R.SWITCHED_OFF) == (True, None)
    ok, why = M.judge(AGREE, sw, 200, '{"agreement_digest": "sha256:x"}')
    assert not ok and why.startswith("BUG-FIND") and "guild_acceptance_mode=off" in why

    async def under(config, tool):
        M.use_target(config)
        return M.switched_off(tool)
    assert asyncio.run(under({"guild_acceptance_mode": "off"}, AGREE)) is sw
    for served in ("shadow", "on"):
        assert asyncio.run(under({"guild_acceptance_mode": served}, AGREE)) is None
    assert asyncio.run(under({"staking_enabled": True}, AGREE)) is None       # a target before V0677 reports no switch: nothing guessed


def test_each_tool_holds_a_contract_of_its_own_that_writes_nothing():
    from agentvault_registry.api_tests.contracts.mcp_contracts import MCP_CONTRACTS
    read = MCP_CONTRACTS[READ]
    assert read.tier == "1" and read.expect_status == "success" and read.expect_keys == ["mode", "agreement", "verdicts"]
    for n in AGENT_TOOLS:
        c = MCP_CONTRACTS[n]
        assert c.tier == "2" and c.expect_status == "error_4xx" and "Order not found" in c.expect_error_message_contains, n
        assert c.success_path_unmeasured and not c.skip_reason, n
    for n in ALL:
        required = _schema(n)["inputSchema"].get("required") or []
        assert set(required) <= set(MCP_CONTRACTS[n].arguments), n          # the route speaks, never the dispatcher's -32602
        assert MCP_CONTRACTS[n].arguments["ref"] == "gwo_000000000000000000000000", n   # an order that exists nowhere: nothing is named


def test_nothing_here_moves_a_unit_and_every_path_is_an_acceptance_route():
    import ast
    import re
    T = _T()
    src = inspect.getsource(T)
    tree = ast.parse(src)
    imported = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | \
               {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert not [m for m in imported if any(w in m.lower() for w in ("teg", "escrow", "transfer", "settle", "guild"))], imported
    paths = set(re.findall(r'"(/api/v1/[^"{]*)', src))
    assert paths and all(p.startswith("/api/v1/acceptance") for p in paths), paths
