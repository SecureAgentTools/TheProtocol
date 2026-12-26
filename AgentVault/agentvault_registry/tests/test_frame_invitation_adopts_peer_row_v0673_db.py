"""V0673 73-F1 (order gwo_3bbaa585a4249743cb1b75a2; found by 73-R1's step 2.4, work room seq 956-960), on a REAL PostgreSQL through the REAL
routes: a third frame can federate. The invitation approve, and the finalize callback on the initiator's side, adopt the peer row this frame
already learned (the same trust domain or the same base_url, of any type: discovered through a peer's card fan-out, inactive) and type it
`frame`, a direct peer (hop_distance 1): one row, never a second, never a delete.

Pinned (the order's list): a discovered row is adopted and typed (one row after, hop_distance 1); an inactive one too (active again, its
deactivation cleared); a typed row is updated as today; a row at the same base_url naming another trust domain is refused with a sentence
naming both and nothing changes (no bundle imported, no row moved); the third-frame order (approve with Alpha, then with Beta, which this frame
learned through Alpha) passes end to end on the approve route, and the same order on the finalize route.

RED before: the approve and the finalize matched only a typed row of the same trust domain, so a discovered row at the same base_url made the
insert fail (peer_registries.base_url is UNIQUE: 409 DUPLICATE_ENTRY on R). Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
The bundle import, the SPIRE entries, the licence issue, the callback and the store registrations are stubbed: they are not the rows.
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
from sqlalchemy import func, select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402

OWN_TD = "sandbox-r.regulator.test"                       # this registry: the third frame
ALPHA = {"td": "sandbox-a.test", "url": "https://alpha.example:8443", "name": "Sandbox Alpha"}
BETA = {"td": "sandbox-b.test", "url": "https://beta.example:8443", "name": "Sandbox Beta"}


class _Mgr:
    """The frame trust manager's three calls the routes make, recorded (a refusal must come before any of them)."""
    def __init__(self):
        self.imported = []

    async def fetch_remote_bundle(self, url, td, **kw):
        return "-----BEGIN CERTIFICATE-----\nstub\n-----END CERTIFICATE-----\n", "application/x-pem-file", None

    async def add_peer_bundle(self, td, body, format_hint=None):
        self.imported.append(td)
        return SimpleNamespace(ok=True, message="ok")

    async def read_own_bundle(self, fmt):
        return '{"keys": []}', ""


@pytest.fixture
async def frame(monkeypatch):
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", OWN_TD)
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
    from agentvault_registry.routers import frame_invitations as route

    mgr = _Mgr()
    monkeypatch.setattr(route, "get_frame_trust_manager", lambda: mgr)

    async def _done(*a, **kw):
        return {"ok": True}
    monkeypatch.setattr(route, "_federate_entries_after_bundle", _done)
    monkeypatch.setattr(route, "_federation_relationship_after_bundle", _done)

    async def _licence(*a, **kw):
        return None, None, None
    monkeypatch.setattr(route, "_issue_frame_license", _licence)

    async def _nothing(*a, **kw):
        return None
    monkeypatch.setattr(route, "_emit_event", _nothing)
    monkeypatch.setattr(route, "_clear_card_pull_parking", _nothing)
    monkeypatch.setattr(route, "_schedule_compliance_baseline", lambda *a, **kw: None)
    monkeypatch.setattr(route, "_send_themed_email_fnf", lambda *a, **kw: None)
    monkeypatch.setattr(route, "_admin_notification_email", lambda: None)

    async def _callback(*a, **kw):
        return True, None, {}
    monkeypatch.setattr(route, "_post_bilateral_finalize", _callback)

    async def _registered(*a, **kw):
        return SimpleNamespace(ok=True, detail=None)
    monkeypatch.setattr(route.frame_data_plane_sync, "register_cross_frame_peer", _registered)
    monkeypatch.setattr(route.frame_data_plane_sync, "register_federation_operator", _registered)

    app = FastAPI()
    register_error_handlers(app)
    app.include_router(route.router)

    async def _db():
        async with mk() as s:
            yield s
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[security.get_current_developer] = lambda: SimpleNamespace(id=1, email="admin@example.org")
    for r in route.router.routes:
        for d in getattr(r, "dependencies", None) or []:
            app.dependency_overrides[d.dependency] = lambda: None
    yield SimpleNamespace(mk=mk, app=app, mgr=mgr)
    await engine.dispose()


async def call(f, method, path, json=None):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=f.app), base_url="https://r.example") as c:
        return await c.request(method, path, json=json)


async def invitation(f, peer, status="pending", *, sent=False):
    """An invitation the peer sent us (approve side) or, with `sent`, one we sent it (finalize side: the row the outbound route
    writes, naming this registry's own trust domain; status pending, the peer answers)."""
    inv_id = "inv-" + secrets.token_hex(6)
    nonce = secrets.token_hex(16)
    frm = {"td": OWN_TD, "url": "https://r.example:8443", "name": "Sandbox Regulator"} if sent else peer
    async with f.mk() as db:
        db.add(models.FrameInvitation(
            id=inv_id, initiator_trust_domain=frm["td"], initiator_bundle_endpoint_url=frm["url"] + "/.well-known/spiffe/bundle",
            initiator_federation_endpoint_url=frm["url"], initiator_name=frm["name"], initiator_contact_email="ops@example.org",
            initiator_nonce=nonce, status=status))
        await db.commit()
    return inv_id, nonce


