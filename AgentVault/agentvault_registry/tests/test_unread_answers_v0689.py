"""Order 89-AM: a page that could not read says so, and never shows a zero.

Every route here is asked twice. Once with the places it reads from down: it names them under "unread" and the numbers of
that part are null. Once with them up and holding nothing: the numbers are 0, the lists are empty and there is no "unread".
The last test walks every admin status route the app serves and turns red for a new one that answers 200 from a failed
read without saying so.

Faked: every httpx call (Prometheus, the Event Store, the TEG, probes), Redis through leader.get_redis, and the database
session. A read that goes another way (another HTTP library, a Redis client of its own) is not seen by the walk.
"""
from __future__ import annotations

import asyncio
import json
import re
import sys
from typing import Any, List

import httpx
import pytest
from sqlalchemy.exc import OperationalError

from agentvault_registry import security
from agentvault_registry.background_tasks import leader
from agentvault_registry.database import get_db
from agentvault_registry.main import app
from agentvault_registry.services.admin_route_rule import served_routes

PREFIX = "/api/v1"


# ── the places a route reads from, faked ────────────────────────────────────

class World:
    http_down = False      # every HTTP answer is a refused connection
    redis_down = False
    db_down = False
    asked: List[str] = []  # "<place><<the function of a router or service that asked>"

    def note(self, place: str) -> None:
        frame = sys._getframe(2)
        while frame:
            module = frame.f_globals.get("__name__", "")
            if module.startswith(("agentvault_registry.routers", "agentvault_registry.services")):
                self.asked.append(f"{place}<{frame.f_code.co_name}")
                return
            frame = frame.f_back


def _nothing_there(request: httpx.Request) -> httpx.Response:
    """A source that answers and holds nothing."""
    path = request.url.path
    if path == "/api/v1/query":
        return httpx.Response(200, json={"status": "success", "data": {"resultType": "vector", "result": []}})
    if path == "/api/v1/projections/stats":
        return httpx.Response(200, json={"total_events": 0, "unique_agents": 0, "event_counts": {}})
    if path == "/api/v1/projections/supply-audit":
        return httpx.Response(200, json={"status": "OK", "delta": 0.0, "net_supply": 0.0, "total_circulating": 0.0})
    if path == "/api/v1/admin/treasury/balance":
        return httpx.Response(200, json={"balance": 0})
    return httpx.Response(200, json=[])


class _Rows:
    def scalar(self): return 0
    def scalar_one(self): return 0
    def scalar_one_or_none(self): return None
    def one_or_none(self): return None
    def first(self): return _Zeros()
    def one(self): return _Zeros()
    def fetchone(self): return _Zeros()
    def all(self): return []
    def fetchall(self): return []
    def scalars(self): return self
    def mappings(self): return self
    def unique(self): return self
    def __iter__(self): return iter(())


class _Zeros:
    """A row of counts: every column 0."""
    def __bool__(self): return False
    def __getattr__(self, name): return 0
    def __getitem__(self, key): return 0


class _Session:
    def __init__(self, world: World): self.world = world

    async def execute(self, *args, **kwargs):
        if self.world.db_down:
            self.world.note("database")
            raise OperationalError("select", {}, Exception("down"))
        return _Rows()

    async def scalar(self, *args, **kwargs): return 0
    async def scalars(self, *args, **kwargs): return _Rows()
    async def get(self, *args, **kwargs): return None
    async def commit(self): pass
    async def rollback(self): pass
    async def flush(self): pass
    async def close(self): pass
    def add(self, *args): pass


class _Redis:
    def __init__(self, world: World): self.world = world

    async def scan_iter(self, *args, **kwargs):
        if self.world.redis_down:
            self.world.note("redis")
            raise ConnectionError("redis is down")
        for key in ():
            yield key

    def __getattr__(self, name):
        async def call(*args, **kwargs):
            if self.world.redis_down:
                self.world.note("redis")
                raise ConnectionError("redis is down")
            return [] if name in ("lrange", "keys", "smembers", "zrange", "mget") else None
        return call


class _Admin:
    id = 1
    is_admin = True
    name = "status-walk"
    email = "status-walk@example.org"

    def __getattr__(self, name): return True if name.startswith("admin_") else None


