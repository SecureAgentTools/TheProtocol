"""89-LH: what a permit says either holds or is refused, and every agent door that takes units reads the permit (no database).

A field nothing knows, an unknown permission, an empty list, a budget among the caveats and a bound nothing reads are refused
where the permit is written, the birth permit of a spawn included. "Only these listings" is asked at the market, a passport
order among them. A door that signs the agent in without a permission reads a presented permit and refuses one it cannot.
"""
from __future__ import annotations

import types

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from agentvault_registry import security
from agentvault_registry.routers import agent_delegation_api as api
from agentvault_registry.routers import contract_templates, exchange, guild, work_types, workflow_templates
from agentvault_registry.routers import workflows as workflows_router
from agentvault_registry.services import workflows
from tests.test_passport_sizing_89pf import _fakes

AGENT = types.SimpleNamespace(did="did:theprotocol:rosa.example:buyer-1", creator_developer_id=1)


@pytest.fixture(autouse=True)
def _enforced(monkeypatch):
    monkeypatch.setenv("AGENT_RBAC_MODE", "enforce")
    monkeypatch.setenv("AGENT_DELEGATION_MODE", "enforce")


def _request(token=None, cap=None):
    headers = {"authorization": "Bearer t"}
    if token:
        headers["X-Capability-Token"] = token
    state = types.SimpleNamespace()
    if cap is not None:
        state.ironkey_capability = cap
    return types.SimpleNamespace(headers=headers, state=state)


# --- the fields -------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("model,body,says", [
    (api.CaveatsIn, {"permissions": [], "max_per_txx": 1}, "max_per_txx"),
    (api.CaveatsIn, {"permissions": [], "budget": 5}, "a budget is not a caveat"),
    (api.CaveatsIn, {"permissions": [], "budget_total": 5}, "a budget is not a caveat"),
    (api.CaveatsIn, {"permissions": [], "max_per_tx": -1}, "max_per_tx"),
    (api.CaveatsIn, {"permissions": [], "max_per_tx": float("inf")}, "max_per_tx"),
    (api.IssueIn, {"caveats": {"permissions": []}, "budget": 5}, "budget"),
    (api.IssueIn, {"caveats": {"permissions": []}, "budget_total": -1}, "budget_total"),
    (api.AttenuateIn, {"caveats": {"permissions": []}, "holder": "did:x"}, "holder"),
    (api.AttenuateIn, {"caveats": {"permissions": []}, "max_uses": -1}, "max_uses"),
    (api.SpawnIn, {"permissions": [], "budget_totl": 1}, "budget_totl"),
])
def test_an_unknown_or_impossible_field_is_refused(model, body, says):
    with pytest.raises(ValidationError) as e:
        model(**body)
    assert says in str(e.value)


@pytest.mark.parametrize("caveats,says", [
    ({"permissions": ["exchange.trade", "nonsense"]}, "Unknown permissions: ['nonsense']"),
    ({"permissions": [], "operations": ["ipo"]}, "operations is not read"),
    ({"permissions": [], "allowed_currencies": []}, "allowed_currencies needs"),
    ({"permissions": [], "counterparty_allow": []}, "counterparty_allow needs"),
    ({"permissions": [], "resources_listings": []}, "resources_listings needs"),
    ({"permissions": [], "geo_allow": []}, "geo_allow needs"),
    ({"permissions": [], "tools": [" "]}, "tools needs"),
])
def test_what_would_bind_nothing_is_refused_when_the_permit_is_written(caveats, says):
    with pytest.raises(HTTPException) as e:
        api._caveats_dict(api.CaveatsIn(**caveats))
    assert e.value.status_code == 422 and says in str(e.value.detail), e.value.detail


def test_what_holds_is_written_as_it_was_said():
    said = {"permissions": ["exchange.trade"], "allowed_currencies": ["AVT"], "resources_listings": ["EX"]}
    assert api._caveats_dict(api.CaveatsIn(**said)) == said


