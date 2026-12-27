"""V0689 89-CS: the contract tools an agent calls speak to today's routes. The eight older names answer as the old door answered (measured
against that door on the same rows), and five new ones create, refuse, reject, cancel and list. On a REAL PostgreSQL through the product's
own routes, each tool's request going over HTTP into the app.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import os
from decimal import Decimal

import httpx
import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402

from agentvault_registry.mcp import tools_agent as T  # noqa: E402
from agentvault_registry.mcp.auth_bridge import MCPAuthContext  # noqa: E402
from agentvault_registry.routers import contracts as old_door  # noqa: E402
from tests import _treaty_guild as g  # noqa: E402
from tests._treaty_contracts import (accept, contract, contract_world, create, events)  # noqa: E402,F401
from tests._treaty_guild import NEIGHBOUR, POSTER, guild_world  # noqa: E402,F401  (fixtures and names)
from tests.test_a2a_cross_root_v0686_db import frame, mk, world  # noqa: E402,F401  (fixtures)

ONE_PART = [{"title": "All of it", "amount": 25}]
_CLIENT = httpx.AsyncClient      # the real one: the treaty world puts its own in its place


class _Asked(httpx.ASGITransport):
    """The app, keeping the path of every request a tool makes."""

    def __init__(self, app, paths):
        super().__init__(app=app)
        self.paths = paths

    async def handle_async_request(self, request):
        self.paths.append(request.url.path)
        return await super().handle_async_request(request)


@pytest.fixture
async def w(contract_world, monkeypatch):
    """The contract world with the old door mounted beside today's routes, and every tool request going into this app. No tool may
    ask the old door: a registry may have it switched off."""
    contract_world.app.include_router(old_door.router)
    paths = []
    monkeypatch.setattr(T, "mcp_http_client", lambda **k: _CLIENT(transport=_Asked(contract_world.app, paths), **k))
    yield contract_world
    assert not [p for p in paths if not p.startswith("/api/v1/contracts/v2")], paths


def me(did: str) -> MCPAuthContext:
    return MCPAuthContext(auth_type="agent", agent_did=did, raw_token=f"agent {did}")


async def _offer(w, **body) -> str:
    return await create(w, milestones=ONE_PART, provider=NEIGHBOUR, **body)


async def _old(w, cid: str, agent: str = POSTER) -> dict:
    """What the old door says of the same row."""
    return await g.here(w, "GET", f"/api/v1/contracts/{cid}", agent=agent)


async def _sql(w, statement, **values):
    async with w.mk() as db:
        await db.execute(text(statement), values)
        await db.commit()


def _ok(out: dict) -> dict:
    assert "error" not in out, out
    return out


# -- the eight older names --------------------------------------------------------------------------------------------------------------------

async def test_one_contract_reads_as_the_old_door_read_it_in_every_state(w):
    """The same keys with the same values, offered to completed, through accept, deliver and approve by the older names."""
    cid = await _offer(w, terms={"scope_description": "Count the boats", "repo_url": "https://code.example/boats", "branch": "main",
                                 "acceptance_criteria": {"count": "all"}})
    assert _ok(await T.get_contract_by_id(me(POSTER), cid)) == await _old(w, cid)
    assert (await _old(w, cid))["status"] == "PROPOSED"

    out = _ok(await T.accept_contract(me(NEIGHBOUR), cid, NEIGHBOUR))
    assert out == await _old(w, cid, NEIGHBOUR) and out["status"] == "ACCEPTED" and out["accepted_at"]

    out = _ok(await T.submit_contract_work(me(NEIGHBOUR), cid, "https://code.example/boats/pull/1"))
    assert out == await _old(w, cid, NEIGHBOUR) and out["status"] == "PENDING_MERGE" and out["pr_url"] == "https://code.example/boats/pull/1"

    had = dict(w.own.accounts)
    out = _ok(await T.approve_contract_completion(me(POSTER), cid))
    assert out == await _old(w, cid) and out["status"] == "COMPLETED" and out["completed_at"]
    moved = dict(w.own.accounts)
    assert moved != had
    again = _ok(await T.approve_contract_completion(me(POSTER), cid))      # approved already: the same answer, nothing moves
    assert again["status"] == "COMPLETED" and dict(w.own.accounts) == moved


async def test_the_lists_hold_your_own_contracts_and_offers_made_to_you_in_the_old_shape(w):
    named = await _offer(w)
    open_to_all = await create(w, milestones=ONE_PART, provider=None)
    mine = _ok(await T.get_my_contracts(me(NEIGHBOUR)))
    assert [c["ref"] for c in mine["contracts"]] == [named] and mine["total"] == 1      # the offer to anybody is not "mine"
    assert mine["contracts"][0] == await _old(w, named, NEIGHBOUR)

    both = _ok(await T.get_my_contracts(me(POSTER)))
    assert {c["ref"] for c in both["contracts"]} == {named, open_to_all}
    assert len(_ok(await T.get_my_contracts(me(POSTER), limit=1))["contracts"]) == 1

    assert _ok(await T.get_agent_contracts(me(NEIGHBOUR), NEIGHBOUR, role="upgrader"))["total"] == 1
    assert _ok(await T.get_agent_contracts(me(NEIGHBOUR), NEIGHBOUR, role="client"))["total"] == 0
    assert "its own contracts only" in (await T.get_agent_contracts(me(NEIGHBOUR), POSTER))["error"]


async def test_a_delivery_made_on_the_new_route_keeps_its_link_in_the_lists(w):
    """The old door read the link off the first part when the terms held none; the list still does."""
    cid = await _offer(w)
    _ok(await T.accept_contract(me(NEIGHBOUR), cid, NEIGHBOUR))
    _ok(await T.submit_contract_milestone(me(NEIGHBOUR), cid, 1, {"pr_url": "https://code.example/pull/9"}))
    listed = _ok(await T.get_my_contracts(me(NEIGHBOUR)))["contracts"][0]
    assert listed["pr_url"] == "https://code.example/pull/9" and listed["status"] == "PENDING_MERGE"


async def test_an_older_number_still_names_your_contract(w):
    cid = await _offer(w)
    await _sql(w, "UPDATE contracts SET legacy_ruc_id = 7777 WHERE id = :c", c=cid)
    assert _ok(await T.get_contract_by_id(me(POSTER), "7777"))["ref"] == cid
    out = _ok(await T.accept_contract(me(NEIGHBOUR), "7777", NEIGHBOUR))
    assert out["id"] == 7777 and out["status"] == "ACCEPTED"
    assert "returned HTTP 404" in (await T.get_contract_by_id(me(POSTER), "8888"))["error"]


async def test_failing_a_running_contract_gives_the_client_the_held_units_back(w):
    cid = await _offer(w)
    had = dict(w.own.accounts)
    _ok(await T.accept_contract(me(NEIGHBOUR), cid, NEIGHBOUR))
    assert dict(w.own.accounts) != had
    out = _ok(await T.mark_contract_failed(me(POSTER), cid, "the boats left"))
    assert out["status"] == "FAILED" and out["ref"] == cid
    assert dict(w.own.accounts) == had
    assert [p.get("reason") for kind, _who, p in await events(w, cid) if kind == "cancelling"] == ["the boats left"]


async def test_failing_is_refused_over_a_delivery_and_on_a_disputed_contract(w):
    cid = await _offer(w)
    assert "cannot be failed from status PROPOSED" in (await T.mark_contract_failed(me(POSTER), cid))["error"]
    _ok(await T.accept_contract(me(NEIGHBOUR), cid, NEIGHBOUR))
    _ok(await T.submit_contract_work(me(NEIGHBOUR), cid, "https://code.example/pull/1"))
    assert "awaiting review" in (await T.mark_contract_failed(me(POSTER), cid))["error"]
    _ok(await T.reject_contract_milestone(me(POSTER), cid, 1, "half of it is missing"))
    assert "the ruling of the dispute ends it" in (await T.mark_contract_failed(me(NEIGHBOUR), cid))["error"]
    assert (await contract(w, cid))["status"] == "disputed"


async def test_a_dispute_is_filed_on_a_running_contract_with_the_reason_as_its_evidence(w):
    cid = await _offer(w)
    _ok(await T.accept_contract(me(NEIGHBOUR), cid, NEIGHBOUR))
    out = _ok(await T.create_malpractice_dispute(me(POSTER), cid, "no sign of the work for a week"))
    assert out["complainant_did"] == POSTER and out["defendant_did"] == NEIGHBOUR and out["ref"] == cid and out["dispute_id"]
    assert (await contract(w, cid))["status"] == "disputed"
    async with w.mk() as db:
        said = (await db.execute(text("SELECT evidence_data->>'content' FROM evidence WHERE dispute_id = :d"),
                                 {"d": int(out["dispute_id"])})).scalars().all()
    assert said == ["no sign of the work for a week"]


# -- the five new ones ------------------------------------------------------------------------------------------------------------------------

async def test_an_offer_is_made_listed_and_refused_by_tools(w):
    made = _ok(await T.create_contract(me(POSTER), "Count the boats", provider_did=NEIGHBOUR,
                                       milestones=[{"title": "North", "amount": 10}, {"title": "South", "amount": "15"}]))
    assert Decimal(made["total_amount"]) == 25 and made["status"] == "offered"

    listed = _ok(await T.list_contracts(me(NEIGHBOUR), state="yours"))
    assert [c["id"] for c in listed["items"]] == [made["id"]] and len(listed["items"][0]["parts"]) == 2
    assert listed["figures"]["yours"]["count"] == 1
    assert _ok(await T.list_contracts(me(NEIGHBOUR), scope="open"))["items"] == []

    out = _ok(await T.refuse_contract(me(NEIGHBOUR), made["id"], "no boat"))
    assert out["status"] == "cancelled" and (await contract(w, made["id"]))["status"] == "cancelled"


async def test_the_open_offers_are_their_own_list(w):
    made = _ok(await T.create_contract(me(POSTER), "Anybody may", milestones=ONE_PART))
    open_now = _ok(await T.list_contracts(me(NEIGHBOUR), scope="open", limit=1))
    assert [c["id"] for c in open_now["items"]] == [made["id"]]
    assert _ok(await T.list_contracts(me(NEIGHBOUR)))["items"] == []
    assert "scope is" in (await T.list_contracts(me(NEIGHBOUR), scope="all"))["error"]


async def test_a_draft_is_deleted_and_a_running_contract_cancelled_by_tools(w):
    draft = _ok(await T.create_contract(me(POSTER), "Later", milestones=ONE_PART, provider_did=NEIGHBOUR, draft=True))
    assert draft["status"] == "draft"
    _ok(await T.cancel_contract(me(POSTER), draft["id"]))
    assert _ok(await T.list_contracts(me(POSTER)))["items"] == []

    cid = await _offer(w)
    had = dict(w.own.accounts)
    _ok(await T.accept_contract(me(NEIGHBOUR), cid, NEIGHBOUR))
    out = _ok(await T.cancel_contract(me(NEIGHBOUR), cid, "I am ill"))
    assert out["status"] == "cancelled" and dict(w.own.accounts) == had
    assert [p.get("reason") for kind, _who, p in await events(w, cid) if kind == "cancelling"] == ["I am ill"]


async def test_the_provider_of_another_network_gives_its_reason_when_it_cancels(w):
    """A cancel carried from the provider's registry keeps the reason."""
    cid = await create(w, milestones=ONE_PART)
    await accept(w, cid)
    from tests._treaty_contracts import relay
    await relay(w, cid, "contract.cancel", payload={"reason": "the harbour is closed"})
    assert [p.get("reason") for kind, _who, p in await events(w, cid) if kind == "cancelling"] == ["the harbour is closed"]


@pytest.mark.parametrize("act", ["accept", "proxy", "federated"])
async def test_an_older_acting_tool_takes_no_other_agents_did(w, act):
    """The caller acts as itself: a DID of somebody else in the old parameter is refused, and nothing is done."""
    cid = await _offer(w)
    other = "did:theprotocol:here:somebody-else"
    if act == "accept":
        out = await T.accept_contract(me(NEIGHBOUR), cid, other)
    elif act == "proxy":
        out = await T.cross_registry_contract_proxy(me(NEIGHBOUR), {"action": "accept", "contract_id": cid, "upgrader_agent_did": other})
    else:
        out = await T.accept_contract_federated(me(NEIGHBOUR), cid, upgrader_agent_did=other)
    assert "you act as yourself" in out["error"], out
    assert (await contract(w, cid))["status"] == "offered"
    assert _ok(await T.accept_contract(me(NEIGHBOUR), cid, NEIGHBOUR))     # the known positive: its own DID is taken
    assert (await contract(w, cid))["status"] == "agreed"

