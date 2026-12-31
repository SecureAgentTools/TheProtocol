"""V0669 K1 (Guild gwo_bdf897783525d68ae2b64e06): the federation-suite test of an organization's order through its AGENT DOOR, awarded to a firm
on the other registry and paid (federation_suite/tests/test_org_agent_door_cross_registry_economic.py).

It runs on the sandbox pair once the sandbox runs V0669 (session-release says when). Here: its judgments, each with a control, and the whole flow
against a scripted pair that keeps the money: the organization's treasury on Alpha, the firm's on Beta, the order's state machine, the agent's
limit and the organization's audit. RED before: the module did not exist (the import fails); on V0668's sandbox the door answers 404 and the test
FAILS at its first call, naming the step (pinned below by the scripted door-off pair).
"""
from __future__ import annotations

import asyncio
import pytest

from agentvault_registry.api_tests.federation_suite import throwaways
from agentvault_registry.api_tests.federation_suite.rig import AssertionResult, PreconditionUnmet
from agentvault_registry.api_tests.federation_suite.tests import test_org_agent_door_cross_registry_economic as K

A, AA, B, BA = "sandbox-A", "sandbox-A-admin", "sandbox-B", "sandbox-B-admin"


# ── the judgments, and the controls that must fail ────────────────────────────────────────────────────────────────────────────────

def test_the_money_is_right_when_the_org_is_down_the_bounty_the_firm_is_up_less_its_fee_and_delta_is_zero_on_both():
    out = K.judge_money(bounty=5.0, org_treasury={"before": 40.0, "after": 35.0}, firm_treasury={"before": 0.0, "after": 4.975},
                        delta_a=0.0, delta_b=0.0)
    assert out["ok"] is True and out["org_spent"] == 5.0 and out["firm_gained"] == 4.975


def test_CONTROL_a_payout_that_lands_on_the_wrong_registry_fails():
    """The payout leg asserting the wrong registry: the organization paid, the money 'landed' on ALPHA (the firm's Beta treasury never moved)."""
    out = K.judge_money(bounty=5.0, org_treasury={"before": 40.0, "after": 35.0}, firm_treasury={"before": 0.0, "after": 0.0},
                        delta_a=0.0, delta_b=0.0)
    assert out["ok"] is False and out["firm_up_by_the_bounty_less_its_fee"] is False and out["org_down_by_the_bounty"] is True


@pytest.mark.parametrize("org,firm,da,db,key", [
    ({"before": 40.0, "after": 36.0}, {"before": 0.0, "after": 4.975}, 0.0, 0.0, "org_down_by_the_bounty"),      # the treasury paid less than the bounty
    ({"before": 40.0, "after": 35.0}, {"before": 0.0, "after": 5.5}, 0.0, 0.0, "firm_up_by_the_bounty_less_its_fee"),   # more than the bounty
    ({"before": 40.0, "after": 35.0}, {"before": 0.0, "after": 3.0}, 0.0, 0.0, "firm_up_by_the_bounty_less_its_fee"),   # a fee above the ceiling
    ({"before": 40.0, "after": 35.0}, {"before": 0.0, "after": 4.975}, 0.5, 0.0, "delta_a_zero"),
    ({"before": 40.0, "after": 35.0}, {"before": 0.0, "after": 4.975}, 0.0, None, "delta_b_zero"),                 # unreadable is not zero
])
def test_each_leg_is_judged_alone(org, firm, da, db, key):
    out = K.judge_money(bounty=5.0, org_treasury=org, firm_treasury=firm, delta_a=da, delta_b=db)
    assert out["ok"] is False and out[key] is False


def test_an_unread_treasury_is_named_and_never_a_zero():
    out = K.judge_money(bounty=5.0, org_treasury={"before": 40.0, "after": None}, firm_treasury={"before": 0.0, "after": 4.975}, delta_a=0.0, delta_b=0.0)
    assert out["ok"] is False and out["unread"] == ["the organization's treasury after"]


def _ev(t, **data):
    return {"event_type": t, "data": data}


def test_the_audit_lists_the_post_the_award_and_the_verification_of_this_order():
    ev = [_ev("OrganizationWorkOrderPosted", order_id="gwo_1"), _ev("OrganizationWorkOrderAwarded", oid="gwo_1"),
          _ev("OrganizationWorkOrderVerified", oid="gwo_1")]
    assert K.judge_audit(ev, "gwo_1")["ok"] is True


