"""90-SL: what a treaty run leaves under way before the partner sleeps, what it does meanwhile, how it looks and ends
(federation_suite/treaty/sleep.py), against a scripted pair of registries.

The scripted pair answers in the product's own words (token, order and milestone statuses, the feed's entries) and pays like the
product is expected to: a payment pressed while B sleeps is refused before its first leg and arrives once when pressed again after the
waking; an authorization lapses and B gives its room back; a payment taken up is settled after the waking, or (until 2.8) lapses and
both owners' bells say so; an order accepted and a milestone released while B sleeps pay B's agent after the waking. One lie at a time
must turn its own row's words. No reference carries a sign-in or a token, look presses each piece's act once, and end retires a
throwaway only after what it is owed has landed.
"""
from __future__ import annotations

import asyncio
import json
import os
import stat
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Callable, Dict, List, Optional

import pytest

from agentvault_registry.api_tests.federation_suite.treaty import sleep as S
from agentvault_registry.api_tests.federation_suite.treaty.sides import Actor, Answer

T0 = datetime(2026, 12, 30, 6, 3, 0, tzinfo=timezone.utc)       # the doors answered
LEFT_AT = T0 - timedelta(hours=12)                             # the leave, before the stop
BRINGS = Decimal("0.986")                                      # what one unit of A brings at B
PIECES = ("payment_asleep", "agent_authorized", "agent_taken_up", "guild_order", "contract_milestone", "notices")
WITHIN = {"payment_asleep": 600, "agent_authorized": 120, "agent_taken_up": 300, "guild_order": 300, "contract_milestone": 300, "notices": 300}
PRESS = "A POST /api/v1/teg/cross-registry-transfer"
WORD = "quietlark"                                            # the run's own word
SETTLE = "A POST /api/v1/a2a-payment/settle"


class World:
    def __init__(self, lie: str = "", *, repaired_28: bool = False, pays_after: float = 0.0, bell: int = 3, left_at: datetime = LEFT_AT,
                 delta_off_until: Optional[datetime] = None):
        self.lie, self.repaired_28, self.pays_after, self.delta_off_until = lie, repaired_28, pays_after, delta_off_until
        self.now = left_at
        self.lost_hand_ins: set = set()
        self.asleep = False
        self.n = 0
        self.feed_ids = 100
        self.balance: Dict[str, Decimal] = {}
        self.creds: Dict[str, str] = {}
        self.keys: Dict[str, str] = {}              # idempotency key -> "refused" | "paid"
        self.tokens: Dict[str, Dict[str, Any]] = {}
        self.room: List[Dict[str, Any]] = []        # what B holds for payouts from A
        self.orders: Dict[str, Dict[str, Any]] = {}
        self.contracts: Dict[str, Dict[str, Any]] = {}
        self.owed: List[tuple] = []                 # payouts to B that wait for B to wake: (did, amount, what to mark paid)
        self.late: List[tuple] = []                 # payouts that come `pays_after` seconds after the doors
        self.letters: List[Dict[str, Any]] = []
        self.bells: Dict[str, List[Dict[str, Any]]] = {"A": [], "B": []}
        for i in range(bell):
            self.ring("B", "terms", f"the terms of 2026-12-{20 + i}", "read them")
        self.ring("A", "terms", "the terms of 2026-12-20", "read them")
        self.bell_reads = True
        self.calls: List[str] = []

    def ring(self, key: str, type_key: str, title: str, body: str) -> None:
        self.feed_ids += 1
        self.bells[key].append({"id": self.feed_ids, "type_key": type_key, "title": title, "body": body})

    async def sleep(self, s: float) -> None:
        self.now += timedelta(seconds=s)

    def clock(self) -> datetime:
        return self.now

    def credit_b(self, did: str, amount: Decimal) -> None:
        self.balance[did] += amount * BRINGS

    def settle_order(self, o: Dict[str, Any]) -> None:
        o.update(status="settled", settled_at=self.now.isoformat())
        self.ring("B", "guild.order_accepted", "Accepted and paid", f"Accepted and paid: {o['title']}.")
        if self.lie != "b_list_silent":
            o["state_b"] = "settled"

    def pay(self, did: str, amount: Decimal, mark: Callable[[], None] = lambda: None) -> None:
        """A payout to B: now when B is awake and nothing is scripted late, else when B wakes or later."""
        if self.asleep:
            self.owed.append((did, amount, mark))
        elif self.pays_after and self.now < T0 + timedelta(seconds=self.pays_after):
            self.late.append((did, amount, mark))
        elif self.lie != "never_pays":
            self.credit_b(did, amount)
            mark()

    def wake(self) -> None:
        self.asleep = False
        for did, amount, mark in self.owed:
            (self.late.append((did, amount, mark)) if self.pays_after else (self.credit_b(did, amount), mark()))
        self.owed = []
        for t in self.tokens.values():
            if t["status"] == "consumed" and not self.repaired_28:      # taken up: its time ran on while B slept
                t["status"] = "expired"
                self.room = [r for r in self.room if r["token"] != t["id"]]
                if self.lie == "charged_unpaid":
                    self.balance[t["payer"]] -= Decimal("1")
                if self.lie != "untold_a":
                    self.ring("A", S.TOLD, "A payment authorization expired before it was settled", f"1 authorization your agent {t['payer']} gave expired")
                if self.lie != "untold_b":
                    self.ring("B", S.TOLD, "Work went unpaid: its authorization expired", f"1 payment your agent {t['payee']} took up expired")
            if t["status"] == "authorized" and self.now >= t["expires"] and self.lie != "keeps_room":
                t["status"] = "expired"
                self.room = [r for r in self.room if r["token"] != t["id"]]
        if self.lie == "notice_twice":
            self.ring("B", "terms", "the terms of 2026-12-31", "read them")

    def tick(self) -> None:
        for t in self.tokens.values():          # the expiry sweep, while B is awake
            if not self.asleep and t["status"] == "authorized" and self.now >= t["expires"] and self.lie != "keeps_room":
                t["status"] = "expired"
                self.room = [r for r in self.room if r["token"] != t["id"]]
        if self.late and self.now >= T0 + timedelta(seconds=self.pays_after):
            for did, amount, mark in self.late:
                self.credit_b(did, amount)
                mark()
            self.late = []


