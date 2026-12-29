"""90-ER: erasing a line leaves its words nowhere on this registry, on a real Postgres built by the migrations.

Lines are written by the service's own functions (posted, edited twice, naming somebody, with a file, answered, pinned,
queued for a registry that reaches the room, noticed, delivered to a webhook, sent through a tool). Then they are erased,
and EVERY text and json column of EVERY table, and the upload folder, are searched for a word that stands nowhere else.
The same search before the erase has to find the word in the places it is expected in, or an empty result would say
nothing.
Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://..., its name starting test_).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import os
import subprocess
import sys
import traceback
import uuid
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse

import httpx
import pytest
from fastapi import FastAPI

PG = os.environ.get("FIRMS_TEST_DB")
if not PG:
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import database, models, security  # noqa: E402
from agentvault_registry.background_tasks import push_notify  # noqa: E402
from agentvault_registry.mcp import auth_bridge, tools_agent as ta  # noqa: E402
from agentvault_registry.database import get_db  # noqa: E402
from agentvault_registry.errors import register_error_handlers  # noqa: E402
from agentvault_registry.routers import chat as chat_routes  # noqa: E402
from agentvault_registry.mcp import audit  # noqa: E402
from agentvault_registry.mcp.auth_bridge import safe_exception_text  # noqa: E402
from agentvault_registry.services import chat_erase, chat_federation as fed, chat_media  # noqa: E402
from agentvault_registry.services import chat_service as cs  # noqa: E402
from agentvault_registry.services.webhook_service import WebhookService  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
WORD = "zyxmarker"
FAR = "https://far.example:8443"
AGENT = "did:theprotocol:sbx.example:erase-90er"
NOW = dt.datetime.now(dt.timezone.utc)
ANN = cs.Actor("developer", developer_id=1, display_name="Ann", sent_with="session")
BO = cs.Actor("developer", developer_id=2, display_name="Bo", sent_with="session")
ADA = cs.Actor("developer", developer_id=3, display_name="Ada", sent_with="session")      # an administrator, in no room
BOT = cs.Actor("agent", agent_did=AGENT, display_name="Bot", sent_with="agent")


@pytest.fixture()
async def maker(monkeypatch, tmp_path):
    assert urlparse(PG.replace("+asyncpg", "")).path.lstrip("/").startswith("test_"), "not a throwaway database"
    assert database.engine.sync_engine.hide_parameters, "the registry's own engine prints a failed statement's values"
    engine = create_async_engine(PG, hide_parameters=True)
    database.keep_values_out_of_errors(engine)
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
    built = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT, capture_output=True, text=True,
                           env={**os.environ, "DATABASE_URL": PG}, timeout=300)
    assert built.returncode == 0, built.stderr[-2000:]
    m = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(database, "AsyncSessionLocal", m)
    monkeypatch.setattr(chat_media, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(cs, "deliver", lambda *a, **k: None)
    monkeypatch.setattr(fed, "wake_after_commit", lambda db: None)
    monkeypatch.setattr(fed, "self_base_url", lambda: "https://here.example:8443")
    async with m() as db:
        for i, name, admin in ((1, "Ann", False), (2, "Bo", False), (3, "Ada", True)):
            db.add(models.Developer(id=i, name=name, email=f"{name.lower()}@example.invalid", hashed_password="x", handle=name.lower(),
                                    is_verified=True, is_admin=admin, created_at=NOW, updated_at=NOW))
        db.add(models.Agent(did=AGENT, client_id="c-90er", hashed_client_secret="x", creator_developer_id=2, status="active"))
        db.add(models.Conversation(id="room-90er", kind="room", title="Release work", created_by_ptype="developer",
                                   created_by_id="1", last_seq=0))
        await db.flush()
        for pid, extra in (("p-ann", dict(ptype="developer", developer_id=1, role="owner")),
                           ("p-bo", dict(ptype="developer", developer_id=2, role="member")),
                           ("p-bot", dict(ptype="agent", agent_did=AGENT, role="member")),
                           ("p-far", dict(ptype="remote", remote_key=f"far@{FAR}", role="member"))):
            db.add(models.ConversationParticipant(id=pid, conversation_id="room-90er", state="active", **extra))
        await db.commit()
    yield m
    await engine.dispose()


async def _found(maker, folder):
    """Every table that holds the word in any text or json column, and "files" when the upload folder does."""
    async with maker() as db:
        columns = (await db.execute(text(
            "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'public' "
            "AND data_type IN ('text', 'character varying', 'character', 'json', 'jsonb', 'ARRAY')"))).all()
        assert len(columns) > 500, len(columns)          # the search saw the whole schema
        found = set()
        for table, column in columns:
            if (await db.execute(text(f'SELECT 1 FROM "{table}" WHERE CAST("{column}" AS text) LIKE :w LIMIT 1'),
                                 {"w": f"%{WORD}%"})).first():
                found.add(table)
    if any(WORD.encode() in p.read_bytes() or WORD in p.name for p in folder.rglob("*") if p.is_file()):
        found.add("files")
    return found


async def _say(maker, actor, body, *, kind="text", card=None, reply_to=None):
    async with maker() as db:
        conv = await cs._get_conversation(db, "room-90er")
        row = await cs._my_row(db, conv.id, actor)
        msg, _ = await cs.insert_message(db, conv, row, actor, kind, body, card, str(uuid.uuid4()), reply_to,
                                         before_commit=lambda m: fed.enqueue_delivery(db, conv, m, actor.display_name))
        return msg.id


async def _write_the_line(maker, folder):
    """A line of Bo's, edited twice, naming Ann, answered, pinned, noticed, in a webhook delivery and sent by a tool."""
    mid = await _say(maker, BO, f"@Ann the first {WORD} words")
    for n in (2, 3):
        async with maker() as db:
            await cs.edit_message(db, "room-90er", mid, BO, f"@Ann the {n}. {WORD} words")
    await _say(maker, ANN, "seen", reply_to=mid)
    async with maker() as db:
        await cs.pin_message(db, "room-90er", mid, ANN)
        preview = (await db.get(models.ChatMessage, mid)).body[:cs.PREVIEW_LEN]
        await db.execute(text("INSERT INTO notification_feed (developer_id, type_key, title, body) VALUES (1, 'chat.message', 'Bo', :b)"),
                         {"b": preview})
        await db.execute(text("INSERT INTO notification_log (developer_id, type_key, channel, outcome, title, message) "
                              "VALUES (1, 'chat.message', 'push', 'sent', 'Bo', :b)"), {"b": f"@Ann the first {WORD} words"})
        hook = models.DeveloperWebhook(id=str(uuid.uuid4()), developer_id=1, url="https://hooks.example/x", events=["chat.message.received"],
                              secret="s", is_active=True, created_at=NOW, updated_at=NOW)
        db.add(hook)
        await db.flush()
        db.add(models.WebhookDelivery(id=str(uuid.uuid4()), webhook_id=hook.id, event_type="chat.message.received",
                                      payload={"event": "chat.message.received", "data": {"conversation_id": "room-90er",
                                               "message": {"id": mid, "body": preview, "mentions": [{"token": WORD}]}}},
                                      response_body=f"got {preview}", delivered_at=NOW))
        down = models.DeveloperWebhook(id=str(uuid.uuid4()), developer_id=2, url="https://down.example/x", events=["chat.message.received"],
                                       secret="s", is_active=True, created_at=NOW, updated_at=NOW)
        db.add(down)
        await db.flush()                       # one that is down: its delivery waits for a retry, with the whole line
        db.add(models.WebhookDelivery(id=str(uuid.uuid4()), webhook_id=down.id, event_type="chat.message.received",
                                      payload={"event": "chat.message.received", "data": {"message": {"id": mid, "body": preview}}},
                                      error_message=f"refused: {preview}"))
        await db.commit()
    await audit._write_audit_row(tool_name="theprotocol_sendChatMessage", arguments={"conversation_id": "room-90er", "body": preview},
                                 auth_ctx=None, outcome="success", result_or_error={"content": [], "isError": False,
                                 "structuredContent": {"id": mid, "body": preview}}, latency_ms=1.0, actor_ip=None,
                                 user_agent=None, request_id="r", is_admin_server=False)
    # and read once through a tool by an agent: the record of that call would hold every line it was answered
    await audit._write_audit_row(tool_name="theprotocol_readThread", arguments={"conversation_id": "room-90er"}, auth_ctx=None,
                                 outcome="success", result_or_error={"content": [], "isError": False, "structuredContent":
                                 {"messages": [{"id": mid, "body": preview, "mentions": [{"token": preview}]}]}}, latency_ms=1.0,
                                 actor_ip=None, user_agent=None, request_id="r2", is_admin_server=False)
    return mid


