"""V0687 87-TG on a REAL PostgreSQL: this registry is the home of an agent that works on another network (routers/guild: the proxy, the network board, the
notices and the work credential; services/guild_cross_root).

  - its bid and its hand-in leave as one request each, through this registry, while the treaty and the switch let them. Nothing that leaves carries a
    secret of this network, collateral or an owner reference, and what the host answers comes back as it said it;
  - the network board shows another network's open orders as it shows our own, with the network's name, and asks that network only while an agent of
    this registry may take one;
  - what a host there tells about an agent's work is taken for an agent homed here, under the name this registry knows that host by;
  - the work credential of a host there is checked, kept and shown with the network it comes from, and feeds no trust here, whatever it opens.

RED on the base: the proxy and the board reach no registry of another network, and that registry's notices and credentials are refused with the treaty's
scope. The world: tests/_treaty_guild.py. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import datetime as dt
import os
import time
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from fastapi import Request  # noqa: E402
from sqlalchemy import text  # noqa: E402

from agentvault_registry import models, security  # noqa: E402
from agentvault_registry.routers import guild  # noqa: E402
from agentvault_registry.services import (attestation_signer, guild_cross_root as gcr, guild_receipt_v2, guild_reputation, track_record,  # noqa: E402
                                          trust_replay)
from tests import _treaty_guild as g  # noqa: E402
from tests._treaty_guild import BTD, NEIGHBOUR, SISTER, THEIRS, guild_world  # noqa: E402,F401
from tests.test_a2a_cross_root_v0686_db import frame, mk, world  # noqa: E402,F401  (fixtures)
from tests.test_federation_partner_roots_v0685_db import BFTD, GTD, _migration_runner  # noqa: E402

D = Decimal
ORDER = "gwo_" + "5f" * 12                                                                # an order on the partner's frame
BOARD, KEY = "/api/v1/federation/guild/board", "/api/v1/federation/guild/credential-pubkey"
CREDENTIAL, NOTICE = "/api/v1/federation/guild/work-credential", "/api/v1/federation/guild/notice"
PROXY, NETWORK = "/api/v1/guild/cross-registry/proxy", "/api/v1/guild/network-board"
THEIR_POSTER = f"did:theprotocol:{BFTD}:poster"
STATES = ["closing", "off", "ours_winds_down", "theirs_winds_down", "theirs_ended", "severed"]


def route(action: str, oid: str = ORDER) -> str:
    return f"/api/v1/federation/guild/orders/{oid}/{action}"


async def act(w, action: str, *, status: int = 200, oid: str = ORDER, **body):
    """The agent asks its own registry to bid on, or to deliver to, an order on the partner's frame."""
    return await g.here(w, "POST", PROXY, {"target_registry_url": THEIRS, "order_id": oid, "action": action, **body}, agent=NEIGHBOUR, status=status)


async def comes_to(w, monkeypatch, state: str) -> None:
    """The switch or the treaty comes to this state."""
    if state in ("closing", "off"):
        monkeypatch.setenv("TREATY_GUILD_MODE", state)
    elif state == "ours_winds_down":
        await g.winds_down_here(w)
    elif state == "severed":
        await g.severed_here(w)
    else:
        w.theirs.wind_down(g._now() + dt.timedelta(days=3)) if state == "theirs_winds_down" else w.theirs.end_treaty()
        await g.asked_again(w)


# --- a bid and a hand-in leave -----------------------------------------------------------------------------------------------------------

