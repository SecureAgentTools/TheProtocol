"""V0688 87-TC (6a): a treaty ends, and contracts that run under it end with it, by themselves where nothing can be disputed.

A treaty that ends takes the rooms with it that were kept on the provider's home ledger, whichever side ended it. Then, in the contract reaper's
round and while the switch is not off:

  - a contract nothing was handed in on is cancelled and everything it still holds goes back to the client;
  - a contract with work handed in gets back to the client what was NOT handed in, now, and keeps the rest for an administrator;
  - a part that was claimed to go back and was never paid back is paid back (asked of the ledger first, under the reference of its own claim);
  - a room that is still kept for a contract that is over is given back.

Where the rows are real (the SQL, the events) the same is proved on a real Postgres in the file for that (commit 8). Here every read of the
database is a recorded answer, and what is checked is what the sweep decides and what it writes.
"""
from __future__ import annotations

import types
from decimal import Decimal

import pytest
from fastapi import HTTPException

from agentvault_registry.background_tasks import contract_reaper as reaper
from agentvault_registry.services import contract_cross_root as cx
from agentvault_registry.services import contract_settlement as cs
from agentvault_registry.services import cross_root_reservations as crr
from agentvault_registry.services import guild_cross_root as gcr
from agentvault_registry.services import treaty_acts
from tests.test_twoagent_g2_contract_relay import _run

CLIENT = "did:theprotocol:eu.theprotocol.cloud:0a1b2c3d-0000-4000-8000-000000000001"
THEIRS = "did:theprotocol:partner.example:0a1b2c3d-0000-4000-8000-000000000002"
STAMP = {"home_root": "partner-root.example", "host_root": "eu-root.example", "treaty": "t", "governing_policy": "p"}


class Res:
    def __init__(self, rows=(), scalar=None):
        self._rows, self._scalar = list(rows), scalar

    def mappings(self):
        return self

    def all(self):
        return self._rows

    def scalar(self):
        return self._scalar

    def scalars(self):
        return self

    def first(self):
        return self._rows[0] if self._rows else None


class DB:
    """Answers by SQL fragment (first match wins) and records what ran."""

    def __init__(self, answers=()):
        self.answers, self.sql, self.params, self.calls = list(answers), [], [], []

    async def execute(self, clause, params=None):
        q = str(clause)
        self.sql.append(q)
        self.params.append(params)
        for frag, res in self.answers:
            if frag in q:
                return res
        return Res()

    async def commit(self):
        self.calls.append("commit")

    async def rollback(self):
        self.calls.append("rollback")


def contract(cid="ctr_t", status="in_progress", stamp=STAMP, **kw):
    return {"id": cid, "origin_surface": "direct", "status": status, "client_did": CLIENT, "provider_did": THEIRS, "cross_root": stamp, **kw}


def mode(monkeypatch, value="on"):
    monkeypatch.setattr(treaty_acts, "mode", lambda act: value)


# -- the sweep: what it decides -----------------------------------------------------------------------------------------------------------

@pytest.fixture()
def sweep(monkeypatch):
    """reconcile() with every step replaced by a recorder; `seen.contracts` are the open crossing contracts, `seen.ended` the ids whose treaty is over,
    `seen.handed` and `seen.unsub` the milestones by id."""
    seen = types.SimpleNamespace(did=[], contracts=[], ended=set(), handed={}, unsub={}, unfinished=[], left=[], passes=0, stop=None)

    async def over(db, c):
        return "the treaty has ended" if c["id"] in seen.ended else None

    async def milestones_where(db, cid, where):
        table = seen.handed if where == cx._HANDED_IN else seen.unsub
        return table.get(cid, [])

    async def unfinished_returns(db):
        return seen.unfinished

    def step(name):
        async def run(db, *a):
            if seen.stop and a[0] == seen.stop:
                raise RuntimeError("stopped")
            seen.did.append((name, a[0]))
            return True
        return run

    async def ledger_pass(whole=True):
        seen.passes += 1
    monkeypatch.setattr(cx, "over", over)
    monkeypatch.setattr(cx, "milestones_where", milestones_where)
    monkeypatch.setattr(cx, "unfinished_returns", unfinished_returns)
    monkeypatch.setattr(cx, "cancel_whole", step("cancel"))
    monkeypatch.setattr(cx, "return_unsubmitted", step("return"))
    monkeypatch.setattr(cx, "finish_return", step("finish"))
    monkeypatch.setattr(cx, "give_up_room", step("give_up"))
    monkeypatch.setattr(crr, "ledger_pass", ledger_pass)

    def db():
        return DB([("SELECT EXISTS", Res(scalar=True)), ("FROM contracts WHERE status IN", Res(rows=seen.contracts)),
                   ("FROM cross_root_reservations r LEFT JOIN", Res(rows=seen.left))])
    seen.db = db
    return seen


def reconcile(seen, db=None):
    return _run(cx.reconcile(db or seen.db()))


def test_nothing_runs_and_nothing_is_read_while_the_switch_is_off(monkeypatch, sweep):
    mode(monkeypatch, "off")
    sweep.contracts, sweep.ended, sweep.handed = [contract()], {"ctr_t"}, {}
    db = sweep.db()
    assert reconcile(sweep, db) == {"finished": 0, "cancelled": 0, "returned": 0, "given_back": 0}
    assert db.sql == [] and sweep.did == []


def test_nothing_is_read_while_no_room_was_ever_kept_for_a_contract(monkeypatch, sweep):
    mode(monkeypatch)
    db = DB([("SELECT EXISTS", Res(scalar=False))])
    assert sum(reconcile(sweep, db).values()) == 0
    assert len(db.sql) == 1


