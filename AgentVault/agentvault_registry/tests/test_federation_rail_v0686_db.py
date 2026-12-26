"""V0686 86-NW (Guild gwo_6abcf779a07e8c335ad6e857), on a REAL PostgreSQL through the REAL routes: the invitation rail's refusals
name their real cause, a refused approve no longer blocks the next try, and a peer whose registry card moves to a name this
frame did not know is marked on its row, counted and accepted by an admin.

Pinned:
  - create: an anonymous caller meeting an earlier pending invitation is told which one waits and the reject route that
    clears it; a federation admin of this registry sending a new invitation replaces the earlier one (marked rejected,
    naming the new one, its event emitted, no mail to the frame), but only once the new one passed its checks (a bundle
    probe that fails leaves the earlier one pending);
  - approve: an invitation without a licence key names the key route on the initiator (not its age); a frame holding no
    root is told to pin the genesis, and to federate with the genesis first when the frame asking is not the genesis; none
    of these refusals carries what the stack's rail waits out;
  - the card sync's upsert keeps the accepted identity and since when the card moved, cached card as before; the accept
    route takes the card's identity and clears the move (404, 409 and the admin flag around it); the row's read shows
    the three fields; the sync cycle publishes the gauge from the rows;
  - migration 0322 adds the two columns and runs twice;
  - the replacement rejects only an invitation still pending at its write (one an approve completed meanwhile stays
    completed, no event); the accept takes the identity the admin saw and refuses a click on one the card no longer
    answers under (409, nothing changed; 422 without it); a card that names no identity is marked as a move; the sync
    cycle's write of every row is the full one.
RED on 397092961 (85-SR's tip, the order's base): the create route answers 409 to an admin, the sentences are the old ones,
the columns, the route and the publish do not exist. RED on 308209805 for the last item: the replacement overwrites a
completed invitation, the accept takes whatever is cached, a card without an identity passes unmarked, and the sync
cycle's write is a partial one. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
The bundle import, the SPIRE steps, the licence issue, the callback and the store registrations are stubbed.
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import logging
import os
import pathlib
import secrets
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from alembic.operations import Operations  # noqa: E402
from alembic.runtime.migration import MigrationContext  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import federation_licence as fl  # noqa: E402

VERSIONS = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions"
OWN_TD = "joiner.rail.test"
GTD = "genesis.rail.test"
FTD = "frame.rail.test"
RAIL_RETRY_PHRASES = ("no verified licence list from ", " s old (max ")
ADMIN = SimpleNamespace(id=1, email="admin@example.org", is_admin=True, admin_federation=True, must_change_password=False)


class _Mgr:
    def __init__(self):
        self.probe = (True, None)

    async def probe_bundle_endpoint(self, url, **kw):
        return self.probe

    async def fetch_remote_bundle(self, url, td, **kw):
        return "-----BEGIN CERTIFICATE-----\nstub\n-----END CERTIFICATE-----\n", "application/x-pem-file", None

    async def add_peer_bundle(self, td, body, format_hint=None):
        return SimpleNamespace(ok=True, message="ok")

    async def read_own_bundle(self, fmt):
        return '{"keys": []}', ""


def _flag_dependency(router, path, method):
    """The route's own require_admin_flag dependency (None when the route does not exist: each test then fails on its own)."""
    route = next((r for r in router.routes if r.path.endswith(path) and method in r.methods), None)
    if route is None:
        return None
    return next(d.call for d in route.dependant.dependencies if "require_admin_flag" in getattr(d.call, "__qualname__", ""))


