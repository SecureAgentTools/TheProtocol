"""V0687 87-TG on a REAL PostgreSQL: an agent of a partner's frame takes Guild work here (services/guild_cross_root, routers/guild).

  - a partner's registry speaks for its own agents and nobody else, through the routes the treaty opens while the switch does; a registry of this
    network speaks for none of them;
  - a partner's agent may bid on every order but the five kinds it could never finish; it neither sees nor may take those;
  - the award keeps room for the whole bounty on the worker's ledger, and without room there is no award: the refusal names the numbers;
  - the acceptance pays the worker out of the escrow, in its own unit, from that room, and once. What was refused leaves the order as it was;
  - an order whose worker is of this network takes none of these steps.

RED on the base: every call of the partner's registry is refused there with the treaty's scope. The world: tests/_treaty_guild.py. Skipped unless
ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import os
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import select

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import chat_service  # noqa: E402
from agentvault_registry.core import mtls_auth  # noqa: E402
from agentvault_registry.core.licence_identity import FRAME_LICENCE_PREFIX, NESTED_FRAME_LICENCE_PREFIX  # noqa: E402
from agentvault_registry.routers import org_commission, teg_integration as ti  # noqa: E402
from agentvault_registry.services import (cross_root_reservations as crr, declared_links, federation_licence as fl, guild_cross_root as gcr,  # noqa: E402
                                          guild_receipt_v2, reputation_bond, track_record, treaty_stamp)
from tests import _treaty_guild as g  # noqa: E402
from tests._treaty_guild import BFTD, BTD, FIRM, NEIGHBOUR, OTHER, PAID, POSTED, POSTER, SISTER, THEIRS, WORKER, guild_world  # noqa: E402,F401
from tests.test_a2a_cross_root_v0686_db import frame, mk, world  # noqa: E402,F401  (fixtures)
from tests.test_federation_partner_roots_v0685_db import FTD, GTD  # noqa: E402

D = Decimal
BOARD = "/api/v1/federation/guild/board"


def stamp(w) -> dict:
    """The order's own stamp: its worker's network, ours and the treaty between them."""
    return {"home_root": BTD, "host_root": GTD, "treaty": fl.load_cert(w.f.pcert).hash, "governing_policy": "host_frame"}


# --- the whole way -----------------------------------------------------------------------------------------------------------------------

async def test_an_agent_of_another_network_bids_is_awarded_delivers_and_is_paid_in_its_own_unit(guild_world):
    w = guild_world
    oid = await g.post(w)
    assert [o["id"] for o in (await g.there(w, "GET", BOARD))["orders"]] == [oid]
    bid = await g.bid(w, oid)
    row = await g.row(w, "guild_bids", "id", bid)
    assert (row["home_registry_url"], row["home_root"], row["status"]) == (THEIRS, BTD, "open"), "its address is the one this registry holds it under"
    assert (await g.says(w, oid, "bid"))["home_root"] == BTD
    assert (await g.here(w, "GET", f"/api/v1/guild/orders/{oid}"))["bids"][0]["home_root"] == BTD
    said = await g.award(w, oid, bid)
    kept = await g.reservation(w, oid)
    assert (kept.act, kept.state, kept.payee_did, kept.wallet_did, kept.amount, kept.reserved_amount) == ("guild", "open", WORKER, g.TREASURY, D(10), D("5.25"))
    assert w.theirs.rows[kept.id].amount == D("5.25") and w.theirs.open_rows() == [kept.id]
    facts = {"cross_root": stamp(w), "reservation_id": kept.id, "reserved_amount": "5.25", "reserved_currency": "BCU"}
    assert {k: said[k] for k in facts} == facts and (await g.order(w, oid))["cross_root"] == stamp(w)
    assert {k: (await g.says(w, oid, "awarded"))[k] for k in facts} == facts
    assert [{k: e.data[k] for k in facts} for e in w.events if e.type == "GuildOrderAwarded"] == [facts]
    assert g.units(w) == POSTED, "an award moves nothing"
    await g.submit(w, oid)
    assert (await g.there(w, "GET", f"/api/v1/federation/guild/orders/{oid}"))["status"] == "submitted"

    said = await g.verify(w, oid)
    assert (said["status"], said["payout"], said["fee"], said["payee"]) == ("settled", 9.75, 0.25, WORKER), said
    assert g.units(w) == PAID
    kept, order = await g.reservation(w, oid), await g.order(w, oid)
    assert (kept.state, kept.reason, kept.swap_amount) == ("ended", "paid", D("9.75")) and order["status"] == "settled" and order["fee_charged"] == D("0.25")
    assert order["payout_transfer_id"] == kept.swap_id
    assert await g.kinds(w, oid) == ["posted", "bid", "awarded", "submitted", "settling", "verified", "settled"]
    end = await g.says(w, oid, "settled")
    (lock,) = w.own.moved("fx_swap_lock")
    crossed = {"cross_root": stamp(w), "reservation_id": kept.id, "fx_route_id": kept.swap_id, "fx_transaction_id": lock["transaction_id"]}
    assert {k: end[k] for k in crossed} == crossed
    (swap,) = [e for e in w.events if e.type == "FxSwapSettled"]
    assert swap.data["cross_root"] == {**stamp(w), "home_root": GTD, "host_root": BTD}, "the payment's own stamp is of the payment: the payer's network at home"
    assert swap.data["escrow"] == {"act": "guild", "reference": oid, "payer": POSTER}
    (settled,) = [e for e in w.events if e.type == "GuildOrderSettled"]
    assert settled.key == f"guild-settled-{oid}" and settled.data["cross_root"] == stamp(w) and settled.data["fx_route_id"] == kept.swap_id
    assert await g.sweep(w) == {} and g.units(w) == PAID and "is settled" in (await g.verify(w, oid, status=409))["detail"]


async def test_what_the_workers_registry_is_told_names_the_order_and_carries_none_of_our_secrets(guild_world, monkeypatch):
    w = guild_world
    monkeypatch.setenv("FEDERATION_LICENSE_KEY", "the-licence-key")
    oid = await g.delivered(w)
    await g.verify(w, oid)
    notices = w.there.asked_for("/api/v1/federation/guild/notice")
    assert [(a["body"]["kind"], a["body"]["order_id"], a["body"]["worker_did"]) for a in notices] == [("awarded", oid, WORKER), ("verified", oid, WORKER)]
    (credential,) = w.there.asked_for("/api/v1/federation/guild/work-credential")
    assert credential["body"]["order_id"] == oid and credential["body"]["relation_opening"] is None, "what opens the poster's relation stays here"
    for asked in w.there.asked:
        assert not {h for h in asked["headers"] if h.startswith("x-federation") or h == "authorization"}, asked["headers"]


async def test_the_receipt_and_the_credential_name_both_networks_and_agree(guild_world):
    w = guild_world
    oid = await g.delivered(w)
    said = await g.verify(w, oid)
    sent = w.there.asked_for("/api/v1/federation/guild/work-credential")[0]["body"]["credential"]
    async with w.mk() as db:
        receipt = await track_record.build_local_receipt(db, WORKER, oid)
        (line,) = await track_record.track_record_detail(db, WORKER)
    assert (receipt["subset"]["kind"], receipt["subset"]["cross_root"]) == ("guild.receipt.v3", stamp(w))
    assert receipt["credential"]["kind"] == "guild.work_credential.v3" and receipt["credential"] == sent == said["credential"], "the one that went home"
    assert guild_receipt_v2.local_receipt_problem(receipt) is None
    assert (line["receipt_kind"], line["receipt_digest"]) == ("guild.receipt.v3", receipt["digest"])
    assert (line["counterparty_home_registry"], line["counterparty_home_root"]) == (THEIRS, BTD)
    assert receipt["subset"]["party_relation_commitment"] and "not_stated" not in repr(receipt), "what was recorded of the parties is committed, never stated"


async def test_an_order_for_an_agent_of_this_network_asks_nobody_else(guild_world):
    w = guild_world
    oid = await g.post(w)
    await g.bid(w, oid)
    mine = (await g.here(w, "POST", f"/api/v1/guild/orders/{oid}/bids", {"price": 10}, agent=NEIGHBOUR))["bid_id"]
    asked = len(w.theirs.asked), len(w.there.asked)
    said = await g.award(w, oid, mine)
    await g.here(w, "POST", f"/api/v1/guild/orders/{oid}/submit", {"deliverable": {"text": "done"}}, agent=NEIGHBOUR)
    assert (await g.verify(w, oid))["status"] == "settled" and "cross_root" not in said
    assert await g.reservations(w, oid) == [] and (await g.order(w, oid))["cross_root"] is None and len(w.theirs.asked) == asked[0]
    loop = asyncio.get_running_loop()         # the set is the module's: another test's unfinished task of a closed loop may sit in it
    await asyncio.gather(*[t for t in list(chat_service._BACKGROUND) if t.get_loop() is loop], return_exceptions=True)
    assert [(a["path"], a["body"]["kind"]) for a in w.there.asked[asked[1]:]] == [
        ("/api/v1/federation/guild/notice", "bid_declined")]   # 89-ES: the bidder there hears another was chosen; nothing else is asked
    assert w.own.out_of(oid) == {NEIGHBOUR: D("9.75")} and "cross_root" not in await g.says(w, oid, "settled")
    assert await g.says(w, oid, "settling") == {} and "home_root" not in await g.says(w, oid, "bid"), "its events say what they said before"
    async with w.mk() as db:
        receipt = await track_record.build_local_receipt(db, NEIGHBOUR, oid)
        (line,) = await track_record.track_record_detail(db, NEIGHBOUR)
    assert (receipt["subset"]["kind"], line["receipt_kind"], line["counterparty_home_root"]) == ("guild.receipt.v2", "guild.receipt.v2", None)
    assert "cross_root" not in receipt["subset"] and "cross_root" not in receipt["credential"] and guild_receipt_v2.local_receipt_problem(receipt) is None


async def test_an_organizations_agent_decides_and_the_escrow_pays(guild_world, monkeypatch):
    """The order is its treasury's. The agent that awards and accepts sends nothing to the other network, so it needs no right to, and the checks on the
    payment ask about it. For a worker on another registry of this network, whom it would pay itself, that right is still asked of it."""
    w, asked = guild_world, []
    treasury, org = f"did:theprotocol:{FTD}:the-firms-treasury", "org-of-the-poster"
    async with w.mk() as db:
        db.add(models.Agent(did=treasury, client_id="c-treasury", hashed_client_secret="x", creator_developer_id=2, status="active", liquid_balance=D(0)))
        await db.flush()
        db.add(models.Organization(id=org, name="The Firm", slug="the-firm", owner_id=2, is_active=True, settings={}, treasury_agent_did=treasury))
        await db.flush()
        (await db.execute(select(models.Agent).where(models.Agent.did == NEIGHBOUR))).scalar_one().organization_id = org
        db.add(models.AgentDelegationGrant(principal_type="org", principal_ref=f"org:{org}", delegate_agent_did=NEIGHBOUR, permissions=["guild.post_for_org"]))
        await db.commit()
    w.own.accounts[treasury] = D("100")
    w.app.include_router(org_commission.router)
    monkeypatch.setenv("ORG_AGENT_COMMISSION_ENABLED", "true")
    partner_frame = ti._partner_frame

    async def _frame(db, **kw):
        asked.append(kw["actor_did"])
        return await partner_frame(db, **kw)

    async def decide(oid, act, body, status=200):
        monkeypatch.setenv("AGENT_RBAC_MODE", "enforce")
        out = await g.here(w, "POST", f"/api/v1/org-orders/{org}/{oid}/{act}", body, agent=NEIGHBOUR, status=status)
        monkeypatch.delenv("AGENT_RBAC_MODE")
        return out
    await g.sister(w)
    order = {"title": "Translate a page", "spec": "From English to French.", "bounty": 10}
    oid, other = [(await g.here(w, "POST", "/api/v1/guild/orders", order, agent=treasury))["order_id"] for _ in range(2)]
    theirs = await g.bid(w, oid)
    sisters = await g.bid(w, other, frame=SISTER, bidder_did=f"did:theprotocol:{SISTER}:worker", home_registry_url=f"https://{SISTER}:8443")
    assert "it does not hold teg.transfer_xreg" in (await decide(other, "award", {"bid_id": sisters}, 409))["detail"]
    monkeypatch.setattr(ti, "_partner_frame", _frame)
    assert (await decide(oid, "award", {"bid_id": theirs}))["cross_root"] == stamp(w)
    await g.submit(w, oid)
    assert (await decide(oid, "verify", {"accept": True, "stars": 5}))["status"] == "settled" and set(asked) == {NEIGHBOUR}
    assert (w.own.accounts[treasury], w.own.accounts[NEIGHBOUR], w.theirs.accounts[WORKER]) == (D("80"), D("0"), D("4.850625"))
    assert (await g.order(w, oid))["poster_did"] == treasury and (await g.reservation(w, oid)).wallet_did == g.TREASURY
    assert [who for what, who, _says in await g.trail(w, oid) if what in ("awarded", "verified", "settled")] == [NEIGHBOUR] * 3
    assert [e.data["escrow"]["payer"] for e in w.events if e.type == "FxSwapSettled"] == [treasury], "whose units they were, not who decided"


# --- when a bid is taken ------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("mode", ["off", "", "perhaps"])
async def test_with_the_switch_off_the_treaty_opens_no_route(guild_world, monkeypatch, mode):
    w = guild_world
    oid = await g.post(w)
    monkeypatch.setenv("TREATY_GUILD_MODE", mode)
    for method, path, body in (("GET", BOARD, None), ("GET", f"/api/v1/federation/guild/orders/{oid}", None),
                               ("POST", f"/api/v1/federation/guild/orders/{oid}/bid", g.bid_body())):
        assert f"not {method} {path}" in (await g.there(w, method, path, body, status=403))["detail"]
    assert await g.kinds(w, oid) == ["posted"]


async def test_while_the_switch_closes_nothing_starts_and_what_was_awarded_is_finished(guild_world, monkeypatch):
    w = guild_world
    first, second = await g.awarded(w), await g.post(w)
    waiting = await g.bid(w, second)
    monkeypatch.setenv("TREATY_GUILD_MODE", "closing")
    assert "does not start" in (await g.bid(w, await g.post(w), status=403))["detail"]
    assert "does not start" in (await g.award(w, second, waiting, status=403))["detail"] and (await g.order(w, second))["status"] == "open"
    await g.submit(w, first)
    assert (await g.verify(w, first))["status"] == "settled" and w.theirs.accounts[WORKER] == D("4.850625")


async def test_with_the_switch_off_a_kept_room_pays_nobody_and_is_kept(guild_world, monkeypatch):
    w = guild_world
    oid = await g.delivered(w)
    monkeypatch.setenv("TREATY_GUILD_MODE", "off")
    asked = len(w.theirs.rows), len(w.wire.keys)
    said = (await g.verify(w, oid, status=403))["detail"]
    assert said == "Guild work with another network is switched off on this registry (TREATY_GUILD_MODE): the payment waits."
    assert (await g.order(w, oid))["status"] == "submitted" and g.units(w) == POSTED
    assert (await g.kinds(w, oid))[-2:] == ["submitted", "payout_failed"], "it was never claimed"
    assert (await g.reservation(w, oid)).last_refusal == said[:-1], "for the partners page"
    assert await g.sweep(w) == {} and (await g.reservation(w, oid)).state == "open" and (len(w.theirs.rows), len(w.wire.keys)) == asked
    monkeypatch.setenv("TREATY_GUILD_MODE", "on")
    assert (await g.verify(w, oid))["status"] == "settled"


async def test_guild_work_needs_no_other_act_to_be_on(guild_world, monkeypatch):
    w = guild_world
    monkeypatch.delenv("TREATY_A2A_MODE")
    assert crr.acts_on() == ["guild"]
    oid = await g.post(w)
    await _theirs_winds_down(w)
    assert "winding down on its side" in (await g.bid(w, oid, status=403))["detail"], "that ledger is asked how the treaty stands"
    w.theirs.treaty, w.theirs.until, w.theirs.why = "active", None, None
    await g.asked_again(w)
    await g.award(w, oid, await g.bid(w, oid))
    await g.submit(w, oid)
    assert (await g.verify(w, oid))["status"] == "settled" and g.units(w) == PAID


async def _ours_winds_down(w):
    await g.winds_down_here(w)


async def _theirs_winds_down(w):
    w.theirs.wind_down(g._now() + dt.timedelta(days=3))
    await g.asked_again(w)


async def _theirs_ended(w):
    w.theirs.end_treaty()
    await g.asked_again(w)


@pytest.mark.parametrize("ends, words", [(_ours_winds_down, "it opens no new act"), (_theirs_winds_down, "winding down on its side"), (_theirs_ended, "has ended on its side")])
async def test_a_treaty_that_either_side_ends_starts_nothing_new(guild_world, ends, words):
    w = guild_world
    oid = await g.post(w)
    waiting = await g.bid(w, oid)
    await ends(w)
    assert words in (await g.bid(w, await g.post(w), status=403))["detail"]
    assert (await g.award(w, oid, waiting, status=403))["detail"].endswith(". Nothing was awarded.")
    assert (await g.order(w, oid))["status"] == "open" and w.theirs.rows == {}


async def test_a_severed_treaty_closes_the_door(guild_world):
    w = guild_world
    oid = await g.post(w)
    await g.severed_here(w)
    for path in (BOARD, f"/api/v1/federation/guild/orders/{oid}"):
        assert (await g.there(w, "GET", path, status=None)).status_code in (401, 403)
    assert (await g.there(w, "POST", f"/api/v1/federation/guild/orders/{oid}/bid", g.bid_body(), status=None)).status_code in (401, 403)
    assert await g.kinds(w, oid) == ["posted"]


# --- who speaks for whom ------------------------------------------------------------------------------------------------------------------

async def test_a_partners_registry_speaks_for_its_own_agents_only(guild_world):
    w = guild_world
    oid = await g.post(w)
    for body in ({"bidder_did": NEIGHBOUR}, {"bidder_did": "did:theprotocol:elsewhere.example:agent"},
                 {"payee_did": NEIGHBOUR, "payee_org_id": "org-x"}, {"payee_did": "did:theprotocol:elsewhere.example:firm", "payee_org_id": "org-x"}):
        assert "speaks for its own agents only" in (await g.bid(w, oid, status=403, **body))["detail"]
    mine = (await g.here(w, "POST", f"/api/v1/guild/orders/{oid}/bids", {"price": 10}, agent=NEIGHBOUR))["bid_id"]
    await g.award(w, oid, mine)
    assert "speaks for its own agents only" in (await g.submit(w, oid, worker=NEIGHBOUR, status=403))["detail"]
    assert (await g.order(w, oid))["status"] == "awarded" and await g.kinds(w, oid) == ["posted", "bid", "awarded"]


async def test_an_agent_of_this_registry_is_never_one_of_the_partners(guild_world):
    """An account here may carry a DID that names the partner's frame as its issuer."""
    w = guild_world
    async with w.mk() as db:
        db.add(models.Agent(did=OTHER, client_id="c-other", hashed_client_secret="x", creator_developer_id=1, status="active"))
        db.add(models.Organization(id="org-here", name="Here", slug="here", owner_id=1))
        await db.commit()
    oid = await g.post(w)
    for body in ({"bidder_did": OTHER}, {"payee_did": OTHER, "payee_org_id": "org-x"}):
        assert "is an agent of this registry" in (await g.bid(w, oid, status=403, **body))["detail"]
    assert "an organization of this registry" in (await g.bid(w, oid, status=403, payee_did=FIRM, payee_org_id="org-here"))["detail"]


