"""89-MT9: the exchange's views and a distribution, held against the exchange's rows. Honest, every row is green; each way
of being wrong turns its row red. The stand-in of batch 7 gets a small exchange: one listing with somebody else's order on
it, matching at the resting price, positions, and a distribution paid to the holders."""
import asyncio
import copy
import json
from decimal import Decimal
from types import SimpleNamespace

import pytest

from agentvault_registry.api_tests.contracts import earned_ad_compared_held as held
from agentvault_registry.api_tests.contracts import earned_ad_compared_market as market
from agentvault_registry.api_tests.contracts import earned_ad_compared_money as money
from agentvault_registry.api_tests.contracts import earned_ad_compared_reads as reads
from agentvault_registry.api_tests.contracts import earned_ad_writes_own as writes
from agentvault_registry.api_tests.contracts.earned_fixtures import effect_name
from tests import test_mcp_compared_89mt8 as base

D = Decimal
PURSE = "did:x:purse-of-the-listing"
LAST = D("0.000000000000000001")


def full(value):
    return f"{D(value):.18f}"


class Exchange(base.World):
    def __init__(self, lie="", environment="sandbox", crash=None):
        super().__init__(lie="", environment=environment, crash=crash)
        self.wrong, self.held, self.trades, self.dividends = lie, {}, [], {}
        self.xo = {"ord-other": {"agent": "did:x:somebody", "side": "buy", "price": D(1), "remaining": 1,
                                 "status": "open"}}

    # ── trading ─────────────────────────────────────────────────
    def position(self, did):
        return self.held.setdefault(did, {"qty": 0, "locked_qty": 0, "avg_cost": D(0)})

    def buyAgoraLaunch(self, args, jwt):
        me, qty = self.who(args), args["qty"]
        self.move(me, base.ESCROW, D(qty), event=False)
        self.move(base.ESCROW, PURSE, D(qty), event=False)
        self.position(me).update(qty=qty, avg_cost=D(1))
        return {"status": "allocated"}

    def placeAgoraOrder(self, args, jwt):
        me, side, price = self.who(args), args["side"], D(args["price"])
        if side == "sell":
            pos = self.position(me)
            if pos["qty"] - pos["locked_qty"] < args["qty"]:
                return base.err("not enough shares", "409")
            pos["locked_qty"] += args["qty"]
        else:
            self.move(me, base.ESCROW, price * args["qty"], event=False)
        oid = self.next("ord")
        order = self.xo[oid] = {"agent": me, "side": side, "price": price, "remaining": args["qty"], "status": "open"}
        for other in self.xo.values():
            if other["status"] == "open" and other["side"] != side == "buy" and other["price"] <= price:
                self.trade(other, order)
                break
        return {"order_id": oid, "status": order["status"]}

    def trade(self, ask, bid):
        price, seller, buyer = ask["price"], ask["agent"], bid["agent"]
        for o in (ask, bid):
            o["remaining"], o["status"] = 0, "filled"
        sold, bought = self.position(seller), self.position(buyer)
        sold["qty"] -= 1
        sold["locked_qty"] -= 1
        bought["qty"] += 1
        bought["avg_cost"] = price
        self.move(base.ESCROW, seller, price, event=False)
        self.trades.append({"seq": len(self.trades) + 7, "price": price, "qty": 1, "notional": price,
                            "at": "2026-12-26T05:00:07.123456+00:00", "buyer_did": buyer, "seller_did": seller,
                            "settle_status": "pending_settlement" if self.wrong == "never_settles" else "settled"})

    def cancelAgoraOrder(self, args, jwt):
        o = self.xo[args["order_id"]]
        if o["status"] != "open":
            return base.err("order is not open", "409")
        o["status"] = "cancelled"
        if o["side"] == "sell":
            self.position(o["agent"])["locked_qty"] -= o["remaining"]
        else:
            self.move(base.ESCROW, o["agent"], o["price"] * o["remaining"], event=False)
        return {"status": "cancelled"}

    # ── the views ───────────────────────────────────────────────
    def levels(self):
        out = {}
        for o in self.xo.values():
            if o["status"] == "open":
                out[(o["side"], o["price"])] = out.get((o["side"], o["price"]), 0) + o["remaining"]
        return out

    def getAgoraOrderBook(self, args, jwt):
        if args["listing"] != "P3TEST" and self.wrong != "book_unknown_listing":
            return base.err("listing not found", "404")
        sides = {"buy": [], "sell": []}
        for (side, price), qty in sorted(self.levels().items(), key=lambda kv: kv[0][1], reverse=True):
            sides[side].append({"price": full(price), "qty": qty})
        sides["sell"].reverse()
        if self.wrong == "book_level_missing":
            sides["buy"].pop()
        if self.wrong == "book_qty":
            sides["sell"][0]["qty"] += 1
        if self.wrong == "book_last_digit":
            sides["sell"][0]["price"] = full(D(sides["sell"][0]["price"]) + LAST)
        if self.wrong == "book_names":
            sides["sell"][0]["agent_did"] = next(d for d, p in self.held.items() if p["locked_qty"])
        return {"bids": sides["buy"], "asks": sides["sell"]}

    def getAgoraTrades(self, args, jwt):
        if args["listing"] != "P3TEST" and self.wrong != "tape_unknown_listing":
            return base.err("listing not found", "404")
        rows = [{**{k: v for k, v in t.items() if k != "settle_status"}, "price": full(t["price"]),
                 "notional": full(t["notional"])} for t in reversed(self.trades)]
        if self.wrong == "tape_short":
            rows = rows[1:]
        if self.wrong == "tape_last_digit":
            rows[0]["price"] = full(D(rows[0]["price"]) + LAST)
        if self.wrong == "tape_sides_swapped":
            rows[0]["buyer_did"], rows[0]["seller_did"] = rows[0]["seller_did"], rows[0]["buyer_did"]
        if self.wrong == "tape_time":
            rows[0]["at"] = "2026-12-26T05:00:08+00:00"
        return {"trades": rows}

    def bar(self):
        prices = [t["price"] for t in self.trades]
        return {"t": "2026-12-26T00:00:00+00:00", "o": full(prices[0]), "h": full(max(prices)), "l": full(min(prices)),
                "c": full(prices[-1]), "v": sum(t["qty"] for t in self.trades)}

    def getAgoraCandles(self, args, jwt):
        if args["listing"] != "P3TEST" and self.wrong != "candle_unknown_listing":
            return base.err("listing not found", "404")
        bar = self.bar()
        if self.wrong == "candle_high":
            bar["h"] = full(D(bar["h"]) + LAST)
        if self.wrong == "candle_volume":
            bar["v"] += 1
        if self.wrong == "candle_day":
            bar["t"] = "2026-12-25T00:00:00+00:00"
        return {"tf": args["tf"], "candles": [] if self.wrong == "candle_none" else [bar]}

    def getMyAgoraHoldings(self, args, jwt):
        if "agent_jwt" not in args:
            if self.wrong != "holdings_dev_answered":
                return base.err("agent token required", "401")
            return {"agent_did": None, "positions": []}
        me = self.who(args)
        if self.wrong == "holdings_of_the_first":
            me = next(iter(self.held))
        pos = self.position(me)
        row = {"symbol": "P3TEST", "qty": pos["qty"], "locked_qty": pos["locked_qty"], "avg_cost": full(pos["avg_cost"])}
        if self.wrong == "holdings_qty":
            row["qty"] += 1
        if self.wrong == "holdings_cost":
            row["avg_cost"] = full(pos["avg_cost"] + LAST)
        return {"agent_did": me, "positions": [] if self.wrong == "holdings_missing" else [row]}

    def declareAgoraDistribution(self, args, jwt):
        if jwt != "admin":
            if self.wrong == "declare_refused_but_kept":
                self.dividends["kept"] = {"status": "paid", "per": D(0), "total": D(0), "legs": {}}
            if self.wrong == "declare_refused_by_the_switch":   # 90-MZ: the same status from a gate ahead, other words
                return base.err("HTTP 403: agora_distributions_disabled: distributions are switched off")
            if self.wrong != "declare_by_anybody":
                return base.err("org admin role required to declare distributions")
        per, ref = D(args["per_share"]), self.next("div")
        legs = {d: per * p["qty"] for d, p in self.held.items() if p["qty"] > 0 and d != PURSE}
        total = sum(legs.values(), D(0))
        if self.wrong == "declare_no_row":
            return {"dividend_id": "nowhere"}
        if self.wrong != "never_pays":
            self.move(PURSE, base.ESCROW, total, event=False)
            for did, amount in legs.items():
                short = LAST * 0 if self.wrong != "declare_pays_short" else D("0.001")
                self.move(base.ESCROW, did, amount - short, event=False)
        if self.wrong == "declare_total":
            total += LAST
        if self.wrong == "declare_leg":
            legs[next(iter(legs))] += LAST
        self.dividends[ref] = {"status": "paying" if self.wrong == "never_pays" else "paid", "per": per, "total": total,
                               "legs": legs}
        return {"dividend_id": ref}

    # ── the rows ────────────────────────────────────────────────
    async def db(self, sql, params, write=False):
        if "FROM exchange_listings" in sql:
            return json.dumps({"id": "L1", "treasury": PURSE}), None
        if "FROM exchange_orders" in sql:
            return json.dumps([{"side": s, "price": full(p), "qty": q} for (s, p), q in self.levels().items()]), None
        if "to_timestamp(d.k" in sql:
            return (json.dumps(self.bar()) if self.trades else None), None
        if "settle_status <> 'settled'" in sql:
            return sum(1 for t in self.trades if t["settle_status"] != "settled" and t["buyer_did"] == params["did"]), None
        if "FROM exchange_trades" in sql:
            return json.dumps([{**t, "price": full(t["price"]), "notional": full(t["notional"])}
                               for t in reversed(self.trades)]), None
        if "qty > 0 AND agent_did <> :treasury" in sql:
            return json.dumps([{"did": d, "qty": p["qty"]} for d, p in self.held.items()
                               if p["qty"] > 0 and d != params["treasury"]]), None
        if "FROM org_share_positions" in sql:
            pos = self.held.get(params["did"])
            return (pos and json.dumps({**pos, "avg_cost": full(pos["avg_cost"])})), None
        if "count(*) FROM exchange_dividends" in sql:
            return len(self.dividends), None
        if "FROM exchange_dividend_legs" in sql:
            legs = self.dividends[params["id"]]["legs"]
            return json.dumps([{"did": d, "amount": full(a)} for d, a in legs.items()]), None
        if "FROM exchange_dividends" in sql:
            d = self.dividends.get(params["id"])
            return (d and json.dumps({"status": d["status"], "per": full(d["per"]), "total": full(d["total"])})), None
        return await super().db(sql, params, write)

    def refusing(self, name, args, jwt):
        other = type(self).__new__(type(self))
        other.__dict__ = copy.deepcopy({k: v for k, v in self.__dict__.items() if k != "crash"})
        other.crash = None
        return "error" in getattr(other, name)(args, jwt)