@pytest.fixture
async def rail(monkeypatch):
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", OWN_TD)
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "off")
    monkeypatch.delenv("FEDERATION_GENESIS_CERT_HASH", raising=False)
    monkeypatch.delenv("FEDERATION_GENESIS_TRUST_DOMAIN", raising=False)
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        from agentvault_registry.security_oauth import audit_logger as al
        values = ", ".join(f"'{e.value}'" for e in al.SecurityEventType)
        await conn.execute(text(f"CREATE TYPE security_event_type AS ENUM ({values})"))
        await conn.run_sync(al.Base.metadata.create_all)                     # the audit trail, as production has it
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as db:
        db.add(models.Developer(id=1, name="admin", email="admin@example.org", hashed_password="x", handle="admin",
                                is_verified=True, is_admin=True))
        await db.commit()

    from fastapi import FastAPI
    from agentvault_registry import security
    from agentvault_registry.database import get_db
    from agentvault_registry.errors import register_error_handlers
    from agentvault_registry.middleware.rate_limiter import shared_limiter
    from agentvault_registry.routers import admin_federation, admin_registry_card
    from agentvault_registry.routers import frame_invitations as route

    mgr = _Mgr()
    events, mails = [], []
    monkeypatch.setattr(route, "get_frame_trust_manager", lambda: mgr)
    monkeypatch.setattr(shared_limiter, "enabled", False)

    async def _event(kind, inv, **kw):
        events.append((kind, inv.id, kw))
    monkeypatch.setattr(route, "_emit_event", _event)
    monkeypatch.setattr(route, "_send_themed_email_fnf", lambda *a, **kw: mails.append((a, kw)))
    monkeypatch.setattr(route, "_admin_notification_email", lambda: None)
    monkeypatch.setattr(security, "api_key_grants_admin", lambda: True)
    monkeypatch.setattr(security, "admin_second_factor_ok", lambda dev: True)

    app = FastAPI()
    register_error_handlers(app)
    app.state.limiter = shared_limiter
    app.include_router(route.router)
    app.include_router(admin_federation.router, prefix="/api/v1")
    app.include_router(admin_registry_card.router, prefix="/api/v1")

    async def _db():
        async with mk() as s:
            yield s
    caller = SimpleNamespace(dev=None)
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[security.get_current_developer_optional] = lambda: caller.dev
    app.dependency_overrides[security.get_current_developer] = lambda: ADMIN
    for r in route.router.routes:
        for d in getattr(r, "dependencies", None) or []:
            app.dependency_overrides[d.dependency] = lambda: None
    accept_flag = _flag_dependency(admin_federation.router, "/{peer_id}/accept-card-identity", "POST")
    if accept_flag is not None:
        app.dependency_overrides[accept_flag] = lambda: ADMIN
    card_flag = _flag_dependency(admin_registry_card.router, "/peer-registries/{peer_id}/card", "GET")
    app.dependency_overrides[card_flag] = lambda: ADMIN
    yield SimpleNamespace(mk=mk, app=app, mgr=mgr, events=events, mails=mails, caller=caller, engine=engine,
                          accept_flag=accept_flag)
    await engine.dispose()


async def call(f, method, path, json=None):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=f.app), base_url="https://r.example") as c:
        return await c.request(method, path, json=json)


def _invite_body(td=FTD):
    return {"trust_domain": td, "bundle_endpoint_url": f"https://{td}:8443/", "federation_endpoint_url": f"https://{td}:8444",
            "name": "a frame", "contact_email": "ops@example.org", "initiator_nonce": secrets.token_hex(16)}


async def _pending(f, td=FTD, *, key=None, cert=None, chain=None):
    inv_id = "inv-" + secrets.token_hex(6)
    async with f.mk() as db:
        db.add(models.FrameInvitation(
            id=inv_id, initiator_trust_domain=td, initiator_bundle_endpoint_url=f"https://{td}:8443/",
            initiator_federation_endpoint_url=f"https://{td}:8444", initiator_name="a frame",
            initiator_contact_email="ops@example.org", initiator_nonce=secrets.token_hex(16), status="pending",
            initiator_licence_key=key, initiator_licence_certificate=cert, initiator_licence_chain=chain))
        await db.commit()
    return inv_id


async def _invitations(f, td=FTD):
    async with f.mk() as db:
        return {i.id: i for i in (await db.execute(select(models.FrameInvitation).where(
            models.FrameInvitation.initiator_trust_domain == td))).scalars().all()}


# ---------------------------------------------------------------------------------------------- 1. a pending invitation

