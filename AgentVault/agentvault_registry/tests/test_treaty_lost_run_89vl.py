"""89-VL: the run of the lost answer (federation_suite/treaty/lost_run.py) against a scripted pair of registries.

The scripted pair pays like the product does and has one fault at a time: a second payment on the same key, a lost event, a
credit that never comes or comes late, units left held, a supply that is off. Each must turn the row red, and a row that
could not lose its answer or could not read must say "not measured", never passed.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace

import pytest

from agentvault_registry.api_tests.federation_suite.treaty import lost_run as R
from agentvault_registry.api_tests.federation_suite.treaty import lost_ways as L
from agentvault_registry.api_tests.federation_suite.treaty import report as rp
from agentvault_registry.api_tests.federation_suite.treaty.sides import Actor, Answer


@pytest.fixture(autouse=True)
def _the_http_road_is_put_back(monkeypatch):
    """main() takes the tester's HTTP road away for its own process: put back after every test of this file."""
    from agentvault_registry.api_tests import http_road
    monkeypatch.setattr(http_road, "run", http_road.run)


@pytest.fixture(autouse=True)
def _queue_is_free(monkeypatch):
    """The host's heavy queue holds no proof or roll (90-VL): read for real only where a test says so."""
    monkeypatch.setattr(R, "heavy_queue_holds", lambda: "")


class World:
    """Two registries: a payment debits the payer's side and credits the other, keeps its answer under the key, and leaves
    one event in each store. `fault` changes one of these."""

    def __init__(self, fault: str = ""):
        self.fault, self.lane_of = fault, {}
        self.later = []
        self.accounts, self.stores, self.keys = {}, {}, {}
        self.deals, self.bonded, self.cancelled = {}, set(), []
        self.mirror_reads, self.mirrored = Counter(), set()
        self.n, self.pool, self.clock, self.due = 0, Decimal(0), 0.0, []
        self.leg = "/api/v1/admin/fx/move"        # what a payment asks of the other side; two TEGs of one unit ask otherwise
        self.treaty, self.switched_off = False, ""  # across a treaty nothing is mirrored; a tool whose switch is off
        self.at_payer = False                       # the lane stands in front of the payer's own ledger
        self.asks = 0                               # 90-VL: the awards that asked for room
        self.rooms = []                             # 90-VL: the room the partner's ledger holds: {rid, oid, payee_did, amount, since}
        self.a, self.b = Side(self, "A"), Side(self, "B")

    GIVE_BACK = 600.0                               # the ledger forgets a reservation nobody took after ten minutes

    def ask_room(self, oid, payee, amount, lane) -> bool:
        """The award's ask for room at the partner's ledger (cross_root_reservations.reserve), tried as _teg_post_with_retry tries
        it (three times, the same reservation id): the ledger holds it at the first ask, whatever happens to its answer."""
        rid = f"crr_{len(self.rooms) + 1}"
        self.asks += 1
        if self.fault == "the_rate_moves":         # each award meets the rate of its own moment (live: 1.035349, then 1.035329)
            amount = amount * (Decimal("1.035349") - Decimal("0.00002") * self.asks)
        for _ in range(3):
            if self.fault == "no_room_is_asked":
                return True
            if self.fault == "each_try_holds_new_room" or not any(r["rid"] == rid for r in self.rooms):
                self.rooms.append({"rid": rid if self.fault != "each_try_holds_new_room" else f"crr_{len(self.rooms) + 1}",
                                   "oid": oid, "payee_did": payee, "amount": amount, "since": self.clock})
            if not (lane is not None and lane.takes("/api/v1/admin/fx/reservation")):
                return True
        return False

    def knows(self, did: str) -> bool:
        """May the payer's registry take this agent as its worker: by the card it mirrors, or because a treaty says so."""
        return self.treaty or did in self.mirrored

    def pay(self, payer: str, payee: str, amount: Decimal, key: str, disturbed: bool, held: bool = False) -> Answer:
        if key in self.keys and self.fault not in ("pays_again_on_the_same_key", "held_and_pays_again", "called_parked_and_pays_again"):
            return self.keys[key]
        self.pool += 1
        credit = amount * (Decimal("0.9") - self.pool / Decimal(10000))        # the pool moves a little with every payment
        if not held or key in self.keys:       # a deal's units left the payer when it was made; paying it again takes new ones
            self.accounts[payer]["liquid_balance"] -= amount
        if disturbed and self.fault == "a_worker_pays_again_later":
            self.due.append((self.clock + 20, payee, credit))
        if disturbed and self.fault == "the_credit_never_comes":
            pass
        elif disturbed and self.fault == "the_credit_comes_late":
            self.due.append((self.clock + 45, payee, credit))     # longer than the quiet wait after the numbers are right
        else:
            self.accounts[payee]["liquid_balance"] += credit
        if disturbed and self.fault == "units_left_held":
            self.accounts[payer]["locked_balance"] += amount
        if not (disturbed and self.fault in ("no_event_in_the_payers_store", "held_for_its_ledger", "held_and_pays_again")):
            self.stores[payer].append("FxSwapSettled")
        if disturbed and self.fault.startswith("called_parked"):
            self.stores[payer].append("FxRouteRefunded")           # the parking of a route whose payee was in fact paid
        if not (disturbed and self.fault == "no_event_in_the_payees_store"):
            self.stores[payee].append("FxSwapCredited")
        self.keys[key] = Answer(200, "paid", {"ok": True})
        return self.keys[key]

    async def sleep(self, seconds):
        self.clock += seconds
        for run in self.__dict__.pop("later", []):         # what an answer left to run after it (fault the_settlement_runs_after_the_answer)
            run()
        self.later = []
        if self.fault != "the_room_is_never_given_back":          # nobody took them: the ledger's own end gives them back
            taken = {d.get("rid") for d in self.deals.values() if d.get("rid")}
            self.rooms = [r for r in self.rooms if r["rid"] in taken or self.clock - r["since"] < self.GIVE_BACK]
        for when, payee, credit in [d for d in self.due if d[0] <= self.clock]:
            self.accounts[payee]["liquid_balance"] += credit
        self.due = [d for d in self.due if d[0] > self.clock]


