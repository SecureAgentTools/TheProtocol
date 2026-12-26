"""V0674 74-AT (order gwo_f2b9341b7eef27894a3933c3; sessionlogs2026/DESIGN_2026-11-23_ROOM_COPY_ATTACHMENTS.md, option 4, his yes in the work room
seq 1135): a file posted in a cross-registry room reaches the room's copies, fetched on first view, over the federation lane, the host checking
every fetch. TWO registries on a REAL Postgres (the 70-C5 harness: a schema each in one throwaway database, each with its real chat and
federation-chat routers; each registry's federation client reaches the other's app in-process, which is the only stand-in, beside the relay's
bookkeeping in Redis and the live push). The host is `a.example` (trust domain a.test), the copy `b.example` (b.test).

The access tests (the order's list, each red first): a registry with no member; a member who left; a deleted message; an expired message; a
refused region; a tampered file (wrong hash); a request without the federation identity; an operator sharing the host's or a member's trust
domain; a member of the copy who is not seated; the per-room setting; and no answer that tells an outsider a file exists. Beside them: the
happy path (fetched once, checked, kept, then served from the copy); the copy's own size cap; the copy drops a fetched file with the host's
delete event and with its own expiry sweep; every fetch is logged on the host; the setting is the owner's act, a line every copy shows, and
it rides the delivery to the copies.

RED before: the copy answered 404 for every file posted on the host (his image a270b4f8, work room seq 633/646), and the host had no route.
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import contextvars
import datetime as dt
import hashlib
import os
import uuid
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import chat_federation as fed  # noqa: E402
from agentvault_registry.services import chat_media  # noqa: E402
from agentvault_registry.services import chat_room_files as rf  # noqa: E402
from agentvault_registry.services import chat_rooms as rooms  # noqa: E402
from agentvault_registry.services import chat_service as cs  # noqa: E402

HOST, COPY = "https://a.example", "https://b.example"
HOST_TD, COPY_TD, OTHER_TD = "a.test", "b.test", "c.test"
BETA = f"spiffe://{COPY_TD}/service/registry"                        # the copy's registry, as the host's terminator verified it
BETA_OP = f"spiffe://{COPY_TD}/operator/betaop/registry"            # an operator sharing the copy's (the member's) trust domain
HOST_OP = f"spiffe://{HOST_TD}/operator/hostop/registry"            # an operator sharing the host's trust domain
HOST_SELF = f"spiffe://{HOST_TD}/service/registry"                  # a frame-class identity in the host's own trust domain
GAMMA = f"spiffe://{OTHER_TD}/service/registry"                     # a peer frame with no member in the room
ADA = f"dev:5@{COPY}"                                               # the member on the copy (developer 5 there)
PICTURE = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 8              # a PNG by its magic number
WHO = contextvars.ContextVar("registry", default=COPY)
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
    """A registry's real chat routes: `caller["spiffe"]` is the client certificate its terminator verified (None: none), `caller["peer"]` the
    identity the shared federation gate names, `member["actor"]` the person its console routes serve."""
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
    app.dependency_overrides[fedroute.mtls_peer_identity] = lambda: caller["spiffe"]
    app.dependency_overrides[get_current_actor_for_read_or_key] = lambda: member["actor"]
    app.dependency_overrides[get_current_actor_for_read] = lambda: member["actor"]
    return _as_registry(app, base)


def _dev(i, name):
    return {"kind": "developer", "developer": SimpleNamespace(id=i, name=name, handle=name, email=f"{name}@example.org")}


def _peer(name, base, td, ptype, **kw):
    return models.PeerRegistry(name=name, base_url=base, admin_contact_email="ops@example.org", status="ACTIVE", discovery_auth_info={},
                               peer_type=ptype, trust_domain=td, owner_developer_id=1, **kw)


def _region_card(region):
    return {"identity": {"public_url": COPY}, "operator": {"region": region},
            "signature": {"signed_canonical": ["identity.public_url", "operator.region"]}}


@pytest.fixture
async def two(monkeypatch, tmp_path):
    from agentvault_registry.services import pack_rules as pr
    base = create_async_engine(URL)
    async with base.begin() as conn:
        for schema in ("host", "copy"):
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
            await conn.execute(text(f"CREATE SCHEMA {schema}"))
    await base.dispose()
    engines, makers = {}, {}
    for schema in ("host", "copy"):
        eng = create_async_engine(URL, connect_args={"server_settings": {"search_path": schema}})
        async with eng.begin() as conn:
            await conn.run_sync(models.Base.metadata.create_all)
            await conn.execute(text(ATTACHMENTS_DDL))
        engines[schema], makers[schema] = eng, async_sessionmaker(eng, expire_on_commit=False)
    host_mk, copy_mk = makers["host"], makers["copy"]

    async with host_mk() as db:
        db.add(models.Developer(id=1, name="lead", email="lead@example.org", hashed_password="x", handle="lead", is_verified=True))
        db.add(models.Developer(id=2, name="mod", email="mod@example.org", hashed_password="x", handle="mod", is_verified=True))
        await db.commit()
        db.add_all([_peer("beta", COPY + ":8443", COPY_TD, "frame", cached_registry_card=_region_card("de"), card_signature_verified=True),
                    _peer("betaop", "https://betaop.example:8443", COPY_TD, "cloud_operator"),
                    _peer("hostop", "https://hostop.example:8443", HOST_TD, "cloud_operator"),
                    _peer("gamma", "https://c.example:8443", OTHER_TD, "frame")])
        await db.commit()
        room = await rooms.create_room(db, cs.Actor("developer", developer_id=1, display_name="lead"), "Work room", None, "anyone")
        db.add(models.ConversationParticipant(conversation_id=room.id, ptype="remote", remote_key=ADA, role="member", state="active",
                                              display_name="ada"))
        db.add(models.ConversationParticipant(conversation_id=room.id, ptype="developer", developer_id=2, role="moderator", state="active"))
        await db.commit()
        room_id = room.id
    async with copy_mk() as db:
        db.add(models.Developer(id=5, name="ada", email="ada@example.org", hashed_password="x", handle="ada", is_verified=True))
        db.add(models.Developer(id=6, name="eve", email="eve@example.org", hashed_password="x", handle="eve", is_verified=True))
        mirror = models.Conversation(id=str(uuid.uuid4()), kind="room", title="Work room", host_registry=HOST, remote_ref=room_id,
                                     created_by_ptype="remote", created_by_id=f"lead@{HOST}")
        db.add(mirror)
        await db.flush()
        db.add(models.ConversationParticipant(conversation_id=mirror.id, ptype="developer", developer_id=5, role="member", state="active"))
        await db.commit()
        mirror_id = mirror.id

    callers = {"host": {"peer": COPY, "spiffe": BETA}, "copy": {"peer": HOST, "spiffe": None}}
    members = {"host": {"actor": _dev(1, "lead")}, "copy": {"actor": _dev(5, "ada")}}
    apps = {"http://host.test": _app(host_mk, HOST, callers["host"], members["host"]),
            "http://copy.test": _app(copy_mk, COPY, callers["copy"], members["copy"])}
    asked = []

    async def _target(db, base_url):
        return ("http://host.test" if base_url.rstrip("/") == HOST else "http://copy.test"), {}, {}

    def _client(target, kwargs):
        asked.append(target)
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=apps[target]), base_url=target)

    async def _caller_is(db, peer, url):
        return bool(peer) and bool(url) and peer.rstrip("/") == url.rstrip("/")

    async def _nothing(*a, **k):
        return None

    async def _yes(*a, **k):
        return True

    async def _iso():
        return host_mk()
    monkeypatch.setattr(chat_media, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(fed, "self_base_url", lambda: WHO.get())
    monkeypatch.setattr(fed, "federation_enabled", lambda: True)
    monkeypatch.setattr(fed, "federation_target", _target)
    monkeypatch.setattr(fed, "peer_client", _client)
    monkeypatch.setattr(fed, "peer_file_client", _client)
    monkeypatch.setattr(fed, "caller_is", _caller_is)
    monkeypatch.setattr(fed, "assert_peer_allowed", _nothing)
    monkeypatch.setattr(fed, "fed_rate_ok", _yes)
    monkeypatch.setattr(fed, "wake_after_commit", lambda db: None)
    monkeypatch.setattr(pr, "_isolated", _iso)
    monkeypatch.setattr(cs, "deliver", lambda *a, **k: None)
    monkeypatch.setattr(cs, "spawn", lambda coro, what=None: coro.close())
    from agentvault_registry.security_oauth import audit_logger as _al
    monkeypatch.setattr(_al.SecurityAuditor, "log_event", _nothing)
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "enforce")
    w = SimpleNamespace(host=host_mk, copy=copy_mk, room=room_id, mirror=mirror_id, apps=apps, callers=callers, members=members,
                        asked=asked, tmp=tmp_path)
    w.aid, w.sha, w.seq = await _post_file(w)
    yield w
    for eng in engines.values():
        await eng.dispose()
    base = create_async_engine(URL)   # the schemas this fixture built go when it ends: a later test on this database must not meet their tables
    async with base.begin() as conn:
        for schema in ("host", "copy",):
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
    await base.dispose()


async def _post_file(w, data=PICTURE, name="his-picture.png", mime="image/png", hours_ago=0):
    """The lead posts a picture in the room on the host; the host's delivery lands the same card on the copy (as receive_delivery stores it)."""
    async with w.host() as db:
        att = await chat_media.store(db, conversation_id=w.room, uploader_key="dev:1", filename=name, declared_mime=mime, data=data,
                                     thread_state="active")
        card = chat_media.media_card(att)
        conv = (await db.execute(select(models.Conversation).where(models.Conversation.id == w.room))).scalars().one()
        seq = int(conv.last_seq or 0) + 1
        conv.last_seq = seq
        when = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours_ago)
        db.add(models.ChatMessage(conversation_id=w.room, seq=seq, sender_ptype="developer", sender_id="1", kind="card", card=card,
                                  client_ref=f"c-{uuid.uuid4().hex[:16]}", created_at=when))
        await db.commit()
    async with w.copy() as db:
        conv = (await db.execute(select(models.Conversation).where(models.Conversation.id == w.mirror))).scalars().one()
        cseq = int(conv.last_seq or 0) + 1
        conv.last_seq = cseq
        db.add(models.ChatMessage(conversation_id=w.mirror, seq=cseq, sender_ptype="remote", sender_id=f"lead@{HOST}", kind="card",
                                  card=card, client_ref=f"c-{uuid.uuid4().hex[:16]}", remote_seq=seq, origin_registry=HOST,
                                  created_at=when))
        await db.commit()
    return att["attachment_id"], att["sha256"], seq


