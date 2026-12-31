"""91-WR: the eight tools of a round of changes against a stand-in that keeps the rules of services/work_steps (order 91-CH).
Honest, every row is green; each way of getting a round wrong (a door that lets the wrong one in, a refusal that is not one,
a read that does not show the round, units that move) turns its own row red. The ledger, the event store, the balances and
the Guild's and contracts' other tools are those of the stand-in of 89-MT6."""
import asyncio
import datetime as dt
from decimal import Decimal
from types import SimpleNamespace

import pytest

from agentvault_registry.api_tests.contracts import earned_ad_compared_money as money
from agentvault_registry.api_tests.contracts import earned_ad_work_rounds as wr
from agentvault_registry.api_tests.contracts import earned_ad_writes_own as writes
from agentvault_registry.api_tests.contracts.earned_fixtures import effect_name
from tests import test_mcp_compared_money_89mt6 as base

D = Decimal
UTC = dt.timezone.utc
TREASURY = base.TREASURY


def now():
    return dt.datetime.now(UTC)


def iso(when):
    return when.isoformat(timespec="seconds") if when else None


def when(value):
    return dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))


class Rounds(base.Target):
    """The 89-MT6 stand-in with rounds of changes on its orders and contract parts. `rounds`: the registry's setting."""

    def __init__(self, lie="", environment="sandbox", rounds=3):
        super().__init__(lie, environment)
        self.max_rounds, self.grants, self.refusals = rounds, set(), []

    # ── the work's round, the same for an order and a part ──────────────────────────────────────
    @staticmethod
    def fresh(kind, date):
        return {"kind": kind, "round_no": 0, "again_by": None, "again_until": None, "date": date, "delivery_no": 1, "changes": []}

    @staticmethod
    def status_of(w):
        return w["step"] if w["kind"] == "part" else w["status"]

    @staticmethod
    def open_round(w):
        return w["again_by"] == "payer" and w["again_until"] is not None and w["again_until"] > now()

    def no(self, sentence):
        self.refusals.append(sentence)
        return {"error": sentence}

    def why_no_ask(self, w):
        if self.status_of(w) != "submitted":
            return "HTTP 409: Changes are asked about a delivery that waits for you, and none does."
        if self.open_round(w) and self.lie != "ask_second_round":
            return f"HTTP 409: Changes are already asked until {iso(w['again_until'])}."
        if w["round_no"] >= self.max_rounds and self.lie != "ask_too_many":
            return f"HTTP 409: Changes were asked {w['round_no']} times: accept the delivery or reject it."
        return None

    def ask(self, w, args, payer):
        if (args.get("delivery") or 1) != w["delivery_no"] and self.lie != "ask_old_delivery":
            return self.no(f"HTTP 409: A newer delivery came at 10:00 UTC. Look at it first. It is delivery {w['delivery_no']}.")
        why = self.why_no_ask(w)
        if why:
            return self.no(why)
        if not (args.get("words") or "").strip() and self.lie != "ask_nothing_asked":
            return self.no("HTTP 422: Say what should change, in at most 2000 characters.")
        until, start = when(args["until"]), max(w["date"] or now(), now())
        if until < now() + dt.timedelta(hours=24) and self.lie != "ask_near_date":
            if self.lie == "near_date_refused_for_the_state":
                return self.no("HTTP 409: Order is submitted")
            if self.lie == "near_date_refused_without_words":          # as pydantic answers arguments that do not fit
                return self.no("HTTP 422: Input should be a valid datetime")
            return self.no("HTTP 422: The date has to be at least 24 hours away.")
        if w["date"] is not None and until < w["date"] and self.lie != "ask_near_date":
            return self.no("HTTP 422: The date may not lie before the work's own date.")
        if until > start + dt.timedelta(days=30) and self.lie != "ask_far_date":
            return self.no(f"HTTP 422: The date may be at most 30 days after the work's date: {iso(start + dt.timedelta(days=30))} at the latest.")
        number = w["round_no"] + (0 if self.lie == "ask_no_round_number" else 1)
        w["round_no"], w["again_by"], w["again_until"] = number, (None if self.lie == "ask_keeps_turn" else "payer"), until
        if self.lie != "ask_date_not_moved":
            w["date"] = until
        w["changes"].append({"round": number, "until": until, "answer": None})
        if self.lie == "ask_moves_units":
            self.move(payer, TREASURY, "0.01")
        return {"ok": True, "round": number, "of": self.max_rounds, "until": iso(until), "delivery": w["delivery_no"]}

    def stays(self, w):
        if not self.open_round(w) and self.lie != "stays_when_none_open":
            return self.no("HTTP 409: No changes are asked for at the moment.")
        if self.lie != "stays_keeps_open":
            w["again_by"], w["again_until"] = None, now()
        if w["changes"] and self.lie != "stays_no_answer":
            w["changes"][-1]["answer"] = "stays"
        return {"ok": True, "round": w["round_no"], "delivery": w["delivery_no"], "answer": "stays"}

    def more(self, w, args, payer):
        waiting = self.status_of(w) in ("awarded", "pending")
        if not (waiting or (self.status_of(w) == "submitted" and self.open_round(w))):
            return self.no("HTTP 409: There is no time running that could be extended.")
        until, start = when(args["until"]), max(w["date"] or now(), now())
        if until <= start and self.lie != "more_not_later":
            return self.no(f"HTTP 422: The new date has to be later than {iso(start)}.")
        if until > start + dt.timedelta(days=90) and self.lie != "more_too_much":
            return self.no(f"HTTP 422: At most 90 days more: {iso(start + dt.timedelta(days=90))} at the latest.")
        if self.lie != "more_date_not_moved":
            w["date"] = until
        if self.open_round(w):
            w["again_until"] = until
            if w["changes"] and w["changes"][-1]["answer"] is None:
                w["changes"][-1]["until"] = until
        if self.lie == "more_moves_units":
            self.move(payer, TREASURY, "0.01")
        return {"ok": True, "until": iso(until)}

    def accepted(self, w):
        if self.open_round(w) and self.lie != "accept_leaves_round_open":
            w["changes"][-1]["answer"] = "accepted"
            w["again_by"], w["again_until"] = None, now()

    def view(self, w):
        return [dict(c, until=iso(c["until"])) for c in w["changes"]]

    # ── orders ─────────────────────────────────────────────────────────────────────────
    def _order(self, poster, bounty, stake):
        made = super()._order(poster, bounty, stake)
        self.orders[made["order_id"]].update(self.fresh("order", now() + dt.timedelta(hours=24)))
        return made

    def guildGetOrder(self, args, jwt):
        o = self.orders[args["order_id"]]
        got = super().guildGetOrder(args, jwt)
        order = got["order"]
        order.update({"round_no": o["round_no"], "again_by": o["again_by"], "again_until": iso(o["again_until"]),
                      "deadline": iso(o["date"]), "delivery_no": o["delivery_no"]})
        party = jwt in (self.owner_of.get(o["poster"]), self.owner_of.get(o.get("winner"))) or any(
            org["purse"] == o["poster"] and org["owner"] == jwt for org in self.orgs.values())
        if party and o["round_no"] and self.lie != "changes_not_shown":
            order["changes"] = self.view(o)
        if party and o["status"] == "submitted" and self.why_no_ask(o) is None:
            order["may_ask"] = {"left": self.max_rounds - o["round_no"], "of": self.max_rounds}
        return got

    def guildSubmitWork(self, args, jwt):
        o, who = self.orders[args["order_id"]], self.agent_jwts[args["agent_jwt"]]
        if o["status"] != "submitted" or not args.get("delivery"):
            return super().guildSubmitWork(args, jwt)
        if who != o.get("winner"):
            return {"error": "HTTP 403: Only the awarded worker can submit"}
        if args["delivery"] != o["delivery_no"] + 1 or not self.open_round(o):
            return {"error": "HTTP 409: no new delivery is open"}
        o["delivery_no"] += 1
        o["again_by"], o["again_until"] = None, now()
        if self.lie != "handin_no_answer":
            o["changes"][-1]["answer"] = "handed_in"
        return {"status": "submitted", "delivery": o["delivery_no"]}

    def guildVerify(self, args, jwt):
        o = self.orders[args["order_id"]]
        was_open = self.open_round(o)
        got = super().guildVerify(args, jwt)
        if "error" not in got and was_open:
            self.accepted(o)
        return got

    def guildOrgVerify(self, args, jwt):
        o = self.orders[args["order_id"]]
        was_open = self.open_round(o)
        got = super().guildOrgVerify(args, jwt)
        if "error" not in got and was_open:
            self.accepted(o)
        return got

    def guildAskChanges(self, args, jwt):
        o, who = self.orders[args["order_id"]], self.agent_jwts[args["agent_jwt"]]
        if who != o["poster"] and self.lie != "ask_by_worker":
            if self.lie == "ask_refused_but_counts":
                o["round_no"] += 1
            return {"error": "HTTP 403: Forbidden" if self.lie == "ask_door_without_words" else "HTTP 403: Only the poster can ask for changes"}
        return self.ask(o, args, o["poster"])

    def guildChangesStay(self, args, jwt):
        o, who = self.orders[args["order_id"]], self.agent_jwts[args["agent_jwt"]]
        if who != o.get("winner") and self.lie != "stays_by_poster":
            return {"error": "HTTP 403: Only the worker can say that the delivery stays"}
        return self.stays(o)

    def guildMoreTime(self, args, jwt):
        o, who = self.orders[args["order_id"]], self.agent_jwts[args["agent_jwt"]]
        if who != o["poster"] and self.lie != "more_by_worker":
            if self.lie == "more_refused_but_moved":         # the round's date only: the poster's own step sets the same
                o["again_until"] = when(args["until"])
            return {"error": "HTTP 403: Only the poster can give more time"}
        return self.more(o, args, o["poster"])

    # ── an organization's door ───────────────────────────────────────────────────────────
    def createOrganization(self, args, jwt):
        made = super().createOrganization(args, jwt)
        self.owner_of[self.orgs[made["id"]]["purse"]] = jwt
        return made

    def route(self, method, endpoint, body, jwt):
        if endpoint.endswith("/delegations"):
            self.grants.add(endpoint.split("/")[4])
            return True, {"status_code": 200, "response": {}}, "200"
        answer = super().route(method, endpoint, body, jwt)
        if method == "POST" and endpoint == "/api/v1/contracts/v2":
            self.contracts[answer[1]["response"]["id"]].update(self.fresh("part", None))
        return answer

    def _org_door(self, args):
        org, who = self.orgs[args["org_id"]], self.agent_jwts[args["agent_jwt"]]
        if who not in org["agents"] and self.lie != "org_door_lets_the_worker_in":
            return "HTTP 403: only the organization's own agents commission for it"
        if who in org["agents"] and who not in self.grants and self.lie != "org_door_needs_no_grant":
            return "HTTP 403: commissioning for this organization needs its guild.post_for_org grant"
        return None

    def guildOrgAskChanges(self, args, jwt):
        why = self._org_door(args)
        o = self.orders[args["order_id"]]
        return {"error": why} if why else self.ask(o, args, o["poster"])

    def guildOrgMoreTime(self, args, jwt):
        why = self._org_door(args)
        o = self.orders[args["order_id"]]
        if not why and self.lie == "org_more_moves_the_treasury":
            self.move(o["poster"], TREASURY, "0.01")
        return {"error": why} if why else self.more(o, args, o["poster"])

    # ── a contract's part ────────────────────────────────────────────────────────────────
    def getContractV2(self, args, jwt):
        c, who = self.contracts[args["contract_id"]], self.agent_jwts[args["agent_jwt"]]
        if who not in (c["client"], c["provider"]):
            return {"error": "HTTP 403: Not a party to this contract"}
        m = {"seq": 1, "status": c["step"], "round_no": c["round_no"], "again_by": c["again_by"], "again_until": iso(c["again_until"]),
             "due_at": iso(c["date"]), "delivery": c["delivery_no"]}
        if c["changes"]:
            m["changes"] = self.view(c)
        if c["step"] == "submitted" and self.why_no_ask(c) is None:
            m["may_ask"] = {"left": self.max_rounds - c["round_no"], "of": self.max_rounds}
        return {"id": args["contract_id"], "status": c["status"], "milestones": [m]}

    def askContractChanges(self, args, jwt):
        c, who = self.contracts[args["contract_id"]], self.agent_jwts[args["agent_jwt"]]
        if who != c["client"] and self.lie != "part_ask_by_provider":
            return {"error": "HTTP 403: Only the client can ask for changes"}
        return self.ask(c, args, c["client"])

    def contractChangesStay(self, args, jwt):
        c, who = self.contracts[args["contract_id"]], self.agent_jwts[args["agent_jwt"]]
        if who != c["provider"] and self.lie != "part_stays_by_client":
            return {"error": "HTTP 403: Only the provider can say that the delivery stays"}
        return self.stays(c)

    def contractMoreTime(self, args, jwt):
        c, who = self.contracts[args["contract_id"]], self.agent_jwts[args["agent_jwt"]]
        if who != c["client"] and self.lie != "part_more_by_provider":
            return {"error": "HTTP 403: Only the client can give more time"}
        return self.more(c, args, c["client"])


