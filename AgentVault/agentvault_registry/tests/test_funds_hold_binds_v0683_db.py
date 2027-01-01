"""V0683 83-FF: the funds hold, part 2, on a REAL Postgres (the fixtures and helpers of test_funds_hold_v0683_db, with a
TEG that also lists an account's holds, as its own route does, and answers a move asked again under its key as before).

Payouts, whatever this registry's switch says now (off, shadow or enforce):
- a hold placed in enforce that still binds (in force here, or ended here and not yet confirmed by the TEG) makes a
  payout wait; a hold placed in trial is only counted; holds that cannot be read make a payout wait;
- the sweeps read them the same way: the reapers leave such a payer alone and give it the grace after its hold ends, a
  split that slashes a held worker's stake waits, and the worker makes no payout again until the hold ended.
Slashes:
- the TEG's own holds on the account are asked: a hold placed in enforce at the TEG that has no record here makes the
  slash wait (nothing released, nothing forfeited, nothing moved), in the drain, at an approval in every slash mode
  and at a direct slash of the locks; one of a stated amount keeps its amount, as a hold recorded here does; a TEG
  whose holds cannot be read makes the slash wait;
- each step of a slash is made once: the bond is forfeited once per slash reference and the locks are released once,
  however many decisions run it; a decision whose lock ended stops before its next step that forfeits or moves money
  and leaves the slash for a person, whose decision then makes only the steps not yet made;
- a slash on an account held only in trial goes on, counted, in the gate and in the drain.
The worker:
- a hold recorded here whose TEG hold is gone is found within a cycle: its payouts keep waiting, its record says so,
  the administrators and its placer are alerted once (urgent), nothing is placed again, and the hold is neither
  renewed nor escalated (a person ends it).
References:
- the gate and the escalation read a slash's reference the same way: a peer's settlement id with two spaces names its
  own settlement, and the refusal names it as it is typed.
Every test that moves units checks that none was created or lost (the TEG's units in all, before and after).

RED on 83-FE's tip 993d393e0: a payout and the sweeps follow the switch (off: nothing waits; shadow: a hold placed in
enforce is only counted), the slash gate reads no TEG hold, a repeated forfeit absorbs again and a second decision
releases the locks again, a decision runs on after its lock ended, the worker has no step for a TEG hold that is gone,
and the escalation normalises the whitespace in a reference.

Skipped unless DISPUTES_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import asyncio
import contextlib
import os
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

from tests import test_funds_hold_v0683_db as v83  # noqa: E402
from tests.test_funds_hold_v0682_db import HOLDS, _get, _hold_row, _place, _refused, _seed  # noqa: E402
from tests.test_funds_hold_v0683_db import (  # noqa: E402,F401
    HALF_BOND, _LOCK_HOLDER, _action, _approve, _body, _bond, _contract, _decide_settlement, _drain, _end, _escalate,
    _forfeits, _locks, _money, _order, _origin, _paused_mid_drain, _rows, _scalar, w83, world)

D = Decimal
SWITCHES = ["off", "shadow", "enforce"]
PAYEE = "did:theprotocol:test:payee"
WORKER = "did:theprotocol:test:worker"


class Ledger(v83.TEG):
    """83-FE's emulation of the TEG, with two things more of the real one: an account's holds by agent_id (all of them,
    active first, then newest, as api/v1/endpoints_funds_hold.list_holds orders them), and a move to the treasury asked
    again under a key it took answers as it did the first time and moves nothing (the Idempotency-Key)."""

    def __init__(self):
        super().__init__()
        self.taken = {}

    async def __call__(self, method, path, body=None):
        for part, answers in self.fail.items():
            if part in path and answers:
                self.calls.append((method, path, dict(body or {})))
                return answers.pop(0)
        base, _, query = path.partition("?")
        q = parse_qs(query)
        if method == "GET" and base == HOLDS and q.get("agent_id"):
            self.calls.append((method, path, {}))
            rows = [dict(h) for h in self.holds.values() if h["agent_id"] == q["agent_id"][0]]
            rows.sort(key=lambda h: h["hold_id"])
            rows.sort(key=lambda h: h.get("placed_at") or "", reverse=True)
            rows.sort(key=lambda h: not h["active"])
            offset, limit = int(q.get("offset", ["0"])[0]), int(q.get("limit", ["100"])[0])
            return 200, rows[offset:offset + limit]
        return await super().__call__(method, path, body)

    async def receive(self, source, amount, *, key, **kw):
        amount = D(str(amount))
        if key in self.taken:
            was, got = self.taken[key]
            if was != amount:
                from agentvault_registry.services.slash_order import Receive
                return Receive(ok=False, error="422 the key was used for another amount")
            self.moves.append(("again", source, amount, key))
            return got
        got = await super().receive(source, amount, key=key, **kw)
        if got.ok:
            self.taken[key] = (amount, got)
        return got

    def unlocks(self, did=None):
        return [m[2] for m in self.moves if m[0] == "unlock" and (did is None or m[1] == did)]

    def received(self, did=None):
        return [m[2] for m in self.moves if m[0] == "receive" and (did is None or m[1] == did)]


@pytest.fixture
async def wf(w83, monkeypatch):
    from agentvault_registry.services import force_unstake as fu
    from agentvault_registry.services import slash_order as so
    w = w83
    w.teg = Ledger()
    monkeypatch.setattr(w.fh, "_teg", w.teg)
    w.client = v83.TegClient(w.teg)
    for mod in (so, fu):
        monkeypatch.setattr(mod, "get_teg_client", lambda: w.client)
    monkeypatch.setattr(so, "move_to_treasury", w.teg.receive)
    return w


def _teg_only(w, did, *, amount=None, mode="enforce"):
    """A hold the TEG keeps on `did` that this registry has no record of (placed with the TEG's admin key, or a placement
    whose record is still being written)."""
    w.teg.n += 1
    hid = f"fh_tegonly{w.teg.n:04d}"
    now = datetime.now(timezone.utc)
    w.teg.holds[hid] = {"hold_id": hid, "agent_id": did, "amount": None if amount is None else str(amount),
                        "whole_account": amount is None, "source": "admin", "mode": mode, "act_id": f"teg-act-{hid}",
                        "placed_at": now.isoformat(), "expires_at": (now + timedelta(days=7)).isoformat(),
                        "released_at": None, "release_reason": None, "active": True, "teg_mode": "enforce",
                        "placed_by": None, "escalations": []}
    return hid


async def _placed(w, ids, monkeypatch, placed_in, *, did=None):
    """A hold placed while this registry's switch said `placed_in` (enforce: the TEG keeps it in enforce; shadow: in
    trial)."""
    monkeypatch.setenv("FUNDS_HOLD_MODE", placed_in)
    hold = await _place(w, ids, did=did)
    assert hold.mode == placed_in, hold.mode
    return hold


# ===================================================================== 1. payouts follow the hold, not the switch
@pytest.mark.parametrize("switch", SWITCHES)
async def test_a_hold_placed_in_enforce_makes_payouts_wait_whatever_the_switch_says_now(wf, monkeypatch, switch):
    w = wf
    ids = await _seed(w, owner_agents=2)
    held, free = ids.dids
    hold = await _placed(w, ids, monkeypatch, "enforce", did=held)
    monkeypatch.setenv("FUNDS_HOLD_MODE", switch)
    async with w.maker() as s:
        wait = await w.fh.payout_wait(s, held, PAYEE, "test")
        assert wait is not None and wait.enforced and wait.hold_ids == [hold.teg_hold_id], wait
        assert await w.fh.still_waits(s, held, PAYEE)
        assert await w.fh.waiting_purses(s) == {held}
        assert await w.fh.payout_wait(s, free, PAYEE, "test") is None
        assert not await w.fh.still_waits(s, free, PAYEE)
        with pytest.raises(HTTPException) as ex:
            await w.fh.payout_gate(s, held, PAYEE, "test")
    assert ex.value.status_code == 423 and ex.value.detail["error"] == "funds_hold_waits", ex.value.detail


@pytest.mark.parametrize("switch", SWITCHES)
async def test_a_hold_ended_here_and_not_at_the_teg_makes_payouts_wait_whatever_the_switch(wf, monkeypatch, switch):
    w = wf
    ids = await _seed(w)
    hold = await _placed(w, ids, monkeypatch, "enforce")
    w.teg.fail["/release"] = [(0, None)]
    await _end(w, ids, hold)
    assert (await _hold_row(w, hold.teg_hold_id)).teg_released_at is None
    monkeypatch.setenv("FUNDS_HOLD_MODE", switch)
    async with w.maker() as s:
        wait = await w.fh.payout_wait(s, ids.did, PAYEE, "test")
        assert wait is not None and wait.enforced, wait
        assert await w.fh.still_waits(s, ids.did, PAYEE)
        assert await w.fh.waiting_purses(s) == {ids.did}


@pytest.mark.parametrize("switch", SWITCHES)
async def test_control_a_hold_placed_in_trial_only_counts_whatever_the_switch_says_now(wf, monkeypatch, switch):
    w = wf
    ids = await _seed(w)
    await _placed(w, ids, monkeypatch, "shadow")
    monkeypatch.setenv("FUNDS_HOLD_MODE", switch)
    async with w.maker() as s:
        wait = await w.fh.payout_wait(s, ids.did, PAYEE, "test")
        assert wait is None or not wait.enforced, wait
        assert not await w.fh.still_waits(s, ids.did, PAYEE)
        assert await w.fh.waiting_purses(s) == set()
        await w.fh.payout_gate(s, ids.did, PAYEE, "test")      # goes on


@pytest.mark.parametrize("switch", SWITCHES)
async def test_holds_that_cannot_be_read_make_a_payout_wait_whatever_the_switch(wf, monkeypatch, switch):
    w = wf
    ids = await _seed(w)
    monkeypatch.setenv("FUNDS_HOLD_MODE", switch)

    async def unreadable(db, purse):
        raise RuntimeError("the hold table cannot be read")
    monkeypatch.setattr(w.fh, "binding_holds", unreadable)
    async with w.maker() as s:
        wait = await w.fh.payout_wait(s, ids.did, PAYEE, "test")
        assert wait is not None and wait.enforced, wait
        assert await w.fh.still_waits(s, ids.did, PAYEE)


@pytest.mark.parametrize("switch", ["off", "shadow"])
async def test_the_worker_makes_no_payout_again_while_a_hold_placed_in_enforce_binds(wf, monkeypatch, switch):
    from agentvault_registry.models import Dispute
    from agentvault_registry.routers import guild
    from agentvault_registry.services import contract_settlement as cs
    w = wf
    ids = await _seed(w)
    provider = "did:theprotocol:test:provider"
    hold = await _placed(w, ids, monkeypatch, "enforce")
    oid = await _order(w, ids.did, WORKER, submitted_days=0, passed=0.92)
    cid = await _contract(w, ids.did, provider, status="disputed")
    async with w.maker() as s:
        s.add(Dispute(status="CLOSED", ruling="IN_FAVOR_OF_COMPLAINANT", complainant_did=provider,
                      defendant_did=ids.did, contract_ref=cid))
        await s.commit()
    settled, split = [], []

    async def settle(db, o, oid, *, actor_did, score):
        settled.append(oid)
        return {"status": "settled"}

    async def settle_for_ruling(db, dispute, ruling):
        split.append(dispute.contract_ref)
        return {"provider_pct": 50}

    monkeypatch.setattr("agentvault_registry.forge_flags.forge_enabled", lambda: True)
    monkeypatch.setattr(guild, "_auto_settle_eval_bounty", settle)
    monkeypatch.setattr(cs, "settle_linked_contract_for_ruling", settle_for_ruling)
    monkeypatch.setenv("FUNDS_HOLD_MODE", switch)
    async with w.maker() as s:
        assert await w.fh.redrive_waiting(s) == {"eval_bounties": 0, "ruling_splits": 0}, "held: it waits"
    w.teg.fail["/release"] = [(0, None)]
    await _end(w, ids, hold)
    async with w.maker() as s:
        assert await w.fh.redrive_waiting(s) == {"eval_bounties": 0, "ruling_splits": 0}, "not yet ended at the TEG"
    assert settled == [] and split == []
    async with w.maker() as s:
        assert await w.fh.resend_teg_releases(s) == 1
    async with w.maker() as s:
        assert await w.fh.redrive_waiting(s) == {"eval_bounties": 1, "ruling_splits": 1}
    assert settled == [oid] and split == [cid]


@pytest.mark.parametrize("switch", ["off", "shadow"])
async def test_the_reapers_leave_a_held_payer_alone_and_give_it_the_grace_whatever_the_switch(wf, monkeypatch,
                                                                                               switch):
    from agentvault_registry.background_tasks import contract_reaper, guild_order_reaper
    from agentvault_registry.services.deadline_grace import grace_hours
    w = wf
    ids = await _seed(w, owner_agents=2)
    held, free = ids.dids
    hold = await _placed(w, ids, monkeypatch, "enforce", did=held)
    monkeypatch.setenv("FUNDS_HOLD_MODE", switch)
    held_order, free_order = await _order(w, held, WORKER), await _order(w, free, WORKER)
    held_ctr, free_ctr = await _contract(w, held, WORKER), await _contract(w, free, WORKER)
    async with w.maker() as s:
        assert await guild_order_reaper._sweep_abandoned_submitted(s) == 1
    async with w.maker() as s:
        assert await contract_reaper._sweep_deadline_disputes(s) == 1

    async def status():
        return dict((await _rows(w, "SELECT id, status FROM guild_work_orders")) +
                    (await _rows(w, "SELECT id, status FROM contracts")))
    now = await status()
    assert (now[held_order], now[free_order], now[held_ctr], now[free_ctr]) == \
        ("submitted", "disputed", "in_progress", "disputed"), now
    await _end(w, ids, hold)                 # ended here and at the TEG: the grace runs from its end
    async with w.maker() as s:
        assert await guild_order_reaper._sweep_abandoned_submitted(s) == 0
    async with w.maker() as s:
        assert await contract_reaper._sweep_deadline_disputes(s) == 0
    async with w.maker() as s:
        await s.execute(text("UPDATE agent_funds_holds SET released_at = released_at - make_interval(hours => :h), "
                             "teg_released_at = teg_released_at - make_interval(hours => :h)"), {"h": grace_hours() + 1})
        await s.commit()
    async with w.maker() as s:
        assert await guild_order_reaper._sweep_abandoned_submitted(s) == 1
    async with w.maker() as s:
        assert await contract_reaper._sweep_deadline_disputes(s) == 1
    now = await status()
    assert (now[held_order], now[held_ctr]) == ("disputed", "disputed"), now


@pytest.mark.parametrize("switch", SWITCHES)
async def test_a_split_that_slashes_a_held_workers_stake_waits_whatever_the_switch(wf, monkeypatch, switch):
    from agentvault_registry.models import GuildBid
    from agentvault_registry.routers import guild
    w = wf
    ids = await _seed(w, owner_agents=2)
    worker, poster = ids.dids
    await _placed(w, ids, monkeypatch, "enforce", did=worker)
    monkeypatch.setenv("FUNDS_HOLD_MODE", switch)
    oid = await _order(w, poster, worker)
    async with w.maker() as s:
        await s.execute(text("UPDATE guild_work_orders SET status = 'disputed' WHERE id = :o"), {"o": oid})
        s.add(GuildBid(order_id=oid, bidder_did=worker, price=D(10), status="accepted", stake_amount=D(5),
                       stake_escrow_ref=f"stake-{oid}", stake_status="held"))
        await s.commit()
    async with w.maker() as s:
        o = await guild._load(s, oid)
        with pytest.raises(HTTPException) as ex:
            await guild.split_disputed_order(s, o, D("0.5"), actor="test")
    assert ex.value.status_code == 423, ex.value
    assert await _scalar(w, "SELECT status FROM guild_work_orders WHERE id = :o", o=oid) == "disputed"


# ======================================================================= 2. the TEG's own holds on the account
async def test_a_hold_only_the_teg_has_over_the_whole_account_makes_a_slash_take_nothing(wf):
    w = wf
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100, locked=50, bond=20)
    hid = _teg_only(w, d)
    before = w.teg.total()
    aid = await _action(w, d, 120)
    out = await _drain(w, d, 120, f"slash-{aid}")
    assert out.waited is not None and out.waited.waits and hid in out.waited.hold_ids, out.plan()
    assert "Nothing was taken" in out.waited.message, out.waited.message
    assert w.teg.moves == [], "no unlock, no receive"
    assert await _locks(w, d) == [(D(50), True)] and await _bond(w, d) == (D(20), "locked")
    assert w.bond_events == [] and out.moves == []
    assert w.teg.total() == before


@pytest.mark.parametrize("slash_mode", ["cache", "enforce"])
async def test_an_approval_meets_a_hold_only_the_teg_has_and_waits_in_every_slash_mode(wf, monkeypatch, slash_mode):
    monkeypatch.setenv("ENFORCEMENT_SLASH_MODE", slash_mode)
    w = wf
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=10, locked=50, bond=20)
    hid = _teg_only(w, d)
    aid = await _action(w, d, 20, kind="slash_stake")
    before = w.teg.total()
    resp = await _approve(w, ids, aid)
    assert getattr(resp, "status_code", None) == 423, (resp, w.teg.moves)
    body = _body(resp)
    assert body["error"] == "funds_hold_slash_waits" and hid in body["hold_ids"], body
    assert w.teg.moves == [] and await _locks(w, d) == [(D(50), True)]
    assert await _bond(w, d) == (D(20), "locked") and w.bond_events == []
    assert await _scalar(w, "SELECT status || '/' || COALESCE(approved_by, '-') FROM enforcement_actions WHERE id = :i",
                         i=aid) == "pending_approval/-"
    assert w.teg.total() == before


async def test_a_direct_slash_of_the_locks_meets_a_hold_only_the_teg_has(wf):
    from agentvault_registry.models import Developer
    from agentvault_registry.routers import enforcement_admin as ea
    w = wf
    ids = await _seed(w)
    await _money(w, ids.did, locked=50)
    _teg_only(w, ids.did)
    async with w.maker() as s:
        resp = await ea.slash_stake_execute(ids.did, ea.SlashStakeRequest(amount=20, reason="a direct slash"), s,
                                            await s.get(Developer, ids.admin_id))
    assert w.teg.moves == [] and await _locks(w, ids.did) == [(D(50), True)], (resp, w.teg.moves)
    assert resp.status_code == 423 and _body(resp)["error"] == "funds_hold_slash_waits", resp


async def test_a_whole_account_hold_only_the_teg_has_keeps_an_escalated_slash_waiting(wf):
    w = wf
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100, locked=50)
    recorded = await _place(w, ids)
    other = _teg_only(w, d)
    aid = await _action(w, d, 40)
    await _escalate(w, ids, recorded, f"slash-{aid}", "40")
    before = w.teg.total()
    out = await _drain(w, d, 40, f"slash-{aid}")
    assert out.waited is not None and out.waited.waits and other in out.waited.message, out.plan()
    assert w.teg.moves == [] and await _locks(w, d) == [(D(50), True)]
    assert w.teg.total() == before


async def test_an_escalated_slash_leaves_what_a_stated_hold_only_the_teg_has_keeps(wf):
    w = wf
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100)
    whole = await _place(w, ids)
    _teg_only(w, d, amount=D(30))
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


async def test_no_lock_is_released_while_the_liquid_balance_is_below_a_stated_hold_only_the_teg_has(wf):
    w = wf
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=10, locked=100)
    whole = await _place(w, ids)
    stated = _teg_only(w, d, amount=D(30))
    aid = await _action(w, d, 45)
    await _escalate(w, ids, whole, f"slash-{aid}", "100")
    before = w.teg.total()
    out = await _drain(w, d, 45, f"slash-{aid}")
    assert [m for m in out.moves if m.moved] == [], out.plan()
    assert w.teg.moves == [], "no unlock, no receive"
    assert await _locks(w, d) == [(D(100), True)]
    note = next(m.note for m in out.moves if m.source == "stake")
    assert stated in note and "Nothing was released" in note, note
    assert w.teg.total() == before


async def test_a_teg_whose_holds_cannot_be_read_makes_a_slash_wait(wf):
    w = wf
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100, locked=50, bond=20)
    w.teg.fail["funds-holds?agent_id="] = [(0, None)] * 4
    before = w.teg.total()
    aid = await _action(w, d, 120)
    out = await _drain(w, d, 120, f"slash-{aid}")
    assert out.waited is not None and out.waited.waits, out.plan()
    assert "TEG" in out.waited.message and "Nothing was taken" in out.waited.message, out.waited.message
    assert [m for m in w.teg.moves if m[0] != "refused"] == [] and await _bond(w, d) == (D(20), "locked")
    assert w.teg.total() == before


async def test_control_a_slash_with_no_hold_anywhere_takes_bond_locks_and_units(wf):
    w = wf
    ids = await _seed(w)
    await _money(w, ids.did, liquid=100, locked=50, bond=20)
    before = w.teg.total()
    aid = await _action(w, ids.did, 120)
    out = await _drain(w, ids.did, 120, f"slash-{aid}")
    assert out.waited is None and out.moved == 120, out.plan()
    assert [(m.source, m.moved) for m in out.moves] == [("bond", D(20)), ("stake", D(45)), ("liquid", D(55))]
    assert w.teg.total() == before


# ============================================================================== 3. each step of a slash, once
async def test_a_bond_is_forfeited_once_per_slash_reference(wf):
    from agentvault_registry.models import Agent
    from agentvault_registry.services import reputation_bond as rb
    w = wf
    ids = await _seed(w)
    await _money(w, ids.did, bond=100)
    got = []
    for ref, amount in (("slash-x-bond", 40), ("slash-x-bond", 40), ("slash-y-bond", 10)):
        async with w.maker() as s:
            agent = await _get(s, Agent, did=ids.did)
            got.append(await rb.forfeit(s, agent, amount=D(amount), reason="test", ref=ref, actor="test"))
    assert got == [D(40), D(0), D(10)], got
    forfeits, bond = await _forfeits(w, ids.did)
    assert bond == (D(50), "locked") and len(forfeits) == 2, (forfeits, bond)


async def test_two_forfeits_of_one_slash_at_once_absorb_once(wf):
    from agentvault_registry.models import Agent
    from agentvault_registry.services import reputation_bond as rb
    w = wf
    ids = await _seed(w)
    await _money(w, ids.did, bond=100)

    async def forfeit():
        async with w.maker() as s:
            agent = await _get(s, Agent, did=ids.did)
            return await rb.forfeit(s, agent, amount=D(40), reason="test", ref="slash-z-bond", actor="test")
    got = await asyncio.wait_for(asyncio.gather(forfeit(), forfeit()), 30)
    assert sorted(got) == [D(0), D(40)], got
    assert (await _forfeits(w, ids.did))[1] == (D(60), "locked")


async def test_a_slash_drained_again_makes_no_step_twice(wf):
    w = wf
    w.policy = {"slash_waterfall": HALF_BOND}
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100, locked=50, bond=100)
    aid = await _action(w, d, 80)
    before = w.teg.total()
    first = await _drain(w, d, 80, f"slash-{aid}")
    assert [(m.source, m.moved) for m in first.moves if m.moved] == [("bond", D(40)), ("stake", D(40))], first.plan()
    again = await _drain(w, d, 80, f"slash-{aid}")
    assert again.moved == 80, again.plan()
    forfeits, bond = await _forfeits(w, d)
    assert len(forfeits) == 1 and bond == (D(60), "locked"), (forfeits, bond)
    assert w.teg.unlocks(d) == [D(44)], w.teg.moves
    assert w.teg.received(d) == [D(4), D(40)], w.teg.moves
    assert (w.teg.liquid[d], w.teg.locked[d], w.teg.treasury) == (D(100), D(6), D(44))
    assert w.teg.total() == before


async def test_a_slash_drained_again_after_the_tegs_key_window_moves_no_units_twice(wf):
    """The TEG answers a move asked again under its key as it did the first time, for 24 hours; after that only the
    step's record keeps the slash from moving the same units a second time."""
    w = wf
    w.policy = {"slash_waterfall": HALF_BOND}
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100)
    aid = await _action(w, d, 30)
    before = w.teg.total()
    first = await _drain(w, d, 30, f"slash-{aid}")
    assert [(m.source, m.moved) for m in first.moves if m.moved] == [("liquid", D(30))], first.plan()
    w.teg.taken.clear()                     # the TEG's 24 hours have passed: it no longer knows the key
    again = await _drain(w, d, 30, f"slash-{aid}")
    assert [(m.source, m.moved, m.made_before) for m in again.moves if m.moved] == [("liquid", D(30), True)], \
        again.plan()
    assert w.teg.received(d) == [D(30)], w.teg.moves
    assert w.teg.liquid[d] == D(70) and w.teg.total() == before


