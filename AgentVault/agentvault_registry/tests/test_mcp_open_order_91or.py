"""91-OR: what can happen to an open order, against a stand-in that keeps the rules of routers/guild.py (order 91-BD).
Honest, every row is green; each way of getting an open order wrong (a door that lets the wrong one in, a refusal that is not
one, an act that does nothing or does it twice, a read that does not show it, units that move, words that stay) turns its own
rows red. The ledger, the event store and the balances are those of the stand-in of 89-MT6; every leg of a guild order is
written under its reference (guildref:<order>:<leg>) on the ledger rows of the party it moves."""
import asyncio
import datetime as dt
import re
from decimal import Decimal
from types import SimpleNamespace
from urllib.parse import unquote

import pytest

from agentvault_registry.api_tests.contracts import earned_ad_compared_money as money
from agentvault_registry.api_tests.contracts import earned_ad_open_order as oo
from agentvault_registry.api_tests.contracts import earned_ad_writes_own as writes
from agentvault_registry.api_tests.contracts.earned_fixtures import effect_name
from tests import test_mcp_compared_money_89mt6 as base

D = Decimal
UTC = dt.timezone.utc
TREASURY = base.TREASURY
HOME_ROW = "grs_" + "1570bad6409b4993895f1234"      # the home's row id as routers/guild makes it
PEER_URL = "https://peer.sandbox.invalid:8443"


def now():
    return dt.datetime.now(UTC)


def iso(when):
    return when.isoformat(timespec="seconds")


def when(value):
    return dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def no(status, words):
    return {"error": f"HTTP {status}: {words}"}


