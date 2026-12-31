"""Admin reads about the node's own operation, each held to its fields and to a second source (order 89-MT3).

The health checks, the simulator's switchboard, the API tester's own views, the canary fleet, diagnostics, the event
lists of the background workers and the four proxy tools. The frame (Read, Ctx, the runner, the rules of a row) is
earned_ad_reads'. Nothing here moves value. The two subjects a read makes itself (a dead-lettered mail batch, a saved
compose template) are removed again, and the database row only where the target states "sandbox".
"""
from __future__ import annotations

import re
import uuid
from typing import Any, Dict, Optional

from agentvault_registry.api_tests.contracts.earned_ad_reads import (
    NUM, REMOVE_MARK, Ctx, Idle, NoSource, Read, count_problem, lifecycle, num, within,
)
from agentvault_registry.api_tests.contracts.earned_agent_public import _d, _rest

ADMIN = "/api/v1/admin"
ME_ROUTE = "/api/v1/developers/me"


def _rows(v: Any) -> list:
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def _listed(a: dict, key: str, total: str = "count") -> Optional[str]:
    if a[total] != len(a[key]):
        return f"{total} reads {a[total]} and {len(a[key])} entries are listed"
    return None


async def _me(ctx: Ctx) -> dict:
    got = _d(await ctx.route(ME_ROUTE))
    if not got.get("id"):
        raise NoSource(f"GET {ME_ROUTE} named no account")
    return got


# ── health ──────────────────────────────────────────────────────────────────────────────────────────────────────────


async def _health(ctx: Ctx) -> dict:
    return _d(await ctx.route("/health"))


def c_health_simple(a: dict, before: dict, after: dict) -> Optional[str]:
    if a["status"] != "healthy" or a["service"] != "agentvault-registry":
        return f"status reads {a['status']!r} for service {a['service']!r}"
    if after.get("status") != "ok":
        return f"the answer says healthy while GET /health reads {after.get('status')!r}"
    return None


def _checked(a: dict) -> list:
    return [e for group in a["results"].values() for e in _rows(group)]


def _public_get(a: dict) -> Optional[str]:
    """One public GET the check reports healthy, for the run to ask itself (no path parameter)."""
    for e in _checked(a):
        path = str(e.get("path") or "")
        if e.get("healthy") and e.get("authRequired") == "none" and e.get("method") == "GET" and "{" not in path:
            return path if path.startswith("/api/") or path == "/health" else "/api/v1" + path
    return None


async def _ask_public(ctx: Ctx, answer: dict) -> Any:
    path = _public_get(answer)
    if path is None:
        return None
    st, _body = await _rest(ctx.bag, ctx.parse, "GET", path)
    return (path, st)


def c_health_check(public_only: bool):
    def compare(a: dict, before: Any, after: Any) -> Optional[str]:
        overall, entries = a["overallStatus"], _checked(a)
        if overall["total"] != len(entries) or overall["total"] != overall["healthy"] + overall["unhealthy"]:
            return (f"it counts {overall['total']} checks ({overall['healthy']} healthy, {overall['unhealthy']} not) "
                    f"and lists {len(entries)}")
        if overall["healthy"] != sum(1 for e in entries if e.get("healthy")):
            return "the healthy count is not the number of entries marked healthy"
        if public_only and any(e.get("authRequired") != "none" for e in entries):
            return "a check that asks for a login is in the public-only answer"
        if after is None:
            return Idle("no public GET without a parameter is reported healthy, so there is none to ask again")
        path, st = after
        if not (isinstance(st, int) and 200 <= st < 300):
            return f"{path} is reported healthy and answers HTTP {st} when asked"
        return None
    return compare


HEALTH_FIELDS = {"overallStatus.status": str, "overallStatus.healthy": int, "overallStatus.unhealthy": int,
                 "overallStatus.total": int, "results": dict}


# 62 minutes against 58: the route counts the last 60 while the clock runs on between the two readings
_REQUESTS_SQL = "SELECT count(*) FROM agent_requests WHERE created_at >= now() - interval '{} minutes'"


async def _requests_narrow(ctx: Ctx) -> int:
    return await ctx.count(_REQUESTS_SQL.format(58))


async def _requests_wide(ctx: Ctx, answer: dict) -> int:
    return await ctx.count(_REQUESTS_SQL.format(62))


def c_activity(a: dict, before: int, after: int) -> Optional[str]:
    total = a["total_requests_last_hour"]
    if not 0 <= (num(a["error_rate"]) or 0.0) <= 100 or a["active_agents"] > total or a["transactions_per_minute"] > total:
        return (f"the figures contradict each other: {a['active_agents']} agents, {a['transactions_per_minute']} a "
                f"minute, {total} in the hour, error rate {a['error_rate']}")
    if not before <= total <= after:
        return f"total_requests_last_hour reads {total}; the database holds {before} of 58 minutes and {after} of 62"
    if total == 0:
        return Idle("no agent request was logged on this node in the last hour")
    return None


# ── the simulator's switchboard (off on this platform: the routes must agree that it is) ────────────────────────────


async def _sim_status(ctx: Ctx) -> dict:
    return _d(await ctx.route(f"{ADMIN}/simulation/status"))


async def _sim_logs(ctx: Ctx) -> dict:
    return _d(await ctx.route(f"{ADMIN}/simulation/logs"))


def c_sim_status(a: dict, before: dict, after: dict) -> Optional[str]:
    if a["instances"] != len(a["container_ids"]) or a["running"] != (a["instances"] > 0):
        return f"running={a['running']} with {a['instances']} instances and {len(a['container_ids'])} containers"
    if not a["running"] and (a["uptime_seconds"] or after.get("total")):
        return (f"it says the simulator is off, with {a['uptime_seconds']} seconds of uptime and "
                f"{after.get('total')} log lines")
    return None


def c_sim_deadman(a: dict, before: dict, after: dict) -> Optional[str]:
    if a["armed"] and not after.get("running"):
        return "the guard says it is armed while the simulator is not running"
    if not {"load1m_max", "max_runtime_min", "check_interval_sec"} <= set(a["thresholds"]):
        return f"the thresholds lack a limit: {sorted(a['thresholds'])}"
    return None


