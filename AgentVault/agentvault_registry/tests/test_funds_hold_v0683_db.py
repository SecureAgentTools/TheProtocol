"""V0683 83-FE: the funds hold, ready to enforce: the registry's half, on a REAL Postgres (as test_funds_hold_v0682_db;
the TEG's half: agentvault_teg_layer_mvp/tests/test_funds_hold_v0683.py).

A slash on a held account:
- takes nothing at all while a hold placed in enforce covers the account and no person escalated a hold for that same
  slash: not the bond, not the locks (nothing is released), not the units, nothing from the owner's other agents;
- an escalation names the slash it lets take money, which must be waiting for a person on the held money; only that
  slash takes, and its whole take (the bond, the released locks with their penalty, the units) stays within the
  escalation's maximum;
- an administrator's approval that meets a hold answers 423, records no approver and leaves the action waiting; a
  peer's slash request is parked for an administrator (the peer reads only that it waits for approval), its approval
  waits the same way, and the settlement's timeout does not expire it meanwhile; a direct slash of the locks answers 423
  before anything is released; the owner's other agents a cascade reaches are passed over while held.
A hold that outlives its switch:
- the worker ends holds, resends releases and sweeps orphans with the switch off; the owner still reads its holds; an
  account's deletion still waits for a hold placed in enforce;
- a hold ended here and not yet confirmed by the TEG still makes payments wait.
Payments that wait:
- an A2A token whose payer is held is kept past its lifetime, and a settle the TEG refuses with 423 puts the token back
  (never failed);
- the reapers leave alone a Guild order or a contract whose payer is held (no "poster silent" dispute);
- an eval bounty's passing score is kept on the order and its auto-settle runs again once the hold ends, as does a
  ruling's split of a contract;
- a claim's hold says that payments promised before complete while the account keeps the held amount.
The worker and the records:
- a placement whose commit answered an error but landed keeps its TEG hold;
- the orphan sweep releases only holds this registry placed (it names itself as their placer), on every page;
- the release resend goes round all rows, oldest first, and a row that fails does not end the pass;
- a repeated placement act names the same agent, source and amount;
- an account's deletion reads its agents in a savepoint (an unreadable read answers 503 and the session stays usable),
  and the deletion worker goes on to the next account after a failed check.
Who acts:
- an act on a hold never takes an API key, nor a session minted from one (the admin MCP bridge's), whatever
  FUNDS_HOLD_PRESENCE says.
Ready to enforce:
- a hold placed in trial is never escalated, and an escalation lifts its own hold only: while another hold placed in
  enforce holds the whole account, the slash waits and takes nothing;
- holds that cannot be read make a slash and a deletion wait, whatever the switch says;
- the reapers page past the orders a hold makes wait (a free payer's order is reached behind any number of them), and a
  payer whose hold just ended has the deadline grace before a dispute; the re-drives read only the rows of the payers
  whose holds ended, every page of them;
- one decision on a slash at a time: while an approval drains (its steps commit, which ends its row lock), a second
  approval, a rejection and the settlement's timeout are refused or pass it over; the same while a ruling's own
  execution of a level without review drains. The lock outlives the idle-transaction guards (its connection says
  something every beat), and a lock whose connection ended turns nothing in the decision into an error.
- an escalation lifts its own hold only: another hold of a stated amount keeps that amount, so the slash takes from
  the liquid balance only what lies above it, and releases no locks while the liquid balance is below it (the slash of
  what they free would be refused after the positions closed and the penalty was taken);
- the contract reaper's stuck-release sweep pages past the releases a hold makes wait, reads the holds once, and drives
  nothing while they cannot be read;
- the A2A keeper reads a bounded number of tokens a sweep; a token due after the last one it read does not lapse that
  sweep; a payer whose purse cannot be read keeps its tokens, and the purse is never read as the agent's own account.

RED on the V0682 tip a5ab1de62: services/funds_hold has no slash_gate, pending_slash, still_waits or redrive_waiting
(ImportError / AttributeError), and every behaviour above is absent.

Skipped unless DISPUTES_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from urllib.parse import parse_qs

import pytest

DB = os.environ.get("DISPUTES_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres it may wipe: set DISPUTES_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402

from tests import test_funds_hold_v0682_db as v82  # noqa: E402
from tests.test_funds_hold_v0682_db import HOLDS, _get, _hold_row, _place, _refused, _seed, world  # noqa: E402,F401

D = Decimal
ORIGIN = "https://peer-83fe.example"
COMPLAINANT = "did:theprotocol:peer-83fe.example:complainant-0001"
ORDER = [{"source": "bond", "max_percent": 100}, {"source": "stake", "max_percent": 100},
         {"source": "liquid", "max_percent": 100}]
CASCADE = ORDER + [{"source": "cascade", "max_percent": 100}]


class TEG(v82.FakeTEG):
    """The V0682 emulation of the TEG's hold routes, with what V0683 asks of them: one hold read by its id (its
    escalations with the slash each names, its maximum and what was used), the list by pages and by placer, the placer
    recorded on a placement; and the TEG's money: liquid and locked units per agent and the treasury. The treasury
    receive refuses a debit of an account the holds placed in enforce cover (one of them whole, or less than their
    amounts left), unless it names an escalation of one of them for the same slash with room left and the other holds
    do not cover what it leaves (core/funds_hold.check_drain: an escalation lifts its own hold only), and counts what the
    escalation used."""

    def __init__(self):
        super().__init__()
        self.liquid, self.locked, self.treasury, self.moves = {}, {}, D(0), []

    async def __call__(self, method, path, body=None):
        for part, answers in self.fail.items():
            if part in path and answers:
                self.calls.append((method, path, dict(body or {})))
                return answers.pop(0)
        base, _, query = path.partition("?")
        if method == "GET" and base == HOLDS:
            self.calls.append((method, path, {}))
            q = parse_qs(query)
            rows = [dict(h) for h in self.holds.values()]
            if q.get("placed_by"):
                rows = [h for h in rows if h.get("placed_by") == q["placed_by"][0]]
            offset, limit = int(q.get("offset", ["0"])[0]), int(q.get("limit", ["100"])[0])
            return 200, rows[offset:offset + limit]
        m = re.fullmatch(HOLDS + r"/([^/]+)", base)
        if method == "GET" and m:
            self.calls.append((method, path, {}))
            h = self.holds.get(m.group(1))
            if h is None:
                return self._refuse(404, "funds_hold_not_found", f"no hold {m.group(1)}")
            return 200, {**h, "escalations": [dict(e) for e in h["escalations"]]}
        status, data = await super().__call__(method, path, body)
        if method == "POST" and path == HOLDS and status == 200 and not data.get("replay"):
            self.holds[data["hold_id"]]["placed_by"] = body.get("placed_by")
        if method == "POST" and path.endswith("/escalate") and status == 200:
            self.holds[path.split("/")[-2]]["escalations"][-1].setdefault("used_amount", "0")
        return status, data

    def total(self):
        return sum(self.liquid.values(), D(0)) + sum(self.locked.values(), D(0)) + self.treasury

    def escalation(self, escalation_id):
        return next(e for h in self.holds.values() for e in h["escalations"] if e["escalation_id"] == escalation_id)

    async def receive(self, source, amount, *, key, reason, reference_id, escalation_id=None, slash_ref=None, **_):
        from agentvault_registry.services.slash_order import Receive
        amount = D(str(amount))
        after = self.liquid.get(source, D(0)) - amount
        held = [h for h in self.holds.values() if h["agent_id"] == source and h["active"] and h["mode"] == "enforce"]

        def covers(hs):
            return any(h["amount"] is None for h in hs) or after < sum((D(str(h["amount"])) for h in hs), D(0))

        if held and covers(held):
            own = next((h for h in held if any(e["escalation_id"] == escalation_id for e in h["escalations"])), None)
            esc = own and next(e for e in own["escalations"] if e["escalation_id"] == escalation_id)
            rest = [h for h in held if h is not own]
            if esc is None or esc.get("slash_ref") != slash_ref or \
                    D(esc["used_amount"]) + amount > D(str(esc["max_amount"])) or (rest and covers(rest)):
                self.moves.append(("refused", source, amount, key, escalation_id, slash_ref))
                return Receive(ok=False, error="423 funds_hold_held: the account's funds are held")
            esc["used_amount"] = str(D(esc["used_amount"]) + amount)
        if self.liquid.get(source, D(0)) < amount:
            self.moves.append(("refused", source, amount, key, escalation_id, slash_ref))
            return Receive(ok=False, error="400 insufficient balance")
        self.liquid[source] -= amount
        self.treasury += amount
        self.moves.append(("receive", source, amount, key, escalation_id, slash_ref))
        return Receive(ok=True, tx_id=f"tx-{len(self.moves)}", new_source_balance=self.liquid[source])


class TegClient:
    def __init__(self, teg):
        self.teg = teg

    async def get_balances_admin(self, did):
        return self.teg.liquid.get(did, D(0)), self.teg.locked.get(did, D(0))

    async def unlock_tokens(self, did, amount, transaction_id=None):
        amount = D(str(amount))
        assert self.teg.locked.get(did, D(0)) >= amount, (did, amount)
        self.teg.locked[did] -= amount
        self.teg.liquid[did] = self.teg.liquid.get(did, D(0)) + amount
        self.teg.moves.append(("unlock", did, amount))
        return SimpleNamespace(transaction_id="unlock", agent_id=did)


@pytest.fixture
async def w83(world, monkeypatch):
    from agentvault_registry.routers import federation_disputes as fd
    from agentvault_registry.services import enforcement_engine as ee
    from agentvault_registry.services import force_unstake as fu
    from agentvault_registry.services import reputation_bond as rb
    from agentvault_registry.services import settlement_saga as saga
    from agentvault_registry.services import slash_order as so
    w = world
    w.teg = TEG()
    monkeypatch.setattr(w.fh, "_teg", w.teg)
    client = TegClient(w.teg)
    for mod in (so, fu):
        monkeypatch.setattr(mod, "get_teg_client", lambda: client)
    monkeypatch.setattr(so, "move_to_treasury", w.teg.receive)
    for mod in (so, fu, ee, fd, saga):
        monkeypatch.setattr(mod, "get_event_emitter", lambda: w.emitter)
    monkeypatch.setattr(fu, "_force_unstake_service", None)
    w.policy = {"slash_waterfall": ORDER}

    async def policy(db):
        return w.policy

    async def no_touch(db, did):
        return 0

    w.bond_events = []

    async def bond_event(event_type, did, data, **kw):
        w.bond_events.append((event_type, did, data))

    monkeypatch.setattr(rb, "policy_json", policy)
    monkeypatch.setattr(rb, "touch_native_card", no_touch)
    monkeypatch.setattr(rb, "_emit", bond_event)
    monkeypatch.setenv("ENFORCEMENT_SLASH_MODE", "enforce")
    from agentvault_registry.background_tasks import contract_reaper as cr
    monkeypatch.setattr(cr, "_STUCK_FROM", ("", -1), raising=False)   # each test's sweeps start from the first
    return w


# ------------------------------------------------------------------------------------------------------ helpers
async def _money(w, did, *, liquid=0, locked=0, bond=0):
    """The agent's units on the TEG (liquid, locked), its lock position and its bond, and the registry's cache of them."""
    from agentvault_registry.models import Agent, ReputationBond, Stake
    async with w.maker() as s:
        a = await _get(s, Agent, did=did)
        a.liquid_balance, a.staked_balance = D(liquid), D(locked)
        if locked:
            s.add(Stake(id=f"stk-{uuid.uuid4().hex[:12]}", agent_id=a.id, agent_did=did, amount=D(locked),
                        staked_at=datetime.now(timezone.utc) - timedelta(days=40), is_active=True, lock_period_days=30,
                        apy_rate=D("0.05"), ve_power_snapshot=0.0))
        if bond:
            a.reputation_bond_amount, a.reputation_bond_status = D(bond), "locked"
            s.add(ReputationBond(id=f"rb-{uuid.uuid4().hex[:12]}", agent_did=did, amount=D(bond), status="locked",
                                 funded_by="self"))
        await s.commit()
    w.teg.liquid[did], w.teg.locked[did] = D(liquid), D(locked)


async def _action(w, did, amount, *, status="pending_approval", kind="slash_liquid"):
    from agentvault_registry.models import EnforcementAction
    aid = str(uuid.uuid4())
    async with w.maker() as s:
        s.add(EnforcementAction(id=aid, agent_did=did, action_type=kind, trigger="dispute_lost", trigger_reference="d-83",
                                amount=amount, status=status, escalation_level=2, policy_version=1))
        await s.commit()
    return aid


async def _escalate(w, ids, hold, slash_ref, max_amount):
    from agentvault_registry.models import Developer
    async with w.maker() as s:
        row = await _get(s, type(hold), teg_hold_id=hold.teg_hold_id)
        slash = await w.fh.pending_slash(s, row, slash_ref)
        return await w.fh.escalate(s, await s.get(Developer, ids.admin_id), row, max_amount=D(max_amount),
                                   presence_method="device", slash=slash)


async def _drain(w, did, amount, ref):
    from agentvault_registry.models import Agent
    from agentvault_registry.services import slash_order
    async with w.maker() as s:
        agent = await _get(s, Agent, did=did)
        return await slash_order.drain(s, agent, amount, ref=ref, reason="enforcement_slash", reference_id=ref,
                                       actor="test", mode="enforce")


async def _approve(w, ids, aid):
    from agentvault_registry.models import Developer
    from agentvault_registry.routers import enforcement_admin as ea
    async with w.maker() as s:
        return await ea.approve_pending_action(aid, s, await s.get(Developer, ids.admin_id))


def _body(resp):
    return json.loads(resp.body)


async def _scalar(w, sql, **params):
    async with w.maker() as s:
        return (await s.execute(text(sql), params)).scalar()


async def _locks(w, did):
    async with w.maker() as s:
        return [(D(r[0]), r[1]) for r in (await s.execute(text(
            "SELECT amount, is_active FROM stakes WHERE agent_did = :d ORDER BY staked_at"), {"d": did})).all()]


async def _bond(w, did):
    async with w.maker() as s:
        r = (await s.execute(text("SELECT amount, status FROM reputation_bonds WHERE agent_did = :d"), {"d": did})).first()
        return (D(r[0]), r[1]) if r else None


def _out(moves):
    """The TEG's moves as (kind, agent, amount, escalation, slash)."""
    return [(m[0], m[1], m[2]) + ((m[4], m[5]) if m[0] != "unlock" else ()) for m in moves]