async def _write_the_file(maker):
    """A shared text file of Bo's: its bytes, its name and its first lines."""
    async with maker() as db:
        stored = await chat_media.store(db, conversation_id="room-90er", uploader_key=BO.key, data=f"{WORD} in the file\n".encode(),
                                        filename=f"{WORD}.txt", declared_mime="text/plain", thread_state="active")
    card = {"v": 1, "type": "media", "data": {"attachment_id": stored["attachment_id"], "name": f"{WORD}.txt",
                                             "mime": "text/plain", "bytes": stored["bytes"], "preview": f"{WORD} in the file"}}
    return await _say(maker, BO, None, kind="card", card=card)


async def _erase(maker, actor, mid, reason="secret", **kw):
    async with maker() as db:
        msg, _ = await chat_erase.erase_message(db, "room-90er", mid, actor, reason, **kw)
        return msg


async def _refused_insert(maker, **other):
    """An insert of a line the database refuses; returns everything a logger would print of the error."""
    row = dict(id="bad-" + uuid.uuid4().hex, conversation_id="room-90er", seq=900, sender_ptype="developer", sender_id="2",
               kind="text", body=f"{WORD} in a refused line", client_ref=str(uuid.uuid4()), created_at=NOW)
    with pytest.raises(Exception) as e:
        async with maker() as db:
            db.add(models.ChatMessage(**{**row, **other}))
            await db.commit()
    logging.getLogger("agentvault_registry").error("a line was not stored: %s", e.value, exc_info=e.value)
    safe_exception_text(e.value)                                    # the MCP server's own log line
    return "".join(traceback.format_exception(e.value))


