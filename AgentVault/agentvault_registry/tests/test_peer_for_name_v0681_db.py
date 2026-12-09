"""V0681 80-PP (order gwo_a17a1c0a7d5adbbdfffb95b0) on a REAL PostgreSQL: the sites that take a name a peer publishes about itself find
the peer's ACTIVE row, through the one rule (services/peer_identity.peer_for_name), on the schema the models build.

The rows are EU's and sbx-alpha's as read on 2026-11-30: a regulator's ACTIVE frame row named by its slug ('rosa') beside its card-named
twin INACTIVE ('Rosa Regulator'); Gallery's ACTIVE row named by its slug ('sandbox-g', card 'Sandbox Gallery'); ASIA's row beside its
old twin that differs only in case; a frame that is only inactive. test_peer_for_name_v0681.py holds the pure rule and the passport's
lookup on row-shaped objects; this file runs the readers' own SQL. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
RED before: the passport found no row for 'Sandbox Gallery' and took the inactive twin's address for 'Rosa Regulator'; the contract
resolver answered the inactive twin's name; an audit grant naming 'Rosa Regulator' was refused (no_peer); the public card view raised on
'Asia' (two rows by lower()).
"""
from __future__ import annotations

import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402

ROSA = "rosa.theprotocol.cloud"
GALLERY = "sandbox-g.theprotocol.cloud"
ASIA = "asia.theprotocol.cloud"


def _card(name, td):
    return {"identity": {"registry_name": name, "trust_domain": td, "public_url": f"https://{td}"}, "federation": {"is_sovereign_frame": True}}


def _peer(name, td, url, *, kind="frame", status="ACTIVE", card=None):
    return models.PeerRegistry(owner_developer_id=1, name=name, base_url=url, admin_contact_email="admin@example.org",
                               discovery_auth_info={}, status=status, peer_type=kind, trust_domain=td, cached_registry_card=card)


@pytest.fixture
async def s():
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        session.add(models.Developer(id=1, name="d1", email="d1@example.org", hashed_password="x", handle="d1", is_verified=True))
        await session.flush()
        session.add_all([
            _peer("rosa", ROSA, "https://rosa.theprotocol.cloud:8443", card=_card("Rosa Regulator", ROSA)),
            _peer("Rosa Regulator", ROSA, "https://rosa-twin.example", kind="discovered", status="INACTIVE", card=_card("Rosa Regulator", ROSA)),
            _peer("sandbox-g", GALLERY, "https://sandbox-g.theprotocol.cloud:8443", card=_card("Sandbox Gallery", GALLERY)),
            _peer("asia", ASIA, "https://asia.theprotocol.cloud:8443", card=_card("ASIA", ASIA)),
            _peer("ASIA", ASIA, "https://asia-twin.example", status="INACTIVE", card=_card("ASIA", ASIA)),
            _peer("Northwind Cooperative", "northwind.theprotocol.cloud", "https://northwind.example", status="INACTIVE",
                  card=_card("Northwind Cooperative", "northwind.theprotocol.cloud")),
        ])
        await session.commit()
        yield session
    await engine.dispose()


async def test_the_passport_finds_each_home_by_the_peer_it_stands_for(s, monkeypatch):
    from agentvault_registry.services import exchange_passport as xp
    monkeypatch.delenv("EXCHANGE_PASSPORT_URL_MAP", raising=False)
    assert await xp._peer_base(s, "Sandbox Gallery") == "https://sandbox-g.theprotocol.cloud:8443"
    assert await xp._peer_base(s, "Rosa Regulator") == "https://rosa.theprotocol.cloud:8443"      # EU's case: never the twin
    assert await xp._peer_base(s, "asia") == "https://asia.theprotocol.cloud:8443"
    assert await xp._peer_base(s, "Northwind Cooperative") is None                                # an inactive row is refused


async def test_the_contract_resolver_names_the_active_row(s):
    from agentvault_registry.services import contract_xframe as cx
    assert await cx.resolve_peer_name(s, "Rosa Regulator") == "rosa"
    assert await cx.resolve_peer_name(s, "Sandbox Gallery") == "sandbox-g"
    assert await cx.resolve_peer_name(s, "ASIA") == "asia"


async def test_an_audit_grant_names_the_auditors_registry_as_its_card_does(s):
    from agentvault_registry.services import audit_grants as ag
    assert await ag._remote_grantee(s, {"grantee_remote_registry": "Rosa Regulator", "grantee_remote_identity": "7"}) == ("rosa", ROSA, "7")
    with pytest.raises(ag.AuditRefusal) as e:
        await ag._remote_grantee(s, {"grantee_remote_registry": "Northwind Cooperative", "grantee_remote_identity": "7"})
    assert e.value.args and "not an active peer" in str(e.value)


async def test_a_ballot_host_named_by_its_card_is_the_frame_row(s):
    from agentvault_registry.routers import federation_ballots as fbr
    host = await fbr._resolve_host(s, "Rosa Regulator")
    assert (host["name"], host["trust_domain"]) == ("rosa", ROSA)


async def test_the_code_authority_link_reads_the_card_of_the_row_the_name_stands_for(s):
    from agentvault_registry.services import code_authority as ca
    ca._PEER_LINKS.clear()
    assert await ca.warm_peer_link(s, "Sandbox Gallery") == "https://sandbox-g.theprotocol.cloud"


async def test_the_public_card_view_answers_a_card_name_and_another_case(s):
    from agentvault_registry.routers import registry_card as rc
    got = await rc.get_public_registry_card(peer="Sandbox Gallery", version=None, db=s)
    assert isinstance(got, dict) and got.get("name") == "sandbox-g", str(got)[:200]
    got = await rc.get_public_registry_card(peer="Asia", version=None, db=s)   # two rows by lower(): before, MultipleResultsFound
    assert isinstance(got, dict) and got.get("name") == "asia", str(got)[:200]
