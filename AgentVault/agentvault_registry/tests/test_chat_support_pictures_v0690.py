"""V0690 90-CT (C19): pictures in a support thread, for the two sides only.

The two sides are the person who filed the ticket and the support desk (accounts with admin_support). The person sends a
picture from the thread, the desk from the ticket. A picture is a media line of the ticket's thread that names the ticket
message it belongs to, so both ticket pages show it under that message. Nobody else reads it: not another person, not an
agent, not an account without the desk's flag, and not through another ticket's address.

Through the real chat and support routers over real (SQLite) rows.
"""
from __future__ import annotations

import datetime
import sys
import types

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text as sa_text

from agentvault_registry import models, security
from agentvault_registry.background_tasks import leader
from agentvault_registry.database import get_db
from agentvault_registry.routers import chat as chat_router
from agentvault_registry.routers import support as support_router
from agentvault_registry.services import chat_media, chat_support
from agentvault_registry.services import chat_service as cs
from tests._sqlite_db import sqlite_db

OWNER, OTHER, DESK, PLAINADMIN = 6, 7, 8, 9
AGENT = "did:theprotocol:eu.test:mine"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
PNG2 = b"\x89PNG\r\n\x1a\n" + b"\x01" * 40
JPG = b"\xff\xd8\xff" + b"\x02" * 30


@pytest.fixture()
def env(monkeypatch, tmp_path):
    async def _no_redis():
        return None
    monkeypatch.setattr(leader, "get_redis", _no_redis)
    ws = types.ModuleType("agentvault_registry.routers.websocket")

    class _Mgr:
        async def broadcast_to_subscribers(self, *a, **k):
            return None

        async def wake_chat(self, keys):
            return None

        async def is_present(self, dev_id):
            return False
    ws.manager = _Mgr()
    monkeypatch.setitem(sys.modules, ws.__name__, ws)

    async def _open(*a, **k):
        return True
    monkeypatch.setattr(cs, "_rate_gate", _open)

    async def _names(db_, keys):
        return {k: k[-12:] for k in keys}
    monkeypatch.setattr(cs, "display_names", _names)

    async def _quota(db_, key):                              # its SQL is PostgreSQL's; the quota has its own tests
        return 0, 0
    monkeypatch.setattr(chat_media, "_quota_used", _quota)
    monkeypatch.setattr(chat_media, "DATA_ROOT", tmp_path)

    async def _quiet(*a, **k):
        return 0
    for name in ("_notify_desk", "_send_ticket_notification", "_emit_support_event"):
        monkeypatch.setattr(support_router, name, _quiet)

    db = sqlite_db(models.Developer, models.Organization, models.OrganizationLogo, models.OrganizationMember,
                   models.Agent, models.AgentCard, models.Conversation, models.ConversationParticipant,
                   models.ChatMessage, models.ChatBoardRevision, models.ChatBlock, models.ChatCardUpdate, models.ChatReaction,
                   models.DeveloperPref, models.ChatFederationOutbox, models.PeerRegistry, models.ChatRoomLogo,
                   models.SupportTicket, models.SupportMessage, models.SupportReviewGrant)
    s = db.sync
    s.connection().connection.driver_connection.create_function(
        "now", 0, lambda: datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f"))
    s.execute(sa_text("CREATE TABLE chat_attachments (id TEXT PRIMARY KEY, conversation_id TEXT, uploader_key TEXT, "
                      "filename TEXT, mime TEXT, bytes INTEGER, sha256 TEXT, storage_path TEXT, deleted_at TEXT, "
                      "UNIQUE (conversation_id, sha256))"))
    people = {OWNER: dict(), OTHER: dict(), DESK: dict(admin_support=True), PLAINADMIN: dict(admin_platform=True)}
    for i, flags in people.items():
        s.add(models.Developer(id=i, name=f"dev{i}", email=f"d{i}@example.test", hashed_password="x", **flags))
    s.flush()
    s.add(models.Agent(did=AGENT, client_id="c1", hashed_client_secret="x", creator_developer_id=OWNER, status="active"))
    for tid, dev, subject in ((1, OWNER, "the button does nothing"), (2, OTHER, "another one")):
        s.add(models.SupportTicket(id=tid, developer_id=dev, subject=subject, category="bug", status="open", priority="normal"))
    s.commit()

    app = FastAPI()
    app.include_router(chat_router.router)
    app.include_router(support_router.router)

    async def _db():
        yield db
    app.dependency_overrides[get_db] = _db
    who = {"as": ("developer", OWNER)}

    def person():
        kind, ident = who["as"]
        assert kind == "developer"
        return db.sync.get(models.Developer, ident)

    def caller():
        kind, ident = who["as"]
        if kind == "developer":
            dev = db.sync.get(models.Developer, ident)
            return {"kind": "developer", "developer_id": ident, "developer": dev}
        return {"kind": "agent", "agent_did": ident, "agent": types.SimpleNamespace(name="mine")}
    for dep in (security.get_current_actor_for_read, security.get_current_actor_for_read_or_key):
        app.dependency_overrides[dep] = caller
    app.dependency_overrides[security.get_current_developer] = person
    monkeypatch.setattr(security, "api_key_grants_admin", lambda: True)
    monkeypatch.setattr(security, "admin_second_factor_ok", lambda dev: True)
    from agentvault_registry import opa_shadow

    async def _as_python_decides(_path, _input, python_allow, **k):    # the policy mirror: not under test here
        return python_allow
    monkeypatch.setattr(opa_shadow, "shadow_check", _as_python_decides)
    return types.SimpleNamespace(app=app, db=db, who=who, path=tmp_path)


async def call(env, method, path, who=OWNER, **kw):
    env.who["as"] = ("developer", who) if isinstance(who, int) else ("agent", who)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app), base_url="http://t", timeout=30) as c:
        return await c.request(method, path, **kw)