def run(world, monkeypatch, listing=True):
    async def tick(seconds):
        world.tick += 1

    monkeypatch.setattr(reads, "asyncio", SimpleNamespace(sleep=tick))
    return base.run(market, world, monkeypatch, listing=listing)


def red(outcomes):
    return base.red(outcomes)


def unmeasured(outcomes, tool):
    return (outcomes.get(effect_name(tool)) or {}).get("skip_reason")


def left_open(world):
    return [k for k, o in world.xo.items() if o["status"] == "open" and k != "ord-other"]


def test_an_honest_exchange_leaves_every_row_green_and_measured(monkeypatch):
    world = Exchange()
    outcomes = run(world, monkeypatch)
    assert {t: unmeasured(outcomes, t) for t in market.MARKET_TOOLS} == dict.fromkeys(market.MARKET_TOOLS)
    assert not red(outcomes), base.why(outcomes)
    assert all(outcomes[effect_name(t)]["healthy"] for t in market.MARKET_TOOLS), base.why(outcomes)
    assert [t["price"] for t in world.trades] == [market.PRICE]
    assert [d["status"] for d in world.dividends.values()] == ["paid"]
    assert left_open(world) == []                     # the two resting orders are taken back


LIES = [
    ("book_level_missing", market.BOOK), ("book_qty", market.BOOK), ("book_last_digit", market.BOOK),
    ("book_names", market.BOOK), ("book_unknown_listing", market.BOOK),
    ("tape_short", market.TAPE), ("tape_last_digit", market.TAPE), ("tape_sides_swapped", market.TAPE),
    ("tape_time", market.TAPE), ("tape_unknown_listing", market.TAPE),
    ("candle_none", market.CANDLE), ("candle_high", market.CANDLE), ("candle_volume", market.CANDLE),
    ("candle_day", market.CANDLE), ("candle_unknown_listing", market.CANDLE),
    ("holdings_qty", market.HOLDINGS), ("holdings_cost", market.HOLDINGS), ("holdings_missing", market.HOLDINGS),
    ("holdings_of_the_first", market.HOLDINGS), ("holdings_dev_answered", market.HOLDINGS),
    ("declare_by_anybody", market.DECLARE), ("declare_refused_but_kept", market.DECLARE),
    ("declare_no_row", market.DECLARE), ("declare_total", market.DECLARE), ("declare_leg", market.DECLARE),
    ("declare_pays_short", market.DECLARE), ("declare_refused_by_the_switch", market.DECLARE),
]