class Side:
    def __init__(self, world: World, key: str):
        self.world, self.key = world, key
        self.owner, self.agent_label, self.rig = None, f"sandbox-{key}", None

    def down(self) -> bool:
        return self.key == "B" and self.world.asleep

    async def new_agent(self, tag, fund=None, credentials=None) -> Actor:
        w = self.world
        if self.down():
            raise RuntimeError("B does not answer")
        w.n += 1
        did = f"did:{self.key}:{w.n}"
        w.balance[did] = Decimal(fund or 0)
        cid, sec = f"cid-{w.n}", f"sec-{w.n}-secret"
        w.creds[cid] = did
        if credentials:
            credentials(did, cid, sec)
        return Actor(self.key, did, f"jwt-{did}", tag)

    async def balance(self, who: Actor) -> Decimal:
        if self.down():
            raise RuntimeError("B does not answer")
        self.world.tick()
        return self.world.balance[who.did]

    async def delta(self) -> Optional[float]:
        off = self.world.delta_off_until
        return None if self.down() else (0.5 if off and self.world.now < off else 0.0)

    async def rest(self, method, path, *, body=None, params=None, jwt=None, headers=None) -> Answer:
        w = self.world
        w.tick()
        w.calls.append(f"{self.key} {method} {path}")
        me = (jwt or "")[len("jwt-"):]
        if self.down():
            return Answer(-1, "B does not answer")
        if path == "/.well-known/registry-card.json":
            return Answer(200, "card", {"identity": {"public_url": f"https://registry-{self.key.lower()}.test",
                                                     "trust_domain": f"{self.key.lower()}.test"}, "software_version": "v0691-cut2"})
        if path == "/api/v1/teg/cross-registry-transfer":
            key = headers["Idempotency-Key"]
            if w.asleep:
                if w.lie == "moves_while_asleep":
                    w.balance[me] -= Decimal(body["amount"])
                if w.lie == "letter_left":
                    w.letters.append({"origin_did": me, "status": "pending"})
                w.keys[key] = "refused"
                return Answer(503, "the partner ledger holds no room for it now: nothing moved")
            if w.keys.get(key) == "paid" or (w.keys.get(key) == "refused" and w.lie == "replays_refusal"):
                return Answer(503 if w.keys[key] == "refused" else 200, "the same answer as before")
            w.keys[key] = "paid"
            w.balance[me] -= Decimal(body["amount"])
            w.pay(body["receiver_did"], Decimal(body["amount"]) * (2 if w.lie == "pays_twice" else 1))
            return Answer(200, "sent", {"status": "completed"})
        if path == "/api/v1/teg/fx/dead-letters":
            return Answer(200, "rows", {"rows": list(w.letters)})
        if path == "/api/v1/a2a-payment/authorize":
            tid = f"tok_{len(w.tokens) + 1}"
            w.tokens[tid] = {"id": tid, "status": "authorized", "payer": me, "payee": body["target_agent_did"],
                             "expires": w.now + timedelta(seconds=body.get("ttl_seconds", 3600))}
            w.room.append({"token": tid, "payee_did": body["target_agent_did"], "amount": "0.98"})
            return Answer(200, "ok", {"token": f"tok-secret-{tid}", "token_id": tid, "expires_at": w.tokens[tid]["expires"].isoformat()})
        if path in ("/api/v1/a2a-payment/verify", "/api/v1/a2a-payment/settle", "/api/v1/a2a-payment/release"):
            t = w.tokens[body["token"].split("tok-secret-")[1]]
            if path.endswith("verify"):
                t["status"] = "consumed"
                return Answer(200, "valid", {"valid": True, "status": "consumed"})
            if path.endswith("release"):
                if t["status"] != "authorized":
                    return Answer(400, f"Cannot release token in status: {t['status']}")
                t["status"] = "released"
                w.room = [r for r in w.room if r["token"] != t["id"]]
                return Answer(200, "released", {"status": "released"})
            if t["status"] != "consumed":
                return Answer(409, f"Token status: {t['status']}")
            if w.lie == "settle_stuck":
                t["status"] = "settling"
                return Answer(200, "settling", {"status": "settling"})
            t["status"] = "settled"
            w.balance[t["payer"]] -= Decimal("1")
            w.pay(t["payee"], Decimal("1"))
            w.room = [r for r in w.room if r["token"] != t["id"]]
            return Answer(200, "settling", {"status": "settling"})
        if path == "/api/v1/a2a-payment/my-tokens":
            return Answer(200, "tokens", [{"token_id": t["id"], "status": t["status"]} for t in w.tokens.values() if t["payer"] == me])
        if path == "/api/v1/admin/federation/partners":
            return Answer(200, "page", {"opt_ins": [{"frames": [{"trust_domain": "a.test", "inbound": {"open": list(w.room)}}]}]})
        if path == "/api/v1/contracts/v2":
            cid = f"ctr_{len(w.contracts) + 1}"
            w.balance[me] -= Decimal(body["total_amount"])
            w.contracts[cid] = {"client": me, "provider": body["provider_did"], "state": "offered", "milestone": "pending"}
            return Answer(200, "offered", {"id": cid})
        if path == "/api/v1/guild/cross-registry/mine":
            assert self.key == "B" and params == {"order_id": params.get("order_id")}, params
            return Answer(200, "mine", {"orders": [{"order_id": oid, "state": o.get("state_b", "awarded")} for oid, o in w.orders.items()
                                                   if o.get("worker") == me and oid == params["order_id"]]})
        if path == "/api/v1/notifications/feed":       # the route's two answers: the entries newest first, or "could not read"
            person = jwt == f"jwt-person-of-{self.key}"
            assert person, f"the bell of {self.key} read with {jwt}"
            return Answer(200, "feed", {"available": True, "unread_count": 0, "entries": list(reversed(w.bells[self.key]))}
                          if w.bell_reads else {"available": False, "entries": [], "unread_count": 0})
        raise AssertionError(f"{self.key} {method} {path}")

    async def tool(self, name: str, args: Dict[str, Any], **kw):
        w = self.world
        w.tick()
        w.calls.append(f"{self.key} {name}")
        if self.down():
            return None, "B does not answer"
        me = (args.get("agent_jwt") or "")[len("jwt-"):]
        if name == "getAgentToken":
            did = w.creds.get(args["client_id"])
            return ({"access_token": f"jwt-{did}"}, None) if did else (None, "invalid client")
        if name == "guildPostOrder":
            oid = f"gwo_{len(w.orders) + 1}"
            w.balance[me] -= Decimal(args["bounty"])
            w.orders[oid] = {"poster": me, "status": "open", "bids": [], "title": args["title"]}
            return {"order_id": oid}, None
        if name == "guildCrossRegistryBid":
            o = w.orders[args["order_id"]]
            if args["action"] == "bid":
                o["worker"] = me
                if w.lie == "bid_refused":
                    return None, "the partner refused the bid"
                if w.lie != "bid_never_lands":
                    o["bids"].append({"id": f"bid_{args['order_id']}", "bidder_did": me})
                return {"ok": True}, None
            if w.lie == "hand_in_lost" and "guild" not in w.lost_hand_ins:
                w.lost_hand_ins.add("guild")
                return None, "the hand-in did not arrive"
            o["status"], o["worker"] = "submitted", me
            o["deliverable"] = args.get("deliverable_text")
            return {"ok": True}, None
        if name == "guildGetOrder":
            o = w.orders[args["order_id"]]
            return {"order": {"status": o["status"], "settled_at": o.get("settled_at"), "title": o["title"]}, "bids": o["bids"]}, None
        if name == "guildAward":
            w.orders[args["order_id"]]["status"] = "awarded"
            return {"ok": True}, None
        if name == "guildVerify":
            o = w.orders[args["order_id"]]
            o["status"] = "settling"
            w.pay(o["worker"], Decimal("1"), lambda: w.settle_order(o))
            return {"ok": True}, None
        if name == "guildCancelOrder":
            o = w.orders[args["order_id"]]
            if o["status"] != "open":
                return {"error": "Only an OPEN task can be cancelled"}, None
            o["status"] = "cancelled"
            w.balance[o["poster"]] += Decimal("1")
            return {"ok": True}, None
        if name == "getContractV2":
            c = w.contracts[args["contract_id"]]
            mine = {"status": c["state"], "milestones": [{"seq": 1, "status": c["milestone"]}]}
            return ({"replica": True, **mine} if self.key == "B" else mine), None
        if name == "acceptContractFederated":
            w.contracts[args["contract_id"]]["state"] = "active"
            return {"ok": True}, None
        if name == "submitContractWorkFederated":
            if w.lie == "hand_in_lost" and "contract" not in w.lost_hand_ins:
                w.lost_hand_ins.add("contract")
                return None, "the hand-in did not arrive"
            w.contracts[args["contract_id"]]["milestone"] = "submitted"
            return {"ok": True}, None
        if name == "releaseContractMilestone":
            c = w.contracts[args["contract_id"]]
            c["milestone"] = "releasing"
            w.pay(c["provider"], Decimal("1"), lambda: c.update(milestone="released"))
            return {"ok": True}, None
        if name == "cancelContract":
            c = w.contracts[args["contract_id"]]
            c["state"], c["milestone"] = "cancelled", "cancelled"
            w.balance[c["client"]] += Decimal("1")
            return {"ok": True}, None
        raise AssertionError(name)


