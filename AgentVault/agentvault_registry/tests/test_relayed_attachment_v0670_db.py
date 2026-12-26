"""V0670 70-C5 (order gwo_ef0a854f): a member's file in a thread another registry hosts reaches the host, on a REAL Postgres
through the REAL routes, two registries side by side.

A file is stored where it was uploaded: on the member's home, in its copy of the thread. The card relayed to the thread's
host named that id, and the host, which stores and delivers the card, answered 404 for it (found in the work room, where
every long line chat_link sends is a file). Now the host fetches the file ONCE from the member's home when the card is
relayed (GET /api/v1/federation/chat/attachments/{id}, served to that thread's host alone), checks it against the card
(sha256, length, the upload rules, the size cap) and keeps it under the card's id; a refusal stores nothing and the home
says the message was NOT sent.

Two registries in one throwaway database, a schema each (host `a.example`, home `b.example`), each with the real chat and
federation-chat routers; each registry's federation client reaches the other's app in-process (the transport is the only
stand-in, as are the relay's bookkeeping in Redis and the live push). RED before (main 5d5169dcb): the host answered 404 for
the file, a tampered or oversized file was taken, and the home had no file route.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import contextvars
import hashlib
import os
import uuid
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

import httpx  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import chat_federation as fed  # noqa: E402
from agentvault_registry.services import chat_media  # noqa: E402
from agentvault_registry.services import chat_rooms as rooms  # noqa: E402
from agentvault_registry.services import chat_service as cs  # noqa: E402

HOST, HOME = "https://a.example", "https://b.example"
ADA = f"dev:5@{HOME}"                                  # the member on the other registry (developer 5 at home)
TEXT = ("# A long line\n\n" + "The work room's long lines travel as files. " * 40).encode()
WHO = contextvars.ContextVar("registry", default=HOME)   # which registry the code is running as
ATTACHMENTS_DDL = (
    "CREATE TABLE chat_attachments (id varchar(36) PRIMARY KEY, conversation_id varchar(36) NOT NULL, "
    "uploader_key varchar(255) NOT NULL, filename varchar(255) NOT NULL, mime varchar(120) NOT NULL, bytes bigint NOT NULL, "
    "sha256 varchar(64) NOT NULL, storage_path varchar(500) NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), "
    "deleted_at timestamptz, CONSTRAINT uq_chat_attachment_conv_sha UNIQUE (conversation_id, sha256))")


def _as_registry(app, base):
    async def wrapped(scope, receive, send):
        token = WHO.set(base)
        try:
            await app(scope, receive, send)
        finally:
            WHO.reset(token)
    return wrapped


def _app(mk, base, caller, member):
    """A registry's real chat routes: `caller["peer"]` is the federation caller its mTLS gate names, `member` the person
    its console routes serve."""
    from fastapi import FastAPI
    from agentvault_registry import database
    from agentvault_registry.core.federation_auth import require_peer_registry_identity
    from agentvault_registry.errors import register_error_handlers
    from agentvault_registry.routers import chat, chat_federation as fedroute
    from agentvault_registry.security import get_current_actor_for_read, get_current_actor_for_read_or_key
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(chat.router)
    app.include_router(fedroute.router)

    async def get_db():
        async with mk() as s:
            yield s
    app.dependency_overrides[database.get_db] = get_db
    app.dependency_overrides[require_peer_registry_identity] = lambda: caller["peer"]
    app.dependency_overrides[get_current_actor_for_read_or_key] = lambda: member
    app.dependency_overrides[get_current_actor_for_read] = lambda: member
    return _as_registry(app, base)


def _dev(i, name):
    return {"kind": "developer", "developer": SimpleNamespace(id=i, name=name, handle=name, email=f"{name}@example.org")}


@pytest.fixture
async def two(monkeypatch, tmp_path):
    base = create_async_engine(URL)
    async with base.begin() as conn:
        for schema in ("host", "home"):
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
            await conn.execute(text(f"CREATE SCHEMA {schema}"))
    await base.dispose()
    engines, makers = {}, {}
    for schema in ("host", "home"):
        eng = create_async_engine(URL, connect_args={"server_settings": {"search_path": schema}})
        async with eng.begin() as conn:
            await conn.run_sync(models.Base.metadata.create_all)
            await conn.execute(text(ATTACHMENTS_DDL))       # a table only migration 0161 creates (no model)
        engines[schema], makers[schema] = eng, async_sessionmaker(eng, expire_on_commit=False)
    host_mk, home_mk = makers["host"], makers["home"]

    async with host_mk() as db:
        db.add(models.Developer(id=1, name="lead", email="lead@example.org", hashed_password="x", handle="lead", is_verified=True))
        await db.commit()
        room = await rooms.create_room(db, cs.Actor("developer", developer_id=1, display_name="lead"), "Work room", None, "anyone")
        db.add(models.ConversationParticipant(conversation_id=room.id, ptype="remote", remote_key=ADA, role="member",
                                              state="active", display_name="ada"))
        await db.commit()
        room_id = room.id
    async with home_mk() as db:
        db.add(models.Developer(id=5, name="ada", email="ada@example.org", hashed_password="x", handle="ada", is_verified=True))
        mirror = models.Conversation(id=str(uuid.uuid4()), kind="room", title="Work room", host_registry=HOST,
                                     remote_ref=room_id, created_by_ptype="remote", created_by_id=f"lead@{HOST}")
        db.add(mirror)
        await db.flush()
        db.add(models.ConversationParticipant(conversation_id=mirror.id, ptype="developer", developer_id=5, role="member",
                                              state="active"))
        await db.commit()
        mirror_id = mirror.id

    callers = {"host": {"peer": HOME}, "home": {"peer": HOST}}
    apps = {"http://host.test": _app(host_mk, HOST, callers["host"], _dev(1, "lead")),
            "http://home.test": _app(home_mk, HOME, callers["home"], _dev(5, "ada"))}
    fetched = []

    async def _target(db, base_url):
        return ("http://host.test" if base_url.rstrip("/") == HOST else "http://home.test"), {}, {}

    def _client(target, kwargs):
        if target == "http://home.test":
            fetched.append(target)
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=apps[target]), base_url=target)

    async def _caller_is(db, peer, url):
        return bool(peer) and bool(url) and peer.rstrip("/") == url.rstrip("/")

    async def _nothing(*a, **k):
        return None

    async def _yes(*a, **k):
        return True
    relayed = set()

    async def _record(host, ref, client_ref, sender_key):
        relayed.add((host, ref, client_ref, sender_key))

    async def _we(host, ref, client_ref, sender_key):
        return (host, ref, client_ref, sender_key) in relayed
    monkeypatch.setattr(chat_media, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(fed, "self_base_url", lambda: WHO.get())
    monkeypatch.setattr(fed, "federation_enabled", lambda: True)
    monkeypatch.setattr(fed, "federation_target", _target)
    monkeypatch.setattr(fed, "peer_client", _client)
    monkeypatch.setattr(fed, "peer_file_client", _client)
    monkeypatch.setattr(fed, "caller_is", _caller_is)
    monkeypatch.setattr(fed, "assert_peer_allowed", _nothing)
    monkeypatch.setattr(fed, "fed_rate_ok", _yes)
    monkeypatch.setattr(fed, "_record_relay", _record)
    monkeypatch.setattr(fed, "_we_relayed", _we)
    monkeypatch.setattr(fed, "wake_after_commit", lambda db: None)
    monkeypatch.setattr(cs, "deliver", lambda *a, **k: None)
    monkeypatch.setattr(cs, "spawn", lambda coro, what=None: coro.close())
    from agentvault_registry.security_oauth import audit_logger as _al
    monkeypatch.setattr(_al.SecurityAuditor, "log_event", _nothing)
    yield SimpleNamespace(host=host_mk, home=home_mk, room=room_id, mirror=mirror_id, apps=apps, callers=callers,
                          fetched=fetched, tmp=tmp_path)
    for eng in engines.values():
        await eng.dispose()
    base = create_async_engine(URL)   # the schemas this fixture built go when it ends: a later test on this database must not meet their tables
    async with base.begin() as conn:
        for schema in ("host", "home",):
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
    await base.dispose()


async def _upload(mk, conv_id, uploader, data=TEXT, name="message-1.md"):
    async with mk() as db:
        return await chat_media.store(db, conversation_id=conv_id, uploader_key=uploader, filename=name,
                                      declared_mime="text/markdown", data=data, thread_state="active")


async def _relay(w, card, ref="ref-c5-file-0001"):
    async with w.home() as db:
        conv = (await db.execute(select(models.Conversation).where(models.Conversation.id == w.mirror))).scalars().one()
        return await fed.relay_to_host(db, conv, ADA, "ada", "card", None, card, ref)


async def _get(w, app, path):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=w.apps[app]), base_url=app) as c:
        return await c.get(path)


async def _host_files(w):
    async with w.host() as db:
        return [tuple(r) for r in (await db.execute(text(
            "SELECT id, sha256 FROM chat_attachments WHERE conversation_id = :c ORDER BY id"), {"c": w.room})).all()]


async def _host_cards(w):
    async with w.host() as db:
        rows = (await db.execute(text(
            "SELECT card FROM chat_messages WHERE conversation_id = :c AND kind = 'card' ORDER BY seq"), {"c": w.room})).all()
    return [r[0] for r in rows]


def _sha(b):
    return hashlib.sha256(b).hexdigest()


# --- the host serves the file the card names ---------------------------------------------------------------------------

async def test_a_members_file_is_served_by_the_host_with_its_cards_sha256_and_still_by_its_home(two):
    att = await _upload(two.home, two.mirror, "dev:5")
    card = chat_media.media_card(att)
    out = await _relay(two, card)
    assert out.get("seq"), out
    aid = att["attachment_id"]
    assert await _host_files(two) == [(aid, att["sha256"])]
    assert [c["data"]["attachment_id"] for c in await _host_cards(two)] == [aid]
    r = await _get(two, "http://host.test", f"/api/v1/chat/attachments/{aid}")
    assert r.status_code == 200 and _sha(r.content) == card["data"]["sha256"], (r.status_code, r.text[:200])
    mine = await _get(two, "http://home.test", f"/api/v1/chat/attachments/{aid}")
    assert mine.status_code == 200 and _sha(mine.content) == card["data"]["sha256"], mine.text[:200]


async def test_bytes_whose_sha256_differs_are_refused_and_nothing_is_stored(two):
    att = await _upload(two.home, two.mirror, "dev:5")
    async with two.home() as db:
        path = (await chat_media.fetch(db, att["attachment_id"]))["path"]
    with open(path, "wb") as fh:                                  # a home that serves other bytes than its card names
        fh.write(TEXT.replace(b"long", b"LONG"))
    with pytest.raises(cs.ChatError) as e:
        await _relay(two, chat_media.media_card(att))
    assert e.value.status_code == 422 and "sha256" in e.value.detail and "NOT sent" in e.value.detail, e.value.detail
    assert await _host_files(two) == [] and await _host_cards(two) == []
    assert not (two.tmp / two.room).exists() or not any((two.tmp / two.room).iterdir())


async def test_the_size_cap_holds_on_the_host(two, monkeypatch):
    att = await _upload(two.home, two.mirror, "dev:5")
    monkeypatch.setattr(chat_media, "MAX_BYTES", len(TEXT) - 1)     # the host's cap, below this file
    with pytest.raises(cs.ChatError) as e:
        await _relay(two, chat_media.media_card(att))
    assert e.value.status_code == 413 and "NOT sent" in e.value.detail, e.value.detail
    assert await _host_files(two) == [] and await _host_cards(two) == []


async def test_a_retried_relay_keeps_one_copy_and_fetches_nothing_again(two):
    att = await _upload(two.home, two.mirror, "dev:5")
    card = chat_media.media_card(att)
    first = await _relay(two, card)
    n = len(two.fetched)
    again = await _relay(two, card)
    assert again.get("duplicate") is True and again.get("seq") == first.get("seq"), again
    assert len(two.fetched) == n and len(await _host_files(two)) == 1


async def test_the_host_already_holding_the_bytes_names_its_own_copy_and_the_home_maps_it_back(two):
    held = await _upload(two.host, two.room, "dev:1")                # the host's member sent the same file first
    att = await _upload(two.home, two.mirror, "dev:5")
    await _relay(two, chat_media.media_card(att))
    assert await _host_files(two) == [(held["attachment_id"], held["sha256"])]          # one file per thread
    assert [c["data"]["attachment_id"] for c in await _host_cards(two)] == [held["attachment_id"]]
    async with two.host() as db:                                  # the host's delivery to the member's home
        row = (await db.execute(select(models.ChatFederationOutbox).where(
            models.ChatFederationOutbox.conversation_id == two.room))).scalars().all()[-1]
        payload = row.payload
    async with two.home() as db:
        await fed.receive_delivery(db, payload, HOST)
    async with two.home() as db:
        stored = (await db.execute(text(
            "SELECT card FROM chat_messages WHERE conversation_id = :c AND kind = 'card'"), {"c": two.mirror})).scalars().all()
    assert [c["data"]["attachment_id"] for c in stored] == [att["attachment_id"]]        # the home names its own copy
    mine = await _get(two, "http://home.test", f"/api/v1/chat/attachments/{att['attachment_id']}")
    assert mine.status_code == 200 and _sha(mine.content) == att["sha256"]


# --- the home's file route serves the thread's host alone ------------------------------------------------------------

async def test_the_home_gives_a_copys_file_to_that_threads_host_alone(two):
    att = await _upload(two.home, two.mirror, "dev:5")
    path = f"/api/v1/federation/chat/attachments/{att['attachment_id']}"
    r = await _get(two, "http://home.test", path)
    assert r.status_code == 200 and _sha(r.content) == att["sha256"], r.text[:200]
    assert r.headers.get("x-attachment-sha256") == att["sha256"] and r.headers.get("x-content-type-options") == "nosniff"
    two.callers["home"]["peer"] = "https://c.example"
    assert (await _get(two, "http://home.test", path)).status_code == 403
    two.callers["home"]["peer"] = HOST
    assert (await _get(two, "http://home.test", f"/api/v1/federation/chat/attachments/{uuid.uuid4()}")).status_code == 404
    async with two.home() as db:                                   # a thread the home hosts itself is not a copy
        own = await rooms.create_room(db, cs.Actor("developer", developer_id=5, display_name="ada"), "Ada's room", None, "anyone")
        own_id = own.id
    mine = await _upload(two.home, own_id, "dev:5", data=TEXT + b"\nmine")
    assert (await _get(two, "http://home.test", f"/api/v1/federation/chat/attachments/{mine['attachment_id']}")).status_code == 403
    async with two.home() as db:
        await chat_media.tombstone(db, att["attachment_id"])
    assert (await _get(two, "http://home.test", path)).status_code == 410


async def test_a_line_relays_as_before_and_fetches_nothing(two):
    async with two.home() as db:
        conv = (await db.execute(select(models.Conversation).where(models.Conversation.id == two.mirror))).scalars().one()
        out = await fed.relay_to_host(db, conv, ADA, "ada", "text", "a short line", None, "ref-c5-line-0001")
    assert out.get("seq") and two.fetched == [] and await _host_files(two) == []