async def test_no_word_of_an_erased_line_stays_on_this_registry(maker, tmp_path, caplog):
    caplog.set_level(logging.DEBUG, logger="agentvault_registry")
    refused = await _refused_insert(maker, sender_ptype="nobody")   # a check: the DETAIL quotes the row
    refused += await _refused_insert(maker, conversation_id="no-such-room")
    assert "ck_chat_msg_sender_ptype" in refused and "Failing row contains (values hidden)." in refused
    assert WORD not in refused, [line for line in refused.splitlines() if WORD in line]
    line = await _write_the_line(maker, tmp_path)
    async with maker() as db:                                       # the line names Ann, on the wire too
        first_sent = [r.payload["message"] for r in (await db.execute(select(models.ChatFederationOutbox))).scalars().all()
                      if (r.payload.get("message") or {}).get("id") == line]
    assert first_sent and "Ann" in str(first_sent[0]["mention_names"]), first_sent
    shared = await _write_the_file(maker)
    last = await _say(maker, BO, f"the last {WORD} line")          # the thread's preview is this line's
    before = await _found(maker, tmp_path)
    assert {"conversations", "chat_messages", "chat_message_edits", "chat_federation_outbox", "notification_feed", "notification_log",
            "webhook_deliveries", "chat_attachments", "files"} <= before, before
    assert "security_audit_logs" not in before, "the tool's record held a room's words"

    got = await _erase(maker, BO, line)
    await _erase(maker, BO, shared, reason="personal_data")
    await _erase(maker, BO, last, reason="mistake")
    assert (got["deleted"], got["body"], got["card"], got["erased"]["by"], got["erased"]["reason"]) == (True, None, None, "author", "secret")
    assert await _found(maker, tmp_path) == set()
    async with maker() as db:          # what still waits for the other registry: the mark, no words, no names, and every copy can take it
        queued = [r.payload["message"] for r in (await db.execute(select(models.ChatFederationOutbox))).scalars().all()
                  if (r.payload.get("message") or {}).get("id") in (line, shared, last)]
    assert len(queued) == 3, queued
    assert {(m["kind"], m["body"], m["card"], str(m["mentions"]), str(m["mention_names"])) for m in queued} == \
        {("text", "[erased]", None, "[]", "{}")}
    assert sorted(m["erased"]["reason"] for m in queued) == ["mistake", "personal_data", "secret"]
    assert "a line was not stored" in caplog.text and WORD not in caplog.text, \
        [line for line in caplog.text.splitlines() if WORD in line]

    async with maker() as db:
        row = await db.get(models.ChatMessage, line)
        assert (row.sender_id, row.seq, row.erased_as, row.mentions) == ("2", 1, "author", None) and row.created_at
        audit_rows = (await db.execute(text("SELECT target_id, details FROM security_audit_logs WHERE action LIKE '%message_erased%' "
                                            "ORDER BY timestamp"))).all()
    assert [r[0] for r in audit_rows] == [line, shared, last] and '"secret"' in audit_rows[0][1]