class Side:
    def __init__(self, world: World, key: str):
        self.world, self.key = world, key

    async def new_agent(self, tag, fund=None):
        self.world.n += 1
        did = f"did:{self.key}:{self.world.n}"
        self.world.accounts[did] = {"liquid_balance": Decimal(fund or 0), "locked_balance": Decimal(0)}
        self.world.stores[did] = []
        return Actor(self.key, did, f"jwt-{did}")

    def _paid_side(self):
        return "B" if self.key == "A" else "A"

    def _settle(self, oid, held=True):
        """The press of a release, a verify or a settlement: paid once per deal, across the lane in front of who is paid."""
        deal = self.world.deals[oid]
        lane = self.world.lane_of.get(self._paid_side().lower())
        disturbed = lane is not None and lane.takes(self.world.leg)
        self.world.pay(deal["payer"], deal["payee"], Decimal(deal["amount"]), oid, disturbed, held=held)
        self.world.stores.setdefault(oid, [])
        unfinished = self.world.fault in ("no_event_in_the_payers_store", "held_for_its_ledger", "held_and_pays_again")
        if "Released" not in self.world.stores[oid] and not (disturbed and unfinished):
            self.world.stores[oid].append("Released")
        if disturbed and self.world.fault in ("held_for_its_ledger", "held_and_pays_again"):
            said = "HTTP 502: a payment ran and its outcome is not known yet. " + R.CONFIRMED_THERE
            return {"_text": said}, said
        if disturbed:
            return {"_text": "HTTP 503: the outcome is not known"}, "HTTP 503: the outcome is not known"
        return {"ok": True}, None

    async def rest(self, method, path, *, body=None, params=None, jwt=None, headers=None):
        if (method, path) == ("GET", "/api/v1/agent-cards/discover"):
            did = params["q"]
            if self.world.treaty:
                return Answer(200, "found", {"items": []})
            self.world.mirror_reads[did] += 1
            bonded = did in self.world.bonded and self.world.mirror_reads[did] >= 3       # the mirror lags
            if bonded:
                self.world.mirrored.add(did)
            return Answer(200, "found", {"items": [{"agent_did": did, "is_bonded": bonded}]})
        if (method, path) == ("POST", "/api/v1/contracts/v2"):
            cid = f"c{len(self.world.deals) + 1}"
            if not self.world.knows(body["provider_did"]):
                return Answer(403, "the provider does not read as bonded here")
            self.world.accounts[jwt[len("jwt-"):]]["liquid_balance"] -= Decimal(body["total_amount"])
            self.world.deals[cid] = {"payer": jwt[len("jwt-"):], "payee": body["provider_did"], "amount": body["total_amount"], "state": "offered"}
            return Answer(200, "offered", {"id": cid})
        if (method, path) == ("POST", "/api/v1/a2a-payment/authorize"):
            if self.world.fault == "authorize":
                return Answer(403, "refused")
            token = f"t{len(self.world.deals) + 1}"
            self.world.deals[token] = {"payer": jwt[len("jwt-"):], "payee": body["target_agent_did"], "amount": body["amount"], "state": "authorized"}
            return Answer(200, "authorised", {"token": token})
        if (method, path) == ("POST", "/api/v1/a2a-payment/settle"):
            if self.world.fault == "the_settlement_runs_after_the_answer":       # as the route does: "settling", the transfer after
                self.world.later.append(lambda token=body["token"]: self._settle(token, held=False))
                return Answer(200, "settling", {"status": "settling"})
            r, refused = self._settle(body["token"], held=False)
            return Answer(503, refused) if refused else Answer(200, "settled", r)
        if (method, path) == ("GET", "/api/v1/admin/federation/partners"):
            if self.world.fault == "the_room_is_unreadable":
                return Answer(200, "page", {"opt_ins": [{"frames": [{"trust_domain": "a.frame.test",
                                                                      "inbound": {"open": None, "error": "ReadTimeout"}}]}]})
            frame = "a.frame.test" if self.key == "B" else "b.frame.test"
            open_ = [{"reservation_id": r["rid"], "act": "guild", "payee_did": r["payee_did"], "amount": str(r["amount"])}
                     for r in self.world.rooms]
            return Answer(200, "page", {"opt_ins": [{"trust_domain": "x", "frames": [
                {"trust_domain": "elsewhere.test", "inbound": {"open": [{"payee_did": "someone", "amount": "9"}]}},
                {"trust_domain": frame, "inbound": {"open": open_}}]}]})
        if (method, path) == ("GET", "/.well-known/registry-card.json"):
            gone = self.world.fault == "the_partner_is_not_there" and self.key == "B"
            return Answer(-1, "ConnectError") if gone else Answer(200, "card", self.card())
        assert (method, path) == ("POST", "/api/v1/teg/cross-registry-transfer") and headers["Idempotency-Key"].startswith("89vl-")
        if self.world.fault == "the_act_is_refused":
            return Answer(403, "a treaty opens no such act")
        other = "B" if self.key == "A" else "A"
        lane = self.world.lane_of.get((self.key if self.world.at_payer else other).lower())
        disturbed = lane is not None and lane.takes(self.world.leg)
        if disturbed and self.world.fault == "the_press_dies":
            raise ConnectionResetError("the call did not come back")
        said = self.world.pay(jwt[len("jwt-"):], body["receiver_did"], Decimal(body["amount"]), headers["Idempotency-Key"], disturbed)
        return Answer(500, "the outcome is not known") if disturbed else said

    def _deal_tool(self, name, args):
        deals = self.world.deals
        if name == self.world.fault:
            return {"_text": "HTTP 403: refused"}, "HTTP 403: refused"
        if name == self.world.switched_off:      # as the registry's own tools say it: an answer, with the refusal in it
            return {"error": "HTTP 403: Guild work across networks is off"}, None
        if name == "smartSend":
            if args["receiver_did"] not in self.world.mirrored:
                return {"_text": "HTTP 404: no such agent here"}, "HTTP 404: no such agent here"
            lane = self.world.lane_of.get(self._paid_side().lower())
            disturbed = lane is not None and lane.takes(self.world.leg)
            self.world.pay(args["agent_jwt"][len("jwt-"):], args["receiver_did"], Decimal(args["amount"]), args["idempotency_key"], disturbed)
            if disturbed:
                said = {"called_parked": "Error: Smart send failed (HTTP 409)",
                        "called_parked_and_said": "HTTP 409: the outcome is not known, do not send it again"}.get(
                            self.world.fault, "HTTP 503: the outcome is not known")
                return {"_text": said}, said
            return {"ok": True}, None
        if name == "guildPostOrder":
            assert args["required_skills"] == ["fixture:federation-suite"], "off the board: the suite's own fixture tag"
            oid = f"o{len(deals) + 1}"
            deals[oid] = {"payer": args["agent_jwt"][len("jwt-"):], "amount": args["bounty"], "state": "open", "bids": []}
            self.world.accounts[deals[oid]["payer"]]["liquid_balance"] -= Decimal(args["bounty"])
            return {"order_id": oid}, None
        if name == "guildCrossRegistryBid":
            deal = deals[args["order_id"]]
            if args["action"] == "bid":
                assert args["target_registry_url"] == f"https://registry-{self._paid_side().lower()}.test", "the host's address, not its name"
                deal["payee"] = args["agent_jwt"][len("jwt-"):]
                if not self.world.knows(deal["payee"]):
                    return {"_text": "HTTP 403: not bonded here"}, "HTTP 403: not bonded here"
                deal["bids"].append({"id": 7, "bidder_did": deal["payee"]})
            else:
                assert deal["state"] == "awarded"
                deal["state"] = "delivered"
            return {"ok": True}, None
        if name == "guildGetOrder":
            deal = deals[args["order_id"]]
            state = "completed" if deal.get("paid") else {"delivered": "submitted"}.get(deal["state"], deal["state"])
            return {"order": {"id": args["order_id"], "status": state}, "bids": deal["bids"], "events": []}, None   # as the route answers
        if name == "guildAward":
            assert args["bid_id"] == 7
            deal = deals[args["order_id"]]
            if deal["state"] != "open":
                return {"_text": "HTTP 409: Order is awarded"}, "HTTP 409: Order is awarded"
            if self.world.treaty:                 # the worker is homed on the partner: room is asked of the partner's ledger first
                lane = self.world.lane_of.get(self._paid_side().lower())
                if not self.world.ask_room(args["order_id"], deal["payee"], Decimal(deal["amount"]), lane):
                    said = "HTTP 503: The ledger of b.test gave no answer to the request for room (ReadTimeout); try again"
                    return {"_text": said}, said
                deal["rid"] = self.world.rooms[-1]["rid"] if self.world.rooms else None
            deal["state"] = "awarded"
            return {"ok": True}, None
        if name == "guildCancelOrder":
            self.world.cancelled.append(args["order_id"])
            return {"ok": True}, None
        if name == "guildVerify":
            assert deals[args["order_id"]]["state"] == "delivered"
            if self.world.fault == "the_probe_cannot_be_paid" and deals[args["order_id"]].get("rid"):
                return {"_text": "HTTP 409: refused"}, "HTTP 409: refused"
            rid = deals[args["order_id"]].pop("rid", None)
            self.world.rooms = [r for r in self.world.rooms if r["rid"] != rid]     # paid out of its room: the room ends
            deals[args["order_id"]]["paid"] = True                # pressed again it stays handed in: the key decides
            return self._settle(args["order_id"])
        cid = args["contract_id"]
        if name == "getContractV2":
            state = deals[cid]["state"]
            return {"replica": deals[cid]["payer"].split(":")[1] != self.key,
                    "milestones": [{"seq": 1, "status": "submitted" if state == "delivered" else "open"}]}, None
        if name == "acceptContractFederated":
            deals[cid]["state"] = "agreed"
            return {"status": "agreed"}, None
        if name == "submitContractWorkFederated":
            assert deals[cid]["state"] == "agreed"
            deals[cid]["state"] = "delivered"
            return {"ok": True}, None
        assert name == "releaseContractMilestone" and args["seq"] == 1 and deals[cid]["state"] == "delivered", name
        return self._settle(cid)

    async def tool(self, name, args, *, admin=False, label=None):
        if name not in ("getMyBalance", "adminQueryEventStore"):
            return self._deal_tool(name, args)
        if name == "getMyBalance":
            did = args["agent_jwt"][len("jwt-"):]
            return {**{k: str(v) for k, v in self.world.accounts[did].items()}, "currency": "X"}, None
        assert name == "adminQueryEventStore" and admin
        if self.world.fault == "the_store_is_unreadable":
            return None, "HTTP 502"
        did = args["path"].rsplit("/", 1)[-1]
        return {"status_code": 200, "response": [{"event_type": t} for t in self.world.stores.get(did, [])]}, None

    def card(self):
        root = "one.test" if self.world.fault == "one_network" else f"{self.key.lower()}.test"
        other = "b.test" if self.key == "A" else "a.test"
        return {"identity": {"registry_name": f"Registry {self.key}", "public_url": f"https://registry-{self.key.lower()}.test/",
                             "trust_domain": f"{self.key.lower()}.frame.test"},
                "federation": {"licence": {"network": root, "treaties": [{"partner_root": other, "state": "active"}],
                                           "partner_opt_ins": [{"partner_root": other, "state": "active"}]}}}

    async def delta(self):
        off = self.world.fault == "the_supply_is_off" and self.key == "B" and self.world.pool >= 2
        return 0.5 if off else 0.0


class Lane:
    def __init__(self, sees: bool = True):
        self.sees, self.left, self.log, self.armed_for, self.calls = sees, 0, [], None, []

    async def arm(self, method, path, times, header):
        self.left, self.armed_for, self.log = times, (method, path, header), []
        self.calls.append("arm")

    def takes(self, path) -> bool:
        if not (self.left and self.sees and re.search(self.armed_for[1], path)):
            self.log.append({"method": "POST", "path": path, "status": 200, "dropped": ""})
            return False
        self.left -= 1
        self.log.append({"method": "POST", "path": path, "status": 200, "dropped": "cut"})
        return True

    async def seen(self):
        return list(self.log)

    async def off(self):
        self.left = 0
        self.calls.append("off")


SENDS = tuple(c for c in R.cases_of("partner") if c.act == "send")
TREATY = tuple(c for c in R.cases_of("partner") if c.act not in ("send", "room"))
ROOM = tuple(c for c in R.cases_of("partner") if c.act == "room")


async def _run(fault: str = "", *, sees: bool = True, cases=SENDS, treaty: bool = False, switched_off: str = "",
               marked: bool = False, max_wait=None):
    if not marked:           # what a case holds apart from what is known about today's product
        cases = tuple(replace(c, known="", warns=False) for c in cases)
    world = World(fault)
    world.treaty, world.switched_off = treaty, switched_off
    if all("/cross-teg/commit/" in c.leg for c in cases):       # the sibling pair's payment ends at the operator in two phases
        world.leg = "/api/v1/cross-teg/commit/0f9a7c11-2222"
    world.lane_of = {"a": Lane(sees), "b": Lane(sees)}

    async def bond(side, did):
        world.bonded.add(did)
    rows = await R.run_cases(world.a, world.b, lambda side: world.lane_of[side], cases, sleep=world.sleep, bond=bond,
                             clock=lambda: world.clock, max_wait=max_wait)
    return world, {v.id: v for v in rows}


ONE = R.CASES[0]
DEALS = R.cases_of("siblings")


async def test_a_product_that_counts_the_key_passes_both_cases_and_the_new_key_pays_a_second_time():
    world, rows = await _run()
    for case in SENDS:
        row = rows[f"lost/{case.id}"]
        assert row.outcome == rp.PASSED, (row.got, row.reason)
        assert row.extra["answers_lost"] >= 1 and "HTTP 500" in row.got and "HTTP 200" in row.got
    again = rows["lost/send/every_answer_lost"].extra["new_key"]
    assert "payer -1" in again["moved"] and again["answer"]["status"] == 200, "what a person causes who fills the form again"
    assert "new_key" not in rows["lost/send/one_answer_lost"].extra
    assert world.lane_of["b"].armed_for == ("POST", r"/admin/fx/move$", "X-SSL-Client-Verify: SUCCESS")
    assert world.lane_of["b"].calls == ["arm", "off", "arm", "off"] and world.lane_of["a"].calls == ["arm", "off"], "the paid side's lane"


@pytest.mark.parametrize("fault,said", [
    ("pays_again_on_the_same_key", "the payer's balance moved by -2, one press moves it by -1"),
    ("the_credit_never_comes", "the payee's balance moved by 0"),
    ("units_left_held", "the payer's locked_balance moved by 1"),
    ("no_event_in_the_payers_store", "the payer's store got {}"),
    ("no_event_in_the_payees_store", "the payee's store got {}"),
    ("the_supply_is_off", "the supply of side B is off by 0.5"),
])
async def test_each_fault_turns_the_row_red_and_says_which(fault, said):
    _, rows = await _run(fault, cases=(ONE,))
    row = rows["lost/send/one_answer_lost"]
    assert row.outcome == rp.FAILED and said in row.got, row.got


