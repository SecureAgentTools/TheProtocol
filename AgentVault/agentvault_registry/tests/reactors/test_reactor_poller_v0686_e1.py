"""V0686 86-E1: one poller per registry process for every reactor's backstop (background_tasks/reactor_poller.py).

The reactors' own backstop asked the store's two routes for ITS event type every 30 s (about 150 requests a cycle per registry), moved its cursor only
on an event of its own type, and, on an operator registry, never reached the parent's store at all: the poll trusted the SPIRE bundle alone, and an
operator's store address is its parent's public one. These tests hold the new behaviour against a fake store that names a settled bound the way the
real routes do (event store services/settled_bound.py), and against a real TLS server for the operators' handshake:

  - one request pair per cycle for any number of reactors (the old per-reactor path makes one pair per reactor, kept below as the control);
  - each reactor receives each event of its type exactly once, local and foreign, and an event the socket already delivered is not handled twice;
  - the cursor never passes the bound the store names, even when the store serves a row past it; a row that commits late is delivered after it;
  - a store that names no bound (older) or has no foreign index yet is not followed: the poller is unhealthy and the reactors keep their own polls;
  - a reactor catches up by its own cycle once on gaining leadership and is covered by the poller after; the switch restores the old polls;
  - the first cycle starts at the store's settled bound (never behind it) and puts every leading reactor back to its own catch-up, a full page is
    followed at once, the poller moves each reactor's durable cursor;
  - the lead's read of 2026-12-15 (LEAD_86E1_READ.md), each a case that lost or repeated events before the fix: an outage of 2505 events of one type
    reaches a reactor whole (A); one 503 on one of the two routes while it catches up loses nothing (B); a worker that takes over is not handed the
    last five minutes again (C); a reactor has caught up only after a complete cycle, and the position stops at the end of a full page;
  - an operator's poll (the poller's and the reactor's own) reaches a parent whose certificate is a public CA's while the SVID is a SPIRE one.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import http.server
import inspect
import json
import logging
import ssl
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, List

import httpx
import pytest

from agentvault_registry import es_ssl_helper
from agentvault_registry.background_tasks import reactor_base, reactor_poller
from agentvault_registry.background_tasks.reactor_base import EventStoreReactor

NOW = datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    reactor_base._registered_leader_keys.clear()
    reactor_base._live_instances.clear()
    reactor_poller.reset()
    monkeypatch.setenv("EVENT_STORE_URL", "http://event-store:8200")
    monkeypatch.setenv("INTERNAL_API_KEY", "test-internal-key")
    monkeypatch.delenv("REACTOR_SHARED_POLLER", raising=False)
    monkeypatch.delenv("REACTOR_POLLER_LIMIT", raising=False)
    saved: List[Any] = []

    async def _save(self, ts):
        saved.append((self.leader_key, ts))
    monkeypatch.setattr(EventStoreReactor, "_save_cursor_to_redis", _save)
    monkeypatch.setattr(EventStoreReactor, "_load_cursor_from_redis", lambda self: _none())
    yield saved
    reactor_base._registered_leader_keys.clear()
    reactor_base._live_instances.clear()
    reactor_poller.reset()


async def _none():
    return None


def _reactor(event_type: str, interval: int = 30):
    got: List[dict] = []

    class _R(EventStoreReactor):
        reads_foreign = True   # 87-ES2: these tests follow a peer's copies to a reactor; a reactor that does not read them is tested in test_reactor_reads_foreign_87es2.py
        async def handle_event(self, event_data: dict) -> None:
            got.append(event_data)
    _R.event_type, _R.leader_key, _R.name, _R.dispatch_mode = event_type, f"e1_{event_type}", event_type, "serial"
    _R.polling_backstop_interval_seconds = interval
    r = _R()
    r._running, r._is_leader, r._poll_caught_up = True, True, True
    return r, got


class FakeStore:
    """The two routes as the V0686 event store answers them (the bound named in a header), counting every request."""

    def __init__(self):
        self.local: List[dict] = []      # {"id","seq","event_type","data","timestamp"}
        self.foreign: List[dict] = []    # {"id","local_seq","frame_id","event_type","data","timestamp"}
        self.bound_seq = 0
        self.bound_local = 0
        self.names_bound = True
        self.serves_past_bound = False   # a misbehaving store: rows past its own bound come back
        self.foreign_status = 200
        self.export_status = 200
        self.export_body = "upstream trouble"
        self.stale = False
        self.requests: List[dict] = []
        self.fail_typed_once = None      # "export" or "foreign": the next TYPED request on that route answers 503, once
        self.raise_typed_once = None     # the same, but the request raises (a refused connection: the store is starting)
        self.on_request = None           # a callable run on every request, before it is answered

    def add(self, seq, event_type, data=None, minutes_ago=1, seconds_ago=None):
        ago = timedelta(seconds=seconds_ago) if seconds_ago is not None else timedelta(minutes=minutes_ago)
        self.local.append({"id": f"l{seq}", "seq": seq, "event_type": event_type, "data": data or {"s": seq}, "aggregate_id": "a",
                           "timestamp": (NOW - ago).isoformat(), "version": 1})
        self.bound_seq = max(self.bound_seq, seq)

    def add_foreign(self, local_seq, event_type, frame="peer.example", data=None, seconds_ago=0.0):
        self.foreign.append({"id": f"f{local_seq}", "local_seq": local_seq, "frame_id": frame, "event_type": event_type,
                             "data": data or {"f": local_seq}, "aggregate_id": "a",
                             "timestamp": (NOW - timedelta(seconds=seconds_ago)).isoformat()})
        self.bound_local = max(self.bound_local, local_seq)

    def handle(self, request: httpx.Request) -> httpx.Response:
        q = dict(request.url.params)
        route = "export" if request.url.path.endswith("/export") else "foreign"
        self.requests.append({"route": route, **q})
        if self.on_request is not None:
            self.on_request(route, q)
        limit = int(q.get("limit", 100))
        if "event_type" in q and self.raise_typed_once == route:
            self.raise_typed_once = None
            raise httpx.ConnectError("connection refused")
        if "event_type" in q and self.fail_typed_once == route:
            self.fail_typed_once = None
            return httpx.Response(503, text="busy")
        if route == "export" and self.export_status != 200:
            return httpx.Response(self.export_status, text=self.export_body)
        if route == "foreign" and self.foreign_status != 200:
            return httpx.Response(self.foreign_status, json={"detail": {"code": "index_missing"}})
        rows, key, bound = (self.local, "seq", self.bound_seq) if route == "export" else (self.foreign, "local_seq", self.bound_local)
        cur = q.get("since_seq", q.get("since_local_seq"))
        if cur is not None:
            pick = [r for r in sorted(rows, key=lambda r: r[key]) if r[key] > int(cur) and (self.serves_past_bound or r[key] <= bound)]
        else:       # the legacy read: after a stamp (strictly), of one type if asked, oldest first, cut at the limit, as the routes do
            pick = sorted(rows, key=lambda r: r["timestamp"])
            if "since" in q:
                since = datetime.fromisoformat(q["since"])
                pick = [r for r in pick if datetime.fromisoformat(r["timestamp"]) > since]
            if "event_type" in q:
                pick = [r for r in pick if r["event_type"] == q["event_type"]]
        headers = {}
        if q.get("settled") == "true" and self.names_bound:
            headers["X-Settled-Seq" if route == "export" else "X-Settled-Local-Seq"] = str(bound)
            if self.stale:
                headers["X-Settled-Stale"] = "1"
        return httpx.Response(200, json=pick[:limit], headers=headers)

    def pairs_of(self, route):
        return [r for r in self.requests if r["route"] == route and ("since_seq" in r or "since_local_seq" in r)]


@pytest.fixture
def store(monkeypatch):
    s = FakeStore()
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(s.handle), timeout=5))
    return s


async def _placed(p, *reactors):
    """The poller's first cycle: it places its positions at the store's bound (nothing is delivered, every leading reactor is put back to its own
    catch-up); the reactors are then marked caught up, as their loops do after a complete cycle of their own."""
    assert await p.run_cycle() is True
    for r in reactors:
        assert r._poll_caught_up is False, "the poller's start puts every leading reactor back to catching up"
        r._poll_caught_up = True


# ---------------------------------------------------------------------------------------------------- requests per cycle

async def test_one_request_pair_per_cycle_for_any_number_of_reactors(store):
    rs = [_reactor(f"TypeA{i}")[0] for i in range(12)]
    store.add(1, "TypeA3"); store.add_foreign(1, "TypeA5")
    p = reactor_poller.get()
    assert await p.run_cycle() is True            # the first cycle also places the cursors (one more pair, once)
    store.requests.clear()
    assert await p.run_cycle() is True
    assert [r["route"] for r in store.requests] == ["export", "foreign"] or sorted(r["route"] for r in store.requests) == ["export", "foreign"], store.requests
    assert len(store.requests) == 2, f"{len(store.requests)} requests for twelve reactors in one cycle"
    assert rs and all("event_type" not in r for r in store.requests), "the poller asks for no type"


async def test_the_control_each_reactors_own_poll_makes_a_pair_per_reactor(monkeypatch):
    """What the poller replaces: the same twelve reactors, each on its own cycle."""
    rs = [_reactor(f"TypeB{i}")[0] for i in range(12)]
    seen: List[str] = []
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(lambda req: (seen.append(req.url.path), httpx.Response(200, json=[]))[1]), timeout=5))
    for r in rs:
        r._last_polled_ts = NOW - timedelta(minutes=1)
        assert await r._do_polling_backstop_cycle() is True
    assert len(seen) == 24, len(seen)


# ---------------------------------------------------------------------------------------------------- delivery

async def test_each_reactor_receives_each_event_of_its_type_once(store):
    a, got_a = _reactor("AlphaEvent")
    b, got_b = _reactor("BetaEvent")
    p = reactor_poller.get()
    await _placed(p, a, b)
    store.add(1, "AlphaEvent"); store.add(2, "BetaEvent"); store.add(3, "AlphaEvent"); store.add(4, "OtherEvent")
    store.add_foreign(1, "BetaEvent", frame="peer.example")
    # the socket already delivered local event 1
    await a._dispatch_event({"id": "l1", "event_type": "AlphaEvent", "data": {"s": 1}, "timestamp": NOW.isoformat()})
    assert await p.run_cycle() is True
    assert await p.run_cycle() is True            # a second cycle serves nothing new: nothing is handed out twice
    await asyncio.sleep(0)
    assert sorted(e["s"] for e in got_a) == [1, 3], got_a
    assert sorted(e.get("s", e.get("f")) for e in got_b) == [1, 2], got_b
    foreign = [e for e in got_b if "f" in e][0]
    assert foreign["_foreign_frame_id"] == "peer.example", "a foreign copy says whose it is, as the reactors' own poll does"


async def test_a_reactor_that_is_not_leading_here_is_given_nothing(store):
    a, got_a = _reactor("AlphaEvent")
    a._is_leader = False
    store.add(1, "AlphaEvent")
    assert await reactor_poller.get().run_cycle() is True
    assert got_a == [] and store.requests == [], "no reactor leads here: no request, nothing delivered"


async def test_the_poller_moves_each_reactors_durable_cursor(store, _fresh):
    a, _ = _reactor("AlphaEvent")
    await _placed(reactor_poller.get(), a)
    store.add(1, "AlphaEvent", minutes_ago=2)
    assert await reactor_poller.get().run_cycle() is True
    assert a._last_polled_ts is not None and a._last_polled_ts == datetime.fromisoformat(store.local[0]["timestamp"])
    assert _fresh and _fresh[-1][0] == a.leader_key


# ---------------------------------------------------------------------------------------------------- the settled bound

async def test_a_store_that_serves_past_its_bound_does_not_move_the_cursor_past_it(store):
    a, got = _reactor("AlphaEvent")
    p = reactor_poller.get()
    await _placed(p, a)
    store.add(1, "AlphaEvent"); store.add(2, "AlphaEvent"); store.add(3, "AlphaEvent")
    assert await p.run_cycle() is True
    assert p.export_cursor == 3
    # seq 5 is served although the bound is still 3 (4 has not committed); the cursor stays at 3
    store.serves_past_bound = True
    store.local.append({"id": "l5", "seq": 5, "event_type": "AlphaEvent", "data": {"s": 5}, "aggregate_id": "a", "timestamp": NOW.isoformat(), "version": 1})
    assert await p.run_cycle() is True
    assert p.export_cursor == 3, p.export_cursor
    # seq 4 commits late, the bound moves to 5: the next cycle serves 4 (and 5 again, which the reactor drops by id)
    store.local.append({"id": "l4", "seq": 4, "event_type": "AlphaEvent", "data": {"s": 4}, "aggregate_id": "a", "timestamp": NOW.isoformat(), "version": 1})
    store.bound_seq = 5
    assert await p.run_cycle() is True
    assert p.export_cursor == 5
    await asyncio.sleep(0)
    assert sorted(e["s"] for e in got) == [1, 2, 3, 4, 5], got


async def test_an_empty_page_moves_the_cursor_to_the_bound(store):
    a, _ = _reactor("AlphaEvent")
    p = reactor_poller.get()
    store.add(1, "AlphaEvent")
    await p.run_cycle()
    assert (p.export_cursor, p.foreign_cursor) == (1, 0), "the first cycle places the positions at the bounds"
    store.bound_seq = 40     # the sequence moved on (other writers' events that no reactor listens to are not the poller's business)
    store.bound_local = 7
    await p.run_cycle()
    assert (p.export_cursor, p.foreign_cursor) == (40, 7)


async def test_a_store_that_names_no_bound_is_not_followed(store):
    a, got = _reactor("AlphaEvent")
    store.names_bound = False
    store.add(1, "AlphaEvent")
    p = reactor_poller.get()
    assert await p.run_cycle() is False
    assert p.healthy is False and p.unsupported_until > 0 and got == []
    assert reactor_poller.covers(a) is False, "the reactor keeps its own poll"


async def test_a_store_without_the_foreign_index_is_not_followed(store):
    a, got = _reactor("AlphaEvent")
    store.foreign_status = 409
    store.add(1, "AlphaEvent")
    p = reactor_poller.get()
    assert await p.run_cycle() is False
    assert p.healthy is False and p.unsupported_until > 0
    n = len(store.requests)
    assert await p.run_cycle() is True            # waiting out the recheck: no request at all
    assert len(store.requests) == n and reactor_poller.covers(a) is False


# ---------------------------------------------------------------------------------------------------- who covers whom

async def test_covers_needs_the_switch_the_catch_up_and_a_healthy_poller(store, monkeypatch):
    a, _ = _reactor("AlphaEvent")
    store.add(1, "AlphaEvent")
    p = reactor_poller.get()
    assert reactor_poller.covers(a) is False, "no cycle yet: not healthy"
    assert await p.run_cycle() is True
    assert reactor_poller.covers(a) is False, "the poller's start put the reactor back to its own catch-up"
    a._poll_caught_up = True
    assert reactor_poller.covers(a) is True
    a._poll_caught_up = False
    assert reactor_poller.covers(a) is False, "a reactor that has not caught up as leader runs its own cycle first"
    a._poll_caught_up = True
    monkeypatch.setenv("REACTOR_SHARED_POLLER", "off")
    assert reactor_poller.covers(a) is False, "the switch restores the per-reactor polls"
    monkeypatch.delenv("REACTOR_SHARED_POLLER")
    p.last_cycle_at -= 1000
    assert reactor_poller.covers(a) is False, "a poller that has not run for three intervals covers nobody"


async def test_the_switch_off_makes_no_request_and_starts_nothing(store, monkeypatch):
    a, got = _reactor("AlphaEvent")
    store.add(1, "AlphaEvent")
    monkeypatch.setenv("REACTOR_SHARED_POLLER", "off")
    p = reactor_poller.get()
    assert await p.run_cycle() is True and store.requests == [] and got == []
    p.ensure_started()
    assert p._task is None


async def test_the_reactors_loop_runs_its_own_cycle_to_catch_up_then_leaves_it_to_the_poller(store, monkeypatch):
    a, _ = _reactor("AlphaEvent")
    a._poll_caught_up = False
    a.initial_delay_seconds = 0
    a.polling_backstop_interval_seconds = 0
    monkeypatch.setattr(EventStoreReactor, "_backstop_delay", staticmethod(lambda base, n, cap: 0.01))
    own = []

    async def _cycle():
        own.append(1)
        return True
    monkeypatch.setattr(a, "_do_polling_backstop_cycle", _cycle)
    store.add(1, "AlphaEvent")
    p = reactor_poller.get()
    assert await p.run_cycle() is True            # the poller places its positions: the reactor is put back to its own catch-up
    t = asyncio.create_task(a._polling_backstop_loop())
    await asyncio.sleep(0.05)
    assert len(own) >= 1 and a._poll_caught_up is True
    assert await p.run_cycle() is True            # the poller is healthy now and the reactor is caught up: covered
    n = len(own)
    await asyncio.sleep(0.1)
    a._running = False
    t.cancel()
    assert len(own) == n, "a covered reactor makes no cycle of its own"
    # it loses leadership, then gains it again: it catches up again
    a._is_leader = False
    a._running = True
    t = asyncio.create_task(a._polling_backstop_loop())
    await asyncio.sleep(0.05)
    assert a._poll_caught_up is False
    a._is_leader = True
    await asyncio.sleep(0.1)
    a._running = False
    t.cancel()
    assert len(own) > n


async def test_the_shortest_interval_a_led_reactor_asks_for_is_the_pollers(store):
    _reactor("SlowEvent", 30)
    p = reactor_poller.get()
    store.add(1, "SlowEvent")
    await p.run_cycle()
    assert p.interval == 30.0
    _reactor("CrossFrameLike", 10)
    await p.run_cycle()
    assert p.interval == 10.0


# ---------------------------------------------------------------------------------------------------- the first cycle and a burst

async def test_the_first_cycle_starts_at_the_stores_bound_and_puts_the_reactors_back_to_their_own_catch_up(store):
    """The lead's case C: five minutes back handed a worker that had just taken over the last five minutes again. At the bound, what lies behind it is
    each reactor's own catch-up to read (from its durable cursor, AFTER the bound was taken), and nothing is delivered twice."""
    a, got = _reactor("AlphaEvent")
    for s in (10, 11, 12):
        store.add(s, "AlphaEvent", minutes_ago=2)
    p = reactor_poller.get()
    assert p.epoch == 0
    assert await p.run_cycle() is True
    first = [r for r in store.requests if "since" in r]
    assert [r["route"] for r in first] == ["export", "foreign"] and all(r["limit"] == "1" and r["settled"] == "true" for r in first)
    assert datetime.fromisoformat(first[0]["since"]) >= NOW, "the placing request asks for what happens after now: no rows, only the bound"
    assert store.pairs_of("export")[0]["since_seq"] == "12", store.requests
    await asyncio.sleep(0)
    assert got == [], "behind the bound the poller delivers nothing"
    assert a._poll_caught_up is False and p.epoch == 1
    assert await p.run_cycle() is True and p.epoch == 1, "a later cycle keeps its positions and puts nobody back"


