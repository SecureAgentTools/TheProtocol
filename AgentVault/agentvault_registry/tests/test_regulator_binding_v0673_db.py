"""V0673 73-R2 (order gwo_5a7bac5a0591360ea6637cb6; 71-RG4's finding 1), on a REAL PostgreSQL through the REAL routes: a regulator frame serves the
authority's binding of it, so no hand edit on the edge is needed.

Pinned (the order's list): a stored binding is served byte for byte at /.well-known/theprotocol-regulator.json; a binding signed by another key
(naming another licence key) or naming another trust domain is refused at upload and nothing is stored; none stored answers 404; the genesis's own
fetch-and-verify (RG1's fetch_binding and verify_binding) passes against the served file. Beside them: a tampered signature and an expired binding
are refused; the switch off refuses the writes; DELETE removes it; the status re-verifies (a rotated licence key reads verifies: false); the card
asset rehydrate never writes the binding into the icon directory.

RED before: no route served the file (404 from the router, the walk's edge location the only way) and no admin route stored one. Skipped unless
ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import datetime as dt
import json
import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import federation_licence as fl  # noqa: E402
from agentvault_registry.services import regulator_role as rr  # noqa: E402
from tests.test_regulator_role_v0671_db import AUTHORITY_PRIV, _b64, _jwk  # noqa: E402

FTD = "sandbox-r.regulator.test"                   # this registry: the regulator frame the authority binds
AUTHORITY = "authority.example.org"                 # where the genesis fetches the binding (the frame's own public host in the sandbox)
PATH = "/.well-known/theprotocol-regulator.json"


def binding(thumbprint, **over):
    payload = {"kind": rr.BINDING_KIND, "trust_domain": FTD, "licence_key": thumbprint,
               "valid_until": (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=90)).isoformat()}
    payload.update(over)
    key = _jwk(AUTHORITY_PRIV)
    return {"payload": payload, "key": key, "signature": {"alg": "EdDSA", "kid": fl.jwk_thumbprint(key),
                                                          "value": _b64(AUTHORITY_PRIV.sign(rr.canonical(payload)))}}


def raw_of(doc) -> bytes:
    """Written the way an administrator's file is: indented, its own key order, a trailing newline (so byte for byte means byte for byte)."""
    return (json.dumps(doc, indent=2) + "\n").encode()


@pytest.fixture
async def frame(monkeypatch):
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", FTD)
    monkeypatch.setenv("REGULATOR_ROLE_ENABLED", "true")
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as db:
        db.add(models.Developer(id=1, name="admin", email="admin@example.org", hashed_password="x", handle="admin", is_verified=True))
        await db.flush()                                      # the administrator who uploads (registry_card_assets.updated_by)
        row, _priv = await fl.get_or_create_key(db)           # this frame's licence key, as POST /admin/federation/licence/key mints it
        await db.commit()
        thumb = fl.jwk_thumbprint(dict(row.public_jwk))

    from types import SimpleNamespace
    from fastapi import FastAPI
    from agentvault_registry.core.mainframe_gate import require_mainframe_only
    from agentvault_registry.database import get_db
    from agentvault_registry.errors import register_error_handlers
    from agentvault_registry.routers import federation_licence as route
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(route.router)

    async def _db():
        async with mk() as s:
            yield s
    import inspect
    admin_dep = inspect.signature(route.put_regulator_binding).parameters["current_developer"].default.dependency
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[require_mainframe_only] = lambda: None
    app.dependency_overrides[admin_dep] = lambda: SimpleNamespace(id=1)
    app.dependency_overrides[route._admin[0].dependency] = lambda: SimpleNamespace(id=1)
    yield type("F", (), {"mk": mk, "app": app, "thumb": thumb})
    await engine.dispose()


async def call(f, method, path, content=None):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=f.app), base_url=f"https://{AUTHORITY}") as c:
        return await c.request(method, path, content=content, headers={"Content-Type": "application/json"} if content is not None else None)


@pytest.mark.asyncio
async def test_none_stored_answers_404(frame):
    r = await call(frame, "GET", PATH)
    assert r.status_code == 404 and "no regulator binding" in r.text


@pytest.mark.asyncio
async def test_a_stored_binding_is_served_byte_for_byte(frame):
    raw = raw_of(binding(frame.thumb))
    r = await call(frame, "PUT", "/api/v1/admin/federation/regulator-binding", raw)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["stored"] is True and body["size"] == len(raw) and body["trust_domain"] == FTD and body["licence_key"] == frame.thumb
    served = await call(frame, "GET", PATH)
    assert served.status_code == 200 and served.content == raw and served.headers["content-type"].startswith("application/json")
    status = (await call(frame, "GET", "/api/v1/admin/federation/regulator-binding")).json()
    assert status["stored"] is True and status["verifies"] is True and status["sha256"] == body["sha256"]


