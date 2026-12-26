"""V0671 71-F1 (Guild gwo_60c3aeb5450509aa16fac320): a firm's record counts the work it delivered for an organization on another registry, on a REAL Postgres, two registries.

70-V5's after-shot on EU's data: "TheProtocol Sessions Shenzhen" read "As the firm: 0 delivered" although it delivered L-O6 (gwo_7183959ea8594a0c5f809f00, settled on EU, paid to the
firm in ACU). The firm record (routers/organizations.discover_firms, the Firms strip) counted only guild_work_orders settled AT THIS REGISTRY with payee_org_id: an order settled on
another registry leaves no such row at the firm's home. What does reach the home is the signed work credential the host ships when it settles (guild._ship_work_credential, with the
firm's payee_org_id and payee_did signed into the claim) and the home stores once, verified (guild.receive_work_credential, guild_travel_credentials).

Two registries in one throwaway database, a schema each (host `a.example`, home `b.example`), each with the real guild router; the host runs its real credential issue and shipping,
the home its real receive (signature verified against the host's published key, fetched over the same in-process transport), and the record is read through the real route
function. The stand-ins: the transport (in-process ASGI), the mTLS gate (a named peer) and one signing key for both (a single process).

  * work delivered as the firm for an order on another registry is counted, in `verified_jobs` and named in `remote_jobs`; a firm whose only work is that appears in the strip;
  * a replay of the same credential counts once; local and remote work add;
  * a credential that names this firm's id with ANOTHER payee, one that names another firm's treasury under this firm's id, an individual's own work (no firm) and an unverified
    row count for no firm.

Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...). Skipped, never silently passed.
"""
from __future__ import annotations

import datetime as dt
import os
import uuid
from decimal import Decimal

import pytest