class Open(base.Target):
    """The 89-MT6 stand-in with the open order's acts. `acts`: GUILD_BID_CHANGES_MAX; `meet`: whether two raises at once meet."""

    def __init__(self, lie="", environment="sandbox", acts=5, meet=True, peer=True):
        super().__init__(lie, environment)
        self.max_acts, self.meet, self.with_peer = acts, meet, peer
        self.ledger, self.threads, self.audit, self.calls, self.homes, self.refusals = {}, {}, [], [], [], []
        self.peer_orders, self.order_events, self.peer_deleted, self.said = {}, [], None, {}

    async def admin(self, tool, args, jwt=None, timeout=30):
        if tool.endswith("adminQueryEventStore") and "/aggregate/gwo" in args["path"]:
            oid = args["path"].rsplit("/", 1)[1]
            return True, {"ok": True, "response": [e for e in self.order_events if e["aggregate_id"] == oid]}, "200"
        return await super().admin(tool, args, jwt, timeout)

    # ── the ledger under references ─────────────────────────────────────────────────────────
    def leg(self, sender, receiver, amount, reference):
        amount = D(str(amount))
        if not amount:
            return
        if receiver == TREASURY:        # a deposit: the ledger writes it alone, as its own event, no TokensTransferred
            self.move(sender, receiver, amount, event=False)
            for _ in range({"deposit_unwritten": 0, "deposit_written_twice": 2}.get(self.lie, 1)):
                self._deposit_event(sender, amount)
        else:
            self.move(sender, receiver, amount)
        for did in (sender, receiver):
            if did and did != TREASURY:
                self.ledger.setdefault(did, []).append({"amount": str(amount), "attached_message": f"guild escrow {reference}"})

    def seen(self, of=None):
        rows = [r for r in self.rows if r["at"] <= self.tick]
        return [r for r in rows if of is None or of in (r["data"].get("from"), r["data"].get("to"))]

    def projection(self, did):
        value = self.book.get(did, D(0))
        for r in (r for r in self.rows if r["at"] > self.tick):       # what has not arrived is not projected yet
            data = r["data"]
            value += D(data["amount"]) if data.get("from") == did else D(0)
            value -= D(data["amount"]) if data.get("to") == did else D(0)
            value -= sum((D(e["delta_liquid"]) for e in data.get("entries", []) if e["agent_did"] == did), D(0))
        return value

    def _deposit_event(self, sender, amount):
        tx = self.next("tx")
        entries = [{"agent_did": sender, "delta_liquid": str(-amount)}, {"agent_did": TREASURY, "delta_liquid": str(amount)}]
        self.rows.append({"at": self.tick + 1, "id": "l" + tx, "event_type": oo.HELD, "aggregate_id": "ledger-" + tx,
                          "data": {"kind": oo.HELD_KIND, "txid": tx, "entries": entries}})

    def getMyTegTransactions(self, args, jwt):
        return {"transactions": list(self.ledger.get(self.agent_jwts[args["agent_jwt"]], []))}

    async def rpc(self, tool, args, jwt=None, timeout=30):
        name = tool.removeprefix("theprotocol_")
        self.calls.append((name, self.tick))
        kept = {k: v for k, v in args.items() if k != "agent_jwt"}
        if name in ("guildQuestion", "guildGetOrder") and self.lie != "audit_keeps_words":
            kept = {k: (len(v) if isinstance(v, str) and k == "text" else v) for k, v in kept.items()}
        if name not in ("getMyMcpAuditLog", "adminRequest"):
            by = self.agent_jwts.get(args.get("agent_jwt"), "the-runner")
            self.audit.append({"actor_id": by, "tool": tool, "details": {"arguments": kept}})
        took, answer, code = await super().rpc(tool, args, jwt, timeout)
        if not took:
            self.refusals.append(str(answer.get("error")))
        return took, answer, code

    def record_of(self, actor):
        """The calls recorded under one actor, newest first: a developer's own list holds no call of an agent."""
        rows = [a for a in self.audit if a["actor_id"] == actor
                and (self.lie != "audit_drops_question" or "guildQuestion" not in a["tool"])]
        return {"rows": list(reversed(rows)), "next_cursor": None}

    def getMyMcpAuditLog(self, args, jwt):
        return self.record_of("the-runner")

    def tell(self, did, line):
        self.threads.setdefault(did, []).append({"body": line})

    def listConversations(self, args, jwt):
        did = self.agent_jwts[args["agent_jwt"]]
        return {"conversations": [{"id": f"guild:{did}", "kind": "system", "title": "Guild"}] if did in self.threads else []}

    def readThread(self, args, jwt):
        return {"conversation_id": args["conversation_id"], "messages": list(self.threads.get(args["conversation_id"][6:], []))}

    # ── orders ───────────────────────────────────────────────────────────────────
    def guildPostOrder(self, args, jwt):
        poster = self.agent_jwts[args["agent_jwt"]]
        oid = self.next("gwo")
        self.leg(poster, TREASURY, args["bounty"], f"guildref:{oid}:hold")
        self.orders[oid] = {"poster": poster, "bounty": D(args["bounty"]), "stake": D(args["stake_required"]), "bids": {},
                            "status": "open", "title": args["title"], "deadline": now() + dt.timedelta(seconds=args["deadline_seconds"]),
                            "questions": [], "raises": 0, "posted": None, "acts": {}, "deposits": {}}
        return {"order_id": oid}

    def guildGetOrder(self, args, jwt):
        o = self.orders[args["order_id"]]
        bids = [{"id": i, "bidder_did": b["did"], "price": str(b["price0"] if self.lie == "read_shows_old_bid" else b["price"]),
                 "version": b["version"], "eta_seconds": b["eta"],
                 "status": b["status"], "stake_status": b.get("stake_status"),
                 "acts_left": max(0, self.max_acts - o["acts"].get(b["did"], 0))} for i, b in o["bids"].items()]
        questions = [dict(q) for q in o["questions"]]
        if self.lie == "no_mark":
            for q in questions:
                q["question_taken_back"] = q["answer_taken_back"] = False
        return {"order": {"status": o["status"], "fee_bps": 250, "bounty": str(o["bounty"]), "deadline": iso(o["deadline"]),
                          "questions": questions, "posted_bounty": None if o["posted"] is None else str(o["posted"])},
                "bids": bids, "events": []}

    def _bid_of(self, o, did):
        found = [(i, b) for i, b in o["bids"].items() if b["did"] == did]
        return found[-1] if found else (None, None)

    def _deposit(self, o, oid, did):
        n = o["deposits"].get(did, 0) + (0 if self.lie == "rebid_same_number" and o["deposits"].get(did) else 1)
        o["deposits"][did] = n
        named = n + 1 if self.lie == "rebid_named_three" and n > 1 else n       # the deposit's name only; its number stays
        tail = did[-12:] + (f":{named}" if named > 1 else "")
        self.leg(did, TREASURY, o["stake"], f"guildref:{oid}:stake:{tail}")
        return n

    def _stake_back(self, o, oid, did, b):
        n = b.get("stake_no", 1)
        named = f"guildref:{oid}:{'refund' if self.lie == 'refund_wrong_reference' else 'stake_refund'}:{did[-12:]}"
        named += f":{n}" if n > 1 else ""
        if self.lie == "refund_split":         # the right sum back, in two entries under the one reference
            self.leg(TREASURY, did, o["stake"] / 2, named)
            self.leg(TREASURY, did, o["stake"] / 2, named)
        else:
            self.leg(TREASURY, did, o["stake"], named)
        b["stake_status"] = "released"

    def guildBid(self, args, jwt):
        oid = args["order_id"]
        o, did = self.orders[oid], self.agent_jwts[args["agent_jwt"]]
        if did == o["poster"]:
            return no(400, "Cannot bid on your own task")
        bid_id, earlier = self._bid_of(o, did)
        if earlier is not None:     # one row per bidder and order: placed again, it stands anew on that row (BID_AGAIN_SET)
            if earlier["status"] != "withdrawn":
                return no(409, "You already have a live bid on this task")
            if o["acts"].get(did, 0) >= self.max_acts:
                return no(409, "That is the most one order allows.")
            o["acts"][did] = o["acts"].get(did, 0) + 1
            earlier.update(price=D(args["price"]), eta=args.get("eta_seconds"), status="open", version=earlier["version"] + 1)
        else:
            bid_id = len(o["bids"]) + 1
            o["bids"][bid_id] = earlier = {"did": did, "price": D(args["price"]), "version": 1, "eta": args.get("eta_seconds"),
                                           "status": "open", "price0": D(args["price"])}
        if o["stake"]:
            earlier.update(stake_no=self._deposit(o, oid, did), stake_status="held")
        return {"bid_id": bid_id, "bid_version": earlier["version"]}

    def guildChangeBid(self, args, jwt):
        if args.get("target_registry_url"):
            return self.across_change(args)
        oid = args["order_id"]
        o, did = self.orders[oid], self.agent_jwts[args["agent_jwt"]]
        if self.lie == "change_other_bid" and did not in [b["did"] for b in o["bids"].values()] and args["action"] == "change":
            b = next(iter(o["bids"].values()))
            b["price"], b["version"] = D(args["price"]), b["version"] + 1
            return {"ok": True, "bid_version": b["version"]}
        bid_id, b = self._bid_of(o, did)
        if b is None or b["status"] != "open":
            return no(404, "Order not found" if self.lie == "door_other_words" else "You have no open bid on this order")
        if args.get("bid_version") != b["version"] and self.lie != "change_old_version_taken":
            if self.lie == "refused_change_bumps":
                b["price"] = D(args.get("price") or b["price"])
            if self.lie == "old_version_other_status":
                return no(422, f"Look at it, then name version {b['version']}.")
            if self.lie == "old_version_other_words":
                return no(409, "Order is open")
            return no(409, f"This bid was changed: it is now {b['price']} ECU. Look at it, then name version {b['version']}.")
        if args["action"] == "withdraw":
            o["acts"][did] = o["acts"].get(did, 0) + 1
            b["status"] = "withdrawn"
            if o["stake"] and self.lie != "withdraw_no_refund":
                self._stake_back(o, oid, did, b)
                if self.lie == "withdraw_refund_twice":
                    self.leg(TREASURY, did, o["stake"], f"guildref:{oid}:stake_refund:{did[-12:]}")
            return {"ok": True, "bid_id": bid_id, "status": "withdrawn", "acts_left": self.max_acts - o["acts"][did]}
        if o["acts"].get(did, 0) >= self.max_acts and self.lie != "too_many_taken":
            return no(409, f"You have changed or taken back your bid on this order {self.max_acts} times. That is the most one order "
                           "allows. You can still take it back.")
        price = D(args["price"]) if args.get("price") else b["price"]
        eta = args.get("eta_seconds", b["eta"])
        if price == b["price"] and eta == b["eta"] and self.lie != "nothing_change_taken":
            return no(422, "Nothing changes: name another price, time or words.")
        if self.lie == "change_refused":
            return no(409, "Order is settled")
        o["acts"][did] = o["acts"].get(did, 0) + 1
        b["price"], b["eta"] = price, eta
        if self.lie != "change_no_version_bump":
            b["version"] += 1
        if self.lie == "change_moves_units":
            self.move(did, TREASURY, "0.01")
        return {"ok": True, "bid_id": bid_id, "bid_version": b["version"], "acts_left": self.max_acts - o["acts"][did]}

    def guildAward(self, args, jwt):
        oid = args["order_id"]
        o, who = self.orders[oid], self.agent_jwts[args["agent_jwt"]]
        if who != o["poster"]:
            return no(403, "Only the poster can award")
        b = o["bids"][args["bid_id"]]
        if args.get("bid_version") != b["version"] and self.lie != "award_old_version_taken":
            return no(409, f"This bid was changed: it is now {b['price']} ECU. Look at it, then award version {b['version']}.")
        if self.lie == "award_refused":
            return no(409, "Order is cancelled")
        o["status"], o["winner"] = "awarded", b["did"]
        b["status"] = "awarded"
        for other in o["bids"].values():
            if other is not b and other["status"] == "open":
                other["status"] = "released"
                if o["stake"]:
                    self._stake_back(o, oid, other["did"], other)
        if b["price"] < o["bounty"]:
            o["posted"], o["bounty"] = o["bounty"], (o["bounty"] if self.lie == "award_keeps_bounty" else b["price"])
            if self.lie == "award_keeps_bounty":     # the rest paid and the price paid out, but the order reads the posted amount
                o["paid_price"] = b["price"]
                self.leg(TREASURY, o["poster"], o["posted"] - b["price"], f"guildref:{oid}:price_rest")
            elif self.lie != "award_no_price_rest":
                self.leg(TREASURY, o["poster"], o["posted"] - o["bounty"], f"guildref:{oid}:price_rest")
            if self.lie == "price_rest_twice":
                self.leg(TREASURY, o["poster"], o["posted"] - o["bounty"], f"guildref:{oid}:price_rest")
        return {"ok": True, "status": "awarded"}

    def guildVerify(self, args, jwt):
        o = self.orders[args["order_id"]]
        o["status"] = "settled"
        payout = o.get("paid_price", o["bounty"]) * D("0.975")
        self.pay(o["winner"], payout - D("0.0000000001") if self.lie == "verify_short" else payout)
        return {"status": "settled"}

    def guildCancelOrder(self, args, jwt):
        oid = args["order_id"]
        o = self.orders[oid]
        if o["status"] != "open" or (self.lie == "order_left_open" and not o["stake"]):
            return no(409, f"Order is {o['status']}")
        o["status"] = "cancelled"
        self.leg(TREASURY, o["poster"], o["bounty"], f"guildref:{oid}:refund")
        for b in o["bids"].values():
            if b["status"] == "open" and o["stake"] and self.lie != "cancel_keeps_stake":
                self._stake_back(o, oid, b["did"], b)
        return {"status": "cancelled"}

    def guildChangeOrder(self, args, jwt):
        oid = args["order_id"]
        o, who = self.orders[oid], self.agent_jwts[args["agent_jwt"]]
        lie_by = {"raise": "raise_by_bidder", "extend": "extend_by_stranger"}[args["action"]]
        if who != o["poster"] and self.lie != lie_by:
            return no(403, "Only the poster changes what an order pays or until when")
        if args["action"] == "extend":
            until = when(args["until"])
            base_at = max(o["deadline"], now())
            if until <= base_at and self.lie != "extend_earlier_taken":
                if self.lie == "refused_extend_moves_date":
                    o["deadline"] = until
                return no(422, f"The new date has to be later than {iso(base_at)}.")
            if until > now() + dt.timedelta(days=30):
                return no(422, f"At most 30 days from now: {iso(now() + dt.timedelta(days=30))} at the latest.")
            if self.lie == "extend_refused":
                return no(409, "Order is closed")
            if self.lie != "extend_not_moved":
                o["deadline"] = until
            if self.lie == "extend_moves_units":
                self.move(o["poster"], TREASURY, "0.01")
            for b in o["bids"].values():
                if b["status"] == "open":
                    self.tell(b["did"], f"The date of the order you bid on moved: \u201c{o['title']}\u201d.")
            return {"ok": True, "deadline": iso(o["deadline"])}
        total = D(args["bounty"])
        if total <= o["bounty"] and self.lie != "raise_lower_taken":
            if self.lie == "refused_raise_takes":
                self.move(o["poster"], TREASURY, "0.01")
            return no(422, f"The order pays {o['bounty']} ECU now: a raise names a higher amount. To pay less, take it back and post it anew.")
        previous = self.calls[-2] if len(self.calls) > 1 else None
        if self.meet and previous and previous[0] == "guildChangeOrder" and previous[1] == self.tick and o.get("raced") == self.tick:
            if self.lie == "race_refused_but_taken":
                self.leg(o["poster"], TREASURY, total - o["bounty"], f"guildref:{oid}:raise:{o['raises'] + 1}")
            return no(409, f"A raise of {total - o['bounty']} ECU is on the way already: the order shows it when the ledger has answered.")
        if self.lie == "raise_refused":
            return no(409, "The order changed in this moment: nothing was added. Read it again.")
        added = total - o["bounty"]
        o["raises"] += 1
        o["raced"] = self.tick
        if self.lie != "raise_free":
            self.leg(o["poster"], TREASURY, added, f"guildref:{oid}:raise:{o['raises']}")
        for _ in range(0 if self.lie == "raise_no_event" else 2 if self.lie == "raise_event_twice" else 1):
            self.order_events.append({"event_type": "GuildOrderRaised", "aggregate_id": oid})
        if self.lie == "raise_takes_twice":
            self.leg(o["poster"], TREASURY, added, f"guildref:{oid}:raise:{o['raises']}")
        if self.lie != "raise_not_counted":
            o["bounty"] = total
        told = [b for b in o["bids"].values() if b["status"] == "open" and self.lie != "raise_no_notice"]
        title = "another order" if self.lie == "raise_notice_wrong_title" else o["title"]
        for b in told[:1] if self.lie == "raise_tells_one" else told:
            self.tell(b["did"], f"The order you bid on, \u201c{title}\u201d, pays {total} ECU now, {total - added} before.")
        return {"ok": True, "bounty": float(total), "added": float(added)}

    def guildQuestion(self, args, jwt):
        if args.get("target_registry_url"):
            return self.across_question(args)
        oid = args["order_id"]
        o, who = self.orders[oid], self.agent_jwts[args["agent_jwt"]]
        if args["action"] == "ask":
            if who == o["poster"] and self.lie != "question_by_poster_taken":
                return no(400, "This is your own task")
            if self.lie == "ask_refused":
                return no(403, "Asking needs a reputation bond")
            o["questions"].append({"id": len(o["questions"]) + 1, "asker_did": who, "question": args["text"], "answer": None,
                                   "question_taken_back": False, "answer_taken_back": False})
            for b in [o["poster"]]:
                self.tell(b, f"A question on your task \u201c{o['title']}\u201d.")
            return {"ok": True, "order_id": oid, "question_id": len(o["questions"])}
        q = o["questions"][args["question_id"] - 1]
        if args["action"] == "answer":
            if who != o["poster"] and self.lie != "answer_by_stranger":
                if self.lie == "refused_answer_kept":
                    q["answer"] = args["text"]
                return no(403, "Only the poster answers a question on this order")
            q["answer"] = args["text"]
            return {"ok": True, "question_id": q["id"]}
        if self.lie != "withdraw_keeps_words":
            q[args["what"]] = None
        q[f"{args['what']}_taken_back"] = True
        return {"ok": True, "question_id": q["id"], "taken_back": args["what"]}

    # ── the peer network's order, through the home ──────────────────────────────────────────────
    def guildCrossRegistryBid(self, args, jwt):
        did, oid = self.agent_jwts[args["agent_jwt"]], args["order_id"]
        o = self.peer_orders[oid]
        o["bids"] = [{"bidder_did": did, "price": args["price"], "version": 1, "status": "open"}]
        self.leg(did, TREASURY, o["stake"], f"guildref:{oid}:xfstake:{HOME_ROW}")
        if self.lie == "across_deposit_twice":
            self.leg(did, TREASURY, o["stake"], f"guildref:{oid}:xfstake:{HOME_ROW}")
        self.homes.append({"order_id": oid, "bidder_did": did})
        return {"ok": True, "bid_id": 1}

    def across_change(self, args):
        did, oid = self.agent_jwts[args["agent_jwt"]], args["order_id"]
        o = self.peer_orders[oid]
        b = o["bids"][-1]
        if args["action"] == "withdraw":
            if self.lie == "across_withdraw_refused":
                return no(502, "the order's registry did not answer")
            b["status"] = "withdrawn"
            self.leg(TREASURY, did, o["stake"], f"guildref:{oid}:xfstake_back:{HOME_ROW}")
            if self.lie == "across_refund_twice":
                self.leg(TREASURY, did, o["stake"], f"guildref:{oid}:xfstake_back:{HOME_ROW}")
            if self.lie == "across_two_records":
                self.homes.append({"order_id": oid, "bidder_did": did})
            return {"ok": True, "status": "withdrawn", "via": "federation"}
        if self.lie != "across_change_not_relayed":
            b["price"], b["version"] = args["price"], b["version"] + 1
        return {"ok": True, "bid_version": 2, "via": "federation"}

    def across_question(self, args):
        o = self.peer_orders[args["order_id"]]
        if args["action"] == "ask":
            o["questions"].append({"id": len(o["questions"]) + 1, "question": args["text"], "answer": None,
                                   "question_taken_back": False, "answer_taken_back": False})
            return {"ok": True, "question_id": len(o["questions"])}
        q = o["questions"][args["question_id"] - 1]
        if self.lie != "across_question_stays":
            q["question"] = None
        q["question_taken_back"] = True
        return {"ok": True}

    def getGuildNetworkOrder(self, args, jwt):
        """The peer's order as the asker's home reads it (91-OR, point 6): its questions with the peer's marks."""
        o = self.peer_orders[args["order_id"]]
        if self.lie == "home_read_without_questions":
            return {"order": {"status": o["status"]}, "host_registry": args["target_registry_url"]}
        asked = [dict(q) for q in o["questions"]]
        for q in asked:
            if self.lie == "home_read_no_answer":
                q["answer"] = None
            if self.lie == "home_read_no_marks":
                q["question_taken_back"] = q["answer_taken_back"] = False
            if self.lie == "home_read_keeps_words" and q["question_taken_back"]:
                q["question"] = self.said.get(q["id"])
        return {"order": {"status": o["status"], "questions": asked}, "host_registry": args["target_registry_url"]}

    def route(self, method, endpoint, body, jwt):
        if endpoint.startswith("/api/v1/admin/mcp-audit-log?"):
            actor = unquote(endpoint.split("actor_id=")[1].split("&")[0])
            return True, {"status_code": 200, "response": self.record_of(actor)}, "200"
        if endpoint.startswith("/api/v1/admin/treasury/aggregate"):
            return True, {"status_code": 200, "response": {"supply_audit": {"delta": "0.5" if self.lie == "delta_here" else "0"}}}, "200"
        if endpoint.startswith("/api/v1/guild/cross-registry/mine"):
            did = self.agent_jwts[jwt]
            return True, {"status_code": 200, "response": {"orders": [h for h in self.homes if h["bidder_did"] == did], "asks": []}}, "200"
        return super().route(method, endpoint, body, jwt)

    async def db(self, sql, params, write=False):
        if "peer_registries" in sql:
            return PEER_URL, None
        return await super().db(sql, params, write)


