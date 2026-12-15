"""V0685 85-MD: the dispute MCP tool cites attestations.

POST /api/v1/disputes/ takes `attestation_ids` (at most 20 UUID strings, stored on the dispute as the attestations the
complainant cites for the defendant), and theprotocol_submitDispute did not: an agent filing through MCP could not cite one.
The tool's schema declares the optional list with the route's own bound and the tool passes it through; the tester's contract
for the tool sends it. RED on 94ea0b5d6: the schema has no such property and the tool takes no such argument.
"""
import json

import pytest
from pydantic import ValidationError

from agentvault_registry.api_tests.contracts import mcp_contracts as C
from agentvault_registry.mcp import tools_developer as td
from agentvault_registry.mcp.arguments import argument_problems
from agentvault_registry.mcp.auth_bridge import MCPAuthContext
from agentvault_registry.routers import disputes as route

ME = "did:theprotocol:md-complainant"
THEM = "did:theprotocol:md-defendant"
A1, A2 = "7f9d3c1e-1b0a-4d2e-9a55-0c1f4a6b8d10", "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"


class _Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body
        self.text = json.dumps(body)
        self.headers = {"content-type": "application/json"}

    def json(self):
        return self._body


def _fake_httpx(monkeypatch, filed=(201, {"id": 7, "status": "OPEN", "created_at": "2026-12-13T08:00:00Z"})):
    posts = []

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None):
            posts.append((url, json))
            if url.endswith("/api/v1/disputes/"):
                return _Resp(*filed)
            raise AssertionError(f"unexpected POST {url}")

    monkeypatch.setattr(td.httpx, "AsyncClient", _Client)
    return posts


def _auth():
    return MCPAuthContext(auth_type="agent", agent_did=ME, raw_token="t")


def _schema():
    return next(s for s in td.DEVELOPER_TOOL_SCHEMAS if s["name"] == "theprotocol_submitDispute")["inputSchema"]


async def test_the_cited_attestations_reach_the_route_as_given(monkeypatch):
    posts = _fake_httpx(monkeypatch)
    out = await td.submit_dispute(_auth(), defendant_did=THEM, attestation_ids=[A1, A2])
    assert out["dispute_id"] == 7 and "error" not in out
    assert posts == [(posts[0][0], {"defendant_did": THEM, "attestation_ids": [A1, A2]})]
    assert posts[0][0].endswith("/api/v1/disputes/")


async def test_without_the_list_the_body_is_what_it_was(monkeypatch):
    posts = _fake_httpx(monkeypatch)
    await td.submit_dispute(_auth(), defendant_did=THEM)
    assert posts[0][1] == {"defendant_did": THEM}


async def test_an_empty_list_is_passed_as_given(monkeypatch):
    posts = _fake_httpx(monkeypatch)
    await td.submit_dispute(_auth(), defendant_did=THEM, attestation_ids=[])
    assert posts[0][1] == {"defendant_did": THEM, "attestation_ids": []}


async def test_the_list_rides_with_the_claim_and_the_description_which_keep_their_own_paths(monkeypatch):
    posts = _fake_httpx(monkeypatch)
    await td.submit_dispute(_auth(), defendant_did=THEM, amount_claimed="12.5", attestation_ids=[A1])
    assert posts[0][1] == {"defendant_did": THEM, "amount_claimed": "12.5", "attestation_ids": [A1]}


async def test_the_routes_refusal_of_the_list_comes_back_as_the_tools_error(monkeypatch):
    _fake_httpx(monkeypatch, filed=(422, {"detail": [{"loc": ["body", "attestation_ids"], "msg": "List should have at most 20 items"}]}))
    out = await td.submit_dispute(_auth(), defendant_did=THEM, attestation_ids=[A1] * 21)
    assert "error" in out and "HTTP 422" in out["error"] and "20 items" in out["error"]


def test_the_schema_declares_an_optional_list_of_strings():
    spec = _schema()["properties"]["attestation_ids"]
    assert spec["type"] == "array" and spec["items"] == {"type": "string"}
    assert "attestation_ids" not in _schema()["required"]


def test_the_schemas_bound_is_the_routes_own_bound():
    """The route's field is `attestation_ids: Optional[List[str]] = Field(max_length=20)`: read the bound from the route, not from here."""
    route_bound = route.DisputeCreate.model_fields["attestation_ids"].metadata[0].max_length
    assert _schema()["properties"]["attestation_ids"]["maxItems"] == route_bound == 20
    ok = route.DisputeCreate(defendant_did=THEM, attestation_ids=[A1] * route_bound)
    assert len(ok.attestation_ids) == 20
    with pytest.raises(ValidationError):
        route.DisputeCreate(defendant_did=THEM, attestation_ids=[A1] * (route_bound + 1))


def test_the_argument_gate_takes_a_list_of_ids_and_refuses_a_number():
    assert argument_problems(_schema(), {"defendant_did": THEM, "attestation_ids": [A1, A2]}) == []
    assert argument_problems(_schema(), {"defendant_did": THEM, "attestation_ids": 7})


def test_every_property_the_tool_takes_is_in_its_schema():
    import inspect
    params = set(inspect.signature(td.submit_dispute).parameters) - {"auth"}
    assert params == set(_schema()["properties"])


def test_the_testers_contract_sends_the_list_and_the_schema_declares_what_it_sends():
    contract = C.MCP_CONTRACTS["theprotocol_submitDispute"]
    assert contract.arguments["attestation_ids"] == ["00000000-0000-4000-8000-000000000000"]
    declared = set(_schema()["properties"]) | {"agent_jwt"}
    assert set(contract.arguments) <= declared


def test_the_testers_lifecycle_probe_sends_the_list_to_the_route_that_refuses_the_defendant():
    import inspect
    from agentvault_registry.api_tests.contracts import mcp_lifecycles as L
    src = inspect.getsource(L.lifecycle_dispute_paths)
    probe = src[src.index('"theprotocol_submitDispute"'):src.index("'a defendant no registry knows'")]
    assert '"attestation_ids": ["00000000-0000-4000-8000-000000000000"]' in probe
