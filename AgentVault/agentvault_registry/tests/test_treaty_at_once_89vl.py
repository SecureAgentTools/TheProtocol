"""89-VL: two payments of one agent at the same moment (federation_suite/treaty/at_once.py).

A scripted ledger that reserves what it is about to pay passes the row. One that lets both through turns it red, and so does
every other way a round can go wrong. The script that sends the two is run as it is,
against a server of this test's own.
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from collections import Counter
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from agentvault_registry.api_tests.federation_suite.treaty import at_once as O
from agentvault_registry.api_tests.federation_suite.treaty import lost_run as R
from agentvault_registry.api_tests.federation_suite.treaty import report as rp
from agentvault_registry.api_tests.federation_suite.treaty.sides import Actor, Answer

FEE = Decimal("0.1")           # on top of a local transfer; a send across costs its amount and the payee gets less


def shots(*answers):
    return [O.Shot(status, text, 1.0 + i / 1000, 2.0 + i / 1000) for i, (status, text) in enumerate(answers)]


OK, SHORT = (200, "{}"), (402, '{"detail": "Insufficient balance"}')
ONES = {"send": O.One(Decimal(20), Decimal("19.9"), Counter({"Debit": 1}), Counter({"Credit": 1})),
        "transfer": O.One(Decimal("20.1"), Decimal(20), Counter({"Moved": 1}), Counter({"Got": 1}))}


def state(payer, far=0, near=0, ev=(), far_ev=(), near_ev=(), rows=(), locked=0):
    return O.State({"liquid_balance": Decimal(str(payer)), "locked_balance": Decimal(locked)}, {"liquid_balance": Decimal(str(far))},
                   {"liquid_balance": Decimal(str(near))}, Counter(ev), Counter(far_ev), Counter(near_ev), Counter(dict(rows)))


SENT = dict(ev=["Debit"], far_ev=["Credit"], rows={"payer:completed/source": 1, "far:completed/target": 1})
BEFORE = state("20.1")
GOOD = state("0.1", far="19.9", **SENT)


def test_one_passed_one_refused_as_short_and_one_payment_on_both_ledgers_is_right():
    assert O.problems(("send", "transfer"), shots(OK, SHORT), BEFORE, GOOD, ONES) == []
    local = state(0, near=20, ev=["Moved"], near_ev=["Got"], rows={"local:completed": 1})
    assert O.problems(("send", "transfer"), shots(SHORT, (400, "Insufficient balance.")), BEFORE, local, ONES) != []
    assert O.problems(("send", "transfer"), shots(SHORT, OK), BEFORE, local, ONES) == []


@pytest.mark.parametrize("why, answers, after", [
    ("both passed", (OK, OK), state("0.1", far="39.8", **SENT)),
    ("neither passed", (SHORT, SHORT), state("20.1")),
    ("not as a short balance", (OK, (503, "outcome unknown")), GOOD),
    ("the far payee got 39.8", (OK, SHORT), state("0.1", far="39.8", **SENT)),
    ("the payer lost 40.1", (OK, SHORT), state("-20", far="19.9", **SENT)),
    ("locked_balance moved by 20", (OK, SHORT), state("0.1", far="19.9", locked=20, **SENT)),
    ("the payer's events", (OK, SHORT), state("0.1", far="19.9", **dict(SENT, ev=["Debit", "Debit"]))),
    ("the far payee's events", (OK, SHORT), state("0.1", far="19.9", **dict(SENT, far_ev=[]))),
    ("2 new row(s) far:completed/target", (OK, SHORT),
     state("0.1", far="19.9", **dict(SENT, rows={"payer:completed/source": 1, "far:completed/target": 2}))),
    ("a row stayed open", (OK, SHORT),
     state("0.1", far="19.9", **dict(SENT, rows={"payer:completed/source": 1, "far:completed/target": 1, "far:prepared/target": 1}))),
])
def test_each_way_a_round_goes_wrong_is_named(why, answers, after):
    kinds = ("send", "send") if answers == (OK, OK) else ("send", "transfer")
    assert any(why in p for p in O.problems(kinds, shots(*answers), BEFORE, after, ONES))


HD = "keeps a prepared record after an abort, 89-HD"


@pytest.mark.parametrize("kinds, answers, after", [
    (("send", "send"), (OK, SHORT), state("0.1", far="19.9", **dict(SENT, rows={
        "payer:completed/source": 1, "far:completed/target": 1, "far:prepared/target": 1}))),
    (("send", "transfer"), (SHORT, OK), state(0, near=20, ev=["Moved"], near_ev=["Got"], rows={
        "local:completed": 1, "far:prepared/target": 1})),
], ids=["the-second-send-lost", "the-send-lost-to-a-transfer"])
def test_the_record_an_aborted_send_leaves_is_said_in_its_own_words(kinds, answers, after):
    said = O.problems(kinds, shots(*answers), BEFORE, after, ONES)
    assert said == ["the paid side keeps a prepared record after an abort, 89-HD (1)"], said


@pytest.mark.parametrize("kinds, after", [
    (("send", "send"), state("0.1", far="19.9", **dict(SENT, rows={"payer:completed/source": 1, "far:prepared/target": 1}))),
    (("send", "transfer"), state("0.1", far="19.9", **dict(SENT, rows={
        "payer:completed/source": 1, "far:completed/target": 1, "far:prepared/target": 1}))),
], ids=["the-paid-send-never-ended", "no-send-was-refused"])
def test_an_open_record_that_no_abort_explains_is_not_given_that_name(kinds, after):
    said = O.problems(kinds, shots(OK, SHORT), BEFORE, after, ONES)
    assert any("a row stayed open" in p for p in said) and not any(HD in p for p in said), said


@pytest.mark.parametrize("case", [c for c in R.AT_ONCE if c.act == "at_once"], ids=lambda c: c.id)
async def test_what_a_new_payer_pays_to_be_ready_is_not_held_against_the_totals(case):
    verdict, _ = await run(case.id, Ledger(keeps=True))
    wrong = verdict.extra["wrong"]
    assert verdict.outcome == rp.FAILED and len(wrong) == 3 and all(HD in w for w in wrong), wrong


def test_an_event_no_payment_writes_is_not_counted():
    after = state("0.1", far="19.9", **dict(SENT, ev=["Debit", "FirstOfItsKind"], far_ev=["Credit", "Badge"]))
    assert O.problems(("send", "transfer"), shots(OK, SHORT), BEFORE, after, ONES) == []


def test_calls_that_did_not_overlap_are_told_apart():
    assert O.overlapped(*shots(OK, SHORT)) and not O.overlapped(O.Shot(200, "", 1.0, 2.0), O.Shot(402, "", 2.5, 3.0))


# -- the whole case against a scripted ledger -----------------------------------------------------------------------------
class Ledger:
    """Both sides' accounts, events and rows. With `reserves` a payment holds its price before the next one is looked at."""

    def __init__(self, reserves: bool = True, apart: bool = False, keeps: bool = False):
        self.reserves, self.apart, self.keeps = reserves, apart, keeps    # keeps: the paid side's record of an aborted send stays
        self.accounts, self.stores, self.rows, self.n = {}, {}, Counter(), 0
        self.seen = set()                              # an agent's first payment writes one event more, as a badge would

    def price(self, path):
        return (Decimal(20), Decimal("19.9")) if "cross" in path else (Decimal(20) + FEE, Decimal(20))

    def pay(self, request):
        path, body = request["path"], request["body"]
        payer = request["headers"]["Authorization"].split()[1][len("jwt-"):]
        payee = body.get("receiver_did") or body["receiver_agent_id"]
        debit, credit = self.price(path)
        cross = "cross" in path
        self.accounts[payer] -= debit
        self.accounts[payee] += credit
        self.stores[payer]["Debit" if cross else "Moved"] += 1
        self.stores[payee]["Credit" if cross else "Got"] += 1
        for did in (payer, payee):
            if did not in self.seen:
                self.seen.add(did)
                self.stores[did]["Debit" if did == payer else "Credit"] += 1
        for key in (("payer:completed/source", "far:completed/target") if cross else ("local:completed",)):
            self.rows[(payer, payee, key)] += 1
        return (200, "{}")

    def both(self, requests):
        seen = [self.accounts[r["headers"]["Authorization"].split()[1][4:]] for r in requests]
        out = []
        for i, r in enumerate(requests):
            payer = r["headers"]["Authorization"].split()[1][4:]
            have = self.accounts[payer] if self.reserves else seen[i]
            debit, _ = self.price(r["path"])
            if have < debit:
                out.append((402, "Insufficient balance"))
                if self.keeps and "cross" in r["path"]:
                    payee = r["body"]["receiver_did"]
                    self.rows[(payer, payee, "far:prepared/target")] += 1
            elif self.reserves or i == 0:
                out.append(self.pay(r))
            else:                                    # the second goes through as well, on the balance it saw before
                before = self.accounts[payer]
                out.append(self.pay(r))
                self.accounts[payer] = before
        if self.apart:
            return [O.Shot(s, t, i * 5.0, i * 5.0 + 1) for i, (s, t) in enumerate(out)]
        return shots(*out)