def test_CONTROL_the_audit_of_another_order_or_with_a_row_missing_fails_and_names_what_is_missing():
    ev = [_ev("OrganizationWorkOrderPosted", order_id="gwo_1"), _ev("OrganizationWorkOrderAwarded", oid="gwo_2")]
    out = K.judge_audit(ev, "gwo_1")
    assert out["ok"] is False and out["missing"] == ["OrganizationWorkOrderAwarded", "OrganizationWorkOrderVerified"]
    assert K.judge_audit(None, "gwo_1") == {"unread": True, "ok": False, "missing": list(K._AUDIT_TYPES)}


def test_the_cap_refusal_must_be_the_limits_own_sentence():
    sentence = "procurement limit 2 for this agent: this draw is 5. An org owner can raise it in Settings"
    assert K.cap_refusal_ok(sentence) is True
    for bad in (None, "", "insufficient balance", "procurement limit 2 for this member"):
        assert K.cap_refusal_ok(bad) is False, bad


# ── the whole flow against a scripted pair ────────────────────────────────────────────────────────────────────────────────────────

class _FakeRig:
    async def assert_within(self, *, budget_sec, predicate, description, poll_interval_sec=1.0, capture_state=None):
        for attempt in range(1, 4):
            if await predicate():
                return AssertionResult(True, description, budget_sec, 0.0, attempt, capture_state() if capture_state else None)
        return AssertionResult(False, description, budget_sec, 0.0, 3, capture_state() if capture_state else None,
                               failure_detail="budget exhausted")


class _Pair:
    """Two registries as the K1 flow sees them: organizations and treasuries, the order state machine, the agent door (switch and limit), the
    cross-registry bid and submit, the payout, the delta and the organization's audit."""

    FEE = 0.025

    def __init__(self, *, door=True, cap_enforced=True, payout_lands="B", delta_b=0.0, delta_b_after=None, audit=True, bid_lands=True,
                 any_worker=False, stranger_says=""):
        self.door, self.cap_enforced, self.payout_lands, self.delta_b, self.audit, self.bid_lands = door, cap_enforced, payout_lands, delta_b, audit, bid_lands
        self.any_worker = any_worker        # 91-MT: the host takes a delivery from an agent that is not the order's worker
        self.stranger_says = stranger_says  # 91-MT: or refuses it for another reason, the order unmoved
        self.delta_b_after, self.delta_b_reads = delta_b_after, 0      # delta on Beta after the first read (the precondition's): the money moved and the ledger did not follow
        self.treasury, self.cap, self.orders, self.log, self.n = {}, {}, {}, [], 0
        self.retired = []

    def _id(self, p):
        self.n += 1
        return f"{p}{self.n}"

    async def call(self, rig, label, tool, args):
        self.log.append((label, tool))
        if tool == "adminQueryEventStore":
            if label == BA:
                self.delta_b_reads += 1
                if self.delta_b_after is not None and self.delta_b_reads > 1:
                    return {"status_code": 200, "response": {"delta": self.delta_b_after}}, None
            return {"status_code": 200, "response": {"delta": self.delta_b if label == BA else 0.0}}, None
        if tool == "createOrganization":
            oid = self._id("org-" + label + "-")
            self.treasury[oid] = 0.0
            return {"id": oid}, None
        if tool == "getPublicRegistryConfig":
            return {"registry_name": "Sandbox Alpha"}, None
        if tool == "guildOrgPost":
            if not self.door:
                return None, "guildOrgPost returned HTTP 404: Not Found"
            org, did, bounty = args["org_id"], args["agent_jwt"], float(args["bounty"])
            cap = self.cap.get(org, {}).get(did.replace("jwt-", "did:"))
            if self.cap_enforced and cap is not None and bounty > cap:
                return None, (f"guildOrgPost returned HTTP 403: procurement limit {cap:g} for this agent: this draw is {bounty:g}. "
                              "An org owner can raise it in Settings (procurement_limit_default, or this agent's DID in procurement_limits).")
            self.treasury[org] -= bounty
            oid = self._id("gwo_")
            self.orders[oid] = {"id": oid, "status": "open", "bounty": bounty, "org": org, "bids": []}
            return {"order_id": oid, "status": "open"}, None
        if tool == "guildGetOrder":
            o = self.orders.get(args["order_id"], {})
            return {"order": {"id": o.get("id"), "status": o.get("status"), "worker_did": o.get("worker")},
                    "bids": list(o.get("bids", []))}, None
        if tool == "guildCrossRegistryBid":
            o = self.orders[args["order_id"]]
            if args["action"] == "bid":
                if self.bid_lands:
                    o["bids"].append({"id": 7, "bidder_did": args["agent_jwt"].replace("jwt-", "did:"), "on_behalf_of_org_id": args["on_behalf_of_org_id"]})
                    o["firm_org"] = args["on_behalf_of_org_id"]
                return {"ok": True}, None
            if o["status"] != "awarded":
                return None, f"guildCrossRegistryBid returned HTTP 409: Order is {o['status']}"
            if args["agent_jwt"].replace("jwt-", "did:") != o.get("worker") and not self.any_worker:
                return None, f"guildCrossRegistryBid returned HTTP 403: {self.stranger_says or 'Only the awarded worker can submit'}"
            o["status"] = "submitted"
            return {"ok": True}, None
        if tool == "guildOrgAward":
            o = self.orders[args["order_id"]]
            o["status"] = "awarded"
            o["worker"] = next(b["bidder_did"] for b in o["bids"] if b["id"] == args["bid_id"])
            return {"ok": True}, None
        if tool == "guildOrgVerify":
            o = self.orders[args["order_id"]]
            o["status"] = "settled"
            pay = o["bounty"] * (1 - self.FEE)
            if self.payout_lands == "B":
                self.treasury[o["firm_org"]] += pay
            else:
                self.treasury[o["org"]] += pay          # the money went to the wrong place
            return {"ok": True, "status": "settled"}, None
        if tool == "guildOrgCancel":
            o = self.orders[args["order_id"]]
            o["status"], _ = "cancelled", self.treasury.__setitem__(o["org"], self.treasury[o["org"]] + o["bounty"])
            return {"ok": True}, None
        raise AssertionError(f"the scripted pair was asked an unexpected tool: {tool}")

    async def rest(self, rig, method, endpoint, *, label="sandbox-A-admin", body=None, jwt=None, headers=None):
        self.log.append((label, f"{method} {endpoint}"))
        parts = endpoint.split("?")[0].strip("/").split("/")
        if endpoint == "/api/v1/teg/treasury/fund-agent":
            return 200, {"ok": True}
        if endpoint.startswith("/api/v1/agent-cards/discover"):
            return 200, {"items": [{"agent_did": endpoint.split("q=")[1].split("&")[0], "is_bonded": True}]}
        if parts[:3] == ["api", "v1", "organizations"]:
            org, rest = parts[3], parts[4:]
            if method == "POST" and rest == ["treasury"]:
                return 201, {}
            if method == "GET" and rest == ["treasury"]:
                return 200, {"balance": str(self.treasury[org])}
            if method == "POST" and rest == ["treasury", "remit"]:
                assert headers and headers.get("Idempotency-Key"), "a remit needs its idempotency key"
                self.treasury[org] += float(body["amount"])
                return 200, {}
            if method == "POST" and rest[:1] == ["agents"]:
                return 200, {}
            if method == "PUT" and rest == ["settings"]:
                for did, cap in body["procurement_limits"].items():
                    self.cap.setdefault(org, {})[did] = float(cap)
                return 200, {}
            if method == "GET" and rest == ["audit"]:
                if not self.audit:
                    return 200, {"events": []}
                events = [{"event_type": t, "data": {"order_id": o["id"]}} for o in self.orders.values() if o["org"] == org
                          for t in K._AUDIT_TYPES]
                return 200, {"events": events}
        raise AssertionError(f"the scripted pair was asked an unexpected call: {method} {endpoint}")