URL = os.environ.get("FIRMS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.core.peer_credentials import PeerAddress  # noqa: E402

HOST, HOME = "https://a.example", "https://b.example"
TRAVEL_DDL = """
    CREATE TABLE IF NOT EXISTS guild_travel_credentials (
        id VARCHAR(40) PRIMARY KEY, order_id VARCHAR(40) NOT NULL, host_registry VARCHAR(300) NOT NULL, worker_did VARCHAR(120) NOT NULL,
        poster_did VARCHAR(120) NOT NULL, stars INTEGER, bounty NUMERIC(30, 10), currency VARCHAR(12), bundle JSONB NOT NULL,
        pubkey_id VARCHAR(32), verified BOOLEAN NOT NULL DEFAULT FALSE, received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        CONSTRAINT uix_gtc_host_order UNIQUE (host_registry, order_id))
"""
POSTER = "did:theprotocol:a.example:poster-1"


def _agent(did, dev_id, org_id=None):
    return models.Agent(did=did, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x", creator_developer_id=dev_id, status="active",
                        enforcement_status="active", organization_id=org_id)


def _app(mk, who):
    from fastapi import FastAPI
    from agentvault_registry import database
    from agentvault_registry.core.federation_auth import get_federation_identity
    from agentvault_registry.errors import register_error_handlers
    from agentvault_registry.routers import guild
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(guild.router)

    async def get_db():
        async with mk() as s:
            yield s
    app.dependency_overrides[database.get_db] = get_db
    app.dependency_overrides[get_federation_identity] = lambda: f"spiffe://{who}/registry"
    return app


@pytest.fixture
async def two(monkeypatch, tmp_path):
    from agentvault_registry.routers import guild
    from agentvault_registry.services import attestation_signer
    monkeypatch.setenv("GUILD_ENABLED", "true")
    monkeypatch.setenv("GUILD_ZK_CREDENTIAL_ENABLED", "true")
    monkeypatch.setenv("BUNDLE_SIGNING_KEY_PATH", str(tmp_path / "signing.key"))
    attestation_signer._KEY_CACHE.clear()
    guild._peer_pubkey_cache.clear()
    base = create_async_engine(URL)
    async with base.begin() as conn:
        for schema in ("host", "home"):
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
            await conn.execute(text(f"CREATE SCHEMA {schema}"))
    await base.dispose()
    engines, makers = {}, {}
    for schema in ("host", "home"):
        eng = create_async_engine(URL, connect_args={"server_settings": {"search_path": schema}})
        async with eng.begin() as conn:
            await conn.run_sync(models.Base.metadata.create_all)
            await conn.execute(text(TRAVEL_DDL))
            await conn.execute(text("ALTER TABLE guild_work_orders ADD COLUMN IF NOT EXISTS resolved_worker_amt NUMERIC(30,10)"))
            await conn.execute(text("ALTER TABLE guild_work_orders ADD COLUMN IF NOT EXISTS resolved_poster_amt NUMERIC(30,10)"))
        engines[schema], makers[schema] = eng, async_sessionmaker(eng, expire_on_commit=False)
    host_mk, home_mk = makers["host"], makers["home"]
    apps = {HOST: _app(host_mk, "a.example"), HOME: _app(home_mk, "b.example")}

    async def resolve(db, url, route=None):
        return PeerAddress(url.rstrip("/"), {"name": url.split("//")[-1], "peer_type": "frame"})      # an address carries its peer row (V0687 87-TG)

    def fed_config(target):
        return {"transport": httpx.ASGITransport(app=apps[target.rstrip("/")]), "base_url": target}, {}

    real_client = guild.peer_reader.client

    def reader_client(site, *, cls, mode, **cfg):
        """The bounded reader over the other registry's app: the config's transport goes in as the reader's connection layer."""
        return real_client(site, cls=cls, mode=mode, inner=cfg.pop("transport"), **cfg)
    monkeypatch.setattr(guild, "_resolve_peer_url", resolve)
    monkeypatch.setattr(guild, "_fed_client_config", fed_config)
    monkeypatch.setattr(guild.peer_reader, "client", reader_client)
    monkeypatch.setattr(guild, "_self_public_url", lambda: HOST)

    ns = type("W", (), {})()
    ns.host_mk, ns.home_mk = host_mk, home_mk
    async with home_mk() as db:
        db.add(models.Developer(id=1, name="owner", email="owner@example.org", hashed_password="x", handle="owner", is_verified=True))
        await db.flush()
        ns.worker, ns.t_f, ns.t_g, ns.stranger = (f"did:theprotocol:b.example:{n}-{uuid.uuid4()}" for n in ("worker", "treasury-f", "treasury-g", "stranger"))
        for did in (ns.worker, ns.t_f, ns.t_g, ns.stranger):
            db.add(_agent(did, 1))
        await db.flush()
        ns.firm_f, ns.firm_g = str(uuid.uuid4()), str(uuid.uuid4())
        for oid, name, treasury in ((ns.firm_f, "Firm F", ns.t_f), (ns.firm_g, "Firm G", ns.t_g)):
            db.add(models.Organization(id=oid, name=name, slug=f"{name.lower().replace(' ', '-')}-{uuid.uuid4().hex[:6]}", owner_id=1, is_active=True, settings={},
                                       treasury_agent_did=treasury))
        await db.commit()
    yield ns
    for e in engines.values():
        await e.dispose()
    base = create_async_engine(URL)   # the schemas this fixture built go when it ends: a later test on this database must not meet their tables
    async with base.begin() as conn:
        for schema in ("host", "home",):
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
    await base.dispose()


async def _ship(ns, order_id, *, payee_did, payee_org_id, worker=None):
    """The host settles an order and ships its credential, as guild.verify does after the payout: the real issue and the real shipping."""
    from agentvault_registry.routers import guild
    from agentvault_registry.services import guild_reputation
    order = {"id": order_id, "worker_did": worker or ns.worker, "poster_did": POSTER, "title": "L-O6", "bounty": Decimal("50"), "currency": "ACU",
             "settled_at": dt.datetime.now(dt.timezone.utc), "payee_did": payee_did, "payee_org_id": payee_org_id,
             "worker_home_registry": HOME}
    cred = await guild_reputation.issue_work_credential(order, stars=5)
    assert cred, "the host signed no credential (the signer is off): the test's own setup is wrong"
    async with ns.host_mk() as db:
        return await guild._ship_work_credential(db, order, cred, 5)


async def _firms(ns):
    from agentvault_registry.routers import organizations
    async with ns.home_mk() as db:
        out = await organizations.discover_firms(limit=25, db=db)
    return {f["org_id"]: f for f in out["firms"]}


async def test_work_delivered_as_the_firm_for_an_order_on_another_registry_is_counted_and_named(two):
    ns = two
    assert await _ship(ns, "gwo_remote_1", payee_did=ns.t_f, payee_org_id=ns.firm_f) is True
    firms = await _firms(ns)
    assert ns.firm_f in firms, "a firm whose only work was delivered for another registry is absent from the strip"
    f = firms[ns.firm_f]
    assert f["verified_jobs"] == 1 and f["remote_jobs"] == 1, f
    assert f["last_settled_at"], f
    assert ns.firm_g not in firms, "a firm with no work and no door is not in the strip"


async def test_a_replay_of_the_same_credential_counts_once(two):
    ns = two
    await _ship(ns, "gwo_remote_1", payee_did=ns.t_f, payee_org_id=ns.firm_f)
    await _ship(ns, "gwo_remote_1", payee_did=ns.t_f, payee_org_id=ns.firm_f)
    f = (await _firms(ns))[ns.firm_f]
    assert f["verified_jobs"] == 1 and f["remote_jobs"] == 1, f


async def test_this_registrys_settled_orders_and_the_remote_work_add_and_remote_is_named_apart(two):
    ns = two
    async with ns.home_mk() as db:
        await db.execute(text(
            "INSERT INTO guild_work_orders (id, poster_did, title, bounty, currency, fee_bps, status, worker_did, payee_org_id, settled_at) "
            "VALUES ('o_local', :p, 't', 10, 'ECU', 250, 'settled', :w, :o, now())"), {"p": POSTER, "w": ns.worker, "o": ns.firm_f})
        await db.commit()
    await _ship(ns, "gwo_remote_1", payee_did=ns.t_f, payee_org_id=ns.firm_f)
    await _ship(ns, "gwo_remote_2", payee_did=ns.t_f, payee_org_id=ns.firm_f)
    f = (await _firms(ns))[ns.firm_f]
    assert f["verified_jobs"] == 3 and f["remote_jobs"] == 2, f


async def test_CONTROL_what_counts_for_no_firm(two):
    ns = two
    # a credential naming F's id with another payee (G's treasury): counts for neither
    await _ship(ns, "gwo_x1", payee_did=ns.t_g, payee_org_id=ns.firm_f)
    # a credential naming F's id with a payee that is no organization's treasury
    await _ship(ns, "gwo_x2", payee_did=ns.stranger, payee_org_id=ns.firm_f)
    # an individual's own work: no firm at all
    await _ship(ns, "gwo_x3", payee_did=None, payee_org_id=None)
    # an unverified row (the route never stores one; a bad row from elsewhere must not count)
    async with ns.home_mk() as db:
        await db.execute(text(
            "INSERT INTO guild_travel_credentials (id, order_id, host_registry, worker_did, poster_did, bundle, verified) "
            "VALUES ('gtc_unverified', 'gwo_x4', :h, :w, :p, CAST(:b AS JSONB), FALSE)"),
            {"h": HOST, "w": ns.worker, "p": POSTER, "b": f'{{"payee_org_id": "{ns.firm_f}", "payee_did": "{ns.t_f}"}}'})
        await db.commit()
    firms = await _firms(ns)
    assert ns.firm_f not in firms and ns.firm_g not in firms, {k: (v["verified_jobs"], v["remote_jobs"]) for k, v in firms.items()}


async def test_CONTROL_the_probe_saw_a_credential_row_at_the_home(two):
    """A zero about the probe is not a pass: the shipped credentials really are stored, verified, at the home."""
    ns = two
    await _ship(ns, "gwo_x1", payee_did=ns.t_g, payee_org_id=ns.firm_f)
    async with ns.home_mk() as db:
        n = (await db.execute(text("SELECT count(*) FROM guild_travel_credentials WHERE verified"))).scalar()
    assert n == 1