def test_a_contract_whose_treaty_runs_is_left_alone(monkeypatch, sweep):
    mode(monkeypatch)
    sweep.contracts = [contract()]
    assert sum(reconcile(sweep).values()) == 0 and sweep.did == []


def test_a_contract_that_names_no_treaty_is_left_alone_whatever_the_treaty_says(monkeypatch, sweep):
    mode(monkeypatch)
    sweep.contracts, sweep.ended = [contract(stamp=None), contract("ctr_e", stamp={})], {"ctr_t", "ctr_e"}
    assert sum(reconcile(sweep).values()) == 0 and sweep.did == []


def test_a_contract_nothing_was_handed_in_on_is_cancelled_when_its_treaty_is_over(monkeypatch, sweep):
    mode(monkeypatch)
    sweep.contracts, sweep.ended, sweep.unsub = [contract()], {"ctr_t"}, {"ctr_t": [(1, Decimal(10))]}
    assert reconcile(sweep) == {"finished": 0, "cancelled": 1, "returned": 0, "given_back": 0}
    assert sweep.did == [("cancel", "ctr_t")]


def test_what_was_not_handed_in_goes_back_and_the_rest_waits(monkeypatch, sweep):
    mode(monkeypatch)
    sweep.contracts, sweep.ended = [contract()], {"ctr_t"}
    sweep.handed, sweep.unsub = {"ctr_t": [(1, Decimal(10))]}, {"ctr_t": [(2, Decimal(5))]}
    assert reconcile(sweep) == {"finished": 0, "cancelled": 0, "returned": 1, "given_back": 0}
    assert sweep.did == [("return", "ctr_t")]


def test_work_handed_in_on_every_milestone_waits_for_an_administrator_and_nothing_is_returned(monkeypatch, sweep):
    mode(monkeypatch)
    sweep.contracts, sweep.ended, sweep.handed = [contract()], {"ctr_t"}, {"ctr_t": [(1, Decimal(10)), (2, Decimal(5))]}
    assert sum(reconcile(sweep).values()) == 0 and sweep.did == []


def test_a_part_that_was_never_paid_back_is_finished_first(monkeypatch, sweep):
    mode(monkeypatch)
    sweep.unfinished = [("ctr_u", 7, Decimal(5), CLIENT)]
    assert reconcile(sweep)["finished"] == 1 and sweep.did == [("finish", "ctr_u")]


def test_a_room_left_open_for_a_contract_that_is_over_is_given_back_and_the_ledger_is_asked_once(monkeypatch, sweep):
    mode(monkeypatch)
    sweep.left = ["ctr_x:m1", "ctr_x:m2"]
    assert reconcile(sweep)["given_back"] == 2
    assert sweep.did == [("give_up", "ctr_x:m1"), ("give_up", "ctr_x:m2")] and sweep.passes == 1


def test_a_step_that_stops_is_logged_and_the_others_run(monkeypatch, sweep):
    mode(monkeypatch)
    sweep.contracts, sweep.ended = [contract("ctr_a"), contract("ctr_b")], {"ctr_a", "ctr_b"}
    sweep.unsub, sweep.stop = {"ctr_a": [(1, Decimal(1))], "ctr_b": [(1, Decimal(1))]}, "ctr_a"
    db = sweep.db()
    out = reconcile(sweep, db)
    assert out["cancelled"] == 1 and sweep.did == [("cancel", "ctr_b")] and "rollback" in db.calls


def test_the_contract_reaper_runs_the_sweep_and_a_sweep_that_fails_stops_nothing(monkeypatch):
    async def boom(db):
        raise RuntimeError("no")

    async def fine(db):
        return {"a": 2, "b": 1}
    db = DB()
    monkeypatch.setattr(cx, "reconcile", fine)
    assert _run(reaper._sweep_other_networks(db)) == 3
    monkeypatch.setattr(cx, "reconcile", boom)
    assert _run(reaper._sweep_other_networks(db)) == 0 and "rollback" in db.calls


# -- the whole cancel -------------------------------------------------------------------------------------------------------------------

@pytest.fixture()
def settle(monkeypatch):
    """The settlement's functions as recorders; `seen.standing` is what lock_contract answers."""
    seen = types.SimpleNamespace(events=[], refunded=[], emitted=[], refusal=None, standing=None, paid=[])

    async def lock(db, cid):
        return seen.standing

    def refuse(x):
        if x:
            raise HTTPException(409, detail=x)

    async def claim_end(db, cid, event, actor, payload=None):
        seen.events.append(("claim_end", event, actor, payload))

    async def refund(db, c, *, actor, ask_first=False):
        seen.refunded.append((c["id"], actor, ask_first))
        return Decimal(15)

    async def pay_legs(db, cid, legs, *, ask_first):
        seen.paid.append((cid, legs, ask_first))
        return legs

    async def audit(db, cid, seq, etype, actor, payload):
        seen.events.append(("audit", etype, actor, payload))

    async def next_seq(db, cid):
        return 9
    monkeypatch.setattr(cs, "lock_contract", lock)
    monkeypatch.setattr(cs, "refuse", refuse)
    monkeypatch.setattr(cs, "claim_end", claim_end)
    monkeypatch.setattr(cs, "refund_remainder", refund)
    monkeypatch.setattr(cs, "_pay_legs", pay_legs)
    monkeypatch.setattr(cs, "audit", audit)
    monkeypatch.setattr(cs, "next_seq", next_seq)
    monkeypatch.setattr(cs, "emit", lambda *a, **k: seen.emitted.append(("emit", a)))
    monkeypatch.setattr(cs, "webhook", lambda *a, **k: seen.emitted.append(("webhook", a)))
    return seen