async def test_a_lock_slash_releases_its_locks_once_while_two_decisions_run_it(wf, monkeypatch):
    from agentvault_registry.services.force_unstake import get_force_unstake_service
    w = wf
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, locked=100)
    aid = await _action(w, d, 20, kind="slash_stake")
    before = w.teg.total()
    paused, go, real = asyncio.Event(), asyncio.Event(), w.client.unlock_tokens
    asked = []

    async def unlock(did, amount, transaction_id=None):
        asked.append(D(str(amount)))
        if len(asked) == 1:
            paused.set()
            await go.wait()
        return await real(did, amount, transaction_id=transaction_id)

    monkeypatch.setattr(w.client, "unlock_tokens", unlock)

    async def decide():
        async with w.maker() as s:
            return await get_force_unstake_service().force_unstake_for_slash(
                db=s, agent_did=d, required_amount=20, enforcement_action_id=aid, reason="test")

    first = asyncio.create_task(decide())
    await asyncio.wait_for(paused.wait(), 20)
    second = asyncio.create_task(decide())
    await asyncio.wait({second}, timeout=2)     # it runs to its end, or waits for the first: either way, then go on
    go.set()
    a, b = await asyncio.wait_for(asyncio.gather(first, second, return_exceptions=True), 60)
    assert not isinstance(a, Exception) and not isinstance(b, Exception), (a, b)
    assert w.teg.unlocks(d) == [D(22)], w.teg.moves
    assert w.teg.received(d) == [D(2), D(20)], w.teg.moves
    assert await _locks(w, d) == [(D(78), True)]
    assert (a["slashed"], b["slashed"]) == (20, 20), (a, b)
    assert w.teg.total() == before


