"""89-MT2: the 50 admin reads held to their fields and a second source (api_tests/contracts/earned_ad_reads*.py).

Every read has one right answer and one wrong one here: the right one passes (or says why nothing was compared) and the
wrong one turns red. A read without both fails this file, so none enters the table unproven.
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
from agentvault_registry.api_tests.contracts import earned_ad_reads_net as net
from agentvault_registry.api_tests.contracts.mcp_contracts import MCP_CONTRACTS

ALL = reads.MONEY + reads.ACCOUNTS + net.FEDERATION + net.WORKERS + net.EVENTS
BY_TOOL = {r.tool: r for r in ALL}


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


IDLE = "idle"        # the right answer compares nothing and says why
T = "did:theprotocol:treasury"
FLAG = "did:theprotocol:mine"

# tool: (the right answer, before, after, the lie, what the right answer gives)
CASES = {
    "getAdminSimulationSupplyAudit": (
        {"A": {"delta": 0.0, "status": "OK", "total_issued": "100.0", "total_circulating": 90}},
        {"tokens_issued": "100.0", "delta": "0"}, {"tokens_issued": "100.0", "delta": "0"}, put("A.total_issued", 7), None),
    "getEventStoreBalances": (
        {"agents": [{"agent_did": T + "@teg-layer", "liquid_balance": "500"},
                    {"agent_did": T + "@teg-other", "liquid_balance": "1"}], "total_agents": 2, "total_liquid": 501.0},
        {"treasury_did": T, "balance": "500"}, {"treasury_did": T, "balance": "500"},
        put("agents.0.liquid_balance", "499"), None),
    "getTreasuryAggregate": (
        {"supply_audit": {"delta": 0}, "treasury": {"balance": "500", "treasury_did": T}},
        {T + "@teg-layer": "500", T + "@teg-other": "1"}, {T + "@teg-layer": "501", T + "@teg-other": "1"},
        put("treasury.balance", "700"), None),
    "getBridgeAggregate": (
        {"period": "7d", "async": {"total": 3, "status_counts": {"settled": 2, "refunded": 1}}},
        3, 3, put("async.total", 9), None),
    "getPayoutFundingPolicy": (
        {"policy": {"default": "fees"}, "default_waterfall": ["fees", "treasury"], "valid_sources": ["fees", "treasury"]},
        None, None, put("default_waterfall", ["mint"]), IDLE),
    "getAdminFiatPricing": (
        {"active": {"version": 4}, "history": [], "fallback_in_use": False}, 4, 4, put("active.version", 3), None),
    "getAdminFiatPurchases": ({"total": 2, "rows": [{}, {}], "limit": 50}, 2, 2, put("total", 1), None),
    "getAdminFiatStats": (
        {"window_days": 30, "completed_count": 2, "pending_count": 0, "total_eur": "20.00"},
        2, 2, put("completed_count", 5), None),
    "getSupplyAuditorStatus": (
        {"summary": {"registries_reporting": 1, "live_delta": 0.0}, "per_registry": [{}]},
        0.0, 0.0, put("summary.live_delta", 3.5), None),
    "getSupplyAuditorEvents": ({"events": [{}], "total_returned": 1}, 1, 1, put("total_returned", 0), None),
    "getEnforcementPending": ({"items": [{}], "total": 1, "per_page": 20}, 1, 1, put("items", []), None),
    "getEnforcementPolicy": ({"version": 3, "is_active": True}, 3, 3, put("version", 2), None),
    "getEnforcementPolicyDefaults": (
        {"dispute_escalation": {"levels": [1]}, "staking_rewards": {}},
        ["dispute_escalation"], ["dispute_escalation"], put("dispute_escalation.levels", []), None),
    "getAdminAgents": ({"agents": [{}, {}], "total": 2, "limit": 50, "offset": 0}, 2, 2, put("total", 40), None),
    "getAdminDevelopers": ({"developers": [{}], "total": 1, "limit": 50, "offset": 0}, 1, 1, put("developers", []), None),
    "getAdminAgentOrphans": (
        {"agents": [{"creator_developer_deleted": True}], "total": 1, "limit": 50, "offset": 0},
        1, 1, put("agents.0.creator_developer_deleted", False), None),
    "getAdminFlags": (
        {"count": 1, "by_type": {}, "flags": [{"agent_did": FLAG}]},
        {"n": 1, "mine": FLAG}, {"n": 1, "mine": FLAG}, put("flags.0.agent_did", "did:theprotocol:other"), None),
    "listIronhandIdentities": (
        {"summary": {"db_enrolled": 4, "db_revoked": 1}},
        {"enrolled": 4, "revoked": 1}, {"enrolled": 4, "revoked": 1}, put("summary.db_enrolled", 9), None),
    "getAdminAuditLogs": (
        {"count": 1, "items": [{"id": "a1", "action": "login"}]},
        {"id": "a1", "action": "login"}, {"id": "a1", "action": "login"}, put("items.0.action", "logout"), None),
    "getAdmissionStatus": (
        {"admission_id": "7", "peer_registry_id": 2, "federation_status": "federated", "policy_hash": "h"},
        {"id": "7", "state": "federated", "hash": "h"}, {"id": "7", "state": "federated", "hash": "h"},
        put("federation_status", "quarantined"), None),
    "getFederationSyncStatus": (
        {"summary": {"total_peers": 3, "active_peers": 2}, "per_peer": []},
        {"total": 3, "active": 2}, {"total": 3, "active": 2}, put("summary.active_peers", 3), None),
    "getFederationSyncPeers": (
        {"peers": [{}, {}], "total_returned": 2}, {"total": 2}, {"total": 2}, put("peers", [{}]), None),
    "getFederationTopologyOverview": (
        {"frames": [{}], "direct_peers": [{}], "discovered": [], "cloud_operators": [], "summary": {"total_peers": 2}},
        {"active": 2}, {"active": 2}, put("direct_peers", []), None),
    "getFederationLocalEvents": (
        {"registry": "r", "aggregate_ids": ["registry:self"], "events": [{}], "count": 1},
        None, 1, put("events", []), None),
    "getFederationComplianceOverview": (
        {"mode": "dry_run", "effective_enforcement": False, "enforcement_env_flag": True},
        {"mode": "dry_run", "effective_enforcement": False, "enforcement_env_flag": True},
        {"mode": "dry_run", "effective_enforcement": False, "enforcement_env_flag": True}, put("mode", "off"), None),
    "getFederationComplianceEnforcementMode": (
        {"mode": "off", "effective_enforcement": False}, "off", "off", put("mode", "enforce"), None),
    "getFederationComplianceDrifts": (
        {"total": 1, "drifts": [{"id": "e1"}], "by_type": {}},
        None, {"status": 200, "type": "FederationStateDriftDetected"}, put("error", "the event store answered 500"), None),
    "getFederationComplianceEvents": (
        {"total": 1, "events": [{"id": "e2", "event_type": "CompliancePollCycleCompleted"}]},
        None, {"status": 200, "type": "CompliancePollCycleCompleted"},
        put("events.0.event_type", "RegistryBlacklisted"), None),
    "getAdminFederationPolicyCompliance": (
        {"policy_hash": "h1", "policy_version": 2, "policy_source": "amended"}, "sha256:h1", "sha256:h1",
        put("policy_hash", "h2"), None),
    "getAdminFederationSelfHealth": (
        {"federation_status": "self", "economic_health": {"active_agents": 5}},
        5, 5, put("economic_health.active_agents", 50), None),
    "getPendingPeerRegistries": (
        {"items": [{}], "pagination": {"total_items": 1, "limit": 100}}, 1, 1, put("items", []), None),
    "listQuarantinedRegistries": (
        {"quarantined_count": 1, "registries": [{}]}, 1, 1, put("registries", []), None),
    "getAdminWorkersStatus": (
        {"workers": [{"name": "broadcast_scheduler", "has_leader": True}], "summary": {"total": 1, "with_leader": 1}},
        {"is_leader_now": True, "worker_id": "broadcast_scheduler"},
        {"is_leader_now": True, "worker_id": "broadcast_scheduler"}, put("workers.0.name", "another"), None),
    "getSystemResources": (
        {"cpu": {"count": 8}, "memory": {"total": 1000, "used": 400}}, 1000.0, 1000.0, put("memory.total", 2000), None),
    "getSagaTimeoutStatus": (
        {"summary": {"settlement_cycles_24h": 10, "cross_frame_cycles_24h": 0}, "per_registry": [{}]},
        {"has_leader": True}, {"has_leader": True}, put("summary.settlement_cycles_24h", 0), None),
    "getCrossTegSweeperStatus": (
        {"summary": {"teg_count": 1}, "per_op": [{"op_slug": "opa"}]}, ["opa"], ["opa"],
        put("per_op.0.op_slug", "stranger"), None),
    "getCollusionStatus": ({"summary": {"lifetime_rings": 2}, "per_registry": []}, 2, 2,
                           put("summary.lifetime_rings", 0), None),
    "getCollusionRings": (
        {"rings": [{"flagged_agent_did": FLAG}], "total_returned": 1, "filters_applied": {"limit": 50}},
        {"n": 1, "mine": FLAG}, {"n": 1, "mine": FLAG}, put("rings.0.flagged_agent_did", "did:x"), None),
    "getAgentCardPullsyncStatus": (
        {"worker_snapshot": {"registry_id": "eu"}, "summary": {}}, "eu", "eu", put("worker_snapshot.registry_id", "x"), None),
    "getBroadcastSchedulerStatus": (
        {"worker_id": "broadcast_scheduler", "registry_id": "eu", "is_leader_now": False}, "eu", "eu",
        put("registry_id", "x"), None),
    "getAgentCardDriftList": ({"items": [{"agent_did": FLAG}], "count": 1}, None, 1, put("count", 3), None),
    "getEventStoreStats": (
        {"total_events": 100, "unique_agents": 2, "event_counts": {"a": 60, "b": 41}}, 100, 101,
        put("total_events", 0), None),
    "getEventStoreRecent": ({"events": [{"type": "t", "event": {"id": "e"}}], "total": 1}, None, 200,
                            put("total", 4), None),
    "getEventEmissionPolicies": ({"policies": [{}], "total": 1}, 1, 1, put("policies", []), None),
    "supportListTickets": ({"tickets": [{}] * 50, "total": 50}, 80, 80, put("total", 2), None),
    "getInviteCodes": ({"invite_codes": [{}] * 100, "count": 100, "offset": 0, "more": True}, 188, 188,
                       put("invite_codes", [{}]), None),
    "listAdminBundlesReports": (
        {"reports": [{"bundle_id": "b"}], "summary": {"total": 1}, "limit": 50},
        {"n": 1, "mine": "b"}, {"n": 1, "mine": "b"}, put("reports.0.bundle_id", "other"), None),
    "getAdminBroadcastsOverview": (
        {"total": 3, "active": 2, "retracted": 1}, {"total": 3, "active": 2}, {"total": 3, "active": 2},
        put("retracted", 0), None),
    "getRecentWebhookDeliveries": (
        {"count": 1, "deliveries": [{"id": 4, "event_type": "x"}]}, None, {"type": "x"},
        put("deliveries.0.event_type", "y"), None),
    "getWebhookAggregate": (
        {"webhooks": {"total": 3, "active": 2}, "deliveries_in_window": {}},
        {"total": 3, "active": 2}, {"total": 3, "active": 2}, put("webhooks.active", 3), None),
}


def test_every_read_has_a_right_and_a_wrong_answer():
    assert len(ALL) == 50 and len(BY_TOOL) == 50
    assert set(CASES) == set(BY_TOOL)


def test_the_right_answer_has_the_named_fields_and_agrees():
    for tool, (answer, before, after, _lie, gives) in CASES.items():
        read = BY_TOOL[tool]
        assert reads.fields_problem(answer, read.fields) is None, tool
        found = read.compare(answer, before, after)
        if gives == IDLE:
            assert isinstance(found, reads.Idle), (tool, found)
        else:
            assert found is None, (tool, found)


@pytest.mark.parametrize("tool", sorted(CASES))
def test_a_wrong_answer_turns_the_check_red(tool):
    answer, before, after, lie, _gives = CASES[tool]
    found = BY_TOOL[tool].compare(lie(answer), before, after)
    assert found and not isinstance(found, reads.Idle), found


@pytest.mark.parametrize("said,view", [(3.5, "0"), (0.0, "-3.5"), (0.0, "0.001")])
def test_a_supply_delta_that_is_not_the_treasury_views_is_red(said, view):
    """The delta is the number everybody acts on: it is compared by itself, whichever of the two says 0."""
    answer, before, after, _lie, _gives = CASES["getAdminSimulationSupplyAudit"]
    found = BY_TOOL["getAdminSimulationSupplyAudit"].compare(put("A.delta", said)(answer), before,
                                                            {**after, "delta": view})
    assert found and "the supply delta reads" in found, found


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


def test_an_empty_list_is_idle_only_where_the_second_source_is_empty_too():
    assert isinstance(net.c_quarantined({"quarantined_count": 0, "registries": []}, 0, 0), reads.Idle)
    assert not isinstance(net.c_quarantined({"quarantined_count": 0, "registries": []}, 2, 2), reads.Idle)
    empty = {"events": [], "total_returned": 0}
    assert isinstance(reads.c_auditor_events(empty, 0, 0), reads.Idle)
    assert "breach" in reads.c_auditor_events(empty, 1, 1)
    assert "Prometheus" in net.c_saga({"per_registry": [], "summary": {}}, {}, {})


def test_every_read_has_a_contract_that_names_its_fields():
    for read in ALL:
        contract = MCP_CONTRACTS["theprotocol_" + read.tool]
        assert contract.override_coverage_fan is True, read.tool
        if read.contract:
            assert contract.expect_keys == sorted({p.split(".")[0] for p in read.fields}), read.tool
            assert contract.excerpt_shape_only is read.personal, read.tool
        else:
            assert contract.expect_status == "error_4xx" and contract.success_path_unmeasured, read.tool


# ── the runner ──────────────────────────────────────────────────────────────────────────────────────────────────────


class Target:
    """A registry the lifecycles can run against: the admin bridge's calls, one database and the sandbox statement."""

    def __init__(self, answers, rows, environment="sandbox"):
        self.answers, self.rows, self.environment = answers, rows, environment
        self.calls, self.writes = [], []

    async def rpc(self, tool, args, jwt=None, timeout=30):
        self.calls.append(tool)
        if tool == "theprotocol_getPublicRegistryConfig":
            return True, {"environment": self.environment}, "200"
        return True, self.answers.get(tool[len("theprotocol_"):], {}), "200"

    async def db(self, sql, params, write=False):
        if write:
            self.writes.append(sql.split()[0])
            return 1, None
        for needle, value in self.rows.items():
            if needle in sql:
                return (value(self) if callable(value) else value), None
        return None, None

    def bag(self):
        return SimpleNamespace(developer_jwt="j", rpc_admin=self.rpc, target_db=self.db)