async def test_a_registry_of_this_network_speaks_for_no_agent_of_the_partners(guild_world):
    w = guild_world
    await g.sister(w)
    oid = await g.post(w)
    mine = {"bidder_did": f"did:theprotocol:{SISTER}:agent", "home_registry_url": f"https://{SISTER}:8443"}
    for body in ({**mine, "bidder_did": WORKER}, {**mine, "payee_did": FIRM, "payee_org_id": "org-x"}):
        assert "only that frame may speak for it" in (await g.bid(w, oid, frame=SISTER, status=403, **body))["detail"]
    row = await g.row(w, "guild_bids", "id", await g.bid(w, oid, frame=SISTER, **mine))
    assert row["home_root"] is None and row["home_registry_url"] == f"https://{SISTER}:8443"


async def test_a_registry_of_this_network_is_matched_by_its_address_as_before(guild_world):
    w = guild_world
    await g.sister(w)
    oid, agent, home, another = await g.post(w), f"did:theprotocol:{SISTER}:agent", f"https://{SISTER}:8443", "https://another.example.org:8443"
    assert "is not the bidder's home registry" in (await g.bid(w, oid, frame=SISTER, bidder_did=agent, home_registry_url=another, status=403))["detail"]
    await g.award(w, oid, await g.bid(w, oid, frame=SISTER, bidder_did=agent, home_registry_url=home))
    await g.sql(w, "UPDATE guild_work_orders SET worker_home_registry = :h WHERE id = :o", h=another, o=oid)
    body = {"worker_did": agent, "deliverable": {"text": "done"}}
    said = await g.there(w, "POST", f"/api/v1/federation/guild/orders/{oid}/submit", body, frame=SISTER, status=403)
    assert "is not the awarded worker's home registry" in said["detail"]


