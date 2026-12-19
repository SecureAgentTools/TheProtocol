"""V0686 86-FX: Administration > Files on a REAL Postgres, through the real routes (routers/admin_files.py, services/admin_files.py).

  * each kind is listed from its own store: chat files (an upload, a file kept on its host, a relayed copy from a member's
    home, a copy fetched from a room's host, a removed file), an organization's logo, a room's logo, a bundle and the
    registry card's icon, each with its state and whether its bytes are where they should be;
  * the uploader join: a developer (id, name, email), an agent (DID, card name, its developer), a member of another
    registry, the room's host; an organization logo's uploader read from the audit row its upload wrote, a room logo's
    from the room's set_logo line; the place join (the conversation and its title, its organization);
  * paging with ties: files with the same time and the same size, across kinds, page in a total order, every file on
    exactly one page, for each sort and both directions;
  * the orphan count: a file on disk no row names, a row whose file is gone, a bundle the cleaner set aside;
  * the summary: totals per kind and state (the bytes held leave out removed files), top uploaders, 30 days, the daily
    chat quota and the bundle quota (a developer's own row and the defaults), the tree (capped, counted, or left out);
  * one row per file when two agents rows differ only in the case of their DID;
  * a folder the registry may not read: the walk says it is incomplete and calls nothing missing; a folder too big for one
    read: the walk stops at its cap and says so, and the cap counts folders as well as files;
  * the flag: admin_platform (or a full admin) reads; no flag, or another admin flag, is refused; every read writes its
    audit row (a refused or failed read too, with outcome failure), and nothing else is written;
  * through the real gate (a session token; the developer row loaded into the request's own session): a refused read and a
    read whose SQL failed midway still write the row naming who read, though the rollback expired that row, and every row
    names the address the registry's own edge saw;
  * every filter's bound is the service's (too long, too small, too large: refused in its words, with the row); the two
    refusals the framework keeps (a number that is not one, a tree that is not true or false) write none;
  * a row naming a path outside its store (in a folder whose name starts with the store's too), a link leading out of it (a
    file or a folder), a key climbing out of the bundle folder: never read as its file, counted apart; a link in the store's
    folder is not a stored file and is never walked into; place=none and uploader=none.

RED on 60a86699b: the routes and services/admin_files.py do not exist. RED on 1b0e22686: the gate and address test (the
rollback expired the developer row, reading its id raised: a 500 and no row; the address was the peer's) and the bounds test
(the route's own parameter checks refused before the handler, with no row).
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import os
import uuid
from types import SimpleNamespace

import pytest

DB = os.environ.get("ORGS_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

ADA, BO, ADMIN, SUPPORT, MEMBER = 1, 2, 3, 4, 5
AGENT = "did:theprotocol:files.test:courier-0001"
ORG = "org-halden"
ROOM, VAULT, FAR, DM = "conv-ops", "conv-vault", "conv-far", "conv-dm"
T0 = dt.datetime(2026, 12, 10, 9, 0, tzinfo=dt.timezone.utc)
PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(64))

ATTACHMENTS_DDL = (
    "CREATE TABLE chat_attachments (id varchar(36) PRIMARY KEY, conversation_id varchar(36) NOT NULL, "
    "uploader_key varchar(255) NOT NULL, filename varchar(255) NOT NULL, mime varchar(120) NOT NULL, bytes bigint NOT NULL, "
    "sha256 varchar(64) NOT NULL, storage_path varchar(500) NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), "
    "deleted_at timestamptz, CONSTRAINT uq_chat_attachment_conv_sha UNIQUE (conversation_id, sha256))")
BUNDLES_DDL = (  # migration 0075's agent_bundles, the columns the explorer reads
    "CREATE TABLE agent_bundles (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), "
    "bundle_kind varchar(16) NOT NULL CHECK (bundle_kind IN ('snapshot','template','migration')), name varchar(160) NOT NULL, "
    "manifest_json jsonb NOT NULL DEFAULT '{}'::jsonb, bundle_sha256 varchar(64) NOT NULL, bundle_size_bytes bigint NOT NULL, "
    "storage_key varchar(255) NOT NULL, source_dev_id integer REFERENCES developers(id) ON DELETE SET NULL, source_org_id uuid, "
    "source_did varchar(160), visibility varchar(16) NOT NULL DEFAULT 'private', "
    "created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now())")
QUOTAS_DDL = (
    "CREATE TABLE developer_quotas (developer_id integer PRIMARY KEY REFERENCES developers(id) ON DELETE CASCADE, "
    "max_bundle_count integer NOT NULL DEFAULT 100, max_bundle_total_bytes bigint NOT NULL DEFAULT 1073741824, "
    "max_individual_bundle_bytes bigint NOT NULL DEFAULT 104857600, bundle_create_rate_per_day integer NOT NULL DEFAULT 10, "
    "custom_quota_reason text, updated_at timestamptz NOT NULL DEFAULT now())")


def _dev(i, **flags):
    base = dict(id=i, email=f"dev{i}@files.test", name=f"dev{i}", is_admin=False, admin_treasury=False, admin_support=False,
                admin_enforcement=False, admin_federation=False, admin_platform=False, admin_regulator=False,
                must_change_password=False, two_fa_enabled=True)
    base.update(flags)
    return SimpleNamespace(**base)


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


@pytest.fixture
async def world(monkeypatch, tmp_path):
    from agentvault_registry import models
    from agentvault_registry.security_oauth import audit_logger
    from agentvault_registry.services import chat_media
    chat_root, bundle_root = tmp_path / "chat", tmp_path / "bundles"
    monkeypatch.setattr(chat_media, "DATA_ROOT", chat_root)
    monkeypatch.setenv("BUNDLE_STORAGE_DIR", str(bundle_root))
    engine = create_async_engine(DB, pool_size=4)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        values = ", ".join(f"'{e.value}'" for e in audit_logger.SecurityEventType)
        await conn.execute(text(f"CREATE TYPE security_event_type AS ENUM ({values})"))
        await conn.run_sync(audit_logger.Base.metadata.create_all)                 # the audit trail, as production has it
        await conn.execute(text(ATTACHMENTS_DDL))
        await conn.execute(text(BUNDLES_DDL))
        await conn.execute(text(QUOTAS_DDL))
    mk = async_sessionmaker(engine, expire_on_commit=False)

    def disk(rel: str, data: bytes, root=chat_root) -> str:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return str(p)

    files = {}
    async with mk() as s:
        for i, name in ((ADA, "ada"), (BO, "bo"), (ADMIN, "root"), (SUPPORT, "desk"), (MEMBER, "mem")):
            s.add(models.Developer(id=i, name=name, email=f"{name}@files.test", hashed_password="x", handle=name,
                                   is_verified=True, display_name=name.title(), admin_platform=(i == ADMIN),
                                   admin_support=(i == SUPPORT)))
        await s.flush()
        s.add(models.Organization(id=ORG, name="Halden Analytics", slug="halden", owner_id=ADA))
        await s.flush()
        s.add(models.Agent(did=AGENT, client_id="c-courier", hashed_client_secret="x", creator_developer_id=BO, status="active"))
        await s.flush()
        s.add(models.AgentCard(id=uuid.uuid4(), agent_did=AGENT, developer_id=BO, name="Courier", description="d",
                               card_data={"name": "Courier"}, is_active=True))
        for cid, kind, title, org, host, stays in ((ROOM, "room", "Ops room", ORG, None, False),
                                                   (VAULT, "room", "Vault", None, None, True),
                                                   (FAR, "room", "Far room", None, "https://host.example", False),
                                                   (DM, "dm", None, None, None, False)):
            s.add(models.Conversation(id=cid, kind=kind, title=title, org_id=org, host_registry=host,
                                      remote_ref=("ref-far" if host else None), files_stay_on_host=stays,
                                      created_by_ptype="developer", created_by_id=str(ADA)))
        await s.flush()

        def att(aid, conv, key, name, data, *, mime="application/pdf", at=T0, removed=False, write=True):
            sha = _sha(data)
            path = disk(f"{conv}/{sha}.pdf", data) if write else str(chat_root / conv / f"{sha}.pdf")
            files[aid] = {"sha": sha, "path": path, "size": len(data)}
            return s.execute(text(
                "INSERT INTO chat_attachments (id, conversation_id, uploader_key, filename, mime, bytes, sha256, storage_path, "
                "created_at, deleted_at) VALUES (:i, :c, :u, :f, :m, :b, :s, :p, :at, :d)"),
                {"i": aid, "c": conv, "u": key, "f": name, "m": mime, "b": len(data), "s": sha,
                 "p": ("" if removed else path), "at": at, "d": (at + dt.timedelta(hours=1)) if removed else None})

        await att("c-up", ROOM, f"dev:{ADA}", "report.pdf", b"report-bytes", at=T0)
        await att("c-agent", ROOM, f"agt:{AGENT}", "manifest.pdf", b"agent-bytes", at=T0 + dt.timedelta(minutes=1),
                  write=False)                                                    # its file is gone: a missing file
        await att("c-kept", VAULT, f"dev:{ADA}", "vault.pdf", b"vault-bytes", at=T0 + dt.timedelta(minutes=2))
        await att("c-relayed", ROOM, "ada5@https://b.example", "from-home.pdf", b"relayed-bytes",
                  at=T0 + dt.timedelta(minutes=3))
        await att("c-fetched", FAR, "host:https://host.example", "far.pdf", b"fetched-bytes", at=T0 + dt.timedelta(minutes=4))
        await att("c-removed", ROOM, f"dev:{ADA}", "old.pdf", b"removed-bytes", at=T0 + dt.timedelta(minutes=5),
                  removed=True, write=False)
        await att("c-dm", DM, f"dev:{BO}", "note.pdf", b"dm-bytes", at=T0 + dt.timedelta(minutes=6))
        disk(f"{ROOM}/{'f' * 64}.pdf", b"nobody-names-me")                          # an orphan file on disk
        for i, outcome in enumerate(("served", "served", "refused")):
            s.add(models.ChatFileFetch(at=T0 + dt.timedelta(hours=2, minutes=i), conversation_id=ROOM, attachment_id="c-up",
                                       peer_identity="spiffe://b.test/service/registry", peer_name="b", outcome=outcome,
                                       reason=None if outcome == "served" else "no_seat"))
        s.add(models.ChatFileFetch(at=T0 + dt.timedelta(hours=3), conversation_id=FAR, attachment_id="c-up",
                                   peer_identity="spiffe://b.test/service/registry", peer_name="b", outcome="refused",
                                   reason="not_in_room"))              # asked through another room: not a fetch of this file
        # an organization's logo, its uploader on the audit row the upload wrote
        s.add(models.OrganizationLogo(organization_id=ORG, content_type="image/png", data=PNG, sha256=_sha(PNG), size=len(PNG),
                                      updated_at=T0 + dt.timedelta(minutes=10)))
        await s.execute(text(
            "INSERT INTO security_audit_logs (id, timestamp, event_type, actor_type, actor_id, target_type, target_id, action, "
            "outcome, severity, details) VALUES (:i, :t, 'suspicious_activity', 'developer', :a, 'organization', :o, 'org.logo', "
            "'success', 'info', :d)"),
            {"i": str(uuid.uuid4()), "t": (T0 + dt.timedelta(minutes=10, seconds=1)).replace(tzinfo=None), "a": str(ADA),
             "o": ORG, "d": '{"sha256": "%s", "size": %d}' % (_sha(PNG), len(PNG))})
        # a room's logo, its uploader on the room's set_logo line
        s.add(models.ChatRoomLogo(conversation_id=ROOM, content_type="image/png", data=PNG + b"r", sha256=_sha(PNG + b"r"),
                                  size=len(PNG) + 1, updated_at=T0 + dt.timedelta(minutes=11)))
        s.add(models.ChatMessage(id="m-logo", conversation_id=ROOM, seq=1, sender_ptype="agent", sender_id=AGENT, kind="system",
                                 body="room.set_logo", card={"by": f"agt:{AGENT}", "by_name": "Courier", "action": "set_logo"},
                                 client_ref="r-logo"))
        # the registry card's icon
        s.add(models.RegistryCardAsset(kind="icon", content=PNG + b"i", mime="image/png", ext="png", sha256=_sha(PNG + b"i"),
                                       size_bytes=len(PNG) + 1, updated_at=T0 + dt.timedelta(minutes=12), updated_by=ADMIN))
        await s.flush()
        # two bundles of ada's (one on disk, one whose file is gone), one of bo's; a file the cleaner set aside
        b1, b2, b3 = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
        disk(f"snapshots/{b1[:2]}/{b1}.tpb", b"t" * 300, root=bundle_root)
        disk(f"_orphans/{b2}.tpb_1765000000", b"q" * 40, root=bundle_root)
        for bid, dev, size, key, org in ((b1, ADA, 300, f"snapshots/{b1[:2]}/{b1}.tpb", None),
                                         (b2, ADA, 500, f"templates/{b2[:2]}/{b2}.tpb", None),
                                         (b3, BO, 100, f"migrations/{b3}.tpb", None)):
            await s.execute(text(
                "INSERT INTO agent_bundles (id, bundle_kind, name, bundle_sha256, bundle_size_bytes, storage_key, source_dev_id, "
                "source_did, created_at) VALUES (:i, :k, :n, :s, :b, :key, :d, :did, :at)"),
                {"i": bid, "k": key.split("/")[0].rstrip("s"), "n": f"bundle-{bid[:4]}", "s": _sha(bid.encode()), "b": size,
                 "key": key, "d": dev, "did": AGENT if dev == ADA else None, "at": T0 + dt.timedelta(minutes=20)})
        await s.execute(text("INSERT INTO developer_quotas (developer_id, max_bundle_count, max_bundle_total_bytes) "
                             "VALUES (:d, 4, 1000)"), {"d": ADA})
        await s.commit()
    yield SimpleNamespace(mk=mk, engine=engine, chat_root=chat_root, bundle_root=bundle_root, files=files,
                          bundles={"b1": b1, "b2": b2, "b3": b3})
    await engine.dispose()


def _client(w, who):
    from fastapi import FastAPI
    from agentvault_registry import database, security
    from agentvault_registry.errors import register_error_handlers
    from agentvault_registry.routers import admin_files
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(admin_files.router, prefix="/api/v1")

    async def get_db():
        async with w.mk() as s:
            yield s
    app.dependency_overrides[database.get_db] = get_db
    app.dependency_overrides[security.get_current_developer] = lambda: who
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://registry.test")


async def _list(w, who=None, **params):
    async with _client(w, who or _dev(ADMIN, admin_platform=True)) as c:
        r = await c.get("/api/v1/admin/files", params=params)
    assert r.status_code == 200, r.text
    return r.json()


async def _all(w, **params):
    out, off = [], 0
    while True:
        page = await _list(w, offset=off, limit=params.pop("limit", 200), **params)
        out += page["items"]
        if page["next_offset"] is None:
            return out
        off = page["next_offset"]


async def test_each_kind_from_its_store_with_its_state(world):
    items = {i["uid"]: i for i in await _all(world)}
    assert {i["kind"] for i in items.values()} == {"chat", "org_logo", "room_logo", "bundle", "card_image"}
    state = {uid: i["state"] for uid, i in items.items()}
    assert state["chat:c-up"] == "stored" and state["chat:c-dm"] == "stored"
    assert state["chat:c-kept"] == "kept_on_host"            # a room hosted here that keeps its files on its host
    assert state["chat:c-relayed"] == "relayed"              # a member's file its home relayed into a room hosted here
    assert state["chat:c-fetched"] == "relayed"              # a copy fetched from the room's host
    assert state["chat:c-removed"] == "removed" and items["chat:c-removed"]["removed_at"]
    assert items["chat:c-up"]["on_disk"] is True and items["chat:c-agent"]["on_disk"] is False
    assert items["chat:c-removed"]["on_disk"] is False
    logo = items[f"org_logo:{ORG}"]
    assert (logo["storage"], logo["on_disk"], logo["stored_bytes"], logo["size"]) == ("database", None, len(PNG), len(PNG))
    assert logo["preview_url"].startswith(f"/api/v1/organizations/{ORG}/logo?v=") and logo["content_readable_by"] == "public"
    assert items[f"room_logo:{ROOM}"]["preview_url"].startswith(f"/api/v1/chat/rooms/{ROOM}/logo?v=")
    card = items["card_image:icon"]
    assert (card["name"], card["subtype"], card["type"]) == ("icon.png", "icon", "image/png")
    b1 = items[f"bundle:{world.bundles['b1']}"]
    assert (b1["type"], b1["subtype"], b1["on_disk"], b1["size"]) == ("application/x-theprotocol-bundle", "snapshot", True, 300)
    assert items[f"bundle:{world.bundles['b2']}"]["on_disk"] is False
    up = items["chat:c-up"]
    assert (up["name"], up["type"], up["size"], up["sha256"]) == ("report.pdf", "application/pdf", 12, world.files["c-up"]["sha"])
    assert up["preview_url"] is None and up["content_readable_by"] == "room"     # a chat file's content stays its room's
    assert up["fetches"] == {"served": 2, "refused": 1, "gone": 0, "last_at": up["fetches"]["last_at"]}
    assert up["fetches"]["last_at"].startswith("2026-12-10T11:02")


async def test_the_uploader_and_the_place(world):
    items = {i["uid"]: i for i in await _all(world)}
    ada = {"id": ADA, "name": "ada", "email": "ada@files.test"}
    assert items["chat:c-up"]["uploader"]["kind"] == "developer"
    assert items["chat:c-up"]["uploader"]["developer"] == ada
    agent = items["chat:c-agent"]["uploader"]
    assert agent["kind"] == "agent"
    assert agent["agent"] == {"did": AGENT, "name": "Courier", "developer": {"id": BO, "name": "bo", "email": "bo@files.test"}}
    assert items["chat:c-relayed"]["uploader"]["remote"] == {"address": "ada5", "registry": "https://b.example"}
    assert items["chat:c-fetched"]["uploader"] == {"key": "host:https://host.example", "kind": "host", "developer": None,
                                                    "agent": None, "remote": None, "host": "https://host.example"}
    assert items[f"org_logo:{ORG}"]["uploader"]["developer"] == ada               # from the org.logo audit row
    assert items[f"room_logo:{ROOM}"]["uploader"]["agent"]["did"] == AGENT       # from the room's set_logo line
    assert items[f"bundle:{world.bundles['b1']}"]["uploader"]["developer"] == ada
    assert items[f"bundle:{world.bundles['b1']}"]["place"]["agent"] == {"did": AGENT, "name": "Courier"}
    assert items["card_image:icon"]["uploader"]["developer"]["id"] == ADMIN
    place = items["chat:c-up"]["place"]
    assert place["conversation"] == {"id": ROOM, "title": "Ops room", "kind": "room", "host": None}
    assert place["organization"] == {"id": ORG, "name": "Halden Analytics", "slug": "halden", "listed": False}
    assert items["chat:c-fetched"]["place"]["conversation"]["host"] == "https://host.example"
    assert items[f"org_logo:{ORG}"]["place"]["organization"]["name"] == "Halden Analytics"
    assert items["card_image:icon"]["place"]["card"] is True


async def test_filters_and_search(world):
    async def uids(**p):
        return {i["uid"] for i in (await _list(world, limit=200, **p))["items"]}
    assert await uids(kind="org_logo,room_logo") == {f"org_logo:{ORG}", f"room_logo:{ROOM}"}
    assert await uids(kind="chat", state="relayed") == {"chat:c-relayed", "chat:c-fetched"}
    assert await uids(uploader=f"agt:{AGENT.upper()}") == {"chat:c-agent", f"room_logo:{ROOM}"}
    assert await uids(uploader=f"dev:{BO}") == {"chat:c-dm", f"bundle:{world.bundles['b3']}"}
    assert await uids(place=f"conv:{VAULT}") == {"chat:c-kept"}
    assert await uids(place=f"org:{ORG}", kind="chat") == {"chat:c-up", "chat:c-agent", "chat:c-relayed", "chat:c-removed"}
    assert await uids(place="card") == {"card_image:icon"}
    assert await uids(type="image/") == {f"org_logo:{ORG}", f"room_logo:{ROOM}", "card_image:icon"}
    assert await uids(size_min=300, size_max=300) == {f"bundle:{world.bundles['b1']}"}
    assert await uids(q="bo@files") == {"chat:c-dm", f"bundle:{world.bundles['b3']}", "chat:c-agent", f"room_logo:{ROOM}"}
    assert await uids(q="Far ROOM") == {"chat:c-fetched"}
    assert await uids(q="50%") == set()                                         # a % is a character, not a wildcard
    assert await uids(since="2026-12-10T09:05:00Z", until="2026-12-10T09:06:00Z") == {"chat:c-removed"}
    page = await _list(world, kind="chat", q="report", uploader=f"dev:{ADA}")
    assert page["filters"] == {"kind": ["chat"], "uploader": f"dev:{ADA}", "q": "report"} and page["total"] == 1
    async with _client(world, _dev(ADMIN, admin_platform=True)) as c:
        for bad in ({"sort": "owner"}, {"order": "up"}, {"kind": "avatar"}, {"state": "lost"}, {"place": "room:x"},
                    {"since": "yesterday"}):
            r = await c.get("/api/v1/admin/files", params=bad)
            assert r.status_code == 422, (bad, r.text)


async def test_paging_with_ties_is_a_partition(world):
    from agentvault_registry.models import OrganizationLogo
    async with world.mk() as s:
        for n in range(9):                                       # nine chat files with one time and one size
            data = b"tie-%02d" % n
            await s.execute(text(
                "INSERT INTO chat_attachments (id, conversation_id, uploader_key, filename, mime, bytes, sha256, storage_path, "
                "created_at) VALUES (:i, :c, :u, :f, 'application/pdf', 6, :s, :p, :at)"),
                {"i": f"tie-{n}", "c": ROOM, "u": f"dev:{ADA}", "f": "same.pdf", "s": _sha(data), "p": "", "at": T0})
        s.add(OrganizationLogo(organization_id="org-tie", content_type="image/png", data=b"x" * 6, sha256=_sha(b"tie"), size=6,
                               updated_at=T0))                    # and a logo with the same time and size, another kind
        from agentvault_registry.models import Organization
        s.add(Organization(id="org-tie", name="Tie", slug="tie", owner_id=ADA))
        await s.commit()
    everything = {i["uid"] for i in await _all(world)}
    for sort in ("created", "size", "name", "kind"):
        for order in ("asc", "desc"):
            seen = []
            for off in range(0, len(everything) + 3, 3):
                page = await _list(world, sort=sort, order=order, limit=3, offset=off)
                seen += [i["uid"] for i in page["items"]]
                assert page["total"] == len(everything)
            assert len(seen) == len(set(seen)) == len(everything), (sort, order)
            again = []
            for off in range(0, len(everything) + 3, 3):
                again += [i["uid"] for i in (await _list(world, sort=sort, order=order, limit=3, offset=off))["items"]]
            assert again == seen, f"{sort} {order}: the order is not total"
    newest = (await _list(world, limit=50))["items"]
    ties = [i["uid"] for i in newest if i["created"].startswith("2026-12-10T09:00:00")]
    assert ties == sorted(ties, key=lambda u: (u.split(":")[0], u.split(":", 1)[1]), reverse=True)


async def test_the_summary(world):
    async with _client(world, _dev(ADMIN, admin_platform=True)) as c:
        r = await c.get("/api/v1/admin/files/summary")
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["kinds"]["chat"]["files"] == 7
    assert s["kinds"]["chat"]["states"]["relayed"] == {"files": 2, "bytes": len(b"relayed-bytes") + len(b"fetched-bytes")}
    assert s["kinds"]["bundle"] == {"files": 3, "bytes": 900, "held": {"files": 3, "bytes": 900},
                                    "states": {"stored": {"files": 3, "bytes": 900}}}
    assert s["totals"]["files"] == 7 + 1 + 1 + 3 + 1
    # the bytes held leave out the removed file: its bytes were deleted, its row stays
    chat_all = sum(len(b) for b in (b"report-bytes", b"agent-bytes", b"vault-bytes", b"relayed-bytes", b"fetched-bytes",
                                    b"removed-bytes", b"dm-bytes"))
    assert s["kinds"]["chat"]["bytes"] == chat_all
    assert s["kinds"]["chat"]["held"] == {"files": 6, "bytes": chat_all - len(b"removed-bytes")}
    assert s["kinds"]["chat"]["states"]["removed"] == {"files": 1, "bytes": len(b"removed-bytes")}
    assert s["totals"]["removed"] == {"files": 1, "bytes": len(b"removed-bytes")}
    assert s["totals"]["held"] == {"files": s["totals"]["files"] - 1, "bytes": s["totals"]["bytes"] - len(b"removed-bytes")}
    chat = s["stores"]["chat"]
    assert chat["orphan_files"]["count"] == 1 and chat["orphan_files"]["named"] == [f"{ROOM}/{'f' * 64}.pdf"]
    assert chat["missing_files"]["count"] == 1 and chat["missing_files"]["named"][0]["id"] == "c-agent"
    assert chat["rows"] == 6 and chat["disk_files"] == 6 and chat["scan_complete"] is True
    assert chat["unreadable_folders"] == 0 and chat["unreadable_files"] == 0 and chat["scan_capped"] is False
    assert "folder" not in chat                                               # no host path in the answer
    bundle = s["stores"]["bundle"]
    assert bundle["missing_files"]["count"] == 2 and bundle["orphan_files"]["count"] == 0
    assert {m["id"] for m in bundle["missing_files"]["named"]} == {world.bundles["b2"], world.bundles["b3"]}
    assert bundle["quarantined"] == {"files": 1, "bytes": 40}
    assert s["stores"]["database"]["org_logo"] == {"rows": 1, "row_bytes": len(PNG), "stored_bytes": len(PNG)}
    top = s["top_uploaders"]["by_bytes"][0]
    assert top["uploader"]["developer"]["id"] == ADA and top["bytes"] == 800 + 12 + 11 + len(PNG)
    assert [e["uploader"]["key"] for e in s["top_uploaders"]["by_count"]][:1] == [f"dev:{ADA}"]
    assert len(s["per_day"]) == 30
    quota = s["bundle_quota"]["developers"]
    assert quota[0]["key"] == f"dev:{ADA}" and quota[0]["quota"]["is_default"] is False
    assert (quota[0]["bundles"], quota[0]["bytes"], quota[0]["count_pct"], quota[0]["bytes_pct"]) == (2, 800, 50.0, 80.0)
    assert quota[1]["key"] == f"dev:{BO}" and quota[1]["quota"]["is_default"] is True
    assert quota[1]["quota"]["max_bundle_count"] == 100
    from agentvault_registry.routers import bundles_admin
    from agentvault_registry.services import admin_files as af
    async with world.mk() as db:                              # the defaults the bundle admin answers with
        own = await bundles_admin.get_dev_quota(developer_id=BO, _admin=None, db=db)
    assert own["is_default"] is True
    assert {k: quota[1]["quota"][k] for k in af.BUNDLE_QUOTA_DEFAULTS} == {k: own[k] for k in af.BUNDLE_QUOTA_DEFAULTS}
    groups = {(g["kind"], g["uploader"]["key"], g["place"]["key"]): g for g in s["tree"]}
    assert groups[("chat", f"dev:{ADA}", f"conv:{ROOM}")]["files"] == 2
    assert groups[("chat", f"dev:{ADA}", f"conv:{ROOM}")]["place"]["label"] == "Ops room"
    assert groups[("card_image", f"dev:{ADMIN}", "card")]["files"] == 1
    assert s["tree_included"] is True and s["tree_truncated"] is False and s["tree_total"] == len(s["tree"])
    assert groups[("chat", f"dev:{ADA}", f"conv:{ROOM}")]["place"]["organization"] == {"id": ORG, "name": "Halden Analytics",
                                                                                     "listed": False}


async def test_the_tree_is_capped_in_the_read_and_can_be_left_out(world, monkeypatch):
    from agentvault_registry.services import admin_files as af
    async with _client(world, _dev(ADMIN, admin_platform=True)) as c:
        whole = (await c.get("/api/v1/admin/files/summary")).json()
        monkeypatch.setattr(af, "TREE_CAP", 3)
        capped = (await c.get("/api/v1/admin/files/summary")).json()
        bare = (await c.get("/api/v1/admin/files/summary", params={"tree": "false"})).json()
    assert len(whole["tree"]) == whole["tree_total"] > 3
    assert capped["tree_total"] == whole["tree_total"] and capped["tree_truncated"] is True
    assert capped["tree"] == whole["tree"][:3]                       # the biggest groups, in the same order
    assert bare["tree_included"] is False and not {"tree", "tree_total", "tree_truncated"} & set(bare)
    assert bare["kinds"] == whole["kinds"] and bare["stores"] == whole["stores"]


async def test_a_listed_organization_is_named_as_listed(world):
    async with world.mk() as s:
        await s.execute(text("UPDATE organizations SET settings = CAST(:j AS json) WHERE id = :o"),
                        {"j": '{"public_listing": true}', "o": ORG})
        await s.commit()
    items = {i["uid"]: i for i in await _all(world)}
    assert items["chat:c-up"]["place"]["organization"]["listed"] is True
    assert items[f"org_logo:{ORG}"]["place"]["organization"]["listed"] is True


async def test_two_agents_rows_whose_did_differs_only_in_case_make_one_row_per_file(world):
    from agentvault_registry import models
    async with world.mk() as s:                                # an imported row beside the agent, its DID in upper case
        s.add(models.Agent(did=AGENT.replace("courier", "COURIER"), client_id="c-courier-2", hashed_client_secret="x",
                           creator_developer_id=ADA, status="active"))
        await s.commit()
    every = await _all(world)
    uids = [i["uid"] for i in every]
    assert len(uids) == len(set(uids)) == 13
    page = await _list(world, uploader=f"agt:{AGENT}")
    assert page["total"] == 2 and sorted(i["uid"] for i in page["items"]) == sorted(["chat:c-agent", f"room_logo:{ROOM}"])
    agent = next(i for i in every if i["uid"] == "chat:c-agent")["uploader"]["agent"]
    assert agent["did"] == AGENT and agent["developer"]["id"] == BO      # the row whose DID is as written
    async with _client(world, _dev(ADMIN, admin_platform=True)) as c:
        s = (await c.get("/api/v1/admin/files/summary")).json()
    assert s["totals"]["files"] == 13
    tops = [e for e in s["top_uploaders"]["by_count"] if e["uploader"]["key"] == f"agt:{AGENT}"]
    assert len(tops) == 1 and tops[0]["uploader"]["agent"]["developer"]["id"] == BO
    keys = [(g["kind"], g["uploader"]["key"], g["place"]["key"]) for g in s["tree"]]
    assert len(keys) == len(set(keys))


async def test_a_folder_too_big_for_one_read_says_so(world, monkeypatch):
    from agentvault_registry.services import admin_files as af
    monkeypatch.setattr(af, "SCAN_CAP", 2)
    async with _client(world, _dev(ADMIN, admin_platform=True)) as c:
        chat = (await c.get("/api/v1/admin/files/summary")).json()["stores"]["chat"]
    assert chat["scan_capped"] is True and chat["scan_complete"] is False
    assert chat["missing_files"]["count"] == 0 and chat["unreadable_folders"] == 0
    # the cap counts every entry, folders as well as files: a cap of the files alone stops the walk, one of every entry does not
    files_only = sum(len(files) for _p, _d, files in os.walk(world.chat_root))
    entries = sum(len(dirs) + len(files) for _p, dirs, files in os.walk(world.chat_root))
    assert entries > files_only > 2
    for cap, capped in ((files_only, True), (entries, False)):
        monkeypatch.setattr(af, "SCAN_CAP", cap)
        chat = (await _summary_stores(world))["chat"]
        assert chat["scan_capped"] is capped and chat["scan_complete"] is (not capped), (cap, chat)


async def test_a_folder_the_registry_may_not_read_is_not_a_missing_file(world, monkeypatch):
    locked = os.path.realpath(world.chat_root / ROOM)
    real_scandir, real_stat = os.scandir, os.stat

    def _name(path):
        try:
            return os.fsdecode(os.fspath(path))
        except TypeError:                                   # a file descriptor
            return ""

    def scandir(path="."):
        if _name(path) == locked:
            raise PermissionError(13, "Permission denied", locked)
        return real_scandir(path)

    def stat_(path, *a, **k):
        if _name(path).startswith(locked + os.sep):
            raise PermissionError(13, "Permission denied", _name(path))
        return real_stat(path, *a, **k)
    monkeypatch.setattr(os, "scandir", scandir)
    monkeypatch.setattr(os, "stat", stat_)
    async with _client(world, _dev(ADMIN, admin_platform=True)) as c:
        s = (await c.get("/api/v1/admin/files/summary")).json()
    chat = s["stores"]["chat"]
    assert chat["scan_complete"] is False and chat["unreadable_folders"] == 1
    assert chat["scan_capped"] is False and chat["unreadable_files"] == 0     # not a folder too big to read: one it may not read
    assert chat["missing_files"]["count"] == 0          # a walk that could not read everything calls nothing missing
    items = {i["uid"]: i for i in await _all(world)}
    assert items["chat:c-up"]["on_disk"] is None        # unknown, not missing: the registry may not look
    assert items["chat:c-kept"]["on_disk"] is True      # another room's folder reads as before


async def test_the_daily_chat_quota_reads_the_last_24_hours(world):
    now = dt.datetime.now(dt.timezone.utc)
    async with world.mk() as s:
        for n in range(3):
            await s.execute(text(
                "INSERT INTO chat_attachments (id, conversation_id, uploader_key, filename, mime, bytes, sha256, storage_path, "
                "created_at, deleted_at) VALUES (:i, :c, :u, 'q.pdf', 'application/pdf', 1000, :s, '', :at, :d)"),
                {"i": f"q-{n}", "c": ROOM, "u": f"agt:{AGENT}", "s": _sha(b"q%d" % n), "at": now - dt.timedelta(hours=n),
                 "d": now if n == 2 else None})                    # a removed file still counts, as the upload rule counts it
        await s.execute(text(
            "INSERT INTO chat_attachments (id, conversation_id, uploader_key, filename, mime, bytes, sha256, storage_path, "
            "created_at) VALUES ('q-host', :c, 'host:https://host.example', 'h.pdf', 'application/pdf', 5000, :s, '', :at)"),
            {"c": FAR, "s": _sha(b"qh"), "at": now})
        await s.commit()
    async with _client(world, _dev(ADMIN, admin_platform=True)) as c:
        q = (await c.get("/api/v1/admin/files/summary")).json()["chat_quota"]
    assert q["files_per_day"] == 50 and q["bytes_per_day"] == 100 * 1024 * 1024
    assert [u["uploader"]["key"] for u in q["uploaders"]] == [f"agt:{AGENT}"]  # a host's copy spends nobody's quota
    assert (q["uploaders"][0]["files"], q["uploaders"][0]["bytes"], q["uploaders"][0]["files_pct"]) == (3, 3000, 6.0)
    assert q["uploaders"][0]["uploader"]["agent"]["name"] == "Courier"


async def test_the_flag_and_the_audit_row(world):
    async def count(sql):
        async with world.mk() as s:
            return (await s.execute(text(sql))).scalar_one()
    stores = ("chat_attachments", "organization_logos", "chat_room_logos", "agent_bundles", "registry_card_assets",
              "chat_file_fetches")
    before = {t: await count(f"SELECT count(*) FROM {t}") for t in stores}
    for who in (_dev(MEMBER), _dev(SUPPORT, admin_support=True), _dev(MEMBER, admin_treasury=True, admin_enforcement=True,
                                                                      admin_federation=True)):
        async with _client(world, who) as c:
            for path in ("/api/v1/admin/files", "/api/v1/admin/files/summary"):
                r = await c.get(path)
                assert r.status_code == 403, (who, path, r.status_code)
    assert await count("SELECT count(*) FROM security_audit_logs WHERE action LIKE 'admin.files.%'") == 0
    for who in (_dev(ADMIN, admin_platform=True), _dev(MEMBER, is_admin=True)):
        async with _client(world, who) as c:
            assert (await c.get("/api/v1/admin/files", params={"kind": "chat", "limit": 2})).status_code == 200
            assert (await c.get("/api/v1/admin/files/summary")).status_code == 200
    async with world.mk() as s:
        rows = (await s.execute(text(
            "SELECT action, actor_id, target_type, details FROM security_audit_logs WHERE action LIKE 'admin.files.%' "
            "ORDER BY timestamp, action"))).all()
    assert [(a, actor) for a, actor, _t, _d in rows] == [("admin.files.list", str(ADMIN)), ("admin.files.summary", str(ADMIN)),
                                                         ("admin.files.list", str(MEMBER)), ("admin.files.summary", str(MEMBER))]
    assert all(t == "files" for _a, _x, t, _d in rows)
    assert '"kind": ["chat"]' in rows[0][3] and '"returned": 2' in rows[0][3]
    # a read refused for its filters, and a read that failed, write the same row: outcome failure, and why
    from agentvault_registry.services import admin_files as af

    async def broken(*_a, **_k):
        raise RuntimeError("the store went away")
    async with _client(world, _dev(ADMIN, admin_platform=True)) as c:
        assert (await c.get("/api/v1/admin/files", params={"sort": "owner"})).status_code == 422
        # the list's failure path with a type filter asked (the route's `type` is a query parameter, not the builtin)
        for name, path, params in (("list_files", "/api/v1/admin/files", {"type": "image/"}),
                                   ("summary", "/api/v1/admin/files/summary", None)):
            real = getattr(af, name)
            setattr(af, name, broken)
            try:
                try:
                    r = await c.get(path, params=params)
                    assert r.status_code == 500
                except RuntimeError:
                    pass
            finally:
                setattr(af, name, real)
    async with world.mk() as s:
        failed = (await s.execute(text(
            "SELECT action, actor_id, outcome, error_message, details FROM security_audit_logs "
            "WHERE action LIKE 'admin.files.%' AND outcome = 'failure' ORDER BY timestamp, action"))).all()
    assert [(a, actor, o) for a, actor, o, _e, _d in failed] == [("admin.files.list", str(ADMIN), "failure"),
                                                                 ("admin.files.list", str(ADMIN), "failure"),
                                                                 ("admin.files.summary", str(ADMIN), "failure")]
    assert "sort is one of" in failed[0][3] and '"sort": "owner"' in failed[0][4]
    assert failed[1][3] == "RuntimeError" and '"type": "image/"' in failed[1][4]
    assert failed[2][3] == "RuntimeError" and '"tree": true' in failed[2][4]
    assert {t: await count(f"SELECT count(*) FROM {t}") for t in stores} == before, "a read changed a store"
    assert (world.chat_root / ROOM / f"{'f' * 64}.pdf").is_file(), "a read removed an orphan"
    assert (world.bundle_root / "_orphans").is_dir() and len(list((world.bundle_root / "_orphans").iterdir())) == 1


EDGE = "198.51.100.50"      # the element the registry's own edge appends to X-Forwarded-For; the first one is the caller's


def _signed_in(w):
    """The real gate: a session token, so the developer row is loaded by the real dependency into the request's own session
    (a rollback in that session expires it, as in production)."""
    from datetime import timedelta
    from fastapi import FastAPI
    from agentvault_registry import database, security
    from agentvault_registry.errors import register_error_handlers
    from agentvault_registry.routers import admin_files
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(admin_files.router, prefix="/api/v1")

    async def get_db():
        async with w.mk() as s:
            yield s
    app.dependency_overrides[database.get_db] = get_db
    token = security.create_access_token(data={"sub": str(ADMIN)}, expires_delta=timedelta(minutes=5))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://registry.test",
                             headers={"Authorization": f"Bearer {token}", "X-Forwarded-For": f"203.0.113.77, {EDGE}"})


async def _rows(w, where="action LIKE 'admin.files.%'"):
    async with w.mk() as s:
        return (await s.execute(text(
            "SELECT action, actor_id, actor_ip, outcome, error_message, details FROM security_audit_logs "
            f"WHERE {where} ORDER BY timestamp, action"))).all()


async def test_a_refused_or_failed_read_writes_its_row_for_the_developer_the_gate_loaded(world):
    async with _signed_in(world) as c:
        r = await c.get("/api/v1/admin/files", params={"sort": "owner"})
        assert r.status_code == 422 and "sort is one of" in r.text, (r.status_code, r.text[:300])
        assert (await c.get("/api/v1/admin/files", params={"kind": "chat", "limit": 1})).status_code == 200
    # an error inside the read after its SQL ran: with the fetch log gone the list's second query fails, and the summary's
    # bundle quota read fails after its first reads; each aborts the session's transaction, which the row must survive
    async with world.engine.begin() as conn:
        await conn.execute(text("DROP TABLE chat_file_fetches CASCADE"))
        await conn.execute(text("DROP TABLE developer_quotas CASCADE"))
    async with _signed_in(world) as c:
        assert (await c.get("/api/v1/admin/files", params={"kind": "chat"})).status_code == 500
        assert (await c.get("/api/v1/admin/files/summary", params={"tree": "false"})).status_code == 500
    rows = await _rows(world)
    assert [(a, actor, ip, o) for a, actor, ip, o, _e, _d in rows] == [
        ("admin.files.list", str(ADMIN), EDGE, "failure"), ("admin.files.list", str(ADMIN), EDGE, "success"),
        ("admin.files.list", str(ADMIN), EDGE, "failure"), ("admin.files.summary", str(ADMIN), EDGE, "failure")]
    assert "sort is one of" in rows[0][4] and '"sort": "owner"' in rows[0][5]
    assert rows[2][4] == rows[3][4] == "ProgrammingError"
    assert '"kind": ["chat"]' in rows[2][5] and '"tree": false' in rows[3][5]


async def test_every_bound_is_the_services_so_its_refusal_writes_the_row(world):
    bad = [({"q": "q" * 201}, "q is at most 200 characters"), ({"uploader": "u" * 301}, "uploader is at most 300 characters"),
           ({"place": "conv:" + "p" * 296}, "place is at most 300 characters"),
           ({"type": "t" * 121}, "type is at most 120 characters"), ({"since": "2" * 41}, "since is at most 40 characters"),
           ({"until": "2" * 41}, "until is at most 40 characters"), ({"limit": 0}, "limit is 1 to 200"),
           ({"limit": 201}, "limit is 1 to 200"), ({"offset": -1}, "offset is 0 to"), ({"offset": 2 ** 63}, "offset is 0 to"),
           ({"size_min": -1}, "size_min is a number of bytes"), ({"size_max": 2 ** 63}, "size_max is a number of bytes"),
           ({"q": "x" * 5000}, "q is at most 200 characters")]
    async with _client(world, _dev(ADMIN, admin_platform=True)) as c:
        for params, words in bad:
            r = await c.get("/api/v1/admin/files", params=params)
            assert r.status_code == 422 and words in r.text, (params, r.status_code, r.text[:200])
        # the framework's own two: a value it cannot read as its type is refused before the handler runs, with no row
        for params in ({"limit": "ten"}, {"size_min": "1.5"}):
            assert (await c.get("/api/v1/admin/files", params=params)).status_code == 422, params
        assert (await c.get("/api/v1/admin/files/summary", params={"tree": "maybe"})).status_code == 422
    rows = await _rows(world)
    assert [(a, o) for a, _x, _i, o, _e, _d in rows] == [("admin.files.list", "failure")] * len(bad)
    for (params, words), row in zip(bad, rows):
        assert words in row[4], (params, row[4])
    # the row keeps the caller's text up to 300 characters and says how long it was
    assert f'"q": "{"x" * 300}... (5000 characters)"' in rows[-1][5]


async def test_a_row_naming_a_path_outside_its_store_is_never_read_as_its_file(world, tmp_path):
    outside = tmp_path / "elsewhere" / "secret.pdf"
    outside.parent.mkdir()
    outside.write_bytes(b"not-a-chat-file")
    sibling = world.chat_root.parent / f"{world.chat_root.name}-other" / "x.pdf"    # a folder whose name starts with the store's
    sibling.parent.mkdir()
    sibling.write_bytes(b"not-a-chat-file")
    before = await _summary_stores(world)                       # before the links: a link is neither a stored file nor walked into
    link = world.chat_root / DM / "link.pdf"
    link.symlink_to(outside)                                     # inside the chat folder, leading out of it
    away = world.chat_root / DM / "away"
    away.symlink_to(outside.parent, target_is_directory=True)   # a folder inside the chat folder, leading out of it
    async with world.mk() as s:
        for aid, path in (("c-outside", str(outside)), ("c-link", str(link)), ("c-away", str(away / "secret.pdf")),
                          ("c-sibling", str(sibling))):
            await s.execute(text(
                "INSERT INTO chat_attachments (id, conversation_id, uploader_key, filename, mime, bytes, sha256, storage_path) "
                "VALUES (:i, :c, :u, :f, 'application/pdf', 15, :s, :p)"),
                {"i": aid, "c": DM, "u": f"dev:{BO}", "f": f"{aid}.pdf", "s": _sha(aid.encode()), "p": path})
        bid = (await s.execute(text(
            "INSERT INTO agent_bundles (bundle_kind, name, bundle_sha256, bundle_size_bytes, storage_key) "
            "VALUES ('snapshot', 'climber', :s, 15, '../elsewhere/secret.pdf') RETURNING id"), {"s": _sha(b"climber")})).scalar_one()
        await s.commit()
    items = {i["uid"]: i for i in await _all(world)}
    assert items["chat:c-outside"]["on_disk"] is False and items["chat:c-link"]["on_disk"] is False
    assert items["chat:c-away"]["on_disk"] is False and items["chat:c-sibling"]["on_disk"] is False
    assert items[f"bundle:{bid}"]["on_disk"] is False
    after = await _summary_stores(world)
    for store, more in (("chat", 4), ("bundle", 1)):
        assert after[store]["rows_outside_folder"] == before[store]["rows_outside_folder"] + more, store
        for same in ("rows", "row_bytes", "disk_files", "disk_bytes"):
            assert after[store][same] == before[store][same], (store, same)     # neither a stored file nor a row with one
        assert after[store]["missing_files"] == before[store]["missing_files"]
        assert after[store]["orphan_files"] == before[store]["orphan_files"]  # the link is not a file of the store


async def _summary_stores(w):
    async with _client(w, _dev(ADMIN, admin_platform=True)) as c:
        r = await c.get("/api/v1/admin/files/summary", params={"tree": "false"})
    assert r.status_code == 200, r.text
    return r.json()["stores"]


async def test_the_none_place_and_the_none_uploader(world):
    from agentvault_registry import models
    async with world.mk() as s:
        bid = (await s.execute(text(
            "INSERT INTO agent_bundles (bundle_kind, name, bundle_sha256, bundle_size_bytes, storage_key) "
            "VALUES ('template', 'nobodys', :s, 10, 'templates/nobodys.tpb') RETURNING id"), {"s": _sha(b"nobodys")})).scalar_one()
        s.add(models.ChatRoomLogo(conversation_id=VAULT, content_type="image/png", data=PNG + b"v", sha256=_sha(PNG + b"v"),
                                  size=len(PNG) + 1, updated_at=T0))     # no set_logo line: who uploaded it is unrecorded
        await s.commit()
    b = world.bundles
    for params, want in (({"uploader": "none"}, {f"bundle:{bid}", f"room_logo:{VAULT}"}),
                         ({"place": "none"}, {f"bundle:{b['b1']}", f"bundle:{b['b2']}", f"bundle:{b['b3']}", f"bundle:{bid}"})):
        page = await _list(world, limit=200, **params)
        assert {i["uid"] for i in page["items"]} == want, params
        assert page["filters"] == params
    nobody = next(i for i in (await _list(world, uploader="none"))["items"] if i["kind"] == "bundle")
    assert nobody["uploader"]["kind"] == "unknown" and nobody["place"] == {"conversation": None, "organization": None,
                                                                            "agent": None, "card": False}