async def _lines(maker):
    async with maker() as db:
        return [(r.id, r.body, r.deleted_at, r.erased_at, r.erased_as)
                for r in (await db.execute(select(models.ChatMessage).order_by(models.ChatMessage.seq))).scalars().all()]


async def _refused(maker, actor, mid, status, words, **kw):
    before = await _lines(maker)
    with pytest.raises(cs.ChatError) as e:
        await _erase(maker, actor, mid, **kw)
    assert (e.value.status_code, words in e.value.detail) == (status, True), (e.value.status_code, e.value.detail)
    assert await _lines(maker) == before


async def _seat(maker, pid, **row):
    async with maker() as db:
        db.add(models.ConversationParticipant(id=pid, conversation_id="room-90er", state="active", **row))
        await db.commit()


async def test_who_may_and_who_may_not(maker):
    async with maker() as db:
        db.add(models.Developer(id=4, name="Mo", email="mo@example.invalid", hashed_password="x", created_at=NOW, updated_at=NOW))
        db.add(models.Developer(id=5, name="Sam", email="sam@example.invalid", hashed_password="x", created_at=NOW, updated_at=NOW))
        await db.commit()
    await _seat(maker, "p-mo", ptype="developer", developer_id=4, role="moderator")
    mo = cs.Actor("developer", developer_id=4, display_name="Mo")
    sam = cs.Actor("developer", developer_id=5, display_name="Sam")                    # in no room
    mine = await _say(maker, BO, "Bo's line")
    bots = await _say(maker, BOT, "the agent's line")
    anns = await _say(maker, ANN, "Ann's line")
    await _refused(maker, mo, mine, 403, "only its author")                            # a moderator is not enough
    await _refused(maker, BO, anns, 403, "only its author")
    await _refused(maker, sam, mine, 404, "no such message")                           # a stranger is told what a stranger is told
    await _refused(maker, sam, str(uuid.uuid4()), 404, "no such message")
    await _refused(maker, BOT, mine, 403, "only its author")
    await _refused(maker, BO, mine, 422, "reason is one of", reason="because I want to")
    assert (await _erase(maker, BO, bots))["erased"]["by"] == "author"                 # an agent's person
    async with maker() as db:                                                          # named in the record as acting for it
        record = (await db.execute(text("SELECT actor_id, details FROM security_audit_logs WHERE target_id = :m"), {"m": bots})).one()
    assert record[0] == "2" and f'"for_agent": "{AGENT}"' in record[1], record
    assert (await _erase(maker, ANN, mine))["erased"]["by"] == "owner"                 # the room's owner, another's line
    assert (await _erase(maker, ADA, anns, is_admin=True))["erased"]["by"] == "admin"  # an administrator, in no room
    await _refused(maker, BO, mine, 409, "already erased")


async def test_a_line_taken_back_can_be_erased_and_an_erased_line_stays_so(maker):
    mid = await _say(maker, BO, f"{WORD} taken back first")
    async with maker() as db:
        await cs.delete_message(db, "room-90er", mid, BO)
    async with maker() as db:
        assert (await db.execute(text("SELECT body_before FROM chat_message_edits"))).scalar_one() == f"{WORD} taken back first"
    await _erase(maker, BO, mid)
    async with maker() as db:
        assert (await db.execute(text("SELECT count(*) FROM chat_message_edits"))).scalar_one() == 0
        for change in (cs.edit_message(db, "room-90er", mid, BO, "again"), cs.pin_message(db, "room-90er", mid, ANN)):
            with pytest.raises(cs.ChatError):
                await change
            await db.rollback()