async def learned(f, peer, *, peer_type="discovered", status="ACTIVE", td=True, url=None, name=None, hop=2):
    """A row this frame learned before the invitation (a discovered row from a peer's card fan-out, an inactive one, a typed one)."""
    async with f.mk() as db:
        row = models.PeerRegistry(owner_developer_id=1, name=name or peer["name"], description="learned from a peer's card",
                                  base_url=url or peer["url"], admin_contact_email="unknown@example.org", status=status,
                                  discovery_auth_info={}, peer_type=peer_type, trust_domain=(peer["td"] if td else None),
                                  hop_distance=hop)
        if status == "INACTIVE":
            row.deactivated_reason = "unreachable"
            import datetime as dt
            row.deactivated_at = dt.datetime.now(dt.timezone.utc)
        db.add(row)
        await db.commit()
        return row.id


async def rows(f, peer):
    async with f.mk() as db:
        return (await db.execute(select(models.PeerRegistry).where(
            (models.PeerRegistry.trust_domain == peer["td"]) | (func.rtrim(models.PeerRegistry.base_url, "/") == peer["url"])))).scalars().all()


async def approve(f, inv_id):
    return await call(f, "POST", f"/api/v1/admin/federation/frame-invitations/{inv_id}/approve", json={})


async def finalize(f, inv_id, nonce, peer):
    return await call(f, "POST", f"/api/v1/federation/frame-invitations/{inv_id}/finalize", json={
        "approver_trust_domain": peer["td"], "approver_bundle_endpoint_url": peer["url"] + "/.well-known/spiffe/bundle",
        "approver_federation_endpoint_url": peer["url"], "approver_name": peer["name"],
        "approver_bundle_pem": "-----BEGIN CERTIFICATE-----\nstub\n-----END CERTIFICATE-----\n", "nonce_echo": nonce})


@pytest.mark.asyncio
@pytest.mark.parametrize("with_td", [True, False])           # a fan-out row may or may not carry the trust domain
async def test_a_discovered_row_is_adopted_typed_frame_and_a_direct_peer(frame, with_td):
    rid = await learned(frame, BETA, td=with_td)
    inv_id, _ = await invitation(frame, BETA)
    r = await approve(frame, inv_id)
    assert r.status_code == 200, r.text
    got = await rows(frame, BETA)
    assert len(got) == 1 and got[0].id == rid and r.json()["peer_registry_id"] == rid
    row = got[0]
    assert (row.peer_type, row.trust_domain, row.status, row.hop_distance) == ("frame", BETA["td"], "ACTIVE", 1)
    assert row.approved_at is not None and row.approved_by_developer_id == 1


@pytest.mark.asyncio
async def test_an_inactive_row_is_adopted_and_active_again(frame):
    rid = await learned(frame, BETA, status="INACTIVE")
    inv_id, _ = await invitation(frame, BETA)
    assert (await approve(frame, inv_id)).status_code == 200
    (row,) = await rows(frame, BETA)
    assert row.id == rid and (row.peer_type, row.status, row.hop_distance) == ("frame", "ACTIVE", 1)
    assert row.deactivated_reason is None and row.deactivated_at is None


@pytest.mark.asyncio
@pytest.mark.parametrize("new_has_td", [True, False])
async def test_a_retired_row_yields_to_the_row_at_the_new_address_v0676(frame, new_has_td):
    """V0676 76-AR (found by the rehearsal 73-R3b: Sandbox Regulator rolled back and stood up again): a RETIRED row of the peer's trust
    domain (INACTIVE, at its old address) and the row at the invitation's address both hold the peer; the approve adopts the row at the
    new address and leaves the retired one as it is (INACTIVE, never deleted). RED before: 409 "two rows hold ..."."""
    old = await learned(frame, BETA, peer_type="frame", status="INACTIVE", url="https://beta-retired.example", hop=1, name="Sandbox Beta (retired)")
    new = await learned(frame, BETA, peer_type="frame" if new_has_td else "discovered", td=new_has_td, name="sbx-beta")
    inv_id, _ = await invitation(frame, BETA)
    r = await approve(frame, inv_id)
    assert r.status_code == 200, r.text
    assert r.json()["peer_registry_id"] == new
    got = {x.id: x for x in await rows(frame, BETA)}
    assert set(got) == {old, new}
    assert (got[new].peer_type, got[new].status, got[new].hop_distance, got[new].trust_domain) == ("frame", "ACTIVE", 1, BETA["td"])
    assert got[old].status == "INACTIVE" and got[old].base_url == "https://beta-retired.example"


