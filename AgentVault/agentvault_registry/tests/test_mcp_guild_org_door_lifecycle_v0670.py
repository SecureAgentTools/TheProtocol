"""V0670 70-T1 (Guild gwo_1bd85e63b3fd757e5661e697): the organization's agent door earns its lifecycle rows
(earned_agent_public.lifecycle_earned_guild_org_door).

The seven tools of V0669's agent door (guildOrgPost, guildOrgAward, guildOrgSetRoom, guildOrgVerify, guildOrgCancel, guildOrgDisputePayout,
guildOrgEndHeldPayout) had no contract and no row: the sweep could not call a route that needs an organization, its treasury and an agent holding
the organization's guild.post_for_org grant. Where the target itself states "sandbox", the lifecycle founds an organization with a throwaway owner,
gives it a treasury of its own, funds it with dust, assigns an agent of the owner's and grants it guild.post_for_org on the organization's word, then
performs the door's five success legs on the Guild's own routes (post, set the room, award, verify and pay, cancel). The two payout tools need a worker
on ANOTHER registry (a ruling's payout, a held payout) and stay NOT MEASURED with that reason: K1 (federation_suite) walks the cross-registry leg.
A fake registry keeps the door's rules; every control makes one of them false and the row it feeds must fail. RED before: the lifecycle did not exist.
"""
from __future__ import annotations

import asyncio
import json
from decimal import Decimal
from types import SimpleNamespace

import pytest

from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as F
from agentvault_registry.api_tests.contracts import earned_agent_public as E
from agentvault_registry.api_tests.contracts import earned_fixtures as ef
from agentvault_registry.api_tests.contracts.mcp_contracts import get_contract

TOOLS = ["theprotocol_guildOrgPost", "theprotocol_guildOrgAward", "theprotocol_guildOrgSetRoom", "theprotocol_guildOrgVerify",
         "theprotocol_guildOrgCancel", "theprotocol_guildOrgDisputePayout", "theprotocol_guildOrgEndHeldPayout"]
MEASURED = TOOLS[:5]
NOT_MEASURED = TOOLS[5:]
DUST = Decimal("0.01")
CLOSED = "guild_org: every order the run opened ends settled or cancelled"
TREASURY = "guild_org: the treasury ends down the settled bounty and nothing else"


def _answer(payload):
    return {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps(payload)}]}}