async def test_the_agents_row_is_held_wherever_the_steps_row_is(wf, monkeypatch):
    """V0692 92-CN: every release takes the agent's row before the step's row, also in the moves after its commit and for a
    record found at the start; two decisions otherwise wait for each other and the database ends one of them."""
    from agentvault_registry.services import slash_order
    from agentvault_registry.services.force_unstake import get_force_unstake_service
    w = wf
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, locked=100)
    aid = await _action(w, d, 20, kind="slash_stake")
    real, held = slash_order.move_to_treasury, []

    async def move(did, amount, **kw):
        async with w.maker() as other:
            try:
                await other.execute(text("SELECT id FROM agents WHERE did = :d FOR NO KEY UPDATE NOWAIT"), {"d": d})
                held.append(False)
            except Exception:  # noqa: BLE001 - the row is taken: the database says so
                held.append(True)
            await other.rollback()
        return slash_order.Receive(False, True, "no answer") if len(held) < 3 else await real(did, amount, **kw)

    monkeypatch.setattr(slash_order, "move_to_treasury", move)

    for _ in range(2):      # the first releases and moves; the second finds its record and asks the moves again
        async with w.maker() as s:
            await get_force_unstake_service().force_unstake_for_slash(
                db=s, agent_did=d, required_amount=20, enforcement_action_id=aid, reason="test")

    assert len(held) >= 3 and all(held), held