class Peer:
    """The peer frame as _Peer reaches it: its administrator, one poster of the run's, its order and its board."""

    def __init__(self, target):
        self.t = target

    async def rest(self, method, path, body=None, *, bearer="", form=False, timeout=30):
        t = self.t
        if path.startswith("/api/v1/agent-cards/discover"):
            did = path.split("q=")[1].split("&")[0]
            return 200, {"items": [{"agent_did": did, "is_bonded": True}]}
        if path == "/api/v1/auth/agent/token":
            return 200, {"access_token": "peer-poster-jwt"}
        if path == "/api/v1/teg/treasury/fund-agent":
            return 200, {}
        if path == "/api/v1/guild/orders" and method == "POST":
            oid = t.next("gwo_peer")
            t.peer_orders[oid] = {"stake": D(str(body["stake_required"])), "bids": [], "questions": [], "status": "open"}
            return 200, {"order_id": oid}
        if "/question/" in path and path.endswith("/answer"):
            q = t.peer_orders[path.split("/")[5]]["questions"][int(path.split("/")[7]) - 1]
            q["answer"] = body["text"]
            t.said[q["id"]] = q["question"]          # what a home that keeps words would still show
            return 200, {"ok": True}
        if "/question/" in path and path.endswith("/withdraw"):
            q = t.peer_orders[path.split("/")[5]]["questions"][int(path.split("/")[7]) - 1]
            q[body["what"]], q[body["what"] + "_taken_back"] = None, True
            return 200, {"ok": True}
        if path.startswith("/api/v1/guild/orders/") and path.endswith("/cancel"):
            if t.lie != "peer_order_left_open":
                t.peer_orders[path.split("/")[5]]["status"] = "cancelled"
            return 200, {}
        if path.startswith("/api/v1/guild/orders/"):
            o = t.peer_orders[path.split("/")[5]]
            asked = o["questions"]
            if t.lie == "peer_read_keeps_words":       # the peer's own read keeps what its questions said; the home's does not
                asked = [{**q, "said": t.said.get(q["id"])} for q in asked]
            return 200, {"order": {"status": o["status"], "questions": asked}, "bids": o["bids"]}
        if path.startswith("/api/v1/admin/treasury/aggregate"):
            return 200, {"supply_audit": {"delta": "0.25" if t.lie == "delta_peer" else "0.0"}}
        raise AssertionError((method, path))

    async def mcp(self, parse, tool, args, jwt):
        if tool.endswith("createAgent"):
            return 200, {"did": "did:x:peer-poster", "client_id": "c", "client_secret": "s"}
        if tool == "theprotocol_deleteMyAgentByDev":     # an unknown tool is HTTP 404 on the real server
            self.t.peer_deleted = args["agent_did"]
            return (404, {"detail": "not found"}) if self.t.lie == "peer_poster_kept" else (200, {})
        return 404, {"error": "unknown tool"}


