"""89-MT8: twenty tools compared with a second source. Honest, every row is green; each way of being wrong turns its row
red. One stand-in target plays the ledger, the event store, the tools and the rows: events arrive one tick late, the
exchange moves units without a transfer event, a developer's first agent is paid a starting grant, and balances answer
only to their owner's token."""
import asyncio
import json
from decimal import Decimal
from types import SimpleNamespace
from urllib.parse import unquote

import pytest

from agentvault_registry.api_tests.contracts import earned_ad_compared_access as access
from agentvault_registry.api_tests.contracts import earned_ad_compared_money as money
from agentvault_registry.api_tests.contracts import earned_ad_compared_reads as reads
from agentvault_registry.api_tests.contracts import earned_ad_compared_trade as trade
from agentvault_registry.api_tests.contracts import earned_ad_writes_own as writes
from agentvault_registry.api_tests.contracts.earned_fixtures import effect_name

D = Decimal
TREASURY = "did:theprotocol:teg_system_treasury"
FEES = "teg:system:fee_collector"
ESCROW = "teg:system:exchange_escrow"
FEE = D("0.003")


def err(text="refused", code="403"):
    return {"error": text, "code": code}


class World:
    """`lie` names the one thing done wrong; `crash` = (tool, how) answers that tool's refusal with no plain answer."""

    def __init__(self, lie="", environment="sandbox", crash=None, old_contracts=False):
        self.lie, self.environment, self.crash, self.old_contracts = lie, environment, crash, old_contracts
        self.tick, self.n, self.rows = 0, 0, []
        self.book = {TREASURY: D(1000000), FEES: D(1000), ESCROW: D(0)}
        self.devs, self.owner_of, self.agent_of, self.firsts = {}, {}, {}, set()
        self.tokens, self.orders, self.orgs, self.auths, self.contracts = set(), {}, {}, {}, {}
        self.blocks, self.seats, self.attestations, self.policies, self.shares = set(), {}, {}, {}, {}

    # ── the ledger ──────────────────────────────────────────────
    def next(self, kind):
        self.n += 1
        return f"{kind}-{self.n:08d}"

    def emit(self, kind, sender, data):
        self.rows.append({"at": self.tick + 1, "id": self.next("ev"), "event_type": kind, "aggregate_id": sender, "data": data})

    def move(self, sender, receiver, amount, event=True):
        amount = D(str(amount))
        self.book[sender] = self.book.get(sender, D(0)) - amount
        self.book[receiver] = self.book.get(receiver, D(0)) + amount
        tx = self.next("tx")
        if event:
            self.emit("TokensTransferred", sender, {"from": sender, "to": receiver, "amount": str(amount), "transaction_id": tx})
        self.sent = getattr(self, "sent", []) + [{"transaction_id": tx, "sender": sender, "receiver": receiver,
                                                  "amount": f"{amount:.18f}", "status": "completed"}]
        return tx

    def seen(self, of=None):
        rows = [r for r in self.rows if r["at"] <= self.tick]
        return [r for r in rows if of is None or of in (r["data"].get("from"), r["data"].get("to"), r["aggregate_id"])]

    def projection(self, did):
        value = self.book.get(did, D(0))
        for r in self.rows:
            if r["at"] > self.tick and r["event_type"] == "TokensTransferred":
                value += D(r["data"]["amount"]) if r["data"]["from"] == did else 0
                value -= D(r["data"]["amount"]) if r["data"]["to"] == did else 0
        return value

    def who(self, args):
        return self.agent_of[args["agent_jwt"]]

    # ── the bridges ────────────────────────────────────────────────
    async def admin(self, tool, args, jwt=None, timeout=30):
        if tool.endswith("adminQueryEventStore"):
            path = unquote(args["path"])
            if "/projections/balance/" in path:
                return True, {"ok": True, "response": {"liquid_balance": str(self.projection(path.rsplit('/', 1)[1]))}}, "200"
            of = path.rsplit("/", 1)[1] if "/aggregate/" in path else None
            return True, {"ok": True, "response": self.seen(of)}, "200"
        if tool.endswith("generateTutorialProof"):
            return True, {"proof_bytes_base64": "cHJvb2Y=", "public_inputs": {"reference_label": "x"}}, "200"
        status, response = self.route(args["method"], args["endpoint"], args.get("body") or {}, args.get("developer_jwt", jwt))
        return True, {"status_code": status, "response": response}, str(status)

    def route(self, method, endpoint, body, jwt):
        if endpoint.endswith("/fund-agent"):
            tx = self.move(TREASURY, body["target_agent_did"], body["amount"])
            return 200, {"transaction_id": tx, "legs": [{"transaction_id": tx}]}
        if endpoint.endswith("/reputation-bond/backstop"):
            self.backed = getattr(self, "backed", set()) | {endpoint.split("/")[-3]}
            return 200, {"status": "locked"}
        if endpoint.endswith("/delegations"):
            return 200, {"status": "ok"}
        if endpoint == "/api/v1/contracts/v2":
            cid = self.next("ctr_")
            self.contracts[cid] = {"client": self.agent_of[jwt], "provider": body.get("provider_did"), "status": "offered"}
            return 200, {"id": cid}
        if endpoint.startswith("/api/v1/contracts/v2/"):
            self.contracts[endpoint.split("/")[5]]["status"] = "cancelled"
            return 200, {}
        if "/organizations/" in endpoint:
            org = self.orgs[endpoint.split("/")[4]]
            if org["owner"] != jwt:
                return 403, {"detail": "not yours"}
            if endpoint.endswith("/sweep"):
                self.move(org["purse"], body["dest_agent_did"], self.book.get(org["purse"], D(0)), event=False)
                org["swept"] = True
                return 200, {}
            return 200, {"treasury_agent_did": org["purse"], "balance": str(self.book.get(org["purse"], D(0)))}
        raise AssertionError((method, endpoint))

    async def rpc(self, tool, args, jwt=None, timeout=30):
        name = tool.removeprefix("theprotocol_")
        if self.crash and self.crash[0] == name and self.refusing(name, args, jwt):
            code = {"server_error": "500", "timeout": "504"}[self.crash[1]]
            return False, {"error": "no plain answer"}, code
        answer = getattr(self, name)(args, jwt)
        if "error" in answer:
            return False, answer, answer["code"]
        return True, answer, "200"

    def refusing(self, name, args, jwt):
        """Whether this call is one the honest target refuses (only those are crashed)."""
        probe = {k: v for k, v in self.__dict__.items()}
        copy = World.__new__(type(self))
        import copy as c
        copy.__dict__ = c.deepcopy({k: v for k, v in probe.items() if k != "crash"})
        copy.crash = None
        return "error" in getattr(copy, name)(args, jwt)

    async def db(self, sql, params, write=False):
        if "status FROM a2a_payment_authorizations" in sql:
            return self.auths[params["id"]]["status"], None
        if "count(*) FROM a2a_payment_authorizations" in sql:
            return sum(1 for a in self.auths.values() if a["caller"] == params["did"]), None
        if "FROM chat_blocks" in sql:
            return int((params["a"], params["b"]) in self.blocks), None
        if "SELECT state FROM conversation_participants" in sql:
            return self.seats.get(params["c"], {}).get(params["d"]), None
        if "FROM conversation_participants" in sql:
            return json.dumps([{"id": c, "state": s[params["did"]]} for c, s in self.seats.items() if params["did"] in s]), None
        if "FROM contracts" in sql:
            ids = params["ids"].split(",")
            return json.dumps([{"id": i, "client": c["client"], "provider": c["provider"], "status": c["status"]}
                               for i, c in self.contracts.items() if i in ids]), None
        raise AssertionError(sql)

    async def dev_login(self, email, password):
        dev = next(d for d in self.devs.values() if d["email"] == email)
        old = password != dev["password"]
        if old and self.lie == "old_password_signs":
            return "200", {}
        if not old and self.lie == "new_password_fails":
            return "401", {}
        return ("401" if old else "200"), {}

    # ── accounts ────────────────────────────────────────────────
    def getPublicRegistryConfig(self, args, jwt):
        return {"environment": self.environment}

    def getBatchAgentBalances(self, args, jwt):
        return {"balances": {d: {"balance": str(self.book.get(d, D(0)))} for d in args["agent_dids"] if self.owner_of.get(d) == jwt}}

    def getMyBalance(self, args, jwt):
        return {"liquid_balance": str(self.book.get(self.who(args), D(0))), "staked_balance": "0"}

    def getAuthProfile(self, args, jwt):
        return {"id": 1} if jwt in self.tokens else err("token revoked", "401")

    def logoutSession(self, args, jwt):
        if self.lie != "logout_keeps":
            self.tokens.discard(jwt)
        return {"ok": True}

    def changePassword(self, args, jwt):
        dev = self.devs[jwt]
        if args["current_password"] != dev["password"] and self.lie == "change_wrong_current_says_done":
            return {"ok": True}
        if args["current_password"] != dev["password"] and self.lie == "change_refused_ends_session":
            self.tokens.discard(jwt)
        if args["current_password"] != dev["password"] and self.lie != "change_without_current":
            return err("wrong password", "401")
        dev["password_on_target"] = dev["password"] = args["new_password"]
        if self.lie != "change_keeps_session":
            self.tokens.discard(jwt)
        return {"ok": True}

    # ── payments ─────────────────────────────────────────────────
    def authorizePayment(self, args, jwt):
        if args["target_agent_did"] not in getattr(self, "backed", set()):          # as the registry: no bond, no payment
            return {"error": "HTTP 403: the payee holds no reputation bond"}
        tid = self.next("auth")
        self.auths[tid] = {"caller": self.who(args), "target": args["target_agent_did"], "amount": D(args["amount"]),
                           "status": "authorized", "token": "token-" + tid}
        return {"token_id": tid, "token": "token-" + tid}

    def _auth(self, args):
        return next(a for a in self.auths.values() if a["token"] == args["token"])

    def releasePayment(self, args, jwt):
        a = self._auth(args)
        if self.who(args) != a["caller"] and self.lie == "release_refused_but_released":
            a["status"] = "released"
        if self.who(args) != a["caller"] and self.lie != "release_by_payee":
            if self.lie == "release_refused_for_state":
                return err("release failed (HTTP 400): Cannot release token in status: authorized", "400")
            return err("Only the caller can release a token")
        if a["status"] != "authorized":
            return err("cannot release", "409")
        if self.lie != "release_stays":
            a["status"] = "released"
        if self.lie == "release_moves":
            self.move(a["caller"], a["target"], a["amount"])
        return {"status": "released"}

    def releasePaymentById(self, args, jwt):
        self.auths[args["token_id"]]["status"] = "released"
        return {"status": "released"}

    def settlePayment(self, args, jwt):
        a = self._auth(args)
        if self.who(args) != a["caller"] and self.lie != "settle_by_payee":
            if self.lie == "settle_refused_other_words":      # 90-MZ: 403, but another gate's words
                return err("HTTP 403: the payer's wallet could not settle this payment")
            return err("HTTP 403: Only the caller (payer) agent can settle this token")
        if a["status"] == "released" and self.lie == "settle_released_says_done":
            return {"status": "settling"}
        if a["status"] == "settled":
            if self.lie == "settle_twice_answers_odd":
                return {"status": "failed"}
            if self.lie == "settle_twice_pays":
                self.move(a["caller"], a["target"], a["amount"])
            return {"status": "settled"}
        if a["status"] != "authorized" and self.lie != "settle_released":
            return err("cannot settle", "409")
        a["status"] = "settling" if self.lie == "settle_status_stuck" else "settled"
        amount = a["amount"] - (D("0.0000000001") if self.lie == "settle_short" else 0)
        self.move(a["caller"], a["target"], amount, event=self.lie != "settle_no_event")
        fee = D("0.5") if self.lie == "settle_fee_huge" else FEE
        self.book[a["caller"]] -= fee
        self.book[FEES] += fee
        if self.lie != "settle_fee_unsaid":
            self.emit("TransactionFeeCollected", a["caller"], {"from": a["caller"], "to": FEES, "amount": str(fee),
                                                               "fee_amount": str(fee)})
        return {"status": "settling"}

    def transferUnits(self, args, jwt):
        return {"transaction_id": self.move(self.who(args), args["recipient_did"], args["amount"])}

    # ── the Guild ──────────────────────────────────────────────
    def _order(self, poster, args):
        self.move(poster, TREASURY, args["bounty"])
        oid = self.next("gwo")
        self.orders[oid] = {"poster": poster, "bounty": D(args["bounty"]), "stake": D(args["stake_required"]),
                            "bids": [], "status": "open"}
        return {"order_id": oid}

    def guildPostOrder(self, args, jwt):
        return self._order(self.who(args), args)

    def guildBid(self, args, jwt):
        o, worker = self.orders[args["order_id"]], self.who(args)
        self.move(worker, TREASURY, o["stake"])
        o["bids"].append(worker)
        return {"bid_id": len(o["bids"])}

    def guildGetOrder(self, args, jwt):
        return {"order": {"status": self.orders[args["order_id"]]["status"]}}

    def _cancel(self, o, poster_ok, prefix):
        if (not poster_ok and self.lie == prefix + "_by_bidder_says_done") or \
                (o["status"] != "open" and self.lie == prefix + "_twice_says_done"):
            return {"status": "cancelled"}
        if o["status"] != "open" and self.lie == prefix + "_refused_but_moves":
            self.move(TREASURY, o["poster"], o["bounty"])
            return err("not open", "409")
        if not poster_ok and self.lie != prefix + "_by_bidder":
            if self.lie == prefix + "_refused_other_words":      # 90-MZ: 403, but another gate's words
                return err("HTTP 403: Guild is disabled for this agent")
            return err("HTTP 403: " + ("Only the poster can cancel" if prefix == "cancel"
                                       else "only the organization's own agents commission for it"))
        if o["status"] != "open" and self.lie != prefix + "_twice":
            return err("not open", "409")
        o["status"] = "open" if self.lie == prefix + "_stays_open" else "cancelled"
        bounty = o["bounty"] - (D("0.0000000001") if self.lie == prefix + "_short" else 0)
        if self.lie != prefix + "_keeps_bounty":
            self.move(TREASURY, o["poster"], bounty, event=self.lie != prefix + "_bounty_no_event")
        if self.lie != prefix + "_keeps_stakes":
            for worker in o["bids"]:
                self.move(TREASURY, worker, o["stake"])
        return {"status": "cancelled"}

    def guildCancelOrder(self, args, jwt):
        o = self.orders[args["order_id"]]
        return self._cancel(o, self.who(args) == o["poster"], "cancel")

    def createOrganization(self, args, jwt):
        org = self.next("org")
        self.orgs[org] = {"owner": jwt, "purse": "did:x:purse-" + org, "member": None}
        return {"id": org}

    def assignAgentToOrg(self, args, jwt):
        self.orgs[args["org_id"]]["member"] = args["agent_did"]
        return {"ok": True}

    def guildOrgPost(self, args, jwt):
        return self._order(self.orgs[args["org_id"]]["purse"], args)

    def guildOrgCancel(self, args, jwt):
        member = self.who(args) == self.orgs[args["org_id"]]["member"]
        return self._cancel(self.orders[args["order_id"]], member, "org_cancel")

    def deleteOrganization(self, args, jwt):
        self.orgs[args["org_id"]]["deleted"] = True
        return {"ok": True}

    # ── the exchange ───────────────────────────────────────────────
    def getAgoraListing(self, args, jwt):
        return {"ipo_price": "1.000000000000000000"}

    def placeAgoraOrder(self, args, jwt):
        me, cost = self.who(args), D(args["price"]) * args["qty"]
        if cost > self.book.get(me, D(0)) and self.lie != "place_over":
            return err("insufficient", "402")
        oid = self.next("ord")
        self.shares[oid] = {"agent": me, "escrow": cost, "status": "open"}
        if self.lie != "place_takes_nothing":
            self.move(me, ESCROW, cost, event=self.lie == "place_writes_a_transfer")
        return {"status": "open"} if self.lie == "place_no_id" else {"order_id": oid, "status": "open"}

    def getMyAgoraOrders(self, args, jwt):
        extra = D("0.5") if self.lie == "place_row_wrong" else D(0)
        return {"orders": [{"order_id": i, "status": o["status"], "escrow_amount": str(o["escrow"] + extra)}
                           for i, o in self.shares.items() if o["agent"] == self.who(args)]}

    def cancelAgoraOrder(self, args, jwt):
        o = self.shares[args["order_id"]]
        if (o["agent"] != self.who(args) and self.lie == "unplace_by_stranger_says_done") or \
                (o["status"] != "open" and self.lie == "unplace_twice_says_done"):
            return {"status": "cancelled"}
        if o["agent"] != self.who(args) and self.lie != "unplace_by_stranger":
            return err("not your order")
        if o["status"] != "open" and self.lie != "unplace_twice":
            return err("order is cancelled", "409")
        o["status"] = "open" if self.lie == "unplace_stays_open" else "cancelled"
        back = o["escrow"] - (D("0.01") if self.lie == "unplace_short" else 0)
        self.move(ESCROW, o["agent"], back, event=False)
        return {"order_id": args["order_id"], "status": "cancelled"}

    def buyAgoraLaunch(self, args, jwt):
        me = self.who(args)
        if args["qty"] > 100 and self.lie != "launch_over":
            return err("launch allocation remaining", "409")
        amount = D(args["qty"])
        self.move(me, ESCROW, amount, event=False)
        if self.lie != "launch_proceeds_missing":
            self.move(ESCROW, self.orgs["org-of-the-listing"]["purse"], amount, event=False)
        return {"purchase_id": "p1", "status": "rejected" if self.lie == "launch_rejected" else "allocated"}

    # ── chat ───────────────────────────────────────────────────
    def sendChatMessage(self, args, jwt):
        me, to = self.who(args), args["target_agent_did"]
        if (me, to) in self.blocks and self.lie != "block_not_held":
            return err("you have blocked this principal")
        if self.lie == "unblock_still_refused" and getattr(self, "unblocked", False):
            return err("still refused")
        cid = next((c for c, s in self.seats.items() if set(s) == {me, to}), None) or self.next("conv")
        state = "left" if (to, me) in self.blocks and self.lie != "block_shows" else \
            "active" if self.owner_of[me] == self.owner_of[to] else "pending"
        self.seats.setdefault(cid, {me: "active", to: state})
        self.seats[cid][me] = "active"
        return {"conversation_id": cid}

    def listConversations(self, args, jwt):
        me, want = self.who(args), "pending" if args.get("state") == "requests" else "active"
        items = [{"id": c, "my_state": s[me]} for c, s in self.seats.items() if s.get(me) == want]
        if self.lie == "list_omits_conversation":
            items = []
        items = [i for i in items if i["id"] != getattr(self, "hidden", None)]
        if self.lie == "list_no_list":
            return {"items": None}
        if self.lie == "list_foreign_conversation" and want == "active" and items:
            items.append({"id": "conv-somebody-elses", "my_state": "active"})
        if self.lie == "list_shows_stranger" and want == "active":
            items = [{"id": c, "my_state": "active"} for c in self.seats]
        return {"items": items}

    def blockChatPrincipal(self, args, jwt):
        if self.lie != "block_no_row":
            self.blocks.add((self.who(args), args["agent_did"]))
        return {"blocked": True}

    def unblockChatPrincipal(self, args, jwt):
        me, other = self.who(args), args["agent_did"]
        if self.lie == "blocked_lifts":
            self.blocks.discard((other, me))
        if self.lie != "unblock_keeps_row":
            self.blocks.discard((me, other))
        self.unblocked = bool((me, other) not in self.blocks and not self.blocks)
        return {"blocked": False}

    def respondChatRequest(self, args, jwt):
        me, seats = self.who(args), self.seats[args["conversation_id"]]
        if me not in seats:
            if self.lie == "respond_refused_but_accepts":
                seats.update({k: "active" for k, v in seats.items() if v == "pending"})
            if self.lie != "respond_by_third":
                return err("not a participant")
            return {"state": "active"}
        if seats[me] != "pending":
            return err("cannot accept", "409")
        if self.lie != "respond_stays":
            seats[me] = "active"
        if self.lie == "respond_unlisted":
            self.hidden = args["conversation_id"]
        return {"state": "active"}

    # ── attestations ───────────────────────────────────────────────
    def submitAttestation(self, args, jwt):
        att = self.next("att")
        self.attestations[att] = {"agent": self.who(args), "revoked": None}
        return {"status": "verified", "attestation_id": att}

    def reverifyAttestation(self, args, jwt):
        a = self.attestations[args["attestation_id"]]
        return {"verified": not a["revoked"], "revoked": bool(a["revoked"])}

    def agentRevokeAttestation(self, args, jwt):
        a = self.attestations[args["attestation_id"]]
        if a["agent"] != self.who(args) and self.lie == "revoke_refused_but_revokes":
            a["revoked"] = "2026-12-26T00:00:00Z"
        if a["agent"] != self.who(args) and self.lie != "revoke_by_other":
            return err("Agents may only self-revoke their own attestations")
        if self.lie != "revoke_nothing":
            a["revoked"] = "2026-12-26T00:00:00Z"
        return {"ok": True}

    def getAttestationDetail(self, args, jwt):
        return {"revoked_at": self.attestations[args["attestation_id"]]["revoked"]}

    # ── policies ──────────────────────────────────────────────────
    def createTegPolicy(self, args, jwt):
        pid = self.next("pol")
        self.policies[pid] = True
        return {"policy_id": pid}

    def getTegPolicy(self, args, jwt):
        return {"is_active": self.policies[args["policy_id"]]}

    def deleteTegPolicy(self, args, jwt):
        if jwt != "admin" and self.lie == "delete_refused_but_deletes":
            self.policies[args["policy_id"]] = False
        if jwt != "admin" and self.lie != "delete_by_anyone":
            return err("Admin flag required: admin_treasury")
        if self.lie != "delete_nothing":
            self.policies[args["policy_id"]] = False
        return {"message": "deactivated"}

    # ── the private reads ──────────────────────────────────────────────
    def getMyTegBalance(self, args, jwt):
        me = self.who(args)
        if self.lie == "balance_of_another":
            me = next(d for d, o in self.owner_of.items() if d != me)
        if self.lie == "balance_to_stranger" and self.owner_of[me] != "dev-1":
            me = next(d for d, o in self.owner_of.items() if o == "dev-1")
        extra = D("0.0000000001") if self.lie == "balance_off" else 0
        return {"agent_id": me, "balance": str(self.book.get(me, D(0)) + extra)}

    def getMyDeveloperTegSummary(self, args, jwt):
        everyone = self.lie == "summary_counts_everyone" or (self.lie == "summary_of_a_stranger_wrong" and jwt != "dev-1")
        mine = [d for d, o in self.owner_of.items() if o == jwt or everyone]
        extra = D(1) if self.lie == "summary_off" else 0
        return {"total_liquid_balance": str(sum(self.book.get(d, D(0)) for d in mine) + extra), "agent_count": len(mine)}

    def getUnitTransactions(self, args, jwt):
        me, asked = self.who(args), args["agent_did"]
        if me != asked and self.lie != "history_to_stranger":
            return err("can only query your own transactions")
        rows = [r for r in self.sent if asked in (r["sender"], r["receiver"])]
        return {"transactions": rows[:-1] if self.lie == "history_omits" else rows}

    def getMyPaymentAuthorizations(self, args, jwt):
        me = self.who(args)
        rows = [{"token_id": i, "target_agent_did": a["target"], "amount": str(a["amount"]), "status": a["status"]}
                for i, a in self.auths.items() if a["caller"] == me or self.lie == "authorizations_to_stranger"]
        if self.lie == "authorizations_wrong_amount":
            rows = [{**r, "amount": "0.5"} for r in rows]
        return {"tokens": [] if self.lie == "authorizations_omit" else rows}

    def getMyContracts(self, args, jwt):
        me = self.who(args)
        rows = []
        for cid, c in self.contracts.items():
            public = c["status"] == "offered" and not c["provider"]
            visible = public if self.old_contracts else me in (c["client"], c["provider"])
            if self.lie == "contracts_show_private":
                visible = True
            if self.lie == "contracts_omit" and public:
                visible = False
            if visible:
                rows.append({"ref": cid})
        return {"contracts": rows}