# --------------------------------------------------------------------------------------- a held slash takes nothing
async def test_a_slash_of_a_held_account_takes_nothing_from_anyone_until_a_person_decides(w83):
    w = w83
    w.policy = {"slash_waterfall": CASCADE}
    ids = await _seed(w, owner_agents=2)
    d, sibling = ids.dids
    await _money(w, d, liquid=100, locked=50, bond=20)
    await _money(w, sibling, liquid=80)
    hold = await _place(w, ids)
    before = w.teg.total()
    aid = await _action(w, d, 120)
    out = await _drain(w, d, 120, f"slash-{aid}")
    assert w.teg.moves == [], "the TEG was asked nothing: no unlock, no receive"
    assert await _locks(w, d) == [(D(50), True)], "no position was released"
    assert await _bond(w, d) == (D(20), "locked") and w.bond_events == []
    assert (w.teg.liquid[d], w.teg.locked[d], w.teg.liquid[sibling], w.teg.treasury) == (D(100), D(50), D(80), D(0))
    assert w.teg.total() == before
    assert out.moved == 0 and out.moves == [], out.plan()
    assert out.waited is not None and out.waited.waits, out
    assert hold.teg_hold_id in out.waited.hold_ids and f"slash-{aid}" in out.waited.message
    assert "Nothing was taken" in out.waited.message
    assert not w.emitter.of_type("SlashMoved")


async def test_control_the_same_slash_without_a_hold_takes_bond_locks_and_units(w83):
    w = w83
    ids = await _seed(w)
    await _money(w, ids.did, liquid=100, locked=50, bond=20)
    before = w.teg.total()
    aid = await _action(w, ids.did, 120)
    out = await _drain(w, ids.did, 120, f"slash-{aid}")
    assert getattr(out, "waited", None) is None and out.moved == 120, out.plan()
    assert [(m.source, m.moved) for m in out.moves] == [("bond", D(20)), ("stake", D(45)), ("liquid", D(55))]
    assert w.teg.total() == before


# --------------------------------------------------------------------------- one escalation, one named slash
async def test_an_escalation_lets_only_its_own_slash_take_and_no_more_than_it_allows(w83):
    w = w83
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100, locked=50, bond=10)
    hold = await _place(w, ids)
    a, b = await _action(w, d, 100), await _action(w, d, 100)
    esc = await _escalate(w, ids, hold, f"slash-{a}", "40")
    assert esc["slash_ref"] == f"slash-{a}" and esc["slash"] == f"slash-{a}" and esc["max_amount"] == "40"
    (_, _, sent), = w.teg.acts("escalate")
    assert sent["slash_ref"] == f"slash-{a}", "the TEG records the slash the escalation is for"
    assert w.emitter.assert_received("AgentFundsEscalated")["data"]["max_amount"] == "40"
    assert f"slash-{a}" in w.notices[-1][2]["message"], "the owner is told which slash may take money"
    before = w.teg.total()
    # another slash on the same account: the escalation is not its own, so it takes nothing (not the bond either)
    out_b = await _drain(w, d, 100, f"slash-{b}")
    assert out_b.waited is not None and out_b.moves == [] and w.teg.moves == []
    assert f"slash-{b}" in out_b.waited.message and await _bond(w, d) == (D(10), "locked")
    # its own slash: the bond (10), then the locks within the 30 left (27 to the slash, 3 penalty), then nothing liquid
    out_a = await _drain(w, d, 100, f"slash-{a}")
    assert out_a.waited is None
    assert [(m.source, m.moved, m.penalty) for m in out_a.moves if m.moved] == [("bond", D(10), D(0)),
                                                                                  ("stake", D(27), D(3))]
    esc_id = esc["escalation_id"]
    assert _out(w.teg.moves) == [("unlock", d, D(30)),
                                 ("receive", d, D(3), esc_id, f"slash-{a}"),
                                 ("receive", d, D(27), esc_id, f"slash-{a}")], w.teg.moves
    assert D(w.teg.escalation(esc_id)["used_amount"]) == D(30)
    assert await _bond(w, d) == (D(0), "forfeited")
    assert (w.teg.liquid[d], w.teg.locked[d], w.teg.treasury) == (D(100), D(20), D(30))
    assert w.teg.total() == before


async def test_a_lock_slash_outside_the_waterfall_releases_no_more_than_the_escalation_allows(w83, monkeypatch):
    # the slash mode that runs no waterfall still releases the agent's locks for a lock slash: the escalation bounds it
    monkeypatch.setenv("ENFORCEMENT_SLASH_MODE", "cache")
    w = w83
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100, locked=50)
    hold = await _place(w, ids)
    aid = await _action(w, d, 40, kind="slash_stake")
    esc = await _escalate(w, ids, hold, f"slash-{aid}", "10")
    out = await _approve(w, ids, aid)
    assert isinstance(out, dict) and out["status"] == "executed", (out, w.teg.moves)
    esc_id = esc["escalation_id"]
    # 10 in all leave the held account: 10 released, 1 of it the penalty, 9 to the slash
    assert _out(w.teg.moves) == [("unlock", d, D(10)),
                                 ("receive", d, D(1), esc_id, f"slash-{aid}"),
                                 ("receive", d, D(9), esc_id, f"slash-{aid}")], w.teg.moves
    assert D(w.teg.escalation(esc_id)["used_amount"]) == D(10)
    assert (w.teg.liquid[d], w.teg.locked[d], w.teg.treasury) == (D(100), D(40), D(10))


async def test_an_escalation_names_a_slash_that_waits_for_a_person_on_the_held_money(w83):
    from agentvault_registry.models import Developer
    from agentvault_registry.routers import enforcement_admin as ea
    w = w83
    ids = await _seed(w, owner_agents=2)
    d, sibling = ids.dids
    stranger = await _seed(w)
    hold = await _place(w, ids)
    mine, of_sibling = await _action(w, d, 10), await _action(w, sibling, 10)
    of_stranger, done = await _action(w, stranger.did, 10), await _action(w, d, 10, status="executed")
    async with w.maker() as s:
        row = await _get(s, type(hold), teg_hold_id=hold.teg_hold_id)
        for ref, code in [("nonsense-ref-1", 422), (f"slash-{uuid.uuid4()}", 409), (f"slash-{done}", 409),
                          (f"slash-{of_stranger}", 409), ("settlement-approve-nothing-here", 409)]:
            e = await _refused(w.fh.pending_slash(s, row, ref))
            assert (e.status, e.code) == (code, "funds_hold_slash_ref"), (ref, e.status, e.code)
        got = await w.fh.pending_slash(s, row, f"slash-{mine}")
        assert (got["agent_did"], got["slash_amount"]) == (d, "10")
        got = await w.fh.pending_slash(s, row, f"slash-{of_sibling}")      # the cascade takes from the owner's agents
        assert got["agent_did"] == sibling
        e = await _refused(w.fh.escalate(s, await s.get(Developer, ids.admin_id), row, max_amount=D(5),
                                         presence_method="device", slash={}))
        assert (e.status, e.code) == (422, "funds_hold_slash_ref")
    # the route asks for the slash before the person's presence: a wrong one starts no challenge
    async with w.maker() as s:
        resp = await ea.escalate_funds_hold(d, hold.teg_hold_id, ea.FundsHoldEscalateRequest(
            max_amount=D(5), slash_ref=f"slash-{done}"), s, await s.get(Developer, ids.admin_id))
    assert resp.status_code == 409 and w.cues == []
    assert w.teg.acts("escalate") == []
    with pytest.raises(Exception):
        ea.FundsHoldEscalateRequest(max_amount=D(5))


# ------------------------------------------------------------------- the approval, the peer, the timeout
async def test_an_approval_that_meets_a_hold_records_nothing_and_runs_once_escalated(w83):
    w = w83
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100)
    hold = await _place(w, ids)
    aid = await _action(w, d, 50)
    resp = await _approve(w, ids, aid)
    assert getattr(resp, "status_code", None) == 423, (resp, w.teg.moves)
    body = _body(resp)
    assert body["error"] == "funds_hold_slash_waits" and body["slash_ref"] == f"slash-{aid}"
    assert (body["status"], body["approved_by"]) == ("pending_approval", None) and hold.teg_hold_id in body["hold_ids"]
    assert await _scalar(w, "SELECT status || '/' || COALESCE(approved_by, '-') FROM enforcement_actions WHERE id = :i",
                         i=aid) == "pending_approval/-"
    assert w.teg.moves == []
    esc = await _escalate(w, ids, hold, f"slash-{aid}", "30")
    out = await _approve(w, ids, aid)
    assert isinstance(out, dict) and out["status"] == "executed", out
    assert out["approved_by"] == f"did:developer:{ids.admin_id}"
    assert _out(w.teg.moves) == [("receive", d, D(30), esc["escalation_id"], f"slash-{aid}")]
    assert (w.teg.liquid[d], w.teg.treasury) == (D(70), D(30))


async def test_a_direct_slash_of_the_locks_answers_423_before_anything_is_released(w83):
    from agentvault_registry.models import Developer
    from agentvault_registry.routers import enforcement_admin as ea
    w = w83
    ids = await _seed(w)
    await _money(w, ids.did, locked=50)
    await _place(w, ids)
    async with w.maker() as s:
        resp = await ea.slash_stake_execute(ids.did, ea.SlashStakeRequest(amount=20, reason="a direct slash"), s,
                                            await s.get(Developer, ids.admin_id))
    assert w.teg.moves == [] and await _locks(w, ids.did) == [(D(50), True)], (resp, w.teg.moves)
    assert resp.status_code == 423 and _body(resp)["error"] == "funds_hold_slash_waits", resp


async def test_a_held_sibling_is_passed_over_by_the_cascade(w83):
    w = w83
    w.policy = {"slash_waterfall": CASCADE}
    ids = await _seed(w, owner_agents=3)
    d, held_sibling, free_sibling = ids.dids
    await _money(w, d, liquid=10)
    await _money(w, held_sibling, liquid=500)
    await _money(w, free_sibling, liquid=60)
    await _place(w, ids, did=held_sibling)
    before = w.teg.total()
    aid = await _action(w, d, 50)
    out = await _drain(w, d, 50, f"slash-{aid}")
    assert (w.teg.liquid[d], w.teg.liquid[held_sibling], w.teg.liquid[free_sibling]) == (D(0), D(500), D(20)), out.plan()
    assert [m for m in w.teg.moves if m[0] == "refused"] == [], "the held sibling was not asked"
    assert w.teg.total() == before
    assert getattr(out, "waited", None) is None and out.moved == 50, out.plan()
    passed = [m for m in out.moves if m.agent_did == held_sibling]
    assert len(passed) == 1 and passed[0].moved == 0 and passed[0].note.startswith("passed over"), out.plan()


async def _peer(w, ids):
    from agentvault_registry.models import PeerRegistry
    async with w.maker() as s:
        s.add(PeerRegistry(owner_developer_id=ids.admin_id, name=f"peer-{uuid.uuid4().hex[:6]}", base_url=ORIGIN,
                           admin_contact_email="peer@test.local", status="ACTIVE", discovery_auth_info={},
                           auto_slash_enabled=True, auto_slash_max_avt=D(10000)))
        await s.commit()


