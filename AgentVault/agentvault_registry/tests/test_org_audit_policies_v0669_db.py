"""V0669 T6: migration 0239's emission-policy rows on a REAL Postgres: the upgrade inserts one row per new organization event type (registry yes, TEG no, audit only), twice
is a no-op, a pre-existing row of the same type is left as it is, and the downgrade removes only these rows. Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE."""
from __future__ import annotations

import importlib.util
import os
import pathlib
from urllib.parse import urlparse

import pytest

PG = os.environ.get("FIRMS_TEST_DB")
if not PG:
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _migration():
    spec = importlib.util.spec_from_file_location("m0239", ROOT / "alembic" / "versions" / "0239_org_audit_events.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
async def engine():
    from sqlalchemy.ext.asyncio import create_async_engine
    from agentvault_registry import models
    assert urlparse(PG).path.lstrip("/").startswith("test_")
    eng = create_async_engine(PG)
    async with eng.begin() as c:
        await c.execute(text("DROP SCHEMA public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
        await c.run_sync(models.Base.metadata.create_all)
    yield eng
    async with eng.begin() as c:
        await c.execute(text("DROP SCHEMA public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
    await eng.dispose()


def _apply(sync_conn, fn_name):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    mod = _migration()
    ctx = MigrationContext.configure(sync_conn)
    with Operations.context(ctx):
        getattr(mod, fn_name)()


async def _rows(eng):
    async with eng.connect() as c:
        return {r[0]: (r[1], r[2], r[3]) for r in (await c.execute(text(
            "SELECT event_type, emit_from_teg, emit_from_registry, skip_in_projection FROM event_emission_policies WHERE event_type LIKE 'Organization%'"))).all()}


async def test_upgrade_inserts_every_new_type_registry_only_and_audit_only_then_a_second_run_changes_nothing(engine):
    mod = _migration()
    async with engine.begin() as c:
        await c.run_sync(lambda sc: _apply(sc, "upgrade"))
    rows = await _rows(engine)
    assert set(mod._NEW_TYPES) <= set(rows) and len(mod._NEW_TYPES) == 23
    assert all(rows[t] == (False, True, True) for t in mod._NEW_TYPES)                 # TEG no, registry yes, no projection
    async with engine.begin() as c:
        await c.run_sync(lambda sc: _apply(sc, "upgrade"))
    assert await _rows(engine) == rows


async def test_a_row_that_already_exists_is_left_as_it_is_and_the_downgrade_removes_only_these(engine):
    mod = _migration()
    async with engine.begin() as c:
        await c.execute(text("INSERT INTO event_emission_policies (event_type, emit_from_teg, emit_from_registry, skip_in_projection) VALUES ('OrganizationCreated', false, true, true)"))
        await c.execute(text("INSERT INTO event_emission_policies (event_type, emit_from_teg, emit_from_registry, skip_in_projection) VALUES ('OrganizationLogoChanged', false, false, false)"))
        await c.run_sync(lambda sc: _apply(sc, "upgrade"))
    rows = await _rows(engine)
    assert rows["OrganizationLogoChanged"] == (False, False, False)                  # an operator's own setting survives
    async with engine.begin() as c:
        await c.run_sync(lambda sc: _apply(sc, "downgrade"))
    after = await _rows(engine)
    assert "OrganizationCreated" in after and not (set(mod._NEW_TYPES) & set(after))


async def test_agent_counts_count_the_agents_assigned_to_each_organization_in_one_query(engine):
    """V0669 T6 (lead, room seq 6175): GET /organizations/{id} answered agent_count null while 7 agents were assigned. The helper the route answers with."""
    import datetime as dt
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from agentvault_registry import models
    from agentvault_registry.routers.organizations import _agent_counts
    then = dt.datetime.now(dt.timezone.utc)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        s.add(models.Developer(id=1, name="D", email="d@example.invalid", hashed_password="x", is_verified=True, profile_visibility="public", admin_treasury=False,
                               admin_support=False, admin_enforcement=False, admin_federation=False, admin_platform=False, agents_unlisted_by_default=False,
                               is_suspended=False, provisioning_months_total=0, created_at=then, updated_at=then))
        await s.flush()
        for oid in ("org-a", "org-b", "org-c"):
            s.add(models.Organization(id=oid, name=oid, slug=oid, owner_id=1, created_at=then, updated_at=then))
        await s.flush()
        for i, org in enumerate(["org-a"] * 7 + ["org-b"] * 2 + [None]):
            s.add(models.Agent(did=f"did:a:{i}", client_id=f"c{i}", hashed_client_secret="x", creator_developer_id=1, status="active", created_at=then, enforcement_status="active",
                               reputation_bond_status="none", mtls_enabled=False, is_canary=False, bears_corner_flare=False, bears_encirclement_flare=False, organization_id=org))
        await s.commit()
        got = await _agent_counts(s, ["org-a", "org-b", "org-c"])
    assert got == {"org-a": 7, "org-b": 2}                      # an organization with none is absent (the route answers 0)
    assert await _agent_counts(s, []) == {}
