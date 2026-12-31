"""90-MT (point 3): the treaty suite's rows for contracts and the Guild while they are on at both registries (treaty/open_acts.py).

A scripted pair of registries pays like the product does: an offer is escrowed at the client's home and reaches the provider's
registry as a replica, the release pays the provider at its home less a fee, a second release is refused; an order is paid to a worker
of the other registry on its acceptance, and a second bid on the paid order is refused. One lie at a time must turn exactly its own row
red, and a row that could not prepare or read must say "not measured", never passed.
"""
from __future__ import annotations

import asyncio
from decimal import Decimal
from typing import Any, Dict, List, Optional

import pytest

from agentvault_registry.api_tests.federation_suite.treaty import open_acts as O
from agentvault_registry.api_tests.federation_suite.treaty import report as rp
from agentvault_registry.api_tests.federation_suite.treaty import rows as rw
from agentvault_registry.api_tests.federation_suite.treaty.refused import Ctx, Row
from agentvault_registry.api_tests.federation_suite.treaty.sides import Actor, Answer

# what one unit brings across the booth, by the payer's home: the pair's real form (1 SBXA brought 0.986025 PTN, 1 PTN 1.004056 SBXA)
BRINGS = {"A": Decimal("0.986"), "B": Decimal("1.004")}


def refusal(words: str):
    return {"_text": words}, words


class World:
    def __init__(self, lie: str = "", *, unfundable: str = "", unreadable_ledger: bool = False):
        self.lie, self.unfundable, self.unreadable_ledger = lie, unfundable, unreadable_ledger
        self.n = 0
        self.balance: Dict[str, Decimal] = {}
        self.deals: Dict[str, Dict[str, Any]] = {}
        self.cancelled: List[str] = []
        self.bonded: List[str] = []
        self.off: Dict[str, Decimal] = {"A": Decimal(0), "B": Decimal(0)}
        self.slept = 0.0

    async def sleep(self, s: float) -> None:
        self.slept += s

    async def bond(self, side: "Side", who: Actor) -> None:
        self.bonded.append(who.did)

    def home_of(self, did: str) -> str:
        return did.split(":")[1]

    def pay(self, deal: Dict[str, Any], *, again: bool = False) -> None:
        amount = Decimal(deal["amount"])
        if self.lie in ("pays_nothing_c", "pays_nothing_g") and deal["act"] == self.lie[-1]:
            return
        credit = amount * BRINGS[self.home_of(deal["payer"])]
        if deal["act"] == "c" and self.lie in ("pays_twice_the_sum", "pays_half"):
            credit = amount * (2 if self.lie == "pays_twice_the_sum" else Decimal("0.5"))
        self.balance[deal["payee"]] += credit
        if self.lie == "payer_gains" and deal["act"] == "c":
            self.balance[deal["payer"]] += Decimal("0.5")
        if self.lie == "ledger_off_after_payment" and deal["act"] == "c" and not again:
            self.off[self.home_of(deal["payer"])] = Decimal("0.5")