@pytest.fixture(autouse=True)
def retired(monkeypatch):
    """No rig here: each side's person signs in as a stand-in, and a retire is written down instead of done."""
    async def jwt(side):
        return f"jwt-person-of-{side.key}"
    monkeypatch.setattr(S, "developer_jwt", jwt)
    done: List[str] = []

    async def retire(rig, label, did):
        done.append(did)
        return None, None
    monkeypatch.setattr(S.throwaways, "retire", retire)
    return done


def make(w: World, folder) -> S.Ctx:
    async def bond(side, who):
        return "locked"
    return S.Ctx(Side(w, "A"), Side(w, "B"), store=S.Store(str(folder / "store" / "parties.json")), sleep=w.sleep, now=w.clock, bond=bond)


def run(coro):
    return asyncio.run(coro)


def snapshots(into: List[Dict[str, Any]]) -> Callable[[Dict[str, Any]], None]:
    """`keep` as the host does it: what a phase handed over at that moment, not the dict it goes on changing."""
    return lambda x: into.append(json.loads(json.dumps(x)))


def leave_all(ctx: S.Ctx) -> Dict[str, Any]:
    return {p: run(S.run_phase("leave", {"piece": p, "word": WORD}, ctx=ctx))["refs"] for p in PIECES}


def through_the_sleep(w: World, ctx: S.Ctx, refs, acts=("payment_pressed", "order_accepted", "milestone_released")):
    w.asleep = True
    w.now += (T0 - w.now) / 2
    record = [{"act": a, **run(S.run_phase("meanwhile", {"act": a, "refs": refs, "word": WORD}, ctx=ctx))} for a in acts]
    w.now = T0
    w.wake()
    return record


