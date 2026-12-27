"""The MCP tester's lifecycles for chat room roles, agent presence and the audit grant reads (contracts/earned_ad_rooms_audit).

A fake target answers the tools and the routes the way the product does; each test that says "turns red" makes one answer
wrong and asserts the tool's own row fails and says why. The cleanup is asserted too: the room closed, the organization
deleted, the grant revoked, the run's agents deleted.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as F
from agentvault_registry.api_tests.contracts import earned_ad_rooms_audit as R
from agentvault_registry.api_tests.contracts import earned_fixtures as ef

SIX = (R.ROLES, R.STATUS, R.PRESENCE, R.GRANT, R.READS, R.READ)


def _answer(payload):
    return {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps(payload)}]}}


class _Target:
    """The routes' own rules in small: owners set room roles, an agent writes its own status line, a grant has a grantor,
    a grantee and a read log. `lie` makes one answer wrong."""

    def __init__(self, lie=""):
        self.lie = lie
        self.devs, self.agents, self.tokens = {}, {}, {}
        self.rooms, self.orgs, self.grants, self.status = {}, {}, {}, {}
        self.deleted_agents, self.n = [], 0

    def _next(self):
        self.n += 1
        return self.n

    async def mint(self, role):
        i = self._next() + 100
        token = f"dev-{i}"
        self.tokens[token] = ("developer", i)
        self.devs[i] = {"email": f"mcp-throwaway-{i}@example.com", "password": "x" * 16}
        return {**self.devs[i], "developer_id": i, "access_token": token}

    async def login(self, email, password):
        return "200", {"access_token": "dev-login"}

    def _who(self, jwt):
        return self.tokens.get(jwt, (None, None))

    async def rpc_admin(self, tool, args, jwt="", timeout=20):
        if tool == "theprotocol_adminRequest":
            status, body = self.route(args["method"], args["endpoint"], args.get("body") or {},
                                      args.get("developer_jwt") or jwt)
            return True, _answer({"status_code": status, "response": body}), "200"
        return True, _answer({"status": "ok"}), "200"

    # -- routes ------------------------------------------------------------------------------------------------------
    def route(self, method, path, body, jwt):
        kind, who = self._who(jwt)
        parts = path.strip("/").split("/")[2:]                                     # after api/v1
        if parts[:2] == ["chat", "rooms"]:
            if len(parts) == 2:
                cid = f"conv-{self._next()}"
                self.rooms[cid] = {"owner": f"dev:{who}", "seats": [f"dev:{who}"], "roles": {}, "closed": False}
                return 201, {"conversation_id": cid}
            room = self.rooms[parts[2]]
            if parts[3] == "act" and body.get("action") == "invite":
                room["invited"] = body["member"].lower()
                return 200, {}
            if parts[3] == "join":
                room["seats"].append(room["invited"])
                return 200, {}
            if parts[3] == "close":
                room["closed"] = True
                return 200, {"ok": True}
        if parts[:2] == ["chat", "conversations"]:
            room = self.rooms[parts[2]]
            if method == "DELETE":
                room["roles"].pop(parts[4], None)
                return 200, {}
            if any(h not in room["seats"] for h in body["holders"]):
                return 404, {"detail": "no such member in this room"}
            room["roles"][parts[4]] = list(body["holders"])
            return 200, {}
        if parts[:3] == ["agents", "me", "status"]:
            text = self.status.get(who)
            return 200, {"agent_did": who, "status": None if text is None else
                         {"text": text, "expires_in_seconds": 299, "expires_at": "x"}}
        if parts[0] == "audit-grants":
            if len(parts) == 1:
                gid = f"ag_{self._next()}"
                self.grants[gid] = {"id": gid, "grantor": who, "grantee": body["grantee_developer_id"], "log": [],
                                    "revoked": False}
                return 201, {"id": gid}
            g = self.grants[parts[1]]
            if len(parts) == 3 and parts[2] == "revoke":
                g["revoked"] = True
                return 200, {}
            return 200, self.grant_view(g)
        return 404, {"detail": f"no route {method} {path}"}

    def grant_view(self, g):
        state = "revoked" if g["revoked"] or self.lie == "grant_state" else "live"
        return {"id": g["id"], "scope_kind": "developer", "scope_ref": str(g["grantor"]),
                "grantee_developer_id": g["grantee"], "state": state, "reads": list(g["log"]),
                "reads_available": [{"name": "account"}, {"name": "transactions"}]}

    # -- tools -------------------------------------------------------------------------------------------------------
    async def rpc(self, tool, args, jwt="", timeout=20):
        ok = lambda body, code="200": (True, _answer(body), code)
        no = lambda body, code: (False, _answer(body), str(code))
        kind, who = self._who(jwt)
        if tool == "theprotocol_createAgent":
            i = self._next()
            did = f"did:theprotocol:Agent{i}"
            self.agents[did] = {"owner": who, "secret": "s", "client_id": f"c{i}", "org": None}
            return ok({"did": did, "client_id": f"c{i}", "client_secret": "s"})
        if tool == "theprotocol_getAgentToken":
            did = next(d for d, a in self.agents.items() if a["client_id"] == args["client_id"])
            self.tokens[f"jwt-{args['client_id']}"] = ("agent", did)
            return ok({"access_token": f"jwt-{args['client_id']}"})
        if tool == "theprotocol_getBatchAgentBalances":
            return ok({"balances": {d: {"balance": "0"} for d in args["agent_dids"]}})
        if tool == "theprotocol_deleteMyAgentByDev":
            self.deleted_agents.append(args["agent_did"])
            return ok({})
        if tool == "theprotocol_requestAccountDeletion":
            return ok({})
        if tool == "theprotocol_createOrganization":
            oid = f"org-{self._next()}"
            self.orgs[oid] = {"owner": who, "deleted": False}
            return ok({"id": oid}, "201")
        if tool == "theprotocol_assignAgentToOrg":
            self.agents[args["agent_did"]]["org"] = args["org_id"]
            return ok({})
        if tool == "theprotocol_deleteOrganization":
            self.orgs[args["org_id"]]["deleted"] = True
            return ok({})
        if tool == R.ROLES:
            room = self.rooms[args["conversation_id"]]
            if f"dev:{who}" not in room["seats"]:
                return no({"detail": "not a participant"}, 403)
            holders = room["roles"]["release"]
            if self.lie == "roles_order":
                holders = holders[::-1]
            return ok({"conversation_id": args["conversation_id"], "may_set": True, "roles": [
                {"role": "release", "holders": [{"key": k} for k in holders],
                 "reaches": [] if self.lie == "roles_reach" else holders[:1]}]})
        if tool == R.STATUS:
            self.status[who] = "another line" if self.lie == "status" else args["text"]
            return ok({"agent_did": who, "status": {"text": args["text"]}})
        if tool == R.PRESENCE:
            org = self.orgs[args["org_id"]]
            if org["owner"] != who:
                return no({"detail": "Insufficient permissions"}, 403)
            listed = [] if self.lie == "presence" else [
                {"did": d, "account_status": "active",
                 "status": {"text": self.status.get(d)} if self.status.get(d) else None}
                for d, a in self.agents.items() if a["org"] == args["org_id"]]
            return ok({"organization_id": args["org_id"], "agents": listed, "count": len(listed)})
        g = self.grants.get(args.get("grant_id", ""))
        if tool == R.GRANT:
            return ok(self.grant_view(g))
        if g is None or g["grantee"] != who:
            return no({"detail": "Not Found"}, 404)
        if tool == R.READS:
            names = [{"name": "account"}] if self.lie == "reads" else [{"name": "account"}, {"name": "transactions"}]
            return ok({"grant_id": g["id"], "scope_kind": "developer", "state": "live", "reads": names})
        if tool == R.READ:
            if g["revoked"]:
                return no({"detail": "this grant is revoked"}, 403)
            data = {"served_under": "audit grant", "profile": {"id": g["grantor"]},
                    "agents": [{"did": d} for d, a in self.agents.items() if a["owner"] == g["grantor"]]}
            if self.lie == "email":
                data["profile"]["email"] = "someone@example.com"
            if self.lie != "no_log":
                g["log"].append({"read_name": "account", "reader_developer_id": who})
            return ok({"grant_id": g["id"], "read": "account", "data": data})
        return no({"detail": f"unexpected {tool}"}, 500)


def _run(lifecycle, target):
    bag = SimpleNamespace(developer_jwt="admin", developer_id="1", rpc_admin=target.rpc_admin,
                          mint_throwaway=target.mint, dev_login=target.login, flow_values={}, throwaway_balances=[])
    outcomes = {}
    asyncio.run(lifecycle(target.rpc, F._parse_rpc_result, bag, outcomes))
    return outcomes


def _healthy(out, tool):
    row = out[tool]
    return row["healthy"] is True and not row.get("skip_reason")


@pytest.mark.parametrize("lifecycle,tools", [
    (R.lifecycle_chat_room_roles, (R.ROLES,)),
    (R.lifecycle_agent_presence, (R.STATUS, R.PRESENCE)),
    (R.lifecycle_audit_grants, (R.GRANT, R.READS, R.READ)),
])
def test_an_honest_target_earns_every_row(lifecycle, tools):
    target = _Target()
    out = _run(lifecycle, target)
    for tool in tools:
        assert _healthy(out, tool), (tool, out[tool])
    for name, row in out.items():
        assert row["healthy"] is True, (name, row)
    assert target.deleted_agents == list(target.agents), "every agent the run made is deleted"
    assert all(r["closed"] for r in target.rooms.values())
    assert all(o["deleted"] for o in target.orgs.values())
    assert all(g["revoked"] for g in target.grants.values())


@pytest.mark.parametrize("lifecycle,lie,tool,says", [
    (R.lifecycle_chat_room_roles, "roles_order", R.ROLES, "holders read"),
    (R.lifecycle_chat_room_roles, "roles_reach", R.ROLES, "reaches"),
    (R.lifecycle_agent_presence, "status", R.STATUS, "not the line just set"),
    (R.lifecycle_agent_presence, "presence", R.PRESENCE, "appears 0 time(s)"),
    (R.lifecycle_audit_grants, "grant_state", R.GRANT, "state"),
    (R.lifecycle_audit_grants, "reads", R.READS, "the grant itself names"),
    (R.lifecycle_audit_grants, "email", R.READ, "e-mail"),
    (R.lifecycle_audit_grants, "no_log", R.READ, "read log holds 0 row(s)"),
])
def test_a_wrong_answer_turns_the_row_red(lifecycle, lie, tool, says):
    out = _run(lifecycle, _Target(lie))
    row = out[tool]
    assert row["healthy"] is False and "BUG-FIND" in str(row["fail_reason"]) and says in str(row["fail_reason"]), row


def test_the_refusals_are_rows_of_their_own_and_never_the_tools():
    out = _run(R.lifecycle_audit_grants, _Target())
    assert ef.refusal_row(R.READS, "a grant the caller does not hold") in out
    assert ef.refusal_row(R.READ, "a read under a revoked grant") in out


def test_no_subject_is_not_measured_and_never_a_pass():
    target = _Target()

    async def none(role):
        return {"why": "registration is closed"}

    bag = SimpleNamespace(developer_jwt="admin", developer_id="1", rpc_admin=target.rpc_admin, mint_throwaway=none,
                          dev_login=target.login, flow_values={}, throwaway_balances=[])
    out = {}
    for lifecycle in (R.lifecycle_chat_room_roles, R.lifecycle_agent_presence, R.lifecycle_audit_grants):
        asyncio.run(lifecycle(target.rpc, F._parse_rpc_result, bag, out))
    assert sorted(out) == sorted(SIX)
    for row in out.values():
        assert row["healthy"] is False and str(row["skip_reason"]).startswith("NOT MEASURED"), row