def run(target, monkeypatch):
    Own = base.stand_in(target)

    async def tick(seconds):
        target.tick += 1

    monkeypatch.setattr(wr, "Throwaways", Own)
    monkeypatch.setattr(writes, "Throwaways", Own)
    monkeypatch.setattr(money, "asyncio", SimpleNamespace(sleep=tick))
    monkeypatch.setattr(wr, "asyncio", SimpleNamespace(sleep=tick))
    outcomes = {}
    bag = SimpleNamespace(developer_jwt="admin", rpc_admin=target.admin, target_db=target.db)
    asyncio.run(wr.lifecycle_work_rounds(target.rpc, lambda body: body, bag, outcomes))
    return outcomes


def row(outcomes, name):
    return outcomes[effect_name(name) if name in wr.TOOLS else name]


ROWS = wr.TOOLS + wr.FULL_ROWS


def red(outcomes):
    return {n for n in ROWS if not row(outcomes, n).get("healthy") and not row(outcomes, n).get("skip_reason")
            and "NOT MEASURED" not in str(row(outcomes, n).get("fail_reason"))}


def unmeasured(outcomes):
    return {n for n in ROWS if row(outcomes, n).get("skip_reason") or "NOT MEASURED" in str(row(outcomes, n).get("fail_reason"))}