@pytest.mark.parametrize("lie, tool", LIES, ids=[x[0] for x in LIES])
def test_each_way_of_being_wrong_turns_its_row_red(lie, tool, monkeypatch):
    world = Exchange(lie=lie)
    outcomes = run(world, monkeypatch)
    assert effect_name(tool) in red(outcomes), base.why(outcomes)
    assert left_open(world) == []


@pytest.mark.parametrize("lie, tools", [("never_pays", (market.DECLARE,)), ("never_settles", market.MARKET_TOOLS)])
def test_a_payment_that_did_not_come_leaves_the_row_not_measured(lie, tools, monkeypatch):
    world = Exchange(lie=lie)
    outcomes = run(world, monkeypatch)
    assert all(unmeasured(outcomes, t) for t in tools), base.why(outcomes)
    assert not red(outcomes)
    assert left_open(world) == []


@pytest.mark.parametrize("how", ["server_error", "timeout"])
@pytest.mark.parametrize("call, tool", [
    ("getAgoraOrderBook", market.BOOK), ("getAgoraTrades", market.TAPE), ("getAgoraCandles", market.CANDLE),
    ("getMyAgoraHoldings", market.HOLDINGS), ("declareAgoraDistribution", market.DECLARE),
])
def test_a_crash_where_a_refusal_is_claimed_leaves_the_row_not_measured(call, tool, how, monkeypatch):
    outcomes = run(Exchange(crash=(call, how)), monkeypatch)
    assert unmeasured(outcomes, tool), base.why(outcomes)
    assert not red(outcomes), base.why(outcomes)