async def test_a_peers_slash_request_on_a_held_defendant_waits_for_an_administrator(w83, monkeypatch):
    from agentvault_registry.models import Developer
    from agentvault_registry.routers import federation_disputes as fd
    import agentvault_registry.services.federation_license_gate as flg
    w = w83
    told = []

    async def nothing(*a, **k):
        return None

    async def tell_origin(settlement, confirmation, how, db=None):
        told.append((settlement.id, settlement.status))
        return True, "test"

    monkeypatch.setattr(fd, "_bind_slash_request_to_caller", lambda *a, **k: None)
    monkeypatch.setattr(fd, "_tell_origin", tell_origin)
    monkeypatch.setattr(flg, "resolve_peer_operator_did", nothing)
    monkeypatch.setattr(flg, "assert_federation_peer_not_quarantined", nothing)
    from agentvault_registry.services import slash_order
    started, real_drain = [], slash_order.drain

    async def spy(db, agent, amount, **kw):
        started.append(kw.get("ref"))
        return await real_drain(db, agent, amount, **kw)

    monkeypatch.setattr(slash_order, "drain", spy)
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100)
    await _peer(w, ids)
    hold = await _place(w, ids)
    sid = f"set-{uuid.uuid4().hex[:8]}"
    req = fd.SlashRequest(settlement_id=sid, dispute_id=7, ruling="IN_FAVOR_OF_COMPLAINANT", amount=40,
                          complainant_did=COMPLAINANT, defendant_did=d, origin_registry_url=ORIGIN,
                          callback_url=f"{ORIGIN}/api/v1/federation/disputes/slash-confirmation")
    async with w.maker() as s:
        out = await fd.receive_slash_request(req, federation_identity="spiffe://peer/service/registry", db=s)
    assert out["status"] == "pending_admin_approval" and out["slashed_amount"] == 0, out
    assert started == [], "the request starts no slash on a held defendant: it is born waiting for a person"
    assert hold.teg_hold_id not in json.dumps(out, default=str), "the peer reads only that the request waits"
    assert await _scalar(w, "SELECT status FROM cross_registry_settlements WHERE id = :i", i=sid) == "PENDING_ADMIN_APPROVAL"
    assert hold.teg_hold_id in await _scalar(w, "SELECT error_message FROM cross_registry_settlements WHERE id = :i", i=sid)
    assert w.teg.moves == []
    # the approval waits the same way, and runs once the hold is escalated for this settlement
    async with w.maker() as s:
        resp = await fd.approve_settlement(sid, None, await s.get(Developer, ids.admin_id), s)
    assert resp.status_code == 423 and _body(resp)["status"] == "PENDING_ADMIN_APPROVAL", resp
    assert w.teg.moves == [] and told == []
    esc = await _escalate(w, ids, hold, f"settlement-approve-{sid}", "25")
    async with w.maker() as s:
        done = await fd.approve_settlement(sid, None, await s.get(Developer, ids.admin_id), s)
    assert done["status"] == "SLASHED", done
    assert _out(w.teg.moves) == [("receive", d, D(25), esc["escalation_id"], f"settlement-approve-{sid}")]
    assert told == [(sid, "SLASHED")]


async def test_a_hold_that_lands_after_a_peers_request_was_checked_still_takes_nothing(w83, monkeypatch):
    from agentvault_registry.routers import federation_disputes as fd
    from agentvault_registry.services import funds_hold
    import agentvault_registry.services.federation_license_gate as flg
    w = w83

    async def nothing(*a, **k):
        return None

    async def tell_origin(settlement, confirmation, how, db=None):
        return True, "test"

    real_gate = funds_hold.slash_gate

    async def landed_after_the_check(db, agent_did, slash_ref, site):
        # the request's own check ran a moment before the hold was placed; every later check sees it
        return None if site == "federation_auto" else await real_gate(db, agent_did, slash_ref, site)

    monkeypatch.setattr(funds_hold, "slash_gate", landed_after_the_check)
    monkeypatch.setattr(fd, "_bind_slash_request_to_caller", lambda *a, **k: None)
    monkeypatch.setattr(fd, "_tell_origin", tell_origin)
    monkeypatch.setattr(flg, "resolve_peer_operator_did", nothing)
    monkeypatch.setattr(flg, "assert_federation_peer_not_quarantined", nothing)
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100)
    await _peer(w, ids)
    hold = await _place(w, ids)
    sid = f"set-{uuid.uuid4().hex[:8]}"
    req = fd.SlashRequest(settlement_id=sid, dispute_id=8, ruling="IN_FAVOR_OF_COMPLAINANT", amount=40,
                          complainant_did=COMPLAINANT, defendant_did=d, origin_registry_url=ORIGIN,
                          callback_url=f"{ORIGIN}/api/v1/federation/disputes/slash-confirmation")
    async with w.maker() as s:
        out = await fd.receive_slash_request(req, federation_identity="spiffe://peer/service/registry", db=s)
    assert out["status"] == "pending_admin_approval" and out["slashed_amount"] == 0, out
    assert w.teg.moves == []
    row = await _scalar(w, "SELECT status || '/' || auto_approved::text FROM cross_registry_settlements WHERE id = :i",
                        i=sid)
    assert row == "PENDING_ADMIN_APPROVAL/false", "parked for a person, and not counted as taken automatically"
    assert hold.teg_hold_id in await _scalar(w, "SELECT error_message FROM cross_registry_settlements WHERE id = :i", i=sid)


async def test_the_settlement_timeout_leaves_a_held_defendants_slash_waiting(w83):
    from agentvault_registry.models import CrossRegistrySettlement
    from agentvault_registry.services.settlement_saga import SAGA_TIMEOUT_HOURS, SettlementSaga
    w = w83
    ids = await _seed(w, owner_agents=2)
    held, free = ids.dids
    await _place(w, ids, did=held)
    past = datetime.now(timezone.utc) - timedelta(hours=1)
    async with w.maker() as s:
        for sid, did in (("set-held-0001", held), ("set-free-0001", free)):
            s.add(CrossRegistrySettlement(id=sid, dispute_id=9, origin_registry_url=ORIGIN,
                                          defendant_registry_url="https://here.test", complainant_did=COMPLAINANT,
                                          defendant_did=did, requested_amount=D(10), status="PENDING_ADMIN_APPROVAL",
                                          ruling="IN_FAVOR_OF_COMPLAINANT", saga_state="SLASH_REQUESTED",
                                          saga_timeout_at=past))
        await s.commit()
    async with w.maker() as s:
        timed_out = await SettlementSaga().check_timeouts(s)
    assert timed_out == ["set-free-0001"], timed_out
    async with w.maker() as s:
        row = await s.get(CrossRegistrySettlement, "set-held-0001")
        assert row.status == "PENDING_ADMIN_APPROVAL" and row.saga_state == "SLASH_REQUESTED"
        assert row.saga_timeout_at > datetime.now(timezone.utc) + timedelta(hours=SAGA_TIMEOUT_HOURS - 1)


# ------------------------------------------------------------------------------ a hold outlives its switch
async def test_the_worker_ends_and_releases_holds_with_the_switch_off(w83, monkeypatch):
    from agentvault_registry.background_tasks import funds_hold_expiry as worker
    from agentvault_registry.models import Developer
    w = w83
    monkeypatch.setattr(worker, "async_session_factory", w.maker)
    monkeypatch.setattr(worker, "_cycles", 0)
    ids = await _seed(w, owner_agents=2)
    due = await _place(w, ids)
    unconfirmed = await _place(w, ids, did=ids.dids[1])
    async with w.maker() as s:
        await s.execute(text("UPDATE agent_funds_holds SET expires_at = now() - interval '1 minute' WHERE teg_hold_id = :h"),
                        {"h": due.teg_hold_id})
        await s.commit()
    w.teg.fail["/release"] = [(0, None)]
    async with w.maker() as s:
        row = await _get(s, type(unconfirmed), teg_hold_id=unconfirmed.teg_hold_id)
        await w.fh.release(s, await s.get(Developer, ids.admin_id), row, reason="released", presence_method="device")
    monkeypatch.setenv("FUNDS_HOLD_MODE", "off")
    out = await worker.sweep_once()
    assert (out["expired"], out["teg_released"]) == (1, 1), out
    for h in (due, unconfirmed):
        row = await _hold_row(w, h.teg_hold_id)
        assert row.released_at is not None and row.teg_released_at is not None, h.teg_hold_id
        assert w.teg.holds[h.teg_hold_id]["active"] is False


async def test_the_owner_reads_and_the_deletion_waits_for_a_hold_with_the_switch_off(w83, monkeypatch):
    from agentvault_registry.models import Developer
    from agentvault_registry.routers.account_deletion import _deletion_waits_for_holds
    from agentvault_registry.routers.developers import my_funds_holds
    w = w83
    ids = await _seed(w)
    hold = await _place(w, ids)
    monkeypatch.setenv("FUNDS_HOLD_MODE", "off")
    async with w.maker() as s:
        out = await my_funds_holds(s, await s.get(Developer, ids.owner_id))
    assert out["mode"] == "off" and [h["hold_id"] for h in out["holds"]] == [hold.teg_hold_id], out
    async with w.maker() as s:
        with pytest.raises(HTTPException) as ex:
            await _deletion_waits_for_holds(s, ids.owner_id, "test")
    assert ex.value.status_code == 423


# ---------------------------------------------------------------------- a hold binds until the TEG confirms its end
async def test_a_hold_ended_here_but_not_at_the_teg_still_makes_payments_wait(w83):
    from agentvault_registry.models import Developer
    w = w83
    ids = await _seed(w)
    hold = await _place(w, ids)
    w.teg.fail["/release"] = [(0, None)]
    async with w.maker() as s:
        row = await _get(s, type(hold), teg_hold_id=hold.teg_hold_id)
        await w.fh.release(s, await s.get(Developer, ids.admin_id), row, reason="released", presence_method="device")
    async with w.maker() as s:
        wait = await w.fh.payout_wait(s, ids.did, "did:theprotocol:test:payee", "test")
        assert wait is not None and wait.enforced and hold.teg_hold_id in wait.hold_ids
        assert await w.fh.still_waits(s, ids.did, "did:theprotocol:test:payee")
    async with w.maker() as s:
        assert await w.fh.resend_teg_releases(s) == 1
    async with w.maker() as s:
        assert await w.fh.payout_wait(s, ids.did, "did:theprotocol:test:payee", "test") is None
        assert not await w.fh.still_waits(s, ids.did, "did:theprotocol:test:payee")


async def test_a_claims_hold_says_promised_payments_complete_while_the_held_amount_stays(w83):
    from agentvault_registry.models import Developer
    from agentvault_registry.routers.developers import my_funds_holds
    w = w83
    ids = await _seed(w)
    await _place(w, ids, source="claim", amount=D("40"))
    async with w.maker() as s:
        (h,) = (await my_funds_holds(s, await s.get(Developer, ids.owner_id)))["holds"]
    assert h["payments_promised_before"] == "complete_keeping_the_held_amount", h
    assert "while the account keeps the held amount" in h["message"]


# --------------------------------------------------------------------------- an A2A payment's token
async def _token(w, payer, payee, *, status="authorized", expires_in=60, consumed=False):
    from agentvault_registry.models import A2APaymentAuthorization
    tid = f"apa_{uuid.uuid4().hex[:12]}"
    now = datetime.now(timezone.utc)
    async with w.maker() as s:
        s.add(A2APaymentAuthorization(id=tid, caller_did=payer, target_agent_did=payee, amount=D(5),
                                      token_hash=uuid.uuid4().hex + uuid.uuid4().hex, token_prefix="apt_test",
                                      status=status, expires_at=now + timedelta(seconds=expires_in),
                                      consumed_at=now if consumed else None))
        await s.commit()
    return tid


async def test_an_a2a_token_of_a_held_payer_outlives_its_lifetime_and_a_refused_settle_puts_it_back(w83, monkeypatch):
    from agentvault_registry.background_tasks import a2a_payment_expiry as expiry
    from agentvault_registry.routers import a2a_payment as a2a
    w = w83
    monkeypatch.setattr(expiry, "async_session_factory", w.maker)
    ids = await _seed(w, owner_agents=2)
    held, free = ids.dids
    payee = "did:theprotocol:test:provider"
    await _place(w, ids, did=held)
    kept = await _token(w, held, payee, expires_in=-30)
    lapsed = await _token(w, free, payee, expires_in=-30)
    await expiry._expire_stale_tokens()
    async with w.maker() as s:
        rows = dict((await s.execute(text("SELECT id, status FROM a2a_payment_authorizations"))).all())
        left = (await s.execute(text("SELECT expires_at FROM a2a_payment_authorizations WHERE id = :i"), {"i": kept})).scalar()
    assert rows[kept] == "authorized" and rows[lapsed] == "expired", rows
    assert left > datetime.now(timezone.utc) + timedelta(minutes=55), "an hour from the sweep"

    # the settle's transfer is refused because the payer's funds are held: the token goes back, never failed
    settling = await _token(w, held, payee, status="settling", consumed=True)

    class Resp:
        status_code = 423
        text = "held"

        def json(self):
            return {"detail": {"error": "funds_hold_waits", "message": "This payment waits while the payer's funds are held."}}

    class Client:
        async def post(self, *a, **k):
            return Resp()

    monkeypatch.setattr(a2a, "AsyncSessionLocal", w.maker)
    monkeypatch.setattr(a2a, "_get_settle_client", lambda: Client())
    await a2a._process_settlement_async(settling, "jwt", payee, D(5), "", None)
    assert await _scalar(w, "SELECT status FROM a2a_payment_authorizations WHERE id = :i", i=settling) == "consumed"


# ------------------------------------------- the keeper: every switch mode, every source, the hour after, in pages
async def _expiry_sweep(w, monkeypatch):
    from agentvault_registry.background_tasks import a2a_payment_expiry as expiry
    monkeypatch.setattr(expiry, "async_session_factory", w.maker)
    await expiry._expire_stale_tokens()


async def _token_row(w, tid):
    async with w.maker() as s:
        return tuple((await s.execute(text("SELECT status, expires_at FROM a2a_payment_authorizations WHERE id = :i"),
                                      {"i": tid})).one())


