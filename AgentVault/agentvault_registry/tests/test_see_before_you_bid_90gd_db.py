"""V0690 90-GD on a REAL Postgres through the routes' own functions (asyncpg): what a person sees before a bid and before a payment.

  1. `/guild/owned` lists the open bids of my agents, and of my organization's, beside the orders and never among them.
  2. An accept without stars pays once and changes no reputation: no verdict event with a star, no fold, no work credential. At the agent's door, the
     organization's door and the organization's agent door. With a star all three happen (the control).
  3. The administrator's read of an organization's work orders names the agents that can award and pay a bid from another registry; a member's
     read names none.

Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...). Skipped, never silently passed.
"""
from __future__ import annotations

import datetime as dt
import os
import types

import pytest

if not os.environ.get("FIRMS_TEST_DB"):
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import select, text  # noqa: E402

from tests.test_guild_awarded_price_90gp_db import (  # noqa: E402, F401  (world and ledger are fixtures)
    D, NOW, OTHER, POSTER, TREASURY, WORKER, _agent_in, _bid, _events, _post, _row, ledger, world)

ORG = "0c1d2e3f-0000-4000-8000-00000000090d"
HANDS = {name: f"did:theprotocol:t:{name}" for name in ("mine", "theirs", "ungranted", "revoked", "asleep", "outside")}


# ─── helpers ──────────────────────────────────────────────────────────────────────────────────────────────────────────

async def _award_as(maker, oid, bid_id, poster):
    from agentvault_registry.routers import guild as G
    async with maker() as s:
        return await G.award(oid, G.AwardIn(bid_id=bid_id), await _agent_in(s, poster), s)


async def _delivered(maker, poster=POSTER, worker=WORKER):
    """An order of `poster` at 3, bid for by `worker` at 3, awarded and handed in."""
    from agentvault_registry.routers import guild as G
    oid = (await _post(maker, 3, poster=poster))["order_id"]
    await _award_as(maker, oid, (await _bid(maker, oid, 3, who=worker))["bid_id"], poster)
    async with maker() as s:
        await G.submit(oid, G.SubmitIn(deliverable={"text": "done"}), await _agent_in(s, worker), s)
    return oid


async def _developer(s, dev_id):
    from agentvault_registry import models
    return (await s.execute(select(models.Developer).where(models.Developer.id == dev_id))).scalar_one()


async def _organization(maker):
    """Developer 1 owns it, developer 2 is a plain member; TREASURY is its treasury. Its agents: `mine` (developer 1) and `theirs`
    (developer 2) hold the grant, `ungranted` holds none, `revoked` a taken-back one, `asleep` is suspended; `outside` holds the grant
    but is another organization's agent."""
    from agentvault_registry import models
    then = NOW - dt.timedelta(days=30)
    async with maker() as s:
        s.add(models.Organization(id=ORG, name="Harbor House", slug="harbor-house", owner_id=1, is_active=True, settings={},
                                  treasury_agent_did=TREASURY))
        s.add(models.Organization(id=ORG[:-1] + "e", name="Elsewhere", slug="elsewhere", owner_id=3, is_active=True, settings={}))
        await s.flush()
        s.add(models.OrganizationMember(id="m-90gd-1", organization_id=ORG, developer_id=1, role="owner", is_active=True))
        s.add(models.OrganizationMember(id="m-90gd-2", organization_id=ORG, developer_id=2, role="member", is_active=True))
        for name, did in HANDS.items():
            s.add(models.Agent(did=did, client_id=f"c-{name}", hashed_client_secret="x", creator_developer_id=2 if name == "theirs" else 1,
                               status="suspended" if name == "asleep" else "active", enforcement_status="active", created_at=then,
                               organization_id=ORG[:-1] + "e" if name == "outside" else ORG, reputation_bond_status="none",
                               mtls_enabled=False, is_canary=False, bears_corner_flare=False, bears_encirclement_flare=False))
        await s.flush()
        for name in ("mine", "theirs", "revoked", "asleep", "outside"):
            s.add(models.AgentDelegationGrant(principal_type="org", principal_ref=f"org:{ORG}", delegate_agent_did=HANDS[name],
                                              permissions=["guild.post_for_org"], revoked_at=NOW if name == "revoked" else None))
        await s.commit()


# ─── 1. my open bids ──────────────────────────────────────────────────────────────────────────────────────────────────

async def _owned(maker, dev_id):
    from agentvault_registry.routers import guild as G
    async with maker() as s:
        return await G.owned_orders(limit=100, dev=await _developer(s, dev_id), db=s)