@pytest.fixture
def world(monkeypatch):
    w = World()
    w.asked = []
    monkeypatch.delenv("EVENT_STORE_B_URL", raising=False)

    async def send(transport, request):
        if w.http_down:
            w.note(request.url.host)
            raise httpx.ConnectError("down", request=request)
        return _nothing_there(request)

    def send_sync(transport, request):
        if w.http_down:
            w.note(request.url.host)
            raise httpx.ConnectError("down", request=request)
        return _nothing_there(request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", send_sync)

    real_get_redis = leader.get_redis

    async def redis():
        return _Redis(w)

    for module in [m for n, m in list(sys.modules.items()) if n.startswith("agentvault_registry")]:
        if getattr(module, "get_redis", None) is real_get_redis:
            monkeypatch.setattr(module, "get_redis", redis)
        # a status answer cached by an earlier test would hide the sources of this one
        cache = getattr(module, "_STATUS_CACHE", None)
        if isinstance(cache, dict):
            monkeypatch.setitem(cache, "data", None)
            monkeypatch.setitem(cache, "ts", 0.0)

    monkeypatch.setitem(app.dependency_overrides, security.get_current_developer, lambda: _Admin())
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: _Session(w))
    return w


async def _get(path: str) -> httpx.Response:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://registry.test", timeout=30) as client:
        return await asyncio.wait_for(client.get(PREFIX + path), 25)


def _ok(response: httpx.Response) -> Any:
    assert response.status_code == 200, (response.status_code, response.text)
    return response.json()


def _at(body: Any, dotted: str) -> Any:
    for key in dotted.split("."):
        body = body[key]
    return body


# ── one row of the list each: (route, the place, what is then null, what the same answers when nothing is there) ──

ROWS = [
    ("/admin/eventstore-stats", ["event_store"],
     ["total_events", "unique_agents", "event_counts"], {"total_events": 0, "unique_agents": 0, "event_counts": {}}),
    ("/admin/saga-timeout/status", ["prometheus"],
     ["summary.settlements_timed_out_24h", "summary.cross_frame_refunded_24h", "summary.pending_now", "summary.errors_24h",
      "summary.settlement_cycles_24h", "summary.cross_frame_cycles_24h", "per_registry", "frame_pair_matrix"],
     {"summary.errors_24h": 0, "per_registry": [], "frame_pair_matrix": [], "pending_settlements": []}),
    ("/admin/saga-timeout/events", ["event_store"],
     ["events", "total_returned"], {"events": [], "total_returned": 0}),
    ("/admin/collusion/status", ["prometheus"],
     ["summary.cycles_24h", "summary.errors_24h", "summary.registries_reporting", "errors_by_stage", "per_registry"],
     {"summary.cycles_24h": 0, "summary.errors_24h": 0, "errors_by_stage": {}, "per_registry": []}),
    ("/admin/cross-teg-sweeper/status", ["prometheus"],
     ["summary.cycles_24h", "summary.aborted_24h", "summary.resumed_24h", "summary.errors_24h", "summary.pending_total",
      "summary.teg_count", "per_op"],
     {"summary.cycles_24h": 0, "summary.teg_count": 0, "per_op": []}),
    ("/admin/cross-teg-sweeper/events", ["event_store"],
     ["events", "total_returned"], {"events": [], "total_returned": 0}),
    ("/admin/canary-rebalancer/status", ["prometheus"],
     ["summary.cycles_24h", "summary.funded_24h", "summary.errors_24h", "summary.avt_disbursed_24h",
      "by_home_kind.funded", "by_home_kind.errors"],
     {"summary.cycles_24h": 0, "summary.avt_disbursed_24h": "0", "by_home_kind.funded": {}, "by_home_kind.errors": {}}),
    ("/admin/canary-rebalancer/events", ["event_store"],
     ["events", "total_returned"], {"events": [], "total_returned": 0}),
    ("/admin/agent-card-pullsync/status", ["prometheus"],
     ["summary.cycles_24h", "summary.pulls_200_24h", "summary.pulls_304_24h", "summary.pulls_4xx_24h",
      "summary.pulls_5xx_24h", "summary.pulls_timeout_24h", "summary.pulls_skipped_24h", "summary.drift_events_24h",
      "drift_24h_by_field", "cycles_24h_by_registry"],
     {"summary.pulls_200_24h": 0, "summary.drift_events_24h": 0, "drift_24h_by_field": {}, "cycles_24h_by_registry": {}}),
    ("/admin/agent-card-pullsync/events", ["event_store"],
     ["events", "total_returned"], {"events": [], "total_returned": 0}),
    ("/admin/canary-judge/status", ["prometheus"],
     ["summary.in_flight_count"], {"summary.in_flight_count": 0}),
    ("/admin/agent-health/status", ["prometheus"],
     ["summary.cycles_24h", "summary.probes_24h", "summary.state_changes_24h", "summary.registries_reporting",
      "probes_by_outcome", "transitions_grid", "per_registry"],
     {"summary.cycles_24h": 0, "summary.agents_active": 0, "probes_by_outcome": {}, "transitions_grid": {},
      "per_registry": []}),
    ("/admin/canary-ironhand/status", ["prometheus"],
     ["summary.revocation_p95_propagation_ms"],
     {"summary.revocation_p95_propagation_ms": None, "summary.cycles_24h": 0}),
    ("/admin/canary/status", ["event_store"],
     ["summary.delta_frame_a"], {"summary.delta_frame_a": 0.0, "summary.delta_frame_b": None}),
    ("/admin/supply-auditor/status", ["event_store", "prometheus"],
     ["summary.cycles_24h", "summary.breaches_24h", "summary.errors_24h", "summary.registries_reporting",
      "summary.live_status", "summary.live_delta", "summary.live_net_supply", "summary.live_total_circulating",
      "errors_by_reason", "per_registry", "live_audit"],
     {"summary.breaches_24h": 0, "summary.live_delta": 0.0, "errors_by_reason": {}, "per_registry": []}),
    ("/admin/supply-auditor/events", ["event_store"],
     ["events", "total_returned"], {"events": [], "total_returned": 0}),
    ("/admin/federation-sync/status", ["prometheus"],
     ["summary.cycles_24h", "summary.errors_24h", "summary.registries_reporting", "errors_by_reason", "per_registry"],
     {"summary.cycles_24h": 0, "summary.stale_active_peers": 0, "errors_by_reason": {}, "per_registry": []}),
    ("/admin/federation/local-events", ["event_store"],
     ["events", "count"], {"events": [], "count": 0}),
]