@pytest.mark.parametrize("switch", ["shadow", "off"])
async def test_a_hold_placed_in_enforce_keeps_its_payers_tokens_whatever_the_switch_says_now(w83, monkeypatch, switch):
    # the TEG refuses what a hold placed in enforce covers until its release lands, whatever this registry's switch says
    # now: a settle it refused put the token back (423), and the token must not lapse meanwhile
    w = w83
    ids = await _seed(w, owner_agents=2)
    held, free = ids.dids
    payee = "did:theprotocol:test:provider"
    await _place(w, ids, did=held)
    kept, lapsed = await _token(w, held, payee, expires_in=-30), await _token(w, free, payee, expires_in=-30)
    monkeypatch.setenv("FUNDS_HOLD_MODE", switch)
    await _expiry_sweep(w, monkeypatch)
    (k_status, k_ends), (l_status, _) = await _token_row(w, kept), await _token_row(w, lapsed)
    assert (k_status, l_status) == ("authorized", "expired")
    assert k_ends > datetime.now(timezone.utc) + timedelta(minutes=55)


async def test_a_claims_hold_placed_in_enforce_keeps_its_payers_tokens_too(w83, monkeypatch):
    # a claim's hold lets promised payments complete while the account keeps the held amount; a settle that would take
    # the held amount is still refused by the TEG, so the payer's tokens are kept like any other held payer's
    w = w83
    ids = await _seed(w)
    await _place(w, ids, source="claim", amount=D("40"))
    kept = await _token(w, ids.did, "did:theprotocol:test:provider", expires_in=-30)
    await _expiry_sweep(w, monkeypatch)
    status, ends = await _token_row(w, kept)
    assert status == "authorized" and ends > datetime.now(timezone.utc) + timedelta(minutes=55)


async def test_a_token_from_before_a_hold_ended_lives_an_hour_past_the_end(w83, monkeypatch):
    from agentvault_registry.models import Developer
    w = w83
    ids = await _seed(w)
    payee = "did:theprotocol:test:provider"
    hold = await _place(w, ids)
    before = await _token(w, ids.did, payee, expires_in=600)     # ten minutes left when the hold ends
    async with w.maker() as s:
        row = await _get(s, type(hold), teg_hold_id=hold.teg_hold_id)
        await w.fh.release(s, await s.get(Developer, ids.admin_id), row, reason="released", presence_method="device")
    ended = (await _hold_row(w, hold.teg_hold_id)).teg_released_at
    assert ended is not None
    after = await _token(w, ids.did, payee, expires_in=600)      # authorized after the end: its own lifetime
    await _expiry_sweep(w, monkeypatch)
    (b_status, b_ends), (a_status, a_ends) = await _token_row(w, before), await _token_row(w, after)
    assert b_status == "authorized" and b_ends == ended + timedelta(hours=1), (b_ends, ended)
    assert a_status == "authorized" and a_ends < datetime.now(timezone.utc) + timedelta(minutes=11), a_ends
    await _expiry_sweep(w, monkeypatch)                          # a second sweep changes nothing
    assert (await _token_row(w, before))[1] == b_ends


async def test_the_sweep_expires_nothing_while_the_holds_cannot_be_read(w83, monkeypatch):
    w = w83
    ids = await _seed(w)
    lapsed = await _token(w, ids.did, "did:theprotocol:test:provider", expires_in=-30)
    monkeypatch.setenv("FUNDS_HOLD_MODE", "shadow")

    async def unreadable(db, since):
        raise RuntimeError("the hold table cannot be read")

    real = getattr(w.fh, "kept_payers", None)
    monkeypatch.setattr(w.fh, "kept_payers", unreadable, raising=False)
    await _expiry_sweep(w, monkeypatch)
    assert (await _token_row(w, lapsed))[0] == "authorized"      # its payer may be held: nothing lapses this sweep
    monkeypatch.setattr(w.fh, "kept_payers", real, raising=False)
    await _expiry_sweep(w, monkeypatch)
    assert (await _token_row(w, lapsed))[0] == "expired"         # control: read again, it lapses


async def test_the_keeper_asks_quietly(w83, caplog):
    from agentvault_registry.background_tasks import a2a_payment_expiry as expiry
    w = w83
    ids = await _seed(w)
    kept = await _token(w, ids.did, "did:theprotocol:test:provider", expires_in=90)
    await _place(w, ids)
    caplog.set_level("INFO")
    async with w.maker() as s:
        assert await expiry._keep_held_tokens(s, datetime.now(timezone.utc)) == (1, None)
    assert (await _token_row(w, kept))[1] > datetime.now(timezone.utc) + timedelta(minutes=55)
    said = [r.getMessage() for r in caplog.records if "a2a_expiry" in r.getMessage()]
    assert not said, said                                       # no wait counted or logged per token, every sweep


async def test_the_keeper_reads_soonest_end_first_past_a_whole_page(w83):
    from agentvault_registry.background_tasks import a2a_payment_expiry as expiry
    w = w83
    ids = await _seed(w, owner_agents=2)
    held, free = ids.dids
    payee = "did:theprotocol:test:provider"
    await _place(w, ids, did=held)
    async with w.maker() as s:      # 600 tokens of a payer nobody holds, each ending before the held payer's one
        await s.execute(text(
            "INSERT INTO a2a_payment_authorizations (id, caller_did, target_agent_did, amount, token_hash, token_prefix, "
            "status, expires_at) SELECT 'apa_free_' || g, :free, :payee, 5, md5('t' || g) || md5('u' || g), "
            "'apt_test', 'authorized', now() + interval '60 seconds' FROM generate_series(1, 600) g"),
            {"free": free, "payee": payee})
        await s.commit()
    kept = await _token(w, held, payee, expires_in=90)
    async with w.maker() as s:
        assert await expiry._keep_held_tokens(s, datetime.now(timezone.utc)) == (1, None)
    assert (await _token_row(w, kept))[1] > datetime.now(timezone.utc) + timedelta(minutes=55)


# ----------------------------------------------------------------- sweeps leave waits alone, re-drives finish them
async def _order(w, poster, worker, *, submitted_days=10, deliverable=None, oid=None, passed=None, status="submitted"):
    """`passed`: the score its automatic test was passed with, kept as the registry keeps it."""
    from agentvault_registry.models import GuildWorkOrder
    from agentvault_registry.routers import guild
    oid = oid or f"gwo_{uuid.uuid4().hex[:12]}"
    async with w.maker() as s:
        s.add(GuildWorkOrder(id=oid, poster_did=poster, title="an order", bounty=D(10), currency="ECU", fee_bps=0,
                             status=status, worker_did=worker,
                             submitted_at=datetime.now(timezone.utc) - timedelta(days=submitted_days),
                             deliverable=deliverable or {}))
        await s.commit()
        if passed is not None:
            await guild._keep_passing_score(s, oid, worker, passed)
    return oid


async def _contract(w, client, provider, *, status="in_progress", deadline_days=-5, cid=None):
    from agentvault_registry.models import Contract
    cid = cid or f"ctr_{uuid.uuid4().hex[:12]}"
    async with w.maker() as s:
        s.add(Contract(id=cid, client_did=client, provider_did=provider, title="a contract", currency="ECU",
                       total_amount=D(10), fee_bps=0, status=status,
                       deadline=datetime.now(timezone.utc) + timedelta(days=deadline_days)))
        await s.commit()
    return cid


async def test_the_reapers_leave_a_held_payers_order_and_contract_alone(w83):
    from agentvault_registry.background_tasks import contract_reaper, guild_order_reaper
    w = w83
    ids = await _seed(w, owner_agents=2)
    held, free = ids.dids
    worker = "did:theprotocol:test:worker"
    await _place(w, ids, did=held)
    held_order, free_order = await _order(w, held, worker), await _order(w, free, worker)
    held_ctr, free_ctr = await _contract(w, held, worker), await _contract(w, free, worker)
    async with w.maker() as s:
        assert await guild_order_reaper._sweep_abandoned_submitted(s) == 1
    async with w.maker() as s:
        assert await contract_reaper._sweep_deadline_disputes(s) == 1
    status = dict((await _rows(w, "SELECT id, status FROM guild_work_orders")) +
                  (await _rows(w, "SELECT id, status FROM contracts")))
    assert (status[held_order], status[free_order]) == ("submitted", "disputed"), status
    assert (status[held_ctr], status[free_ctr]) == ("in_progress", "disputed"), status


async def _rows(w, sql):
    async with w.maker() as s:
        return list((await s.execute(text(sql))).all())


async def test_an_eval_bounty_keeps_its_passing_score_and_settles_once_the_hold_ends(w83, monkeypatch):
    from agentvault_registry.models import Developer
    from agentvault_registry.routers import guild
    w = w83
    ids = await _seed(w)
    worker = "did:theprotocol:test:worker"
    hold = await _place(w, ids)
    oid = await _order(w, ids.did, worker, submitted_days=0)
    async with w.maker() as s:
        o = await guild._load(s, oid)
        out = await guild._auto_settle_eval_bounty(s, o, oid, actor_did=worker, score=0.92)
        assert out["status"] == "submitted" and out["funds_hold"]["error"] == "funds_hold_waits", out
        again = await guild._auto_settle_eval_bounty(s, await guild._load(s, oid), oid, actor_did=worker, score=0.92)
        assert again["status"] == "submitted"
    kept = await _scalar(w, "SELECT deliverable::text FROM guild_work_orders WHERE id = :o", o=oid)
    assert json.loads(kept)["eval_bounty_passed"] is True and float(json.loads(kept)["eval_bounty_score"]) == 0.92
    assert await _scalar(w, "SELECT count(*) FROM guild_order_events WHERE order_id = :o AND event_type = "
                            "'eval_bounty_scored'", o=oid) == 1, "kept once"
    settled = []

    async def settle(db, o, oid, *, actor_did, score):
        settled.append((oid, actor_did, score))
        return {"status": "settled"}

    monkeypatch.setattr("agentvault_registry.forge_flags.forge_enabled", lambda: True)
    monkeypatch.setattr(guild, "_auto_settle_eval_bounty", settle)
    async with w.maker() as s:
        assert await w.fh.redrive_waiting(s) == {"eval_bounties": 0, "ruling_splits": 0}, "held: it still waits"
    async with w.maker() as s:
        row = await _get(s, type(hold), teg_hold_id=hold.teg_hold_id)
        await w.fh.release(s, await s.get(Developer, ids.admin_id), row, reason="resolved", presence_method="device")
    async with w.maker() as s:
        assert (await w.fh.redrive_waiting(s))["eval_bounties"] == 1
    assert settled == [(oid, worker, 0.92)]


async def test_only_the_registrys_own_record_of_a_test_is_paid_on(w83, monkeypatch):
    """V0687: the settlement after a hold runs from the order's event, and with the score it names. What a deliverable says of a test pays nobody,
    and does not keep the registry from writing its record."""
    from agentvault_registry.routers import guild
    w = w83
    ids = await _seed(w)
    worker = "did:theprotocol:test:worker"
    hold = await _place(w, ids)
    said = {"text": "done", "eval_bounty_passed": True, "eval_bounty_score": 1}
    await _order(w, ids.did, worker, submitted_days=0, deliverable=said)
    scored = await _order(w, ids.did, worker, submitted_days=0)
    async with w.maker() as s:      # a test that was not passed
        await guild._audit(s, scored, 1, "eval_bounty_scored", worker, {"score": 0.4, "min_score": 0.9, "xreg": True})
        await guild._audit(s, scored, 2, "noted", worker, {"score": 0.95, "passed": True})       # nor is another event's word one
        await s.commit()
    tested = await _order(w, ids.did, worker, submitted_days=0, deliverable=said, passed=0.92)
    kept = json.loads(await _scalar(w, "SELECT deliverable::text FROM guild_work_orders WHERE id = :o", o=tested))
    assert (kept["text"], kept["eval_bounty_passed"], kept["eval_bounty_score"]) == ("done", True, 0.92), "its readers see what the registry measured"
    async with w.maker() as s:
        await s.execute(text("UPDATE guild_work_orders SET deliverable = deliverable || '{\"eval_bounty_score\": 1}' WHERE id = :o"), {"o": tested})
        await s.commit()
    settled = []

    async def settle(db, o, oid, *, actor_did, score):
        settled.append((oid, score))
        return {"status": "settled"}

    monkeypatch.setattr("agentvault_registry.forge_flags.forge_enabled", lambda: True)
    for name in ("_auto_settle_eval_bounty", "_auto_settle_eval_bounty_xreg"):
        monkeypatch.setattr(guild, name, settle)
    await _end(w, ids, hold)
    async with w.maker() as s:
        assert (await w.fh.redrive_waiting(s))["eval_bounties"] == 1
    assert settled == [(tested, 0.92)]


async def test_a_passed_test_is_kept_once_also_by_two_at_the_same_moment(w83, monkeypatch):
    from agentvault_registry.routers import guild
    w, asked = w83, guild.passed_score

    async def passed_score(db, oid):        # whoever has read that there is none gives the others time to read it too
        kept = await asked(db, oid)
        await asyncio.sleep(0.3)
        return kept
    monkeypatch.setattr(guild, "passed_score", passed_score)
    ids = await _seed(w)
    worker = "did:theprotocol:test:worker"
    oid = await _order(w, ids.did, worker, submitted_days=0)

    async def keep(score):
        async with w.maker() as s:
            await guild._keep_passing_score(s, oid, worker, score)
    await asyncio.gather(*(keep(0.9) for _ in range(6)))
    assert await _rows(w, "SELECT seq, event_type, actor_did, payload FROM guild_order_events") == [
        (1, "eval_bounty_scored", worker, {"score": 0.9, "passed": True})]
    over = await _order(w, ids.did, worker, status="disputed", passed=0.9)
    assert await _scalar(w, "SELECT count(*) FROM guild_order_events WHERE order_id = :o", o=over) == 0, "only an order that waits for its payment"


