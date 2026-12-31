"""V0691 91-CH: the agent tools of a round of changes send their routes' own requests (the organization's two are held in
test_mcp_guild_org_door_v0669)."""
import asyncio

import pytest

from agentvault_registry.mcp import tools_agent as A
from agentvault_registry.mcp import tools_guild as G
from agentvault_registry.mcp.auth_bridge import MCPAuthContext
from agentvault_registry.services import work_steps

OID, CID, UNTIL = "gwo_0123456789abcdef01234567", "ctr_0123456789abcdef01234567", "2027-01-05T18:00:00Z"


def _auth():
    return MCPAuthContext(auth_type="agent", agent_did="did:theprotocol:eu.test:agent-1", agent_id=1, raw_token="jwt-of-agent-1")


@pytest.fixture
def sent(monkeypatch):
    calls = []

    async def _guild_post(path, payload, token):
        calls.append((path, payload))
        return {"ok": True}

    async def _agent_post(auth, path, json_body=None, **kw):
        calls.append((path, json_body))
        return {"ok": True}

    async def _ref(auth, contract_id, op):
        return contract_id
    monkeypatch.setattr(G, "_guild_post", _guild_post)
    monkeypatch.setattr(A, "_agent_post", _agent_post)
    monkeypatch.setattr(A, "_contract_ref", _ref)
    return calls


def test_the_three_guild_tools_send_their_routes_requests(sent):
    asyncio.run(G.guild_ask_changes(_auth(), order_id=OID, words="Name the sources.", until=UNTIL, delivery=2))
    asyncio.run(G.guild_changes_stay(_auth(), order_id=OID))
    asyncio.run(G.guild_more_time(_auth(), order_id=OID, until=UNTIL))
    base = f"/api/v1/guild/orders/{OID}"
    assert sent == [(base + "/changes", {"words": "Name the sources.", "until": UNTIL, "delivery": 2}), (base + "/changes/stays", {}),
                    (base + "/more-time", {"until": UNTIL})]
    assert work_steps.ChangesIn(**sent[0][1]).delivery == 2 and work_steps.UntilIn(**sent[2][1])


def test_the_three_contract_tools_send_their_routes_requests(sent):
    asyncio.run(A.ask_contract_changes(_auth(), contract_id=CID, seq=2, words="Add the totals.", until=UNTIL))
    asyncio.run(A.contract_changes_stay(_auth(), contract_id=CID, seq=2))
    asyncio.run(A.contract_more_time(_auth(), contract_id=CID, seq=2, until=UNTIL))
    base = f"/api/v1/contracts/v2/{CID}/milestones/2"
    assert sent == [(base + "/changes", {"words": "Add the totals.", "until": UNTIL}), (base + "/changes/stays", None),
                    (base + "/more-time", {"until": UNTIL})]


def test_a_missing_argument_is_refused_before_any_request(sent):
    for call in (G.guild_ask_changes(_auth(), order_id=OID, until=UNTIL), G.guild_more_time(_auth(), order_id=OID),
                 G.guild_changes_stay(_auth(), order_id=""), A.ask_contract_changes(_auth(), contract_id=CID, seq=1, words="w"),
                 A.contract_more_time(_auth(), contract_id=CID, seq=1), A.contract_changes_stay(_auth(), contract_id="", seq=1)):
        assert "required" in asyncio.run(call)["error"]
    assert sent == []


def test_each_request_names_a_route_the_registry_has():
    from agentvault_registry.routers import contracts_v2, guild
    paths = {r.path for r in list(guild.router.routes) + list(contracts_v2.router.routes)}
    for tail in ("changes", "changes/stays", "more-time"):
        assert f"/api/v1/guild/orders/{{oid}}/{tail}" in paths
        assert f"/api/v1/contracts/v2/{{cid}}/milestones/{{seq}}/{tail}" in paths or f"/{{cid}}/milestones/{{seq}}/{tail}" in paths