def look(w: World, ctx: S.Ctx, refs, record, kept: Optional[List[Dict[str, Any]]] = None):
    sleep = {"stopped_at": S.iso(min(LEFT_AT + timedelta(minutes=30), T0 - timedelta(minutes=5))), "start_at": S.iso(T0 - timedelta(minutes=3)), "doors_at": S.iso(T0)}
    return run(S.run_phase("look", {"refs": refs, "sleep": sleep, "acts": record, "within": WITHIN},
                           snapshots(kept) if kept is not None else None, ctx=ctx))


def rows_after(w: World, folder, **kw):
    ctx = make(w, folder)
    refs = leave_all(ctx)
    record = through_the_sleep(w, ctx, refs, **kw)
    return look(w, ctx, refs, record), refs, ctx


# -- leave ----------------------------------------------------------------------------------------------------------------------------
def test_no_reference_carries_a_sign_in_or_a_token_and_the_store_is_the_containers_alone(tmp_path):
    ctx = make(World(), tmp_path)
    refs = leave_all(ctx)
    text = json.dumps(refs)
    assert "secret" not in text and "tok-" not in text and "jwt-" not in text, text
    store = ctx.store.load()
    assert len(store["agents"]) == 10 and len(store["tokens"]) == 2
    assert stat.S_IMODE(os.stat(ctx.store.path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(os.path.dirname(ctx.store.path)).st_mode) == 0o700


@pytest.mark.parametrize("lie, said", [("bid_refused", "the bid: guildCrossRegistryBid on B refused"), ("bid_never_lands", "the bid never landed")])
def test_a_piece_that_failed_halfway_has_kept_what_it_made(tmp_path, lie, said):
    ctx = make(World(lie), tmp_path)
    kept: List[Dict[str, Any]] = []
    with pytest.raises(RuntimeError, match=said):
        run(S.run_phase("leave", {"piece": "guild_order", "word": WORD}, snapshots(kept), ctx=ctx))
    last = kept[-1]["refs"]
    assert last.get("poster") and last.get("worker") and last.get("order") and not last.get("bid"), last


def test_a_later_phase_signs_in_again_from_the_store_and_says_when_it_cannot(tmp_path):
    w = World()
    refs = run(S.run_phase("leave", {"piece": "guild_order", "word": WORD}, ctx=make(w, tmp_path)))["refs"]
    again = make(w, tmp_path)                           # another process: the same store, nothing in memory
    assert run(again.actor(again.a, refs["poster"])).jwt == f"jwt-{refs['poster']}"
    os.remove(again.store.path)
    with pytest.raises(RuntimeError, match="not in this container's store"):
        run(again.actor(again.a, refs["poster"]))


def test_the_taken_up_payment_keeps_where_each_owners_bell_stood(tmp_path):
    w = World()
    refs = run(S.run_phase("leave", {"piece": "agent_taken_up", "word": WORD}, ctx=make(w, tmp_path)))["refs"]
    assert refs.get("bell_a_from") == max(x["id"] for x in w.bells["A"]) and refs.get("bell_b_from") == max(x["id"] for x in w.bells["B"])
    assert w.tokens[refs["token_id"]]["status"] == "consumed"


def test_a_bell_that_could_not_be_read_is_never_an_empty_bell(tmp_path):
    w = World()
    w.bell_reads = False
    with pytest.raises(RuntimeError, match="the bell on B could not be read"):
        run(S.run_phase("leave", {"piece": "notices", "word": WORD}, ctx=make(w, tmp_path)))


# -- meanwhile ------------------------------------------------------------------------------------------------------------------------
def test_meanwhile_writes_each_answer_as_it_came(tmp_path):
    w = World()
    ctx = make(w, tmp_path)
    refs = leave_all(ctx)
    record = through_the_sleep(w, ctx, refs)
    pressed = next(x for x in record if x["act"] == "payment_pressed")
    assert pressed["status"] == 503 and "nothing moved" in pressed["words"] and pressed["ref"] == refs["payment_asleep"]["key"], pressed
    assert {x["act"]: x["status"] for x in record}["order_accepted"] == "answered"


# -- look -----------------------------------------------------------------------------------------------------------------------------
def test_after_the_waking_every_piece_reads_its_good_words_on_both_sides(tmp_path):
    w = World(repaired_28=True)
    out, refs, _ = rows_after(w, tmp_path)
    rows = out["rows"]
    want = {"payment_asleep": S.ARRIVED_ONCE, "agent_authorized": S.LAPSED, "agent_taken_up": S.PAID_ONCE, "guild_order": S.SETTLED,
            "contract_milestone": S.PAID_ONCE, "notices": S.NO_TWICE}
    for k, word in want.items():
        assert rows[k].get("measured") and rows[k].get("word_a") == word and rows[k].get("word_b") == word, (k, rows[k])
        assert rows[k].get("once") is True and (rows[k].get("through_at") or rows[k].get("own_at")), (k, rows[k])
    assert out["releases"] == {"A": 691, "B": 691}
    assert rows["agent_authorized"].get("due_at") == S.iso(S.parse_ts(refs["agent_authorized"]["expires_at"]))
    assert rows["notices"].get("own_at") == S.iso(T0)                   # watched to its limit with nothing twice: true since the doors


def test_look_presses_the_payment_again_once_and_settles_once_however_often_it_looks(tmp_path):
    w = World(repaired_28=True, pays_after=60)          # both land a minute after the doors: look reads them round after round
    rows = rows_after(w, tmp_path)[0]["rows"]
    assert rows["payment_asleep"].get("through_at") == rows["agent_taken_up"].get("through_at") == S.iso(T0 + timedelta(seconds=60)), rows
    assert w.calls.count(PRESS) == 2 and w.calls.count(SETTLE) == 1, (w.calls.count(PRESS), w.calls.count(SETTLE))
    assert w.calls.count("B GET /api/v1/notifications/feed") > 10        # the bell was watched round after round meanwhile


@pytest.mark.parametrize("lie, word_a, word_b", [
    ("", S.UNPAID_TOLD, S.UNPAID_TOLD),
    ("untold_b", S.UNPAID_PAYER_TOLD, S.UNPAID_PAYER_TOLD),           # today: the payee's side is never told, the same word on both sides
    ("untold_a", "went unpaid, the payer's owner at A was not told", "went unpaid, the payee's owner at B was told"),
])
def test_until_2_8_a_payment_taken_up_went_unpaid_and_each_owners_bell_is_read(tmp_path, lie, word_a, word_b):
    row = rows_after(World(lie), tmp_path)[0]["rows"]["agent_taken_up"]
    assert row.get("word_a") == word_a and row.get("word_b") == word_b, row
    assert bool(row.get("through_at")) == (word_a == word_b), row


@pytest.mark.parametrize("lie, repaired, word_a", [
    ("settle_stuck", True, "the token reads settling, the payer paid 0"),
    ("charged_unpaid", False, "the token reads expired, the payer paid 1"),
])
def test_a_payment_taken_up_is_unpaid_only_when_nothing_can_pay_it_and_its_payer_paid_nothing(tmp_path, lie, repaired, word_a):
    row = rows_after(World(lie, repaired_28=repaired), tmp_path)[0]["rows"]["agent_taken_up"]
    assert row.get("word_a") == word_a and not row.get("through_at"), row


@pytest.mark.parametrize("lie, key, said", [
    ("moves_while_asleep", "payment_asleep", "moved while it slept: the payer by -1"),
    ("letter_left", "payment_asleep", "1 letter(s)"),
    ("replays_refusal", "payment_asleep", "nothing yet"),
    ("keeps_room", "agent_authorized", "B still holds"),
    ("notice_twice", "notices", S.TWICE),
])
def test_one_lie_turns_its_own_rows_words(tmp_path, lie, key, said):
    rows = rows_after(World(lie, repaired_28=True), tmp_path)[0]["rows"]
    assert said in str(rows[key].get("word_a")) + str(rows[key].get("word_b")), rows[key]
    for other in set(PIECES) - {key}:
        assert rows[other].get("word_a") == rows[other].get("word_b") and "moved" not in str(rows[other].get("word_a")), (other, rows[other])


def test_a_payment_that_arrives_twice_is_not_once(tmp_path):
    row = rows_after(World("pays_twice", repaired_28=True), tmp_path)[0]["rows"]["payment_asleep"]
    assert row.get("once") is False and row.get("word_b") != S.ARRIVED_ONCE, row


@pytest.mark.parametrize("pays_after, through", [(200, True), (400, False)])
def test_look_writes_when_it_saw_a_piece_missing_and_when_through_round_by_round(tmp_path, pays_after, through):
    w = World(pays_after=pays_after)
    ctx = make(w, tmp_path)
    refs = {"guild_order": run(S.run_phase("leave", {"piece": "guild_order", "word": WORD}, ctx=ctx))["refs"]}
    record = through_the_sleep(w, ctx, refs, acts=("order_accepted",))
    kept: List[Dict[str, Any]] = []
    row = look(w, ctx, refs, record, kept)["rows"]["guild_order"]
    assert len(kept) > 10 and kept[0]["rows"]["guild_order"].get("absent_at") == S.iso(T0), kept[0]
    if through:
        assert row.get("through_at") == S.iso(T0 + timedelta(seconds=200)) and row.get("absent_at") == S.iso(T0 + timedelta(seconds=195)), row
    else:      # looked past its limit and its margin, and it was still not there: a sighting, for the judge to say RED
        assert row.get("through_at") is None and row.get("absent_at") == S.iso(T0 + timedelta(seconds=335)), row
        assert row.get("word_a") == "the order reads settling", row


def test_an_empty_bell_is_said_and_never_read_as_nothing_twice(tmp_path):
    w = World(bell=0)
    ctx = make(w, tmp_path)
    refs = {"notices": run(S.run_phase("leave", {"piece": "notices", "word": WORD}, ctx=ctx))["refs"]}
    row = look(w, ctx, refs, [])["rows"]["notices"]
    assert row == {"measured": False, "why": "the bell held nothing before the sleep, so nothing could come twice"}, row


def test_a_row_that_cannot_be_read_is_read_again_until_its_limit_and_then_says_why(tmp_path):
    w = World()
    ctx = make(w, tmp_path)
    refs = {"guild_order": run(S.run_phase("leave", {"piece": "guild_order", "word": WORD}, ctx=ctx))["refs"]}
    w.now, w.asleep = T0, True                          # B does not answer during the whole look
    row = look(w, ctx, refs, [{"act": "order_accepted", "status": 200}])["rows"]["guild_order"]
    assert row.get("measured") is False and "look could not read it" in str(row.get("why")), row
    assert w.now >= T0 + timedelta(seconds=WITHIN["guild_order"] + S.MARGIN_S), w.now


def test_look_without_the_doors_time_is_refused(tmp_path):
    with pytest.raises(RuntimeError, match="no time the doors answered"):
        run(S.run_phase("look", {"refs": {}, "sleep": {}, "within": WITHIN}, ctx=make(World(), tmp_path)))


# -- end ------------------------------------------------------------------------------------------------------------------------------
def end(ctx, piece, refs):
    return run(S.run_phase("end", {"piece": piece, "refs": refs, "word": WORD}, ctx=ctx))


def test_end_accepts_what_waits_takes_back_what_was_authorized_and_retires_the_throwaways(tmp_path, retired):
    w = World()
    ctx = make(w, tmp_path)
    refs = leave_all(ctx)
    for p in PIECES:
        if p != "agent_taken_up":
            end(ctx, p, refs[p])
    assert w.orders[refs["guild_order"]["order"]]["status"] == "settled"
    assert w.contracts[refs["contract_milestone"]["contract"]]["milestone"] == "released"
    assert w.tokens[refs["agent_authorized"]["token_id"]]["status"] == "released"
    # a payment taken up cannot be taken back: it ends by itself, and is ended when it has
    with pytest.raises(RuntimeError, match="is consumed: it ends by itself"):
        end(ctx, "agent_taken_up", refs["agent_taken_up"])
    taken = refs["agent_taken_up"]
    assert taken["payer"] not in retired and ctx.store.get("agents", taken["payer"])
    w.tokens[taken["token_id"]]["status"] = "expired"           # the sweeper's lapse: the token ends, B gives its room back
    w.room = [r for r in w.room if r["token"] != taken["token_id"]]
    end(ctx, "agent_taken_up", taken)
    made = {d for r in refs.values() for k, d in r.items() if k in ("payer", "payee", "poster", "worker", "client", "provider")}
    assert len(made) == 10 and set(retired) == made and ctx.store.load() == {"agents": {}, "tokens": {}}
    assert w.room == []


def test_end_retires_nobody_before_the_payout_has_landed(tmp_path, retired):
    w = World("never_pays")
    ctx = make(w, tmp_path)
    refs = {p: run(S.run_phase("leave", {"piece": p, "word": WORD}, ctx=ctx))["refs"] for p in ("guild_order", "contract_milestone")}
    with pytest.raises(RuntimeError, match=f"its worker at B was not paid within {int(S.SETTLE_S)} s"):
        end(ctx, "guild_order", refs["guild_order"])
    with pytest.raises(RuntimeError, match=f"its provider at B was not paid within {int(S.SETTLE_S)} s"):
        end(ctx, "contract_milestone", refs["contract_milestone"])
    assert retired == [] and w.orders[refs["guild_order"]["order"]]["status"] == "settling"


def test_end_cancels_what_a_dead_leave_left_before_its_hand_in(tmp_path, retired):
    w = World("bid_never_lands")
    ctx = make(w, tmp_path)
    kept: List[Dict[str, Any]] = []
    with pytest.raises(RuntimeError):
        run(S.run_phase("leave", {"piece": "guild_order", "word": WORD}, snapshots(kept), ctx=ctx))
    order = kept[-1]["refs"]
    end(ctx, "guild_order", order)
    assert w.orders[order["order"]]["status"] == "cancelled" and set(retired) == {order["poster"], order["worker"]}
    w.lie = "hand_in_lost"
    kept = []
    with pytest.raises(RuntimeError, match="the hand-in"):
        run(S.run_phase("leave", {"piece": "contract_milestone", "word": WORD}, snapshots(kept), ctx=ctx))
    contract = kept[-1]["refs"]
    end(ctx, "contract_milestone", contract)
    assert w.contracts[contract["contract"]]["state"] == "cancelled" and {contract["client"], contract["provider"]} <= set(retired)
    with pytest.raises(RuntimeError, match="the hand-in"):
        run(S.run_phase("leave", {"piece": "guild_order", "word": WORD}, snapshots(kept), ctx=ctx))
    awarded = kept[-1]["refs"]
    assert awarded.get("awarded") and not awarded.get("handed_in"), awarded
    try:                                                          # handed in as its worker, accepted, paid, then retired
        said = end(ctx, "guild_order", awarded)
    except RuntimeError as e:
        said = {"refused": str(e), "did": []}
    assert "refused" not in said, said
    o = w.orders[awarded["order"]]
    assert o["status"] == "settled" and WORD in str(o.get("deliverable")) and awarded["worker"] in retired, (o, said)
    assert said["did"][:2] == [f"order {awarded['order']} handed in by its worker", f"order {awarded['order']} accepted"], said
    w.lie, kept = "bid_never_lands", []
    with pytest.raises(RuntimeError, match="the bid never landed"):
        run(S.run_phase("leave", {"piece": "guild_order", "word": WORD}, snapshots(kept), ctx=ctx))
    other = kept[-1]["refs"]
    w.orders[other["order"]]["status"] = "disputed"
    with pytest.raises(RuntimeError, match="it was neither handed in nor open"):
        end(ctx, "guild_order", other)


def test_an_end_that_cannot_undo_keeps_the_throwaways_signed_in(tmp_path, retired):
    ctx = make(World(), tmp_path)
    refs = run(S.run_phase("leave", {"piece": "agent_authorized", "word": WORD}, ctx=ctx))["refs"]
    ctx.store.drop("agents", refs["payer"])             # the payer cannot sign in: its token cannot be taken back
    with pytest.raises(RuntimeError, match="the token tok_1"):
        end(ctx, "agent_authorized", refs)
    assert retired == [] and ctx.store.get("agents", refs["payee"]) and ctx.store.get("tokens", "tok_1")


# -- the phases and their words -------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("phase, payload, said", [
    ("leave", {"piece": "payment_lost", "word": WORD}, "no piece 'payment_lost'"),
    ("leave", {"piece": "guild_order", "word": "run20261228"}, "the run's word: 6 to 24 small letters"),
    ("end", {"piece": "guild_order", "refs": {}}, "the run's word"),
    ("meanwhile", {"act": "service_off", "word": WORD}, "no act 'service_off'"),
    ("meanwhile", {"act": "payment_pressed", "refs": {}}, "a leave, a meanwhile act and an end need the run's word"),
    ("sleepwalk", {}, "no phase 'sleepwalk'"),
])
def test_a_phase_piece_or_act_it_does_not_know_is_refused(tmp_path, phase, payload, said):
    with pytest.raises(Exception) as e:         # any other exception fails at the assertion, with what it was
        run(S.run_phase(phase, payload, ctx=make(World(), tmp_path)))
    assert isinstance(e.value, ValueError) and said in str(e.value), repr(e.value)


