"""V0674 74-CP (order gwo_88cde9c24ecb054e9af6901c; V0674 row 13, 71-RG4's finding 2): presence for approval cards, settable per organization. On a
REAL PostgreSQL through the REAL organizations router (PUT /{org}/settings) and the REAL decide route (73-P2's harness: an organization with
its room and a held payment's approval).

Measured on v0673/cut: chat_approvals.presence_policy reads the organization's `chat_approvals.presence`, but the settings catalog had no such
key, so a write was refused 422 ("not an org setting") and only CHAT_APPROVAL_PRESENCE (the frame's floor) ever set presence.

Pinned: `chat_approvals.presence` (off | production | all) is in the catalog; the organization's OWNER, a person, writes it (an admin person,
a member and an agent, whatever its grant, are refused 403, nothing written); a value below the frame's floor is refused 422 (an organization
asks for more presence than the frame, never less); once the owner sets it, a decision the frame alone would not ask presence for asks it
(403 device_required without an enrolled device); the frame's floor still wins when it is the stronger.
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from sqlalchemy import text  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import org_authz  # noqa: E402
from tests.test_pack_hold_v0673_db import ORG, PAYER, _pay, world  # noqa: E402,F401  (`world` is 73-P2's fixture)
from tests.test_room_org_approvals_v0670_db import Caller  # noqa: E402


async def put_settings(w, who, patch, method="PUT"):
    """The real organizations router, as `who`: a developer id, or an agent's DID."""
    from fastapi import FastAPI
    from agentvault_registry import database
    from agentvault_registry.errors import register_error_handlers
    from agentvault_registry.routers import organizations as orgs
    from agentvault_registry.security import get_current_actor_for_read_or_key
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(orgs.router)

    async def get_db():
        async with w.mk() as s:
            yield s
    actor = ({"kind": "agent", "agent_did": who} if isinstance(who, str)
             else {"kind": "developer", "developer": SimpleNamespace(id=who, name=f"d{who}", is_admin=False)})
    app.dependency_overrides[database.get_db] = get_db
    app.dependency_overrides[get_current_actor_for_read_or_key] = lambda: actor
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://reg.test") as c:
        return await c.request(method, f"/api/v1/organizations/{ORG}/settings", json=patch)


async def presence_of(w):
    async with w.mk() as s:
        st = (await s.get(models.Organization, ORG)).settings or {}
    return (st.get("chat_approvals") or {}).get("presence")


async def decide(w, aid):
    return await Caller(w.mk).as_dev(1).call("POST", f"/conversations/{w.room}/approvals/decide", {"approval_ids": [aid], "decision": "approve"})


async def pending_approval(w, key):
    e = await _pay(w, 500, key=key)
    return e.detail["blockers"][0]["approval_id"]


@pytest.mark.asyncio
async def test_the_owner_sets_presence_and_a_card_then_asks_it(world, monkeypatch):
    w = world
    monkeypatch.setenv("CHAT_APPROVAL_PRESENCE", "off")
    a1 = await pending_approval(w, "k-1")
    assert (await decide(w, a1)).status_code == 200                                     # the frame asks no presence: decided
    r = await put_settings(w, 1, {"chat_approvals": {"presence": "all"}})
    assert r.status_code == 200, r.text                                                 # red before: 422, not an org setting
    assert await presence_of(w) == "all"
    a2 = await pending_approval(w, "k-2")
    r = await decide(w, a2)
    assert r.status_code == 403 and "device_required" in r.text, r.text                 # now it asks presence of the decider


@pytest.mark.asyncio
async def test_the_frames_floor_still_wins_when_stronger_and_a_weaker_value_is_refused(world, monkeypatch):
    w = world
    monkeypatch.setenv("CHAT_APPROVAL_PRESENCE", "all")
    r = await put_settings(w, 1, {"chat_approvals": {"presence": "off"}})
    assert r.status_code == 422 and "floor" in r.text, r.text                          # never less than the frame
    assert await presence_of(w) is None
    assert (await put_settings(w, 1, {"chat_approvals": {"presence": "all"}})).status_code == 200   # equal to the floor: fine
    a = await pending_approval(w, "k-1")
    assert (await decide(w, a)).status_code == 403                                      # the floor asks presence


@pytest.mark.asyncio
async def test_only_the_owner_a_person_writes_it(world, monkeypatch):
    w = world
    monkeypatch.setenv("CHAT_APPROVAL_PRESENCE", "off")
    async with w.mk() as s:
        await s.execute(text("UPDATE organization_members SET role = 'admin' WHERE developer_id = 3"))
        s.add(models.AgentDelegationGrant(principal_type="org", principal_ref=f"org:{ORG}", delegate_agent_did=PAYER,
                                          permissions=sorted(org_authz.ORG_ROLE_PERMISSION_DEFAULTS["owner"])))
        await s.commit()
    for who in (3, PAYER):                                                              # an admin person, an agent with OWNER authority
        r = await put_settings(w, who, {"chat_approvals": {"presence": "all"}})
        assert r.status_code == 403 and "owner" in r.text, (who, r.status_code, r.text)
    assert await presence_of(w) is None                                                 # nothing written
    assert (await put_settings(w, 3, {"public_listing": True})).status_code == 200       # an admin's other settings are unchanged
    assert (await put_settings(w, 1, {"chat_approvals": {"presence": "all"}})).status_code == 200   # the owner sets it
    r = await put_settings(w, 3, {"public_listing": False, "chat_approvals": {"presence": "all"}})
    assert r.status_code == 200, r.text                                                 # the form's whole save repeats it: no change, passes
    assert (await put_settings(w, 3, {"chat_approvals": {"presence": ""}})).status_code == 403      # clearing it is a change: the owner's


@pytest.mark.asyncio
async def test_the_settings_read_reports_the_registry_floor(world, monkeypatch):
    w = world
    monkeypatch.setenv("CHAT_APPROVAL_PRESENCE", "production")
    r = await put_settings(w, 1, None, method="GET")
    assert r.status_code == 200 and r.json()["registry"]["approval_presence"] == "production", r.text
    assert any(e["key"] == "chat_approvals.presence" for e in r.json()["catalog"])
