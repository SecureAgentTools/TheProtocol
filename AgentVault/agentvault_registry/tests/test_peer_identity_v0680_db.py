"""V0680 80-PT (order gwo_8e3e51c54934c369b54777c4): a peer is known by its trust domain, on a REAL PostgreSQL through the real readers.

Sandbox Gallery's shape (2026-11-29): its federation row for Sandbox Alpha is `sbx-alpha` (the federate step's slug, the federation lane
https://...:8443), Alpha's signed card says `Sandbox Alpha` (and its public console), and the fan-out inserted a card-named `discovered`
twin within two minutes. Pinned, each through the function the product runs:
  * the registry-card fan-out's pull (FederationSyncWorker._pull_registry_cards_via_fanout, the wire replaced by the peer's answer)
    inserts no twin of a frame it knows by trust domain, and still learns an operator and a frame of an unknown trust domain as before;
  * the Guild's home check (routers/guild._caller_is) and chat federation's (services/chat_federation.caller_is) take the frame's own
    caller for its home, whichever of the two rows the home's address answers to; another trust domain is not the home;
  * the cross-registry transfer's receiver lookup (routers/teg_integration._resolve_receiver_registry) finds the frame's row from a
    mirrored card's source (its service identity, or /registry/<card name>), whatever that row is named and whatever the twin's state;
    a source of another trust domain under the same name finds nothing of Alpha's;
  * discover (routers/agent_cards.discover_agent_cards) and the focused subset count the frame's cards as foreign again.
RED before: the fan-out inserted the twin; the home checks refused while the twin was active; the receiver lookup answered the twin's
slug or nothing; discover's foreign count missed every card of the slug-named frame. Skipped unless ORGS_TEST_DB names a throwaway
database it may WIPE.
"""
from __future__ import annotations

import os
import uuid
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402

OWN_TD = "sandbox-g.test"                               # the registry under test, Sandbox Gallery
A_TD, B_TD, X_TD = "sandbox-a.test", "sandbox-b.test", "elsewhere.test"
ALPHA_LANE, ALPHA_CONSOLE = "https://alpha.example:8443", "https://alpha.example"
# the fan-out's harness dials its parent over http (an https parent needs the SVID's client certificate: "no mTLS cert; skip"); the
# frame row's address still differs from the one Alpha's own card gives, as the federation lane does from the console
FANOUT_LANE = "http://alpha.example:8443"
RECEIVER = "did:theprotocol:sandbox-a.test:courier01"
KW = dict(q=None, origins=None, pricing=None, tag=None, verified_only=False, active_24h=False, encircled_only=False,
          foreign_only=False, answerable_only=False, bonded_only=False, include_unbonded=None, sort="newest",
          limit=30, offset=0, viewer=None)


def card(name, td, *, frame, ccy=None):
    return {"identity": {"registry_name": name, "trust_domain": td,
                         "spiffe_id": f"spiffe://{td}/registry/{name.lower().replace(' ', '-')}",
                         "tier": "sovereign-mainframe" if frame else "cloud-operator"},
            "federation": {"is_sovereign_frame": bool(frame)},
            "fees": {"settlement_currency": ccy or td.split(".")[0].upper()},
            "lifecycle": {"card_etag": "e1"}}


def entry(name, td, url, *, frame):
    return {"peer_name": name, "base_url": url, "trust_domain": td, "card": card(name, td, frame=frame), "card_etag": "e1",
            "card_signature_verified": True}