@pytest.mark.asyncio
async def test_a_birth_permit_drops_nothing_without_a_word(monkeypatch):
    async def nothing_held(db, did):
        return set()
    monkeypatch.setattr(api, "spawn_enabled", lambda: True)
    monkeypatch.setattr(api, "resolve_agent_permissions", nothing_held)
    for body, says in ((api.SpawnIn(permissions=["nonsense"]), "Unknown permissions"),
                       (api.SpawnIn(permissions=[], counterparty_allow=[]), "counterparty_allow needs")):
        with pytest.raises(HTTPException) as e:
            await api.spawn_subagent(body, AGENT, None)          # refused before anything is created: there is no database
        assert e.value.status_code == 422 and says in str(e.value.detail), e.value.detail


# --- only these listings ----------------------------------------------------------------------------------------------------------

def _listing_cap(*only):
    return {"id": 1, "caveats": {"resources_listings": list(only)}}


@pytest.mark.parametrize("cap", [None, {"id": 1, "caveats": {}}, _listing_cap("lst-1"), _listing_cap("ex"), _listing_cap("other", "EX")])
def test_a_permit_trades_the_listings_it_names_by_id_or_symbol(cap):
    security.permit_listings_refuse(_request(cap=cap), "lst-1", "Ex")


def test_a_listing_the_permit_does_not_name_is_refused_only_under_enforce(monkeypatch):
    with pytest.raises(HTTPException) as e:
        security.permit_listings_refuse(_request(cap=_listing_cap("other")), "lst-1", "EX")
    assert e.value.status_code == 403 and "trades only ['other']" in e.value.detail
    for mode in ("shadow", "off"):
        monkeypatch.setenv("AGENT_DELEGATION_MODE", mode)
        security.permit_listings_refuse(_request(cap=_listing_cap("other")), "lst-1", "EX")


@pytest.mark.asyncio
async def test_a_passport_order_for_a_listing_the_permit_does_not_name_is_never_relayed(monkeypatch):
    seen = _fakes(monkeypatch)
    body = exchange.PassportOrderRequest(venue_registry="venue", listing="L", qty=1, price="12")
    with pytest.raises(HTTPException) as e:
        await exchange.passport_place_order.__wrapped__(body, _request(cap=_listing_cap("M")), AGENT, None)
    assert e.value.status_code == 403 and "trades only" in e.value.detail and seen.relay is None and seen.sends == []


# --- the doors that sign an agent in without a permission --------------------------------------------------------------------------

async def _buy_contract_template(request):
    return await contract_templates.purchase_template("t", AGENT, None, request)


async def _post_order(request):
    return await guild.post_order(guild.OrderPostIn(title="t", bounty=3), AGENT, None, request)


async def _post_from_work_type(request):
    return await work_types.post_from_template(None, AGENT, None, request)


async def _buy_workflow_template(request):
    return await workflow_templates.purchase_template("t", AGENT, None, request)


@pytest.mark.parametrize("door", [_buy_contract_template, _post_order, _post_from_work_type, _buy_workflow_template])
@pytest.mark.asyncio
async def test_the_door_refuses_a_presented_permit_it_cannot_read(monkeypatch, door):
    monkeypatch.setattr(contract_templates, "_require_enabled", lambda: None)
    monkeypatch.setattr(workflow_templates, "_require_enabled", lambda: None)
    with pytest.raises(HTTPException) as e:
        await door(_request("not-ours"))
    assert (e.value.status_code, e.value.detail) == (403, "Capability token rejected: unknown_form"), e.value.detail