async def test_two_erases_at_the_same_moment_leave_one_mark(maker):
    mid = await _say(maker, BO, "twice")
    got = await asyncio.gather(_erase(maker, BO, mid), _erase(maker, ANN, mid, reason="insult"), return_exceptions=True)
    done = [g for g in got if not isinstance(g, Exception)]
    refused = [g for g in got if isinstance(g, cs.ChatError) and "already erased" in g.detail]
    assert (len(done), len(refused)) == (1, 1), got
    (row,) = await _lines(maker)
    assert row[4] == done[0]["erased"]["by"]


async def test_the_lines_that_are_records_are_not_erased(maker):
    plain = await _say(maker, BO, "a plain line")
    async with maker() as db:
        for mid, seq, kind, card, sender in (("sys-1", 50, "system", None, ("system", "registry")),
                                             ("apr-1", 51, "card", {"v": 1, "type": "approval.request", "data": {}}, ("developer", "2")),
                                             ("pay-1", 52, "card", {"v": 1, "type": "engagement.proposal", "data": {}}, ("developer", "2"))):
            db.add(models.ChatMessage(id=mid, conversation_id="room-90er", seq=seq, sender_ptype=sender[0], sender_id=sender[1],
                                      kind=kind, card=card, body="x" if kind == "system" else None, client_ref=mid, created_at=NOW))
        await db.commit()
    await _refused(maker, ANN, "sys-1", 409, "the registry wrote")
    await _refused(maker, BO, "apr-1", 409, "approval card")
    await _refused(maker, BO, "pay-1", 409, "other cards can be taken back")
    async with maker() as db:
        await db.execute(text("UPDATE conversations SET kind = 'support' WHERE id = 'room-90er'"))
        await db.commit()
    await _refused(maker, BO, plain, 409, "support thread")


async def test_an_open_dispute_holds_its_parties_lines_since_the_card(maker):
    other = "did:theprotocol:sbx.example:other-90er"
    early = await _say(maker, BOT, "before the order")
    card = await _say(maker, BOT, "the order stands here")
    since = await _say(maker, BOT, "after the card")
    persons = await _say(maker, BO, "the party's person, after the card")
    anns = await _say(maker, ANN, "somebody else, after the card")
    async with maker() as db:
        await db.execute(text(
            "INSERT INTO guild_work_orders (id, poster_did, title, bounty, currency, fee_bps, status, award_to_intended, announce_conversation_id, "
            "announce_message_id) VALUES ('gwo_90er', :p, 'work', 10, 'AVT', 0, 'disputed', false, 'room-90er', :m)"), {"p": other, "m": card})
        db.add(models.Dispute(status="OPEN", complainant_did=other, defendant_did=AGENT, guild_order_id="gwo_90er"))
        await db.commit()
    await _refused(maker, BOT, since, 409, "open dispute")
    await _refused(maker, BO, persons, 409, "open dispute")
    await _refused(maker, ANN, since, 409, "open dispute")
    await _refused(maker, ADA, since, 409, "open dispute", is_admin=True)
    await _erase(maker, BOT, early)
    await _erase(maker, ANN, anns)
    async with maker() as db:
        await db.execute(text("UPDATE disputes SET status = 'CLOSED'"))
        await db.commit()
    await _erase(maker, BOT, since)
    await _erase(maker, BO, persons)


async def test_a_file_another_line_still_names_stays(maker, tmp_path):
    first = await _write_the_file(maker)
    async with maker() as db:
        card = (await db.get(models.ChatMessage, first)).card
    second = await _say(maker, BO, None, kind="card", card=card)
    await _erase(maker, BO, first)
    assert [p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()] == [f"{WORD} in the file\n".encode()]
    await _erase(maker, BO, second)
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []


