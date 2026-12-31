"""V0679 79-TH2: the tester reds the HTTP road left (79-TH's hand-in), each its own cause.

1. The federation lifecycle read a fixture peer back from ONE page of the admin peer list (the route's default 100 rows) while the
   frame held 108 peers, so the newest peer read as None and a correct reject read red. And each sweep left its rejected fixture
   REJECTED for good. Here the read pages through every peer (and says so when it read fewer than the list holds), and the sweep's
   owner retires the peer it rejected (the owner's own rail, INACTIVE; no row is ever deleted).
2. listBacklog and getBacklogItem are public tools (tier 1), which the dispatcher calls with no auth context, and both required an
   `auth` argument: every call answered "Invalid params: missing a required argument: 'auth'", a member's key too (sbx-alpha,
   measured), while the REST route answered 200 with and without a key. The same class as V0664's two template reads. Here the two
   take no auth and still forward the caller's bearer (a member's key reads the member's view), and a gate holds every public tool
   of both servers to the dispatcher's call, with a control.
3. The json-column census reads information_schema with psql in the registry's database container, which needs docker exec. On a
   frame without a Docker socket it reads NOT MEASURED with that reason, never PASS; with a socket an unreadable census stays red.
"""
from __future__ import annotations

import asyncio
import inspect
from typing import Any, Dict, List

import pytest

from agentvault_registry.api_tests import http_road
from agentvault_registry.api_tests.contracts import earned_ad_federation as F
from agentvault_registry.api_tests.federation_suite import rig as RIG
from agentvault_registry.api_tests.federation_suite.tests import test_tier_column_shape as TIER
from agentvault_registry.mcp import auth_bridge, server, server_admin
from agentvault_registry.mcp import tools_backlog as BL


def run(coro):
    return asyncio.run(coro)


def parse(body):
    return body