@pytest.mark.parametrize("path,places,nulls,empty", ROWS, ids=[r[0] for r in ROWS])
async def test_a_source_that_does_not_answer_is_named_and_its_numbers_are_null(world, path, places, nulls, empty):
    world.http_down = True
    body = _ok(await _get(path))
    assert body.get("unread") == places, body
    for field in nulls:
        assert _at(body, field) is None, (field, _at(body, field))


@pytest.mark.parametrize("path,places,nulls,empty", ROWS, ids=[r[0] for r in ROWS])
async def test_a_source_that_holds_nothing_reads_as_nothing(world, path, places, nulls, empty):
    body = _ok(await _get(path))
    assert "unread" not in body, body
    for field, value in empty.items():
        assert _at(body, field) == value, (field, _at(body, field))


@pytest.mark.parametrize("path", [r[0] for r in ROWS])
async def test_a_source_that_answers_an_error_is_not_an_empty_one(world, monkeypatch, path):
    async def error(transport, request):
        return httpx.Response(500, json={"detail": "no"})
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", error)
    assert _ok(await _get(path)).get("unread"), path


async def test_the_database_part_of_the_saga_status_is_named_too(world):
    world.db_down = True
    body = _ok(await _get("/admin/saga-timeout/status"))
    assert body.get("unread") == ["database"], body
    assert body["pending_settlements"] is None
    assert body["summary"]["errors_24h"] == 0


async def test_one_event_type_that_cannot_be_read_keeps_the_others_and_is_named(world, monkeypatch):
    async def half(transport, request):
        if request.url.params.get("event_type") == "CrossFrameTransferRefunded":
            return httpx.Response(500)
        return httpx.Response(200, json=[{"event_type": "SettlementSagaTimedOut", "data": {}, "timestamp": "2026-01-01"}])
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", half)
    body = _ok(await _get("/admin/saga-timeout/events"))
    assert body["unread"] == ["event_store"] and body["total_returned"] == 1, body


async def test_the_judge_says_nothing_of_a_path_health_it_could_not_read(world, monkeypatch):
    from agentvault_registry.routers import canary_judge_admin as judge

    class Db(_Session):
        calls = 0

        async def execute(self, *args, **kwargs):
            self.calls += 1
            rows = [(1, "a to b", "async", True, "passed", 2, None)] if self.calls == 1 else []
            return iter(rows)

    world.http_down = True
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: Db(world))
    monkeypatch.setitem(judge._STATUS_CACHE, "data", None)
    body = _ok(await _get("/admin/canary-judge/status"))
    assert body["per_path"][0]["health"] is None, body["per_path"][0]
    assert body["per_path"][0]["passes_24h"] == 2