def inline_jwt_refused(tool, args):
    """What the MCP server does with an inline agent_jwt (mcp/server.py): it takes it off only for a tier 2 tool (TIER2_TOOLS)
    and calls every other tool with it as a keyword, so a tool that has no such parameter fails (live on sbx-alpha 2026-12-27:
    guildGetOrder, read with the poster's token, gave no order). None when the call is one the server takes."""
    if "agent_jwt" not in args:
        return None
    import inspect
    from agentvault_registry.mcp import server as mcp_server
    full = "theprotocol_" + tool.removeprefix("theprotocol_")
    fn = mcp_server.TOOL_DISPATCH.get(full)
    if fn is None or full in mcp_server.TIER2_TOOLS:
        return None
    if any(p.name == "agent_jwt" or p.kind is p.VAR_KEYWORD for p in inspect.signature(fn).parameters.values()):
        return None
    return f"Invalid params: got an unexpected keyword argument 'agent_jwt' ({full} is not a tier 2 tool)"


def stand_in(world):
    class Own:
        def __init__(self, rpc, parse, bag, what):
            pass

        async def developer(self, role, verify=True):
            n = len(world.devs) + 1
            token = f"dev-{n}"
            world.devs[token] = {"developer_id": n, "access_token": token, "email": f"{n}@x.test", "password": f"Pw!{n}-first"}
            world.tokens.add(token)
            return dict(world.devs[token]) if role != "password" else world.devs[token]

        async def agent(self, dev, label):
            did, jwt = world.next("did:x:agent"), world.next("agent-jwt")
            world.agent_of[jwt], world.owner_of[did] = did, dev["access_token"]
            if dev["access_token"] not in world.firsts:          # a developer's first agent is paid the starting grant
                world.firsts.add(dev["access_token"])
                world.move(TREASURY, did, "1000")
            return {"did": did, "agent_jwt": jwt, "owner_jwt": dev["access_token"], "developer_id": dev["developer_id"]}

        async def close(self):
            pass

    return Own