def test_a_release_is_read_from_the_cards_software_version():
    assert S.release_of({"software_version": "v0690-cut3"}) == 690
    assert S.release_of({"x": {"software_version": "0691"}}) == 691
    assert S.release_of({"software_version": "pass66-software-version-2026-05-22"}) is None
    assert S.release_of(None) is None


def test_a_notice_sent_again_with_a_newer_date_has_the_same_fingerprint():
    a = {"type_key": "terms", "title": "the terms of 2026-12-28", "body": "read them", "created_at": "2026-12-28T06:00:00"}
    assert S.fingerprint(a) == S.fingerprint({**a, "title": "the terms of 2026-12-30"})
    assert S.fingerprint(a) == S.fingerprint({**a, "created_at": "2026-12-30T07:00:00", "id": 77})
    assert S.fingerprint(a) != S.fingerprint({**a, "body": "something else"}) != S.fingerprint({**a, "type_key": "bond"})


# -- what the stack's table reads -----------------------------------------------------------------------------------------------------
#: the pieces of the short sleep, their good words and today's (the stack's scripts/distribution/treaty_sleep.ROWS pins the same list in
#: its own test: a word changed on one side only turns one of the two red)
TABLE = {"payment_asleep": (("arrived once",), None), "agent_authorized": (("lapsed, the payer has everything",), None),
         "agent_taken_up": (("paid once",), ("went unpaid, only the payer's side was told", "went unpaid, both told")), "guild_order": (("settled",), None),
         "contract_milestone": (("paid once",), None), "notices": (("no notice twice",), ("a notice twice",))}