async def test_an_anonymous_caller_is_told_which_invitation_waits_and_how_to_clear_it(rail):
    old = await _pending(rail)
    r = await call(rail, "POST", "/api/v1/federation/frame-invitations", json=_invite_body())
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert f"An earlier invitation for trust domain '{FTD}' is still pending here (id={old})" in detail
    assert f"POST /api/v1/admin/federation/frame-invitations/{old}/reject" in detail
    assert "an approve that was refused leaves it pending" in detail
    assert (await _invitations(rail))[old].status == "pending", "an anonymous caller replaces nothing"


async def test_a_federation_admin_inviting_again_replaces_the_earlier_invitation(rail):
    old = await _pending(rail)
    rail.caller.dev = ADMIN
    r = await call(rail, "POST", "/api/v1/federation/frame-invitations", json=_invite_body())
    assert r.status_code == 201, r.text
    new = r.json()["id"]
    invs = await _invitations(rail)
    assert set(invs) == {old, new}
    assert invs[new].status == "pending"
    assert invs[old].status == "rejected" and invs[old].reviewed_by == ADMIN.id and invs[old].reviewed_at is not None
    assert invs[old].rejection_reason == f"replaced by invitation {new}: this registry's admin sent a new invitation for {FTD}"
    told = [data for event_type, about, data in rail.events if (event_type, about) == ("FrameInvitationRejected", old)]
    assert told == [{"reviewer_developer_id": ADMIN.id, "reason": "replaced", "replaced_by": new}]
    assert rail.mails == [], "the frame is not mailed a decline for an invitation its own rail replaced"


async def test_an_admin_whose_new_invitation_fails_its_checks_leaves_the_earlier_one_pending(rail):
    old = await _pending(rail)
    rail.caller.dev = ADMIN
    rail.mgr.probe = (False, "connection refused")
    r = await call(rail, "POST", "/api/v1/federation/frame-invitations", json=_invite_body())
    assert r.status_code == 422, r.text
    assert "connection refused" in r.json()["detail"]
    invs = await _invitations(rail)
    assert set(invs) == {old} and invs[old].status == "pending"
    assert not any(kind == "FrameInvitationRejected" for kind, _i, _k in rail.events)


async def test_every_pending_invitation_for_the_trust_domain_is_replaced(rail):
    """No unique index holds pending invitations to one per trust domain: two left by an older image are both replaced."""
    olds = {await _pending(rail), await _pending(rail)}
    rail.caller.dev = ADMIN
    r = await call(rail, "POST", "/api/v1/federation/frame-invitations", json=_invite_body())
    assert r.status_code == 201, r.text
    invs = await _invitations(rail)
    assert {i for i, v in invs.items() if v.status == "rejected"} == olds
    assert [i for i, v in invs.items() if v.status == "pending"] == [r.json()["id"]]


# ---------------------------------------------------------------------------------------------- 2. the approve's refusals

def _key():
    priv = Ed25519PrivateKey.generate()
    jwk = fl.public_jwk_of(priv)
    return priv, jwk, fl.jwk_thumbprint(jwk)


def _genesis_cert(priv, jwk, kid):
    p = fl.build_payload(type_="genesis", sub={"trust_domain": GTD, "name": "G", "url": f"https://{GTD}"},
                         iss={"trust_domain": GTD, "name": "G", "kid": kid, "licence": None}, plan="genesis",
                         network=GTD, key=jwk)
    return fl.sign_jws(p, priv, kid=kid)


def _frame_cert(gpriv, gkid, root_hash, fjwk):
    p = fl.build_payload(type_="frame", sub={"trust_domain": FTD, "name": "F", "url": f"https://{FTD}"},
                         iss={"trust_domain": GTD, "name": "G", "kid": gkid, "licence": root_hash}, plan="research",
                         network=GTD, key=fjwk)
    return fl.sign_jws(p, gpriv, kid=gkid)