def test_a_target_that_does_not_state_sandbox_is_left_alone(monkeypatch):
    world = Exchange(environment="production")
    outcomes = run(world, monkeypatch)
    assert all(unmeasured(outcomes, t) for t in market.MARKET_TOOLS)
    assert not world.trades and not world.dividends and not red(outcomes)


def test_without_a_listing_of_its_own_the_exchange_is_not_touched(monkeypatch):
    world = Exchange()
    outcomes = run(world, monkeypatch, listing=False)
    assert all(unmeasured(outcomes, t) for t in market.MARKET_TOOLS)
    assert not world.trades and list(world.xo) == ["ord-other"]


def test_with_distributions_switched_off_nothing_is_declared(monkeypatch):
    monkeypatch.setattr(market._switches, "switched_off",
                        lambda tool: object() if tool == market.DECLARE else None)
    world = Exchange()
    outcomes = run(world, monkeypatch)
    assert unmeasured(outcomes, market.DECLARE) and not world.dividends and not red(outcomes)
    assert [unmeasured(outcomes, t) for t in market.MARKET_TOOLS[:4]] == [None] * 4, base.why(outcomes)


def test_a_check_that_breaks_leaves_the_others_and_takes_the_orders_back(monkeypatch):
    async def broken(*args):
        raise RuntimeError("no")

    monkeypatch.setattr(market, "_tape", broken)
    world = Exchange()
    outcomes = run(world, monkeypatch)
    assert unmeasured(outcomes, market.TAPE) and not red(outcomes)
    assert unmeasured(outcomes, market.CANDLE) is None and left_open(world) == []


