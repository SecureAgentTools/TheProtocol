"""91-CP: the walk that asks each way's tool without the right (api_tests/contracts/earned_ad_ways_91cp.py).

It runs against a target that does what it says, and against one where exactly one thing is wrong (a door lets the wrong one in, asks
the state before who asks, or answers well and does nothing): it must stay green on the first and turn that tool red on the second.
"""
import asyncio
from decimal import Decimal
from types import SimpleNamespace

import pytest

from agentvault_registry.api_tests.contracts import earned_ad_ways_91cp as walk
from agentvault_registry.api_tests.contracts import earned_ad_writes_own as own

ROW = lambda tool: "admin_effect: " + tool.removeprefix("theprotocol_")
RECORDED = [t for t in walk.WAY_TOOLS + walk.COLLECT_TOOLS if t != walk.CLAIMS]     # no permission: the payer has no act of its own

LIES = {
    "stranger_proposes": walk.PROPOSE, "propose_keeps_nothing": walk.PROPOSE,
    "maker_declines": walk.ANSWER, "stranger_signs": walk.ANSWER, "decline_keeps_nothing": walk.ANSWER,
    "stranger_lets_go": walk.LET_GO, "let_go_keeps_nothing": walk.LET_GO,
    "provider_pays": walk.PAY, "pay_asks_the_state_first": walk.PAY,
    "client_gives_back": walk.GIVE_BACK, "give_back_keeps_the_units": walk.GIVE_BACK,
    "stranger_delivers": walk.DELIVERED, "payer_delivers": walk.DELIVERED,
    "stranger_answers": walk.CLAIMS, "service_answers": walk.CLAIMS,
}


class Target:
    """A sandbox registry with contracts and one payment; `lie` names the one thing it gets wrong."""

    def __init__(self, lie=""):
        self.lie, self.contracts, self.payments, self.n = lie, {}, {}, 0
        self.liquid = {f"did:{k}": Decimal("0") for k in "cpsabt"}

    @staticmethod
    def no(code, detail):
        return True, {"error": f"returned HTTP {code}: {detail}"}, str(code)

    async def rpc(self, tool, args, jwt=None, timeout=30):
        name = tool.removeprefix("theprotocol_")
        who = "did:" + str(args.get("agent_jwt") or "").removeprefix("jwt-")
        got = getattr(self, name)(args, who)
        return got if isinstance(got, tuple) else (True, got, "200")

    async def admin(self, tool, args, jwt=None, timeout=30):
        if tool != "theprotocol_adminRequest":
            return await self.rpc(tool, args, jwt, timeout)
        st, resp = self.rest(args["method"], args["endpoint"], args.get("body"), "did:" + str(args.get("developer_jwt") or "").removeprefix("jwt-"))
        return True, {"status_code": st, "response": resp}, "200"

    def rest(self, method, endpoint, body, who):
        if endpoint.endswith("/fund-agent"):
            self.liquid[body["target_agent_did"]] += Decimal(body["amount"])
            return 200, {}
        if endpoint.endswith("/reputation-bond/backstop"):
            return 200, {"status": "locked"}
        if endpoint == "/api/v1/contracts/v2" and method == "POST":
            self.n += 1
            cid = f"ctr_{self.n}"
            self.contracts[cid] = {"client": who, "provider": body["provider_did"], "status": "offered", "part": "pending",
                                   "amount": Decimal(body["total_amount"]), "proposals": []}
            return 200, {"id": cid}
        if endpoint == "/api/v1/a2a-payment/verify":
            pay = next(p for p in self.payments.values() if p["token"] == body["token"])
            pay["status"] = "consumed"
            return 200, {"valid": True}
        c = self.contracts[endpoint.rsplit("/", 1)[1]]
        return 200, {"status": c["status"], "milestones": [{"seq": 1, "status": c["part"]}],
                     "proposals": [{"number": i + 1, "answer": p["answer"]} for i, p in enumerate(c["proposals"])]}

    def getPublicRegistryConfig(self, args, who):
        return {"environment": "sandbox"}

    def acceptContract(self, args, who):
        c = self.contracts[args["contract_id"]]
        c["status"] = "in_progress"
        self.liquid[c["client"]] -= c["amount"]
        return {"status": "in_progress"}

    def proposeWorkChange(self, args, who):
        c = self.contracts[args["contract_id"]]
        if who not in (c["client"], c["provider"]) and self.lie != "stranger_proposes":
            return self.no(403, "Not a party to this contract")
        if self.lie != "propose_keeps_nothing":
            c["proposals"].append({"by": who, "answer": None})
        return {"ok": True}

    def answerWorkProposal(self, args, who):
        c = self.contracts[args["contract_id"]]
        p = c["proposals"][args["number"] - 1]
        if who not in (c["client"], c["provider"]) and self.lie != "stranger_signs":
            return self.no(403, "Not a party to this contract")
        if who == p["by"] and not (self.lie == "maker_declines"):
            return self.no(403, "Only the other side answers")
        if self.lie != "decline_keeps_nothing":
            p["answer"] = "declined"
        return {"ok": True}

    def submitContractMilestone(self, args, who):
        self.contracts[args["contract_id"]]["part"] = "submitted"
        return {"status": "submitted"}

    def rejectContractMilestone(self, args, who):
        c = self.contracts[args["contract_id"]]
        c["status"], c["part"] = "disputed", "rejected"
        return {"status": "disputed"}

    def letDisputeGo(self, args, who):
        c = self.contracts[args["contract_id"]]
        if who not in (c["client"], c["provider"]) and self.lie != "stranger_lets_go":
            return self.no(403, "Not a party to this contract")
        if self.lie != "let_go_keeps_nothing":
            c["status"], c["part"] = "in_progress", "submitted"
        return {"ok": True}

    def payAfterDispute(self, args, who):
        c = self.contracts[args["contract_id"]]
        if who != c["client"]:
            if self.lie == "pay_asks_the_state_first":
                return self.no(409, "Nothing is disputed here")
            if not (who == c["provider"] and self.lie == "provider_pays"):
                return self.no(403, "Only the client pays")
        c["status"], c["part"] = "completed", "released"
        self.liquid[c["provider"]] += c["amount"]
        return {"ok": True}

    def giveWorkBack(self, args, who):
        c = self.contracts[args["contract_id"]]
        if who != c["provider"] and not (who == c["client"] and self.lie == "client_gives_back"):
            return self.no(403, "Only the provider gives the work back")
        c["status"] = "cancelled"
        if self.lie != "give_back_keeps_the_units":
            self.liquid[c["client"]] += c["amount"]
        return {"ok": True}

    def authorizePayment(self, args, who):
        self.payments["pay-1"] = {"token": "apt_1", "payer": who, "service": args["target_agent_did"], "status": "authorized", "said": False}
        return {"token": "apt_1", "token_id": "pay-1"}

    def getMyPaymentClaims(self, args, who):
        return {"claims": [{"token_id": k, "status": p["status"]} for k, p in self.payments.items() if p["said"] and p["service"] == who]}

    def sayPaymentDelivered(self, args, who):
        p = self.payments[args["token_id"]]
        wrong = {"stranger_delivers": "did:t", "payer_delivers": p["payer"]}.get(self.lie)
        if who not in (p["service"], wrong):
            return self.no(403, "Only the agent this payment is for can say it delivered.")
        p["said"] = True
        return {"token_id": args["token_id"]}

    def answerPaymentClaims(self, args, who):
        p = self.payments[args["token_ids"][0]]
        wrong = {"stranger_answers": "did:t", "service_answers": p["service"]}.get(self.lie)
        ok = who in (p["payer"], wrong)
        return {"results": [{"token_id": args["token_ids"][0], "ok": ok, "detail": None if ok else "Payment not found."}]}

    def releasePaymentById(self, args, who):
        return {"status": "released"}


