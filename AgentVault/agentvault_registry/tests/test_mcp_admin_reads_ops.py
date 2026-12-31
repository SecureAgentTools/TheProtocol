"""89-MT3: the reads about the node's own operation and the writes the run reads back
(api_tests/contracts/earned_ad_reads_ops.py, earned_ad_writes_admin.py).

Every read has one right answer and one wrong one here: the right one passes (or says why nothing was compared) and the
wrong one turns red. A read without both fails this file. The writes run against a target that does what it says, and
against one that answers well and changes nothing.
"""
import ast
import asyncio
import copy
import inspect
import json
import re
from types import SimpleNamespace

import pytest

from agentvault_registry.api_tests.contracts import earned_ad_reads as reads
from agentvault_registry.api_tests.contracts import earned_ad_reads_ops as ops
from agentvault_registry.api_tests.contracts import earned_ad_writes_admin as writes
from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as F
from agentvault_registry.api_tests.contracts.mcp_contracts import MCP_CONTRACTS, McpContract, McpFixtureBag

BY_TOOL = {r.tool: r for r in ops.READS}
IDLE = "idle"


def put(path, value):
    """A lie: the right answer with one field replaced."""
    def lie(a):
        a = copy.deepcopy(a)
        *keys, last = path.split(".")
        at = a
        for k in keys:
            at = at[int(k)] if isinstance(at, list) else at[k]
        if isinstance(at, list):
            at[int(last)] = value
        else:
            at[last] = value
        return a
    return lie


def _health(public):
    entry = {"path": "/public/registry-config", "method": "GET", "authRequired": "none", "healthy": True, "statusCode": 200}
    other = {"path": "/teg/balance", "method": "GET", "authRequired": "none" if public else "agent", "healthy": False}
    return {"overallStatus": {"status": "degraded", "healthy": 1, "unhealthy": 1, "total": 2},
            "results": {"teg": [entry, other]}}


ASKED = ("/api/v1/public/registry-config", 200)
EVENT = {"events": [{"event_type": "SettlementSagaTimedOut"}], "total_returned": 1, "filters_applied": {}}


def _event(kind):
    return {"events": [{"event_type": kind}], "total_returned": 1, "filters_applied": {}}


