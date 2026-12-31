"""The federation, worker, event and support reads of order 89-MT2; earned_ad_reads.py holds the frame and the rules.

Several status routes add up Prometheus series. Where Prometheus holds none for this registry they answer zeros, which
reads like "no work"; such a row is NOT MEASURED with those words, never passed.
"""
from __future__ import annotations

import time
from urllib.parse import quote
from typing import Any, Dict, List, Optional, Tuple

from agentvault_registry.api_tests.contracts.earned_ad_reads import (
    NUM, REMOVE_MARK, Ctx, Idle, NoSource, Read, count_problem, lifecycle, num,
)
from agentvault_registry.api_tests.contracts.earned_agent_public import _d, sandbox_stated


def _one_of(value: Any, before: Any, after: Any) -> bool:
    return value in (before, after)


def _rows(x: Any) -> List[dict]:
    return [r for r in x or [] if isinstance(r, dict)]


def _event_list(response: Any) -> List[dict]:
    return _rows(response if isinstance(response, list) else _d(response).get("events") or _d(response).get("items"))


def _event_id(e: dict) -> Any:
    return e.get("id") or e.get("event_id")


async def _event_status(ctx: Ctx, row: dict) -> Tuple[int, Any]:
    """Whether the event store holds a listed event: (200, event) or (404, None). The store has no read by id (it reads
    by aggregate), so the row's aggregate is read, newest first, and the row's id is looked for in it."""
    aggregate = row.get("aggregate_id")
    if not aggregate:
        raise NoSource("a listed event names no aggregate, so the event store cannot be asked for it")
    got = await ctx.event_store(f"/api/v1/events/aggregate/{quote(str(aggregate), safe=':@._-')}",
                                {"limit": 1000, "sort_order": "desc"})
    for event in _event_list(got):
        if _event_id(event) == _event_id(row):
            return 200, event
    return 404, None


# ── federation ──────────────────────────────────────────────────────────────────────────────────────────────────────


async def _peer_counts(ctx: Ctx) -> Dict[str, int]:
    return await ctx.db_json("SELECT json_build_object('total', (SELECT count(*) FROM peer_registries), "
                             "'active', (SELECT count(*) FROM peer_registries WHERE status = 'ACTIVE'))::text")


def c_sync_status(a: dict, before: dict, after: dict) -> Optional[str]:
    s = a["summary"]
    return (count_problem("summary.total_peers", s["total_peers"], before["total"], after["total"])
            or count_problem("summary.active_peers", s["active_peers"], before["active"], after["active"]))


def c_sync_peers(a: dict, before: dict, after: dict) -> Optional[str]:
    if a["total_returned"] != len(a["peers"]):
        return f"total_returned reads {a['total_returned']} and {len(a['peers'])} peers are listed"
    fault = count_problem("the peers listed", len(a["peers"]), before["total"], after["total"])
    if fault is None and not a["peers"]:
        return Idle("this registry has no peer")
    return fault


def c_topology(a: dict, before: dict, after: dict) -> Optional[str]:
    fault = count_problem("summary.total_peers", a["summary"]["total_peers"], before["active"], after["active"])
    drawn = sum(len(a[k]) for k in ("frames", "direct_peers", "discovered", "cloud_operators"))
    if fault is None and drawn != a["summary"]["total_peers"]:
        fault = f"{a['summary']['total_peers']} active peers and {drawn} drawn"
    if fault is None and not drawn:
        return Idle("this registry has no peer")
    return fault


async def _own_events(ctx: Ctx, answer: dict) -> int:
    seen = set()
    for aggregate in answer["aggregate_ids"][:6]:
        got = await ctx.event_store(f"/api/v1/events/aggregate/{aggregate}")
        seen.update(_event_id(e) for e in _event_list(got))
    return len(seen)


