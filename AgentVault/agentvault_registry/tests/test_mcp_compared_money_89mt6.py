"""89-MT6: the nine tools that move or promise units. Honest, every row is green; each way of moving wrong turns its
row red. The stand-in writes its events one tick late, as the real event store does, and answers balances and an
organization's tools only to their owner's token."""
import asyncio
import json
import re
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


PARTNER_URL = "https://partner.a.example:8443"     # 91-MT: this registry's own operator, where the capital goes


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
                self.move(TREASURY, "cross-teg:partner", amount, event=False)
                if self.lie != "cross_no_event":        # 91-MT: the TEG's own record of the send, as nt261228x1 showed it
                    url = "https://elsewhere.a.example:8443" if self.lie == "cross_event_elsewhere" else PARTNER_URL
                    self.rows.append({"at": self.tick + 1, "id": "e" + self.next("xteg"), "event_type": "CrossTEGTreasuryFunded",
                                      "aggregate_id": "treasury", "data": {"from": None, "to": None, "amount": str(amount),
                                                                           "target_url": url, "source_teg": "teg-layer"}})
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
            self.contracts[cid] = {"client": self.agent_jwts[jwt], "provider": body["provider_did"], "total": D(body["total_amount"]),
                                   "status": "offered", "step": "pending"}
            return ok({"id": cid})
        if method == "GET" and endpoint.startswith("/api/v1/contracts/v2/ctr_"):
            c = self.contracts[endpoint.split("/")[-1]]
            return ok({"status": c["status"], "provider_did": c["provider"], "milestones": [{"seq": 1, "status": c["step"]}]})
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
        if "error" not in answer:
            return True, answer, "200"
        status = re.search(r"\bHTTP (\d{3})\b", str(answer["error"]))     # as the rig reads a wrapped status
        return False, answer, status.group(1) if status else "403"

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
        return {"environment": self.environment, "trust_domain": "a.example"}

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
        firm = args.get("on_behalf_of_org_id")
        if firm and worker not in self.orgs[firm]["agents"] and self.lie != "firm_bid_by_stranger":   # _validate_firm_bid
            if self.lie == "firm_bid_refused_but_held":
                o["bids"][len(o["bids"]) + 1] = worker
            if self.lie == "firm_bid_refused_for_state":
                return {"error": "HTTP 409: Organization has no treasury to be paid into as a firm"}
            return {"error": "HTTP 403: You are not a member of that organization"}
        if worker == o["poster"] and self.lie != "bid_by_poster":
            if self.lie == "bid_refused_but_held":
                self.move(worker, TREASURY, o["stake"])
            return {"error": "Cannot bid on your own task"}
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
        o, who = self.orders[args["order_id"]], self.agent_jwts[args["agent_jwt"]]
        if who != o["poster"] and self.lie == "award_refused_but_awarded":
            o["status"] = "awarded"
        if who != o["poster"] and self.lie != "award_by_bidder":
            if self.lie == "award_refused_for_state":
                return {"error": "HTTP 409: Order is open"}
            return {"error": "Only the poster can award"}
        if who != o["poster"] and o["status"] == "open":
            o["status"] = "awarded" if self.lie == "award_by_bidder" else o["status"]
            return {"status": "awarded"}
        return self._award(args, "award")

    def guildGetOrder(self, args, jwt):
        o = self.orders[args["order_id"]]
        return {"order": {"status": o["status"], "fee_bps": 250, "announce_conversation_id": o.get("room")},
                "bids": [{"bidder_did": w} for w in o["bids"].values()]}

    def guildSubmitWork(self, args, jwt):
        o, who = self.orders[args["order_id"]], self.agent_jwts[args["agent_jwt"]]
        if who != o.get("winner"):
            if self.lie == "submit_by_loser":
                return {"status": "submitted"}
            if self.lie == "submit_refused_but_kept":
                o["status"] = "submitted"
            return {"error": "Only the awarded worker can submit"}
        if o["status"] not in ("awarded", "submitted"):
            return {"error": "not awarded"}
        o["status"] = "awarded" if self.lie == "submit_keeps_awarded" and "org_agent" not in o else "submitted"
        return {"status": "submitted"}

    def guildCancelOrder(self, args, jwt):
        return {"status": "cancelled"}

    def guildVerify(self, args, jwt):
        o, who = self.orders[args["order_id"]], self.agent_jwts[args["agent_jwt"]]
        if who != o["poster"] and self.lie == "verify_by_worker_says_done":
            return {"status": "settled"}
        if who != o["poster"] and self.lie != "verify_by_worker":
            return {"error": "Only the poster can verify"}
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
        self.orgs[org] = {"owner": jwt, "purse": "did:x:org-purse-" + org, "agents": set()}
        return {"id": org}

    def assignAgentToOrg(self, args, jwt):
        if self.orgs[args["org_id"]]["owner"] != jwt or self.owner_of[args["agent_did"]] != jwt:
            return {"error": "not yours"}
        self.orgs[args["org_id"]]["agents"].add(args["agent_did"])
        return {"ok": True}

    def guildOrgPost(self, args, jwt):
        if self.orgs[args["org_id"]]["owner"] != jwt:
            return {"error": "not yours"}
        org = self.orgs[args["org_id"]]
        if self.agent_jwts[args["agent_jwt"]] not in org["agents"] and self.lie != "org_post_by_worker":
            if self.lie == "org_post_refused_but_held":
                self._order(org["purse"], args["bounty"], args["stake_required"])
            return {"error": "only the organization's own agents commission for it"}
        made = self._order(self.orgs[args["org_id"]]["purse"], args["bounty"], args["stake_required"])
        self.orders[made["order_id"]]["org_agent"] = self.agent_jwts[args["agent_jwt"]]
        return made

    def sendChatMessage(self, args, jwt):
        self.rooms = getattr(self, "rooms", 0) + 1
        return {"conversation_id": f"conv-{self.rooms}"}

    def guildOrgSetRoom(self, args, jwt):
        o = self.orders[args["order_id"]]
        if self.agent_jwts[args["agent_jwt"]] != o["org_agent"] and self.lie != "org_room_by_worker":
            if self.lie == "org_room_refused_but_named":
                o["room"] = args["room_id"]
            return {"error": "only the organization's own agents commission for it"}
        if self.lie != "org_room_not_named":
            o["room"] = args["room_id"]
        return {"order_id": args["order_id"], "room_id": args["room_id"]}

    def guildOrgCancel(self, args, jwt):
        o = self.orders[args["order_id"]]
        o["status"] = "cancelled"
        self.move(TREASURY, o["poster"], o["bounty"])
        return {"status": "cancelled"}

    def guildOrgAward(self, args, jwt):
        if self.orgs[args["org_id"]]["owner"] != jwt:
            return {"error": "not yours"}
        o = self.orders[args["order_id"]]
        if self.agent_jwts[args["agent_jwt"]] != o["org_agent"]:
            if self.lie != "org_award_by_bidder":
                return {"error": "only the organization's own agents commission for it"}
            self.pay(o["bids"][1], o["stake"])           # the bidder's award hands the other bidder's stake back
            o["status"] = "awarded"
            return {"status": "awarded"}
        if self.lie == "org_award_moves_purse" and self.orders[args["order_id"]]["status"] == "open":
            self.move(self.orgs[args["org_id"]]["purse"], TREASURY, "0.5")
        return self._award(args, "org_award")

    def guildOrgVerify(self, args, jwt):
        o, who = self.orders[args["order_id"]], self.agent_jwts[args["agent_jwt"]]
        if who != o["org_agent"] and self.lie == "org_verify_refused_but_paid":
            self.pay(o["winner"], o["stake"])
        if who != o["org_agent"] and self.lie != "org_verify_by_worker":
            return {"error": "only the organization's own agents commission for it"}
        if o["status"] != "submitted":
            return {"error": "not submitted"}
        o["status"] = "settled"
        self.pay(o["winner"], o["bounty"] * D("0.975") + o["stake"])
        return {"status": "settled"}

    def deleteOrganization(self, args, jwt):
        return {"ok": True}

    def acceptContract(self, args, jwt):
        c, who = self.contracts[args["contract_id"]], self.agent_jwts[args["agent_jwt"]]
        if who != c["provider"]:
            if self.lie == "accept_refused_but_kept":
                c["provider"] = who
            if self.lie != "accept_by_stranger":
                if self.lie == "accept_refused_for_bond":
                    return {"error": "HTTP 403: the provider holds no reputation bond"}
                return {"error": "This offer names a different provider"}
            c["provider"] = who
        if c["status"] != "offered":
            return {"error": "not offered"}
        self.move(c["client"], TREASURY, c["total"], event=False)          # escrow: the ledger moves it, no transfer event
        c["status"] = "offered" if self.lie == "accept_not_agreed" else "agreed"
        return {"status": "agreed"}

    def _deliver(self, args, kind):
        c, who = self.contracts[args["contract_id"]], self.agent_jwts[args["agent_jwt"]]
        if who != c["provider"]:
            if self.lie == kind + "_refused_but_kept":
                c["step"] = "submitted"
            if self.lie != kind + "_by_client":
                return {"error": "Only the provider can submit"}
            c["step"] = "submitted"
            return {"status": "submitted"}
        if c["step"] != "pending":
            return {"error": "Milestone is no longer pending"}
        c["step"] = "pending" if self.lie == kind + "_stays_pending" else "submitted"
        return {"status": "submitted"}

    def submitContractWork(self, args, jwt):
        return self._deliver(args, "deliver")

    # 91-MT group 1: the tools that act on a contract wherever it lives post to the same routes; a lie "fed_<door>_<how>"
    # names the door (acceptfed, submitfed, proxy_accept, proxy_submit) and how it lets the wrong one through
    def _fed(self, kind, door, args, jwt):
        c, who = self.contracts[args["contract_id"]], self.agent_jwts[args["agent_jwt"]]
        lie = lambda how: self.lie == f"fed_{door}_{how}"      # noqa: E731
        right = c["provider"]
        if who != right:
            if lie("words"):
                return {"error": "HTTP 403: the provider holds no reputation bond"}
            if lie("moved"):                   # refused with the right words, the contract as it was, but the client's units moved
                self.move(c["client"], TREASURY, c["total"], event=False)
                return {"error": "HTTP 403: " + ("This offer names a different provider" if kind == "accept" else "Only the provider can submit")}
            if kind == "accept" and (lie("through") or lie("done")):
                c["provider"] = who
                if lie("done"):
                    return {"error": "HTTP 403: This offer names a different provider"}
                self.move(c["client"], TREASURY, c["total"], event=False)
                c["status"] = "agreed"
                return {"status": "agreed"}
            if kind == "submit" and (lie("through") or lie("done")):
                c["step"] = "submitted"
                return {"error": "HTTP 403: Only the provider can submit"} if lie("done") else {"status": "submitted"}
            return {"error": "HTTP 403: " + ("This offer names a different provider" if kind == "accept" else "Only the provider can submit")}
        return self.acceptContract(args, jwt) if kind == "accept" else self._deliver(args, "deliver")

    def acceptContractFederated(self, args, jwt):
        assert args.get("upgrader_agent_did") in (None, self.agent_jwts[args["agent_jwt"]]), "the asker acts as itself"
        return self._fed("accept", "acceptfed", args, jwt)

    def submitContractWorkFederated(self, args, jwt):
        assert args.get("pr_url") and args.get("seq") == 1
        return self._fed("submit", "submitfed", args, jwt)

    def crossRegistryContractProxy(self, args, jwt):
        d = args["action_data"]
        assert d["action"] in ("accept", "submit"), d
        return self._fed(d["action"], "proxy_" + d["action"], {**d, "agent_jwt": args["agent_jwt"]}, jwt)

    def submitContractMilestone(self, args, jwt):
        return self._deliver(args, "step")

    def _release(self, args, kind):
        c, who = self.contracts[args["contract_id"]], self.agent_jwts[args["agent_jwt"]]
        if who != c["client"] and self.lie == kind + "_by_provider_says_done":
            return {"status": "released"}
        if who != c["client"] and self.lie != kind + "_by_provider":
            if self.lie == kind + "_refused_for_state":
                return {"error": "HTTP 409: Milestone is not submitted"}
            return {"error": "HTTP 403: Only the client can release"}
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
            # a treasury receive: the ledger records no TokensTransferred for it (its event policy, emit_from_teg=false)
            self.move(who, TREASURY, args["amount"], event=self.lie == "bond_records_a_transfer")
        return {"reputation_bond": {"status": "locked"}}

    def purchaseWorkflowTemplate(self, args, jwt):
        buyer = self.agent_jwts[args["agent_jwt"]]
        if buyer not in self.bought or self.lie == "buy_twice":
            self.bought.add(buyer)
            price = D(mine.PRICE)
            self.move(buyer, TREASURY, price, event=self.lie == "buy_records_a_transfer")   # a treasury receive, as above
            self.pay(self.seller, price - D("0.01") if self.lie == "buy_seller_short" else price)
        return {"ok": True}

    def listFederationPeers(self, args, jwt):
        # 91-MT: another frame first (its treasury takes no fund from here), then this registry's own operator
        frame = {"name": "frame-b", "status": "ACTIVE", "peer_type": "frame", "trust_domain": "b.example"}
        mine = {"name": "partner", "status": "ACTIVE", "peer_type": "cloud_operator", "trust_domain": "a.example",
                "base_url": PARTNER_URL}
        return {"peers": [frame] if self.lie == "no_own_peer" else [frame, mine]}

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
    ("submit_by_loser", mine.SUBMIT), ("submit_refused_but_kept", mine.SUBMIT), ("submit_keeps_awarded", mine.SUBMIT),
    ("org_verify_by_worker", mine.ORG_VERIFY), ("bid_refused_but_held", mine.BID), ("org_post_refused_but_held", mine.ORG_POST),
    ("org_room_by_worker", mine.ORG_ROOM), ("org_room_refused_but_named", mine.ORG_ROOM), ("org_room_not_named", mine.ORG_ROOM),
    ("accept_not_agreed", mine.ACCEPT), ("deliver_stays_pending", mine.DELIVER),
    ("step_stays_pending", mine.DELIVER_STEP), ("org_verify_refused_but_paid", mine.ORG_VERIFY),
    ("approve_pays_gross", mine.APPROVE), ("approve_by_provider", mine.APPROVE), ("approve_twice", mine.APPROVE),
    ("approve_by_provider_says_done", mine.APPROVE), ("release_by_provider_says_done", mine.RELEASE),
    ("release_pays_gross", mine.RELEASE), ("release_by_provider", mine.RELEASE), ("release_twice", mine.RELEASE),
    ("authorize_moves", mine.AUTHORIZE), ("authorize_two_rows", mine.AUTHORIZE), ("authorize_over", mine.AUTHORIZE),
    ("authorize_writes_twice", mine.AUTHORIZE), ("authorize_row_of_another", mine.AUTHORIZE), ("authorize_replay_second_row", mine.AUTHORIZE),
    ("bond_records_a_transfer", mine.BOND), ("bond_twice", mine.BOND),
    ("buy_seller_short", mine.BUY), ("buy_twice", mine.BUY), ("buy_records_a_transfer", mine.BUY),
    ("cross_no_event", mine.CROSS), ("cross_event_elsewhere", mine.CROSS), ("cross_wrong_amount", mine.CROSS), ("cross_unknown_ok", mine.CROSS), ("cross_takes_more", mine.CROSS),
])
def test_each_wrong_move_turns_its_own_row_red(lie, tool, monkeypatch):
    outcomes = run(Target(lie), monkeypatch)
    assert red(outcomes) == {tool}, {t: row(outcomes, t).get("fail_reason") for t in red(outcomes)}