def test_the_pieces_acts_and_words_are_the_ones_the_stacks_table_reads():
    assert [k for k in S.LEAVE if k not in S.OPERATOR_PIECES] == list(TABLE)
    assert [a for a in S.ACTS if a not in S.OPERATOR_ACTS] == ["payment_pressed", "order_accepted", "milestone_released"]
    words = {S.ARRIVED_ONCE, S.LAPSED, S.PAID_ONCE, S.SETTLED, S.NO_TWICE, S.UNPAID_TOLD, S.UNPAID_PAYER_TOLD, S.TWICE}
    assert words == {w for good, today in TABLE.values() for w in good + (today or ())}, words
    assert all(hasattr(S.Looker, k) for k in TABLE)



# -- lead's points on the acts --------------------------------------------------------------------------------------------------------
def test_every_title_carries_the_runs_word_so_a_second_run_rings_nothing_twice(tmp_path):
    w = World(repaired_28=True)
    ctx = make(w, tmp_path)
    refs = leave_all(ctx)
    assert all(WORD in o["title"] for o in w.orders.values()) and all(WORD in c.get("title", WORD) for c in w.contracts.values())
    through_the_sleep(w, ctx, refs)                     # the acceptance while B slept rings B's person with its title at the waking
    assert any(x["type_key"] == "guild.order_accepted" and WORD in x["body"] for x in w.bells["B"]), w.bells["B"]

    def second_run(word):
        w2 = w
        w2.now, w2.asleep = LEFT_AT, False
        c2 = make(w2, tmp_path / word)
        c2.word = word
        r2 = {p: run(S.run_phase("leave", {"piece": p, "word": word}, ctx=c2))["refs"] for p in ("guild_order", "notices")}
        through_the_sleep(w2, c2, r2, acts=("order_accepted",))
        return look(w2, c2, r2, [])["rows"]["notices"]
    row = second_run("amberwren")
    assert row.get("word_a") == S.NO_TWICE, row
    row = second_run(WORD)                              # the same word again: the acceptance notice equals the first run's
    assert row.get("word_a") == S.TWICE and "type_key guild.order_accepted" in row.get("detail", ""), row