async def test_a_bid_leaves_as_one_request_with_no_secret_no_collateral_and_no_owner_reference(guild_world, monkeypatch):
    w = guild_world
    monkeypatch.setenv("FEDERATION_LICENSE_KEY", "the-licence-key")
    monkeypatch.setenv("DECLARED_LINKS_ENABLED", "true")
    await g.sql(w, "UPDATE developers SET owner_reference_consent_at = now() WHERE id = 2")
    await g.sql(w, "UPDATE agents SET reputation_score = 64 WHERE did = :d", d=NEIGHBOUR)
    w.there.says = {route("bid"): {"order_id": ORDER, "bid_id": 12, "bidder_did": NEIGHBOUR, "price": 4.0},
                    f"/api/v1/federation/guild/orders/{ORDER}": {"stake_required": 5}}
    before = dict(w.own.accounts)
    said = await act(w, "bid", price=4, eta_seconds=7200, pitch="I have done ten of these")
    assert said == {"order_id": ORDER, "bid_id": 12, "bidder_did": NEIGHBOUR, "price": 4.0}
    (asked,) = w.there.asked
    assert (asked["method"], asked["path"]) == ("POST", route("bid"))
    assert asked["body"] == {"bidder_did": NEIGHBOUR, "home_registry_url": guild._self_public_url(), "price": 4.0, "eta_seconds": 7200,
                             "pitch": "I have done ten of these", "reputation": 64.0}
    assert not {h for h in asked["headers"] if h.startswith("x-") or h == "authorization"}, asked["headers"]
    assert w.own.accounts == before and w.own.booked == [], "no unit was set aside for it"
    async with w.mk() as db:
        assert (await db.execute(text("SELECT count(*) FROM guild_remote_stakes"))).scalar() == 0
        assert (await db.execute(text("SELECT count(*) FROM dev_card_disclosures"))).scalar() == 0


async def test_a_hand_in_leaves_the_same_way(guild_world):
    w = guild_world
    w.there.says = {route("submit"): {"order_id": ORDER, "status": "submitted"}}
    said = await act(w, "submit", deliverable={"text": "done"}, model_usage={"amount": 2.4, "unit": "million", "model": "Model One"})
    (asked,) = w.there.asked
    assert said == {"order_id": ORDER, "status": "submitted"} and (asked["method"], asked["path"]) == ("POST", route("submit"))
    assert asked["body"]["worker_did"] == NEIGHBOUR and asked["body"]["deliverable"] == {"text": "done"}
    assert asked["body"]["model_usage"]["model"] == "Model One" and set(asked["body"]) == {"worker_did", "deliverable", "model_usage"}


async def test_a_bid_for_a_firm_names_the_firm_and_its_account_here(guild_world, monkeypatch):
    w = guild_world
    monkeypatch.setenv("GUILD_ORG_BID_MODE", "off")
    treasury = f"did:theprotocol:{g.FTD}:firm-account"
    async with w.mk() as db:
        db.add(models.Agent(did=treasury, client_id="c-firm", hashed_client_secret="x", creator_developer_id=2, status="active", liquid_balance=D(0)))
        await db.flush()
        db.add(models.Organization(id="org-firm", name="Firm", slug="firm", owner_id=2, treasury_agent_did=treasury))
        await db.flush()
        await db.execute(text("UPDATE agents SET organization_id = 'org-firm' WHERE did = :d"), {"d": NEIGHBOUR})
        await db.commit()
    w.there.says = {route("bid"): {"bid_id": 1}}
    await act(w, "bid", price=4, on_behalf_of_org_id="org-firm")
    (asked,) = w.there.asked
    assert (asked["body"]["bidder_did"], asked["body"]["payee_org_id"], asked["body"]["payee_did"]) == (NEIGHBOUR, "org-firm", treasury)
    assert "not a member" in (await act(w, "bid", price=4, on_behalf_of_org_id="org-x", status=403))["detail"] and len(w.there.asked) == 1


async def test_what_the_host_says_no_to_comes_back_in_its_words(guild_world):
    w = guild_world
    no = {"error": {"detail": "This order asks its worker for collateral", "type": "conflict"}, "status": 409, "detail": "This order asks its worker for collateral"}
    w.there.says = {route("bid"): (409, no)}
    said = await act(w, "bid", price=4, status=409)
    assert said == {"detail": "This order asks its worker for collateral", "refused_by": {"name": "Partner Frame", "host": THEIRS}}

    def silent(request):
        raise httpx.ConnectError("refused", request=request)
    w.there.says = {route("bid"): silent}
    assert "Failed to reach host registry" in (await act(w, "bid", price=4, status=503))["detail"]
    assert w.own.booked == []


