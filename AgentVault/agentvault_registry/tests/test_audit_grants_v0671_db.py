"""V0671 71-A1 (order gwo_bc797b0dc3a1650e20590841): the audit grant on a REAL Postgres through the REAL routes (routers/audit_grants.py).

The design's acceptance (DESIGN_2026-11-21_REGULATOR_FRAME_AUDITOR_RAIL.md section 7, row A1): an expired, a revoked and an out-of-scope read are
refused; a read that cannot be logged is refused with 503 and serves nothing; every served read has its row; with the switch off every route answers
404. Beside them: what never leaves (an e-mail address anywhere in an answer), who may issue and see a grant, the issuer's authority re-derived at
every read, the hourly cap, the money read scoped to the owner's own agents, and the read log's 12-month retention.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import contextlib
import datetime as dt
import os
import uuid
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

import httpx  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import audit_grants as ag  # noqa: E402

OWNER, AUDITOR, STRANGER, MEMBER = 1, 2, 3, 4
ORG = "org-audited"
MINE = "did:theprotocol:eu.theprotocol.cloud:aaaaaaaa-0000-4000-8000-00000000000a"
THEIRS = "did:theprotocol:eu.theprotocol.cloud:bbbbbbbb-0000-4000-8000-00000000000b"


@pytest.fixture
async def mk(monkeypatch):
    monkeypatch.setenv("AUDIT_GRANTS_MODE", "on")
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        for i in (OWNER, AUDITOR, STRANGER, MEMBER):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True))
        await s.flush()
        s.add(models.Organization(id=ORG, name="Audited", slug="audited", owner_id=OWNER, is_active=True, settings={}))
        await s.flush()
        s.add(models.Agent(did=MINE, client_id="mine", hashed_client_secret="x", creator_developer_id=OWNER, status="active",
                           organization_id=ORG if hasattr(models.Agent, "organization_id") else None))
        s.add(models.Agent(did=THEIRS, client_id="theirs", hashed_client_secret="x", creator_developer_id=STRANGER, status="active"))
        await s.flush()
        s.add(models.AgentCard(id=uuid.uuid4(), agent_did=MINE, developer_id=OWNER, name="mine", description="the owner's agent",
                               card_data={"name": "mine"}, is_active=True))
        for i, role in ((OWNER, "owner"), (MEMBER, "member")):
            s.add(models.OrganizationMember(id=f"om-{i}", organization_id=ORG, developer_id=i, role=role, is_active=True))
        await s.commit()
    notices = []
    monkeypatch.setattr(ag, "_notice", lambda type_key, ids, **kw: notices.append((type_key, sorted(ids))))
    maker.notices = notices
    yield maker
    await engine.dispose()


def _app(maker, dev_id):
    from fastapi import FastAPI
    from agentvault_registry import database
    from agentvault_registry.errors import register_error_handlers
    from agentvault_registry.routers import audit_grants as routes
    from agentvault_registry.security import get_current_actor_for_read_or_key, get_current_developer
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(routes.router)

    async def get_db():
        async with maker() as s:
            yield s
    me = SimpleNamespace(id=dev_id, name=f"d{dev_id}", is_admin=False)
    app.dependency_overrides[database.get_db] = get_db
    app.dependency_overrides[get_current_developer] = lambda: me
    app.dependency_overrides[get_current_actor_for_read_or_key] = lambda: {"kind": "developer", "developer": me}
    return app


async def call(maker, dev_id, method, path, json=None):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=_app(maker, dev_id)), base_url="http://reg.test") as c:
        return await c.request(method, path, json=json)


async def grant(maker, by=OWNER, to=AUDITOR, scope="developer", ref=None, days=7):
    body = {"scope_kind": scope, "grantee_developer_id": to, "purpose": "the annual review", "expires_in_days": days}
    if ref:
        body["scope_ref"] = ref
    r = await call(maker, by, "POST", "/api/v1/audit-grants", json=body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def reads(maker, gid):
    async with maker() as s:
        return (await s.execute(select(models.AuditGrantRead).where(models.AuditGrantRead.grant_id == gid))).scalars().all()


def _emails(obj, path="") -> list:
    """Every place an e-mail address (or an e-mail key) shows in an answer."""
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if "email" in str(k).lower():
                out.append(f"{path}.{k}")
            out += _emails(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out += _emails(v, f"{path}[{i}]")
    elif isinstance(obj, str) and "@example.org" in obj:
        out.append(path)
    return out


# --- the switch ------------------------------------------------------------------------------------------------------------

async def test_with_the_switch_off_every_route_answers_404_and_nothing_is_written(mk, monkeypatch):
    gid = await grant(mk)
    monkeypatch.setenv("AUDIT_GRANTS_MODE", "off")
    for method, path in (("POST", "/api/v1/audit-grants"), ("GET", "/api/v1/audit-grants"), ("GET", f"/api/v1/audit-grants/{gid}"),
                         ("GET", f"/api/v1/audit/{gid}"), ("GET", f"/api/v1/audit/{gid}/account")):
        body = {"scope_kind": "developer", "grantee_developer_id": AUDITOR, "purpose": "x", "expires_in_days": 1} if method == "POST" else None
        r = await call(mk, AUDITOR if "audit/" in path else OWNER, method, path, json=body)
        assert r.status_code == 404, (path, r.status_code, r.text)
    assert await reads(mk, gid) == []


# --- a served read, and its row --------------------------------------------------------------------------------------------

async def test_a_served_read_has_its_row_and_never_carries_an_email(mk):
    gid = await grant(mk)
    assert ("audit.grant_received", [AUDITOR]) in mk.notices
    r = await call(mk, AUDITOR, "GET", f"/api/v1/audit/{gid}/account")
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert [a["did"] for a in data["agents"]] == [MINE]
    assert "support_tickets" not in data and "preferences" not in data
    assert _emails(r.json()) == []
    rows = await reads(mk, gid)
    assert [(x.read_name, x.endpoint, x.reader_developer_id, x.rows_returned) for x in rows] == [("account", f"/api/v1/audit/{gid}/account", AUDITOR, 1)]
    d = (await call(mk, OWNER, "GET", f"/api/v1/audit-grants/{gid}")).json()
    assert d["read_count"] == 1 and len(d["reads"]) == 1 and d["state"] == "live"
    assert ("audit.grant_read", [OWNER]) in mk.notices        # the first read of the day tells the audited party


async def test_the_money_read_is_the_owners_agents_only(mk, monkeypatch):
    from agentvault_registry.routers import teg_transactions as tt
    ev = lambda i, frm, to: {"id": i, "event_type": "TokensTransferred", "aggregate_id": frm, "timestamp": "2026-11-21T10:00:00",
                             "data": {"from": frm, "to": to, "amount": "1"}}

    async def es_get(path, params=None):
        # the store's forensic search (V0682 82-S3, F11): it answers here with an event outside the owner's agents too, which the read drops
        assert path == "/api/v1/forensics/search" and params["parties"] == MINE, (path, params)
        return {"events": [ev("e1", MINE, "did:x"), ev("e2", THEIRS, "did:y")], "count": 2,
                "applied_filters": {"event_type": params["event_type"], "parties": params["parties"]}}
    monkeypatch.setattr(tt, "_es_get", es_get)
    gid = await grant(mk)
    r = await call(mk, AUDITOR, "GET", f"/api/v1/audit/{gid}/transactions")
    assert r.status_code == 200, r.text
    assert [t["id"] for t in r.json()["data"]["transactions"]] == ["e1"]


# --- the refusals: nothing served, nothing written -------------------------------------------------------------------------

async def test_an_out_of_scope_read_is_refused_and_writes_no_row(mk):
    gid = await grant(mk)
    r = await call(mk, AUDITOR, "GET", f"/api/v1/audit/{gid}/members")
    assert r.status_code == 403 and r.json()["code"] == "out_of_scope", r.text
    assert await reads(mk, gid) == []


async def test_a_revoked_grant_reads_nothing(mk):
    gid = await grant(mk)
    r = await call(mk, OWNER, "POST", f"/api/v1/audit-grants/{gid}/revoke", json={"reason": "the review ended"})
    assert r.status_code == 200 and r.json()["state"] == "revoked", r.text
    r = await call(mk, AUDITOR, "GET", f"/api/v1/audit/{gid}/account")
    assert r.status_code == 403 and r.json()["code"] == "revoked", r.text
    assert await reads(mk, gid) == []


async def test_an_expired_grant_reads_nothing(mk):
    gid = await grant(mk)
    async with mk() as s:
        g = await s.get(models.AuditGrant, gid)
        g.expires_at = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=1)
        await s.commit()
    r = await call(mk, AUDITOR, "GET", f"/api/v1/audit/{gid}/account")
    assert r.status_code == 403 and r.json()["code"] == "expired", r.text
    assert await reads(mk, gid) == []


async def test_a_read_that_cannot_be_logged_is_not_served(mk, monkeypatch):
    gid = await grant(mk)

    async def fails(*a, **k):
        raise RuntimeError("the log is down")
    monkeypatch.setattr(ag, "_log_read", fails)
    r = await call(mk, AUDITOR, "GET", f"/api/v1/audit/{gid}/account")
    assert r.status_code == 503 and r.json()["code"] == "read_not_logged", r.text
    assert "data" not in r.json() and "agents" not in r.text
    assert await reads(mk, gid) == []


async def test_only_the_grantee_reads_and_nobody_else_learns_the_grant_exists(mk):
    gid = await grant(mk)
    for path in (f"/api/v1/audit/{gid}/account", f"/api/v1/audit/{gid}", f"/api/v1/audit-grants/{gid}"):
        r = await call(mk, STRANGER, "GET", path)
        assert r.status_code == 404, (path, r.text)
    assert await reads(mk, gid) == []


async def test_the_hourly_cap_holds(mk):
    gid = await grant(mk)
    async with mk() as s:
        (await s.get(models.AuditGrant, gid)).rate_per_hour = 1
        await s.commit()
    assert (await call(mk, AUDITOR, "GET", f"/api/v1/audit/{gid}/account")).status_code == 200
    r = await call(mk, AUDITOR, "GET", f"/api/v1/audit/{gid}/account")
    assert r.status_code == 429 and r.headers.get("retry-after"), r.text
    assert len(await reads(mk, gid)) == 1


# --- who issues, and the issuer's authority at every read ------------------------------------------------------------------

async def test_who_may_issue(mk):
    body = {"scope_kind": "organization", "scope_ref": ORG, "grantee_developer_id": AUDITOR, "purpose": "p", "expires_in_days": 3}
    r = await call(mk, MEMBER, "POST", "/api/v1/audit-grants", json=body)
    assert r.status_code == 403 and r.json()["code"] == "not_owner", r.text
    r = await call(mk, OWNER, "POST", "/api/v1/audit-grants", json={**body, "scope_kind": "developer", "scope_ref": str(STRANGER)})
    assert r.status_code == 403 and r.json()["code"] == "not_your_scope", r.text
    r = await call(mk, OWNER, "POST", "/api/v1/audit-grants", json={**body, "scope_kind": "developer", "scope_ref": None, "grantee_developer_id": OWNER})
    assert r.status_code == 422 and r.json()["code"] == "self", r.text
    r = await call(mk, OWNER, "POST", "/api/v1/audit-grants", json={**body, "expires_in_days": ag.MAX_DAYS + 1})
    assert r.status_code == 422, r.text


async def test_an_organization_grant_reads_its_members_without_an_email_and_lapses_with_its_issuers_ownership(mk):
    gid = await grant(mk, scope="organization", ref=ORG)
    r = await call(mk, AUDITOR, "GET", f"/api/v1/audit/{gid}/members")
    assert r.status_code == 200, r.text
    assert sorted(m.get("role") for m in r.json()["data"]) == ["member", "owner"]
    assert _emails(r.json()) == []
    mine = (await call(mk, OWNER, "GET", "/api/v1/audit-grants")).json()
    assert [g["id"] for g in mine["about_me"]] == [gid]
    held = (await call(mk, AUDITOR, "GET", "/api/v1/audit-grants")).json()
    assert [g["id"] for g in held["held"]] == [gid]
    async with mk() as s:
        m = (await s.execute(select(models.OrganizationMember).where(models.OrganizationMember.developer_id == OWNER))).scalar_one()
        m.role = "member"
        await s.commit()
    r = await call(mk, AUDITOR, "GET", f"/api/v1/audit/{gid}/members")
    assert r.status_code == 403 and r.json()["code"] == "issuer_lapsed", r.text
    assert len(await reads(mk, gid)) == 1


async def test_a_reused_route_that_refuses_is_the_reads_refusal_never_its_data(mk, monkeypatch):
    """The release lines answer 404 while CODE_DISTRIBUTIONS_ENABLED is off: the read is refused with that answer and logs no row."""
    monkeypatch.delenv("CODE_DISTRIBUTIONS_ENABLED", raising=False)
    gid = await grant(mk, scope="organization", ref=ORG)
    r = await call(mk, AUDITOR, "GET", f"/api/v1/audit/{gid}/release_lines")
    assert r.status_code == 404 and "data" not in r.json(), r.text
    assert await reads(mk, gid) == []


async def test_the_grantee_may_return_a_grant(mk):
    gid = await grant(mk)
    r = await call(mk, AUDITOR, "POST", f"/api/v1/audit-grants/{gid}/revoke", json={})
    assert r.status_code == 200 and r.json()["revoke_reason"] == "returned by the grantee", r.text
    assert (await call(mk, AUDITOR, "POST", f"/api/v1/audit-grants/{gid}/revoke", json={})).status_code == 409


# --- the read log's retention ----------------------------------------------------------------------------------------------

async def test_the_daily_audit_retention_deletes_old_reads_and_keeps_new_ones(mk, monkeypatch):
    from agentvault_registry.background_tasks import audit_retention_worker as w
    async with mk() as s:   # the worker purges the security audit table first: its two columns the purge reads (the real one has its own metadata)
        await s.execute(text('CREATE TABLE security_audit_logs (id VARCHAR(36) PRIMARY KEY, "timestamp" TIMESTAMP WITHOUT TIME ZONE NOT NULL)'))
        await s.commit()
    gid = await grant(mk)
    now = dt.datetime.now(dt.timezone.utc)
    async with mk() as s:
        for days in (400, 1):
            s.add(models.AuditGrantRead(grant_id=gid, read_name="account", endpoint="/x", params_sha256="0" * 64, rows_returned=1,
                                        reader_developer_id=AUDITOR, read_at=now - dt.timedelta(days=days)))
        await s.commit()

    @contextlib.asynccontextmanager
    async def ctx():
        async with mk() as s:
            yield s
    monkeypatch.setattr(w, "get_db_context", ctx)
    out = await w.purge_once()
    assert out["also_deleted"] == {"audit_grant_reads": 1, "audit_openings": 0, "org_card_exports": 0}, out      # V0671 71-A7: sealed openings under the same rule; V0674 74-X25: the card feed's served-log
    left = await reads(mk, gid)
    assert len(left) == 1 and (now - left[0].read_at).days < 2