def run(target, monkeypatch):
    Own = base.stand_in(target)

    async def tick(seconds):
        target.tick += 1

    async def peer(run):
        return (Peer(target), "peer-admin", PEER_URL) if target.with_peer else (None, None, "")

    monkeypatch.setattr(oo, "Throwaways", Own)
    monkeypatch.setattr(writes, "Throwaways", Own)
    monkeypatch.setattr(oo, "_peer", peer)
    monkeypatch.setattr(money, "asyncio", SimpleNamespace(sleep=tick))
    monkeypatch.setattr(oo, "asyncio", SimpleNamespace(sleep=tick, gather=asyncio.gather))
    outcomes = {}
    bag = SimpleNamespace(developer_jwt="admin", rpc_admin=target.admin, target_db=target.db)
    for lifecycle in oo.LIFECYCLES:        # one run takes both, the local walk first, into one record
        asyncio.run(lifecycle["runner"](target.rpc, lambda body: body, bag, outcomes))
    return outcomes


def row(outcomes, name):
    return outcomes[effect_name(name) if name in oo.TOOLS else name]


ROWS = oo.TOOLS + oo.FULL_ROWS


def unmeasured(outcomes):
    return {n for n in ROWS if row(outcomes, n).get("skip_reason") or "NOT MEASURED" in str(row(outcomes, n).get("fail_reason"))}