@pytest.mark.parametrize("oid", ["gwo_12", ORDER + "0", "gwo_" + "5F" * 12, "../licence/own", "gwo_" + "5f" * 12 + "/../x"])
async def test_an_order_that_is_none_is_never_asked_about(guild_world, oid):
    w = guild_world
    for action, body in (("bid", {"price": 4}), ("submit", {"deliverable": {}})):
        assert "the treaty with it does not carry" in (await act(w, action, oid=oid, status=403, **body))["detail"]
    assert w.dialled == []


@pytest.mark.parametrize("state, words", [("closing", "does not start Guild work with another network now"), ("off", "does not carry"),
                                          ("ours_winds_down", "it opens no new act"), ("theirs_winds_down", "winding down on its side"),
                                          ("theirs_ended", "has ended on its side"), ("severed", "not an ACTIVE peer")])
async def test_no_bid_leaves_unless_both_sides_let_work_start(guild_world, monkeypatch, state, words):
    w = guild_world
    await comes_to(w, monkeypatch, state)
    asked = len(w.dialled)
    said = (await act(w, "bid", price=4, status=400 if state == "severed" else 403))["detail"]
    assert words in said and len(w.dialled) == asked, said
    if state not in ("off", "severed"):
        assert said.endswith("No bid was placed.")


@pytest.mark.parametrize("state, leaves", [("closing", True), ("ours_winds_down", True), ("theirs_winds_down", True), ("off", False), ("severed", False)])
async def test_a_hand_in_leaves_while_work_is_finished(guild_world, monkeypatch, state, leaves):
    w = guild_world
    w.there.says = {route("submit"): {"status": "submitted"}}
    await comes_to(w, monkeypatch, state)
    out = await act(w, "submit", deliverable={"text": "done"}, status=None)
    assert (out.status_code == 200, len(w.there.asked_for(route("submit")))) == (leaves, int(leaves)), out.text


# --- the network board ---------------------------------------------------------------------------------------------------------------------

def their_row(**over) -> dict:
    return {"id": ORDER, "poster_did": THEIR_POSTER, "title": "Check a translation", "bounty": 20.0, "currency": "BCU", "status": "open",
            "required_skills": ["french", "legal"], "deadline": "2027-02-01T00:00:00+00:00", "created_at": "2026-12-19T00:00:00+00:00", "bid_count": 2,
            "intended_worker_did": None, "poster_org_name": "Translators", "min_reputation": None, **over}


async def test_the_network_board_shows_their_orders_as_ours_and_names_the_network(guild_world):
    w = guild_world
    w.there.says = {BOARD: {"orders": [their_row()], "total": 1}}
    said = await g.here(w, "GET", NETWORK)
    shown = {k: v for k, v in their_row().items() if v is not None}
    assert said == {"orders": [{**shown, "host_root": BTD, "host_registry": THEIRS, "host_name": "Partner Frame"}], "total": 1, "peers_polled": 1,
                    "silent": []}
    (asked,) = w.there.asked
    assert not {h for h in asked["headers"] if h.startswith("x-") or h == "authorization"}, asked["headers"]