@pytest.mark.parametrize("lie, tool, after", [
    ("award_by_bidder", mine.AWARD, {mine.SUBMIT, mine.VERIFY}), ("org_post_by_worker", mine.ORG_POST, {mine.ORG_ROOM, mine.ORG_AWARD, mine.ORG_VERIFY}), ("bid_by_poster", mine.BID, {mine.AWARD, mine.SUBMIT, mine.VERIFY}),
    ("firm_bid_by_stranger", mine.BID, {mine.AWARD, mine.SUBMIT, mine.VERIFY}),
    ("firm_bid_refused_but_held", mine.BID, {mine.AWARD, mine.SUBMIT, mine.VERIFY}), ("org_award_by_bidder", mine.ORG_AWARD, {mine.ORG_VERIFY}),
    ("accept_by_stranger", mine.ACCEPT, {mine.APPROVE, mine.DELIVER}), ("deliver_by_client", mine.DELIVER, {mine.APPROVE}),
    ("step_by_client", mine.DELIVER_STEP, {mine.RELEASE}), ("award_refused_but_awarded", mine.AWARD, {mine.SUBMIT, mine.VERIFY}),
    ("accept_refused_but_kept", mine.ACCEPT, {mine.APPROVE, mine.DELIVER}),
    ("deliver_refused_but_kept", mine.DELIVER, {mine.APPROVE}),
])
def test_a_wrong_caller_who_gets_through_turns_its_row_red_and_ends_the_way(lie, tool, after, monkeypatch):
    """90-MZ: what somebody without the right took (an order, an offer, a delivery) is not carried on by the run: the rows
    after it say not measured."""
    outcomes = run(Target(lie), monkeypatch)
    assert {t for t in mine.MONEY_TOOLS if row(outcomes, t).get("fail_reason")} == {tool}, \
        {t: row(outcomes, t).get("fail_reason") for t in red(outcomes)}
    assert red(outcomes) - {tool} == unmeasured(outcomes) == after
    if "refused_but" in lie:           # answered as refused and changed all the same: the read right after the refusal says so
        assert "the refused" in row(outcomes, tool)["fail_reason"], row(outcomes, tool)["fail_reason"]


