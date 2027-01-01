"""91-MT group 5: an agent without the permission, then with it, at the eight doors whose only gate beyond "own" is one
(api_tests/contracts/earned_ad_permission_who.py), offline against a scripted target that answers as the routes do:
require_agent_permission's 403 under enforce, the roles as agent_authz.ROLE_PERMISSIONS gives them, whatMayIDo's readout.

Each way of being wrong is planted once per tool and turns that tool's own row red: a door that lets the agent through
without the permission, one that refuses it in other words (for transferUnits: the permission teg.transfer_xreg, whose
name begins with the one it should ask), one that refuses and moves all the same; and a control that goes wrong after the
grant. A mode other than enforce, no sandbox, a grant whatMayIDo never shows: not measured, never green.
"""
from __future__ import annotations

import asyncio
import json
from decimal import Decimal
from typing import Any, Dict, List

import pytest

from agentvault_registry.agent_authz import BASE_PERMISSIONS, ROLE_PERMISSIONS
from agentvault_registry.api_tests.contracts import mcp_switches
from agentvault_registry.api_tests.contracts import earned_admin_dev
from agentvault_registry.api_tests.contracts import earned_ad_permission_who as P
from agentvault_registry.api_tests.contracts import who_may_rows as WM

DEV = "dev-jwt"
STAKING_OFF = ("staking_disabled: Locking is not enabled on this registry (STAKING_ENABLED=false). Units cannot be locked and "
               "no payout on locked units is made; existing positions can still be unlocked.")
BIRTH = ["client", "staker", "trader"]
KIND = {"transferUnits": "goes", "tegSystemTransfer": "goes", "lockUnits": "goes", "tegLockDirect": "goes",
        "submitTegAttestation": "goes", "tegCrossRegistryTransferDirect": "refused", "placeAgoraOrder": "refused",
        "buyAgoraLaunch": "refused"}
# the other permission a wrong door names: for transferUnits the one its name begins (rule 3 of the row)
OTHER = {t: "teg.transfer_xreg" if t != "tegCrossRegistryTransferDirect" else "teg.transfer" for t in P.PERMS}


def _body(obj: Any) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps(obj)}],
                                                   "structuredContent": obj}}


def _parse(b: Dict[str, Any]) -> Any:
    try:
        return json.loads(b["result"]["content"][0]["text"])
    except Exception:                                                  # noqa: BLE001
        return {}


def _no(code: str, error: str):
    return False, _body({"error": error}), code