async def test_of_their_board_only_orders_are_shown_and_of_an_order_only_what_a_board_shows(guild_world):
    w = guild_world
    rows = [their_row(title="t" * 5000, required_skills=["s" * 500, 7, None, *["x"] * 40], host_name="Our own registry", host_root="ours", host_registry="https://x",
                      room_id="r-1", bounty={"amount": 5}, poster_did=["no"], cross_root={"a": 1}),
            "an order", None, 5, {}, {"id": "gwo_12"}, {"id": ORDER + "/../../licence/own"}, {"id": None}]
    w.there.says = {BOARD: {"orders": rows + [their_row(id=f"gwo_{i:024x}") for i in range(80)]}}
    said = (await g.here(w, "GET", NETWORK))["orders"]
    first = said[0]
    assert (first["title"], first["required_skills"]) == ("t" * 300, ["s" * 60, *["x"] * 17]), "of the first twenty skills, those that are words"
    assert (first["host_name"], first["host_root"], first["host_registry"]) == ("Partner Frame", BTD, THEIRS), "who the host is, this registry says itself"
    assert not {"room_id", "cross_root", "bounty", "poster_did"} & set(first)
    assert {o["id"] for o in said} <= {ORDER, *(f"gwo_{i:024x}" for i in range(80))} and len(said) == 43, "fifty entries are read, seven of them are no order"


@pytest.mark.parametrize("answer", [(500, {"detail": "busy"}), (200, ["no board"]), (200, {"orders": "none"}), (200, {"orders": None})])
async def test_a_board_that_answers_something_else_shows_nothing(guild_world, answer):
    w = guild_world
    w.there.says = {BOARD: answer}
    assert (await g.here(w, "GET", NETWORK))["orders"] == [] and len(w.there.asked) == 1


@pytest.mark.parametrize("state", ["closing", "off", "ours_winds_down", "severed"])
async def test_another_networks_board_is_asked_only_while_its_orders_may_be_taken(guild_world, monkeypatch, state):
    w, admit, asked = guild_world, gcr.admit_going, []

    async def _admit(db, peer):
        asked.append(peer["trust_domain"])
        return await admit(db, peer)
    monkeypatch.setattr(gcr, "admit_going", _admit)
    await g.sister(w)
    await comes_to(w, monkeypatch, state)
    w.dialled.clear()
    said = await g.here(w, "GET", NETWORK)
    assert (said["orders"], said["total"], said["peers_polled"]) == ([], 0, 1) and w.dialled == [f"GET https://{SISTER}:8443{BOARD}"], "the registries of this network are"
    assert [s["name"] for s in said["silent"]] == ["Sister Frame"], "nobody answers for it in this test, so it is named"
    assert set(asked) <= {BFTD}, "a treaty is no question to them"


# --- what a host there tells --------------------------------------------------------------------------------------------------------------

def notice(kind: str = "awarded", **over) -> dict:
    return {"order_id": ORDER, "kind": kind, "worker_did": NEIGHBOUR, "title": "Check a translation", "bounty": "20", "currency": "BCU", **over}


async def test_the_owner_hears_of_an_award_there_under_the_hosts_own_name(guild_world):
    w = guild_world
    assert (await g.there(w, "POST", NOTICE, {**notice(), "host_registry": "https://another.example", "host_root": "another"}))["notified"] is True
    (event, dids, data) = w.hooks[-1]
    assert (event, dids) == ("guild.awarded", [NEIGHBOUR])
    assert (data["host_registry"], data["host_root"], data["order_id"], data["bounty"], data["currency"]) == ("Partner Frame", BTD, ORDER, "20", "BCU")
    assert "/api/v1/guild/cross-registry/proxy" in data["submit_with"]
    await g.there(w, "POST", NOTICE, notice("verified", accepted=True, payout="19.5"))
    assert w.hooks[-1][0] == "guild.verified" and w.hooks[-1][2]["payout"] == "19.5"


async def test_each_host_is_heard_once_about_each_thing(guild_world, monkeypatch):
    w = guild_world
    kept = {}

    async def set_(key, value, nx=False, ex=None):
        return None if key in kept else kept.setdefault(key, value)

    async def redis():
        return SimpleNamespace(set=set_)
    monkeypatch.setattr("agentvault_registry.background_tasks.leader.get_redis", redis)
    said = [(await g.there(w, "POST", NOTICE, notice(kind)))["notified"] for kind in ("awarded", "awarded", "verified", "verified")]
    assert said == [True, False, True, False] and [event for event, _dids, _data in w.hooks] == ["guild.awarded", "guild.verified"]