def c_sim_logs(a: dict, before: dict, after: dict) -> Optional[str]:
    if a["total"] < len(a["lines"]):
        return f"total reads {a['total']} and {len(a['lines'])} lines are listed"
    if not after.get("running") and (a["total"] or a["lines"]):
        return f"the simulator is off and {a['total']} log lines are listed"
    return None


async def _trusted_names(ctx: Ctx) -> set:
    got = await ctx.route("/api/v1/agents/locations/trusted-registries")
    rows = got if isinstance(got, list) else _d(got).get("registries")
    return {str(r.get("name")) for r in _rows(rows)}


def c_sim_topology(a: dict, before: set, after: set) -> Optional[str]:
    names = {str(r.get("name")) for r in _rows(a["registries"])}
    if len(names) == 0:
        return Idle("the topology names no registry")
    if not after:
        return Idle("this registry trusts no other registry, so there is nothing to hold the map against")
    if not names & after:
        return (f"none of the {len(names)} registries on the map is among the {len(after)} this registry trusts: "
                "the map describes another network")
    return None


# ── test tokens and the API tester's own views ──────────────────────────────────────────────────────────────────────


async def _token_holder(ctx: Ctx, answer: dict) -> Any:
    if answer["developer_token"] is None:      # V0691 90-SM: a call that came by a key is given none
        return (None, None)
    st, body = await _rest(ctx.bag, ctx.parse, "GET", ME_ROUTE, as_jwt=answer["developer_token"])
    return (st, _d(body).get("id"))


def c_test_tokens(a: dict, before: dict, after: Any) -> Optional[str]:
    # never a value in these sentences: the answer carries a session token and an address
    if a["developer_id"] != before.get("id"):
        return "developer_id is not the account that asked"
    if a["developer_email"] != before.get("email"):
        return "developer_email is not the address of the account that asked"
    if a["developer_token"] is None:
        if "API key" not in str(a.get("note") or ""):
            return "no token is handed out and the answer does not say why"
        return Idle("this run signs in with an API key, which is given no token")
    st, holder = after
    if st != 200 or holder != a["developer_id"]:
        return f"the developer token it hands out does not sign that account in (HTTP {st})"
    return None


TESTER = f"{ADMIN}/api-test"


def c_archive_runs(a: dict, before: Any, after: Any) -> Optional[str]:
    if not a["runs"]:
        return Idle("no run of the console's API tester is archived on this node")
    if any(not isinstance(r, dict) for r in a["runs"]):
        return "a run in the list is not an object"
    if after is not None and len(after) > len(a["runs"]):
        return f"the list holds {len(a['runs'])} runs and a list limited to 1 holds {len(after)}"
    return None


async def _one_run(ctx: Ctx, answer: dict) -> Any:
    return _d(await ctx.route(f"{TESTER}/archive/runs", {"limit": 1})).get("runs")


async def _tester_categories(ctx: Ctx) -> dict:
    """The endpoint view's categories, and those among them that list an endpoint: it also shows a few old ones empty."""
    got = _d(await ctx.route(f"{TESTER}/endpoints"))
    if not isinstance(got.get("categories"), list) or not isinstance(got.get("endpoints"), dict):
        raise NoSource("the tester's endpoint list named no categories")
    return {"all": got["categories"], "listing": [c for c in got["categories"] if got["endpoints"].get(c)]}


def c_buckets(a: dict, before: dict, after: dict) -> Optional[str]:
    names = [n for group in a["buckets"].values() for n in group]
    if a["total_categories"] != len(names) or len(names) != len(set(names)):
        return f"total_categories reads {a['total_categories']} and the buckets hold {len(names)} names"
    unknown, unbucketed = set(names) - set(after["all"]), set(after["listing"]) - set(names)
    if unknown or unbucketed:
        return f"the buckets and the endpoint list differ in {len(unknown | unbucketed)} categories"
    return None


def _bare_path(path: str) -> str:
    return re.sub(r"\{[^}]*\}", "{}", str(path)).replace("/api/v1", "", 1).rstrip("/")


async def _openapi_paths(ctx: Ctx) -> set:
    got = _d(await ctx.route("/openapi.json"))
    paths = {_bare_path(p) for p in _d(got.get("paths"))}
    if not paths:
        raise NoSource("the registry's OpenAPI document lists no path")
    return paths


def c_endpoints(a: dict, before: set, after: set) -> Optional[str]:
    listed = [e for group in a["endpoints"].values() for e in _rows(group)]
    if a["total_endpoints"] != len(listed):
        return f"total_endpoints reads {a['total_endpoints']} and {len(listed)} are listed"
    if sorted(a["categories"]) != sorted(a["endpoints"]):
        return "the category list and the grouped endpoints name different categories"
    unknown = sorted({_bare_path(e.get("path")) for e in listed} - after)
    if a.get("source") == "openapi" and unknown:
        return f"{len(unknown)} listed paths are in no OpenAPI path, e.g. {unknown[0]}"
    return None


async def _nobody(ctx: Ctx, answer: dict) -> Any:
    did = _d(answer.get("values")).get("agent_did")
    if not str(did or "").startswith("did:"):
        return None
    return await ctx.count("SELECT count(*) FROM agents WHERE did = :did", did=did)


def c_flow_values(a: dict, before: Any, after: Optional[int]) -> Optional[str]:
    if not a["values"]:
        return Idle("no flow of the API tester has run on this node since it started, so nothing is kept")
    if after == 0:
        return "the agent the tester keeps for its flows is not in the database"
    if after is None:
        return Idle("the kept values name no agent to look up")
    return None


async def _named_agent(ctx: Ctx, answer: dict) -> Any:
    """How many agents of the database carry the DID the credentials name (None: they name none yet)."""
    did = _d(answer.get("agent")).get("did")
    if not str(did or "").startswith("did:"):
        return None
    return await ctx.count("SELECT count(*) FROM agents WHERE did = :did", did=did)