def parse(body):
    return body


def run(target, table, monkeypatch=None):
    outcomes = {}
    asyncio.run(reads.run_reads(table, target.rpc, parse, target.bag(), outcomes))
    return outcomes


def row(outcomes, tool):
    return outcomes["admin_effect: " + tool]


def test_the_runner_passes_an_agreeing_answer_and_fails_a_disagreeing_one():
    table = (BY_TOOL["getEnforcementPolicy"],)
    good = Target({"getEnforcementPolicy": {"version": 3, "is_active": True}}, {"registry_enforcement_policies": 3})
    assert row(run(good, table), "getEnforcementPolicy")["healthy"] is True
    bad = Target({"getEnforcementPolicy": {"version": 2, "is_active": True}}, {"registry_enforcement_policies": 3})
    r = row(run(bad, table), "getEnforcementPolicy")
    assert r["healthy"] is False and "version reads 2" in r["fail_reason"] and "database" in r["fail_reason"]


def test_the_runner_says_not_measured_when_there_is_no_second_source():
    target = Target({"getAdmissionStatus": {}}, {})
    r = row(run(target, (BY_TOOL["getAdmissionStatus"],)), "getAdmissionStatus")
    assert r["healthy"] is False and "NOT MEASURED" in r["skip_reason"] and "admitted" in r["skip_reason"]
    assert "theprotocol_getAdmissionStatus" not in target.calls


