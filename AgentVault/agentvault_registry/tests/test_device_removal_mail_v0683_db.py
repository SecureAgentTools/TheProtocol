"""V0683 83-DY: a waiting device removal's mail and its link, and a cancel at the removal's time, on a REAL Postgres.

The DB-free half (tests/test_device_matching_removal_v0683.py, section 6) reads what the worker and the routes ask; the
queries themselves run here, against the device rows:
  * the worker that mails a waiting removal again never waits for a row another act holds (a cancel of the same removal
    in flight), and writes the new link on every unmailed row of the removal or on none;
  * a link the new mail replaced says its removal still waits, until the removal ends;
  * the mail sent again names every device of the removal, even one past the worker's limit;
  * nothing is mailed again in the last minutes before the due time;
  * a mail whose removal was cancelled or came due before it went (the first one, or one sent again), or whose link the
    worker replaced meanwhile, does not go;
  * a cancel takes only what still waits: a removal whose time has come is the worker's;
  * an admin is asked to confirm at most three account recoveries an hour (the cap's own count).
RED on f349fd167 (the order's base) and on 39efdda7c: every test here but the controls.

Skipped unless DISPUTES_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import uuid
from types import SimpleNamespace

import pytest

DB = os.environ.get("DISPUTES_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres it may wipe: set DISPUTES_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402


@pytest.fixture
async def world(monkeypatch):
    from agentvault_registry.models import Base
    from agentvault_registry.services import device_removal as dr
    import agentvault_registry.email_utils as eu
    from agentvault_registry.config import settings
    engine = create_async_engine(DB, pool_size=4)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
        # the audit trail's table (its own metadata): a write that fails there rolls the caller's session back
        from agentvault_registry.security_oauth import audit_logger as al
        values = ", ".join(f"'{e.value}'" for e in al.SecurityEventType)
        await conn.execute(text(f"CREATE TYPE security_event_type AS ENUM ({values})"))
        await conn.run_sync(al.Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    w = SimpleNamespace(maker=maker, dr=dr, mails=[], pushes=[])
    # the module's own sessions (the mail's read-again and its record) are this database's
    monkeypatch.setattr("agentvault_registry.database.AsyncSessionLocal", maker)
    monkeypatch.setattr(settings, "MAIL_DISABLED", False, raising=False)
    monkeypatch.setattr(settings, "MAIL_SERVER", "smtp.example.test", raising=False)

    async def send(**k):
        w.mails.append(k)
        return True

    async def address(dev_id):
        return "owner@example.test"

    async def notify(key, people, **k):
        w.pushes.append((key, tuple(people)))
        return 1

    async def cue(*a, **k):
        return None
    monkeypatch.setattr(eu, "send_themed_email", send)
    monkeypatch.setattr(dr, "_account_address", address)
    monkeypatch.setattr("agentvault_registry.background_tasks.push_notify.notify", notify)
    monkeypatch.setattr("agentvault_registry.routers.websocket.manager.broadcast", cue)
    yield w
    await _sends_done()
    await engine.dispose()


async def _sends_done():
    """Every notice the module left running (push_notify.spawn_notice holds each one), to its end."""
    import agentvault_registry.background_tasks.push_notify as pn
    while pn._NOTICE_TASKS:
        await asyncio.gather(*list(pn._NOTICE_TASKS), return_exceptions=True)


def _iso(t):
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


async def _seed(w, *, due_in=20 * 3600, labels=("Phone A", "Tablet B"), token="link-one-0123456789abcdef",
                retry_in=-60):
    """An account with one device row per label, every row marked with one waiting removal whose mail has not gone out
    (its retry time `retry_in` seconds from now) and whose link is `token`."""
    from agentvault_registry.models import DevicePushRegistration, Developer
    now = dt.datetime.now(dt.timezone.utc)
    rid = f"drm_{uuid.uuid4().hex[:16]}"
    removal = {"id": rid, "kind": "revoke_key", "via": "totp", "by": 0, "requested_at": _iso(now - dt.timedelta(hours=1)),
               "due_at": _iso(now + dt.timedelta(seconds=due_in)), "cancel_hash": w.dr.link_hash(token),
               "mail_tries": 1, "mail_retry_at": _iso(now + dt.timedelta(seconds=retry_in))}
    async with w.maker() as s:
        tag = uuid.uuid4().hex[:8]
        dev = Developer(name=f"owner-{tag}", email=f"o{tag}@test.local", hashed_password="x", is_verified=True)
        s.add(dev)
        await s.flush()
        rows = []
        for label in labels:
            row = DevicePushRegistration(developer_id=dev.id, platform="android", rail="ntfy", target=f"t-{uuid.uuid4().hex}",
                                         label=label, webauthn_public_key="cose-key", prefs={"removal": removal})
            s.add(row)
            rows.append(row)
        await s.commit()
        return SimpleNamespace(dev_id=dev.id, rid=rid, ids=[r.id for r in rows], removal=removal, token=token)


async def _removals(w, ids):
    async with w.maker() as s:
        got = (await s.execute(text("SELECT id, prefs -> 'removal' FROM device_push_registrations WHERE id = ANY(:i) "
                                    "ORDER BY id"), {"i": list(ids)})).all()
    return [r[1] if not isinstance(r[1], str) else json.loads(r[1]) for r in got]


def _link_of(mail):
    return mail["context"]["cta_url"].split("token=", 1)[1]


async def _press(w, token):
    """The mail link's route, past its rate limiter's decoration, as a press of the mail's button."""
    from starlette.requests import Request
    from starlette.responses import Response
    from agentvault_registry.routers import liability as L

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}
    request = Request({"type": "http", "method": "POST", "path": "/api/v1/liability/device-removals/cancel-with-link",
                       "headers": [], "query_string": b"", "client": ("198.51.100.50", 1234),
                       "server": ("localhost", 8000), "scheme": "http"}, receive)
    route = getattr(L.cancel_device_removal_with_link, "__wrapped__", L.cancel_device_removal_with_link)
    async with w.maker() as s:
        return await route(request=request, response=Response(), body=L.RemovalLinkCancelIn(token=token), db=s)