def run(module, world, monkeypatch, listing=True):
    Own = stand_in(world)

    async def tick(seconds):
        world.tick += 1

    for target in (module, writes):
        monkeypatch.setattr(target, "Throwaways", Own)
    for target in (module, money):
        monkeypatch.setattr(target, "asyncio", SimpleNamespace(sleep=tick), raising=False)
    world.orgs["org-of-the-listing"] = {"owner": "admin", "purse": "did:x:purse-of-the-listing", "member": None}
    values = {"scratch_listing": "P3TEST", "organization_id": "org-of-the-listing"} if listing else {}
    bag = SimpleNamespace(developer_jwt="admin", rpc_admin=world.admin, target_db=world.db, dev_login=world.dev_login,
                          flow_values=values)
    world.tokens.add("admin")
    lifecycle = module.LIFECYCLES[0]["runner"]
    outcomes = {}
    asyncio.run(lifecycle(world.rpc, lambda body: body, bag, outcomes))
    return outcomes


TOOLS = {trade: trade.TRADE_TOOLS, access: access.ACCESS_TOOLS, reads: reads.READ_TOOLS}


def red(outcomes):
    return {name for name, row in outcomes.items() if "BUG-FIND" in str(row.get("fail_reason"))}


def why(outcomes):
    return {t: (outcomes.get(effect_name(t)) or {"skip_reason": "no row"}).get("skip_reason")
            or (outcomes.get(effect_name(t)) or {}).get("fail_reason") for t in
            [k.removesuffix(" [effect]") for k in []]} or {
        n: r.get("skip_reason") or r.get("fail_reason") for n, r in outcomes.items() if r.get("skip_reason") or not r.get("healthy")}