class Side:
    def __init__(self, world: World, key: str):
        self.world, self.key = world, key
        self.name, self.base_url, self.names = f"Registry {key}", f"https://registry-{key.lower()}.test", []

    async def new_agent(self, tag: str, fund: Optional[str] = None) -> Actor:
        if self.world.unfundable == self.key:
            raise RuntimeError(f"fund-agent on {self.key} answered 503: the treasury is resting")
        self.world.n += 1
        did = f"did:{self.key}:{self.world.n}"
        self.world.balance[did] = Decimal(fund or 0)
        return Actor(self.key, did, f"jwt-{did}", tag)

    async def balance(self, who: Actor) -> Decimal:
        return self.world.balance[who.did]

    async def delta(self) -> Optional[float]:
        if self.world.unreadable_ledger and self.key == "B":
            return None
        return float(self.world.off[self.key])

    async def rest(self, method, path, *, body=None, params=None, jwt=None, headers=None) -> Answer:
        if (method, path) == ("GET", "/.well-known/registry-card.json"):
            return Answer(200, "card", {"identity": {"public_url": self.base_url}})
        assert (method, path) == ("POST", "/api/v1/contracts/v2")
        if self.world.lie == "offer_refused":
            return Answer(403, "contracts across networks are off")
        payer = jwt[len("jwt-"):]
        assert self.world.home_of(payer) == self.key and self.world.home_of(body["provider_did"]) != self.key
        cid = f"ctr_{len(self.world.deals) + 1}"
        self.world.balance[payer] -= Decimal(body["total_amount"])
        self.world.deals[cid] = {"act": "c", "payer": payer, "payee": body["provider_did"], "amount": body["total_amount"],
                                 "home": self.key, "reads": 0, "state": "offered"}
        return Answer(200, "offered", {"id": cid})

    async def tool(self, name: str, args: Dict[str, Any], **kw):
        w, deals = self.world, self.world.deals
        me = (args.get("agent_jwt") or "")[len("jwt-"):]
        if name == "getContractV2":
            d = deals[args["contract_id"]]
            if self.key != d["home"]:
                d["reads"] += 1
                return {"replica": w.lie != "no_replica" and d["reads"] >= 2}, None
            return {"milestones": [{"seq": 1, "status": "submitted" if d["state"] == "submitted" else d["state"]}]}, None
        if name == "acceptContractFederated":
            if w.lie == "accept_refused":
                return {"error": "HTTP 403: the provider may not accept here"}, None
            deals[args["contract_id"]]["state"] = "accepted"
            return {"ok": True}, None
        if name == "submitContractWorkFederated":
            deals[args["contract_id"]]["state"] = "submitted"
            return {"ok": True}, None
        if name == "releaseContractMilestone":
            d = deals[args["contract_id"]]
            assert self.key == d["home"] and me == d["payer"]
            if d["state"] == "released":
                if w.lie == "second_release_answered":
                    return {"ok": True, "already": "released"}, None
                if w.lie == "second_release_pays":
                    w.pay(d, again=True)
                w.off[self.key] = Decimal(0)
                return refusal("HTTP 409: Milestone is not submitted (already releasing/released?)")
            if w.lie == "release_refused":
                return refusal("HTTP 403: Only the client can release")
            d["state"] = "released"
            w.pay(d)
            return {"ok": True}, None
        if name == "guildPostOrder":
            oid = f"gwo_{len(deals) + 1}"
            w.balance[me] -= Decimal(args["bounty"])
            deals[oid] = {"act": "g", "payer": me, "amount": args["bounty"], "home": self.key, "state": "open", "bids": []}
            return {"order_id": oid}, None
        if name == "guildCrossRegistryBid":
            d = deals[args["order_id"]]
            assert args["target_registry_url"] == f"https://registry-{d['home'].lower()}.test" and self.key != d["home"]
            if args["action"] == "bid":
                if d["state"] == "paid":
                    if w.lie == "second_bid_answered":
                        return {"ok": True}, None
                    return refusal("HTTP 409: the order is not open for bids")
                if w.lie == "bid_refused":
                    return refusal("HTTP 403: Guild work across networks is off")
                d["payee"] = me
                if w.lie != "bid_never_lands":
                    d["bids"].append({"id": 7, "bidder_did": me})
                return {"ok": True}, None
            assert d["state"] == "awarded"
            d["state"] = "delivered"
            return {"ok": True}, None
        if name == "guildGetOrder":
            return {"bids": deals[args["order_id"]]["bids"]}, None
        if name == "guildAward":
            if w.lie == "award_refused":
                return refusal("HTTP 503: the partner's ledger gave no room")
            deals[args["order_id"]]["state"] = "awarded"
            return {"ok": True}, None
        if name == "guildVerify":
            d = deals[args["order_id"]]
            assert d["state"] == "delivered"
            d["state"] = "paid"
            w.pay(d)
            return {"ok": True}, None
        if name == "guildCancelOrder":
            w.cancelled.append(args["order_id"])
            return {"ok": True}, None
        raise AssertionError(f"unscripted tool {name}")


def run(world: World, modes: Optional[Dict[str, str]] = None) -> Dict[str, rp.Verdict]:
    ctx = Ctx(Side(world, "A"), Side(world, "B"))
    ctx.modes = modes if modes is not None else {"contracts": "on", "guild": "on", "a2a": "off", "audit_grants": "off"}
    got = asyncio.run(O.run_open(ctx, sleep=world.sleep, bond=world.bond, settle=30.0))
    out = {v.id: v for v in got}
    assert len(out) == len(got), "every row once"
    world.ctx = ctx
    return out


def rid(act: str, d: str, part: str) -> str:
    return f"{act}/open/{d}/{part}"


ALL = {rid(act, d, part) for act in O.ACTS for d in ("a_to_b", "b_to_a") for part in O.PARTS}


def red(out: Dict[str, rp.Verdict]) -> set:
    return {k for k, v in out.items() if v.outcome == rp.FAILED}