async def test_a_full_page_is_followed_at_once(store, monkeypatch):
    monkeypatch.setenv("REACTOR_POLLER_LIMIT", "2")
    a, got = _reactor("AlphaEvent")
    p = reactor_poller.get()
    await _placed(p, a)
    for s in range(1, 6):
        store.add(s, "AlphaEvent", minutes_ago=3)
    store.requests.clear()
    assert await p.run_cycle() is True
    assert len(store.pairs_of("export")) == 3, store.pairs_of("export")     # 2, 2, 1
    assert p.export_cursor == 5
    await asyncio.sleep(0)
    assert sorted(e["s"] for e in got) == [1, 2, 3, 4, 5]


# ---------------------------------------------------------------------------------------------------- leadership and the durable cursor

async def test_a_reactor_that_has_not_caught_up_keeps_its_durable_cursor(store, _fresh):
    """After a restart or a change of leader the first event the poller hands a new leader must not replace the cursor its own catch-up cycle
    loads from the durable copy (it runs when the in-memory cursor is None): the gap between the two would be lost."""
    a, got = _reactor("AlphaEvent")
    p = reactor_poller.get()
    await _placed(p)
    a._poll_caught_up = False
    store.add(1, "AlphaEvent", minutes_ago=2)
    assert await reactor_poller.get().run_cycle() is True
    await asyncio.sleep(0)
    assert [e["s"] for e in got] == [1], "the event itself is still delivered (the dedup ring drops the repeat)"
    assert a._last_polled_ts is None and _fresh == [], "but the cursor, and its durable copy, stay where they were"
    a._poll_caught_up = True
    store.add(2, "AlphaEvent", minutes_ago=1)
    await reactor_poller.get().run_cycle()
    assert a._last_polled_ts is not None and _fresh, "caught up: the poller moves it"


