"""V0685 85-FD, on a REAL PostgreSQL through the REAL routes: the invitation finalize completes only an invitation this
registry sent.

Pinned:
  - an invitation another frame sent here (made by the public create), finalized with the nonce its creator chose, is
    answered 409 and nothing changes: no licence installed, no key parked, no bundle imported, no entry federated, no
    relationship, no peer row, the invitation still pending;
  - the same with an approver trust domain this registry already holds a peer row for: the row stays as it was;
  - an invitation this registry sent (made by the real outbound route) still completes beside a refused one, also when
    SPIRE_TRUST_DOMAIN is not written in lowercase (the row holds the normalized name).

RED on ee92b7b67: the finalize completes any row whose nonce matches. Skipped unless ORGS_TEST_DB names a throwaway
database it may WIPE. The SPIRE calls, the licence install, the key park and the events are stubbed and recorded: they
are not the rows.
"""
from __future__ import annotations

import os
import secrets
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402

_RealClient = httpx.AsyncClient                           # the test's own client; one test replaces the route's

OWN_TD = "sandbox-r.regulator.test"                       # this registry
OWN_ENV = {"SPIRE_TRUST_DOMAIN": OWN_TD, "FRAME_LOCAL_BUNDLE_ENDPOINT_URL": "https://sandbox-r.example:8444/",
           "FRAME_LOCAL_FEDERATION_ENDPOINT_URL": "https://sandbox-r.example:8443", "REGISTRY_NAME": "Sandbox Regulator"}
VISITOR = {"td": "visitor.example.net", "url": "https://visitor.example.net:8443", "name": "Visitor Frame"}
ALPHA = {"td": "sandbox-a.test", "url": "https://alpha.example:8443", "name": "Sandbox Alpha"}
BETA = {"td": "sandbox-b.test", "url": "https://beta.example:8443", "name": "Sandbox Beta"}
PEM = "-----BEGIN CERTIFICATE-----\nstub\n-----END CERTIFICATE-----\n"
REMOTE_ID = "c0ffee00-1111-4222-8333-444455556666"


class _Mgr:
    """The frame trust manager's calls the routes make, recorded."""
    def __init__(self):
        self.imported = []

    async def probe_bundle_endpoint(self, url, **kw):
        return True, None

    async def fetch_remote_bundle(self, url, td, **kw):
        return PEM, "application/x-pem-file", None

    async def add_peer_bundle(self, td, body, format_hint=None):
        self.imported.append(td)
        return SimpleNamespace(ok=True, message="ok")

    async def read_own_bundle(self, fmt):
        return '{"keys": []}', ""