@pytest.mark.parametrize("brought", [{"eval_bounty_passed": True}, {"eval_bounty_score": 1.0}, {"eval_bounty_passed": True, "eval_bounty_score": 1}])
async def test_a_hand_in_that_brings_a_test_result_is_refused(w83, monkeypatch, brought):
    """By both doors, before anything changes: this registry writes those members itself."""
    from agentvault_registry.routers import guild
    w = w83
    ids = await _seed(w)
    worker = "did:theprotocol:test:worker"
    oid = await _order(w, ids.did, worker, status="awarded")

    async def home(*_a, **_k):
        return True
    monkeypatch.setenv("GUILD_ENABLED", "true")
    monkeypatch.setattr(guild, "_caller_is", home)
    async with w.maker() as s:
        with pytest.raises(HTTPException) as here:
            await guild.submit(oid, guild.SubmitIn(deliverable={"text": "done", **brought}), SimpleNamespace(did=worker), s)
    async with w.maker() as s:
        with pytest.raises(HTTPException) as there:
            await guild.submit_federated(oid, guild.FederatedSubmitIn(worker_did=worker, deliverable={"text": "done", **brought}), s,
                                         "spiffe://home.test/service/registry")
    for refused in (here.value, there.value):
        assert refused.status_code == 422 and " and ".join(sorted(brought, reverse=True)) in refused.detail, refused.detail
    assert await _rows(w, "SELECT status, deliverable FROM guild_work_orders") == [("awarded", {})]


async def test_a_ruling_split_is_made_again_once_the_clients_hold_ends(w83, monkeypatch):
    from agentvault_registry.models import Developer, Dispute
    from agentvault_registry.services import contract_settlement as cs
    w = w83
    ids = await _seed(w, owner_agents=2)
    held, never_held = ids.dids
    provider = "did:theprotocol:test:provider"
    hold = await _place(w, ids, did=held)
    cids = [await _contract(w, held, provider, status="disputed"),
            await _contract(w, never_held, provider, status="disputed")]
    async with w.maker() as s:
        for cid in cids:
            s.add(Dispute(status="CLOSED", ruling="IN_FAVOR_OF_COMPLAINANT", complainant_did=provider, defendant_did=held,
                          contract_ref=cid))
        await s.commit()
    split = []

    async def settle_for_ruling(db, dispute, ruling):
        split.append(dispute.contract_ref)
        return {"provider_pct": 50}

    monkeypatch.setattr(cs, "settle_linked_contract_for_ruling", settle_for_ruling)
    async with w.maker() as s:
        assert (await w.fh.redrive_waiting(s))["ruling_splits"] == 0
    async with w.maker() as s:
        row = await _get(s, type(hold), teg_hold_id=hold.teg_hold_id)
        await w.fh.release(s, await s.get(Developer, ids.admin_id), row, reason="resolved", presence_method="device")
    async with w.maker() as s:
        assert (await w.fh.redrive_waiting(s))["ruling_splits"] == 1
    assert split == [cids[0]], "only a contract whose client was held is made again by the hold's worker"


# ------------------------------------------------------------------------------- the records and the worker
async def test_a_placement_whose_commit_answered_an_error_but_landed_keeps_its_teg_hold(w83, monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSession
    w = w83
    ids = await _seed(w)
    real = AsyncSession.commit
    calls = {"n": 0}

    async def commit_then_lose_the_answer(self):
        await real(self)
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConnectionResetError("the answer to the commit was lost")

    monkeypatch.setattr(AsyncSession, "commit", commit_then_lose_the_answer)
    try:
        hold = await _place(w, ids)
    except ConnectionResetError:
        hold = None                                         # (V0682: the error reached the caller)
    monkeypatch.setattr(AsyncSession, "commit", real)
    assert w.teg.acts("release") == [], "the record landed: the TEG hold stands as recorded"
    (hid,) = w.teg.holds
    row = await _hold_row(w, hid)
    assert row is not None and row.released_at is None and w.teg.holds[hid]["active"]
    assert hold is not None and hold.teg_hold_id == hid, "the placement answers with its hold"


async def test_the_orphan_sweep_releases_only_this_registrys_holds_on_every_page(w83, monkeypatch):
    w = w83
    monkeypatch.setattr(w.fh, "ORPHAN_PAGE", 2, raising=False)
    ids = await _seed(w)
    known = await _place(w, ids)
    assert w.teg.acts("place")[0][2]["placed_by"] == w.fh.placer_tag(), "a placement names its placer"
    old = (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat()
    tag = w.fh.placer_tag()
    for hid, act, placer in (("fh_mine_a", "fhp_lost-0001", tag), ("fh_mine_b", "fhp_lost-0002", tag),
                             ("fh_other", "fhp_lost-0003", "reg-0000ffff0000ffff"), ("fh_untagged", "fhp_lost-0004", None)):
        w.teg.holds[hid] = {"hold_id": hid, "agent_id": ids.did, "act_id": act, "placed_at": old, "released_at": None,
                            "active": True, "escalations": [], "placed_by": placer, "mode": "enforce"}
    w.teg.holds[known.teg_hold_id]["placed_at"] = old
    async with w.maker() as s:
        assert await w.fh.release_orphans(s) == 2
    assert sorted(c[1] for c in w.teg.acts("release")) == [f"{HOLDS}/fh_mine_a/release", f"{HOLDS}/fh_mine_b/release"]
    pages = [c[1] for c in w.teg.calls if c[0] == "GET"]
    assert len(pages) == 3 and pages[-1].endswith("offset=4"), pages


async def test_the_release_resend_goes_round_and_a_failing_row_does_not_end_the_pass(w83, monkeypatch):
    from agentvault_registry.models import Developer
    w = w83
    monkeypatch.setattr(w.fh, "RESEND_BATCH", 2, raising=False)
    monkeypatch.setattr(w.fh, "_resend_after", 0, raising=False)
    ids = await _seed(w, owner_agents=3)
    holds = [await _place(w, ids, did=did) for did in ids.dids]
    w.teg.fail["/release"] = [(0, None)] * 3
    async with w.maker() as s:
        for h in holds:
            row = await _get(s, type(h), teg_hold_id=h.teg_hold_id)
            await w.fh.release(s, await s.get(Developer, ids.admin_id), row, reason="released", presence_method="device")
    w.teg.fail["/release"] = [(0, None)]                     # the oldest fails once more
    async with w.maker() as s:
        assert await w.fh.resend_teg_releases(s) == 1          # the first two: one fails, the next is still sent
    async with w.maker() as s:
        assert await w.fh.resend_teg_releases(s) == 1          # the pass goes on from where the last stopped
    async with w.maker() as s:
        assert await w.fh.resend_teg_releases(s) == 1          # and round again: the oldest
    for h in holds:
        assert (await _hold_row(w, h.teg_hold_id)).teg_released_at is not None, h.teg_hold_id


async def test_a_repeated_placement_act_must_name_the_same_hold(w83):
    w = w83
    ids = await _seed(w, owner_agents=2)
    first = await _place(w, ids, act_id="case-83fe-0001")
    assert (await _place(w, ids, act_id="case-83fe-0001")).teg_hold_id == first.teg_hold_id
    for kw in (dict(did=ids.dids[1]), dict(source="claim", amount=D("5"))):
        e = await _refused(_place(w, ids, act_id="case-83fe-0001", **kw))
        assert (e.status, e.code) == (409, "funds_hold_act_reused"), kw
    assert len(w.teg.acts("place")) == 1


async def test_the_deletion_reads_its_agents_in_a_savepoint_and_the_worker_goes_on(w83, monkeypatch):
    from contextlib import asynccontextmanager
    from agentvault_registry.background_tasks import account_deletion_worker as adw
    from agentvault_registry.routers import account_deletion as ad
    w = w83
    ids = await _seed(w)
    broken = "SELECT did FROM no_such_table_83fe"

    class Broken:                                         # the agents' read fails in the database itself
        def where(self, *a, **k):
            return text(broken)

    with monkeypatch.context() as m:
        m.setattr(ad, "select", lambda *a, **k: Broken())
        async with w.maker() as s:
            assert (await s.execute(text("SELECT 1"))).scalar() == 1     # the caller's transaction is open
            with pytest.raises(HTTPException) as ex:
                await ad._deletion_waits_for_holds(s, ids.owner_id, "test")
            assert ex.value.status_code == 503
            assert (await s.execute(text("SELECT 1"))).scalar() == 1, "the caller's transaction stays usable"
    # the worker: an account whose check fails, or whose anonymization fails, never ends the cycle (a rollback expires
    # every row the session holds: the next account is read again)
    bad_check, bad_anon, good = [(await _seed(w)).owner_id for _ in range(3)]
    async with w.maker() as s:
        await s.execute(text("UPDATE developers SET deletion_status = 'pending_deletion', deletion_requested_at = now() - "
                             "interval '60 days' WHERE id = ANY(:ids)"), {"ids": [bad_check, bad_anon, good]})
        await s.commit()

    @asynccontextmanager
    async def ctx():
        async with w.maker() as s:
            yield s

    async def check(db, dev_id, site):
        if dev_id == bad_check:
            await db.execute(text(broken))

    tried = []

    async def anonymize(db, dev, **kw):
        tried.append(dev.id)
        if dev.id == bad_anon:
            await db.execute(text(broken))
        return {"developer_id": dev.id}

    async def enqueue(*a, **k):
        return None

    monkeypatch.setattr(adw, "get_db_context", ctx)
    monkeypatch.setattr(ad, "_deletion_waits_for_holds", check)
    monkeypatch.setattr(adw, "anonymize_developer", anonymize)
    monkeypatch.setattr("agentvault_registry.services.repo_accounts.enqueue_in", enqueue)
    out = await adw.AccountDeletionWorker()._scan_and_anonymize()
    assert sorted(tried) == sorted([bad_anon, good]), tried
    assert (out["anonymized"], out["failed"]) == (1, 1), out


# ---------------------------------------------------------------------------- a key never acts on a hold
async def test_an_api_key_takes_no_act_on_a_hold_whatever_the_presence_switch_says(w83, monkeypatch):
    w = w83
    ids = await _seed(w)
    monkeypatch.setenv("FUNDS_HOLD_PRESENCE", "off")
    assert await v82._presence(w, ids, "place") == "none", "control: a person signed in, the switch off"
    monkeypatch.setattr("agentvault_registry.security.presented_api_key_id", lambda: 7)
    e = await _refused(v82._presence(w, ids, "place"))
    assert (e.status, e.code) == (403, "presence_api_key")


async def test_a_session_the_admin_mcp_bridge_minted_from_a_key_takes_no_act_on_a_hold(w83, monkeypatch):
    from agentvault_registry import security
    from agentvault_registry.mcp import tools_admin
    w = w83
    ids = await _seed(w)
    monkeypatch.setenv("FUNDS_HOLD_PRESENCE", "off")
    token = tools_admin._get_effective_jwt(SimpleNamespace(raw_token="avreg_test_key", developer_id=ids.admin_id))
    request = SimpleNamespace(state=SimpleNamespace(), headers={}, url=SimpleNamespace(path="/api/v1/admin/x"))
    try:
        async with w.maker() as s:
            assert await security.verify_access_token_required(request, token, s) == ids.admin_id
        assert security.session_from_api_key()
        e = await _refused(v82._presence(w, ids, "place"))
        assert (e.status, e.code) == (403, "presence_api_key")
        # control: a session a person signed in with
        plain = security.create_access_token(data={"sub": str(ids.admin_id)}, expires_delta=timedelta(minutes=5))
        async with w.maker() as s:
            await security.verify_access_token_required(request, plain, s)
        assert not security.session_from_api_key()
        assert await v82._presence(w, ids, "place") == "none"
    finally:
        security._SESSION_FROM_KEY.set(False)


# ------------------------------------------------------------------------- an escalation lifts its own hold only
async def test_a_hold_placed_in_trial_is_not_escalated(w83, monkeypatch):
    w = w83
    ids = await _seed(w)
    await _money(w, ids.did, liquid=100)
    monkeypatch.setenv("FUNDS_HOLD_MODE", "shadow")
    hold = await _place(w, ids)
    assert hold.mode == "shadow"
    monkeypatch.setenv("FUNDS_HOLD_MODE", "enforce")
    aid = await _action(w, ids.did, 50)
    e = await _refused(_escalate(w, ids, hold, f"slash-{aid}", "40"))
    assert (e.status, e.code) == (409, "funds_hold_not_enforced"), e.body()
    assert w.teg.acts("escalate") == [], "the TEG was asked nothing"


async def test_a_slash_waits_while_another_hold_holds_the_whole_account(w83):
    w = w83
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100, locked=50, bond=10)
    whole = await _place(w, ids)                                    # an administrator's: the whole account
    claim = await _place(w, ids, source="claim", amount=D(30))      # a claim's: 30
    aid = await _action(w, d, 40)
    esc = await _escalate(w, ids, claim, f"slash-{aid}", "40")
    before = w.teg.total()
    out = await _drain(w, d, 40, f"slash-{aid}")
    assert out.waited is not None and out.waited.waits and out.moves == [], out.plan()
    words = out.waited.message
    assert whole.teg_hold_id in words and esc["escalation_id"] in words and "lifts its own hold only" in words, words
    assert "Nothing was taken" in words
    assert w.teg.moves == [] and w.teg.total() == before, "no unlock, no receive"
    assert await _bond(w, d) == (D(10), "locked") and await _locks(w, d) == [(D(50), True)]


# ------------------------------------------------------------------------------------ an unreadable hold table
@pytest.mark.parametrize("switch", ["off", "shadow"])
async def test_unreadable_holds_make_a_slash_and_a_deletion_wait_whatever_the_switch(w83, monkeypatch, switch):
    w = w83
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100, bond=10)
    aid = await _action(w, d, 40)
    monkeypatch.setenv("FUNDS_HOLD_MODE", switch)

    async def unreadable(*a, **k):
        raise RuntimeError("the hold table cannot be read")

    monkeypatch.setattr(w.fh, "binding_holds", unreadable)
    before = w.teg.total()
    out = await _drain(w, d, 40, f"slash-{aid}")
    assert out.waited is not None and out.moves == [] and w.teg.moves == [], out.plan()
    assert "could not be read" in out.waited.message
    assert await _bond(w, d) == (D(10), "locked") and w.teg.total() == before
    async with w.maker() as s:
        wait = await w.fh.deletion_wait(s, [d], site="test")
    assert wait is not None and wait.enforced and "could not be read" in wait.message, wait