class _World:
    """The registry as the lifecycle sees it: an organization with a treasury, the agent door's rules, the Guild's orders."""

    def __init__(self, *, env="sandbox", door_on=True, grant=True, replay_makes_second=False, treasury_not_debited=False, cancel_not_refunded=False,
                 verify_pays_nobody=False, room_not_named=False, post_names_other_poster=False, verify_settles_nothing=False, member_unassigned=False,
                 **payout_lies):
        self.env, self.door_on, self.grant = env, door_on, grant
        self.replay_makes_second, self.treasury_not_debited = replay_makes_second, treasury_not_debited
        self.cancel_not_refunded, self.verify_pays_nobody = cancel_not_refunded, verify_pays_nobody
        self.room_not_named, self.post_names_other_poster = room_not_named, post_names_other_poster
        self.verify_settles_nothing = verify_settles_nothing
        self.member_unassigned, self.payout_lies = member_unassigned, payout_lies     # 91-MT group 1
        self.org, self.treasury_did, self.treasury = "org-1", "did:treasury", Decimal(0)
        self.orders, self.bids, self.keys, self.calls, self.n = {}, {}, {}, [], 0
        self.assigned, self.granted, self.org_deleted = set(), False, False

    def _order_or(self, args):
        return self.orders.get(args.get("order_id"))

    async def rpc(self, tool, args, jwt="", timeout=20):
        self.calls.append((tool, dict(args)))
        if tool == "theprotocol_getPublicRegistryConfig":
            cfg = {} if self.env is None else {"environment": self.env}
            return True, _answer(cfg), "200"
        if tool == "theprotocol_createOrganization":
            return True, _answer({"id": self.org, "name": args["name"]}), "201"
        if tool == "theprotocol_assignAgentToOrg":
            if self.member_unassigned and args["agent_did"] == "did:member":
                return False, _answer({"error": "HTTP 409: the agent belongs to another organization"}), "409"
            self.assigned.add(args["agent_did"])
            return True, _answer({"ok": True}), "200"
        if tool == "theprotocol_deleteOrganization":
            self.org_deleted = True
            return True, _answer({"ok": True}), "200"
        if tool == "theprotocol_getBatchAgentBalances":
            return True, _answer({"balances": {d: {"balance": "0"} for d in args["agent_dids"]}}), "200"
        if tool == "theprotocol_sendChatMessage":
            return True, _answer({"conversation_id": "conv-1"}), "200"
        if tool == "theprotocol_guildGetOrder":
            o = self._order_or(args)
            return (True, _answer({"order": dict(o)}), "200") if o else (False, _answer({"detail": "Order not found"}), "404")
        if tool == "theprotocol_guildBid":
            self.n += 1
            self.bids[self.n] = args["order_id"]
            return True, _answer({"bid_id": self.n, "bidder": "did:worker"}), "200"
        if tool == "theprotocol_guildSubmitWork":
            self.orders[args["order_id"]]["status"] = "submitted"
            return True, _answer({"status": "submitted"}), "200"
        if tool.startswith("theprotocol_guildOrg"):
            if not self.door_on:
                return False, _answer({"error": "HTTP 404: Not Found"}), "404"
            return await self._door(tool, args)
        raise AssertionError(f"unexpected tool {tool}")

    async def _door(self, tool, args):
        assert args["org_id"] == self.org, "the door is asked about the organization the run founded"
        if tool == "theprotocol_guildOrgPost":
            key = args["idempotency_key"]
            if key in self.keys and not self.replay_makes_second:
                return True, _answer(dict(self.keys[key])), "200"
            self.n += 1
            oid = f"gwo_{self.n}"
            self.orders[oid] = {"id": oid, "status": "open", "announce_conversation_id": None, "bounty": args["bounty"]}
            if not self.treasury_not_debited:
                self.treasury -= Decimal(args["bounty"])
            res = {"ok": True, "order_id": oid, "status": "open", "org_id": self.org,
                   "poster_did": "did:other" if self.post_names_other_poster else self.treasury_did, "commissioned_by": "did:commissioner"}
            self.keys[key] = res
            return True, _answer(dict(res)), "200"
        o = self.orders.get(args["order_id"])
        if o is None:
            return False, _answer({"error": "HTTP 404: Order not found"}), "404"
        if tool == "theprotocol_guildOrgSetRoom":
            if not self.room_not_named:
                o["announce_conversation_id"] = args["room_id"]
            return True, _answer({"ok": True, "order_id": args["order_id"], "room_id": args["room_id"]}), "200"
        if tool == "theprotocol_guildOrgAward":
            assert self.bids.get(args["bid_id"]) == args["order_id"], "the bid is the worker's on this order"
            o["status"] = "awarded"
            return True, _answer({"status": "awarded"}), "200"
        if tool == "theprotocol_guildOrgVerify":
            assert o["status"] == "submitted"
            if not self.verify_settles_nothing or o.get("verified_once"):
                o["status"] = "settled"
            o["verified_once"] = True
            return True, _answer({"status": "settled"}), "200"
        if tool in ("theprotocol_guildOrgDisputePayout", "theprotocol_guildOrgEndHeldPayout"):
            return self._payout(tool, args, o)
        if tool == "theprotocol_guildOrgCancel":
            assert o["status"] == "open"
            o["status"] = "cancelled"
            if not self.cancel_not_refunded:
                self.treasury += Decimal(o["bounty"])
            return True, _answer({"ok": True, "order_id": args["order_id"], "status": "cancelled"}), "200"
        raise AssertionError(tool)

    def _payout(self, tool, args, o):
        """91-MT group 1: routers/org_commission asks who first (the organization's own agent; for the ruling's payout its grant),
        then the order's state. A lie names the door and the asker it lets through or refuses wrongly."""
        door = "dispute" if tool.endswith("DisputePayout") else "held"
        asker = {"jwt-commissioner": "commissioner", "jwt-member": "member", "jwt-worker": "worker"}[args["agent_jwt"]]
        lie = lambda what: self.payout_lies.get(f"{door}_{asker}_{what}")      # noqa: E731
        did = f"did:{asker}"
        if lie("through"):
            o["status"] = "settled"
            return True, _answer({"ok": True, "order_id": o["id"], "status": "settled"}), "200"
        if lie("done"):
            o["status"] = "resolving"
        if lie("words"):                 # the status the row expects, in other words
            return (False, _answer({"error": "HTTP 409: Order is busy"}), "409") if asker == "commissioner" else \
                (False, _answer({"error": "HTTP 403: Forbidden"}), "403")
        if did not in self.assigned:
            return False, _answer({"error": "HTTP 403: only the organization's own agents commission for it"}), "403"
        if door == "dispute" and asker != "commissioner":
            return False, _answer({"error": "HTTP 403: commissioning for this organization needs its guild.post_for_org grant"}), "403"
        if door == "dispute":
            return False, _answer({"error": f"HTTP 409: Order is {o['status']}, not resolved"}), "409"
        return False, _answer({"error": f"HTTP 409: Order is {o['status']}: no payout of it is held"}), "409"

    async def rest(self, bag, parse, method, endpoint, body=None, **kw):
        self.calls.append((method, endpoint))
        if endpoint == f"/api/v1/organizations/{self.org}/treasury" and method == "POST":
            return 201, {"treasury_agent_did": self.treasury_did}
        if endpoint == f"/api/v1/organizations/{self.org}/treasury" and method == "GET":
            return 200, {"treasury_agent_did": self.treasury_did, "balance": format(self.treasury, "f"), "exists": True}
        if endpoint == "/api/v1/teg/treasury/fund-agent":
            assert body["target_agent_did"] == self.treasury_did
            self.treasury += Decimal(body["amount"])
            return 200, {"ok": True}
        if endpoint == "/api/v1/agents/did:commissioner/delegations":
            assert body["principal_type"] == "org" and body["permissions"] == ["guild.post_for_org"], body
            if not self.grant:
                return 403, {"detail": "An organization never delegates ['guild.post_for_org']: they stay per-agent grants"}
            self.granted = True
            return 200, {"ok": True}
        if endpoint == f"/api/v1/organizations/{self.org}/treasury/fund":
            return 200, {"ok": True}
        raise AssertionError(f"unexpected call {method} {endpoint}")


