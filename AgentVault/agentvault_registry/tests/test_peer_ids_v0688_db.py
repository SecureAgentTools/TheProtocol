"""V0688 87-FU2, Part B, on a REAL PostgreSQL: the organization's own trail shows an invitee's address again, from the invitation.

`OrganizationMemberInvited` names the invitation (`invitation_id`) and no longer the invitee's address: an event is stored for
good. The trail the organization's admins read (GET /organizations/{id}/audit) puts the address beside the event, read from the
invitation they typed it into, and only from THIS organization's invitations. An event of before V0688 carries the address
itself and is shown as it was.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import datetime as dt
import os
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.routers import organizations  # noqa: E402

INVITEE = "invitee@example.org"
OTHER = "someone-else@example.org"


@pytest.fixture
async def world(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    now = dt.datetime.now(dt.timezone.utc)
    async with mk() as db:
        db.add(models.Developer(id=1, name="owner", email="owner@example.org", hashed_password="x", handle="owner", is_verified=True))
        await db.flush()
        for org, slug in (("org-a", "a"), ("org-b", "b")):
            db.add(models.Organization(id=org, name=org, slug=slug, owner_id=1))
        await db.flush()
        for inv, org, email in (("inv-a", "org-a", INVITEE), ("inv-b", "org-b", OTHER)):
            db.add(models.OrganizationInvitation(id=inv, organization_id=org, email=email, role="member", token=f"t-{inv}",
                                                 invited_by=1, created_at=now, expires_at=now + dt.timedelta(days=7), status="pending"))
        await db.commit()

    async def allowed(*a, **kw):
        return SimpleNamespace()
    monkeypatch.setattr(organizations, "get_organization_with_permission", allowed)
    served = {"events": []}

    class Store:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, params=None, headers=None):
            return httpx.Response(200, json=served["events"], request=httpx.Request("GET", url))
    monkeypatch.setattr(httpx, "AsyncClient", Store)
    yield SimpleNamespace(mk=mk, served=served)
    await engine.dispose()


async def trail(world, org="org-a"):
    async with world.mk() as db:
        out = await organizations.get_org_audit(org_id=org, event_types=None, limit=100,
                                                current_developer=SimpleNamespace(id=1), db=db)
    return out["events"]


def _ev(kind, **data):
    return {"event_type": kind, "timestamp": "2026-12-24T10:00:00Z", "data": data}


async def test_an_invitation_event_shows_the_invitees_address_from_the_invitation(world):
    world.served["events"] = [_ev("OrganizationMemberInvited", org_id="org-a", invitation_id="inv-a", role="member",
                                  invited_by=1, invitee_developer_id=None)]
    (shown,) = await trail(world)
    assert shown["data"]["email"] == INVITEE and shown["data"]["invitation_id"] == "inv-a"


async def test_an_invitation_of_another_organization_is_never_read_for_this_trail(world):
    world.served["events"] = [_ev("OrganizationMemberInvited", org_id="org-a", invitation_id="inv-b", role="member")]
    (shown,) = await trail(world)
    assert "email" not in shown["data"], "the invitation belongs to org-b: its address is not org-a's to read"


async def test_an_event_of_before_v0688_is_shown_as_it_was(world):
    older = _ev("OrganizationMemberInvited", org_id="org-a", invitation_id="inv-a", email="old@example.org", role="member")
    world.served["events"] = [older]
    (shown,) = await trail(world)
    assert shown["data"] == older["data"]


async def test_an_event_that_names_no_invitation_is_shown_as_it_is_and_the_order_is_newest_first(world):
    world.served["events"] = [_ev("OrganizationCreated", org_id="org-a"),
                              _ev("OrganizationMemberInvited", org_id="org-a", invitation_id="inv-a")]
    shown = await trail(world)
    assert [e["event_type"] for e in shown] == ["OrganizationMemberInvited", "OrganizationCreated"]
    assert shown[0]["data"]["email"] == INVITEE and shown[1]["data"] == {"org_id": "org-a"}


async def test_a_trail_whose_invitations_cannot_be_read_is_shown_without_the_addresses(world, monkeypatch):
    world.served["events"] = [_ev("OrganizationMemberInvited", org_id="org-a", invitation_id="inv-a")]

    class Broken:
        async def execute(self, *a, **kw):
            raise RuntimeError("the database is away")
    out = await organizations.get_org_audit(org_id="org-a", event_types=None, limit=100,
                                            current_developer=SimpleNamespace(id=1), db=Broken())
    assert out["count"] == 1 and "email" not in out["events"][0]["data"]
