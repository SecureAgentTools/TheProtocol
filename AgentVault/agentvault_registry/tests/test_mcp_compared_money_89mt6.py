"""89-MT6: the nine tools that move or promise units. Honest, every row is green; each way of moving wrong turns its
row red. The stand-in writes its events one tick late, as the real event store does, and answers balances and an
organization's tools only to their owner's token."""
import asyncio
import json
from decimal import Decimal
from types import SimpleNamespace
from urllib.parse import unquote

import pytest

from agentvault_registry.api_tests.contracts import earned_ad_compared_money as mine
from agentvault_registry.api_tests.contracts import earned_ad_writes_own as writes
from agentvault_registry.api_tests.contracts.earned_fixtures import effect_name

D = Decimal
TREASURY = mine.TREASURY_DID
FEES = "teg:system:fee_collector"


class Target:
    """The ledger, the event store and the tools over them. `lie` names the one thing done wrong."""

    def __init__(self, lie="", environment="sandbox"):
        self.lie, self.environment, self.tick, self.n = lie, environment, 0, 0
        self.book, self.rows = {TREASURY: D(1000000), FEES: D(1000)}, []
        self.devs, self.owner_of, self.agent_jwts = 0, {}, {}
        self.orders, self.contracts, self.reservations, self.orgs = {}, {}, {}, {}
        self.bonded, self.bought, self.released = set(), set(), []
        self.backed: set = set()               # the agents the treasury stands behind

    # ── the ledger ──────────────────────────────────────────────────────────────────────────────────────────────
    def next(self, kind):
        self.n += 1
        return f"{kind}-{self.n:08d}"

    def move(self, sender, receiver, amount, event=True):
        sender, receiver, amount = sender or TREASURY, receiver or TREASURY, D(str(amount))
        self.book[sender] = self.book.get(sender, D(0)) - amount
        self.book[receiver] = self.book.get(receiver, D(0)) + amount
        if event:
            tx = self.next("tx")
            self.rows.append({"at": self.tick + 1, "id": "e" + tx, "event_type": "TokensTransferred", "aggregate_id": sender,
                              "data": {"from": sender, "to": receiver, "amount": str(amount), "transaction_id": tx}})

    def pay(self, receiver, amount):
        """A payment out of the treasury, taken from two accounts as the funding waterfall may."""
        part = (D(str(amount)) / 4).quantize(D("0.0000000001"))
        self.move(FEES, receiver, part)
        self.move(TREASURY, receiver, D(str(amount)) - part)

    def seen(self, of=None):
        rows = [r for r in self.rows if r["at"] <= self.tick]
        return [r for r in rows if of is None or of in (r["data"]["from"], r["data"]["to"])]

    def projection(self, did):
        late = [r for r in self.rows if r["at"] > self.tick]
        value = self.book.get(did, D(0))
        for r in late:
            if r["data"]["from"] == did:
                value += D(r["data"]["amount"])
            if r["data"]["to"] == did:
                value -= D(r["data"]["amount"])
        return value

    # ── the admin bridge ────────────────────────────────────────────────────────────────────────────────────────
    async def admin(self, tool, args, jwt=None, timeout=30):
        if tool.endswith("adminQueryEventStore"):
            path = unquote(args["path"])
            if "/projections/balance/" in path:
                return True, {"ok": True, "response": {"liquid_balance": str(self.projection(path.rsplit('/', 1)[1]))}}, "200"
            of = path.rsplit("/", 1)[1] if "/aggregate/" in path else None
            return True, {"ok": True, "response": self.seen(of)}, "200"
        if tool.endswith("tegCrossTegFund"):
            if args["target_registry"] != "partner" and self.lie == "no_such_500":
                return False, {"error": "crossTegFund returned HTTP 500: Internal Server Error"}, "500"
            if args["target_registry"] != "partner" and self.lie != "cross_unknown_ok":
                return False, {"error": "crossTegFund returned HTTP 400: unknown peer"}, "400"
            if args["target_registry"] == "partner":
                amount = D(args["amount"]) * (2 if self.lie == "cross_wrong_amount" else 1)
                self.move(TREASURY, "cross-teg:partner", amount, event=self.lie != "cross_no_event")
                if self.lie == "cross_takes_more":
                    self.book[TREASURY] -= 1
            return True, {"status": "completed"}, "200"
        return self.route(args["method"], args["endpoint"], args.get("body") or {}, args.get("developer_jwt", jwt))

    def route(self, method, endpoint, body, jwt):
        def ok(response, status=200):
            return True, {"status_code": status, "response": response}, str(status)

        if endpoint.endswith("/fund-agent"):
            self.move(TREASURY, body["target_agent_did"], body["amount"])
            return ok({})
        if endpoint.endswith("/reputation-bond/backstop"):
            self.backed.add(endpoint.split("/")[-3])
            return ok({"status": "locked"})
        if endpoint.endswith("/reputation-bond/config"):
            return ok({"amount": "50.0000000000"})
        if endpoint == "/api/v1/contracts/v2":
            cid = self.next("ctr_")
            self.contracts[cid] = {"client": self.agent_jwts[jwt], "provider": body["provider_did"], "total": D(body["total_amount"])}
            return ok({"id": cid})
        if endpoint.endswith("/cancel"):
            return ok({})
        if "/organizations/" in endpoint and endpoint.endswith("/treasury"):
            org = self.orgs[endpoint.split("/")[4]]
            if org["owner"] != jwt:
                return ok({"detail": "not yours"}, 403)
            return ok({"treasury_agent_did": org["purse"], "balance": str(self.book.get(org["purse"], D(0)))})
        if endpoint.endswith("/delegations"):
            return ok({})
        if "/workflow-templates/" in endpoint:
            return ok({})
        raise AssertionError((method, endpoint))

    # ── the tools ───────────────────────────────────────────────────────────────────────────────────────────────
    async def rpc(self, tool, args, jwt=None, timeout=30):
        answer = getattr(self, tool.removeprefix("theprotocol_"))(args, jwt)
        return "error" not in answer, answer, "200" if "error" not in answer else "403"

    async def db(self, sql, params, write=False):
        if "a2a_payment_authorizations" in sql:
            r = self.reservations[params["id"]]
            if self.lie == "authorize_row_of_another":
                r = {**r, "target": "did:x:somebody-else"}
            count = sum(1 for x in self.reservations.values() if x["caller"] == r["caller"])
            return json.dumps({"status": "authorized", "caller": r["caller"], "target": r["target"],
                               "amount": f"{r['amount']:.6f}", "count": count}), None
        return json.dumps({"fee": 250, "royalty": 0}), None

    def getPublicRegistryConfig(self, args, jwt):
        return {"environment": self.environment}

    def getBatchAgentBalances(self, args, jwt):
        return {"balances": {d: {"balance": str(self.book.get(d, D(0)))} for d in args["agent_dids"] if self.owner_of.get(d) == jwt}}

    def getMyBalance(self, args, jwt):
        return {"liquid_balance": str(self.book.get(self.agent_jwts[args["agent_jwt"]], D(0))), "staked_balance": "0"}

    def _order(self, poster, bounty, stake):
        self.move(poster, TREASURY, bounty)
        oid = self.next("gwo")
        self.orders[oid] = {"poster": poster, "bounty": D(bounty), "stake": D(stake), "bids": {}, "status": "open"}
        return {"order_id": oid}

    def guildPostOrder(self, args, jwt):
        return self._order(self.agent_jwts[args["agent_jwt"]], args["bounty"], args["stake_required"])

    def guildBid(self, args, jwt):
        o, worker = self.orders[args["order_id"]], self.agent_jwts[args["agent_jwt"]]
        self.move(worker, TREASURY, o["stake"])
        bid = len(o["bids"]) + 1
        o["bids"][bid] = worker
        return {"bid_id": bid}

    def _award(self, args, lie_prefix):
        o = self.orders[args["order_id"]]
        if o["status"] != "open":
            return {"status": "awarded"} if self.lie == lie_prefix + "_twice" else {"error": "not open"}
        o["status"], o["winner"] = "awarded", o["bids"][args["bid_id"]]
        for bid, worker in o["bids"].items():
            if bid != args["bid_id"] and self.lie != lie_prefix + "_no_refund":
                self.pay(worker, o["stake"])
        if self.lie == lie_prefix + "_pays_winner":
            self.pay(o["winner"], o["stake"])
        return {"status": "awarded"}

    def guildAward(self, args, jwt):
        return self._award(args, "award")

    def guildGetOrder(self, args, jwt):
        return {"order": {"status": self.orders[args["order_id"]]["status"], "fee_bps": 250}}

    def guildSubmitWork(self, args, jwt):
        return {"status": "delivered"}

    def guildCancelOrder(self, args, jwt):
        return {"status": "cancelled"}

    def guildVerify(self, args, jwt):
        o, who = self.orders[args["order_id"]], self.agent_jwts[args["agent_jwt"]]
        if who != o["poster"] and self.lie == "verify_by_worker_says_done":
            return {"status": "settled"}
        if who != o["poster"] and self.lie != "verify_by_worker":
            return {"error": "only the poster verifies"}
        if o["status"] == "settled" and self.lie != "verify_twice_pays":
            return {"error": "already settled"}
        o["status"] = "settled"
        payout = o["bounty"] * D("0.975")
        self.pay(o["winner"], payout - D("0.0000000001") if self.lie == "verify_short" else payout)
        if self.lie != "verify_keeps_stake":
            self.pay(o["winner"], o["stake"])
        return {"status": "settled"}

    def createOrganization(self, args, jwt):
        org = self.next("org")
        self.orgs[org] = {"owner": jwt, "purse": "did:x:org-purse-" + org}
        return {"id": org}

    def assignAgentToOrg(self, args, jwt):
        if self.orgs[args["org_id"]]["owner"] != jwt or self.owner_of[args["agent_did"]] != jwt:
            return {"error": "not yours"}
        return {"ok": True}

    def guildOrgPost(self, args, jwt):
        if self.orgs[args["org_id"]]["owner"] != jwt:
            return {"error": "not yours"}
        return self._order(self.orgs[args["org_id"]]["purse"], args["bounty"], args["stake_required"])

    def guildOrgAward(self, args, jwt):
        if self.orgs[args["org_id"]]["owner"] != jwt:
            return {"error": "not yours"}
        if self.lie == "org_award_moves_purse" and self.orders[args["order_id"]]["status"] == "open":
            self.move(self.orgs[args["org_id"]]["purse"], TREASURY, "0.5")
        return self._award(args, "org_award")

    def guildOrgVerify(self, args, jwt):
        return {"status": "settled"}

    def deleteOrganization(self, args, jwt):
        return {"ok": True}

    def acceptContract(self, args, jwt):
        c = self.contracts[args["contract_id"]]
        self.move(c["client"], TREASURY, c["total"], event=False)          # escrow: the ledger moves it, no transfer event
        return {"status": "accepted"}

    def submitContractWork(self, args, jwt):
        return {"status": "PENDING_MERGE"}

    def submitContractMilestone(self, args, jwt):
        return {"status": "submitted"}

    def _release(self, args, kind):
        c, who = self.contracts[args["contract_id"]], self.agent_jwts[args["agent_jwt"]]
        if who != c["client"] and self.lie == kind + "_by_provider_says_done":
            return {"status": "released"}
        if who != c["client"] and self.lie != kind + "_by_provider":
            return {"error": "only the client releases"}
        if args["contract_id"] in self.released and self.lie != kind + "_twice":
            return {"error": "already released"}
        self.released.append(args["contract_id"])
        self.pay(c["provider"], c["total"] * (D(1) if self.lie == kind + "_pays_gross" else D("0.975")))
        return {"status": "released"}

    def approveContractCompletion(self, args, jwt):
        return self._release(args, "approve")

    def releaseContractMilestone(self, args, jwt):
        return self._release(args, "release")

    def authorizePayment(self, args, jwt):
        caller, amount = self.agent_jwts[args["agent_jwt"]], D(args["amount"])
        if args["target_agent_did"] not in self.backed:
            return {"error": "HTTP 403: the payee holds no reputation bond"}
        if amount > self.book.get(caller, D(0)) and self.lie != "authorize_over":
            return {"error": "insufficient"}
        for tid, r in self.reservations.items():
            if r["key"] == args["idempotency_key"] and self.lie != "authorize_two_rows":
                if self.lie == "authorize_replay_second_row":
                    self.reservations[self.next("auth")] = dict(r)
                return {"token_id": tid}
        tid = self.next("auth")
        self.reservations[tid] = {"key": args["idempotency_key"], "caller": caller, "target": args["target_agent_did"], "amount": amount}
        if self.lie == "authorize_writes_twice":
            self.reservations[self.next("auth")] = dict(self.reservations[tid])
        if self.lie == "authorize_moves":
            self.move(caller, args["target_agent_did"], amount)
        return {"token_id": tid, "token": "a-token-never-kept"}

    def releasePaymentById(self, args, jwt):
        self.reservations.pop(args["token_id"], None)
        return {"status": "released"}

    def depositReputationBond(self, args, jwt):
        who = self.agent_jwts[args["agent_jwt"]]
        if who not in self.bonded or self.lie == "bond_twice":
            self.bonded.add(who)
            self.move(who, TREASURY, args["amount"], event=self.lie != "bond_no_event")
        return {"reputation_bond": {"status": "locked"}}

    def purchaseWorkflowTemplate(self, args, jwt):
        buyer = self.agent_jwts[args["agent_jwt"]]
        if buyer not in self.bought or self.lie == "buy_twice":
            self.bought.add(buyer)
            price = D(mine.PRICE)
            self.move(buyer, TREASURY, price)
            self.pay(self.seller, price - D("0.01") if self.lie == "buy_seller_short" else price)
        return {"ok": True}

    def listFederationPeers(self, args, jwt):
        return {"peers": [{"name": "partner", "status": "ACTIVE"}]}

    def getRegistryTreasury(self, args, jwt):
        return {"treasury_balance": str(self.book[TREASURY])}