@pytest.mark.parametrize("module, count", [(trade, 7), (access, 7), (reads, 6)])
def test_an_honest_target_leaves_every_row_green_and_measured(module, count, monkeypatch):
    world = World()
    outcomes = run(module, world, monkeypatch)
    assert len(TOOLS[module]) == count
    assert not why(outcomes), why(outcomes)
    assert all(effect_name(t) in outcomes for t in TOOLS[module])


def test_the_contract_read_holds_on_the_list_as_it_was_before(monkeypatch):
    outcomes = run(reads, World(old_contracts=True), monkeypatch)
    assert not why(outcomes), why(outcomes)


@pytest.mark.parametrize("module", [trade, access, reads])
def test_a_target_that_does_not_state_sandbox_is_left_alone(module, monkeypatch):
    world = World(environment="production")
    outcomes = run(module, world, monkeypatch)
    assert not world.devs and not red(outcomes)
    assert all(outcomes[effect_name(t)]["skip_reason"] for t in TOOLS[module])


def test_without_a_listing_of_its_own_the_exchange_is_not_touched(monkeypatch):
    world = World()
    outcomes = run(trade, world, monkeypatch, listing=False)
    assert not world.shares and not red(outcomes)
    assert all(outcomes[effect_name(t)]["skip_reason"] for t in trade.AGORA_TOOLS)


