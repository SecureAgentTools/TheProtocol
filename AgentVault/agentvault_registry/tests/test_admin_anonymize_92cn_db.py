"""92-CN point 11: an administrator carries out what a person asks for in writing. A second act beside the delete runs the
function the deletion worker runs, at once or after the cooling-off, with the refusals of the person's own request.

On a REAL Postgres, through the routes and the worker. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE."""
from __future__ import annotations

import asyncio
import os
from datetime import datetime, timedelta, timezone

import pytest

# the skip stands under this file's own name: the module imported below skips at its import, and CI counts a skip by the file it names
if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from fastapi import Depends, FastAPI  # noqa: E402
from sqlalchemy import select, text  # noqa: E402

from agentvault_registry import models, security  # noqa: E402
from agentvault_registry.background_tasks import account_deletion_worker as worker  # noqa: E402
from agentvault_registry.database import get_db  # noqa: E402
from agentvault_registry.routers import account_deletion as ad, admin_developers  # noqa: E402
from tests.test_account_deletion_kept_v0688_db import agent, org, w  # noqa: E402,F401  (fixture and helpers)

WHY = "Asked by mail on 29 December 2026."


@pytest.fixture
async def desk(w, monkeypatch):
    """The admin routes with an administrator signed in, and the mails the person is sent."""
    from agentvault_registry.security_oauth.audit_logger import SecurityAuditLog, SecurityEventType
    async with w.mk() as s:    # the log has its own metadata, and its enum comes from a migration: the fixture above lacks both
        await s.execute(text("CREATE TYPE security_event_type AS ENUM (" + ", ".join(f"'{e.value}'" for e in SecurityEventType) + ")"))
        await (await s.connection()).run_sync(lambda c: SecurityAuditLog.__table__.create(c))
        await s.commit()
    async with w.mk() as s:
        boss = models.Developer(name="boss", email="boss@example.org", hashed_password="x", is_verified=True, is_admin=True,
                                admin_platform=True)
        s.add(boss)
        await s.commit()
        boss_id = boss.id
    mails = []

    async def mail(**kw):
        mails.append((kw["template"], kw["recipients"]))

    async def quiet(*a, **k):
        return None
    monkeypatch.setattr(ad, "send_themed_email", mail)
    monkeypatch.setattr(admin_developers, "_emit_admin_action", quiet)
    who = {"id": boss_id}
    app = FastAPI()
    app.include_router(admin_developers.router)

    async def get_session():
        async with w.mk() as s:
            yield s

    async def current(db=Depends(get_db)):
        return await db.get(models.Developer, who["id"])
    app.dependency_overrides[security.get_current_developer] = current
    app.dependency_overrides[get_db] = get_session
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")

    async def anonymize(dev_id, email="me@example.org", **more):
        return await client.post(f"/api/v1/admin/developers/{dev_id}/anonymize",
                                 json={"reason": WHY, "confirm_email": email, **more})

    async def row(dev_id):
        async with w.mk() as s:
            return await s.get(models.Developer, dev_id)

    async def logged():
        async with w.mk() as s:
            return [(r.action, r.details) for r in (await s.execute(select(SecurityAuditLog))).scalars().all()]

    class Desk:
        pass
    d = Desk()
    d.w, d.boss, d.who, d.mails, d.client, d.anonymize, d.row, d.logged = w, boss_id, who, mails, client, anonymize, row, logged
    yield d
    await client.aclose()


async def test_a_closed_account_is_anonymized_at_once_and_the_reason_is_kept(desk):
    d = desk
    closed = await d.client.request("DELETE", f"/api/v1/admin/developers/{d.w.me}",
                                    json={"reason": "Closed for the test, long enough.", "confirm_email": "me@example.org"})
    assert closed.status_code == 200, closed.text
    kept = await d.row(d.w.me)
    assert (kept.name, kept.email, kept.deletion_status) == ("me", "me@example.org", None), "the delete erases nothing"

    r = await d.anonymize(d.w.me, at_once=True)
    assert r.status_code == 200 and r.json()["status"] == "anonymized", r.text
    gone = await d.row(d.w.me)
    assert gone.deletion_status == "anonymized" and gone.name != "me" and gone.email != "me@example.org"
    words = [(a, x) for a, x in await d.logged() if a == "admin.developer.anonymize_on_request"]
    assert len(words) == 1 and WHY in words[0][1]
    again = await d.anonymize(d.w.me, email=gone.email, at_once=True)
    assert again.status_code == 400 and "already anonymized" in again.text


