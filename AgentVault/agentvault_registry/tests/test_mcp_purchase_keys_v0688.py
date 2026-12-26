"""V0688 88-LN: both MCP tools that buy a template send an Idempotency-Key, one for the one act.

An organization's approval of a purchase releases one act, named by the Idempotency-Key the call carries (services/pack_rules.hold_payment), so a
purchase from a tool that sent none was held for approval and then could not be released. The key names the act: this agent buys this template. A
retry after a lost answer sends the same key (the route's record finishes it), another agent or another template sends another.
"""
from __future__ import annotations

import asyncio

import httpx

from agentvault_registry.mcp import tools_agent, tools_developer
from agentvault_registry.mcp.auth_bridge import MCPAuthContext
from tests._agent_names import some

TEMPLATE = "3f0c2c52-7a7c-4a52-9d36-0a1b2c3d4e5f"


def seen(module, monkeypatch):
    sent = []

    def answer(request):
        sent.append(request)
        return httpx.Response(200, json={"ok": True})
    real = httpx.AsyncClient
    monkeypatch.setattr(module, "mcp_http_client", lambda **_: real(transport=httpx.MockTransport(answer)))
    return sent


def pipeline(monkeypatch, template=TEMPLATE, buyer="did:x:buyer", dev=7):
    sent = seen(tools_developer, monkeypatch)
    auth = MCPAuthContext(auth_type="developer", developer_id=dev, raw_token="t")
    asyncio.run(tools_developer.purchase_pipeline_template(auth, template, buyer))
    return sent[0]


def contract(monkeypatch, template=TEMPLATE, agent=None):
    sent = seen(tools_agent, monkeypatch)
    auth = MCPAuthContext(auth_type="agent", agent_did=agent or "did:x:agent-1", agent_id=1, raw_token="t")
    asyncio.run(tools_agent.purchase_contract_template(auth, template))
    return sent[0]


def test_the_pipeline_purchase_carries_the_key_of_its_act_and_a_retry_carries_the_same(monkeypatch):
    first, again = pipeline(monkeypatch), pipeline(monkeypatch)
    assert first.headers["idempotency-key"] == f"mcp:dev7:ptpl:{TEMPLATE}:did:x:buyer" == again.headers["idempotency-key"]
    assert first.headers["authorization"] == "Bearer t" and first.url.path == f"/api/v1/pipeline-templates/{TEMPLATE}/purchase"
    assert pipeline(monkeypatch, buyer="did:x:other").headers["idempotency-key"] != first.headers["idempotency-key"]
    assert pipeline(monkeypatch, dev=8).headers["idempotency-key"] != first.headers["idempotency-key"]
    assert pipeline(monkeypatch, template="another").headers["idempotency-key"] != first.headers["idempotency-key"]


def test_the_contract_purchase_carries_the_key_of_its_act_and_a_retry_carries_the_same(monkeypatch):
    first, again = contract(monkeypatch), contract(monkeypatch)
    assert first.headers["idempotency-key"] == f"mcp:did:x:agent-1:ctpl:{TEMPLATE}" == again.headers["idempotency-key"]
    assert first.url.path == f"/api/v1/contracts/templates/{TEMPLATE}/purchase"
    assert contract(monkeypatch, agent=some()).headers["idempotency-key"] != first.headers["idempotency-key"]
    assert contract(monkeypatch, template="another").headers["idempotency-key"] != first.headers["idempotency-key"]


def test_the_other_tools_of_the_developer_helper_send_no_key_they_never_had(monkeypatch):
    sent = seen(tools_developer, monkeypatch)
    auth = MCPAuthContext(auth_type="developer", developer_id=7, raw_token="t")
    asyncio.run(tools_developer.clone_agent(auth, "did:x:a"))
    assert "idempotency-key" not in sent[0].headers
