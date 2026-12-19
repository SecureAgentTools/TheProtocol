"""V0686 86-E1 (order gwo_5fe62c376eecf8f7a2852bd3; design 86-ES_DESIGN section 7.1): ONE poller per process for every reactor's backstop.

BEFORE: each of a registry's 63 reactors polled the store's two routes for its own event type every 30 seconds (about 150 requests a cycle, five a
second per store, whatever the traffic; nearly all of a store's reads), with a cursor that moved only on an event of its own type, so a rare type re-read
its whole gap every cycle. An operator registry's polls never arrived at all (backstop_client_config: the handshake failed, silently).

NOW: the first reactor to start in a process starts the poller. Each cycle it asks the store ONCE for the local events after its cursor
(GET /events/export?since_seq=N&settled=true, no type) and ONCE for the foreign copies after theirs (GET /events/foreign?since_local_seq=N&settled=true),
and hands every event to the reactors of this process that lead and listen to its type. The reactors' own dedup (the event id ring) drops an id they
have already seen by the socket, which stays the fast path. A reactor still takes the old, typed, per-reactor poll once on gaining leadership, to
catch up from its durable cursor, and again whenever the poller is not healthy; the poller moves each reactor's durable cursor as it delivers.

THE CURSOR NEVER PASSES THE STORE'S SETTLED SEQ. `seq` is drawn at INSERT and a lower one can commit after a higher one was served; the routes answer
only up to a bound (services/settled_bound.py in the store) and name it in a header. A page that ends before the bound leaves the cursor at its last
seq; an empty or short page moves it to the bound. A store that does not name a bound (an older store) or has no index for the foreign cursor yet
(409 index_missing) is not followed: the poller reports unhealthy and the reactors keep their own polls.

REQUESTS: one pair per cycle per PROCESS that leads a reactor (a registry runs a few worker processes; reactor leadership is elected per reactor
across them), at the shortest interval any of its led reactors asks for (the cross-frame reactors ask for 10 s, the rest 30 s). A page that comes
back full is followed at once (up to MAX_PAGES), so a burst is caught up within a cycle.

WHERE IT STARTS (the lead's read of 2026-12-15): at the store's settled bound of that moment, never behind it. Every reactor that leads in this process
then catches up once by its own typed cycle from its durable cursor (`_poll_caught_up` is put back), and that cycle reads AFTER the bound was taken, so it
sees everything up to the bound; the poller delivers what comes after. Nothing between is missed and nothing before is handed over twice (starting five
minutes back handed a worker that had just taken over, whose dedup ring starts empty, the last five minutes again). A reactor has caught up only after a
cycle in which every request was answered 200 and no page came back full (reactor_base), and not when this poller took its positions meanwhile (`epoch`).

SWITCH: REACTOR_SHARED_POLLER=off restores the per-reactor polls exactly as before V0686, for one release (every reactor polls its own type, the
operators' now reach their parent: see backstop_client_config).
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import httpx

from . import reactor_base
from .reactor_base import EventStoreReactor, backstop_client_config

logger = logging.getLogger(__name__)

try:
    from prometheus_client import Counter, Gauge

    POLLER_REQUESTS_TOTAL = Counter(
        "reactor_poller_requests_total",
        "Requests the shared reactor poller made to the event store, by route and outcome",
        labelnames=["registry", "route", "outcome"],  # route: export|foreign; outcome: ok|error|unbounded|index_missing
    )
    POLLER_HEALTHY = Gauge(
        "reactor_poller_healthy",
        "1 while the shared reactor poller covers the reactors that lead in this process; 0 otherwise",
        labelnames=["registry"],
    )
    _PROM = True
except ImportError:  # pragma: no cover
    _PROM = False

MAX_PAGES = 20
RECHECK_UNSUPPORTED_S = 600.0
STALE_CYCLES_MAX = 3
PROBLEM_LOG_EVERY_S = 600.0  # the same failure is said again after this long, a different one at once
DEFAULT_INTERVAL_S = 30.0
INITIAL_DELAY_S = 20.0  # after the reactors' own 15 s, so the first leaders exist when the first cycle looks


def switch_on() -> bool:
    return (os.getenv("REACTOR_SHARED_POLLER", "on") or "on").strip().lower() not in ("off", "false", "0", "no")


def _limit() -> int:
    try:
        return max(1, min(1000, int(os.getenv("REACTOR_POLLER_LIMIT", "1000"))))
    except ValueError:
        return 1000


def _note(route: str, outcome: str) -> None:
    if _PROM:
        POLLER_REQUESTS_TOTAL.labels(registry=reactor_base._registry_label(), route=route, outcome=outcome).inc()


def _parse_ts(value: Any) -> Optional[datetime]:
    try:
        ts = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


class SharedPoller:
    def __init__(self) -> None:
        self.export_cursor: Optional[int] = None
        self.foreign_cursor: Optional[int] = None
        self.healthy: bool = False
        self.last_cycle_at: float = 0.0
        self.interval: float = DEFAULT_INTERVAL_S
        self.unsupported_until: float = 0.0
        self.requests: Dict[str, int] = {"export": 0, "foreign": 0}
        self.cycles: int = 0
        self._task: Optional["asyncio.Task[None]"] = None
        self._consec_failures: int = 0
        self._problem_said: Optional[str] = None
        self._problem_said_at: float = 0.0
        self.last_ok_at: float = time.monotonic()   # the last cycle that asked the store and was answered in full
        self._stale_cycles: int = 0
        self._stale_now: bool = False
        # Moves each time this poller takes new positions. A reactor cycle that began before the move may have read before the bound was taken,
        # so it does not count as the reactor's catch-up (reactor_base._polling_backstop_loop).
        self.epoch: int = 0

    # ------------------------------------------------------------------ who it serves

    @staticmethod
    def leaders() -> List[EventStoreReactor]:
        return [r for r in reactor_base._live_instances
                if r._running and r._is_leader and r.polling_backstop_enabled]

    def covers(self, reactor: EventStoreReactor) -> bool:
        """May `reactor` skip its own cycle? Only when the switch is on, it has caught up as leader, and this poller is alive and healthy."""
        if not switch_on() or not reactor._is_leader or not reactor._poll_caught_up or not self.healthy:
            return False
        return time.monotonic() - self.last_cycle_at < 3 * max(self.interval, 1.0) + 5.0

    # ------------------------------------------------------------------ lifecycle

    def ensure_started(self) -> None:
        if self._task is not None and not self._task.done():
            return
        if not switch_on():
            return
        self._task = asyncio.get_running_loop().create_task(self._loop(), name="reactor-shared-poller")

    async def stop(self) -> None:
        t, self._task = self._task, None
        if t is not None:
            t.cancel()
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass
        self.healthy = False

    async def _loop(self) -> None:
        await asyncio.sleep(INITIAL_DELAY_S)
        while True:
            try:
                ok = await self.run_cycle()
            except asyncio.CancelledError:
                break
            except Exception as e:  # one bad cycle must not end the poller: the reactors cover while it is unhealthy
                self._problem(f"cycle error: {type(e).__name__}: {e}")
                self._set_healthy(False)    # last_cycle_at is fresh, so without this the reactors would stay covered by a poller that fails every time
                ok = False
            self._consec_failures = 0 if ok else min(self._consec_failures + 1, 8)
            try:
                await asyncio.sleep(EventStoreReactor._backstop_delay(
                    self.interval, self._consec_failures, float(EventStoreReactor.polling_backstop_backoff_cap_seconds)))
            except asyncio.CancelledError:
                break

    # ------------------------------------------------------------------ one cycle

    async def run_cycle(self) -> bool:
        """One cycle. True: the store answered both routes with a bound, and every event after the cursors went to the reactors that lead here."""
        self.last_cycle_at = time.monotonic()
        if not switch_on():
            self._set_healthy(False)
            return True
        leaders = self.leaders()
        if not leaders:
            return True  # nothing to hand events to: no request, health unchanged
        if time.monotonic() < self.unsupported_until:
            self._set_healthy(False)
            return True  # the store cannot be followed yet; the reactors poll for themselves (re-asked every RECHECK_UNSUPPORTED_S)
        cfg = backstop_client_config()
        if cfg is None:
            self._set_healthy(False)
            return True
        client_kwargs, headers, es_url = cfg
        if self.export_cursor is not None and time.monotonic() - self.last_ok_at > float(EventStoreReactor.polling_backstop_initial_lookback_seconds):
            # Away longer than a reactor's own lookback: the reactors polled for themselves meanwhile (or none led here), so what lies between the
            # old cursors and now is theirs. Starting again at the lookback replays at most that window instead of the whole outage.
            self.export_cursor = self.foreign_cursor = None
        self.interval = float(min(r.polling_backstop_interval_seconds for r in leaders))

        self._stale_now = False
        async with httpx.AsyncClient(**client_kwargs) as client:
            if self.export_cursor is None or self.foreign_cursor is None:
                if not await self._start_cursors(client, es_url, headers):
                    self._set_healthy(False)
                    return False
                # The positions are the store's bound of this moment: what lies behind it is each reactor's own catch-up to read, from its durable cursor.
                self.epoch += 1
                for r in self.leaders():      # asked again: a reactor that took the lead and caught up while the bound was awaited is not in the list the cycle began with, and its catch-up may have read before the bound
                    r._poll_caught_up = False
            ok_e, ok_f = await asyncio.gather(
                self._follow(client, es_url, headers, "export"),
                self._follow(client, es_url, headers, "foreign"),
            )
        ok = ok_e and ok_f
        if ok:
            self.last_ok_at = time.monotonic()
            # A store that serves its PREVIOUS bound (a long transaction holds the new one) is still right, but nothing newer reaches the reactors
            # while it lasts, and they are not polling: after STALE_CYCLES_MAX such answers in a row the reactors poll for themselves again.
            self._stale_cycles = self._stale_cycles + 1 if self._stale_now else 0
            if self._stale_cycles >= STALE_CYCLES_MAX:
                self._problem(f"the store has served its previous settled bound for {self._stale_cycles} cycles (a long transaction holds it)")
                ok = False
        self._set_healthy(ok)
        return ok

    def _problem(self, what: str) -> None:
        """Say a failure out loud: at WARNING, when it is new or has not been said for PROBLEM_LOG_EVERY_S. (The operators' polls failed for as long
        as they ran and the one line that said so was at DEBUG.)"""
        now = time.monotonic()
        if what != self._problem_said or now - self._problem_said_at >= PROBLEM_LOG_EVERY_S:
            logger.warning(f"[ReactorPoller] {what}; the reactors poll for themselves while this lasts")
            self._problem_said, self._problem_said_at = what, now

    def _set_healthy(self, value: bool) -> None:
        if value and self._problem_said is not None:
            logger.info(f"[ReactorPoller] following the store again (was: {self._problem_said})")
            self._problem_said = None
        self.healthy = value
        if _PROM:
            POLLER_HEALTHY.labels(registry=reactor_base._registry_label()).set(1 if value else 0)

    def _unsupported(self, why: str) -> None:
        self.unsupported_until = time.monotonic() + RECHECK_UNSUPPORTED_S
        self._problem(f"the store cannot be followed ({why}), asking again in {int(RECHECK_UNSUPPORTED_S)} s")

    async def _get(self, client: httpx.AsyncClient, es_url: str, headers: Dict[str, str], route: str, params: Dict[str, Any]):
        path = "/api/v1/events/export" if route == "export" else "/api/v1/events/foreign"
        self.requests[route] += 1
        try:
            resp = await client.get(f"{es_url}{path}", params=params, headers=headers)
        except Exception as e:
            _note(route, "error")
            self._problem(f"{route} request failed: {type(e).__name__}: {e}")
            return None
        if resp.status_code == 409:
            if "index_missing" in resp.text:
                _note(route, "index_missing")
                self._unsupported("the store's foreign_events has no local_seq index yet")
            else:
                _note(route, "error")
                self._unsupported(f"{route} answered 409: {resp.text[:120]}")
            return None
        if resp.status_code != 200:
            _note(route, "error")
            self._problem(f"{route} answered {resp.status_code}")
            return None
        header = "x-settled-seq" if route == "export" else "x-settled-local-seq"
        try:
            bound = int(resp.headers[header])
            events = resp.json()
        except (KeyError, ValueError):
            _note(route, "unbounded")
            self._unsupported("the store names no settled bound: it predates V0686")
            return None
        if not isinstance(events, list):
            _note(route, "error")
            self._problem(f"{route} answered something that is not a list")
            return None
        _note(route, "ok")
        if resp.headers.get("x-settled-stale"):
            self._stale_now = True
        return events, bound

    async def _start_cursors(self, client: httpx.AsyncClient, es_url: str, headers: Dict[str, str]) -> bool:
        """The first cycle only (and after a long absence): put each cursor at the store's settled bound of this moment, which the two routes name in
        a header of any `settled` answer (a request for what happened after now asks for no rows)."""
        params = {"since": datetime.now(timezone.utc).isoformat(), "limit": 1, "settled": "true"}
        got_e, got_f = await asyncio.gather(self._get(client, es_url, headers, "export", params),
                                            self._get(client, es_url, headers, "foreign", params))
        if got_e is None or got_f is None:
            return False
        self.export_cursor = got_e[1]
        self.foreign_cursor = got_f[1]
        return True

    @classmethod
    def _by_name(cls) -> Dict[str, List[EventStoreReactor]]:
        """Who is to get an event, read when the page has been fetched: a reactor that took leadership while the request was out has begun its own
        catch-up, which may have read before the page did, so the page goes to it too (its dedup ring drops what it already saw)."""
        by_name: Dict[str, List[EventStoreReactor]] = {}
        for r in cls.leaders():
            for name in r._event_names:
                by_name.setdefault(name, []).append(r)
        return by_name

    async def _follow(self, client: httpx.AsyncClient, es_url: str, headers: Dict[str, str], route: str) -> bool:
        key = "seq" if route == "export" else "local_seq"
        limit = _limit()
        cursor = self.export_cursor if route == "export" else self.foreign_cursor
        for _ in range(MAX_PAGES):
            params = {("since_seq" if route == "export" else "since_local_seq"): cursor, "limit": limit, "settled": "true"}
            got = await self._get(client, es_url, headers, route, params)
            if got is None:
                self._store_cursor(route, cursor)
                return False
            events, bound = got
            await self._hand_out(events, self._by_name())
            seqs = [int(e[key]) for e in events if e.get(key) is not None]
            if seqs:
                cursor = min(max(cursor, max(seqs)), bound)
            if len(events) < limit:
                cursor = max(cursor, bound)  # everything up to the bound is in: the gap past the last event holds none
                break
        self._store_cursor(route, cursor)
        return True

    def _store_cursor(self, route: str, cursor: Optional[int]) -> None:
        if route == "export":
            self.export_cursor = cursor
        else:
            self.foreign_cursor = cursor

    async def _hand_out(self, events: List[Dict[str, Any]], by_name: Dict[str, List[EventStoreReactor]]) -> None:
        """Each reactor gets its events in the order served; the reactors work side by side, so a slow one (a serial reactor awaits its handler
        inline) does not hold up the others' deliveries."""
        per_reactor: Dict[int, List[Dict[str, Any]]] = {}
        owners: Dict[int, EventStoreReactor] = {}
        for ev in events:
            targets = by_name.get(ev.get("event_type") or "")
            if not targets:
                continue
            event_id = ev.get("id") or ev.get("event_id")
            # the WS-style payload the reactors' own cycle builds, so a handler sees one shape whichever path delivered the event
            envelope = {
                "id": event_id,
                "event_type": ev.get("event_type"),
                "aggregate_id": ev.get("aggregate_id", ""),
                "data": ev.get("data", {}) or {},
                "timestamp": ev.get("timestamp"),
                "version": ev.get("version", 1),
                # §TRUSTWIRE: a foreign copy names the emitting frame as `frame_id`; local events have none and stay unmarked
                "source_frame": ev.get("frame_id"),
            }
            for r in targets:
                owners[id(r)] = r
                per_reactor.setdefault(id(r), []).append(envelope)
        if per_reactor:
            await asyncio.gather(*(self._deliver(owners[k], batch) for k, batch in per_reactor.items()))

    @staticmethod
    async def _deliver(r: EventStoreReactor, batch: List[Dict[str, Any]]) -> None:
        for envelope in batch:
            try:
                await r._dispatch_event(dict(envelope))
                ts = _parse_ts(envelope.get("timestamp"))
                if ts is not None:
                    await r._note_polled_through(ts)
            except Exception as e:
                logger.debug(f"[ReactorPoller:{r._label}] dispatch error: {type(e).__name__}: {e}")


_poller = SharedPoller()


def get() -> SharedPoller:
    return _poller


def covers(reactor: EventStoreReactor) -> bool:
    return _poller.covers(reactor)


def ensure_started() -> None:
    _poller.ensure_started()


def reset() -> None:
    """Tests: a fresh poller (module state otherwise outlives a test)."""
    global _poller
    _poller = SharedPoller()