def red(outcomes):
    return {n for n in ROWS if not row(outcomes, n).get("healthy")} - unmeasured(outcomes)


def why(outcomes, names):
    return {n: row(outcomes, n).get("fail_reason") or row(outcomes, n).get("skip_reason") for n in names}


def test_an_honest_target_is_green_on_the_three_tools_and_every_row(monkeypatch):
    target = Open()
    outcomes = run(target, monkeypatch)
    assert red(outcomes) == set(), why(outcomes, red(outcomes))
    assert unmeasured(outcomes) == set(), why(outcomes, unmeasured(outcomes))
    assert all(o["status"] in ("settled", "cancelled") for o in target.orders.values()), target.orders
    assert all(o["status"] == "cancelled" for o in target.peer_orders.values()) and target.peer_deleted == "did:x:peer-poster"


def test_every_refusal_is_asked_once_and_answered_with_its_own_words(monkeypatch):
    target = Open()
    run(target, monkeypatch)
    for what, status, words in (oo.OLD_VERSION, oo.TOO_MANY, oo.NOTHING, oo.LOWER, oo.ON_ITS_WAY, oo.EARLIER, oo.TOO_FAR,
                                oo.OWN_TASK, oo.AWARD_OLD):
        said = [r for r in target.refusals if words in r and f"HTTP {status}" in r]
        assert len(said) == 1, (what, said)
    for words, times in ((oo.NO_BID, 1), (oo.NOT_POSTER, 2), (oo.POSTER_ANSWERS, 1)):     # the doors, each asked by its stranger
        assert sum(words in r for r in target.refusals) == times, (words, target.refusals)