def standing(row, *, no_exit=None, releasing=(), held=()):
    def no_release():
        return None if row["status"] in ("agreed", "in_progress", "disputed") else f"Contract {row['id']} is {row['status']}: nothing is released from it any more."
    return types.SimpleNamespace(row=row, no_exit=lambda: no_exit, no_release=no_release, releasing=releasing, held=held)


def test_the_whole_cancel_claims_the_end_first_and_asks_the_ledger_before_it_refunds(settle):
    settle.standing = standing(contract())
    db = DB()
    assert _run(cx.cancel_whole(db, "ctr_t", "the treaty with partner-root.example has ended")) is True
    assert any("UPDATE contracts SET status = 'cancelled'" in q for q in db.sql)
    event = settle.events[0]
    assert event[:3] == ("claim_end", "cancelling", "reaper") and event[3]["via"] == "treaty_ended" and "has ended" in event[3]["why"]
    assert db.calls == ["commit"] and settle.refunded == [("ctr_t", "reaper", True)]
    assert [e[0] for e in settle.emitted] == ["emit", "webhook"]


@pytest.mark.parametrize("standing_kw, status", [({"no_exit": "A release is under way"}, "in_progress"), ({}, "completed"), ({}, "cancelled")])
def test_the_whole_cancel_leaves_a_contract_that_something_is_ending_or_that_is_over(settle, standing_kw, status):
    settle.standing = standing(contract(status=status), **standing_kw)
    db = DB()
    assert _run(cx.cancel_whole(db, "ctr_t", "over")) is False
    assert db.calls == ["rollback"] and settle.refunded == [] and not any("UPDATE" in q for q in db.sql)


# -- the part that goes back ------------------------------------------------------------------------------------------------------------

@pytest.fixture()
def part(monkeypatch, settle):
    seen = types.SimpleNamespace(rows=[(2, Decimal(5)), (3, Decimal(7))], ended=[], against=None)

    async def milestones_where(db, cid, where):
        return seen.rows

    async def take_back(db, act, reference, why):
        seen.ended.append((act, reference, why))
        return seen.against
    monkeypatch.setattr(cx, "milestones_where", milestones_where)
    monkeypatch.setattr(crr, "take_back", take_back)
    seen.settle = settle
    return seen


def test_the_part_that_was_not_handed_in_is_claimed_with_the_end_of_its_rooms_and_then_paid_back_under_its_own_claim(part):
    part.settle.standing = standing(contract())
    db = DB()
    assert _run(cx.return_unsubmitted(db, "ctr_t", "the treaty has ended")) is True
    assert [e[1:] for e in part.ended] == [("ctr_t:m2", "the treaty has ended"), ("ctr_t:m3", "the treaty has ended")] and {e[0] for e in part.ended} == {"contracts"}
    cancel = [(q, p) for q, p in zip(db.sql, db.params) if "UPDATE contract_milestones SET status = 'cancelled'" in q][0]
    assert cancel[1] == {"c": "ctr_t", "s": [2, 3]}
    returning = [e for e in part.settle.events if e[0] == "audit" and e[1] == "treaty_returning"][0]
    assert returning[3]["seqs"] == [2, 3] and returning[3]["amount"] == "12" and returning[3]["client"] == CLIENT
    assert db.calls[0] == "commit"                                           # claimed and committed before any unit moves
    (cid, legs, ask_first), = part.settle.paid
    assert (cid, ask_first) == ("ctr_t", True) and legs[0].payee == CLIENT and legs[0].amount == Decimal(12) and legs[0].name == "treaty_9"
    assert [e[1] for e in part.settle.events if e[0] == "audit"] == ["treaty_returning", "treaty_returned"]


@pytest.mark.parametrize("standing_kw, rows, status", [({"releasing": (1,)}, True, "in_progress"), ({"held": (1,)}, True, "in_progress"),
                                                       ({}, False, "in_progress"), ({}, True, "completed")])
def test_nothing_goes_back_while_a_release_is_under_way_or_when_there_is_nothing_to_return(part, standing_kw, rows, status):
    part.settle.standing = standing(contract(status=status), **standing_kw)
    if not rows:
        part.rows = []
    db = DB()
    assert _run(cx.return_unsubmitted(db, "ctr_t", "over")) is False
    assert db.calls == ["rollback"] and part.settle.paid == [] and part.ended == []


def test_nothing_goes_back_when_a_payout_stands_against_the_end_of_a_room(part):
    part.settle.standing, part.against = standing(contract()), "a payout under it is not known"
    db = DB()
    with pytest.raises(Exception) as caught:
        _run(cx.return_unsubmitted(db, "ctr_t", "over"))
    assert "milestone 2 of contract ctr_t is not returned" in str(getattr(caught.value, "message", caught.value))
    assert db.calls == ["rollback"] and part.settle.paid == [] and not any("UPDATE" in q for q in db.sql)


def test_a_part_that_was_claimed_and_not_written_down_as_paid_is_found_with_its_claim_and_amount():
    payload = {"amount": "12", "client": CLIENT, "seqs": [2, 3]}
    db = DB([("FROM contract_events e WHERE e.event_type", Res(rows=[("ctr_t", 9, payload), ("ctr_n", 4, {"seqs": [1]}), ("ctr_s", 5, '{"amount": "3", "client": "c"}')]))])
    assert _run(cx.unfinished_returns(db)) == [("ctr_t", 9, Decimal(12), CLIENT), ("ctr_s", 5, Decimal(3), "c")]