async def test_the_recent_events_are_refused_when_redis_cannot_be_read(world):
    world.redis_down = True
    response = await _get("/admin/eventstore-recent")
    assert response.status_code == 503, (response.status_code, response.text)
    assert "redis" in response.text


async def test_the_recent_events_are_an_empty_list_when_there_are_none(world):
    assert _ok(await _get("/admin/eventstore-recent")) == []


async def test_the_simple_health_check_names_the_version_that_runs(world, monkeypatch):
    monkeypatch.setenv("IMAGE_TAG", "TheProtocolReleaseV9999")
    assert _ok(await _get("/admin/health-check/simple"))["version"] == "TheProtocolReleaseV9999"


# ── the supply figures: a delta that was not read is never 0 ────────────────

async def test_a_registry_whose_delta_was_not_read_is_not_healthy_and_not_zero(world, monkeypatch):
    async def cycles_only(transport, request):
        query = request.url.params.get("query", "")
        if "supply_audit_cycle_total" in query:
            return httpx.Response(200, json={"status": "success", "data": {"result": [
                {"metric": {"registry_id": "r1"}, "value": [0, "3"]}]}})
        return _nothing_there(request)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", cycles_only)
    body = _ok(await _get("/admin/supply-auditor/status"))
    row = body["per_registry"][0]
    assert row["cycles_24h"] == 3 and row["last_delta"] is None and row["healthy"] is None, row


async def test_a_local_audit_that_never_ran_shows_no_delta(world):
    cycle = _ok(await _get("/admin/supply-auditor/status"))["local_last_cycle"]
    assert cycle["last_audit_iso"] is None
    for key in ("delta", "net_supply", "total_circulating", "tokens_issued", "tokens_destroyed", "tokens_fees"):
        assert cycle[key] is None, (key, cycle[key])


async def test_a_configured_second_ledger_that_is_down_is_named(world, monkeypatch):
    monkeypatch.setenv("EVENT_STORE_B_URL", "http://second-store.test:8200")

    async def one_down(transport, request):
        if request.url.host == "second-store.test":
            raise httpx.ConnectError("down", request=request)
        return _nothing_there(request)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", one_down)
    body = _ok(await _get("/admin/canary/status"))
    assert body["unread"] == ["event_store"], body
    assert body["summary"]["delta_frame_a"] == 0.0 and body["summary"]["delta_frame_b"] is None, body["summary"]


# ── the other parts of the joined routes ────────────────────────────────────

async def test_the_agents_part_of_the_health_status_is_named_when_the_database_is_down(world):
    world.db_down = True
    body = _ok(await _get("/admin/agent-health/status"))
    assert body.get("unread") == ["database"], body
    for field in ("summary.agents_active", "summary.agents_unhealthy", "summary.agents_unreachable",
                  "summary.agents_never_observed", "db_summary", "flapping_or_down"):
        assert _at(body, field) is None, (field, _at(body, field))


async def test_a_peer_is_not_called_stale_when_its_cards_could_not_be_read(world, monkeypatch):
    class Peer:
        id, name, base_url, status, peer_type = 1, "oslo", "https://oslo.test", "ACTIVE", "registry"
        parent_registry_id, last_synced_at, last_health_check_attempt_at = None, None, None
        health_check_failure_count = 0

    class Db(_Session):
        calls = 0

        async def execute(self, *args, **kwargs):
            self.calls += 1
            if self.calls > 1:
                raise OperationalError("select", {}, Exception("down"))

            class One(_Rows):
                def all(self): return [(Peer(), None)]
            return One()

    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: Db(world))
    body = _ok(await _get("/admin/federation-sync/status"))
    assert body.get("unread") == ["database"], body
    assert body["summary"]["stale_active_peers"] is None and body["summary"]["total_peers"] == 1, body["summary"]
    assert body["per_peer"][0]["freshness"] is None and body["per_peer"][0]["card_count"] is None, body["per_peer"][0]


async def test_the_local_events_keep_what_was_read_and_name_the_rest(world, monkeypatch):
    async def half(transport, request):
        if "/aggregate/" in request.url.path:
            return httpx.Response(500)
        return httpx.Response(200, json=[{"id": "e1", "event_type": "RegistryCardUpdated", "timestamp": "2026-01-01"}])
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", half)
    body = _ok(await _get("/admin/federation/local-events"))
    assert body["unread"] == ["event_store"] and body["count"] == 1, body