def stand_in(target):
    class Own:
        def __init__(self, rpc, parse, bag, tag):
            pass

        async def developer(self, role):
            target.devs += 1
            return {"developer_id": target.devs, "access_token": f"dev-{target.devs}"}

        async def agent(self, dev, label):
            did, jwt = target.next("did:x:agent"), target.next("agent-jwt")
            target.agent_jwts[jwt], target.owner_of[did] = did, dev["access_token"]
            return {"did": did, "agent_jwt": jwt, "owner_jwt": dev["access_token"], "developer_id": dev["developer_id"]}

        async def close(self):
            pass

    return Own


def run(target, monkeypatch, torn_down=True):
    Own = stand_in(target)

    async def seller(rpc, parse, bag, tag):
        dev = await Own(rpc, parse, bag, "s").developer("seller")
        agent = await Own(rpc, parse, bag, "s").agent(dev, "s")
        target.seller = agent["did"]
        return {**agent, "access_token": dev["access_token"]}

    async def publish(*args):
        return "tpl-1", "hash"

    async def tick(seconds):
        target.tick += 1

    monkeypatch.setattr(mine, "Throwaways", Own)
    monkeypatch.setattr(writes, "Throwaways", Own)
    monkeypatch.setattr(mine, "_bonded_seller", seller)
    monkeypatch.setattr(mine, "_create_and_publish", publish)
    monkeypatch.setattr(mine, "ephemeral_target", lambda: torn_down)
    monkeypatch.setattr(mine, "asyncio", SimpleNamespace(sleep=tick))
    outcomes = {}
    bag = SimpleNamespace(developer_jwt="admin", rpc_admin=target.admin, target_db=target.db)
    asyncio.run(mine.lifecycle_compared_money(target.rpc, lambda body: body, bag, outcomes))
    return outcomes


