"""V0674 74-H2 (order gwo_ef3c5097484f5b9bb23fa019; 74-FR's hypothesis H2): a peer cannot become a trusted frame by its own card's word. On TWO
REAL PostgreSQL registries: A relays the registry cards it holds through its REAL fan-out route (routers/federation_sync.
get_registry_cards_for_sync), B pulls them through its REAL fan-out ingest (background_tasks/federation_sync._pull_registry_cards_via_fanout),
runs its REAL sovereign-mesh reconcile (core/peer_group.reconcile_frame_rows, the passes main.py's _run_topology_bfs runs) and reads its REAL
live trust set (core/mtls_auth.domains_from_peer_rows over its peer rows).

Measured on v0673/cut (this test, red): a registry A holds a row for, `rogue`, writes its own card claiming tier sovereign-mainframe. A's fan-out
relays it; B inserts it as `discovered` with the trust domain the entry names; B's reconcile retypes every ACTIVE row whose card claims
sovereign-mainframe to `frame`; and the live trust set takes every ACTIVE frame row's trust domain, so rogue.example became a trusted
SPIFFE domain on B by nothing but its own claim.

Pinned: a card never makes a frame. Retyping to `frame` is the federation rail's act (the invitation approval, the provisioners, an admin);
the reconcile keeps lowering (the self-echo and the duplicate twin) and never raises. A discovered row whose card claims sovereign-mainframe
stays discovered and outside the trust set; a frame the rail wrote is unchanged and trusted; the self-echo still parks.

Skipped unless ORGS_TEST_DB and ORGS_TEST_PEER_DB name two throwaway databases it may WIPE.
"""
from __future__ import annotations

import os

import pytest

HOME = os.environ.get("ORGS_TEST_DB")
PEER = os.environ.get("ORGS_TEST_PEER_DB")
if not (HOME and PEER):
    pytest.skip("needs two REAL Postgres databases it may wipe: set ORGS_TEST_DB and ORGS_TEST_PEER_DB. Skipped, never silently passed.",
                allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402

B_TD, A_TD, ROGUE_TD = "b.example", "a.example", "rogue.example"
ROGUE_CARD = {"identity": {"registry_name": "rogue", "tier": "sovereign-mainframe", "trust_domain": ROGUE_TD,
                           "spiffe_id": f"spiffe://{ROGUE_TD}/registry", "public_url": "https://rogue.example"}}
A_CARD = {"identity": {"registry_name": "a", "tier": "sovereign-mainframe", "trust_domain": A_TD, "spiffe_id": f"spiffe://{A_TD}/registry",
                       "public_url": "https://a.example", "federation_base_url": "https://a.example:8443"}}


async def _fresh(url):
    engine = create_async_engine(url)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as s:
        s.add(models.Developer(id=1, name="admin", email="admin@example.org", hashed_password="x", is_admin=True, is_verified=True))
        await s.commit()
    return engine, mk


def _row(**kw):
    base = dict(owner_developer_id=1, admin_contact_email="x@example.org", status="ACTIVE", discovery_auth_info={},
                health_check_failure_count=0, total_interactions=0, disputes_lost_with=0, bayesian_discount=1.0)
    return models.PeerRegistry(**{**base, **kw})


@pytest.fixture
async def two(monkeypatch):
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", B_TD)
    a_engine, a = await _fresh(PEER)
    b_engine, b = await _fresh(HOME)
    async with a() as s:                                     # A holds a row for rogue, carrying the card rogue wrote about itself
        s.add(_row(name="rogue", base_url="https://rogue.example", peer_type="discovered", trust_domain=ROGUE_TD,
                   cached_registry_card=ROGUE_CARD))
        await s.commit()
    async with b() as s:                                     # B holds A as a frame, written by the rail (the invitation approval)
        s.add(_row(name="a", base_url="https://a.example:8443", peer_type="frame", trust_domain=A_TD, hop_distance=1,
                   cached_registry_card=A_CARD))
        await s.commit()
    yield a, b
    await a_engine.dispose()
    await b_engine.dispose()


async def _a_serves(a):
    """A's real fan-out route, as B's SVID asks it."""
    from agentvault_registry.routers.federation_sync import get_registry_cards_for_sync
    async with a() as db:
        out = await get_registry_cards_for_sync(db=db, spiffe_id=f"spiffe://{B_TD}/registry")
    return [c.model_dump(mode="json") for c in out]


async def _b_pulls(b, payload, monkeypatch):
    """B's real fan-out ingest, its mTLS GET answered with A's payload."""
    from agentvault_registry.background_tasks import federation_sync as fs

    class _Resp:
        status_code = 200

        def json(self):
            return payload

    class _Client:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, **kw):
            assert url == "https://a.example:8443/api/v1/federation/registry-cards", url
            return _Resp()
    monkeypatch.setattr(fs, "AsyncSessionLocal", b)
    monkeypatch.setattr(fs.peer_reader, "client", lambda site, *, cls, mode, page=None, items=None, **cfg: _Client(**cfg))
    monkeypatch.setattr(fs.svid_client, "get_client_cert_config", lambda **kw: {"verify": False})
    async with b() as s:
        parents = (await s.execute(select(models.PeerRegistry).where(models.PeerRegistry.name == "a"))).scalars().all()
    await fs.FederationSyncWorker()._pull_registry_cards_via_fanout(parents, f"spiffe://{B_TD}/registry")