def c_sandbox_credentials(a: dict, before: Any, after: Optional[int]) -> Optional[str]:
    # never a value in these sentences
    if a["sandbox_active"] != ("registry-test" in a["target_url"]):
        return "sandbox_active does not follow the target the answer names"
    # 90-MV: the agent is held to the database, not to the flow values. The credentials come from the worker's own cache of
    # the onboarding flow's agent (routers/admin_api_test._sandbox_tokens); the flow values are another store, which every
    # flow rewrites and a console may hand to its target, so the two differ without a fault (V0690's pair, 2026-12-28).
    if not str(_d(a["agent"]).get("did") or "").startswith("did:"):
        return None
    if after == 0:
        return "the agent it names is not in the database"
    if after is None:
        return Idle("the agent it names could not be looked up")
    return None


# ── attestations, compose tools, mail retry ─────────────────────────────────────────────────────────────────────────


_ATTESTATIONS_SQL = ("SELECT json_build_object('total', count(*), 'verified', count(*) FILTER (WHERE verified IS TRUE), "
                     "'revoked', count(*) FILTER (WHERE revoked_at IS NOT NULL)) FROM attestations")


async def _attestations(ctx: Ctx) -> dict:
    return await ctx.db_json(_ATTESTATIONS_SQL)


def c_attestations(a: dict, before: dict, after: dict) -> Optional[str]:
    stats = a["stats"]
    for key in ("total", "verified", "revoked"):
        if not within(stats[key], before[key], after[key]):
            return f"stats.{key} reads {stats[key]}; the database holds {before[key]} before and {after[key]} after"
    if stats["active"] > stats["verified"]:
        return f"{stats['active']} attestations are active and {stats['verified']} are verified"
    if not stats["total"]:
        return Idle("this node holds no attestation")
    return None


TEMPLATES = f"{ADMIN}/broadcast-templates"


async def _a_template(ctx: Ctx) -> None:
    label = f"{REMOVE_MARK}{uuid.uuid4().hex[:12]}"
    st, body = await _rest(ctx.bag, ctx.parse, "POST", TEMPLATES, {
        "label": label, "title_template": "mcp-tester", "body_template": "a template the run saves to read it back",
        "broadcast_type": "info"})
    made = _d(body).get("id")
    if st not in (200, 201) or not made:
        raise NoSource(f"the run could not save a template of its own (HTTP {st})")
    ctx.made["template"] = made

    async def remove() -> None:
        await _rest(ctx.bag, ctx.parse, "DELETE", f"{TEMPLATES}/{made}")
    ctx.undo.append(remove)


async def _templates_count(ctx: Ctx) -> int:
    me = await _me(ctx)
    return await ctx.count("SELECT count(*) FROM admin_broadcast_templates WHERE created_by = :me", me=me["id"])


def c_templates(a: dict, before: int, after: int) -> Optional[str]:
    return count_problem("total", a["total"], before, after, cap=50) or _listed(a, "templates", "total")


async def _preview_first(ctx: Ctx, answer: dict) -> Any:
    if not answer["templates"]:
        return None
    first = answer["templates"][0]
    return await ctx.tool("previewAdminEmail", {"template": first})


def c_email_templates(a: dict, before: Any, after: Optional[dict]) -> Optional[str]:
    if after is None:
        return "no e-mail template is listed"
    if any(not isinstance(t, str) for t in a["templates"]) or sorted(a["themes"]) != ["neural", "sovereign"]:
        return f"templates or themes are not names: themes read {a['themes']}"
    if not after.get("html_length_bytes"):
        return f"the listed template {a['templates'][0]!r} previews to nothing"
    return None


def _retry_entry(workers: Any) -> Optional[dict]:
    return next((w for w in _rows(_d(workers).get("workers")) if w.get("worker_id") == "broadcast_email_retry"), None)


async def _retry_worker(ctx: Ctx) -> dict:
    entry = _retry_entry(await ctx.route(f"{ADMIN}/workers/status"))
    if entry is None:
        raise NoSource("the workers list holds no broadcast_email_retry worker")
    return entry


def c_retry_status(a: dict, before: dict, after: dict) -> Optional[str]:
    if a["worker_id"] != "broadcast_email_retry":
        return f"worker_id reads {a['worker_id']!r}"
    if a["is_leader_now"] != after.get("is_leader") and before.get("is_leader") == after.get("is_leader"):
        return f"is_leader_now reads {a['is_leader_now']}; the workers list reads {after.get('is_leader')}"
    return None


_DEAD_SQL = "SELECT count(*) FROM broadcast_email_failed WHERE dead_letter_at IS NOT NULL"


async def _a_dead_letter(ctx: Ctx) -> None:
    await ctx.sandbox()
    wipe = "DELETE FROM broadcast_email_failed WHERE error_reason = :mark"
    mark = f"{REMOVE_MARK} a dead letter the run raises to read it back"
    await ctx.write(wipe, mark=mark)                      # what an interrupted run left
    broadcast = await ctx.db("SELECT id FROM admin_broadcasts ORDER BY id DESC LIMIT 1")
    if not broadcast:
        raise NoSource("this node holds no broadcast a dead-lettered batch could belong to")
    await ctx.write(
        "INSERT INTO broadcast_email_failed (broadcast_id, batch_index, developer_ids_json, error_reason, dead_letter_at) "
        "VALUES (:broadcast, 0, '[]', :mark, now())", broadcast=int(broadcast), mark=mark)

    async def remove() -> None:
        await ctx.write(wipe, mark=mark)
    ctx.undo.append(remove)


async def _dead_count(ctx: Ctx) -> int:
    return await ctx.count(_DEAD_SQL)


def c_dead_letters(a: dict, before: int, after: int) -> Optional[str]:
    fault = count_problem("the number of items", len(a["items"]), before, after, cap=a["limit"])
    if fault:
        return fault
    if any(not r.get("dead_letter_at") for r in _rows(a["items"])):
        return "an item in the dead-letter list carries no dead_letter_at"
    return None if a["items"] else Idle("no mail batch is dead-lettered")


# ── the canary fleet ────────────────────────────────────────────────────────────────────────────────────────────────