def test_a_pair_that_works_is_green_in_every_row_both_ways():
    w = World()
    out = run(w)
    assert set(out) == ALL
    for k, v in out.items():
        want = rp.REFUSED_AS_EXPECTED if k.endswith("/refusal") else rp.PASSED
        assert v.outcome == want, (k, v.got, v.reason)
        assert v.kind == "row" and v.extra["act"] in O.ACTS
    assert out[rid("contracts", "a_to_b", "offer")].extra["covers"] == list(O.covers_of("contracts"))
    assert O.covers_of("contracts") and O.covers_of("guild"), "the refused table's rows the open rows stand for"
    assert out[rid("guild", "b_to_a", "payment")].extra["direction"] == "B pays A"
    assert "a rise of 0.986 for 1" in out[rid("contracts", "a_to_b", "payment")].got, "the rise is read, at the booth's rate"
    assert "a rise of 1.004 for 1" in out[rid("guild", "b_to_a", "payment")].got, "more than the sum is right between two units"
    assert len(w.bonded) == 4 and w.cancelled == [], "every payee bonded; no order left to take back"


# one lie: the rows it must turn red (and only those); the rows after a red one in the same walk say "not measured"
LIES = {
    "offer_refused": ({rid("contracts", d, "offer") for d in ("a_to_b", "b_to_a")}, "contracts"),
    "no_replica": ({rid("contracts", d, "offer") for d in ("a_to_b", "b_to_a")}, "contracts"),
    "accept_refused": ({rid("contracts", d, "offer") for d in ("a_to_b", "b_to_a")}, "contracts"),
    "release_refused": ({rid("contracts", d, "payment") for d in ("a_to_b", "b_to_a")}, "contracts"),
    "pays_nothing_c": ({rid("contracts", d, "payment") for d in ("a_to_b", "b_to_a")}, "contracts"),
    "pays_twice_the_sum": ({rid("contracts", d, "payment") for d in ("a_to_b", "b_to_a")}, "contracts"),
    "pays_half": ({rid("contracts", d, "payment") for d in ("a_to_b", "b_to_a")}, "contracts"),
    "payer_gains": ({rid("contracts", d, "payment") for d in ("a_to_b", "b_to_a")}, "contracts"),
    "ledger_off_after_payment": ({rid("contracts", d, "payment") for d in ("a_to_b", "b_to_a")}, "contracts"),
    "second_release_answered": ({rid("contracts", d, "refusal") for d in ("a_to_b", "b_to_a")}, "contracts"),
    "second_release_pays": ({rid("contracts", d, "refusal") for d in ("a_to_b", "b_to_a")}, "contracts"),
    "bid_refused": ({rid("guild", d, "offer") for d in ("a_to_b", "b_to_a")}, "guild"),
    "bid_never_lands": ({rid("guild", d, "offer") for d in ("a_to_b", "b_to_a")}, "guild"),
    "award_refused": ({rid("guild", d, "payment") for d in ("a_to_b", "b_to_a")}, "guild"),
    "pays_nothing_g": ({rid("guild", d, "payment") for d in ("a_to_b", "b_to_a")}, "guild"),
    "second_bid_answered": ({rid("guild", d, "refusal") for d in ("a_to_b", "b_to_a")}, "guild"),
}


@pytest.mark.parametrize("lie", sorted(LIES))
def test_each_way_of_being_wrong_turns_its_own_rows_red(lie):
    want, act = LIES[lie]
    w = World(lie)
    out = run(w)
    assert red(out) == want, {k: out[k].got for k in red(out)}
    for k, v in out.items():
        if k in want:
            continue
        later = v.extra["act"] == act and O.PARTS.index(v.extra["part"]) > O.PARTS.index(next(iter(want)).rsplit("/", 1)[1])
        if later and v.outcome == rp.NOT_MEASURED:      # the walk stopped at the red row: the rows after it say why
            assert "ended the walk" in v.reason or "did not happen" in v.reason, (k, v.reason)
        else:
            assert v.outcome in (rp.PASSED, rp.REFUSED_AS_EXPECTED), (k, v.outcome, v.got, v.reason)


def test_an_order_the_walk_leaves_open_is_cancelled_again():
    w = World("award_refused")
    run(w)
    assert sorted(w.cancelled) == sorted(oid for oid, d in w.deals.items() if d["act"] == "g")
    assert not w.ctx.note.get("open_orders")


def test_an_act_that_is_off_or_unread_runs_none_of_its_rows():
    out = run(World(), {"contracts": "off", "guild": "on"})
    assert {k.split("/")[0] for k in out} == {"guild"}
    out = run(World(), {"contracts": "unread", "guild": "off"})
    assert out == {}