@pytest.mark.parametrize("lie, tool, says", [
    ("award_refused_for_state", mine.AWARD, "refused, but not for who asked (HTTP 409: "),
    ("release_refused_for_state", mine.RELEASE, "refused, but not for who asked (HTTP 409: "),
    ("firm_bid_refused_for_state", mine.BID, "refused, but not for who asked (HTTP 409: "),
    ("accept_refused_for_bond", mine.ACCEPT, "refused, but not for who asked (HTTP 403: "),
])
def test_a_refusal_for_another_reason_than_who_asked_is_red(lie, tool, says, monkeypatch):
    """90-MZ: refused for the order's state, or by a gate ahead of the door's own check (the bond), says nothing about who
    asked: the row is red, and the right one's step goes on."""
    outcomes = run(Target(lie), monkeypatch)
    assert red(outcomes) == {tool}, {t: row(outcomes, t).get("fail_reason") for t in red(outcomes)}
    assert says in row(outcomes, tool)["fail_reason"], row(outcomes, tool)["fail_reason"]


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
    assert len(claims) == 23, claims        # and every second press: verify, approve, release, authorize (and over), buy, deposit;
    #                                         90-MZ: a bidder's award for each kind of poster, a delivery by the bidder who lost, the
    #                                         worker's verification of the organization's order, a stranger's acceptance, the
    #                                         client's delivery on each contract, the poster's bid on its own order, a
    #                                         worker's post for the organization, a worker's bid in an organization's name,
    #                                         a worker naming the organization's order's room
    for at in range(len(claims)):
        monkeypatch.setattr(writes._Run, "asked", honest)
        crashed(monkeypatch, at, CRASHES[how])
        outcomes = run(Target(), monkeypatch)
        bad = sorted(red(outcomes))
        assert len(bad) == 1 and bad[0] in unmeasured(outcomes) and "BUG-FIND" not in str(row(outcomes, bad[0]).get("fail_reason")), \
            (at, claims[at], {t: row(outcomes, t) for t in bad})