_PATHS_SQL = ("SELECT json_build_object('total', count(*), 'active', count(*) FILTER (WHERE is_active IS TRUE), "
              "'ironhand', count(*) FILTER (WHERE transport = 'ironhand_mtls' AND is_active IS TRUE)) FROM canary_paths")


async def _paths(ctx: Ctx) -> dict:
    return await ctx.db_json(_PATHS_SQL)


def c_canary_status(a: dict, before: dict, after: dict) -> Optional[str]:
    summary = a["summary"]
    for key, listed in (("total", summary["total_paths"]), ("active", summary["active_paths"])):
        if not within(listed, before[key], after[key]):
            return f"summary.{key}_paths reads {listed}; the database holds {after[key]}"
    if len(a["paths"]) != summary["total_paths"]:
        return f"{summary['total_paths']} paths are counted and {len(a['paths'])} listed"
    return None if summary["total_paths"] else Idle("no canary path is set up on this node")


def c_judge_status(a: dict, before: dict, after: dict) -> Optional[str]:
    if a["summary"]["active_paths"] != sum(1 for p in _rows(a["per_path"]) if p.get("is_active")):
        return "summary.active_paths is not the number of active entries"
    if not within(a["summary"]["active_paths"], before["active"], after["active"]):
        return f"summary.active_paths reads {a['summary']['active_paths']}; the database holds {after['active']}"
    return None if a["per_path"] else Idle("no canary path is set up on this node")


def c_ironhand_status(a: dict, before: dict, after: dict) -> Optional[str]:
    active = a["summary"]["active_paths"]
    if active != len(a["per_path"]):
        return f"summary.active_paths reads {active} and {len(a['per_path'])} paths are listed"
    if not within(active, before["ironhand"], after["ironhand"]):
        return f"summary.active_paths reads {active}; the database holds {after['ironhand']} active mTLS paths"
    return None if active else Idle("no mTLS canary path is set up on this node")


_RESULTS_SQL = "SELECT count(*) FROM canary_test_results"
_IRONHAND_RESULTS_SQL = "SELECT count(*) FROM canary_test_results WHERE transport = 'ironhand_mtls'"


def _results_reader(sql: str):
    async def second(ctx: Ctx) -> int:
        return await ctx.count(sql)
    return second


async def _first_result(ctx: Ctx, answer: dict) -> Any:
    events = _rows(answer["events"])
    held = await ctx.count(_RESULTS_SQL + " WHERE test_id = :t", t=str(events[0].get("test_id"))) if events else 0
    return held


def c_canary_events(what: str):
    def compare(a: dict, before: int, held: int) -> Optional[str]:
        if not a["events"]:
            return f"the database holds {before} {what} results and none is listed" if before else \
                Idle(f"no {what} canary has fired on this node")
        if not held:
            return "the newest event listed has no result row in the database"
        return None
    return compare


def c_ironhand_events(a: dict, before: int, held: int) -> Optional[str]:
    return _listed(a, "events") or c_canary_events("mTLS")(a, before, held)


async def _active_canary_agents(ctx: Ctx) -> int:
    return await ctx.count("SELECT count(*) FROM canary_agents WHERE is_active IS TRUE")


def c_rebalancer_status(a: dict, before: int, after: int) -> Optional[str]:
    active = a["summary"]["agents_active"]
    if not within(active, before, after) or active != len(a["per_agent"]):
        return f"agents_active reads {active} with {len(a['per_agent'])} listed; the database holds {after}"
    return None if active else Idle("no canary agent is set up on this node")


# ── the workers' event lists: empty only where the store holds no such event ────────────────────────────────────────


def _store_holds(*types: str):
    async def second(ctx: Ctx) -> Dict[str, int]:
        out: Dict[str, int] = {}
        for t in types:
            got = await ctx.event_store("/api/v1/events/", {"event_type": t, "limit": 1})
            out[t] = len(got) if isinstance(got, list) else len(_d(got).get("events") or [])
        return out
    return second


def c_worker_events(a: dict, before: Dict[str, int], after: Dict[str, int]) -> Optional[str]:
    events = _rows(a["events"])
    if a["total_returned"] != len(events) or len(events) > 5:
        return f"total_returned reads {a['total_returned']} with {len(events)} events for a limit of 5"
    foreign = sorted({str(e.get("event_type")) for e in events} - set(after))
    if foreign:
        return f"the list holds events of another kind: {foreign}"
    if any(before.values()) and not events:
        return f"the event store holds {', '.join(t for t, n in before.items() if n)} and the list is empty"
    if not events:
        return Idle(f"the event store holds no {' or '.join(after)} event")
    return None


FIVE = lambda before: {"limit": 5}                                                             # noqa: E731
EVENT_FIELDS = {"events": list, "total_returned": int, "filters_applied": dict}
PULL_TYPES = ("AgentCardPulled",)
SAGA_TYPES = ("SettlementSagaTimedOut", "CrossFrameTransferRefunded")
SWEEPER_TYPES = ("CrossTEGCoordinationAbortedByExpiry", "CrossTEGCoordinationCommitResumed", "CrossTEGSweepErrored")
REBALANCER_TYPES = ("CanaryRebalancerFunded", "CanaryRebalancerErrored")


# ── diagnostics, operators, metrics ─────────────────────────────────────────────────────────────────────────────────


async def _check_ids(ctx: Ctx) -> set:
    got = _d(await ctx.route(f"{ADMIN}/diagnostics/checks"))
    ids = {str(c.get("check_id") or c.get("id")) for c in _rows(got.get("checks"))}
    if not ids:
        raise NoSource("the checks route lists no check")
    return ids


def c_actions(a: dict, before: set, after: set) -> Optional[str]:
    fault = _listed(a, "actions")
    if fault:
        return fault
    unknown = sorted({str(x.get("post_check")) for x in _rows(a["actions"]) if x.get("post_check")} - after)
    if unknown:
        return f"an action is checked afterwards by {unknown}, which the checks route does not list"
    if any(not isinstance(x.get("destructive"), bool) for x in _rows(a["actions"])):
        return "an action does not say whether it is destructive"
    return None


