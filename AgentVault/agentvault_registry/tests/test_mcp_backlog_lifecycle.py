"""The MCP tester's lifecycle for the backlog tools (contracts/earned_ad_backlog).

A fake target answers the tools, the routes and the database writes the way the product does; each test that says "turns
red" makes one answer wrong and asserts the tool's own row fails and says why. A target that does not state "sandbox",
or one that does not govern code, gets no write at all. The cleanup is asserted: link rows removed, order cancelled,
the treasury's dust returned, the organization deleted.
"""
from __future__ import annotations

import asyncio
import json
from decimal import Decimal
from types import SimpleNamespace

import pytest

from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as F
from agentvault_registry.api_tests.contracts import earned_ad_backlog as B

FIVE = tuple(B.TIERS)


def _answer(payload):
    return {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps(payload)}]}}


class _Target:
    """The backlog's own rules in small: an item belongs to an organization, a second hand is refused, a schedule posts one
    order out of the treasury, a drop waits for the order to end. `lie` makes one answer wrong."""

    def __init__(self, lie="", env="sandbox", governing=True):
        self.lie, self.env, self.governing = lie, env, governing
        self.devs, self.tokens, self.items, self.orders, self.orgs = {}, {}, {}, {}, {}
        self.writes, self.treasury, self.returned, self.n = [], {}, Decimal("0"), 0
        self.links, self.agents, self.deleted_agents, self.door_calls = [], {}, [], 0

    def _next(self):
        self.n += 1
        return self.n

    async def mint(self, role):
        i = self._next() + 100
        token = f"dev-{i}"
        self.tokens[token] = i
        self.devs[i] = {"email": f"mcp-throwaway-{i}@example.com", "password": "x" * 16}
        return {**self.devs[i], "developer_id": i, "access_token": token}

    async def target_db(self, sql, params, write=False):
        self.writes.append(sql)
        if sql == B.LINK_SQL:
            self.links.append(params["d"])
            return 1, None
        if sql == B.UNLINK_SQL:
            self.links.remove(params["d"])
            return 1, None
        return 0, None

    async def rpc_admin(self, tool, args, jwt="", timeout=20):
        if tool == "theprotocol_adminRequest":
            status, body = self.route(args["method"], args["endpoint"], args.get("body") or {},
                                      args.get("developer_jwt") or jwt, args.get("params") or {})
            return True, _answer({"status_code": status, "response": body}), "200"
        if tool == "theprotocol_tegTreasuryReceive":
            self.returned += Decimal(args["amount"])
            self.treasury[args["source_agent_did"]] -= Decimal(args["amount"])
        return True, _answer({"status": "ok"}), "200"

    # -- routes ------------------------------------------------------------------------------------------------------
    def route(self, method, path, body, jwt, params):
        who = self.tokens.get(jwt)
        parts = path.strip("/").split("/")[2:]
        if parts[0] == "backlog" and method == "GET" and len(parts) == 1:
            org = params["organization_id"]
            rows = [self.view(i, who) for i, it in self.items.items() if it["org"] == org]
            return 200, {"items": rows}
        if parts[0] == "backlog" and len(parts) == 2:
            return 200, self.view(parts[1], who)
        if parts[0] == "backlog" and parts[2] == "accept":
            self.items[parts[1]]["state"] = "accepted"
            return 200, self.view(parts[1], who)
        if parts[0] == "organizations" and parts[2] == "treasury":
            did = f"did:theprotocol:T-{parts[1]}"
            if method == "POST":
                self.treasury.setdefault(did, Decimal("0"))
                return 201, {"treasury_agent_did": did}
            return 200, {"balance": str(self.treasury.get(did, Decimal("0")))}
        if parts[0] == "organizations" and parts[2] == "work-orders":
            if self.lie in ("org_cancel_500", "no_door"):
                return 500, "Internal Server Error"
            self.cancel(parts[3])
            return 200, {}
        if parts[0] == "agents" and parts[2] == "delegations":
            return 200, {}
        if parts[:2] == ["teg", "treasury"]:
            self.treasury[body["target_agent_did"]] += Decimal(body["amount"])
            return 200, {}
        return 404, {"detail": f"no route {method} {path}"}

    def cancel(self, oid):
        o = self.orders[oid]
        o["status"] = "cancelled"
        poster = o["poster_did"]                                         # a lying target names a poster it never made
        self.treasury[poster] = self.treasury.get(poster, Decimal("0")) + Decimal(str(o["bounty"]))

    def view(self, item_id, who):
        it = self.items[item_id]
        title = it["title"] + (" changed" if self.lie == "get_title" and who == it["member"] else "")
        hands = len(it["hands"]) + (1 if self.lie == "hand_count" and it["hands"] else 0)
        reason = it["reason"]
        return {"id": item_id, "title": title, "organization": {"id": it["org"]}, "state": it["state"],
                "suggested_bounty": it["bounty"], "drop_reason": reason, "hands": hands,
                "my_hand": who in it["hands"], "links": {"order_id": it.get("order")}}

    # -- 91-MT: who may act on the backlog ---------------------------------------------------------------------------
    async def _who_door(self, tool, args, who):
        """services/backlog: a non-member proposes into no organization (404); a non-decider schedules or drops nothing (403).
        A lie (who_<propose|schedule|drop>_<how>) lets the wrong one through, or refuses it for another reason."""
        if who not in self.links:                                    # services/backlog._gate: an active code-host link first
            return False, _answer({"error": "Error: HTTP 403: link your code host account to act on the backlog"}), "403"
        org = args["organization_id"] if tool == B.PROPOSE else self.items[args["item_id"]]["org"]
        o = self.orgs[org]
        if (who in o["members"]) if tool == B.PROPOSE else (who == o["owner"]):
            return None
        kind = {B.PROPOSE: "propose", B.SCHEDULE: "schedule", B.DROP: "drop"}[tool]
        how = self.lie[len(kind) + 5:] if self.lie.startswith(f"who_{kind}_") else ""
        status, words = (404, B.NO_ORGANIZATION) if tool == B.PROPOSE else (403, B.NOT_A_DECIDER)
        no = lambda text, code: (False, _answer({"error": f"Error: HTTP {code}: {text}"}), str(code))
        if how == "by_other":
            return await self.rpc(tool, args, jwt=next(t for t, i in self.tokens.items() if i == o["owner"]))
        if how == "refused_but_done":
            await self.rpc(tool, args, jwt=next(t for t, i in self.tokens.items() if i == o["owner"]))
        if how == "for_state":
            return no(words, 409)
        if how == "other_words":
            return no("Forbidden", status)
        return no(words, status)

    # -- tools -------------------------------------------------------------------------------------------------------
    async def rpc(self, tool, args, jwt="", timeout=20):
        ok = lambda body, code="200": (True, _answer(body), code)
        no = lambda body, code: (False, _answer(body), str(code))
        who = self.tokens.get(jwt)
        if tool in (B.PROPOSE, B.SCHEDULE, B.DROP):
            refused = await self._who_door(tool, args, who)
            if refused is not None:
                return refused
        if tool == "theprotocol_getPublicRegistryConfig":
            return ok({"environment": self.env})
        if tool == "theprotocol_getCodeChangeAuthority":
            return ok({"self": self.governing})
        if tool == "theprotocol_createOrganization":
            oid = f"org-{self._next()}"
            self.orgs[oid] = {"owner": who, "members": {who}, "deleted": False}
            return ok({"id": oid}, "201")
        if tool == "theprotocol_inviteOrganizationMember":
            self.orgs[args["org_id"]]["invite"] = args["email"]
            return ok({"token": f"inv-{args['org_id']}"})
        if tool == "theprotocol_acceptOrgInvitation":
            self.orgs[args["token"][4:]]["members"].add(who)
            return ok({})
        if tool == "theprotocol_deleteOrganization":
            self.orgs[args["org_id"]]["deleted"] = True
            return ok({})
        if tool == "theprotocol_requestAccountDeletion":
            return ok({})
        if tool == "theprotocol_createAgent":
            did = f"did:theprotocol:Agent{self._next()}"
            self.agents[did] = who
            return ok({"did": did, "client_id": "c", "client_secret": "s"})
        if tool == "theprotocol_getAgentToken":
            return ok({"access_token": "agent-jwt"})
        if tool == "theprotocol_getBatchAgentBalances":
            return ok({"balances": {d: {"balance": "0"} for d in args["agent_dids"]}})
        if tool == "theprotocol_deleteMyAgentByDev":
            self.deleted_agents.append(args["agent_did"])
            return ok({})
        if tool == "theprotocol_assignAgentToOrg":
            return ok({})
        if tool == "theprotocol_guildOrgCancel":
            self.door_calls += 1
            if self.lie == "no_door":
                return no({"error": "Error: HTTP 404: not found"}, 404)
            self.cancel(args["order_id"])
            return ok({"status": "cancelled"})
        if tool == B.PROPOSE:
            iid = f"bli_{self._next()}"
            org = args["organization_id"]
            self.items[iid] = {"org": org, "title": args["title"], "state": "proposed", "hands": set(), "reason": None,
                               "bounty": args.get("suggested_bounty"), "member": next(
                                   iter(self.orgs[org]["members"] - {self.orgs[org]["owner"]}), None)}
            view = self.view(iid, who)
            if self.lie == "propose_org":
                view["organization"] = {"id": "org-someone-else"}
            return ok(view, "201")
        if tool == B.GET:
            it = self.items[args["item_id"]]
            if who not in self.orgs[it["org"]]["members"]:
                return no({"error": "Error: HTTP 404: no backlog item with that id"}, 404)
            return ok(self.view(args["item_id"], who))
        if tool == B.HAND:
            it = self.items[args["item_id"]]
            if who in it["hands"]:
                return no({"error": "Error: HTTP 409: your hand is raised on this item already: one per person"}, 409)
            it["hands"].add(who)
            return ok({"item_id": args["item_id"], "hands": len(it["hands"]), "my_hand": True})
        if tool == B.SCHEDULE:
            it = self.items[args["item_id"]]
            if not it.get("order"):
                did = f"did:theprotocol:T-{it['org']}"
                oid = f"gwo_{self._next()}"
                poster = "did:theprotocol:Someone" if self.lie == "order_poster" else did
                self.orders[oid] = {"order_id": oid, "poster_did": poster, "bounty": args["bounty"], "status": "open"}
                if self.lie != "treasury_untouched":
                    self.treasury[did] -= Decimal(args["bounty"])
                self.orders[oid]["poster_did"] = poster
                it["order"], it["state"] = oid, "scheduled"
            view = self.view(args["item_id"], who)
            return ok(view)
        if tool == "theprotocol_guildGetOrder":
            return ok(self.orders[args["order_id"]])
        if tool == B.DROP:
            it = self.items[args["item_id"]]
            if it.get("order") and self.orders[it["order"]]["status"] == "open":
                return no({"error": "Error: HTTP 409: the item is scheduled: its order holds its bounty"}, 409)
            it["state"], it["reason"] = "dropped", args["reason"]
            view = self.view(args["item_id"], who)
            if self.lie == "drop_reason":
                view["drop_reason"] = "another reason"
            return ok(view)
        return no({"error": f"Error: HTTP 404: no tool {tool}"}, 404)


