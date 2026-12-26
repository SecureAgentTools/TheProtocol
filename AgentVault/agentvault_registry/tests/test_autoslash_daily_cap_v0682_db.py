"""V0682 82-S2 (#37): automatic slashing keeps working, within a daily cap per peer.

A peer's slash request at or under the peer's auto-slash ceiling was approved by the code and drained at once, with no
limit on how many such requests one peer could send: each request up to the ceiling, without end. Now one peer's
requests take automatically at most its daily cap in any 24 hours (the peer's own `auto_slash_daily_cap`, or its
ceiling when none is set: one request at the ceiling a day). A request that would pass the cap waits for an
administrator, as a request over the ceiling always did, and says why. The amount counted is what the earlier
automatic requests asked for, whatever they drained, and the peer's row is locked while it is counted, so two requests
at once cannot both pass the same room. The administrator's approval, the ceiling and every other rule are unchanged.

Through the real receive route and the peer settings routes on a REAL Postgres (two sessions for the concurrent case);
the slash order's TEG moves and the origin's callback are recorded. RED on F5 (1213fcd60): a second request inside the
ceiling is taken however much the peer took that day, two concurrent requests both pass, and there is no cap to set or
read. Controls: one request at the ceiling is taken; another peer's requests do not count.

Skipped unless DISPUTES_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import httpx
import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

DB = os.environ.get("DISPUTES_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres it may wipe: set DISPUTES_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

COMPLAINANT = "did:theprotocol:peer-a.cap.test:complainant-0000"


def _peer_url(name):
    return f"https://{name}.cap.test"


def _presenter(name):
    return f"spiffe://{name}.cap.test/service/registry"


@pytest.fixture
async def world(monkeypatch):
    from agentvault_registry.models import Base
    from agentvault_registry.routers import federation_disputes as fd
    from agentvault_registry.services import slash_order
    from tests._doubles import StrictEmitter
    engine = create_async_engine(DB, pool_size=6)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    emitter = StrictEmitter()
    monkeypatch.setattr("agentvault_registry.event_emitter.get_event_emitter", lambda: emitter)
    monkeypatch.setattr(fd, "get_event_emitter", lambda: emitter)
    drained = []

    async def drain(db, defendant, amount, **kw):
        drained.append((defendant.did, int(amount)))
        # V0683 83-FE: a drain names the funds hold it waited for (None: it ran); V0683 83-FF: and why its decision
        # stopped (None: it did not)
        return SimpleNamespace(moved=int(amount), failed=False, teg_error="", unconfirmed=0, shortfall=0,
                               cascade_on=False, cascade_refused="", plan=lambda: "bond", sources=lambda: "bond",
                               waited=None, stopped=None)
    monkeypatch.setattr(slash_order, "drain", drain)
    # V0683 83-FF: an automatic slash asks the TEG's own holds on the defendant; this test has no TEG, which keeps none
    from tests._doubles import no_teg_holds
    no_teg_holds(monkeypatch)

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None):
            return SimpleNamespace(status_code=200, text="ok")
    monkeypatch.setattr(httpx, "AsyncClient", _Client)     # the TEG moves (services/slash_order) dial through httpx itself
    monkeypatch.setattr(fd.peer_reader, "client", lambda site, *, cls, mode, **kw: _Client(**kw))
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        from agentvault_registry.models import Agent, Developer
        owner = Developer(name="owner", email=f"o{uuid.uuid4().hex[:6]}@test.local", hashed_password="x",
                          is_verified=True)
        admin = Developer(name="admin", email=f"a{uuid.uuid4().hex[:6]}@test.local", hashed_password="x",
                          is_verified=True, is_admin=True)
        s.add_all([owner, admin])
        await s.flush()
        did = f"did:theprotocol:home.cap.test:agent-{uuid.uuid4().hex[:8]}"
        s.add(Agent(did=did, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x",
                    creator_developer_id=owner.id, status="active", enforcement_status="active",
                    liquid_balance=Decimal("100000")))
        await s.commit()
        ids = SimpleNamespace(owner=owner.id, admin=admin.id, defendant=did)
    yield SimpleNamespace(maker=maker, drained=drained, ids=ids, emitter=emitter)
    await engine.dispose()


async def _peer(world, name="peer-a", *, ceiling=1000, cap=None):
    from agentvault_registry.models import PeerRegistry
    extra = {"auto_slash_daily_cap": Decimal(cap)} if cap is not None else {}
    async with world.maker() as s:
        p = PeerRegistry(name=name, base_url=_peer_url(name), admin_contact_email=f"{name}@cap.test",
                         discovery_auth_info={}, status="ACTIVE", peer_type="frame", trust_domain=f"{name}.cap.test",
                         spiffe_id=_presenter(name), owner_developer_id=world.ids.owner, auto_slash_enabled=True,
                         auto_slash_max_avt=Decimal(ceiling), **extra)
        s.add(p)
        await s.commit()
        return p.id


async def _claim(world, amount, *, peer="peer-a"):
    from fastapi import HTTPException
    from agentvault_registry.routers import federation_disputes as fd
    req = fd.SlashRequest(settlement_id=f"set-{uuid.uuid4().hex[:10]}", dispute_id=7, ruling="IN_FAVOR_OF_COMPLAINANT",
                          amount=amount, complainant_did=COMPLAINANT, defendant_did=world.ids.defendant,
                          origin_registry_url=_peer_url(peer),
                          callback_url=f"{_peer_url(peer)}/api/v1/federation/disputes/slash-confirmation")
    async with world.maker() as s:
        try:
            return await fd.receive_slash_request(req, federation_identity=_presenter(peer), db=s)
        except HTTPException as e:
            return {"status": f"http {e.status_code}", "detail": e.detail}


async def _settled_earlier(world, amount, hours_ago, *, peer="peer-a", auto=True):
    """A settlement this peer's request made `hours_ago` hours ago (taken automatically unless auto=False)."""
    from agentvault_registry.models import CrossRegistrySettlement
    async with world.maker() as s:
        s.add(CrossRegistrySettlement(
            id=f"old-{uuid.uuid4().hex[:10]}", dispute_id=3, origin_registry_url=_peer_url(peer),
            defendant_registry_url="https://home.cap.test", complainant_did=COMPLAINANT,
            defendant_did=world.ids.defendant, requested_amount=Decimal(amount), slashed_amount=Decimal(amount),
            minted_amount=0, status="SLASHED", ruling="IN_FAVOR_OF_COMPLAINANT", auto_approved=auto,
            requested_at=datetime.now(timezone.utc) - timedelta(hours=hours_ago), saga_state="SLASH_CONFIRMED"))
        await s.commit()