@pytest.fixture
async def world(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as db:
        db.add(models.Developer(id=1, name="admin", email="admin@example.org", hashed_password="x", handle="admin", is_verified=True,
                                is_admin=True))
        await db.commit()
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", OWN_TD)
    monkeypatch.setenv("FRAME_CURRENCY", "SBXG")
    for k in ("REGISTRY_FEDERATION_NAME", "REGISTRY_CARD_FANOUT_MODE", "REPUTATION_BOND_MODE", "ENFORCEMENT_PROPAGATION_MODE",
              "QUANTUM_WORKLOADS_MODE"):
        monkeypatch.delenv(k, raising=False)
    from agentvault_registry.config import settings
    monkeypatch.setattr(settings, "REGISTRY_NAME", "sandbox-g")
    yield SimpleNamespace(mk=mk)
    await engine.dispose()


async def row(w, name, td, url, *, peer_type="discovered", cached=None, status="ACTIVE"):
    async with w.mk() as db:
        r = models.PeerRegistry(owner_developer_id=1, name=name, base_url=url, admin_contact_email="ops@example.org", status=status,
                                discovery_auth_info={}, peer_type=peer_type, trust_domain=td, cached_registry_card=cached)
        db.add(r)
        await db.commit()
        return r.id


async def rows(w):
    async with w.mk() as db:
        return {r.name: r for r in (await db.execute(select(models.PeerRegistry))).scalars().all()}


async def gallery(w, twin="INACTIVE"):
    """Gallery's table: Alpha's frame row named by the slug (with Alpha's signed card, as the direct sync caches it), Beta's named as
    its card, and Alpha's card-named twin in the given state (None: not there)."""
    await row(w, "sbx-alpha", A_TD, ALPHA_LANE, peer_type="frame", cached=card("Sandbox Alpha", A_TD, frame=True))
    await row(w, "Sandbox Beta", B_TD, "https://beta.example:8443", peer_type="frame", cached=card("Sandbox Beta", B_TD, frame=True))
    if twin:
        await row(w, "Sandbox Alpha", A_TD, ALPHA_CONSOLE, cached=card("Sandbox Alpha", A_TD, frame=True), status=twin)


async def mirror(w, did, origin, source, name="Courier"):
    async with w.mk() as db:
        db.add(models.AgentCard(id=uuid.uuid4(), developer_id=1, agent_did=did, name=name, description="a mirrored card",
                                is_active=True, unlisted=False,
                                card_data={"name": name, "federation_metadata": {"origin_registry_name": origin, "source_registry": source}}))
        await db.commit()


# ── the fan-out ───────────────────────────────────────────────────────────────


async def pull(w, monkeypatch, answer, parent_name):
    from agentvault_registry.background_tasks import federation_sync as fs

    class _Resp:
        status_code = 200

        def json(self):
            return answer

    class _Client:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, **kw):
            return _Resp()
    monkeypatch.setattr(fs, "AsyncSessionLocal", w.mk)
    monkeypatch.setattr(fs.peer_reader, "client", lambda site, *, cls, mode, page=None, items=None, **cfg: _Client(**cfg))
    async with w.mk() as db:
        parent = (await db.execute(select(models.PeerRegistry).where(models.PeerRegistry.name == parent_name))).scalar_one()
    await fs.FederationSyncWorker()._pull_registry_cards_via_fanout([parent], f"spiffe://{OWN_TD}/registry/sandbox-g")


@pytest.mark.asyncio
async def test_the_fanout_inserts_no_twin_of_a_frame_it_knows_by_trust_domain(world, monkeypatch):
    await row(world, "sbx-alpha", A_TD, FANOUT_LANE, peer_type="frame")        # the invitation's row: the slug, the federation lane
    await pull(world, monkeypatch, [
        entry("Sandbox Alpha", A_TD, ALPHA_CONSOLE, frame=True),                  # Alpha's own card: its card name, its console
        entry("sbxalphaop", A_TD, "https://alphaop.example", frame=False),         # Alpha's operator, not known here: learned as before
        entry("Sandbox Beta", B_TD, "https://beta.example", frame=True),           # a frame of a trust domain with no row: learned as before
    ], "sbx-alpha")
    got = await rows(world)
    assert sorted(got) == ["Sandbox Beta", "sbx-alpha", "sbxalphaop"], sorted(got)
    assert got["sbx-alpha"].peer_type == "frame" and got["sbx-alpha"].status == "ACTIVE"
    assert got["sbx-alpha"].cached_registry_card is None                          # a frame row takes no fan-out card, as before
    assert got["sbxalphaop"].peer_type == "discovered" and got["Sandbox Beta"].peer_type == "discovered"


@pytest.mark.asyncio
async def test_the_fanout_leaves_an_existing_twin_as_it_is(world, monkeypatch):
    await row(world, "sbx-alpha", A_TD, FANOUT_LANE, peer_type="frame")
    await row(world, "Sandbox Alpha", A_TD, ALPHA_CONSOLE, cached=card("Sandbox Alpha", A_TD, frame=True), status="INACTIVE")
    await pull(world, monkeypatch, [entry("Sandbox Alpha", A_TD, ALPHA_CONSOLE, frame=True)], "sbx-alpha")
    got = await rows(world)
    assert sorted(got) == ["Sandbox Alpha", "sbx-alpha"] and got["Sandbox Alpha"].status == "INACTIVE"