@pytest.fixture()
def pair(monkeypatch):
    holder = {}

    def use(**kw):
        p = _Pair(**kw)
        holder["p"] = p
        counter = {"n": 0}

        async def new_agent(rig, tag, label="sandbox-A", bond=True):
            counter["n"] += 1
            did = f"did:{label}-agent-{counter['n']}"
            return {"did": did, "jwt": f"jwt-{label}-agent-{counter['n']}", "client_id": "c", "label": label}

        async def retire(rig, label, did):
            p.retired.append(did)
            return None, None

        monkeypatch.setattr(K, "_call", p.call)
        monkeypatch.setattr(K, "_rest", p.rest)
        monkeypatch.setattr(K, "_new_agent", new_agent)
        monkeypatch.setattr(throwaways, "retire", retire)
        # the scripted door keys a limit by the agent's DID and reads it from its token: the fake agents' DID is their jwt with `jwt-` read as `did:`
        return p

    return use


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _go(p=None):
    return run(K.test_org_agent_door_hires_a_remote_firm_and_pays_it(_FakeRig()))


def test_the_whole_flow_passes_and_everything_the_run_made_is_cleared_away(pair):
    p = pair()
    res = _go()
    assert res.passed, res.last_state
    st = res.last_state
    assert st["order_status"] == "settled" and st["money"]["ok"] and st["audit"]["ok"]
    assert "procurement limit" in st["cap_refusal"], "the order above the agent's limit was refused first, with the limit's sentence"
    assert len(p.retired) == 3, "the three throwaway agents are retired (what each holds goes back to the treasury)"
    other = st["another_agent_submit"]
    assert "Only the awarded worker can submit" in other["refused"] and other["status_after"] == "awarded", other
    posts = [t for _l, t in p.log if t == "guildOrgPost"]
    assert len(posts) == 2, "the refused order and the real one"
    order = next(iter(p.orders.values()))
    assert order["status"] == "settled" and len(p.orders) == 1, "the refused order never became an order"