async def test_without_at_once_the_account_waits_the_cooling_off_and_the_worker_takes_it(desk):
    d = desk
    r = await d.anonymize(d.w.me)
    assert r.status_code == 200 and r.json()["status"] == "pending_deletion", r.text
    waits = await d.row(d.w.me)
    assert waits.deletion_status == "pending_deletion" and waits.email == "me@example.org"
    assert d.mails == [("account_deletion_requested", ["me@example.org"])], "the person is told and can cancel"
    assert (await d.anonymize(d.w.me)).status_code == 409
    assert (await worker.AccountDeletionWorker()._scan_and_anonymize())["anonymized"] == 0, "not before the cooling-off is over"
    async with d.w.mk() as s:
        row = await s.get(models.Developer, d.w.me)
        row.deletion_requested_at = datetime.now(timezone.utc) - timedelta(days=ad.COOLING_OFF_DAYS, hours=1)
        await s.commit()
    assert (await worker.AccountDeletionWorker()._scan_and_anonymize())["anonymized"] == 1
    assert (await d.row(d.w.me)).deletion_status == "anonymized"


async def test_the_refusals_change_nothing(desk):
    d = desk
    wrong = await d.anonymize(d.w.me, email="other@example.org", at_once=True)
    assert wrong.status_code == 400 and "does not match" in wrong.text
    await org(d.w, d.w.me, "Acme", "acme")
    owns = await d.anonymize(d.w.me, at_once=True)
    assert owns.status_code == 409 and "Acme (acme)" in owns.text
    assert (await d.anonymize(d.boss, email="boss@example.org", at_once=True)).status_code == 400
    d.who["id"] = d.w.other
    assert (await d.anonymize(d.w.me, at_once=True)).status_code == 403
    kept = await d.row(d.w.me)
    assert (kept.name, kept.deletion_status) == ("me", None)
    assert [a for a, _ in await d.logged() if "anonymize" in a] == []


async def _slow_drain(monkeypatch, d):
    """An agent with units, and a drain that takes a moment, as the ledger's answer does."""
    await agent(d.w, 1, d.w.me, liquid="5")
    drains = []

    async def drain(agent_did, amount, deletion_id, word=None):
        drains.append(deletion_id)
        await asyncio.sleep(0.5)
        return True
    monkeypatch.setattr(ad, "_teg_drain_to_treasury", drain)
    return drains


async def test_two_calls_at_once_drain_the_account_once(desk, monkeypatch):
    d = desk
    drains = await _slow_drain(monkeypatch, d)
    a, b = await asyncio.gather(d.anonymize(d.w.me, at_once=True), d.anonymize(d.w.me, at_once=True))
    assert len(drains) == 1, drains
    assert sorted([a.status_code, b.status_code]) == [200, 400], (a.text, b.text)


async def test_the_worker_beside_an_administrators_call_drains_once(desk, monkeypatch):
    d = desk
    drains = await _slow_drain(monkeypatch, d)
    async with d.w.mk() as s:
        row = await s.get(models.Developer, d.w.me)
        row.deletion_status = "pending_deletion"
        row.deletion_requested_at = datetime.now(timezone.utc) - timedelta(days=ad.COOLING_OFF_DAYS, hours=1)
        await s.commit()
    call, cycle = await asyncio.gather(d.anonymize(d.w.me, at_once=True), worker.AccountDeletionWorker()._scan_and_anonymize())
    assert len(drains) == 1, drains
    assert (call.status_code, cycle["anonymized"]) in ((200, 0), (400, 1)), (call.text, cycle)
    assert cycle["failed"] == 0

