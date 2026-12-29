"""90-MY: the tool an agent asks before it acts, what a refusal over a limit names, the mandate a payment is made under, the
key that keeps a payment from being made twice, and that every tool's parameters stand in its schema."""
from __future__ import annotations

import asyncio
import contextlib
import inspect
import json

import httpx
import pytest

from agentvault_registry import security
from agentvault_registry.mcp import auth_bridge, refusal, server, server_admin, tool_metadata, tools_admin
from agentvault_registry.mcp import tools_agent as ta
from agentvault_registry.services import pack_rules

DID = "did:theprotocol:11111111-2222-4333-8444-555555555555"
OTHER = "did:theprotocol:99999999-2222-4333-8444-555555555555"
READING = {"agent_did": DID, "mode": "enforce", "can_send_now": 5.0, "not_known": [],
           "summary": "You can send up to 5 AVT at a time."}


def agent():
    return auth_bridge.MCPAuthContext(auth_type="agent", agent_did=DID, agent_id=7, raw_token="t-agent")


def person():
    return auth_bridge.MCPAuthContext(auth_type="developer", developer_id=6, raw_token="t-person")


@pytest.fixture()
def registry(monkeypatch):
    """What the registry answers a tool's own call: set `answer`; `calls` keeps what was asked."""
    state = {"answer": (200, READING), "calls": []}

    def _handler(request):
        state["calls"].append(request)
        code, body = state["answer"]
        return httpx.Response(code, json=body)

    monkeypatch.setattr(ta, "mcp_http_client", lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(_handler)))

    @contextlib.asynccontextmanager
    async def _db():
        yield None
    monkeypatch.setattr(server, "get_db_context", _db)
    return state


def call(monkeypatch, tool, ctx, **args):
    async def _who(token, db):
        return ctx
    monkeypatch.setattr(server, "authenticate_mcp_token", _who)

    async def go():
        payload, _ = await server._handle_tools_call(tool, args, ctx.raw_token)
        return payload
    return asyncio.run(go())


def said(payload):
    return payload["content"][0]["text"]


def schema(name):
    return next(t for t in server.ALL_TOOL_SCHEMAS if t["name"] == name)["inputSchema"]["properties"]


# ── the tool ──────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_sentence_is_the_first_line_and_the_fields_follow(registry, monkeypatch):
    payload = call(monkeypatch, "theprotocol_whatMayIDo", agent())
    assert payload["isError"] is False
    first, blank, rest = said(payload).split("\n", 2)
    assert (first, blank) == ("You can send up to 5 AVT at a time.", "")
    assert json.loads(rest) == payload["structuredContent"] == READING and list(payload["structuredContent"])[0] == "summary"
    (request,) = registry["calls"]
    assert (request.method, request.url.path) == ("GET", "/api/v1/agents/me/authz")
    assert request.headers["authorization"] == "Bearer t-agent"


def test_a_person_is_told_whose_tool_it_is(registry, monkeypatch):
    payload = call(monkeypatch, "theprotocol_whatMayIDo", person())
    assert payload["isError"] is True and "answers for an agent" in said(payload)
    assert "theprotocol_getMyDeveloperTegSummary" in said(payload) and registry["calls"] == []
    assert "theprotocol_getMyDeveloperTegSummary" in server.TOOL_DISPATCH, "the tool the sentence names exists"


def test_a_refusal_of_the_route_is_passed_on(registry, monkeypatch):
    registry["answer"] = (403, {"detail": "This agent is stopped."})
    payload = call(monkeypatch, "theprotocol_whatMayIDo", agent())
    assert payload["isError"] is True and "This agent is stopped." in said(payload)


def test_it_reads_and_says_so():
    assert tool_metadata.derive_annotations("theprotocol_whatMayIDo")["readOnlyHint"] is True
    description = next(t for t in server.ALL_TOOL_SCHEMAS if t["name"] == "theprotocol_whatMayIDo")["description"]
    assert "a reading, not a promise" in description


# ── a refusal over a limit ────────────────────────────────────────────────────────────────────────────────────────

GATE_SAYS = [
    "Agent spend policy violation: per_tx_cap_exceeded",
    "Org spend ceiling exceeded: 9 > 6",
    "Capability caveat violation: budget",
    "Delegation caveat violation: amount 9 exceeds max_per_tx 5",
    "This agent spends from did:x, and that wallet could not settle this payment: its own spend policy refuses it (x).",
    "This agent may pay only the receivers its owner named, and this payment has none yet.",
    "this payment is held: Org's compliance pack 'board' asks for an approval at or above 40 AVT, and one is waited for",
    "this payment is at or above Org's compliance pack 'board''s approval threshold, 40 AVT: a permit's holder asks for none",
]