def c_local_events(a: dict, before: Any, stored: int) -> Optional[str]:
    if a["count"] != len(a["events"]):
        return f"count reads {a['count']} and {len(a['events'])} events are listed"
    if stored and not a["events"]:
        return f"the event store holds {stored} event(s) for these aggregates and none is listed"
    if len(a["events"]) > stored:
        return f"{len(a['events'])} events are listed and the event store holds {stored} for these aggregates"
    if not stored:
        return Idle("the event store holds no event of this registry's own, and the run cannot make one")
    return None


async def _enforcement_mode(ctx: Ctx) -> dict:
    return _d(await ctx.route("/api/v1/admin/federation/compliance/enforcement-mode"))


def c_overview(a: dict, before: dict, after: dict) -> Optional[str]:
    for key in ("mode", "effective_enforcement", "enforcement_env_flag"):
        if not _one_of(a[key], before.get(key), after.get(key)):
            return f"{key} reads {a[key]!r}, the mode route {after.get(key)!r}"
    return None


async def _stored_mode(ctx: Ctx) -> str:
    return await ctx.db("SELECT compliance_enforcement_mode FROM registry_operating_state LIMIT 1") or "off"


def c_mode(a: dict, before: str, after: str) -> Optional[str]:
    return None if _one_of(a["mode"], before, after) else f"mode reads {a['mode']!r}, the database {after!r}"


def _listed_events(key: str, fixed_type: Optional[str], nothing: str):
    """A list of the registry's compliance events: its first entry is in the event store, under its type; an empty list
    only where the store holds none."""

    async def lookup(ctx: Ctx, answer: dict) -> dict:
        rows = _rows(answer.get(key))
        if rows:
            status, event = await _event_status(ctx, rows[0])
            return {"status": status, "type": _d(event).get("event_type")}
        types = [fixed_type] if fixed_type else ["CompliancePollCycleCompleted", "ComplianceEnforcementModeChanged",
                                                 "ComplianceBaselineRecorded", "RegistryQuarantined"]
        held = 0
        for event_type in types:
            held += len(_event_list(await ctx.event_store("/api/v1/events/", {"event_type": event_type, "limit": 1})))
        return {"held": held}

    def compare(a: dict, before: Any, after: dict) -> Optional[str]:
        if a.get("error") or a.get("unreadable"):
            return f"the answer says it could not read the event store: {str(a.get('error') or a['unreadable'])[:160]}"
        if a["total"] < len(a[key]):
            return f"total reads {a['total']} and {len(a[key])} {key} are listed"
        if not a[key]:
            return f"the event store holds such events and no {key} is listed" if after["held"] else Idle(nothing)
        first = a[key][0]
        if after["status"] != 200:
            return f"the first listed entry is not in the event store (HTTP {after['status']})"
        want = fixed_type or first.get("event_type")
        if after["type"] != want:
            return f"the first listed entry is a {after['type']!r} in the event store, not a {want!r}"
        return None

    return lookup, compare


_drift_lookup, c_drifts = _listed_events("drifts", "FederationStateDriftDetected",
                                         "no drift was ever detected here, and making one means misconfiguring a peer")
_event_lookup, c_events = _listed_events("events", None, "no compliance event was ever written here")


async def _card_policy_hash(ctx: Ctx) -> str:
    got = _d(_d(await ctx.route("/.well-known/registry-card.json")).get("federation")).get("policy_hash")
    if not got:
        raise NoSource("the registry's own card carries no policy hash")
    return got


def c_policy_compliance(a: dict, before: str, after: str) -> Optional[str]:
    # the card writes the digest with its algorithm in front, the route without it
    bare = lambda h: str(h).removeprefix("sha256:")
    if not _one_of(bare(a["policy_hash"]), bare(before), bare(after)):
        return "policy_hash is not the one the registry publishes on its card"
    return None


async def _active_agents(ctx: Ctx) -> int:
    return await ctx.count("SELECT count(*) FROM agents WHERE status = 'active'")


def c_self_health(a: dict, before: int, after: int) -> Optional[str]:
    if a["federation_status"] != "self":
        return f"federation_status reads {a['federation_status']!r} for the registry itself"
    return count_problem("economic_health.active_agents", a["economic_health"]["active_agents"], before, after)