# ── the public counter: the last value it knows with its time, never a zero that was not read ──

def _counter_cache() -> dict:
    route = next(r for r in served_routes(app) if getattr(r, "path", "") == f"{PREFIX}/public/eventstore-stats")
    return next(cell.cell_contents for cell in route.endpoint.__closure__
                if isinstance(cell.cell_contents, dict) and "a_ts" in cell.cell_contents)


@pytest.fixture
def counter(world, monkeypatch):
    cache = _counter_cache()
    for key, value in (("a", None), ("a_ts", 0.0)):
        monkeypatch.setitem(cache, key, value)
    return cache


NOTHING_READ = {"total_events": None, "unique_agents": None, "event_counts": None, "unread": ["event_store"]}


async def test_the_public_counter_that_never_read_has_no_number(world, counter):
    world.http_down = True
    assert _ok(await _get("/public/eventstore-stats")) == NOTHING_READ


async def test_the_public_counter_of_an_empty_ledger_is_zero(world, counter):
    assert _ok(await _get("/public/eventstore-stats")) == {"total_events": 0, "unique_agents": 0, "event_counts": {}}


async def test_the_public_counter_says_from_when_its_last_value_is(world, counter, monkeypatch):
    good = {"total_events": 7, "unique_agents": 2, "event_counts": {"A": 7}}

    async def answers(transport, request):
        return httpx.Response(200, json=good)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", answers)
    assert _ok(await _get("/public/eventstore-stats")) == good

    async def fails(transport, request):
        raise httpx.ConnectError("down at http://an-internal-host:8200", request=request)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", fails)
    counter["a_ts"] = 0.0   # the 30 s are over
    body = _ok(await _get("/public/eventstore-stats"))
    assert sorted(body) == ["as_of", "event_counts", "total_events", "unique_agents", "unread"], body
    assert {k: body[k] for k in good} == good and body["unread"] == ["event_store"]
    assert re.match(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d", body["as_of"]), body["as_of"]


async def test_the_public_counter_of_a_peer_that_does_not_answer_has_no_number(world, counter, monkeypatch):
    from agentvault_registry.core import federation_view

    async def manifest():
        return {"self": {"key": "here"}, "peers": [{"key": "there", "public_url": "http://there.test"}]}
    monkeypatch.setattr(federation_view, "manifest_now", manifest)
    world.http_down = True
    body = _ok(await _get("/public/eventstore-stats/there"))
    assert body == {**NOTHING_READ, "unreachable": True}, body


@pytest.mark.parametrize("says", [
    NOTHING_READ,
    {"total_events": 3, "unique_agents": 1, "event_counts": {"X": 3}, "unread": ["event_store"],
     "as_of": "2001-01-01T00:00:00+00:00"},
], ids=["no-number", "its-own-older-value"])
async def test_a_peer_that_says_it_could_not_read_does_not_replace_the_value_held_for_it(world, counter, monkeypatch,
                                                                                         says):
    from agentvault_registry.core import federation_view, peer_reader

    async def manifest():
        return {"self": {"key": "here"}, "peers": [{"key": "there", "public_url": "http://there.test"}]}
    monkeypatch.setattr(federation_view, "manifest_now", manifest)
    answer = {"total_events": 5, "unique_agents": 2, "event_counts": {"X": 5}}
    monkeypatch.setattr(peer_reader, "client", lambda site, **kwargs: httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=answer))))
    route = next(r for r in served_routes(app) if getattr(r, "path", "") == f"{PREFIX}/public/eventstore-stats/{{key}}")
    cache = next(cell.cell_contents for cell in route.endpoint.__closure__ if isinstance(cell.cell_contents, dict))
    monkeypatch.setitem(cache, "there", None)

    good = dict(answer)
    assert _ok(await _get("/public/eventstore-stats/there")) == good
    cache["there"]["ts"] = 1_000_000.0      # read long ago: the 30 s are over, and "as_of" is exactly this
    answer = says
    held = {**good, "unread": ["event_store"], "as_of": "1970-01-12T13:46:40+00:00"}
    assert _ok(await _get("/public/eventstore-stats/there")) == held
    assert cache["there"] == {"ts": 1_000_000.0, "data": good}
    assert _ok(await _get("/public/eventstore-stats/there")) == held


# ── the last six (order 89-AN): (route, what is down, the places, what is then null, what nothing there answers) ──