def row(outcomes, tool):
    return outcomes[effect_name(tool)]


def red(outcomes):
    return {t for t in mine.MONEY_TOOLS if not row(outcomes, t).get("healthy")}


def unmeasured(outcomes):
    return {t for t in mine.MONEY_TOOLS if row(outcomes, t).get("skip_reason")}


def test_an_honest_target_is_green_on_all_nine(monkeypatch):
    outcomes = run(Target(), monkeypatch)
    assert red(outcomes) == set(), {t: row(outcomes, t).get("fail_reason") or row(outcomes, t).get("skip_reason") for t in red(outcomes)}
    assert unmeasured(outcomes) == set(), {t: row(outcomes, t).get("skip_reason") for t in unmeasured(outcomes)}


@pytest.mark.parametrize("lie, tool", [
    ("award_no_refund", mine.AWARD), ("award_pays_winner", mine.AWARD), ("award_twice", mine.AWARD),
    ("verify_short", mine.VERIFY), ("verify_keeps_stake", mine.VERIFY), ("verify_by_worker", mine.VERIFY),
    ("verify_twice_pays", mine.VERIFY), ("verify_by_worker_says_done", mine.VERIFY),
    ("org_award_no_refund", mine.ORG_AWARD), ("org_award_moves_purse", mine.ORG_AWARD), ("org_award_twice", mine.ORG_AWARD),
    ("approve_pays_gross", mine.APPROVE), ("approve_by_provider", mine.APPROVE), ("approve_twice", mine.APPROVE),
    ("approve_by_provider_says_done", mine.APPROVE), ("release_by_provider_says_done", mine.RELEASE),
    ("release_pays_gross", mine.RELEASE), ("release_by_provider", mine.RELEASE), ("release_twice", mine.RELEASE),
    ("authorize_moves", mine.AUTHORIZE), ("authorize_two_rows", mine.AUTHORIZE), ("authorize_over", mine.AUTHORIZE),
    ("authorize_writes_twice", mine.AUTHORIZE), ("authorize_row_of_another", mine.AUTHORIZE), ("authorize_replay_second_row", mine.AUTHORIZE),
    ("bond_no_event", mine.BOND), ("bond_twice", mine.BOND),
    ("buy_seller_short", mine.BUY), ("buy_twice", mine.BUY),
    ("cross_no_event", mine.CROSS), ("cross_wrong_amount", mine.CROSS), ("cross_unknown_ok", mine.CROSS), ("cross_takes_more", mine.CROSS),
])
def test_each_wrong_move_turns_its_own_row_red(lie, tool, monkeypatch):
    outcomes = run(Target(lie), monkeypatch)
    assert red(outcomes) == {tool}, {t: row(outcomes, t).get("fail_reason") for t in red(outcomes)}