async def _target_results(ctx: Ctx) -> set:
    got = _d(await ctx.route(f"{ADMIN}/diagnostics/targets"))
    return {str(r.get("check_id")) for t in _rows(got.get("targets")) for r in _rows(t.get("check_results"))}


def c_checks(a: dict, before: set, after: set) -> Optional[str]:
    ids = {str(c.get("check_id") or c.get("id")) for c in _rows(a["checks"])}
    missing = sorted(after - ids)
    if missing:
        return f"a target carries results of checks that are not listed: {missing}"
    return _listed(a, "checks")


def c_targets(a: dict, before: set, after: set) -> Optional[str]:
    targets = _rows(a["targets"])
    if sum(1 for t in targets if t.get("is_self")) != 1:
        return "the list does not hold exactly one entry for this registry itself"
    unknown = sorted({str(r.get("check_id")) for t in targets for r in _rows(t.get("check_results"))} - after)
    if unknown:
        return f"results of checks the checks route does not list: {unknown}"
    return _listed(a, "targets")


async def _applications(ctx: Ctx) -> int:
    return await ctx.count("SELECT count(*) FROM operator_applications")


def c_overview(a: dict, before: int, after: int) -> Optional[str]:
    fault = count_problem("total_returned", a["total_returned"], before, after, cap=a["limit"])
    if fault or a["total_returned"] != len(a["operators"]):
        return fault or f"total_returned reads {a['total_returned']} and {len(a['operators'])} are listed"
    if a["drift_count"] != sum(1 for o in _rows(a["operators"]) if o.get("drift_flags")):
        return f"drift_count reads {a['drift_count']}, not the number of entries with drift flags"
    return None if a["operators"] else Idle("no operator application is on this node")


async def _up_series(ctx: Ctx, answer: dict) -> Any:
    """Prometheus' own word on the same targets: how many `up` series it holds, and how many of them read 1."""
    def first(got: dict) -> Optional[float]:
        rows = _rows(got.get("result"))
        return num((rows[0].get("value") or [None, None])[1]) if rows else None
    return first(await ctx.tool("adminPromQuery", {"query": "count(up)"})), first(await ctx.tool("adminPromQuery", {"query": "sum(up)"}))


def c_prometheus(a: dict, before: Any, after: Any) -> Optional[str]:
    """The summary counts the lists it stands beside, and Prometheus holds one `up` series per target it lists."""
    s, targets, alerts = a["summary"], _rows(a["targets"]), _rows(a["alerts"])
    up = sum(1 for t in targets if t.get("health") == "up")
    counted = {"total_targets": len(targets), "up_count": up, "down_count": len(targets) - up,
               "firing_alerts": sum(1 for x in alerts if x.get("state") == "firing"),
               "pending_alerts": sum(1 for x in alerts if x.get("state") == "pending")}
    wrong = [f"{k} reads {s.get(k)} and the lists give {v}" for k, v in counted.items() if s.get(k) != v]
    if wrong:
        return "; ".join(wrong)
    series, up_series = after if isinstance(after, tuple) else (None, None)
    if series is None:
        return None if targets else Idle("Prometheus lists no target and holds no up series here: nothing is scraped")
    if int(series) != len(targets) or (up_series is not None and int(up_series) != up):
        return (f"the answer lists {len(targets)} targets, {up} of them up; Prometheus holds {int(series)} up series, "
                f"{up_series} of them at 1")
    return None


# ── the four proxy tools ────────────────────────────────────────────────────────────────────────────────────────────


def c_prom_query(a: dict, before: Any, after: Any) -> Optional[str]:
    result = _rows(a["result"])
    value = (result[0].get("value") or [None, None])[1] if result else None
    if a["status"] != "success" or value != "42":
        return f"the query vector(42) came back as status {a['status']!r} with value {value!r}"
    return None


async def _store_total(ctx: Ctx) -> int:
    got = _d(await ctx.route(f"{ADMIN}/eventstore-stats"))
    return int(got.get("total_events") or 0)


def c_store_query(a: dict, before: int, after: int) -> Optional[str]:
    if a["ok"] is not True or a["status_code"] != 200:
        return f"the event store answered HTTP {a['status_code']}"
    held = a["response"] if isinstance(a["response"], list) else _d(a["response"]).get("events") or []
    if bool(held) != bool(after):
        return f"the query lists {len(held)} events and the statistics count {after}"
    return None if held else Idle("the event store holds no event")


async def _is_admin_row(ctx: Ctx, answer: dict) -> Any:
    return await ctx.count("SELECT count(*) FROM developers WHERE id = :id AND is_admin IS TRUE",
                           id=int(_d(answer["response"]).get("id") or 0))


def c_admin_request(a: dict, before: Any, after: int) -> Optional[str]:
    if a["ok"] is not True or a["status_code"] != 200:
        return f"the proxied call answered HTTP {a['status_code']}"
    if after != 1:
        return "the account the proxied call answers for is no administrator in the database"
    return None


GRAFANA_LIST = {"path": "/api/search", "params": {"type": "dash-db", "limit": 1}}


async def _same_dashboard(ctx: Ctx, answer: dict) -> Any:
    found = _rows(answer["response"])
    if not found:
        return None
    got = await ctx.tool("adminGrafanaQuery", {"path": f"/api/dashboards/uid/{found[0].get('uid')}"})
    return (found[0].get("title"), _d(_d(got.get("response")).get("dashboard")).get("title"))


async def _grafana_configured(ctx: Ctx) -> None:
    """A registry without Grafana's password refuses the query and sends nothing: that is not measured, not a fault."""
    _ok, body, _code = await ctx.bag.rpc_admin("theprotocol_adminGrafanaQuery", dict(GRAFANA_LIST),
                                               jwt=ctx.bag.developer_jwt, timeout=30)
    if "credentials not configured" in f"{body}":
        raise NoSource("this registry has no Grafana password, so the tool sends nothing")