SIX = [
    ("/admin/canary/fleet/status", {"redis_down": True}, ["redis"], ["fleet_paused", "paused_at"],
     {"fleet_paused": False, "local_paths.active": 0, "remote_paths": []}),
    ("/admin/federation/compliance/events", {"http_down": True}, ["event_store"], ["total", "events"],
     {"total": 0, "events": []}),
    ("/admin/federation/licence/status", {"redis_down": True}, ["redis"], ["last_cycle"],
     {"last_cycle.available": False, "peers": []}),
    ("/admin/federation/self-health", {"db_down": True, "http_down": True}, ["database", "teg"],
     ["economic_health.total_staked_avt", "economic_health.active_agents", "economic_health.avg_eigentrust_score",
      "economic_health.avg_daily_reward_obligation", "economic_health.treasury_balance_avt",
      "economic_health.treasury_unfunded_streak_days", "reputation_graph.sybil_incidents"],
     {"economic_health.total_staked_avt": 0.0, "economic_health.active_agents": 0,
      "economic_health.treasury_balance_avt": 0.0, "reputation_graph.sybil_incidents": 0}),
    ("/admin/opa/status", {"redis_down": True}, ["redis"],
     ["divergence.retained", "divergence.mismatches", "divergence.opa_errors"],
     {"divergence.retained": 0, "divergence.mismatches": 0, "divergence.scope": "fleet"}),
    ("/admin/workers/status", {"redis_down": True}, ["redis"],
     ["workers", "roster_size", "summary.total", "summary.with_leader", "summary.no_leader", "summary.not_in_roster"],
     {"workers": [], "roster_size": 0, "summary.total": 0, "summary.with_leader": 0}),
]


@pytest.fixture
def nothing_kept(world, monkeypatch):
    """No summary or decision this process kept from an earlier test stands in for a read."""
    from agentvault_registry import opa_shadow
    from agentvault_registry.services import federation_licence

    monkeypatch.setattr(federation_licence, "_LAST_SUMMARY", {})
    monkeypatch.setattr(opa_shadow, "_RING", type(opa_shadow._RING)(maxlen=opa_shadow._RING.maxlen))
    monkeypatch.setattr(opa_shadow, "_REDIS_ENABLED", True)


@pytest.mark.parametrize("path,down,places,nulls,empty", SIX, ids=[r[0] for r in SIX])
async def test_each_of_the_six_names_what_it_could_not_read(world, nothing_kept, path, down, places, nulls, empty):
    for name, value in down.items():
        setattr(world, name, value)
    body = _ok(await _get(path))
    assert body.get("unread") == places, body
    for field in nulls:
        assert _at(body, field) is None, (field, _at(body, field))


@pytest.mark.parametrize("path,down,places,nulls,empty", SIX, ids=[r[0] for r in SIX])
async def test_each_of_the_six_reads_nothing_there_as_nothing(world, nothing_kept, path, down, places, nulls, empty):
    body = _ok(await _get(path))
    assert "unread" not in body, body
    for field, value in empty.items():
        assert _at(body, field) == value, (field, _at(body, field))


@pytest.mark.parametrize("path", [r[0] for r in SIX if "redis" in r[2]])
async def test_a_redis_that_is_not_there_is_not_an_empty_one(world, nothing_kept, monkeypatch, path):
    async def none():
        return None
    monkeypatch.setattr(leader, "get_redis", none)
    for module in [m for n, m in list(sys.modules.items()) if n.startswith("agentvault_registry.routers")]:
        if hasattr(module, "get_redis"):
            monkeypatch.setattr(module, "get_redis", none)
    assert _ok(await _get(path)).get("unread") == ["redis"], path


async def test_one_compliance_type_that_cannot_be_read_keeps_the_others(world, monkeypatch):
    async def half(transport, request):
        if request.url.params.get("event_type") == "RegistryBlacklisted":
            return httpx.Response(500)
        if request.url.params.get("event_type") == "RegistryQuarantined":
            return httpx.Response(200, json=[{"event_type": "RegistryQuarantined", "data": {}, "timestamp": "2026-01-01"}])
        return httpx.Response(200, json=[])
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", half)
    body = _ok(await _get("/admin/federation/compliance/events"))
    assert body["unread"] == ["event_store"] and body["total"] == 1 and len(body["events"]) == 1, body
    assert [u["event_type"] for u in body["unreadable"]] == ["RegistryBlacklisted"], body


