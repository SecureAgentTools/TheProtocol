"""90-NF: what a restart must not forget, on a REAL PostgreSQL.

The cache has no disk: after a restart it is empty. What was said once stays said, the registry keeps the mark itself; without
its database the cache decides, as before. A reactor of the event store keeps its place and its handled ids in the database
too: after a gap it reads on from there, and hands nothing over twice.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import os
import subprocess
import sys
from pathlib import Path

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import database  # noqa: E402
from agentvault_registry.background_tasks import (  # noqa: E402
    leader, push_notify, reactor_base, reactor_payment_received, reactor_store, session_offline_watch)
from agentvault_registry.services import chat_listening  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


class Cache:
    """The few cache calls the marks make. `restart` is what a restart without a disk does."""

    def __init__(self):
        self.kept = {}

    async def set(self, key, value, nx=False, ex=None):
        if nx and key in self.kept:
            return None
        self.kept[key] = value
        return True

    async def get(self, key):
        return self.kept.get(key)

    async def zadd(self, key, mapping):
        self.kept.setdefault(key, {}).update(mapping)

    async def zrevrange(self, key, start, stop):
        ranked = sorted(self.kept.get(key, {}).items(), key=lambda item: -item[1])
        return [member for member, _score in ranked][start:stop + 1]

    async def zremrangebyrank(self, key, start, stop):
        ranked = sorted(self.kept.get(key, {}).items(), key=lambda item: item[1])
        for member, _score in ranked[start:len(ranked) + stop + 1]:
            del self.kept[key][member]

    async def hset(self, key, field=None, value=None, mapping=None):
        return 0

    async def hincrby(self, key, field, amount):
        return 0

    def restart(self):
        self.kept.clear()


@pytest.fixture
async def w(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    built = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT, capture_output=True, text=True,
                           env={**os.environ, "DATABASE_URL": URL}, timeout=300)
    assert built.returncode == 0, built.stderr[-2000:]
    mk = async_sessionmaker(engine, expire_on_commit=False)
    cache = Cache()

    async def the_cache():
        return cache
    monkeypatch.setattr(database, "AsyncSessionLocal", mk)
    monkeypatch.setattr(leader, "get_redis", the_cache)
    monkeypatch.setattr(reactor_base, "get_redis", the_cache)
    reactor_store._writes.clear()
    reactor_store._waiting.clear()
    reactor_store._timers.clear()
    yield mk, cache
    await engine.dispose()


async def test_said_once_stays_said_when_the_cache_starts_empty(w):
    _mk, cache = w
    assert await push_notify.claim_once("contract.deadline_soon:ctr_1:friday", 3600) is True
    assert await push_notify.claim_once("contract.deadline_soon:ctr_1:friday", 3600) is False
    cache.restart()
    assert await push_notify.claim_once("contract.deadline_soon:ctr_1:friday", 3600) is False


async def test_two_workers_at_the_same_moment_say_it_once(w, monkeypatch):
    async def none():
        return None
    monkeypatch.setattr(leader, "get_redis", none)        # no cache to decide it for them
    won = await asyncio.gather(*[push_notify.claim_once("governance.result:7", 3600) for _ in range(8)])
    assert sorted(won) == [False] * 7 + [True]


async def test_a_mark_that_has_run_out_is_said_again_and_its_row_goes(w):
    mk, cache = w
    assert await push_notify.claim_once("k.old", 3600) is True
    async with mk() as s:
        await s.execute(text("UPDATE said_once SET expires_at = now() - interval '1 second'"))
        await s.commit()
    cache.restart()
    assert await push_notify.claim_once("k.old", 3600) is True
    async with mk() as s:
        await s.execute(text("INSERT INTO said_once (once_key, expires_at) VALUES ('k.gone', now() - interval '1 day')"))
        await s.commit()
    push_notify._said_purged_at = 0.0                      # the hourly clear-out is due
    assert await push_notify.claim_once("k.new", 3600) is True
    async with mk() as s:
        keys = (await s.execute(text("SELECT once_key FROM said_once ORDER BY once_key"))).scalars().all()
    assert keys == ["k.new", "k.old"]


async def test_what_an_earlier_image_said_stays_said(w):
    _mk, cache = w
    await cache.set(push_notify._ONCE_PREFIX + "legal.terms_updated:terms:9", "1")
    assert await push_notify.claim_once("legal.terms_updated:terms:9", 3600) is False
    cache.restart()
    assert await push_notify.claim_once("legal.terms_updated:terms:9", 3600) is False


async def test_without_the_database_the_cache_decides_as_before(w, monkeypatch):
    def no_database():
        raise OSError("connection refused")
    monkeypatch.setattr(database, "AsyncSessionLocal", no_database)
    assert await push_notify.claim_once("k.cache", 3600) is True
    assert await push_notify.claim_once("k.cache", 3600) is False


async def test_without_the_cache_and_the_database_nothing_is_said(w, monkeypatch):
    async def none():
        return None

    def no_database():
        raise OSError("connection refused")
    monkeypatch.setattr(leader, "get_redis", none)
    monkeypatch.setattr(database, "AsyncSessionLocal", no_database)
    assert await push_notify.claim_once("k.nothing", 3600) is False


async def test_a_session_that_went_quiet_is_told_once_also_after_a_restart(w, monkeypatch):
    mk, cache = w
    line = {"agent_did": "did:a:one", "expires_at": dt.datetime(2026, 12, 28, 10, 0, tzinfo=dt.timezone.utc), "name": "One",
            "org_id": None, "owner": 1, "text": "building"}

    async def lapsed(db, now):
        return [line]
    monkeypatch.setattr(session_offline_watch, "lapsed_lines", lapsed)
    said = []

    async def notify(*a, **k):
        said.append(a)
    async with mk() as s:
        assert await session_offline_watch.sweep_once(s, cache, notify=notify) == 1
    cache.restart()
    async with mk() as s:
        assert await session_offline_watch.sweep_once(s, cache, notify=notify) == 0
    assert len(said) == 1


async def test_a_seat_that_is_not_heard_is_told_once_also_after_a_restart(w, monkeypatch):
    mk, cache = w
    then = dt.datetime(2026, 12, 28, 10, 0, tzinfo=dt.timezone.utc)
    seat = {"seat_id": 5, "heard_at": then, "first_line_at": then, "agent_did": "did:a:one", "title": "room", "owner": 1,
            "conversation_id": "c1"}

    async def unheard(db, now):
        return [seat]

    async def names(db, dids):
        return {}
    monkeypatch.setattr(chat_listening, "unheard_seats", unheard)
    monkeypatch.setattr(chat_listening, "_names", names)
    monkeypatch.delenv("CHAT_NOT_HEARD_NOTICE_ENABLED", raising=False)
    said = []

    async def notify(*a, **k):
        said.append(a)
    async with mk() as s:
        assert await chat_listening.notify_not_heard(s, cache, then, notify=notify) == 1
    cache.restart()
    async with mk() as s:
        assert await chat_listening.notify_not_heard(s, cache, then, notify=notify) == 0
    assert len(said) == 1


# ── the handlers' place and handled ids ──────────────────────────────────────
class Heard(reactor_base.EventStoreReactor):
    event_type = "NetworkAsleep"
    leader_key = "reactor_test_90nf"
    name = "Test90NF"

    def __init__(self, got):
        super().__init__()
        self.got, self._dispatch_mode = got, "serial"

    async def handle_event(self, data):
        self.got.append(data["n"])


def a_new_process(got=None, cls=Heard):
    reactor_base.EventStoreReactor.reset_registry()
    r = cls(got) if got is not None else cls()
    r._dispatch_mode = "serial"
    return r


def an_event(n, at=None):
    return {"id": f"ev-{n}", "event_type": "NetworkAsleep", "data": {"n": n}, "timestamp": at.isoformat() if at else None}


def a_store(monkeypatch, events):
    """The event store's two read routes, answering what lies at or after `since`."""
    class _Answer:
        status_code = 200

        def __init__(self, url, rows):
            self.rows, self.request = rows, type("R", (), {"url": url})()

        def json(self):
            return self.rows

    class _Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, params=None, headers=None):
            since = dt.datetime.fromisoformat(params["since"])
            rows = [] if url.endswith("/foreign") else [e for e in events if dt.datetime.fromisoformat(e["timestamp"]) >= since]
            return _Answer(url, rows[: params["limit"]])
    monkeypatch.setattr(reactor_base, "backstop_client_config", lambda: ({}, {}, "http://store"))
    monkeypatch.setattr(reactor_base.httpx, "AsyncClient", _Client)