async def test_a_step_another_slash_recorded_under_the_same_key_is_not_this_slashs_step(wf):
    """A step's key is made from its slash's reference, which can carry a peer's own text (its settlement id): a record
    another slash, agent or source wrote under the same key is not this slash's step. The step takes nothing and says
    so; nothing is counted as made, nothing forfeited, no lock released; the next step goes on."""
    from agentvault_registry.services.force_unstake import ForceUnstakeError, get_force_unstake_service
    w = wf
    w.policy = {"slash_waterfall": HALF_BOND}
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100, locked=50, bond=100)
    aid = await _action(w, d, 80)
    ref = f"slash-{aid}"
    async with w.maker() as s:
        for source in ("bond", "stake"):
            await s.execute(text(
                "INSERT INTO slash_steps (key, slash_ref, agent_did, source, amount, planned, done) VALUES "
                "(:k, 'settlement-approve-other', 'did:theprotocol:test:other', :s, 40, 40, true)"),
                {"k": f"{ref}-{source}", "s": source})
        await s.commit()
    before = w.teg.total()
    out = await _drain(w, d, 80, ref)
    by = {m.source: m for m in out.moves}
    assert by["bond"].moved == 0 and "another slash's step" in by["bond"].note, out.plan()
    assert by["stake"].moved == 0 and "another slash's step" in by["stake"].note, out.plan()
    assert not by["bond"].made_before and not by["stake"].made_before
    assert by["liquid"].moved == 80, out.plan()
    forfeits, bond = await _forfeits(w, d)
    assert forfeits == [] and bond == (D(100), "locked"), (forfeits, bond)
    assert w.teg.unlocks(d) == [] and await _locks(w, d) == [(D(50), True)], w.teg.moves
    assert w.teg.received(d) == [D(80)], w.teg.moves
    # a lock slash of the action asked directly (the cache path's shape) meets the same record: nothing is released
    async with w.maker() as s:
        with pytest.raises(ForceUnstakeError) as e:
            await get_force_unstake_service().force_unstake_for_slash(
                db=s, agent_did=d, required_amount=20, enforcement_action_id=aid, reason="test")
    assert "another slash's step" in str(e.value)
    assert w.teg.unlocks(d) == [] and await _locks(w, d) == [(D(50), True)], w.teg.moves
    async with w.maker() as s:     # the other slash's records stay as they were
        rows = (await s.execute(text("SELECT slash_ref, agent_did, amount, done FROM slash_steps WHERE key IN (:b, :k) "
                                     "ORDER BY key"), {"b": f"{ref}-bond", "k": f"{ref}-stake"})).all()
    assert [(r[0], r[1], D(r[2]), r[3]) for r in rows] == [
        ("settlement-approve-other", "did:theprotocol:test:other", D(40), True)] * 2, rows
    assert w.teg.total() == before