async def _open(w, aid=None, who=None):
    if who is not None:
        w.members["copy"]["actor"] = who
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=w.apps["http://copy.test"]), base_url="http://copy.test") as c:
        return await c.get(f"/api/v1/chat/attachments/{aid or w.aid}")


async def _ask_host(w, spiffe, room=None, aid=None):
    """The host's route as a registry presenting `spiffe` asks it (None: no client certificate)."""
    w.callers["host"]["spiffe"] = spiffe
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=w.apps["http://host.test"]), base_url="http://host.test") as c:
        return await c.get(f"/api/v1/federation/chat/rooms/{room or w.room}/files/{aid or w.aid}")


async def _copy_rows(w):
    async with w.copy() as db:
        return [tuple(r) for r in (await db.execute(text(
            "SELECT id, uploader_key, deleted_at IS NOT NULL FROM chat_attachments ORDER BY created_at"))).all()]


async def _log(w):
    async with w.host() as db:
        return [(r.outcome, r.reason, r.peer_name) for r in
                (await db.execute(select(models.ChatFileFetch).order_by(models.ChatFileFetch.id))).scalars().all()]


async def _host_sql(w, sql, **p):
    async with w.host() as db:
        await db.execute(text(sql), p)
        await db.commit()


def _refused(r):
    assert r.status_code == 404 and r.json() == {"detail": rf.NOT_AVAILABLE}, (r.status_code, r.text)


