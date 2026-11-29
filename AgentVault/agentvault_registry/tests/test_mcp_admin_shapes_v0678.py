"""V0678 78-AC (Guild gwo_ae6d0d652e9b0c828dc2f3bb): shape contracts for the admin tools the sweep judged by status alone.

78-AG's census of V0677's sweep (sbx-alpha) named 34 admin tools with no contract on their answer's shape; 78-SK made two of
them never-called. The other 32 (AC_TOOLS, written out here so the table cannot shrink unseen) each get a contract:
  - the TABLE: each has its contract (ADMIN_SHAPES), naming exactly one of: the answer's keys, its items' keys, or why it has
    no stable shape (RED before: none had any);
  - the SOURCE: each shape is the code's own. The tool's helper call is followed to the route it really reaches in the app
    (the route table, flattened), and the keys are read there: a response model's required fields, the keys every literal
    answer of the function names, or the keys of the item a list is built from. A key renamed in the code fails here;
  - the JUDGE: a list answer is held to its items' keys; a declared lack of shape is no contract gap; an object where a
    list is due, a missing item key, are named;
  - the LIFECYCLE ROWS: these tools are mostly judged by an admin lifecycle's step, which now holds them to the same shape;
    a tool outside the set is not touched.
"""
from __future__ import annotations

import ast
import asyncio
import inspect
import json
import os
import re
import textwrap

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://ci:ci@localhost:5432/ci")
os.environ.setdefault("API_KEY_SECRET", "ci-dummy-secret-0123456789abcdef")

import pytest  # noqa: E402

from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as F  # noqa: E402
from agentvault_registry.api_tests.contracts import mcp_lifecycles as L  # noqa: E402
from agentvault_registry.api_tests.contracts.mcp_contracts import (  # noqa: E402
    ADMIN_SHAPES, MCP_CONTRACTS, SHAPE_HELD_IN_LIFECYCLES, McpFixtureBag, get_contract)

AC_TOOLS = [
    "cloudOperatorSelfRestart", "federationDriftScan", "generateInviteCodes", "generateTutorialProof", "getAdminBroadcasts",
    "getAdminDeveloperActivity", "getAdminFiatFlares", "getAdminSimulationAgents", "getAllFederationPeersAdmin",
    "getCanaryIronhandSvids", "getCanaryResults", "getCombinedHealth", "getDockerStats", "getEventStoreCrossFramePeers",
    "getEventStoreFederationOperators", "getFramesSpireStatus", "getSlashOrder", "issueFrameBSimulation",
    "listAdminFrameInvitations", "listAdminOperatorApplications", "listFederationLicenses", "resetApiTestFlowValues",
    "resetApiTestSandbox", "runAttestationExpirySweep", "runAttestationScheduleCron", "searchAdminEvents", "startSimulation",
    "stopSimulation", "svidRefresh", "triggerEigentrustComputation", "triggerProjectionSnapshot", "triggerSupplyAudit"]

# where each answer's shape is read: the route's endpoint the tool reaches, and how. "returns" and "items" may name another
# function the endpoint delegates to (module path under agentvault_registry).
SOURCES = {
    "cloudOperatorSelfRestart": ("routers.cloud_operators.cloud_operator_self_restart", "returns", None),
    "federationDriftScan": ("routers.federation_admission.trigger_drift_scan", "returns", None),
    "generateInviteCodes": ("routers.admin_invite_codes.generate_codes", "model", None),
    "generateTutorialProof": ("routers.admin_tutorial.generate_zkp_proof", "returns", None),
    "getAdminBroadcasts": ("routers.admin_broadcast.list_broadcasts", "model", None),
    "getAdminDeveloperActivity": ("routers.admin_developers.get_developer_activity", "unstable", None),
    "getAdminFiatFlares": ("routers.fiat_onramp.admin_list_flares", "items", None),
    "getAdminSimulationAgents": ("routers.admin_simulation.get_simulation_agents", "returns", None),
    "getAllFederationPeersAdmin": ("routers.admin_federation.list_all_peer_registries", "model", None),
    "getCanaryIronhandSvids": ("routers.canary_ironhand_admin.get_svids", "returns", None),
    "getCanaryResults": ("routers.admin_canary.canary_results", "items", None),
    "getCombinedHealth": ("routers.admin_health.get_combined_health", "returns", None),
    "getDockerStats": ("routers.admin_health.get_docker_stats", "returns", "routers.admin_health._collect_docker_stats_sync"),
    "getEventStoreCrossFramePeers": ("routers.frame_invitations.proxy_list_cross_frame_peers", "returns", None),
    "getEventStoreFederationOperators": ("routers.frame_invitations.proxy_list_federation_operators", "returns", None),
    "getFramesSpireStatus": ("routers.frame_invitations.spire_trust_bundle_status", "returns", None),
    "getSlashOrder": ("routers.enforcement_admin.get_policy_section", "returns", None),
    "issueFrameBSimulation": ("routers.admin_simulation.mint_frame_b", "unstable", None),
    "listAdminFrameInvitations": ("routers.frame_invitations.list_frame_invitations", "returns", None),
    "listAdminOperatorApplications": ("routers.operator_applications.list_operator_applications", "returns", None),
    "listFederationLicenses": ("routers.federation_licenses.list_federation_licenses", "model", None),
    "resetApiTestFlowValues": ("routers.admin_api_test.reset_flow_values", "returns", None),
    "resetApiTestSandbox": ("routers.admin_api_test.reset_sandbox", "unstable", None),
    "runAttestationExpirySweep": ("routers.attestations.admin_run_expiry_sweep", "returns", None),
    "runAttestationScheduleCron": ("routers.attestations.admin_run_schedule_cron", "returns", None),
    "searchAdminEvents": ("routers.admin_health.get_events_search", "returns", None),
    "startSimulation": ("routers.admin_simulation.start_simulation", "returns", None),
    "stopSimulation": ("routers.admin_simulation.stop_simulation", "returns", None),
    "svidRefresh": ("routers.admin_health.admin_svid_refresh", "returns", None),
    "triggerEigentrustComputation": ("routers.reputation_trust.trigger_computation", "model", None),
    "triggerProjectionSnapshot": (None, "unstable", None),          # the tool posts to the event store itself, not a route here
    "triggerSupplyAudit": ("routers.admin_simulation.get_supply_audit", "unstable", None),
}
HELPERS = {"_admin_get": "GET", "_admin_post": "POST", "_admin_put": "PUT", "_admin_patch": "PATCH", "_admin_delete": "DELETE"}