async def _pending_peers(ctx: Ctx) -> int:
    return await ctx.count("SELECT count(*) FROM peer_registries WHERE status = 'PENDING_APPROVAL'")


def c_pending_peers(a: dict, before: int, after: int) -> Optional[str]:
    total = a["pagination"]["total_items"]
    fault = count_problem("pagination.total_items", total, before, after)
    if fault is None and len(a["items"]) != min(total, a["pagination"]["limit"]):
        fault = f"total_items reads {total} and {len(a['items'])} registries are listed"
    if fault is None and total == 0:
        return Idle("no registry waits for approval; a waiting one is made only on a pair torn down after its run")
    return fault


async def _quarantined(ctx: Ctx) -> int:
    return await ctx.count("SELECT count(*) FROM federated_registry_compliance c JOIN peer_registries p "
                           "ON c.peer_registry_id = p.id WHERE c.federation_status = 'quarantined'")


def c_quarantined(a: dict, before: int, after: int) -> Optional[str]:
    if a["quarantined_count"] != len(a["registries"]):
        return f"quarantined_count reads {a['quarantined_count']} and {len(a['registries'])} are listed"
    fault = count_problem("quarantined_count", a["quarantined_count"], before, after)
    if fault is None and not a["registries"]:
        return Idle("no registry is in quarantine; one is put there only on a pair torn down after its run")
    return fault


FEDERATION: Tuple[Read, ...] = (
    Read("getFederationSyncStatus", {"summary.total_peers": int, "summary.active_peers": int, "per_peer": list},
         "the peer rows in the database", c_sync_status, second=_peer_counts),
    Read("getFederationSyncPeers", {"peers": list, "total_returned": int},
         "the peer rows in the database", c_sync_peers, second=_peer_counts),
    Read("getFederationTopologyOverview", {"frames": list, "direct_peers": list, "discovered": list,
                                          "cloud_operators": list, "summary.total_peers": int},
         "the active peer rows in the database", c_topology, second=_peer_counts),
    Read("getFederationLocalEvents", {"registry": str, "aggregate_ids": list, "events": list, "count": int},
         "the event store's events of those aggregates", c_local_events, lookup=_own_events),
    Read("getFederationComplianceOverview",
         {"mode": str, "effective_enforcement": bool, "enforcement_env_flag": bool},
         "the enforcement mode route", c_overview, second=_enforcement_mode),
    Read("getFederationComplianceEnforcementMode", {"mode": str, "effective_enforcement": bool},
         "the stored mode in the database", c_mode, second=_stored_mode),
    Read("getFederationComplianceDrifts", {"total": int, "drifts": list, "by_type": dict},
         "the event store", c_drifts, lookup=_drift_lookup),
    Read("getFederationComplianceEvents", {"total": int, "events": list},
         "the event store", c_events, lookup=_event_lookup),
    Read("getAdminFederationPolicyCompliance", {"policy_hash": str, "policy_version": int, "policy_source": str},
         "the policy hash on the registry's own card", c_policy_compliance, second=_card_policy_hash),
    Read("getAdminFederationSelfHealth", {"federation_status": str, "economic_health.active_agents": int},
         "the active agents in the database", c_self_health, second=_active_agents),
    Read("getPendingPeerRegistries", {"items": list, "pagination.total_items": int},
         "the waiting peer rows in the database", c_pending_peers, second=_pending_peers),
    Read("listQuarantinedRegistries", {"quarantined_count": int, "registries": list},
         "the quarantine rows in the database", c_quarantined, second=_quarantined),
)


# ── workers ─────────────────────────────────────────────────────────────────────────────────────────────────────────

NO_SERIES = ("the status adds up Prometheus series and finds none for this registry's {}: its zeros mean no data, "
             "not no work")


async def _scheduler(ctx: Ctx) -> dict:
    return _d(await ctx.route("/api/v1/admin/broadcast-scheduler/status"))