# ── the happy path ───────────────────────────────────────────────────────────────────────────────────────────────────


async def test_a_seated_member_opens_a_host_file_on_the_copy_it_is_fetched_once_checked_and_kept(two):
    r = await _open(two)
    assert r.status_code == 200 and r.content == PICTURE, r.text
    assert r.headers["content-disposition"].startswith("attachment") and r.headers["x-content-type-options"] == "nosniff"
    assert two.asked.count("http://host.test") == 1
    rows = await _copy_rows(two)
    assert rows == [(two.aid, f"host:{HOST}", False)]                   # kept on the copy under the card's id, marked as the host's
    r = await _open(two)
    assert r.status_code == 200 and r.content == PICTURE and two.asked.count("http://host.test") == 1   # served from the copy
    assert await _log(two) == [("served", None, "beta")]


async def test_the_host_serves_a_file_only_as_a_download(two):
    r = await _ask_host(two, BETA)
    assert r.status_code == 200 and r.content == PICTURE
    assert r.headers["content-type"] == "application/octet-stream" and r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-attachment-sha256"] == two.sha and r.headers["cache-control"] == "private, no-store"


# ── the access tests ─────────────────────────────────────────────────────────────────────────────────────────────────


async def test_a_registry_with_no_member_is_answered_as_if_no_file_existed(two):
    _refused(await _ask_host(two, GAMMA))
    assert await _log(two) == [("refused", "no_member", "gamma")]


