"""V0675 75-WC on a REAL PostgreSQL, through the REAL route function: GET /admin/regulatory-certificates/held lists every certificate the frame holds, live first, then withdrawn, then expired,
each with its state; what the registry ACCEPTS (the card, the cover) still reads the live ones only; and a long history never pushes a live certificate out of the list.

RED before: the route answered certificates in force only (`live_held`), so a withdrawn certificate vanished from the certified frame's own view. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import datetime as dt
import json
import os
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import func, select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.routers import regulatory_certificates as route  # noqa: E402
from agentvault_registry.services import regulatory_certificates as rc  # noqa: E402

NOW = dt.datetime.now(dt.timezone.utc)

# 91-MT: a deadline is read at its use, so a run longer than its offset cannot outlive it (NOW stays the one instant of the past rows)
def _now():
    return dt.datetime.now(dt.timezone.utc)

# the subject receive() stores with a certificate's payload: this registry, by its trust domain and its name (79-OPC holds only these)
SUBJECT = {"trust_domain": "frame.example", "name": "Frame Example"}


@pytest.fixture
async def world(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(rc, "_require_receiving", lambda: None)
    monkeypatch.setattr(rc, "mode", lambda: "enforce")
    # V0679 79-PR (after 79-OPC): this registry is a frame with a trust domain and a name, which its held certificates' subject names
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", SUBJECT["trust_domain"])
    monkeypatch.setenv("REGISTRY_NAME", SUBJECT["name"])
    monkeypatch.delenv("OPERATOR_DID", raising=False)
    yield SimpleNamespace(mk=mk)
    await engine.dispose()


async def held_row(w, key, *, days=5, withdrawn_days_ago=None, reason=None):
    async with w.mk() as db:
        db.add(models.HeldCertificate(
            hash=key.ljust(64, "0"), issuer_trust_domain="sandbox-r.example", issuer_name="Sandbox Regulator", jws=f"{key}.x.y", issuer_key={},
            payload={"subject": dict(SUBJECT), "jurisdiction": "DE", "domain": "financial", "permitted_actions": ["fiat.lane"], "co_hosted": True},
            expires_at=_now() + dt.timedelta(days=days),
            withdrawn_at=(NOW - dt.timedelta(days=withdrawn_days_ago)) if withdrawn_days_ago is not None else None, withdrawn_reason=reason))
        await db.commit()


async def listed(w):
    async with w.mk() as db:
        resp = await route.held(admin=None, db=db)
    return resp if isinstance(resp, dict) else json.loads(resp.body)


async def test_the_route_lists_withdrawn_and_expired_rows_with_their_state_live_first(world):
    await held_row(world, "aa-expired", days=-3)
    await held_row(world, "bb-withdrawn", days=10, withdrawn_days_ago=1, reason="Withdrawn after the walk.")
    await held_row(world, "cc-live", days=20)
    await held_row(world, "dd-withdrawn-and-past", days=-9, withdrawn_days_ago=10, reason="Older.")
    out = await listed(world)
    rows = out["certificates"]
    assert [r["state"] for r in rows] == ["live", "withdrawn", "withdrawn", "expired"]
    assert [r["hash"][:2] for r in rows] == ["cc", "bb", "dd", "aa"]                      # live; withdrawn newest first; expired
    assert rows[1]["withdrawn_reason"] == "Withdrawn after the walk." and rows[1]["withdrawn_at"] and rows[0]["withdrawn_at"] is None
    assert out["total"] == 4 and out["truncated"] is False and out["mode"] == "enforce"


async def test_what_the_registry_accepts_still_reads_the_live_ones_only(world):
    await held_row(world, "aa-expired", days=-3)
    await held_row(world, "bb-withdrawn", days=10, withdrawn_days_ago=1, reason="x")
    await held_row(world, "cc-live", days=20)
    async with world.mk() as db:
        assert [r.hash[:2] for r in await rc.live_held(db)] == ["cc"]
        assert await rc.card_certificates(db) == ["cc-live.x.y"]                         # the card carries the live one only


async def test_a_long_history_never_pushes_a_live_certificate_out_and_the_cap_is_said(world):
    for i in range(rc.HELD_LIST_MAX + 5):
        await held_row(world, f"w{i:04d}", days=-1 - i, withdrawn_days_ago=2 + i, reason="old")
    await held_row(world, "zz-live", days=30)
    out = await listed(world)
    assert out["certificates"][0]["state"] == "live" and out["certificates"][0]["hash"].startswith("zz")
    assert len(out["certificates"]) == rc.HELD_LIST_MAX and out["truncated"] is True and out["total"] == rc.HELD_LIST_MAX + 6


async def test_listing_writes_nothing(world):
    await held_row(world, "bb-withdrawn", days=10, withdrawn_days_ago=1, reason="x")
    async with world.mk() as db:
        before = (await db.execute(select(func.count()).select_from(models.HeldCertificate))).scalar()
    await listed(world)
    async with world.mk() as db:
        after = (await db.execute(select(func.count()).select_from(models.HeldCertificate))).scalar()
        w = (await db.execute(select(models.HeldCertificate.withdrawn_reason))).scalar()
    assert before == after == 1 and w == "x"