class Own:
    def __init__(self, *a):
        pass

    async def developer(self, role, verify=True):
        return {"developer_id": 7, "access_token": f"jwt-{role[-1]}"}

    async def agent(self, dev, label):
        return {"did": "did:" + label, "agent_jwt": f"jwt-{label}", "owner_jwt": dev["access_token"]}

    async def close(self):
        pass


def run(target, monkeypatch):
    async def resting(run_, tool, parties):
        return {p["did"]: target.liquid[p["did"]] for p in parties}

    async def judged(run_, tool, parties, before, *, moves):
        wrong = {d: target.liquid[d] - v for d, v in before.items() if target.liquid[d] - v != moves.get(d, 0)}
        if wrong:
            run_.fault(tool, f"it answered 2xx and the balances moved by {wrong}")
        return not wrong

    monkeypatch.setattr(walk, "Throwaways", Own)
    monkeypatch.setattr(own, "Throwaways", Own)
    monkeypatch.setattr(walk, "resting", resting)
    monkeypatch.setattr(walk, "judged", judged)
    outcomes = {}
    bag = SimpleNamespace(developer_jwt="admin", rpc_admin=target.admin)
    asyncio.run(walk.lifecycle_ways_91cp(target.rpc, lambda body: body, bag, outcomes))
    return outcomes


def why(row):
    return row.get("fail_reason") or row.get("skip_reason")


def test_every_row_passes_where_the_target_does_what_it_says(monkeypatch):
    got = run(Target(), monkeypatch)
    assert {t: why(got.get(ROW(t), {})) for t in RECORDED if not got.get(ROW(t), {}).get("healthy")} == {}
    assert set(got) == {ROW(t) for t in RECORDED}


@pytest.mark.parametrize("lie", sorted(LIES))
def test_one_thing_that_is_wrong_turns_its_tool_red(lie, monkeypatch):
    got = run(Target(lie), monkeypatch)
    tool = LIES[lie]
    assert str(got[ROW(tool)].get("fail_reason")).startswith("BUG-FIND"), why(got[ROW(tool)])
    assert [t for t in got if t != ROW(tool) and str(got[t].get("fail_reason")).startswith("BUG-FIND")] == [], got


def test_a_target_that_is_no_sandbox_makes_nothing(monkeypatch):
    target = Target()
    target.getPublicRegistryConfig = lambda args, who: {"environment": "production"}
    got = run(target, monkeypatch)
    assert all("states 'sandbox'" in why(r) for r in got.values()) and target.contracts == {} and target.payments == {}