async def test_an_earlier_invitation_an_approve_completed_meanwhile_stays_completed(rail):
    old = await _pending(rail)
    rail.caller.dev = ADMIN

    async def _probe(url, **kw):              # the approve of the earlier invitation lands while the new one is checked
        async with rail.mk() as db:
            await db.execute(text("UPDATE frame_invitations SET status = 'completed', completed_at = now() WHERE id = :i"),
                             {"i": old})
            await db.commit()
        return True, None
    rail.mgr.probe_bundle_endpoint = _probe
    r = await call(rail, "POST", "/api/v1/federation/frame-invitations", json=_invite_body())
    assert r.status_code == 201, r.text
    new = r.json()["id"]
    invs = await _invitations(rail)
    assert (invs[old].status, invs[old].rejection_reason, invs[old].reviewed_by) == ("completed", None, None)
    assert invs[old].completed_at is not None and invs[new].status == "pending"
    assert not any(kind == "FrameInvitationRejected" for kind, _i, _k in rail.events)


async def test_an_invitation_without_a_licence_key_names_the_key_route_not_the_initiators_age(rail, monkeypatch):
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "enforce")
    monkeypatch.setenv("FEDERATION_GENESIS_TRUST_DOMAIN", OWN_TD)        # this frame is the genesis that issues
    inv = await _pending(rail)
    r = await call(rail, "POST", f"/api/v1/admin/federation/frame-invitations/{inv}/approve",
                   json={"network_licence_plan": "research"})
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail.startswith("federation licence required and not issuable: the invitation carries no licence key: "
                             f"{FTD} has not made its licence-signing key")
    assert "POST /api/v1/admin/federation/licence/key" in detail
    assert "an initiator older than V0478" not in detail
    assert not any(p in detail for p in RAIL_RETRY_PHRASES)
    assert (await _invitations(rail))[inv].status == "pending"


async def test_a_frame_without_the_root_is_told_to_pin_the_genesis_it_judges(rail, monkeypatch):
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "enforce")
    monkeypatch.setenv("FEDERATION_GENESIS_TRUST_DOMAIN", GTD)
    gpriv, gjwk, gkid = _key()
    inv = await _pending(rail, GTD, cert=_genesis_cert(gpriv, gjwk, gkid), chain=[])
    r = await call(rail, "POST", f"/api/v1/admin/federation/frame-invitations/{inv}/approve", json={})
    assert r.status_code == 403, r.text
    detail = r.json()["detail"]
    assert "presented licence: unverified (no genesis certificate known)" in detail
    assert f"{GTD} is the genesis that holds it: set FEDERATION_GENESIS_CERT_HASH to the licence hash on {GTD}'s registry card" in detail
    assert "approve there with network_licence_plan" not in detail
    assert not any(p in detail for p in RAIL_RETRY_PHRASES), "the rail must not wait out a refusal only the pin ends"


async def test_a_frame_without_the_root_judging_another_frame_is_told_to_wire_the_genesis_first(rail, monkeypatch):
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "enforce")
    monkeypatch.setenv("FEDERATION_GENESIS_TRUST_DOMAIN", GTD)
    gpriv, gjwk, gkid = _key()
    fpriv, fjwk, fkid = _key()
    cert = _frame_cert(gpriv, gkid, fl.licence_hash(_genesis_cert(gpriv, gjwk, gkid)), fjwk)
    inv = await _pending(rail, FTD, cert=cert, chain=[])
    r = await call(rail, "POST", f"/api/v1/admin/federation/frame-invitations/{inv}/approve", json={})
    assert r.status_code == 403, r.text
    detail = r.json()["detail"]
    assert f"federate with the genesis {GTD} first" in detail
    assert not any(p in detail for p in RAIL_RETRY_PHRASES)


async def test_control_a_frame_that_holds_the_root_keeps_the_genesis_sentence(rail, monkeypatch):
    """The advice is for a frame without a root only: an unlicensed initiator meets the sentence it met before."""
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "enforce")
    monkeypatch.setenv("FEDERATION_GENESIS_TRUST_DOMAIN", GTD)
    inv = await _pending(rail, FTD)
    r = await call(rail, "POST", f"/api/v1/admin/federation/frame-invitations/{inv}/approve", json={})
    assert r.status_code == 403, r.text
    detail = r.json()["detail"]
    assert detail.endswith("(no network licence presented). The network's genesis issues one (approve there with "
                           "network_licence_plan).")