async def test_a_hundred_events_in_the_gap_are_each_handled_once(w, monkeypatch):
    _mk, cache = w
    now = dt.datetime.now(dt.timezone.utc)
    events = [an_event(n, now - dt.timedelta(hours=1) + dt.timedelta(seconds=n)) for n in range(1, 11)]
    a_store(monkeypatch, events)
    got: list = []
    before = a_new_process(got)
    before._last_polled_ts = now - dt.timedelta(hours=2)          # it had been running
    await before._do_polling_backstop_cycle()
    assert got == list(range(1, 11))
    # the registry and its cache are away; a hundred events arrive, longer ago than a new start looks back
    events += [an_event(n, now - dt.timedelta(minutes=40) + dt.timedelta(seconds=n)) for n in range(11, 111)]
    cache.restart()
    after = a_new_process(got)
    await after._warm_dedup_from_redis()
    await after._do_polling_backstop_cycle()
    await after._do_polling_backstop_cycle()
    assert got == list(range(1, 111))


async def test_a_type_not_heard_yet_has_its_place_from_the_first_start(w, monkeypatch):
    _mk, cache = w
    now = dt.datetime.now(dt.timezone.utc)
    events: list = []
    a_store(monkeypatch, events)
    got: list = []
    first = a_new_process(got)
    first.polling_backstop_initial_lookback_seconds = 3600       # stands for: this first start was an hour ago
    await first._do_polling_backstop_cycle()                     # nothing of this type yet
    events.append(an_event(1, now - dt.timedelta(minutes=40)))   # while the registry and its cache are away
    cache.restart()
    second = a_new_process(got)
    await second._warm_dedup_from_redis()
    await second._do_polling_backstop_cycle()
    await second._do_polling_backstop_cycle()
    assert got == [1]