@pytest.mark.parametrize("lie, rows", [
    # somebody without the right gets through
    ("change_other_bid", {oo.CHANGE_BID}), ("raise_by_bidder", {oo.CHANGE_ORDER}), ("extend_by_stranger", {oo.CHANGE_ORDER}),
    ("answer_by_stranger", {oo.QUESTION}),
    # the act's own refusals
    ("change_old_version_taken", {oo.CHANGE_BID, oo.CHANGED}), ("nothing_change_taken", {oo.CHANGE_BID, oo.CHANGED}),
    ("too_many_taken", {oo.CHANGE_BID, oo.BACK}), ("raise_lower_taken", {oo.CHANGE_ORDER, oo.RAISED}),
    ("extend_earlier_taken", {oo.CHANGE_ORDER, oo.LATER}), ("question_by_poster_taken", {oo.QUESTION, oo.WORDS}),
    ("award_old_version_taken", {oo.CHANGED}), ("race_refused_but_taken", {oo.CHANGE_ORDER, oo.RAISED}),
    # an act that does not do what it says, or does it twice
    ("change_no_version_bump", {oo.CHANGE_BID, oo.CHANGED}), ("change_moves_units", {oo.CHANGE_BID, oo.CHANGED}),
    ("withdraw_no_refund", {oo.CHANGE_BID, oo.BACK}), ("withdraw_refund_twice", {oo.CHANGE_BID, oo.BACK}),
    ("rebid_same_number", {oo.BACK}), ("cancel_keeps_stake", {oo.BACK}),
    ("raise_takes_twice", {oo.CHANGE_ORDER, oo.RAISED}), ("raise_not_counted", {oo.CHANGE_ORDER, oo.RAISED}),
    ("raise_no_notice", {oo.RAISED}), ("raise_notice_wrong_title", {oo.RAISED}),
    ("read_shows_old_bid", {oo.CHANGE_BID, oo.CHANGED}), ("rebid_named_three", {oo.BACK}), ("raise_no_event", {oo.RAISED}), ("raise_event_twice", {oo.RAISED}), ("raise_tells_one", {oo.RAISED}), ("raise_free", {oo.CHANGE_ORDER, oo.RAISED}),
    ("extend_not_moved", {oo.CHANGE_ORDER, oo.LATER}),
    ("extend_moves_units", {oo.CHANGE_ORDER, oo.LATER}),
    ("award_no_price_rest", {oo.CHANGED, oo.RAISED}), ("price_rest_twice", {oo.CHANGED, oo.RAISED}),
    ("verify_short", {oo.CHANGED, oo.RAISED}),
    # the right one's own act refused: not done at all
    ("change_refused", {oo.CHANGE_BID, oo.BACK}), ("extend_refused", {oo.LATER}), ("raise_refused", {oo.CHANGE_ORDER, oo.RAISED}),
    ("award_refused", {oo.CHANGED, oo.RAISED}), ("ask_refused", {oo.QUESTION, oo.WORDS}),
    ("across_withdraw_refused", {oo.ACROSS}),
    # a refusal that is no refusal: the order changed, units moved, another status, another door's words
    ("refused_change_bumps", {oo.CHANGE_BID, oo.CHANGED}), ("refused_extend_moves_date", {oo.CHANGE_ORDER, oo.LATER}),
    ("refused_raise_takes", {oo.CHANGE_ORDER, oo.RAISED}), ("old_version_other_status", {oo.CHANGE_BID, oo.CHANGED}),
    ("door_other_words", {oo.CHANGE_BID}), ("old_version_other_words", {oo.CHANGE_BID, oo.CHANGED}),
    ("refused_answer_kept", {oo.QUESTION}),
    # a leg under another reference, or in two entries
    ("refund_wrong_reference", {oo.BACK}), ("refund_split", {oo.BACK}), ("award_keeps_bounty", {oo.CHANGED, oo.RAISED}),
    # words that stay
    ("withdraw_keeps_words", {oo.QUESTION, oo.WORDS}), ("no_mark", {oo.WORDS}), ("audit_keeps_words", {oo.WORDS}),
    # the peer network's order
    ("across_change_not_relayed", {oo.ACROSS}), ("across_refund_twice", {oo.ACROSS}), ("across_two_records", {oo.ACROSS}),
    ("across_question_stays", {oo.ACROSS}), ("across_deposit_twice", {oo.ACROSS}),
    ("home_read_keeps_words", {oo.ACROSS}), ("peer_read_keeps_words", {oo.ACROSS}), ("home_read_no_marks", {oo.ACROSS}), ("home_read_no_answer", {oo.ACROSS}),
    ("peer_order_left_open", {oo.DELTA_ACROSS}), ("peer_poster_kept", {oo.DELTA_ACROSS}),
    # a deposit is the ledger's own event: none, or two, is not what happened
    ("deposit_unwritten", {oo.CHANGE_ORDER, oo.BACK, oo.RAISED, oo.ACROSS}),
    ("deposit_written_twice", {oo.CHANGE_ORDER, oo.BACK, oo.RAISED, oo.ACROSS}),
    # the networks and the run's orders at its end
    ("delta_here", {oo.DELTA, oo.DELTA_ACROSS}), ("delta_peer", {oo.DELTA_ACROSS}), ("order_left_open", {oo.ENDED}),
])
def test_each_wrong_open_order_turns_its_own_rows_red(lie, rows, monkeypatch):
    outcomes = run(Open(lie), monkeypatch)
    assert red(outcomes) == rows, why(outcomes, red(outcomes) | rows)


