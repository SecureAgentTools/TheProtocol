"""V0681 80-F2 (order gwo_04aab06be9d3a1446055510f), auditor 3: on Sandbox Gallery a grant Tomas holds read "an organization from developer #5003":
the console had only the grantor's number, and the organization's name only for one the reader owns. The list now carries both names: the
grantor's display name, else the name on its account, and the organization (or account) the grant covers. RED before: neither key exists.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import datetime as dt
import os
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import audit_grants as ag  # noqa: E402

OWNER, AUDITOR, SOLO = 1, 2, 3
ORG = "org-cooperative"


@pytest.fixture
async def maker(monkeypatch):
    monkeypatch.setenv("AUDIT_GRANTS_MODE", "on")
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    now = dt.datetime.now(dt.timezone.utc)
    async with mk() as s:
        s.add(models.Developer(id=OWNER, name="svc-tours (Sandbox Gallery)", email="o@example.org", hashed_password="x", is_verified=True))
        s.add(models.Developer(id=AUDITOR, name="Tomas (demo)", email="a@example.org", hashed_password="x", is_verified=True))
        s.add(models.Developer(id=SOLO, name="solo account", display_name="Ada", email="s@example.org", hashed_password="x", is_verified=True))
        await s.flush()
        s.add(models.Organization(id=ORG, name="Lantern Row Cooperative", slug="lantern-row", owner_id=OWNER, is_active=True, settings={}))
        await s.flush()
        s.add(models.OrganizationMember(id="om-owner", organization_id=ORG, developer_id=OWNER, role="owner", is_active=True))
        for gid, kind, ref, by in (("ag-org", "organization", ORG, OWNER), ("ag-dev", "developer", str(SOLO), SOLO)):
            s.add(models.AuditGrant(id=gid, scope_kind=kind, scope_ref=ref, grantee_developer_id=AUDITOR, purpose="the annual audit",
                                    granted_by_developer_id=by, created_at=now, expires_at=now + dt.timedelta(days=10)))
        await s.commit()
    yield mk
    await engine.dispose()


async def _held(mk, who):
    async with mk() as s:
        return {g["id"]: g for g in (await ag.list_for(s, SimpleNamespace(id=who)))["held"]}


async def test_a_held_grant_names_its_grantor_and_the_organization(maker):
    g = (await _held(maker, AUDITOR))["ag-org"]
    assert g["granted_by_name"] == "svc-tours (Sandbox Gallery)"
    assert g["scope_name"] == "Lantern Row Cooperative"


async def test_a_display_name_wins_over_the_account_name(maker):
    g = (await _held(maker, AUDITOR))["ag-dev"]
    assert g["granted_by_name"] == "Ada"
    assert g["scope_name"] == "Ada"


async def test_the_audited_side_reads_the_same_names(maker):
    async with maker() as s:
        about = {g["id"]: g for g in (await ag.list_for(s, SimpleNamespace(id=OWNER)))["about_me"]}
    assert about["ag-org"]["granted_by_name"] == "svc-tours (Sandbox Gallery)"
    assert about["ag-org"]["scope_name"] == "Lantern Row Cooperative"
