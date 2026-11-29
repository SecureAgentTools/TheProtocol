"""V0674 74-GN (order gwo_448af5ee7026168ed4f424b8): an organization's members are told when an audit grant over the organization opens, closes
early or is withdrawn, on a REAL Postgres through the REAL routes (routers/audit_grants.py).

Who is told: every ACTIVE member whatever the role, except the person who acted and the grantee. Who is not: a member who left (at the
opening or at the end), a person outside the organization, a member of another organization. What the text says: who may read, what, for which
purpose, until when, where to see it, in English and German. The member's own preferences are respected through the real notification rail
(NOTIFY_V2_MODE=on): a member who switched the type off gets nothing, the others get a feed row. No member can veto.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

import httpx  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import audit_grants as ag  # noqa: E402

OWNER, ADMIN, MEMBER, LEFT, LEAVER, AUDITOR, STRANGER, OTHER_ORG_MEMBER = 1, 2, 3, 4, 5, 6, 7, 8
ORG, OTHER = "org-audited", "org-other"
OPENED, ENDED = "audit.org_grant_opened", "audit.org_grant_ended"

FEED_DDL = """CREATE TABLE IF NOT EXISTS notification_feed (
    id BIGSERIAL PRIMARY KEY, developer_id INTEGER NOT NULL REFERENCES developers(id) ON DELETE CASCADE, type_key VARCHAR(80) NOT NULL,
    category VARCHAR(32) NOT NULL DEFAULT '', severity VARCHAR(16) NOT NULL DEFAULT 'info', title TEXT NOT NULL, body TEXT, click VARCHAR(500),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(), read_at TIMESTAMPTZ)"""      # alembic 0139_notification_feed
PREFS_DDL = """CREATE TABLE IF NOT EXISTS developer_notification_prefs (
    developer_id INTEGER NOT NULL REFERENCES developers(id) ON DELETE CASCADE, type_key VARCHAR(80) NOT NULL, channel VARCHAR(16) NOT NULL,
    enabled BOOLEAN NOT NULL, threshold_num DOUBLE PRECISION, updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (developer_id, type_key, channel))"""                              # alembic 0137_dev_notif_prefs


async def _build(monkeypatch, *, capture: bool):
    monkeypatch.setenv("AUDIT_GRANTS_MODE", "on")
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        await conn.execute(text(FEED_DDL))
        await conn.execute(text(PREFS_DDL))
    maker = async_sessionmaker(engine, expire_on_commit=False)
    names = {OWNER: "Olga Owner", ADMIN: "Adam Admin", MEMBER: "Mia Member", LEFT: "Lena Left", LEAVER: "Lou Leaver", AUDITOR: "Anna Auditor",
             STRANGER: "Sam Stranger", OTHER_ORG_MEMBER: "Otto Other"}
    async with maker() as s:
        for i, n in names.items():
            s.add(models.Developer(id=i, name=n, email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True))
        await s.flush()
        s.add(models.Organization(id=ORG, name="Audited GmbH", slug="audited", owner_id=OWNER, is_active=True, settings={}))
        s.add(models.Organization(id=OTHER, name="Other AG", slug="other", owner_id=OTHER_ORG_MEMBER, is_active=True, settings={}))
        await s.flush()
        for i, role, active in ((OWNER, "owner", True), (ADMIN, "admin", True), (MEMBER, "member", True), (LEFT, "member", False),
                                (LEAVER, "member", True)):
            s.add(models.OrganizationMember(id=f"om-{i}", organization_id=ORG, developer_id=i, role=role, is_active=active))
        s.add(models.OrganizationMember(id="om-other", organization_id=OTHER, developer_id=OTHER_ORG_MEMBER, role="owner", is_active=True))
        await s.commit()
    maker.notices = []
    if capture:
        monkeypatch.setattr(ag, "_notice", lambda type_key, ids, **kw: maker.notices.append((type_key, sorted(ids), kw)))
    return engine, maker


@pytest.fixture
async def mk(monkeypatch):
    engine, maker = await _build(monkeypatch, capture=True)
    yield maker
    await engine.dispose()


@pytest.fixture
async def rail(monkeypatch):
    """The REAL notification rail: notify() in v2 mode, its feed and preference tables on the test database."""
    engine, maker = await _build(monkeypatch, capture=False)
    from agentvault_registry.background_tasks import push_notify
    from agentvault_registry.services import notification_prefs
    monkeypatch.setattr(push_notify, "AsyncSessionLocal", maker)
    monkeypatch.setattr(notification_prefs, "AsyncSessionLocal", maker)
    monkeypatch.setattr(push_notify.settings, "NOTIFY_V2_MODE", "on", raising=False)
    monkeypatch.setattr(push_notify.settings, "PUSH_NOTIFY_ENABLED", True, raising=False)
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


async def open_org_grant(maker, by=OWNER, to=AUDITOR, purpose="the annual review", days=7):
    r = await call(maker, by, "POST", "/api/v1/audit-grants",
                   json={"scope_kind": "organization", "scope_ref": ORG, "grantee_developer_id": to, "purpose": purpose, "expires_in_days": days})
    assert r.status_code == 201, r.text
    return r.json()


async def end_grant(maker, by, gid, reason="done"):
    r = await call(maker, by, "POST", f"/api/v1/audit-grants/{gid}/revoke", json={"reason": reason})
    assert r.status_code == 200, r.text
    return r.json()


def of(maker, type_key):
    return [n for n in maker.notices if n[0] == type_key]


# ── opening ─────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_opening_tells_every_active_member_but_the_issuer_and_the_grantee(mk):
    await open_org_grant(mk)
    opened = of(mk, OPENED)
    assert len(opened) == 1, mk.notices
    assert opened[0][1] == [ADMIN, MEMBER, LEAVER], "the admin and the plain members; not the owner who issued it, not the auditor, not LEFT, nobody outside"
    assert of(mk, "audit.grant_received") and of(mk, "audit.grant_received")[0][1] == [AUDITOR], "the grantee keeps its own notice"
    assert not of(mk, "audit.grant_issued"), "the older owners-and-admins notice is replaced for an organization, not sent beside the new one"


async def test_the_opening_text_names_who_what_purpose_until_and_where(mk):
    grant = await open_org_grant(mk, purpose="the annual review of the books")
    _t, _ids, kw = of(mk, OPENED)[0]
    body, title = kw["message"], kw["title"]
    en, de = body.split("\n\n")
    assert "Anna Auditor (@d6)" in en and "Anna Auditor (@d6)" in de, "who may read"
    assert "Audited GmbH" in en and "Audited GmbH" in de, "which organization"
    assert "the members' names and roles" in en and "Namen und Rollen der Mitglieder" in de, "what"
    assert "the annual review of the books" in en and "the annual review of the books" in de, "for which purpose"
    until = grant["expires_at"][:10]
    assert until in en and until in de and "UTC" in en, "until when"
    assert "Settings, Audit access" in en and "Einstellungen, Prüfzugriff" in de, "where to see it"
    assert "opened" in title and "eröffnet" in title
    assert "@example.org" not in body and "d6@" not in body, "no e-mail address"


async def test_a_grant_over_a_developer_tells_no_organization_notice(mk):
    r = await call(mk, OWNER, "POST", "/api/v1/audit-grants",
                   json={"scope_kind": "developer", "grantee_developer_id": AUDITOR, "purpose": "my own books", "expires_in_days": 3})
    assert r.status_code == 201, r.text
    assert not of(mk, OPENED) and not of(mk, ENDED)


async def test_a_grant_whose_only_other_member_is_the_issuer_tells_nobody_and_does_not_fail(mk):
    async with mk() as s:
        await s.execute(text("UPDATE organization_members SET is_active = false WHERE organization_id = :o AND developer_id <> :d"), {"o": ORG, "d": OWNER})
        await s.commit()
    await open_org_grant(mk)
    assert not of(mk, OPENED), "no one to tell: no empty notice"


# ── closing ─────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_a_withdrawn_grant_tells_every_active_member_but_the_one_who_withdrew_it(mk):
    gid = (await open_org_grant(mk))["id"]
    mk.notices.clear()
    await end_grant(mk, ADMIN, gid, reason="a private reason the members must not read")
    ended = of(mk, ENDED)
    assert len(ended) == 1 and ended[0][1] == [OWNER, MEMBER, LEAVER], "the owner, the members; not the admin who acted, not LEFT"
    _t, _i, kw = ended[0]
    assert "withdrawn" in kw["title"] and "widerrufen" in kw["title"] and "by an owner or admin" in kw["message"]
    assert "a private reason" not in kw["message"], "the reason an owner typed is not published to every member"
    assert "Settings, Audit access" in kw["message"] and "Prüfzugriff" in kw["message"]
    assert not of(mk, "audit.grant_issued"), "no older notice beside the new one"


async def test_a_grant_the_grantee_returns_tells_every_active_member_it_closed_early(mk):
    gid = (await open_org_grant(mk))["id"]
    mk.notices.clear()
    await end_grant(mk, AUDITOR, gid)
    ended = of(mk, ENDED)
    assert len(ended) == 1 and ended[0][1] == [OWNER, ADMIN, MEMBER, LEAVER], "every active member: the actor is the auditor, who is not a member"
    _t, _i, kw = ended[0]
    assert "closed early" in kw["title"] and "vorzeitig" in kw["title"] and "by the grantee" in kw["message"]
    assert "Anna Auditor (@d6)" in kw["message"]


async def test_a_member_who_left_gets_nothing_at_the_opening_or_at_the_end(mk):
    gid = (await open_org_grant(mk))["id"]
    assert LEFT not in of(mk, OPENED)[0][1], "LEFT was inactive when it opened"
    async with mk() as s:      # LEAVER leaves between the opening and the end
        await s.execute(text("UPDATE organization_members SET is_active = false WHERE organization_id = :o AND developer_id = :d"), {"o": ORG, "d": LEAVER})
        await s.commit()
    mk.notices.clear()
    await end_grant(mk, OWNER, gid)
    ended = of(mk, ENDED)[0][1]
    assert ended == [ADMIN, MEMBER] and LEAVER not in ended and LEFT not in ended


async def test_a_member_of_another_organization_is_never_told(mk):
    gid = (await open_org_grant(mk))["id"]
    await end_grant(mk, OWNER, gid)
    for _type, ids, _kw in mk.notices:
        assert OTHER_ORG_MEMBER not in ids and STRANGER not in ids


# ── the member's own preferences, through the real rail ─────────────────────────────────────────────────────────

async def _feed(maker, dev_id=None):
    async with maker() as s:
        q = "SELECT developer_id, type_key, title, body, click FROM notification_feed" + (" WHERE developer_id = :d" if dev_id else "") + " ORDER BY id"
        return (await s.execute(text(q), {"d": dev_id} if dev_id else {})).all()


async def _drain():
    from agentvault_registry.background_tasks import push_notify
    for _ in range(50):
        if not push_notify._NOTICE_TASKS:
            break
        await asyncio.gather(*list(push_notify._NOTICE_TASKS), return_exceptions=True)
        await asyncio.sleep(0)


async def test_through_the_real_rail_a_member_who_switched_the_type_off_gets_nothing(rail):
    async with rail() as s:
        await s.execute(text("INSERT INTO developer_notification_prefs (developer_id, type_key, channel, enabled) VALUES (:d, :t, 'inapp', false)"),
                        {"d": MEMBER, "t": OPENED})
        await s.commit()
    gid = (await open_org_grant(rail))["id"]
    await _drain()
    rows = await _feed(rail)
    by_dev = {}
    for r in rows:
        by_dev.setdefault(r.developer_id, []).append(r.type_key)
    assert by_dev.get(ADMIN) == [OPENED] and by_dev.get(LEAVER) == [OPENED], "the others have the notice in their feed"
    assert MEMBER not in by_dev, "this member switched the type off: respected"
    assert by_dev.get(AUDITOR) == ["audit.grant_received"] and OWNER not in by_dev and LEFT not in by_dev and STRANGER not in by_dev
    notice = next(r for r in rows if r.developer_id == ADMIN)
    assert notice.click == "/ui/#/settings?tab=audit", "where to see it"
    assert "Anna Auditor (@d6)" in notice.body and "Prüfzugriff" in notice.body

    await end_grant(rail, OWNER, gid)
    await _drain()
    ended = [r for r in await _feed(rail) if r.type_key == ENDED]
    assert sorted(r.developer_id for r in ended) == [ADMIN, MEMBER, LEAVER], "the opening type was switched off, not the ending one"


async def test_through_the_real_rail_the_default_is_in_the_app_for_every_member(rail):
    await open_org_grant(rail)
    await _drain()
    opened = sorted(r.developer_id for r in await _feed(rail) if r.type_key == OPENED)
    assert opened == [ADMIN, MEMBER, LEAVER], "no preference rows at all: the catalog's default delivers it in the app"