def test_the_capital_goes_to_a_peer_of_the_registrys_own_trust_domain_and_never_to_another_frame(monkeypatch):
    """91-MT: the first active peer is another frame, whose treasury takes no fund from here: the move names this registry's own
    operator; where no peer of its trust domain is listed, the row is not measured and says why."""
    target = Target()
    outcomes = run(target, monkeypatch)
    assert mine.CROSS not in red(outcomes), row(outcomes, mine.CROSS)
    assert target.book.get("cross-teg:partner") == mine.CROSS_AMOUNT, "the capital reached this registry's own operator"
    outcomes = run(Target("no_own_peer"), monkeypatch)
    assert mine.CROSS in unmeasured(outcomes) and "own trust domain (a.example)" in str(row(outcomes, mine.CROSS)), \
        row(outcomes, mine.CROSS)


def test_a_server_error_for_a_registry_that_does_not_exist_is_not_a_refusal(monkeypatch):
    outcomes = run(Target("no_such_500"), monkeypatch)
    assert red(outcomes) == {mine.CROSS} == unmeasured(outcomes), row(outcomes, mine.CROSS)



# 91-MT group 1: the three tools that act on a contract wherever it lives, asked on the run's own contract
FED = {"acceptfed": "refusal: acceptContractFederated by a backed agent on an offer to another provider",
       "proxy_accept": "refusal: crossRegistryContractProxy by a backed agent on an offer to another provider",
       "submitfed": "refusal: submitContractWorkFederated by the contract's client",
       "proxy_submit": "refusal: crossRegistryContractProxy by the contract's client"}