def test_the_run_record_keeps_only_the_shape_of_a_personal_read():
    answer = {"developers": [{"email": "a@b.c"}], "total": 1, "limit": 50, "offset": 0}
    target = Target({"getAdminDevelopers": answer}, {"FROM developers": 1})
    r = row(run(target, (BY_TOOL["getAdminDevelopers"],)), "getAdminDevelopers")
    assert r["healthy"] is True and "a@b.c" not in json.dumps(r["result_excerpt"])


def test_a_subject_is_written_only_on_a_sandbox_and_removed_again(monkeypatch):
    async def mine(self):
        return FLAG

    monkeypatch.setattr(reads.Ctx, "agent_of_our_own", mine)
    flags = {"count": 1, "by_type": {}, "flags": [{"agent_did": FLAG}]}
    rows = {"FROM agent_flags": lambda t: 1 if "INSERT" in t.writes else 0}
    elsewhere = Target({"getAdminFlags": flags}, rows, environment="production")
    r = row(run(elsewhere, (BY_TOOL["getAdminFlags"],)), "getAdminFlags")
    assert elsewhere.writes == [] and "sandbox" in r["skip_reason"]
    here = Target({"getAdminFlags": flags}, rows)
    assert row(run(here, (BY_TOOL["getAdminFlags"],)), "getAdminFlags")["healthy"] is True
    assert here.writes == ["DELETE", "INSERT", "DELETE"]     # an earlier run's leftover, the subject, its removal


