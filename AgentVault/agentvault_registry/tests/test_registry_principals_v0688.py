"""V0688 88-LN: the registry's own principals are named, and each speaks only for its own rows.

A row the registry keeps for itself (an organization's treasury, a listing's, the exchange's gateway) has no credentials. The one token it speaks with is
one the registry makes for an act of its own, and only the exchange's gateway has such an act. Before, any `act.sub` that began with "service:" opened
any of these rows, so the canary hub, told to fire as an organization's treasury, got a token for it. Also here: a kept account is no payee of an A2A
payment (it is called over no endpoint and can never be bonded, so the bond gate answered it with a word about a bond it cannot have).
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from agentvault_registry import models, security
from agentvault_registry.routers import a2a_payment, agent_mtls
from tests._agent_names import KEPT_HERE, NAMES, some

GATEWAY = NAMES["an exchange's gateway"]()
TREASURY = NAMES["an organization's treasury"]()
LISTING = NAMES["a listing's treasury"]()


def token(sub):
    return {"sub": "x", "type": "agent", "act": {"sub": sub, "reason": "test"}}


def agent(did):
    return models.Agent(id=7, did=did, client_id="c", hashed_client_secret="h", creator_developer_id=1, status="active")


def test_the_gateways_own_token_speaks_for_the_gateway_and_for_no_other_kept_account():
    gateway = token("service:exchange-gateway")
    assert security._for_the_registrys_own_act(gateway, GATEWAY)
    assert not security._for_the_registrys_own_act(gateway, TREASURY)
    assert not security._for_the_registrys_own_act(gateway, LISTING)


@pytest.mark.parametrize("sub", ["service:canary-hub", "service:a2a-settle", "service:anything", "service:", "exchange-gateway", ""])
def test_no_other_principal_speaks_for_a_kept_account(sub):
    for did in (GATEWAY, TREASURY, LISTING):
        assert not security._for_the_registrys_own_act(token(sub), did)


def test_a_token_without_an_actor_or_with_a_malformed_one_speaks_for_none():
    for claims in ({"sub": "x"}, {"act": "service:exchange-gateway"}, {"act": {}}, {"act": {"sub": None}}, None, "service:exchange-gateway"):
        assert not security._for_the_registrys_own_act(claims, GATEWAY)


def test_the_refusal_of_a_token_asks_the_principal_the_row_it_names():
    refuse = lambda claims, did: asyncio.run(security.agent_token_refusal(None, claims, agent(did)))   # noqa: E731
    assert refuse(token("service:exchange-gateway"), GATEWAY) is None
    for sub in ("service:exchange-gateway", "service:canary-hub", "service:a2a-settle"):
        assert "keeps itself" in (refuse(token(sub), TREASURY) or "") and "keeps itself" in (refuse(token(sub), LISTING) or ""), sub
    assert "keeps itself" in refuse(token("service:canary-hub"), GATEWAY)
    assert refuse(token("service:canary-hub"), some()) is None                                       # an agent that signs in is asked nothing more


@pytest.mark.parametrize("kind", KEPT_HERE)
def test_the_canary_hub_fires_as_no_kept_account(kind):
    with pytest.raises(HTTPException) as e:
        agent_mtls._canary_hub_bearer(agent(NAMES[kind]()))
    assert e.value.status_code == 409 and "keeps itself" in e.value.detail
    assert agent_mtls._canary_hub_bearer(agent(some()))                                            # an agent that signs in is fired as before


@pytest.mark.parametrize("kind", KEPT_HERE)
def test_a_kept_account_is_no_payee_of_an_a2a_payment(kind):
    req = a2a_payment.AuthorizeRequest(target_agent_did=NAMES[kind](), amount="1")
    with pytest.raises(HTTPException) as e:
        asyncio.run(a2a_payment.authorize_payment(req, SimpleNamespace(), agent(some()), None, None, None))
    assert e.value.status_code == 409 and "nothing is called there over A2A" in e.value.detail