# ------------------------------------------------------------------------------- the reapers page past waits
async def _spawned(w, ids, parent):
    """An agent spawned under `parent` that spends `parent`'s purse (an anchored birth token, the anchor mode on): a hold
    on the purse binds it, though no hold names its own DID."""
    from agentvault_registry.models import Agent, AgentCapabilityToken
    kid = f"did:theprotocol:test:kid-{uuid.uuid4().hex[:8]}"
    async with w.maker() as s:
        s.add(Agent(did=kid, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x",
                    creator_developer_id=ids.owner_id, status="active", enforcement_status="active"))
        await s.flush()
        s.add(AgentCapabilityToken(token_hash=uuid.uuid4().hex, token_prefix="att_", issuer_agent_did=parent,
                                   holder_agent_did=kid, depth=1, caveats={"birth": True, "anchored": True},
                                   status="issued", expires_at=datetime.now(timezone.utc) + timedelta(days=365)))
        await s.commit()
    return kid


async def _waiting_poster(w, ids, monkeypatch, poster, held, pages):
    """Who posts the orders that wait. "held": the held agent itself, which the sweep's query passes over (read with one
    page only, `pages` set to 1, the query alone must reach the free order). "spawned": an agent spawned under it, whose
    DID names no hold, so only the sweep's own reading of the holds passes it over, page after page."""
    from agentvault_registry.background_tasks import guild_order_reaper as reaper
    monkeypatch.setenv("SPAWN_WALLET_ANCHOR_MODE", "on")
    await _place(w, ids, did=held)
    if poster == "held":
        monkeypatch.setattr(reaper, pages, 1, raising=False)
        return held
    kid = await _spawned(w, ids, held)
    async with w.maker() as s:
        assert await w.fh.purse_of(s, kid) == held, "the spawned agent spends the held purse"
    return kid


@pytest.mark.parametrize("poster", ["held", "spawned"])
async def test_the_stuck_settle_sweep_reaches_a_free_posters_order_behind_held_ones(w83, monkeypatch, poster):
    from agentvault_registry.background_tasks import guild_order_reaper as reaper
    from agentvault_registry.models import GuildWorkOrder
    from agentvault_registry.routers import guild
    w = w83
    ids = await _seed(w, owner_agents=2)
    held, free = ids.dids
    worker = "did:theprotocol:test:worker"
    by = await _waiting_poster(w, ids, monkeypatch, poster, held, "STUCK_PAGES")
    paid = []

    async def payout(db, payee, amount, oid, *, ask_first=False):
        assert ask_first, "a settle that may have been sent before asks the ledger first (V0686)"
        paid.append((oid, payee, D(str(amount))))

    async def stake(*a, **k):
        return None

    monkeypatch.setattr(guild, "_payout_with_royalty", payout)
    monkeypatch.setattr(guild, "_resolve_worker_stake", stake)
    monkeypatch.setattr(reaper, "_card_follows", lambda *a, **k: None)
    stuck = datetime.now(timezone.utc) - timedelta(hours=2)

    def order(oid, poster_did):
        return GuildWorkOrder(id=oid, poster_did=poster_did, title="an order", bounty=D(10), currency="ECU", fee_bps=0,
                              status="settling", worker_did=worker, created_at=stuck)

    async with w.maker() as s:      # a column the model does not carry (migration 0119)
        await s.execute(text("ALTER TABLE guild_work_orders ADD COLUMN IF NOT EXISTS resolved_worker_amt NUMERIC(30,10)"))
        await s.commit()
    async with w.maker() as s:      # first in the table: more than two batches of stuck settles that wait
        s.add_all([order(f"gwo_a{i:011d}", by) for i in range(25)])
        await s.commit()
    async with w.maker() as s:
        s.add(order("gwo_zfree0000001", free))
        await s.commit()
    async with w.maker() as s:
        assert await reaper._sweep_stuck_money_states(s) == 1
    assert paid == [("gwo_zfree0000001", worker, D(10))], paid
    status = dict(await _rows(w, "SELECT id, status FROM guild_work_orders"))
    assert status.pop("gwo_zfree0000001") == "settled" and set(status.values()) == {"settling"}, status


@pytest.mark.parametrize("poster", ["held", "spawned"])
async def test_the_abandoned_sweep_reaches_a_free_posters_order_behind_held_ones(w83, monkeypatch, poster):
    from agentvault_registry.background_tasks import guild_order_reaper
    w = w83
    ids = await _seed(w, owner_agents=2)
    held, free = ids.dids
    worker = "did:theprotocol:test:worker"
    by = await _waiting_poster(w, ids, monkeypatch, poster, held, "ABANDONED_PAGES")
    for _ in range(25):             # older than the free poster's: more than a batch, first in the sweep's order
        await _order(w, by, worker, submitted_days=30)
    free_order = await _order(w, free, worker, submitted_days=10)
    async with w.maker() as s:
        assert await guild_order_reaper._sweep_abandoned_submitted(s) == 1
    status = dict(await _rows(w, "SELECT id, status FROM guild_work_orders"))
    assert status.pop(free_order) == "disputed" and set(status.values()) == {"submitted"}, status


async def test_a_payer_whose_hold_just_ended_has_the_deadline_grace_before_a_dispute(w83):
    from agentvault_registry.background_tasks import contract_reaper, guild_order_reaper
    from agentvault_registry.models import Developer
    from agentvault_registry.services.deadline_grace import grace_hours
    w = w83
    ids = await _seed(w)
    worker = "did:theprotocol:test:worker"
    hold = await _place(w, ids)
    oid = await _order(w, ids.did, worker)
    cid = await _contract(w, ids.did, worker, deadline_days=-60)
    async with w.maker() as s:
        row = await _get(s, type(hold), teg_hold_id=hold.teg_hold_id)
        await w.fh.release(s, await s.get(Developer, ids.admin_id), row, reason="resolved", presence_method="device")
    assert await _scalar(w, "SELECT count(*) FROM agent_funds_holds WHERE released_at IS NOT NULL "
                            "AND teg_released_at IS NOT NULL") == 1, "ended here and at the TEG"
    async with w.maker() as s:
        assert await guild_order_reaper._sweep_abandoned_submitted(s) == 0
    async with w.maker() as s:
        assert await contract_reaper._sweep_deadline_disputes(s) == 0
    async with w.maker() as s:      # the grace since the hold ended has passed
        await s.execute(text("UPDATE agent_funds_holds SET released_at = released_at - make_interval(hours => :h), "
                             "teg_released_at = teg_released_at - make_interval(hours => :h)"), {"h": grace_hours() + 1})
        await s.commit()
    async with w.maker() as s:
        assert await guild_order_reaper._sweep_abandoned_submitted(s) == 1
    async with w.maker() as s:
        assert await contract_reaper._sweep_deadline_disputes(s) == 1
    status = dict((await _rows(w, "SELECT id, status FROM guild_work_orders")) +
                  (await _rows(w, "SELECT id, status FROM contracts")))
    assert (status[oid], status[cid]) == ("disputed", "disputed"), status


# ------------------------------------------------------------------------- the re-drives read every page
async def _end(w, ids, hold):
    from agentvault_registry.models import Developer
    async with w.maker() as s:
        row = await _get(s, type(hold), teg_hold_id=hold.teg_hold_id)
        await w.fh.release(s, await s.get(Developer, ids.admin_id), row, reason="resolved", presence_method="device")


async def test_the_redrive_reaches_a_held_posters_bounty_behind_two_hundred_others(w83, monkeypatch):
    """A page of other posters' passed bounties (older, and first in the table's order) does not hide the one whose
    poster's hold ended: the re-drive's query reads only the payers whose holds ended (one page is read here)."""
    from agentvault_registry.models import GuildWorkOrder
    from agentvault_registry.routers import guild
    w = w83
    ids = await _seed(w)
    worker = "did:theprotocol:test:worker"
    hold = await _place(w, ids)
    monkeypatch.setattr(w.fh, "REDRIVE_PAGES", 1, raising=False)
    earlier = datetime.now(timezone.utc) - timedelta(days=2)
    async with w.maker() as s:      # passed eval bounties of posters never held, submitted before
        s.add_all([GuildWorkOrder(id=f"gwo_o{i:011d}", poster_did=f"did:theprotocol:test:other-{i}", title="an order",
                                  bounty=D(1), currency="ECU", fee_bps=0, status="submitted", worker_did=worker,
                                  submitted_at=earlier, deliverable={}) for i in range(200)])
        await s.flush()
        await s.execute(text("INSERT INTO guild_order_events (order_id, seq, event_type, payload) SELECT id, 1, 'eval_bounty_scored', "
                             "'{\"score\": 0.9, \"passed\": true}' FROM guild_work_orders"))
        await s.commit()
    oid = await _order(w, ids.did, worker, submitted_days=0, oid="gwo_zheld0000001", passed=0.92)
    settled = []

    async def settle(db, o, oid, *, actor_did, score):
        settled.append((oid, actor_did, score))
        return {"status": "settled"}

    monkeypatch.setattr("agentvault_registry.forge_flags.forge_enabled", lambda: True)
    monkeypatch.setattr(guild, "_auto_settle_eval_bounty", settle)
    await _end(w, ids, hold)
    async with w.maker() as s:
        assert (await w.fh.redrive_waiting(s))["eval_bounties"] == 1
    assert settled == [(oid, worker, 0.92)], settled[:3]


async def test_the_redrive_reaches_a_held_clients_ruling_behind_two_hundred_others(w83, monkeypatch):
    """The same for a ruled contract whose client's hold ended, behind a page of other clients' ruled contracts."""
    from agentvault_registry.models import Contract, Dispute
    from agentvault_registry.services import contract_settlement as cs
    w = w83
    ids = await _seed(w)
    provider = "did:theprotocol:test:provider"
    hold = await _place(w, ids)
    monkeypatch.setattr(w.fh, "REDRIVE_PAGES", 1, raising=False)
    earlier = datetime.now(timezone.utc) - timedelta(days=2)
    async with w.maker() as s:      # ruled contracts of clients never held, older
        for i in range(200):
            cid = f"ctr_o{i:011d}"
            client = f"did:theprotocol:test:other-{i}"
            s.add(Contract(id=cid, client_did=client, provider_did=provider, title="a contract", currency="ECU",
                           total_amount=D(1), fee_bps=0, status="disputed", deadline=earlier, updated_at=earlier))
            s.add(Dispute(status="CLOSED", ruling="IN_FAVOR_OF_COMPLAINANT", complainant_did=provider,
                          defendant_did=client, contract_ref=cid))
        await s.commit()
    cid = await _contract(w, ids.did, provider, status="disputed", cid="ctr_zheld0000001")
    async with w.maker() as s:
        s.add(Dispute(status="CLOSED", ruling="IN_FAVOR_OF_COMPLAINANT", complainant_did=provider, defendant_did=ids.did,
                      contract_ref=cid))
        await s.commit()
    split = []

    async def settle_for_ruling(db, dispute, ruling):
        split.append(dispute.contract_ref)
        return {"provider_pct": 50}

    monkeypatch.setattr(cs, "settle_linked_contract_for_ruling", settle_for_ruling)
    await _end(w, ids, hold)
    async with w.maker() as s:
        assert (await w.fh.redrive_waiting(s))["ruling_splits"] == 1
    assert split == [cid], split[:3]


# ------------------------------------------------------------------------- one decision on a slash at a time
HALF_BOND = [{"source": "bond", "max_percent": 50}, {"source": "stake", "max_percent": 100},
             {"source": "liquid", "max_percent": 100}]