@pytest.mark.asyncio
async def test_a_post_from_a_work_type_hands_the_request_to_the_post(monkeypatch):
    """The post asks the spend gate with it, so the permit's budget and limits bind this door too."""
    handed = []

    async def post(order, agent, db, **kw):
        handed.append(kw.get("request"))
        return {"ok": True}

    async def source_for(db, did, **kw):
        return {"title": "t", "suggested_amount": 3, "acceptance": None}
    monkeypatch.setattr(guild, "_require_enabled", lambda: None)
    monkeypatch.setattr(guild, "_post_order", post)
    monkeypatch.setattr(work_types.wt, "source_for", source_for)
    monkeypatch.setattr(work_types.wt, "compose_terms", lambda *a, **k: {})
    monkeypatch.setattr(work_types.wt, "complete", lambda *a, **k: None)
    monkeypatch.setattr(work_types.wt, "render_spec", lambda *a, **k: "spec")
    monkeypatch.setattr(work_types.wt, "provenance", lambda *a, **k: None)
    request = _request()
    await work_types.post_from_template(work_types.FromTemplateIn(work_type="x"), AGENT, None, request)
    assert handed == [request]


# --- an agent's own workflow run reads a presented permit ---------------------------------------------------------------------------

def _run_row(monkeypatch, organization=None):
    """A run as the service reads it; no database behind it, so anything written before the permit is read fails here."""
    w = {"id": "wf-1", "organization_id": organization, "status": "running", "agent_did": AGENT.did}

    async def load(db, wid):
        return w

    async def acting(db, agent, wid, step_key):
        return w, [], {}, {"id": 1, "parked_reason": None, "order_id": None}
    monkeypatch.setattr(workflows, "_load_workflow", load)
    monkeypatch.setattr(workflows, "_acting_on", acting)
    monkeypatch.setattr(workflows, "_owned", lambda *a: None)
    return w


@pytest.mark.parametrize("act", [
    lambda request: workflows.advance(None, AGENT, "wf-1", request=request),
    lambda request: workflows.post_again(None, AGENT, "wf-1", "build", request=request),
    lambda request: workflows.skip(None, AGENT, "wf-1", "build", request=request),
], ids=["advance", "post_again", "skip"])
@pytest.mark.asyncio
async def test_an_own_run_refuses_a_permit_it_cannot_read_before_it_writes(monkeypatch, act):
    _run_row(monkeypatch)
    with pytest.raises(HTTPException) as e:
        await act(_request("not-ours"))
    assert (e.value.status_code, e.value.detail) == (403, "Capability token rejected: unknown_form"), e.value.detail


@pytest.mark.parametrize("router_call", [
    lambda request: workflows_router.advance_workflow("wf-1", request, AGENT, None),
    lambda request: workflows_router.post_step_again("wf-1", "build", request, AGENT, None),
    lambda request: workflows_router.skip_step("wf-1", "build", request, AGENT, None),
], ids=["advance", "post_again", "skip"])
@pytest.mark.asyncio
async def test_the_three_run_routes_hand_the_call_on(monkeypatch, router_call):
    handed = []

    async def svc_call(*a, request=None, **k):
        handed.append(request)
        return {}
    monkeypatch.setattr(workflows_router, "_require_enabled", lambda: None)
    for name in ("advance", "post_again", "skip"):
        monkeypatch.setattr(workflows_router.svc, name, svc_call)
    request = _request()
    await router_call(request)
    assert handed == [request]


# --- which right a door that takes units asks of a permit ---------------------------------------------------------------------------

@pytest.mark.parametrize("door", [_buy_contract_template, _post_order, _post_from_work_type, _buy_workflow_template])
@pytest.mark.asyncio
async def test_a_door_without_a_permission_of_its_own_asks_the_permit_for_contracts_engage(monkeypatch, door):
    asked = []

    async def read(db, request, did, permission):
        asked.append(permission)
        raise HTTPException(418)
    for module in (contract_templates, guild, work_types, workflow_templates):
        monkeypatch.setattr(module, "read_presented_permit", read)
    monkeypatch.setattr(contract_templates, "_require_enabled", lambda: None)
    monkeypatch.setattr(workflow_templates, "_require_enabled", lambda: None)
    with pytest.raises(HTTPException) as e:
        await door(_request("att_x"))
    assert e.value.status_code == 418 and asked == ["contracts.engage"]

