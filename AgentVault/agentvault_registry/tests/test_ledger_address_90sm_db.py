"""V0691 90-SM B2: an address of another registry that only a peer named is handed to a ledger only after the server there
has shown that it is the receiver's registry. Peer rows and agent cards on a real database; the handshake and the
topology memory are replaced."""
from __future__ import annotations

import json
import os
import socket
import ssl
import types

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import database, models  # noqa: E402
from agentvault_registry.routers import agent_locations  # noqa: E402
from agentvault_registry.routers import teg_integration as ti  # noqa: E402

TD, FAR = "net.example", "far.example"
CRAWL, PERSON = "bfs-discovered@theprotocol.cloud", "admin@example.org"
# name, address, contact: a sibling operator a crawl wrote, and another network an administrator wrote
ROWS = [("lisbon", "https://lisbon.example.net:8443", CRAWL), ("asia", "https://asia.set.example.net:8443", PERSON)]
RECEIVER = f"did:theprotocol:{TD}:11111111-1111-1111-1111-111111111111"
UNNAMED = "did:theprotocol:22222222-2222-2222-2222-222222222222"
SEEN = {"registry-lisbon": "https://lisbon.crawled.example.net:8443", "registry-asia": "https://asia.crawled.example.net:8443",
        "registry-porto": "https://porto.crawled.example.net:8443"}


def _operator(name, td=TD):
    return f"spiffe://{td}/operator/{name}/registry"