@pytest.mark.asyncio
async def test_an_active_row_of_the_trust_domain_at_another_address_still_refuses_v0676(frame):
    """Control (73-F1 unchanged): two LIVE rows hold the peer, one by trust domain and one at the address: adopting one would collide."""
    await learned(frame, BETA, peer_type="frame", url="https://beta-other.example", hop=1, name="Sandbox Beta (other)")
    await learned(frame, BETA, td=False, name="sbx-beta")
    inv_id, _ = await invitation(frame, BETA)
    r = await approve(frame, inv_id)
    assert r.status_code == 409 and "two rows hold" in r.text


@pytest.mark.asyncio
async def test_a_typed_row_is_updated_as_today(frame):
    rid = await learned(frame, BETA, peer_type="frame", url="https://beta-old.example:8443", hop=1)
    inv_id, _ = await invitation(frame, BETA)
    assert (await approve(frame, inv_id)).status_code == 200
    (row,) = await rows(frame, BETA)
    assert row.id == rid and row.base_url == BETA["url"] and row.peer_type == "frame" and row.status == "ACTIVE"   # the lane follows the invitation


@pytest.mark.asyncio
async def test_a_row_at_the_same_address_for_another_trust_domain_is_refused_and_nothing_changes(frame):
    rid = await learned(frame, BETA, td=False, url=BETA["url"], name="Someone Else")
    async with frame.mk() as db:
        await db.execute(text("UPDATE peer_registries SET trust_domain = 'other.test' WHERE id = :i"), {"i": rid})
        await db.commit()
    inv_id, _ = await invitation(frame, BETA)
    r = await approve(frame, inv_id)
    assert r.status_code == 409, r.text
    assert "other.test" in r.text and BETA["td"] in r.text and BETA["url"] in r.text
    assert frame.mgr.imported == []                                                          # refused before any bundle
    async with frame.mk() as db:
        row = await db.get(models.PeerRegistry, rid)
        assert (row.peer_type, row.trust_domain) == ("discovered", "other.test")
        assert (await db.get(models.FrameInvitation, inv_id)).status == "pending"


@pytest.mark.asyncio
async def test_two_rows_for_one_peer_are_refused_never_merged(frame):
    """One row holds the trust domain at an old address and another the invitation's address: adopting either collides with the other."""
    await learned(frame, BETA, url="https://beta-old.example:8443")
    await learned(frame, BETA, td=False, name="Beta by address")
    inv_id, _ = await invitation(frame, BETA)
    r = await approve(frame, inv_id)
    assert r.status_code == 409 and "two rows" in r.text, r.text
    assert frame.mgr.imported == [] and len(await rows(frame, BETA)) == 2


@pytest.mark.asyncio
async def test_the_third_frame_order_on_the_approve_route(frame):
    """R approves Alpha (a new row), learns Beta through Alpha's card fan-out (discovered, hop 2), then approves Beta: one typed row each."""
    inv_a, _ = await invitation(frame, ALPHA)
    ra = await approve(frame, inv_a)
    assert ra.status_code == 200, ra.text
    beta_row = await learned(frame, BETA)
    inv_b, _ = await invitation(frame, BETA)
    rb = await approve(frame, inv_b)
    assert rb.status_code == 200, rb.text
    (a,), (b,) = await rows(frame, ALPHA), await rows(frame, BETA)
    assert (a.peer_type, a.hop_distance, b.peer_type, b.hop_distance, b.id) == ("frame", 1, "frame", 1, beta_row)
    assert frame.mgr.imported == [ALPHA["td"], BETA["td"]]
    async with frame.mk() as db:
        assert (await db.execute(text("SELECT count(*) FROM peer_registries"))).scalar() == 2


@pytest.mark.asyncio
async def test_the_third_frame_order_on_the_finalize_route(frame):
    """R initiated to Alpha and Beta; Alpha's callback inserts its row, Beta's callback adopts the row R learned through Alpha."""
    inv_a, nonce_a = await invitation(frame, ALPHA, sent=True)
    fa = await finalize(frame, inv_a, nonce_a, ALPHA)
    assert fa.status_code == 200, fa.text
    beta_row = await learned(frame, BETA)
    inv_b, nonce_b = await invitation(frame, BETA, sent=True)
    fb = await finalize(frame, inv_b, nonce_b, BETA)
    assert fb.status_code == 200, fb.text
    (b,) = await rows(frame, BETA)
    assert (b.id, b.peer_type, b.trust_domain, b.status, b.hop_distance) == (beta_row, "frame", BETA["td"], "ACTIVE", 1)
    assert fb.json()["peer_registry_id"] == beta_row


@pytest.mark.asyncio
async def test_the_finalize_route_refuses_another_trust_domain_at_the_address_before_the_bundle(frame):
    rid = await learned(frame, BETA, td=False, name="Someone Else")
    async with frame.mk() as db:
        await db.execute(text("UPDATE peer_registries SET trust_domain = 'other.test' WHERE id = :i"), {"i": rid})
        await db.commit()
    inv_b, nonce_b = await invitation(frame, BETA, sent=True)
    r = await finalize(frame, inv_b, nonce_b, BETA)
    assert r.status_code == 409 and "other.test" in r.text, r.text
    assert frame.mgr.imported == []
