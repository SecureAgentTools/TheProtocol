"""V0688 87-FU point 26: the simulation's balance check says plainly that this registry cannot run it, and the MCP tester expects that by name.

`theprotocol_getAdminSimulationAgents` was red every night on the sandbox: 503 "Failed to create container: {}". The route starts a host-network
container through the docker socket (`_run_host_script`); a registry that holds no docker socket could never have anything to call, and what it
answered was a docker error printed as `{}`. Nor could it
answer if it had one: the script it starts reads the retired network's credentials file and its fixed ports. So the route now refuses FIRST, in
one sentence (admin_simulation.BALANCE_CHECK_NO_SOCKET); the admin simulation status says which state a node is in (`balance_check`: served |
no_docker_socket), and the PUBLIC configuration says nothing of it; the tester takes the state from that admin read (mcp_switches.ADMIN_READS) and holds
the tool to the refusal only where it says no_docker_socket (mcp_switches.SIM_BALANCE_CHECK_NO_SOCKET) and to its answer everywhere else. A 2xx on a node that says no_docker_socket is a finding, and so is any other
503 (a docker error where a socket is held is a real failure, never the documented refusal).
    python3 -m pytest agentvault_registry/tests/test_sim_balance_check_v0688_fu.py -q
"""
from __future__ import annotations

import asyncio
import inspect

import pytest
from fastapi import HTTPException

from agentvault_registry.api_tests.contracts import mcp_contracts as C
from agentvault_registry.api_tests.contracts import mcp_lifecycles as L
from agentvault_registry.api_tests.contracts import mcp_switches as M
from agentvault_registry.routers import admin_simulation as S

TOOL = "theprotocol_getAdminSimulationAgents"
# what the route answered on a registry without a socket until now: a docker error printed as {}
OLD_TEXT = ("Error: HTTP 503: Simulation balance-check unavailable on this node (host-script/sim subsystem not provisioned — e.g. a "
            "consumer cloud-op): Failed to create container: {}")
NEW_TEXT = "Error: HTTP 503: " + S.BALANCE_CHECK_NO_SOCKET
SHAPE = {"registries": [], "total_agents": 0, "total_funded": 0, "total_balance": 0, "cached": False}
NO_SOCKET = {"simulation_balance_check": "no_docker_socket"}


def _in(config, fn):
    async def go():
        M.use_target(config)
        return await fn()
    return asyncio.run(go())


async def _a(v):
    return v


# ── the node: what it reports, and what the route does about it ───────────────────────────────────────────
@pytest.fixture
def state(monkeypatch, tmp_path):
    """balance_check_state() under a chosen console switch and a socket path that exists (a file) or does not."""
    def set_(enabled, socket):
        if enabled is None:
            monkeypatch.delenv("ADMIN_SIMULATION_ENABLED", raising=False)
        else:
            monkeypatch.setenv("ADMIN_SIMULATION_ENABLED", enabled)
        sock = tmp_path / "docker.sock"
        if socket:
            sock.write_text("")
        monkeypatch.setattr(S, "DOCKER_SOCKET", str(sock))
        return sock
    return set_


@pytest.mark.parametrize("enabled,socket,want", [
    (None, False, "off"), ("false", True, "off"), ("true", False, "no_docker_socket"), ("1", False, "no_docker_socket"),
    ("true", True, "served"), ("YES", True, "served"),
])
def test_the_state_follows_the_console_switch_and_the_socket(state, enabled, socket, want):
    state(enabled, socket)
    assert S.balance_check_state() == want


def _public_config(monkeypatch):
    from agentvault_registry import main as MAIN
    from agentvault_registry.core import federation_view as fv

    async def no_manifest():
        return None
    monkeypatch.setattr(fv, "manifest_now", no_manifest)
    route = next(r for r in MAIN.app.routes if getattr(r, "path", "") == "/api/v1/public/registry-config")
    return lambda: asyncio.run(route.endpoint())


def test_the_public_config_does_not_carry_it_in_any_state(state, monkeypatch):
    cfg = _public_config(monkeypatch)
    for enabled, socket in (("true", False), ("true", True), (None, False), ("false", True)):
        state(enabled, socket)
        got = cfg()
        assert "simulation_balance_check" not in got and "balance_check" not in got
        assert not any("docker" in str(k).lower() or "socket" in str(k).lower() for k in got)
        assert "no_docker_socket" not in str(got) and "served" not in [v for v in got.values() if isinstance(v, str)]
    state("true", False)
    assert cfg()["simulation_enabled"] is True                                  # the key beside it, unchanged