async def test_the_resend_never_waits_for_a_row_a_cancel_holds_and_writes_the_removal_whole(world):
    w = world
    seed = await _seed(w)
    async with w.maker() as holder:
        # a cancel of the same removal in flight holds the second row
        await holder.execute(text("SELECT id FROM device_push_registrations WHERE id = :i FOR UPDATE"),
                             {"i": seed.ids[1]})
        async with w.maker() as s:
            out = await asyncio.wait_for(w.dr.resend_unmailed(s), timeout=5)
        await _sends_done()
        assert out == [] and not w.mails, out
        assert [r["cancel_hash"] for r in await _removals(w, seed.ids)] == [w.dr.link_hash(seed.token)] * 2
        await holder.rollback()
    # control: once nothing else holds a row, the whole removal takes one new link, and its mail goes
    async with w.maker() as s:
        out = await asyncio.wait_for(w.dr.resend_unmailed(s), timeout=5)
    await _sends_done()
    assert out == [{"developer_id": seed.dev_id, "removal_id": seed.rid, "outcome": "queued"}], out
    (mail,) = w.mails
    after = await _removals(w, seed.ids)
    assert {r["cancel_hash"] for r in after} == {w.dr.link_hash(_link_of(mail))}
    assert all(r["mail_tries"] == 2 and r.get("mailed_at") for r in after), after


async def test_a_link_the_new_mail_replaced_says_its_removal_still_waits(world, monkeypatch):
    w = world
    monkeypatch.setattr(w.dr, "announce", lambda *a, **k: None)
    seed = await _seed(w)
    async with w.maker() as s:
        await w.dr.resend_unmailed(s)
    await _sends_done()
    newest = _link_of(w.mails[0])
    stored = await _removals(w, seed.ids)
    assert all(r.get("replaced_hashes") == [w.dr.link_hash(seed.token)] for r in stored), stored
    with pytest.raises(HTTPException) as e:
        await _press(w, seed.token)
    assert e.value.detail["error"] == "removal_link_replaced", e.value.detail
    with pytest.raises(HTTPException) as e:
        await _press(w, "never-sent-0123456789abcdef")
    assert e.value.detail["error"] == "removal_link_spent", "control: a link nobody sent"
    done = await _press(w, newest)
    assert done["cancelled"] is True and sorted(done["devices"]) == ["Phone A", "Tablet B"]
    with pytest.raises(HTTPException) as e:
        await _press(w, seed.token)
    assert e.value.detail["error"] == "removal_link_spent", "a replaced link of a removal that ended says it ended"