class Side:
    def __init__(self, ledger, key):
        self.ledger, self.key = ledger, key

    async def new_agent(self, tag, fund=None):
        self.ledger.n += 1
        did = f"did:theprotocol:{self.key.lower()}.test:{tag}-{self.ledger.n}"
        self.ledger.accounts[did], self.ledger.stores[did] = Decimal(fund or 0), Counter()
        return Actor(self.key, did, f"jwt-{did}", tag)

    async def fund(self, who, amount):
        self.ledger.accounts[who.did] += Decimal(amount)

    async def tool(self, name, args, *, admin=False, label=None):
        if name == "getMyBalance":
            return {"liquid_balance": str(self.ledger.accounts[args["agent_jwt"][4:]]), "locked_balance": "0"}, None
        did = args["path"].rsplit("/", 1)[-1]
        return [{"event_type": t} for t, n in self.ledger.stores[did].items() for _ in range(n)], None

    async def delta(self):
        return 0.0

    async def rest(self, method, path, **kw):                  # what _hired asks: the public card, the mirrored payee
        did = (kw.get("params") or {}).get("q")
        return Answer(200, "", {"items": [{"agent_did": did, "is_bonded": True}]})


class Hands:
    def __init__(self, ledger):
        self.ledger, self.fired = ledger, []

    async def fire(self, side, requests):
        self.fired.append((side, [r["path"].rsplit("/", 1)[-1] for r in requests]))
        if len(requests) == 1:
            return shots(self.ledger.pay(requests[0]))
        return self.ledger.both(requests)

    async def rows(self, payer_side, far_side, payer, far, near):
        return Counter({k: n for (p, q, k), n in self.ledger.rows.items() if p == payer and q in (far, near)})