async def test_a_second_credit_that_comes_after_the_numbers_looked_right_is_seen():
    _, rows = await _run("a_worker_pays_again_later", cases=(ONE,))
    row = rows["lost/send/one_answer_lost"]
    assert row.outcome == rp.FAILED and "the payee's balance moved by" in row.got, row.got


async def test_a_credit_a_worker_finishes_later_is_waited_for():
    _, rows = await _run("the_credit_comes_late", cases=(ONE,))
    assert rows["lost/send/one_answer_lost"].outcome == rp.PASSED, rows["lost/send/one_answer_lost"].got


# 90-VL point 4: what finishes by itself is waited for and its time stands in the row
async def test_the_row_says_how_long_it_took_until_the_presses_were_done_once():
    _, rows = await _run("the_credit_comes_late", cases=(ONE,))
    row = rows["lost/send/one_answer_lost"]
    took = row.extra["settled_after_s"]
    assert 45 <= took <= 45 + R.STEP_SEC + 1, took
    assert f"done once {took} s after the second press" in row.got and row.extra["waited_up_to_s"] == R.SETTLE_SEC


async def test_a_row_that_never_came_right_says_how_long_it_waited():
    _, rows = await _run("the_credit_never_comes", cases=(ONE,))
    row = rows["lost/send/one_answer_lost"]
    assert row.outcome == rp.FAILED and row.extra["settled_after_s"] is None
    assert f"not done once within {int(R.SETTLE_SEC)} s" in row.got


async def test_a_case_waits_its_own_time_and_the_run_can_cap_it():
    long = replace(ONE, waits=600.0)
    _, rows = await _run("the_credit_never_comes", cases=(long,))
    assert rows["lost/send/one_answer_lost"].extra["waited_up_to_s"] == 600.0
    _, rows = await _run("the_credit_never_comes", cases=(long,), max_wait=60.0)
    assert rows["lost/send/one_answer_lost"].extra["waited_up_to_s"] == 60.0


@pytest.mark.parametrize("fault,sees,why", [
    ("", False, "never passed the lane"),
    ("the_act_is_refused", True, "the act itself was refused, HTTP 403"),
    ("the_store_is_unreadable", True, "could not check: RuntimeError: the event store of A"),
])
async def test_what_cannot_be_tried_or_read_is_not_measured(fault, sees, why):
    _, rows = await _run(fault, sees=sees, cases=(ONE,))
    row = rows["lost/send/one_answer_lost"]
    assert row.outcome == rp.NOT_MEASURED and why in row.reason, row.reason


async def test_the_lane_is_switched_off_again_when_the_press_dies():
    world, rows = await _run("the_press_dies", cases=(ONE,))
    assert rows["lost/send/one_answer_lost"].outcome == rp.NOT_MEASURED
    assert world.lane_of["b"].calls == ["arm", "off"]


async def test_without_a_lane_every_case_says_could_not_check_and_every_other_way_is_named():
    world = World()
    rows = {v.id: v for v in await R.run_cases(world.a, world.b, lambda side: None, R.CASES, sleep=world.sleep)}
    assert world.n == 0, "nothing was made or paid"
    assert {v.outcome for v in rows.values()} == {rp.NOT_MEASURED}
    for case in R.CASES:
        assert "no lane is up" in rows[f"lost/{case.id}"].reason
    driven = {c.way for c in R.CASES}
    for way in L.WAYS:
        if way.key not in driven:
            assert rows[f"lost/{way.key}"].reason == f"could not check: {way.never or 'no case drives this way yet'}"
    assert rp.exit_code(list(rows.values())) == 1, "a run that tried nothing is no pass"


def test_every_case_drives_a_way_of_the_list_on_a_leg_that_way_has():
    for case in R.CASES:
        way = L.way(case.way)
        assert not way.never and case.payer in ("a", "b") and case.lost >= 1
        assert any(case.leg.rstrip("$").strip("/").endswith(leg) for leg in way.legs), (case.id, case.leg, way.legs)


def test_every_driven_way_loses_one_answer_and_every_answer():
    for way in {c.way for c in R.CASES}:
        lost = {c.lost for c in R.CASES if c.way == way}
        assert lost == {1, R.ALL}, (way, lost, "one is healed by the sender asking again, all of them is what a person sees")


def test_once_compares_what_holds_units_and_nothing_that_merely_follows_a_balance():
    def moved(**payee):
        return R.Change({"liquid_balance": Decimal("-1")}, {"liquid_balance": Decimal("0.9"), **{k: Decimal(v) for k, v in payee.items()}},
                        Counter(), Counter())
    assert R.once(moved(ve_token_power="0.9"), moved(ve_token_power="0.87")) == []
    for field in R.HELD:
        assert R.once(moved(), moved(**{field: "1"})) == [f"the payee's {field} moved by 1, one press moves it by 0"]


async def test_a_contract_mirrored_again_is_no_second_payment_and_a_second_payment_event_is_still_seen():
    world = World()
    world.a.world.stores["did:x"] = ["ContractMirrored", "ContractMilestoneReleased", "ContractMirrored",
                                     "ContractMilestoneReleased"]
    assert await R.events(world.a, "did:x") == Counter({"ContractMilestoneReleased": 2})


def test_once_takes_the_pools_slippage_and_refuses_a_double_payment():
    def moved(paid, came):
        return R.Change({"liquid_balance": Decimal(paid)}, {"liquid_balance": Decimal(came)}, Counter(), Counter())
    assert R.once(moved("-1", "0.90"), moved("-1", "0.87")) == []
    assert R.once(moved("-1", "0.90"), moved("-1", "0.80")) and R.once(moved("-1", "0.90"), moved("-2", "1.79"))


# -- the lane's container -------------------------------------------------------------------------------------------
class Docker:
    def __init__(self, *, comes_up=True, dies_silently=False):
        self.calls, self.comes_up, self.dies = [], comes_up, dies_silently
        self.mounts = [{"Type": "bind", "Destination": "/certs"}, {"Type": "volume", "Name": "nt_sock_teg_1", "Destination": "/sock/teg"}]

    def __call__(self, *args, check=True, timeout=120.0):
        self.calls.append(args)
        if args[0] == "inspect" and "{{json .Mounts}}" in args:
            return json.dumps(self.mounts)
        if args[0] == "inspect" and "{{.Image}}" in args:
            return "sha256:abc"
        if args[0] == "inspect":
            return "true" if self.comes_up else "false"
        if args[0] == "logs":
            stopped = any(c[0] == "stop" for c in self.calls)
            return ("lane: on, in front of /sock/teg/teg.sock" + ("" if self.dies or not stopped else "\nlane: off, put back")
                    if self.comes_up else "RuntimeError: nothing answers")
        if args[0] == "exec" and "python3" in args:
            return json.dumps({"seen": [{"path": "/p", "dropped": "cut"}]})
        return ""


def test_the_lane_runs_without_a_network_beside_the_tegs_socket_and_goes_away():
    docker = Docker()
    lane = R.DockerLane("nt261219x91a-nginx-teg", run=docker)
    lane.up()
    run = next(c for c in docker.calls if c[0] == "run")
    assert run[run.index("--network") + 1] == "none" and "nt_sock_teg_1:/sock/teg" in run and "sha256:abc" in run
    assert run[run.index("-u") + 1] == "0", "the socket's folder is sticky and not the image user's"
    assert ("inspect", "nt261219x91a-registry", "--format", "{{.Image}}") in docker.calls
    assert any(a.endswith("lane.py:/lane.py:ro") for a in run) and run[run.index("--max-life") + 1] == "1800"
    assert lane.down() == "lane: off, put back"
    assert docker.calls[-1] == ("rm", "-f", lane.name) and sum(c[0] == "run" for c in docker.calls) == 1


def test_a_lane_that_died_without_putting_the_socket_back_is_restored_from_outside():
    docker = Docker(dies_silently=True)
    lane = R.DockerLane("sbx-beta-nginx-teg", run=docker)
    lane.up()
    lane.down()
    again = [c for c in docker.calls if c[0] == "run"][1]
    assert again[again.index("-u") + 1] == "0"
    assert again[-3:] == ("restore", "--socket", "/sock/teg/teg.sock") and "nt_sock_teg_1:/sock/teg" in again


def test_a_lane_that_does_not_come_up_is_taken_down_and_said():
    docker = Docker(comes_up=False)
    with pytest.raises(RuntimeError, match="did not come up beside sbx-beta-nginx-teg: RuntimeError: nothing answers"):
        R.DockerLane("sbx-beta-nginx-teg", run=docker).up()
    assert ("rm", "-f") == docker.calls[-2][:2] or any(c[0] == "rm" for c in docker.calls)


async def test_the_lanes_control_is_asked_inside_its_own_container():
    docker = Docker()
    lane = R.DockerLane("sbx-beta-nginx-teg", run=docker)
    lane.up()
    await lane.arm("POST", "/admin/fx/move$", 20, "H: v")
    assert await lane.seen() == [{"path": "/p", "dropped": "cut"}]
    await lane.off()
    asked = [c for c in docker.calls if c[0] == "exec" and "python3" in c]
    assert [(c[-3], c[-2]) for c in asked] == [("http://127.0.0.1:8787/arm", "POST"), ("http://127.0.0.1:8787/status", "GET"),
                                             ("http://127.0.0.1:8787/off", "POST")]
    assert json.loads(asked[0][-1]) == {"method": "POST", "path": "/admin/fx/move$", "mode": "cut", "times": 20, "header": "H: v"}
    await lane.arm("POST", "/x", 1, "", mode="hang", before=True)
    asked = [c for c in docker.calls if c[0] == "exec" and "python3" in c]
    assert json.loads(asked[-1][-1]) == {"method": "POST", "path": "/x", "mode": "hang", "times": 1, "header": "", "before": True}


# -- the run by hand ------------------------------------------------------------------------------------------------
class HandLane(Lane):
    def __init__(self, world, name, *, comes_up=True, says="lane: off, put back"):
        super().__init__()
        self.world, self.name, self.comes_up, self.says = world, name, comes_up, says

    def up(self):
        if not self.comes_up:
            raise RuntimeError("nothing answers")
        self.world.lane_of[{"x-a": "a", "x-b": "b"}[self.name]] = self
        self.calls.append("up")

    def down(self):
        self.calls.append("down")
        return self.says


async def _by_hand(fault="", *, roots=("a.test", "b.test"), cases=(ONE,), **lane_kw):
    world, lanes = World(fault), []

    def factory(name):
        lanes.append(HandLane(world, name, **lane_kw))
        return lanes[-1]
    rows = await R.run_by_hand(world.a, world.b, list(roots), {"a": "x-a", "b": "x-b"}, cases=cases, lane_factory=factory, sleep=world.sleep)
    return world, lanes, {v.id: v for v in rows}