def _status(monkeypatch):
    async def no_docker(*a, **k):
        return []
    monkeypatch.setattr(S, "_docker_api", no_docker)
    monkeypatch.setattr(S, "_read_state", lambda: {})
    return asyncio.run(S.get_simulation_status())


def test_the_admin_status_carries_it(state, monkeypatch):
    state("true", False)
    assert _status(monkeypatch)["balance_check"] == "no_docker_socket"
    state("true", True)
    got = _status(monkeypatch)
    assert got["balance_check"] == "served" == S.balance_check_state()
    assert {"running", "instances", "container_ids", "uptime_seconds", "params", "timestamp"} <= set(got)    # the answer's other keys, unchanged


def test_the_status_route_is_an_admin_route_behind_the_console_gate():
    deps = " ".join(str(d.dependency) for d in S.router.dependencies)
    assert "require_admin_flag" in deps or any("admin_platform" in repr(d) for d in S.router.dependencies)
    assert S._require_simulation_enabled in [d.dependency for d in S.router.dependencies]


def test_a_registry_without_the_socket_refuses_first_and_starts_nothing(state, monkeypatch):
    state("true", False)
    calls = []

    async def never(*a, **k):
        calls.append(a)
        return {"registries": []}
    monkeypatch.setattr(S, "_run_host_script", never)
    # a cached answer from a node that held the socket is not this node's: refused before the cache is read too
    monkeypatch.setattr(S, "_agent_cache", {"agents": [{"name": "Registry-A", "agents": [], "funded_count": 0, "total_balance": 0}], "ts": 10 ** 12})
    with pytest.raises(HTTPException) as e:
        asyncio.run(S.get_simulation_agents())
    assert e.value.status_code == 503 and e.value.detail == S.BALANCE_CHECK_NO_SOCKET and calls == []
    assert "holds no docker socket" in e.value.detail


def test_a_registry_with_the_socket_runs_the_script_as_before(state, monkeypatch):
    state("true", True)
    monkeypatch.setattr(S, "_agent_cache", {"agents": [], "ts": 0})
    seen = []

    async def script(name, *a, **k):
        seen.append(name)
        return {"registries": [{"name": "R", "agents": [{}], "funded_count": 1, "total_balance": 5}],
                "total_agents": 1, "total_funded": 1, "total_balance": 5}
    monkeypatch.setattr(S, "_run_host_script", script)
    out = asyncio.run(S.get_simulation_agents())
    assert seen == ["sim_balance_check.py"] and set(SHAPE) <= set(out) and out["total_agents"] == 1 and out["cached"] is False
    # a docker failure where the socket IS held stays the route's other 503, never the documented refusal
    async def broken(*a, **k):
        return {"error": "Failed to create container: {'message': 'No such image'}"}
    monkeypatch.setattr(S, "_run_host_script", broken)
    monkeypatch.setattr(S, "_agent_cache", {"agents": [], "ts": 0})
    with pytest.raises(HTTPException) as e:
        asyncio.run(S.get_simulation_agents())
    assert e.value.status_code == 503 and "holds no docker socket" not in e.value.detail


def test_the_console_off_gate_still_answers_first_and_in_its_own_words(state):
    state(None, False)
    with pytest.raises(HTTPException) as e:
        S._require_simulation_enabled()
    assert e.value.status_code == 503 and e.value.detail == "Simulation console is not enabled on this registry."


def test_the_handler_asks_the_socket_before_anything_else():
    src = inspect.getsource(S.get_simulation_agents)
    assert src.index("os.path.exists(DOCKER_SOCKET)") < src.index("_agent_cache[\"agents\"]") < src.index("_run_host_script")
    assert "BALANCE_CHECK_NO_SOCKET" in src and "HTTPException(503" in src


# ── the tester: the refusal by name, where the node says so, and nothing looser ─────────────────────────────
def test_the_tool_carries_the_switch_and_the_sentence_names_it():
    assert M.SWITCHED_TOOLS[TOOL] is M.SIM_BALANCE_CHECK_NO_SOCKET and "simulation_balance_check" in M.KEYS
    sw = M.SIM_BALANCE_CHECK_NO_SOCKET
    assert sw.status == 503 and sw.where == "inline: admin_simulation.get_simulation_agents"
    assert all(w in S.BALANCE_CHECK_NO_SOCKET for w in sw.words)             # the route's sentence is the one the tester holds it to