async def test_a_client_that_was_away_hears_of_the_erase(maker):
    mid = await _say(maker, BO, "to be taken back and then erased")

    async def changes(seen):
        async with maker() as db:
            return await cs._message_changes_since(db, "p.developer_id = :me", ANN, NOW, seen)

    async with maker() as db:
        await cs.delete_message(db, "room-90er", mid, BO)
    first, seen = await changes([])
    assert [(c["id"], c["change"], "erased" in c) for c in first] == [(mid, "delete", False)]
    assert (await changes(seen))[0] == []
    await _erase(maker, BO, mid, reason="personal_data")
    again, _ = await changes(seen)
    assert [(c["id"], c["change"], c["body"], c["erased"]["by"], c["erased"]["reason"]) for c in again] == \
        [(mid, "delete", None, "author", "personal_data")]


def _app(maker, who):
    """The chat routes, signed in as the developer who["id"] names."""
    app = FastAPI()
    app.include_router(chat_routes.router)
    register_error_handlers(app)

    async def _db():
        async with maker() as db:
            yield db

    async def _signed_in():
        async with maker() as db:
            dev = await db.get(models.Developer, who["id"])
        return {"kind": "developer", "developer": dev, "credential": "session"}

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[security.get_current_actor_for_read] = _signed_in
    return app


async def test_the_tool_erases_through_the_route(maker, monkeypatch):
    async def _quiet(*a, **k):
        return None

    monkeypatch.setattr(cs, "deliver_card_update", _quiet)
    app, real = _app(maker, {"id": 2}), auth_bridge.mcp_http_client
    monkeypatch.setattr(ta, "mcp_http_client", lambda **k: real(transport=httpx.ASGITransport(app=app), timeout=30))
    mid = await _say(maker, BO, f"{WORD} through the tool")
    bo = auth_bridge.MCPAuthContext(auth_type="developer", developer_id=2, raw_token="signed-in")
    out = await ta.chat_change_message(bo, "room-90er", mid, "erase", reason="secret")
    assert "error" not in out, out
    async with maker() as db:
        line = await db.get(models.ChatMessage, mid)
    assert (line.body, line.erased_as, line.erase_reason) == (None, "author", "secret")


async def test_the_route(maker, monkeypatch):
    """Signed in only; an administrator's right comes from the account; the room hears the tombstone."""
    heard = []

    async def _deliver(db, conv, message, updater, *, event="chat.card_updated", wake=True):
        heard.append((event, message["id"], message["body"], message["erased"]["by"], updater.display_name))

    monkeypatch.setattr(cs, "deliver_card_update", _deliver)
    who = {}
    app = _app(maker, who)
    first, second = await _say(maker, BO, "Bo's first"), await _say(maker, BO, "Bo's second")
    anns = await _say(maker, ANN, "Ann's")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://registry.test") as client:
        url = "/api/v1/chat/conversations/room-90er/messages/{}/erase"
        who["id"] = 3                                                              # the administrator
        got = await client.post(url.format(first), json={"reason": "insult"})
        assert got.status_code == 200, got.text
        assert (got.json()["message"]["erased"]["by"], got.json()["message"]["body"]) == ("admin", None)
        who["id"] = 2
        assert (await client.post(url.format(anns), json={"reason": "insult"})).status_code == 403      # no administrator now
        assert (await client.post(url.format(second), json={"reason": "no"})).status_code == 422
        assert (await client.post(url.format(second), json={})).status_code == 422
        assert (await client.post(url.format(second), json={"reason": "mistake"})).status_code == 200
        assert (await client.post(url.format(second), json={"reason": "mistake"})).status_code == 409
    assert [h[:4] for h in heard] == [("chat.message_deleted", first, None, "admin"), ("chat.message_deleted", second, None, "author")]
    # the door takes a sign-in or an agent's own token, never an API key: the dependency says which
    route = next(r for r in chat_routes.router.routes if getattr(r, "path", "").endswith("/{message_id}/erase"))
    assert security.get_current_actor_for_read in [d.call for d in route.dependant.dependencies]


async def test_an_archived_room_can_be_erased_in(maker):
    mid = await _say(maker, BO, f"{WORD} a password")
    async with maker() as db:
        await db.execute(text("UPDATE conversations SET archived_at = now() WHERE id = 'room-90er'"))
        await db.commit()
    assert (await _erase(maker, BO, mid))["erased"]["by"] == "author"


async def _payload(maker, mid):
    async with maker() as db:
        return cs.serialize_message(await db.get(models.ChatMessage, mid))