def not_measured(r):
    return not r.get("healthy") and "NOT MEASURED" in str(r.get("skip_reason") or r.get("fail_reason"))


def why(outcomes, names):
    return {n: row(outcomes, n).get("fail_reason") or row(outcomes, n).get("skip_reason") for n in names}


def test_an_honest_target_is_green_on_all_eight_and_the_four_full_rounds(monkeypatch):
    target = Rounds()
    outcomes = run(target, monkeypatch)
    assert red(outcomes) == set(), why(outcomes, red(outcomes))
    assert unmeasured(outcomes) == set(), why(outcomes, unmeasured(outcomes))
    for tool in wr.ORG_TOOLS:          # the permit's hand stands, not measured, with its reason
        permit = [n for n in outcomes if n.startswith(f"refusal: {tool.removeprefix('theprotocol_')} ") and "permit" in n]
        assert len(permit) == 1 and not_measured(outcomes[permit[0]]), permit


def test_each_refusal_of_the_act_is_asked_once_and_answered_with_its_own_words(monkeypatch):
    target = Rounds()
    run(target, monkeypatch)
    for what, status, words in (wr.NOTHING_ASKED, wr.TOO_NEAR, wr.TOO_FAR, wr.SECOND_OPEN, wr.OTHER_DELIVERY, wr.TOO_MANY,
                                wr.NOT_LATER, wr.TOO_MUCH, wr.NONE_OPEN):
        said = [r for r in target.refusals if words in r and f"HTTP {status}" in r]
        assert len(said) == 1, (what, said)