def c_grafana(a: dict, before: Any, after: Any) -> Optional[str]:
    if a["status_code"] != 200:
        return f"Grafana answered HTTP {a['status_code']}"
    if after is None:
        return Idle("Grafana lists no dashboard")
    if after[0] != after[1]:
        return "the listed dashboard and the dashboard read by its id carry different titles"
    return None


HEALTH = [
    Read("getAdminHealthCheckSimple", {"status": str, "service": str, "version": str, "timestamp": str},
         "GET /health", c_health_simple, second=_health),
    Read("getAdminHealthCheckAuthenticated", HEALTH_FIELDS, "one of the public checks, asked by the run",
         c_health_check(False), lookup=_ask_public),
    Read("getAdminHealthCheckPublicOnly", HEALTH_FIELDS, "one of the listed checks, asked by the run",
         c_health_check(True), lookup=_ask_public),
    Read("getAdminMetricsAgentActivity",
         {"active_agents": int, "transactions_per_minute": int, "total_requests_last_hour": int, "error_rate": NUM},
         "the request log in the database", c_activity, second=_requests_narrow, lookup=_requests_wide),
]
SIMULATOR = [
    Read("getAdminSimulationStatus",
         {"running": bool, "instances": int, "container_ids": list, "uptime_seconds": int, "params": dict},
         "the simulator's log route", c_sim_status, second=_sim_logs),
    Read("getAdminSimulationDeadmanStatus", {"armed": bool, "thresholds": dict, "breach_history": list},
         "the simulator's status route", c_sim_deadman, second=_sim_status),
    Read("getAdminSimulationLogs", {"lines": list, "total": int}, "the simulator's status route", c_sim_logs,
         second=_sim_status),
    Read("getAdminSimulationTopology", {"registries": list, "edges": list}, "the registries this one trusts",
         c_sim_topology, second=_trusted_names),
]
TESTER_VIEWS = [
    Read("getAdminTestTokens", {"developer_token": (str, type(None)), "developer_id": int, "developer_email": str,
                                "token_expiry": str},
         "the account that asked, and a sign-in with the token", c_test_tokens, second=_me, lookup=_token_holder,
         personal=True),
    Read("getApiTestArchiveRuns", {"runs": list}, "the same list limited to one", c_archive_runs, lookup=_one_run),
    Read("getApiTestBucketClassification", {"total_categories": int, "buckets": dict}, "the tester's endpoint list",
         c_buckets, second=_tester_categories),
    Read("getApiTestEndpoints", {"total_endpoints": int, "categories": list, "endpoints": dict},
         "the registry's OpenAPI document", c_endpoints, second=_openapi_paths),
    Read("getApiTestFlowValues", {"values": dict, "timestamp": str}, "the agents in the database", c_flow_values,
         lookup=_nobody, personal=True),
    Read("getApiTestSandboxCredentials",
         {"sandbox_active": bool, "target_url": str, "admin": dict, "developer": dict, "agent": dict},
         "the agents in the database", c_sandbox_credentials, lookup=_named_agent, personal=True),
]
TOOLS_AND_MAIL = [
    Read("getAttestationsAnalytics",
         {"stats.total": int, "stats.verified": int, "stats.revoked": int, "stats.active": int, "by_circuit": list},
         "the attestations in the database", c_attestations, second=_attestations),      # the tool takes no argument
    Read("getBroadcastTemplates", {"templates": list, "total": int}, "the saved templates in the database", c_templates,
         second=_templates_count, subject=_a_template),
    Read("getEmailTemplates", {"templates": list, "themes": list}, "the preview of the first template",
         c_email_templates, lookup=_preview_first),
    Read("getBroadcastEmailRetryStatus", {"worker_id": str, "is_leader_now": bool, "last_duration_ms": int},
         "the workers list", c_retry_status, second=_retry_worker),
    Read("getBroadcastEmailRetryDeadLetter", {"items": list, "limit": int}, "the dead-lettered batches in the database",
         c_dead_letters, second=_dead_count, subject=_a_dead_letter),
]
CANARIES = [
    Read("getCanaryStatus", {"summary.total_paths": int, "summary.active_paths": int, "paths": list},
         "the canary paths in the database", c_canary_status, second=_paths),
    Read("getCanaryJudgeStatus", {"summary.active_paths": int, "per_path": list}, "the canary paths in the database",
         c_judge_status, second=_paths),
    Read("getCanaryIronhandStatus", {"summary.active_paths": int, "per_path": list, "snapshot_iso": str},
         "the mTLS canary paths in the database", c_ironhand_status, second=_paths),
    Read("getCanaryRebalancerStatus", {"summary.agents_active": int, "per_agent": list, "config.enabled": bool},
         "the canary agents in the database", c_rebalancer_status, second=_active_canary_agents),
    Read("getCanaryJudgeEvents", {"events": list}, "the canary results in the database", c_canary_events("judged"),
         second=_results_reader(_RESULTS_SQL), lookup=_first_result, personal=True),
    Read("getCanaryIronhandEvents", {"events": list, "count": int, "limit": int},
         "the mTLS canary results in the database", c_ironhand_events,
         second=_results_reader(_IRONHAND_RESULTS_SQL), lookup=_first_result),
    Read("getCanaryRebalancerEvents", EVENT_FIELDS, "the event store", c_worker_events,
         second=_store_holds(*REBALANCER_TYPES), args=FIVE),
]
WORKER_EVENTS = [
    Read("getAgentCardPullsyncEvents", EVENT_FIELDS, "the event store", c_worker_events,
         second=_store_holds(*PULL_TYPES), args=FIVE),
    Read("getSagaTimeoutEvents", EVENT_FIELDS, "the event store", c_worker_events,
         second=_store_holds(*SAGA_TYPES), args=FIVE),
    Read("getCrossTegSweeperEvents", EVENT_FIELDS, "the event store", c_worker_events,
         second=_store_holds(*SWEEPER_TYPES), args=FIVE),
]
OPERATIONS = [
    Read("getDiagnosticActions", {"actions": list, "count": int}, "the list of checks", c_actions, second=_check_ids),
    Read("getDiagnosticChecks", {"checks": list, "count": int}, "the results the targets carry", c_checks,
         second=_target_results),
    Read("getDiagnosticTargets", {"targets": list, "count": int}, "the list of checks", c_targets, second=_check_ids,
         personal=True),
    Read("getOperatorsLifecycleOverview",
         {"operators": list, "total_returned": int, "drift_count": int, "limit": int},
         "the operator applications in the database", c_overview, second=_applications, personal=True),
    Read("getPrometheusMetrics", {"targets": list, "alerts": list, "summary.total_targets": int, "summary.up_count": int,
                                  "summary.down_count": int, "summary.firing_alerts": int, "summary.pending_alerts": int},
         "Prometheus' own up series", c_prometheus, lookup=_up_series),
]
PROXIES = [
    Read("adminPromQuery", {"query": str, "status": str, "result": list}, "the value the query was given",
         c_prom_query, args=lambda before: {"query": "vector(42)"}, sweep_args={"query": "vector(42)"}),
    Read("adminQueryEventStore", {"status_code": int, "ok": bool, "path": str}, "the event store's statistics route",
         c_store_query, second=_store_total,
         args=lambda before: {"path": "/api/v1/events/", "params": {"limit": 1}},
         sweep_args={"path": "/api/v1/events/", "params": {"limit": 1}}, personal=True),
    Read("adminRequest", {"status_code": int, "ok": bool, "response": dict}, "the administrator's row in the database",
         c_admin_request, lookup=_is_admin_row, args=lambda before: {"method": "GET", "endpoint": ME_ROUTE},
         sweep_args={"method": "GET", "endpoint": ME_ROUTE}, personal=True),
    # contract=False: its sweep contract is written by hand (mcp_contracts) and skips the call: one that expects a success
    # is red on every registry without Grafana's password. This read measures it where one is set.
    Read("adminGrafanaQuery", {"status_code": int, "response": list}, "the same dashboard read by its id", c_grafana,
         second=_grafana_configured, lookup=_same_dashboard, args=lambda before: dict(GRAFANA_LIST), contract=False),
]

