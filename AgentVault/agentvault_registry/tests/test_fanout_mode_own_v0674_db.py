"""V0674 74-X2 (order gwo_7535e2950e4e8d5dc3dd9401; DESIGN_2026-11-21_DIRECTORY_REGISTRY_CARDS.md section 3.2, decided 2026-11-21 21:37Z), on a REAL
PostgreSQL through the REAL fan-out (the serving route routers/federation_sync.get_registry_cards_for_sync and the pull
background_tasks/federation_sync.FederationSyncWorker._pull_registry_cards_via_fanout): the registry-card fan-out gains mode `own`.

Pinned (the order's list): in mode own the route answers this registry's own card only, and the pull stores the peer's own card only and
inserts no name (no `discovered` row for a third registry, however many cards a peer in mode full still sends); mode full is unchanged and
stays the default. Beside them: in mode own a third registry's existing row is not overwritten by a relayed copy; the peer's own entry still
backfills its row's trust domain and stores its card where the row takes fan-out cards; an unknown mode reads as full. This removes the cause
of 73-F1's DUPLICATE_ENTRY (a third frame learned as `discovered` through the fan-out).

RED before: there was no mode: the route answered every cached card and the pull inserted every unknown name. Skipped unless ORGS_TEST_DB
names a throwaway database it may WIPE. The wire is replaced by the peer's answer (a list of entries, as the route returns them).
"""
from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402

OWN_TD = "sandbox-r.regulator.test"                       # the registry under test (its own card never comes back to it)
PARENT = {"name": "Sandbox Alpha", "td": "sandbox-a.test", "url": "http://alpha.example:8000"}


def card(name, td, etag="e1"):
    return {"identity": {"registry_name": name, "trust_domain": td, "spiffe_id": f"spiffe://{td}/registry/{name.lower().replace(' ', '-')}"},
            "lifecycle": {"card_etag": etag}}