def test_losing_leadership_is_one_place_and_resets_the_catch_up():
    a, _ = _reactor("AlphaEvent")
    assert a._is_leader and a._poll_caught_up
    a._lose_leadership()
    assert a._is_leader is False and a._poll_caught_up is False
    src = inspect.getsource(EventStoreReactor)
    assert src.count("self._is_leader = False") == 1, "a leadership lost anywhere else would leave the reactor 'caught up'"


async def test_a_reactor_that_lost_leadership_is_not_covered_even_when_it_is_back_before_its_loop_looks(store):
    a, _ = _reactor("AlphaEvent")
    store.add(1, "AlphaEvent")
    await _placed(reactor_poller.get(), a)
    assert reactor_poller.covers(a) is True
    a._is_leader = False                 # a reactor that is not the leader here is not covered, whatever else is true of it
    assert reactor_poller.covers(a) is False
    a._is_leader = True
    assert reactor_poller.covers(a) is True
    a._lose_leadership()                 # the Redis blip
    a._is_leader = True                  # the same worker takes the lease straight back (what _ws_loop does)
    assert reactor_poller.covers(a) is False, "it has to catch up again by its own cycle first"
    assert reactor_poller.covers(a) is False
    a._poll_caught_up = True             # which is what its loop sets after that cycle
    assert reactor_poller.covers(a) is True