async def test_a_payment_announced_before_the_gap_is_not_announced_again(w, monkeypatch):
    _mk, cache = w
    told = []

    async def tell(event, payload, dids, **kwargs):
        told.append(dids)

    async def listens():
        return True
    monkeypatch.setattr(reactor_payment_received, "dispatch_webhook_for_agents", tell)
    monkeypatch.setattr(reactor_payment_received, "_any_subscribers", listens)
    monkeypatch.setattr(reactor_payment_received, "is_notification_stale", lambda data, **kwargs: (False, 0))
    monkeypatch.setattr(reactor_payment_received, "payments_in",
                        lambda data: [{"teg": "t", "ledger_txid": "tx-1", "agent_did": "did:a:one"}])
    event = {"id": "ev-pay-1", "event_type": "LedgerBalanceChanged", "data": {}}
    for _process in range(2):
        reactor = a_new_process(cls=reactor_payment_received.PaymentReceivedReactor)
        await reactor._warm_dedup_from_redis()
        await reactor._dispatch_event(dict(event))              # the second time as the store replays it on a connect
        await reactor_store.flush()                             # the moment in which the handled id is written
        cache.restart()
    assert told == [["did:a:one"]]


async def test_what_only_the_cache_held_is_kept_from_the_first_start(w):
    """The first start of this release finds the earlier image's place and ids in the cache: they are kept, so a restart of the
    cache right after it loses nothing."""
    _mk, cache = w
    first = a_new_process([])
    then = dt.datetime(2026, 12, 28, tzinfo=dt.timezone.utc)
    await cache.zadd(first._redis_seen_key, {"old-1": 1.0, "old-2": 2.0})
    await cache.set(first._redis_cursor_key, then.isoformat())
    await first._warm_dedup_from_redis()
    assert await first._load_cursor_from_redis() == then
    cache.restart()
    second = a_new_process([])
    await second._warm_dedup_from_redis()
    assert set(second._seen_event_ids) == {"old-1", "old-2"}
    assert await second._load_cursor_from_redis() == then


async def test_the_place_never_moves_back_and_the_later_one_counts(w):
    _mk, cache = w
    r = a_new_process([])
    late = dt.datetime(2026, 12, 28, 10, 0, tzinfo=dt.timezone.utc)
    await r._save_cursor_to_redis(late)
    await r._save_cursor_to_redis(late - dt.timedelta(hours=1))         # a worker that is behind
    cache.restart()
    assert await r._load_cursor_from_redis() == late
    await cache.set(r._redis_cursor_key, (late + dt.timedelta(minutes=1)).isoformat())
    assert await r._load_cursor_from_redis() == late + dt.timedelta(minutes=1)


async def test_a_handled_id_is_written_a_moment_later_without_anybody_asking(w, monkeypatch):
    mk, _cache = w
    monkeypatch.setattr(reactor_store, "_WAIT_S", 0.01)
    for n in (1, 2, 3):
        reactor_store.note_soon("reactor_test_90nf", f"ev-{n}", 10)

    async def kept():
        async with mk() as s:
            return (await s.execute(text("SELECT count(*) FROM reactor_seen"))).scalar()
    assert await kept() == 0                                             # not one write per event
    for _ in range(200):
        if await kept() == 3:
            break
        await asyncio.sleep(0.01)
    assert await kept() == 3


async def test_the_ids_are_kept_before_the_place_that_covers_them(w, monkeypatch):
    mk, _cache = w
    monkeypatch.setattr(reactor_store, "_WAIT_S", 3600)                  # the timer never comes
    r = a_new_process([])
    await r._dispatch_event(an_event(1))
    await r._save_cursor_to_redis(dt.datetime(2026, 12, 28, tzinfo=dt.timezone.utc))
    async with mk() as s:
        assert (await s.execute(text("SELECT count(*) FROM reactor_seen"))).scalar() == 1
    reactor_store._timers.pop(r.leader_key).cancel()


async def test_the_handled_ids_stay_bounded_and_the_newest_are_read(w):
    mk, _cache = w
    for n in range(40):
        await reactor_store.note_seen("reactor_test_90nf", [f"ev-{n}"], 4)
    assert await reactor_store.load_seen("reactor_test_90nf", 4) == ["ev-39", "ev-38", "ev-37", "ev-36"]
    async with mk() as s:
        assert (await s.execute(text("SELECT count(*) FROM reactor_seen"))).scalar() <= 4 + reactor_store._TRIM_EVERY


async def test_a_reactor_goes_on_without_the_database(w, monkeypatch):
    def no_database():
        raise OSError("connection refused")
    monkeypatch.setattr(database, "AsyncSessionLocal", no_database)
    got: list = []
    r = a_new_process(got)
    await r._warm_dedup_from_redis()
    await r._dispatch_event(an_event(1))
    await r._dispatch_event(an_event(1))
    assert got == [1]