async def test_a_member_who_left(two):
    await _host_sql(two, "UPDATE conversation_participants SET state = 'left' WHERE remote_key = :k", k=ADA)
    r = await _open(two)
    assert r.status_code == 404 and r.json()["detail"] == rf.NOT_AVAILABLE
    assert await _copy_rows(two) == [] and await _log(two) == [("refused", "no_member", "beta")]


async def test_a_deleted_message_is_gone_and_the_copy_drops_its_file(two):
    assert (await _open(two)).status_code == 200                       # the copy holds it
    await _host_sql(two, "UPDATE chat_messages SET deleted_at = now() WHERE conversation_id = :c", c=two.room)
    r = await _ask_host(two, BETA)
    assert r.status_code == 410 and r.json() == {"detail": rf.GONE}
    # the copy receives the host's delete event: the message goes, and its fetched file with it
    from agentvault_registry.services import chat_fed_events as fev
    async with two.copy() as db:
        out = await fev.receive_event(db, {"v": 1, "host_registry": HOST, "conversation": {"id": two.room},
                                           "event": {"type": "delete", "message_seq": two.seq, "at": dt.datetime.now(dt.timezone.utc).isoformat()}},
                                      HOST)
    assert out["duplicate"] is False
    assert await _copy_rows(two) == [(two.aid, f"host:{HOST}", True)]
    assert not list(two.tmp.joinpath(two.mirror).glob("*"))                 # the bytes are gone from the copy's disk
    r = await _open(two)
    assert r.status_code == 410


async def test_a_deleted_message_the_copy_never_fetched_is_gone_there_too(two):
    await _host_sql(two, "UPDATE chat_messages SET deleted_at = now() WHERE conversation_id = :c", c=two.room)
    asked = len(two.asked)
    r = await _open(two)                                                # the copy has not heard of the delete yet: it asks, the host says gone
    assert r.status_code == 410 and len(two.asked) == asked + 1
    assert await _copy_rows(two) == [(two.aid, f"host:{HOST}", True)]   # a tombstone: the next view is answered without asking
    assert (await _open(two)).status_code == 410 and len(two.asked) == asked + 1


async def test_an_expired_message_is_gone_and_the_copy_s_sweep_drops_its_file(two, monkeypatch):
    assert (await _open(two)).status_code == 200
    await _host_sql(two, "UPDATE conversations SET retention_hours = 1 WHERE id = :c", c=two.room)
    await _host_sql(two, "UPDATE chat_messages SET created_at = now() - interval '2 hours' WHERE conversation_id = :c", c=two.room)
    r = await _ask_host(two, BETA)
    assert r.status_code == 410                                         # past its window, even before the host's sweep runs
    # on the copy, its own window (the host's, kept by the copy) expires the message; the sweep drops the fetched file with it
    async with two.copy() as db:
        await db.execute(text("UPDATE conversations SET retention_hours = 1 WHERE id = :c"), {"c": two.mirror})
        await db.execute(text("UPDATE chat_messages SET created_at = now() - interval '2 hours' WHERE conversation_id = :c"),
                         {"c": two.mirror})
        await db.commit()
    from agentvault_registry.background_tasks import chat_retention_sweeper as sweeper
    monkeypatch.setattr(sweeper, "async_session_factory", two.copy)
    out = await sweeper.sweep_once()
    assert out["deleted"] == 1 and out["files_dropped"] == 1
    assert await _copy_rows(two) == [(two.aid, f"host:{HOST}", True)]