# ---------------------------------------------------------------------------------------------------- a store that is slow, or fails

async def test_a_store_that_keeps_serving_its_previous_bound_stops_covering_the_reactors(store, caplog):
    a, _ = _reactor("AlphaEvent")
    store.add(1, "AlphaEvent")
    store.stale = True
    p = reactor_poller.get()
    name = "agentvault_registry.background_tasks.reactor_poller"
    with caplog.at_level(logging.INFO, logger=name):
        await _placed(p, a)
        assert await p.run_cycle() is True                                    # twice is normal: a long transaction ends
        assert reactor_poller.covers(a) is True
        assert await p.run_cycle() is False                                    # the third: the backstop is blind, say so
        assert reactor_poller.covers(a) is False
        assert any(r.levelno == logging.WARNING and "previous settled bound" in r.getMessage() for r in caplog.records)
        store.stale = False
        assert await p.run_cycle() is True and reactor_poller.covers(a) is True


async def test_a_cycle_that_raises_makes_the_poller_unhealthy(store, monkeypatch):
    a, _ = _reactor("AlphaEvent")
    store.add(1, "AlphaEvent")
    p = reactor_poller.get()
    await _placed(p, a)
    assert reactor_poller.covers(a) is True
    monkeypatch.setattr(reactor_poller, "INITIAL_DELAY_S", 0.0)
    monkeypatch.setattr(EventStoreReactor, "_backstop_delay", staticmethod(lambda base, n, cap: 0.05))

    async def boom():
        raise ValueError("a seq that is not a number")
    monkeypatch.setattr(p, "run_cycle", boom)
    p.ensure_started()
    await asyncio.sleep(0.15)
    p._task.cancel()
    assert p.healthy is False and reactor_poller.covers(a) is False, "reactors stay covered by a poller that fails every time"


async def test_a_409_that_is_not_the_missing_index_is_not_retried_every_cycle(store, caplog):
    a, got = _reactor("AlphaEvent")
    store.add(1, "AlphaEvent")
    store.export_status, store.export_body = 409, '{"detail":{"code":"sequence_cache"}}'
    p = reactor_poller.get()
    with caplog.at_level(logging.INFO, logger="agentvault_registry.background_tasks.reactor_poller"):
        assert await p.run_cycle() is False
    assert p.unsupported_until > 0 and any("sequence_cache" in r.getMessage() for r in caplog.records if r.levelno == logging.WARNING)
    n = len(store.requests)
    assert await p.run_cycle() is True and len(store.requests) == n, "no request until the recheck"


async def test_after_an_outage_longer_than_the_lookback_the_poller_starts_again_at_the_bound(store):
    """What lies between the old cursors and now was the reactors' own polling's: replaying all of it would hand every reactor an outage's worth of
    events its own cycles already handled. The start is made again, at the bound, and the reactors catch up once more from their durable cursors."""
    a, _ = _reactor("AlphaEvent")
    for s in (1, 2, 3):
        store.add(s, "AlphaEvent", minutes_ago=2)
    p = reactor_poller.get()
    await _placed(p, a)
    store.requests.clear()
    await p.run_cycle()
    assert not [r for r in store.requests if "since" in r], "within the lookback the cursors are kept"
    assert a._poll_caught_up is True and p.epoch == 1
    p.last_ok_at -= EventStoreReactor.polling_backstop_initial_lookback_seconds + 60
    store.add(4, "AlphaEvent", minutes_ago=1)
    store.requests.clear()
    await p.run_cycle()
    assert [r["route"] for r in store.requests if "since" in r] == ["export", "foreign"], "after it the first-cycle start is made again"
    assert p.export_cursor == 4 and p.epoch == 2 and a._poll_caught_up is False


# ---------------------------------------------------------------------------------------------------- the operators' handshake