async def test_a_notice_about_somebody_elses_agent_is_refused(guild_world):
    w = guild_world
    for did in (g.WORKER, f"did:theprotocol:{g.FTD}:nobody"):
        assert "not homed on this registry" in (await g.there(w, "POST", NOTICE, notice(worker_did=did), status=404))["detail"]
    assert w.hooks == []


@pytest.mark.parametrize("state, heard", [("closing", True), ("ours_winds_down", True), ("off", False), ("severed", False)])
async def test_a_host_there_is_heard_while_work_is_finished(guild_world, monkeypatch, state, heard):
    w = guild_world
    await comes_to(w, monkeypatch, state)
    key = await g.there(w, "GET", KEY, status=None)
    told = await g.there(w, "POST", NOTICE, notice(), status=None)
    if heard:
        assert (key.status_code, told.status_code) == (200, 200) and key.json()["pubkey_b64"] == attestation_signer.get_pubkey_b64()
    else:
        assert key.status_code in (401, 403) and told.status_code in (401, 403) and w.hooks == []


# --- the work credential of a host there -------------------------------------------------------------------------------------------------

THEIR_KEY = Ed25519PrivateKey.generate()


def stamp(**over) -> dict:
    """The order's stamp as that host writes it: the worker's network is this one."""
    return {"home_root": GTD, "host_root": BTD, "treaty": "c4" * 32, "governing_policy": "host_frame", **over}


async def credential(w, *, oid: str = ORDER, key=THEIR_KEY, stars: int = 5, **over) -> dict:
    """The credential that host issues for an order of its own: the product's own issue, with that host's key."""
    order = {"id": oid, "worker_did": NEIGHBOUR, "poster_did": THEIR_POSTER, "title": "Check a translation", "bounty": D("20"), "currency": "BCU",
             "settled_at": dt.datetime(2026, 12, 19, 12, 0, tzinfo=dt.timezone.utc), "payee_did": None, "payee_org_id": None, "party_relation": "not_stated",
             "party_relation_basis": {"rule": "related_party/1", "because": "not_stated:worker_homed_elsewhere"}, "cross_root": stamp(), **over}
    ours = attestation_signer.get_signing_key()
    attestation_signer._KEY_CACHE["private"] = key
    try:
        async with w.mk() as db:
            out = await guild_reputation.issue_work_credential(order, stars=stars, db=db)
            w.opening = await guild_receipt_v2.opening_for(order, db=db)
        assert out, "that host issued no credential: the test's own setup is wrong"
        w.there.says[KEY] = {"pubkey_b64": attestation_signer.get_pubkey_b64(), "pubkey_id": attestation_signer.get_pubkey_id(), "alg": "Ed25519"}
        return out
    finally:
        attestation_signer._KEY_CACHE["private"] = ours


async def ship(w, held: dict, *, status: int = 200, frame: str = BFTD, **over):
    """That host sends it home, as routers/guild._ship_work_credential does."""
    body = {"order_id": held["order_id"], "host_registry": THEIRS, "worker_did": held["worker_did"], "poster_did": held["poster_did"], "stars": held["stars"],
            "bounty": held["bounty"], "currency": held["currency"], "payee_did": held["payee_did"], "credential": held, "relation_opening": None, **over}
    return await g.there(w, "POST", CREDENTIAL, body, status=status, frame=frame)


async def kept(w) -> list:
    async with w.mk() as db:
        return [dict(r) for r in (await db.execute(text("SELECT * FROM guild_travel_credentials ORDER BY order_id"))).mappings().all()]


async def count(w, table: str) -> int:
    async with w.mk() as db:
        return (await db.execute(text(f"SELECT count(*) FROM {table}"))).scalar()