async def test_who_the_guild_takes_for_a_partners_registry(guild_world, monkeypatch):
    """Asked of the function itself: the federation door turns most of these away before the Guild hears of them."""
    w = guild_world
    await g.sister(w)

    async def who(frame=BFTD, path="service/registry", identity=None):
        async with w.mk() as db:
            try:
                return await gcr.caller(db, identity or f"spiffe://{frame}/{path}")
            except HTTPException as e:
                assert e.status_code == 403 and "is not the registry of an active partner frame" in e.detail, e.detail
                return "refused"
    theirs = gcr.Caller(BFTD, "Partner Frame", THEIRS, root=BTD)
    assert (await who(), await who(SISTER), await who("nobody.example.org")) == (theirs, None, None)
    for path in ("service/registry-a", "service/pframe-registry", "ns/any/sa/registry-partner"):
        assert await who(path=path) == theirs, path
    for path in ("operator/partner-frame/registry", "operator/another/registry", "registry/partner-frame", "service/teg", "agent/x", ""):
        assert await who(path=path) == "refused", path
    for prefix in (FRAME_LICENCE_PREFIX, NESTED_FRAME_LICENCE_PREFIX):
        assert (await who(identity=prefix + BFTD), await who(identity=prefix + SISTER)) == ("refused", None), prefix
    row = await g.row(w, "peer_registries", "trust_domain", BFTD)
    for column, value, known in (("licence_state", fl.DRAINING, theirs), ("licence_state", "refused", "refused"), ("status", "INACTIVE", "refused")):
        await g.sql(w, f"UPDATE peer_registries SET {column} = :v WHERE trust_domain = :t", v=value, t=BFTD)
        assert await who() == known, value
        await g.sql(w, f"UPDATE peer_registries SET {column} = :v WHERE trust_domain = :t", v=row[column], t=BFTD)
    monkeypatch.setenv("TREATY_GUILD_MODE", "closing")
    assert await who() == theirs
    monkeypatch.setenv("TREATY_GUILD_MODE", "off")
    assert await gcr.caller(None, f"spiffe://{BFTD}/service/registry") is None, "nothing is read while it is off"
    monkeypatch.setenv("TREATY_GUILD_MODE", "on")

    async def _none():
        return False
    monkeypatch.setattr(ti, "_partner_rows_held", _none)
    assert await gcr.caller(None, f"spiffe://{BFTD}/service/registry") is None, "nor where no partner is known"