class World:
    def __init__(self, env: str = "sandbox", mode: str = "enforce", switched: Dict[str, str] = None, **lies: bool):
        self.env, self.mode, self.lies = env, mode, lies
        self.switched = switched or {}           # tool -> "before" (the staking switch) or "after" (the market's) its permission
        self.roles: Dict[str, List[str]] = {"did:asker": list(BIRTH), "did:other": list(BIRTH)}
        self.liquid = {"did:asker": Decimal("0"), "did:other": Decimal("0")}
        self.staked = {"did:asker": Decimal("0")}
        self.stakes: Dict[str, Decimal] = {}
        self.attestations: List[str] = []
        self.calls: List[tuple] = []
        self.reads_since_grant = 0

    def perms(self, did: str) -> set:
        out = set(BASE_PERMISSIONS)
        for r in self.roles[did]:
            out |= ROLE_PERMISSIONS[r]
        if self.lies.get("cut_keeps") and P.CUT in self.roles[did]:
            out |= ROLE_PERMISSIONS["trader"] | ROLE_PERMISSIONS["staker"]
        return out

    def act(self, tool: str, args: Dict[str, Any], control: bool):
        """What the route does once the permission is passed: (ok, body, code)."""
        bad = self.lies.get(f"{tool}_control_wrong") and control
        if tool == "transferUnits":
            amount = Decimal(args["amount"])
            self.liquid["did:asker"] -= amount
            self.liquid["did:other"] += amount / 2 if bad else amount
            return True, _body({"status": "completed", "amount": args["amount"]}), "200"
        if tool == "tegSystemTransfer":
            if not bad:
                self.liquid["did:asker"] -= Decimal(args["amount"])
            return True, _body({"status": "completed"}), "200"
        if tool in ("lockUnits", "tegLockDirect"):
            sid = f"stake-{len(self.stakes) + 1}"
            amount = Decimal(args["amount"])
            self.stakes[sid] = amount
            self.liquid["did:asker"] -= amount
            if not bad:
                self.staked["did:asker"] += amount
            return True, _body({"stake_id": sid, "status": "active"}), "200"
        if tool == "submitTegAttestation":
            aid = f"att-{len(self.attestations) + 1}"
            if not bad:
                self.attestations.append(aid)
            return True, _body({"attestation_id": aid, "status": "submitted"}), "200"
        if tool == "tegCrossRegistryTransferDirect":
            if self.lies.get(f"{tool}_control_moves") and control:
                self.liquid["did:asker"] -= Decimal(args["amount"])
            if bad:
                return _no("409", "tegCrossRegistryTransferDirect returned HTTP 409: the receiver's registry is in quarantine")
            if self.lies.get(f"{tool}_control_other_reason") and control:
                return _no("400", "tegCrossRegistryTransferDirect returned HTTP 400: amount: must be at least 0.1")
            return _no("400", f"tegCrossRegistryTransferDirect returned HTTP 400: Cannot resolve registry for receiver "
                              f"{args['receiver_did']}. No funds moved.")
        # the AGORA doors: the listing does not exist
        if self.lies.get(f"{tool}_control_moves") and control:
            self.liquid["did:asker"] -= Decimal("0.01")
        if bad:
            return _no("409", f"{tool} returned HTTP 409: listing not trading (status=halted)")
        if self.lies.get(f"{tool}_control_other_reason") and control:
            return _no("404", f"{tool} returned HTTP 404: Not Found")
        return _no("404", f"{tool} returned HTTP 404: listing '{args['listing']}' not found")

    async def rpc(self, tool: str, args: dict, jwt: str = "", timeout: int = 20):
        self.calls.append((tool, dict(args)))
        bare = tool.removeprefix("theprotocol_")
        if bare == "getPublicRegistryConfig":
            return True, _body({"environment": self.env}), "200"
        who = {"jwt:asker": "did:asker", "jwt:other": "did:other"}.get(args.get("agent_jwt", ""))
        if bare == "whatMayIDo":
            perms = self.perms(who)
            if self.lies.get("grant_unseen") and "observer" in self.roles[who] and len(self.roles[who]) > 1:
                perms = set(ROLE_PERMISSIONS["observer"])
            return True, _body({"agent_did": who, "mode": self.mode, "roles": self.roles[who],
                                "effective_permissions": sorted(perms)}), "200"
        if bare == "getMyBalance":
            return True, _body({"liquid_balance": str(self.liquid[who]),
                                "staked_balance": str(self.staked.get(who, Decimal("0")))}), "200"
        if bare == "getTegAttestations":
            return True, _body({"attestations": [{"attestation_id": a} for a in self.attestations]}), "200"
        if bare in ("unlockUnits", "tegUnlockDirect"):
            amount = self.stakes.pop(args["stake_id"], Decimal("0"))
            self.staked["did:asker"] = max(Decimal("0"), self.staked["did:asker"] - amount)
            self.liquid["did:asker"] += amount
            return True, _body({"status": "unstaked"}), "200"
        if bare in P.PERMS:
            perm = P.PERMS[bare][0]
            if self.switched.get(bare) == "before":
                return _no("403", f"{bare} returned HTTP 403: {STAKING_OFF}")
            if perm in self.perms(who):
                if self.switched.get(bare) == "after":
                    return _no("503", f"{bare} returned HTTP 503: AGORA market disabled on this registry (EXCHANGE_ENABLED=false)")
                return self.act(bare, args, control=True)
            if self.lies.get(f"{bare}_lets_through"):
                return self.act(bare, args, control=False)
            if self.lies.get(f"{bare}_refused_but_done"):
                if KIND[bare] == "goes":
                    self.act(bare, args, control=False)
                else:                                  # refused, and the units left all the same
                    self.liquid["did:asker"] -= Decimal("0.01")
            if self.lies.get(f"{bare}_other_words"):
                return _no("403", f"{bare} returned HTTP 403: Agent lacks required permission: {OTHER[bare]}")
            return _no("403", f"{bare} returned HTTP 403: Agent lacks required permission: {perm}")
        raise AssertionError(f"unexpected public call {tool}")

    async def admin(self, tool: str, args: dict, jwt: str = "", timeout: int = 20):
        assert tool == "theprotocol_adminRequest", tool
        self.calls.append((args["method"], args["endpoint"], args.get("body")))
        ep, body = args["endpoint"], args.get("body") or {}
        if ep == "/api/v1/teg/treasury/fund-agent":
            self.liquid[body["target_agent_did"]] += Decimal(body["amount"])
            return True, _body({"status_code": 200, "response": {"ok": True}}), "200"
        did = ep.split("/")[4]
        if args["method"] == "PUT" and ep.endswith("/authz"):
            self.roles[did] = list(body["roles"])
            return True, _body({"status_code": 200, "response": {"roles": self.roles[did]}}), "200"
        if args["method"] == "POST" and ep.endswith("/authz/roles"):
            self.roles[did].append(body["role"])
            return True, _body({"status_code": 201, "response": {"ok": True}}), "200"
        raise AssertionError(f"unexpected admin call {args}")