def test_no_password_or_token_stands_in_any_row(monkeypatch):
    world = Exchange()
    text = json.dumps(run(world, monkeypatch), default=str)
    for secret in [*world.agent_of, *world.devs, *(d["password"] for d in world.devs.values())]:
        assert secret not in text, secret[:4]


# ── units held or asked for ──────────────────────────────────

SENTINEL, SENTINEL_JWT = "did:x:sentinel", "sentinel-jwt"


class Holder(base.World):
    async def rpc(self, tool, args, jwt=None, timeout=30):
        if tool.removeprefix("theprotocol_") == "rejectFunding":     # as the developers' bridge: it has no such tool
            return False, {"error": "HTTP 404: Not Found"}, "404"
        return await super().rpc(tool, args, jwt=jwt, timeout=timeout)

    async def admin(self, tool, args, jwt=None, timeout=30):
        if tool.removeprefix("theprotocol_") == "rejectFunding":
            return await super().rpc(tool, args, jwt=jwt, timeout=timeout)
        return await super().admin(tool, args, jwt=jwt, timeout=timeout)

    def __init__(self, lie="", environment="sandbox", crash=None, bonded=True):
        super().__init__(lie="", environment=environment, crash=crash)
        self.wrong, self.stakes, self.requests, self.bonds = lie, {}, {}, {}
        self.agent_of[SENTINEL_JWT] = SENTINEL
        if bonded:
            self.bonds[SENTINEL] = {"bond_id": "b-1", "status": "locked", "amount": "250", "funded_by": "self",
                                    "funder_did": SENTINEL, "escrow_ref": "esc-1", "teg_transaction_id": "tx-bond",
                                    "locked_at": "2026-12-26T04:00:00+00:00"}

    def refusing(self, name, args, jwt):
        other = type(self).__new__(type(self))
        other.__dict__ = copy.deepcopy({k: v for k, v in self.__dict__.items() if k != "crash"})
        other.crash = None
        return "error" in getattr(other, name)(args, jwt)

    def staked(self, did):
        return sum((s["amount"] for s in self.stakes.values() if s["did"] == did and s["active"]), D(0))

    def getMyBalance(self, args, jwt):
        me = self.who(args)
        held = D(0) if self.wrong == "lock_held_not_shown" else self.staked(me)
        return {"liquid_balance": str(self.book.get(me, D(0))), "staked_balance": str(held)}

    def lockUnits(self, args, jwt):
        me, amount = self.who(args), D(args["amount"])
        if amount > self.book.get(me, D(0)) and self.wrong != "lock_over":
            return base.err("Lock failed (HTTP 400): Insufficient balance", "400")
        if self.wrong == "lock_over" and amount > 100:
            return {"stake_id": "st-over"}
        sid = self.next("st")
        if self.wrong != "lock_takes_nothing":
            self.book[me] -= amount
            self.emit("TokensStaked", me, {"amount": str(amount), "transaction_id": self.next("tx")})
            self.stakes[sid] = {"did": me, "amount": amount, "active": True, "days": 30 if self.wrong == "lock_days" else 0}
        if self.wrong == "lock_no_row":
            self.hidden = sid
        return {} if self.wrong == "lock_no_id" else {"stake_id": sid}

    def unlockUnits(self, args, jwt):
        stake = self.stakes.get(args["stake_id"])
        if not stake:
            return base.err("no such lock", "404")
        stake["active"] = False
        self.book[stake["did"]] += stake["amount"]
        self.emit("TokensUnstaked", stake["did"], {"amount": str(stake["amount"]), "transaction_id": self.next("tx")})
        return {"stake_id": args["stake_id"]}

    def getMyLocks(self, args, jwt):
        if "agent_jwt" not in args:
            if self.wrong != "locks_dev_answered":
                return base.err("agent token required", "401")
            return {"positions": []}
        me = self.who(args)
        rows = [{"id": i, "agent_did": s["did"], "amount": str(s["amount"]), "status": "active" if s["active"] else "unstaked"}
                for i, s in self.stakes.items() if s["did"] == me or self.wrong == "locks_of_all"
                or (self.wrong == "locks_to_stranger" and me not in {x["did"] for x in self.stakes.values()})]
        if self.wrong == "locks_missing":
            rows = rows[1:]
        if self.wrong == "locks_amount" and rows:
            rows[0]["amount"] = str(D(rows[0]["amount"]) + LAST)
        if self.wrong == "locks_state" and rows:
            rows[0]["status"] = "unstaked"
        return {"positions": rows}

    def getMyReputationBondStatus(self, args, jwt):
        bond = self.bonds.get(self.who(args))
        if not bond:
            if self.wrong != "bond_for_anybody":
                return base.err("No reputation bond found for this agent", "404")
            bond = self.bonds[SENTINEL]
        out = dict(bond)
        for lie, key, value in (("bond_amount", "amount", "250.000001"), ("bond_state", "status", "matured"),
                                ("bond_payer", "funder_did", "did:x:other"), ("bond_name", "bond_id", "b-2"),
                                ("bond_time", "locked_at", "2026-12-26T04:00:01+00:00")):
            if self.wrong == lie:
                out[key] = value
        return out

    def submitFundingRequest(self, args, jwt):
        me, amount = self.who(args), D(args["amount"])
        if amount <= 0 and self.wrong != "funding_zero":
            return base.err("funding/request returned HTTP 400: Amount must be greater than 0", "400")
        rid = len(self.requests) + 41
        self.requests[rid] = {"did": me, "amount": str(amount), "reason": args["reason"], "status": "pending", "tx": None}
        if self.wrong == "funding_row_amount":
            self.requests[rid]["amount"] = str(amount + LAST)
        if self.wrong == "funding_row_state":
            self.requests[rid]["status"] = "approved"
        if self.wrong == "funding_pays_at_once" and amount > 0:
            self.move(base.TREASURY, me, amount)
        if self.wrong == "funding_no_id":
            return {}
        if self.wrong == "funding_no_row":
            del self.requests[rid]
        return {"id": rid, "status": "pending"}

    def getMyFundingRequests(self, args, jwt):
        if "agent_jwt" not in args:
            if self.wrong != "mine_dev_answered":
                return base.err("getMyFundingRequests refused (HTTP 401): agent token required", "401")
            return {"requests": []}
        me = self.who(args)
        rows = [{"id": i, "requester_did": r["did"], "requested_amount": r["amount"], "reason": r["reason"],
                 "status": r["status"]} for i, r in self.requests.items() if r["did"] == me or self.wrong == "mine_of_all"
                or (self.wrong == "mine_to_stranger" and me not in {x["did"] for x in self.requests.values()})]
        if self.wrong == "mine_missing":
            rows = rows[1:]
        if self.wrong == "mine_amount" and rows:
            rows[0]["requested_amount"] = str(D(rows[0]["requested_amount"]) + LAST)
        if self.wrong == "mine_state" and rows:
            rows[0]["status"] = "approved"
        return {"requests": rows}

    def rejectFunding(self, args, jwt):
        if jwt != "admin" and self.wrong != "reject_by_anybody":
            return base.err("reject returned HTTP 403: administrators only", "403")
        row = self.requests[args["request_id"]]
        if row["status"] != "pending" and self.wrong != "reject_twice":
            return base.err("reject returned HTTP 400: already decided", "400")
        if self.wrong != "reject_stays_pending":
            row["status"] = "rejected"
        row["rejection"] = "something else" if self.wrong == "reject_other_reason" else args["reason"]
        if self.wrong == "reject_pays":
            self.move(base.TREASURY, row["did"], D(row["amount"]))
        return {"id": args["request_id"], "status": row["status"]}

    def route(self, method, endpoint, body, jwt):
        if "/admin/funding/" in endpoint:
            if jwt != "admin" or self.wrong == "approval_refused":
                return 403, {"detail": "administrators only"}
            row = self.requests[int(endpoint.split("/")[-2])]
            amount = D(row["amount"]) * (2 if self.wrong == "funding_pays_double" else 1)
            tx = self.move(base.TREASURY, row["did"], amount)
            if self.wrong != "funding_stays_pending":
                row.update(status="funded", tx=tx)
            return 200, {"status": row["status"]}
        return super().route(method, endpoint, body, jwt)

    async def db(self, sql, params, write=False):
        if "FROM stakes WHERE id" in sql:
            s = self.stakes.get(params["id"])
            if not s or params["id"] == getattr(self, "hidden", None):
                return None, None
            return json.dumps({"did": s["did"], "amount": str(s["amount"]), "active": s["active"], "days": s["days"]}), None
        if "FROM stakes WHERE agent_did" in sql:
            return json.dumps([{"id": i, "amount": str(s["amount"]), "active": s["active"]}
                               for i, s in self.stakes.items() if s["did"] == params["did"]]), None
        if "FROM reputation_bonds" in sql:
            bond = self.bonds.get(params["did"])
            return (bond and json.dumps(bond)), None
        if "FROM funding_requests WHERE requester_did" in sql:
            return json.dumps([{"id": i, **r} for i, r in self.requests.items() if r["did"] == params["did"]]), None
        if "FROM funding_requests" in sql:
            row = self.requests.get(params["id"])
            return (row and json.dumps(row)), None
        return await super().db(sql, params, write)