def c_workers(a: dict, before: dict, after: dict) -> Optional[str]:
    workers = _rows(a["workers"])
    if a["summary"]["total"] != len(workers):
        return f"summary.total reads {a['summary']['total']} and {len(workers)} workers are listed"
    led = sum(1 for w in workers if w.get("has_leader"))
    if a["summary"]["with_leader"] != led:
        return f"summary.with_leader reads {a['summary']['with_leader']} and {led} listed workers have a leader"
    if not (before.get("is_leader_now") and after.get("is_leader_now")):
        return Idle("the process that answered does not lead the broadcast scheduler, so nothing outside the list "
                    "says which worker must have a leader")
    mine = [w for w in workers if w.get("name") == after.get("worker_id")]
    if not mine or mine[0].get("has_leader") is not True:
        return f"the scheduler {after.get('worker_id')!r} says it leads, and the list shows it with no leader"
    return None


async def _host_memory(ctx: Ctx) -> float:
    got = _rows((await ctx.tool("adminPromQuery", {"query": "node_memory_MemTotal_bytes"})).get("result"))
    value = num((got[0].get("value") or [None, None])[1]) if got else None
    if not value:
        raise NoSource("Prometheus holds no memory figure for this host")
    return value


def c_resources(a: dict, before: float, after: float) -> Optional[str]:
    total = num(a["memory"]["total"])
    if abs(total - after) > after * 0.01:
        return f"memory.total reads {total:.0f}, Prometheus {after:.0f}"
    if not 0 < num(a["memory"]["used"]) <= total:
        return "memory.used is not within memory.total"
    return None


async def _saga_worker(ctx: Ctx) -> dict:
    got = _d(await ctx.route("/api/v1/admin/workers/status"))
    mine = [w for w in _rows(got.get("workers")) if w.get("name") == "saga_timeout_checker"]
    if not mine:
        raise NoSource("the workers list names no saga timeout checker")
    return mine[0]


def c_saga(a: dict, before: dict, after: dict) -> Optional[str]:
    if not a["per_registry"]:
        return Idle(NO_SERIES.format("saga timeout checker"))
    cycles = a["summary"]["settlement_cycles_24h"] + a["summary"]["cross_frame_cycles_24h"]
    if before.get("has_leader") and after.get("has_leader") and not cycles:
        return "the workers list shows the checker led and the status counts no cycle in 24 hours"
    return None


async def _operator_names(ctx: Ctx) -> List[str]:
    got = _d(await ctx.route("/api/v1/admin/operators/lifecycle-overview", {"limit": 200}))
    return [r.get("name") for r in _rows(got.get("operators"))]


def c_sweeper(a: dict, before: List[str], after: List[str]) -> Optional[str]:
    if a["summary"]["teg_count"] != len(a["per_op"]):
        return f"teg_count reads {a['summary']['teg_count']} and {len(a['per_op'])} are listed"
    if not a["per_op"]:
        return Idle(NO_SERIES.format("cross-network sweepers"))
    strangers = [p.get("op_slug") for p in _rows(a["per_op"]) if p.get("op_slug") not in set(before) | set(after)]
    if strangers:
        return f"sweepers are listed for operators this registry does not have: {strangers}"
    return None


RING_COUNT = "SELECT count(*) FROM auditor_flag_logs WHERE flag_type = 'CollusionRingDetected'"
RING_KEY = REMOVE_MARK + "ring"
RING_DROP = ("DELETE FROM auditor_flag_logs WHERE flag_type = 'CollusionRingDetected' "
             "AND details->>'nodes_key' = :m")


async def _ring_count(ctx: Ctx) -> int:
    return await ctx.count(RING_COUNT)


def c_collusion_status(a: dict, before: int, after: int) -> Optional[str]:
    got = a["summary"]["lifetime_rings"]
    fault = count_problem("summary.lifetime_rings", got, before, after)
    if fault is None and got == 0:
        return Idle("no collusion ring was ever recorded here; the ring list's row makes one and reads it back")
    return fault


async def _drop_ring(ctx: Ctx) -> None:
    ok, body, code = await ctx.rpc("theprotocol_getPublicRegistryConfig", {}, jwt=ctx.bag.developer_jwt, timeout=30)
    if sandbox_stated(bool(ok), code, _d(ctx.parse(body)) if ok else None)[0]:
        await ctx.write(RING_DROP, m=RING_KEY)