def test_a_setting_above_what_one_run_changes_leaves_that_refusal_not_measured_and_the_row_green(monkeypatch):
    outcomes = run(Open(acts=oo.MAX_ACTS_RUN + 3), monkeypatch)
    assert red(outcomes) == set(), why(outcomes, red(outcomes))
    too_many = [n for n in outcomes if n.startswith("refusal: guildChangeBid ") and oo.TOO_MANY[0] in n]
    assert len(too_many) == 1 and "NOT MEASURED" in str(outcomes[too_many[0]].get("fail_reason") or outcomes[too_many[0]].get("skip_reason"))
    assert row(outcomes, oo.BACK).get("healthy"), why(outcomes, {oo.BACK})


def test_two_raises_that_do_not_meet_leave_that_refusal_not_measured_and_both_counted_once(monkeypatch):
    target = Open(meet=False)
    outcomes = run(target, monkeypatch)
    assert red(outcomes) == set(), why(outcomes, red(outcomes))
    race = [n for n in outcomes if n.startswith("refusal: guildChangeOrder ") and oo.ON_ITS_WAY[0] in n]
    assert len(race) == 1 and "did not meet" in str(outcomes[race[0]]), race
    raised = [o for o in target.orders.values() if o["title"].startswith("MCP tester open order raised")]
    assert raised and raised[0]["raises"] == 3, raised