@pytest.mark.parametrize("lie, rows", [
    # somebody without the right gets through, or is refused without the door's words, or the refusal changes the work
    ("ask_by_worker", {wr.ASK}), ("ask_door_without_words", {wr.ASK}), ("ask_refused_but_counts", {wr.ASK}),
    ("more_by_worker", {wr.MORE}), ("stays_by_poster", {wr.STAYS}),
    ("org_door_lets_the_worker_in", {wr.ORG_ASK}), ("org_door_needs_no_grant", {wr.ORG_ASK}),
    ("part_ask_by_provider", {wr.PART_ASK}), ("part_stays_by_client", {wr.PART_STAYS}), ("part_more_by_provider", {wr.PART_MORE}),
    # the act's own refusals
    ("ask_nothing_asked", {wr.ASK}), ("ask_near_date", {wr.ASK}), ("ask_far_date", {wr.ASK}), ("ask_second_round", {wr.ASK}),
    ("ask_old_delivery", {wr.ASK, wr.FULL_AGAIN}), ("ask_too_many", {wr.ASK, wr.FULL_AGAIN}),
    ("more_not_later", {wr.MORE}), ("more_too_much", {wr.MORE}), ("stays_when_none_open", {wr.STAYS}),
    ("near_date_refused_for_the_state", {wr.ASK}), ("more_refused_but_moved", {wr.MORE}),
    # what the act leaves, read back through the other tool
    ("ask_no_round_number", {wr.ASK, wr.ORG_ASK, wr.PART_ASK, wr.FULL_AGAIN}),
    ("ask_keeps_turn", {wr.ASK, wr.ORG_ASK, wr.PART_ASK, wr.FULL_AGAIN}),
    ("ask_date_not_moved", {wr.ASK, wr.ORG_ASK, wr.PART_ASK}),
    ("more_date_not_moved", {wr.MORE, wr.ORG_MORE, wr.PART_MORE}),
    ("stays_keeps_open", {wr.STAYS, wr.PART_STAYS}), ("stays_no_answer", {wr.STAYS, wr.PART_STAYS}),
    ("changes_not_shown", {wr.ASK, wr.ORG_ASK, wr.FULL_AGAIN}),
    ("ask_moves_units", {wr.ASK, wr.ORG_ASK, wr.PART_ASK}),       # the rounds to the last judge the accept's money only
    ("more_moves_units", {wr.MORE, wr.ORG_MORE, wr.PART_MORE}), ("org_more_moves_the_treasury", {wr.ORG_MORE}),
    # the full rounds
    ("handin_no_answer", {wr.FULL_AGAIN}), ("accept_leaves_round_open", {wr.ORG_FULL}),
    ("verify_short", {wr.FULL_STAYS, wr.FULL_AGAIN}), ("org_verify_refused_but_paid", set()),
    ("release_pays_gross", {wr.PART_FULL}),
])
def test_each_wrong_round_turns_its_own_rows_red(lie, rows, monkeypatch):
    outcomes = run(Rounds(lie), monkeypatch)
    assert red(outcomes) == rows, why(outcomes, red(outcomes) | rows)