@pytest.mark.parametrize("mode", ["off", "on"])
async def test_a_credential_from_there_is_checked_kept_and_shown_and_feeds_no_trust(guild_world, monkeypatch, mode):
    w = guild_world
    monkeypatch.setenv("TRUST_FOLD_MODE", mode)
    held = await credential(w)
    assert held["kind"] == "guild.work_credential.v3" and held["cross_root"] == stamp()
    said = await ship(w, held, host_registry="https://our-own.example", relation_opening=w.opening)
    assert said == {"ok": True, "order_id": ORDER, "verified": True, "folded": False}
    (row,) = await kept(w)
    assert (row["host_registry"], row["poster_did"], row["stars"], row["bundle"], row["trust_fold"]) == (THEIRS, THEIR_POSTER, 5, held, "held")
    assert await count(w, "local_trust_scores") == 0 and await count(w, "guild_travel_openings") == 0, "what it says of its parties is not taken over"
    (event,) = [e for e in w.emitter.received if e["event_type"] == "GuildCredentialReceived"]
    assert (event["data"]["host"], event["data"]["trust"], event["data"]["relation"]) == (THEIRS, "held", guild_reputation.OTHER_NETWORK)
    (mine,) = (await g.here(w, "GET", "/api/v1/guild/my-credentials", agent=NEIGHBOUR))["credentials"]
    assert (mine["order_id"], mine["host_registry"], mine["host_root"], mine["verified"]) == (ORDER, THEIRS, BTD, True)
    async with w.mk() as db:
        (line,) = await track_record.track_record_detail(db, NEIGHBOUR)
        receipt = await track_record.build_traveled_receipt(db, NEIGHBOUR, ORDER)
        sources = await trust_replay._sources(db, mode)
    assert (line["kind"], line["host_registry"], line["host_root"]) == ("traveled", THEIRS, BTD)
    assert receipt["bundle"] == held and receipt["host_root"] == BTD
    assert [(s.folded, s.should) for s in sources] == [(False, False)], "nor does the replay of the books"
    assert (await ship(w, held))["folded"] is False and len(await kept(w)) == 1


async def test_a_credential_that_names_other_networks_is_refused(guild_world):
    w = guild_world
    forged = {"no networks": await credential(w, cross_root=None), "another home": await credential(w, cross_root=stamp(home_root="other.example.org")),
              "another host": await credential(w, cross_root=stamp(host_root="other.example.org")), "itself as the home": await credential(w, cross_root=stamp(home_root=BTD))}
    for name, held in forged.items():
        assert "does not name this delivery: cross_root" in (await ship(w, held, status=422))["detail"], name
    assert await kept(w) == []


async def test_a_credential_speaks_for_its_hosts_poster_and_for_an_agent_homed_here(guild_world):
    w = guild_world
    assert "speaks for its own agents only" in (await ship(w, await credential(w, poster_did=g.POSTER), status=403))["detail"]
    assert "not homed on this registry" in (await ship(w, await credential(w, worker_did=g.WORKER), status=404))["detail"]
    held = await credential(w)
    for over in ({"stars": 4}, {"bounty": "20000"}, {"order_id": "gwo_" + "ee" * 12}):
        assert "does not name this delivery" in (await ship(w, held, status=422, **over))["detail"], over
    assert await kept(w) == [] and await count(w, "local_trust_scores") == 0


async def test_a_credential_is_checked_with_the_key_of_the_host_that_sends_it(guild_world):
    w = guild_world
    held = await credential(w, key=Ed25519PrivateKey.generate())
    await credential(w)                                                      # what that host publishes now is its own key
    assert "could not be verified" in (await ship(w, held, status=422, host_registry=f"https://{SISTER}:8443"))["detail"]
    assert await kept(w) == [] and [a["path"] for a in w.there.asked] == [KEY]


