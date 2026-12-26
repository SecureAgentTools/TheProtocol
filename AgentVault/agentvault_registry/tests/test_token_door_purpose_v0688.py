"""V0688 88-LN point 4: the registry's one door to a ledger token says what the token is for.

An account the registry keeps for itself (an organization's or a listing's treasury, the exchange's gateway) is given a token only for
reading its balance or for an act of the registry's own. A door that says neither is refused for such an account, so a door added
later cannot reach one by forgetting to ask; V0687 asked at five doors by themselves. An agent and a developer's account are unchanged.
"""
import ast
import pathlib

import pytest
from fastapi import HTTPException

from agentvault_registry.routers import teg_integration as ti

SRC = pathlib.Path(ti.__file__).resolve().parents[1]
ORG_TREASURY = "did:theprotocol:orgtreasury-meridian"
LISTING_TREASURY = "did:theprotocol:org-mrd-treasury"
GATEWAY = "did:theprotocol:agora-gateway"
AGENT = "did:theprotocol:eu.theprotocol.cloud:7f3e2c1a-0000-4000-8000-000000000001"


class _Answer:
    status_code = 200

    def json(self):
        return {"access_token": "teg-token", "expires_in": 900}


class _Client:
    asked = []

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, json=None, timeout=None):
        _Client.asked.append(json["agent_id"])
        return _Answer()


@pytest.fixture(autouse=True)
def _door(monkeypatch):
    ti._teg_token_cache.clear()
    _Client.asked = []
    monkeypatch.setattr(ti.httpx, "AsyncClient", _Client)
    yield
    ti._teg_token_cache.clear()


async def test_a_kept_account_is_given_no_token_for_a_door_that_says_nothing():
    for did in (ORG_TREASURY, LISTING_TREASURY, GATEWAY):
        with pytest.raises(HTTPException) as e:
            await ti.get_teg_token_for_agent(1, did)
        assert e.value.status_code == 403 and "keeps itself" in e.value.detail, did
    assert _Client.asked == []


async def test_a_kept_account_is_given_a_token_to_read_its_balance_and_for_an_act_of_the_registry():
    assert await ti.get_teg_token_for_agent(1, ORG_TREASURY, purpose=ti.TOKEN_FOR_BALANCE) == "teg-token"
    assert await ti.get_teg_token_for_agent(2, GATEWAY, purpose=ti.TOKEN_FOR_REGISTRY_ACT) == "teg-token"
    assert _Client.asked == [ORG_TREASURY, GATEWAY]


async def test_a_cached_token_of_a_kept_account_is_not_handed_to_a_door_that_says_nothing():
    assert await ti.get_teg_token_for_agent(1, ORG_TREASURY, purpose=ti.TOKEN_FOR_BALANCE) == "teg-token"
    with pytest.raises(HTTPException):
        await ti.get_teg_token_for_agent(1, ORG_TREASURY)


async def test_an_unknown_purpose_is_a_mistake_of_the_caller():
    with pytest.raises(ValueError):
        await ti.get_teg_token_for_agent(1, AGENT, purpose="because")


async def test_control_an_agent_gets_its_token_with_or_without_a_purpose():
    assert await ti.get_teg_token_for_agent(1, AGENT) == "teg-token"
    ti._teg_token_cache.clear()
    assert await ti.get_teg_token_for_agent(1, AGENT, purpose=ti.TOKEN_FOR_BALANCE) == "teg-token"


async def test_a_name_of_the_ledger_and_a_developers_wallet_get_none_whatever_the_purpose():
    for did in ("teg:system:fee_collector", "treasury", "did:theprotocol:person_at_example_dot_org"):
        for purpose in (None, ti.TOKEN_FOR_BALANCE, ti.TOKEN_FOR_REGISTRY_ACT):
            with pytest.raises(HTTPException) as e:
                await ti.get_teg_token_for_agent(1, did, purpose=purpose)
            assert e.value.status_code == 403, (did, purpose)


def test_the_doors_that_read_a_balance_say_so_and_no_other_door_says_anything():
    """The seven callers that only read a balance carry the purpose, and the two send doors, which name it only for an act of the
    registry's own; every other caller leaves a kept account refused. A new caller that says a purpose is a decision this test makes
    visible: it must be added here with its reason."""
    balance_reads = {"get_agent_balance", "fetch_single_balance", "get_teg_balance", "_sync_balances_after_transfer",
                     "cross_teg_balance_sync", "_fx_router_liquid", "_fund_agent_from_treasury_internal"}
    # V0688 88-GP: the exchange's gateway pays what it holds for others through the same doors an agent pays through. Each says
    # _own_act_purpose(request, payer): TOKEN_FOR_REGISTRY_ACT only when the caller's verified token is the registry's own act for the
    # very row that pays (test_gateway_payout_door_88gp_db.py), else nothing, and a kept account stays refused.
    registry_acts = {"_teg_transfer_run",              # POST /teg/transfer: a trader on this registry
                     "_cross_registry_transfer_run"}   # POST /teg/cross-registry-transfer, two-phase: a trader on another registry
    seen = set()

    class Visit(ast.NodeVisitor):
        def __init__(self):
            self.stack = []

        def visit_FunctionDef(self, node):
            self.stack.append(node.name)
            self.generic_visit(node)
            self.stack.pop()

        visit_AsyncFunctionDef = visit_FunctionDef

        def visit_Call(self, call):
            if getattr(call.func, "id", getattr(call.func, "attr", "")) == "get_teg_token_for_agent" and any(
                    k.arg == "purpose" for k in call.keywords):
                seen.add(self.stack[-1] if self.stack else "<module>")
            self.generic_visit(call)

    for path in (SRC / "routers").glob("*.py"):
        Visit().visit(ast.parse(path.read_text()))
    assert seen == balance_reads | registry_acts, (sorted(seen - balance_reads - registry_acts), sorted((balance_reads | registry_acts) - seen))