@pytest.fixture
async def frame(monkeypatch):
    for k, v in OWN_ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "off")
    monkeypatch.delenv("FRAME_INVITATIONS_PUBLIC_DISABLED", raising=False)
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as db:
        db.add(models.Developer(id=1, name="admin", email="admin@example.org", hashed_password="x", handle="admin", is_verified=True))
        await db.commit()

    from fastapi import FastAPI
    from agentvault_registry import database, security
    from agentvault_registry.database import get_db
    from agentvault_registry.errors import register_error_handlers
    from agentvault_registry.middleware.rate_limiter import shared_limiter
    from agentvault_registry.routers import frame_invitations as route

    mgr = _Mgr()
    calls = SimpleNamespace(entries=[], relationships=[], trust_views=[], parked=[], installed=[])
    monkeypatch.setattr(route, "get_frame_trust_manager", lambda: mgr)

    async def _entries(mgr_, td, **kw):
        calls.entries.append(td)
        return {"ok": True}
    monkeypatch.setattr(route, "_federate_entries_after_bundle", _entries)

    async def _relationship(mgr_, td, url, **kw):
        calls.relationships.append((td, url))
        return {"ok": True}
    monkeypatch.setattr(route, "_federation_relationship_after_bundle", _relationship)

    async def _trust_view(site, td, **kw):
        calls.trust_views.append(td)
        return {"ok": True}
    monkeypatch.setattr(route, "_refresh_trust_view", _trust_view)

    async def _park(inv_id, key):
        calls.parked.append(inv_id)
        return True
    monkeypatch.setattr(route, "_park_licence_key", _park)

    async def _install(db, certificate, chain):
        calls.installed.append(certificate)
        raise ValueError("not installed in this test")
    monkeypatch.setattr(route._fedlic, "install_network_licence", _install)

    async def _nothing(*a, **kw):
        return None
    monkeypatch.setattr(route, "_emit_event", _nothing)
    monkeypatch.setattr(route, "_clear_card_pull_parking", _nothing)
    monkeypatch.setattr(route, "_schedule_compliance_baseline", lambda *a, **kw: None)
    monkeypatch.setattr(route, "_send_themed_email_fnf", lambda *a, **kw: None)
    monkeypatch.setattr(route, "_admin_notification_email", lambda: None)
    # the outbound route reads and writes this registry's licence key in a session of its own: the test database's
    monkeypatch.setattr(database, "AsyncSessionLocal", mk)
    monkeypatch.setattr(shared_limiter, "enabled", False)

    app = FastAPI()
    register_error_handlers(app)
    app.state.limiter = shared_limiter
    app.include_router(route.router)

    async def _db():
        async with mk() as s:
            yield s
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[security.get_current_developer] = lambda: SimpleNamespace(id=1, email="admin@example.org")
    app.dependency_overrides[security.get_current_developer_optional] = lambda: None     # the public create reads no developer
    for r in route.router.routes:
        for d in getattr(r, "dependencies", None) or []:
            app.dependency_overrides[d.dependency] = lambda: None
    yield SimpleNamespace(mk=mk, app=app, mgr=mgr, calls=calls, route=route)
    await engine.dispose()


async def call(f, method, path, json=None):
    async with _RealClient(transport=httpx.ASGITransport(app=f.app), base_url="https://r.example") as c:
        return await c.request(method, path, json=json)


async def create(f, frm, nonce):
    """The public create, as another frame calls it: the row it writes names that frame as the initiator."""
    return await call(f, "POST", "/api/v1/federation/frame-invitations", json={
        "trust_domain": frm["td"], "bundle_endpoint_url": frm["url"] + "/", "federation_endpoint_url": frm["url"],
        "name": frm["name"], "contact_email": "ops@example.net", "initiator_nonce": nonce})


async def finalize(f, inv_id, nonce, approver, *, lane=None, **extra):
    """The finalize, with the approver's facts: its trust domain and name, the addresses and bundle of `lane` (default its own)."""
    lane = lane or approver
    return await call(f, "POST", f"/api/v1/federation/frame-invitations/{inv_id}/finalize", json={
        "approver_trust_domain": approver["td"], "approver_bundle_endpoint_url": lane["url"] + "/.well-known/spiffe/bundle",
        "approver_federation_endpoint_url": lane["url"], "approver_name": approver["name"], "approver_bundle_pem": PEM,
        "nonce_echo": nonce, **extra})


async def peer_rows(f):
    async with f.mk() as db:
        return (await db.execute(select(models.PeerRegistry).order_by(models.PeerRegistry.id))).scalars().all()


async def invitation_row(f, inv_id):
    async with f.mk() as db:
        return await db.get(models.FrameInvitation, inv_id)


def nothing_done(f):
    c = f.calls
    return (f.mgr.imported, c.entries, c.relationships, c.trust_views, c.parked, c.installed) == ([], [], [], [], [], [])


@pytest.mark.asyncio
async def test_an_invitation_another_frame_sent_here_is_not_finalized_and_nothing_changes(frame):
    nonce = secrets.token_hex(16)
    r = await create(frame, VISITOR, nonce)
    assert r.status_code == 201, r.text
    inv_id = r.json()["id"]
    r = await finalize(frame, inv_id, nonce, {"td": "newframe.example.net", "name": "New Frame"}, lane=VISITOR,
                       federation_license_key="tp_fed_" + "d" * 64, licence_certificate="header.payload.signature")
    assert r.status_code == 409, r.text
    assert "sent to this registry, not by it" in r.json()["detail"]
    assert nothing_done(frame), frame.calls
    assert await peer_rows(frame) == []
    row = await invitation_row(frame, inv_id)
    assert (row.status, row.completed_at, row.peer_registry_id, row.spire_bundle_imported_at, row.review_notes) == (
        "pending", None, None, None, None)


