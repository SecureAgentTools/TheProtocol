"""92-UK2: a reference whose order ended is free again, on a database made by the migrations.

The rows of another registry's orders are unique by their name (uq_exchange_orders_client_ref, migration 0088). The home sends the
same reference with every press of one act, so each life of a reference needs its own row name; before, the second life ran into the
index and the venue answered 500 for good. A database built from the models did not hold the index, so nothing showed it: this one
is migrated.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import asyncio
import os
import pathlib
import subprocess
import sys
import textwrap
from decimal import Decimal

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import exchange_passport as ep  # noqa: E402

ALEMBIC = pathlib.Path(__file__).resolve().parents[1] / "alembic"
PEER = "spiffe://rosa.example/registry/rosa-registry"
BUYER = "did:theprotocol:rosa.example:buyer-1"
REF = "c3" * 12


def _migrate():
    code = textwrap.dedent(f"""
        import asyncio
        from sqlalchemy import text
        from sqlalchemy.ext.asyncio import create_async_engine
        async def wipe():
            e = create_async_engine({URL!r})
            async with e.begin() as c:
                await c.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
                await c.execute(text("CREATE SCHEMA public"))
            await e.dispose()
        asyncio.run(wipe())
        from alembic.config import Config
        from alembic import command
        c = Config()
        c.set_main_option("script_location", {str(ALEMBIC)!r})
        command.upgrade(c, "head")
    """)
    r = subprocess.run([sys.executable, "-c", code], env=dict(os.environ, DATABASE_URL=URL), capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, r.stderr[-3000:]


def test_every_life_of_a_reference_has_its_own_row(monkeypatch):
    _migrate()

    async def participant(db, did, dev_card_env=None):
        await db.execute(text("INSERT INTO exchange_participants (agent_did, home_registry, verification_source, compliance_status, "
                              "market_maker) VALUES (:d, 'rosa-registry', 'dev_card', 'verified', false) ON CONFLICT (agent_did) "
                              "DO NOTHING"), {"d": did})

    async def gateway(db):
        return ep.GATEWAY_DID

    async def venue_open(db):
        return None

    monkeypatch.setattr(ep, "ensure_foreign_participant", participant)
    monkeypatch.setattr(ep, "ensure_gateway", gateway)
    monkeypatch.setattr(ep.svc, "_require_venue_open", venue_open)
    monkeypatch.setenv("EXCHANGE_PASSPORT_ENABLED", "true")
    monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", "off")

    async def go():
        engine = create_async_engine(URL)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with maker() as db:
                db.add(models.Developer(id=1, name="owner", email="owner@example.org", hashed_password="x", handle="owner",
                                        is_verified=True))
                await db.flush()
                await db.execute(text("INSERT INTO organizations (id, name, slug, owner_id, is_active, settings, treasury_agent_did, "
                                      "created_at, updated_at) VALUES ('org-r', 'Firm R', 'firm-r', 1, true, '{}'::jsonb, "
                                      "'did:theprotocol:r:t', now(), now())"))
                db.add(models.ExchangeListing(id="L1", organization_id="org-r", symbol="REF", display_name="REF", total_shares=1000,
                                              treasury_agent_did="did:theprotocol:r:t", ipo_price=Decimal("1"), ipo_float=100,
                                              created_by_dev=1, status="trading", approved=True))
                await db.commit()

            async def relay():
                async with maker() as db:
                    return (await ep.accept_federated_order(db, PEER, {
                        "agent_did": BUYER, "listing": "L1", "side": "buy", "qty": 2, "price": "10", "dev_card": None,
                        "order_ref": REF}))["order_id"]

            async def end(order_id, status):
                async with maker() as db:
                    await db.execute(text("UPDATE exchange_orders SET status = :s WHERE id = :i"), {"s": status, "i": order_id})
                    await db.commit()

            first = await relay()
            assert await relay() == first
            await end(first, "cancelled")
            second = await relay()
            assert second != first and await relay() == second
            await end(second, "expired")
            third = await relay()
            assert len({first, second, third}) == 3 and await relay() == third
            await end(third, "open")
            with pytest.raises(ep.PassportError) as said:
                await relay()
            assert said.value.status_code == 409 and third in str(said.value.detail)
            async with maker() as db:
                names = [n for (n,) in await db.execute(text("SELECT client_order_id FROM exchange_orders ORDER BY client_order_id"))]
            base = f"passport:rosa-registry:{REF}"
            assert names == [base, f"{base}~1", f"{base}~2"], names
        finally:
            await engine.dispose()

    asyncio.run(go())