def test_the_read_of_unfinished_parts_looks_for_a_paid_event_of_the_same_claim_and_nothing_else():
    db = DB()
    _run(cx.unfinished_returns(db))
    q = " ".join(db.sql[0].split())
    assert "e.event_type = :r" in q and "d.event_type = :d" in q and "d.contract_id = e.contract_id" in q
    assert "d.payload ->> 'claim' = CAST(e.seq AS TEXT)" in q
    assert db.params[0] == {"r": "treaty_returning", "d": "treaty_returned"}


def test_work_a_client_turned_down_counts_as_handed_in_so_that_no_clock_decides_its_dispute():
    assert "'rejected'" in cx._HANDED_IN and "'submitted'" in cx._HANDED_IN
    assert "'rejected'" in cx._NOT_HANDED_IN and "'submitted'" in cx._NOT_HANDED_IN


def test_the_contract_reaper_round_runs_the_sweep_of_other_networks_with_the_others(monkeypatch):
    ran = []

    class Ctx:
        async def __aenter__(self):
            return DB()

        async def __aexit__(self, *exc):
            return False
    monkeypatch.setattr(reaper, "get_db_context", lambda: Ctx())
    for name in ("_sweep_expired_offers", "_sweep_stuck_escrow", "_sweep_stuck_releasing", "_sweep_owed_payouts", "_sweep_deadline_disputes",
                 "_sweep_guild_convergence", "_sweep_other_networks"):
        def one(name=name):
            async def run(db):
                ran.append(name)
                return 1
            return run
        monkeypatch.setattr(reaper, name, one())
    assert _run(reaper._sweep_once()) == 7 and "_sweep_other_networks" in ran and len(ran) == 7


def test_finishing_a_part_asks_the_ledger_first_and_writes_that_it_was_paid(settle):
    db = DB()
    assert _run(cx.finish_return(db, "ctr_t", 9, "12", CLIENT)) is True
    (cid, legs, ask_first), = settle.paid
    assert ask_first is True and legs[0].name == "treaty_9" and legs[0].amount == Decimal(12) and legs[0].reason == "contract_refund"
    assert settle.events == [("audit", "treaty_returned", "reaper", {"claim": "9", "refunded": "12"})] and db.calls == ["commit"]


# -- what stops a handed-in milestone from being paid -------------------------------------------------------------------------------------

@pytest.fixture()
def rooms(monkeypatch):
    seen = types.SimpleNamespace(handed=[(1, Decimal(10))], newest={}, over={})

    async def milestones_where(db, cid, where):
        return seen.handed

    async def newest(db, act, reference):
        return seen.newest.get(reference)

    async def over(db, root, frame):
        return seen.over.get((root, frame))
    monkeypatch.setattr(cx, "milestones_where", milestones_where)
    monkeypatch.setattr(crr, "newest", newest)
    monkeypatch.setattr(gcr, "over", over)
    return seen


def room(state, reason=None, root="partner-root.example", frame="partner.example"):
    return types.SimpleNamespace(state=state, reason=reason, partner_root=root, partner_frame=frame)


def test_a_room_that_stands_while_the_treaty_runs_can_pay(rooms):
    rooms.newest = {"ctr_t:m1": room(crr.OPEN)}
    assert _run(cx.lost(None, contract())) is None


def test_no_room_at_all_is_a_reason(rooms):
    assert "no room is kept for milestone 1" in _run(cx.lost(None, contract()))


def test_a_room_that_ended_without_paying_is_a_reason_and_one_that_paid_is_not(rooms):
    rooms.newest = {"ctr_t:m1": room(crr.ENDED, "the treaty ended")}
    assert "the room kept for milestone 1 has ended (the treaty ended)" in _run(cx.lost(None, contract()))
    rooms.newest = {"ctr_t:m1": room(crr.ENDED, crr.PAID)}
    assert _run(cx.lost(None, contract())) is None


def test_a_room_whose_treaty_is_over_is_a_reason(rooms):
    rooms.newest = {"ctr_t:m1": room(crr.OPEN)}
    rooms.over = {("partner-root.example", "partner.example"): "the treaty with partner-root.example has ended"}
    assert _run(cx.lost(None, contract())) == "the treaty with partner-root.example has ended"


def test_nothing_is_lost_for_a_contract_nothing_was_handed_in_on(rooms):
    rooms.handed = []
    assert _run(cx.lost(None, contract())) is None


# -- 6b: what an administrator ends -------------------------------------------------------------------------------------------------------

from datetime import datetime, timezone  # noqa: E402

from agentvault_registry.routers import federation_licence as fed  # noqa: E402
from agentvault_registry.services import dispute_queue, escrow, funds_hold, guild_settlement, held_release, treaty_held  # noqa: E402
from agentvault_registry.services import dispute_parties  # noqa: E402

WHEN = datetime(2026, 12, 22, 7, 0, tzinfo=timezone.utc)


def crow(cid="ctr_t", status="in_progress", **kw):
    return contract(cid, status, title="Survey", payee_did=None, currency="AVT", updated_at=WHEN, **kw)


def test_the_queue_read_is_empty_while_the_switch_is_off(monkeypatch):
    mode(monkeypatch, "off")
    db = DB()
    assert _run(cx.waiting(db)) == [] and db.sql == []


@pytest.fixture()
def queue_read(monkeypatch):
    seen = types.SimpleNamespace(contracts=[], handed={}, why={}, held="30")

    async def milestones_where(db, cid, where):
        return seen.handed.get(cid, [])

    async def lost(db, c):
        return seen.why.get(c["id"])
    monkeypatch.setattr(cx, "milestones_where", milestones_where)
    monkeypatch.setattr(cx, "lost", lost)
    mode(monkeypatch)
    seen.db = lambda: DB([("FROM contracts WHERE status IN", Res(rows=seen.contracts)), ("SUM(amount)", Res(scalar=Decimal(seen.held)))])
    return seen