def test_the_order_is_in_the_right_order_post_then_bid_then_award_then_submit_then_verify(pair):
    p = pair()
    _go()
    steps = [t for _l, t in p.log if t in ("guildOrgPost", "guildCrossRegistryBid", "guildOrgAward", "guildOrgVerify")]
    assert steps == ["guildOrgPost", "guildOrgPost", "guildCrossRegistryBid", "guildOrgAward", "guildCrossRegistryBid",
                     "guildCrossRegistryBid", "guildOrgVerify"]
    sides = [l for l, t in p.log if t == "guildCrossRegistryBid"]
    assert sides == [B, B, B], "the firm and the other agent act on THEIR registry: its home forwards over the federation channel"


def test_RED_on_a_registry_without_the_door_the_test_FAILS_at_the_first_call_naming_the_switch_and_V0669_and_moves_nothing(pair):
    p = pair(door=False)
    res = _go()
    assert res.passed is False
    why = res.last_state["verdict"]
    assert "ORG_AGENT_COMMISSION_ENABLED" in why and "V0669" in why and "guildOrgPost" in why
    assert not p.orders and all(v == 40.0 or v == 0.0 for v in p.treasury.values()), "nothing was posted, nothing left a treasury"
    assert len(p.retired) == 2


def test_CONTROL_a_limit_that_is_not_enforced_fails_at_the_refusal(pair):
    pair(cap_enforced=False)
    res = _go()
    assert res.passed is False and "limit's sentence" in res.last_state["verdict"]


def test_CONTROL_a_payout_that_lands_on_alphas_treasury_instead_of_the_firms_fails_the_money(pair):
    pair(payout_lands="A")
    res = _go()
    assert res.passed is False
    assert res.last_state["money"]["firm_up_by_the_bounty_less_its_fee"] is False
    assert "cancel" not in str(res.last_state.get("order_cancelled")), "a settled order is not cancelled"


def test_CONTROL_delta_that_moves_on_beta_fails_even_when_every_balance_is_right(pair):
    pair(delta_b_after=3.0)
    res = _go()
    assert res.passed is False and res.last_state["money"]["delta_b_zero"] is False and res.last_state["money"]["org_down_by_the_bounty"] is True


def test_CONTROL_an_audit_trail_that_is_empty_fails(pair):
    res = (pair(audit=False), _go())[1]
    assert res.passed is False and res.last_state["audit"]["missing"] == list(K._AUDIT_TYPES)


def test_a_bid_that_never_lands_fails_naming_the_bid_and_cancels_the_order_so_the_bounty_comes_back(pair):
    p = pair(bid_lands=False)
    res = _go()
    assert res.passed is False and "cross-registry bid did not land" in res.last_state["verdict"]
    order = next(iter(p.orders.values()))
    assert order["status"] == "cancelled" and p.treasury[order["org"]] == 40.0, "the escrowed bounty went back to the organization"


def test_CONTROL_a_host_that_takes_another_agents_delivery_fails_at_that_leg_and_cancels_the_order(pair):
    """91-MT: the host lets an agent that is not the order's worker deliver: the leg fails, naming it, and the firm never submits."""
    p = pair(any_worker=True)
    res = _go()
    assert res.passed is False and "another agent of Sandbox Beta delivered" in res.last_state["verdict"]
    assert res.last_state["another_agent_submit"]["refused"] is None
    assert [t for _l, t in p.log if t == "guildOrgVerify"] == [], "the flow stopped before the firm's delivery and the verification"
    assert len(p.retired) == 3


def test_CONTROL_a_refusal_of_the_other_agent_for_another_reason_fails_at_that_leg(pair):
    """91-MT: refused, the order unmoved, but not by the awarded worker's rule (here the host's bond gate): the rule was not measured."""
    p = pair(stranger_says="Agent must hold a reputation bond")
    res = _go()
    assert res.passed is False and "another agent of Sandbox Beta delivered" in res.last_state["verdict"]
    assert res.last_state["another_agent_submit"]["status_after"] == "awarded"
    assert [t for _l, t in p.log if t == "guildOrgVerify"] == []


def test_a_delta_that_is_not_zero_before_the_run_refuses_to_move_money(pair):
    p = pair(delta_b=1.5)
    with pytest.raises(PreconditionUnmet) as e:
        _go()
    assert "refusing to run an economic test" in str(e.value)
    assert not p.orders