async def thread(env, ticket_id=1) -> str:
    """The ticket's thread, as the first reply makes it."""
    conv = await chat_support.ensure_thread(env.db, env.db.sync.get(models.SupportTicket, ticket_id))
    await env.db.commit()
    return conv.id


async def upload(env, conv, data, name="shot.png", mime="image/png", who=OWNER):
    r = await call(env, "POST", f"/api/v1/chat/conversations/{conv}/attachments", who=who, files={"file": (name, data, mime)})
    assert r.status_code == 201, r.text
    return r.json()["attachment_id"]


async def messages(env, ticket_id=1, who=OWNER, admin=False):
    path = f"/api/v1/admin/support/tickets/{ticket_id}" if admin else f"/api/v1/support/tickets/{ticket_id}"
    r = await call(env, "GET", path, who=who)
    assert r.status_code == 200, r.text
    return r.json()["messages"]


async def lines(env, conv):
    r = await call(env, "GET", f"/api/v1/chat/conversations/{conv}/messages")
    assert r.status_code == 200, r.text
    return r.json()["messages"]


def count(env, table="support_messages"):
    return env.db.sync.execute(sa_text(f"SELECT count(*) FROM {table}")).scalar()


async def test_the_person_sends_a_picture_and_the_desk_sees_it_under_the_message(env):
    conv = await thread(env)
    aid = await upload(env, conv, PNG)
    r = await call(env, "POST", f"/api/v1/chat/conversations/{conv}/support-reply",
                   json={"text": "this is what I see", "attachment_ids": [aid]})
    assert r.status_code == 201, r.text
    for admin, who in ((False, OWNER), (True, DESK)):
        msg = (await messages(env, who=who, admin=admin))[-1]
        assert msg["message"] == "this is what I see" and msg["sender_type"] == "user"
        assert msg["pictures"] == [{"attachment_id": aid, "name": "shot.png", "mime": "image/png", "bytes": len(PNG)}], msg
    cards = [m for m in await lines(env, conv) if m["kind"] == "card"]
    assert [(m["card"]["data"]["attachment_id"], m["sender_ptype"]) for m in cards] == [(aid, "developer")]
    got = await call(env, "GET", f"/api/v1/admin/support/tickets/1/pictures/{aid}", who=DESK)
    assert got.status_code == 200 and got.content == PNG, got.text
    assert got.headers["x-content-type-options"] == "nosniff" and "sandbox" in got.headers["content-security-policy"]
    assert got.headers["content-type"] == "application/octet-stream"