async def test_a_refused_region(two):
    await _host_sql(two, "INSERT INTO organizations (id, name, slug, owner_id, is_active, settings, created_at, updated_at) "
                         "VALUES ('org-1', 'Firm A', 'firm-a', 1, true, CAST(:s AS JSONB), now(), now())",
                    s='{"compliance_packs": {"supervisor": {"data_residency": {"regions": ["be"], "mode": "enforce"}}}}')
    await _host_sql(two, "UPDATE conversations SET org_id = 'org-1' WHERE id = :c", c=two.room)
    r = await _open(two)                                                # the copy declares de; the organization keeps its data in be
    assert r.status_code == 404 and r.json()["detail"] == rf.NOT_AVAILABLE and await _copy_rows(two) == []
    assert await _log(two) == [("refused", "residency", "beta")]
    await _host_sql(two, "UPDATE organizations SET settings = CAST(:s AS JSONB) WHERE id = 'org-1'",
                    s='{"compliance_packs": {"supervisor": {"data_residency": {"regions": ["de"], "mode": "enforce"}}}}')
    assert (await _open(two)).status_code == 200                         # the control: a region the pack keeps


async def test_a_tampered_file_is_refused_and_nothing_is_kept(two):
    async with two.host() as db:
        path = (await db.execute(text("SELECT storage_path FROM chat_attachments WHERE id = :i"), {"i": two.aid})).scalar_one()
    with open(path, "r+b") as fh:                                       # the host's stored bytes no longer match the card
        fh.seek(20)
        fh.write(b"\x00\x01\x02")
    r = await _open(two)
    assert r.status_code == 502 and "not the file its message names" in r.json()["detail"]
    assert await _copy_rows(two) == [] and not two.tmp.joinpath(two.mirror).exists()


async def test_a_request_without_the_federation_identity(two):
    _refused(await _ask_host(two, None))
    assert await _log(two) == [("refused", "no_identity", None)]


async def test_the_identity_is_the_client_certificate_alone():
    """The route's identity is the mTLS certificate: a licence header or the internal secret is no identity here."""
    from starlette.requests import Request
    from agentvault_registry.routers import chat_federation as fedroute
    req = Request({"type": "http", "method": "GET", "path": "/", "headers": [(b"x-federation-license", b"tpl_x"),
                                                                               (b"x-federation-secret", b"s"),
                                                                               (b"x-federation-spiffe-id", BETA.encode())]})
    assert await fedroute.mtls_peer_identity(req) is None



async def test_a_certificate_header_without_this_frame_s_terminator_is_no_identity(monkeypatch):
    """A certificate is public: a forwarded certificate header is believed only beside this frame's terminator marker (core.mtls_auth), so one
    sent through any other door, a console vhost included, names nobody here."""
    import datetime as _dt
    from urllib.parse import quote
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    from starlette.requests import Request
    from agentvault_registry.routers import chat_federation as fedroute
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "forged")])
    now = _dt.datetime.now(_dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1)
            .not_valid_before(now - _dt.timedelta(minutes=1)).not_valid_after(now + _dt.timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.UniformResourceIdentifier(BETA)]), critical=False)
            .sign(key, hashes.SHA256()))
    pem = quote(cert.public_bytes(serialization.Encoding.PEM).decode(), safe="")
    req = Request({"type": "http", "method": "GET", "path": "/", "headers": [(b"x-ssl-client-cert", pem.encode()),
                                                                               (b"x-ssl-client-verify", b"SUCCESS")]})
    assert await fedroute.mtls_peer_identity(req) is None


async def test_an_operator_sharing_the_copy_s_or_the_host_s_trust_domain(two):
    for spiffe, name in ((BETA_OP, "betaop"), (HOST_OP, "hostop"), (HOST_SELF, None)):
        _refused(await _ask_host(two, spiffe))
    assert await _log(two) == [("refused", "no_member", "betaop"), ("refused", "no_member", "hostop"), ("refused", "unbound", None)]
    assert (await _ask_host(two, BETA)).status_code == 200              # the control: the member's own registry


async def test_a_member_of_the_copy_who_is_not_seated_is_refused_and_the_host_is_never_asked(two):
    r = await _open(two, who=_dev(6, "eve"))
    assert r.status_code == 403 and two.asked == [] and await _log(two) == []


