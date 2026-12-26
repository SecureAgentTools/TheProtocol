"""V0688 88-LN: the MCP bridge, routers/utils.py and the MCP import, clone and restore tools meet a kept account as the rest of the registry does.

A row the registry keeps for itself speaks only with the token the registry made for an act of its own (security.REGISTRY_PRINCIPALS). Every door that
admits an agent token asks security.agent_token_refusal; the two the 87-IM read named, the bridge and routers/utils.py, are run here with a kept account's
token. The five MCP tools that bring an agent in (import, its dry run, a clone, the two restores) send what they are given to the HTTP routes that
tests/test_import_names_v0687_db.py runs over every kind of name, and to no other.
"""
from __future__ import annotations

import asyncio
import inspect
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from agentvault_registry import models, security
from agentvault_registry.mcp import auth_bridge, tools_developer
from agentvault_registry.routers import utils
from tests._agent_names import NAMES, some

GATEWAY = NAMES["an exchange's gateway"]()
TREASURY = NAMES["an organization's treasury"]()
LISTING = NAMES["a listing's treasury"]()


def agent(did):
    return models.Agent(id=7, did=did, client_id="c", hashed_client_secret="h", creator_developer_id=1, status="active")


class Db:
    """what routers/utils reads: one agent by DID"""
    def __init__(self, row):
        self.row = row

    async def execute(self, *a, **k):
        return SimpleNamespace(scalar_one_or_none=lambda: self.row)


def claims_of(row, sub=None):
    return {**security.agent_token_claims(row, **({"act": {"sub": sub, "reason": "test"}} if sub else {})), "did": row.did}


def through_utils(row, sub=None):
    return asyncio.run(utils.get_current_agent(Db(row), claims_of(row, sub)))


@pytest.mark.parametrize("did", [TREASURY, LISTING, GATEWAY], ids=["treasury", "listing", "gateway"])   # the names are made at random: an id made from one is a different test in every process
def test_routers_utils_refuses_a_kept_account_without_the_registrys_own_token(did):
    for sub in (None, "service:canary-hub", "service:a2a-settle"):
        with pytest.raises(HTTPException) as e:
            through_utils(agent(did), sub)
        assert e.value.status_code == 401 and "keeps itself" in e.value.detail, (did, sub)


def test_routers_utils_takes_the_gateway_with_its_own_token_and_no_other_kept_account():
    assert through_utils(agent(GATEWAY), "service:exchange-gateway").did == GATEWAY
    for did in (TREASURY, LISTING):
        with pytest.raises(HTTPException):
            through_utils(agent(did), "service:exchange-gateway")
    assert through_utils(agent(some())).status == "active"


def through_the_bridge(monkeypatch, row, sub=None):
    async def found(db, did):
        return row
    monkeypatch.setattr(auth_bridge.agent_crud, "get_agent_by_did", found)
    token = security.create_access_token(data=claims_of(row, sub))
    return asyncio.run(auth_bridge._authenticate_mcp_token(token, SimpleNamespace()))


@pytest.mark.parametrize("did", [TREASURY, LISTING, GATEWAY], ids=["treasury", "listing", "gateway"])   # the names are made at random: an id made from one is a different test in every process
def test_the_mcp_bridge_takes_a_kept_account_for_no_one_without_the_registrys_own_token(monkeypatch, did):
    for sub in (None, "service:canary-hub", "service:a2a-settle"):
        assert through_the_bridge(monkeypatch, agent(did), sub).auth_type == "anonymous", (did, sub)


def test_the_mcp_bridge_takes_the_gateway_with_its_own_token_and_an_agent_that_signs_in(monkeypatch):
    assert through_the_bridge(monkeypatch, agent(GATEWAY), "service:exchange-gateway").auth_type == "agent"
    assert through_the_bridge(monkeypatch, agent(TREASURY), "service:exchange-gateway").auth_type == "anonymous"
    assert through_the_bridge(monkeypatch, agent(some())).auth_type == "agent"


def test_the_mcp_tools_that_bring_an_agent_in_go_to_the_routes_the_names_tests_run(monkeypatch):
    sent = []

    async def request(auth, method, path, **kw):
        sent.append((method, path.replace("did:x", "SEG")))
        return {}
    monkeypatch.setattr(tools_developer, "_dev_request", request)
    auth = SimpleNamespace(raw_token="t", auth_type="developer")
    asyncio.run(tools_developer.import_agent(auth, {"did": "d"}))
    asyncio.run(tools_developer.validate_agent_import(auth, {"did": "d"}))
    asyncio.run(tools_developer.clone_agent(auth, "did:x"))
    asyncio.run(tools_developer.restore_bundle(auth, "b1"))
    assert sent == [("POST", "/api/v1/agents/import"), ("POST", "/api/v1/agents/import/validate"), ("POST", "/api/v1/agents/SEG/clone"),
                    ("POST", "/api/v1/bundles/b1/restore")]
    assert "/api/v1/bundles/restore-from-upload" in inspect.getsource(tools_developer.restore_from_upload)
