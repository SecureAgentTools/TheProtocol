"""V0670 70-C6 (order gwo_d70b46ba; his report, work room 2026-11-21 13:01Z): a room has a logo of its own, on a REAL
Postgres through the REAL routes, the host and a copy side by side.

The work room showed a plain icon where an organization's room shows its mark. A room's owner now uploads its logo on the
host (PUT /api/v1/chat/rooms/{id}/logo, a PNG or a JPEG of at most 256 KB, the type read from the bytes), hosted like an
organization's (V0657: a logo address on another host is never shown). The host serves it from its own origin (public, as
an organization's is), the room's head, its entry in the list and its thread read carry it, and a room without one shows
its organization's. Its owner clears it with the act clear_logo. Every delivery states the logo to the room's copies, on
the host's own origin, and a copy keeps it only from there. RED before (main): no route, no act, no logo anywhere.

Two registries in one throwaway database, a schema each (host `a.example`, home `b.example`); the transport between them is
a delivery's payload handed to the home's own receive_delivery.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import hashlib
import os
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
from agentvault_registry.services import chat_federation as fed  # noqa: E402
from agentvault_registry.services import chat_rooms as rooms  # noqa: E402
from agentvault_registry.services import chat_service as cs  # noqa: E402

HOST, HOME = "https://a.example", "https://b.example"
ADA = f"dev:5@{HOME}"
ORG = "org-sessions"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\x0dIHDR" + bytes(range(64))
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + bytes(range(64))
ORG_PNG = b"\x89PNG\r\n\x1a\n" + b"org-logo" + bytes(64)
SVG = b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>"


@pytest.fixture
async def two(monkeypatch):
    base = create_async_engine(URL)
    async with base.begin() as conn:
        for schema in ("host", "home"):
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
            await conn.execute(text(f"CREATE SCHEMA {schema}"))
    await base.dispose()
    engines, makers = {}, {}
    for schema in ("host", "home"):
        eng = create_async_engine(URL, connect_args={"server_settings": {"search_path": schema}})
        async with eng.begin() as conn:
            await conn.run_sync(models.Base.metadata.create_all)
            # columns only migrations create (the models have none) that the routes read
            await conn.execute(text("ALTER TABLE organizations ADD COLUMN chat_enabled boolean NOT NULL DEFAULT true"))
            await conn.execute(text("ALTER TABLE organizations ADD COLUMN chat_open_policy varchar(32) DEFAULT 'owner_admin'"))
        engines[schema], makers[schema] = eng, async_sessionmaker(eng, expire_on_commit=False)
    host_mk, home_mk = makers["host"], makers["home"]
    who = {"base": HOST}
    monkeypatch.setattr(fed, "self_base_url", lambda: who["base"])
    monkeypatch.setattr(fed, "federation_enabled", lambda: True)

    async def _caller_is(db, peer, url):
        return bool(peer) and bool(url) and peer.rstrip("/") == url.rstrip("/")

    async def _nothing(*a, **k):
        return None

    async def _no(*a, **k):
        return False
    monkeypatch.setattr(fed, "caller_is", _caller_is)
    monkeypatch.setattr(fed, "assert_peer_allowed", _nothing)
    monkeypatch.setattr(fed, "_we_relayed", _no)
    monkeypatch.setattr(fed, "wake_after_commit", lambda db: None)
    monkeypatch.setattr(cs, "deliver", lambda *a, **k: None)
    monkeypatch.setattr(cs, "spawn", lambda coro, what=None: coro.close())
    from agentvault_registry.security_oauth import audit_logger as _al
    monkeypatch.setattr(_al.SecurityAuditor, "log_event", _nothing)

    async with host_mk() as db:
        for i, name in ((1, "lead"), (2, "member"), (3, "moderator")):
            db.add(models.Developer(id=i, name=name, email=f"{name}@example.org", hashed_password="x", handle=name, is_verified=True))
        await db.flush()
        db.add(models.Organization(id=ORG, name="TheProtocol Sessions", slug="sessions", owner_id=1, is_active=True, settings={}))
        await db.flush()
        db.add(models.OrganizationMember(id="om-1", organization_id=ORG, developer_id=1, role="owner", is_active=True))
        db.add(models.OrganizationLogo(organization_id=ORG, content_type="image/png", data=ORG_PNG,
                                       sha256=hashlib.sha256(ORG_PNG).hexdigest(), size=len(ORG_PNG)))
        await db.commit()
        room = await rooms.create_room(db, cs.Actor("developer", developer_id=1, display_name="lead"), "Work room", None, "anyone")
        for dev, role in ((2, "member"), (3, "moderator")):
            db.add(models.ConversationParticipant(conversation_id=room.id, ptype="developer", developer_id=dev, role=role, state="active"))
        db.add(models.ConversationParticipant(conversation_id=room.id, ptype="remote", remote_key=ADA, role="member",
                                              state="active", display_name="ada"))
        await db.commit()
        room_id = room.id
    async with home_mk() as db:
        db.add(models.Developer(id=5, name="ada", email="ada@example.org", hashed_password="x", handle="ada", is_verified=True))
        await db.commit()
    yield SimpleNamespace(host=host_mk, home=home_mk, room=room_id, who=who)
    for eng in engines.values():
        await eng.dispose()
    base = create_async_engine(URL)   # the schemas this fixture built go when it ends: a later test on this database must not meet their tables
    async with base.begin() as conn:
        for schema in ("host", "home",):
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
    await base.dispose()


def _app(mk, dev):
    from fastapi import FastAPI
    from agentvault_registry import database
    from agentvault_registry.errors import register_error_handlers
    from agentvault_registry.routers import chat
    from agentvault_registry.security import get_current_actor_for_read, get_current_actor_for_read_or_key
    actor = {"kind": "developer", "developer": SimpleNamespace(id=dev, name=f"d{dev}", handle=f"d{dev}", email=f"d{dev}@example.org")}
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(chat.router)

    async def get_db():
        async with mk() as s:
            yield s
    app.dependency_overrides[database.get_db] = get_db
    app.dependency_overrides[get_current_actor_for_read] = lambda: actor
    app.dependency_overrides[get_current_actor_for_read_or_key] = lambda: actor
    return app


async def _call(mk, dev, method, path, **kw):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=_app(mk, dev)), base_url="http://reg.test") as c:
        return await c.request(method, "/api/v1/chat" + path, **kw)


async def _upload(w, dev, data, name="logo.png", ctype="image/png"):
    return await _call(w.host, dev, "PUT", f"/rooms/{w.room}/logo", files={"file": (name, data, ctype)})


async def _list_logo(mk, dev, conv_id):
    r = await _call(mk, dev, "GET", "/conversations")
    assert r.status_code == 200, r.text
    rows = [c for c in r.json()["conversations"] if c["id"] == conv_id]
    return rows[0].get("logo") if rows else "absent"


# --- the host: upload, serve, show ---------------------------------------------------------------------------------------

async def test_the_owner_uploads_a_png_the_host_serves_it_and_the_head_list_and_thread_carry_it(two):
    r = await _upload(two, 1, PNG)
    assert r.status_code == 200, r.text
    path = r.json()["logo"]
    assert path == f"/api/v1/chat/rooms/{two.room}/logo?v={hashlib.sha256(PNG).hexdigest()[:12]}"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=_app(two.host, 9)), base_url="http://reg.test") as c:
        got = await c.get(path)                                     # an image tag sends no credentials: any reader
    assert got.status_code == 200 and got.content == PNG and got.headers["content-type"] == "image/png"
    assert got.headers.get("x-content-type-options") == "nosniff"
    info = (await _call(two.host, 2, "GET", f"/rooms/{two.room}")).json()
    assert info["logo"] == path and info["own_logo"] is True
    assert await _list_logo(two.host, 2, two.room) == path
    thread = (await _call(two.host, 2, "GET", f"/conversations/{two.room}/messages")).json()
    assert thread["room"]["logo"] == path
    lines = [m for m in thread["messages"] if m["kind"] == "system"]
    assert lines and lines[-1]["card"]["action"] == "set_logo"           # one room line says so


async def test_only_the_owner_and_only_a_png_or_jpeg_of_at_most_256_kb(two):
    assert (await _upload(two, 2, PNG)).status_code == 403                # a member
    r = await _upload(two, 3, PNG)                                         # a moderator is no owner
    assert r.status_code == 403 and rooms.LOGO_OWNER_ONLY in r.text, r.text
    r = await _upload(two, 1, SVG, "logo.svg", "image/svg+xml")
    assert r.status_code == 415 and "PNG or a JPEG" in r.text, r.text
    r = await _upload(two, 1, PNG + bytes(rooms.LOGO_MAX_BYTES))
    assert r.status_code == 413, r.text
    async with two.host() as db:
        assert (await db.execute(select(models.ChatRoomLogo))).scalars().all() == []
    assert (await _upload(two, 1, JPEG, "logo.jpg", "image/jpeg")).status_code == 200      # a JPEG is a logo too


async def test_without_its_own_the_room_shows_its_organizations_and_clear_brings_that_back(two):
    assert (await _call(two.host, 1, "GET", f"/rooms/{two.room}")).json()["logo"] is None       # no organization yet: none
    r = await _call(two.host, 1, "POST", f"/rooms/{two.room}/act", json={"action": "set_org", "value": ORG})
    assert r.status_code == 200, r.text
    org_path = f"/api/v1/organizations/{ORG}/logo?v={hashlib.sha256(ORG_PNG).hexdigest()[:12]}"
    assert (await _call(two.host, 2, "GET", f"/rooms/{two.room}")).json()["logo"] == org_path
    assert await _list_logo(two.host, 2, two.room) == org_path
    path = (await _upload(two, 1, PNG)).json()["logo"]
    assert (await _call(two.host, 2, "GET", f"/rooms/{two.room}")).json()["logo"] == path        # its own wins
    r = await _call(two.host, 3, "POST", f"/rooms/{two.room}/act", json={"action": "clear_logo"})
    assert r.status_code == 403 and rooms.LOGO_OWNER_ONLY in r.text, r.text
    assert (await _call(two.host, 1, "POST", f"/rooms/{two.room}/act", json={"action": "clear_logo"})).status_code == 200
    info = (await _call(two.host, 2, "GET", f"/rooms/{two.room}")).json()
    assert info["logo"] == org_path and info["own_logo"] is False
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=_app(two.host, 9)), base_url="http://reg.test") as c:
        assert (await c.get(path)).status_code == 404
    r = await _call(two.host, 1, "POST", f"/rooms/{two.room}/act", json={"action": "clear_logo"})
    assert r.status_code == 409 and "no logo of its own" in r.text, r.text


async def test_the_act_route_names_the_upload_for_set_logo(two):
    r = await _call(two.host, 1, "POST", f"/rooms/{two.room}/act", json={"action": "set_logo", "value": "https://x.example/a.png"})
    assert r.status_code == 422 and f"PUT /api/v1/chat/rooms/{two.room}/logo" in r.text, r.text


# --- the copy -------------------------------------------------------------------------------------------------------------

async def _deliver_to_home(w):
    """The host's newest delivery to the member's home, handed to the home's own receive_delivery; answers the copy's id."""
    async with w.host() as db:
        row = (await db.execute(select(models.ChatFederationOutbox).where(
            models.ChatFederationOutbox.conversation_id == w.room).order_by(models.ChatFederationOutbox.seq.desc()))).scalars().first()
        payload = row.payload
    w.who["base"] = HOME
    try:
        async with w.home() as db:
            out = await fed.receive_delivery(db, payload, HOST)
    finally:
        w.who["base"] = HOST
    return out["conversation_id"], payload


async def test_a_copy_shows_the_hosts_logo_from_the_hosts_origin(two):
    path = (await _upload(two, 1, PNG)).json()["logo"]
    copy_id, payload = await _deliver_to_home(two)
    assert payload["conversation"]["logo"] == f"{HOST}{path}"
    async with two.home() as db:
        conv = (await db.execute(select(models.Conversation).where(models.Conversation.id == copy_id))).scalars().one()
        assert conv.logo_url == f"{HOST}{path}" and conv.host_registry == HOST
    two.who["base"] = HOME
    try:
        info = (await _call(two.home, 5, "GET", f"/rooms/{copy_id}")).json()
        assert info["logo"] == f"{HOST}{path}" and info["own_logo"] is False
        assert await _list_logo(two.home, 5, copy_id) == f"{HOST}{path}"
        r = await _call(two.home, 5, "PUT", f"/rooms/{copy_id}/logo", files={"file": ("logo.png", PNG, "image/png")})
        assert r.status_code in (403, 404, 409), r.text                    # a copy's logo is set on its host
        r = await _call(two.home, 5, "POST", f"/rooms/{copy_id}/act", json={"action": "clear_logo"})
        assert r.status_code in (403, 404, 409), r.text
    finally:
        two.who["base"] = HOST


async def test_a_copy_keeps_no_logo_from_another_origin_and_follows_a_clear(two):
    await _upload(two, 1, PNG)
    copy_id, payload = await _deliver_to_home(two)
    forged = {**payload, "conversation": {**payload["conversation"], "logo": "https://tracker.example/pixel.png"},
              "message": {**payload["message"], "seq": payload["message"]["seq"] + 1, "id": "m-forged",
                          "client_ref": "ref-c6-forged-0001"}}
    two.who["base"] = HOME
    try:
        async with two.home() as db:
            await fed.receive_delivery(db, forged, HOST)
        async with two.home() as db:
            assert (await db.get(models.Conversation, copy_id)).logo_url is None
    finally:
        two.who["base"] = HOST
    assert (await _call(two.host, 1, "POST", f"/rooms/{two.room}/act", json={"action": "clear_logo"})).status_code == 200
    _cid, payload = await _deliver_to_home(two)
    assert payload["conversation"]["logo"] is None
    async with two.home() as db:
        assert (await db.get(models.Conversation, copy_id)).logo_url is None