def run_held(world, monkeypatch):
    async def tick(seconds):
        world.tick += 1

    own = base.stand_in(world)
    for target in (held, writes):
        monkeypatch.setattr(target, "Throwaways", own)
    for target in (reads, money):
        monkeypatch.setattr(target, "asyncio", SimpleNamespace(sleep=tick))
    bag = SimpleNamespace(developer_jwt="admin", rpc_admin=world.admin, target_db=world.db, flow_values={},
                          sentinel_did=SENTINEL, sentinel_jwt=SENTINEL_JWT)
    world.tokens.add("admin")
    outcomes = {}
    asyncio.run(held.LIFECYCLES[0]["runner"](world.rpc, lambda body: body, bag, outcomes))
    return outcomes


def active(world):
    return [i for i, s in world.stakes.items() if s["active"]]


def test_honest_holdings_leave_every_row_green_and_measured(monkeypatch):
    world = Holder()
    outcomes = run_held(world, monkeypatch)
    assert {t: unmeasured(outcomes, t) for t in held.HELD_TOOLS} == dict.fromkeys(held.HELD_TOOLS), base.why(outcomes)
    assert not red(outcomes), base.why(outcomes)
    assert all(outcomes[effect_name(t)]["healthy"] for t in held.HELD_TOOLS), base.why(outcomes)
    assert len(world.stakes) == 1 and active(world) == []                  # the lock is taken back
    assert [r["status"] for r in world.requests.values()] == ["funded", "rejected"]
    assert list(world.bonds) == [SENTINEL]                                 # no bond is made