def _make_pki(tmp_path):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    def key():
        return ec.generate_private_key(ec.SECP256R1())

    def name(cn):
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])

    def cert(subject_key, cn, issuer_key=None, issuer_cn=None, ca=False, san=None):
        b = (x509.CertificateBuilder().subject_name(name(cn)).issuer_name(name(issuer_cn or cn)).public_key(subject_key.public_key())
             .serial_number(x509.random_serial_number()).not_valid_before(dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=5))
             .not_valid_after(dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1))
             .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
             # Python 3.13's default verification is strict: it wants the key identifiers and, on a CA, the key usage
             .add_extension(x509.SubjectKeyIdentifier.from_public_key(subject_key.public_key()), critical=False)
             .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key((issuer_key or subject_key).public_key()), critical=False))
        if ca:
            b = b.add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False, data_encipherment=False,
                                              key_agreement=False, key_cert_sign=True, crl_sign=True, encipher_only=False, decipher_only=False),
                                critical=True)
        if san:
            b = b.add_extension(x509.SubjectAlternativeName([x509.DNSName(san)]), critical=False)
        return b.sign(issuer_key or subject_key, hashes.SHA256())

    def pem(c):
        return c.public_bytes(serialization.Encoding.PEM)

    def keypem(k):
        return k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())

    pub_k, spire_k, srv_k, cli_k = key(), key(), key(), key()
    pub_ca, spire_ca = cert(pub_k, "Public Test CA", ca=True), cert(spire_k, "SPIRE Test CA", ca=True)
    server = cert(srv_k, "localhost", pub_k, "Public Test CA", san="localhost")      # the parent's address carries a PUBLIC CA's certificate
    client = cert(cli_k, "operator-svid", spire_k, "SPIRE Test CA")                   # the operator's SVID is a SPIRE one
    d = tmp_path / "certs"
    d.mkdir()
    (d / "svid.0.pem").write_bytes(pem(client)); (d / "svid.0.key").write_bytes(keypem(cli_k)); (d / "bundle.0.pem").write_bytes(pem(spire_ca))
    (tmp_path / "public_ca.pem").write_bytes(pem(pub_ca)); (tmp_path / "server.pem").write_bytes(pem(server) + pem(pub_ca))
    (tmp_path / "server.key").write_bytes(keypem(srv_k)); (tmp_path / "spire_ca.pem").write_bytes(pem(spire_ca))
    return d


class _Parent:
    """A parent's store behind its sidecar: public certificate, a client certificate required and verified against the SPIRE bundle."""

    def __init__(self, tmp_path):
        self.hits: List[str] = []
        parent = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                parent.hits.append(self.path.split("?")[0])
                body = json.dumps([{"id": "p1", "seq": 1, "event_type": "AlphaEvent", "data": {"s": 1}, "aggregate_id": "a",
                                    "timestamp": NOW.isoformat(), "version": 1}] if "/export" in self.path and "since_seq" in self.path else []).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("X-Settled-Seq", "1"); self.send_header("X-Settled-Local-Seq", "0")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(tmp_path / "server.pem", tmp_path / "server.key")
        ctx.verify_mode = ssl.CERT_REQUIRED
        ctx.load_verify_locations(cafile=str(tmp_path / "spire_ca.pem"))
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.socket = ctx.wrap_socket(self.srv.socket, server_side=True)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


@pytest.fixture
def operator(tmp_path, monkeypatch):
    certs = _make_pki(tmp_path)
    parent = _Parent(tmp_path)
    monkeypatch.setenv("SVID_CERT_DIR", str(certs))
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "public_ca.pem"))     # the "system roots": the public CA that signed the parent's certificate
    monkeypatch.setenv("EVENT_STORE_URL", f"https://localhost:{parent.port}")
    monkeypatch.delenv("INTERNAL_API_KEY", raising=False)
    monkeypatch.setenv("FEDERATION_LICENSE_KEY", "tp_fed_test")
    es_ssl_helper._CACHED_CTX, es_ssl_helper._CACHED_STAMP = None, ()
    yield parent, certs
    parent.close()
    es_ssl_helper._CACHED_CTX, es_ssl_helper._CACHED_STAMP = None, ()


async def test_the_old_construction_cannot_reach_a_parent_with_a_public_certificate(operator):
    """The cause, held as a control: a context that trusts the SPIRE bundle alone fails the handshake before any request leaves."""
    from agentvault_registry.core.tls_client import client_cert_verify
    parent, certs = operator
    verify = client_cert_verify(str(certs / "bundle.0.pem"), (str(certs / "svid.0.pem"), str(certs / "svid.0.key")))
    async with httpx.AsyncClient(verify=verify, timeout=5) as c:
        with pytest.raises(httpx.ConnectError) as e:
            await c.get(f"https://localhost:{parent.port}/api/v1/events/export", params={"since_seq": 0})
    assert "CERTIFICATE_VERIFY_FAILED" in str(e.value) and parent.hits == []


async def test_an_operators_poll_reaches_its_parent(operator, monkeypatch):
    parent, _ = operator
    a, got = _reactor("AlphaEvent")
    p = reactor_poller.get()
    assert await p.run_cycle() is True, "the poller's handshake with the parent failed"
    assert any(h.endswith("/events/export") for h in parent.hits) and any(h.endswith("/events/foreign") for h in parent.hits)
    assert p.healthy is True


async def test_the_reactors_own_cycle_reaches_a_parent_too(operator):
    """The catch-up cycle on gaining leadership, and the switch-off path, share the corrected trust."""
    parent, _ = operator
    a, got = _reactor("AlphaEvent")
    a._last_polled_ts = NOW - timedelta(minutes=5)
    assert await a._do_polling_backstop_cycle() is True
    assert any(h.endswith("/events/export") for h in parent.hits), parent.hits


# ---------------------------------------------------------------------------------------------------- a failure is said out loud

async def test_a_failing_store_is_warned_about_once_and_its_recovery_is_said(store, caplog):
    """The operators' polls failed for as long as they ran and the one line that said so was at DEBUG: here a failure is a WARNING, said once."""
    a, got = _reactor("AlphaEvent")
    store.add(1, "AlphaEvent")
    p = reactor_poller.get()
    name = "agentvault_registry.background_tasks.reactor_poller"
    store.export_status = 502
    with caplog.at_level(logging.INFO, logger=name):
        for _ in range(4):
            assert await p.run_cycle() is False
        said = [r for r in caplog.records if r.name == name and r.levelno == logging.WARNING]
        assert len(said) == 1 and "502" in said[0].getMessage(), [r.getMessage() for r in caplog.records]
        assert reactor_poller.covers(a) is False
        store.export_status = 200
        assert await p.run_cycle() is True
        assert any(r.levelno == logging.INFO and "following the store again" in r.getMessage() for r in caplog.records)
        a._poll_caught_up = True      # (its own catch-up, which the poller's start asked for)
        assert reactor_poller.covers(a) is True