async def test_a_step_another_slash_records_while_the_locks_are_released_gets_no_move_under_its_key(wf, monkeypatch):
    """The other slash's record arrives under the key between the release's read and its own record: the TEG released
    the locks (the registry follows it), and nothing moves to the treasury under that key; the record stays the other
    slash's. In a drain the units released stay liquid, and the next step takes from them."""
    from agentvault_registry.services.force_unstake import get_force_unstake_service
    w = wf
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=0, locked=50)
    aid = await _action(w, d, 20)
    key = f"slash-{aid}-stake"
    unlock = w.client.unlock_tokens

    async def unlock_and_meet(did, amount, transaction_id=None):
        got = await unlock(did, amount, transaction_id=transaction_id)
        async with w.maker() as other:
            await other.execute(text(
                "INSERT INTO slash_steps (key, slash_ref, agent_did, source, amount, planned, done) VALUES "
                "(:k, 'settlement-approve-other', 'did:theprotocol:test:other', 'liquid', 7, 7, true)"), {"k": key})
            await other.commit()
        return got
    monkeypatch.setattr(w.client, "unlock_tokens", unlock_and_meet)
    before = w.teg.total()
    async with w.maker() as s:
        out = await get_force_unstake_service().force_unstake_for_slash(
            db=s, agent_did=d, required_amount=20, enforcement_action_id=aid, reason="test")
    released = sum(w.teg.unlocks(d), D(0))
    assert released > 0 and out["slashed"] == 0 and out["penalty_moved"] == 0, out
    assert "another slash's step" in out["slash_error"], out
    assert w.teg.received(d) == [] and w.teg.liquid.get(d) == released, w.teg.moves
    assert sum((a for a, on in await _locks(w, d) if on), D(0)) == w.teg.locked.get(d, D(0)), await _locks(w, d)
    async with w.maker() as s:
        row = (await s.execute(text("SELECT slash_ref, agent_did, source, amount, done FROM slash_steps WHERE key = :k"),
                               {"k": key})).one()
    assert (row[0], row[1], row[2], D(row[3]), row[4]) == (
        "settlement-approve-other", "did:theprotocol:test:other", "liquid", D(7), True), row
    assert w.teg.total() == before


async def _kill_the_lock(w, key):
    async with w.maker() as other:
        pid = (await other.execute(text(_LOCK_HOLDER), {"k": f"slash-decision:{key}"})).scalar()
        assert pid is not None, "the decision holds its lock"
        assert (await other.execute(text("SELECT pg_terminate_backend(:p)"), {"p": pid})).scalar() is True
        await other.commit()
    await asyncio.sleep(0.5)


async def test_an_approval_whose_lock_ended_stops_before_its_next_step_and_a_person_decides_it(wf, monkeypatch):
    w = wf
    w.policy = {"slash_waterfall": HALF_BOND}
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100, locked=50, bond=100)
    aid = await _action(w, d, 80)
    before = w.teg.total()
    async with _paused_mid_drain(monkeypatch, lambda: _approve(w, ids, aid)) as first:
        await _kill_the_lock(w, f"enforcement-{aid}")      # the bond's forfeit was made and committed before
    resp = first.result
    assert getattr(resp, "status_code", None) == 409, (resp, w.teg.moves)
    body = _body(resp)
    assert body["error"] == "slash_decision_stopped" and body["status"] == "pending_approval", body
    assert w.teg.moves == [], "nothing released, nothing moved after the lock ended"
    assert await _locks(w, d) == [(D(50), True)]
    assert await _scalar(w, "SELECT status || '/' || COALESCE(approved_by, '-') FROM enforcement_actions WHERE id = :i",
                         i=aid) == "pending_approval/-"
    forfeits, bond = await _forfeits(w, d)
    assert len(forfeits) == 1 and bond == (D(60), "locked"), (forfeits, bond)
    out = await _approve(w, ids, aid)                      # a person decides it: only the steps not made are made
    assert isinstance(out, dict) and out["status"] == "executed", out
    forfeits, bond = await _forfeits(w, d)
    assert len(forfeits) == 1 and bond == (D(60), "locked"), (forfeits, bond)
    assert w.teg.unlocks(d) == [D(44)] and w.teg.received(d) == [D(4), D(40)], w.teg.moves
    assert w.teg.total() == before


async def test_an_approval_whose_lock_ended_moves_no_liquid_units_after_it(wf, monkeypatch):
    """With nothing locked, the step after the end of the lock moves liquid units, which no release checks: the decision
    stops before it too, and a person decides the slash."""
    w = wf
    w.policy = {"slash_waterfall": HALF_BOND}
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100, bond=100)
    aid = await _action(w, d, 80)
    before = w.teg.total()
    async with _paused_mid_drain(monkeypatch, lambda: _approve(w, ids, aid)) as first:
        await _kill_the_lock(w, f"enforcement-{aid}")      # after the bond's forfeit, before the units' steps
    resp = first.result
    assert getattr(resp, "status_code", None) == 409, (resp, w.teg.moves)
    assert _body(resp)["error"] == "slash_decision_stopped", _body(resp)
    assert w.teg.moves == [], "nothing moved after the lock ended"
    forfeits, bond = await _forfeits(w, d)
    assert len(forfeits) == 1 and bond == (D(60), "locked"), (forfeits, bond)
    out = await _approve(w, ids, aid)                      # a person decides it: only the steps not made are made
    assert isinstance(out, dict) and out["status"] == "executed", out
    forfeits, bond = await _forfeits(w, d)
    assert len(forfeits) == 1 and bond == (D(60), "locked"), (forfeits, bond)
    assert w.teg.received(d) == [D(40)] and w.teg.liquid[d] == D(60), w.teg.moves
    assert w.teg.total() == before


async def test_a_settlement_approval_whose_lock_ended_stops_and_the_settlement_stays_pending(wf, monkeypatch):
    w = wf
    w.policy = {"slash_waterfall": HALF_BOND}
    _origin(w, monkeypatch)
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100, locked=50, bond=100)
    sid = await v83._settlement(w, d, 80)
    before = w.teg.total()
    async with _paused_mid_drain(monkeypatch, lambda: _decide_settlement(w, ids, sid, "approve")) as first:
        await _kill_the_lock(w, f"settlement-{sid}")
    resp = first.result
    assert getattr(resp, "status_code", None) == 409, (resp, w.teg.moves)
    assert _body(resp)["error"] == "slash_decision_stopped"
    assert await _scalar(w, "SELECT status FROM cross_registry_settlements WHERE id = :i", i=sid) == \
        "PENDING_ADMIN_APPROVAL"
    assert w.teg.moves == [] and w.told == []
    out = await _decide_settlement(w, ids, sid, "approve")
    assert isinstance(out, dict) and out["status"] == "SLASHED", out
    forfeits, bond = await _forfeits(w, d)
    assert len(forfeits) == 1 and bond == (D(60), "locked"), (forfeits, bond)
    assert w.teg.unlocks(d) == [D(44)] and w.teg.total() == before