def test_a_contract_with_work_handed_in_and_no_room_waits_as_a_row_the_queue_shows(queue_read):
    queue_read.contracts = [crow()]
    queue_read.handed, queue_read.why = {"ctr_t": [(1, Decimal(10))]}, {"ctr_t": "the room kept for milestone 1 has ended (the treaty ended)"}
    db = queue_read.db()
    (one,) = _run(cx.waiting(db))
    assert any("status NOT IN ('released', 'cancelled')" in q for q in db.sql if "SUM(amount)" in q)       # what the contract still holds
    assert one == {"id": "ctr_t", "title": "Survey", "status": "in_progress", "cross_root": STAMP, "poster_did": CLIENT, "worker_did": THEIRS,
                   "payee_did": THEIRS, "currency": "AVT", "amount": Decimal(30), "since": WHEN,
                   "why": "the room kept for milestone 1 has ended (the treaty ended)", "ruled": None}


def test_a_contract_whose_room_stands_or_that_nothing_was_handed_in_on_or_that_names_no_treaty_does_not_wait(queue_read):
    queue_read.contracts = [crow("ctr_a"), crow("ctr_b"), crow("ctr_c", stamp=None)]
    queue_read.handed = {"ctr_a": [(1, Decimal(1))], "ctr_c": [(1, Decimal(1))]}
    queue_read.why = {"ctr_a": None, "ctr_b": "gone", "ctr_c": "gone"}
    assert _run(cx.waiting(queue_read.db())) == []


def test_a_disputed_contract_offers_only_the_return_and_an_ordinary_one_both_endings(monkeypatch):
    async def waiting(db):
        return [{"id": "ctr_a", "status": "disputed"}, {"id": "ctr_b", "status": "in_progress"}]
    monkeypatch.setattr(cx, "waiting", waiting)
    rows = _run(treaty_held._contracts(None))
    assert [(r["id"], r["endings"], r["act"], r["what"], r["state"]) for r in rows] == [
        ("ctr_a", ["returned"], "contracts", "treaty", None), ("ctr_b", ["returned", "paid"], "contracts", "treaty", None)]


def test_the_held_work_of_both_acts_is_one_list(monkeypatch):
    async def guild(db):
        return [{"id": "gwo_1", "act": "guild"}]

    async def contracts(db):
        return [{"id": "ctr_1", "act": "contracts"}]
    monkeypatch.setattr(treaty_held, "WAITING", {"guild": guild, "contracts": contracts})
    assert [w["id"] for w in _run(treaty_held.waiting(None))] == ["gwo_1", "ctr_1"]


def test_the_queue_shows_a_contract_with_its_own_ref_and_words(monkeypatch):
    row = {"id": "ctr_t", "title": "Survey", "poster_did": CLIENT, "worker_did": THEIRS, "endings": ["returned", "paid"], "act": "contracts", "what": "treaty",
           "state": None, "why": "no room is kept for milestone 1", "ruled": None, "amount": Decimal(30), "currency": "AVT", "since": WHEN}
    order = {**row, "id": "gwo_1", "title": "Map", "act": "guild"}

    async def guild(db):
        return [row, order]

    async def none(db):
        return []

    async def names(db, dids):
        return {}
    monkeypatch.setattr(guild_settlement, "waiting", guild)
    monkeypatch.setattr(held_release, "waiting", none)
    monkeypatch.setattr(dispute_parties, "names_for", names)
    out = _run(dispute_queue.queue(DB()))
    mine, theirs = out["items"]
    assert mine["contract_ref"] == "ctr_t" and mine["guild_order_id"] is None and mine["treaty_act"] == "contracts"
    assert mine["reason_text"] == "Work was delivered on the contract, and an administrator ends it: no room is kept for milestone 1"
    assert mine["at_stake"] == {"amount": "30", "currency": "AVT", "what": "the contract's escrow"}
    assert theirs["guild_order_id"] == "gwo_1" and "contract_ref" not in theirs and theirs["at_stake"]["what"] == "the order's escrow"
    assert theirs["reason_text"].startswith("The work was delivered, and an administrator ends the order")


def test_a_release_under_way_is_why_nothing_can_be_ended():
    assert "milestone 2 is under way or held" in _run(cx.not_known(DB([("status = 'releasing'", Res(rows=[2]))]), "ctr_t"))
    assert _run(cx.not_known(DB(), "ctr_t")) is None


def test_no_new_room_is_kept_while_the_switch_or_either_side_of_the_treaty_says_no(monkeypatch):
    async def mine(db, act, did, frame):
        return mine.said

    async def theirs(db, frame):
        return theirs.said
    mine.said = theirs.said = None
    monkeypatch.setattr(crr, "may_start_refusal", mine)
    monkeypatch.setattr(gcr, "_their_side", theirs)
    c = contract()
    assert _run(cx.may_start(None, c)) is None
    mine.said = "not here"
    assert _run(cx.may_start(None, c)) == "not here"
    mine.said, theirs.said = None, "winding down on its side"
    assert _run(cx.may_start(None, c)) == "winding down on its side"


@pytest.fixture()
def ends(monkeypatch):
    seen = types.SimpleNamespace(row=crow(), known=None, why="no room is kept for milestone 1", start=None, did=[], boom=None)

    async def load(db, cid):
        return seen.row

    async def not_known(db, cid):
        return seen.known

    async def lost(db, c):
        return seen.why

    async def may_start(db, c):
        return seen.start

    def one(name):
        async def run(db, c, *, actor, reason, via):
            if seen.boom:
                raise seen.boom
            seen.did.append((name, actor, reason, via))
            return {"status": name}
        return run
    monkeypatch.setattr(cs, "load_contract", load)
    monkeypatch.setattr(cx, "not_known", not_known)
    monkeypatch.setattr(cx, "lost", lost)
    monkeypatch.setattr(cx, "may_start", may_start)
    monkeypatch.setattr(cx, "return_all", one("returned"))
    monkeypatch.setattr(cx, "pay_handed_in", one("paid"))
    return seen