async def _a_ring(ctx: Ctx) -> None:
    try:
        await _drop_ring(ctx)              # what an interrupted run left
    except NoSource:
        pass
    if await ctx.count(RING_COUNT):
        return
    await ctx.sandbox()
    did = await ctx.agent_of_our_own()
    await ctx.write("INSERT INTO auditor_flag_logs (flagged_agent_did, flag_type, severity, details, created_at) "
                    "VALUES (:d, 'CollusionRingDetected', 'LOW', json_build_object('nodes_key', CAST(:m AS text), "
                    "'written_at', CAST(:t AS bigint)), now())", d=did, m=RING_KEY, t=int(time.time()))
    ctx.made["ring"] = did
    ctx.undo.append(lambda: _drop_ring(ctx))


async def _rings(ctx: Ctx) -> Dict[str, Any]:
    return {"n": await ctx.count(RING_COUNT), "mine": ctx.made.get("ring")}


def c_rings(a: dict, before: dict, after: dict) -> Optional[str]:
    if a["total_returned"] != len(a["rings"]):
        return f"total_returned reads {a['total_returned']} and {len(a['rings'])} rings are listed"
    fault = count_problem("total_returned", a["total_returned"], before["n"], after["n"],
                          cap=a["filters_applied"]["limit"])
    if fault is None and after["mine"] and after["mine"] not in [r.get("flagged_agent_did") for r in a["rings"]]:
        return "the ring the run recorded for its own agent is not listed"
    if fault is None and not a["rings"]:
        return Idle("no collusion ring was ever recorded here")
    return fault


async def _pullsync_registry(ctx: Ctx) -> str:
    got = _d(_d(await ctx.route("/api/v1/admin/agent-card-pullsync/status")).get("worker_snapshot")).get("registry_id")
    if not got:
        raise NoSource("the pull worker's status names no registry")
    return got


async def _scheduler_registry(ctx: Ctx) -> str:
    got = (await _scheduler(ctx)).get("registry_id")
    if not got:
        raise NoSource("the broadcast scheduler's status names no registry")
    return got


def c_pullsync(a: dict, before: str, after: str) -> Optional[str]:
    got = a["worker_snapshot"]["registry_id"]
    return None if _one_of(got, before, after) else f"the pull worker reads registry {got!r}, the scheduler {after!r}"


def c_scheduler(a: dict, before: str, after: str) -> Optional[str]:
    got = a["registry_id"]
    if a["worker_id"] != "broadcast_scheduler":
        return f"worker_id reads {a['worker_id']!r}"
    return None if _one_of(got, before, after) else f"registry_id reads {got!r}, the pull worker's status {after!r}"


async def _drifted_agent(ctx: Ctx, answer: dict) -> Optional[int]:
    rows = _rows(answer.get("items"))
    if not rows:
        return None
    return await ctx.count("SELECT count(*) FROM agents WHERE did = :d", d=rows[0].get("agent_did"))


def c_drift_list(a: dict, before: Any, held: Optional[int]) -> Optional[str]:
    if a["count"] != len(a["items"]):
        return f"count reads {a['count']} and {len(a['items'])} agents are listed"
    if not a["items"]:
        return Idle("no agent of this registry has a card the pull worker watches")
    return None if held == 1 else "the first listed agent is not in the database"