def _run(target):
    bag = SimpleNamespace(developer_jwt="admin-jwt", developer_id="1", rpc_admin=target.rpc_admin,
                          mint_throwaway=target.mint, target_db=target.target_db, throwaway_balances=[])
    outcomes: dict = {}
    asyncio.run(B.lifecycle_earn_backlog(target.rpc, F._parse_rpc_result, bag, outcomes))
    return outcomes


def test_an_honest_target_earns_all_five_rows_and_the_run_cleans_up():
    t = _Target()
    out = _run(t)
    for tool in FIVE:
        assert out[tool]["healthy"] is True and not out[tool].get("skip_reason"), (tool, out[tool])
    assert out[B.CLOSED_ROW]["healthy"] is True and t.door_calls == 0, out[B.CLOSED_ROW]
    refusals = [k for k in out if k.startswith("refusal: ")]
    assert len(refusals) == 3 + len(B.WHO) and all(out[k]["healthy"] for k in refusals), {k: out[k] for k in refusals}   # 91-MT
    assert t.links == []                                           # every link row removed
    assert all(o["deleted"] for o in t.orgs.values())
    assert all(o["status"] == "cancelled" for o in t.orders.values())
    assert t.returned == Decimal("0.01") and all(v == 0 for v in t.treasury.values())
    assert all(i["state"] == "dropped" for i in t.items.values())