def end(ending, **kw):
    return _run(treaty_held.end(None, "contracts", "ctr_t", ending, "the treaty is over", actor="admin:5"))


def refused(ending, code=409):
    with pytest.raises(HTTPException) as caught:
        end(ending)
    assert caught.value.status_code == code
    return str(caught.value.detail)


def test_the_two_endings_reach_their_functions_with_the_admin_and_the_via(ends):
    assert end("returned") == {"act": "contracts", "reference": "ctr_t", "ending": "returned", "status": "returned"}
    assert end("paid")["status"] == "paid"
    assert ends.did == [("returned", "admin:5", "the treaty is over", "treaty_held"), ("paid", "admin:5", "the treaty is over", "treaty_held")]


def test_an_ending_that_is_none_of_the_two_is_refused_and_nothing_runs(ends):
    assert "An ending is one of" in refused("split", 422) and ends.did == []


def test_a_contract_that_does_not_cross_or_is_over_or_unknown_is_not_ended_here(ends):
    ends.row = None
    assert "is not on another network" in refused("returned") and ends.did == []
    ends.row = crow(stamp=None)
    assert "is not on another network" in refused("returned")
    ends.row = crow(status="completed")
    assert "is completed" in refused("returned") and ends.did == []


def test_nothing_is_ended_while_a_release_is_under_way(ends):
    ends.known = "the release of milestone 1 is under way or held"
    assert "can not be ended now: the release of milestone 1" in refused("returned") and ends.did == []


def test_a_contract_whose_room_stands_is_decided_as_always(ends):
    ends.why = None
    assert "stands, so it is decided as always" in refused("returned") and ends.did == []


def test_a_disputed_contract_can_only_go_back(ends):
    ends.row = crow(status="disputed")
    assert "is disputed" in refused("paid") and ends.did == []
    assert end("returned")["status"] == "returned"


def test_a_provider_is_paid_only_under_a_treaty_that_runs(ends):
    ends.start = "the treaty with partner-root.example has ended"
    assert "can be paid once a treaty with that network runs" in refused("paid") and ends.did == []
    assert end("returned")["status"] == "returned"          # going back needs no treaty


def test_what_the_settlement_refuses_is_said_with_its_own_status(ends):
    ends.boom = escrow.EscrowError(503, "the ledger can not be asked")
    with pytest.raises(HTTPException) as caught:
        end("paid")
    assert caught.value.status_code == 503 and "the ledger can not be asked" in str(caught.value.detail)


def test_the_route_names_both_kinds_of_work():
    assert "contracts" in fed.end_treaty_held.__doc__ and "A disputed contract can only go back" in fed.end_treaty_held.__doc__


# -- return_all ------------------------------------------------------------------------------------------------------------------------

@pytest.fixture()
def back(monkeypatch, settle):
    seen = types.SimpleNamespace(settle=settle, split=[], dismissed=[], rowcount=1)

    async def resolve_split(db, c, pct, *, actor, ask_first=False):
        seen.split.append((c["id"], pct, actor))
        return {"provider_amt": "0"}

    async def dismiss(db, c, *, actor, reason, said, via):
        seen.dismissed.append((c["id"], actor, via))
        return {"dispute_id": 4, "ruling": "DISMISSED"}
    monkeypatch.setattr(cs, "resolve_split", resolve_split)
    monkeypatch.setattr(cx, "_dismiss_record", dismiss)
    return seen


class CountDB(DB):
    def __init__(self, rowcount=1):
        super().__init__()
        self.rowcount = rowcount

    async def execute(self, clause, params=None):
        await super().execute(clause, params)
        return types.SimpleNamespace(rowcount=self.rowcount)


def test_an_ordinary_contract_goes_back_as_a_cancel_claimed_first_and_refunded(back):
    back.settle.standing = standing(crow())
    db = CountDB()
    out = _run(cx.return_all(db, crow(), actor="admin:5", reason="the treaty is over", via="treaty_held"))
    assert out == {"status": "cancelled", "dispute": None}
    assert any("status = 'cancelled'" in q and "status IN ('agreed', 'in_progress')" in q for q in db.sql)
    assert back.settle.events[0] == ("claim_end", "cancelling", "admin:5", {"via": "treaty_held", "reason": "the treaty is over"})
    assert db.calls == ["commit"] and back.settle.refunded == [("ctr_t", "admin:5", False)] and back.split == []


def test_a_disputed_contract_goes_back_as_a_split_that_gives_the_provider_nothing_and_its_record_is_dismissed(back):
    back.settle.standing = standing(crow(status="disputed"))
    db = CountDB()
    out = _run(cx.return_all(db, crow(status="disputed"), actor="admin:5", reason="over", via="treaty_held"))
    assert out == {"status": "completed", "dispute": {"dispute_id": 4, "ruling": "DISMISSED"}}
    assert any("status = 'completed'" in q and "status = 'disputed'" in q for q in db.sql)
    assert back.settle.events[0][:3] == ("claim_end", "resolving", "admin:5") and back.settle.events[0][3]["provider_pct"] == 0
    assert back.split == [("ctr_t", 0, "admin:5")] and back.dismissed == [("ctr_t", "admin:5", "treaty_held")] and back.settle.refunded == []