# ── answers computed from what the call says: the run knows what they must be ───────────────────────────────────────


async def _mode(ctx: Ctx) -> dict:
    return _d(await ctx.route(f"{ADMIN}/federation/compliance/enforcement-mode"))


def c_preview_quarantine(a: dict, before: dict, after: dict) -> Optional[str]:
    if a["total_peers"] != len(a["peers"]):
        return f"total_peers reads {a['total_peers']} and {len(a['peers'])} peers are listed"
    if a["mode_at_check"] != after.get("mode"):
        return f"mode_at_check reads {a['mode_at_check']!r}; the enforcement-mode route reads {after.get('mode')!r}"
    return None if a["peers"] else Idle("this registry holds no peer a quarantine could be previewed for")


async def _templates_listed(ctx: Ctx) -> list:
    got = _d(await ctx.route(f"{ADMIN}/email/preview"))
    if not got.get("templates"):
        raise NoSource("the template list is empty")
    return got["templates"]


def c_preview_email(a: dict, before: list, after: list) -> Optional[str]:
    if a["template"] not in after:
        return f"the preview answers for {a['template']!r}, which the template list does not hold"
    if not a["html_length_bytes"] or "html" not in str(a.get("content_type")):
        return f"the preview is {a['html_length_bytes']} bytes of {a.get('content_type')!r}"
    return None


ONE_PURCHASE = {"purchases_eur": ["1.00"], "starting_treasury_avt": "1000", "starting_fee_collector_avt": "0"}


async def _pricing(ctx: Ctx) -> dict:
    return _d(await ctx.route(f"{ADMIN}/fiat/pricing"))


def c_simulate(a: dict, before: Any, after: Any) -> Optional[str]:
    s = a["summary"]
    got = {k: num(s.get(k)) for k in ("total_eur", "total_avt_distributed", "fee_collector_consumed",
                                      "treasury_consumed", "treasury_remaining")}
    if any(v is None for v in got.values()):
        return f"the summary lacks a figure: {sorted(k for k, v in got.items() if v is None)}"
    if abs(got["total_eur"] - 1.0) > 1e-6:
        return f"one purchase of 1.00 EUR was asked and total_eur reads {s['total_eur']}"
    spent = got["fee_collector_consumed"] + got["treasury_consumed"]
    if abs(got["total_avt_distributed"] - spent) > 1e-6 or abs(got["treasury_remaining"] + got["treasury_consumed"] - 1000.0) > 1e-6:
        return (f"the figures do not add up: {s['total_avt_distributed']} handed out, {spent} taken, "
                f"{s['treasury_remaining']} left of 1000")
    return None


BAD_PRICING = {"min_eur": "10.00", "max_eur": "1.00"}
PRICING_NOTE = "mcp-tester: a dry run that writes nothing"   # the tool requires a note of 4 to 500 characters


def _active_config(pricing: dict) -> dict:
    config = _d(_d(pricing.get("active")).get("config"))
    if not config:
        raise NoSource("no pricing version is active here, so there is no stored config to validate")
    return config


async def _validate_bad(ctx: Ctx, answer: dict) -> dict:
    return await ctx.tool("validateFiatPricing", {"config": BAD_PRICING, "note": PRICING_NOTE})


def c_validate_pricing(a: dict, before: dict, after: dict) -> Optional[str]:
    if a["valid"] is not True or a["errors"]:
        return f"the pricing that is active here is called invalid: {a['errors'][:3]}"
    if after.get("valid") is not False or not after.get("errors"):
        return "a config whose minimum lies above its maximum is called valid"
    return None


def _policy_args(before: Any = None) -> Dict[str, Any]:
    from agentvault_registry.api_tests.contracts.earned_ad_ephemeral import compliant_policy
    return {"policy": compliant_policy()}


async def _validate_empty_policy(ctx: Ctx, answer: dict) -> dict:
    return await ctx.tool("validateFederationPolicy", {"policy": {"mcp_tester": "not a policy"}})


def c_validate_policy(a: dict, before: Any, after: dict) -> Optional[str]:
    if a["valid"] is not True or a["violations"]:
        return f"the policy built from this node's own bounds is refused: {a['violations'][:2]}"
    if after.get("valid") is not False or not after.get("violations"):
        return "a document that holds no policy parameter is called valid"
    return None