async def test_control_a_try_without_an_address_keeps_the_link_and_replaces_nothing(world, monkeypatch):
    w = world

    async def nobody(dev_id):
        return None
    monkeypatch.setattr(w.dr, "_account_address", nobody)
    seed = await _seed(w, labels=("Phone A",))
    async with w.maker() as s:
        out = await w.dr.resend_unmailed(s)
    assert [o["outcome"] for o in out] == ["no_address"]
    (r,) = await _removals(w, seed.ids)
    assert r["cancel_hash"] == w.dr.link_hash(seed.token) and not r.get("replaced_hashes") and r["mail_tries"] == 2


async def test_the_mail_sent_again_names_every_device_even_past_the_workers_limit(world):
    w = world
    seed = await _seed(w)
    async with w.maker() as s:
        out = await w.dr.resend_unmailed(s, limit=1)
    await _sends_done()
    assert [o["removal_id"] for o in out] == [seed.rid]
    (mail,) = w.mails
    said = json.dumps(mail["context"])
    assert "Phone A" in said and "Tablet B" in said, said
    assert {r["cancel_hash"] for r in await _removals(w, seed.ids)} == {w.dr.link_hash(_link_of(mail))}


async def test_nothing_is_mailed_again_in_the_last_minutes_before_the_due_time(world):
    w = world
    soon = await _seed(w, due_in=5 * 60, labels=("Phone A",), token="link-soon-0123456789abcdef")
    later = await _seed(w, due_in=2 * 3600, labels=("Phone C",), token="link-late-0123456789abcdef")
    async with w.maker() as s:
        out = await w.dr.resend_unmailed(s)
    await _sends_done()
    assert [o["removal_id"] for o in out] == [later.rid], "control: a removal two hours away is mailed again"
    (r,) = await _removals(w, soon.ids)
    assert r["mail_tries"] == 1 and r["cancel_hash"] == w.dr.link_hash(soon.token)


async def test_a_mail_sent_again_for_a_removal_cancelled_after_its_new_link_was_kept_does_not_go(world):
    w = world
    seed = await _seed(w)
    async with w.maker() as s:
        real_commit = s.commit

        async def commit_then_cancel():
            await real_commit()
            async with w.maker() as other:          # an enrolled device cancels it right after the worker's commit
                assert [c["device_id"] for c in await w.dr.cancel(other, seed.dev_id, seed.rid)] == seed.ids
                await other.commit()
        s.commit = commit_then_cancel
        await w.dr.resend_unmailed(s)
    await _sends_done()
    assert not w.mails


async def test_the_first_mail_of_a_removal_cancelled_before_it_went_does_not_go(world):
    w = world
    seed = await _seed(w, retry_in=600)
    removal = {**seed.removal, "_link": seed.token}
    async with w.maker() as s:
        await w.dr.cancel(s, seed.dev_id, seed.rid)
        await s.commit()
    w.dr.announce_waiting(seed.dev_id, removal, ["Phone A", "Tablet B"])
    await _sends_done()
    assert not w.mails and w.pushes, "the push and the feed still go"


async def test_a_first_mail_whose_link_the_worker_replaced_meanwhile_does_not_go(world):
    w = world
    seed = await _seed(w)
    async with w.maker() as s:
        await w.dr.resend_unmailed(s)       # the worker's mail and its new link go first
    await _sends_done()
    assert len(w.mails) == 1
    w.dr.announce_waiting(seed.dev_id, {**seed.removal, "_link": seed.token}, ["Phone A", "Tablet B"])
    await _sends_done()
    assert len(w.mails) == 1, "the first mail, late, carries a link that cancels nothing now"


async def test_the_mail_of_a_removal_whose_time_has_come_does_not_go(world):
    w = world
    seed = await _seed(w, due_in=-60, retry_in=600)      # due, not yet carried out by the worker
    w.dr.announce_waiting(seed.dev_id, {**seed.removal, "_link": seed.token}, ["Phone A", "Tablet B"])
    await _sends_done()
    assert not w.mails