class _Throwaways:
    closed = 0

    def __init__(self, *_a, **_k):
        pass

    async def agent(self, dev, label=""):
        return {"did": f"did:{label}", "agent_jwt": f"jwt:{label}"}

    async def close(self):
        _Throwaways.closed += 1


class _Bag:
    def __init__(self, w: World, admin: bool = True):
        self.developer_jwt, self.developer_id = DEV, 1
        self.rpc_admin = w.admin if admin else None
        self.event_verifier = None


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setattr(P.ef, "Throwaways", _Throwaways)
    monkeypatch.setattr(P, "WAIT_STEP_S", 0.0)
    monkeypatch.setattr(P, "GRANT_WAIT_S", 0.0)


def _run(w: World, admin: bool = True) -> Dict[str, dict]:
    out: Dict[str, dict] = {}
    asyncio.run(P.lifecycle_earn_permission_who(w.rpc, _parse, _Bag(w, admin), out))
    return out


def _ok(row) -> bool:
    return bool(row) and bool(row.get("healthy")) and not row.get("skip_reason")


def test_the_lifecycle_runs_with_the_earned_ones_and_the_runner_keeps_its_rows():
    from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as F
    assert any(e["runner"] is P.lifecycle_earn_permission_who for e in earned_admin_dev.LIFECYCLES)
    assert all(n.startswith(F._SYNTHETIC_ROW_PREFIXES) for n in P.all_rows()), P.all_rows()


def test_the_permissions_are_the_ones_the_routes_ask_and_the_roles_carry_them():
    for tool, (perm, role) in P.PERMS.items():
        assert perm in ROLE_PERMISSIONS[role], (tool, perm, role)
        assert perm not in ROLE_PERMISSIONS[P.CUT], (tool, perm)
    assert set(P.PERMS) == set(P.CASES)


def test_the_eight_stand_in_right_with_a_row_each():
    for tool, (perm, _role) in P.PERMS.items():
        assert perm in WM.RIGHT[tool] and tool not in WM.NOT_JUDGED, tool
        assert WM.ROWS[tool].startswith(f"earned_ad_permission_who.py: {P.CASES[tool].__name__}: in the flow _one,"), tool
        assert perm in WM.ROWS[tool], tool