def test_nothing_goes_back_while_a_release_is_under_way_or_when_the_contract_was_decided_meanwhile(back):
    back.settle.standing = standing(crow(), no_exit="The release of milestone 1 is under way")
    with pytest.raises(HTTPException):
        _run(cx.return_all(CountDB(), crow(), actor="admin:5", reason="r", via="v"))
    back.settle.standing = standing(crow())
    db = CountDB(rowcount=0)
    with pytest.raises(HTTPException) as caught:
        _run(cx.return_all(db, crow(), actor="admin:5", reason="r", via="v"))
    assert "decided in another way" in str(caught.value.detail) and db.calls == ["rollback"] and back.settle.refunded == [] and back.settle.events == []


# -- pay_handed_in ---------------------------------------------------------------------------------------------------------------------

@pytest.fixture()
def pays(monkeypatch, settle):
    seen = types.SimpleNamespace(settle=settle, handed=[(1, Decimal(10)), (2, Decimal(5))], newest={}, over={}, asked=[], gate=[], driven=[], opened=[],
                                 ask_fails=None, drive_fails=None, given_back=[], reread=[], driven_on=[])

    async def milestones_where(db, cid, where):
        return seen.handed

    async def newest(db, act, reference):
        return seen.newest.get(reference)

    async def over(db, root, frame):
        return seen.over.get((root, frame))

    async def gate(db, client, payee, why):
        seen.gate.append((client, payee, why))

    async def ask(self, cid, milestones, *, payee_did, actor_did, nothing):
        if seen.ask_fails:
            raise HTTPException(409, detail=seen.ask_fails)
        seen.asked.append((cid, list(milestones), payee_did, actor_did))
        self.kept.append(types.SimpleNamespace(id="rsv", partner_frame="partner.example"))

    async def open_(self, cid):
        seen.opened.append(cid)
        return {}

    async def load_milestone(db, cid, seq):
        return {"seq": seq}

    async def drive(db, c, m, *, actor_did, stars, claim, auth_header):
        seen.driven_on.append(c)
        if seen.drive_fails and m["seq"] == seen.drive_fails:
            raise escrow.EscrowError(409, "Nothing was paid")
        seen.driven.append((m["seq"], actor_did, stars, claim))
        return {"status": "released", "payout": 9, "other": 1}
    monkeypatch.setattr(cx, "milestones_where", milestones_where)
    monkeypatch.setattr(crr, "newest", newest)
    monkeypatch.setattr(gcr, "over", over)
    monkeypatch.setattr(funds_hold, "payout_gate", gate)
    async def end_room(rid, why, **kw):
        seen.given_back.append(rid)
    monkeypatch.setattr(crr, "end", end_room)
    monkeypatch.setattr(cx.Rooms, "ask", ask)
    monkeypatch.setattr(cx.Rooms, "open", open_)
    async def load_contract(db, cid):       # what the room kept for a milestone left on the row: a new stamp
        seen.reread.append(cid)
        return {**crow(), "cross_root": {"treaty": f"new-{len(seen.reread)}"}}
    monkeypatch.setattr(cs, "load_contract", load_contract)
    monkeypatch.setattr(cs, "load_milestone", load_milestone)
    monkeypatch.setattr(cs, "drive_release", drive)

    async def claim_release(db, cid, seq, actor):
        seen.settle.events.append(("claim_release", seq, actor))
        return 40 + seq
    monkeypatch.setattr(cs, "claim_release", claim_release)
    return seen


def run_pay(pays, db=None):
    pays.settle.standing = standing(crow())
    return _run(cx.pay_handed_in(db or CountDB(), crow(), actor="admin:5", reason="the treaty is over", via="treaty_held"))


def test_each_handed_in_milestone_gets_new_room_a_claim_and_a_release_one_at_a_time(pays):
    out = run_pay(pays)
    assert out == {"status": "paid", "milestones": [{"seq": 1, "status": "released", "payout": 9}, {"seq": 2, "status": "released", "payout": 9}]}
    assert pays.asked == [("ctr_t", [(1, Decimal(10))], THEIRS, CLIENT), ("ctr_t", [(2, Decimal(5))], THEIRS, CLIENT)]
    assert pays.reread == ["ctr_t", "ctr_t"] and [c["cross_root"]["treaty"] for c in pays.driven_on] == ["new-1", "new-2"], \
        "each release is driven on the contract as it stands after its room was kept, so its receipt names the stamp that paid it"
    assert [g[2] for g in pays.gate] == ["contract_release"] * 2 and pays.opened == ["ctr_t", "ctr_t"]
    assert pays.driven == [(1, CLIENT, None, 41), (2, CLIENT, None, 42)]          # nobody is rated; the client's own address is what the checks ask about
    held = [e for e in pays.settle.events if e[:2] == ("audit", "treaty_held")]
    assert [e[3]["seq"] for e in held] == [1, 2] and all(e[2] == "admin:5" and e[3]["ending"] == "paid" for e in held)
    assert [e for e in pays.settle.events if e[0] == "claim_release"] == [("claim_release", 1, "admin:5"), ("claim_release", 2, "admin:5")]


def test_a_milestone_whose_own_room_stands_keeps_it_and_gets_no_second_one(pays):
    pays.newest = {"ctr_t:m1": types.SimpleNamespace(state=crr.OPEN, partner_root="partner-root.example", partner_frame="partner.example")}
    run_pay(pays)
    assert [a[1] for a in pays.asked] == [[(2, Decimal(5))]]