async def test_a_frame_that_left_its_network_for_this_one_is_a_registry_of_this_one(guild_world):
    """Its old row stays, typed partner and inactive, beside the one it has here now."""
    w = guild_world
    await g.sql(w, "UPDATE peer_registries SET status = 'INACTIVE', name = 'Partner Frame before', base_url = :b WHERE trust_domain = :t", b=f"{THEIRS}/before", t=BFTD)
    async with w.mk() as db:
        assert await _refused(gcr.caller(db, f"spiffe://{BFTD}/service/registry"))
        db.add(models.PeerRegistry(owner_developer_id=1, name="Partner Frame", base_url=THEIRS, status="ACTIVE", trust_domain=BFTD, peer_type="frame",
                                   admin_contact_email="ops@example.org", discovery_auth_info={}))
        await db.commit()
        assert await gcr.caller(db, f"spiffe://{BFTD}/service/registry") is None


async def _refused(call) -> bool:
    with pytest.raises(HTTPException) as e:
        await call
    return e.value.status_code == 403


NAMESAKES = ("operator/operator-one/registry", "operator/sister/registry", "operator/partner-frame/registry", "registry/operator-one", "registry/partner-frame")


@pytest.mark.parametrize("mode", ["on", "closing"])
@pytest.mark.parametrize("path", NAMESAKES)
async def test_nobody_of_the_partners_network_is_taken_for_a_registry_of_this_one(guild_world, monkeypatch, path, mode):
    """An operator of this network, a frame of it and the partner's own frame each have a namesake in the partner's network. Only the partner's frame speaks
    for that network, so none of the routes takes the namesake's word."""
    w, hers, home = guild_world, "did:theprotocol:operator-one:worker", "https://operator-one.example:8443"
    await g.sister(w)
    await g.sql(w, "UPDATE peer_registries SET name = 'sister' WHERE trust_domain = :t", t=SISTER)
    async with w.mk() as db:
        db.add(models.PeerRegistry(owner_developer_id=1, name="operator-one", base_url=home, status="ACTIVE", trust_domain=FTD, peer_type="cloud_operator",
                                   spiffe_id=f"spiffe://{FTD}/operator/operator-one/registry", admin_contact_email="ops@example.org", discovery_auth_info={}))
        await db.commit()
    await mtls_auth.refresh_peer_trust_domains(force=True)
    monkeypatch.setattr(mtls_auth, "TRUSTED_SPIFFE_DOMAINS", [*mtls_auth.TRUSTED_SPIFFE_DOMAINS, FTD])
    oid = await g.post(w)
    order = f"/api/v1/federation/guild/orders/{oid}"
    real, posing = f"spiffe://{FTD}/operator/operator-one/registry", f"spiffe://{BFTD}/{path}"
    bid = {"bidder_did": hers, "home_registry_url": home, "price": 10, "eta_seconds": 3600, "reputation": 99}
    monkeypatch.setenv("TREATY_GUILD_MODE", mode)
    for address in (home, THEIRS, f"https://{SISTER}:8443"):
        said = await g.there(w, "POST", f"{order}/bid", {**bid, "home_registry_url": address}, identity=posing, status=403)
        assert "is not the registry of an active partner frame" in said["detail"], said
    await g.award(w, oid, (await g.there(w, "POST", f"{order}/bid", bid, identity=real))["bid_id"])
    hand_in = {"worker_did": hers, "deliverable": {"text": "some work"}}
    told = {"order_id": oid, "kind": "awarded", "worker_did": POSTER}
    credential = {"order_id": oid, "host_registry": home, "worker_did": POSTER, "poster_did": hers, "stars": 5, "credential": {"signature_pubkey_id": "x"}}
    for method, route, body in (("GET", BOARD, None), ("GET", order, None), ("POST", f"{order}/submit", hand_in), ("POST", "/api/v1/federation/guild/notice", told),
                                ("POST", "/api/v1/federation/guild/work-credential", credential)):
        said = await g.there(w, method, route, body, identity=posing, status=403)
        no_registry = path.startswith("registry/") and "Identity is not a valid peer registry" in said["detail"]      # some routes ask for a registry's SVID first
        assert no_registry or "is not the registry of an active partner frame" in said["detail"], (route, said)
    assert (await g.order(w, oid))["status"] == "awarded" and await g.kinds(w, oid) == ["posted", "bid", "awarded"]
    await g.there(w, "POST", f"{order}/submit", hand_in, identity=real)
    assert (await g.order(w, oid))["status"] == "submitted"