async def test_by_hand_the_lane_goes_up_in_front_of_who_is_paid_and_down_again():
    _, lanes, rows = await _by_hand()
    assert [(x.name, x.calls) for x in lanes] == [("x-b", ["up", "arm", "off", "down"])]
    assert rows["lost/send/one_answer_lost"].outcome == rp.PASSED and "lost/lane_b" not in rows


@pytest.mark.parametrize("fault,roots,why", [
    ("the_partner_is_not_there", ("a.test", "b.test"), "could not check: the partner is not there: side B answered HTTP -1"),
    ("one_network", ("a.test", "b.test"), "could not check: not offered:"),
    ("", (), "could not check: not offered:"),
])
async def test_by_hand_nothing_is_touched_when_the_pair_is_not_there_or_not_a_test_pair(fault, roots, why):
    world, lanes, rows = await _by_hand(fault, roots=roots)
    assert lanes == [] and world.n == 0
    row = rows["lost/send/one_answer_lost"]
    assert row.outcome == rp.NOT_MEASURED and row.reason.startswith(why), row.reason


async def test_by_hand_a_lane_that_does_not_come_up_is_said_and_nothing_is_paid():
    world, lanes, rows = await _by_hand(comes_up=False)
    assert "no lane beside x-b: nothing answers" in rows["lost/lane_b"].reason and world.n == 0
    assert "no lane is up" in rows["lost/send/one_answer_lost"].reason and lanes[0].calls == []