async def test_a_picture_with_no_words_is_named_on_the_ticket(env):
    conv = await thread(env)
    a, b = await upload(env, conv, PNG, "one.png"), await upload(env, conv, JPG, "two.jpg", "image/jpeg")
    r = await call(env, "POST", f"/api/v1/chat/conversations/{conv}/support-reply", json={"attachment_ids": [a, b, a]})
    assert r.status_code == 201, r.text
    msg = (await messages(env))[-1]
    assert msg["message"] == "Pictures: one.png, two.jpg" and [p["name"] for p in msg["pictures"]] == ["one.png", "two.jpg"]
    assert len([m for m in await lines(env, conv) if m["kind"] == "card"]) == 2


async def test_the_desk_sends_a_picture_and_the_person_reads_it(env):
    conv = await thread(env)
    r = await call(env, "POST", "/api/v1/admin/support/tickets/1/pictures", who=DESK,
                   files={"file": ("here.png", PNG2, "image/png")})
    assert r.status_code == 201, r.text
    aid = r.json()["attachment_id"]
    assert r.json() == {"attachment_id": aid, "name": "here.png", "mime": "image/png", "bytes": len(PNG2)}
    r = await call(env, "POST", "/api/v1/admin/support/tickets/1/reply", who=DESK,
                   json={"message": "press here", "attachment_ids": [aid]})
    assert r.status_code == 200, r.text
    assert r.json()["messages"][-1]["pictures"][0]["attachment_id"] == aid
    card = [m for m in await lines(env, conv) if m["kind"] == "card"][-1]
    assert card["sender_ptype"] == "system" and card["card"]["data"]["attachment_id"] == aid
    got = await call(env, "GET", f"/api/v1/chat/attachments/{aid}")
    assert got.status_code == 200 and got.content == PNG2


async def test_the_answer_to_a_reply_holds_that_reply(env):
    """The desk view shows the answer as the thread, so it has to be read again after the write, not the list from before."""
    await thread(env)
    for who, path, words in ((DESK, "/api/v1/admin/support/tickets/1/reply", "hello"),
                             (OWNER, "/api/v1/support/tickets/1/reply", "hi back")):
        r = await call(env, "POST", path, who=who, json={"message": words})
        assert r.status_code == 200, r.text
        assert [m["message"] for m in r.json()["messages"]][-1:] == [words], (who, r.json()["messages"])
    r = await call(env, "POST", "/api/v1/admin/support/tickets/1/status", who=DESK,
                   json={"status": "resolved", "message": "done"})
    assert r.status_code == 200 and r.json()["messages"][-1]["message"] == "done", r.text


async def test_a_reply_without_pictures_is_as_before(env):
    conv = await thread(env)
    r = await call(env, "POST", f"/api/v1/chat/conversations/{conv}/support-reply", json={"text": "just words"})
    assert r.status_code == 201, r.text
    assert (await messages(env))[-1]["pictures"] == [] and not [m for m in await lines(env, conv) if m["kind"] == "card"]
    r = await call(env, "POST", f"/api/v1/chat/conversations/{conv}/support-reply", json={"text": "  "})
    assert r.status_code == 422, r.text
    r = await call(env, "POST", "/api/v1/admin/support/tickets/1/reply", who=DESK, json={"message": ""})
    assert r.status_code == 422, r.text


@pytest.mark.parametrize("data,name,mime", [(b"just text", "notes.txt", "text/plain"),
                                            (b"%PDF-1.4\n" + b"x" * 20, "a.pdf", "application/pdf")])