@pytest.mark.parametrize("off_for, once", [(40, True), (3600, False)])
def test_through_but_not_once_is_watched_again_until_its_limit(tmp_path, off_for, once):
    w = World(repaired_28=True, delta_off_until=T0 + timedelta(seconds=off_for))
    row = rows_after(w, tmp_path)[0]["rows"]["guild_order"]
    assert row.get("once") is once and row.get("word_a") == row.get("word_b") == S.SETTLED, row
    assert row.get("through_at") == S.iso(T0), row      # it came through at once; only the ledger was off for a while


def test_a_piece_due_after_the_doors_is_watched_from_its_due_time(tmp_path):
    w = World(left_at=T0 - timedelta(minutes=10))       # authorized 10 minutes before the doors, for 30: due 20 minutes after them
    ctx = make(w, tmp_path)
    refs = {"agent_authorized": run(S.run_phase("leave", {"piece": "agent_authorized", "word": WORD}, ctx=ctx))["refs"]}
    record = through_the_sleep(w, ctx, refs, acts=())
    row = look(w, ctx, refs, record)["rows"]["agent_authorized"]
    due = S.parse_ts(refs["agent_authorized"]["expires_at"])
    assert due > T0 + timedelta(minutes=19) and row.get("due_at") == S.iso(due), row
    assert row.get("word_a") == S.LAPSED and S.parse_ts(row.get("through_at")) - due < timedelta(seconds=S.STEP_S + 1), row


def test_b_says_settled_from_its_own_list_and_a_from_the_orders_own_time(tmp_path):
    out, refs, _ = rows_after(World(repaired_28=True), tmp_path)
    row = out["rows"]["guild_order"]
    assert row.get("word_b") == S.SETTLED and row.get("own_at") == S.iso(T0), row
    row = rows_after(World("b_list_silent", repaired_28=True), tmp_path / "silent")[0]["rows"]["guild_order"]
    assert row.get("word_a") == S.SETTLED and row.get("word_b", "").startswith("B's list reads awarded"), row