def peers(n: int, **over: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows = [{"id": i, "status": "INACTIVE", "base_url": f"https://mcp-fixture-{i}.theprotocol.test", "peer_type": "registry"}
            for i in range(1, n + 1)]
    for pid, fields in over.items():
        rows[int(pid) - 1].update(fields)
    return rows


class Bag:
    """The admin bridge: getAllFederationPeersAdmin answers the route's default page (100); adminRequest the route itself."""
    developer_jwt = "admin-jwt"

    def __init__(self, rows, route_cap: int = 1000, repeat_first_page: bool = False):
        self.rows, self.route_cap, self.repeat, self.calls = rows, route_cap, repeat_first_page, []

    async def rpc_admin(self, tool, args, jwt=None, timeout=30):
        self.calls.append((tool, args))
        if tool == "theprotocol_getAllFederationPeersAdmin":
            return True, {"items": self.rows[:100], "pagination": {"total_items": len(self.rows), "limit": 100, "offset": 0}}, "200"
        if tool == "theprotocol_adminRequest":
            assert args["method"] == "GET" and args["endpoint"] == "/api/v1/admin/federation/peers/all", args
            p = args.get("params") or {}
            skip, limit = int(p.get("skip", 0)), min(int(p.get("limit", 100)), self.route_cap)
            page = self.rows[:limit] if self.repeat else self.rows[skip:skip + limit]
            return True, {"status_code": 200, "ok": True, "response": {
                "items": page, "pagination": {"total_items": len(self.rows), "limit": limit, "offset": skip}}}, "200"
        if tool == "theprotocol_deactivatePeerRegistry":
            return True, {"status": "INACTIVE"}, "200"
        raise AssertionError(f"unexpected admin call {tool}")


# ---- 1. the read-back pages through every peer ----

def test_a_peer_past_the_first_hundred_is_read_back():
    bag = Bag(peers(108, **{"108": {"status": "REJECTED"}}))
    assert run(F._admin_status(bag, parse, 108)) == "REJECTED"


def test_the_list_is_read_page_by_page_until_every_peer_is_read():
    bag = Bag(peers(108, **{"108": {"status": "REJECTED"}}), route_cap=50)
    assert run(F._admin_status(bag, parse, 108)) == "REJECTED"
    skips = [a["params"]["skip"] for t, a in bag.calls if t == "theprotocol_adminRequest"]
    assert skips == [0, 50, 100]


def test_a_short_read_is_said_never_read_as_a_missing_peer():
    bag = Bag(peers(108, **{"108": {"status": "REJECTED"}}), route_cap=100, repeat_first_page=True)
    st, why = run(F._peer_status(bag, parse, 108))
    assert st is None and "read 100 of the 108 peers" in why


def test_the_bug_line_names_the_read_when_a_peer_is_not_found(monkeypatch):
    bag = Bag(peers(108), route_cap=100, repeat_first_page=True)
    bugs = []
    monkeypatch.setattr(F, "_passed", lambda o, n: True)
    monkeypatch.setattr(F, "effect_name", lambda t: f"admin_effect: {t}")
    monkeypatch.setattr(F, "_bug", lambda o, n, why, tier="admin_effect": bugs.append(why))
    run(F._shows(bag, parse, {}, "theprotocol_rejectPeerRegistry", 108, "REJECTED"))
    assert len(bugs) == 1 and "read 100 of the 108 peers" in bugs[0]


def test_a_real_active_peer_past_the_first_hundred_is_probed(monkeypatch):
    bag = Bag(peers(108, **{"108": {"status": "ACTIVE", "base_url": "https://sbx-beta.example", "peer_type": "frame"}}))
    probed = []

    async def effect(bag_, parse_, tool, args, outcomes, **kw):
        probed.append((tool, args))
        return True, {"ok": True}
    monkeypatch.setattr(F, "effect", effect)
    monkeypatch.setattr(F, "effect_unmeasured", lambda o, t, why: probed.append(("unmeasured", why)))
    run(F._probe_real_peer(bag, parse, {}))
    assert probed == [("theprotocol_probeTopologyPeer", {"peer_id": "108"})]


# ---- 1. the sweep retires the peer it rejected ----

class Rpc:
    """The developer-tier MCP: createFederationPeer registers peer 777; deleteFederationPeerSelf is the owner's retire."""

    def __init__(self):
        self.calls = []

    async def __call__(self, tool, args, jwt=None, timeout=30):
        self.calls.append((tool, args, jwt))
        if tool == "theprotocol_createFederationPeer":
            return True, {"id": 777, "status": "PENDING_APPROVAL"}, "201"
        if tool == "theprotocol_deleteFederationPeerSelf":
            return True, {}, "204"
        raise AssertionError(f"unexpected call {tool}")


def _quiet(monkeypatch, effect_raises: bool = False):
    async def effect(bag, parse_, tool, args, outcomes, **kw):
        if effect_raises:
            raise RuntimeError("the bridge dropped")
        return True, {"status": "REJECTED"}

    async def refusal_step(*a, **kw):
        return None

    async def shows(*a, **kw):
        return None
    monkeypatch.setattr(F, "effect", effect)
    monkeypatch.setattr(F, "refusal_step", refusal_step)
    monkeypatch.setattr(F, "_shows", shows)


def test_the_sweep_retires_the_peer_it_rejected(monkeypatch):
    _quiet(monkeypatch)
    rpc, bag = Rpc(), Bag(peers(3, **{"3": {"id": 777, "status": "INACTIVE"}}))
    run(F._peer_b(rpc, parse, bag, {}, {"access_token": "owner-jwt"}))
    assert ("theprotocol_deleteFederationPeerSelf", {"peer_id": "777"}, "owner-jwt") in rpc.calls


def test_the_peer_is_retired_even_when_the_reject_step_raised(monkeypatch):
    _quiet(monkeypatch, effect_raises=True)
    rpc, bag = Rpc(), Bag(peers(3))
    with pytest.raises(RuntimeError):
        run(F._peer_b(rpc, parse, bag, {}, {"access_token": "owner-jwt"}))
    assert ("theprotocol_deleteFederationPeerSelf", {"peer_id": "777"}, "owner-jwt") in rpc.calls


def test_no_peer_row_is_ever_deleted_by_the_sweep():
    src = open(F.__file__).read()
    assert "DELETE FROM peer_registries" not in src.upper().replace("  ", " ")
    assert '"DELETE", "/api/v1/admin/federation' not in src


# ---- 2. no public tool requires the auth the dispatcher never passes ----

def requiring_auth(dispatch, called_without_auth) -> List[str]:
    """The tools the dispatcher calls as `tool_fn(**arguments)` whose signature still requires an auth context."""
    out = []
    for name in sorted(called_without_auth):
        fn = dispatch.get(name)
        if fn is None:
            continue
        try:
            sig = inspect.signature(fn)
        except (TypeError, ValueError):
            continue
        if any(p.default is inspect.Parameter.empty and p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD)
               and (p.name == "auth" or "MCPAuthContext" in str(p.annotation)) for p in sig.parameters.values()):
            out.append(name)
    return out