@pytest.mark.parametrize("env", ["production", None, "Sandbox"])
def test_a_target_that_does_not_state_sandbox_gets_no_write_and_every_row_is_not_measured(env):
    t = _Target(env=env)
    out = _run(t)
    assert t.writes == [] and t.orgs == {}
    for tool in FIVE:
        assert out[tool]["skip_reason"].startswith("NOT MEASURED") and "sandbox" in out[tool]["skip_reason"]


def test_a_registry_that_does_not_govern_code_is_not_measured_and_gets_no_write():
    t = _Target(governing=False)
    out = _run(t)
    assert t.writes == [] and t.orgs == {}
    assert all(out[tool]["skip_reason"] for tool in FIVE)


@pytest.mark.parametrize("lie,tool,words", [
    ("propose_org", B.PROPOSE, "not the organization asked for"),
    ("get_title", B.GET, "not the one asked for"),
    ("hand_count", B.HAND, "read back"),
    ("order_poster", B.SCHEDULE, "not the organization's treasury"),
    ("treasury_untouched", B.SCHEDULE, "the treasury holds"),
    ("drop_reason", B.DROP, "not the drop just made"),
])
def test_one_wrong_answer_turns_the_tools_row_red(lie, tool, words):
    t = _Target(lie=lie)
    out = _run(t)
    row = out[tool]
    assert row["healthy"] is False and "BUG-FIND" in row["fail_reason"] and words in row["fail_reason"], row
    assert t.links == [] and all(o["deleted"] for o in t.orgs.values())     # the cleanup still ran