def test_the_switch_follows_the_config_and_nothing_else():
    assert _in(NO_SOCKET, lambda: _a(M.switched_off(TOOL))) is M.SIM_BALANCE_CHECK_NO_SOCKET
    assert _in({"simulation_balance_check": "served"}, lambda: _a(M.switched_off(TOOL))) is None
    assert _in({"simulation_balance_check": "off"}, lambda: _a(M.switched_off(TOOL))) is None     # the gate's own refusal: read as before
    assert _in({"simulation_enabled": True}, lambda: _a(M.switched_off(TOOL))) is None             # an older target says nothing: nothing is guessed
    assert _in(None, lambda: _a(M.switched_off(TOOL))) is None
    assert _in(NO_SOCKET, lambda: _a(M.switched_off("theprotocol_getAdminSimulationStatus"))) is None   # no other simulation tool is switched


def test_the_judge_takes_the_sentence_and_nothing_else():
    sw = M.SIM_BALANCE_CHECK_NO_SOCKET
    assert M.judge(TOOL, sw, 503, NEW_TEXT) == (True, None)
    ok, why = M.judge(TOOL, sw, 200, '{"registries": []}')                       # an answer on a node that says it cannot: a finding
    assert not ok and why.startswith("BUG-FIND: getAdminSimulationAgents answered HTTP 200") and "did not hold" in why
    ok, why = M.judge(TOOL, sw, 503, OLD_TEXT)                                   # last night's answer is NOT the documented refusal
    assert not ok and "expected its refusal (503 holds no docker socket)" in why
    ok, why = M.judge(TOOL, sw, 502, NEW_TEXT)
    assert not ok and "answered HTTP 502" in why


def test_the_contract_on_a_no_socket_node_is_the_refusal_and_elsewhere_the_shape():
    on = _in(NO_SOCKET, lambda: _a(C.get_contract(TOOL)))
    assert on.expect_status == "error_5xx" and on.expect_error_message_contains == ["holds no docker socket"]
    assert on.expect_keys == [] and "simulation_balance_check=no_docker_socket" in on.notes
    for cfg in ({"simulation_balance_check": "served"}, {"simulation_balance_check": "off"}, {}):
        held = _in(cfg, lambda: _a(C.get_contract(TOOL)))
        assert held.expect_status == "success" and "registries" in held.expect_keys and "cached" in held.expect_keys


def _step(answer, config, expect_status="any"):
    outcomes = {}

    async def rpc(tool, args, jwt="", timeout=15):
        code, payload = answer
        if 200 <= int(code) < 300:
            return True, {"result": payload}, str(code)
        return False, {"result": {"_text": payload}}, str(code)

    async def go():
        M.use_target(config)
        return await L._exec_step(rpc, lambda b: (b or {}).get("result") or {}, TOOL, "admin", {}, "dev", outcomes,
                                  expect_status=expect_status)
    ok, _ = asyncio.run(go())
    return ok, outcomes[TOOL]


def test_the_nightly_step_reads_green_on_the_refusal_and_red_on_everything_else():
    # how the admin lifecycle's dashboard batch asks it: "any"
    ok, row = _step((503, NEW_TEXT), NO_SOCKET)
    assert row["healthy"] and row["fail_reason"] is None and row["switched_off"] == "simulation_balance_check=no_docker_socket"
    ok, row = _step((503, OLD_TEXT), NO_SOCKET)                                  # last night's text: still red, by name
    assert not row["healthy"] and "expected its refusal" in row["fail_reason"]
    ok, row = _step((200, SHAPE), NO_SOCKET)
    assert not ok and row["fail_reason"].startswith("BUG-FIND: getAdminSimulationAgents answered HTTP 200")
    # control: a node that serves it reads as before: a 200 is the answer, and a 503 is a server error
    ok, row = _step((200, SHAPE), {"simulation_balance_check": "served"})
    assert ok and row["healthy"] and "switched_off" not in row
    ok, row = _step((503, OLD_TEXT), {"simulation_balance_check": "served"})
    assert not ok and not row["healthy"] and "server error: HTTP 503" in row["fail_reason"]
    # and a target that reports nothing keeps its old reading (a 503 is red there too, as before)
    ok, row = _step((503, OLD_TEXT), {})
    assert not ok and not row["healthy"]


# ── where the tester takes the state from: the admin read, never the public answer ───────────────────────────
STATUS = "/api/v1/admin/simulation/status"
PUBLIC = "/api/v1/public/registry-config"