LIES = [
    (trade, "release_by_payee", trade.RELEASE_PAY), (trade, "release_stays", trade.RELEASE_PAY),
    (trade, "release_moves", trade.RELEASE_PAY), (trade, "settle_released", trade.RELEASE_PAY),
    (trade, "settle_by_payee", trade.SETTLE), (trade, "settle_short", trade.SETTLE), (trade, "settle_no_event", trade.SETTLE),
    (trade, "settle_fee_unsaid", trade.SETTLE), (trade, "settle_fee_huge", trade.SETTLE),
    (trade, "settle_status_stuck", trade.SETTLE), (trade, "settle_twice_pays", trade.SETTLE),
    (trade, "cancel_by_bidder", trade.CANCEL), (trade, "cancel_short", trade.CANCEL), (trade, "cancel_keeps_stakes", trade.CANCEL),
    (trade, "cancel_bounty_no_event", trade.CANCEL), (trade, "cancel_stays_open", trade.CANCEL), (trade, "cancel_twice", trade.CANCEL),
    (trade, "org_cancel_by_bidder", trade.ORG_CANCEL), (trade, "org_cancel_refused_other_words", trade.ORG_CANCEL),
    (trade, "settle_refused_other_words", trade.SETTLE), (trade, "cancel_refused_other_words", trade.CANCEL),
    (trade, "org_cancel_keeps_bounty", trade.ORG_CANCEL),
    (trade, "org_cancel_bounty_no_event", trade.ORG_CANCEL), (trade, "org_cancel_keeps_stakes", trade.ORG_CANCEL),
    (trade, "org_cancel_twice", trade.ORG_CANCEL),
    (trade, "place_over", trade.PLACE), (trade, "place_takes_nothing", trade.PLACE), (trade, "place_writes_a_transfer", trade.PLACE),
    (trade, "place_row_wrong", trade.PLACE), (trade, "unplace_by_stranger", trade.UNPLACE), (trade, "unplace_short", trade.UNPLACE),
    (trade, "unplace_stays_open", trade.UNPLACE), (trade, "unplace_twice", trade.UNPLACE),
    (trade, "launch_over", trade.LAUNCH), (trade, "launch_proceeds_missing", trade.LAUNCH), (trade, "launch_rejected", trade.LAUNCH),
    (access, "logout_keeps", access.LOGOUT), (access, "change_without_current", access.PASSWORD),
    (access, "change_keeps_session", access.PASSWORD), (access, "old_password_signs", access.PASSWORD),
    (access, "new_password_fails", access.PASSWORD), (access, "block_no_row", access.BLOCK), (access, "block_not_held", access.BLOCK),
    (access, "block_shows", access.BLOCK), (access, "blocked_lifts", access.UNBLOCK), (access, "unblock_keeps_row", access.UNBLOCK),
    (access, "unblock_still_refused", access.UNBLOCK), (access, "respond_by_third", access.RESPOND),
    (access, "respond_stays", access.RESPOND), (access, "revoke_by_other", access.REVOKE_ATT),
    (access, "revoke_nothing", access.REVOKE_ATT), (access, "delete_by_anyone", access.DELETE_POLICY),
    (access, "delete_nothing", access.DELETE_POLICY),
    (reads, "balance_off", reads.MY_BALANCE), (reads, "balance_of_another", reads.MY_BALANCE), (reads, "summary_off", reads.SUMMARY),
    (reads, "summary_counts_everyone", reads.SUMMARY), (reads, "history_omits", reads.HISTORY),
    (reads, "history_to_stranger", reads.HISTORY), (reads, "authorizations_omit", reads.AUTHORIZATIONS),
    (reads, "authorizations_wrong_amount", reads.AUTHORIZATIONS), (reads, "authorizations_to_stranger", reads.AUTHORIZATIONS),
    (reads, "contracts_omit", reads.CONTRACTS), (reads, "contracts_show_private", reads.CONTRACTS),
    (reads, "list_omits_conversation", reads.CONVERSATIONS), (reads, "list_foreign_conversation", reads.CONVERSATIONS),
    (reads, "list_shows_stranger", reads.CONVERSATIONS),
    # a refusal that only says so, and a refusal that acts all the same: each is told apart from the other
    (trade, "settle_released_says_done", trade.RELEASE_PAY), (trade, "settle_twice_answers_odd", trade.SETTLE),
    (trade, "cancel_by_bidder_says_done", trade.CANCEL), (trade, "cancel_twice_says_done", trade.CANCEL),
    (trade, "org_cancel_by_bidder_says_done", trade.ORG_CANCEL), (trade, "org_cancel_twice_says_done", trade.ORG_CANCEL),
    (trade, "org_cancel_stays_open", trade.ORG_CANCEL), (trade, "org_cancel_refused_but_moves", trade.ORG_CANCEL),
    (trade, "place_no_id", trade.PLACE), (trade, "unplace_by_stranger_says_done", trade.UNPLACE),
    (trade, "unplace_twice_says_done", trade.UNPLACE),
    (access, "change_wrong_current_says_done", access.PASSWORD), (access, "change_refused_ends_session", access.PASSWORD),
    (access, "respond_refused_but_accepts", access.RESPOND), (access, "respond_unlisted", access.RESPOND),
    (access, "revoke_refused_but_revokes", access.REVOKE_ATT), (access, "delete_refused_but_deletes", access.DELETE_POLICY),
    (reads, "balance_to_stranger", reads.MY_BALANCE), (reads, "summary_of_a_stranger_wrong", reads.SUMMARY),
    (reads, "list_no_list", reads.CONVERSATIONS),
]