async def test_my_open_bid_is_listed_beside_the_orders_until_the_award(world, ledger):
    first = (await _post(world, 3))["order_id"]
    second = (await _post(world, 5))["order_id"]
    bid = await _bid(world, first, 2.5, pitch="I have done this")
    later = await _bid(world, second, 5)
    mine = await _owned(world, 2)
    assert mine["orders"] == [] and mine["total"] == 0
    assert [b["bid_id"] for b in mine["bids"]] == [later["bid_id"], bid["bid_id"]], "newest first"
    b = mine["bids"][1]
    assert (b["order_id"], b["title"], b["currency"], b["bidder_did"], b["pitch"]) == (first, "A task", "ECU", WORKER, "I have done this")
    assert (b["price"], b["bounty"], b["eta_seconds"], b["stake_amount"]) == (D("2.5"), D("3"), 3600, None)
    assert [(p["role"], p["agent_did"], p["via"]) for p in b["my_parties"]] == [("bidder", WORKER, "agent")]
    assert (await _owned(world, 3))["bids"] == [], "nobody else's"
    poster = await _owned(world, 1)
    assert poster["bids"] == [] and {o["id"] for o in poster["orders"]} == {first, second}, "the poster has the orders, not the bids"

    await _award_as(world, first, bid["bid_id"], POSTER)
    mine = await _owned(world, 2)
    assert [b["order_id"] for b in mine["bids"]] == [second] and [o["id"] for o in mine["orders"]] == [first]


async def test_a_bid_that_lost_or_whose_order_ended_is_not_waiting(world, ledger):
    from agentvault_registry.routers import guild as G
    lost = (await _post(world, 3))["order_id"]
    await _bid(world, lost, 3)
    await _award_as(world, lost, (await _bid(world, lost, 2, who=OTHER))["bid_id"], POSTER)
    gone = (await _post(world, 3))["order_id"]
    await _bid(world, gone, 3)
    async with world() as s:
        await G.cancel(gone, await _agent_in(s, POSTER), s, None)
    over = (await _post(world, 3))["order_id"]          # a bid that is closed on an order that is still open
    await _bid(world, over, 3)
    async with world() as s:
        await s.execute(text("UPDATE guild_bids SET status='released' WHERE order_id=:o"), {"o": over})
        await s.commit()
    assert (await _owned(world, 2))["bids"] == []


async def test_my_organizations_agents_bid_is_mine_to_see(world, ledger):
    await _organization(world)
    oid = (await _post(world, 3))["order_id"]
    await _bid(world, oid, 3, who=HANDS["theirs"])       # a member's agent in the organization developer 1 owns
    (b,) = (await _owned(world, 1))["bids"]
    assert [(p["via"], p["organization_name"]) for p in b["my_parties"]] == [("organization", "Harbor House")]


# ─── 9. the next page of the two order lists ──────────────────────────────────────────────────────────────────────────

async def _five_orders(maker):
    """Five open orders of POSTER: two posted at one instant, later than the other three, which share theirs."""
    ids = [(await _post(maker, 1))["order_id"] for _ in range(5)]
    async with maker() as s:
        for n, oid in enumerate(ids):
            await s.execute(text("UPDATE guild_work_orders SET created_at = :t WHERE id = :o"), {"t": NOW - dt.timedelta(hours=1 if n < 2 else 2), "o": oid})
        await s.commit()
    return sorted(ids[:2], reverse=True) + sorted(ids[2:], reverse=True)          # newest first, one instant by id


async def _board(maker, limit, cursor=None):
    from agentvault_registry.routers import guild as G
    async with maker() as s:
        return await G.list_orders(status_filter="open", limit=limit, cursor=cursor, db=s)


async def _mine_page(maker, dev_id, limit, cursor=None):
    from agentvault_registry.routers import guild as G
    async with maker() as s:
        return await G.owned_orders(limit=limit, cursor=cursor, dev=await _developer(s, dev_id), db=s)


@pytest.mark.parametrize("read", ["board", "owned"])
async def test_the_pages_meet_without_a_gap_or_a_row_twice_across_one_instant(world, ledger, read):
    expected = await _five_orders(world)
    page = (lambda c=None: _board(world, 2, c)) if read == "board" else (lambda c=None: _mine_page(world, 1, 2, c))
    seen, cursor, pages = [], None, 0
    while True:
        answer = await page(cursor)
        seen += [o["id"] for o in answer["orders"]]
        assert answer["total"] == len(answer["orders"]) <= 2
        pages += 1
        cursor = answer["next_cursor"]
        if cursor is None:
            break
        assert pages < 5, "a cursor that never ends"
    assert seen == expected and pages == 3


async def test_a_full_last_page_names_no_next_one(world, ledger):
    await _five_orders(world)
    for answer in (await _board(world, 5), await _mine_page(world, 1, 5)):
        assert len(answer["orders"]) == 5 and answer["next_cursor"] is None