async def test_a_network_is_named_only_as_this_registrys_list_names_it(guild_world):
    w = guild_world
    async with w.mk() as db:
        row = (await db.execute(select(models.PeerRegistry).where(models.PeerRegistry.trust_domain == BFTD))).scalar_one()
        assert await treaty_stamp.partner_root_of(db, row) == BTD
        row.partner_root = "unlisted.example.com"
        assert await treaty_stamp.partner_root_of(db, row) == ""


async def test_what_another_networks_registry_says_of_a_bidders_owner_is_not_read(guild_world, monkeypatch):
    w, read = guild_world, []

    async def _take(db, peer, reference, *, bidder_did, **kw):
        read.append(bidder_did)
        return None, None
    monkeypatch.setattr(declared_links, "enabled", lambda: True)
    monkeypatch.setattr(declared_links, "take_owner_reference", _take)
    await g.sister(w)
    oid, sisters = await g.post(w), f"did:theprotocol:{SISTER}:agent"
    await g.bid(w, oid)
    await g.bid(w, oid, frame=SISTER, bidder_did=sisters, home_registry_url=f"https://{SISTER}:8443")
    assert read == [sisters]


async def test_the_bond_of_a_partners_agent_is_not_asked_and_its_bid_is_counted_as_one_across_networks(guild_world, monkeypatch):
    w, asked, counted = guild_world, [], []

    async def _gate(db, did, **kw):
        asked.append((did, kw["site"]))
    monkeypatch.setattr(reputation_bond, "gate", _gate)
    monkeypatch.setattr(reputation_bond, "_count", lambda *a: counted.append(a))
    monkeypatch.setenv("REPUTATION_BOND_MODE", "enforce")
    await g.sister(w)
    oid = await g.post(w)
    await g.bid(w, oid)
    assert asked == [(POSTER, "guild_post")] or WORKER not in {did for did, _site in asked}
    assert counted == [("guild_bid", "enforce", "cross_root_escrow")]
    await g.bid(w, oid, frame=SISTER, bidder_did=f"did:theprotocol:{SISTER}:agent", home_registry_url=f"https://{SISTER}:8443")
    assert (f"did:theprotocol:{SISTER}:agent", "guild_bid") in asked