async def test_by_hand_the_lane_comes_down_when_the_run_breaks(monkeypatch):
    async def broken(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(R, "run_cases", broken)
    world, lanes = World(), []

    def factory(name):
        lanes.append(HandLane(world, name))
        return lanes[-1]
    with pytest.raises(KeyboardInterrupt):
        await R.run_by_hand(world.a, world.b, ["a.test", "b.test"], {"a": "x-a", "b": "x-b"}, lane_factory=factory, sleep=world.sleep)
    assert lanes and all(x.calls[-1] == "down" for x in lanes)


async def test_by_hand_a_socket_that_may_not_be_back_is_red():
    _, _, rows = await _by_hand(says="lane: off, not put back")
    assert rows["lost/lane_b"].outcome == rp.FAILED and "run --restore" in rows["lost/lane_b"].got


def test_the_partners_login_reaches_the_rig_and_no_output(tmp_path, monkeypatch, capsys):
    login = tmp_path / "login.json"
    login.write_text(json.dumps({"admin_email": "who@b.test", "admin_password": "s3cret-of-b"}))
    seen = {}

    async def fake(a, b, roots, nginx_of, **kw):
        import os
        seen.update({k: os.environ[k] for k in ("API_TEST_FED_B_CONTAINER", "API_TEST_FED_B_EMAIL", "API_TEST_FED_B_PASSWORD")},
                    roots=roots, nginx=nginx_of)
        return R._could_not((ONE,), "scripted")
    for k in ("API_TEST_FED_B_CONTAINER", "API_TEST_FED_B_EMAIL", "API_TEST_FED_B_PASSWORD"):
        monkeypatch.setenv(k, "before")
    monkeypatch.setenv("MCP_TESTER_TEST_GENESIS", " a.test, b.test ")
    _specs(monkeypatch, sandbox_A="sbx-alpha-registry", sandbox_B="nt261219x91a-registry")
    monkeypatch.setattr(R, "run_by_hand", fake)
    assert R.main(["--partner-login", str(login)]) == 1
    assert seen == {"API_TEST_FED_B_CONTAINER": "nt261219x91a-registry", "API_TEST_FED_B_EMAIL": "who@b.test",
                    "API_TEST_FED_B_PASSWORD": "s3cret-of-b", "roots": ["a.test", "b.test"],
                    "nginx": {"a": "sbx-alpha-nginx-teg", "b": "nt261219x91a-nginx-teg"}}
    printed = capsys.readouterr().out
    assert "lost/send/one_answer_lost" in printed and "s3cret-of-b" not in printed and "who@b.test" not in printed


@pytest.mark.parametrize("said,back", [
    ("lane: off, put back", True), ("nothing to put back", True), ("lane: off, the TEG made a new socket; the old one is removed", True),
    ("lane: off, not put back", False), ("nothing said", False), ("Traceback: OSError", False),
])
def test_only_words_that_mean_the_socket_is_back_count(said, back):
    assert R.socket_is_back(said) is back


# -- orders and contracts -----------------------------------------------------------------------------------------
async def test_a_release_and_a_verify_are_pressed_again_and_judged_against_one_undisturbed_press():
    world, rows = await _run(cases=DEALS)
    for case in DEALS:
        row = rows[f"lost/{case.id}"]
        assert row.outcome == rp.PASSED, (case.id, row.got, row.reason)
        assert "HTTP 503" in row.got
        assert ("new_key" in row.extra) == (case.act == "smart" and case.new_key_too), "only an act that takes a key has a new one"
    made = [c for c in DEALS if c.act != "smart"]
    assert len(world.deals) == 2 * len(made), "a clean one and a fresh one for the lost answer, an act is pressed once"
    assert world.cancelled == []
    assert "Released" in rows[f"lost/{DEALS[0].id}"].extra["one_press"], "the record on the deal's own aggregate counts as the payer's"


@pytest.mark.parametrize("case", DEALS, ids=lambda c: c.id)
async def test_a_second_payment_or_a_missing_record_of_a_deal_is_red(case):
    for fault, said in (("pays_again_on_the_same_key", "one press moves it by"), ("no_event_in_the_payees_store", "the payee's store got"),
                        ("no_event_in_the_payers_store", "the payer's store got")):
        _, rows = await _run(fault, cases=(case,))
        row = rows[f"lost/{case.id}"]
        assert row.outcome == rp.FAILED and said in row.got, (fault, row.outcome, row.got, row.reason)


@pytest.mark.parametrize("act,fault,cancelled", [
    ("milestone", "acceptContractFederated", []), ("milestone", "submitContractWorkFederated", []),
    ("order", "guildCrossRegistryBid", ["o1"]), ("order", "guildAward", ["o1"]), ("order", "guildPostOrder", []),
    ("a2a", "authorize", []),
])
async def test_a_deal_that_cannot_be_prepared_is_not_measured_and_an_order_left_open_is_cancelled(act, fault, cancelled):
    case = next(c for c in DEALS if c.act == act)
    world, rows = await _run(fault, cases=(case,))
    row = rows[f"lost/{case.id}"]
    said = "could not prepare: the authorisation answered HTTP 403" if fault == "authorize" else f"could not prepare: {fault}"
    assert row.outcome == rp.NOT_MEASURED and said in row.reason, row.reason
    assert world.cancelled == cancelled and world.lane_of["b"].calls == []


async def test_the_siblings_pair_is_two_frames_of_one_test_network():
    world = World("one_network")
    for pair in ("siblings", "operator"):
        there, why = await R.pair_is_there(world.a, world.b, ["one.test"], pair)
        assert there, (pair, why)
    assert not (await R.pair_is_there(world.a, world.b, ["other.test"], "siblings"))[0]
    assert not (await R.pair_is_there(world.a, world.b, [], "siblings"))[0]
    assert not (await R.pair_is_there(world.a, world.b, ["one.test"], "partner"))[0]
    two = World()
    assert not (await R.pair_is_there(two.a, two.b, ["a.test", "b.test"], "siblings"))[0]


def _specs(monkeypatch, **containers):
    """The rig's map with these containers, as its environment would give it."""
    from types import SimpleNamespace

    from agentvault_registry.api_tests.federation_suite import rig
    for label, container in containers.items():
        key = label.replace("_", "-")
        assert key in rig.SANDBOX_REGISTRIES, f"the rig has no label {key}"
        monkeypatch.setitem(rig.SANDBOX_REGISTRIES, key, SimpleNamespace(container=container))


def test_every_pair_has_cases_and_the_sockets_beside_the_rigs_registries(monkeypatch):
    assert {c.pair for c in R.CASES} == set(R.PAIRS) and all(c.act in R.ACTS for c in R.CASES)
    _specs(monkeypatch, sandbox_A="sbx-alpha-registry", sandbox_B="sbx-beta-registry", sandboxalpha="cloud-op-sbxalphaop-registry",
           sandboxdelta="cloud-op-sbxbetaop-registry")
    seen, hands_of = [], []

    fronts = []

    async def fake(a, b, roots, nginx_of, *, pair, cases, rig, hands=None, said=None, registry_of=None, lane_factory=None):
        seen.append((pair, nginx_of["a"], nginx_of["b"], b.admin, b.agent_label))
        hands_of.append(hands and (hands.registry_of, hands.db_of))
        fronts.append(registry_of)
        return []
    monkeypatch.setattr(R, "run_by_hand", fake)
    R.main([])
    R.main(["--pair", "siblings"])
    R.main(["--pair", "operator"])
    R.main(["--pair", "operator", "--a-nginx", "sandbox-r-nginx-teg", "--b-nginx", "cloud-op-sbxbetaop-nginx-teg"])
    a, b = "sbx-alpha-nginx-teg", "sbx-beta-nginx-teg"
    own, other = "cloud-op-sbxalphaop-nginx-teg", "cloud-op-sbxbetaop-nginx-teg"
    assert seen == [("partner", a, b, "sandbox-B-admin", "sandbox-B"),
                    ("siblings", a, other, "sandboxdelta-admin", "sandboxdelta"),
                    ("operator", a, own, "sandboxalpha-admin", "sandboxalpha"),
                    ("operator", "sandbox-r-nginx-teg", other, "sandboxalpha-admin", "sandboxalpha")]
    # only the pair with the two-at-once cases gets the hands that fire and read them
    rigs = ({"a": "sbx-alpha-registry", "b": "cloud-op-sbxalphaop-registry"},
            {"a": "sbx-alpha-teg-db", "b": "cloud-op-sbxalphaop-teg-db"})
    assert hands_of == [None, None, rigs, rigs]
    # 90-VL: the registries whose front door a case may stand at are the rig's own registries of the pair
    assert fronts == [{"a": "sbx-alpha-registry", "b": "sbx-beta-registry"},
                      {"a": "sbx-alpha-registry", "b": "cloud-op-sbxbetaop-registry"},
                      {"a": "sbx-alpha-registry", "b": "cloud-op-sbxalphaop-registry"},
                      {"a": "sbx-alpha-registry", "b": "cloud-op-sbxalphaop-registry"}]


def test_a_container_with_no_known_neighbour_is_said_and_restore_only_restores(monkeypatch, capsys):
    _specs(monkeypatch, sandbox_A="sbx-alpha-registry", sandbox_B="odd_name")
    with pytest.raises(SystemExit, match="could not check: no nginx-teg is known beside the container 'odd_name'"):
        R.main(["--restore"])
    _specs(monkeypatch, sandbox_B="sbx-beta-registry")
    asked = []
    monkeypatch.setattr(R.DockerLane, "restore", lambda self: asked.append(self.nginx) or "nothing to put back")
    monkeypatch.setattr(R.HostFrontLane, "restore", lambda self: asked.append(self.registry) or "nothing to put back")

    async def never(*a, **k):
        raise AssertionError("--restore runs nothing")
    monkeypatch.setattr(R, "run_by_hand", never)
    assert R.main(["--restore"]) == 0 and asked == ["sbx-alpha-nginx-teg", "sbx-beta-nginx-teg", "sbx-alpha-registry", "sbx-beta-registry"]
    assert "nothing to put back" in capsys.readouterr().out


# -- two TEGs of one unit -----------------------------------------------------------------------------------------
TWO_PHASE = tuple(c for c in R.cases_of("operator") if c.id.startswith("send/two_phase") and not c.before)
IDS = {"accept": "/api/v1/cross-teg/accept", "prepare": "/api/v1/cross-teg/prepare/0f9a7c11-2222", "commit": "/api/v1/cross-teg/commit/0f9a7c11-2222"}


@pytest.mark.parametrize("case", TWO_PHASE, ids=lambda c: c.id)
async def test_each_step_of_the_two_phases_can_lose_its_answer(case):
    world = World("one_network")
    world.fault, world.leg = "", IDS[next(k for k in IDS if f"/{k}" in case.leg)]
    world.lane_of = {"a": Lane(), "b": Lane()}

    async def bond(side, did):
        world.bonded.add(did)
    row = (await R.run_cases(world.a, world.b, lambda side: world.lane_of[side], (case,), sleep=world.sleep, bond=bond))[0]
    assert row.outcome == rp.PASSED, (row.got, row.reason)
    assert row.extra["answers_lost"] >= 1 and world.mirrored, "within one network the payee is waited for in the payer's mirror"


async def test_a_row_that_lost_nothing_says_which_requests_did_pass():
    world = World()
    world.leg, world.lane_of = "/api/v1/cross-teg/commit/0f9a7c11-2222", {"a": Lane(), "b": Lane()}

    async def bond(side, did):
        world.bonded.add(did)
    row = (await R.run_cases(world.a, world.b, lambda side: world.lane_of[side], (ONE,), sleep=world.sleep, bond=bond))[0]
    assert row.outcome == rp.NOT_MEASURED and "through the lane went: POST /api/v1/cross-teg/commit/{id})" in row.reason, row.reason


async def test_an_act_that_takes_no_key_is_never_pressed_with_a_new_one():
    case = replace(DEALS[0], new_key_too=True)
    world, rows = await _run(cases=(case,))
    row = rows[f"lost/{case.id}"]
    assert row.outcome == rp.PASSED and "new_key" not in row.extra and len(world.deals) == 2


async def test_the_rows_stand_in_the_treaty_suites_page_and_a_red_one_turns_it_red():
    """The console holds no Docker socket, so it cannot put a lane up: like the doors and the arrivals these rows are the host's,
    and the suite takes them as its host verdicts."""
    from agentvault_registry.api_tests.federation_suite.treaty import runner as tr
    _, green = await _run(cases=(ONE,))
    _, red = await _run("the_credit_never_comes", cases=(ONE,))
    passed = tr._flow_result([green[f"lost/{ONE.id}"]], header={}, problems={})
    failed = tr._flow_result([red[f"lost/{ONE.id}"]], header={}, problems={})
    assert passed["results"][0]["name"] == "treaty_suite: row/lost/send/one_answer_lost" and passed["success"]
    assert not failed["success"] and "lost/send/one_answer_lost" in failed["flow_values"]["report"]
    nothing = tr._flow_result(R.not_driven(), header={}, problems={})
    assert not nothing["success"] and "could not check" in nothing["flow_values"]["report"]


# -- the sandbox and nothing else ---------------------------------------------------------------------------------
LIVE = ("eu", "asia", "rosa", "nila", "washington", "cloud-op-amsterdam", "cloud-op-lisbon", "cloud-op-shenzhen", "cloud-op-hochiminh",
        "cloud-op-texas")


def test_the_list_is_the_sandboxs_own_and_each_of_them_takes_a_lane():
    assert R.SANDBOX_FRAMES == ("sbx-alpha", "sbx-beta", "sandbox-r", "nt261219x91a")
    assert R.SANDBOX_OPERATORS == ("sbxalphaop", "sbxbetaop")
    for name in R.SANDBOX_FRAMES + tuple(f"cloud-op-{o}" for o in R.SANDBOX_OPERATORS):
        assert R.DockerLane(f"{name}-nginx-teg", run=Docker()).nginx == f"{name}-nginx-teg"


@pytest.mark.parametrize("name", [f"{n}-nginx-teg" for n in LIVE] + ["sbx-alpha-nginx-teg-2", "x-sbx-alpha-nginx-teg", "sbx-alpha-registry", ""])
def test_no_lane_can_stand_in_front_of_a_live_ledger(name):
    docker = Docker()
    with pytest.raises(SystemExit, match="refused: .* is not a nginx-teg of the sandbox"):
        R.DockerLane(name, run=docker)
    assert docker.calls == []


@pytest.mark.parametrize("argv, side_a, side_b", [
    (["--a-nginx", "eu-nginx-teg"], "sbx-alpha-registry", "sbx-beta-registry"),
    (["--b-nginx", "nila-nginx-teg"], "sbx-alpha-registry", "sbx-beta-registry"),
    (["--restore", "--a-nginx", "asia-nginx-teg"], "sbx-alpha-registry", "sbx-beta-registry"),
    (["--a-nginx", "sbx-alpha-nginx-teg"], "eu-registry", "sbx-beta-registry"),       # a shell that carries another registry's API_TEST_*
    ([], "sbx-alpha-registry", "washington-registry"),
])
def test_a_live_registry_is_refused_before_anything_is_touched(monkeypatch, argv, side_a, side_b):
    _specs(monkeypatch, sandbox_A=side_a, sandbox_B=side_b)

    def never(*a, **k):
        raise AssertionError("nothing may be touched")
    monkeypatch.setattr(R, "run_by_hand", never)
    monkeypatch.setattr(R.DockerLane, "restore", never)
    with pytest.raises(SystemExit, match="refused: "):
        R.main(argv)


# -- across the treaty --------------------------------------------------------------------------------------------
async def test_a_treaty_order_and_a_treaty_contract_are_paid_once_and_no_mirror_is_waited_for():
    assert {(c.way, c.act) for c in TREATY} == {("treaty_order", "order"), ("treaty_contract", "milestone")}
    world, rows = await _run(cases=TREATY, treaty=True)
    for case in TREATY:
        row = rows[f"lost/{case.id}"]
        assert row.outcome == rp.PASSED, (case.id, row.got, row.reason)
        assert "new_key" not in row.extra
    assert world.mirror_reads == Counter() and world.clock < 600, "a treaty mirrors no card: nothing is waited for"


@pytest.mark.parametrize("case", [c for c in R.CASES if c.way == "treaty_order"], ids=lambda c: c.id)
async def test_a_switch_that_is_off_is_could_not_check_with_the_registrys_words(case):
    world, rows = await _run(cases=(case,), treaty=True, switched_off="guildCrossRegistryBid")
    row = rows[f"lost/{case.id}"]
    assert row.outcome == rp.NOT_MEASURED, (row.outcome, row.got)
    assert "guildCrossRegistryBid on B refused: HTTP 403: Guild work across networks is off" in row.reason, row.reason
    assert world.cancelled == ["o1"] and world.lane_of["b"].calls == [], "the order is taken back and no answer is touched"


async def test_a_run_without_the_hosts_rows_names_what_it_did_not_measure(monkeypatch):
    from agentvault_registry.api_tests.federation_suite.treaty import runner as tr

    async def card(side):
        return {"identity": {}, "federation": {}}
    monkeypatch.setattr(tr, "_card", card)
    monkeypatch.setattr(tr, "FederationTestRig", lambda: object())
    monkeypatch.setattr(tr.relation, "offered", lambda *a, **k: (True, ""))
    alone = await tr.run_treaty_suite(checks=False, run_rows=False)
    said = "not measured by this run: the doors, what arrives, what stays and the lost answer (89-VL): they need the host"
    assert said in alone["flow_values"]["report"]
    assert not any("lost" in r["name"] for r in alone["results"]), "it is said, not counted as a row"
    _, rows = await _run(cases=(ONE,))
    with_host = await tr.run_treaty_suite(checks=False, run_rows=False, host_verdicts=[rows[f"lost/{ONE.id}"]])
    assert "not measured by this run" not in with_host["flow_values"]["report"]


def test_every_pair_names_a_registry_the_rig_knows_with_its_administrator():
    from agentvault_registry.api_tests.federation_suite import rig
    for label in ("sandbox-A",) + tuple(R.PAIRS.values()):
        assert label in rig.SANDBOX_REGISTRIES and f"{label}-admin" in rig.SANDBOX_REGISTRIES, label


def test_a_teg_reached_over_the_network_is_said_and_no_lane_starts():
    docker = Docker()
    docker.mounts = [{"Type": "bind", "Destination": "/etc/nginx/conf.d/default.conf"}]
    with pytest.raises(RuntimeError, match="sbx-alpha-nginx-teg has no socket volume: its TEG is reached over the network"):
        R.DockerLane("sbx-alpha-nginx-teg", run=docker).up()
    assert [c[0] for c in docker.calls] == ["inspect"], "nothing is started"


def test_the_run_speaks_to_each_registry_by_docker_exec(monkeypatch):
    from agentvault_registry.api_tests import http_road
    _specs(monkeypatch, sandbox_A="sbx-alpha-registry", sandbox_B="sbx-beta-registry")
    probe = ["sh", "-c", "curl -s http://localhost:8000/health"]
    monkeypatch.setattr(http_road, "run", lambda *a, **k: pytest.fail("the HTTP road was taken"))
    taken = []

    async def fake(a, b, roots, nginx_of, *, pair, cases, rig, said=None, registry_of=None, lane_factory=None):
        taken.append(http_road.run("sbx-alpha-registry", probe))
        return []
    monkeypatch.setattr(R, "run_by_hand", fake)
    R.main([])
    assert taken == [None], "None hands the call to docker exec"



@pytest.mark.parametrize("case", [c for c in DEALS if c.act in ("milestone", "order")], ids=lambda c: c.id)
async def test_a_paid_deal_held_for_its_sweep_is_not_measured_and_says_so(case):
    _, rows = await _run("held_for_its_ledger", cases=(case,))
    row = rows[f"lost/{case.id}"]
    assert row.outcome == rp.NOT_MEASURED and "held, ends with the sweep, not waited for" in row.reason, (row.got, row.reason)
    assert "store got" in row.got and row.extra["answers_lost"]


async def test_a_held_deal_that_also_paid_twice_stays_red():
    case = next(c for c in DEALS if c.act == "milestone")
    _, rows = await _run("held_and_pays_again", cases=(case,))
    row = rows[f"lost/{case.id}"]
    assert row.outcome == rp.FAILED and "one press moves it by" in row.got, (row.outcome, row.got, row.reason)


# the three parked payments that carried the mark until 91-SR: the mechanism of a known picture is held on them
_PARKED = tuple(f"{way}/every_answer_lost" for way in ("contract_milestone", "order_payout", "smart_send"))
KNOWN = tuple(replace(c, known="90-HS") for c in DEALS if c.id in _PARKED)


def test_no_case_carries_a_known_mark():
    assert [c.id for c in R.CASES if c.known] == [] and [c.id for c in KNOWN] == list(_PARKED)
    assert [c.id for c in R.CASES if c.warns] == ["smart_send/one_answer_lost", "smart_send/every_answer_lost"]


@pytest.mark.parametrize("case", KNOWN, ids=lambda c: c.id)
async def test_paid_once_and_called_parked_is_known_and_never_counted_as_passed(case):
    _, rows = await _run("called_parked_and_said", cases=(case,), marked=True)
    row = rows[f"lost/{case.id}"]
    assert row.outcome == rp.NOT_MEASURED and "known, closed by 90-HS" in row.reason, (row.outcome, row.got, row.reason)
    assert "FxRouteRefunded" in row.got


@pytest.mark.parametrize("name", ["FxRouteDeadLettered", "FxRouteRefunded"])
def test_the_parking_counts_under_both_its_names(name):
    one, did = R.Change(), R.Change(payer_events=Counter({name: 1}))
    assert R._known_picture(one, did, ["the payer's store got one more event"])
    assert not R._known_picture(one, one, [])


@pytest.mark.parametrize("case", KNOWN, ids=lambda c: c.id)
async def test_a_known_case_that_paid_twice_stays_red(case):
    _, rows = await _run("called_parked_and_pays_again", cases=(case,), marked=True)
    row = rows[f"lost/{case.id}"]
    assert row.outcome == rp.FAILED and "one press moves it by" in row.got, (row.outcome, row.got, row.reason)


@pytest.mark.parametrize("case", KNOWN, ids=lambda c: c.id)
async def test_a_known_mark_whose_picture_is_gone_turns_red(case):
    _, rows = await _run(cases=(replace(case, warns=False),), marked=True)
    row = rows[f"lost/{case.id}"]
    assert row.outcome == rp.FAILED and "no longer holds" in row.got, (row.outcome, row.got, row.reason)


@pytest.mark.parametrize("case", KNOWN, ids=lambda c: c.id)
async def test_a_missing_record_without_the_parking_is_not_the_known_picture(case):
    _, rows = await _run("no_event_in_the_payers_store", cases=(replace(case, warns=False),), marked=True)
    row = rows[f"lost/{case.id}"]
    assert row.outcome == rp.FAILED and "known" not in row.reason and "the payer's store got" in row.got, (row.outcome, row.got)


async def test_a_smart_send_that_only_says_failed_is_red():
    case = next(c for c in KNOWN if c.act == "smart")
    _, rows = await _run("called_parked", cases=(case,), marked=True)
    row = rows[f"lost/{case.id}"]
    assert row.outcome == rp.FAILED and "not to send it again" in row.got, (row.outcome, row.got, row.reason)
    assert "Smart send failed (HTTP 409)" in row.got


OWN = tuple(c for c in R.CASES if c.at_payer)


@pytest.mark.parametrize("case", OWN, ids=lambda c: c.id)
async def test_a_payment_can_lose_the_answer_of_the_payers_own_ledger(case):
    world = World()
    world.at_payer, world.leg = True, "/api/v1/cross-teg/transfer"
    world.lane_of = {"a": Lane(True), "b": Lane(True)}

    async def bond(side, did):
        world.bonded.add(did)
    row = (await R.run_cases(world.a, world.b, lambda side: world.lane_of[side], (case,), sleep=world.sleep, bond=bond))[0]
    assert row.outcome == rp.PASSED, (row.got, row.reason)
    assert case.payer == "b" and world.lane_of["a"].calls == [] and world.lane_of["b"].armed_for == ("POST", case.leg, ""), "any caller"


async def test_by_hand_that_lane_goes_up_in_front_of_the_payer():
    lanes = []
    world = World()
    world.at_payer, world.leg = True, "/api/v1/cross-teg/transfer"

    def factory(name):
        lanes.append(HandLane(world, name))
        return lanes[-1]
    await R.run_by_hand(world.a, world.b, ["a.test", "b.test"], {"a": "x-a", "b": "x-b"}, cases=OWN, lane_factory=factory, sleep=world.sleep)
    assert [x.name for x in lanes] == ["x-b"] and len(OWN) == 2 and {c.lost for c in OWN} == {1, R.ALL}


@pytest.mark.parametrize("only,ids", [("own_ledger", [c.id for c in OWN]), ("", [c.id for c in R.cases_of("operator")])])
def test_a_run_by_hand_can_be_held_to_some_cases(only, ids):
    assert [c.id for c in R.cases_of("operator", only)] == ids


def test_a_word_that_holds_no_case_is_refused_before_anything_runs():
    with pytest.raises(SystemExit, match="no case of --pair operator holds"):
        R.cases_of("operator", "nothing_like_this")


def test_a_sibling_payment_loses_its_answer_where_the_operators_socket_carries_it():
    """The exchange runs on the frames' TEGs, which have no socket; what reaches the operator is the commit of two phases."""
    assert {c.leg for c in DEALS} == {r"/cross-teg/commit/"} and {c.lost for c in DEALS} == {1, R.ALL}


async def test_a_case_can_lose_the_request_before_the_ledger():
    case = next(c for c in R.CASES if c.id == "send/two_phase_every_commit_request_lost")
    asked = []

    class Says(Lane):
        async def arm(self, method, path, times, header, **how):
            asked.append(how)
            await super().arm(method, path, times, header)
    world = World()
    world.leg, world.lane_of = "/api/v1/cross-teg/commit/0f9a7c11-2222", {"a": Says(), "b": Says()}

    async def bond(side, did):
        world.bonded.add(did)
    await R.run_cases(world.a, world.b, lambda side: world.lane_of[side], (case,), sleep=world.sleep, bond=bond)
    assert asked == [{"before": True}] and case.lost == R.ALL and case.pair == "operator"


# -- 89-VL2: a run that is cut off still says what it measured, and its close runs ----------------------------------------
async def test_each_case_row_is_said_the_moment_it_is_decided(monkeypatch):
    world, heard, lanes = World(), [], []

    def factory(name):
        lanes.append(HandLane(world, name))
        return lanes[-1]
    rows = await R.run_by_hand(world.a, world.b, ["a.test", "b.test"], {"a": "x-a", "b": "x-b"}, cases=(ONE,),
                               lane_factory=factory, sleep=world.sleep, said=heard.append)
    rows_heard = [v for v in heard if v.kind != rp.DATA]       # 90-VL: a lane's start and end are said too, as data
    assert [v.id for v in rows_heard] == ["lost/send/one_answer_lost"] and any(v is rows_heard[0] for v in rows)
    # a later case that breaks the run: the row decided before it was said all the same
    heard.clear()
    calls = []

    async def second_breaks(a, b, lane, case, **kw):
        calls.append(case.id)
        if len(calls) > 1:
            raise RuntimeError("the press died")
        return R._row(case, rp.PASSED)
    monkeypatch.setattr(R, "run_case", second_breaks)
    with pytest.raises(RuntimeError):
        await R.run_by_hand(world.a, world.b, ["a.test", "b.test"], {"a": "x-a", "b": "x-b"}, cases=(ONE, ONE),
                            lane_factory=factory, sleep=world.sleep, said=heard.append)
    assert [v.outcome for v in heard if v.kind != rp.DATA] == [rp.PASSED] and lanes[-1].calls[-1] == "down"


async def test_a_sigterm_ends_the_run_through_its_close(monkeypatch):
    import asyncio
    import os
    import signal
    closed, heard, lanes, world = [], [], [], World()

    async def close(made, *a, **k):
        closed.append(made)
        return {"closed": 0, "left": {}}

    async def hangs(a, b, lane_for, cases, **kw):
        kw["said"](R._row(cases[0], rp.PASSED))
        os.kill(os.getpid(), signal.SIGTERM)          # as `timeout` sends it at the bound
        await asyncio.sleep(30)
        raise AssertionError("the signal did not stop the run")
    monkeypatch.setattr(R.throwaways, "close", close)
    monkeypatch.setattr(R, "run_cases", hangs)

    def factory(name):
        lanes.append(HandLane(world, name))
        return lanes[-1]
    rows, stopped = await R.stoppable(R.run_by_hand(world.a, world.b, ["a.test", "b.test"], {"a": "x-a", "b": "x-b"}, cases=(ONE,),
                                                    lane_factory=factory, sleep=world.sleep, said=heard.append))
    assert (rows, stopped) == ([], "SIGTERM") and len([v for v in heard if v.kind != rp.DATA]) == 1
    assert closed, "the close retires what the run made"
    assert lanes and all(x.calls[-1] == "down" for x in lanes), "the lane is switched off again"


def test_main_prints_each_row_once_as_it_comes_and_says_where_a_signal_stopped_it(monkeypatch, capsys):
    import asyncio
    import os
    import signal

    ids = []

    async def fake(a, b, roots, nginx_of, *, pair, cases, rig, hands=None, said=None, registry_of=None, lane_factory=None):
        row = R._row(cases[0], rp.PASSED)
        ids.append(row.id)
        said(row)
        os.kill(os.getpid(), signal.SIGTERM)
        await asyncio.sleep(30)
        return []
    _specs(monkeypatch, sandbox_A="sbx-alpha-registry", sandbox_B="nt261219x91a-registry")
    monkeypatch.setattr(R, "run_by_hand", fake)
    assert R.main([]) != 0
    printed = capsys.readouterr().out
    assert ids and printed.count(json.dumps(ids[0])) == 1, printed[-600:]
    assert "lost/stopped" in printed and "stopped by SIGTERM" in printed



# -- 90-VL: no lane while the heavy queue holds a proof or a roll; each lane's start and end in UTC in the record ----------
async def test_no_lane_comes_up_while_the_heavy_queue_holds_a_proof(monkeypatch):
    world = World()
    made = []
    monkeypatch.setattr(R, "heavy_queue_holds", lambda: "session-release: pair proof (proof, running)")
    rows = await R.run_by_hand(world.a, world.b, ["a.test", "b.test"], {"a": "x-a", "b": "x-b"}, cases=(ONE,),
                               lane_factory=lambda name: made.append(name), sleep=world.sleep)
    assert made == [], "no lane was put up"
    row = next(r for r in rows if r.id == "lost/send/one_answer_lost")
    assert row.outcome == rp.NOT_MEASURED and "heavy queue holds a proof or a roll: session-release: pair proof" in row.reason


@pytest.mark.parametrize("ticket,holds", [
    ({"class": "proof", "label": "anything", "state": "running"}, True),
    ({"class": "release", "label": "build v0689", "state": "waiting"}, True),
    ({"class": "work", "label": "v0689 sandbox roll", "state": "running"}, True),
    ({"class": "work", "label": "pair proofs record", "state": "waiting"}, True),
    ({"class": "work", "label": "90op-vitest-all", "state": "running"}, False),
    ({"class": "work", "label": "payroll export", "state": "running"}, False),
])
def test_what_in_the_queue_holds_a_lane_back(monkeypatch, ticket, holds):
    monkeypatch.undo()
    st = {"running": [dict(ticket, session="s")] if ticket["state"] == "running" else [],
          "waiting": [dict(ticket, session="s")] if ticket["state"] == "waiting" else []}
    monkeypatch.setattr(R.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=json.dumps(st), returncode=0))
    got = R.heavy_queue_holds()
    assert got == (f"s: {ticket['label']} ({ticket['class']}, {ticket['state']})" if holds else ""), got


