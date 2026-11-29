"""V0676 76-BK (order gwo_16bb93ca221678e1fcb729f6; session-release's rehearsal 73-R3b, work room seq 1822): a regulator's binding can be stored on a
registry whose schema the MIGRATIONS built, as every real registry's is.

PUT /api/v1/admin/federation/regulator-binding (73-R2) stores the binding as a registry_card_assets row of kind 'regulator'. Migration 0141 added
ck_registry_card_assets_kind CHECK (kind IN ('icon','avatar')) and the model does not declare it, so 73-R2's real-Postgres test, which built its tables
from the models, never met the check, and every migrated registry, production included, answered 409 INTEGRITY_ERROR. Migration 0260 widens the check
to icon, avatar, regulator; its downgrade restores the old check and refuses while a binding is stored, since the old check would refuse that row.

Here the schema is built the way a frame's own is: `alembic upgrade head` on an empty database. RED on the cut: the store answers 409, and a downgrade
to 0259 has nothing to refuse. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import federation_licence as fl  # noqa: E402
from tests.test_regulator_binding_v0673_db import FTD, PATH, binding, call, raw_of  # noqa: E402

ALEMBIC = pathlib.Path(__file__).resolve().parents[1] / "alembic"
ROUTE = "/api/v1/admin/federation/regulator-binding"
BEFORE = "0259_developer_admin_regulator"


def alembic(verb: str, target: str) -> subprocess.CompletedProcess:
    """`alembic upgrade|downgrade <target>` against the test database, in a fresh interpreter (alembic/env.py reads settings.DATABASE_URL at import)."""
    code = ("from alembic.config import Config; from alembic import command; c = Config(); "
            f"c.set_main_option('script_location', {str(ALEMBIC)!r}); command.{verb}(c, {target!r})")
    return subprocess.run([sys.executable, "-c", code], env=dict(os.environ, DATABASE_URL=URL), capture_output=True, text=True, timeout=900)


async def check_definition(f) -> str:
    """The check on the table the MIGRATIONS built (public.registry_card_assets). Read by name alone it is ambiguous: other real-Postgres tests
    that share ORGS_TEST_DB build the models' tables in schemas of their own (test_room_join_states_v0670_db) and leave them, and since 0260
    the model declares this check, so their copies carry the same name (the V0676 cut's suite, shard 4: MultipleResultsFound)."""
    async with f.mk() as db:
        return (await db.execute(text("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'ck_registry_card_assets_kind' "
                                      "AND conrelid = 'public.registry_card_assets'::regclass"))).scalar_one()


@pytest.fixture
async def frame(monkeypatch):
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", FTD)
    monkeypatch.setenv("REGULATOR_ROLE_ENABLED", "true")
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    up = alembic("upgrade", "head")
    assert up.returncode == 0, up.stderr[-3000:]
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as db:
        db.add(models.Developer(id=1, name="admin", email="admin@example.org", hashed_password="x", handle="admin", is_verified=True))
        await db.flush()
        row, _priv = await fl.get_or_create_key(db)
        await db.commit()
        thumb = fl.jwk_thumbprint(dict(row.public_jwk))

    import inspect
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
    admin_dep = inspect.signature(route.put_regulator_binding).parameters["current_developer"].default.dependency
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[require_mainframe_only] = lambda: None
    app.dependency_overrides[admin_dep] = lambda: SimpleNamespace(id=1)
    app.dependency_overrides[route._admin[0].dependency] = lambda: SimpleNamespace(id=1)
    yield type("F", (), {"mk": mk, "app": app, "thumb": thumb})
    await engine.dispose()


@pytest.mark.asyncio
async def test_a_binding_is_stored_and_served_on_a_schema_the_migrations_built(frame):
    raw = raw_of(binding(frame.thumb))
    r = await call(frame, "PUT", ROUTE, raw)
    assert r.status_code == 200, r.text
    served = await call(frame, "GET", PATH)
    assert served.status_code == 200 and served.content == raw
    assert "regulator" in await check_definition(frame)


@pytest.mark.asyncio
async def test_the_check_still_refuses_a_kind_no_route_writes(frame):
    """The control: the widened check still guards the table (a typo'd kind is refused, as 0141 meant)."""
    async with frame.mk() as db:
        with pytest.raises(IntegrityError):
            await db.execute(text("INSERT INTO registry_card_assets (kind, content, mime, ext, sha256, size_bytes) "
                                  "VALUES ('banner', '\\x00', 'image/png', 'png', repeat('0', 64), 1)"))
            await db.commit()


@pytest.mark.asyncio
async def test_the_downgrade_refuses_while_a_binding_is_stored_and_restores_the_old_check_after(frame):
    assert (await call(frame, "PUT", ROUTE, raw_of(binding(frame.thumb)))).status_code == 200
    down = alembic("downgrade", BEFORE)
    # the migration's own refusal, naming the way out (its title also says "regulator binding" in alembic's log, so that alone proves nothing; and
    # without the refusal Postgres would still refuse the old check over the stored row, with no word on what to do)
    assert down.returncode != 0 and "0260 downgrade refused" in down.stderr and "DELETE /api/v1/admin/federation/regulator-binding" in down.stderr, \
        (down.returncode, down.stderr[-1500:])
    assert "regulator" in await check_definition(frame), "a refused downgrade leaves the check as it was"
    assert (await call(frame, "DELETE", ROUTE)).json() == {"removed": True}
    down = alembic("downgrade", BEFORE)
    assert down.returncode == 0, down.stderr[-3000:]
    old = await check_definition(frame)
    assert "icon" in old and "avatar" in old and "regulator" not in old, old
    assert alembic("upgrade", "head").returncode == 0
    assert "regulator" in await check_definition(frame)