async def test_control_the_first_mail_of_a_waiting_removal_goes_with_its_link(world):
    w = world
    seed = await _seed(w, retry_in=600)
    w.dr.announce_waiting(seed.dev_id, {**seed.removal, "_link": seed.token}, ["Phone A", "Tablet B"])
    await _sends_done()
    (mail,) = w.mails
    assert _link_of(mail) == seed.token and "Phone A" in json.dumps(mail["context"])
    assert all(r.get("mailed_at") for r in await _removals(w, seed.ids))


async def test_a_cancel_takes_only_what_still_waits(world):
    w = world
    due = await _seed(w, due_in=-60, labels=("Phone A",), token="link-due-0123456789abcdef")
    waits = await _seed(w, labels=("Phone C",), token="link-wait-0123456789abcdef")
    async with w.maker() as s:
        assert await w.dr.cancel(s, due.dev_id, due.rid) == []
        kept = await w.dr.cancel(s, waits.dev_id, waits.rid)
        await s.commit()
    assert [k["device_id"] for k in kept] == waits.ids, "control: a removal that still waits is cancelled"
    (r,) = await _removals(w, due.ids)
    assert r is not None and r["id"] == due.rid, "a removal whose time has come stays for the worker"
    assert await _removals(w, waits.ids) == [None]


async def _prompt(w, dev_id, action_type, *, status="pending", minutes_ago=1):
    """A prompt the account received `minutes_ago` minutes ago (each with its own target)."""
    from agentvault_registry.models import LiabilityChallenge
    now = dt.datetime.now(dt.timezone.utc)
    async with w.maker() as s:
        s.add(LiabilityChallenge(id=f"lch_{uuid.uuid4().hex}", mandate_id=None, developer_id=dev_id,
                                 action_type=action_type, action_ref=f"account:{uuid.uuid4().hex[:8]}",
                                 facts={"action": "Recover an account"}, nonce="0" * 32,
                                 challenge_hash=uuid.uuid4().hex * 2, status=status,
                                 expires_at=now + dt.timedelta(minutes=2),
                                 created_at=now - dt.timedelta(minutes=minutes_ago)))
        await s.commit()


async def test_an_admin_is_asked_to_confirm_at_most_three_account_recoveries_an_hour(world):
    """The recovery's prompts go to the admin who asks, whatever account they recover: three in the last hour, of any
    status (a lapsed or spent one counts), and the fourth ask is refused with the recovery's own words."""
    from agentvault_registry.services import device_enrollment as de
    w = world
    admin = (await _seed(w)).dev_id
    other = (await _seed(w)).dev_id
    for status in ("consumed", "expired"):
        await _prompt(w, admin, w.dr.RECOVERY_ACTION, status=status)
    await _prompt(w, admin, w.dr.RECOVERY_ACTION, minutes_ago=61)          # older than the hour: not counted
    await _prompt(w, admin, de.REMOVE_ACTION)                              # another kind of prompt: not counted
    async with w.maker() as s:
        await de.prompt_cap(s, SimpleNamespace(id=admin), w.dr.RECOVERY_ACTION)      # two in the hour: it goes on
    await _prompt(w, admin, w.dr.RECOVERY_ACTION)
    async with w.maker() as s:
        with pytest.raises(HTTPException) as e:
            await de.prompt_cap(s, SimpleNamespace(id=admin), w.dr.RECOVERY_ACTION)
    # V0684 84-DA: the refusal names when a new one can be asked (the oldest counted prompt, a minute old, leaves the
    # hour in about 59 minutes)
    assert e.value.status_code == 429 and set(e.value.headers) == {"Retry-After"}
    assert 59 * 60 - 30 <= int(e.value.headers["Retry-After"]) <= 59 * 60, e.value.headers
    assert "confirm 3 account recoveries" in e.value.detail, e.value.detail
    async with w.maker() as s:                      # control: another admin's count is its own
        await de.prompt_cap(s, SimpleNamespace(id=other), w.dr.RECOVERY_ACTION)
