"""V0692 92-CN points 2 and 3: two tools pass everything their route takes, and two routes get a tool."""
from __future__ import annotations

import asyncio
import inspect

import httpx
import pytest
from fastapi.params import Query as QueryInfo

from agentvault_registry.mcp import (money_answer, server, server_admin, tool_metadata, tools_admin, tools_developer,
                                     tools_discovery)
from agentvault_registry.routers import admin_cicd

DID = "did:theprotocol:someone/else"
CID = "ctr_0123456789abcdef01234567"


def _schema(schemas, name):
    return next(s for s in schemas if s.get("name") == name)


def test_the_audit_tool_takes_every_filter_of_its_route(monkeypatch):
    route = {n for n, p in inspect.signature(admin_cicd.list_audit_logs).parameters.items() if isinstance(p.default, QueryInfo)}
    assert {"action", "actor_id", "target_id", "severity"} <= route
    takes = set(_schema(server_admin.ADMIN_TOOL_SCHEMAS, "theprotocol_getAdminAuditLogs")["inputSchema"]["properties"])
    assert route - takes == set()
    sent = {}

    async def _get(auth, path, params=None):
        sent.update(params or {})
        return {}
    monkeypatch.setattr(tools_admin, "_admin_get", _get)
    asyncio.run(tools_admin.get_admin_audit_logs(None, action="developer.", actor_id="7", target_id="9", severity="high"))
    assert {k: sent.get(k) for k in ("action", "actor_id", "target_id", "severity")} == {
        "action": "developer.", "actor_id": "7", "target_id": "9", "severity": "high"}


def test_the_builder_tool_says_that_nothing_is_stored():
    said = _schema(tools_developer.DEVELOPER_TOOL_SCHEMAS, "theprotocol_agentBuilderGenerateTemplate")["description"]
    assert "stores nothing" in said and "ZIP" in said


class _Answer:
    def __init__(self, status, body):
        self.status_code, self._body, self.text, self.headers = status, body, str(body), {}

    def json(self):
        return self._body


class _Client:
    def __init__(self, sent, answer):
        self.sent, self.answer = sent, answer

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, url, **k):
        self.sent.append(("GET", url, k.get("params")))
        return self.answer

    async def post(self, url, **k):
        self.sent.append(("POST", url, k.get("json")))
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer


def test_an_agents_evaluation_results_are_read_from_their_route(monkeypatch):
    sent, body = [], {"agent_did": DID, "results": []}
    monkeypatch.setattr(tools_discovery, "mcp_http_client", lambda **k: _Client(sent, _Answer(200, body)))
    assert asyncio.run(server.TOOL_DISPATCH["theprotocol_getAgentEvalResults"](DID, limit=500)) == body
    (method, url, params), = sent
    assert url.endswith("/api/v1/evals/agents/did:theprotocol:someone%2Felse/results") and params == {"limit": 100}, url
    monkeypatch.setattr(tools_discovery, "mcp_http_client", lambda **k: _Client(sent, _Answer(503, {"detail": "not now"})))
    assert "not now" in asyncio.run(tools_discovery.get_agent_eval_results(DID))["error"]
    assert tool_metadata.derive_annotations("theprotocol_getAgentEvalResults")["readOnlyHint"] is True


def _as_admin(monkeypatch, answer):
    sent = []
    monkeypatch.setattr(tools_admin, "require_admin_auth", lambda auth: None)
    monkeypatch.setattr(tools_admin, "_get_effective_jwt", lambda auth: "jwt")
    monkeypatch.setattr(tools_admin.httpx, "AsyncClient", lambda **k: _Client(sent, answer))
    return sent


def test_the_resolve_tool_sends_the_split_to_the_route(monkeypatch):
    sent = _as_admin(monkeypatch, _Answer(200, {"ok": True, "status": "completed"}))
    tool = server_admin.ADMIN_TOOL_DISPATCH["theprotocol_adminResolveContract"]
    assert asyncio.run(tool(None, CID, 40, note="half done"))["status"] == "completed"
    (method, url, body), = sent
    assert url.endswith(f"/api/v1/admin/contracts/{CID}/resolve") and body == {"provider_pct": 40, "note": "half done"}
    assert tool_metadata.derive_annotations("theprotocol_adminResolveContract")["destructiveHint"] is True


def test_a_refusal_of_the_resolve_comes_word_for_word(monkeypatch):
    _as_admin(monkeypatch, _Answer(409, {"detail": "Contract is completed, not disputed"}))
    said = asyncio.run(tools_admin.admin_resolve_contract(None, CID, 0))["error"]
    assert "Contract is completed, not disputed" in said, said


def test_a_resolve_whose_answer_is_lost_is_not_called_failed(monkeypatch):
    assert money_answer.moves_units("POST", f"/api/v1/admin/contracts/{CID}/resolve")
    _as_admin(monkeypatch, httpx.ReadTimeout("too slow"))
    said = asyncio.run(tools_admin.admin_resolve_contract(None, CID, 100))["error"]
    assert money_answer.NOT_KNOWN in said, said