def _statuses(outs):
    return [o["status"] for o in outs]


async def test_control_one_request_at_the_ceiling_is_taken(world):
    await _peer(world)
    out = await _claim(world, 1000)
    assert out["status"] == "slashed", out
    assert world.drained == [(world.ids.defendant, 1000)]


async def test_requests_inside_the_ceiling_stop_at_one_ceiling_a_day(world):
    await _peer(world)                                   # ceiling 1000, no cap set: the cap is the ceiling
    outs = [await _claim(world, 600), await _claim(world, 500)]
    assert _statuses(outs) == ["slashed", "pending_admin_approval"], outs
    assert world.drained == [(world.ids.defendant, 600)]
    assert "daily cap" in outs[1]["message"] and "600" in outs[1]["message"], outs[1]["message"]


async def test_a_set_daily_cap_bounds_the_total(world):
    await _peer(world, cap=1500)
    outs = [await _claim(world, 600), await _claim(world, 800), await _claim(world, 200)]
    assert _statuses(outs) == ["slashed", "slashed", "pending_admin_approval"], outs
    assert sum(a for _, a in world.drained) == 1400


async def test_a_cap_of_zero_takes_nothing_automatically(world):
    await _peer(world, cap=0)
    out = await _claim(world, 10)
    assert out["status"] == "pending_admin_approval" and world.drained == [], out


async def test_the_window_is_the_last_24_hours_of_automatic_slashes(world):
    await _peer(world)
    await _settled_earlier(world, 1000, hours_ago=25)              # taken automatically, outside the window
    await _settled_earlier(world, 1000, hours_ago=1, auto=False)   # inside it, but an administrator approved it
    assert (await _claim(world, 1000))["status"] == "slashed"     # neither counts
    out = await _claim(world, 1)                                    # the 1000 taken just now does
    assert out["status"] == "pending_admin_approval", out