@pytest.fixture
async def world(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as db:
        db.add(models.Developer(id=1, name="a", email="a@example.org", hashed_password="x", handle="a", is_verified=True))
        await db.flush()
        for name, url, contact in ROWS:
            db.add(models.PeerRegistry(owner_developer_id=1, name=name, base_url=url, admin_contact_email=contact,
                                       status="ACTIVE", discovery_auth_info={}, trust_domain=TD))
        await db.commit()
    monkeypatch.setattr(database, "AsyncSessionLocal", sessions)

    async def seen(registry_id):
        return SEEN.get(registry_id)

    async def no_topology(db):
        return []
    asked, names = [], {}

    def identity(base, timeout=5.0):
        asked.append(base)
        shown = names.get(base)
        if shown is None:
            raise ConnectionError("nobody there")
        if isinstance(shown, BaseException):
            raise shown
        return shown
    monkeypatch.setattr(ti, "_resolve_target_teg_url", seen)
    monkeypatch.setattr(agent_locations, "_compute_trusted_registries", no_topology)
    monkeypatch.setattr(ti, "_teg_server_identity", identity)
    monkeypatch.setattr(ti, "_teg_dial_url", lambda url: url)
    monkeypatch.setattr(ti, "_to_internal_mtls_url", lambda url: url)
    monkeypatch.delenv("FX_ROUTE_PEERS", raising=False)
    ti._forget_shown_names()
    async with sessions() as db:
        yield types.SimpleNamespace(db=db, asked=asked, names=names, sessions=sessions)
    ti._forget_shown_names()
    await engine.dispose()


async def _refused(world, registry_id="registry-lisbon", receiver=RECEIVER):
    with pytest.raises(HTTPException) as refusal:
        await ti._peer_ledger_address(world.db, registry_id, receiver)
    assert refusal.value.status_code == 503
    assert refusal.value.detail == f"{ti.NOT_ITS_OWN_NAME} (no funds moved)"


@pytest.mark.parametrize("shown", [[_operator("porto")], [_operator("lisbon", FAR)], [], [_operator("lisbon"), _operator("porto")],
                                   [f"spiffe://{FAR}/service/registry"], [f"spiffe://{TD}/agent/lisbon"],
                                   ssl.SSLCertVerificationError("not ours"), ValueError("not an https address")],
                         ids=["another-operator", "another-network", "no-id", "two-ids", "another-networks-service",
                              "not-a-registry", "an-untrusted-certificate", "cannot-be-read"])
async def test_a_crawled_address_that_is_not_shown_to_be_the_receivers_is_refused(world, shown):
    world.names[SEEN["registry-lisbon"]] = shown
    await _refused(world)
    await _refused(world)
    assert len(world.asked) == 2, "a no must not be kept"


@pytest.mark.parametrize("silence", [None, ConnectionRefusedError(), socket.gaierror("no such name"), TimeoutError(),
                                     OSError(113, "no route to host")],
                         ids=["closed", "refused", "no-such-name", "too-slow", "unreachable"])
async def test_a_registry_that_does_not_answer_is_said_as_that(world, silence):
    world.names[SEEN["registry-lisbon"]] = silence
    with pytest.raises(HTTPException) as refusal:
        await ti._peer_ledger_address(world.db, "registry-lisbon", RECEIVER)
    assert refusal.value.status_code == 503 and refusal.value.detail == f"{ti.REGISTRY_SILENT} (no funds moved)"


async def test_a_partner_roots_row_is_not_believed_with_its_address(world):
    world.db.add(models.PeerRegistry(owner_developer_id=1, name="registry-lisbon", admin_contact_email=PERSON,
                                     base_url="https://partner.example.net:8443", status="ACTIVE",
                                     discovery_auth_info={}, peer_type="partner"))
    await world.db.commit()
    world.names[SEEN["registry-lisbon"]] = [_operator("lisbon")]
    assert await ti._peer_ledger_address(world.db, "registry-lisbon", RECEIVER) == SEEN["registry-lisbon"]


@pytest.mark.parametrize("shown", [_operator("Lis-bon"), f"spiffe://{TD}/service/registry"], ids=["operator", "the-network"])
async def test_a_crawled_address_shown_to_be_the_receivers_is_handed_on_and_remembered(world, shown):
    world.names[SEEN["registry-lisbon"]] = [shown, "https://not-a-spiffe-id"]
    for _ in range(2):
        assert await ti._peer_ledger_address(world.db, "registry-lisbon", RECEIVER) == SEEN["registry-lisbon"]
    assert world.asked == [SEEN["registry-lisbon"]]


async def test_an_administrators_row_is_paid_at_its_own_address_unasked(world):
    assert await ti._peer_ledger_address(world.db, "registry-asia", RECEIVER) == "https://asia.set.example.net:8443"
    assert world.asked == []


async def test_a_did_without_an_issuer_takes_the_source_stored_with_its_card(world):
    world.names[SEEN["registry-lisbon"]] = [_operator("lisbon")]
    await _refused(world, receiver=UNNAMED)
    assert world.asked == [], "with no trust domain to compare nothing is asked"
    world.db.add(models.AgentCard(developer_id=1, agent_did=UNNAMED, name="x", card_data={"federation_metadata": {
        "source_registry": f"spiffe://{TD}/operator/lisbon/registry"}}))
    await world.db.commit()
    assert await ti._peer_ledger_address(world.db, "registry-lisbon", UNNAMED) == SEEN["registry-lisbon"]


async def test_a_read_without_a_receiver_has_the_router_of_this_registrys_own_exchange_entry(world, monkeypatch):
    world.names[SEEN["registry-lisbon"]] = [_operator("lisbon")]
    await _refused(world, receiver=None)
    monkeypatch.setenv("FX_ROUTE_PEERS", json.dumps([{"registry_id": "lisbon", "router_did": RECEIVER, "currency": "X"}]))
    assert await ti._peer_ledger_address(world.db, "registry-lisbon") == SEEN["registry-lisbon"]


async def test_the_exchange_asks_the_same(world, monkeypatch):
    monkeypatch.setattr(ti, "_dest_teg_sidecar_host", lambda *a: "")
    world.names[SEEN["registry-lisbon"]] = [_operator("porto")]
    for db in (world.db, None):          # with the caller's session and with one of its own
        with pytest.raises(HTTPException) as refusal:
            await ti._resolve_dest_teg_mtls_base("teg-lisbon", "registry-lisbon", db=db, receiver_did=RECEIVER)
        assert refusal.value.status_code == 503
    world.names[SEEN["registry-lisbon"]] = [_operator("lisbon")]
    assert await ti._resolve_dest_teg_mtls_base("teg-lisbon", "registry-lisbon", db=world.db,
                                                receiver_did=RECEIVER) == SEEN["registry-lisbon"]


@pytest.mark.parametrize("name,sent", [("porto", False), ("lisbon", True)])
async def test_a_leg_of_a_route_asks_before_it_names_or_sends_anything(world, monkeypatch, name, sent):
    world.names[SEEN["registry-lisbon"]] = [_operator(name)]
    calls = []

    class _Client:
        async def post(self, url, json=None, **_):
            step = url.rsplit("/", 1)[-1]
            calls.append((step, json.get("url") or json.get("target_teg_url")))
            code = 200 if step == "add-partner" else 402      # the ledger refuses the send: the leg ends
            return types.SimpleNamespace(status_code=code, headers={}, text="{}", json=lambda: {})

    async def token(*a, **k):
        return "Bearer t"
    monkeypatch.setattr(ti, "get_teg_token_for_agent", token)
    monkeypatch.setattr(ti, "_get_teg_client", lambda: _Client())
    ok, why, *_ = await ti._fx_route_1to1_2pc(
        world.db, sender_agent=types.SimpleNamespace(id=1), sender_did="did:theprotocol:gw", receiver_did=RECEIVER,
        amount="2.0", target_teg_id="teg-lisbon", target_registry_id="registry-lisbon", target_peer=None, memo="m")
    assert ok is False
    if sent:
        assert calls[0] == ("add-partner", SEEN["registry-lisbon"]) and ("transfer", SEEN["registry-lisbon"]) in calls
    else:
        assert calls == [] and ti.NOT_ITS_OWN_NAME in str(why) and why.nothing_moved


# -- V0691 90-SM: a row is found by its trust domain and its name, never by a name that only reads alike -------------------------


async def _add(world, name, url, *, td=TD, contact=PERSON):
    world.db.add(models.PeerRegistry(owner_developer_id=1, name=name, base_url=url, admin_contact_email=contact, status="ACTIVE",
                                     discovery_auth_info={}, trust_domain=td))
    await world.db.commit()


async def test_of_two_rows_that_read_alike_the_one_of_the_receivers_trust_domain_is_paid(world):
    await _add(world, "Porto", "https://porto.far.example.net:8443", td=FAR)      # the lower id
    await _add(world, "porto", "https://porto.set.example.net:8443")
    assert await ti._peer_ledger_address(world.db, "registry-porto", RECEIVER) == "https://porto.set.example.net:8443"
    assert world.asked == []


async def test_where_the_row_of_the_receivers_trust_domain_is_a_crawls_the_server_is_asked(world):
    await _add(world, "Porto", "https://porto.far.example.net:8443", td=FAR)
    await _add(world, "porto", "https://porto.elsewhere.example.net:8443", contact=CRAWL)
    world.names[SEEN["registry-porto"]] = [_operator("porto")]
    assert await ti._peer_ledger_address(world.db, "registry-porto", RECEIVER) == SEEN["registry-porto"]
    assert world.asked == [SEEN["registry-porto"]]


@pytest.mark.parametrize("shown", ["porto", "lisbon"], ids=["it-is-that-one", "it-is-not"])
async def test_two_rows_of_one_trust_domain_that_both_answer_are_not_chosen_between(world, shown):
    await _add(world, "Porto", "https://porto.one.example.net:8443")
    await _add(world, "porto", "https://porto.two.example.net:8443")
    world.names[SEEN["registry-porto"]] = [_operator(shown)]
    if shown == "porto":
        assert await ti._peer_ledger_address(world.db, "registry-porto", RECEIVER) == SEEN["registry-porto"]
    else:
        await _refused(world, "registry-porto")
    assert world.asked == [SEEN["registry-porto"]]


@pytest.mark.parametrize("row", ["sandbox-beta", "Sandbox Beta", "registry-sandbox-beta"])
async def test_a_name_with_the_payment_paths_prefix_finds_its_row(world, row):
    await _add(world, row, "https://beta.set.example.net:8443")
    assert await ti._peer_ledger_address(world.db, "registry-sandbox-beta", RECEIVER) == "https://beta.set.example.net:8443"
    assert world.asked == []


async def test_with_no_trust_domain_known_only_a_single_row_of_an_administrator_is_taken(world):
    assert await ti._peer_ledger_address(world.db, "registry-asia") == "https://asia.set.example.net:8443"
    await _add(world, "Asia", "https://asia.other.example.net:8443", td=FAR)
    await _refused(world, "registry-asia", receiver=None)
    assert world.asked == []