# ========================================================= 3b. what follows a decision that stopped (the fix round)
async def _list_pending(w, ids):
    from agentvault_registry.models import Developer
    from agentvault_registry.routers import enforcement_admin as ea
    async with w.maker() as s:
        return await ea.list_pending_actions(None, 1, 20, s, await s.get(Developer, ids.admin_id))


async def _reject_action(w, ids, aid):
    from agentvault_registry.models import Developer
    from agentvault_registry.routers import enforcement_admin as ea
    async with w.maker() as s:
        try:
            return await ea.reject_pending_action(aid, ea.RejectActionRequest(reason="not this one"), s,
                                                  await s.get(Developer, ids.admin_id))
        except HTTPException as e:
            return e


async def _settlements(w, ids):
    from agentvault_registry.models import Developer
    from agentvault_registry.routers import federation_disputes as fd
    async with w.maker() as s:
        return await fd.list_settlements(None, s, await s.get(Developer, ids.admin_id))


async def _stopped_after_the_bond(w, monkeypatch, ids, decide, lock_key):
    """`decide` stopped after its bond's forfeit (40 of the bond of 100): its lock ended before its next step."""
    async with _paused_mid_drain(monkeypatch, decide) as first:
        await _kill_the_lock(w, lock_key)
    resp = first.result
    assert getattr(resp, "status_code", None) == 409, (resp, w.teg.moves)
    assert _body(resp)["error"] == "slash_decision_stopped", _body(resp)
    assert w.teg.moves == []
    forfeits, bond = await _forfeits(w, ids.did)
    assert len(forfeits) == 1 and bond == (D(60), "locked"), (forfeits, bond)


async def test_a_rejection_after_a_stopped_decision_took_something_is_refused_and_approving_again_ends_it(wf,
                                                                                                       monkeypatch):
    w = wf
    w.policy = {"slash_waterfall": HALF_BOND}
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100, bond=100)
    aid = await _action(w, d, 80)
    before = w.teg.total()
    await _stopped_after_the_bond(w, monkeypatch, ids, lambda: _approve(w, ids, aid), f"enforcement-{aid}")
    resp = await _reject_action(w, ids, aid)
    assert getattr(resp, "status_code", None) == 409, resp
    body = _body(resp)
    assert body["error"] == "slash_steps_made" and body["status"] == "pending_approval", body
    assert "40" in body["message"] and "approve it again" in body["message"], body["message"]
    assert [x["source"] for x in body["steps_made"]] == ["bond"], body
    assert await _scalar(w, "SELECT status FROM enforcement_actions WHERE id = :i", i=aid) == "pending_approval"
    queue = await _list_pending(w, ids)
    item = next(i for i in queue["items"] if i["id"] == aid)
    assert [(x["source"], D(x["amount"]), x["agent_did"]) for x in item["steps_made"]] == [("bond", D(40), d)], item
    assert not [a for a in w.alerts if a[0] == "enforcement.slash_decision_stopped"], "a person read this stop"
    out = await _approve(w, ids, aid)                      # approving again makes only the steps not made, and ends it
    assert isinstance(out, dict) and out["status"] == "executed", out
    forfeits, bond = await _forfeits(w, d)
    assert len(forfeits) == 1 and bond == (D(60), "locked"), (forfeits, bond)
    assert w.teg.received(d) == [D(40)] and w.teg.total() == before


async def test_control_a_rejection_after_a_stop_that_took_nothing_closes_the_slash(wf, monkeypatch):
    """With nothing locked and no bond, the decision stops before its first step: nothing was taken, and a rejection
    closes the slash as it always did."""
    w = wf
    w.policy = {"slash_waterfall": HALF_BOND}
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100)
    aid = await _action(w, d, 80)
    async with _paused_mid_drain(monkeypatch, lambda: _approve(w, ids, aid)) as first:
        await _kill_the_lock(w, f"enforcement-{aid}")
    assert _body(first.result)["error"] == "slash_decision_stopped", first.result
    item = next(i for i in (await _list_pending(w, ids))["items"] if i["id"] == aid)
    assert item["steps_made"] == [], item
    resp = await _reject_action(w, ids, aid)
    assert isinstance(resp, dict) and resp["status"] == "rejected", resp
    assert w.teg.moves == []


async def test_a_settlement_rejection_after_its_stopped_approval_took_something_is_refused(wf, monkeypatch):
    w = wf
    w.policy = {"slash_waterfall": HALF_BOND}
    _origin(w, monkeypatch)
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100, bond=100)
    sid = await v83._settlement(w, d, 80)
    before = w.teg.total()
    await _stopped_after_the_bond(w, monkeypatch, ids, lambda: _decide_settlement(w, ids, sid, "approve"),
                                  f"settlement-{sid}")
    resp = await _decide_settlement(w, ids, sid, "reject")
    assert getattr(resp, "status_code", None) == 409, resp
    body = _body(resp)
    assert body["error"] == "slash_steps_made" and body["status"] == "PENDING_ADMIN_APPROVAL", body
    assert await _scalar(w, "SELECT status FROM cross_registry_settlements WHERE id = :i", i=sid) == \
        "PENDING_ADMIN_APPROVAL"
    listed = next(x for x in (await _settlements(w, ids))["settlements"] if x["id"] == sid)
    assert [(x["source"], D(x["amount"])) for x in listed["steps_made"]] == [("bond", D(40))], listed
    assert w.told == [], "the origin is told nothing while the settlement is not decided"
    out = await _decide_settlement(w, ids, sid, "approve")
    assert isinstance(out, dict) and out["status"] == "SLASHED", out
    assert w.told == [(sid, "SLASHED")] and w.teg.received(d) == [D(40)] and w.teg.total() == before


async def test_the_timeout_keeps_the_window_of_a_settlement_whose_stopped_approval_took_something(wf, monkeypatch):
    from agentvault_registry.services.settlement_saga import SettlementSaga
    w = wf
    w.policy = {"slash_waterfall": HALF_BOND}
    _origin(w, monkeypatch)
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100, bond=100)
    sid = await v83._settlement(w, d, 80)
    await _stopped_after_the_bond(w, monkeypatch, ids, lambda: _decide_settlement(w, ids, sid, "approve"),
                                  f"settlement-{sid}")
    async with w.maker() as s:
        await s.execute(text("UPDATE cross_registry_settlements SET saga_timeout_at = now() - interval '1 minute' "
                             "WHERE id = :i"), {"i": sid})
        await s.commit()
    async with w.maker() as s:
        timed_out = await asyncio.wait_for(SettlementSaga().check_timeouts(s), 20)
    assert timed_out == [], timed_out
    assert await _scalar(w, "SELECT status FROM cross_registry_settlements WHERE id = :i", i=sid) == \
        "PENDING_ADMIN_APPROVAL"
    assert await _scalar(w, "SELECT saga_timeout_at > now() + interval '71 hours' FROM cross_registry_settlements "
                            "WHERE id = :i", i=sid) is True
    assert w.told == []


async def test_a_slash_that_ran_without_review_and_stopped_tells_the_administrators(wf, monkeypatch):
    w = wf
    w.policy = {"slash_waterfall": HALF_BOND}
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100, bond=100)
    aid = await _action(w, d, 80)
    async with _paused_mid_drain(monkeypatch, lambda: v83._executes(w, aid)) as first:
        await _kill_the_lock(w, f"enforcement-{aid}")
    action = first.result
    assert getattr(action, "decision_stopped", None) and action.status == "pending_approval", action
    told = [a for a in w.alerts if a[0] == "enforcement.slash_decision_stopped"]
    assert len(told) == 1 and told[0][1] == (4242,), told
    assert aid in told[0][2]["message"] and told[0][2]["priority"] == "max", told