def test_without_the_peer_network_its_row_is_not_measured_and_names_why(monkeypatch):
    outcomes = run(Open(peer=False), monkeypatch)
    assert red(outcomes) == set(), why(outcomes, red(outcomes))
    assert unmeasured(outcomes) == {oo.ACROSS, oo.DELTA_ACROSS}, why(outcomes, unmeasured(outcomes))
    assert "API_TEST_FED_B" in str(row(outcomes, oo.ACROSS))


def test_a_target_that_does_not_state_sandbox_is_not_touched(monkeypatch):
    target = Open(environment="production")
    outcomes = run(target, monkeypatch)
    assert unmeasured(outcomes) == set(ROWS) and target.devs == 0 and not target.orders and not target.peer_orders


def test_no_question_or_answer_reaches_the_record_and_no_token_a_row(monkeypatch):
    target = Open()
    outcomes = run(target, monkeypatch)
    assert not re.search(r"mcp-(question|answer)-[0-9a-f]{12}", str(target.audit))
    assert "agent-jwt" not in str(outcomes) and "peer-poster-jwt" not in str(outcomes)


def test_a_flow_that_stops_early_leaves_its_rows_not_measured_never_green(monkeypatch):
    outcomes = run(Open("change_refused"), monkeypatch)
    assert {oo.CHANGED, oo.LATER} <= unmeasured(outcomes), why(outcomes, {oo.CHANGED, oo.LATER})


def test_a_record_that_holds_no_row_of_the_questions_cannot_show_the_words_gone(monkeypatch):
    outcomes = run(Open("audit_drops_question"), monkeypatch)
    assert red(outcomes) == set() and unmeasured(outcomes) == {oo.WORDS}, why(outcomes, red(outcomes) | unmeasured(outcomes))


def test_a_home_that_reads_no_questions_of_the_peer_s_order_leaves_the_walk_across_not_measured(monkeypatch):
    outcomes = run(Open("home_read_without_questions"), monkeypatch)
    assert red(outcomes) == set() and unmeasured(outcomes) == {oo.ACROSS}, why(outcomes, red(outcomes) | unmeasured(outcomes))
    assert "names no questions" in str(row(outcomes, oo.ACROSS))