def _name(t):
    return "theprotocol_" + t


def test_every_tool_has_its_shape_contract_naming_exactly_one_kind():
    assert sorted(SOURCES) == sorted(AC_TOOLS) and len(AC_TOOLS) == 32
    for t in AC_TOOLS:
        c = MCP_CONTRACTS.get(_name(t))
        assert c is not None, f"{t}: no contract"
        assert c is ADMIN_SHAPES[_name(t)] and c.tier == "admin" and c.expect_status == "success" and not c.skip_reason
        kinds = [bool(c.expect_keys), bool(c.expect_item_keys), bool(c.no_stable_shape)]
        assert kinds.count(True) == 1, f"{t}: one of keys, item keys or a reason, got {kinds}"
    assert SHAPE_HELD_IN_LIFECYCLES == frozenset(_name(t) for t in AC_TOOLS)


# ── the source ────────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def routes():
    from fastapi.routing import APIRoute
    from starlette.routing import compile_path

    from agentvault_registry.main import app

    def flatten(rs, prefix=""):
        out = []
        for r in rs:
            if isinstance(r, APIRoute):
                out.append((compile_path(prefix + r.path)[0], r))
            elif type(r).__name__ == "_IncludedRouter":
                out += flatten(r.original_router.routes, prefix + (r.include_context.prefix or ""))
        return out
    return flatten(app.routes)


def _calls_of(tool):
    from agentvault_registry.mcp import server_admin, tools_admin
    fn = server_admin.ADMIN_TOOL_DISPATCH[_name(tool)]
    consts = {k: v for k, v in vars(tools_admin).items() if isinstance(v, str)}
    out = []
    for n in ast.walk(ast.parse(textwrap.dedent(inspect.getsource(fn)))):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in HELPERS and len(n.args) >= 2:
            a = n.args[1]
            if isinstance(a, ast.Constant):
                p = a.value
            elif isinstance(a, ast.JoinedStr):
                p = "".join(v.value if isinstance(v, ast.Constant) else "X" for v in a.values)
            elif isinstance(a, ast.Name):
                p = consts.get(a.id)
            else:
                p = None
            out.append((HELPERS[n.func.id], p))
    return out


def _function(dotted):
    import importlib
    mod, _, name = dotted.rpartition(".")
    return getattr(importlib.import_module("agentvault_registry." + mod), name)


def _literal_dicts(fn):
    """Every dict literal the function answers with: a `return {...}`, or the dict of a `return x or {...}`."""
    tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
    out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Return) and n.value is not None:
            v = n.value
            if isinstance(v, ast.BoolOp):
                v = next((x for x in v.values if isinstance(x, ast.Dict)), None)
            if isinstance(v, ast.Dict):
                out.append([k.value for k in v.keys if isinstance(k, ast.Constant)])
    return out


def _item_dicts(fn):
    """The keys of the item a list answer is built from: a dict appended to it, or the element of a list comprehension."""
    tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
    out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "append" and n.args \
                and isinstance(n.args[0], ast.Dict):
            out.append([k.value for k in n.args[0].keys if isinstance(k, ast.Constant)])
        elif isinstance(n, ast.ListComp) and isinstance(n.elt, ast.Dict):
            out.append([k.value for k in n.elt.keys if isinstance(k, ast.Constant)])
    return out


