"""V0688 87-FU2, on a REAL PostgreSQL through the REAL routes: an invitation is dialled by the lane that admitted its bundle host.

The public create writes the lane on the row (admin, same_host or outside); the approve reads the bundle by that lane and never asks the
name's address again at the moment of the click; both finalize legs dial by it. The real frame trust manager's bundle read and the real
finalize post run over a fake connection layer (`wire`: what reached it, with the name kept in the Host header where the guard pinned an
address); the SPIRE calls, the licence issue, the store registrations and the events are stubbed.

  - a same-host-lane invitation completes the approve end to end: the bundle and the finalize, at a private address the guard checked;
  - an invitation a federation administrator sent, with an internal address, completes (dialled as named);
  - an outside invitation whose name turned private between the intake and the approve reaches nothing, neither the bundle nor the
    finalize: the approve is 502 and names the remedy, the invitation stays pending;
  - a row with no lane recorded approves as outside, with the same sentence;
  - a loopback address is refused on every lane but the admin one.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import os
import secrets
import socket
import types
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from sqlalchemy import select, text, update  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from tests import _peer_reader_fakes as fakes  # noqa: E402

OWN_TD = "sandbox-r.regulator.test"
OWN_ENV = {"SPIRE_TRUST_DOMAIN": OWN_TD, "FRAME_LOCAL_BUNDLE_ENDPOINT_URL": "https://sandbox-r.example:8444/",
           "FRAME_LOCAL_FEDERATION_ENDPOINT_URL": "https://sandbox-r.example:8443", "REGISTRY_NAME": "Sandbox Regulator"}
PEER_TD = "sbx-a.example.example.org"
BUNDLE = f"https://{PEER_TD}:8444/"
PRIVATE, PUBLIC, LOOPBACK = "172.18.0.1", "1.1.1.1", "127.0.0.1"
PRIVATE_CALLER = {"X-Forwarded-For": "172.18.0.5"}
BUNDLE_BODY = '{"keys": [{"kty": "EC", "use": "x509-svid"}]}'
REMEDY = "send it again as this registry's admin"


@pytest.fixture
async def frame(monkeypatch):
    for k, v in OWN_ENV.items():
        monkeypatch.setenv(k, v)
    for k in ("FRAME_POSTURE", "FRAME_INVITATIONS_SAME_HOST_PEERS", "FRAME_INVITATIONS_PUBLIC_DISABLED", "FRAME_INVITATIONS_PEER_CA_FILE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "off")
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
    from agentvault_registry import security
    from agentvault_registry.database import get_db
    from agentvault_registry.errors import register_error_handlers
    from agentvault_registry.middleware.rate_limiter import shared_limiter
    from agentvault_registry.routers import frame_invitations as route
    from agentvault_registry.services import frame_trust_manager as ftm

    # DNS: what the peer's name answers right now (a test changes it between the intake and the approve)
    names = {PEER_TD: [PUBLIC]}

    def getaddrinfo(host, port, *a, **k):
        if host not in names:
            raise socket.gaierror(socket.EAI_NONAME, "no such host")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (x, port)) for x in names[host]]
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)

    # the connection layer, for the bundle read and for the finalize callback
    wire = []

    def answer(request):
        wire.append((request.method, str(request.url), request.headers.get("host")))
        if request.method == "POST":
            return httpx.Response(200, json={"status": "completed"})
        return httpx.Response(200, text=BUNDLE_BODY)
    monkeypatch.setattr(ftm, "_bundle_client", lambda timeout: httpx.AsyncClient(
        transport=httpx.MockTransport(answer), timeout=timeout, follow_redirects=False))
    monkeypatch.setattr(route.peer_reader, "client", fakes.stand_in(answer))
    monkeypatch.setattr(route, "_finalize_targets", lambda inv, *a, **k: [
        ("public", f"{inv.initiator_federation_endpoint_url.rstrip('/')}/api/v1/federation/frame-invitations/{inv.id}/finalize", {})])

    # the real manager's reads; the SPIRE writes are stubbed
    mgr = ftm.FrameTrustManager.__new__(ftm.FrameTrustManager)
    imported = []

    async def add_peer_bundle(td, body, format_hint=None):
        imported.append(td)
        return SimpleNamespace(ok=True, message="ok")
    mgr.add_peer_bundle = add_peer_bundle
    monkeypatch.setattr(route, "get_frame_trust_manager", lambda: mgr)

    async def _read_local():
        return '{"keys": []}', ""
    monkeypatch.setattr(route, "_read_local_bundle", _read_local)

    async def _done(*a, **kw):
        return {"ok": True}
    monkeypatch.setattr(route, "_federate_entries_after_bundle", _done)
    monkeypatch.setattr(route, "_federation_relationship_after_bundle", _done)
    monkeypatch.setattr(route, "_refresh_trust_view", _done)

    async def _licence(*a, **kw):
        return None, None, None
    monkeypatch.setattr(route, "_issue_frame_license", _licence)

    async def _no_fee_problems(*a, **kw):
        return [], None
    monkeypatch.setattr(route._fee_check, "joining_frame_fee_check", _no_fee_problems)

    async def _nothing(*a, **kw):
        return None
    monkeypatch.setattr(route, "_emit_event", _nothing)
    monkeypatch.setattr(route, "_clear_card_pull_parking", _nothing)
    monkeypatch.setattr(route, "_schedule_compliance_baseline", lambda *a, **kw: None)
    monkeypatch.setattr(route, "_send_themed_email_fnf", lambda *a, **kw: None)
    monkeypatch.setattr(route, "_admin_notification_email", lambda: None)

    async def _registered(*a, **kw):
        return SimpleNamespace(ok=True, detail=None)
    monkeypatch.setattr(route.frame_data_plane_sync, "register_cross_frame_peer", _registered)
    monkeypatch.setattr(route.frame_data_plane_sync, "register_federation_operator", _registered)
    monkeypatch.setattr(shared_limiter, "enabled", False)

    state = SimpleNamespace(caller=None)
    app = FastAPI()
    register_error_handlers(app)
    app.state.limiter = shared_limiter
    app.include_router(route.router)

    async def _db():
        async with mk() as s:
            yield s
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[security.get_current_developer] = lambda: SimpleNamespace(id=1, email="admin@example.org")
    app.dependency_overrides[security.get_current_developer_optional] = lambda: state.caller
    for r in route.router.routes:
        for d in getattr(r, "dependencies", None) or []:
            app.dependency_overrides[d.dependency] = lambda: None
    yield SimpleNamespace(mk=mk, app=app, names=names, wire=wire, imported=imported, state=state, monkeypatch=monkeypatch)
    await engine.dispose()


async def call(f, method, path, json=None, headers=None):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=f.app), base_url="https://r.example") as c:
        return await c.request(method, path, json=json, headers=headers)


def _admin(f):
    from agentvault_registry import security
    f.monkeypatch.setattr(security, "api_key_grants_admin", lambda: True)
    f.monkeypatch.setattr(security, "admin_second_factor_ok", lambda dev: True)
    f.state.caller = types.SimpleNamespace(id=1, is_admin=True, admin_federation=True, must_change_password=False)


async def create(f, *, headers=None, bundle=BUNDLE):
    r = await call(f, "POST", "/api/v1/federation/frame-invitations", headers=headers, json={
        "trust_domain": PEER_TD, "bundle_endpoint_url": bundle, "federation_endpoint_url": f"https://{PEER_TD}:8443/",
        "name": "sandbox a", "contact_email": "ops@example.org", "initiator_nonce": secrets.token_hex(16)})
    return r


async def approve(f, inv_id):
    return await call(f, "POST", f"/api/v1/admin/federation/frame-invitations/{inv_id}/approve", json={})


async def row(f, inv_id):
    async with f.mk() as db:
        return (await db.execute(select(models.FrameInvitation).where(models.FrameInvitation.id == inv_id))).scalar_one()


async def seeded(f, lane, host=PEER_TD):
    """An invitation row written with a lane directly (what a row written before V0688, or one no intake route can make, holds)."""
    inv_id = "inv-" + secrets.token_hex(6)
    async with f.mk() as db:
        db.add(models.FrameInvitation(
            id=inv_id, initiator_trust_domain=PEER_TD, initiator_bundle_endpoint_url=f"https://{host}:8444/",
            initiator_federation_endpoint_url=f"https://{host}:8443", initiator_name="sandbox a", initiator_contact_email="ops@example.org",
            initiator_nonce=secrets.token_hex(16), status="pending", bundle_lane=lane))
        await db.commit()
    return inv_id


def honored(f):
    f.monkeypatch.setenv("FRAME_POSTURE", "sandbox")
    f.monkeypatch.setenv("FRAME_INVITATIONS_SAME_HOST_PEERS", "true")


# --- the approve, end to end ----------------------------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_same_host_lane_invitation_completes_the_approve_with_the_bundle_and_the_finalize(frame):
    honored(frame)
    frame.names[PEER_TD] = [PRIVATE]
    r = await create(frame, headers=PRIVATE_CALLER)
    assert r.status_code == 201, r.text
    inv_id = r.json()["id"]
    assert (await row(frame, inv_id)).bundle_lane == "same_host"
    frame.wire.clear()
    a = await approve(frame, inv_id)
    assert a.status_code == 200 and a.json()["completed"] is True, a.text
    assert [m for m, _u, _h in frame.wire] == ["GET", "POST"]
    assert frame.wire[0][1].startswith(f"https://{PRIVATE}:8444/")                  # the bundle: the address the guard checked
    assert frame.wire[1][1] == f"https://{PRIVATE}:8443/api/v1/federation/frame-invitations/{inv_id}/finalize"
    assert frame.wire[1][2].startswith(PEER_TD)                                      # the name kept in the Host header
    assert frame.imported == [PEER_TD] and (await row(frame, inv_id)).completed_at is not None


@pytest.mark.asyncio
async def test_an_invitation_a_federation_administrator_sent_with_an_internal_address_completes_as_named(frame):
    _admin(frame)
    frame.names[PEER_TD] = [PRIVATE]
    r = await create(frame)
    assert r.status_code == 201, r.text
    inv_id = r.json()["id"]
    assert (await row(frame, inv_id)).bundle_lane == "admin"
    frame.wire.clear()
    a = await approve(frame, inv_id)
    assert a.status_code == 200 and a.json()["completed"] is True, a.text
    assert [m for m, _u, _h in frame.wire] == ["GET", "POST"]
    assert frame.wire[0][1].startswith(f"https://{PEER_TD}:8444/") and frame.wire[1][1].startswith(f"https://{PEER_TD}:8443/")


@pytest.mark.asyncio
async def test_an_outside_invitation_whose_name_turned_private_after_the_intake_reaches_neither_the_bundle_nor_the_finalize(frame):
    r = await create(frame)                                   # anonymous, from outside, a public name
    assert r.status_code == 201, r.text
    inv_id = r.json()["id"]
    assert (await row(frame, inv_id)).bundle_lane == "outside"
    frame.names[PEER_TD] = [PRIVATE]                          # private at the click
    frame.wire.clear()
    a = await approve(frame, inv_id)
    assert a.status_code == 502 and "internal address" in a.text and REMEDY in a.text, a.text
    assert frame.wire == [] and frame.imported == []
    assert (await row(frame, inv_id)).status == "pending"


@pytest.mark.asyncio
async def test_an_outside_invitation_still_completes_while_its_name_stays_public(frame):
    inv_id = (await create(frame)).json()["id"]
    frame.wire.clear()
    a = await approve(frame, inv_id)
    assert a.status_code == 200 and a.json()["completed"] is True, a.text
    assert frame.wire[0][1].startswith(f"https://{PUBLIC}:8444/") and frame.wire[1][1].startswith(f"https://{PUBLIC}:8443/")


@pytest.mark.asyncio
async def test_a_row_with_no_lane_recorded_approves_as_outside_and_the_refusal_names_the_remedy(frame):
    frame.names[PEER_TD] = [PRIVATE]
    inv_id = await seeded(frame, None)
    a = await approve(frame, inv_id)
    assert a.status_code == 502 and REMEDY in a.text, a.text
    assert frame.wire == [] and frame.imported == []
    frame.names[PEER_TD] = [PUBLIC]                            # the same row reads public and goes through as an outside one
    assert (await approve(frame, inv_id)).status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("lane", ["outside", "same_host", None])
async def test_a_loopback_address_is_refused_on_every_lane_but_the_admin_one(frame, lane):
    frame.names[PEER_TD] = [LOOPBACK]
    inv_id = await seeded(frame, lane)
    a = await approve(frame, inv_id)
    assert a.status_code == 502 and "internal address" in a.text, a.text
    assert frame.wire == [] and frame.imported == []


@pytest.mark.asyncio
async def test_a_loopback_address_on_the_admin_lane_completes(frame):
    frame.names[PEER_TD] = [LOOPBACK]
    inv_id = await seeded(frame, "admin")
    a = await approve(frame, inv_id)
    assert a.status_code == 200 and a.json()["completed"] is True, a.text
    assert [m for m, _u, _h in frame.wire] == ["GET", "POST"]


@pytest.mark.asyncio
async def test_a_refused_finalize_retries_by_the_same_lane(frame):
    """The retry reads the lane from the row too: a same-host invitation whose first callback failed completes on the retry at a
    checked private address."""
    from agentvault_registry.routers import frame_invitations as route
    honored(frame)
    frame.names[PEER_TD] = [PRIVATE]
    inv_id = (await create(frame, headers=PRIVATE_CALLER)).json()["id"]
    seen = frame.wire

    def peer(status):
        def handler(request):
            seen.append((request.method, str(request.url), request.headers.get("host")))
            return httpx.Response(status, json={"status": "completed"}) if status == 200 else httpx.Response(status, text="no")
        return fakes.stand_in(handler)
    frame.monkeypatch.setattr(route.peer_reader, "client", peer(500))           # the first callback fails
    a = await approve(frame, inv_id)
    assert a.status_code == 200 and a.json()["completed"] is False
    assert (await row(frame, inv_id)).completed_at is None
    frame.monkeypatch.setattr(route.peer_reader, "client", peer(200))
    seen.clear()
    rr = await call(frame, "POST", f"/api/v1/admin/federation/frame-invitations/{inv_id}/finalize-retry")
    assert rr.status_code == 200, rr.text
    assert [m for m, _u, _h in seen] == ["POST"] and seen[0][1].startswith(f"https://{PRIVATE}:8443/")
    assert (await row(frame, inv_id)).completed_at is not None