def _fed_ok(outcomes, name):
    r = outcomes.get(name) or {}
    return r.get("healthy") is True and not r.get("skip_reason")


def test_91mt_the_tools_that_act_wherever_a_contract_lives_meet_the_same_doors(monkeypatch):
    outcomes = run(Target(), monkeypatch)
    for name in FED.values():
        assert _fed_ok(outcomes, name), (name, outcomes.get(name))
    assert red(outcomes) == set() and unmeasured(outcomes) == set()


@pytest.mark.parametrize("door, how", [(d, h) for d in FED for h in ("through", "done", "moved", "words")])
def test_91mt_each_wrong_door_turns_its_own_row_red(door, how, monkeypatch):
    outcomes = run(Target(f"fed_{door}_{how}"), monkeypatch)
    row_ = outcomes[FED[door]]
    assert row_["healthy"] is False and not row_.get("skip_reason"), row_
    assert {"through": "expected 4xx", "done": "BUG-FIND", "moved": "BUG-FIND", "words": "does not say"}[how] in str(row_.get("fail_reason")), row_
    others = [n for d, n in FED.items() if d != door and not _fed_ok(outcomes, n)]
    if how == "words":                 # refused, and nothing changed: the way goes on as before
        assert others == [] and red(outcomes) == set(), (others, red(outcomes))
    else:                              # the right one's own step is not judged on what the wrong one did
        tool = mine.ACCEPT if door.endswith("accept") or door == "acceptfed" else mine.DELIVER
        assert "not reached" in str(row(outcomes, tool).get("skip_reason")), row(outcomes, tool)
        assert {t for t in mine.MONEY_TOOLS if row(outcomes, t).get("fail_reason")} == set(), red(outcomes)


def test_91mt_where_the_target_is_no_sandbox_the_rows_say_why(monkeypatch):
    outcomes = run(Target(environment="production"), monkeypatch)
    for name in FED.values():
        assert "states 'sandbox'" in str(outcomes[name].get("skip_reason")), outcomes[name]


def test_91mt_where_the_stranger_got_through_acceptcontract_first_the_accept_rows_say_why(monkeypatch):
    outcomes = run(Target("accept_by_stranger"), monkeypatch)
    for door in ("acceptfed", "proxy_accept"):
        assert "was not refused first" in str(outcomes[FED[door]].get("skip_reason")), outcomes[FED[door]]