async def test_files_stay_on_the_host_when_the_room_says_so(two):
    async with two.host() as db:
        with pytest.raises(cs.ChatError) as e:                          # the owner's act, not a moderator's
            await rooms.room_action(db, two.room, cs.Actor("developer", developer_id=2, display_name="mod"), "files", value="host")
        assert e.value.status_code == 403
        out = await rooms.room_action(db, two.room, cs.Actor("developer", developer_id=1, display_name="lead"), "files", value="host")
        await db.commit()
    assert out["files_stay_on_host"] is True and out["system_message"]["card"]["action"] == "files"
    assert cs._system_sentence("room.files", out["system_message"]["card"]) == "lead kept this room's files on its host: other registries do not copy them"
    async with two.host() as db:                                       # the setting rides every delivery to the copies
        conv = (await db.execute(select(models.Conversation).where(models.Conversation.id == two.room))).scalars().one()
        msg = (await db.execute(select(models.ChatMessage).where(models.ChatMessage.conversation_id == two.room))).scalars().first()
        assert fed.message_envelope(conv, msg, "lead", [])["conversation"]["files_stay_on_host"] is True
    _refused(await _ask_host(two, BETA))                                # the host refuses even a member's registry
    async with two.copy() as db:
        await db.execute(text("UPDATE conversations SET files_stay_on_host = true WHERE id = :c"), {"c": two.mirror})
        await db.commit()
    asked = len(two.asked)
    r = await _open(two)
    assert r.status_code == 409 and r.json()["detail"] == rf.STAYS_ON_HOST and len(two.asked) == asked   # the copy never asks
    async with two.host() as db:
        out = await rooms.room_action(db, two.room, cs.Actor("developer", developer_id=1, display_name="lead"), "files", value="copies")
        await db.commit()
    assert out["files_stay_on_host"] is False
    assert (await _ask_host(two, BETA)).status_code == 200


async def test_no_answer_tells_an_outsider_a_file_exists(two):
    other = str(uuid.uuid4())
    answers = [await _ask_host(two, GAMMA), await _ask_host(two, GAMMA, aid=other), await _ask_host(two, GAMMA, room=str(uuid.uuid4())),
               await _ask_host(two, None), await _ask_host(two, BETA_OP),
               await _ask_host(two, BETA, aid=other), await _ask_host(two, BETA, room=str(uuid.uuid4()))]
    seen = {(r.status_code, r.content, r.headers.get("content-type"), r.headers.get("content-length")) for r in answers}
    assert len(seen) == 1, seen
    _refused(answers[0])


async def test_an_outsider_never_learns_that_a_file_s_line_was_deleted(two):
    """A 410 is an answer only to a registry the room entitles: to anyone else a deleted line's file is one more file that is not there."""
    await _host_sql(two, "UPDATE chat_messages SET deleted_at = now() WHERE conversation_id = :c", c=two.room)
    gone, missing = await _ask_host(two, GAMMA), await _ask_host(two, GAMMA, aid=str(uuid.uuid4()))
    _refused(gone)
    assert (gone.content, gone.headers.get("content-length")) == (missing.content, missing.headers.get("content-length"))
    for spiffe in (None, BETA_OP, HOST_OP, HOST_SELF):
        _refused(await _ask_host(two, spiffe))
    assert (await _ask_host(two, BETA)).status_code == 410             # the control: the member's own registry is told it is gone


# ── the copy's own rules ─────────────────────────────────────────────────────────────────────────────────────────────


async def test_the_copy_s_own_size_cap_applies(two, monkeypatch):
    monkeypatch.setattr(rf, "copy_max_bytes", lambda: 1024)
    r = await _open(two)
    assert r.status_code == 413 and "1 KB" in r.json()["detail"] and await _copy_rows(two) == []


async def test_every_fetch_is_logged_on_the_host(two):
    await _ask_host(two, BETA)
    await _ask_host(two, GAMMA)
    await _host_sql(two, "UPDATE chat_messages SET deleted_at = now() WHERE conversation_id = :c", c=two.room)
    await _ask_host(two, BETA)
    assert await _log(two) == [("served", None, "beta"), ("refused", "no_member", "gamma"), ("gone", "message_gone", "beta")]
    async with two.host() as db:
        row = (await db.execute(select(models.ChatFileFetch).order_by(models.ChatFileFetch.id))).scalars().first()
    assert (row.conversation_id, row.attachment_id, row.peer_identity) == (two.room, two.aid, BETA)


async def test_a_file_the_copy_holds_is_served_only_while_a_live_message_names_it(two):
    assert (await _open(two)).status_code == 200
    async with two.copy() as db:                                       # the copy's line goes (a take-back the copy applied, a sweep)
        await db.execute(text("DELETE FROM chat_messages WHERE conversation_id = :c"), {"c": two.mirror})
        await db.commit()
    r = await _open(two)
    assert r.status_code == 410 and await _copy_rows(two) == [(two.aid, f"host:{HOST}", True)]