@pytest.mark.parametrize("module, lie, tool", LIES, ids=[x[1] for x in LIES])
def test_each_way_of_being_wrong_turns_its_row_red(module, lie, tool, monkeypatch):
    outcomes = run(module, World(lie), monkeypatch)
    assert effect_name(tool) in red(outcomes), (lie, why(outcomes))


def test_a_refused_release_that_releases_all_the_same_is_read_right_after_the_refusal(monkeypatch):
    """90-MZ: a release holds no units, so only the payment read right after the payee's refusal can see it."""
    outcomes = run(trade, World("release_refused_but_released"), monkeypatch)
    assert effect_name(trade.RELEASE_PAY) in red(outcomes), why(outcomes)
    assert "refused release left the authorization 'released'" in outcomes[effect_name(trade.RELEASE_PAY)]["fail_reason"]


def test_a_release_refused_for_the_payments_state_says_nothing_about_who_asked(monkeypatch):
    """90-MZ: the payee refused with 400 for the payment's state, not for who it is: the row is red."""
    outcomes = run(trade, World("release_refused_for_state"), monkeypatch)
    assert red(outcomes) == {effect_name(trade.RELEASE_PAY)}, why(outcomes)
    assert "refused, but not for who asked (HTTP 400: " in outcomes[effect_name(trade.RELEASE_PAY)]["fail_reason"]