@pytest.mark.asyncio
async def test_an_invitation_another_frame_sent_here_leaves_a_peer_row_of_the_named_trust_domain_as_it_was(frame):
    async with frame.mk() as db:
        held = models.PeerRegistry(owner_developer_id=1, name=BETA["name"], description="a federated frame", base_url=BETA["url"],
                                   admin_contact_email="ops@example.org", status="ACTIVE", discovery_auth_info={},
                                   peer_type="frame", trust_domain=BETA["td"], hop_distance=1,
                                   spiffe_bundle_endpoint_url=BETA["url"] + "/.well-known/spiffe/bundle")
        db.add(held)
        await db.commit()
        rid = held.id
    before = [(p.id, p.name, p.base_url, p.spiffe_bundle_endpoint_url, p.status, p.peer_type, p.trust_domain, p.hop_distance,
               p.last_seen_in_topology_at) for p in await peer_rows(frame)]
    nonce = secrets.token_hex(16)
    r = await create(frame, VISITOR, nonce)
    assert r.status_code == 201, r.text
    inv_id = r.json()["id"]
    r = await finalize(frame, inv_id, nonce, BETA, lane=VISITOR)
    assert r.status_code == 409, r.text
    assert nothing_done(frame), frame.calls
    after = [(p.id, p.name, p.base_url, p.spiffe_bundle_endpoint_url, p.status, p.peer_type, p.trust_domain, p.hop_distance,
              p.last_seen_in_topology_at) for p in await peer_rows(frame)]
    assert after == before and after[0][0] == rid
    assert (await invitation_row(frame, inv_id)).status == "pending"


class _Peer:
    """The invited frame's public create, as the outbound route posts to it: answers with the id the route records."""
    posted = []

    def __init__(self, *a, **kw):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, json=None, **kw):
        _Peer.posted.append((url, json))
        return httpx.Response(201, json={"id": REMOTE_ID, "status": "pending", "created_at": "2026-12-13T12:00:00Z"})


@pytest.mark.asyncio
async def test_an_invitation_this_registry_sent_still_completes_beside_a_refused_one(frame, monkeypatch):
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", "Sandbox-R.Regulator.Test")     # the env's spelling; the row holds the normalized name
    nonce_v = secrets.token_hex(16)
    r = await create(frame, VISITOR, nonce_v)
    assert r.status_code == 201, r.text
    inv_v = r.json()["id"]
    r = await finalize(frame, inv_v, nonce_v, ALPHA)
    assert r.status_code == 409, r.text
    assert nothing_done(frame)

    _Peer.posted = []
    monkeypatch.setattr(frame.route.peer_reader, "client", lambda site, *, cls, mode, **kw: _Peer(**kw))
    r = await call(frame, "POST", "/api/v1/admin/federation/frame-invitations/outbound",
                   json={"target_registry_url": ALPHA["url"], "contact_email": "ops@example.org"})
    assert r.status_code == 201, r.text
    assert r.json()["id"] == REMOTE_ID and r.json()["initiator_trust_domain"] == OWN_TD
    ((url, sent),) = _Peer.posted
    assert url == ALPHA["url"] + "/api/v1/federation/frame-invitations" and sent["trust_domain"] == OWN_TD
    r = await finalize(frame, REMOTE_ID, sent["initiator_nonce"], ALPHA)
    assert r.status_code == 200, r.text
    (row,) = await peer_rows(frame)
    assert (row.trust_domain, row.peer_type, row.status, row.hop_distance, row.base_url) == (ALPHA["td"], "frame", "ACTIVE", 1, ALPHA["url"])
    assert r.json()["peer_registry_id"] == row.id
    assert frame.mgr.imported == [ALPHA["td"]] and frame.calls.relationships == [(ALPHA["td"], ALPHA["url"] + "/.well-known/spiffe/bundle")]
    assert (await invitation_row(frame, REMOTE_ID)).status == "completed"
    assert (await invitation_row(frame, inv_v)).status == "pending"