def test_agents_that_cannot_be_made_leave_their_rows_not_measured_with_the_cause():
    out = run(World(unfundable="B"))
    for k, v in out.items():
        assert v.outcome == rp.NOT_MEASURED, k
        assert "the treasury is resting" in v.reason


def test_a_ledger_that_cannot_be_read_is_not_measured_never_passed():
    out = run(World(unreadable_ledger=True))
    assert red(out) == set()
    assert all(v.outcome == rp.NOT_MEASURED and "could not be read" in v.reason for v in out.values())


def test_the_refused_rows_of_an_open_act_give_way_and_nothing_else_does():
    table = rw.table()
    guild_bid = next(r for r in table if r.act_key == "guild" and not r.works_alone)
    offer = next(r for r in table if r.act_key == "contracts" and not r.works_alone)
    a2a = next(r for r in table if r.act_key == "a2a")
    verdicts = [rp.Verdict(guild_bid.id, "row", rp.NOT_MEASURED, reason="the guild switch is on"),
                rp.Verdict(offer.id, "row", rp.FAILED, got="answered 500"),
                rp.Verdict(a2a.id, "row", rp.NOT_MEASURED, reason="the a2a switch could not be read")]
    kept = O.supersede(verdicts, table, ["guild", "contracts"])
    assert [v.id for v in kept] == [offer.id, a2a.id], "a failure stays, an act not opened stays"
    assert O.supersede(verdicts, table, []) == verdicts


# -- the runner: the open rows join the page, and the refused row of an open act gives way --------------------------------------

def _runner(monkeypatch, modes, opened_rows):
    from agentvault_registry.api_tests.federation_suite.treaty import runner as tr
    called: Dict[str, Any] = {"open": 0}

    async def card(side):
        return {"identity": {}, "federation": {}}

    async def read_modes(a, b):
        return dict(modes)

    async def run_rows(ctx, table):
        return [rp.Verdict(r.id, "row", rp.NOT_MEASURED if (ctx.act_is_open(r.act_key) and not r.works_alone) else rp.REFUSED_AS_EXPECTED,
                           reason="the switch is on" if ctx.act_is_open(r.act_key) else "") for r in table]

    async def run_open(ctx, **kw):
        called["open"] += 1
        return list(opened_rows)

    async def state_row(*a):
        return rp.Verdict("life/state", rp.DATA, rp.PASSED)

    async def nothing(*a, **k):
        return []
    monkeypatch.setattr(tr, "_card", card)
    monkeypatch.setattr(tr, "FederationTestRig", lambda: object())
    monkeypatch.setattr(tr.relation, "offered", lambda *a, **k: (True, ""))
    monkeypatch.setattr(tr.refused, "read_modes", read_modes)
    monkeypatch.setattr(tr.refused, "run_rows", run_rows)
    monkeypatch.setattr(tr.open_acts, "run_open", run_open)
    monkeypatch.setattr(tr, "_state_row", state_row)
    monkeypatch.setattr(tr.throwaways, "begin", lambda rig: None)
    monkeypatch.setattr(tr.throwaways, "close", nothing)
    monkeypatch.setattr(tr.own_developer, "retire", nothing)
    return tr, called


def test_the_runner_puts_the_open_rows_in_place_of_the_refused_row_of_an_open_act(monkeypatch):
    open_row = rp.Verdict(rid("guild", "a_to_b", "offer"), "row", rp.PASSED, mark="works")
    tr, called = _runner(monkeypatch, {"guild": "on", "contracts": "off", "a2a": "off", "audit_grants": "off"}, [open_row])
    res = asyncio.run(tr.run_treaty_suite(checks=False, fixtures_on=False))
    names = [r["name"] for r in res["results"]]
    guild_bid = next(r.id for r in rw.table() if r.act_key == "guild" and not r.works_alone)
    offer = next(r.id for r in rw.table() if r.act_key == "contracts" and not r.works_alone)
    assert called["open"] == 1
    assert f"treaty_suite: row/{open_row.id}" in names
    assert f"treaty_suite: row/{guild_bid}" not in names, "the guild act is on: its refused row gives way to the open rows"
    assert f"treaty_suite: row/{offer}" in names, "the contracts act is off: its refused row stays"


def test_after_the_end_of_the_treaty_no_open_row_runs(monkeypatch):
    tr, called = _runner(monkeypatch, {"guild": "on", "contracts": "on"}, [rp.Verdict("x", "row", rp.PASSED)])
    res = asyncio.run(tr.run_treaty_suite(checks=False, fixtures_on=False, phase="ended"))
    assert called["open"] == 0 and not any("/open/" in r["name"] for r in res["results"])


