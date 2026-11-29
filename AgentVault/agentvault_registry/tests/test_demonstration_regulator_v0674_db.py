"""V0674 74-DM (order gwo_2d6cf16b99e164270a19b0f0; the legal draft's section 4.11(g)): a demonstration regulator is marked as one and never covers
a regulated act on production. On REAL PostgreSQL registries through the REAL claim (services/regulator_role.normalize_claim), the REAL issue and
receive (services/regulatory_certificates, 71-RG2's two-registry world) and the REAL gate (services/regulatory_auth.check_regulatory_authorization,
71-RG3's harness).

Pinned:
  - the claim takes `demonstration` (true, signed by the genesis inside the licence like the rest of the claim); a real claim is unchanged byte
    for byte (no key at all);
  - a demonstration regulator's certificates carry `demonstration: true` in their signed payload, and the issued and held views say so; a
    certified frame refuses an unmarked certificate from a demonstration regulator;
  - REGAUTH takes a demonstration certificate as cover only where the registry states it is a sandbox (REGISTRY_ENVIRONMENT=sandbox):
    on production (unset, the default) or any other value it is no cover, whatever REGULATORY_CERTIFICATES_MODE says; a real certificate
    covers on production as before.
RED before: the claim refused or dropped the key, no certificate carried it, and a demonstration certificate covered on production.
The claim's own rule (pure) is tests/test_demonstration_claim_v0674.py. Skipped unless ORGS_TEST_DB, CODE_PASSPORT_TEST_DB and
CODE_PASSPORT_HOME_TEST_DB name throwaway databases it may WIPE.
"""
from __future__ import annotations

import json
import logging
import os

import pytest

if not (os.environ.get("ORGS_TEST_DB") and os.environ.get("CODE_PASSPORT_TEST_DB") and os.environ.get("CODE_PASSPORT_HOME_TEST_DB")):
    # skipped HERE, before importing the harnesses (whose own module-level skip would be counted against their file in CI's allowance)
    pytest.skip("needs REAL Postgres databases it may wipe: ORGS_TEST_DB, CODE_PASSPORT_TEST_DB and CODE_PASSPORT_HOME_TEST_DB. "
                "Skipped, never silently passed.", allow_module_level=True)

# ── issue and receive, on 71-RG2's two real registries ───────────────────────────────────────────────────────────────────────────────────────
from tests.test_regulatory_certificates_v0671_db import world  # noqa: F401,E402  (71-RG2's two-registry fixture)


@pytest.mark.parametrize("world", ["demonstration"], indirect=True)
async def test_a_demonstration_regulators_certificate_is_marked_and_held_marked(world):
    f = world.facts()
    status, out = await world.issue(f, await world.approval(f))
    assert status == 201, out
    _h, payload, _si, _sig = world.fl.parse_jws(out["certificate"])
    assert payload.get("demonstration") is True, payload                                                 # red before: no mark
    assert out.get("demonstration") is True                                                              # the regulator's issued view
    async with world.on("ASIA") as a:
        [held] = await world.rc.live_held(a)
    assert (held.payload or {}).get("demonstration") is True and world.rc.held_view(held)["demonstration"] is True


async def test_a_real_regulators_certificate_carries_no_mark(world):
    f = world.facts()
    status, out = await world.issue(f, await world.approval(f))
    assert status == 201, out
    _h, payload, _si, _sig = world.fl.parse_jws(out["certificate"])
    assert "demonstration" not in payload and out.get("demonstration") is False
    async with world.on("ASIA") as a:
        [held] = await world.rc.live_held(a)
    assert world.rc.held_view(held)["demonstration"] is False


@pytest.mark.parametrize("world", ["demonstration"], indirect=True)
async def test_a_certified_frame_refuses_an_unmarked_certificate_from_a_demonstration_regulator(world):
    """A demonstration regulator's key signs a certificate without the mark (as an older or a rogue issuer would): the frame holds nothing."""
    f = world.facts()
    async with world.on("EU") as eu:
        key_row, priv = await world.fl.get_or_create_key(eu)
    jws = world.fl.sign_jws({**f, "decided_by_role": "owner"}, priv, kid=key_row.kid, typ=world.rc.TYP)
    from tests.test_regulatory_certificates_v0671_db import _read
    async with world.on("ASIA") as a:
        status, body = _read(await world.R.receive({"certificate": jws, "licence": world.eu_licence}, world.peer["spiffe"], a))
    assert status == 403 and "demonstration" in json.dumps(body), (status, body)                         # red before: held
    async with world.on("ASIA") as a:
        assert await world.rc.live_held(a) == []


# ── REGAUTH's cover, on 71-RG3's harness ─────────────────────────────────────────────────────────────────────────────────────────────────────
from tests.test_regauth_certificate_cover_v0671_db import declare, hold, mk, parked, profile  # noqa: F401,E402  (71-RG3's harness)


async def _hold_demo(mk, h="d" * 64):
    import datetime as dt
    from agentvault_registry import models
    from agentvault_registry.services import federation_licence as fl
    now = dt.datetime.now(dt.timezone.utc)
    async with mk() as db:
        db.add(models.HeldCertificate(hash=h, issuer_trust_domain="eu.cover.test", issuer_name="EU", jws="a.b.c", issuer_key={},
                                      payload={"permitted_actions": ["fiat.lane"], "jurisdiction": "DE", "domain": "financial",
                                               "demonstration": True,
                                               "subject": {"trust_domain": fl.local_trust_domain(), "name": "Certified Frame"}},   # V0679 79-OPC
                                      expires_at=now + dt.timedelta(days=30)))
        await db.commit()


@pytest.mark.parametrize("env", [None, "production", "staging", "Sandbox"])
async def test_a_demonstration_certificate_is_no_cover_outside_a_sandbox(mk, monkeypatch, env, caplog):
    if env is None:
        monkeypatch.delenv("REGISTRY_ENVIRONMENT", raising=False)                                        # unset reads production
    else:
        monkeypatch.setenv("REGISTRY_ENVIRONMENT", env)
    await declare(mk, profile())
    await _hold_demo(mk)
    with caplog.at_level(logging.WARNING):
        assert await parked(mk), env                                                                     # red before: it covered
    assert "demonstration" in caplog.text


async def test_a_demonstration_certificate_covers_on_a_sandbox_and_a_real_one_on_production(mk, monkeypatch):
    await declare(mk, profile())
    await _hold_demo(mk)
    monkeypatch.setenv("REGISTRY_ENVIRONMENT", "sandbox")
    assert not await parked(mk)                                                                          # a sandbox in enforce: covered
    monkeypatch.delenv("REGISTRY_ENVIRONMENT", raising=False)
    await hold(mk)                                                                                       # a real certificate beside it
    assert not await parked(mk)                                                                          # production: the real one covers