def _run(monkeypatch, world):
    closed = []

    class _Throwaways:
        def __init__(self, *a, **k):
            pass

        async def developer(self, role, verify=True):
            return {"access_token": f"dev-{role}", "developer_id": 9}

        async def agent(self, dev, label=""):
            did = {"commissioner": "did:commissioner", "worker": "did:worker", "peer": "did:peer", "member": "did:member"}[label]
            return {"did": did, "agent_jwt": f"jwt-{label}", "owner_jwt": dev.get("access_token")}

        async def close(self):
            closed.append(True)

    async def backstop(bag, parse, did, owner_jwt=None):
        world.calls.append(("backstop", did))
        return None

    monkeypatch.setattr(ef, "Throwaways", _Throwaways)
    monkeypatch.setattr(E, "_rest", world.rest)
    monkeypatch.setattr(E, "_backstop", backstop)
    bag = SimpleNamespace(developer_jwt="admin-dev", developer_id="1", rpc_admin=None, flow_values={})
    outcomes = {}
    asyncio.run(E.lifecycle_earned_guild_org_door(world.rpc, F._parse_rpc_result, bag, outcomes))
    return outcomes, closed


def _healthy(out, tool):
    return out[tool]["healthy"] is True and not out[tool].get("skip_reason")


def test_the_five_success_legs_are_healthy_and_the_two_payout_tools_say_why_they_are_not_measured(monkeypatch):
    w = _World()
    out, closed = _run(monkeypatch, w)
    for t in MEASURED:
        assert _healthy(out, t), (t, out.get(t))
    for t in NOT_MEASURED:
        assert str(out[t]["skip_reason"]).startswith("NOT MEASURED") and "another registry" in out[t]["skip_reason"], out[t]
        assert out[t]["healthy"] is False
    assert out[CLOSED]["healthy"] is True and out[TREASURY]["healthy"] is True
    assert w.granted and "did:commissioner" in w.assigned and w.org_deleted and closed == [True]
    assert {o["status"] for o in w.orders.values()} <= {"settled", "cancelled"}, "every order the run opened is closed"
    assert sorted(o["status"] for o in w.orders.values()).count("settled") == 1