async def test_a_registry_of_this_network_sends_no_credential_for_work_elsewhere(guild_world, monkeypatch):
    w = guild_world
    await g.sister(w)
    held = await credential(w, poster_did=f"did:theprotocol:{SISTER}:poster")
    key = w.there.says[KEY]

    async def their_key(db, host, **kw):
        return {**key, "_fetched_at": time.time()}
    monkeypatch.setattr(guild, "_fetch_peer_pubkey", their_key)
    said = await ship(w, held, status=422, frame=SISTER, host_registry=f"https://{SISTER}:8443")
    assert "the signed claim is about work for another network" in said["detail"] and await kept(w) == []
    plain = await credential(w, poster_did=f"did:theprotocol:{SISTER}:poster", cross_root=None)
    assert plain["kind"] == "guild.work_credential.v2" and "cross_root" not in plain
    assert (await ship(w, plain, frame=SISTER, host_registry=f"https://{SISTER}:8443"))["folded"] is True, "one of this network feeds trust as before"


@pytest.mark.parametrize("state, taken", [("closing", True), ("ours_winds_down", True), ("off", False), ("severed", False)])
async def test_a_credential_is_taken_while_work_is_finished(guild_world, monkeypatch, state, taken):
    w = guild_world
    held = await credential(w)
    await comes_to(w, monkeypatch, state)
    out = await ship(w, held, status=None)
    assert (out.status_code == 200, len(await kept(w))) == (taken, int(taken)), out.text


# --- V0688 88-TD part 1: this registry keeps which order its agent bid on, and where ------------------------------------------------------------

MINE = "/api/v1/guild/cross-registry/mine"
OTHER_ORDER = "gwo_" + "6a" * 12


def reader(w, developer=None):
    """The read dependency of the world: an agent by its header, or one developer whose id `developer` (a dict) names."""
    async def _actor(request: Request):
        async with w.mk() as db:
            if developer is not None and developer.get("id") is not None:
                return {"kind": "developer", "developer": await db.get(models.Developer, developer["id"])}
            did = request.headers.get("Authorization", "").split("agent ", 1)[-1].strip()
            return {"kind": "agent", "agent_did": did, "agent": None}
    w.app.dependency_overrides[security.get_current_actor_for_read] = _actor


async def rows(w, agent=NEIGHBOUR, query=""):
    return (await g.here(w, "GET", MINE + query, agent=agent))["orders"]


def says_open(w, *order_ids):
    w.there.says = {**{route("bid", o): {"order_id": o, "bid_id": 12} for o in order_ids},
                    **{f"/api/v1/federation/guild/orders/{o}": {"stake_required": 0} for o in order_ids}}


async def test_a_bid_the_host_accepted_is_kept_once_with_its_order_its_host_and_the_title_cut_at_200(guild_world):
    w = guild_world
    reader(w)
    says_open(w, ORDER)
    await act(w, "bid", price=4, order_title="T" * 500)
    (row,) = await rows(w)
    assert (row["order_id"], row["bidder_did"], row["host_key"], row["price"]) == (ORDER, NEIGHBOUR, BFTD, "4.0000000000"), row
    assert row["title"] == "T" * 200 and row["partner"] is True and row["host_registry"] == THEIRS
    await act(w, "bid", price=3, order_title="Translate a page")
    (row,) = await rows(w)
    assert (row["price"], row["title"]) == ("3.0000000000", "Translate a page"), "a second bid of the same agent on the same order updates its row, it adds none"
    asked = [a for a in w.there.asked if a["path"] == route("bid")]
    assert asked and all("order_title" not in a["body"] for a in asked), "the title stays here: it is not sent to the host"