WORKERS: Tuple[Read, ...] = (
    Read("getAdminWorkersStatus", {"workers": list, "summary.total": int, "summary.with_leader": int},
         "the broadcast scheduler's own status", c_workers, second=_scheduler),
    Read("getSystemResources", {"cpu.count": int, "memory.total": NUM, "memory.used": NUM},
         "Prometheus' memory figure of the host", c_resources, second=_host_memory),
    Read("getSagaTimeoutStatus",
         {"summary.settlement_cycles_24h": int, "summary.cross_frame_cycles_24h": int, "per_registry": list},
         "the workers list", c_saga, second=_saga_worker),
    Read("getCrossTegSweeperStatus", {"summary.teg_count": int, "per_op": list},
         "the operators this registry has", c_sweeper, second=_operator_names),
    Read("getCollusionStatus", {"summary.lifetime_rings": int, "per_registry": list},
         "the ring entries in the database", c_collusion_status, second=_ring_count),
    Read("getCollusionRings", {"rings": list, "total_returned": int, "filters_applied.limit": int},
         "the ring entries in the database", c_rings, second=_rings, subject=_a_ring, own_filter=True),
    Read("getAgentCardPullsyncStatus", {"worker_snapshot.registry_id": str, "summary": dict},
         "the broadcast scheduler's status", c_pullsync, second=_scheduler_registry),
    Read("getBroadcastSchedulerStatus", {"worker_id": str, "registry_id": str, "is_leader_now": bool},
         "the card pull worker's status", c_scheduler, second=_pullsync_registry),
    Read("getAgentCardDriftList", {"items": list, "count": int},
         "the agent row in the database", c_drift_list, lookup=_drifted_agent),
)


# ── events and support ──────────────────────────────────────────────────────────────────────────────────────────────


async def _stored_events(ctx: Ctx) -> int:
    got = _d(await ctx.event_store("/api/v1/projections/stats")).get("total_events")
    if not isinstance(got, int):
        raise NoSource("the event store's statistics name no total")
    return got


def c_es_stats(a: dict, before: int, after: int) -> Optional[str]:
    fault = count_problem("total_events", a["total_events"], before, after)
    # total_events is the database's estimate and the counts per type are read by another statement, both cached
    if fault is None and abs(sum(a["event_counts"].values()) - a["total_events"]) > a["total_events"] * 0.05:
        fault = f"the counts per type add up to {sum(a['event_counts'].values())}, total_events reads {a['total_events']}"
    if fault is None and not a["total_events"]:
        return Idle("the event store holds no event")
    return fault


async def _recent_event(ctx: Ctx, answer: dict) -> Optional[int]:
    for row in _rows(answer.get("events")):
        event = _d(row.get("event")) or row
        if _event_id(event):
            status, _event = await _event_status(ctx, event)
            return status
    return None


def c_es_recent(a: dict, before: Any, status: Optional[int]) -> Optional[str]:
    if a["total"] != len(a["events"]):
        return f"total reads {a['total']} and {len(a['events'])} events are listed"
    if not a["events"]:
        return Idle("the cache of recent events is empty")
    if status is None:
        return "no listed event carries an id"
    return None if status == 200 else f"a listed event is not in the event store (HTTP {status})"


async def _policy_rows(ctx: Ctx) -> int:
    return await ctx.count("SELECT count(*) FROM event_emission_policies")


def c_emission(a: dict, before: int, after: int) -> Optional[str]:
    if a["total"] != len(a["policies"]):
        return f"total reads {a['total']} and {len(a['policies'])} policies are listed"
    fault = count_problem("total", a["total"], before, after)
    if fault is None and not a["policies"]:
        return "no event type has an emission policy, and the supply count needs them"
    return fault


def _capped_list(key: str, cap: int, nothing: str):
    def compare(a: dict, before: int, after: int) -> Optional[str]:
        if a["total"] != len(a[key]):
            return f"total reads {a['total']} and {len(a[key])} {key} are listed"
        fault = count_problem("total", a["total"], before, after, cap=cap)
        if fault is None and not a[key]:
            return Idle(nothing)
        return fault
    return compare


async def _tickets(ctx: Ctx) -> int:
    return await ctx.count("SELECT count(*) FROM support_tickets")


c_tickets = _capped_list("tickets", 50, "no support ticket here")


async def _invites(ctx: Ctx) -> int:
    return await ctx.count("SELECT count(*) FROM invite_codes")