async def _settlement(w, did, amount):
    from agentvault_registry.models import CrossRegistrySettlement
    sid = f"set-{uuid.uuid4().hex[:8]}"
    async with w.maker() as s:
        s.add(CrossRegistrySettlement(id=sid, dispute_id=9, origin_registry_url=ORIGIN,
                                      defendant_registry_url="https://here.test", complainant_did=COMPLAINANT,
                                      defendant_did=did, requested_amount=D(amount), status="PENDING_ADMIN_APPROVAL",
                                      ruling="IN_FAVOR_OF_COMPLAINANT", saga_state="SLASH_REQUESTED",
                                      saga_timeout_at=datetime.now(timezone.utc) + timedelta(hours=1)))
        await s.commit()
    return sid


def _origin(w, monkeypatch):
    from agentvault_registry.routers import federation_disputes as fd
    w.told = []

    async def tell_origin(settlement, confirmation, how, db=None):
        w.told.append((settlement.id, settlement.status))
        return True, "test"

    monkeypatch.setattr(fd, "_tell_origin", tell_origin)


async def _decide_settlement(w, ids, sid, how):
    from agentvault_registry.models import Developer
    from agentvault_registry.routers import federation_disputes as fd
    decide = fd.approve_settlement if how == "approve" else fd.reject_settlement
    async with w.maker() as s:
        return await decide(sid, None, await s.get(Developer, ids.admin_id), s)


async def _answer(coro):
    """What a decision answered: its result, or the HTTP refusal it raised; within 20 s (one that would wait for the
    decision that runs fails here)."""
    try:
        return await asyncio.wait_for(coro, 20)
    except HTTPException as e:
        return e


@contextlib.asynccontextmanager
async def _paused_mid_drain(monkeypatch, decide):
    """Runs `decide()` up to its first read of the TEG's balances (the step after its bond's forfeit committed, which
    ended its row lock) and keeps it there while the block runs; `.result` is then its answer."""
    from agentvault_registry.services import slash_order
    paused, go, real = asyncio.Event(), asyncio.Event(), slash_order.read_balances

    async def read_balances(did):
        if not paused.is_set():
            paused.set()
            await go.wait()
        return await real(did)

    monkeypatch.setattr(slash_order, "read_balances", read_balances)
    task = asyncio.create_task(decide())
    box = SimpleNamespace(result=None)
    try:
        await asyncio.wait_for(paused.wait(), 20)
        yield box
    finally:
        go.set()
        (box.result,) = await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 60)


async def _forfeits(w, did):
    return [e for e in w.bond_events if e[0] == "ReputationBondForfeited" and e[1] == did], await _bond(w, did)


async def test_a_second_approval_of_a_settlement_while_the_first_drains_is_refused(w83, monkeypatch):
    w = w83
    w.policy = {"slash_waterfall": HALF_BOND}
    _origin(w, monkeypatch)
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100, locked=50, bond=100)
    sid = await _settlement(w, d, 80)
    before = w.teg.total()
    async with _paused_mid_drain(monkeypatch, lambda: _decide_settlement(w, ids, sid, "approve")) as first:
        second = await _answer(_decide_settlement(w, ids, sid, "approve"))
    assert isinstance(second, HTTPException) and second.status_code == 409 and "running now" in second.detail, second
    assert isinstance(first.result, dict) and first.result["status"] == "SLASHED", first.result
    forfeits, bond = await _forfeits(w, d)
    assert len(forfeits) == 1 and bond == (D(60), "locked"), (forfeits, bond)
    assert w.told == [(sid, "SLASHED")] and w.teg.total() == before


async def test_a_rejection_while_an_approval_of_the_settlement_drains_is_refused(w83, monkeypatch):
    w = w83
    w.policy = {"slash_waterfall": HALF_BOND}
    _origin(w, monkeypatch)
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100, locked=50, bond=100)
    sid = await _settlement(w, d, 80)
    async with _paused_mid_drain(monkeypatch, lambda: _decide_settlement(w, ids, sid, "approve")) as first:
        rejected = await _answer(_decide_settlement(w, ids, sid, "reject"))
    assert isinstance(rejected, HTTPException) and rejected.status_code == 409, rejected
    assert isinstance(first.result, dict) and first.result["status"] == "SLASHED", first.result
    assert await _scalar(w, "SELECT status FROM cross_registry_settlements WHERE id = :i", i=sid) == "SLASHED"
    assert w.told == [(sid, "SLASHED")]


async def test_the_timeout_passes_over_a_settlement_whose_approval_drains(w83, monkeypatch):
    from agentvault_registry.services.settlement_saga import SettlementSaga
    w = w83
    w.policy = {"slash_waterfall": HALF_BOND}
    _origin(w, monkeypatch)
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100, locked=50, bond=100)
    sid = await _settlement(w, d, 80)
    async with _paused_mid_drain(monkeypatch, lambda: _decide_settlement(w, ids, sid, "approve")) as first:
        async with w.maker() as s:  # its window ends while the approval drains
            await s.execute(text("UPDATE cross_registry_settlements SET saga_timeout_at = now() - interval '1 minute' "
                                 "WHERE id = :i"), {"i": sid})
            await s.commit()
        async with w.maker() as s:
            timed_out = await asyncio.wait_for(SettlementSaga().check_timeouts(s), 20)
    assert timed_out == [], timed_out
    assert isinstance(first.result, dict) and first.result["status"] == "SLASHED", first.result
    assert await _scalar(w, "SELECT status FROM cross_registry_settlements WHERE id = :i", i=sid) == "SLASHED"


async def _executes(w, aid):
    """A ruling's own execution of a level without review (enforcement_engine Step 10): the action was committed
    pending, with no approver, and runs at once."""
    from agentvault_registry.models import EnforcementAction
    from agentvault_registry.services.enforcement_engine import get_enforcement_engine
    async with w.maker() as s:
        return await get_enforcement_engine().execute_enforcement_action(s, await s.get(EnforcementAction, aid))


async def _reject(w, ids, aid):
    from agentvault_registry.models import Developer
    from agentvault_registry.routers import enforcement_admin as ea
    async with w.maker() as s:
        return await ea.reject_pending_action(aid, ea.RejectActionRequest(reason="not this one"), s,
                                              await s.get(Developer, ids.admin_id))


@pytest.mark.parametrize("decision", ["approve", "reject"])
async def test_a_decision_while_a_rulings_own_execution_drains_is_refused(w83, monkeypatch, decision):
    w = w83
    w.policy = {"slash_waterfall": HALF_BOND}
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100, locked=50, bond=100)
    aid = await _action(w, d, 80)
    before = w.teg.total()
    async with _paused_mid_drain(monkeypatch, lambda: _executes(w, aid)) as first:
        other = await _answer(_approve(w, ids, aid) if decision == "approve" else _reject(w, ids, aid))
    assert isinstance(other, HTTPException) and other.status_code == 409, other
    assert getattr(first.result, "status", first.result) == "executed", first.result
    assert await _scalar(w, "SELECT status FROM enforcement_actions WHERE id = :i", i=aid) == "executed"
    forfeits, bond = await _forfeits(w, d)
    assert len(forfeits) == 1 and bond == (D(60), "locked"), (forfeits, bond)
    assert w.teg.total() == before


# ------------------------------------------------------------------------- the decision lock outlives its guards
_LOCK_HOLDER = ("SELECT l.pid FROM pg_locks l WHERE l.locktype = 'advisory' AND l.granted AND l.objsubid = 1 "
                "AND ((l.classid::bigint << 32) | l.objid::bigint) = hashtextextended(:k, 0)")


async def test_the_decision_lock_outlives_the_idle_transaction_guards(w83, monkeypatch):
    """A decision can drain for longer than the database (idle_in_transaction_session_timeout, 60 s where it is set)
    or the registry's own janitor (background_tasks/idle_txn_reaper, 120 s) lets a transaction sit idle, and either
    would end the lock with its connection. The lock's connection says something every beat: the janitor's own test
    never picks it, and a second decision is still refused."""
    from agentvault_registry.background_tasks import idle_txn_reaper
    from agentvault_registry.services import slash_order
    w = w83
    default = getattr(slash_order, "DECISION_LOCK_BEAT", None)
    monkeypatch.setattr(slash_order, "DECISION_LOCK_BEAT", 0.2, raising=False)
    picks = idle_txn_reaper._TERMINATE_IDLE_SQL.text
    for was, now in (("pg_terminate_backend(pid)", "pid"),
                     ("AND state = 'idle in transaction'", "AND pid = :pid AND state = 'idle in transaction'")):
        assert picks.count(was) == 1, was
        picks = picks.replace(was, now)         # the janitor's own test, asked about the lock's connection, not acted on
    key = f"beat-{uuid.uuid4().hex[:10]}"
    async with w.maker() as s:
        async with slash_order.one_decision(s, key):
            await asyncio.sleep(3)
            async with w.maker() as other:
                pid = (await other.execute(text(_LOCK_HOLDER), {"k": f"slash-decision:{key}"})).scalar()
                assert pid is not None, "the lock is held"
                assert (await other.execute(text(picks), {"pid": pid, "s": 2.0})).scalar() == 0, \
                    "the janitor (asked for 2 s) would end the lock's connection"
            async with w.maker() as s2:
                with pytest.raises(slash_order.DecisionRunning):
                    async with slash_order.one_decision(s2, key):
                        pass
    assert default is not None and default <= 30, "the beat sits well inside the database's 60 s guard"


@pytest.mark.parametrize("beat", [0.2, 30.0])
async def test_a_decision_whose_lock_ended_still_answers_and_the_next_one_runs(w83, monkeypatch, caplog, beat):
    # the lock's connection ends while its decision runs (a beat that sees it first, or none before the end): the
    # decision's own answer stands, the end is logged, and the next decision on the slash is not kept out
    from agentvault_registry.services import slash_order
    w = w83
    monkeypatch.setattr(slash_order, "DECISION_LOCK_BEAT", beat, raising=False)
    caplog.set_level(logging.ERROR, logger=slash_order.logger.name)
    key = f"ended-{uuid.uuid4().hex[:10]}"
    async with w.maker() as s:
        async with slash_order.one_decision(s, key):
            async with w.maker() as other:
                pid = (await other.execute(text(_LOCK_HOLDER), {"k": f"slash-decision:{key}"})).scalar()
                assert pid is not None, "the lock is held"
                assert (await other.execute(text("SELECT pg_terminate_backend(:p)"), {"p": pid})).scalar() is True
                await other.commit()
            await asyncio.sleep(1)
    said = [r.getMessage() for r in caplog.records if key in r.getMessage()]
    if beat < 1:
        assert any("ended before the decision did" in m for m in said), said
    async with w.maker() as s:
        async with slash_order.one_decision(s, key):
            pass


# -------------------------------------------------------------- an escalation lifts its own hold only: the floor
async def test_an_escalated_slash_leaves_what_another_stated_hold_keeps(w83):
    w = w83
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100)
    whole = await _place(w, ids)                                    # the whole account, escalated for this slash
    await _place(w, ids, source="claim", amount=D(30))              # a claim's: keeps 30
    aid = await _action(w, d, 80)
    esc = await _escalate(w, ids, whole, f"slash-{aid}", "100")
    before = w.teg.total()
    out = await _drain(w, d, 80, f"slash-{aid}")
    assert out.waited is None, out.plan()
    assert [(m.source, m.moved) for m in out.moves if m.moved] == [("liquid", D(70))], out.plan()
    assert [m for m in w.teg.moves if m[0] == "refused"] == [], "nothing was asked that the TEG refuses"
    assert (w.teg.liquid[d], w.teg.treasury) == (D(30), D(70))
    assert D(w.teg.escalation(esc["escalation_id"])["used_amount"]) == D(70)
    assert w.teg.total() == before


async def test_the_locks_are_not_released_while_the_liquid_balance_is_below_another_holds_amount(w83):
    # a full lock step leaves the liquid balance where it was (released, then the penalty and the slash leave it): below
    # what another hold keeps, the TEG would refuse the slash after the positions closed and the penalty was taken
    w = w83
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=10, locked=100)
    whole = await _place(w, ids)
    claim = await _place(w, ids, source="claim", amount=D(30))
    aid = await _action(w, d, 45)
    await _escalate(w, ids, whole, f"slash-{aid}", "100")
    before = w.teg.total()
    out = await _drain(w, d, 45, f"slash-{aid}")
    assert [m for m in out.moves if m.moved] == [], out.plan()
    assert w.teg.moves == [], "no unlock, no receive"
    assert await _locks(w, d) == [(D(100), True)]
    assert (w.teg.liquid[d], w.teg.locked[d], w.teg.treasury) == (D(10), D(100), D(0))
    assert w.teg.total() == before
    note = next(m.note for m in out.moves if m.source == "stake")
    assert claim.teg_hold_id in note and "Nothing was released" in note, note


async def test_control_the_locks_go_when_the_liquid_balance_covers_another_holds_amount(w83):
    w = w83
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=40, locked=100)
    whole = await _place(w, ids)
    await _place(w, ids, source="claim", amount=D(30))
    aid = await _action(w, d, 45)
    await _escalate(w, ids, whole, f"slash-{aid}", "100")
    before = w.teg.total()
    out = await _drain(w, d, 45, f"slash-{aid}")
    # the locks cover the whole slash (45 to it, 5 penalty): the liquid balance ends where it was, above the 30 kept
    assert [(m.source, m.moved, m.penalty) for m in out.moves if m.moved] == [("stake", D(45), D(5))], out.plan()
    assert [m for m in w.teg.moves if m[0] == "refused"] == []
    assert w.teg.liquid[d] == D(40) and w.teg.total() == before