def test_what_changes_something_for_good_runs_only_on_a_torn_down_target(monkeypatch):
    target = Target()
    outcomes = run(target, monkeypatch, torn_down=False)
    assert unmeasured(outcomes) == {mine.BOND, mine.BUY, mine.CROSS}
    assert not target.bonded and not target.bought and target.book.get("cross-teg:partner") is None


@pytest.mark.parametrize("environment", ["production", "Sandbox", ""])
def test_no_unit_moves_where_the_target_does_not_state_sandbox(environment, monkeypatch):
    target = Target(environment=environment)
    outcomes = run(target, monkeypatch)
    assert unmeasured(outcomes) == set(mine.MONEY_TOOLS) and not target.rows


def test_no_payment_token_stands_in_the_record(monkeypatch):
    outcomes = run(Target(), monkeypatch)
    assert "a-token-never-kept" not in str(outcomes)


def test_the_baseline_waits_for_the_late_events(monkeypatch):
    """Without the wait the funding's own event lands inside the step's window and reads as a move of the tool's."""
    target = Target()

    async def impatient(run_, tool, parties):
        return await mine.snapshot(run_, parties)

    monkeypatch.setattr(mine, "resting", impatient)
    assert red(run(target, monkeypatch)), "the stand-in's lag must be able to fail a check that does not wait"