def c_invites(a: dict, before: int, after: int) -> Optional[str]:
    """90-SM C4: the tool answers one page, its size as `count`, where it starts as `offset` and `more` when another page
    may follow (a full page), and no total. Its first page of at most 100 rows against the rows in the database."""
    if a["count"] != len(a["invite_codes"]):
        return f"count reads {a['count']} and {len(a['invite_codes'])} invite_codes are listed"
    if a["offset"] != 0:
        return f"the first page reads offset {a['offset']!r}"
    fault = count_problem("count", a["count"], before, after, cap=100)
    if fault is None and a["more"] is not (a["count"] >= 100):
        return f"more reads {a['more']!r} on a page of {a['count']} rows of at most 100"
    if fault is None and not a["invite_codes"]:
        return Idle("no invite code here")
    return fault


async def _report_rows(ctx: Ctx) -> int:
    return await ctx.count("SELECT count(*) FROM bundle_reports")


async def _a_report(ctx: Ctx) -> None:
    """Where no bundle report exists: a bundle of the run's own, reported by a second account of the run's own."""
    if await ctx.count("SELECT count(*) FROM bundle_reports"):
        return
    t = ctx.throwaways()
    owner = await t.developer("bundle-owner")
    agent = await t.agent(owner, "a")
    reporter = await t.developer("bundle-reporter")
    if agent.get("why") or reporter.get("why"):
        raise NoSource(f"no bundle owner and reporter of the run's own: {agent.get('why') or reporter.get('why')}")
    ok, body, code = await ctx.rpc("theprotocol_createBundle", {"bundle_data": {
        "agent_dids": [agent["did"]], "kind": "snapshot", "name": f"mcp-reads-report-{int(time.time())}",
        "visibility": "public", "sign": True}}, jwt=owner["access_token"], timeout=60)
    made = _d(ctx.parse(body) if isinstance(body, dict) else {})
    bundle_id = made.get("id")
    if not ok or not bundle_id:
        raise NoSource(f"no bundle of the run's own could be made (HTTP {code})")

    async def _delete() -> None:
        await ctx.rpc("theprotocol_deleteBundle", {"bundle_id": str(bundle_id)}, jwt=owner["access_token"], timeout=30)

    ctx.undo.append(_delete)
    ok, body, code = await ctx.rpc("theprotocol_reportBundle", {
        "bundle_id": str(bundle_id), "reason": "other", "details": "MCP tester: its own bundle, listed and dismissed"},
        jwt=reporter["access_token"], timeout=30)
    report = _d(ctx.parse(body) if isinstance(body, dict) else {})
    if not ok:
        raise NoSource(f"the run's own bundle could not be reported (HTTP {code})")
    ctx.made["reported"] = str(bundle_id)
    report_id = report.get("report_id") or report.get("id")
    if isinstance(report_id, int):

        async def _dismiss() -> None:          # runs before the bundle's own delete
            await ctx.bag.rpc_admin("theprotocol_dismissBundleReport", {
                "report_id": report_id, "resolution": "dismissed", "note": "MCP tester: its own report"},
                jwt=ctx.bag.developer_jwt, timeout=30)

        ctx.undo.append(_dismiss)


async def _reports(ctx: Ctx) -> Dict[str, Any]:
    return {"n": await ctx.count("SELECT count(*) FROM bundle_reports"), "mine": ctx.made.get("reported")}


def c_reports(a: dict, before: dict, after: dict) -> Optional[str]:
    fault = count_problem("summary.total", a["summary"]["total"], before["n"], after["n"])
    if fault is None and len(a["reports"]) != min(a["summary"]["total"], a["limit"]):
        fault = f"summary.total reads {a['summary']['total']} and {len(a['reports'])} reports are listed"
    if fault is None and after["mine"] and after["mine"] not in [str(r.get("bundle_id")) for r in _rows(a["reports"])]:
        return "the report on the run's own bundle is not listed"
    if fault is None and not a["reports"]:
        return Idle("no bundle was ever reported here")
    return fault


async def _broadcasts(ctx: Ctx) -> Dict[str, int]:
    return await ctx.db_json("SELECT json_build_object('total', (SELECT count(*) FROM admin_broadcasts), "
                             "'active', (SELECT count(*) FROM admin_broadcasts WHERE is_active))::text")