async def test_a_handshake_failure_is_a_warning_that_names_the_cause(operator, caplog, monkeypatch):
    parent, certs = operator
    monkeypatch.setenv("SSL_CERT_FILE", "/nonexistent/ca.pem")      # the public CA is gone: the same failure the operators had
    es_ssl_helper._CACHED_CTX, es_ssl_helper._CACHED_STAMP = None, ()
    a, _ = _reactor("AlphaEvent")
    p = reactor_poller.get()
    with caplog.at_level(logging.INFO, logger="agentvault_registry.background_tasks.reactor_poller"):
        assert await p.run_cycle() is False
    said = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING and "ReactorPoller" in r.getMessage()]
    assert said and "CERTIFICATE_VERIFY_FAILED" in said[0], said


# ---------------------------------------------------------------------------------------------------- the lead's read (2026-12-15)
# LEAD_86E1_READ.md: three cases that lost or repeated events at fb68b3a63, each measured with the switch off and on. Each test below is run with both
# (the switch off is the control: the reactors' own polls, as before V0686) and each was red on fb68b3a63 with the switch on.

async def _val(v):
    return v


def _worker(event_type: str):
    """A reactor of a worker that has just taken leadership (not caught up, no in-memory position), polling with no pause, serial dispatch."""
    r, got = _reactor(event_type, interval=0)
    r._poll_caught_up = False
    r.initial_delay_seconds = 0
    return r, got


async def _drive(store, p, r, monkeypatch, rounds=50):
    monkeypatch.setattr(EventStoreReactor, "_backstop_delay", staticmethod(lambda base, n, cap: 0.01))
    t = asyncio.create_task(r._polling_backstop_loop())
    try:
        for _ in range(rounds):
            await p.run_cycle()
            await asyncio.sleep(0.03)
    finally:
        r._running = False
        t.cancel()


def _ids(got):
    return [e.get("s", e.get("f")) for e in got]


@pytest.mark.parametrize("switch", ["off", "on"])
async def test_case_a_an_outage_of_2505_events_of_one_type_reaches_the_reactor_whole(store, monkeypatch, switch):
    """After an outage a reactor catches up from its durable cursor. Its own cycle reads a page of 1000; the poller starts at the store's bound. A
    reactor that counted ONE cycle that answered as 'caught up' was covered from the poller's position, and the 1500 events between were lost."""
    monkeypatch.setenv("REACTOR_SHARED_POLLER", switch)
    for i in range(1, 2501):
        store.add(i, "AlphaEvent", seconds_ago=7200 - i * 2)          # 2 h to 37 min ago
    for i in range(2501, 2506):
        store.add(i, "AlphaEvent", seconds_ago=60)
    monkeypatch.setattr(EventStoreReactor, "_load_cursor_from_redis", lambda self: _val(NOW - timedelta(seconds=7200)))
    r, got = _worker("AlphaEvent")
    await _drive(store, reactor_poller.get(), r, monkeypatch)
    assert sorted(_ids(got)) == list(range(1, 2506)), f"{len(set(_ids(got)))} of 2505 delivered, {len(got) - len(set(_ids(got)))} twice"
    assert r._poll_caught_up is True


@pytest.mark.parametrize("switch", ["off", "on"])
@pytest.mark.parametrize("route", ["foreign", "export"])
async def test_case_b_one_503_on_one_of_the_two_routes_while_a_reactor_catches_up_loses_nothing(store, monkeypatch, switch, route):
    """Its own cycle answers True when ANY request was answered. One route's 503 once (at a roll the store starts together with the registry) left
    that route's events unread, and the reactor was covered from the poller's position all the same."""
    monkeypatch.setenv("REACTOR_SHARED_POLLER", switch)
    for i in range(1, 11):
        if route == "foreign":
            store.add_foreign(i, "AlphaEvent", seconds_ago=1800 + i)
        else:
            store.add(i, "AlphaEvent", seconds_ago=1800 + i)
    store.fail_typed_once = route
    monkeypatch.setattr(EventStoreReactor, "_load_cursor_from_redis", lambda self: _val(NOW - timedelta(seconds=3600)))
    r, got = _worker("AlphaEvent")
    await _drive(store, reactor_poller.get(), r, monkeypatch)
    assert sorted(_ids(got)) == list(range(1, 11)), _ids(got)
    assert store.fail_typed_once is None, "the 503 was served: the cycle that met it did not count as the catch-up"


@pytest.mark.parametrize("switch", ["off", "on"])
async def test_case_c_a_worker_that_takes_over_is_not_handed_the_last_five_minutes_again(store, monkeypatch, switch):
    """The poller's first position was five minutes back, whatever the reactors had handled; the new worker's dedup ring starts empty. 600 events of
    the last 290 s, all handled by the worker that led before (its durable cursor is the last of them): none may be handed over again."""
    monkeypatch.setenv("REACTOR_SHARED_POLLER", switch)
    for i in range(1, 601):
        store.add(i, "AlphaEvent", seconds_ago=290 - i * 0.45)
    for i in range(1, 51):
        store.add_foreign(i, "AlphaEvent", seconds_ago=290 - i * 5)      # and 50 foreign copies in the same five minutes
    monkeypatch.setattr(EventStoreReactor, "_load_cursor_from_redis", lambda self: _val(NOW - timedelta(seconds=19)))
    r, got = _worker("AlphaEvent")
    await _drive(store, reactor_poller.get(), r, monkeypatch)
    assert got == [], f"{len(got)} events handed to the handler again"
    assert r._poll_caught_up is True


async def test_an_event_after_the_start_reaches_a_worker_that_took_over_once_and_only_once(store, monkeypatch):
    """The other side of case C: nothing is missed either. Events committed between the poller's start and the reactor's catch-up are read by the
    catch-up (it reads after the bound was taken) and handed again by the poller (they lie past the bound): the ring drops the repeat."""
    store.add(1, "AlphaEvent", seconds_ago=100)
    monkeypatch.setattr(EventStoreReactor, "_load_cursor_from_redis", lambda self: _val(NOW - timedelta(seconds=200)))
    r, got = _worker("AlphaEvent")
    p = reactor_poller.get()
    assert await p.run_cycle() is True                                 # the bound is 1
    store.add(2, "AlphaEvent", seconds_ago=50)                         # committed after it
    await _drive(store, p, r, monkeypatch)
    assert r._poll_caught_up is True
    r._running = True                                                  # (the drive stopped its loop): the poller now covers it
    store.add(3, "AlphaEvent", seconds_ago=1)
    await p.run_cycle()
    await asyncio.sleep(0)
    assert sorted(_ids(got)) == [1, 2, 3], _ids(got)