# tool: (the right answer, before, after, the lie, what the right answer gives). The lie changes the answer, or
# ("after", value): what the read's lookup finds for it
CASES = {
    "getAdminHealthCheckSimple": (
        {"status": "healthy", "service": "agentvault-registry", "version": "1.0.0", "timestamp": "t"},
        {"status": "ok"}, {"status": "ok"}, put("service", "something else"), None),
    "getAdminHealthCheckAuthenticated": (_health(False), None, ASKED, put("overallStatus.healthy", 2), None),
    "getAdminHealthCheckPublicOnly": (_health(True), None, ASKED, put("results.teg.0.authRequired", "admin"), None),
    "getAdminMetricsAgentActivity": (
        {"active_agents": 2, "transactions_per_minute": 1, "total_requests_last_hour": 10, "error_rate": 0.0},
        9, 12, put("total_requests_last_hour", 400), None),
    "getAdminSimulationStatus": (
        {"running": False, "instances": 0, "container_ids": [], "uptime_seconds": 0, "params": {}},
        {"total": 0}, {"total": 0}, put("running", True), None),
    "getAdminSimulationDeadmanStatus": (
        {"armed": False, "thresholds": {"load1m_max": 1, "max_runtime_min": 2, "check_interval_sec": 3},
         "breach_history": []}, {"running": False}, {"running": False}, put("armed", True), None),
    "getAdminSimulationLogs": ({"lines": [], "total": 0}, {"running": False}, {"running": False}, put("total", 9), None),
    "getAdminSimulationTopology": (
        {"registries": [{"name": "Beta"}], "edges": []}, {"Beta"}, {"Beta"}, put("registries.0.name", "Elsewhere"), None),
    "getAdminTestTokens": (
        {"developer_token": "tok", "developer_id": 5, "developer_email": "x@y.z", "token_expiry": "30 minutes"},
        {"id": 5, "email": "x@y.z"}, (200, 5), put("developer_id", 6), None),
    "getApiTestArchiveRuns": ({"runs": [{"run_id": "a"}]}, None, [{"run_id": "a"}], put("runs", ["a run"]), None),
    "getApiTestBucketClassification": (
        {"total_categories": 2, "buckets": {"read_only": ["a"], "flow": ["b"]}},
        {"all": ["a", "b", "old_and_empty"], "listing": ["a", "b"]},
        {"all": ["a", "b", "old_and_empty"], "listing": ["a", "b"]}, put("total_categories", 3), None),
    "getApiTestEndpoints": (
        {"total_endpoints": 1, "categories": ["x"], "source": "openapi",
         "endpoints": {"x": [{"method": "GET", "path": "/agents/{did}"}]}},
        {"/agents/{}"}, {"/agents/{}"}, put("endpoints.x.0.path", "/nothing"), None),
    "getApiTestFlowValues": (
        {"values": {"agent_did": "did:theprotocol:a"}, "timestamp": "t"}, None, 1, ("after", 0), None),
    "getApiTestSandboxCredentials": (
        {"sandbox_active": False, "target_url": "http://registry:8000", "admin": {}, "developer": {},
         "agent": {"did": "did:theprotocol:a"}},
        None, 1, put("sandbox_active", True), None),
    "getAttestationsAnalytics": (
        {"stats": {"total": 3, "verified": 2, "revoked": 1, "active": 1}, "by_circuit": []},
        {"total": 3, "verified": 2, "revoked": 1}, {"total": 3, "verified": 2, "revoked": 1}, put("stats.total", 9), None),
    "getBroadcastTemplates": ({"templates": [{}], "total": 1}, 1, 1, put("total", 0), None),
    "getEmailTemplates": (
        {"templates": ["welcome"], "themes": ["neural", "sovereign"]}, None, {"html_length_bytes": 900},
        put("themes", ["neural"]), None),
    "getBroadcastEmailRetryStatus": (
        {"worker_id": "broadcast_email_retry", "is_leader_now": True, "last_duration_ms": 4},
        {"is_leader": True}, {"is_leader": True}, put("is_leader_now", False), None),
    "getBroadcastEmailRetryDeadLetter": (
        {"items": [{"dead_letter_at": "t"}], "limit": 50}, 1, 1, put("items.0.dead_letter_at", None), None),
    "getCanaryStatus": (
        {"summary": {"total_paths": 2, "active_paths": 1}, "paths": [{}, {}]},
        {"total": 2, "active": 1, "ironhand": 0}, {"total": 2, "active": 1, "ironhand": 0},
        put("summary.active_paths", 2), None),
    "getCanaryJudgeStatus": (
        {"summary": {"active_paths": 1}, "per_path": [{"is_active": True}, {"is_active": False}]},
        {"active": 1}, {"active": 1}, put("summary.active_paths", 2), None),
    "getCanaryIronhandStatus": (
        {"summary": {"active_paths": 1}, "per_path": [{}], "snapshot_iso": "t"},
        {"ironhand": 1}, {"ironhand": 1}, put("summary.active_paths", 3), None),
    "getCanaryRebalancerStatus": (
        {"summary": {"agents_active": 1}, "per_agent": [{}], "config": {"enabled": False}}, 1, 1,
        put("summary.agents_active", 4), None),
    "getCanaryJudgeEvents": ({"events": [{"test_id": "a"}]}, 4, 1, put("events", []), None),
    "getCanaryIronhandEvents": (
        {"events": [{"test_id": "a"}], "count": 1, "limit": 50}, 4, 1, put("count", 2), None),
    "getCanaryRebalancerEvents": (
        _event("CanaryRebalancerFunded"), {"CanaryRebalancerFunded": 1}, {"CanaryRebalancerFunded": 1},
        put("events.0.event_type", "TokensIssued"), None),
    "getAgentCardPullsyncEvents": (
        _event("AgentCardPulled"), {"AgentCardPulled": 1}, {"AgentCardPulled": 1}, put("total_returned", 5), None),
    "getSagaTimeoutEvents": (
        EVENT, {"SettlementSagaTimedOut": 1, "CrossFrameTransferRefunded": 0},
        {"SettlementSagaTimedOut": 1, "CrossFrameTransferRefunded": 0},
        lambda a: {**a, "events": [], "total_returned": 0}, None),
    "getCrossTegSweeperEvents": (
        _event("CrossTEGSweepErrored"), {"CrossTEGSweepErrored": 1}, {"CrossTEGSweepErrored": 1},
        put("events.0.event_type", "TokensIssued"), None),
    "getDiagnosticActions": (
        {"actions": [{"post_check": "a", "destructive": False}], "count": 1}, {"a"}, {"a"},
        put("actions.0.post_check", "nobody"), None),
    "getDiagnosticChecks": ({"checks": [{"check_id": "a"}], "count": 1}, {"a"}, {"a"}, put("count", 2), None),
    "getDiagnosticTargets": (
        {"targets": [{"is_self": True, "check_results": [{"check_id": "a"}]}], "count": 1}, {"a"}, {"a"},
        put("targets.0.is_self", False), None),
    "getOperatorsLifecycleOverview": (
        {"operators": [{"drift_flags": []}], "total_returned": 1, "drift_count": 0, "limit": 100}, 1, 1,
        put("drift_count", 1), None),
    "getPrometheusMetrics": (
        {"targets": [{"job": "registry", "health": "up"}, {"job": "teg", "health": "down"}],
         "alerts": [{"alertname": "TegDown", "state": "firing"}],
         "summary": {"total_targets": 2, "up_count": 1, "down_count": 1, "firing_alerts": 1, "pending_alerts": 0}},
        None, (2.0, 1.0), put("summary.up_count", 2), None),
    "adminPromQuery": (
        {"query": "vector(42)", "status": "success", "result": [{"value": [0, "42"]}]}, None, None,
        put("result.0.value", [0, "7"]), None),
    "adminQueryEventStore": (
        {"status_code": 200, "ok": True, "path": "/api/v1/events/", "response": [{}]}, 3, 3, put("response", []), None),
    "adminRequest": ({"status_code": 200, "ok": True, "response": {"id": 1}}, None, 1, put("status_code", 403), None),
    "adminGrafanaQuery": (
        {"status_code": 200, "response": [{"uid": "u", "title": "T"}]}, None, ("T", "T"), put("status_code", 502), None),
    "previewQuarantine": (
        {"mode_at_check": "off", "total_peers": 1, "peers": [{}]}, {"mode": "off"}, {"mode": "off"},
        put("mode_at_check", "enforce"), None),
    "previewAdminEmail": (
        {"template": "welcome", "html_length_bytes": 9, "content_type": "text/html"}, ["welcome"], ["welcome"],
        put("html_length_bytes", 0), None),
    "simulateFiatPricing": (
        {"summary": {"total_eur": "1.00", "total_avt_distributed": "10", "fee_collector_consumed": "0",
                     "treasury_consumed": "10", "treasury_remaining": "990"}, "tier_breakdown": []},
        None, None, put("summary.treasury_remaining", "1000"), None),
    "validateFiatPricing": (
        {"valid": True, "errors": []}, {}, {"valid": False, "errors": ["min over max"]}, put("valid", False), None),
    "validateFederationPolicy": (
        {"valid": True, "violations": []}, None, {"valid": False, "violations": [{}]}, put("valid", False), None),
    "validateInviteCodeAdmin": (
        {"valid": True}, "c", {"valid": False, "reason": "not_found"}, put("valid", False), None),
    "testApiEndpoint": (
        {"path": "/api/v1/public/registry-config", "method": "GET", "statusCode": 200, "healthy": True},
        None, 200, put("statusCode", 500), None),
    "getTutorialHealth": (
        {"healthy": True}, None, {"status_code": 200, "response": {"ready": True}}, put("healthy", False), None),
}


