"""V0682 82-DP: a room's copy here is made once, when a join and the host's first delivery arrive together.

A resident who joins a room on another registry gets its copy two ways: services/chat_rooms.join_by_address makes it on the
host's answer, and services/chat_federation.receive_delivery makes it on the host's first delivery, which the host sends as
soon as it seats the joiner. Each looked for the copy, found none and inserted one, so when the two overlapped (on the
sandbox they were 0.36 s apart) the resident had two copies of one room: the join named one, every later delivery went to
the other, and the joiner read a room that stayed empty. conversations now holds one copy per (host_registry, remote_ref)
(migration 0308) and both paths insert with ON CONFLICT DO NOTHING and read the row back: the second waits for the first
transaction and takes its copy.

Driven through the real join and the real receive on a REAL Postgres, in both orders, each with its first transaction held
open at its commit while the other runs. RED before 82-DP: the second path does not wait, makes its own copy and commits.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import os
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine  # noqa: E402

A, B = "https://a.example", "https://b.example"
ROOM = "room-1"
OURS = f"dev:5@{B}"
HEAD = {"room_ref": ROOM, "conversation_id": ROOM, "address": f"room:{ROOM}@{A}", "host_registry": A,
        "title": "Cross-frame room", "topic": None, "join_rule": "anyone", "state": "active", "can_post": True,
        "agent_mtls_required": False, "files_stay_on_host": False, "no_secrets": False, "last_seq": 1}


class _Held(AsyncSession):
    """A session whose first commit can be held open: `at_commit` is set when it gets there, and it commits once `hold`
    is set. The copy it inserted stays uncommitted (and holds its key in the unique index) until then."""
    hold = None
    at_commit = None

    async def commit(self):
        if self.at_commit is not None:
            self.at_commit.set()
        if self.hold is not None:
            await self.hold.wait()
        await super().commit()


@pytest.fixture
async def world(monkeypatch):
    import httpx

    from agentvault_registry import models
    from agentvault_registry.services import chat_federation as fed
    from agentvault_registry.services import chat_rooms as rooms
    from agentvault_registry.services import chat_service as cs
    engine = create_async_engine(URL, pool_size=6)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False, class_=_Held)
    async with maker() as s:
        s.add(models.Developer(id=5, name="ada", email="ada@example.org", hashed_password="x"))
        await s.commit()

    async def _true(*a, **k):
        return True

    async def _false(*a, **k):
        return False

    async def _peer(db_, base):
        return base

    async def _peers(db_):
        return {"a": A}

    async def _target(db_, base):
        return base, {}, {}

    async def _wire_id(db_, ptype, pid):
        return f"dev:{pid}"

    async def _name(db_, actor):
        return "ada"

    async def _identities(db_, ids):
        return {}

    async def _vouching(db_, actor):
        return None

    class _Host:
        """The room's host: it seats the joiner and answers with the room's head."""

        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, headers=None, json=None):
            return SimpleNamespace(status_code=200, json=lambda: dict(HEAD))

        is_closed = False

        async def aclose(self):
            return None
    monkeypatch.setattr(httpx, "AsyncClient", _Host)
    from agentvault_registry.core import peer_reader    # V0688 87-FU2: the join dials through the bounded reader
    monkeypatch.setattr(peer_reader, "client", lambda site, *, cls, mode, **kw: _Host(**kw))
    monkeypatch.setattr(fed, "self_base_url", lambda: B)
    monkeypatch.setattr(fed, "federation_enabled", lambda: True)
    monkeypatch.setattr(fed, "assert_peer_allowed", _peer)
    monkeypatch.setattr(fed, "peer_base_urls", _peers)
    monkeypatch.setattr(fed, "caller_is", _true)
    monkeypatch.setattr(fed, "fed_rate_ok", _true)
    monkeypatch.setattr(fed, "_we_relayed", _false)
    monkeypatch.setattr(fed, "federation_target", _target)
    monkeypatch.setattr(fed, "local_wire_id", _wire_id)
    monkeypatch.setattr(fed, "developers_stated_identity", _identities)
    monkeypatch.setattr(cs, "stated_name", _name)
    monkeypatch.setattr(rooms, "local_vouching", _vouching)
    monkeypatch.setattr(cs, "deliver", lambda *a, **k: None)
    monkeypatch.setattr(cs, "spawn", lambda coro, what=None: coro.close())
    yield SimpleNamespace(engine=engine, maker=maker, fed=fed, rooms=rooms, cs=cs)
    await engine.dispose()
    await engine.dispose()


def _delivery(seq, body):
    return {
        "v": 1, "host_registry": A,
        "conversation": {"id": ROOM, "kind": "room", "title": "Cross-frame room", "join_rule": "anyone",
                         "participants": [{"ptype": "remote", "key": f"dev:1@{A}", "state": "active", "role": "owner"},
                                          {"ptype": "remote", "key": OURS, "state": "active"}]},
        "message": {"id": f"m{seq}", "seq": seq, "kind": "text", "body": body, "card": None,
                    "client_ref": f"ref-{seq}-0123456789", "sender": {"id": "dev:1", "registry": A, "display": "owner"},
                    "created_at": dt.datetime(2026, 12, 5, 14, 0, tzinfo=dt.timezone.utc).isoformat()},
    }


async def _waits_on_a_lock(engine, seconds=5.0):
    """Whether some session of this database waits on a lock within `seconds` (each look its own transaction: a
    transaction keeps the activity snapshot it first read)."""
    loop = asyncio.get_running_loop()
    end = loop.time() + seconds
    while loop.time() < end:
        async with engine.connect() as c:
            n = (await c.execute(text(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'"))).scalar()
        if n:
            return True
        await asyncio.sleep(0.05)
    return False


async def _at_commit(session, task, seconds=15):
    """Wait until `task` holds its transaction open at its commit, or fail with what stopped it on the way."""
    gate = asyncio.ensure_future(session.at_commit.wait())
    done, _ = await asyncio.wait({gate, task}, timeout=seconds, return_when=asyncio.FIRST_COMPLETED)
    if gate in done:
        return
    gate.cancel()
    if task in done:
        task.result()                                   # raises what ended it before its commit
    raise AssertionError(f"the first transaction did not reach its commit in {seconds} s")


async def _end(tasks, sessions, holds):
    """A race test's end, passed or failed: every held commit released, every task ended, every session closed. A session
    left open keeps its locks, and the next test's schema drop would wait on them for ever."""
    for h in holds:
        h.set()
    for t in tasks:
        if not t.done():
            t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    for x in sessions:
        await x.close()