def test_the_merge_takes_the_state_from_the_admin_read_only():
    pub = {"staking_enabled": True}
    assert M.with_admin_reads(pub, {STATUS: {"balance_check": "no_docker_socket"}}) == {"staking_enabled": True, "simulation_balance_check": "no_docker_socket"}
    # a public answer that carries the key is not believed (and not mutated)
    hostile = {"staking_enabled": True, "simulation_balance_check": "served"}
    assert M.with_admin_reads(hostile, {}) == {"staking_enabled": True} and hostile["simulation_balance_check"] == "served"
    assert M.with_admin_reads(hostile, {STATUS: {"balance_check": "no_docker_socket"}})["simulation_balance_check"] == "no_docker_socket"
    # an admin read that was refused, answered something else, or did not carry the field leaves the key out: nothing is guessed
    for ans in (None, {}, {"detail": "Simulation console is not enabled on this registry."}, {"balance_check": None}, {"balance_check": 3}, []):
        assert "simulation_balance_check" not in M.with_admin_reads(pub, {STATUS: ans})
    # a configuration that was not read stays unread: a run that read none switches nothing
    assert M.with_admin_reads(None, {STATUS: {"balance_check": "no_docker_socket"}}) is None
    assert M.ADMIN_ONLY_KEYS == ("simulation_balance_check",) and M.ADMIN_READS[0][1] == STATUS


def _flow():
    from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as F
    return F


def _read(monkeypatch, public, admin, bearer="jwt-of-the-run"):
    """_read_target_switches against a stand-in transport; returns (its flow_values, the switch held for the tool, the calls)."""
    F = _flow()
    calls = []

    async def transport(container, method, path, **kw):
        calls.append((container, method, path, kw.get("bearer", "")))
        code, body = public if path == PUBLIC else admin
        return code, (body if isinstance(body, str) else __import__("json").dumps(body))
    monkeypatch.setattr(F, "_http_in_target", transport)

    async def go():
        fv = await F._read_target_switches("sbx-alpha-registry", bearer)
        return fv, M.switched_off(TOOL)
    fv, sw = asyncio.run(go())
    return fv, sw, calls


def test_the_flow_reads_the_admin_status_with_its_token_and_holds_the_tool_to_it(monkeypatch):
    fv, sw, calls = _read(monkeypatch, ("200", {"staking_enabled": True}), ("200", {"running": False, "balance_check": "no_docker_socket"}))
    assert sw is M.SIM_BALANCE_CHECK_NO_SOCKET and fv["target_switches_read"] is True
    assert fv["target_switches"]["simulation_balance_check"] == "no_docker_socket" and TOOL in fv["target_switches_off"]
    assert fv["target_switches_admin_read"] == {"simulation_balance_check": "no_docker_socket"}
    assert calls == [("sbx-alpha-registry", "GET", PUBLIC, ""), ("sbx-alpha-registry", "GET", STATUS, "jwt-of-the-run")]    # the token goes to the admin route only
    fv, sw, _ = _read(monkeypatch, ("200", {}), ("200", {"balance_check": "served"}))
    assert sw is None and fv["target_switches"]["simulation_balance_check"] == "served"


def test_a_public_answer_cannot_switch_the_tool(monkeypatch):
    # the public answer says no_docker_socket; the admin read says served: the admin read decides
    fv, sw, _ = _read(monkeypatch, ("200", {"simulation_balance_check": "no_docker_socket"}), ("200", {"balance_check": "served"}))
    assert sw is None and fv["target_switches"]["simulation_balance_check"] == "served"
    # and with the admin read refused (the console is off there) the public answer's word counts for nothing
    fv, sw, _ = _read(monkeypatch, ("200", {"simulation_balance_check": "no_docker_socket"}), ("503", {"detail": "Simulation console is not enabled on this registry."}))
    assert sw is None and "simulation_balance_check" not in fv["target_switches"] and fv["target_switches_admin_read"]["simulation_balance_check"] == "not read (HTTP 503)"


def test_without_a_token_or_a_config_nothing_is_switched_and_the_run_says_why(monkeypatch):
    fv, sw, calls = _read(monkeypatch, ("200", {"staking_enabled": False}), ("200", {"balance_check": "no_docker_socket"}), bearer="")
    assert sw is None and fv["target_switches_admin_read"] == {"simulation_balance_check": "no admin token"} and fv["target_switches"] == {"staking_enabled": False}
    assert [c[2] for c in calls] == [PUBLIC]                                     # no admin call without a token
    fv, sw, _ = _read(monkeypatch, ("503", "down"), ("200", {"balance_check": "no_docker_socket"}))
    assert sw is None and fv["target_switches_read"] is False and fv["target_switches"] == {}


def test_both_call_sites_pass_the_runs_admin_token():
    import re
    src = inspect.getsource(_flow())
    sites = re.findall(r"await _read_target_switches\(([^)]*)\)", src)
    assert len(sites) == 2 and all(", dev_jwt" in x for x in sites), sites
