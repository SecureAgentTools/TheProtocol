"""V0671 71-RG3 (order gwo_93303b834242fe0b268214e6; DESIGN_2026-11-21_REGULATOR_FRAME_AUDITOR_RAIL.md section 3.2 step 6, revision 2 point 12): REGAUTH
takes a live regulatory certificate as cover, beside a recorded authorization, on a REAL Postgres (the frame's declared profile in its flag store,
its held certificates in their table) through the real gate (services/regulatory_auth.check_regulatory_authorization).

  - the entry names its regulator frame (`authority_frame`); a live certificate from THAT frame whose permitted actions include the act covers it;
  - REGULATORY_CERTIFICATES_MODE=enforce lets a parked act through on it; shadow logs "would-cover" and the act stays parked; off changes nothing;
  - no cover from another frame, for another act, from a withdrawn or expired certificate, or for an entry that names no frame;
  - it bites only where the entry is in enforce (point 12): an entry in shadow never parked anything.
  - a certificate is frame-wide: it never covers an act declared per_subject (decided 2026-11-21, work room seq 400).

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import jurisdiction, regulatory_auth as ra  # noqa: E402

REGULATOR, OTHER = "eu.cover.test", "elsewhere.cover.test"


def profile(**entry):
    e = {"authority": "BaFin", "mode": "enforce", "authority_frame": REGULATOR}
    e.update(entry)
    return {"name": "DE test", "version": 1, "requires_authorization": {"fiat.lane": {k: v for k, v in e.items() if v is not None}}}


@pytest.fixture
async def mk(monkeypatch):
    from agentvault_registry.config import settings
    monkeypatch.setattr(settings, "JURISDICTION_MODE", "shadow", raising=False)     # as on EU and ASIA: only an entry in enforce parks
    monkeypatch.setenv("REGULATORY_CERTIFICATES_MODE", "enforce")
    monkeypatch.setenv("REGISTRY_NAME", "Certified Frame")      # V0679 79-OPC: the name the held certificates' subject carries
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    jurisdiction.clear_cache()
    yield maker
    jurisdiction.clear_cache()
    await engine.dispose()


async def declare(mk, doc):
    from agentvault_registry.services.exchange_service import set_flag
    assert not jurisdiction.validate_profile(doc), jurisdiction.validate_profile(doc)
    async with mk() as db:
        await set_flag(db, jurisdiction.FLAG_KEY, json.dumps(doc))
    jurisdiction.clear_cache()


async def hold(mk, *, issuer=REGULATOR, actions=("fiat.lane",), days=30, withdrawn=False, h="c" * 64, subject=None):
    from agentvault_registry.services import federation_licence as fl
    now = dt.datetime.now(dt.timezone.utc)
    subject = subject or {"trust_domain": fl.local_trust_domain(), "name": "Certified Frame"}    # V0679 79-OPC: as receive() stores it
    async with mk() as db:
        db.add(models.HeldCertificate(hash=h, issuer_trust_domain=issuer, issuer_name="EU", payload={"permitted_actions": list(actions),
                                      "jurisdiction": "DE", "domain": "financial", "subject": subject}, jws="a.b.c", issuer_key={},
                                      expires_at=now + dt.timedelta(days=days), withdrawn_at=(now if withdrawn else None)))
        await db.commit()


async def gate(mk):
    async with mk() as db:
        await ra.check_regulatory_authorization(db, "fiat.lane", actor="test")


async def parked(mk) -> bool:
    try:
        await gate(mk)
    except HTTPException as e:
        assert e.status_code == 409, e.detail
        return True
    return False


async def test_a_live_certificate_from_the_named_frame_lets_a_parked_act_through_under_enforce(mk, caplog):
    await declare(mk, profile())
    assert await parked(mk)                                         # the control: no authorization, no certificate: parked
    await hold(mk)
    with caplog.at_level(logging.INFO):
        assert not await parked(mk)
    assert "decision=allow-certificate" in caplog.text


async def test_shadow_logs_would_cover_and_the_act_stays_parked_and_off_changes_nothing(mk, monkeypatch, caplog):
    await declare(mk, profile())
    await hold(mk)
    monkeypatch.setenv("REGULATORY_CERTIFICATES_MODE", "shadow")
    with caplog.at_level(logging.INFO):
        assert await parked(mk)
    assert "decision=would-cover" in caplog.text
    monkeypatch.setenv("REGULATORY_CERTIFICATES_MODE", "off")
    caplog.clear()
    with caplog.at_level(logging.INFO):
        assert await parked(mk)
    assert "would-cover" not in caplog.text and "allow-certificate" not in caplog.text


@pytest.mark.parametrize("held", [
    {"issuer": OTHER},                     # another regulator frame than the entry names
    {"actions": ("exchange.ipo",)},        # a certificate for another act
    {"withdrawn": True},                   # withdrawn
    {"days": -1},                          # expired
])
async def test_no_cover_from_another_frame_another_act_or_a_dead_certificate(mk, held):
    await declare(mk, profile())
    await hold(mk, **held)
    assert await parked(mk)


async def test_an_entry_that_names_no_frame_takes_no_certificate(mk):
    await declare(mk, profile(authority_frame=None))
    await hold(mk)
    assert await parked(mk)


async def test_it_bites_only_in_enforce_an_entry_in_shadow_never_parked(mk, monkeypatch):
    await declare(mk, profile(mode="shadow"))
    assert not await parked(mk)


@pytest.mark.parametrize("action,entry", [
    ("exchange.ipo", {}),                              # per_subject by default
    ("fiat.lane", {"scope": "per_subject"}),           # declared per_subject
])
async def test_a_frame_wide_certificate_never_covers_a_per_subject_act(mk, action, entry):
    """Decided 2026-11-21 (work room seq 400): a certificate is frame-wide; a per_subject act needs its own authorization per subject."""
    e = {"authority": "BaFin", "mode": "enforce", "authority_frame": REGULATOR, **entry}
    await declare(mk, {"name": "DE test", "version": 1, "requires_authorization": {action: e}})
    await hold(mk, actions=(action,))
    async with mk() as db:
        with pytest.raises(HTTPException) as ex:
            await ra.check_regulatory_authorization(db, action, subject_ref="listing-1", actor="test")
    assert ex.value.status_code == 409


def test_authority_frame_is_validated_as_a_trust_domain():
    assert not ra.validate_requirements_block({"fiat.lane": {"authority": "BaFin", "authority_frame": REGULATOR}})
    errs = ra.validate_requirements_block({"fiat.lane": {"authority": "BaFin", "authority_frame": "https://eu.cover.test"}})
    assert errs and "authority_frame" in errs[0]