async def test_collateral_stays_inside_one_network(guild_world):
    w = guild_world
    oid = await g.post(w)
    assert "carries none" in (await g.bid(w, oid, status=403, stake_held=5))["detail"]
    said = await g.there(w, "POST", "/api/v1/federation/guild/stake", {"order_id": oid, "bidder_did": WORKER, "action": "slash"}, status=403)
    assert "and the routes of Guild work, A2A payments, not POST /api/v1/federation/guild/stake" in said["detail"], "the treaty's acts are open, and this route is none of theirs"


async def test_an_agent_bids_once_on_an_order(guild_world):
    w = guild_world
    oid = await g.post(w)
    first = await g.bid(w, oid, price=9)
    assert "already has a live bid" in (await g.bid(w, oid, price=4, status=409))["detail"]
    assert (await g.row(w, "guild_bids", "id", first))["price"] == D(9)


async def test_the_other_rules_of_a_bid_hold_for_a_partners_agent(guild_world):
    w = guild_world
    oid = await g.post(w, 10, min_reputation=80)
    assert "requires reputation" in (await g.bid(w, oid, status=403))["detail"]          # its home states 71
    assert "exceeds the bounty" in (await g.bid(w, oid, price=11, reputation=90, status=422))["detail"]
    assert await g.bid(w, oid, reputation=90)