@pytest.mark.parametrize("how", ["server_error", "timeout"])
@pytest.mark.parametrize("module, call, tool", [
    (trade, "releasePayment", trade.RELEASE_PAY), (trade, "settlePayment", trade.SETTLE),
    (trade, "guildCancelOrder", trade.CANCEL), (trade, "guildOrgCancel", trade.ORG_CANCEL),
    (trade, "placeAgoraOrder", trade.PLACE), (trade, "cancelAgoraOrder", trade.UNPLACE), (trade, "buyAgoraLaunch", trade.LAUNCH),
    (access, "getAuthProfile", access.LOGOUT), (access, "sendChatMessage", access.BLOCK),
    (access, "respondChatRequest", access.RESPOND), (access, "agentRevokeAttestation", access.REVOKE_ATT),
    (access, "deleteTegPolicy", access.DELETE_POLICY), (reads, "getUnitTransactions", reads.HISTORY),
])
def test_a_crash_where_a_refusal_is_claimed_leaves_the_row_not_measured(module, call, tool, how, monkeypatch):
    outcomes = run(module, World(crash=(call, how)), monkeypatch)
    row = outcomes[effect_name(tool)]
    assert effect_name(tool) not in red(outcomes), (how, row.get("fail_reason"))
    assert row.get("skip_reason"), (how, row)


@pytest.mark.parametrize("how", ["unread", "raises"])
def test_a_reading_that_fails_between_the_bids_and_the_cancel_leaves_no_order_open(how, monkeypatch):
    async def resting(*args):
        if how == "raises":
            raise RuntimeError("the books cannot be read")
        return None

    monkeypatch.setattr(trade, "resting", resting)
    world = World()
    outcomes = run(trade, world, monkeypatch)
    assert len(world.orders) == 2, why(outcomes)
    assert [o["status"] for o in world.orders.values()] == ["cancelled", "cancelled"]
    assert not red(outcomes)


def test_no_password_or_token_stands_in_any_row(monkeypatch):
    for lie in ("", "change_without_current", "change_keeps_session", "new_password_fails"):
        world = World(lie)
        text = json.dumps(run(access, world, monkeypatch), default=str)
        secrets = [d["password"] for d in world.devs.values()] + list(world.agent_of)
        assert not [s for s in secrets if s in text], lie