def test_every_read_has_a_right_and_a_wrong_answer():
    assert len(ops.READS) == len(BY_TOOL) and set(CASES) == set(BY_TOOL)


@pytest.mark.parametrize("tool", sorted(CASES))
def test_the_right_answer_has_the_named_fields_and_agrees(tool):
    answer, before, after, _lie, gives = CASES[tool]
    read = BY_TOOL[tool]
    assert reads.fields_problem(answer, read.fields) is None
    found = read.compare(answer, before, after)
    if gives == IDLE:
        assert isinstance(found, reads.Idle), found
    else:
        assert found is None, found


@pytest.mark.parametrize("tool", sorted(CASES))
def test_a_wrong_answer_turns_the_check_red(tool):
    answer, before, after, lie, _gives = CASES[tool]
    if isinstance(lie, tuple):
        lie, after = (lambda a: a), lie[1]
    found = BY_TOOL[tool].compare(lie(answer), before, after)
    assert found and not isinstance(found, reads.Idle), found


@pytest.mark.parametrize("tool", sorted(CASES))
def test_a_missing_field_turns_the_check_red(tool):
    read = BY_TOOL[tool]
    for path in read.fields:
        answer = copy.deepcopy(CASES[tool][0])
        *keys, last = path.split(".")
        at = answer
        for k in keys:
            at = at[k]
        del at[last]
        assert path in reads.fields_problem(answer, read.fields)