async def test_control_another_peers_requests_do_not_count(world):
    await _peer(world, "peer-a")
    await _peer(world, "peer-b")
    assert (await _claim(world, 1000, peer="peer-b"))["status"] == "slashed"
    assert (await _claim(world, 1000, peer="peer-a"))["status"] == "slashed"


async def test_two_requests_at_once_stay_within_the_cap(world, monkeypatch):
    """Two requests from one peer counted at the same moment: the peer's row is locked while one counts and records
    its request, so the other counts after it."""
    from agentvault_registry.routers import federation_disputes as fd
    await _peer(world)
    original = fd._auto_slashed_last_24h
    arrived = {"n": 0}
    both = asyncio.Event()

    async def counted_together(db, peer):
        taken = await original(db, peer)
        arrived["n"] += 1
        if arrived["n"] >= 2:
            both.set()
        try:
            await asyncio.wait_for(both.wait(), 3.0)
        except asyncio.TimeoutError:
            pass
        return taken
    monkeypatch.setattr(fd, "_auto_slashed_last_24h", counted_together)
    outs = await asyncio.gather(_claim(world, 600), _claim(world, 600))
    assert sorted(_statuses(outs)) == ["pending_admin_approval", "slashed"], outs
    assert world.drained == [(world.ids.defendant, 600)]


async def _admin(s, world):
    from agentvault_registry.models import Developer
    return await s.get(Developer, world.ids.admin)


async def test_the_settings_route_sets_reads_and_keeps_the_cap(world):
    from agentvault_registry.routers import federation_disputes as fd
    pid = await _peer(world)

    async def put(body):
        async with world.maker() as s:
            return await fd.update_peer_slash_config(peer_id=pid, config=fd.PeerSlashConfigUpdate(**body),
                                                     current_admin=await _admin(s, world), db=s)

    async def listed():
        async with world.maker() as s:
            out = await fd.list_peer_slash_config(current_admin=await _admin(s, world), db=s)
        return next(p for p in out["peers"] if p["id"] == pid)

    out = await put({"auto_slash_enabled": True, "auto_slash_max_avt": 1000, "auto_slash_daily_cap": 2500})
    assert Decimal(str(out["auto_slash_daily_cap"])) == 2500, out
    await put({"auto_slash_enabled": True, "auto_slash_max_avt": 900})        # the console's body names no cap: kept
    row = await listed()
    assert Decimal(str(row["auto_slash_daily_cap"])) == 2500 and Decimal(str(row["auto_slash_daily_cap_in_force"])) == 2500
    await _claim(world, 900)
    assert Decimal(str((await listed())["auto_slashed_last_24h"])) == 900
    await put({"auto_slash_enabled": True, "auto_slash_max_avt": 900, "auto_slash_daily_cap": None})   # back to the ceiling
    row = await listed()
    assert row["auto_slash_daily_cap"] is None and Decimal(str(row["auto_slash_daily_cap_in_force"])) == 900, row
    ev = world.emitter.of_type("PeerSlashConfigUpdated")[-1]["data"]
    assert ev["auto_slash_daily_cap_before"] == "2500.000000" and ev["auto_slash_daily_cap_after"] is None, ev


async def test_the_migration_adds_and_removes_both_columns(world):
    """0305 after 0304: its downgrade removes the two columns and its upgrade puts them back."""
    import importlib.util
    import pathlib
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    p = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0305_peer_autoslash_daily_cap.py"
    spec = importlib.util.spec_from_file_location("m0305", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert (m.revision, m.down_revision) == ("0305_peer_autoslash_daily_cap", "0304_agent_suspension_source")
    assert len(m.revision) <= 32

    def run(conn, step):
        with Operations.context(MigrationContext.configure(conn)):
            step()

    q = text("SELECT count(*) FROM information_schema.columns WHERE (table_name = 'peer_registries' "
             "AND column_name = 'auto_slash_daily_cap' AND is_nullable = 'YES') OR (table_name = "
             "'cross_registry_settlements' AND column_name = 'auto_approved' AND is_nullable = 'NO')")
    engine = create_async_engine(DB)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(run, m.downgrade)
            gone = (await conn.execute(q)).scalar()
            await conn.run_sync(run, m.upgrade)
            back = (await conn.execute(q)).scalar()
    finally:
        await engine.dispose()
    assert (gone, back) == (0, 2)