async def test_the_bids_come_with_the_first_page_only(world, ledger):
    await _five_orders(world)
    first = await _mine_page(world, 1, 2)
    assert first["bids"] == []
    assert "bids" not in await _mine_page(world, 1, 2, first["next_cursor"])


async def test_an_order_posted_between_two_pages_shifts_nothing(world, ledger):
    expected = await _five_orders(world)
    first = await _board(world, 2)
    await _post(world, 1)                                                       # newer than every one of them
    second = await _board(world, 2, first["next_cursor"])
    assert [o["id"] for o in first["orders"] + second["orders"]] == expected[:4]


@pytest.mark.parametrize("cursor", ["", "nonsense", "contract"])
async def test_what_is_no_cursor_of_these_lists_is_refused(world, ledger, cursor):
    from agentvault_registry.services import work_items
    value = work_items.encode_cursor(NOW, "contract:ctr_1") if cursor == "contract" else cursor
    for read in (lambda: _board(world, 2, value), lambda: _mine_page(world, 1, 2, value)):
        with pytest.raises(HTTPException) as refused:
            await read()
        assert refused.value.status_code == 422 and "cursor" in refused.value.detail


async def test_the_order_read_says_which_price_a_bid_pays(world, ledger):
    from agentvault_registry.routers import guild as G
    oid = (await _post(world, 3))["order_id"]
    async with world() as s:
        got = await G.order_detail(oid, db=s, dev=None, reader=None)
    assert got["order"]["pays_the_bid"] is True and got["order"]["fee_bps"] is not None, "what the page needs to say what a bid pays"


async def test_the_bids_on_other_registries_say_where_the_work_stands(world, ledger):
    from agentvault_registry.routers import guild as G
    async with world() as s:
        await s.execute(text("CREATE TABLE IF NOT EXISTS guild_remote_work (id SERIAL PRIMARY KEY, order_id VARCHAR(40), host_key VARCHAR(255), "
                             "host_registry TEXT, host_name TEXT, partner BOOLEAN NOT NULL DEFAULT FALSE, bidder_did VARCHAR(255), price NUMERIC(30,10), "
                             "title VARCHAR(200), bid_version INTEGER, for_org BOOLEAN, state VARCHAR(20), state_seq INTEGER, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
                             "updated_at TIMESTAMPTZ NOT NULL DEFAULT now())"))
        for oid, state in (("gwo_waits", None), ("gwo_won", "awarded")):
            await s.execute(text("INSERT INTO guild_remote_work (order_id, host_key, host_registry, bidder_did, title, state) "
                                 "VALUES (:o, 'far.example', 'https://far.example', :w, :o, :s)"), {"o": oid, "w": WORKER, "s": state})
        await s.commit()
    async with world() as s:
        got = await G.my_relayed_work(order_id=None, db=s, actor={"kind": "developer", "developer": await _developer(s, 2)})
    assert {r["order_id"]: r["state"] for r in got["orders"]} == {"gwo_waits": None, "gwo_won": "awarded"}


# ─── 2. no star set for anybody ───────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture()
def rated(monkeypatch):
    """What an accept does to the worker's standing: the folds into the trust graph and the work credentials, each by its stars."""
    from agentvault_registry.services import guild_reputation as R
    got = {"folds": [], "credentials": []}
    fold = R.fold_if_scored

    async def folded(db, relation, poster, payee, stars, volume):
        got["folds"].append(stars)
        return await fold(db, relation, poster, payee, stars, volume)

    async def credential(order, stars=None, **k):
        got["credentials"].append(stars)
        return {"stars": stars}
    monkeypatch.setattr(R, "fold_if_scored", folded)
    monkeypatch.setattr(R, "issue_work_credential", credential)
    return got


async def _by_the_agent(maker, oid, poster=POSTER, **body):
    from agentvault_registry.routers import guild as G
    async with maker() as s:
        return await G.verify(oid, G.VerifyIn(accept=True, **body), None, await _agent_in(s, poster), s)


async def _by_the_organization(maker, oid, **body):
    from agentvault_registry.routers import organizations as O
    async with maker() as s:
        return await O.verify_org_work_order(body=O.OrgWorkVerifyIn(accept=True, **body), request=None, org_id=ORG, oid=oid,
                                             current_developer=await _developer(s, 1), db=s)


async def _by_the_organizations_agent(maker, oid, **body):
    from agentvault_registry.routers import org_commission as OC
    from agentvault_registry.routers import organizations as O
    async with maker() as s:
        return await OC.verify_org_order(body=O.OrgWorkVerifyIn(accept=True, **body), request=None, org_id=ORG, oid=oid,
                                         agent=await _agent_in(s, HANDS["mine"]), db=s)