def test_empty_is_idle_only_where_the_second_source_is_empty_too():
    none = {"events": [], "total_returned": 0, "filters_applied": {}}
    assert isinstance(ops.c_worker_events(none, {"A": 0}, {"A": 0}), reads.Idle)
    assert "list is empty" in ops.c_worker_events(none, {"A": 1}, {"A": 1})
    assert isinstance(ops.c_canary_events("judged")({"events": []}, 0, 0), reads.Idle)
    assert "none is listed" in ops.c_canary_events("judged")({"events": []}, 3, 0)
    assert isinstance(ops.c_dead_letters({"items": [], "limit": 5}, 0, 0), reads.Idle)
    assert not isinstance(ops.c_dead_letters({"items": [], "limit": 5}, 2, 2), reads.Idle)


def test_a_map_of_another_network_is_red_and_an_untrusting_registry_is_not_judged():
    a = {"registries": [{"name": "Elsewhere"}], "edges": []}
    assert "another network" in ops.c_sim_topology(a, {"Beta"}, {"Beta"})
    assert isinstance(ops.c_sim_topology(a, set(), set()), reads.Idle)


def test_the_token_read_names_no_value_in_its_words():
    answer, before, after, _lie, _g = CASES["getAdminTestTokens"]
    for lie in (put("developer_email", "other@y.z"), put("developer_id", 9)):
        said = ops.c_test_tokens(lie(answer), before, after)
        assert said and "@" not in said and "tok" not in said.replace("token", "")


def test_every_read_has_a_contract():
    for read in ops.READS:
        if not read.contract:
            # its sweep contract is written by hand: the admin lifecycle calls it on purpose, so the contract says that nothing
            # here holds its success, and names the read row that measures it (adminGrafanaQuery: a success contract was red
            # on every registry without Grafana's password); never a skip_reason, which that call batch would contradict
            hand = MCP_CONTRACTS["theprotocol_" + read.tool]
            assert hand.skip_reason is None, read.tool
            assert hand.success_path_unmeasured and "earn_reads_proxies" in hand.success_path_unmeasured, read.tool
            continue
        contract = MCP_CONTRACTS["theprotocol_" + read.tool]
        assert contract.override_coverage_fan is True, read.tool
        assert contract.expect_keys == sorted({p.split(".")[0] for p in read.fields}), read.tool
        assert contract.excerpt_shape_only is read.personal, read.tool