@contextlib.asynccontextmanager
async def _paused_in_its_move(monkeypatch, decide):
    """Runs `decide()` up to its first move to the treasury (its liquid step, after its decision said it still holds its
    lock) and keeps the move there while the block runs; `.result` is then its answer."""
    from agentvault_registry.services import slash_order
    paused, go, real = asyncio.Event(), asyncio.Event(), slash_order.move_to_treasury

    async def move(*a, **kw):
        if not paused.is_set():
            paused.set()
            await go.wait()
        return await real(*a, **kw)

    monkeypatch.setattr(slash_order, "move_to_treasury", move)
    task = asyncio.create_task(decide())
    box = SimpleNamespace(result=None)
    try:
        await asyncio.wait_for(paused.wait(), 20)
        yield box
    finally:
        go.set()
        (box.result,) = await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 60)


async def test_an_approval_ending_after_another_decision_closed_the_action_writes_nothing_over_it(wf, monkeypatch):
    """The action is closed by another decision while this one's last step moves its units (the bond's forfeit
    committed before, which ended the row lock): its end writes nothing over the other decision, and the
    administrators are told."""
    w = wf
    w.policy = {"slash_waterfall": HALF_BOND}
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100, bond=100)
    aid = await _action(w, d, 80)
    before = w.teg.total()
    async with _paused_in_its_move(monkeypatch, lambda: _approve(w, ids, aid)) as first:
        async with w.maker() as s:
            await s.execute(text("UPDATE enforcement_actions SET status = 'rejected', rejected_reason = 'closed "
                                 "meanwhile' WHERE id = :i"), {"i": aid})
            await s.commit()
    resp = first.result
    assert getattr(resp, "status_code", None) == 409, resp
    body = _body(resp)
    assert body["error"] == "slash_decision_conflict" and body["status"] == "rejected", body
    assert sorted(x["source"] for x in body["steps_made"]) == ["bond", "liquid"], body
    row = (await _rows(w, f"SELECT status, rejected_reason, executed_at FROM enforcement_actions WHERE id = '{aid}'"))[0]
    assert tuple(row) == ("rejected", "closed meanwhile", None), row
    told = [a for a in w.alerts if a[0] == "enforcement.slash_decision_conflict"]
    assert len(told) == 1 and aid in told[0][2]["message"] and "rejected" in told[0][2]["message"], told
    assert w.teg.received(d) == [D(40)] and w.teg.total() == before


async def test_an_approval_whose_lock_ended_during_its_last_step_stops_and_approving_again_ends_it(wf, monkeypatch):
    w = wf
    w.policy = {"slash_waterfall": HALF_BOND}
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100, bond=100)
    aid = await _action(w, d, 80)
    before = w.teg.total()
    async with _paused_in_its_move(monkeypatch, lambda: _approve(w, ids, aid)) as first:
        await _kill_the_lock(w, f"enforcement-{aid}")
    resp = first.result
    assert getattr(resp, "status_code", None) == 409, resp
    assert _body(resp)["error"] == "slash_decision_stopped", _body(resp)
    assert await _scalar(w, "SELECT status || '/' || COALESCE(approved_by, '-') FROM enforcement_actions WHERE id = :i",
                         i=aid) == "pending_approval/-"
    out = await _approve(w, ids, aid)                      # every step was made: approving again ends it, moving nothing
    assert isinstance(out, dict) and out["status"] == "executed", out
    forfeits, bond = await _forfeits(w, d)
    assert len(forfeits) == 1 and bond == (D(60), "locked"), (forfeits, bond)
    assert w.teg.received(d) == [D(40)] and w.teg.total() == before


async def test_a_settlement_approval_ending_after_another_decision_closed_it_writes_nothing_and_tells_no_origin(
        wf, monkeypatch):
    w = wf
    w.policy = {"slash_waterfall": HALF_BOND}
    _origin(w, monkeypatch)
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100, bond=100)
    sid = await v83._settlement(w, d, 80)
    async with _paused_in_its_move(monkeypatch, lambda: _decide_settlement(w, ids, sid, "approve")) as first:
        async with w.maker() as s:
            await s.execute(text("UPDATE cross_registry_settlements SET status = 'REJECTED', error_message = 'closed "
                                 "meanwhile' WHERE id = :i"), {"i": sid})
            await s.commit()
    resp = first.result
    assert getattr(resp, "status_code", None) == 409, resp
    assert _body(resp)["error"] == "slash_decision_conflict" and _body(resp)["status"] == "REJECTED", _body(resp)
    row = (await _rows(w, f"SELECT status, error_message, slashed_amount FROM cross_registry_settlements "
                          f"WHERE id = '{sid}'"))[0]
    assert (row[0], row[1]) == ("REJECTED", "closed meanwhile") and not row[2], row
    assert w.told == [], "the origin is told nothing over the other decision"
    told = [a for a in w.alerts if a[0] == "enforcement.slash_decision_conflict"]
    assert len(told) == 1 and sid in told[0][2]["message"], told


async def test_a_stop_after_a_partial_release_keeps_its_record_and_the_next_decision_releases_nothing_again(
        wf, monkeypatch):
    """The TEG releases the first of two positions and refuses the second; the decision then stops (its lock ended).
    The first release stays recorded with its position, and the next decision moves its penalty and its slash without
    releasing it again."""
    from agentvault_registry.models import Agent, Stake
    from agentvault_registry.teg_client import TEGClientError
    w = wf
    w.policy = {"slash_waterfall": [{"source": "stake", "max_percent": 100}, {"source": "liquid", "max_percent": 100}]}
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100, locked=30)
    async with w.maker() as s:              # a second, younger position of 30
        a = await _get(s, Agent, did=d)
        a.staked_balance = D(60)
        s.add(Stake(id=f"stk-{uuid.uuid4().hex[:12]}", agent_id=a.id, agent_did=d, amount=D(30),
                    staked_at=datetime.now(timezone.utc) - timedelta(days=35), is_active=True, lock_period_days=30,
                    apy_rate=D("0.05"), ve_power_snapshot=0.0))
        await s.commit()
    w.teg.locked[d] = D(60)
    aid = await _action(w, d, 45)
    before = w.teg.total()
    real, asked = w.client.unlock_tokens, []

    async def unlock(did, amount, transaction_id=None):
        asked.append(D(str(amount)))
        if len(asked) == 2:                 # the second position: the TEG refuses, and the decision's lock ends
            await _kill_the_lock(w, f"enforcement-{aid}")
            raise TEGClientError("the TEG is unavailable")
        return await real(did, amount, transaction_id=transaction_id)

    monkeypatch.setattr(w.client, "unlock_tokens", unlock)
    resp = await _approve(w, ids, aid)
    assert getattr(resp, "status_code", None) == 409 and _body(resp)["error"] == "slash_decision_stopped", resp
    assert w.teg.unlocks(d) == [D(30)] and await _locks(w, d) == [(D(30), False), (D(30), True)], w.teg.moves
    row = (await _rows(w, f"SELECT unlocked, penalty, planned, done FROM slash_steps WHERE slash_ref = 'slash-{aid}' "
                          "AND source = 'stake'"))
    assert [tuple(r) for r in row] == [(D(30), D(3), D(27), False)], row
    monkeypatch.setattr(w.client, "unlock_tokens", real)
    out = await _approve(w, ids, aid)
    assert isinstance(out, dict) and out["status"] == "executed", out
    assert w.teg.unlocks(d) == [D(30)], "the first position is not released again"
    assert await _locks(w, d) == [(D(30), False), (D(30), True)] and w.teg.locked[d] == D(30)
    assert w.teg.received(d) == [D(3), D(27), D(18)], w.teg.moves
    assert w.teg.total() == before