def test_a_queue_that_cannot_be_read_holds_every_lane_back(monkeypatch):
    monkeypatch.undo()
    monkeypatch.setattr(R.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout="not json", returncode=1))
    assert R.heavy_queue_holds() == "the heavy queue could not be read (JSONDecodeError)"


async def test_each_lanes_start_and_end_stand_in_the_record_with_utc():
    world = World()
    world.lane_of = {"a": Lane(), "b": Lane()}
    heard = []

    class Up:
        def __init__(self, name):
            self.lane = world.lane_of["b"]

        def up(self):
            pass

        def down(self):
            return "lane: off, put back"

        def __getattr__(self, name):
            return getattr(self.lane, name)

    async def bond(side, did):
        world.bonded.add(did)
    rows = await R.run_by_hand(world.a, world.b, ["a.test", "b.test"], {"a": "x-a", "b": "x-b"}, cases=(ONE,),
                               lane_factory=Up, sleep=world.sleep, bond=bond, said=heard.append)
    stamps = [r for r in rows if r.kind == rp.DATA]
    assert [r.id for r in stamps] == ["lost/lane_b/up", "lost/lane_b/down"]
    assert all(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", r.extra["utc"]) for r in stamps)
    assert stamps[0].extra["where"] == "x-b" and stamps[1].extra["said"] == "lane: off, put back"
    assert [r.id for r in heard if r.kind == rp.DATA] == ["lost/lane_b/up", "lost/lane_b/down"], "said the moment it happened"
    assert rp.counts(rows) == rp.counts([r for r in rows if r.kind != rp.DATA]), "a stamp is no check"


# -- 90-VL: a treaty's room: the award holds room at the partner's ledger, once, and what a lost answer left is given back ------
def test_the_room_cases_lose_the_partners_answer_to_the_ask_for_room():
    assert [(c.id, c.lost, c.lane_key, c.waits) for c in ROOM] == [
        ("treaty_room/one_answer_lost", 1, "b", 0.0), ("treaty_room/every_answer_lost", R.ALL, "b", 1500.0)]
    assert all(re.search(c.leg, "/api/v1/admin/fx/reservation") and not re.search(c.leg, "/api/v1/admin/fx/reservations")
               for c in ROOM)


async def test_room_held_once_and_given_back_passes_and_says_when():
    world, rows = await _run(cases=ROOM, treaty=True)
    one, every = rows["lost/treaty_room/one_answer_lost"], rows["lost/treaty_room/every_answer_lost"]
    assert one.outcome == rp.PASSED and one.extra["settled_after_s"] == 0.0, (one.got, one.reason)
    assert every.outcome == rp.PASSED, (every.got, every.reason)
    assert every.extra["first"]["status"] == 503 and 600 <= every.extra["settled_after_s"] <= 620, every.extra
    assert "done once" in every.got and every.extra["read_every_s"] == 10.0
    assert world.rooms == [] and all(d.get("paid") or oid in world.cancelled for oid, d in world.deals.items()), \
        "every probe is paid or taken back: nothing is held"


async def test_room_held_once_at_a_rate_that_moved_between_the_probes_passes():
    """90-VL: the undisturbed probe and the disturbed one ask at the rate of their own moment; one room at a moved rate is held once."""
    world, rows = await _run("the_rate_moves", cases=ROOM, treaty=True)
    for case in ROOM:
        row = rows[f"lost/{case.id}"]
        assert row.outcome == rp.PASSED, (case.id, row.got, row.reason)
    assert world.asks >= 4 and world.rooms == []


@pytest.mark.parametrize("fault,case,words", [
    # every answer lost: the award is refused, its room never given back
    ("the_room_is_never_given_back", "every_answer_lost", "the other side's room_open moved by 2, one press moves it by 1"),
    # one answer lost: the retry holds a second room, and nothing gives that back within the case's wait
    ("each_try_holds_new_room", "one_answer_lost", "the other side's room_open moved by 2, one press moves it by 1"),
])
async def test_room_left_behind_is_red_with_the_room_it_left(fault, case, words):
    _, rows = await _run(fault, cases=tuple(c for c in ROOM if c.id.endswith(case)), treaty=True)
    row = rows[f"lost/treaty_room/{case}"]
    assert row.outcome == rp.FAILED and words in row.got, (row.got, row.reason)
    assert f"not done once within {int(row.extra['waited_up_to_s'])} s" in row.got and row.extra["settled_after_s"] is None


async def test_an_award_that_holds_no_room_is_could_not_check():
    _, rows = await _run("no_room_is_asked", cases=ROOM[:1], treaty=True)
    row = rows["lost/treaty_room/one_answer_lost"]
    assert row.outcome == rp.NOT_MEASURED and "did not hold room once on the other side" in row.reason, row.reason


async def test_a_room_that_cannot_be_read_is_could_not_check_with_why():
    _, rows = await _run("the_room_is_unreadable", cases=ROOM[:1], treaty=True)
    row = rows["lost/treaty_room/one_answer_lost"]
    assert row.outcome == rp.NOT_MEASURED and "could not be read: ReadTimeout" in row.reason, row.reason


async def test_a_probe_that_cannot_be_given_back_says_so():
    world, rows = await _run("the_probe_cannot_be_paid", cases=ROOM[:1], treaty=True)
    row = rows["lost/treaty_room/one_answer_lost"]
    assert row.outcome == rp.NOT_MEASURED and "the undisturbed probe could not be given back: refused: HTTP 409" in row.reason, row.reason


async def test_the_disturbed_probe_is_given_back_after_its_row_and_a_failure_to_do_so_stands_in_it(monkeypatch):
    world, rows = await _run(cases=ROOM[1:], treaty=True)
    assert world.rooms == []
    left = []

    async def refuse(ready):
        left.append(ready)
        return "refused: HTTP 409: refused" if len(left) == 2 else ""
    monkeypatch.setattr(R, "_tidy", refuse)
    _, rows = await _run(cases=ROOM[1:], treaty=True)
    row = rows["lost/treaty_room/every_answer_lost"]
    assert len(left) == 2 and row.extra["not_given_back"] == "refused: HTTP 409: refused"
    assert "the probe could not be given back" in row.reason
    assert "kept, not retired: the payer " in row.reason and row.extra["kept"]["holds"], "the disturbed probe's agents stay too"


async def test_a_probe_that_cannot_be_given_back_keeps_its_agents_and_names_them():
    """90-VL: the order first, its poster last: the agents that can still end what a probe holds are not retired, and the row
    names them with the order."""
    made = R.throwaways.begin(None)
    world, rows = await _run("the_probe_cannot_be_paid", cases=ROOM[:1], treaty=True)
    row = rows["lost/treaty_room/one_answer_lost"]
    kept = row.extra["kept"]
    assert set(made.kept) == {kept["payer"], kept["payee"]} and kept["payer"] != kept["payee"], made.kept
    assert len(kept["holds"]) == 1 and kept["holds"][0] in world.deals, kept
    assert (f"kept, not retired: the payer {kept['payer']} and the payee {kept['payee']}, for {kept['holds'][0]}" in row.reason
            and "HTTP 409" in made.kept[kept["payer"]]), row.reason
    other = ("sandbox-A", "did:theprotocol:a.test:retire-me")
    made.agents += [("sandbox-A", d) for d in made.kept] + [other]
    assert made.pending() == [other], "the close retires the run's other agents, never a kept one"


async def test_a_probe_given_back_keeps_nobody():
    made = R.throwaways.begin(None)
    _, rows = await _run(cases=ROOM[:1], treaty=True)
    row = rows["lost/treaty_room/one_answer_lost"]
    assert row.outcome == rp.PASSED and made.kept == {} and "kept" not in row.extra, (row.reason, made.kept)


A2A = tuple(c for c in DEALS if c.act == "a2a")


async def test_a_settlement_that_pays_after_its_answer_is_followed_at_the_lane():
    """90-VL: the A2A settlement answers "settling" and pays in a task of its own. V0689's siblings pair read the lane right after
    the answer and switched it off, so both A2A rows said the request never passed the lane."""
    assert A2A and all(c.leg == R._COMMIT for c in A2A)
    _, rows = await _run("the_settlement_runs_after_the_answer", cases=A2A)
    for case in A2A:
        row = rows[f"lost/{case.id}"]
        assert "never passed the lane" not in (row.reason or ""), row.reason
        assert row.extra.get("answers_lost", 0) >= 1, (row.outcome, row.reason)


async def test_the_control_a_settlement_not_followed_never_meets_the_lane(monkeypatch):
    real = R.ACTS["a2a"]

    async def unfollowed(*a, **k):
        return replace(await real(*a, **k), answers_first=False)
    monkeypatch.setitem(R.ACTS, "a2a", unfollowed)
    _, rows = await _run("the_settlement_runs_after_the_answer", cases=A2A)
    for case in A2A:
        row = rows[f"lost/{case.id}"]
        assert row.outcome == rp.NOT_MEASURED and "never passed the lane" in row.reason, row.reason


async def test_a_press_that_answers_first_and_never_reaches_the_lane_says_how_long_it_was_followed():
    _, rows = await _run("", sees=False, cases=A2A)
    row = rows[f"lost/{A2A[0].id}"]
    assert row.outcome == rp.NOT_MEASURED and f"followed {int(R.LATE_SEC)} s after the answer" in row.reason, row.reason


# -- 89-VL2: a lane lives as long as the run that made it ----------------------------------------------------------------
def test_main_gives_each_lane_the_life_it_is_told(monkeypatch, capsys):
    made = {}

    async def fake(a, b, roots, nginx_of, *, pair, cases, rig, hands=None, said=None, registry_of=None, lane_factory=None):
        made["lane"] = lane_factory("sbx-alpha-nginx-teg")
        return [R._row(cases[0], rp.PASSED)]
    _specs(monkeypatch, sandbox_A="sbx-alpha-registry", sandbox_B="nt261219x91a-registry")
    monkeypatch.setattr(R, "run_by_hand", fake)
    R.main(["--lane-life", "3000"])
    assert made["lane"].max_life == 3000


def test_a_lane_that_ended_by_itself_is_named_gone_not_a_docker_error():
    calls = []

    def run(*args, check=True):
        calls.append(args)
        return "false" if args[0] == "inspect" else "{}"
    lane = R.DockerLane("sbx-alpha-nginx-teg", max_life=60, run=run)
    with pytest.raises(RuntimeError, match="is gone: it puts the socket back by itself after 60 s"):
        lane._ask("GET", "/status")
    assert not any(c[0] == "exec" for c in calls)


# ── 90-MU point 6: a send an administrator has given back (lost_run._given_back) ─────────────────────────────────────

GIVEN = tuple(c for c in R.CASES if c.way == "send_given_back")
GIVEN_ALL = next(c for c in GIVEN if c.lost == R.ALL)
GIVEN_ONE = next(c for c in GIVEN if c.lost == 1)


class GivenLane(Lane):
    async def arm(self, method, path, times, header, before=False):
        await super().arm(method, path, times, header)
        self.before = before


class GivenSide(Side):
    """A send between two ledgers of one unit, in two phases: the coordinator tries the commit three times within the press. All
    three lost: the payer is debited, the payee never credited, and the answer names the transfer id (routers/teg_integration).
    The administrator's give-back asks the paid ledger, which says "never" for what it did not credit."""

    async def rest(self, method, path, *, body=None, params=None, jwt=None, headers=None):
        w = self.world
        if method == "POST" and path.startswith("/api/v1/teg/open-transfers/") and path.endswith("/return"):
            return w.give_back(path.split("/")[5], body)
        if (method, path) != ("POST", "/api/v1/teg/cross-registry-transfer"):
            return await super().rest(method, path, body=body, params=params, jwt=jwt, headers=headers)
        lane = w.lane_of.get(self._paid_side().lower())
        dropped, asks = 0, 1 if w.fault == "the_coordinator_does_not_ask_again" else 3
        for _ in range(asks):
            if lane is not None and lane.takes(w.leg):
                dropped += 1
                continue
            break
        payer, payee, amount = jwt[len("jwt-"):], body["receiver_did"], Decimal(body["amount"])
        w.n += 1
        tid = f"0f9a7c11-{w.n:04d}-given"
        if dropped == asks:
            w.accounts[payer]["liquid_balance"] -= amount
            w.open[tid] = {"payer": payer, "payee": payee, "amount": amount}
            said = (f"Cross-registry transfer outcome_unknown: the ledger could not say whether it went through "
                    f"(transfer_id={'' if w.fault == 'no_transfer_id' else tid}). Do not send it again another way.")
            return Answer(503, said)
        w.accounts[payer]["liquid_balance"] -= amount
        w.accounts[payee]["liquid_balance"] += amount
        w.stores[payer].append("CrossRegistryTransferSent")
        w.stores[payee].append("CrossRegistryTransferReceived")
        w.credited[tid] = {"payer": payer, "amount": amount}
        return Answer(200, "completed", {"transfer_id": tid, "status": "completed"})


class GivenWorld(World):
    def __init__(self, fault=""):
        super().__init__(fault)
        self.a, self.b = GivenSide(self, "A"), GivenSide(self, "B")
        self.open, self.credited, self.ended, self.presses = {}, {}, {}, []

    def give_back(self, tid, body):
        self.presses.append(tid)
        assert len((body or {}).get("reason", "")) >= 3, "the route asks why"
        if self.fault == "no_treasury_flag":
            return Answer(403, "admin_treasury required")
        if tid in self.credited:
            if self.fault == "takes_back_an_arrived_send":
                c = self.credited[tid]
                self.accounts[c["payer"]]["liquid_balance"] += c["amount"]
                return Answer(200, "returned", {"transfer_id": tid, "outcome": "returned"})
            return Answer(200, "arrived", {"transfer_id": tid, "outcome": "arrived"})     # the ledger: how it ended
        if tid in self.ended:
            if self.fault == "gives_back_twice":
                o = self.ended[tid]
                self.accounts[o["payer"]]["liquid_balance"] += o["amount"]
            return Answer(200, "returned", {"transfer_id": tid, "outcome": "returned"})
        if self.fault == "answers_not_open":
            return Answer(409, "not_open: not a send this ledger debited and the other network has not confirmed")
        o = self.open.pop(tid)
        if self.fault == "the_paid_ledger_had_credited_it":
            self.accounts[o["payee"]]["liquid_balance"] += o["amount"]
            self.stores[o["payer"]].append("CrossRegistryTransferSent")
            self.stores[o["payee"]].append("CrossRegistryTransferReceived")
            self.credited[tid] = o
            return Answer(200, "arrived", {"transfer_id": tid, "outcome": "arrived"})
        if self.fault != "gives_back_nothing":
            self.accounts[o["payer"]]["liquid_balance"] += o["amount"]
        if self.fault == "the_commit_comes_after":           # the paid ledger takes a late commit although it said "never"
            self.accounts[o["payee"]]["liquid_balance"] += o["amount"]
        self.ended[tid] = o
        return Answer(200, "returned", {"transfer_id": tid, "outcome": "returned"})


async def _given(fault="", cases=GIVEN):
    world = GivenWorld(fault)
    world.leg = "/api/v1/cross-teg/commit/0f9a7c11-2222"
    world.lane_of = {"a": GivenLane(), "b": GivenLane()}

    async def bond(side, did):
        world.bonded.add(did)
    rows = await R.run_cases(world.a, world.b, lambda side: world.lane_of[side], cases, sleep=world.sleep, bond=bond,
                             clock=lambda: world.clock)
    return world, {v.id: v for v in rows}


async def test_90mu6_an_unconfirmed_send_is_given_back_once_and_one_that_arrived_is_not_taken_back():
    world, rows = await _given()
    every, one = rows[f"lost/{GIVEN_ALL.id}"], rows[f"lost/{GIVEN_ONE.id}"]
    assert every.outcome == rp.PASSED and "press answered returned" in every.got, (every.got, every.reason)
    assert one.outcome == rp.PASSED and "press answered arrived" in one.got, (one.got, one.reason)
    assert world.open == {} and len(world.ended) == 1 and world.presses.count(every.extra["transfer_id"]) == 2
    assert world.presses.count(one.extra["transfer_id"]) == 2 and "HTTP 200" in every.got.split("again")[1]
    assert world.lane_of["b"].before is True, "the commit REQUEST is lost: the paid ledger never gets it"
    assert "a second press gives nothing" in every.expected
    assert not any(r.id == "lost/send_given_back" for r in rows.values()), "a driven way is not also named as not driven"


@pytest.mark.parametrize("fault,case,said", [
    ("gives_back_nothing", GIVEN_ALL, "the payer's balance stands -1 from before the send"),
    ("gives_back_twice", GIVEN_ALL, "the second press moved the payer by 1"),
    ("the_commit_comes_after", GIVEN_ALL, "the payee's balance stands 1 from before the send"),
    ("takes_back_an_arrived_send", GIVEN_ONE, "the payee's balance stands 1 from before the send"),
    ("answers_not_open", GIVEN_ALL, "the payer was debited -1 and the give-back of 0f9a7c11-"),
])
async def test_90mu6_each_wrong_give_back_turns_its_row_red_and_says_which(fault, case, said):
    _, rows = await _given(fault, cases=(case,))
    row = rows[f"lost/{case.id}"]
    assert row.outcome == rp.FAILED and said in row.got, (row.got, row.reason)


@pytest.mark.parametrize("fault,why", [
    ("no_transfer_id", "names no transfer id"),
    ("no_treasury_flag", "answered HTTP 403"),
    ("the_paid_ledger_had_credited_it", "credited it after all"),
])
async def test_90mu6_what_cannot_be_given_back_here_is_not_measured_and_says_why(fault, why):
    _, rows = await _given(fault, cases=(GIVEN_ALL,))
    row = rows[f"lost/{GIVEN_ALL.id}"]
    assert row.outcome == rp.NOT_MEASURED and why in row.reason, (row.got, row.reason)


async def test_90mu6_a_send_left_open_after_one_lost_commit_is_given_back_and_passes_too():
    world, rows = await _given("the_coordinator_does_not_ask_again", cases=(GIVEN_ONE,))
    row = rows[f"lost/{GIVEN_ONE.id}"]
    assert row.outcome == rp.PASSED and "press answered returned" in row.got, (row.got, row.reason)
    assert len(world.ended) == 1


def test_90mu6_the_check_reads_each_claim():
    def ch(payer, payee="0", locked="0"):
        return R.Change(payer={"liquid_balance": Decimal(payer), "locked_balance": Decimal(locked)},
                        payee={"liquid_balance": Decimal(payee)})
    sent, zero = ch("-1"), ch("0")
    assert R.back_problems(sent, zero, zero) == []
    assert "did not debit the payer" in R.back_problems(zero, zero, zero)[0]
    assert "payer's balance stands -1" in R.back_problems(sent, ch("-1"), zero)[0]
    assert "payee's balance stands 1" in R.back_problems(sent, ch("0", "1"), zero)[0]
    assert "locked_balance stands 1" in R.back_problems(sent, ch("0", "0", "1"), zero)[0]
    assert "second press moved the payer by 1" in R.back_problems(sent, zero, ch("1"))[0]
    one = ch("-1", "1")
    assert R.back_problems(one, one, zero, one) == [], "arrived: paid once, as one press pays"
