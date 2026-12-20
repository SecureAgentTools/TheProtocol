"""V0687 87-TG on a REAL PostgreSQL: agentvault_registry.peer_name_check, the read-only check that runs on each registry before it is moved.

It asks both ways of looking for every value it can derive from the registry's own rows, says each pair, and answers with its exit status: 0 the same
peers, 1 a difference or an active peer without a trust domain, 2 not measured. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import database, models, opa_shadow, peer_name_check as check  # noqa: E402
from agentvault_registry.services import peer_identity  # noqa: E402

EU, ASIA, ROSA = "eu.theprotocol.cloud", "asia.theprotocol.cloud", "rosa.theprotocol.cloud"
LICENCE = "spiffe://theprotocol.cloud/service/registry-did:theprotocol:cloud:"


def row(name, kind, td, *, status="ACTIVE", stamped=None, said=None, frame=False, address=None):
    """A peer row; `said` is the registry name and `td` the trust domain on its signed card."""
    card = {"identity": {"registry_name": said, "trust_domain": td, "public_url": f"https://{td}"}, "federation": {"is_sovereign_frame": frame}} if said else None
    return models.PeerRegistry(owner_developer_id=1, name=name, base_url=address or f"https://{name.lower().replace(' ', '-')}.op.theprotocol.cloud:8443",
                               admin_contact_email="admin@example.org", discovery_auth_info={}, status=status, peer_type=kind, trust_domain=td,
                               spiffe_id=stamped, cached_registry_card=card)


@pytest.fixture
async def mk(monkeypatch):
    """EU's own table: its operators, its neighbours and their operators, a frame's inactive twin, and what its other rows name."""
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        s.add(models.Developer(id=1, name="d1", email="d1@example.org", hashed_password="x", handle="d1", is_verified=True))
        await s.flush()
        s.add_all([
            row("amsterdam", "cloud_operator", EU, stamped=f"spiffe://{EU}/operator/amsterdam/registry", said="amsterdam"),
            row("asia", "frame", ASIA, said="ASIA", frame=True, address=f"https://{ASIA}:8443"),
            row("ASIA", "frame", ASIA, status="INACTIVE", said="ASIA", frame=True, address=f"https://{ASIA}"),
            row("rosa", "frame", ROSA, said="Rosa Regulator", frame=True, address=f"https://{ROSA}:8443"),
            row("shenzhen", "discovered", ASIA, said="shenzhen"),
            models.FederationLicense(id="l1", license_key_hash="h1", license_key_prefix="tp_1", operator_name="amsterdam",
                                     operator_did="did:theprotocol:cloud:amsterdam", status="active", licensee_type="operator"),
            models.FederationLicense(id="l2", license_key_hash="h2", license_key_prefix="tp_2", operator_name="asia", operator_did=f"spiffe://{ASIA}",
                                     status="active", licensee_type="frame"),
        ])
        await s.commit()
        for home in (f"https://{ASIA}", "shenzhen", f"spiffe://{ASIA}/operator/shenzhen/registry", "https://nobody.example.org"):
            await s.execute(text("INSERT INTO conversations (id, kind, created_by_ptype, created_by_id, host_registry) VALUES (gen_random_uuid(), 'group', 'dev', '1', :h)"),
                            {"h": home})
        await s.commit()
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", EU)
    monkeypatch.setattr(database, "AsyncSessionLocal", maker)
    yield maker
    await engine.dispose()


async def put(mk, sql, **params):
    async with mk() as s:
        await s.execute(text(sql), params)
        await s.commit()


async def test_the_same_peers_both_ways_is_a_pass(mk, capsys):
    assert await check.main() == 0
    said = [" ".join(line.split()) for line in capsys.readouterr().out.splitlines()]
    assert said[-1].startswith(f"{EU}: ") and said[-1].endswith(" values asked both ways, 0 answered differently, 0 active peers without a trust domain")
    for value, name in ((f"spiffe://{EU}/operator/amsterdam/registry", "amsterdam"), (LICENCE + "amsterdam", "amsterdam"), ("Rosa Regulator", "rosa"),
                        (f"spiffe://{ASIA}/service/registry", "asia"), (f"spiffe://theprotocol.cloud/service/frame-registry/{ASIA}", "asia"),
                        (f"spiffe://theprotocol.cloud/service/registry-spiffe://{ASIA}", "asia"), (f"https://{ASIA}", "asia"),
                        (f"spiffe://{ASIA}/operator/shenzhen/registry", "shenzhen"), ("https://nobody.example.org", "-")):
        assert any(line.startswith("same ") and line.endswith(f" {value} V0686: {name} V0687: {name}") for line in said), value
    assert not [line for line in said if line.startswith("DIFFERENT")]


@pytest.mark.parametrize("card_says", [ASIA, "registry.example.org"])
async def test_a_peer_whose_card_and_row_name_two_trust_domains_stops_the_roll(mk, capsys, card_says):
    await put(mk, "UPDATE peer_registries SET cached_registry_card = jsonb_set(cached_registry_card::jsonb, '{identity,trust_domain}', to_jsonb(CAST(:td AS text))) "
                  "WHERE name = 'amsterdam'", td=card_says)
    assert await check.main() == 1
    different = [line for line in capsys.readouterr().out.splitlines() if line.startswith("DIFFERENT")]
    assert different and all("V0686: amsterdam" in line for line in different)
    assert any(f"spiffe://{card_says}/operator/amsterdam/registry" in line and line.endswith("V0687: -") for line in different)


async def test_an_active_peer_without_a_trust_domain_stops_the_roll(mk, capsys):
    await put(mk, "UPDATE peer_registries SET trust_domain = NULL, cached_registry_card = NULL WHERE name = 'shenzhen'")
    await put(mk, "DELETE FROM conversations")      # nothing here names its identity, so no answer differs
    assert await check.main() == 1
    said = capsys.readouterr().out
    assert "NO TRUST DOMAIN  the active peer shenzhen has none on record" in said
    assert said.splitlines()[-1].endswith(" 0 answered differently, 1 active peers without a trust domain")


async def test_it_only_reads_and_puts_everything_back(mk):
    kept = opa_shadow.shadow_check, peer_identity.peer_for_name, check.contract_xframe.logger.disabled
    async with mk() as s:
        answers, nowhere = await check.compare(s)
        assert answers and nowhere == []
        with pytest.raises(Exception, match="read-only transaction"):
            await s.execute(text("UPDATE peer_registries SET status = 'INACTIVE'"))
    assert (opa_shadow.shadow_check, peer_identity.peer_for_name, check.contract_xframe.logger.disabled) == kept


async def test_what_it_can_not_read_is_no_pass(mk, capsys):
    await put(mk, "DELETE FROM federation_licenses")
    await put(mk, "DELETE FROM conversations")
    await put(mk, "DELETE FROM peer_registries")
    assert await check.main() == 2 and "NOT MEASURED: this registry has no peer" in capsys.readouterr().out
    await put(mk, "ALTER TABLE contracts RENAME TO contracts_elsewhere")
    assert await check.main() == 2 and "NOT MEASURED: ProgrammingError" in capsys.readouterr().out