async def test_the_licence_summary_this_worker_kept_is_shown_and_redis_still_named(world, nothing_kept, monkeypatch):
    from agentvault_registry.services import federation_licence

    monkeypatch.setattr(federation_licence, "_LAST_SUMMARY", {"checked_at": "2026-01-01T00:00:00Z", "judged": 2})
    world.redis_down = True
    body = _ok(await _get("/admin/federation/licence/status"))
    assert body["unread"] == ["redis"] and body["last_cycle"] == {"checked_at": "2026-01-01T00:00:00Z", "judged": 2}


async def test_the_decisions_this_worker_holds_are_counted_and_redis_still_named(world, nothing_kept):
    from agentvault_registry import opa_shadow

    opa_shadow._RING.append({"match": False, "opa": True, "latency_ms": 2.0})
    world.redis_down = True
    body = _ok(await _get("/admin/opa/status"))
    assert body["unread"] == ["redis"], body
    assert (body["divergence"]["scope"], body["divergence"]["retained"], body["divergence"]["mismatches"]) == (
        "worker-local", 1, 1), body


async def test_decisions_that_are_not_mirrored_are_no_failed_read(world, nothing_kept, monkeypatch):
    from agentvault_registry import opa_shadow

    monkeypatch.setattr(opa_shadow, "_REDIS_ENABLED", False)
    body = _ok(await _get("/admin/opa/status"))
    assert "unread" not in body and body["divergence"]["retained"] == 0, body


async def test_a_worker_whose_lease_cannot_be_read_has_no_leader_word_and_no_count(world, nothing_kept, monkeypatch):
    async def roster():
        return {"workers": [{"worker_id": "supply_auditor", "interval_sec": 60}], "roster_size": 1}
    from agentvault_registry.background_tasks import vitals

    class Lease(_Redis):
        def __getattr__(self, name):
            async def call(*args, **kwargs):
                raise ConnectionError("redis is down")
            return call

    async def redis():
        return Lease(world)
    monkeypatch.setattr(vitals, "snapshot", roster)
    monkeypatch.setattr(leader, "get_redis", redis)
    body = _ok(await _get("/admin/workers/status"))
    assert body["unread"] == ["redis"] and body["summary"]["total"] == 1, body
    assert body["summary"]["with_leader"] is None and body["summary"]["no_leader"] is None, body["summary"]
    assert body["workers"][0]["has_leader"] is None, body["workers"][0]


# ── the walk ────────────────────────────────────────────────────────────────

STATUS = re.compile(r"(status|stats|recent|events|activity|summary|health|balances|simple|deliveries)[^/]*$")

# Routes that say in their own words that something could not be read.
SAYS_IT_ITS_OWN_WAY = {
    "/admin/system-activity": "error",
    "/admin/health-check": None,          # a probe of endpoints: a failed probe is the finding it reports
    "/admin/combined-health": None,       # the same
    "/admin/command/fleet-status": None,  # the same, per node
}

# Routes that answered like an empty one before order 89-AM and were not on its list; order 89-AN closed the last six.
# Never add one: a new route uses core/unread.py.
STILL_QUIET: set = set()


def status_routes() -> List[str]:
    found = set()
    for route in served_routes(app):
        path = getattr(route, "path", "")
        dependant = getattr(route, "dependant", None)
        if (dependant is None or "GET" not in (route.methods or ()) or "{" in path
                or not path.startswith(f"{PREFIX}/admin/") or not STATUS.search(path)):
            continue
        if any(p.field_info.is_required() for p in dependant.query_params):
            continue
        found.add(path[len(PREFIX):])
    return sorted(found)


def said_nothing(path: str, response: httpx.Response) -> bool:
    """200, and no word in it that something could not be read."""
    if response.status_code != 200:
        return False
    body = response.json()
    if path in SAYS_IT_ITS_OWN_WAY:
        key = SAYS_IT_ITS_OWN_WAY[path]
        return bool(key) and not (isinstance(body, dict) and body.get(key))
    return not (isinstance(body, dict) and body.get("unread"))


async def walk(world, paths: List[str], **down) -> List[str]:
    """The routes of `paths` that asked a place, were not answered, and said nothing."""
    quiet = []
    for name, value in down.items():
        setattr(world, name, value)
    for path in paths:
        world.asked.clear()
        response = await _get(path)
        if world.asked and said_nothing(path, response):
            quiet.append(f"{path}  asked {sorted(set(world.asked))}  answered {json.dumps(response.json())[:160]}")
    return quiet


@pytest.mark.parametrize("down", [{"http_down": True, "redis_down": True}, {"db_down": True}],
                         ids=["sources down", "database down"])