def test_every_statement_binds_for_an_operators_database():
    """A cloud operator's database is reached through psql with the values written into the text (_bind_sql), which
    refuses forms text() would read differently: every statement of the two modules must pass it."""
    from agentvault_registry.api_tests.categories.flow_mcp_lifecycle.test_flow_mcp_lifecycle import _bind_sql

    found = []
    for module in (reads, net):
        for node in ast.walk(ast.parse(inspect.getsource(module))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                    and node.value.startswith(("SELECT ", "INSERT ", "DELETE ")):
                found.append(node.value)
    assert len(found) >= 25, len(found)
    for sql in found:
        names = re.findall(r"(?<![:\w\\]):(\w+)", sql)
        assert ":" not in "".join(re.findall(r"'[^']*'", _bind_sql(sql, {n: "x" for n in names}))), sql


def test_a_treasury_row_under_another_ledger_alone_is_no_balance_of_this_one():
    read = BY_TOOL["getEventStoreBalances"]
    elsewhere = {"agents": [{"agent_did": T + "@teg-other", "liquid_balance": "1"}], "total_agents": 1}
    ledger = {"treasury_did": T, "balance": "500"}
    assert "for the treasury" in read.compare(elsewhere, ledger, ledger)
    exact = {"agents": [{"agent_did": T, "liquid_balance": "500"}], "total_agents": 1}
    assert read.compare(exact, ledger, ledger) is None
    assert "lists no balance" in read.compare({"agents": [], "total_agents": 0}, ledger, ledger)


def test_counts_that_are_far_from_the_estimate_are_red():
    stats = {"total_events": 100, "unique_agents": 2, "event_counts": {"a": 200}}
    assert "add up" in BY_TOOL["getEventStoreStats"].compare(stats, 100, 101)


@pytest.mark.parametrize("tool", ["getFederationComplianceEvents", "getEventStoreRecent"])
def test_a_listed_event_is_looked_for_in_its_aggregate(tool):
    row = {"id": "e2", "aggregate_id": "peer_registry:7", "event_type": "CompliancePollCycleCompleted"}
    listed = {"events": [row] if tool != "getEventStoreRecent" else [{"type": "event", "event": row}], "total": 1}
    asked = []

    class Store:
        def __init__(self, held):
            self.held = held

        async def event_store(self, path, params=None):
            asked.append((path, params))
            return self.held

    held = [{"id": "e1", "event_type": "x"}, {"id": "e2", "event_type": "CompliancePollCycleCompleted"}]
    found = asyncio.run(BY_TOOL[tool].lookup(Store(held), listed))
    assert asked[0] == ("/api/v1/events/aggregate/peer_registry:7", {"limit": 1000, "sort_order": "desc"})
    assert BY_TOOL[tool].compare(listed, None, found) is None
    missing = asyncio.run(BY_TOOL[tool].lookup(Store(held[:1]), listed))
    assert "not in the event store" in BY_TOOL[tool].compare(listed, None, missing)


# ── the treasury rows read again while the treasury moves (V0689's pair proof) ──────────────────────────────────────────


class Books:
    """A ledger and an event store whose treasury figures are scripted by the number of reads so far: `ledger(n)` and
    `store(n)`. A busy pair moves the treasury under every read, and the event store follows a few reads late."""

    def __init__(self, ledger, store):
        self.ledger, self.store, self.n = ledger, store, 0

    async def rpc(self, tool, args, jwt=None, timeout=30):
        self.n += 1
        name = tool[len("theprotocol_"):]
        if name == "getPublicRegistryConfig":
            return True, {"environment": "sandbox"}, "200"
        held = {T + "@teg-layer": str(self.store(self.n))}
        listing = {"agents": [{"agent_did": d, "liquid_balance": v} for d, v in held.items()], "total_agents": len(held),
                   "total_liquid": sum(float(v) for v in held.values())}
        if name == "adminRequest" and args["endpoint"] == reads.TREASURY_ROUTE:
            return True, {"status_code": 200, "response": {"treasury": {"treasury_did": T, "balance": str(self.ledger(self.n))}}}, "200"
        if name == "adminRequest" and args["endpoint"] == reads.BALANCES_ROUTE:
            return True, {"status_code": 200, "response": listing}, "200"
        if name == "getEventStoreBalances":
            return True, listing, "200"
        if name == "getTreasuryAggregate":
            return True, {"supply_audit": {"delta": 0}, "treasury": {"balance": str(self.ledger(self.n)), "treasury_did": T}}, "200"
        return True, {}, "200"

    def bag(self):
        return SimpleNamespace(developer_jwt="j", rpc_admin=self.rpc, target_db=None)


def _treasury_rows(books, monkeypatch):
    monkeypatch.setattr(reads, "SETTLE_PAUSE_S", 0, raising=False)
    table = (BY_TOOL["getEventStoreBalances"], BY_TOOL["getTreasuryAggregate"])
    out = run(books, table)
    return {tool: row(out, tool) for tool in ("getEventStoreBalances", "getTreasuryAggregate")}


def test_a_treasury_that_moves_under_every_read_is_not_measured(monkeypatch):
    got = _treasury_rows(Books(ledger=lambda n: 1000 + n, store=lambda n: 1000 + n - 7), monkeypatch)
    for tool, r in got.items():
        assert r["healthy"] is False and "NOT MEASURED" in (r.get("skip_reason") or ""), (tool, r)
        assert "no still moment" in r["skip_reason"], (tool, r)


def test_an_event_store_that_catches_up_while_the_treasury_stands_still_is_green(monkeypatch):
    got = _treasury_rows(Books(ledger=lambda n: 1000, store=lambda n: 990 if n < 6 else 1000), monkeypatch)
    assert {tool: r["healthy"] for tool, r in got.items()} == {"getEventStoreBalances": True, "getTreasuryAggregate": True}, got


def test_an_event_store_that_disagrees_with_a_still_treasury_is_red(monkeypatch):
    got = _treasury_rows(Books(ledger=lambda n: 1000, store=lambda n: 990), monkeypatch)
    for tool, r in got.items():
        assert r["healthy"] is False and "BUG-FIND" in (r.get("fail_reason") or ""), (tool, r)
        assert "990" in r["fail_reason"], (tool, r)


@pytest.mark.parametrize("answer, before, says", [
    ({"invite_codes": [{}] * 3, "count": 3, "offset": 0, "more": False}, 3, None),
    ({"invite_codes": [{}] * 100, "count": 100, "offset": 0, "more": True}, 100, None),
    ({"invite_codes": [{}] * 3, "count": 4, "offset": 0, "more": False}, 3, "count reads 4 and 3"),
    ({"invite_codes": [{}] * 3, "count": 3, "offset": 50, "more": False}, 3, "offset 50"),
    ({"invite_codes": [{}] * 3, "count": 3, "offset": 0, "more": True}, 3, "more reads True on a page of 3"),
    ({"invite_codes": [{}] * 100, "count": 100, "offset": 0, "more": False}, 188, "more reads False on a page of 100"),
    ({"invite_codes": [{}] * 3, "count": 3, "offset": 0, "more": False}, 5, "count reads 3"),
])
def test_the_invite_codes_page_is_read_as_one_page_not_a_total(answer, before, says):
    """90-SM C4: getInviteCodes answers count, offset and more for its one page; each must agree with the page and the rows."""
    got = net.c_invites(answer, before, before)
    if says is None:
        assert got is None, got
    else:
        assert says in str(got), got
    read = next(r for r in ALL if r.tool == "getInviteCodes")
    assert set(read.fields) == {"invite_codes", "count", "offset", "more"} and read.fields["more"] is bool