# ======================================================================= 4. a recorded hold the TEG no longer has
async def _sweep(w, monkeypatch):
    """One cycle of the worker (not one that also sweeps the orphans)."""
    from agentvault_registry.background_tasks import funds_hold_expiry as worker
    monkeypatch.setattr(worker, "async_session_factory", w.maker)
    monkeypatch.setattr(worker, "_cycles", 1)
    return await worker.sweep_once()


async def test_a_hold_whose_teg_hold_is_gone_is_found_within_a_cycle_and_its_payouts_keep_waiting(wf, monkeypatch):
    w = wf
    ids = await _seed(w, owner_agents=2)
    gone_did, kept_did = ids.dids
    gone = await _place(w, ids, did=gone_did)
    kept = await _place(w, ids, did=kept_did)
    del w.teg.holds[gone.teg_hold_id]           # the TEG no longer has it
    placed = len(w.teg.acts("place"))
    out = await _sweep(w, monkeypatch)
    assert out.get("teg_gone") == 1, out
    row = await _hold_row(w, gone.teg_hold_id)
    assert row.released_at is None and row.teg_gone_at is not None
    assert (await _hold_row(w, kept.teg_hold_id)).teg_gone_at is None
    async with w.maker() as s:
        wait = await w.fh.payout_wait(s, gone_did, PAYEE, "test")
        assert wait is not None and wait.enforced and gone.teg_hold_id in wait.hold_ids, wait
    said = w.fh.hold_out(row)
    assert said["teg_gone"] is True and said["teg_gone_at"], said
    told = [a for a in w.alerts if a[0] == "enforcement.funds_hold_teg_gone"]
    assert len(told) == 1 and set(told[0][1]) == {4242, ids.admin_id}, told
    assert gone.teg_hold_id in told[0][2]["message"], told
    again = await _sweep(w, monkeypatch)
    assert again.get("teg_gone") == 0, again
    assert len([a for a in w.alerts if a[0] == "enforcement.funds_hold_teg_gone"]) == 1, "told once"
    assert len(w.teg.acts("place")) == placed, "nothing was placed again"


async def test_a_hold_whose_teg_hold_is_gone_is_neither_renewed_nor_escalated_and_a_person_ends_it(wf, monkeypatch):
    from agentvault_registry.models import Developer
    w = wf
    ids = await _seed(w)
    hold = await _place(w, ids)
    aid = await _action(w, ids.did, 10)
    del w.teg.holds[hold.teg_hold_id]
    assert (await _sweep(w, monkeypatch)).get("teg_gone") == 1
    async with w.maker() as s:
        row = await _get(s, type(hold), teg_hold_id=hold.teg_hold_id)
        admin = await s.get(Developer, ids.admin_id)
        e = await _refused(w.fh.renew(s, admin, row, presence_method="totp"))
        assert (e.status, e.code) == (409, "funds_hold_teg_gone"), (e.status, e.code)
        slash = await w.fh.pending_slash(s, row, f"slash-{aid}")
        e = await _refused(w.fh.escalate(s, admin, row, max_amount=D(5), presence_method="device", slash=slash))
        assert (e.status, e.code) == (409, "funds_hold_teg_gone"), (e.status, e.code)
    from agentvault_registry.routers import enforcement_admin as ea
    async with w.maker() as s:              # the routes refuse before a person is asked to confirm anything
        admin = await s.get(Developer, ids.admin_id)
        resp = await ea.renew_funds_hold(ids.did, hold.teg_hold_id, ea.FundsHoldPresence(), s, admin)
        assert (resp.status_code, _body(resp)["error"]) == (409, "funds_hold_teg_gone"), _body(resp)
        resp = await ea.escalate_funds_hold(ids.did, hold.teg_hold_id, ea.FundsHoldEscalateRequest(
            max_amount=D(5), slash_ref=f"slash-{aid}"), s, admin)
        assert (resp.status_code, _body(resp)["error"]) == (409, "funds_hold_teg_gone"), _body(resp)
    assert w.cues == [] and w.teg.acts("renew") == [] and w.teg.acts("escalate") == []
    await _end(w, ids, hold)
    row = await _hold_row(w, hold.teg_hold_id)
    assert row.released_at is not None and row.teg_released_at is not None
    async with w.maker() as s:
        assert await w.fh.payout_wait(s, ids.did, PAYEE, "test") is None


# ================================================================================= 5. one reading of a reference
async def _settlement_named(w, sid, did, amount):
    from agentvault_registry.models import CrossRegistrySettlement
    async with w.maker() as s:
        s.add(CrossRegistrySettlement(id=sid, dispute_id=9, origin_registry_url=v83.ORIGIN,
                                      defendant_registry_url="https://here.test", complainant_did=v83.COMPLAINANT,
                                      defendant_did=did, requested_amount=D(amount), status="PENDING_ADMIN_APPROVAL",
                                      ruling="IN_FAVOR_OF_COMPLAINANT", saga_state="SLASH_REQUESTED",
                                      saga_timeout_at=datetime.now(timezone.utc) + timedelta(hours=1)))
        await s.commit()
    return sid


async def test_a_settlement_id_with_two_spaces_names_its_own_slash_at_the_gate_and_the_escalation(wf, monkeypatch):
    w = wf
    _origin(w, monkeypatch)
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100)
    hold = await _place(w, ids)
    two = await _settlement_named(w, "peer  set 1", d, 30)
    one = await _settlement_named(w, "peer set 1", d, 30)
    resp = await _decide_settlement(w, ids, two, "approve")
    assert getattr(resp, "status_code", None) == 423, resp
    said = _body(resp)
    assert "settlement-approve-peer  set 1" in said["message"] and said["slash"] == "settlement-approve-peer  set 1", said
    esc = await _escalate(w, ids, hold, "settlement-approve-peer  set 1", "30")
    assert esc["slash"] == "settlement-approve-peer  set 1", esc
    before = w.teg.total()
    other = await _decide_settlement(w, ids, one, "approve")      # the escalation is not this settlement's
    assert getattr(other, "status_code", None) == 423, (other, w.teg.moves)
    assert w.teg.moves == []
    out = await _decide_settlement(w, ids, two, "approve")
    assert isinstance(out, dict) and out["status"] == "SLASHED", out
    assert w.teg.received(d) == [D(30)] and w.teg.total() == before
    assert await _scalar(w, "SELECT status FROM cross_registry_settlements WHERE id = :i", i=one) == \
        "PENDING_ADMIN_APPROVAL"


# =================================================================================== 6. a hold placed in trial
async def test_a_slash_on_an_account_held_only_in_trial_goes_on_in_the_gate_and_the_drain(wf, monkeypatch):
    w = wf
    ids = await _seed(w)
    d = ids.did
    await _money(w, d, liquid=100, locked=50, bond=20)
    trial = await _placed(w, ids, monkeypatch, "shadow")
    monkeypatch.setenv("FUNDS_HOLD_MODE", "enforce")
    aid = await _action(w, d, 120)
    counted = w.fh.counts().get("trialtest:would_wait", 0)
    async with w.maker() as s:
        gate = await w.fh.slash_gate(s, d, f"slash-{aid}", "trialtest")
    assert gate is not None and (gate.enforced, gate.waits) == (False, False), gate
    assert gate.hold_ids == [trial.teg_hold_id]
    assert w.fh.counts().get("trialtest:would_wait", 0) == counted + 1
    before = w.teg.total()
    out = await _drain(w, d, 120, f"slash-{aid}")
    assert out.waited is None, out.plan()
    assert [(m.source, m.moved) for m in out.moves] == [("bond", D(20)), ("stake", D(45)), ("liquid", D(55))]
    assert w.teg.total() == before