async def test_a_full_page_stops_the_reactors_position_at_its_end_even_when_the_other_route_has_a_later_event(store, monkeypatch):
    """The lead's last paragraph: the position was the latest stamp of BOTH routes, so a full local page and a later foreign event skipped what lay
    between. It now stops at the end of the lowest full page, the cycle says it is not complete, and the next one runs at once."""
    monkeypatch.setattr(EventStoreReactor, "polling_backstop_limit", 3)
    for i in range(1, 6):
        store.add(i, "AlphaEvent", seconds_ago=60 - i)                 # five local events, ending 55 s ago
    store.add_foreign(1, "AlphaEvent", seconds_ago=10)                 # a foreign copy, later than all of them
    r, got = _worker("AlphaEvent")
    r._last_polled_ts = NOW - timedelta(seconds=100)
    assert await r._do_polling_backstop_cycle() is True
    assert r._cycle_complete is False and r._cycle_more is True
    assert r._last_polled_ts == NOW - timedelta(seconds=57), "the position is the end of the full page (the third local event), not the foreign copy's stamp"
    assert await r._do_polling_backstop_cycle() is True                # reads on from there: the page of two is not full
    assert r._cycle_complete is True and r._cycle_more is False
    assert r._last_polled_ts == NOW - timedelta(seconds=10)
    assert sorted(e["s"] for e in got if "s" in e) == [1, 2, 3, 4, 5] and [e["f"] for e in got if "f" in e] == [1]


@pytest.mark.parametrize("how", ["fail_typed_once", "raise_typed_once"])
async def test_a_cycle_that_missed_a_route_is_not_complete_and_the_next_one_is(store, monkeypatch, how):
    """A 503 and a refused connection (the store starting with the registry) are the two ways a request does not answer."""
    for i in range(1, 4):
        store.add(i, "AlphaEvent", seconds_ago=30 + i)
    store.add_foreign(1, "AlphaEvent", seconds_ago=20)
    setattr(store, how, "foreign")
    r, got = _worker("AlphaEvent")
    r._last_polled_ts = NOW - timedelta(seconds=100)
    assert await r._do_polling_backstop_cycle() is True, "one answer is still an answer: no backoff"
    assert r._cycle_complete is False
    assert await r._do_polling_backstop_cycle() is True
    assert r._cycle_complete is True and [e["f"] for e in got if "f" in e] == [1]


async def test_a_cycle_that_began_before_the_poller_took_its_positions_does_not_count_as_the_catch_up(store, monkeypatch):
    """What it read may predate the bound the poller started at: the events between would be nobody's. The loop runs the cycle again."""
    r, _ = _worker("AlphaEvent")
    p = reactor_poller.get()
    monkeypatch.setattr(EventStoreReactor, "_backstop_delay", staticmethod(lambda base, n, cap: 0.01))
    states = []                          # whether the reactor counted as caught up when each cycle began

    async def cycle():
        states.append(r._poll_caught_up)
        if len(states) == 1:
            p.epoch += 1                 # the poller took new positions while this cycle was out
        return True
    monkeypatch.setattr(r, "_do_polling_backstop_cycle", cycle)
    t = asyncio.create_task(r._polling_backstop_loop())
    await asyncio.sleep(0.15)
    r._running = False
    t.cancel()
    assert states[:2] == [False, False], "the first cycle did not count, so the second began as the first did"
    assert len(states) >= 3 and states[2] is True and r._poll_caught_up is True, "the second cycle, with no move, did"


async def test_a_catch_up_that_reads_full_pages_runs_its_next_cycle_at_once_but_not_for_ever(store, monkeypatch):
    r, _ = _worker("AlphaEvent")
    monkeypatch.setattr(EventStoreReactor, "_backstop_delay", staticmethod(lambda base, n, cap: 30.0))     # the pause the loop would otherwise take
    calls = []

    async def cycle():
        calls.append(1)
        r._cycle_complete, r._cycle_more = len(calls) >= 4, len(calls) < 4
        return True
    monkeypatch.setattr(r, "_do_polling_backstop_cycle", cycle)
    t = asyncio.create_task(r._polling_backstop_loop())
    await asyncio.sleep(0.15)
    assert len(calls) == 4 and r._poll_caught_up is True, "three full pages, then a complete one, with no pause between"
    r._running = False
    t.cancel()
    r2, _ = _worker("BetaEvent")
    n = []

    async def endless():
        n.append(1)
        r2._cycle_complete, r2._cycle_more = False, True
        return True
    monkeypatch.setattr(r2, "_do_polling_backstop_cycle", endless)
    t2 = asyncio.create_task(r2._polling_backstop_loop())
    await asyncio.sleep(0.3)
    r2._running = False
    t2.cancel()
    assert len(n) == reactor_base._IMMEDIATE_REPEATS_MAX + 1 and r2._poll_caught_up is False, len(n)


async def test_a_reactor_that_took_leadership_while_the_poller_was_reading_gets_the_page_too(store):
    """Targets are chosen when the page has arrived: the reactor's own catch-up began after it became leader and may have read before the page was
    read, so the page that was in flight when it took the lease goes to it as well (its ring drops what it has)."""
    a, _ = _reactor("AlphaEvent")
    b, got_b = _reactor("BetaEvent")
    b._is_leader, b._poll_caught_up = False, False
    p = reactor_poller.get()
    await _placed(p, a)
    store.add(1, "BetaEvent")

    def flip(route, q):
        if route == "export" and "since_seq" in q:
            b._is_leader = True               # leadership arrives while the request is out
    store.on_request = flip
    assert await p.run_cycle() is True
    await asyncio.sleep(0)
    assert _ids(got_b) == [1], got_b


# ---------------------------------------------------------------------------------------- taking over the lead (the lead's read, last section)
@pytest.mark.parametrize("switch", ["off", "on"])
async def test_a_worker_that_takes_the_lead_back_reads_its_position_again_from_redis(store, monkeypatch, switch):
    """The lead's probe D: 600 events of the last two hours, all handled by the worker that led meanwhile (the durable position is past all of them).
    The worker that took the lead BACK still held the position where IT stopped, two hours ago: it read all 600 again, with the poller off too."""
    monkeypatch.setenv("REACTOR_SHARED_POLLER", switch)
    for i in range(1, 601):
        store.add(i, "AlphaEvent", seconds_ago=7200 - i * 10)
    monkeypatch.setattr(EventStoreReactor, "_load_cursor_from_redis", lambda self: _val(NOW - timedelta(seconds=1199)))
    r, got = _worker("AlphaEvent")
    r._last_polled_ts = NOW - timedelta(seconds=7200)       # where this worker stopped when it led last
    r._lose_leadership()
    r._is_leader = True                                      # it takes the lead back
    await _drive(store, reactor_poller.get(), r, monkeypatch)
    assert got == [], f"{len(got)} events the other worker handled were handed to the handler again"
    assert r._poll_caught_up is True
    assert r._last_polled_ts >= NOW - timedelta(seconds=1199), "the position is the later of its own and the durable one"