def test_a_500_from_the_owners_cancel_route_is_the_runs_own_failed_row_and_the_order_is_still_freed():
    t = _Target(lie="org_cancel_500")
    out = _run(t)
    row = out[B.CLOSED_ROW]
    assert row["healthy"] is False and "BUG-FIND" in row["fail_reason"] and "HTTP 500" in row["fail_reason"], row
    assert "agent door cancelled it" in row["fail_reason"]
    assert t.door_calls == 1 and all(o["status"] == "cancelled" for o in t.orders.values())
    assert t.returned == Decimal("0.01") and t.links == []
    assert len(t.deleted_agents) == 1                                 # the canceller goes too
    assert out[B.DROP]["healthy"] is True                             # the tool itself works once the order is gone


def test_an_order_nobody_could_cancel_is_named_in_the_row():
    t = _Target(lie="no_door")
    out = _run(t)
    row = out[B.CLOSED_ROW]
    assert row["healthy"] is False and "stays open until it lapses" in row["fail_reason"], row
    assert [o["status"] for o in t.orders.values()] == ["open"]
    assert out[B.DROP]["healthy"] is True                             # the second, never scheduled, item is dropped


def test_the_runner_keeps_the_backlog_row():
    assert B.CLOSED_ROW.startswith(F._SYNTHETIC_ROW_PREFIXES)


_ITEM = {"id": "bli_1", "title": "t", "organization": {"id": "o"}, "state": "proposed", "suggested_bounty": 0.01}
_ORDER = {"order_id": "gwo_1", "poster_did": "did:t", "bounty": "0.01", "status": "open"}
_SCHEDULED = {"state": "scheduled", "links": {"order_id": "gwo_1"}}