def test_a_sweeps_own_call_of_a_write_names_no_one():
    for tool in ("acceptComplianceBaseline", "adminRevokeAttestation", "completeAdmission", "composeBroadcast",
                 "liftQuarantine", "quarantineRegistry", "slashAgent", "pollPeerComplianceNow", "probeTopologyPeer"):
        c = MCP_CONTRACTS["theprotocol_" + tool]
        assert c.expect_status == "error_4xx" and c.expect_error_message_contains and c.success_path_unmeasured, tool
    for tool in ("restartCloudOperatorService", "setCanaryMaintenance", "tegCrossTegFund", "tegTreasuryReceive",
                 "distributeFromFeeCollector", "federationRequestAdmission"):
        assert MCP_CONTRACTS["theprotocol_" + tool].skip_reason, tool


# ── the writes, against a target ────────────────────────────────────────────────────────────────────────────────────


DID = "did:theprotocol:mine"


class Target:
    """A registry whose writes change its own state, or (honest=False) answer well and change nothing."""

    def __init__(self, honest=True):
        self.honest, self.status, self.records, self.quota = honest, "active", 0, None

    async def rpc(self, tool, args, jwt=None, timeout=30):
        name = tool[len("theprotocol_"):]
        if name in ("bulkSuspendAgents", "bulkReinstateAgents"):
            if self.honest:
                self.status = "suspended" if name == "bulkSuspendAgents" else "active"
            return True, {"requested": 1, "succeeded": 1, "results": [{"did": DID, "status": "succeeded"}]}, "200"
        if name == "bulkRefreshAgentCards":
            self.records += 1 if self.honest else 0
            return True, {"requested": 1, "succeeded": 0, "results": [{"agent_did": DID, "status": "skipped"}]}, "200"
        if name == "patchDeveloperQuota":
            if self.honest:
                self.quota = args["quota_updates"]["max_bundle_count"]
            return True, {"updated": True}, "200"
        return True, {}, "200"

    async def db(self, sql, params, write=False):
        if "FROM agents" in sql:
            return self.status, None
        if "security_audit_logs" in sql:
            return self.records, None
        return self.quota, None


class Own:
    def __init__(self, *a):
        pass

    async def developer(self, role):
        return {"developer_id": 7}

    async def agent(self, dev, label):
        return {"did": DID}

    async def close(self):
        pass


def _run(target, monkeypatch):
    monkeypatch.setattr(writes, "Throwaways", Own)
    outcomes = {}
    bag = SimpleNamespace(developer_jwt="j", rpc_admin=target.rpc, target_db=target.db)
    asyncio.run(writes.lifecycle_writes_admin(target.rpc, lambda body: body, bag, outcomes))
    return {t: outcomes["admin_effect: " + t.removeprefix("theprotocol_")] for t in writes.TOOLS}


def test_the_writes_pass_where_the_database_shows_them(monkeypatch):
    got = _run(Target(), monkeypatch)
    assert {t: r["healthy"] for t, r in got.items()} == {t: True for t in writes.TOOLS}, got


def test_a_write_that_answers_well_and_changes_nothing_is_red(monkeypatch):
    target = Target(honest=False)
    target.status = "suspended"                 # so that the reinstate, too, leaves what it found
    got = _run(target, monkeypatch)
    assert got[writes.REINSTATE]["healthy"] is False and "'suspended'" in got[writes.REINSTATE]["fail_reason"]
    assert got[writes.REFRESH]["healthy"] is False and "audit log" in got[writes.REFRESH]["fail_reason"]
    assert got[writes.QUOTA]["healthy"] is False and "max_bundle_count None" in got[writes.QUOTA]["fail_reason"]
    target = Target(honest=False)
    assert _run(target, monkeypatch)[writes.SUSPEND]["healthy"] is False