@pytest.mark.parametrize("tool", AC_TOOLS)
def test_each_shape_is_read_from_the_route_the_tool_reaches(tool, routes):
    endpoint, kind, via = SOURCES[tool]
    c = MCP_CONTRACTS[_name(tool)]
    if endpoint is None:
        assert kind == "unstable" and c.no_stable_shape and _calls_of(tool) == [], "the tool reaches no route of this registry"
        return
    calls = _calls_of(tool)
    assert calls, f"{tool}: no helper call found"
    method, path = calls[0]
    concrete = re.sub(r"\{[^}]*\}", "X", path.split("?")[0])
    hit = next((r for rx, r in routes if method in r.methods and rx.match(concrete)), None)
    assert hit is not None, f"{tool}: {method} {path} reaches no route"
    assert f"{hit.endpoint.__module__}.{hit.endpoint.__name__}" == "agentvault_registry." + endpoint, \
        f"{tool} reaches {hit.endpoint.__module__}.{hit.endpoint.__name__}, not {endpoint}"
    if kind == "unstable":
        assert c.no_stable_shape and len(c.no_stable_shape) > 20
        return
    if kind == "model":
        m = hit.response_model
        item = getattr(m, "__args__", (None,))[0] if getattr(m, "__origin__", None) in (list, tuple) else None
        model = item or m
        required = [k for k, f in model.model_fields.items() if f.is_required()]
        assert (c.expect_item_keys if item else c.expect_keys) == required, f"{tool}: the model's required fields"
        return
    fn = _function(via or endpoint)
    if kind == "returns":
        dicts = _literal_dicts(fn)
        assert dicts, f"{tool}: no literal answer in {via or endpoint}"
        common = [k for k in dicts[0] if all(k in d for d in dicts)]
        assert c.expect_keys == common, f"{tool}: the keys every literal answer names are {common}"
    else:
        items = _item_dicts(fn)
        assert len(items) == 1, f"{tool}: one item shape in {endpoint}"
        assert set(c.expect_item_keys) <= set(items[0]) and c.expect_item_keys == items[0][:len(c.expect_item_keys)]


# ── the judge ─────────────────────────────────────────────────────────────────────────────────────────────────────────────

_BAG = McpFixtureBag(sentinel_did="did:theprotocol:test", sentinel_jwt="x")


def _judge(tool, body):
    answer = {"result": {"content": [{"type": "text", "text": json.dumps(body)}]}}
    return F._evaluate_contract({"name": _name(tool)}, get_contract(_name(tool)), True, "200", answer, _BAG,
                                has_explicit_contract=True)


def test_the_judge_holds_a_list_to_its_items_keys():
    item = {k: 1 for k in MCP_CONTRACTS[_name("getAdminBroadcasts")].expect_item_keys}
    assert _judge("getAdminBroadcasts", [item, item]) == (True, None)
    assert _judge("getAdminBroadcasts", []) == (True, None), "an empty list holds no item to miss a key"
    ok, why = _judge("getAdminBroadcasts", [item, {k: v for k, v in item.items() if k != "title"}])
    assert ok is False and "missing item keys" in why and "title" in why and "item 1" in why
    ok, why = _judge("getAdminBroadcasts", {"items": [item]})
    assert ok is False and "expected a list" in why


def test_a_declared_lack_of_shape_is_no_contract_gap():
    assert _judge("triggerSupplyAudit", {"eu": {"delta": 0, "status": "OK"}}) == (True, None)


def test_an_object_answer_is_held_to_its_keys():
    keys = MCP_CONTRACTS[_name("getCombinedHealth")].expect_keys
    assert _judge("getCombinedHealth", {k: 1 for k in keys}) == (True, None)
    ok, why = _judge("getCombinedHealth", {k: 1 for k in keys if k != "summary"})
    assert ok is False and "summary" in why


# ── the lifecycle rows ────────────────────────────────────────────────────────────────────────────────────────────────────

def _rpc(answer):
    async def rpc(tool, args, jwt="", timeout=15):
        return True, {"result": answer}, "200"
    return rpc


def _parse(body):
    return (body or {}).get("result") or {}


@pytest.mark.parametrize("answer,healthy", [({"svids": [], "count": 0}, True), ({"svids": []}, False)], ids=["whole", "a-key-short"])
def test_a_lifecycle_step_holds_a_held_tool_to_its_shape(answer, healthy):
    rows = {}
    asyncio.run(L._exec_step(_rpc(answer), _parse, _name("getCanaryIronhandSvids"), "admin", {}, "dev", rows))
    row = rows[_name("getCanaryIronhandSvids")]
    assert row["healthy"] is healthy
    if not healthy:
        assert "missing keys" in row["fail_reason"] and "count" in row["fail_reason"]


def test_a_lifecycle_step_leaves_a_tool_outside_the_set_alone():
    rows = {}
    asyncio.run(L._exec_step(_rpc({"whatever": 1}), _parse, "theprotocol_getAdminDashboard", "admin", {}, "dev", rows))
    assert rows["theprotocol_getAdminDashboard"]["healthy"] is True