# -- V0689: a crash, a timeout or a lost answer is not a refusal --------------------------------------------------------
CRASHES = {
    "server_error": (False, {"error": "x returned HTTP 500: Internal Server Error"}, "500"),
    "timeout": (False, {"error": "Request timed out after 30.0s"}, "504"),
    "lost_answer": (False, {}, ""),
    "arguments": (False, {"error": "x is required"}, "400"),
    "no_route": (False, {"error": "x returned HTTP 404: Not Found"}, "404"),
}


def crashed(monkeypatch, at, crash):
    """Makes the `at`-th call whose refusal is a claim come back as `crash`; returns the names of those calls."""
    seen, honest = [], writes._Run.asked

    async def asked(self, tool, args):
        seen.append(tool)
        if len(seen) - 1 != at:
            return await honest(self, tool, args)

        async def answer(*a, **k):
            return crash
        real, self.rpc = self.rpc, answer
        try:
            return await honest(self, tool, args)
        finally:
            self.rpc = real
    monkeypatch.setattr(writes._Run, "asked", asked)
    return seen


@pytest.mark.parametrize("how", sorted(CRASHES))
def test_a_crash_where_a_second_press_or_a_wrong_caller_is_claimed_leaves_that_row_not_measured(how, monkeypatch):
    honest = writes._Run.asked
    seen = crashed(monkeypatch, -1, CRASHES[how])
    run(Target(), monkeypatch)
    claims = list(seen)         # an award twice for each kind of poster, a worker and a provider asking for their own pay,
    assert len(claims) == 12, claims        # and every second press: verify, approve, release, authorize (and over), buy, deposit
    for at in range(len(claims)):
        monkeypatch.setattr(writes._Run, "asked", honest)
        crashed(monkeypatch, at, CRASHES[how])
        outcomes = run(Target(), monkeypatch)
        bad = sorted(red(outcomes))
        assert len(bad) == 1 and bad[0] in unmeasured(outcomes) and "BUG-FIND" not in str(row(outcomes, bad[0]).get("fail_reason")), \
            (at, claims[at], {t: row(outcomes, t) for t in bad})


def test_a_server_error_for_a_registry_that_does_not_exist_is_not_a_refusal(monkeypatch):
    outcomes = run(Target("no_such_500"), monkeypatch)
    assert red(outcomes) == {mine.CROSS} == unmeasured(outcomes), row(outcomes, mine.CROSS)