async def test_only_pictures(env, data, name, mime):
    conv = await thread(env)
    aid = await upload(env, conv, data, name, mime)
    before = count(env), count(env, "chat_messages")
    r = await call(env, "POST", f"/api/v1/chat/conversations/{conv}/support-reply", json={"text": "x", "attachment_ids": [aid]})
    assert r.status_code == 400 and "pictures only" in r.text, r.text
    r = await call(env, "POST", "/api/v1/admin/support/tickets/1/pictures", who=DESK, files={"file": (name, data, mime)})
    assert r.status_code == 400 and "pictures only" in r.text, r.text
    assert (count(env), count(env, "chat_messages")) == before


async def test_a_picture_of_another_thread_is_not_taken_and_nothing_is_written(env):
    conv, other = await thread(env), await thread(env, 2)
    theirs = await upload(env, other, PNG, who=OTHER)
    before = count(env), count(env, "chat_messages")
    r = await call(env, "POST", f"/api/v1/chat/conversations/{conv}/support-reply", json={"text": "x", "attachment_ids": [theirs]})
    assert r.status_code == 404, r.text
    r = await call(env, "POST", "/api/v1/admin/support/tickets/1/reply", who=DESK, json={"message": "x", "attachment_ids": [theirs]})
    assert r.status_code == 404, r.text
    assert (count(env), count(env, "chat_messages")) == before


async def test_nobody_but_the_two_sides_reads_a_picture(env):
    conv = await thread(env)
    aid = await upload(env, conv, PNG)
    r = await call(env, "POST", f"/api/v1/chat/conversations/{conv}/support-reply", json={"attachment_ids": [aid]})
    assert r.status_code == 201, r.text
    for who in (OTHER, DESK, PLAINADMIN, AGENT):            # the chat's own door: participants only (the desk has its own)
        r = await call(env, "GET", f"/api/v1/chat/attachments/{aid}", who=who)
        assert r.status_code == 403, (who, r.status_code)
    for who in (OWNER, OTHER, PLAINADMIN):                  # the desk's door: the flag
        r = await call(env, "GET", f"/api/v1/admin/support/tickets/1/pictures/{aid}", who=who)
        assert r.status_code == 403, (who, r.status_code)
    r = await call(env, "GET", f"/api/v1/admin/support/tickets/2/pictures/{aid}", who=DESK)       # another ticket's address
    assert r.status_code == 404, r.text
    for who in (OTHER, PLAINADMIN):
        r = await call(env, "GET", "/api/v1/support/tickets/1", who=who)
        assert r.status_code in (403, 404) and "shot.png" not in r.text, (who, r.status_code)
    for who in (OTHER, AGENT):                              # and nobody else writes into the thread
        r = await call(env, "POST", f"/api/v1/chat/conversations/{conv}/support-reply", who=who, json={"text": "x"})
        assert r.status_code in (403, 404), (who, r.status_code)
        r = await call(env, "POST", f"/api/v1/chat/conversations/{conv}/attachments", who=who,
                       files={"file": ("s.png", PNG, "image/png")})
        assert r.status_code == 403, (who, r.status_code)


async def test_a_desk_picture_that_was_never_sent_is_not_served(env):
    await thread(env)
    r = await call(env, "POST", "/api/v1/admin/support/tickets/1/pictures", who=DESK, files={"file": ("h.png", PNG, "image/png")})
    r = await call(env, "GET", f"/api/v1/admin/support/tickets/1/pictures/{r.json()['attachment_id']}", who=DESK)
    assert r.status_code == 404, r.text


async def test_a_picture_that_was_removed_is_gone_from_both_sides(env):
    conv = await thread(env)
    aid = await upload(env, conv, PNG)
    await call(env, "POST", f"/api/v1/chat/conversations/{conv}/support-reply", json={"text": "see", "attachment_ids": [aid]})
    assert await chat_media.tombstone(env.db, aid)
    assert (await messages(env))[-1]["pictures"] == []
    r = await call(env, "GET", f"/api/v1/admin/support/tickets/1/pictures/{aid}", who=DESK)
    assert r.status_code == 404, r.text