HELD_LIES = [
    ("lock_over", held.LOCK), ("lock_takes_nothing", held.LOCK), ("lock_held_not_shown", held.LOCK),
    ("lock_days", held.LOCK), ("lock_no_row", held.LOCK), ("lock_no_id", held.LOCK),
    ("locks_missing", held.MY_LOCKS), ("locks_amount", held.MY_LOCKS), ("locks_state", held.MY_LOCKS),
    ("locks_of_all", held.MY_LOCKS), ("locks_dev_answered", held.MY_LOCKS), ("locks_to_stranger", held.MY_LOCKS),
    ("mine_to_stranger", held.MINE),
    ("bond_amount", held.BOND), ("bond_state", held.BOND), ("bond_payer", held.BOND), ("bond_name", held.BOND),
    ("bond_time", held.BOND), ("bond_for_anybody", held.BOND),
    ("funding_zero", held.FUNDING), ("funding_no_id", held.FUNDING), ("funding_no_row", held.FUNDING),
    ("funding_row_amount", held.FUNDING), ("funding_row_state", held.FUNDING), ("funding_pays_at_once", held.FUNDING),
    ("funding_pays_double", held.FUNDING), ("funding_stays_pending", held.FUNDING),
    ("mine_missing", held.MINE), ("mine_amount", held.MINE), ("mine_state", held.MINE), ("mine_of_all", held.MINE),
    ("mine_dev_answered", held.MINE),
    ("reject_by_anybody", held.REJECT), ("reject_twice", held.REJECT), ("reject_stays_pending", held.REJECT),
    ("reject_other_reason", held.REJECT), ("reject_pays", held.REJECT),
]