def c_broadcasts(a: dict, before: dict, after: dict) -> Optional[str]:
    fault = (count_problem("total", a["total"], before["total"], after["total"])
             or count_problem("active", a["active"], before["active"], after["active"]))
    if fault is None and a["retracted"] != a["total"] - a["active"]:
        fault = f"retracted reads {a['retracted']}, total {a['total']} and active {a['active']}"
    if fault is None and not a["total"]:
        return Idle("no broadcast was ever sent here")
    return fault


async def _first_delivery(ctx: Ctx, answer: dict) -> dict:
    rows = _rows(answer.get("deliveries"))
    if not rows:
        return {"held": await ctx.count("SELECT count(*) FROM webhook_deliveries")}
    return {"type": await ctx.db("SELECT event_type FROM webhook_deliveries WHERE id::text = :i",
                                 i=str(rows[0].get("id")))}


def c_deliveries(a: dict, before: Any, after: dict) -> Optional[str]:
    if a["count"] != len(a["deliveries"]):
        return f"count reads {a['count']} and {len(a['deliveries'])} deliveries are listed"
    if not a["deliveries"]:
        return (f"the database holds {after['held']} deliveries and none is listed" if after["held"]
                else Idle("no webhook was ever delivered here"))
    if after["type"] != a["deliveries"][0].get("event_type"):
        return "the first listed delivery's event type is not the one in the database"
    return None


async def _webhooks(ctx: Ctx) -> Dict[str, int]:
    return await ctx.db_json("SELECT json_build_object('total', (SELECT count(*) FROM developer_webhooks), "
                             "'active', (SELECT count(*) FROM developer_webhooks WHERE is_active))::text")


def c_webhook_totals(a: dict, before: dict, after: dict) -> Optional[str]:
    w = a["webhooks"]
    fault = (count_problem("webhooks.total", w["total"], before["total"], after["total"])
             or count_problem("webhooks.active", w["active"], before["active"], after["active"]))
    if fault is None and not w["total"]:
        return Idle("no webhook is registered here")
    return fault


EVENTS: Tuple[Read, ...] = (
    Read("getEventStoreStats", {"total_events": int, "unique_agents": int, "event_counts": dict},
         "the event store's own statistics", c_es_stats, second=_stored_events),
    Read("getEventStoreRecent", {"events": list, "total": int},
         "the event store, event by id", c_es_recent, lookup=_recent_event, personal=True),
    Read("getEventEmissionPolicies", {"policies": list, "total": int},
         "the policy rows in the database", c_emission, second=_policy_rows),
    Read("supportListTickets", {"tickets": list, "total": int},
         "the ticket rows in the database", c_tickets, second=_tickets,
         args=lambda before: {"status": "all"}, sweep_args={"status": "all"}, personal=True),
    Read("getInviteCodes", {"invite_codes": list, "count": int, "offset": int, "more": bool},
         "the invite rows in the database", c_invites, second=_invites, personal=True),
    Read("listAdminBundlesReports", {"reports": list, "summary.total": int, "limit": int},
         "the report rows in the database", c_reports, second=_reports, subject=_a_report, personal=True),
    Read("getAdminBroadcastsOverview", {"total": int, "active": int, "retracted": int},
         "the broadcast rows in the database", c_broadcasts, second=_broadcasts),
    Read("getRecentWebhookDeliveries", {"count": int, "deliveries": list},
         "the same delivery in the database", c_deliveries, lookup=_first_delivery, personal=True),
    Read("getWebhookAggregate", {"webhooks.total": int, "webhooks.active": int, "deliveries_in_window": dict},
         "the webhook rows in the database", c_webhook_totals, second=_webhooks),
)

LIFECYCLES: List[Dict[str, Any]] = [
    {"name": "earn_reads_federation", "runner": lifecycle(FEDERATION)},
    {"name": "earn_reads_workers", "makes": True, "runner": lifecycle(WORKERS)},
    {"name": "earn_reads_events", "makes": True, "runner": lifecycle(EVENTS)},
]