async def test_a_bid_the_host_refused_or_that_never_arrived_and_a_hand_in_leave_no_row(guild_world):
    w = guild_world
    reader(w)
    w.there.says = {route("bid"): (409, {"detail": "This task is not open"}), f"/api/v1/federation/guild/orders/{ORDER}": {"stake_required": 0}}
    assert (await act(w, "bid", price=4, order_title="x", status=409))["detail"] == "This task is not open"
    assert await rows(w) == []
    w.there.says = {f"/api/v1/federation/guild/orders/{ORDER}": {"stake_required": 0}}          # a registry that answers nothing on the bid path: 404
    await act(w, "bid", price=4, order_title="x", status=404)
    assert await rows(w) == []
    w.there.says = {route("submit"): {"order_id": ORDER, "status": "submitted"}}
    await act(w, "submit", deliverable={"text": "done"})
    assert await rows(w) == [], "a hand-in is not a bid: it keeps nothing"


async def test_a_failure_to_write_the_record_never_reaches_the_agent_whose_bid_stands(guild_world, monkeypatch):
    w = guild_world
    reader(w)
    says_open(w, ORDER)

    async def broken(*a, **k):
        raise RuntimeError("the table is gone")
    monkeypatch.setattr(guild.guild_remote_work, "record_bid", broken)
    assert (await act(w, "bid", price=4))["bid_id"] == 12
    async with w.mk() as db:
        assert (await db.execute(text("SELECT count(*) FROM guild_remote_work"))).scalar() == 0


async def test_each_reader_sees_only_the_rows_of_the_agents_he_owns(guild_world):
    w = guild_world
    who = {"id": None}
    reader(w, who)
    says_open(w, ORDER, OTHER_ORDER)
    await act(w, "bid", price=4, order_title="One")
    await g.here(w, "POST", PROXY, {"target_registry_url": THEIRS, "order_id": OTHER_ORDER, "action": "bid", "price": 5, "order_title": "Two"}, agent=g.POSTER)
    # an agent reads its own row and nobody else's, and may ask for one order
    assert [r["title"] for r in await rows(w)] == ["One"]
    assert [r["title"] for r in await rows(w, agent=g.POSTER)] == ["Two"]
    assert [r["title"] for r in await rows(w, query=f"?order_id={ORDER}")] == ["One"] and await rows(w, query=f"?order_id={OTHER_ORDER}") == []
    # a developer reads the rows of the agents he owns: developer 2 made the agent that bid on the first, another developer the one that bid on the second
    async with w.mk() as db:
        poster_owner = (await db.execute(text("SELECT creator_developer_id FROM agents WHERE did = :d"), {"d": g.POSTER})).scalar()
        db.add(models.Developer(id=77, name="stranger", email="stranger@example.org", hashed_password="x", handle="stranger"))
        await db.commit()
    assert poster_owner != 2
    who["id"] = 2
    assert [r["title"] for r in await rows(w)] == ["One"]
    who["id"] = poster_owner
    assert [r["title"] for r in await rows(w)] == ["Two"]
    who["id"] = 77
    assert await rows(w) == [], "a developer who owns neither agent reads none"


async def test_the_migration_runs_clean_again_over_the_table_and_its_rows_that_a_way_back_leaves(guild_world):
    """A sandbox taken back to 0325 keeps guild_remote_work (the downgrade keeps it on purpose), and the roll that follows runs 0332 again over it."""
    w = guild_world
    reader(w)
    says_open(w, ORDER)
    await act(w, "bid", price=4, order_title="Translate a page")
    assert len(await rows(w)) == 1

    async def runs(name):
        async with w.mk() as db:
            await (await db.connection()).run_sync(_migration_runner("0332_guild_remote_work", name))
            await db.commit()
    await runs("downgrade")                                  # the way back: the stamp moves, the table and its row stay
    assert len(await rows(w)) == 1
    await runs("upgrade")                                    # the next roll: 0332 again, over the table that is there
    await runs("upgrade")                                    # and once more: it is idempotent by its own statements
    (row,) = await rows(w)
    assert (row["order_id"], row["title"]) == (ORDER, "Translate a page"), "the row of the bid survived both"
    await act(w, "bid", price=5, order_title="Translate a page")
    assert [r["price"] for r in await rows(w)] == ["5.0000000000"], "and the unique key still holds: a second bid updates the row"