# --- which orders -------------------------------------------------------------------------------------------------------------------------

async def _collateral(w):
    return await g.post(w, stake_required=2)


async def _automatic(w):
    return await g.post(w, spec="eval_bounty://suite-1")


async def _own_agents(w):
    oid = await g.post(w)
    await g.sql(w, "UPDATE guild_work_orders SET required_skills = CAST('[\"python\", \"for-org:org-1\"]' AS JSONB) WHERE id = :o", o=oid)
    return oid


async def _code_change(w):
    oid = await g.post(w)
    await carries_a_change(w, oid)
    return oid


async def _ci_test(w):
    oid = await g.post(w)
    await g.sql(w, "UPDATE guild_work_orders SET acceptance_kind = 'ci' WHERE id = :o", o=oid)
    return oid


async def carries_a_change(w, oid):
    async with w.mk() as db:
        db.add(models.CodeChange(id=f"cch_{oid[-12:]}", order_id=oid, repository="theprotocol/AgentVault", paths=["README.md"], title="A change",
                                 problem="a word", mode="code", proposer_did=POSTER, proposer_developer_id=1))
        await db.commit()


KINDS = [(_collateral, "collateral stays inside one network"), (_automatic, "automatic test"), (_own_agents, "one organization's own agents"),
         (_code_change, "change to this network's code"), (_ci_test, "code host")]