async def run(case_id, ledger, rounds=3):
    async def sleep(_):
        return None

    async def bond(*_):
        return None
    case = next(c for c in R.AT_ONCE if c.id == case_id)
    hands = Hands(ledger)
    a, b = Side(ledger, "A"), Side(ledger, "B")
    return await O.run_at_once(a, b, hands, case, sleep=sleep, bond=bond, rounds=rounds), hands


ONCE = tuple(c for c in R.AT_ONCE if c.act in O.KINDS)
GRANTS = tuple(c for c in R.AT_ONCE if c.act == "grants")


def test_the_operator_pair_holds_both_kinds_both_ways_with_20_units_and_no_lane():
    assert sorted(c.payer for c in GRANTS) == ["a", "b"] and all(c.lost == 0 and c.pair == "operator" for c in GRANTS) and O.TEN == 10
    assert set(R.cases_of("operator", "ten_first")) == set(GRANTS)
    assert sorted((c.act, c.payer) for c in ONCE) == [("at_once", "a"), ("at_once", "b"), ("at_once_local", "a"), ("at_once_local", "b")]
    assert all(c.pair == "operator" and c.lost == 0 and c.amount == "20" for c in ONCE) and O.ROUNDS == 10
    assert set(R.cases_of("operator", "at_once")) == set(ONCE + GRANTS) and set(ONCE + GRANTS) <= set(R.cases_of("operator"))
    assert not set(ONCE) & set(R.cases_of("partner")) and all(c.act in O.KINDS for c in ONCE)


@pytest.mark.parametrize("case", ONCE, ids=lambda c: c.id)
async def test_a_ledger_that_reserves_passes_the_row(case):
    verdict, hands = await run(case.id, Ledger())
    assert verdict.outcome == rp.PASSED, (verdict.got, verdict.reason)
    assert [side for side, paths in hands.fired if len(paths) == 2] == [case.payer] * 3


@pytest.mark.parametrize("case", ONCE, ids=lambda c: c.id)
async def test_a_ledger_that_lets_both_through_turns_the_row_red(case):
    verdict, _ = await run(case.id, Ledger(reserves=False))
    assert verdict.outcome == rp.FAILED and "both passed" in verdict.got, (verdict.got, verdict.reason)