# ---------------------------------------------------------------------------------------------- 3. the card identity

SID = "spiffe://x73a.rail.test/registry/{}"


def _card(name):
    return {"identity": {"spiffe_id": SID.format(name), "trust_domain": "x73a.rail.test"}, "registry_card_version": "0.6"}


async def _peer_row(f, name="x73a"):
    async with f.mk() as db:
        row = models.PeerRegistry(owner_developer_id=1, name=name, base_url=f"https://{name}.rail.test",
                                  admin_contact_email="ops@example.org", status="ACTIVE", discovery_auth_info={},
                                  peer_type="frame", trust_domain="x73a.rail.test", hop_distance=1)
        db.add(row)
        await db.commit()
        return row.id


async def _row(f, pid):
    async with f.mk() as db:
        return (await db.execute(select(models.PeerRegistry).where(models.PeerRegistry.id == pid))).scalar_one()


async def test_the_card_sync_marks_a_move_and_keeps_the_accepted_identity(rail, caplog):
    from agentvault_registry.crud import crud_peer_registry as crud
    pid = await _peer_row(rail)
    async with rail.mk() as db:
        assert await crud.upsert_registry_card_from_peer(db, pid, _card("x73a"), etag="e1")
    row = await _row(rail, pid)
    assert (row.card_identity, row.card_identity_moved_at) == (SID.format("x73a"), None)
    caplog.set_level(logging.WARNING, logger="agentvault_registry.crud.crud_peer_registry")
    async with rail.mk() as db:
        await crud.upsert_registry_card_from_peer(db, pid, _card("ns-ghost-unknown"), etag="e2")
    row = await _row(rail, pid)
    assert row.card_identity == SID.format("x73a") and row.card_identity_moved_at is not None
    assert row.cached_registry_card == _card("ns-ghost-unknown") and row.card_etag == "e2", "the card is cached as before"
    assert row.card_identity_now == SID.format("ns-ghost-unknown")
    moved = [m for m in caplog.messages if "card identity moved" in m]
    assert moved == [f"[RegistryCardSync] peer=x73a card identity moved: {SID.format('x73a')} -> "
                     f"{SID.format('ns-ghost-unknown')} (a name this frame did not know; the card is cached as before, "
                     f"the row keeps the accepted identity and since when; an admin accepts the new one with POST "
                     f"/api/v1/admin/federation/peers/{pid}/accept-card-identity)"]
    since = row.card_identity_moved_at
    async with rail.mk() as db:
        await crud.upsert_registry_card_from_peer(db, pid, _card("ns-ghost-unknown"), etag="e3")
    assert (await _row(rail, pid)).card_identity_moved_at == since
    assert len([m for m in caplog.messages if "card identity moved" in m]) == 1, "one signal, not one per pull"
    async with rail.mk() as db:
        await crud.upsert_registry_card_from_peer(db, pid, _card("x73a"), etag="e4")
    row = await _row(rail, pid)
    assert (row.card_identity, row.card_identity_moved_at) == (SID.format("x73a"), None), "the move back clears it"


async def test_the_sync_cycle_publishes_the_gauge_from_the_rows(rail, monkeypatch):
    from agentvault_registry.background_tasks import federation_sync
    from agentvault_registry.services import federation_reachability
    quiet, moved = await _peer_row(rail, "quiet"), await _peer_row(rail, "moved")
    async with rail.mk() as db:
        await db.execute(text("UPDATE peer_registries SET card_identity = :i WHERE id = :p"), {"i": SID.format("q"), "p": quiet})
        await db.execute(text("UPDATE peer_registries SET card_identity = :i, card_identity_moved_at = now() WHERE id = :p"),
                         {"i": SID.format("m"), "p": moved})
        await db.commit()
    seen = []
    monkeypatch.setattr(federation_sync, "AsyncSessionLocal", rail.mk)
    monkeypatch.setattr(federation_reachability, "publish_card_identity_moves", lambda moves, **kw: seen.append((moves, kw)))
    await federation_sync._publish_card_identity_moves()
    assert seen == [({SID.format("q"): 0, SID.format("m"): 1}, {"full": True})], "every row: the full write"