def test_the_post_is_asked_once_more_under_the_same_key_and_answers_the_same_order(monkeypatch):
    w = _World()
    _run(monkeypatch, w)
    posts = [a for t, a in w.calls if t == "theprotocol_guildOrgPost"]
    keys = [a["idempotency_key"] for a in posts]
    assert len(keys) == len(set(keys)) + 1, "one key is sent twice (the replay), the others are distinct"
    assert all(a["bounty"] == "0.01" for a in posts)


@pytest.mark.parametrize("kw,word", [({"replay_makes_second": True}, "replay"), ({"post_names_other_poster": True}, "poster"),
                                     ({"treasury_not_debited": True}, "treasury")])
def test_CONTROL_a_door_that_breaks_a_post_rule_fails_the_posts_row(monkeypatch, kw, word):
    out, _ = _run(monkeypatch, _World(**kw))
    failed = [t for t in (*MEASURED, CLOSED, TREASURY) if out[t]["healthy"] is False and not out[t].get("skip_reason")]
    assert failed, f"no row failed for {kw}"
    assert any(word in str(out[t].get("fail_reason")) for t in failed), [(t, out[t].get("fail_reason")) for t in failed]


def test_CONTROL_a_room_that_is_not_named_is_a_bug_find_on_the_room_row(monkeypatch):
    out, _ = _run(monkeypatch, _World(room_not_named=True))
    assert out["theprotocol_guildOrgSetRoom"]["healthy"] is False and "announce_conversation_id" in str(out["theprotocol_guildOrgSetRoom"]["fail_reason"])


def test_CONTROL_a_verify_that_answers_settled_and_settles_nothing_is_a_bug_find_on_its_row(monkeypatch):
    """90-MW: the order is read back after the verify; the cleanup's second verify then closes it."""
    out, _ = _run(monkeypatch, _World(verify_settles_nothing=True))
    row = out["theprotocol_guildOrgVerify"]
    assert row["healthy"] is False and "the order reads 'submitted' afterwards" in str(row["fail_reason"]), row


def test_CONTROL_a_cancel_that_does_not_refund_ends_the_treasury_short(monkeypatch):
    out, _ = _run(monkeypatch, _World(cancel_not_refunded=True))
    assert out[TREASURY]["healthy"] is False and "refund" in str(out[TREASURY]["fail_reason"]) or "short" in str(out[TREASURY]["fail_reason"])


@pytest.mark.parametrize("kw,word", [({"env": "production"}, "sandbox"), ({"env": None}, "sandbox"), ({"door_on": False}, "ORG_AGENT_COMMISSION_ENABLED"),
                                     ({"grant": False}, "guild.post_for_org")])
def test_where_it_must_not_run_or_cannot_it_posts_nothing_and_says_why(monkeypatch, kw, word):
    w = _World(**kw)
    out, _ = _run(monkeypatch, w)
    for t in TOOLS:
        assert str(out[t]["skip_reason"]).startswith("NOT MEASURED") and word in out[t]["skip_reason"], (t, out[t])
    assert not w.orders