async def _copies(w):
    async with w.engine.connect() as c:
        return [r[0] for r in (await c.execute(text(
            "SELECT id FROM conversations WHERE host_registry = :h AND remote_ref = :r ORDER BY created_at"),
            {"h": A, "r": ROOM})).all()]


async def _seats_of_ours(w, conv_id):
    async with w.engine.connect() as c:
        return (await c.execute(text(
            "SELECT count(*) FROM conversation_participants WHERE conversation_id = :c AND ptype = 'developer' AND developer_id = 5"),
            {"c": conv_id})).scalar()


async def _reads(w, conv_id):
    async with w.maker() as s:
        page = await w.cs.list_messages(s, conv_id, w.cs.Actor("developer", developer_id=5, display_name="ada"))
    return [m.get("body") for m in page.get("messages") or []]


async def test_a_join_while_the_first_delivery_is_open_waits_and_takes_its_copy(world):
    w = world
    sd, sj = w.maker(), w.maker()
    sd.hold, sd.at_commit = asyncio.Event(), asyncio.Event()
    tasks = []
    try:
        delivery = asyncio.create_task(w.fed.receive_delivery(sd, _delivery(1, "welcome"), A))
        tasks.append(delivery)
        await _at_commit(sd, delivery)                           # the delivery made its copy; its transaction is open
        join = asyncio.create_task(w.rooms.join_by_address(sj, w.cs.Actor("developer", developer_id=5, display_name="ada"),
                                                            f"room:{ROOM}@{A}"))
        tasks.append(join)
        waited = await _waits_on_a_lock(w.engine)
        sd.hold.set()
        d, j = await asyncio.wait_for(delivery, 15), await asyncio.wait_for(join, 15)
    finally:
        await _end(tasks, [sd, sj], [sd.hold])
    copies = await _copies(w)
    assert len(copies) == 1, f"one room, one copy here; found {len(copies)}: the join made its own while the delivery was open"
    assert waited, "the join's insert should wait for the delivery's open transaction (a conflict on the unique key)"
    assert j["conversation_id"] == d["conversation_id"] == copies[0], "the join names the copy the delivery made"
    assert await _seats_of_ours(w, copies[0]) == 1, "the joiner holds one seat"
    assert await _reads(w, j["conversation_id"]) == ["welcome"], "the joiner reads the host's line in the copy the join named"


async def test_a_delivery_while_the_join_is_open_waits_and_lands_in_the_joins_copy(world):
    w = world
    sj, sd = w.maker(), w.maker()
    sj.hold, sj.at_commit = asyncio.Event(), asyncio.Event()
    tasks = []
    try:
        join = asyncio.create_task(w.rooms.join_by_address(sj, w.cs.Actor("developer", developer_id=5, display_name="ada"),
                                                            f"room:{ROOM}@{A}"))
        tasks.append(join)
        await _at_commit(sj, join)                               # the join made its copy and seat; its transaction is open
        delivery = asyncio.create_task(w.fed.receive_delivery(sd, _delivery(1, "welcome"), A))
        tasks.append(delivery)
        waited = await _waits_on_a_lock(w.engine)
        sj.hold.set()
        j, d = await asyncio.wait_for(join, 15), await asyncio.wait_for(delivery, 15)
    finally:
        await _end(tasks, [sj, sd], [sj.hold])
    copies = await _copies(w)
    assert len(copies) == 1, f"one room, one copy here; found {len(copies)}: the delivery made its own while the join was open"
    assert waited, "the delivery's insert should wait for the join's open transaction (a conflict on the unique key)"
    assert d["conversation_id"] == j["conversation_id"] == copies[0], "the delivery lands in the copy the join named"
    assert d["created"] is False, "the delivery did not make the copy it landed in"
    assert await _seats_of_ours(w, copies[0]) == 1, "the joiner holds one seat"
    assert await _reads(w, j["conversation_id"]) == ["welcome"], "the joiner reads the host's line"


async def test_one_copy_per_host_thread_is_the_databases_rule(world):
    """A second row for the same (host, host thread) is refused by the database itself, whoever writes it; a thread hosted
    here (no remote_ref) is not affected."""
    from sqlalchemy.exc import IntegrityError

    from agentvault_registry import models
    w = world
    async with w.maker() as s:
        s.add(models.Conversation(kind="room", title="t", created_by_ptype="remote", created_by_id="x", host_registry=A, remote_ref=ROOM))
        await s.commit()
        s.add(models.Conversation(kind="room", title="t", created_by_ptype="remote", created_by_id="x", host_registry=A, remote_ref=ROOM))
        with pytest.raises(IntegrityError):
            await s.commit()
        await s.rollback()
        for _ in range(2):
            s.add(models.Conversation(kind="room", title="local", created_by_ptype="developer", created_by_id="5"))
        await s.commit()