async def test_an_admin_accepts_the_new_identity_and_the_row_shows_it(rail, monkeypatch):
    from agentvault_registry.crud import crud_peer_registry as crud
    from agentvault_registry.services import federation_reachability
    written = []
    monkeypatch.setattr(federation_reachability, "publish_card_identity_moves", written.append)
    assert (await call(rail, "POST", "/api/v1/admin/federation/peers/999/accept-card-identity",
                       json={"identity": SID.format("x73a")})).status_code == 404
    pid = await _peer_row(rail)
    r = await call(rail, "POST", f"/api/v1/admin/federation/peers/{pid}/accept-card-identity",
                   json={"identity": SID.format("x73a")})
    assert r.status_code == 409 and "has no cached registry card that names an identity" in r.json()["detail"], r.text
    for name in ("x73a", "renamed"):
        async with rail.mk() as db:
            await crud.upsert_registry_card_from_peer(db, pid, _card(name))
    card_view = (await call(rail, "GET", f"/api/v1/admin/peer-registries/{pid}/card")).json()
    assert card_view["card_identity"] == SID.format("x73a") and card_view["card_identity_now"] == SID.format("renamed")
    assert card_view["card_identity_moved_at"] is not None
    r = await call(rail, "POST", f"/api/v1/admin/federation/peers/{pid}/accept-card-identity",
                   json={"identity": card_view["card_identity_now"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["card_identity"], body["card_identity_now"], body["card_identity_moved_at"]) == (
        SID.format("renamed"), SID.format("renamed"), None)
    row = await _row(rail, pid)
    assert (row.card_identity, row.card_identity_moved_at) == (SID.format("renamed"), None)
    assert written == [{SID.format("renamed"): 0, SID.format("x73a"): 0}], "the old identity's series is written 0"
    async with rail.mk() as db:
        audit = (await db.execute(text("SELECT action, target_id FROM security_audit_logs"))).all()
    assert ("admin.peer_registry.card_identity.accept", str(pid)) in [tuple(a) for a in audit]


async def test_the_accept_route_asks_for_the_federation_flag(rail):
    assert rail.accept_flag is not None and "require_admin_flag" in rail.accept_flag.__qualname__
    from agentvault_registry.routers import admin_federation
    route = next(r for r in admin_federation.router.routes if r.path.endswith("/accept-card-identity"))
    closure = {c.cell_contents for c in (rail.accept_flag.__closure__ or ()) if isinstance(c.cell_contents, str)}
    assert "admin_federation" in closure and "POST" in route.methods


async def _moved_to_renamed(f):
    from agentvault_registry.crud import crud_peer_registry as crud
    pid = await _peer_row(f)
    for name in ("x73a", "renamed"):
        async with f.mk() as db:
            await crud.upsert_registry_card_from_peer(db, pid, _card(name))
    return pid


async def test_a_click_on_an_identity_the_card_no_longer_answers_under_is_refused_and_nothing_changes(rail, monkeypatch):
    from agentvault_registry.crud import crud_peer_registry as crud
    from agentvault_registry.services import federation_reachability
    written = []
    monkeypatch.setattr(federation_reachability, "publish_card_identity_moves", lambda *a, **kw: written.append(a))
    pid = await _moved_to_renamed(rail)
    seen = (await call(rail, "GET", f"/api/v1/admin/peer-registries/{pid}/card")).json()["card_identity_now"]
    assert seen == SID.format("renamed")
    async with rail.mk() as db:                   # the card moves again between the view and the click
        await crud.upsert_registry_card_from_peer(db, pid, _card("renamed-again"))
    before = await _row(rail, pid)
    r = await call(rail, "POST", f"/api/v1/admin/federation/peers/{pid}/accept-card-identity", json={"identity": seen})
    assert r.status_code == 409, r.text
    assert SID.format("renamed-again") in r.json()["detail"] and seen in r.json()["detail"]
    row = await _row(rail, pid)
    assert (row.card_identity, row.card_identity_moved_at) == (SID.format("x73a"), before.card_identity_moved_at)
    assert written == []
    async with rail.mk() as db:
        audit = (await db.execute(text("SELECT action FROM security_audit_logs"))).all()
    assert ("admin.peer_registry.card_identity.accept",) not in [tuple(a) for a in audit]


async def test_the_accept_route_asks_for_the_identity_the_admin_saw(rail):
    pid = await _moved_to_renamed(rail)
    for kw in ({}, {"json": {"identity": ""}}):
        r = await call(rail, "POST", f"/api/v1/admin/federation/peers/{pid}/accept-card-identity", **kw)
        assert r.status_code == 422, (kw, r.text)
    row = await _row(rail, pid)
    assert row.card_identity == SID.format("x73a") and row.card_identity_moved_at is not None


async def test_the_identity_the_admin_saw_is_compared_as_the_card_sync_compares_it(rail, monkeypatch):
    from agentvault_registry.services import federation_reachability
    monkeypatch.setattr(federation_reachability, "publish_card_identity_moves", lambda *a, **kw: None)
    pid = await _moved_to_renamed(rail)
    r = await call(rail, "POST", f"/api/v1/admin/federation/peers/{pid}/accept-card-identity",
                   json={"identity": " " + SID.format("renamed").upper() + " "})
    assert r.status_code == 200, r.text
    row = await _row(rail, pid)
    assert (row.card_identity, row.card_identity_moved_at) == (SID.format("renamed"), None), "the card's own spelling is kept"


async def test_the_card_sync_marks_a_card_that_names_no_identity_as_a_move(rail, caplog):
    from agentvault_registry.crud import crud_peer_registry as crud
    pid = await _peer_row(rail)
    async with rail.mk() as db:
        assert await crud.upsert_registry_card_from_peer(db, pid, _card("x73a"), etag="e1")
    caplog.set_level(logging.WARNING, logger="agentvault_registry.crud.crud_peer_registry")
    async with rail.mk() as db:
        await crud.upsert_registry_card_from_peer(db, pid, {"registry_card_version": "0.6"}, etag="e2")
    row = await _row(rail, pid)
    assert row.card_identity == SID.format("x73a") and row.card_identity_moved_at is not None
    assert [m for m in caplog.messages if "card identity moved" in m] == [
        f"[RegistryCardSync] peer=x73a card identity moved: {SID.format('x73a')} -> (a card that names no identity) "
        "(the card is cached as before, the row keeps the accepted identity and since when; a card under the accepted "
        "identity clears it)"]


# ---------------------------------------------------------------------------------------------- 4. the migration

def _mig():
    path = next(VERSIONS.glob("0322_*.py"))
    spec = importlib.util.spec_from_file_location(path.stem, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


async def _run(conn, mod, fn):
    def go(sync_conn):
        with Operations.context(MigrationContext.configure(sync_conn)):
            getattr(mod, fn)()
    await conn.run_sync(go)


async def test_migration_0322_adds_the_two_columns_and_runs_twice(rail):
    mod = _mig()
    assert mod.down_revision == "0321_settlement_attest_reduction"
    async with rail.engine.begin() as c:
        await c.execute(text("ALTER TABLE peer_registries DROP COLUMN card_identity, DROP COLUMN card_identity_moved_at"))
    for _ in range(2):
        async with rail.engine.begin() as c:
            await _run(c, mod, "upgrade")
    async with rail.engine.begin() as c:
        cols = {r[0]: (r[1], r[2]) for r in (await c.execute(text(
            "SELECT column_name, data_type, is_nullable FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = 'peer_registries' "
            "AND column_name IN ('card_identity', 'card_identity_moved_at')"))).all()}
    assert cols == {"card_identity": ("character varying", "YES"),
                    "card_identity_moved_at": ("timestamp with time zone", "YES")}
    async with rail.engine.begin() as c:
        await _run(c, mod, "downgrade")
        assert (await c.execute(text("SELECT count(*) FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = 'peer_registries' "
                                     "AND column_name = 'card_identity'"))).scalar_one() == 1, "the downgrade keeps them"