def test_every_tool_has_a_contract_that_keeps_the_sweeps_refusal_and_names_the_lifecycle():
    for t in TOOLS:
        c = get_contract(t)
        assert c.tier == "2" and c.expect_status == "error_4xx", t
        assert "earned_guild_org_door" in (c.success_path_unmeasured or ""), t
        assert not c.skip_reason, f"{t} is called (a refusal that writes nothing), never skipped"


def test_the_lifecycle_is_registered_and_its_row_prefix_is_kept_by_the_sweep():
    assert "earned_guild_org_door" in {lc["name"] for lc in E.LIFECYCLES}
    kept = dict(F.kept_lifecycle_rows({CLOSED: {"healthy": True, "status_code": 200}}, set(), set(), lambda _n: False))
    assert CLOSED in kept, "a prefix missing from the sweep's list drops the row unread"


# 91-MT group 1: who may not at the two payout doors, on the run's own open order
WHO = {("dispute", "worker"): "refusal: guildOrgDisputePayout by an agent that is not the organization's",
       ("held", "worker"): "refusal: guildOrgEndHeldPayout by an agent that is not the organization's",
       ("dispute", "member"): "refusal: guildOrgDisputePayout by the organization's agent without its grant",
       ("dispute", "commissioner"): "refusal: guildOrgDisputePayout by its commissioner on an open order",
       ("held", "commissioner"): "refusal: guildOrgEndHeldPayout by its commissioner on an open order"}


def _ok(row):
    return bool(row) and row.get("healthy") is True and not row.get("skip_reason")


def test_91mt_each_payout_door_refuses_who_may_not_and_the_commissioner_meets_the_orders_state(monkeypatch):
    w = _World()
    out, _ = _run(monkeypatch, w)
    for name in WHO.values():
        assert _ok(out.get(name)), (name, out.get(name))
    assert "did:member" in w.assigned
    asked = [(t, a["agent_jwt"]) for t, a in w.calls if t in ("theprotocol_guildOrgDisputePayout", "theprotocol_guildOrgEndHeldPayout")]
    assert len(asked) == 5 and {a for _t, a in asked} == {"jwt-worker", "jwt-member", "jwt-commissioner"}, asked
    assert all(_ok(out[t]) for t in MEASURED) and _ok(out[CLOSED]) and _ok(out[TREASURY])


LIES = [(door, asker, what) for (door, asker) in WHO for what in ("through", "done", "words")]


@pytest.mark.parametrize("door, asker, what", LIES)
def test_91mt_each_wrong_door_turns_its_own_who_row_red_and_no_other(monkeypatch, door, asker, what):
    out, _ = _run(monkeypatch, _World(**{f"{door}_{asker}_{what}": True}))
    name = WHO[(door, asker)]
    row = out[name]
    assert row["healthy"] is False and not row.get("skip_reason"), row
    said = str(row.get("fail_reason"))
    assert {"through": "expected 4xx", "done": "BUG-FIND", "words": "does not say"}[what] in said, said
    assert [n for n in WHO.values() if n != name and not _ok(out.get(n))] == [], "each row is held to the order as it read right before"


def test_91mt_a_member_that_could_not_be_assigned_leaves_its_row_unmeasured_and_the_rest_stand(monkeypatch):
    out, _ = _run(monkeypatch, _World(member_unassigned=True))
    member = out[WHO[("dispute", "member")]]
    assert "could not be assigned" in str(member.get("skip_reason")), member
    assert all(_ok(out[n]) for k, n in WHO.items() if k != ("dispute", "member"))


@pytest.mark.parametrize("kw,word", [({"env": "production"}, "sandbox"), ({"door_on": False}, "flow ended")])
def test_91mt_where_the_flow_never_asks_every_who_row_says_why(monkeypatch, kw, word):
    out, _ = _run(monkeypatch, _World(**kw))
    for name in WHO.values():
        assert str(out[name].get("skip_reason", "")).startswith("NOT MEASURED") and word in out[name]["skip_reason"], (name, out[name])