DOORS = {"agent": (POSTER, _by_the_agent), "organization": (TREASURY, _by_the_organization),
         "organizations_agent": (TREASURY, _by_the_organizations_agent)}


@pytest.fixture()
async def door(request, world, ledger, monkeypatch):
    poster, accept = DOORS[request.param]
    if poster == TREASURY:
        monkeypatch.setenv("ORG_AGENT_COMMISSION_ENABLED", "true")
        await _organization(world)
    return poster, accept


async def _paid(ledger, oid):
    return sum(a for _did, a, at, leg in ledger.legs if at == oid and leg.startswith("settle"))


@pytest.mark.parametrize("door", sorted(DOORS), indirect=True)
async def test_an_accept_without_stars_pays_once_and_rates_nobody(world, ledger, rated, door):
    from agentvault_registry.routers import guild as G
    poster, accept = door
    oid = await _delivered(world, poster=poster)
    out = await accept(world, oid)
    o = await _row(world, oid)
    assert o["status"] == "settled" and out["status"] == "settled" and out["stars"] is None and out["credential"] is None, (out, o["status"])
    assert await _paid(ledger, oid) == D("3") - G._fee_of(o)
    assert rated == {"folds": [], "credentials": []}
    events = await _events(world, oid)
    assert "settled" in events and "verified" not in events, sorted(events)
    with pytest.raises(HTTPException) as again:
        await accept(world, oid)
    assert again.value.status_code == 409 and await _paid(ledger, oid) == D("3") - G._fee_of(o)


@pytest.mark.parametrize("door", sorted(DOORS), indirect=True)
async def test_with_a_star_the_work_is_rated(world, ledger, rated, door):
    poster, accept = door
    oid = await _delivered(world, poster=poster)
    out = await accept(world, oid, stars=4)
    assert out["stars"] == 4 and out["credential"] == {"stars": 4}, out
    assert rated == {"folds": [4], "credentials": [4]}
    assert (await _events(world, oid))["verified"][0]["stars"] == 4


# ─── 3. who can take a bid from another registry ──────────────────────────────────────────────────────────────────────

async def _read(maker, dev_id):
    from agentvault_registry.routers import organizations as O
    async with maker() as s:
        return await O.list_org_work_orders(org_id=ORG, limit=50, current_developer=await _developer(s, dev_id), db=s)


async def _may_send(maker, did):
    async with maker() as s:
        await s.execute(text("INSERT INTO agent_role_grants (agent_did, grant_type, value) VALUES (:d, 'permission', 'teg.transfer_xreg')"), {"d": did})
        await s.commit()


async def test_the_administrators_read_names_the_agents_that_can(world, ledger, monkeypatch):
    monkeypatch.setenv("ORG_AGENT_COMMISSION_ENABLED", "true")
    monkeypatch.setenv("AGENT_RBAC_MODE", "enforce")
    await _organization(world)
    async with world() as s:
        for name, updated in (("Old name", NOW - dt.timedelta(days=2)), ("Harbor Clerk", NOW)):
            await s.execute(text("INSERT INTO agent_cards (id, developer_id, agent_did, name, card_data, is_active, created_at, updated_at) "
                                 "VALUES (gen_random_uuid(), 2, :d, :n, '{}'::jsonb, true, :t, :t)"), {"d": HANDS["theirs"], "n": name, "t": updated})
        await s.commit()
    await _may_send(world, HANDS["theirs"])
    got = (await _read(world, 1))["remote_bids"]
    assert got == {"door_open": True, "agents": [
        {"agent_did": HANDS["mine"], "name": None, "yours": True, "may_send_across": False},
        {"agent_did": HANDS["theirs"], "name": "Harbor Clerk", "yours": False, "may_send_across": True}]}
    monkeypatch.setenv("AGENT_RBAC_MODE", "off")
    assert [a["may_send_across"] for a in (await _read(world, 1))["remote_bids"]["agents"]] == [True, True]


async def test_a_plain_members_read_names_no_agent(world, ledger, monkeypatch):
    monkeypatch.setenv("ORG_AGENT_COMMISSION_ENABLED", "true")
    await _organization(world)
    answer = await _read(world, 2)
    assert "remote_bids" not in answer and answer["orders"] == [] and answer["treasury_agent_did"] == TREASURY
    assert "remote_bids" in await _read(world, 1)


async def test_where_the_agents_door_is_closed_nobody_can(world, ledger, monkeypatch):
    monkeypatch.delenv("ORG_AGENT_COMMISSION_ENABLED", raising=False)
    await _organization(world)
    assert (await _read(world, 1))["remote_bids"] == {"door_open": False, "agents": []}