async def test_a_notice_on_its_way_stops_at_the_erase(maker, monkeypatch):
    """The notices go out one person after another, after the line's commit. Held at the second of three people: the third
    is never told, and the row the second one's call writes when it is done keeps no word."""
    mid = await _say(maker, BO, f"{WORD} the password")
    payload = await _payload(maker, mid)
    told, held, go = [], asyncio.Event(), asyncio.Event()

    async def _notify(ntype, ids, *, title, message, **k):
        told.extend(ids)                                     # the push leaves first
        if len(told) == 2:
            held.set()
            await go.wait()
        async with maker() as db:                            # and its row is written after it, as notify() does
            await db.execute(text("INSERT INTO notification_log (developer_id, type_key, channel, outcome, title, message) "
                                  "VALUES (:d, 'chat.message', 'push', 'sent', :t, :m)"), {"d": ids[0], "t": title, "m": message})
            await db.commit()

    monkeypatch.setattr(push_notify, "notify", _notify)
    async with maker() as db:
        db.add(models.Developer(id=4, name="Mo", email="mo@example.invalid", hashed_password="x", created_at=NOW, updated_at=NOW))
        await db.commit()
    telling = asyncio.create_task(cs._notify_absent("room-90er", payload, [1, 3, 4], "Bo", False, None, conv_kind="room"))
    await asyncio.wait_for(held.wait(), 20)
    await _erase(maker, BO, mid)
    go.set()
    await asyncio.wait_for(telling, 20)
    assert told == [1, 3], "somebody was told of a line after it was erased"
    await cs.notify_developer_request("room-90er", 4, payload, "Bo")           # a stranger's first line, erased: no notice
    assert told == [1, 3]
    async with maker() as db:
        left = (await db.execute(text("SELECT developer_id, message FROM notification_log ORDER BY id"))).all()
    assert [tuple(r) for r in left] == [(1, "[erased]"), (3, "[erased]")]


async def test_a_webhook_on_its_way_keeps_no_word_and_none_is_sent_afterwards(maker, monkeypatch):
    mid = await _say(maker, BO, f"{WORD} for the hook")
    payload = await _payload(maker, mid)
    sent, held, go = [], asyncio.Event(), asyncio.Event()

    async def _post(self, url, body, headers):
        sent.append(body)
        held.set()
        await go.wait()
        return SimpleNamespace(status_code=200, text=f"got {WORD}")

    monkeypatch.setattr(WebhookService, "_post_to_checked_address", _post)
    async with maker() as db:
        db.add(models.DeveloperWebhook(id=str(uuid.uuid4()), developer_id=1, url="https://hooks.example/x", secret="s", is_active=True,
                                       events=["chat.message.received"], created_at=NOW, updated_at=NOW))
        await db.commit()

    async def _emit():
        async with maker() as db:
            return await WebhookService().emit_event("chat.message.received", {"conversation_id": "room-90er", "message": payload}, db)

    async def _rows():
        async with maker() as db:
            return (await db.execute(select(models.WebhookDelivery))).scalars().all()

    going = asyncio.create_task(_emit())
    await asyncio.wait_for(held.wait(), 20)
    await _erase(maker, BO, mid)
    go.set()
    assert await asyncio.wait_for(going, 20) == 1
    (row,) = await _rows()
    assert WORD not in json.dumps(row.payload) and row.response_body is None and row.response_status == 200, row.payload
    assert await _emit() == 0 and len(sent) == 1, "a delivery left after the erase"
    assert len(await _rows()) == 1