@pytest.mark.asyncio
@pytest.mark.parametrize("over,status,words", [
    ({"licence_key": fl.jwk_thumbprint(_jwk(Ed25519PrivateKey.generate()))}, 403, "another licence key"),   # signed for another key
    ({"trust_domain": "sandbox-a.other.test"}, 403, "not this frame"),
    ({"valid_until": "2020-01-01T00:00:00+00:00"}, 409, "expired"),
])
async def test_a_binding_for_another_key_or_trust_domain_or_expired_is_refused_and_nothing_is_stored(frame, over, status, words):
    r = await call(frame, "PUT", "/api/v1/admin/federation/regulator-binding", raw_of(binding(frame.thumb, **over)))
    assert r.status_code == status and words in r.text, r.text
    assert (await call(frame, "GET", PATH)).status_code == 404


@pytest.mark.asyncio
async def test_a_tampered_signature_or_a_non_document_is_refused(frame):
    doc = binding(frame.thumb)
    doc["payload"]["valid_until"] = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=365)).isoformat()   # changed after signing
    r = await call(frame, "PUT", "/api/v1/admin/federation/regulator-binding", raw_of(doc))
    assert r.status_code == 409 and "does not verify" in r.text, r.text
    for raw, status in ((b"not json", 422), (b"", 422), (b"x" * (rr.BINDING_MAX_BYTES + 1), 413)):
        assert (await call(frame, "PUT", "/api/v1/admin/federation/regulator-binding", raw)).status_code == status
    assert (await call(frame, "GET", PATH)).status_code == 404


@pytest.mark.asyncio
async def test_the_genesis_fetch_and_verify_passes_against_the_served_file(frame, monkeypatch):
    """RG1's own reader, unchanged: fetch_binding over HTTPS from the authority's domain (here the frame's routes behind it), then verify_binding."""
    doc = binding(frame.thumb)
    assert (await call(frame, "PUT", "/api/v1/admin/federation/regulator-binding", raw_of(doc))).status_code == 200
    from agentvault_registry.core import outbound_guard

    def _client(site, **kw):
        assert site == rr.SITE
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=frame.app))
    monkeypatch.setattr(outbound_guard, "guarded_client", _client)
    fetched = await rr.fetch_binding(AUTHORITY)
    assert fetched == doc and rr.binding_hash(fetched) == rr.binding_hash(doc)
    assert rr.verify_binding(fetched, trust_domain=FTD, licence_key_thumbprint=frame.thumb) == (True, "ok", 200)


@pytest.mark.asyncio
async def test_the_switch_off_refuses_the_writes_and_delete_removes_it(frame, monkeypatch):
    raw = raw_of(binding(frame.thumb))
    assert (await call(frame, "PUT", "/api/v1/admin/federation/regulator-binding", raw)).status_code == 200
    monkeypatch.setenv("REGULATOR_ROLE_ENABLED", "false")
    r = await call(frame, "PUT", "/api/v1/admin/federation/regulator-binding", raw)
    assert r.status_code == 403 and "REGULATOR_ROLE_ENABLED" in r.text
    assert (await call(frame, "DELETE", "/api/v1/admin/federation/regulator-binding")).status_code == 403
    monkeypatch.setenv("REGULATOR_ROLE_ENABLED", "true")
    assert (await call(frame, "DELETE", "/api/v1/admin/federation/regulator-binding")).json() == {"removed": True}
    assert (await call(frame, "GET", PATH)).status_code == 404
    assert (await call(frame, "DELETE", "/api/v1/admin/federation/regulator-binding")).json() == {"removed": False}


@pytest.mark.asyncio
async def test_a_rotated_licence_key_makes_the_stored_binding_read_as_no_longer_verifying(frame):
    assert (await call(frame, "PUT", "/api/v1/admin/federation/regulator-binding", raw_of(binding(frame.thumb)))).status_code == 200
    async with frame.mk() as db:
        await db.execute(text("UPDATE federation_licence_keys SET retired_at = now()"))
        await fl.get_or_create_key(db)
        await db.commit()
    status = (await call(frame, "GET", "/api/v1/admin/federation/regulator-binding")).json()
    assert status["stored"] is True and status["verifies"] is False and "another licence key" in status["why"]


@pytest.mark.asyncio
async def test_the_card_asset_rehydrate_never_writes_the_binding_into_the_icon_directory(frame, monkeypatch, tmp_path):
    from agentvault_registry.routers import admin_registry_card as arc
    assert (await call(frame, "PUT", "/api/v1/admin/federation/regulator-binding", raw_of(binding(frame.thumb)))).status_code == 200
    async with frame.mk() as db:
        db.add(models.RegistryCardAsset(kind="icon", content=b"\x89PNG", mime="image/png", ext="png", sha256="0" * 64, size_bytes=4))
        await db.commit()
    monkeypatch.setattr(arc, "_icon_dir", lambda: tmp_path)
    async with frame.mk() as db:
        assert await arc.rehydrate_card_assets(db) == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == ["icon.png"]
