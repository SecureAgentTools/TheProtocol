"""V0690 90-GD: no stars are set for anybody. The doors' own models default to none, and the two MCP tools send none unless they are given.

The payment without stars itself, on Postgres, at the three routes: tests/test_see_before_you_bid_90gd_db.py.
"""
from __future__ import annotations

import asyncio

import pytest
from pydantic import ValidationError

from agentvault_registry.mcp import tools_guild as T
from agentvault_registry.mcp.auth_bridge import MCPAuthContext
from agentvault_registry.routers import guild as G
from agentvault_registry.routers import organizations as O

ORG, OID = "11111111-2222-3333-4444-555555555555", "gwo_0123456789abcdef01234567"
AUTH = MCPAuthContext(auth_type="agent", agent_did="did:theprotocol:eu.test:agent-1", agent_id=1, raw_token="jwt-of-agent-1")


@pytest.mark.parametrize("model", [G.VerifyIn, O.OrgWorkVerifyIn], ids=["the agent's door", "the organization's doors"])
def test_an_accept_without_stars_names_none(model):
    assert model(accept=True).stars is None
    assert model(accept=True, stars=4).stars == 4
    for bad in (0, 6):
        with pytest.raises(ValidationError):
            model(accept=True, stars=bad)


def _sent(monkeypatch, call):
    got = []

    async def post(path, payload, token):
        got.append(payload)
        return {"ok": True}
    monkeypatch.setattr(T, "_guild_post", post)
    asyncio.run(call())
    (payload,), = [got]
    return payload


CALLS = {
    "theprotocol_guildVerify": lambda **kw: T.guild_verify(AUTH, OID, True, **kw),
    "theprotocol_guildOrgVerify": lambda **kw: T.guild_org_verify(AUTH, ORG, OID, True, **kw),
}


@pytest.mark.parametrize("tool", sorted(CALLS))
def test_the_tool_sends_stars_only_when_they_are_given(monkeypatch, tool):
    payload = _sent(monkeypatch, CALLS[tool])
    assert payload["accept"] is True and "stars" not in payload, payload
    assert G.VerifyIn(**payload).stars is None
    assert _sent(monkeypatch, lambda: CALLS[tool](stars=4))["stars"] == 4


@pytest.mark.parametrize("tool", sorted(CALLS))
def test_the_tools_schema_sets_no_star_and_says_what_leaving_it_out_does(tool):
    stars = next(s for s in T.GUILD_TOOL_SCHEMAS if s["name"] == tool)["inputSchema"]["properties"]["stars"]
    assert "default" not in stars and (stars["minimum"], stars["maximum"]) == (1, 5)
    assert stars["description"] == "1 to 5 rates the work. Leave it out and the worker is paid, but not rated, and gets no work credential."


@pytest.mark.parametrize("tool", sorted(CALLS))
def test_a_zero_is_not_turned_into_one_star(monkeypatch, tool):
    payload = _sent(monkeypatch, lambda: CALLS[tool](stars=0))
    assert payload.get("stars") == 0, payload
    with pytest.raises(ValidationError):
        G.VerifyIn(**payload)