CODES = f"{ADMIN}/invite-codes"


async def _a_code(ctx: Ctx) -> None:
    st, body = await _rest(ctx.bag, ctx.parse, "POST", f"{CODES}/generate",
                           {"count": 1, "expires_days": 1, "note": f"{REMOVE_MARK} validated and revoked by the run"})
    codes = _rows(_d(body).get("codes"))
    code = codes[0].get("code") if codes else None
    if st not in (200, 201) or not code:
        raise NoSource(f"the run could not make an invite code of its own (HTTP {st})")
    ctx.made["code"] = code

    async def revoke() -> None:
        await _rest(ctx.bag, ctx.parse, "DELETE", f"{CODES}/{code}")
    ctx.undo.append(revoke)


async def _own_code(ctx: Ctx) -> str:
    return ctx.made["code"]


async def _validate_invented(ctx: Ctx, answer: dict) -> dict:
    return await ctx.tool("validateInviteCodeAdmin", {"code": f"mcp-tester-{uuid.uuid4().hex[:16]}"})


def c_validate_code(a: dict, before: str, after: dict) -> Optional[str]:
    if a["valid"] is not True:
        return f"the code the run had just made reads as not valid ({a.get('reason')})"
    if after.get("valid") is not False or not after.get("reason"):
        return "a code nobody made reads as valid"
    return None


TESTED = {"endpoint_path": "/public/registry-config", "method": "GET"}


async def _ask_tested(ctx: Ctx, answer: dict) -> Any:
    st, _body = await _rest(ctx.bag, ctx.parse, "GET", "/api/v1" + TESTED["endpoint_path"])
    return st


def c_test_endpoint(a: dict, before: Any, after: Any) -> Optional[str]:
    if a["method"] != "GET" or not str(a["path"]).endswith(TESTED["endpoint_path"]):
        return f"it reports {a['method']} {a['path']} for the call asked"
    if a["statusCode"] != after or a["healthy"] != (200 <= a["statusCode"] < 300):
        return f"it reports HTTP {a['statusCode']} (healthy={a['healthy']}); the same call answers HTTP {after}"
    return None


async def _tutorial_session(ctx: Ctx, answer: dict) -> dict:
    from agentvault_registry.api_tests.contracts.mcp_admin_lifecycles import TUTORIAL_SESSION_STEP
    ok, body, _code = await ctx.bag.rpc_admin("theprotocol_adminRequest", dict(TUTORIAL_SESSION_STEP),
                                              jwt=ctx.bag.developer_jwt, timeout=60)
    return _d(ctx.parse(body) if isinstance(body, dict) else {})


def c_tutorial_health(a: dict, before: Any, after: dict) -> Optional[str]:
    ready = after.get("status_code") == 200 and _d(after.get("response")).get("ready") is True
    if a["healthy"] and not ready:
        return f"the sandbox reads healthy and a session on it answers HTTP {after.get('status_code')}"
    if not a["healthy"] and ready:
        return "the sandbox reads unhealthy and a session on it is ready"
    if not a["healthy"]:
        return Idle(f"no healthy tutorial sandbox on this node ({a.get('reason') or a.get('error') or 'no reason named'})")
    return None


COMPUTED = [
    Read("previewQuarantine", {"mode_at_check": str, "total_peers": int, "peers": list}, "the enforcement-mode route",
         c_preview_quarantine, second=_mode),
    Read("previewAdminEmail", {"template": str, "html_length_bytes": int}, "the list of templates", c_preview_email,
         second=_templates_listed, args=lambda before: {"template": before[0]},
         sweep_args={"template": "funding_approved"}),
    Read("simulateFiatPricing", {"summary": dict, "tier_breakdown": list}, "the one purchase the call names",
         c_simulate, args=lambda before: dict(ONE_PURCHASE), sweep_args=ONE_PURCHASE),
    Read("validateFiatPricing", {"valid": bool, "errors": list}, "the active config, and one that cannot be valid",
         c_validate_pricing, second=_pricing, args=lambda before: {"config": _active_config(before), "note": PRICING_NOTE},
         lookup=_validate_bad, sweep_args={"config": BAD_PRICING, "note": PRICING_NOTE}),
    Read("validateFederationPolicy", {"valid": bool, "violations": list},
         "a policy inside this node's bounds, and a document that is none", c_validate_policy, args=_policy_args,
         lookup=_validate_empty_policy, sweep_args={"policy": {"mcp_tester": "not a policy"}}),
    Read("validateInviteCodeAdmin", {"valid": bool}, "a code the run made, and one it invented", c_validate_code,
         second=_own_code, subject=_a_code, args=lambda before: {"code": before}, lookup=_validate_invented,
         sweep_args={"code": "mcp-tester-invented"}, personal=True),
    Read("testApiEndpoint", {"path": str, "method": str, "statusCode": int, "healthy": bool},
         "the same path asked by the run", c_test_endpoint, args=lambda before: dict(TESTED), sweep_args=TESTED,
         lookup=_ask_tested),
    Read("getTutorialHealth", {"healthy": bool}, "a session on the tutorial sandbox", c_tutorial_health,
         lookup=_tutorial_session),
]

READS = tuple(HEALTH + SIMULATOR + TESTER_VIEWS + TOOLS_AND_MAIL + CANARIES + WORKER_EVENTS + OPERATIONS + PROXIES
              + COMPUTED)

LIFECYCLES = [
    {"name": name, "runner": lifecycle(reads), "needs": ("target_db",)}
    for name, reads in (("earn_reads_health", HEALTH), ("earn_reads_simulator", SIMULATOR),
                        ("earn_reads_tester_views", TESTER_VIEWS), ("earn_reads_tools_mail", TOOLS_AND_MAIL),
                        ("earn_reads_canaries", CANARIES), ("earn_reads_worker_events", WORKER_EVENTS),
                        ("earn_reads_operations", OPERATIONS), ("earn_reads_proxies", PROXIES),
                        ("earn_reads_computed", COMPUTED))
]