def test_every_statement_binds_for_an_operators_database():
    """A cloud operator's database is reached through psql with the values written into the text (_bind_sql)."""
    from agentvault_registry.api_tests.categories.flow_mcp_lifecycle.test_flow_mcp_lifecycle import _bind_sql

    found = []
    for module in (ops, writes):
        for node in ast.walk(ast.parse(inspect.getsource(module))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                    and node.value.startswith(("SELECT ", "INSERT ", "DELETE ")):
                found.append(node.value)
    assert len(found) >= 12, len(found)
    for sql in found:
        sql = sql.replace("'{} minutes'", "'58 minutes'")
        names = re.findall(r"(?<![:\w\\]):(\w+)", sql)
        assert ":" not in "".join(re.findall(r"'[^']*'", _bind_sql(sql, {n: "x" for n in names}))), sql


@pytest.mark.parametrize("answer, not_measured", [({"total": None, "unread": ["event_store"]}, True),
                                                  ({"total": None}, False)])
def test_a_read_that_says_it_could_not_read_is_not_judged(monkeypatch, answer, not_measured):
    seen = {"unmeasured": [], "faults": []}

    async def answered(*_a, **_k):
        return True, answer

    monkeypatch.setattr(reads, "effect", answered)
    monkeypatch.setattr(reads, "effect_unmeasured", lambda _o, _t, why: seen["unmeasured"].append(why))
    monkeypatch.setattr(reads, "lc", lambda: SimpleNamespace(_bugfind=lambda *a: seen["faults"].append(a)))
    read = reads.Read("getX", {"total": int}, "nothing", lambda a, b, c: None)
    asyncio.run(reads.run_read(read, SimpleNamespace(bag=None, parse=None), {}))
    assert bool(seen["unmeasured"]) is not_measured and bool(seen["faults"]) is not not_measured
    if not_measured:
        assert "event_store" in seen["unmeasured"][0]


@pytest.mark.parametrize("answer, healthy", [({"total": None, "unread": ["prometheus"]}, True),
                                             ({"total": None}, False), ({"total": None, "unread": []}, False),
                                             ({"total": "7", "unread": ["prometheus"]}, False)])
def test_the_sweep_excuses_an_empty_figure_only_where_the_answer_says_why(answer, healthy):
    contract = McpContract(tier="admin", expect_keys=["total"], expect_types={"total": int})
    body = {"result": {"content": [{"type": "text", "text": json.dumps(answer)}]}}
    ok, why = F._evaluate_contract({"name": "theprotocol_getX"}, contract, True, "200", body,
                                   McpFixtureBag(sentinel_did="did:theprotocol:x", sentinel_jwt="x"),
                                   has_explicit_contract=True)
    assert ok is healthy, why


def test_the_route_the_administrator_reads_exist():
    from agentvault_registry.routers import developers
    paths = {r.path for r in developers.router.routes if "GET" in getattr(r, "methods", set())}
    assert ops.ME_ROUTE == "/api/v1" + next(p for p in paths if p.endswith("/developers/me"))


@pytest.mark.parametrize("body, raises", [
    ({"content": [{"type": "text", "text": "Error: Grafana credentials not configured: set GRAFANA_ADMIN_PASS"}]}, True),
    ({"content": [{"type": "text", "text": '{"status_code": 200, "response": []}'}]}, False)])
def test_an_unconfigured_grafana_is_not_measured(body, raises):
    read = BY_TOOL["adminGrafanaQuery"]

    class Bag:
        developer_jwt = "j"

        async def rpc_admin(self, tool, args, jwt=None, timeout=30):
            return True, body, "200"

    class Ctx:
        bag = Bag()

    if raises:
        with pytest.raises(reads.NoSource):
            asyncio.run(read.second(Ctx()))
    else:
        assert asyncio.run(read.second(Ctx())) is None


def test_a_category_with_endpoints_and_no_bucket_is_red_and_an_empty_one_is_not():
    check = BY_TOOL["getApiTestBucketClassification"]
    answer = {"total_categories": 1, "buckets": {"read_only": ["a"]}}
    seen = {"all": ["a", "b", "empty"], "listing": ["a", "b"]}
    assert "differ in 1" in check.compare(answer, seen, seen)
    assert check.compare(answer, seen, {"all": ["a", "empty"], "listing": ["a"]}) is None
    assert "differ in 1" in check.compare(answer, seen, {"all": ["empty"], "listing": []})


@pytest.mark.parametrize("series, healthy", [((2.0, 1.0), True), ((3.0, 1.0), False), ((2.0, 2.0), False), ((None, None), True)])
def test_the_metrics_row_holds_the_targets_to_prometheus_own_up_series(series, healthy):
    answer = CASES["getPrometheusMetrics"][0]
    found = BY_TOOL["getPrometheusMetrics"].compare(answer, None, series)
    assert (found is None) is healthy, found


def test_the_metrics_tool_answers_what_its_route_answers(monkeypatch):
    """V0689's pair proof: the tool counted the newlines of the route's one line of JSON as metric lines (0)."""
    from agentvault_registry.mcp import tools_admin
    route = {"timestamp": "t", "targets": [{"job": "registry", "health": "up"}], "alerts": [], "alerts_readable": True,
             "summary": {"total_targets": 1, "up_count": 1, "down_count": 0, "firing_alerts": 0, "pending_alerts": 0}}
    asked = []

    class Answer:
        status_code, headers, text = 200, {"content-type": "application/json"}, json.dumps(route)

        def json(self):
            return route

    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, **k):
            asked.append(url)
            return Answer()

    monkeypatch.setattr(tools_admin.httpx, "AsyncClient", Client)
    monkeypatch.setattr(tools_admin, "require_admin_auth", lambda auth: None)
    monkeypatch.setattr(tools_admin, "_get_effective_jwt", lambda auth: "j")
    got = asyncio.run(tools_admin.get_prometheus_metrics(SimpleNamespace()))
    assert asked and asked[0].endswith("/api/v1/admin/prometheus-metrics")
    assert got.get("summary") == route["summary"] and got.get("targets") == route["targets"], got
    assert "metric_count_lines" not in got
    assert reads.fields_problem(got, BY_TOOL["getPrometheusMetrics"].fields) is None