async def test_a_payer_is_funded_with_what_the_dearer_of_the_two_costs():
    verdict, _ = await run("send/at_once_send_and_transfer_a_pays", Ledger())
    assert Decimal(verdict.extra["funds"]) == Decimal(20) + FEE


async def test_calls_that_never_overlapped_are_not_a_pass():
    verdict, _ = await run("send/at_once_two_sends_a_pays", Ledger(apart=True))
    assert verdict.outcome == rp.NOT_MEASURED and "did not overlap" in verdict.reason


async def test_without_hands_the_case_is_not_measured_and_no_lane_is_asked_for():
    rows = await R.run_cases(None, None, lambda side: pytest.fail("a lane was asked for"), ONCE[:1])
    assert rows[0].outcome == rp.NOT_MEASURED and "nothing to fire" in rows[0].reason


def test_the_script_that_sends_the_two_sends_them_together_and_says_each_answer():
    arrived = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            arrived.append(time.monotonic())
            self.rfile.read(int(self.headers["Content-Length"]))
            time.sleep(0.3)
            code = 200 if self.path == "/one" else 402
            self.send_response(code)
            self.end_headers()
            self.wfile.write(json.dumps({"detail": "Insufficient balance" if code == 402 else "ok"}).encode())

        def log_message(self, *a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        script = O._FIRE.replace("127.0.0.1:8000", f"127.0.0.1:{server.server_port}")
        requests = [{"path": p, "body": {}, "headers": {"Content-Type": "application/json"}} for p in ("/one", "/two")]
        done = subprocess.run([sys.executable, "-c", script], input=json.dumps(requests), capture_output=True, text=True, timeout=60)
    finally:
        server.shutdown()
    got = [O.Shot(**s) for s in json.loads(done.stdout.split("SHOTS ", 1)[1])]
    assert [s.passed for s in got] == [True, False] and got[1].short and O.overlapped(*got)
    assert abs(arrived[0] - arrived[1]) < 0.2


async def test_the_hands_keep_the_token_off_the_command_line_and_refuse_a_strange_did():
    calls = []

    def fake(argv, stdin=""):
        calls.append((argv, stdin))
        return "SHOTS " + json.dumps([{"status": 200, "text": "", "sent": 1, "done": 2}]) if "-i" in argv else "completed/source|2\n"

    hands = O.Hands({"a": "reg-a"}, {"a": "db-a", "b": "db-b"}, run=fake)
    await hands.fire("a", [O.request_for("send", "SECRET.jwt", "did:x:y:z1", "did:x:y:z2", "20")])
    assert "SECRET.jwt" not in " ".join(calls[0][0]) and "SECRET.jwt" in calls[0][1]
    rows = await hands.rows("a", "b", "did:theprotocol:p.q:1234", "did:theprotocol:p.q:5678", "did:theprotocol:p.q:9012")
    assert rows == {"payer:completed/source": 2, "far:completed/source": 2, "local:completed/source": 2}
    with pytest.raises(RuntimeError, match="unexpected form"):
        await hands.rows("a", "b", "did:x:y' OR '1'='1", "did:theprotocol:p.q:5678", "did:theprotocol:p.q:9012")


# -- ten first grants at once ------------------------------------------------------------------------------------------------
def made(n=10, sent=1.0, start=0, **over):
    return [dict({"step": "create", "status": 201, "did": f"did:theprotocol:a.test:g{i}", "funding": "funded", "sent": sent,
                  "done": sent + 1}, **over) for i in range(start, start + n)]


ONE = Decimal(1000)                                                             # what one first grant made alone gives


def booked(agents, amount=1000, sums=None):
    out = [(m["did"], str(i), Decimal(amount), Decimal(0 if sums is None else sums.get(i, 0))) for i, m in enumerate(agents)]
    return out, {m["did"]: Decimal(amount) for m in agents}


def test_ten_made_ten_paid_and_every_booking_at_zero_is_right():
    agents = made()
    assert O.grant_problems(agents, *booked(agents), ONE) == []


def test_a_grant_paid_out_of_two_accounts_is_one_grant():
    agents = made()
    bookings, balances = booked(agents)
    did = agents[0]["did"]                                    # first the fee account, then the treasury: two bookings
    bookings = [(did, "90", Decimal("0.51"), Decimal(0)), (did, "91", Decimal("999.49"), Decimal(0))] + bookings[1:]
    assert O.grant_problems(agents, bookings, balances, ONE) == []


def test_ten_that_were_all_paid_twice_are_named_though_they_agree():
    agents = made()
    bookings, _ = booked(agents)
    bookings += [(a, t + "x", n, x) for a, t, n, x in bookings]
    said = O.grant_problems(agents, bookings, {m["did"]: 2 * ONE for m in agents}, ONE)
    assert said == ["10 of 10 were paid more than once: one first grant gives 1000"]


def test_a_grant_the_treasury_did_not_pay_is_named():
    agents = made()
    said = O.grant_problems(agents, *booked(agents, sums={3: 1000}), ONE)  # both agents of one moment paid, the treasury once
    assert said == ["1 grant booking(s) do not add up to zero: 1000 more was given than taken"]


@pytest.mark.parametrize("why", ["an agent was not made", "1 of 10 were not paid", "paid more than once", "the grants differ",
                                 "hold something else"])
def test_each_other_way_ten_grants_go_wrong_is_named(why):
    agents = made()
    bookings, balances = booked(agents)
    if why == "an agent was not made":
        agents[2] = {"step": "create", "status": 500, "text": "boom", "sent": 1, "done": 2}
        bookings = [b for b in bookings if b[0] != "did:theprotocol:a.test:g2"]
    elif why == "1 of 10 were not paid":
        bookings = bookings[1:]
    elif why == "paid more than once":
        bookings = bookings + [(agents[0]["did"], "99", Decimal(1000), Decimal(0))]
    elif why == "the grants differ":
        bookings = [(a, t, Decimal(1) if t == "0" else n, x) for a, t, n, x in bookings]
    else:
        balances[agents[4]["did"]] = Decimal(0)
    assert any(why in p for p in O.grant_problems(agents, bookings, balances, ONE))


class GrantHands:
    """The first call makes the one agent that is alone, the second the ten; `sums` and `stuck` speak of the ten."""

    def __init__(self, sums=None, stuck=0, sent_apart=False, alone_sums=None):
        self.sums, self.stuck, self.apart, self.asked = sums, stuck, sent_apart, []
        self.alone_sums, self.all = alone_sums, []

    async def create_at_once(self, side, developers):
        self.asked.append((side, [sorted(d) for d in developers]))
        out = made(len(developers), start=len(self.all))
        if len(developers) > 1:
            if self.apart:
                out = [dict(m, sent=i * 3.0, done=i * 3.0 + 1) for i, m in enumerate(out)]
            for i in range(self.stuck):
                out[i] = {"step": "sign-in", "status": 401}
        self.all += out
        return out

    async def grants(self, side, dids):
        agents = [m for m in self.all if m.get("did") in dids]
        return booked(agents, sums=self.sums if len(agents) > 1 else self.alone_sums)


async def grant_run(hands, side="a"):
    retired, deleted = [], []

    async def register(rig, label, admin, tag, owners, *, name, email):
        owners.append((f"{label}~{name}", f"pw-{name}"))

    async def retire(rig, label, did):
        retired.append((label, did))
        return None, None

    async def delete(rig, owners):
        deleted.extend(owners)
        return []

    async def sleep(_):
        return None
    a, b = Side(Ledger(), "A"), Side(Ledger(), "B")
    a.rig = b.rig = None
    a.agent_label, b.agent_label, a.admin, b.admin = "sandbox-A", "sandboxalpha", "sandbox-A-admin", "sandboxalpha-admin"
    case = next(c for c in GRANTS if c.payer == side)
    verdict = await O.run_grants(a, b, hands, case, sleep=sleep, register=register, retire=retire, delete=delete)
    return verdict, retired, deleted


@pytest.mark.parametrize("side", ["a", "b"])
async def test_the_row_passes_and_gives_every_agent_and_developer_back(side):
    hands = GrantHands()
    verdict, retired, deleted = await grant_run(hands, side)
    assert verdict.outcome == rp.PASSED, (verdict.got, verdict.reason)
    assert hands.asked == [(side, [["email", "name", "password"]] * n) for n in (1, 10)]   # one alone, then ten at once
    assert len(deleted) == 11 and [r[1] for r in retired] == [m["did"] for m in hands.all]
    assert verdict.extra["grant"] == ["1000"]
    assert [r[0] for r in retired] == [o for o, _ in deleted]                  # each agent by its own developer
    assert all(o.startswith("sandbox-A~" if side == "a" else "sandboxalpha~") for o, _ in deleted)


@pytest.mark.parametrize("hands, outcome, words", [
    (dict(sums={0: 1000}), rp.FAILED, "do not add up to zero"), (dict(stuck=2), rp.NOT_MEASURED, "did not get as far"),
    (dict(sent_apart=True), rp.NOT_MEASURED, "not all on their way"),
    (dict(alone_sums={0: 1000}), rp.FAILED, "one agent made alone")], ids=["one-sided", "no-sign-in", "apart", "alone-one-sided"])
async def test_the_row_is_red_or_not_measured_and_still_gives_back(hands, outcome, words):
    verdict, retired, deleted = await grant_run(GrantHands(**hands))
    assert verdict.outcome == outcome and words in (verdict.got + verdict.reason) and len(deleted) == 11
    assert len(retired) == (1 if "alone_sums" in hands else 9 if hands.get("stuck") else 11)   # every agent that was made


def test_the_script_that_makes_ten_creates_them_together_and_passes_no_secret_on():
    arrived, all_nine = [], threading.Barrier(9, timeout=20)    # no create is answered before all nine have arrived

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"] or 0))
            code, out = 200, {"access_token": "T"}
            if self.path.endswith("login") and b"username=nobody" in body:
                code, out = 401, {"detail": "no"}
            elif self.path.endswith("request-token"):
                out = {"bootstrap_token": "BOOT"}
            elif self.path.endswith("create_agent"):
                try:
                    all_nine.wait()
                    arrived.append(self.path)
                except threading.BrokenBarrierError:
                    pass
                name = json.loads(body)["agent_name"]
                code, out = 201, {"agent_did": f"did:x:y:{name}", "client_secret": "AGENT-SECRET", "initial_funding_status": "funded",
                                  "faucet_transaction_id": "t1", "did_jwt_private_key": "PRIVATE-KEY"}
                assert self.headers["Bootstrap-Token"] == "BOOT"
            self.send_response(code)
            self.end_headers()
            self.wfile.write(json.dumps(out).encode())

        def log_message(self, *a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        script = O._ONBOARD.replace("127.0.0.1:8000", f"127.0.0.1:{server.server_port}")
        devs = [{"name": f"n{i}", "email": f"n{i}@x.dev", "password": "PW-SECRET"} for i in range(9)]
        devs.append({"name": "n9", "email": "nobody@x.dev", "password": "PW-SECRET"})
        done = subprocess.run([sys.executable, "-c", script], input=json.dumps(devs), capture_output=True, text=True, timeout=60)
    finally:
        server.shutdown()
    assert not done.stderr and not any(s in done.stdout for s in ("AGENT-SECRET", "PRIVATE-KEY", "PW-SECRET", "BOOT"))
    out = json.loads(done.stdout.split("MADE ", 1)[1])
    assert [m["step"] for m in out] == ["create"] * 9 + ["sign-in"] and [m["did"] for m in out[:9]] == [f"did:x:y:n{i}" for i in range(9)]
    assert len(arrived) == 9, "the nine creates were not on their way at once"
    assert max(m["sent"] for m in out[:9]) < min(m["done"] for m in out[:9])


async def test_the_grant_read_asks_the_ledger_for_the_whole_transaction():
    asked = []

    def fake(argv, stdin=""):
        asked.append(argv[-1])
        return ("did:theprotocol:a.test:g1|77|1000.000000000000000000|1000.000000000000000000\n" if "balance_ledger_journal" in argv[-1]
                else "did:theprotocol:a.test:g1|1000.000000000000000000\n")

    hands = O.Hands({"a": "reg"}, {"a": "db"}, run=fake)
    bookings, balances = await hands.grants("a", ["did:theprotocol:a.test:g1"])
    assert bookings == [("did:theprotocol:a.test:g1", "77", Decimal(1000), Decimal(1000))] and balances == {"did:theprotocol:a.test:g1": 1000}
    assert "x.txid = j.txid" in asked[0] and "reward_genesis_grant" in asked[0]
    assert await hands.grants("a", []) == ([], {})
    with pytest.raises(RuntimeError, match="unexpected form"):
        await hands.grants("a", ["x'; --"])