async def _b_reconciles(b, *, local_is_mainframe=True):
    from agentvault_registry.core.peer_group import reconcile_frame_rows
    async with b() as s:
        rows = (await s.execute(select(models.PeerRegistry))).scalars().all()
        changed = reconcile_frame_rows(rows, local_td=B_TD, local_is_mainframe=local_is_mainframe)
        await s.commit()
    return changed


async def _b_trusts(b):
    from agentvault_registry.core.mtls_auth import domains_from_peer_rows
    async with b() as s:
        rows = (await s.execute(text("SELECT peer_type, status, trust_domain FROM peer_registries WHERE trust_domain IS NOT NULL"))).all()
    return domains_from_peer_rows([tuple(r) for r in rows])


async def _b_row(b, name):
    async with b() as s:
        return (await s.execute(select(models.PeerRegistry).where(models.PeerRegistry.name == name))).scalar_one_or_none()


@pytest.mark.asyncio
async def test_a_relayed_card_claiming_sovereign_mainframe_does_not_make_a_trusted_frame(two, monkeypatch):
    a, b = two
    await _b_pulls(b, await _a_serves(a), monkeypatch)
    rogue = await _b_row(b, "rogue")
    assert rogue is not None and (rogue.peer_type, rogue.status, rogue.trust_domain) == ("discovered", "ACTIVE", ROGUE_TD)
    assert (rogue.cached_registry_card or {}).get("identity", {}).get("tier") == "sovereign-mainframe"   # the claim arrived
    await _b_reconciles(b)
    rogue = await _b_row(b, "rogue")
    assert rogue.peer_type == "discovered", rogue.peer_type                                # red before: retyped to frame
    trusted = await _b_trusts(b)
    assert ROGUE_TD not in trusted, trusted                                                # red before: rogue.example trusted
    assert A_TD in trusted                                                                 # the rail's frame is unchanged


@pytest.mark.asyncio
async def test_a_card_claiming_sovereign_mainframe_promotes_no_row_type(two):
    a, b = two
    async with b() as s:
        for name, ptype in (("op-x", "cloud_operator"), ("peer-y", "direct_peer"), ("disc-z", "discovered")):
            s.add(_row(name=name, base_url=f"https://{name}.example", peer_type=ptype, trust_domain=f"{name}.example",
                       cached_registry_card={"identity": {"registry_name": name, "tier": "sovereign-mainframe"}}))
        await s.commit()
    await _b_reconciles(b)
    for name, ptype in (("op-x", "cloud_operator"), ("peer-y", "direct_peer"), ("disc-z", "discovered")):
        assert (await _b_row(b, name)).peer_type == ptype, name                            # red before: each became a frame
    assert await _b_trusts(b) == frozenset({A_TD})


@pytest.mark.asyncio
async def test_the_reconcile_still_lowers_the_self_echo_and_the_duplicate_twin(two):
    a, b = two
    async with b() as s:
        s.add(_row(name="me", base_url="https://b.example:8443", peer_type="frame", trust_domain=B_TD,
                   cached_registry_card={"identity": {"registry_name": "me", "tier": "sovereign-mainframe"}}))
        s.add(_row(name="A", base_url="https://a.example", peer_type="frame", trust_domain=A_TD, cached_registry_card=A_CARD))
        await s.commit()
    await _b_reconciles(b)
    me, twin, kept = await _b_row(b, "me"), await _b_row(b, "A"), await _b_row(b, "a")
    assert (me.status, me.deactivated_reason) == ("INACTIVE", "self_echo")                 # a mainframe's own echo is parked
    assert (twin.status, twin.deactivated_reason) == ("INACTIVE", "duplicate_frame")       # the 443 twin parked; the lane row kept
    assert kept.status == "ACTIVE" and kept.peer_type == "frame"