# 90-MV: the sandbox credentials' agent is held to the database. On V0690's pair the row compared it with the flow values,
# another store (every flow rewrites it), and went red with nothing wrong.
CREDS = CASES["getApiTestSandboxCredentials"][0]


def test_the_credentials_agent_missing_from_the_database_is_red_and_an_unread_lookup_is_not_judged():
    check = BY_TOOL["getApiTestSandboxCredentials"]
    assert check.lookup is ops._named_agent and check.second is None
    found = check.compare(CREDS, None, 0)
    assert found == "the agent it names is not in the database"
    assert isinstance(check.compare(CREDS, None, None), reads.Idle)
    not_yet = put("agent.did", "not yet bootstrapped")(CREDS)
    assert check.compare(not_yet, None, 0) is None, "credentials that name no agent yet claim none"


def test_the_named_agent_is_counted_by_its_whole_did():
    asked = []

    class Ctx:
        async def count(self, sql, **params):
            asked.append((sql, params))
            return 1

    assert asyncio.run(ops._named_agent(Ctx(), CREDS)) == 1
    assert asked == [("SELECT count(*) FROM agents WHERE did = :did", {"did": "did:theprotocol:a"})]
    asked.clear()
    assert asyncio.run(ops._named_agent(Ctx(), put("agent.did", "not yet bootstrapped")(CREDS))) is None and asked == []