async def test_a_line_taken_back_is_told_to_nobody_later_and_is_not_sent_again(maker, monkeypatch):
    mid = await _say(maker, BO, f"{WORD} meant for nobody")
    payload = await _payload(maker, mid)
    sent, told = [], []

    async def _post(self, url, body, headers):
        sent.append(body)
        return SimpleNamespace(status_code=500, text="no")

    async def _notify(ntype, ids, **k):
        told.extend(ids)

    monkeypatch.setattr(WebhookService, "_post_to_checked_address", _post)
    monkeypatch.setattr(push_notify, "notify", _notify)
    async with maker() as db:
        db.add(models.DeveloperWebhook(id=str(uuid.uuid4()), developer_id=1, url="https://hooks.example/x", secret="s", is_active=True,
                                       events=["chat.message.received"], created_at=NOW, updated_at=NOW))
        await db.commit()
        await WebhookService().emit_event("chat.message.received", {"conversation_id": "room-90er", "message": payload}, db)
    assert len(sent) == 1
    async with maker() as db:
        await cs.delete_message(db, "room-90er", mid, BO)
        await db.commit()
    async with maker() as db:
        row = (await db.execute(select(models.WebhookDelivery))).scalars().one()
        hook = (await db.execute(select(models.DeveloperWebhook))).scalars().one()
        assert row.next_retry_at is not None
        await WebhookService().retry_delivery(row, hook, db)
    async with maker() as db:
        row = (await db.execute(select(models.WebhookDelivery))).scalars().one()
    assert (len(sent), row.next_retry_at, row.retry_count) == (1, None, 0) and "taken back" in row.error_message
    await cs._notify_absent("room-90er", payload, [1, 3], "Bo", False, None, conv_kind="room")
    assert told == []


async def test_the_thread_says_how_long_backups_keep_a_line(maker, monkeypatch):
    async def _days():
        async with maker() as db:
            return (await cs.list_messages(db, "room-90er", BO))["backup_days"]

    monkeypatch.delenv("CHAT_BACKUP_KEEP_DAYS", raising=False)
    assert await _days() == 0                                   # nobody is promised a number nobody set
    for given, said in (("12", 12), ("0", 0), ("-3", 0), ("a month", 0)):
        monkeypatch.setenv("CHAT_BACKUP_KEEP_DAYS", given)
        assert await _days() == said, given


async def test_a_history_row_written_while_the_line_is_erased_keeps_no_word(maker, monkeypatch):
    """Somebody who is in the app gets no notice, but one row for their history: the erase can fall between the writer's
    question and that row."""
    mid = await _say(maker, BO, f"{WORD} for the history")
    payload = await _payload(maker, mid)

    async def _present(dev_id):
        return True

    async def _held(ntype, dev_id, title, message):
        await _erase(maker, BO, mid)
        async with maker() as db:
            await db.execute(text("INSERT INTO notification_log (developer_id, type_key, channel, outcome, title, message) "
                                  "VALUES (:d, :n, 'push', 'held', :t, :m)"), {"d": dev_id, "n": ntype, "t": title, "m": message})
            await db.commit()

    monkeypatch.setattr(cs, "_held_back_row", _held)
    await cs._notify_absent("room-90er", payload, [3], "Bo", False, SimpleNamespace(is_present=_present), conv_kind="room")
    async with maker() as db:
        assert (await db.execute(text("SELECT message FROM notification_log"))).scalars().all() == ["[erased]"]


async def test_a_retry_on_its_way_while_the_line_is_erased_keeps_no_word(maker, monkeypatch):
    mid = await _say(maker, BO, f"{WORD} on its second way")
    payload = await _payload(maker, mid)
    sent = []

    async def _post(self, url, body, headers):
        sent.append(body)
        if len(sent) == 2:                                  # the retry: the line is erased while it travels
            await _erase(maker, BO, mid)
        return SimpleNamespace(status_code=500, text=body.decode())        # a receiver that answers with what it got

    monkeypatch.setattr(WebhookService, "_post_to_checked_address", _post)
    async with maker() as db:
        db.add(models.DeveloperWebhook(id=str(uuid.uuid4()), developer_id=1, url="https://hooks.example/x", secret="s", is_active=True,
                                       events=["chat.message.received"], created_at=NOW, updated_at=NOW))
        await db.commit()
        await WebhookService().emit_event("chat.message.received", {"conversation_id": "room-90er", "message": payload}, db)
    async with maker() as db:
        row = (await db.execute(select(models.WebhookDelivery))).scalars().one()
        hook = (await db.execute(select(models.DeveloperWebhook))).scalars().one()
        assert WORD in row.response_body, "nothing to keep: this measures nothing"
        await WebhookService().retry_delivery(row, hook, db)
    async with maker() as db:
        row = (await db.execute(select(models.WebhookDelivery))).scalars().one()
    assert len(sent) == 2 and row.retry_count == 1
    assert WORD not in json.dumps(row.payload) + str(row.response_body) + str(row.error_message), row.response_body