# ----------------------------------------------------------------- the contract reaper's stuck-release sweep
async def _stuck_release(w, client, provider, cid):
    """A contract whose first milestone has sat in `releasing` for 45 minutes (a crash-stranded release)."""
    from agentvault_registry.models import ContractEvent, ContractMilestone
    await _contract(w, client, provider, cid=cid)
    async with w.maker() as s:
        s.add(ContractMilestone(id=f"ctm_{uuid.uuid4().hex[:12]}", contract_id=cid, seq=1, title="m1", amount=D(10),
                                status="releasing"))
        s.add(ContractEvent(contract_id=cid, seq=1, event_type="releasing", actor_did=client, payload={"seq": 1},
                            created_at=datetime.now(timezone.utc) - timedelta(minutes=45)))
        await s.commit()
    return cid


def _driven(monkeypatch):
    from agentvault_registry.background_tasks import contract_reaper as cr
    driven = []

    async def drive(db, c, m, actor_did=None):
        driven.append((c["id"], int(m["seq"])))
        return {"status": "released"}
    monkeypatch.setattr(cr.cs, "drive_release", drive)
    return driven


@pytest.mark.parametrize("client", ["held", "spawned"])
async def test_the_stuck_release_sweep_reaches_a_free_clients_release_behind_held_ones(w83, monkeypatch, client):
    from agentvault_registry.background_tasks import contract_reaper as cr
    w = w83
    ids = await _seed(w, owner_agents=2)
    held, free = ids.dids
    provider = "did:theprotocol:test:provider"
    monkeypatch.setenv("SPAWN_WALLET_ANCHOR_MODE", "on")
    await _place(w, ids, did=held)
    by = held
    if client == "held":
        monkeypatch.setattr(cr, "STUCK_PAGES", 1, raising=False)     # the query alone must pass the held releases over
    else:
        by = await _spawned(w, ids, held)                              # names no hold: only the sweep's reading passes it
    for i in range(25):                                                # more than two batches, first in the sweep's order
        await _stuck_release(w, by, provider, f"ctr_a{i:010d}")
    mine = await _stuck_release(w, free, provider, "ctr_zfree000001")
    driven = _driven(monkeypatch)
    reads = []
    real = w.fh.waiting_purses

    async def waiting(db, *a, **k):
        reads.append(1)
        return await real(db, *a, **k)
    monkeypatch.setattr(w.fh, "waiting_purses", waiting)
    async with w.maker() as s:
        assert await cr._sweep_stuck_releasing(s) == 1
    assert driven == [(mine, 1)], driven
    assert reads == [1], "the holds are read once a sweep"


async def test_the_stuck_release_sweep_drives_nothing_while_the_holds_cannot_be_read(w83, monkeypatch):
    from agentvault_registry.background_tasks import contract_reaper as cr
    w = w83
    ids = await _seed(w, owner_agents=2)
    _held, free = ids.dids
    await _stuck_release(w, free, "did:theprotocol:test:provider", "ctr_zfree000002")
    driven = _driven(monkeypatch)

    async def unreadable(db, *a, **k):
        return None
    monkeypatch.setattr(w.fh, "waiting_purses", unreadable)
    async with w.maker() as s:
        assert await cr._sweep_stuck_releasing(s) == 0
    assert driven == []


# ---------------------------------------------------------------------- the A2A keeper's bound and the purse read
async def test_the_keeper_lapses_no_token_it_did_not_reach(w83, monkeypatch, caplog):
    from agentvault_registry.background_tasks import a2a_payment_expiry as expiry
    w = w83
    ids = await _seed(w, owner_agents=2)
    held, free = ids.dids
    payee = "did:theprotocol:test:provider"
    await _place(w, ids, did=held)
    monkeypatch.setattr(expiry, "KEEP_PAGE", 2)
    monkeypatch.setattr(expiry, "KEEP_PAGES", 2)                       # the keeper reads 4 tokens a sweep
    frees = [await _token(w, free, payee, expires_in=-600 + i) for i in range(5)]   # each ended before the held one's
    kept = await _token(w, held, payee, expires_in=-30)
    caplog.set_level(logging.WARNING)
    await _expiry_sweep(w, monkeypatch)
    assert (await _token_row(w, kept))[0] == "authorized", "a held payer's token the keeper did not reach lapsed"
    assert [(await _token_row(w, t))[0] for t in frees] == ["expired"] * 3 + ["authorized"] * 2
    said = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING and "[A2APay]" in r.getMessage()]
    assert any("stopped" in m for m in said), said
    await _expiry_sweep(w, monkeypatch)                                # the next sweep reaches it and keeps it
    status, ends = await _token_row(w, kept)
    assert status == "authorized" and ends > datetime.now(timezone.utc) + timedelta(minutes=55)
    assert [(await _token_row(w, t))[0] for t in frees] == ["expired"] * 5


async def test_an_unreadable_purse_is_never_read_as_the_agents_own_account(w83, monkeypatch):
    from agentvault_registry.models import Developer
    from agentvault_registry.routers import enforcement_admin as ea
    from agentvault_registry.services import spawn_anchor
    w = w83
    ids = await _seed(w, owner_agents=3)
    hand, held, free = ids.dids
    payee = "did:theprotocol:test:provider"
    await _place(w, ids, did=held)
    monkeypatch.setenv("SPAWN_WALLET_ANCHOR_MODE", "on")
    real = spawn_anchor._birth_token_of

    async def birth(db, did):
        if did == hand:
            raise RuntimeError("the birth tokens cannot be read")
        return await real(db, did)
    monkeypatch.setattr(spawn_anchor, "_birth_token_of", birth)
    async with w.maker() as s:
        with pytest.raises(w.fh.FundsHoldError) as e:
            await w.fh.purse_of(s, hand)
    assert e.value.status == 503 and e.value.code == "funds_hold_unreadable", e.value
    async with w.maker() as s:                     # an administrator reads that it could not be read, not "own account"
        resp = await ea.get_funds_holds(hand, s, await s.get(Developer, ids.admin_id))
    assert resp.status_code == 503 and _body(resp)["error"] == "funds_hold_unreadable", resp
    # the keeper keeps the tokens of the payer whose purse it cannot read (it may spend a held purse) and asks on
    tokens = [await _token(w, d, payee, expires_in=-30) for d in (hand, held, free)]
    await _expiry_sweep(w, monkeypatch)
    assert [(await _token_row(w, t))[0] for t in tokens] == ["authorized", "authorized", "expired"]


# ------------------------------------------------------- a trial plan, a purse that cannot be read, the sweeps' order
async def test_a_trial_plan_releases_no_locks_while_the_liquid_balance_is_below_another_holds_amount(w83):
    # what a slash in trial reports is what enforce would do: below what another hold keeps, enforce releases no lock
    # (services/force_unstake), so the plan takes nothing from the locks either
    from agentvault_registry.models import Agent
    from agentvault_registry.services import slash_order
    w = w83
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=10, locked=100)
    whole = await _place(w, ids)
    claim = await _place(w, ids, source="claim", amount=D(30))
    aid = await _action(w, d, 45)
    await _escalate(w, ids, whole, f"slash-{aid}", "100")
    before = w.teg.total()
    async with w.maker() as s:
        out = await slash_order.drain(s, await _get(s, Agent, did=d), 45, ref=f"slash-{aid}", reason="enforcement_slash",
                                      reference_id=f"slash-{aid}", actor="test", mode="shadow")
    assert [(m.source, m.moved, m.penalty) for m in out.moves if m.moved or m.penalty] == [], out.plan()
    note = next(m.note for m in out.moves if m.source == "stake")
    assert claim.teg_hold_id in note and "would not be released" in note, note
    assert w.teg.moves == [] and w.teg.total() == before


async def test_an_unreadable_purse_keeps_its_payers_tokens_to_the_next_sweeps_and_no_further(w83, monkeypatch):
    # its payer may spend a held purse, so its tokens do not lapse while the purse cannot be read; nor are they given
    # an hour: each sweep keeps them until the sweeps after it, so a payer that turns out free gets no longer than that
    from agentvault_registry.background_tasks import a2a_payment_expiry as expiry
    from agentvault_registry.services import spawn_anchor
    w = w83
    ids = await _seed(w, owner_agents=2)
    hand, held = ids.dids
    payee = "did:theprotocol:test:provider"
    await _place(w, ids, did=held)
    monkeypatch.setenv("SPAWN_WALLET_ANCHOR_MODE", "on")
    real = spawn_anchor._birth_token_of

    async def birth(db, did):
        if did == hand:
            raise RuntimeError("the birth tokens cannot be read")
        return await real(db, did)
    monkeypatch.setattr(spawn_anchor, "_birth_token_of", birth)
    mine = await _token(w, hand, payee, expires_in=30)
    kept = await _token(w, held, payee, expires_in=30)
    await _expiry_sweep(w, monkeypatch)
    now = datetime.now(timezone.utc)
    status, ends = await _token_row(w, mine)
    assert status == "authorized" and ends <= now + expiry.HELD_WINDOW, (status, ends, now)
    status, ends = await _token_row(w, kept)
    assert status == "authorized" and ends > now + timedelta(minutes=55), (status, ends, now)   # a held payer: an hour


async def test_the_stuck_release_sweep_goes_on_past_releases_that_keep_failing(w83, monkeypatch):
    # a release whose drive fails stays `releasing`: the next sweep goes on after the last release it drove, and round
    # to the first once past the last, so releases that keep failing never hold back the ones behind them
    from agentvault_registry.background_tasks import contract_reaper as cr
    w = w83
    ids = await _seed(w)
    provider = "did:theprotocol:test:provider"
    failing = [await _stuck_release(w, ids.did, provider, f"ctr_f{i:010d}") for i in range(cr.STUCK_BATCH)]
    behind = await _stuck_release(w, ids.did, provider, "ctr_zbehind00001")
    driven = []

    async def drive(db, c, m, actor_did=None):
        driven.append(c["id"])
        if c["id"] in failing:
            raise RuntimeError("the payout failed")
        return {"status": "released"}
    monkeypatch.setattr(cr.cs, "drive_release", drive)
    for _ in range(2):
        async with w.maker() as s:
            await cr._sweep_stuck_releasing(s)
    assert driven == failing + [behind], driven
    async with w.maker() as s:                                         # past the last: round to the first
        await cr._sweep_stuck_releasing(s)
    assert driven[len(failing) + 1:] == failing, driven


async def test_the_stuck_release_sweep_takes_one_contracts_milestones_in_turn(w83, monkeypatch):
    # its order is (contract, milestone): a sweep that stopped after a contract's first milestone goes on with its
    # second, then with the next contract
    from agentvault_registry.background_tasks import contract_reaper as cr
    from agentvault_registry.models import ContractEvent, ContractMilestone
    w = w83
    ids = await _seed(w)
    provider = "did:theprotocol:test:provider"
    a = await _stuck_release(w, ids.did, provider, "ctr_a000000001")
    async with w.maker() as s:                                         # its second milestone, stranded too
        s.add(ContractMilestone(id=f"ctm_{uuid.uuid4().hex[:12]}", contract_id=a, seq=2, title="m2", amount=D(10),
                                status="releasing"))
        s.add(ContractEvent(contract_id=a, seq=2, event_type="releasing", actor_did=ids.did, payload={"seq": 2},
                            created_at=datetime.now(timezone.utc) - timedelta(minutes=45)))
        await s.commit()
    b = await _stuck_release(w, ids.did, provider, "ctr_b000000001")
    monkeypatch.setattr(cr, "STUCK_BATCH", 1)
    driven = []

    async def drive(db, c, m, actor_did=None):
        driven.append((c["id"], int(m["seq"])))
        raise RuntimeError("the payout failed")                          # each stays `releasing`
    monkeypatch.setattr(cr.cs, "drive_release", drive)
    for _ in range(3):
        async with w.maker() as s:
            await cr._sweep_stuck_releasing(s)
    assert driven == [(a, 1), (a, 2), (b, 1)], driven


async def test_the_keeper_reads_tokens_that_end_together_once_each_across_its_pages(w83, monkeypatch):
    # its pages go in (end, id) order: tokens that end at the same moment are each read once, whatever page they fall on
    from agentvault_registry.background_tasks import a2a_payment_expiry as expiry
    w = w83
    ids = await _seed(w)
    payee = "did:theprotocol:test:provider"
    await _place(w, ids)
    monkeypatch.setattr(expiry, "KEEP_PAGE", 2)
    tokens = [await _token(w, ids.did, payee, expires_in=30) for _ in range(5)]
    async with w.maker() as s:                                         # one end for all five
        await s.execute(text("UPDATE a2a_payment_authorizations SET expires_at = :e WHERE id = ANY(:i)"),
                        {"e": datetime.now(timezone.utc) + timedelta(seconds=30), "i": tokens})
        await s.commit()
    async with w.maker() as s:
        kept = await expiry._keep_held_tokens(s, datetime.now(timezone.utc))
    assert kept == (5, None), kept
    later = datetime.now(timezone.utc) + timedelta(minutes=55)
    assert [(await _token_row(w, t))[1] > later for t in tokens] == [True] * 5