async def test_an_order_a_partners_agent_could_not_finish_is_neither_shown_nor_open_to_it(guild_world):
    w = guild_world
    await g.sister(w)
    plain, kinds = await g.post(w), {await make(w): words for make, words in KINDS}
    assert [o["id"] for o in (await g.there(w, "GET", BOARD))["orders"]] == [plain]
    assert {o["id"] for o in (await g.there(w, "GET", BOARD, frame=SISTER))["orders"]} >= {plain, *kinds} - {o for o, w_ in kinds.items() if "organization" in w_}
    for oid, words in kinds.items():
        said = (await g.bid(w, oid, status=403))["detail"]
        assert words in said and "an agent of another network can not take it" in said, said
        assert (await g.there(w, "GET", f"/api/v1/federation/guild/orders/{oid}", status=404))["detail"] == "Order not found"
        assert await g.kinds(w, oid) == ["posted"]


@pytest.mark.parametrize("skills", ["[\"python\"]", "[]", "null", "\"for-org:x\"", "[\"for-org:\"]"])
async def test_an_order_of_any_other_shape_is_open(guild_world, skills):
    w = guild_world
    oid = await g.post(w, spec="see eval_bounty://suite-1 for a sample")
    await g.sql(w, "UPDATE guild_work_orders SET required_skills = CAST(:s AS JSONB), acceptance_kind = 'attested' WHERE id = :o", s=skills, o=oid)
    assert [o["id"] for o in (await g.there(w, "GET", BOARD))["orders"]] == [oid] and await g.bid(w, oid)


async def test_an_order_that_became_one_of_those_kinds_is_not_awarded_and_its_worker_still_reads_one_it_works_on(guild_world):
    w = guild_world
    oid, works = await g.post(w), await g.awarded(w)
    waiting = await g.bid(w, oid)
    await carries_a_change(w, oid)
    await g.sql(w, "UPDATE guild_work_orders SET required_skills = CAST('[\"for-org:org-1\"]' AS JSONB) WHERE id = :o", o=works)
    assert "code host" in (await g.award(w, oid, waiting, status=409))["detail"] and await g.reservations(w, oid) == []
    assert (await g.there(w, "GET", f"/api/v1/federation/guild/orders/{works}"))["status"] == "awarded"
    await g.submit(w, works)
    assert (await g.verify(w, works))["status"] == "settled"