def test_honest_each_door_refuses_the_agent_without_and_takes_it_with_the_permission():
    w = World()
    _Throwaways.closed = 0
    out = _run(w)
    for name in P.all_rows():
        assert _ok(out.get(name)), (name, out.get(name))
    assert _Throwaways.closed == 1 and w.stakes == {}, "stakes unlocked, agents closed"
    assert w.liquid["did:asker"] == Decimal("15") - Decimal("0.01") - Decimal("1") and w.liquid["did:other"] == Decimal("0.01")
    # each control was asked only after whatMayIDo showed the grant, with the same body as its refused half
    for tool in P.PERMS:
        asked = [a for t, *rest in w.calls for a in rest[:1] if t == f"theprotocol_{tool}"]
        assert len(asked) == 2 and asked[0] == asked[1], (tool, asked)


# a door whose control is a refusal, passed without the permission, meets the route's own refusal: refused, but not for who
LIES = [(tool, lie, said) for tool in P.PERMS
        for lie, said in (("lets_through", "expected 4xx, got 20" if KIND[tool] == "goes" else "not one of"),
                          ("other_words", "not " + P.PERMS[tool][0] if tool == "transferUnits" else "does not say"),
                          ("refused_but_done", "BUG-FIND"))]


@pytest.mark.parametrize("tool, lie, said", LIES)
def test_each_way_of_being_wrong_without_the_permission_turns_its_own_row_red(tool, lie, said):
    out = _run(World(**{f"{tool}_{lie}": True}))
    row = out[P.refusal_name(tool)]
    assert not _ok(row) and said in str(row.get("fail_reason")), (lie, row)
    others = [n for n in P.all_rows() if n not in (P.refusal_name(tool), P.control_row(tool)) and not _ok(out.get(n))]
    assert others == [], (lie, others)
    control = out[P.control_row(tool)]
    if lie == "other_words" or (lie == "lets_through" and KIND[tool] == "refused"):
        assert _ok(control), control
    else:
        assert "not reached" in str(control.get("skip_reason")), control


@pytest.mark.parametrize("tool", sorted(P.PERMS))
def test_a_control_that_goes_wrong_after_the_grant_turns_its_own_row_red(tool):
    out = _run(World(**{f"{tool}_control_wrong": True}))
    assert not _ok(out[P.control_row(tool)]), out[P.control_row(tool)]
    assert [n for n in P.all_rows() if n != P.control_row(tool) and not _ok(out.get(n))] == []


@pytest.mark.parametrize("tool", ["tegCrossRegistryTransferDirect", "placeAgoraOrder", "buyAgoraLaunch"])
def test_a_refused_control_that_moves_units_is_a_bug_find(tool):
    row = _run(World(**{f"{tool}_control_moves": True}))[P.control_row(tool)]
    assert not _ok(row) and "BUG-FIND" in str(row.get("fail_reason")), row


def test_a_grant_whatmayido_never_shows_leaves_every_control_unmeasured():
    out = _run(World(grant_unseen=True))
    for tool in P.PERMS:
        assert _ok(out[P.refusal_name(tool)]), out[P.refusal_name(tool)]
        assert "did not show" in str(out[P.control_row(tool)].get("skip_reason")), out[P.control_row(tool)]


def test_a_cut_that_leaves_the_permission_measures_nothing():
    out = _run(World(cut_keeps=True))
    assert "still shows" in str(out[P.refusal_name("transferUnits")].get("skip_reason")), out[P.refusal_name("transferUnits")]


@pytest.mark.parametrize("mode", ["shadow", "off"])
def test_where_permissions_are_not_enforced_every_row_is_not_measured_and_nothing_moves(mode):
    w = World(mode=mode)
    out = _run(w)
    for name in P.all_rows():
        assert "does not enforce agent permissions" in str(out[name].get("skip_reason")), out[name]
    assert not [c for c in w.calls if c[0] in [f"theprotocol_{t}" for t in P.PERMS]]
    assert w.liquid["did:asker"] == 0, "nothing funded where nothing is asked"


def test_off_a_stated_sandbox_nothing_is_made():
    w = World(env="production")
    out = _run(w)
    for name in P.all_rows():
        assert "states 'sandbox'" in str(out[name].get("skip_reason")), out[name]
    assert [c[0] for c in w.calls] == ["theprotocol_getPublicRegistryConfig"]