def entry(name, td, url, etag="e1"):
    return {"peer_name": name, "base_url": url, "trust_domain": td, "card": card(name, td, etag), "card_etag": etag,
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
    monkeypatch.delenv("REGISTRY_FEDERATION_NAME", raising=False)
    monkeypatch.delenv("REGISTRY_CARD_FANOUT_MODE", raising=False)
    from agentvault_registry.config import settings
    monkeypatch.setattr(settings, "REGISTRY_NAME", "sandbox-r")
    yield SimpleNamespace(mk=mk)
    await engine.dispose()


async def row(w, name, td, url, *, peer_type="discovered", cached=None):
    async with w.mk() as db:
        by = "bfs-discovered@theprotocol.cloud" if peer_type == "discovered" else "ops@example.org"      # a crawl's row says so (90-SM B3)
        r = models.PeerRegistry(owner_developer_id=1, name=name, base_url=url, admin_contact_email=by, status="ACTIVE",
                                discovery_auth_info={}, peer_type=peer_type, trust_domain=td, cached_registry_card=cached)
        db.add(r)
        await db.commit()
        return r.id


async def rows(w):
    async with w.mk() as db:
        return {r.name: r for r in (await db.execute(select(models.PeerRegistry))).scalars().all()}


# ── the serving half ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────


async def serve(w, monkeypatch):
    from agentvault_registry.routers import federation_sync as route
    from agentvault_registry.services import registry_card_builder as rcb

    async def own_card(db=None, **kw):
        return card("Sandbox Regulator", OWN_TD)
    monkeypatch.setattr(rcb, "build_registry_card", own_card)
    async with w.mk() as db:
        out = await route.get_registry_cards_for_sync(db=db, spiffe_id="spiffe://sandbox-b.test/registry/sandbox-beta")
    return [e.peer_name for e in out]


@pytest.mark.asyncio
async def test_mode_full_answers_the_own_card_and_every_cached_card_as_today(world, monkeypatch):
    await row(world, "Far Frame", "far.test", "https://far.example", cached=card("Far Frame", "far.test"))
    await row(world, "Sandbox Alpha", "sandbox-a.test", "https://alpha.example", peer_type="frame", cached=card("Sandbox Alpha", "sandbox-a.test"))
    assert sorted(await serve(world, monkeypatch)) == ["Far Frame", "Sandbox Alpha", "Sandbox Regulator"]
    monkeypatch.setenv("REGISTRY_CARD_FANOUT_MODE", "sideways")                    # an unknown mode is full
    assert sorted(await serve(world, monkeypatch)) == ["Far Frame", "Sandbox Alpha", "Sandbox Regulator"]


@pytest.mark.asyncio
async def test_mode_own_answers_only_this_registrys_own_card(world, monkeypatch):
    await row(world, "Far Frame", "far.test", "https://far.example", cached=card("Far Frame", "far.test"))
    await row(world, "Sandbox Alpha", "sandbox-a.test", "https://alpha.example", peer_type="frame", cached=card("Sandbox Alpha", "sandbox-a.test"))
    monkeypatch.setenv("REGISTRY_CARD_FANOUT_MODE", "own")
    assert await serve(world, monkeypatch) == ["Sandbox Regulator"]


# ── the pulling half ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────


async def pull(w, monkeypatch, answer):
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
        parent = (await db.execute(select(models.PeerRegistry).where(models.PeerRegistry.name == PARENT["name"]))).scalar_one()
    await fs.FederationSyncWorker()._pull_registry_cards_via_fanout([parent], f"spiffe://{OWN_TD}/registry/sandbox-r")


def fleet_answer():
    """What a parent in mode full sends: its own card first, then every card it caches (a new far frame, a far frame we already hold)."""
    return [entry(PARENT["name"], PARENT["td"], PARENT["url"], etag="p2"),
            entry("Far Frame", "far.test", "https://far.example", etag="f2"),
            entry("Old Far", "old.test", "https://old.example", etag="o2")]


@pytest.mark.asyncio
async def test_mode_full_pulls_every_card_and_inserts_a_discovered_row_as_today(world, monkeypatch):
    await row(world, PARENT["name"], None, PARENT["url"], peer_type="frame")
    await row(world, "Old Far", "old.test", "https://old.example", cached=card("Old Far", "old.test", "o1"))
    await pull(world, monkeypatch, fleet_answer())
    got = await rows(world)
    assert got["Far Frame"].peer_type == "discovered" and got["Far Frame"].trust_domain == "far.test"
    assert got["Old Far"].cached_registry_card["lifecycle"]["card_etag"] == "o2"
    assert got[PARENT["name"]].trust_domain == PARENT["td"]                        # the peer's own entry backfills its row


@pytest.mark.asyncio
async def test_mode_own_inserts_no_name_and_leaves_a_third_registrys_row_alone(world, monkeypatch):
    await row(world, PARENT["name"], None, PARENT["url"], peer_type="frame")
    await row(world, "Old Far", "old.test", "https://old.example", cached=card("Old Far", "old.test", "o1"))
    monkeypatch.setenv("REGISTRY_CARD_FANOUT_MODE", "own")
    await pull(world, monkeypatch, fleet_answer())                                 # the parent still runs mode full and sends everything
    got = await rows(world)
    assert sorted(got) == sorted([PARENT["name"], "Old Far"])                      # no discovered row for the far frame
    assert got["Old Far"].cached_registry_card["lifecycle"]["card_etag"] == "o1"   # a relayed copy never overwrites a third registry
    assert got[PARENT["name"]].trust_domain == PARENT["td"]                        # the peer's own entry is still taken


@pytest.mark.asyncio
async def test_mode_own_stores_the_peers_own_card_where_its_row_takes_fan_out_cards(world, monkeypatch):
    """The fan-out writes a card only into a row it is the source of truth for (a `discovered` row; a directly synced row keeps the direct
    pull's card, as before). The peer's own card is stored there in mode own too, and nothing else."""
    await row(world, PARENT["name"], PARENT["td"], PARENT["url"], cached=card(PARENT["name"], PARENT["td"], "p1"))
    monkeypatch.setenv("REGISTRY_CARD_FANOUT_MODE", "own")
    await pull(world, monkeypatch, fleet_answer())
    got = await rows(world)
    assert sorted(got) == [PARENT["name"]]
    assert got[PARENT["name"]].cached_registry_card["lifecycle"]["card_etag"] == "p2"