@pytest.mark.parametrize("sentence", GATE_SAYS)
def test_a_payment_refused_over_a_limit_names_the_tool(registry, monkeypatch, sentence):
    registry["answer"] = (403, {"detail": sentence})
    payload = call(monkeypatch, "theprotocol_authorizePayment", agent(), target_agent_did=OTHER, amount="9")
    text = said(payload)
    assert payload["isError"] is True and sentence[:40] in text, text
    assert text.count(refusal.ASK_WHAT_MAY_I) == 1 and ".." not in text.replace("...", ""), text


def test_another_refusal_is_left_as_it_is(registry, monkeypatch):
    registry["answer"] = (403, {"detail": "The payee has no reputation bond."})
    payload = call(monkeypatch, "theprotocol_authorizePayment", agent(), target_agent_did=OTHER, amount="9")
    assert payload["isError"] is True and "whatMayIDo" not in said(payload)
    assert refusal.names_the_limits({"a": 1}) == {"a": 1} and refusal.names_the_limits(None) is None
    once = refusal.names_the_limits("Org spend ceiling exceeded: 9 > 6")
    assert refusal.names_the_limits(once) == once


def test_the_sentences_are_the_gates_own():
    """A gate that words a refusal anew turns this red, so that the tool stays named."""
    source = inspect.getsource(security) + inspect.getsource(pack_rules)
    assert [s for s in refusal.LIMIT_REFUSALS if s not in source] == []


# ── the mandate, and the key against paying twice ─────────────────────────────────────────────────────────────────

def test_a_payment_names_the_mandate_it_is_made_under(registry, monkeypatch):
    registry["answer"] = (201, {"token": "apt_x"})
    call(monkeypatch, "theprotocol_authorizePayment", agent(), target_agent_did=OTHER, amount="1")
    call(monkeypatch, "theprotocol_authorizePayment", agent(), target_agent_did=OTHER, amount="1", mandate_id="mnd_abc")
    without, under = registry["calls"]
    assert "x-liability-mandate" not in without.headers and under.headers["x-liability-mandate"] == "mnd_abc"
    assert schema("theprotocol_authorizePayment")["mandate_id"]["type"] == "string"


@pytest.mark.parametrize("name", ta.IDEMPOTENT_MONEY_TOOLS)
def test_every_money_tool_says_how_long_its_key_holds(name):
    words = schema(name)["idempotency_key"]["description"]
    assert "within 24 hours the same key never pays twice" in words and "after that it is a new payment" in words, words


# ── every parameter a tool takes stands in its schema ─────────────────────────────────────────────────────────────

# hidden on purpose; each entry has to stay true, or the test says which one is stale
NOT_OFFERED = {
    "theprotocol_createWebhook": {"description"},       # a webhook stores no description: accepted and never sent
    "theprotocol_updateWebhook": {"description"},
    "theprotocol_waitForMe": {"_clock", "_sleep"},      # the tests' own clock
    "theprotocol_guildOrgPost": {"test"},               # in the schema only where agreed tests are served
    "theprotocol_executeTutorial": {"tutorial_id", "args"},      # an old shape, refused by name
}


def _not_offered(dispatch, schemas, with_auth):
    props = {t["name"]: (t.get("inputSchema") or {}).get("properties") or {} for t in schemas}
    found = {}
    for name, fn in dispatch.items():
        params = list(inspect.signature(fn).parameters.values())
        if with_auth(name) and params:
            params = params[1:]
        lacking = {p.name for p in params
                   if p.kind not in (p.VAR_KEYWORD, p.VAR_POSITIONAL) and p.name not in props.get(name, {})}
        if lacking:
            found[name] = lacking
    return found


def test_every_parameter_a_tool_takes_stands_in_its_schema():
    public = _not_offered(server.TOOL_DISPATCH, server.ALL_TOOL_SCHEMAS, lambda n: n in server.AUTH_REQUIRED_TOOLS)
    admin = _not_offered(server_admin.ADMIN_TOOL_DISPATCH, server_admin.ADMIN_TOOL_SCHEMAS,
                         lambda n: next(iter(inspect.signature(server_admin.ADMIN_TOOL_DISPATCH[n]).parameters), "") == "auth")
    found = {**public, **admin}
    assert found == NOT_OFFERED, {k: found.get(k) for k in set(found) ^ set(NOT_OFFERED) | {
        k for k in set(found) & set(NOT_OFFERED) if found[k] != NOT_OFFERED[k]}}


def test_the_simulations_open_parameters_are_the_listed_ones():
    offered = next(t for t in server_admin.ADMIN_TOOL_SCHEMAS
                   if t["name"] == "theprotocol_startSimulation")["inputSchema"]["properties"]
    assert set(tools_admin.SIM_START_FIELDS) <= set(offered)