# -- the payee bonds itself (90-MT point 3, after the treaty run of V0690: the admin's bonding of an agent of the run's own account met 404)
class BondSide:
    """One registry as bond_itself meets it: the bond posture, the treasury's grant, the agent's own deposit."""
    def __init__(self, cfg=None, *, cfg_status: int = 200, deposit=None, deposit_refused: Optional[str] = None, fund_fails: bool = False):
        self.key, self.cfg, self.cfg_status = "B", cfg, cfg_status
        self.deposit, self.deposit_refused, self.fund_fails = deposit, deposit_refused, fund_fails
        self.funded: List[tuple] = []
        self.calls: List[tuple] = []

    async def rest(self, method, path, **kw) -> Answer:
        assert (method, path) == ("GET", "/api/v1/reputation-bond/config") and not kw
        return Answer(self.cfg_status, str(self.cfg), self.cfg)

    async def fund(self, who: Actor, amount: str) -> None:
        if self.fund_fails:
            raise RuntimeError("fund-agent on B answered 503: the treasury is resting")
        self.funded.append((who.did, amount))

    async def tool(self, name, args, **kw):
        self.calls.append((name, dict(args), kw))
        return self.deposit, self.deposit_refused


PAYEE = Actor("B", "did:B:7", "jwt-did:B:7", "open-guild-payee")


def bond(side: BondSide):
    return asyncio.run(O.bond_itself(side, PAYEE))


def test_the_open_rows_bond_their_payee_by_itself():
    import inspect
    assert inspect.signature(O.run_open).parameters["bond"].default is O.bond_itself


def test_an_enforcing_registry_funds_the_bond_and_the_agent_deposits_it_with_its_own_sign_in():
    side = BondSide({"mode": "enforce", "amount": "250"}, deposit={"status": "locked", "amount": "250"})
    assert bond(side) == "locked"
    assert side.funded == [("did:B:7", "252.500000")], "the bond and one hundredth more, to the payee"
    assert side.calls == [("depositReputationBond", {"agent_jwt": "jwt-did:B:7", "amount": 250}, {})], \
        "the agent's own deposit, on the agent surface (no admin, no other account's label)"


def test_a_bond_with_a_fraction_is_deposited_in_whole_units_rounded_up():
    side = BondSide({"mode": "enforce", "amount": "12.5"}, deposit={"status": "matured"})
    assert bond(side) == "matured"
    assert side.funded == [("did:B:7", "13.130000")] and side.calls[0][1]["amount"] == 13


@pytest.mark.parametrize("mode", ["off", "warn", None])
def test_a_registry_that_asks_no_bond_bonds_nothing(mode):
    side = BondSide({"mode": mode, "amount": "250"} if mode else {"amount": "250"})
    assert bond(side) == f"skipped:mode={mode or 'off'}"
    assert side.funded == [] and side.calls == []


@pytest.mark.parametrize("side, words", [
    (BondSide(None, cfg_status=503), "could not be read on B: HTTP 503"),
    (BondSide({"mode": "enforce", "amount": None}), "names no amount"),
    (BondSide({"mode": "enforce", "amount": "NaN"}), "names no amount"),
    (BondSide({"mode": "enforce", "amount": "250"}, deposit={"status": "pending"}), "left status='pending'"),
    (BondSide({"mode": "enforce", "amount": "250"}, deposit={"_text": "HTTP 404: No agent"}, deposit_refused="HTTP 404: No agent did:B:7"),
     "HTTP 404: No agent did:B:7"),
    (BondSide({"mode": "enforce", "amount": "250"}, fund_fails=True), "the treasury is resting"),
], ids=["posture_unread", "no_amount", "amount_not_a_number", "bond_not_locked", "deposit_refused", "grant_refused"])
def test_a_bond_that_does_not_lock_raises_with_its_words(side, words):
    with pytest.raises(RuntimeError) as e:
        bond(side)
    assert words in str(e.value), str(e.value)


def test_a_payee_that_could_not_bond_leaves_the_rows_not_measured_with_the_cause():
    async def refuses(side, who):
        raise RuntimeError(f"the bond deposit of {who.did} on {side.key} left status=None: HTTP 404: No agent")
    ctx = Ctx(Side(World(), "A"), Side(World(), "B"))
    ctx.modes = {"contracts": "on", "guild": "on", "a2a": "off", "audit_grants": "off"}
    out = asyncio.run(O.run_open(ctx, sleep=World().sleep, bond=refuses, settle=30.0))
    assert out and all(v.outcome == rp.NOT_MEASURED and "could not prepare the two agents" in v.reason
                       and "HTTP 404: No agent" in v.reason for v in out)