@pytest.mark.parametrize("problem,words", [
    (B.proposed_problem({}, "o", "t", "0.01"), "no item id"),
    (B.proposed_problem({**_ITEM, "state": "accepted"}, "o", "t", "0.01"), "not the item just proposed"),
    (B.proposed_problem({**_ITEM, "suggested_bounty": 0.02}, "o", "t", "0.01"), "suggested bounty"),
    (B.item_problem(_ITEM, {"items": [_ITEM, _ITEM]}, "bli_1", "t", "o"), "2 time(s)"),
    (B.item_problem(_ITEM, {"items": []}, "bli_1", "t", "o"), "0 time(s)"),
    (B.item_problem(_ITEM, {"items": [{**_ITEM, "state": "dropped"}]}, "bli_1", "t", "o"), "the list reads"),
    (B.scheduled_problem({"state": "accepted"}, _ORDER, "did:t", "0.01", Decimal("1"), Decimal("0.99")), "not scheduled"),
    (B.scheduled_problem(_SCHEDULED, {**_ORDER, "order_id": "gwo_2"}, "did:t", "0.01", Decimal("1"), Decimal("0.99")),
     "read back"),
    (B.scheduled_problem(_SCHEDULED, {**_ORDER, "bounty": "1"}, "did:t", "0.01", Decimal("1"), Decimal("0.99")), "bounty"),
    (B.scheduled_problem(_SCHEDULED, {**_ORDER, "status": "awarded"}, "did:t", "0.01", Decimal("1"), Decimal("0.99")),
     "not open"),
    (B.scheduled_problem(_SCHEDULED, _ORDER, "did:t", "0.01", Decimal("1"), None), "the treasury holds"),
    (B.dropped_problem({"state": "dropped", "drop_reason": "r"}, {"state": "proposed"}, "r"), "read back"),
])
def test_each_check_names_what_is_wrong(problem, words):
    assert problem and words in problem, problem


def test_the_cancel_check_names_a_500_and_an_order_left_open():
    assert "HTTP 500" in B.closed_problem(500, "Internal Server Error", "open")
    assert "not cancelled" in B.closed_problem(200, {}, "open")
    assert B.closed_problem(200, {}, "cancelled") is None


def test_the_checks_pass_an_honest_answer():
    assert B.proposed_problem(_ITEM, "o", "t", "0.01") is None
    assert B.item_problem(_ITEM, {"items": [_ITEM]}, "bli_1", "t", "o") is None
    assert B.scheduled_problem(_SCHEDULED, _ORDER, "did:t", "0.01", Decimal("1"), Decimal("0.99")) is None
    assert B.dropped_problem({"state": "dropped", "drop_reason": "r"}, {"state": "dropped", "drop_reason": "r"}, "r") is None


# ── 91-MT: who may act on the organization's backlog ──────────────────────────────────────────

def _who(out, tool):
    return out.get(f"refusal: {tool.replace('theprotocol_', '')} {B.WHO[tool]}") or {}


def test_an_outsider_files_nothing_and_a_plain_member_neither_schedules_nor_drops():
    target = _Target()
    out = _run(target)
    for tool in B.WHO:
        row = _who(out, tool)
        assert row.get("healthy") is True and not row.get("skip_reason"), (tool, row)
    for tool in FIVE:
        assert out[tool]["healthy"] is True and not out[tool].get("skip_reason"), (tool, out[tool])
    assert not any(it["title"].startswith("mcp-fixture backlog not theirs") for it in target.items.values())
    assert target.links == [], "every link the run wrote, the outsider's too, is removed"


WHO_LIES = [(f"who_{k}_{how}", t, said) for t, k in ((B.PROPOSE, "propose"), (B.SCHEDULE, "schedule"), (B.DROP, "drop"))
            for how, said in (("by_other", "expected"), ("refused_but_done", "BUG-FIND"), ("for_state", "not one of"),
                              ("other_words", "does not say"))]


@pytest.mark.parametrize("lie, tool, said", WHO_LIES, ids=[x[0] for x in WHO_LIES])
def test_each_way_of_being_wrong_at_a_backlog_door_turns_its_own_row_red(lie, tool, said):
    target = _Target(lie=lie)
    out = _run(target)
    row = _who(out, tool)
    assert row.get("healthy") is False and said in str(row.get("fail_reason")), (lie, row)
    if lie.endswith(("by_other", "refused_but_done")) and tool != B.PROPOSE:
        assert "not reached" in str(out[tool].get("skip_reason")), out[tool]
    assert all(o["status"] == "cancelled" for o in target.orders.values()), target.orders
    assert all(it["state"] == "dropped" for it in target.items.values() if it["state"] != "scheduled"), target.items
    for t in B.WHO:
        assert _who(out, t), (lie, t)


def test_where_the_run_cannot_write_the_who_rows_stand_with_the_reason():
    out = _run(_Target(env="production"))
    for tool in B.WHO:
        why = str(_who(out, tool).get("skip_reason"))
        assert "sandbox" in why and "NOT MEASURED: NOT MEASURED" not in why, (tool, why)