async def test_a_worker_that_takes_the_lead_keeps_its_own_position_when_it_is_the_later(store, monkeypatch):
    """The later of the two: an old durable copy (a failed save) never moves a reactor's own position back."""
    store.add(1, "AlphaEvent", seconds_ago=500)
    monkeypatch.setattr(EventStoreReactor, "_load_cursor_from_redis", lambda self: _val(NOW - timedelta(seconds=3600)))
    r, got = _worker("AlphaEvent")
    r._last_polled_ts = NOW - timedelta(seconds=100)
    r._lose_leadership()
    r._is_leader = True
    await _drive(store, reactor_poller.get(), r, monkeypatch, rounds=10)
    assert got == [], "the event is older than the reactor's own position"


async def test_a_worker_that_takes_the_lead_fills_its_dedup_ring_again_from_redis(store, monkeypatch):
    """The ring it warmed at its start is as old as its start; what another worker handled since is in Redis (the fifteen events the store's socket repeats on
    every new connection among them): the ring is filled again at every new lead, so the catch-up drops them."""
    for i in range(1, 4):
        store.add(i, "AlphaEvent", seconds_ago=60 - i)
    monkeypatch.setattr(EventStoreReactor, "_load_cursor_from_redis", lambda self: _val(NOW - timedelta(seconds=120)))
    warmed: List[str] = []

    async def warm(self):
        warmed.append("warm")
        self._seen_event_ids["l1"] = 0.0
        self._seen_event_ids["l2"] = 0.0           # handled by the other worker, whose cursor save lagged behind
    monkeypatch.setattr(EventStoreReactor, "_warm_dedup_from_redis", warm)
    r, got = _worker("AlphaEvent")
    r._lose_leadership()
    r._is_leader = True
    await _drive(store, reactor_poller.get(), r, monkeypatch, rounds=10)
    assert _ids(got) == [3], _ids(got)
    assert warmed == ["warm"], "once per lead, not once per cycle"
    r._lose_leadership()                            # the lead is lost and taken again: refreshed again
    r._running, r._is_leader = True, True
    t = asyncio.create_task(r._polling_backstop_loop())
    await asyncio.sleep(0.1)
    r._running = False
    t.cancel()
    assert warmed == ["warm", "warm"]


async def test_a_lead_lost_and_taken_again_while_the_catch_up_cycle_runs_does_not_let_that_cycle_count(store, monkeypatch):
    """`_lose_leadership` puts the catch-up back; the end of a cycle that began under the earlier lead must not set it again: that cycle read from the
    position the earlier lead left, and another worker led in between."""
    r, _ = _worker("AlphaEvent")
    monkeypatch.setattr(EventStoreReactor, "_backstop_delay", staticmethod(lambda base, n, cap: 0.01))
    states = []                          # whether the reactor counted as caught up when each cycle began

    async def cycle():
        states.append(r._poll_caught_up)
        if len(states) == 1:
            r._lose_leadership()         # a blip in Redis: the lease is lost and taken straight back, inside this cycle
            r._is_leader = True
        return True
    monkeypatch.setattr(r, "_do_polling_backstop_cycle", cycle)
    t = asyncio.create_task(r._polling_backstop_loop())
    await asyncio.sleep(0.15)
    r._running = False
    t.cancel()
    assert states[:2] == [False, False], "the first cycle ran under a lead that was lost: it did not count, so the second began as the first did"
    assert len(states) >= 3 and states[2] is True and r._poll_caught_up is True, "the second cycle, under one lead, did"


async def test_a_lead_lost_for_good_while_the_catch_up_cycle_runs_leaves_the_reactor_not_caught_up(store, monkeypatch):
    r, _ = _worker("AlphaEvent")
    monkeypatch.setattr(EventStoreReactor, "_backstop_delay", staticmethod(lambda base, n, cap: 0.01))

    async def cycle():
        r._lose_leadership()
        return True
    monkeypatch.setattr(r, "_do_polling_backstop_cycle", cycle)
    t = asyncio.create_task(r._polling_backstop_loop())
    await asyncio.sleep(0.1)
    r._running = False
    t.cancel()
    assert r._poll_caught_up is False and r._is_leader is False


async def test_a_reactor_that_took_the_lead_and_caught_up_while_the_poller_awaited_its_bound_is_put_back(store):
    """The list of leaders the poller's cycle began with is not the list that must be reset: this reactor's catch-up may have read before the bound the
    poller then took, so what lies between would be nobody's. The reset asks who leads once the bound is in."""
    a, _ = _reactor("AlphaEvent")
    b, _ = _reactor("BetaEvent")
    b._is_leader, b._poll_caught_up = False, False
    p = reactor_poller.get()

    def flip(route, q):
        if route == "export" and "since" in q and q.get("limit") == "1" and "event_type" not in q:     # the request that places the positions
            b._is_leader, b._poll_caught_up = True, True       # b took the lead and caught up while it was out
    store.on_request = flip
    assert await p.run_cycle() is True
    assert b._poll_caught_up is False and a._poll_caught_up is False, "every reactor that leads when the positions are taken catches up once more"


async def test_a_lead_lost_while_the_refresh_runs_is_refreshed_again_at_the_next_one(store, monkeypatch):
    r, _ = _worker("AlphaEvent")
    monkeypatch.setattr(EventStoreReactor, "_backstop_delay", staticmethod(lambda base, n, cap: 0.01))
    calls = []

    async def refresh():
        calls.append(1)
        if len(calls) == 1:
            r._lose_leadership()           # the lease goes while the position and the ring are being read ...
            r._is_leader = True            # ... and is taken again: what was read belongs to the lead before
    monkeypatch.setattr(r, "_refresh_on_lead", refresh)
    monkeypatch.setattr(r, "_do_polling_backstop_cycle", lambda: _val(True))
    t = asyncio.create_task(r._polling_backstop_loop())
    await asyncio.sleep(0.1)
    r._running = False
    t.cancel()
    assert len(calls) == 2, f"refreshed {len(calls)} time(s): once for the lead that was lost, once for the one that followed"
