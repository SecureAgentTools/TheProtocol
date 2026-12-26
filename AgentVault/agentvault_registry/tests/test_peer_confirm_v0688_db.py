"""V0688 87-CR: a federation administrator confirms a peer row a crawl wrote (PUT /api/v1/federation/peers/{id} with `confirm`).

On a REAL PostgreSQL through the REAL route function (routers/federation_peers.update_owned_peer_registry) with real developers. A row a crawl
wrote (the topology walk's or the fan-out's contact address, any type) is dialled only through the guard or at this host's own address; a
flow that needs a lane the public address does not serve waits for this act. Pinned: an administrator (the owner or not) confirms it and the row
becomes the administrator's (their contact address, a `discovered` row becomes `direct_peer`, `discovered_at` and the owner kept), the reader is
told to read the rows again, and the row now matches the clause that picks an administrator's rows (the walk's seeds); an administrator who
does not own the row confirms and changes nothing else; a developer who is no administrator is refused; a row an administrator set is answered
409 and left as it was; without `confirm` the route is the owner's, as before.

The same file pins what the reader's set is built from (core/crawl_rows._fetch_rows, the real read): every peer row whatever its status.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models, schemas  # noqa: E402
from agentvault_registry.core import crawl_rows, peer_credentials  # noqa: E402
from tests import _audit_log_table  # noqa: E402

WALK, FANOUT = "bfs-discovered@theprotocol.cloud", "admin@local"
SEEN = datetime(2026, 12, 1, tzinfo=timezone.utc)


@pytest.fixture
async def world():
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        await _audit_log_table.make(conn)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as db:
        for i, (name, admin) in enumerate((("owner", True), ("second", True), ("plain", False)), start=1):
            db.add(models.Developer(id=i, name=name, email=f"{name}@example.org", hashed_password="x", handle=name, is_verified=True,
                                    is_admin=admin))
        await db.commit()
    yield SimpleNamespace(mk=mk)
    await engine.dispose()


async def peer(w, name, *, contact=FANOUT, peer_type="discovered", discovered_at=SEEN, owner=1, status="ACTIVE", host=None, port=8443):
    async with w.mk() as db:
        r = models.PeerRegistry(owner_developer_id=owner, name=name, base_url=f"https://{host or name + '.example.com'}:{port}",
                                admin_contact_email=contact, status=status, discovery_auth_info={}, peer_type=peer_type, discovered_at=discovered_at)
        db.add(r)
        await db.commit()
        return r.id


async def row(w, peer_id):
    async with w.mk() as db:
        return await db.get(models.PeerRegistry, peer_id)


async def put(w, peer_id, who, **body):
    from agentvault_registry.routers import federation_peers as route
    async with w.mk() as db:
        dev = await db.get(models.Developer, who)
        return await route.update_owned_peer_registry(peer_id, schemas.PeerRegistryUpdate(**body), db=db, current_developer=dev)


async def admin_rows(w):
    async with w.mk() as db:
        return set((await db.execute(select(models.PeerRegistry.id).where(peer_credentials.admin_set(models.PeerRegistry)))).scalars().all())


@pytest.mark.asyncio
@pytest.mark.parametrize("contact", [FANOUT, WALK])
async def test_an_administrator_who_does_not_own_the_row_confirms_it_and_it_becomes_the_administrators(world, contact, announced):
    pid = await peer(world, "sibling", contact=contact)
    assert pid not in await admin_rows(world)
    crawl_rows._read_at = float("inf")
    out = await put(world, pid, 2, confirm=True)
    got = await row(world, pid)
    assert (got.peer_type, got.admin_contact_email, got.owner_developer_id) == ("direct_peer", "second@example.org", 1)
    assert got.discovered_at is not None and out.peer_type == "direct_peer"
    assert pid in await admin_rows(world) and not peer_credentials.crawl_written(got)
    assert crawl_rows._read_at == float("-inf")                                    # the reader decides its host as an administrator's now
    assert announced == [1]                                                        # and every other worker is told


@pytest.mark.asyncio
@pytest.mark.parametrize("peer_type", ["frame", "cloud_operator", "direct_peer"])
async def test_a_row_of_another_type_keeps_its_type_and_takes_the_contact(world, peer_type):
    pid = await peer(world, "other-frame", peer_type=peer_type, discovered_at=None)
    await put(world, pid, 2, confirm=True)
    got = await row(world, pid)
    assert got.peer_type == peer_type and got.admin_contact_email == "second@example.org"


@pytest.mark.asyncio
async def test_the_owner_who_is_an_administrator_confirms_and_changes_other_fields_in_one_request(world):
    pid = await peer(world, "sibling")
    await put(world, pid, 1, confirm=True, description="the sibling operator")
    got = await row(world, pid)
    assert got.description == "the sibling operator" and got.peer_type == "direct_peer" and got.admin_contact_email == "owner@example.org"


@pytest.mark.asyncio
async def test_an_administrator_who_does_not_own_the_row_can_change_nothing_else_with_it(world):
    pid = await peer(world, "sibling")
    with pytest.raises(HTTPException) as e:
        await put(world, pid, 2, confirm=True, description="mine now")
    assert e.value.status_code == 403
    got = await row(world, pid)
    assert (got.peer_type, got.admin_contact_email, got.description) == ("discovered", FANOUT, None)


@pytest.mark.asyncio
async def test_a_developer_who_is_no_administrator_is_refused_even_as_the_owner(world):
    pid = await peer(world, "sibling", owner=3)
    with pytest.raises(HTTPException) as e:
        await put(world, pid, 3, confirm=True)
    assert e.value.status_code == 403 and "admin" in str(e.value.detail).lower()
    got = await row(world, pid)
    assert (got.peer_type, got.admin_contact_email) == ("discovered", FANOUT)


@pytest.mark.asyncio
@pytest.mark.parametrize("contact", ["ops@example.org", "second@example.org"])
async def test_a_row_an_administrator_set_answers_409_and_is_left_as_it_was(world, contact, announced):
    pid = await peer(world, "mine", contact=contact, peer_type="discovered")
    crawl_rows._read_at = float("inf")
    with pytest.raises(HTTPException) as e:
        await put(world, pid, 2, confirm=True)
    assert e.value.status_code == 409
    got = await row(world, pid)
    assert (got.peer_type, got.admin_contact_email) == ("discovered", contact)
    assert crawl_rows._read_at == float("inf") and announced == []                 # nothing changed: nothing to read again, nobody told


@pytest.mark.asyncio
async def test_a_row_that_does_not_exist_is_a_404(world):
    with pytest.raises(HTTPException) as e:
        await put(world, 9999, 2, confirm=True)
    assert e.value.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("body", [{}, {"confirm": False}, {"confirm": None}])
async def test_without_confirm_the_route_is_the_owners_alone_as_before(world, body):
    pid = await peer(world, "sibling")
    with pytest.raises(HTTPException) as e:
        await put(world, pid, 2, description="x", **body)                          # an administrator, not the owner
    assert e.value.status_code == 403
    out = await put(world, pid, 1, description="the owner's words", **body)
    got = await row(world, pid)
    assert out.description == "the owner's words" and (got.peer_type, got.admin_contact_email) == ("discovered", FANOUT)


@pytest.mark.asyncio
async def test_the_readers_set_is_built_from_every_peer_row_whatever_its_status(world, monkeypatch):
    import contextlib
    from agentvault_registry import database

    @contextlib.asynccontextmanager
    async def ctx():
        async with world.mk() as db:
            yield db
    monkeypatch.setattr(database, "get_db_context", ctx)
    for name, status in (("active", "ACTIVE"), ("inactive", "INACTIVE"), ("waiting", "PENDING_APPROVAL"), ("refused", "REJECTED")):
        await peer(world, name, status=status)                                      # crawl rows in every status
    await peer(world, "kept-down", contact="ops@example.org", status="INACTIVE", host="shared.example.com")   # an administrator's, inactive
    await peer(world, "asked-for", contact="dev@example.org", status="PENDING_APPROVAL", host="asked.example.com")   # a developer's request
    await peer(world, "turned-down", contact="dev@example.org", status="REJECTED", host="turned.example.com")
    await peer(world, "crawl-twin", status="ACTIVE", host="shared.example.com", port=443)   # a crawl row on the same host as the inactive one
    await peer(world, "crawl-asked", status="ACTIVE", host="asked.example.com", port=443)
    await peer(world, "crawl-turned", status="ACTIVE", host="turned.example.com", port=443)
    await peer(world, "mine", contact="ops@example.org", status="ACTIVE", host="mine.example.com")     # an administrator's active row
    await peer(world, "crawl-mine", status="ACTIVE", host="mine.example.com", port=443)                  # the active administrator's wins
    monkeypatch.setattr(crawl_rows, "_ever_read", False)
    monkeypatch.setattr(crawl_rows, "_next_try_at", 0.0)
    got = await crawl_rows.hosts()
    # only an ACTIVE administrator's row takes a host out: a row that was never approved, was turned down or was switched off is no one's word for it
    assert got == frozenset({f"{n}.example.com" for n in ("active", "inactive", "waiting", "refused", "shared", "asked", "turned")})


@pytest.mark.asyncio
async def test_confirm_is_an_act_and_never_a_column(world):
    pid = await peer(world, "sibling")
    await put(world, pid, 2, confirm=True)
    assert not hasattr(await row(world, pid), "confirm")


# ---- V0688 87-CR review: contact rules on the route, and the audit row of a confirmation ----------------------------------------------------------

async def audit(w):
    from agentvault_registry.security_oauth.audit_logger import SecurityAuditLog
    async with w.mk() as db:
        return list((await db.execute(select(SecurityAuditLog))).scalars().all())


@pytest.mark.asyncio
async def test_a_confirmation_is_a_row_of_the_audit_log_in_the_same_transaction_and_names_no_address(world):
    import json
    pid = await peer(world, "sibling", contact=FANOUT, peer_type="discovered")
    await put(world, pid, 2, confirm=True)
    rows = await audit(world)
    assert len(rows) == 1
    r = rows[0]
    assert (r.action, r.actor_type, r.actor_id, r.target_type, r.target_id, r.outcome) == (
        "admin.federation_peer.confirmed", "admin", "2", "peer_registry", str(pid), "success")
    details = json.loads(r.details)
    assert (details["peer_name"], details["host"], details["type_before"], details["type_after"], details["contact_before"]) == (
        "sibling", "sibling.example.com", "discovered", "direct_peer", "crawl")
    assert "example.org" not in r.details and FANOUT not in r.details and WALK not in r.details        # no address an administrator typed or a crawl wrote


@pytest.mark.asyncio
async def test_a_confirmation_that_is_refused_keeps_no_row_and_one_that_stands_keeps_exactly_one(world):
    mine = await peer(world, "mine", contact="ops@example.org")
    with pytest.raises(HTTPException):
        await put(world, mine, 2, confirm=True)                       # 409: an administrator's row
    with pytest.raises(HTTPException):
        await put(world, mine, 3, confirm=True)                       # 403: no administrator
    assert await audit(world) == []
    crawl = await peer(world, "sibling")
    await put(world, crawl, 1, confirm=True)
    with pytest.raises(HTTPException) as e:
        await put(world, crawl, 1, confirm=True)                      # now an administrator's row: nothing to confirm, nothing to keep
    assert e.value.status_code == 409
    assert len(await audit(world)) == 1


@pytest.mark.asyncio
async def test_the_audit_row_and_the_change_stand_or_fall_together(world, monkeypatch):
    from agentvault_registry.services import act_words
    pid = await peer(world, "sibling")

    def broken(*a, **k):
        raise RuntimeError("the log cannot be written")
    monkeypatch.setattr(act_words, "keep", broken)
    with pytest.raises(RuntimeError):
        await put(world, pid, 2, confirm=True)
    got = await row(world, pid)
    assert (got.peer_type, got.admin_contact_email) == ("discovered", FANOUT)            # the act did not happen without its record
    assert await audit(world) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("contact", [FANOUT, WALK])
async def test_the_owner_cannot_change_the_contact_of_a_crawl_written_row_without_confirm(world, contact):
    pid = await peer(world, "sibling", contact=contact)
    with pytest.raises(HTTPException) as e:
        await put(world, pid, 1, admin_contact_email="ops@example.org")
    assert e.value.status_code == 409 and "confirm" in str(e.value.detail)
    got = await row(world, pid)
    assert (got.admin_contact_email, got.peer_type) == (contact, "discovered") and not (await admin_rows(world) & {pid})


@pytest.mark.asyncio
async def test_a_crawl_written_row_can_still_be_given_a_description_without_confirm(world):
    pid = await peer(world, "sibling")
    out = await put(world, pid, 1, description="the sibling operator")
    got = await row(world, pid)
    assert out.description == "the sibling operator" and got.admin_contact_email == FANOUT


@pytest.mark.asyncio
async def test_a_confirmation_that_also_names_a_contact_is_refused_and_changes_nothing(world):
    pid = await peer(world, "sibling")
    with pytest.raises(HTTPException) as e:
        await put(world, pid, 1, confirm=True, admin_contact_email="ops@example.org")
    assert e.value.status_code == 422
    got = await row(world, pid)
    assert (got.admin_contact_email, got.peer_type) == (FANOUT, "discovered") and await audit(world) == []


@pytest.mark.asyncio
async def test_an_administrators_own_row_still_takes_a_new_contact_from_its_owner(world):
    pid = await peer(world, "mine", contact="ops@example.org", peer_type="direct_peer")
    out = await put(world, pid, 1, admin_contact_email="new-ops@example.org")
    assert out.admin_contact_email == "new-ops@example.org" and (await row(world, pid)).admin_contact_email == "new-ops@example.org"
    assert await audit(world) == []


@pytest.mark.asyncio
async def test_a_request_for_a_peer_row_makes_a_row_that_is_never_a_crawl_row(world):
    from agentvault_registry.crud import crud_peer_registry
    async with world.mk() as db:
        made = await crud_peer_registry.create_peer_registry_request(db, 3, schemas.PeerRegistryCreate(
            name="asked-for", base_url="https://asked.example.com", admin_contact_email="dev@example.org",
            discovery_auth_info={"type": "api_key", "api_key_header_name": "X-Key"}))
    assert made.status == "PENDING_APPROVAL" and not peer_credentials.crawl_written(made)