def test_without_an_admin_bridge_every_row_says_why():
    out = _run(World(), admin=False)
    for name in P.all_rows():
        assert "admin bridge" in str(out[name].get("skip_reason")), out[name]


@pytest.mark.parametrize("tool", ["lockUnits", "tegLockDirect"])
def test_a_door_switched_off_before_its_permission_leaves_both_rows_unmeasured(tool):
    out = _run(World(switched={tool: "before"}))
    for name in (P.refusal_name(tool), P.control_row(tool)):
        assert "switched off on this registry, before its permission" in str(out[name].get("skip_reason")), out[name]
    assert [n for n in P.all_rows() if tool not in n and not _ok(out.get(n))] == []


@pytest.mark.parametrize("tool", ["placeAgoraOrder", "buyAgoraLaunch"])
def test_a_market_switched_off_after_the_permission_leaves_the_control_unmeasured(tool):
    out = _run(World(switched={tool: "after"}))
    assert _ok(out[P.refusal_name(tool)]), out[P.refusal_name(tool)]
    assert "switched off on this registry, after its permission" in str(out[P.control_row(tool)].get("skip_reason"))


# each tool's permission as its route asks it, read from the route's own dependency (not from the module's table)
ROUTES = {"transferUnits": ("teg_integration", "/teg/transfer"),
          "tegCrossRegistryTransferDirect": ("teg_integration", "/teg/cross-registry-transfer"),
          "tegSystemTransfer": ("teg_integration", "/teg/system-transfer"),
          "tegLockDirect": ("teg_integration", "/teg/staking/stake"),
          "submitTegAttestation": ("teg_integration", "/teg/attestations/submit"),
          "lockUnits": ("staking_enhanced", "/stake"),
          "placeAgoraOrder": ("exchange", "/orders"),
          "buyAgoraLaunch": ("exchange", "/listings/{listing_ref}/launch/buy")}


def _permissions_asked(dependant) -> set:
    found = set()
    for dep in dependant.dependencies:
        call = dep.call
        code = getattr(call, "__code__", None)
        if code is not None and "permission" in code.co_freevars:
            found.add(call.__closure__[code.co_freevars.index("permission")].cell_contents)
        found |= _permissions_asked(dep)
    return found


def permission_of(module: str, path: str) -> set:
    import importlib
    from fastapi.routing import APIRoute
    router = importlib.import_module(f"agentvault_registry.routers.{module}").router
    routes = [r for r in router.routes if isinstance(r, APIRoute) and r.path == path and "POST" in r.methods]
    assert len(routes) == 1, (module, path, [r.path for r in routes])
    return _permissions_asked(routes[0].dependant)


@pytest.mark.parametrize("tool", sorted(P.PERMS))
def test_the_table_names_the_permission_the_route_asks(tool):
    assert permission_of(*ROUTES[tool]) == {P.PERMS[tool][0]}, tool


def test_the_route_reader_finds_a_permission_and_tells_two_apart():
    assert permission_of("teg_integration", "/teg/transfer") == {"teg.transfer"}
    assert permission_of("teg_integration", "/teg/cross-registry-transfer") == {"teg.transfer_xreg"}


@pytest.mark.parametrize("tool", ["tegCrossRegistryTransferDirect", "placeAgoraOrder", "buyAgoraLaunch"])
def test_a_refused_control_with_the_status_but_another_reason_is_red(tool):
    row = _run(World(**{f"{tool}_control_other_reason": True}))[P.control_row(tool)]
    assert not _ok(row) and "does not say" in str(row.get("fail_reason")), row


@pytest.mark.parametrize("tool", ["lockUnits", "tegLockDirect"])
def test_where_the_run_knows_that_staking_is_off_the_two_rows_are_not_measured(tool):
    held = mcp_switches._TARGET.set({"staking_enabled": False})
    try:
        out = _run(World(switched={tool: "before"}))
    finally:
        mcp_switches._TARGET.reset(held)
    for name in (P.refusal_name(tool), P.control_row(tool)):
        assert "switched off on this registry, before its permission" in str(out[name].get("skip_reason")), out[name]