# ── the home checks ───────────────────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("twin", ["ACTIVE", "INACTIVE"])
async def test_the_home_checks_take_the_frames_own_caller_whichever_row_its_address_answers(world, twin):
    from agentvault_registry.routers import guild
    from agentvault_registry.services import chat_federation
    await gallery(world, twin)
    svid = f"spiffe://{A_TD}/service/registry"
    async with world.mk() as db:
        assert await guild._caller_is(db, svid, ALPHA_CONSOLE) is True
        assert await chat_federation.caller_is(db, svid, ALPHA_CONSOLE) is True
        assert await guild._caller_is(db, svid, ALPHA_LANE) is True
        assert await guild._caller_is(db, f"spiffe://{B_TD}/service/registry", ALPHA_CONSOLE) is False   # Beta is not Alpha's home
        assert await guild._caller_is(db, f"spiffe://{X_TD}/service/registry", ALPHA_CONSOLE) is False   # nor a stranger
        assert await guild._caller_is(db, svid, None) is False


# ── the transfer's receiver lookup ────────────────────────────────────────────


def _no_network(monkeypatch):
    from agentvault_registry.routers import agent_locations

    async def _none(db):
        return []

    def _refuse(*a, **k):
        raise RuntimeError("no network in this test")
    monkeypatch.setattr(agent_locations, "_compute_trusted_registries", _none)
    monkeypatch.setattr(agent_locations, "_crawl_client", _refuse)


@pytest.mark.asyncio
@pytest.mark.parametrize("twin", ["ACTIVE", "INACTIVE", None])
@pytest.mark.parametrize("source", [f"spiffe://{A_TD}/service/registry", f"spiffe://{A_TD}/registry/sandbox-alpha"])
async def test_the_receiver_lookup_finds_the_frames_row_whatever_it_is_named(world, monkeypatch, twin, source):
    from agentvault_registry.routers import teg_integration as ti
    _no_network(monkeypatch)
    await gallery(world, twin)
    await mirror(world, RECEIVER, "Sandbox Alpha", source)
    async with world.mk() as db:
        assert await ti._resolve_receiver_registry(db, RECEIVER) == ("teg-layer-sbx-alpha", "registry-sbx-alpha")


@pytest.mark.asyncio
async def test_a_source_of_another_trust_domain_under_the_same_name_finds_nothing_of_alphas(world, monkeypatch):
    from agentvault_registry.routers import teg_integration as ti
    _no_network(monkeypatch)
    await gallery(world, None)
    await mirror(world, RECEIVER, "Sandbox Alpha", f"spiffe://{X_TD}/registry/sandbox-alpha")
    async with world.mk() as db:
        assert await ti._resolve_receiver_registry(db, RECEIVER) == (None, None)


# ── discover ──────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_discover_and_the_focused_subset_count_the_frames_cards_as_foreign(world):
    from agentvault_registry.routers import agent_cards as ac
    await gallery(world, "INACTIVE")
    await mirror(world, "did:theprotocol:sandbox-a.test:one", "Sandbox Alpha", f"spiffe://{A_TD}/service/registry", "Alpha One")
    await mirror(world, "did:theprotocol:sandbox-a.test:two", "Sandbox Alpha", f"spiffe://{A_TD}/registry/sandbox-alpha", "Alpha Two")
    await mirror(world, "did:theprotocol:sandbox-b.test:one", "Sandbox Beta", f"spiffe://{B_TD}/registry/sandbox-beta", "Beta One")
    async with world.mk() as db:
        page = await ac.discover_agent_cards(db=db, **{**KW, "foreign_only": True})
        assert page["total"] == 3, page["total"]
        assert sorted(i.get("name") for i in page["items"]) == ["Alpha One", "Alpha Two", "Beta One"]
    async with world.mk() as db:                        # its own session, as its own request has
        sub = await ac._list_focused_subset(db, bearing_encirclement=False, foreign_only=True, limit=10)
        assert sorted((i["name"], i.get("settlement_currency")) for i in sub["items"]) == [
            ("Alpha One", "SANDBOX-A"), ("Alpha Two", "SANDBOX-A"), ("Beta One", "SANDBOX-B")]