def public_tools(dispatch=None):
    dispatch = server.TOOL_DISPATCH if dispatch is None else dispatch
    return {n for n in dispatch if n not in server.AUTH_REQUIRED_TOOLS}


def test_no_public_tool_of_either_server_requires_auth():
    assert len(public_tools()) > 100, "the gate reads the whole public dispatch"
    assert requiring_auth(server.TOOL_DISPATCH, public_tools()) == []
    assert requiring_auth(server_admin.ADMIN_TOOL_DISPATCH, server_admin.ADMIN_NO_AUTH_TOOLS) == []


def test_the_gate_names_a_public_tool_given_a_required_auth():
    async def probe(auth, q=None):
        return {}

    async def fine(q=None):
        return {}
    dispatch = dict(server.TOOL_DISPATCH, theprotocol_probeGateRed=probe, theprotocol_probeGateFine=fine)
    named = requiring_auth(dispatch, public_tools(dispatch))
    assert "theprotocol_probeGateRed" in named and "theprotocol_probeGateFine" not in named


@pytest.fixture
def forwarded(monkeypatch):
    seen = []

    async def _public(path, params=None, op_name=""):
        seen.append((path, op_name, auth_bridge.get_mcp_bearer()))
        return {"items": [], "counts": {}}
    monkeypatch.setattr(BL, "_public", _public)
    return seen


@pytest.mark.parametrize("name,args,path", [
    ("theprotocol_listBacklog", {"scope": "protocol"}, "/api/v1/backlog"),
    ("theprotocol_getBacklogItem", {"item_id": "bli_" + "0" * 24}, "/api/v1/backlog/bli_" + "0" * 24),
])
def test_the_backlog_reads_answer_through_the_dispatcher_and_forward_a_members_key(forwarded, name, args, path):
    result, auth_ctx = run(server._handle_tools_call(name, dict(args), "member-key"))
    assert auth_ctx is None and result["isError"] is False
    assert forwarded == [(path, name.replace("theprotocol_", ""), "member-key")], "a member's key still reads the member's view"
    forwarded.clear()
    result, _ = run(server._handle_tools_call(name, dict(args), None))
    assert result["isError"] is False and forwarded[0][2] is None, "no key reads the public view"


# ---- 3. the census never passes where it cannot read ----

class _Rig:
    pass


def test_the_census_without_a_socket_reads_not_measured(monkeypatch):
    called = []
    monkeypatch.setattr(http_road, "docker_socket_present", lambda: False)
    monkeypatch.setattr(TIER, "run_psql_in_db_container", lambda *a, **k: called.append(a) or (0, "[]"))
    with pytest.raises(RIG.PreconditionUnmet) as e:
        run(TIER.test_tier_column_shape(_Rig()))
    assert "NOT MEASURED" in str(e.value) and "Docker socket" in str(e.value)
    assert called == [], "no read is attempted where it cannot run"


def test_the_census_with_a_socket_and_an_unreadable_database_stays_red(monkeypatch):
    monkeypatch.setattr(http_road, "docker_socket_present", lambda: True)
    monkeypatch.setattr(TIER, "run_psql_in_db_container", lambda *a, **k: (2, "psql: could not connect"))
    res = run(TIER.test_tier_column_shape(_Rig()))
    assert res.passed is False and "could not read information_schema" in res.failure_detail