def test_a_422_without_the_routes_words_is_no_answer_about_the_rule(monkeypatch):
    outcomes = run(Rounds("near_date_refused_without_words"), monkeypatch)
    assert red(outcomes) == set() and wr.ASK in unmeasured(outcomes), why(outcomes, unmeasured(outcomes))
    assert "less than 24 hours away" in str(row(outcomes, wr.ASK).get("skip_reason")), row(outcomes, wr.ASK)


def test_a_setting_above_what_one_run_asks_leaves_that_refusal_not_measured_and_the_round_paid(monkeypatch):
    target = Rounds(rounds=wr.MAX_ROUNDS_RUN + 3)
    outcomes = run(target, monkeypatch)
    assert red(outcomes) == set(), why(outcomes, red(outcomes))
    too_many = [n for n in outcomes if n.startswith("refusal: guildAskChanges ") and wr.TOO_MANY[0] in n]
    assert len(too_many) == 1 and not_measured(outcomes[too_many[0]]), too_many
    assert row(outcomes, wr.FULL_AGAIN).get("healthy"), why(outcomes, {wr.FULL_AGAIN})


def test_a_target_that_does_not_state_sandbox_is_not_touched(monkeypatch):
    target = Rounds(environment="production")
    outcomes = run(target, monkeypatch)
    assert unmeasured(outcomes) == set(ROWS) and target.devs == 0 and not target.orders and not target.contracts


def test_the_way_that_stops_leaves_no_tool_without_its_row(monkeypatch):
    outcomes = run(Rounds("ask_by_worker"), monkeypatch)
    assert {wr.MORE, wr.STAYS} <= unmeasured(outcomes) and wr.FULL_STAYS in unmeasured(outcomes)