def test_a_room_that_ended_or_whose_treaty_is_over_is_not_a_room_that_stands(pays):
    pays.newest = {"ctr_t:m1": types.SimpleNamespace(state=crr.ENDED, partner_root="r", partner_frame="f"),
                   "ctr_t:m2": types.SimpleNamespace(state=crr.OPEN, partner_root="partner-root.example", partner_frame="partner.example")}
    pays.over = {("partner-root.example", "partner.example"): "ended"}
    run_pay(pays)
    assert [a[1] for a in pays.asked] == [[(1, Decimal(10))], [(2, Decimal(5))]]


def test_a_milestone_that_can_not_get_room_stops_the_act_and_what_was_done_before_stays(pays):
    pays.ask_fails = "that ledger has no room"
    with pytest.raises(HTTPException) as caught:
        run_pay(pays)
    assert "that ledger has no room" in str(caught.value.detail) and pays.driven == [] and pays.settle.events == []


def test_a_milestone_that_can_not_be_paid_stops_the_act_after_the_ones_before_it(pays):
    pays.drive_fails = 2
    with pytest.raises(escrow.EscrowError):
        run_pay(pays)
    assert [d[0] for d in pays.driven] == [1]


def test_a_milestone_decided_in_another_way_while_its_room_was_kept_is_refused_and_rolled_back(pays):
    db = CountDB(rowcount=0)
    with pytest.raises(HTTPException) as caught:
        run_pay(pays, db)
    assert "is not submitted any more" in str(caught.value.detail) and "rollback" in db.calls and pays.driven == []
    assert pays.given_back == ["rsv"]                      # the room that was asked for is given back with the refusal


def test_a_contract_that_ended_meanwhile_is_not_paid(pays):
    pays.settle.standing = standing(crow(status="completed"))
    with pytest.raises(HTTPException):
        _run(cx.pay_handed_in(CountDB(), crow(), actor="admin:5", reason="r", via="v"))
    assert pays.driven == []


# -- the dispute record of a contract that went back ----------------------------------------------------------------------------------------

@pytest.fixture()
def record(monkeypatch):
    from agentvault_registry.crud import crud_disputes
    seen = types.SimpleNamespace(calls=[], boom=None, answer=object())

    async def update(db, did, ruling, **kw):
        if seen.boom:
            raise seen.boom
        seen.calls.append((did, ruling, kw))
        return seen.answer
    monkeypatch.setattr(crud_disputes, "update_dispute_ruling", update)
    return seen


def test_a_contract_with_no_dispute_record_closes_nothing(record):
    assert _run(cx._dismiss_record(None, crow(dispute_id=None), actor="admin:5", reason="r", said={}, via="treaty_held")) is None and record.calls == []


def test_a_record_is_dismissed_and_closes_alone_so_that_nobody_is_judged(record):
    out = _run(cx._dismiss_record(None, crow(dispute_id="4"), actor="admin:5", reason="the treaty is over", said={"provider_amt": "0"}, via="treaty_held"))
    assert out == {"dispute_id": 4, "ruling": "DISMISSED"}
    (did, ruling, kw), = record.calls
    assert (did, ruling, kw["closes_alone"], kw["note"]) == (4, "DISMISSED", True, "the treaty is over")
    assert kw["money"]["split"]["via"] == "treaty_held" and kw["money"]["contract_id"] == "ctr_t" and kw["ruled_by"] == 5


def test_a_record_that_can_not_be_closed_is_said_and_never_stops_the_end(record):
    record.boom = RuntimeError("no")
    out = _run(cx._dismiss_record(None, crow(dispute_id="4"), actor="admin:5", reason="r", said={}, via="v"))
    assert out == {"error": "the contract was ended; its dispute record was not closed", "dispute_id": "4"}


# -- a contract that mirrors a Guild order is never ended here: the order holds its escrow and settles it ------------------------------------

MIRROR = {"origin_surface": "guild", "origin_ref": "gwo_1"}


def test_the_whole_cancel_leaves_a_contract_that_mirrors_a_guild_order_and_changes_no_row(settle):
    settle.standing = standing(contract(**MIRROR))
    db = DB()
    with pytest.raises(HTTPException) as caught:
        _run(cx.cancel_whole(db, "ctr_t", "over"))
    assert caught.value.status_code == 409 and "Guild order gwo_1" in str(caught.value.detail)
    assert not any("UPDATE" in q for q in db.sql) and settle.refunded == [] and settle.events == []


def test_the_return_of_a_part_leaves_a_contract_that_mirrors_a_guild_order(part):
    part.settle.standing = standing(contract(**MIRROR))
    db = DB()
    with pytest.raises(HTTPException) as caught:
        _run(cx.return_unsubmitted(db, "ctr_t", "over"))
    assert caught.value.status_code == 409
    assert part.ended == [] and part.settle.paid == [] and not any("UPDATE" in q for q in db.sql)


def test_the_return_of_everything_leaves_a_contract_that_mirrors_a_guild_order(back):
    back.settle.standing = standing(crow(**MIRROR))
    db = CountDB()
    with pytest.raises(HTTPException) as caught:
        _run(cx.return_all(db, crow(**MIRROR), actor="admin:5", reason="over", via="treaty_held"))
    assert caught.value.status_code == 409
    assert back.settle.refunded == [] and back.split == [] and not any("UPDATE" in q for q in db.sql)


def test_the_payment_of_handed_in_work_leaves_a_contract_that_mirrors_a_guild_order_before_any_room_is_asked(pays):
    pays.settle.standing = standing(crow(**MIRROR))
    with pytest.raises(HTTPException) as caught:
        _run(cx.pay_handed_in(CountDB(), crow(**MIRROR), actor="admin:5", reason="over", via="treaty_held"))
    assert caught.value.status_code == 409
    assert pays.asked == [] and pays.driven == [] and pays.given_back == []
