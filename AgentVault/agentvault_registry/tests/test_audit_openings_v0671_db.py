"""V0671 71-A7 (order gwo_2a90f22d66d48e16ccbc7bd8; DESIGN_2026-11-21_REGULATOR_FRAME_AUDITOR_RAIL.md section 3.1, "Openings"): ZKP openings delivered
under an audit grant, on a REAL Postgres through the REAL routes (routers/audit_grants.py), A1's harness.

The registry's half: the grantee names its key and asks; only an attestation of the grant's subject can be asked; only the attestation's own agent
can deliver, and only in the envelope's shape; the delivered opening is stored exactly as sealed (the registry never opens it) and served to the
grantee as a logged read, which 71-A6's manifest then covers; anyone else is refused, and with the switch off every route answers 404. The
check that refuses an opening whose commitment is not the attestation's is the auditor's, offline (theprotocol-sdk's tests).

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import base64
import datetime as dt
import os
import secrets
import uuid
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import attestation_signer  # noqa: E402
from agentvault_registry.services import audit_grants as ag  # noqa: E402
from agentvault_registry.services import audit_openings as ao  # noqa: E402

OWNER, AUDITOR, STRANGER = 1, 2, 3
MINE = "did:theprotocol:eu.theprotocol.cloud:aaaaaaaa-0000-4000-8000-00000000000a"
THEIRS = "did:theprotocol:eu.theprotocol.cloud:bbbbbbbb-0000-4000-8000-00000000000b"
def _x25519_public_b64():
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    return base64.b64encode(X25519PrivateKey.generate().public_key().public_bytes_raw()).decode()


KEY = _x25519_public_b64()
ZERO_KEY = base64.b64encode(bytes(32)).decode()          # a degenerate point the HPKE suite refuses


def _sealed():
    """An envelope's shape (the registry never opens one, so its bytes need not open; theprotocol-sdk's tests seal real ones)."""
    return {"alg": ao.ALG, "enc": base64.b64encode(secrets.token_bytes(32)).decode(), "ct": base64.b64encode(secrets.token_bytes(80)).decode()}


@pytest.fixture
async def mk(monkeypatch, tmp_path):
    monkeypatch.setenv("AUDIT_GRANTS_MODE", "on")
    monkeypatch.setenv("BUNDLE_SIGNING_KEY_PATH", str(tmp_path / "bundle.key"))
    attestation_signer._KEY_CACHE.clear()
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    atts = {}
    async with maker() as s:
        for i in (OWNER, AUDITOR, STRANGER):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True))
        await s.flush()
        s.add(models.Agent(did=MINE, client_id="mine", hashed_client_secret="x", creator_developer_id=OWNER, status="active"))
        s.add(models.Agent(did=THEIRS, client_id="theirs", hashed_client_secret="x", creator_developer_id=STRANGER, status="active"))
        await s.flush()
        for name, did, verified in (("mine", MINE, True), ("theirs", THEIRS, True), ("unverified", MINE, False)):
            a = models.Attestation(id=uuid.uuid4(), agent_did=did, circuit_id="fairMarkupPolicy/v2.0.0", circuit_version="2.0.0",
                                   public_inputs={"max_markup_bps": "3000", "offered_price": "1200", "context": "0x1234"},
                                   proof_hash=secrets.token_hex(32), verified=verified)
            s.add(a)
            atts[name] = str(a.id)
        await s.commit()
    monkeypatch.setattr(ag, "_notice", lambda *a, **k: None)
    maker.atts = atts
    yield maker
    attestation_signer._KEY_CACHE.clear()
    await engine.dispose()


def _app(maker, dev_id=None, agent_did=None):
    from fastapi import FastAPI
    from agentvault_registry import database
    from agentvault_registry.errors import register_error_handlers
    from agentvault_registry.routers import audit_grants as routes
    from agentvault_registry.security import get_current_actor_for_read_or_key, get_current_agent, get_current_developer
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(routes.router)

    async def get_db():
        async with maker() as s:
            yield s
    me = SimpleNamespace(id=dev_id or 99, name=f"d{dev_id}", is_admin=False)
    app.dependency_overrides[database.get_db] = get_db
    app.dependency_overrides[get_current_developer] = lambda: me
    app.dependency_overrides[get_current_actor_for_read_or_key] = lambda: {"kind": "developer", "developer": me}
    app.dependency_overrides[get_current_agent] = lambda: SimpleNamespace(did=agent_did or "did:none", id=0)
    return app


async def call(maker, method, path, json_body=None, dev=None, agent=None):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=_app(maker, dev, agent)), base_url="http://reg.test") as c:
        return await c.request(method, path, json=json_body)


async def _grant(maker):
    r = await call(maker, "POST", "/api/v1/audit-grants", {"scope_kind": "developer", "grantee_developer_id": AUDITOR, "purpose": "the review",
                                                          "expires_in_days": 7}, dev=OWNER)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def test_the_grantee_names_a_key_and_asks_only_for_an_attestation_of_the_subject(mk):
    gid = await _grant(mk)
    r = await call(mk, "POST", f"/api/v1/audit-grants/{gid}/openings", {"attestation_id": mk.atts["mine"]}, dev=AUDITOR)
    assert (r.status_code, r.json().get("code")) == (409, "no_opening_key"), r.text
    for bad in ("not a key", base64.b64encode(bytes(31)).decode(), ZERO_KEY):
        r = await call(mk, "PUT", f"/api/v1/audit-grants/{gid}/opening-key", {"opening_key": bad}, dev=AUDITOR)
        assert (r.status_code, r.json().get("code")) == (422, "opening_key"), (bad, r.text)
    r = await call(mk, "PUT", f"/api/v1/audit-grants/{gid}/opening-key", {"opening_key": KEY}, dev=OWNER)      # not the grantee
    assert r.status_code == 404, r.text
    r = await call(mk, "PUT", f"/api/v1/audit-grants/{gid}/opening-key", {"opening_key": KEY}, dev=AUDITOR)
    assert r.status_code == 200 and r.json()["opening_key"] == KEY, r.text
    for which in ("theirs", "unverified"):
        r = await call(mk, "POST", f"/api/v1/audit-grants/{gid}/openings", {"attestation_id": mk.atts[which]}, dev=AUDITOR)
        assert (r.status_code, r.json().get("code")) == (404, "no_attestation"), (which, r.text)
    r = await call(mk, "POST", f"/api/v1/audit-grants/{gid}/openings", {"attestation_id": mk.atts["mine"]}, dev=AUDITOR)
    assert r.status_code == 201 and r.json()["state"] == "requested" and r.json()["agent_did"] == MINE, r.text
    again = await call(mk, "POST", f"/api/v1/audit-grants/{gid}/openings", {"attestation_id": mk.atts["mine"]}, dev=AUDITOR)
    assert again.json()["id"] == r.json()["id"]                                            # one request per grant and attestation
    r = await call(mk, "POST", f"/api/v1/audit-grants/{gid}/openings", {"attestation_id": mk.atts["mine"]}, dev=STRANGER)
    assert r.status_code == 404, r.text


async def test_only_the_attestations_agent_delivers_it_sealed_and_the_grantee_reads_it_logged(mk):
    gid = await _grant(mk)
    await call(mk, "PUT", f"/api/v1/audit-grants/{gid}/opening-key", {"opening_key": KEY}, dev=AUDITOR)
    oid = (await call(mk, "POST", f"/api/v1/audit-grants/{gid}/openings", {"attestation_id": mk.atts["mine"]}, dev=AUDITOR)).json()["id"]
    assert (await call(mk, "GET", "/api/v1/agent/audit-openings", agent=THEIRS)).json()["openings"] == []
    mine = (await call(mk, "GET", "/api/v1/agent/audit-openings", agent=MINE)).json()["openings"]
    assert [o["id"] for o in mine] == [oid] and mine[0]["seal_to"] == KEY and mine[0]["alg"] == ao.ALG
    assert mine[0]["info"] == ao.info_for(gid, mk.atts["mine"], MINE)
    sealed = _sealed()
    r = await call(mk, "POST", f"/api/v1/agent/audit-openings/{oid}", {"sealed": sealed}, agent=THEIRS)
    assert r.status_code == 404, r.text
    r = await call(mk, "POST", f"/api/v1/agent/audit-openings/{oid}", {"sealed": {**sealed, "enc": "AAAA"}}, agent=MINE)
    assert (r.status_code, r.json().get("code")) == (422, "sealed"), r.text
    r = await call(mk, "POST", f"/api/v1/agent/audit-openings/{oid}", {"sealed": sealed}, agent=MINE)
    assert r.status_code == 200 and r.json()["state"] == "delivered", r.text
    r = await call(mk, "POST", f"/api/v1/agent/audit-openings/{oid}", {"sealed": _sealed()}, agent=MINE)
    assert (r.status_code, r.json().get("code")) == (409, "already_delivered"), r.text
    async with mk() as s:
        row = await s.get(models.AuditOpening, oid)
    assert row.sealed == sealed                                                            # stored exactly as sealed: never opened
    r = await call(mk, "GET", f"/api/v1/audit/{gid}/openings", dev=AUDITOR)
    assert r.status_code == 200, r.text
    served = r.json()["data"]
    assert [o["id"] for o in served] == [oid] and served[0]["sealed"] == sealed and served[0]["info"] == ao.info_for(gid, mk.atts["mine"], MINE)
    m = (await call(mk, "GET", f"/api/v1/audit-grants/{gid}/evidence", dev=AUDITOR)).json()
    assert [x["read"] for x in m["reads"]] == ["openings"] and m["reads"][0]["answer_sha256"] == ag.answer_digest(r.json())


async def test_off_answers_404_on_every_opening_route_and_retention_covers_openings(mk, monkeypatch):
    gid = await _grant(mk)
    monkeypatch.setenv("AUDIT_GRANTS_MODE", "off")
    for method, path, body, who in (("PUT", f"/api/v1/audit-grants/{gid}/opening-key", {"opening_key": KEY}, {"dev": AUDITOR}),
                                    ("POST", f"/api/v1/audit-grants/{gid}/openings", {"attestation_id": mk.atts["mine"]}, {"dev": AUDITOR}),
                                    ("GET", "/api/v1/agent/audit-openings", None, {"agent": MINE}),
                                    ("POST", "/api/v1/agent/audit-openings/aop_x", {"sealed": _sealed()}, {"agent": MINE})):
        r = await call(mk, method, path, body, **who)
        assert r.status_code == 404, (path, r.status_code, r.text)
    from agentvault_registry.background_tasks import audit_retention_worker as w
    assert ("audit_openings", "requested_at", True) in w.EXTRA_TABLES