async def test_no_new_status_route_answers_a_failed_read_as_if_nothing_were_there(world, down):
    paths = status_routes()
    assert len(paths) >= 40, paths   # the walk itself: an empty list of routes would pass everything
    new = [line for line in await walk(world, paths, **down) if line.split()[0] not in STILL_QUIET]
    assert not new, "\n".join(new)


async def test_the_walk_still_finds_every_route_named_as_quiet(world):
    """A name left in STILL_QUIET after its route was fixed would let that route turn quiet again."""
    paths = status_routes()
    found = set()
    for down in ({"http_down": True, "redis_down": True}, {"http_down": False, "redis_down": False, "db_down": True}):
        found |= {line.split()[0] for line in await walk(world, paths, **down)}
    assert STILL_QUIET - found == set(), STILL_QUIET - found


async def test_the_walk_turns_red_for_a_new_quiet_route(world):
    """The walk can fail: a route that swallows a failed read is found."""
    from fastapi import APIRouter

    router = APIRouter()
    # the walk finds who asked by the module of the frame, so the made-up route has to look like a router's
    namespace = {"__name__": "agentvault_registry.routers.made_up", "httpx": httpx}
    exec("async def status():\n"
         "    try:\n"
         "        async with httpx.AsyncClient() as client:\n"
         "            await client.get('http://somewhere.test/x')\n"
         "    except Exception:\n"
         "        pass\n"
         "    return {'total': 0}\n", namespace)
    router.add_api_route(f"{PREFIX}/admin/made-up/status", namespace["status"])
    before = list(app.router.routes)
    app.include_router(router)
    try:
        assert "/admin/made-up/status" in status_routes()
        found = await walk(world, ["/admin/made-up/status"], http_down=True)
    finally:
        app.router.routes[:] = before
    assert len(found) == 1 and "somewhere.test<status" in found[0], found


# ── a field a route does not know, and a developer that does not exist ────────

class _QuotaDb(_Session):
    """Developer 1 exists. `written` holds every statement that would change a row."""
    def __init__(self, world):
        super().__init__(world)
        self.written: List[str] = []

    async def get(self, model, key, *args, **kwargs):
        return object() if key == 1 else None

    async def execute(self, statement, *args, **kwargs):
        sql = str(statement).strip()
        if sql.split()[0].upper() in ("INSERT", "UPDATE"):
            self.written.append(sql)

        class NoRow(_Rows):
            def first(self): return None
        return NoRow()


async def _patch_quota(world, developer_id: int, body: dict):
    db = _QuotaDb(world)
    app.dependency_overrides[get_db] = lambda: db   # `world` puts the old value back
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://registry.test") as client:
        return await client.patch(f"{PREFIX}/admin/developers/{developer_id}/quota", json=body), db


@pytest.mark.parametrize("body", [{"max_bundles": 5}, {"max_bundle_count": 5, "max_bundles": 5}],
                         ids=["unknown only", "unknown beside a known one"])
async def test_an_unknown_quota_field_is_refused_and_nothing_is_written(world, body):
    response, db = await _patch_quota(world, 1, body)
    assert response.status_code == 422, (response.status_code, response.text)
    assert "max_bundles" in response.text and db.written == []


@pytest.mark.parametrize("body", [{}, {"max_bundle_count": 5}], ids=["empty", "a field"])
async def test_the_quota_of_an_unknown_developer_is_a_404(world, body):
    response, db = await _patch_quota(world, 999, body)
    assert response.status_code == 404, (response.status_code, response.text)
    assert db.written == []


async def test_the_quota_of_a_known_developer_still_changes(world):
    response, db = await _patch_quota(world, 1, {"max_bundle_count": 5})
    assert _ok(response) == {"updated": True, "fields": ["max_bundle_count"]} and len(db.written) == 1
    response, db = await _patch_quota(world, 1, {})
    assert _ok(response) == {"updated": False, "reason": "no fields provided"} and db.written == []


def test_an_attestation_with_nothing_in_it_is_refused():
    from pydantic import ValidationError

    from agentvault_registry.routers.teg_integration import TEGAttestationRequest

    given = {"target_agent_did": "did:x:1", "attestation_type": "identity"}
    with pytest.raises(ValidationError, match="nothing to attest"):
        TEGAttestationRequest(**given, attestation_data={})
    assert TEGAttestationRequest(**given, attestation_data={"level": "basic"}).attestation_data == {"level": "basic"}
