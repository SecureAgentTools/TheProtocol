"""V0690 90-RM, real Postgres: both discovery doors leave out a mirror whose network is gone, at once (GET
/agent-cards/discover, which the console's "Find someone" reads, and GET /discover).

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...). The rule itself is pinned without
a database in tests/test_gone_networks_v0690.py.
"""
from __future__ import annotations

import datetime as dt
import os
import uuid

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.routers import agent_cards as ac  # noqa: E402
from agentvault_registry.routers import agent_discovery as ad  # noqa: E402

NOW = dt.datetime.now(dt.timezone.utc)
OWN_TD = "eu.example.org"
BASE = dict(q=None, origins=None, pricing=None, tag=None, verified_only=False, active_24h=False, encircled_only=False,
            foreign_only=False, answerable_only=False, bonded_only=False, include_unbonded=None, sort="relevance", limit=60,
            offset=0, viewer=None)
#: the card's name -> its source (None: a local card)
CARDS = {
    "local": None,
    "up-twin": "spiffe://rosa.example.org/registry/rosa-regulator",
    "gone-sentence": "spiffe://mesh.example.org/registry/mesh",
    "gone-service": "spiffe://mesh.example.org/service/registry",
    "gone-operator": "spiffe://beta.example.org/operator/betaop/registry",
    "up-beside-operator": "spiffe://beta.example.org/registry/beta",
    "gone-partner": "spiffe://partner.example.org/registry/partner",
    "quiet-sync": "spiffe://quiet.example.org/registry/quiet",
    "no-row": "spiffe://eu.example.org/service/registry",
}
GONE = {"gone-sentence", "gone-service", "gone-operator", "gone-partner"}
ROWS = [  # name, trust domain, status, reason, peer_type, base url
    ("rosa", "rosa.example.org", "ACTIVE", None, "frame", "https://rosa.example.org"),
    ("Rosa Regulator", "rosa.example.org", "INACTIVE", "discovered twin of the frame row", "discovered", "https://rosa.example.org/"),
    ("mesh", "mesh.example.org", "INACTIVE", "85-NS mesh down", "direct_peer", "https://mesh.example.org"),
    ("beta", "beta.example.org", "ACTIVE", None, "frame", "https://beta.example.org"),
    ("betaop", "beta.example.org", "INACTIVE", "operator removed", "cloud_operator", "https://betaop.example.org"),
    ("partner", "partner.example.org", "INACTIVE", "partner_severed", "partner", "https://partner.example.org"),
    ("quiet", "quiet.example.org", "INACTIVE", None, "direct_peer", "https://quiet.example.org"),
]


@pytest.fixture
async def maker(monkeypatch):
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", OWN_TD)
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://eu.example.org")
    monkeypatch.setenv("REPUTATION_BOND_MODE", "off")
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as s:
        s.add(models.Developer(id=1, name="d1", email="d1@example.org", hashed_password="x"))
        await s.flush()
        for name, td, status, reason, ptype, url in ROWS:
            s.add(models.PeerRegistry(owner_developer_id=1, name=name, trust_domain=td, status=status, deactivated_reason=reason,
                                      peer_type=ptype, base_url=url, admin_contact_email="a@example.org", discovery_auth_info={}))
        for i, (name, source) in enumerate(CARDS.items()):
            card = {"name": name, "description": "findme card", "tags": ["findme"]}
            if source:
                card["federation_metadata"] = {"source_registry": source, "origin_registry_name": name + " net"}
            s.add(models.AgentCard(id=uuid.uuid4(), agent_did=f"did:theprotocol:x:{name}", developer_id=1, name=name,
                                   description="findme card", is_active=True, unlisted=False, card_data=card,
                                   created_at=NOW - dt.timedelta(minutes=i)))
        await s.commit()
    yield mk
    await engine.dispose()


async def test_find_someone_leaves_out_the_mirrors_of_a_network_that_is_gone(maker):
    async with maker() as session:
        answer = await ac.discover_agent_cards(db=session, **BASE)
    names = {i["name"] for i in answer["items"]}
    assert names == set(CARDS) - GONE, names
    assert answer["total"] == len(CARDS) - len(GONE)
    assert not {o["name"] for o in answer["facets"]["origins"]} & {g + " net" for g in GONE}


async def test_the_older_discover_door_leaves_them_out_too(maker):
    async with maker() as session:
        answer = await ad.discover_agents(query="findme", registry_id="federated", limit=100, offset=0, db=session,
                                          current_developer=None)
    names = {a["name"] for a in answer["agents"]}
    assert names == set(CARDS) - GONE - {"local"}, names


async def test_a_network_that_comes_back_is_found_again(maker):
    async with maker() as session:
        await session.execute(text("UPDATE peer_registries SET status = 'ACTIVE', deactivated_reason = NULL WHERE name = 'mesh'"))
        await session.commit()
        answer = await ac.discover_agent_cards(db=session, **BASE)
    names = {i["name"] for i in answer["items"]}
    assert {"gone-sentence", "gone-service"} <= names, names