@pytest.mark.parametrize("lie, tool", HELD_LIES, ids=[x[0] for x in HELD_LIES])
def test_each_wrong_holding_turns_its_row_red(lie, tool, monkeypatch):
    world = Holder(lie=lie)
    if lie == "mine_of_all":
        world.requests[1] = {"did": "did:x:somebody", "amount": "1", "reason": "r" * 12, "status": "pending", "tx": None}
    if lie == "locks_of_all":
        world.stakes["st-other"] = {"did": "did:x:somebody", "amount": D(10), "active": False, "days": 0}
    outcomes = run_held(world, monkeypatch)
    assert effect_name(tool) in red(outcomes), base.why(outcomes)
    if lie not in ("lock_no_id",):
        assert active(world) == []


@pytest.mark.parametrize("how", ["server_error", "timeout"])
@pytest.mark.parametrize("call, tool", [
    ("lockUnits", held.LOCK), ("getMyLocks", held.MY_LOCKS), ("getMyReputationBondStatus", held.BOND),
    ("submitFundingRequest", held.FUNDING), ("getMyFundingRequests", held.MINE), ("rejectFunding", held.REJECT),
])
def test_a_crash_where_a_holding_is_refused_leaves_the_row_not_measured(call, tool, how, monkeypatch):
    outcomes = run_held(Holder(crash=(call, how)), monkeypatch)
    assert unmeasured(outcomes, tool), base.why(outcomes)
    assert not red(outcomes), base.why(outcomes)


def test_a_run_without_a_bond_of_its_own_says_so(monkeypatch):
    outcomes = run_held(Holder(bonded=False), monkeypatch)
    assert "could not be given back" in unmeasured(outcomes, held.BOND) and not red(outcomes)


def test_a_refused_approval_leaves_the_payment_not_measured(monkeypatch):
    outcomes = run_held(Holder(lie="approval_refused"), monkeypatch)
    assert "approval answered HTTP 403" in unmeasured(outcomes, held.FUNDING) and not red(outcomes)


def test_with_locks_switched_off_no_unit_is_locked(monkeypatch):
    monkeypatch.setattr(held._switches, "switched_off", lambda tool: object() if tool == held.LOCK else None)
    world = Holder()
    outcomes = run_held(world, monkeypatch)
    assert not world.stakes and unmeasured(outcomes, held.LOCK) and unmeasured(outcomes, held.MY_LOCKS)
    assert unmeasured(outcomes, held.BOND) is None and unmeasured(outcomes, held.FUNDING) is None


def test_holdings_on_a_target_that_does_not_state_sandbox_are_left_alone(monkeypatch):
    world = Holder(environment="production")
    outcomes = run_held(world, monkeypatch)
    assert all(unmeasured(outcomes, t) for t in held.HELD_TOOLS) and not world.stakes and not world.requests


def test_no_token_stands_in_a_holding_row(monkeypatch):
    world = Holder()
    text = json.dumps(run_held(world, monkeypatch), default=str)
    for secret in [*world.agent_of, *world.devs, *(d["password"] for d in world.devs.values())]:
        assert secret not in text, secret[:4]
