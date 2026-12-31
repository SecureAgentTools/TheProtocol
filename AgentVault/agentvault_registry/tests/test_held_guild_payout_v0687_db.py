"""V0687 87-SP: an administrator ends a Guild order's payout that is held, on a REAL PostgreSQL through the route's own function.

  - `paid`: the order is settled, nothing more goes to the worker, and what the poster is still due goes back once;
  - `not_paid`: the units come back once from the account they were sent through, and not at all when they had come back already; the order can
    be split then;
  - an ending that a record contradicts is refused. Where none settles it, the administrator is told what may have carried the units, and
    nothing changes before they say that they have looked at the worker's account;
  - the first ending chosen is the only one, and it can be sent again; where nothing came back, both are open again;
  - nothing is changed while the ledger gives no whole answer, while a request may still be running, or while the order is not theirs yet;
  - their queue shows it with the endings that can still be chosen, beside what a ruling on the order can still give.

Each for both payouts an order can have: its verified work, and the share of a ruling. The ledger is the double of test_held_release_v0686_db.
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import asyncio
import functools
import json
import os
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from tests import test_contract_units_move_once_v0686_db as units  # noqa: E402
from tests.test_contract_split_remote_v0686_db import GATEWAY, Market, market  # noqa: E402,F401
from tests.test_contract_units_move_once_v0686_db import (AUTHOR, FEES, FULL, POSTER, REMOTE, TREASURY, _no, _order, _run, _sql, body_of,  # noqa: E402,F401
                                                          install, mk)
from tests.test_guild_split_v0687_db import ADMIN, OTHER_ADMIN, _disputed, _event, _later, _resolve, _round, _row, _status, _trail, board  # noqa: E402,F401
from tests.test_held_release_v0686_db import CONVERTED, DONE, LOCKED, UNKNOWN, Records, _converted, _exchange, _keeps, exchanges  # noqa: E402,F401
from tests.test_mirrored_contract_v0686_db import _agent, _request  # noqa: E402

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.background_tasks import guild_order_reaper, leader  # noqa: E402
from agentvault_registry.crud import crud_disputes  # noqa: E402
from agentvault_registry.routers import admin, guild  # noqa: E402
from agentvault_registry.services import admin_audit, admin_route_rule, dispute_queue, funds_hold, held_ending, held_payout  # noqa: E402
from agentvault_registry.services.idempotency import cache  # noqa: E402

PAID, NOT_PAID = "paid", "not_paid"
BOTH = {PAID, NOT_PAID}
DUE = {"settle": Decimal("97.5"), "dispute_payout": Decimal(60)}        # what each payout gives the worker, of the order's 100
STAGE = {"settle": "xf_stage", "dispute_payout": "xfd_stage"}           # the leg its units leave the escrow by
each = pytest.mark.parametrize("leg", DUE)
ROUTE = "7d2f7c3e-0c53-4a6b-9a55-0d8c0f6a9b11"       # of a transfer that became an exchange, as the end of a long answer names it
FAR = {"error": {"status_code": 409, "detail": f"{'the registry there did not take them, ' * 9}failed post-conversion; 8.25 BCU parked at @x (route_id={ROUTE})"}}


class Frame(Records, Market):
    """The ledger with its record of what left the accounts (`page` rows an answer), and the send route the market's worker calls."""
    page = 200

    def later(self, minutes) -> None:
        """This many minutes pass for its rows."""
        for row in (*self.rows, *self.debits, *self.spent):
            row["at"] = (datetime.fromisoformat(row["at"]) - timedelta(minutes=minutes)).isoformat()

    async def post(self, url, **kw):
        answer = await super().post(url, **kw)
        if str(url).endswith("/admin/forensics/outflows") and self.payer in {a["agent_id"] for a in body_of(kw)["accounts"]}:
            look = self.pauses.pop("look", None)
            if look is not None:      # the last thing the records are asked: its answer is on its way
                look.reached.set()
                await look.go.wait()
        return answer

    def left_accounts(self, url, body):
        answer = super().left_accounts(url, body)
        if answer.status_code != 200:
            return answer
        said = answer.json()
        for account in said["accounts"]:
            rows = sorted(account["rows"], key=lambda r: (datetime.fromisoformat(r["at"]), r["transaction_id"]))
            account.update(rows=rows[:self.page], truncated=account["truncated"] or len(rows) > self.page)
        return httpx.Response(200, request=answer.request, json=said)


@pytest.fixture
async def ledger(board, monkeypatch):
    _keeps(monkeypatch, {})
    return install(monkeypatch, Frame())


@pytest.fixture
def told(ledger, monkeypatch):
    """What the order's end tells others: the events it announces, and a stake's home."""
    said = SimpleNamespace(events=[], stakes=[])

    async def stake(db, bid, oid, worker, action):
        said.stakes.append((oid, worker, action))
        return True
    monkeypatch.setattr(guild, "_emit", lambda kind, oid, data, idempotency_key=None: said.events.append((kind, oid, data, idempotency_key))
                        if kind != "GuildOrderDisputed" else None)      # that one is the reaper's
    monkeypatch.setattr(guild, "_notify_home_stake", stake)
    return said


# ── an order whose payout stops ───────────────────────────────────────────────────────────────

async def _payable(mk, leg) -> str:
    """An order of 100 whose worker, with a stake at home, is to be paid now."""
    oid, _cid = await _order(mk, "submitted" if leg == "settle" else "disputed", remote=True)
    await _sql(mk, "UPDATE guild_work_orders SET fee_bps = 250 WHERE id = :o" if leg == "settle" else
                   "UPDATE guild_work_orders SET status = 'resolved', resolved_worker_amt = 60, resolved_poster_amt = 40 WHERE id = :o", o=oid)
    await _sql(mk, "INSERT INTO guild_bids (order_id, bidder_did, price, status, stake_amount, stake_escrow_ref, stake_status) "
                   "VALUES (:o, :w, 100, 'awarded', 10, 'remote:bid-1', 'held')", o=oid, w=REMOTE)
    return oid


def _pay(leg, through=None):
    """The poster pays: the verified work, or the ruling's share. `through`: the agent whose own transfer carries it on."""
    async def act(db, oid):
        poster = await _agent(db, POSTER)
        by = {"stage_agent": await _agent(db, through), "actor_did": through} if through else {}
        if leg == "settle":
            return await guild._verify(oid, guild.VerifyIn(accept=True), _request(), poster, db, **by)
        return await guild._dispute_payout(oid, _request(), poster, db, **by)
    return act


async def _pass(mk, ledger, oid, minutes) -> None:
    """This many minutes pass, for the order and for the ledger."""
    await _later(mk, oid, minutes)
    ledger.later(minutes)


async def _brought(mk, ledger, oid) -> str:
    """The reaper brings it before the administrators."""
    await _pass(mk, ledger, oid, 31)
    await _round(mk)
    assert await _status(mk, oid) == "disputed"
    return oid


async def _held(mk, ledger, leg, ends="lost", *, at="transfer", through=None) -> str:
    """A payout whose transfer (or the leg named) ended this way."""
    oid = await _payable(mk, leg)
    ledger.ends[at] = [ends]
    assert "held for admin review" in await _no(mk, _pay(leg, through), oid, code=502)
    return await _brought(mk, ledger, oid)


async def _cut_off(mk, ledger, leg, at) -> str:
    """The process goes away while this request is on its way: the claim stands, and nothing says how far it came."""
    oid = await _payable(mk, leg)
    sending = ledger.pause(at)
    act = asyncio.create_task(_run(mk, _pay(leg), oid))
    await asyncio.wait_for(sending.reached.wait(), 20)
    act.cancel()
    await asyncio.gather(act, return_exceptions=True)
    return await _brought(mk, ledger, oid)


# ── the administrator's act, and what is read after it ────────────────────────────────────────

async def _end(db, oid, ending, reason="read on both ledgers", who=ADMIN, checked=True):
    """They have looked at the worker's account, and say so."""
    return await guild.admin_end_held_payout(oid, guild.HeldPayoutIn(ending=ending, reason=reason, checked=checked),
                                             dev=await db.get(models.Developer, who), db=db)


_end_unlooked = functools.partial(_end, checked=False)      # the same act, without a word about the worker's account


async def _left(mk, oid) -> tuple:
    """The order as it stands, with its trail."""
    order = await _row(mk, "guild_work_orders", "id", oid)
    return order["status"], order["payout_transfer_id"], order["fee_charged"], await _trail(mk, oid)


async def _asked_to_look(mk, oid, ending) -> str:
    """The ending is refused for one reason: nobody said that they looked at the worker's account. What the administrator is told."""
    before = await _left(mk, oid)
    with pytest.raises(HTTPException) as e:
        await _run(mk, _end_unlooked, oid, ending)
    detail = e.value.detail
    assert e.value.status_code == 409 and isinstance(detail, dict) and detail["error"] == held_ending.UNCHECKED, detail
    assert "Look at the worker's account on its own registry" in detail["message"] and await _left(mk, oid) == before, "nothing has changed"
    return detail["message"]


async def _both_refused(mk, oid, *words) -> None:
    for ending in (PAID, NOT_PAID):
        said = await _no(mk, _end, oid, ending)
        assert all(w in said for w in words), said


def _moved(ledger, oid) -> dict:
    """By leg, what moved out of and into the order's escrow, and to whom."""
    got, begins = {}, f"ref:guildref:{oid}:"
    for row in ledger.rows:
        if str(row["attached_message"]).startswith(begins):
            leg = row["attached_message"][len(begins):].partition("|")[0].partition(":")[0]
            got.setdefault(leg, []).append((row["receiver"], Decimal(row["amount"])))
    return got


def _out(leg, holder=POSTER) -> dict:
    """The payout's units left the escrow."""
    return {STAGE[leg]: [(holder, DUE[leg])]}


def _back(leg, times=1) -> dict:
    """And came back this often."""
    return {f"{STAGE[leg]}_return": [(TREASURY, DUE[leg])] * times}


def _rest(leg) -> dict:
    """What an order still owes its poster once its worker is paid: the other part of a ruling."""
    return {"split_poster": [(POSTER, FULL - DUE[leg])]} if leg == "dispute_payout" else {}


async def _records(mk, oid) -> list:
    """The dispute records of the order: why each was filed, and how it stands."""
    async with mk() as db:
        rows = (await db.execute(text("SELECT reason, status, ruling, ruled_by FROM disputes WHERE guild_order_id = :o ORDER BY id"), {"o": oid})).all()
    return [tuple(r) for r in rows]


def _kept(monkeypatch, oid, leg, answer, *, payer=POSTER, **request) -> None:
    """This registry kept the answer of the payout's transfer."""
    caller, key = cache.agent_caller(payer), held_payout.KEYS[leg].format(oid)
    body = {"receiver_did": REMOTE, "amount": f"{DUE[leg]:.10f}", "message": None, "backend": None, **request}
    _keeps(monkeypatch, {cache._cache_key("teg.cross-registry-transfer", key, caller): json.dumps({"body_hash": cache._record_hash(caller, body), **answer})})



# 91-AR put the order's number on an order's payment to another registry, so the ledger's own row says what became of it. This
# file holds the payouts from before that, whose claims say nothing about a note: the records can be silent about them. The
# payouts with the note are at the end of this file.
CLAIM_NOTE = held_payout.claim_note


@pytest.fixture(autouse=True)
def before_the_note(monkeypatch):
    async def none(db, oid, leg):
        return {}
    monkeypatch.setattr(held_payout, "claim_note", none)

# ── the two endings ───────────────────────────────────────────────────────────────────────────

@each
async def test_a_payout_that_reached_the_worker_is_ended_as_paid(mk, ledger, told, monkeypatch, leg):
    oid, due = await _held(mk, ledger, leg), DUE[leg]
    _kept(monkeypatch, oid, leg, DONE)
    before = await _left(mk, oid)
    assert "can only be ended as paid" in await _no(mk, _end, oid, NOT_PAID)
    assert await _left(mk, oid) == before, "a refused ending writes nothing"
    said = await _run(mk, _end_unlooked, oid, PAID)
    assert (said["ok"], said["order_id"], said["status"], said["ending"], Decimal(said["amount"])) == (True, oid, "settled", PAID, due)
    assert "x-kept" in said["records"] and len(said["disputes_closed"]) == 1
    status, transfer, fee, trail = await _left(mk, oid)
    assert (status, transfer, fee) == ("settled", "x-kept", FULL - due if leg == "settle" else None)
    assert ledger.transfers == [(REMOTE, due)], "nothing more goes to the worker"
    assert _moved(ledger, oid) == {**_out(leg), **_rest(leg)}
    what = {"amount": f"{due:.10f}", "ending": PAID}
    ruled = {"resolution": "split_paid", "worker": what["amount"], "poster": f"{FULL - due:.10f}"} if leg == "dispute_payout" else {}
    assert trail[-2:] == [("held_payout_ending", "admin:3", {**what, "leg": leg, "reason": "read on both ledgers"}),
                          ("settled", "admin:3", {**what, "via": "held_payout", "payee": REMOTE, **ruled})], "what the records say is not for everyone"
    assert told.stakes == ([(oid, REMOTE, "release")] if leg == "settle" else []), "a ruling had decided about the stake"
    (kind, order, data, key), = told.events
    assert (kind, order, key, data["worker"]) == ("GuildOrderSettled", oid, f"guild-settled-{oid}", REMOTE)
    assert Decimal(data["payout" if leg == "settle" else "worker_amt"]) == due and Decimal(data["fee" if leg == "settle" else "poster_amt"]) == FULL - due
    assert (await _row(mk, "contracts", "origin_ref", oid))["status"] == "completed"
    assert await _records(mk, oid) == [("stuck_payout", "CLOSED", "DISMISSED", ADMIN)]
    await _both_refused(mk, oid, "is not held")


@each
async def test_a_payout_the_worker_never_got_comes_back_once_and_the_order_can_be_split(mk, ledger, told, leg):
    oid, due = await _held(mk, ledger, leg, "unanswered"), DUE[leg]
    assert "held for an administrator" in await _no(mk, _resolve(0.5), oid)
    assert (await _asked_to_look(mk, oid, NOT_PAID)).startswith("No record says whether the transfer went through. Look at")
    said = await _run(mk, _end, oid, NOT_PAID)
    assert (said["status"], said["ending"], Decimal(said["returned"])) == ("disputed", NOT_PAID, due)
    assert said["records"] == "No record says whether the transfer went through."
    assert _moved(ledger, oid) == {**_out(leg), **_back(leg)} and ledger.transfers == []
    status, transfer, _fee, trail = await _left(mk, oid)
    assert (status, transfer) == ("disputed", None)
    assert [(kind, by, data["ending"], data.get("checked")) for kind, by, data in trail[-2:]] == [
        ("held_payout_ending", "admin:3", NOT_PAID, True), ("stage_returned", "admin:3", NOT_PAID, None)]
    assert await _records(mk, oid) == [("stuck_payout", "OPEN", None, None)] and told.events == told.stakes == [], "its order is still disputed"
    await _both_refused(mk, oid, "is not held")
    await _run(mk, _resolve(0.5), oid)
    assert await _status(mk, oid) == "settled" and ledger.out(oid) - ledger.took(oid) == FULL, "the whole bounty is divided"
    assert ledger.paid(oid)[GATEWAY] == FULL / 2


async def test_where_the_posters_part_of_a_ruling_was_paid_the_worker_had_theirs(mk, ledger, told, leg="dispute_payout"):
    """It is only paid after the worker's. Its request ended before it could say so."""
    oid = await _payable(mk, leg)
    ledger.ends["split_poster"] = ["lost"]
    with pytest.raises(Exception):
        await _run(mk, _pay(leg), oid)
    await _brought(mk, ledger, oid)
    paid = "The poster's part of the ruling was paid, and that only follows the worker's."
    assert await _no(mk, _end, oid, NOT_PAID) == f"This payout can only be ended as paid. {paid}"
    assert (await _run(mk, _end_unlooked, oid, PAID))["records"] == paid
    assert await _status(mk, oid) == "settled" and ledger.transfers == [(REMOTE, DUE[leg])] and len(told.events) == 1
    assert _moved(ledger, oid) == {**_out(leg), **_rest(leg)}, "each part once"


@each
@pytest.mark.parametrize("ending", [PAID, NOT_PAID])
async def test_where_no_record_settles_it_the_administrators_word_counts(mk, ledger, told, leg, ending):
    """The transfer went through, and nothing but the poster's account shows it: it is named, with every other payment of that amount."""
    oid = await _held(mk, ledger, leg)
    (debit,) = ledger.debits
    said = await _asked_to_look(mk, oid, ending)
    assert f"sent the same amount in that time: {debit['transaction_id']} to {REMOTE} at 20" in said, said
    await _run(mk, _end, oid, ending)
    assert await _status(mk, oid) == ("settled" if ending == PAID else "disputed")
    assert _moved(ledger, oid) == {**_out(leg), **(_rest(leg) if ending == PAID else _back(leg))}
    assert (await _row(mk, "guild_work_orders", "id", oid))["payout_transfer_id"] is None, "that is their word, and not this transfer's record"


# ── units that are in the escrow already ──────────────────────────────────────────────────────

@each
async def test_units_that_had_come_back_are_not_taken_a_second_time(mk, ledger, leg):
    """The transfer provably failed and its units went back, and only the answer to that was lost."""
    oid = await _payable(mk, leg)
    ledger.ends.update({"transfer": ["failed"], f"{STAGE[leg]}_return": ["lost"]})
    with pytest.raises(httpx.ReadTimeout):
        await _run(mk, _pay(leg), oid)
    await _brought(mk, ledger, oid)
    ledger.forget()
    assert _moved(ledger, oid) == {**_out(leg), **_back(leg)}
    assert "The worker was not paid by this payout. Its units are back in the escrow. End it as not paid." == await _no(mk, _end, oid, PAID)
    said = await _run(mk, _end_unlooked, oid, NOT_PAID)
    assert _moved(ledger, oid) == {**_out(leg), **_back(leg)} and Decimal(said["returned"]) == DUE[leg]
    await _run(mk, _resolve(0), oid)
    assert ledger.out(oid) - ledger.took(oid) == FULL
    order = await _row(mk, "guild_work_orders", "id", oid)
    assert (order["resolved_worker_amt"], order["resolved_poster_amt"]) == ((0, FULL) if leg == "dispute_payout" else (None, None)), "what this split gave"


@each
async def test_units_whose_return_was_refused_come_back_without_a_look_at_the_worker(mk, ledger, monkeypatch, leg):
    """The transfer provably moved nothing, and nothing else may have carried them."""
    ledger.ends["transfer"] = ["failed"]
    oid = await _held(mk, ledger, leg, "refused", at=f"{STAGE[leg]}_return")
    assert "were not sent on to the worker. End it as not paid." in await _no(mk, _end, oid, PAID)
    ledger.spend("t-other", REMOTE, DUE[leg], minutes=30)
    assert "t-other" in await _asked_to_look(mk, oid, NOT_PAID), "a payment that may be this one is looked at first"
    ledger.spent.clear()
    with monkeypatch.context() as patch:
        _kept(patch, oid, leg, {})
        await _asked_to_look(mk, oid, NOT_PAID)      # a request under the transfer's key has begun and has no answer yet
    await _run(mk, _end_unlooked, oid, NOT_PAID)
    assert _moved(ledger, oid) == {**_out(leg), **_back(leg)}


@each
async def test_a_payout_that_was_cut_off_before_its_units_left_the_escrow(mk, ledger, leg):
    oid = await _cut_off(mk, ledger, leg, STAGE[leg])
    assert "were not sent on to the worker" in await _no(mk, _end, oid, PAID)
    said = await _run(mk, _end_unlooked, oid, NOT_PAID)
    assert Decimal(said["returned"]) == 0 and _moved(ledger, oid) == {}
    await _run(mk, _resolve(0.5), oid)
    assert ledger.out(oid) == FULL


@each
async def test_units_that_the_ledger_did_not_let_go_never_left_the_escrow(mk, ledger, leg):
    oid = await _cut_off(mk, ledger, leg, "transfer")
    ledger.rows[0]["status"] = "failed"
    said = await _run(mk, _end_unlooked, oid, NOT_PAID)
    assert "were not sent on to the worker" in said["records"] and Decimal(said["returned"]) == 0 and ledger.took(oid) == 0


@each
@pytest.mark.parametrize("ending", [PAID, NOT_PAID])
async def test_a_payout_that_was_cut_off_on_its_way_to_the_worker(mk, ledger, leg, ending):
    """No event says how much was given to whom: the ledger does."""
    oid = await _cut_off(mk, ledger, leg, "transfer")
    _record, held = await _queue(mk)
    assert (held["guild_order_id"], held["endings"], Decimal(held["at_stake"]["amount"])) == (oid, [PAID, NOT_PAID], DUE[leg])
    await _asked_to_look(mk, oid, ending)
    said = await _run(mk, _end, oid, ending)
    assert Decimal(said["amount" if ending == PAID else "returned"]) == DUE[leg]
    assert _moved(ledger, oid) == {**_out(leg), **(_rest(leg) if ending == PAID else _back(leg))}
    assert (await _row(mk, "guild_work_orders", "id", oid))["fee_charged"] == (FULL - DUE[leg] if (leg, ending) == ("settle", PAID) else None)


@each
async def test_a_payout_that_was_cut_off_while_its_units_came_back(mk, ledger, leg):
    ledger.ends["transfer"] = ["failed"]
    oid = await _cut_off(mk, ledger, leg, f"{STAGE[leg]}_return")
    name = ledger.rows[-1]["attached_message"].partition("|")[0].rpartition(":")[2]
    ledger.row(f"ref:guildref:{oid}:{STAGE[leg]}_return:{name}", "treasury_guild_escrow", POSTER, TREASURY, DUE[leg])
    assert "are back in the escrow" in await _no(mk, _end, oid, PAID)
    await _run(mk, _end_unlooked, oid, NOT_PAID)
    assert _moved(ledger, oid) == {**_out(leg), **_back(leg)}


# ── where the ledger keeps them ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("rest", [Decimal("7.5"), Decimal(0)], ids=["both", "fee-account"])
@each
async def test_units_are_found_whichever_of_the_escrows_accounts_they_left(mk, ledger, leg, rest):
    """The escrow pays from the fee account first, and what is missing there from the treasury."""
    oid = await _cut_off(mk, ledger, leg, "transfer")
    stage, = ledger.rows
    ledger.rows[:] = [{**stage, "transaction_id": "t-fees", "sender": FEES, "amount": str(DUE[leg] - rest),
                       "attached_message": stage["attached_message"].replace("treasury", "fee_collector")},
                      *([{**stage, "amount": str(rest)}] if rest else [])]
    await _run(mk, _end, oid, NOT_PAID)
    assert ledger.took(oid) == DUE[leg]


@each
async def test_the_stage_is_found_among_everything_else_that_left_the_escrow(mk, ledger, monkeypatch, leg):
    oid = await _cut_off(mk, ledger, leg, "transfer")
    for n in range(7):      # before it, and some at the same moment
        ledger.spend(f"t-{n}", AUTHOR, 1, minutes=31 + n // 3, sender=TREASURY)
    ledger.page = 3
    await _asked_to_look(mk, oid, NOT_PAID)
    monkeypatch.setattr(held_payout, "PAGES", 2)
    assert "could not be asked" in await _no(mk, _end, oid, NOT_PAID, code=503)
    ledger.page, held_payout.PAGES = 200, 1
    await _run(mk, _end, oid, NOT_PAID)
    assert ledger.took(oid) == DUE[leg]


async def test_of_two_attempts_the_last_one_is_ended(mk, ledger):
    """The first one's units came back, and the poster verified again at once."""
    oid = await _payable(mk, "settle")
    ledger.ends["transfer"] = ["failed", "unanswered"]
    assert "retry verify" in await _no(mk, _pay("settle"), oid, code=502)
    await _no(mk, _pay("settle"), oid, code=502)
    await _brought(mk, ledger, oid)
    assert _moved(ledger, oid) == {"xf_stage": _out("settle")["xf_stage"] * 2, **_back("settle")}
    await _run(mk, _end, oid, NOT_PAID)
    assert ledger.took(oid) == ledger.out(oid) == 2 * DUE["settle"]


@each
async def test_the_units_come_back_from_the_agent_they_were_sent_through(mk, ledger, leg):
    """An organization's order is paid through its agent, whose own transfer carries the units on."""
    ledger.payer = AUTHOR
    oid = await _held(mk, ledger, leg, "unanswered", through=AUTHOR)
    assert _moved(ledger, oid) == _out(leg, AUTHOR)
    ledger.ends[f"{STAGE[leg]}_return"] = ["refused"]
    assert f"did not come back from the account of {AUTHOR}" in await _no(mk, _end, oid, NOT_PAID)
    await _run(mk, _end, oid, NOT_PAID)
    back, = [r for r in ledger.rows if r["receiver"] == TREASURY]
    assert (back["sender"], Decimal(back["amount"])) == (AUTHOR, DUE[leg])


# ── what the records say ──────────────────────────────────────────────────────────────────────

@each
@pytest.mark.parametrize("answer, request_, allowed", [
    (DONE, {}, {PAID}), (CONVERTED, {}, {PAID}), (LOCKED, {}, BOTH), (UNKNOWN, {}, BOTH),
    (DONE, {"amount": "1"}, None), (DONE, {"message": "my own"}, None), (DONE, {"payer": AUTHOR}, None)])
async def test_the_kept_answer_counts_only_for_the_payouts_own_request(mk, ledger, monkeypatch, leg, answer, request_, allowed):
    """The poster can derive the key and use it for a transfer of its own."""
    oid = await _held(mk, ledger, leg, "unanswered")
    _kept(monkeypatch, oid, leg, answer, **request_)
    if allowed == {PAID}:
        assert "x-kept" in await _no(mk, _end, oid, NOT_PAID)
        await _run(mk, _end_unlooked, oid, PAID)
        assert (await _row(mk, "guild_work_orders", "id", oid))["payout_transfer_id"] == ("x-kept" if answer is DONE else None)
    else:      # an answer that settles nothing is named, and one to another request is not this payout's
        assert ("x-kept" in await _asked_to_look(mk, oid, NOT_PAID)) == (allowed == BOTH)
        await _run(mk, _end, oid, NOT_PAID)
        assert ledger.took(oid) == DUE[leg]


@each
async def test_a_transfer_that_is_noted_on_the_order_settles_it(mk, ledger, leg):
    """The note is enough: what the ledger would say is not asked."""
    oid = await _held(mk, ledger, leg)
    await _sql(mk, "UPDATE guild_work_orders SET payout_transfer_id = 'x-noted' WHERE id = :o", o=oid)
    ledger.out_readable = False
    assert "can only be ended as paid. Transfer x-noted is recorded for it." in await _no(mk, _end, oid, NOT_PAID)
    await _run(mk, _end_unlooked, oid, PAID)
    assert await _status(mk, oid) == "settled"


@each
@pytest.mark.parametrize("what, named", [({}, True), ({"message": "another message"}, False), ({"amount": 99}, False), ({"payer": AUTHOR}, False)])
async def test_an_exchange_that_may_have_carried_the_units_is_named(mk, ledger, exchanges, leg, what, named):
    """The payout's transfer says nothing about its order, so any exchange of that amount whose note names no message may be it."""
    oid = await _held(mk, ledger, leg, "unanswered")
    rid = await _set_aside(mk, oid, **{"message": "", "amount": DUE[leg], **what})
    said = await _asked_to_look(mk, oid, NOT_PAID)
    assert (rid in said) == named and "What an exchange converted" not in said, said


async def _set_aside(mk, oid, message, **what) -> str:
    """An exchange that this registry set aside a minute after the payout was claimed."""
    async with mk() as db:
        claimed = (await held_payout.read(db, oid)).since
    rid = await _exchange(mk, message, **what)
    await _sql(mk, "UPDATE fx_route_dead_letters SET created_at = :at", at=claimed + timedelta(minutes=1))
    return rid


@each
@pytest.mark.parametrize("what, named", [({}, True), ({"note": "released"}, True), ({"note": "delivered by hand", "status": "delivered"}, True),
                                         ({"receiver": AUTHOR}, False), ({"gave": 99}, False), ({"memo": "another message"}, False), ({"payer": AUTHOR}, False)])
async def test_units_that_an_exchange_converted_are_named_with_where_they_wait(mk, ledger, exchanges, leg, what, named):
    """What came out is another amount in another currency. The exchange's note says what was given for it, until somebody writes over the note."""
    oid, what = await _held(mk, ledger, leg, "unanswered"), dict(what)
    note = _converted(what.pop("memo", ""), f"{what.pop('gave', DUE[leg]):.10f}")
    rid = await _set_aside(mk, oid, "", **{**note, **what})
    said = await _asked_to_look(mk, oid, NOT_PAID)
    waits = ("What an exchange converted is delivered from the gateway of the payee's side and never returns to the payer. Until then the payee's account "
             "does not show it.")
    assert (rid in said, waits in said) == (named, named), said


@each
@pytest.mark.parametrize("kept, more", [(None, "What this registry may have kept of its answer cannot be read now."),
                                        ({}, "A request under the transfer's key was begun here, and no answer to it is kept.")], ids=["unread", "claimed"])
async def test_what_is_not_known_of_the_transfers_answer_is_said(mk, ledger, monkeypatch, leg, kept, more):
    """No record settles it, and one of them cannot be read now or is not finished."""
    oid = await _held(mk, ledger, leg, "unanswered")
    if kept is None:
        async def redis():
            return None
        monkeypatch.setattr(leader, "get_redis", redis)
    else:
        _kept(monkeypatch, oid, leg, kept)
    assert (await _asked_to_look(mk, oid, NOT_PAID)).startswith(f"No record says whether the transfer went through. {more} Look at")


@each
@pytest.mark.parametrize("answer, transfer", [(DONE, "x-kept"), (FAR, ROUTE), (LOCKED, None)])
async def test_what_is_known_of_a_payout_is_noted_when_it_comes_before_the_administrators(mk, ledger, monkeypatch, leg, answer, transfer):
    """The transfer's answer is kept for a day, and they may look at the order later."""
    oid = await _payable(mk, leg)
    ledger.ends["transfer"] = ["unanswered"]
    await _no(mk, _pay(leg), oid, code=502)
    with monkeypatch.context() as today:
        _kept(today, oid, leg, answer)
        await _brought(mk, ledger, oid)
    assert (await _row(mk, "guild_work_orders", "id", oid))["payout_transfer_id"] == transfer
    if transfer:
        assert await _no(mk, _end, oid, NOT_PAID) == f"This payout can only be ended as paid. Transfer {transfer} is recorded for it."
    else:
        assert (await _asked_to_look(mk, oid, NOT_PAID)).startswith("No record says whether the transfer went through. Look at")


@each
async def test_records_that_cannot_be_read_keep_no_order_from_the_administrators(mk, ledger, monkeypatch, leg):
    told = []
    monkeypatch.setattr(guild_order_reaper.logger, "warning", lambda line, *said, **_kw: told.append(line % said))
    oids = [await _payable(mk, leg) for _ in range(2)]
    for oid in oids:
        ledger.ends["transfer"] = ["unanswered"]
        await _no(mk, _pay(leg), oid, code=502)
        await _later(mk, oid, 31)
    ledger.later(31)
    ledger.out_readable = False
    await _round(mk)
    assert [await _status(mk, oid) for oid in oids] == ["disputed"] * 2
    assert sum("what is known of its payout could not be read now" in line for line in told) == 2
    assert not any("re-drive failed" in line for line in told), told
    ledger.out_readable = True
    for oid in oids:
        await _asked_to_look(mk, oid, PAID)


# ── nothing changes without a whole answer ────────────────────────────────────────────────────

@each
async def test_nothing_changes_while_the_ledger_gives_no_whole_answer(mk, ledger, monkeypatch, leg):
    oid = await _held(mk, ledger, leg)
    before, rows = (await _left(mk, oid), _moved(ledger, oid)), list(ledger.rows)

    async def unread(why) -> None:
        for ending in (PAID, NOT_PAID):
            said = await _no(mk, _end, oid, ending, code=503)
            assert "could not be asked what it holds for this payout, so nothing was changed" in said, why
        assert (await _left(mk, oid), _moved(ledger, oid)) == before, why
    ledger.readable = False
    await unread("it does not answer")
    ledger.readable, ledger.out_readable = True, False
    await unread("it does not say what left its accounts")
    ledger.out_readable = True
    with monkeypatch.context() as patch:
        patch.setattr(units, "FEES", None)
        await unread("it does not name the account it pays from too")
    ledger.rows.clear()
    before = (before[0], {})
    await unread("an event says that units left, and it shows none")
    ledger.rows.extend(rows)
    await _asked_to_look(mk, oid, PAID)


async def test_nothing_changes_before_the_order_is_the_administrators(mk, ledger):
    """The payout stopped a moment ago, and the registry may still end it by itself."""
    for leg in DUE:
        oid = await _payable(mk, leg)
        ledger.ends["transfer"] = ["unanswered"]
        await _no(mk, _pay(leg), oid, code=502)
        for minutes in (0, 20):
            await _pass(mk, ledger, oid, minutes)
            await _both_refused(mk, oid, "is not before the administrators yet", "30 minutes after its last step")
        await _brought(mk, ledger, oid)
        await _asked_to_look(mk, oid, PAID)


async def test_only_a_held_payout_can_be_ended(mk, ledger):
    assert await _no(mk, _end, "gwo_none", PAID, code=404) == "Order not found"
    for status in ("awarded", "submitted", "settled"):
        await _both_refused(mk, (await _order(mk, status, remote=True))[0], "is not held")
    await _both_refused(mk, await _disputed(mk, "there"), "is not held")
    split = await _disputed(mk, "there")      # a split that stopped is finished by its own act
    ledger.ends["split_worker_xfge"] = ["unanswered"]
    await _no(mk, _resolve(0.5), split, code=502)
    await _pass(mk, ledger, split, 31)
    await _both_refused(mk, split, "is not held")
    closed = await _held(mk, ledger, "settle")      # by hand, and its events do not say so
    await _sql(mk, "UPDATE guild_work_orders SET status = 'cancelled' WHERE id = :o", o=closed)
    await _both_refused(mk, closed, "is not held")
    assert ledger.took(split) == ledger.took(closed) == 0


# ── the first ending chosen is the only one ───────────────────────────────────────────────────

@each
@pytest.mark.parametrize("ends", ["lost", "unanswered", "broken"])
async def test_a_return_without_an_answer_is_finished_by_the_same_ending(mk, ledger, leg, ends):
    oid = await _held(mk, ledger, leg, "unanswered")
    ledger.ends[f"{STAGE[leg]}_return"] = [ends]
    said = await _no(mk, _end, oid, NOT_PAID, code=502)
    assert "Whether the units came back from the poster's account is not known" in said and "Send the same ending again in 5 minutes" in said, said
    await _both_refused(mk, oid, "may still be running")
    await _pass(mk, ledger, oid, 6)
    ledger.forget()
    await _round(mk)
    assert (await _left(mk, oid))[3][-1][0] == "held_payout_ending", "nobody else finishes it"
    assert "is being ended as not paid: only that ending may follow" in await _no(mk, _end, oid, PAID)
    assert "held for an administrator" in await _no(mk, _resolve(0.5), oid)
    await _run(mk, functools.partial(_end_unlooked, who=OTHER_ADMIN), oid, NOT_PAID)      # it was chosen after a look, and is only finished
    assert _moved(ledger, oid) == {**_out(leg), **_back(leg)} and await _status(mk, oid) == "disputed", "they came back once"


@each
@pytest.mark.parametrize("ending", [PAID, NOT_PAID])
async def test_when_the_account_no_longer_holds_the_units_nothing_changes(mk, ledger, leg, ending):
    oid = await _held(mk, ledger, leg, "unanswered")
    ledger.ends[f"{STAGE[leg]}_return"] = ["refused"]
    said = await _no(mk, _end, oid, NOT_PAID)
    assert "Nothing changed: the units did not come back from the poster's account" in said and "either ending can be chosen" in said, said
    assert (await _left(mk, oid))[3][-1] == ("held_ending_failed", "admin:3", {"ending": NOT_PAID, "amount": f"{DUE[leg]:.10f}", "leg": leg})
    assert await _status(mk, oid) == "disputed" and ledger.took(oid) == 0
    await _asked_to_look(mk, oid, ending)
    await _run(mk, _end, oid, ending)      # either ending, at once
    assert _moved(ledger, oid) == {**_out(leg), **(_rest(leg) if ending == PAID else _back(leg))}


@each
async def test_units_that_provably_stayed_come_back_once_the_account_holds_them_again(mk, ledger, leg):
    """The transfer moved nothing, and the poster has spent what the escrow gave it to send on."""
    ledger.ends["transfer"] = ["failed"]
    oid = await _held(mk, ledger, leg, "refused", at=f"{STAGE[leg]}_return")
    for _ in range(2):
        ledger.ends[f"{STAGE[leg]}_return"] = ["refused"]
        said = await _no(mk, _end_unlooked, oid, NOT_PAID)
        assert "can be ended as not paid once the units can be taken back from the poster's account" in said and "either ending" not in said, said
        assert "was not paid" in await _no(mk, _end, oid, PAID)
    await _run(mk, _end_unlooked, oid, NOT_PAID)
    assert _moved(ledger, oid) == {**_out(leg), **_back(leg)}


@pytest.mark.parametrize("ends", ["lost", "unsent", "broken"])
async def test_an_ending_as_paid_that_stopped_at_the_posters_part_is_finished(mk, ledger, told, ends):
    oid = await _held(mk, ledger, "dispute_payout")
    ledger.ends["split_poster"] = [ends]
    said = await _no(mk, _end, oid, PAID, code=502)
    assert "is being ended as paid, but what else the order's escrow owes is not confirmed" in said and "Send the same ending again in 5 minutes" in said, said
    assert await _status(mk, oid) == "disputed" and told.events == []
    await _both_refused(mk, oid, "may still be running")
    await _pass(mk, ledger, oid, 6)
    ledger.forget()
    assert "is being ended as paid: only that ending may follow" in await _no(mk, _end, oid, NOT_PAID)
    await _run(mk, _end_unlooked, oid, PAID)
    assert _moved(ledger, oid) == {**_out("dispute_payout"), **_rest("dispute_payout")} and await _status(mk, oid) == "settled" and len(told.events) == 1


@each
@pytest.mark.parametrize("ending", [PAID, NOT_PAID])
@pytest.mark.parametrize("worker, way, poster", [(50, "split_worker_xfge", 50), (60, "split_worker_xfge", 40), (60, "split_worker", 40), (0, None, 100),
                                                 (0, None, 30)])
async def test_a_split_that_was_begun_beside_a_held_payout_is_said_and_stands(mk, ledger, leg, ending, worker, way, poster):
    """It says nothing about the payout's own units, and what it gave the poster is not given a second time."""
    oid, ruled = await _held(mk, ledger, leg, "unanswered"), leg == "dispute_payout"
    split = {part: [(to, Decimal(got))] for part, to, got in ((way, GATEWAY if way == "split_worker_xfge" else REMOTE, worker),
                                                              ("split_poster", POSTER, poster)) if got}
    for part, ((to, got),) in split.items():
        ledger.row(f"ref:guildref:{oid}:{part}|via:treasury", "reward_fund_guild_settle", TREASURY, to, got)
    beside = f"A split of the order was begun beside this payout: the ledger shows {worker} for the worker and {poster} for the poster."
    assert f"{beside} Look at the worker's account" in await _asked_to_look(mk, oid, ending)
    said = await _run(mk, _end, oid, ending)
    other = ending == PAID and ruled and poster != 40
    assert said["records"] == f"No record says whether the transfer went through. {beside}" + (
        f" The poster's part is {poster}, where 40 was due: the ledger showed it as paid, and nothing was added." if other else "")
    assert _moved(ledger, oid) == {**_out(leg), **split, **(_back(leg) if ending == NOT_PAID else {})}
    assert await _status(mk, oid) == ("settled" if ending == PAID else "disputed")
    if ending == PAID and ruled:
        assert Decimal((await _trail(mk, oid))[-1][2]["poster"]) == poster


async def test_a_stake_that_the_escrow_of_this_registry_holds_is_given_back_once(mk, ledger):
    oid = await _held(mk, ledger, "settle")
    await _sql(mk, "UPDATE guild_bids SET stake_escrow_ref = 'guildref:x:stake' WHERE order_id = :o", o=oid)
    ledger.ends[f"stake_release:{REMOTE[-12:]}"] = ["lost"]
    await _no(mk, _end, oid, PAID, code=502)
    assert (await _row(mk, "guild_bids", "order_id", oid))["stake_status"] == "held" and await _status(mk, oid) == "disputed"
    await _pass(mk, ledger, oid, 6)
    ledger.forget()
    await _run(mk, _end, oid, PAID)
    assert _moved(ledger, oid) == {**_out("settle"), "stake_release": [(REMOTE, Decimal(10))]}
    assert (await _row(mk, "guild_bids", "order_id", oid))["stake_status"] == "released" and await _status(mk, oid) == "settled"


# ── two at once ───────────────────────────────────────────────────────────────────────────────

@each
@pytest.mark.parametrize("return_ends, said", [("ok", "is not held"), ("lost", "may still be running"), ("refused", "changed while its records were read")])
async def test_of_two_endings_at_once_one_is_made(mk, ledger, leg, return_ends, said):
    oid = await _held(mk, ledger, leg, "unanswered")
    ledger.ends[f"{STAGE[leg]}_return"] = [return_ends]
    looking = ledger.pause("look")
    first = asyncio.create_task(_run(mk, _end, oid, PAID))
    await asyncio.wait_for(looking.reached.wait(), 20)
    if return_ends == "ok":
        await _run(mk, _end, oid, NOT_PAID)
    else:
        await _no(mk, _end, oid, NOT_PAID, code=502 if return_ends == "lost" else 409)
    looking.go.set()
    with pytest.raises(HTTPException) as e:
        await asyncio.wait_for(first, 20)
    assert e.value.status_code == 409 and said in e.value.detail, e.value.detail
    assert [p["ending"] for kind, _by, p in await _trail(mk, oid) if kind == "held_payout_ending"] == [NOT_PAID]


@each
async def test_of_two_endings_written_in_one_moment_one_is_made(mk, ledger, monkeypatch, leg):
    """Both have asked the records. One holds the order's row while it writes what it chose, and the other waits for the row."""
    oid = await _held(mk, ledger, leg, "unanswered")
    look, note = held_payout.Payout.look_up, held_payout.Payout.note
    looked, goes_on, writes, written = (asyncio.Event() for _ in range(4))

    async def look_up(self, payout):
        found = await look(self, payout)
        if not looked.is_set():
            looked.set()
            await goes_on.wait()
        return found

    async def writing(self, event, payout, actor, said):
        if actor == "admin:3" and event == held_payout.ENDING:
            writes.set()
            await written.wait()
        return await note(self, event, payout, actor, said)
    monkeypatch.setattr(held_payout.Payout, "look_up", look_up)
    monkeypatch.setattr(held_payout.Payout, "note", writing)
    other = asyncio.create_task(_run(mk, functools.partial(_end, who=OTHER_ADMIN), oid, NOT_PAID))
    await asyncio.wait_for(looked.wait(), 20)
    one = asyncio.create_task(_run(mk, _end, oid, PAID))
    await asyncio.wait_for(writes.wait(), 20)
    goes_on.set()
    await _waits_for_a_row(mk, other)
    written.set()
    assert (await asyncio.wait_for(one, 20))["status"] == "settled"
    with pytest.raises(HTTPException) as e:
        await asyncio.wait_for(other, 20)
    assert e.value.status_code == 409 and ("is being ended as paid" in e.value.detail or "is not held" in e.value.detail), e.value.detail
    assert [(by, p["ending"]) for kind, by, p in await _trail(mk, oid) if kind == "held_payout_ending"] == [("admin:3", PAID)]
    assert ledger.took(oid) == 0


async def _waits_for_a_row(mk, request) -> None:
    """Until this request waits for a row that another one has locked. One that does not wait ends."""
    for _ in range(400):
        async with mk() as db:
            waiting = (await db.execute(text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'"))).scalar()
        if waiting or request.done():
            return
        await asyncio.sleep(0.05)
    raise AssertionError("it neither waits for a row nor ends")


@each
async def test_a_late_answer_does_not_end_an_order_that_was_split_in_the_meantime(mk, ledger, leg):
    """The first call waits for the ledger so long that the same ending, sent again, is done before it."""
    oid = await _held(mk, ledger, leg, "unanswered")
    back = ledger.pause(f"{STAGE[leg]}_return")
    slow = asyncio.create_task(_run(mk, _end, oid, NOT_PAID))
    await asyncio.wait_for(back.reached.wait(), 20)
    await _pass(mk, ledger, oid, 6)
    await _run(mk, _end, oid, NOT_PAID)
    await _run(mk, _resolve(0), oid)
    before = await _left(mk, oid)
    back.go.set()
    with pytest.raises(HTTPException) as e:
        await asyncio.wait_for(slow, 20)
    assert e.value.status_code == 409 and "has ended in the meantime" in e.value.detail, e.value.detail
    assert await _left(mk, oid) == before and ledger.took(oid) == DUE[leg]


@pytest.mark.parametrize("later", [False, True], ids=["came-back", "another-is-held"])
async def test_a_late_ending_as_paid_does_not_settle_an_order_whose_units_came_back(mk, ledger, later):
    """What the poster is due waits for the ledger while another hand ends the payout: the order is asked again before it is settled. A
    payout that is held by then is another one."""
    oid = await _held(mk, ledger, "dispute_payout")
    rest = ledger.pause("split_poster")
    slow = asyncio.create_task(_run(mk, _end, oid, PAID))
    await asyncio.wait_for(rest.reached.wait(), 20)
    await _event(mk, oid, "stage_returned", "admin:4")
    if later:
        await _event(mk, oid, "resolving", POSTER, '{"via": "dispute_payout"}')
        await _event(mk, oid, held_payout.RETAINED, POSTER, json.dumps({"leg": "dispute_payout", "amount": "60", "stage_agent": POSTER, "outcome_unknown": True}))
    rest.go.set()
    with pytest.raises(HTTPException) as e:
        await asyncio.wait_for(slow, 20)
    assert e.value.status_code == 409 and "has ended in the meantime" in e.value.detail and await _status(mk, oid) == "disputed"


# ── the order's dispute records, the hold, and who may do it ──────────────────────────────────

@each
async def test_a_record_that_a_party_filed_waits_for_its_ruling(mk, ledger, leg):
    oid = await _held(mk, ledger, leg)
    async with mk() as db:
        db.add(models.Dispute(status="OPEN", complainant_did=POSTER, defendant_did=REMOTE, evidence=[], guild_order_id=oid, reason="rejected_by_poster",
                              filed_by="party"))
        await db.commit()
    await _run(mk, _end, oid, PAID)
    assert await _records(mk, oid) == [("stuck_payout", "CLOSED", "DISMISSED", ADMIN), ("rejected_by_poster", "OPEN", None, None)]


@each
@pytest.mark.parametrize("ending", [PAID, NOT_PAID])
async def test_no_hold_on_funds_is_waited_for(mk, ledger, monkeypatch, leg, ending):
    """The worker has its units or they go back to the escrow, and the rest is the poster's own."""
    async def gate(*a, **kw):
        raise AssertionError("nobody else is paid")
    oid = await _held(mk, ledger, leg)
    monkeypatch.setattr(funds_hold, "payout_gate", gate)
    await _run(mk, _end, oid, ending)


def test_it_takes_the_right_that_the_queue_takes():
    flags = {r.name: admin_route_rule._flags(r.dependant, set()) for r in (*guild.router.routes, *admin.router.routes)}
    assert flags["admin_end_held_payout"] == flags["dispute_queue"] == {"enforcement"}


async def test_the_administrator_says_why_and_the_audit_record_keeps_it(mk, ledger, monkeypatch):
    noted = []

    async def note(db, **kw):
        noted.append(kw)
    monkeypatch.setattr(admin_audit, "log_admin_action", note)
    oid = await _held(mk, ledger, "settle")
    for bad in ({"ending": "both", "reason": "read it"}, {"ending": PAID, "reason": "  a  "}, {"ending": PAID, "reason": "x" * 301}, {"ending": PAID}):
        with pytest.raises(ValidationError):
            guild.HeldPayoutIn(**bad)
    assert noted == []
    await _run(mk, _end, oid, NOT_PAID, "  the worker has nothing  ")
    (entry,) = noted
    assert (entry["action"], entry["actor_id"], entry["target_type"], entry["target_id"]) == ("guild.held_payout.end", "3", "guild_order", oid)
    assert {k: entry["details"][k] for k in ("reason", "ending", "checked")} == {"reason": "the worker has nothing", "ending": NOT_PAID, "checked": True}
    assert "sent the same amount" in entry["details"]["records"]
    monkeypatch.setenv("GUILD_ENABLED", "false")
    await _both_refused(mk, oid, "is not held")      # asked and answered: what an order holds is ended with the board switched off too


# ── the administrators' queue ─────────────────────────────────────────────────────────────────

async def _queue(mk) -> list:
    async with mk() as db:
        return (await dispute_queue.queue(db))["items"]


def _stakes(items) -> list:
    """What waits, by kind, and what is at stake in it."""
    return [(i["kind"], Decimal(i["at_stake"]["amount"])) for i in items]


@each
@pytest.mark.parametrize("ending", [PAID, NOT_PAID])
async def test_the_queue_shows_a_held_payout_with_the_endings_that_can_be_chosen(mk, ledger, leg, ending):
    oid = await _held(mk, ledger, leg, "lost" if ending == PAID else "unanswered")
    async with mk() as db:
        q = await dispute_queue.queue(db)
    assert q["counts"] == {"dispute": 1, "guild": 0, "contract": 0, "held": 1} and q["total"] == 2
    record, held = q["items"]
    assert (held["id"], held["guild_order_id"], held["endings"], held["reason_text"]) == (oid, oid, [PAID, NOT_PAID], dispute_queue.GUILD_WAITS[("payout", None)])
    assert (held["title"], held["complainant_did"], held["defendant_did"], held["at_stake"]["currency"]) == (
        record["title"], POSTER, REMOTE, record["at_stake"]["currency"])
    assert record["reason"] == "stuck_payout" and _stakes([record, held]) == [("dispute", FULL - DUE[leg]), ("held", DUE[leg])], "a ruling divides the rest"
    await _run(mk, _end, oid, ending)
    assert _stakes(await _queue(mk)) == ([] if ending == PAID else [("dispute", FULL)]), "what came back can be divided again"


@each
@pytest.mark.parametrize("chosen, endings", [(PAID, [PAID]), (NOT_PAID, [NOT_PAID]), ("return", []), ("replay", [])])
async def test_the_queue_offers_only_the_ending_that_was_chosen(mk, ledger, leg, chosen, endings):
    oid = await _held(mk, ledger, leg)
    await _event(mk, oid, "held_payout_ending", AUTHOR, json.dumps({"ending": chosen}))
    _record, held = await _queue(mk)
    assert (held["endings"], held["reason_text"]) == (endings, dispute_queue.GUILD_WAITS[("payout", chosen)])
    await _pass(mk, ledger, oid, 6)
    _record, held = await _queue(mk)
    assert held["endings"] == (endings or [PAID, NOT_PAID]), "what the agent began binds nobody once its request has ended"


def test_every_wait_the_queue_shows_has_its_sentence():
    assert set(dispute_queue.GUILD_WAITS) == {("split", True), ("split", False), ("split", "network"), ("payout", None), ("treaty", None),
                                              *(("payout", e) for e in held_ending.HOW)}


async def test_a_payout_that_stops_after_the_ruling_is_listed_by_its_own_record_and_the_next_ruling_closes_it(mk, ledger):
    oid = await _payable(mk, "dispute_payout")
    async with mk() as db:
        ruled = models.Dispute(status="CLOSED", ruling="DISMISSED", complainant_did=POSTER, defendant_did=REMOTE, evidence=[], guild_order_id=oid,
                               reason="rejected_by_poster", filed_by="party")
        db.add(ruled)
        await db.flush()
        await db.execute(text("UPDATE guild_work_orders SET dispute_id = :d WHERE id = :o"), {"d": str(ruled.id), "o": oid})
        await db.commit()
    ledger.ends["transfer"] = ["unanswered"]
    await _no(mk, _pay("dispute_payout"), oid, code=502)
    assert await _queue(mk) == [], "not before the order is the administrators'"
    await _brought(mk, ledger, oid)
    record, held = await _queue(mk)
    assert (record["kind"], record["guild_order_id"], held["kind"]) == ("dispute", oid, "held") and record["id"] > ruled.id
    async with mk() as db:
        with pytest.raises(dispute_queue.QueueRefused, match=f"has an open dispute record .#{record['id']}."):
            await dispute_queue.file_record(db, "guild", oid)
    await _run(mk, _end, oid, NOT_PAID)
    await _run(mk, _resolve(0.6), oid)
    assert await _records(mk, oid) == [("rejected_by_poster", "CLOSED", "DISMISSED", None), ("stuck_payout", "CLOSED", "DISMISSED", ADMIN)]


async def test_an_order_whose_record_could_not_be_filed_gets_one_that_says_why_it_is_here_now(mk, ledger, monkeypatch):
    async def down(*a, **kw):
        raise RuntimeError("no record today")
    oid = await _payable(mk, "dispute_payout")
    await _event(mk, oid, "disputed", POSTER)       # its poster rejected the work, and that was ruled
    with monkeypatch.context() as at:
        at.setattr(crud_disputes, "create_dispute", down)
        ledger.ends["transfer"] = ["lost"]
        await _no(mk, _pay("dispute_payout"), oid, code=502)
        await _brought(mk, ledger, oid)
    assert _stakes(await _queue(mk)) == [("guild", FULL - DUE["dispute_payout"]), ("held", DUE["dispute_payout"])]
    async with mk() as db:
        rid = await dispute_queue.file_record(db, "guild", oid)
    record = await _row(mk, "disputes", "id", rid)
    assert (record["reason"], record["filed_by"], record["guild_order_id"]) == ("stuck_payout", "system", oid)
    assert [i["kind"] for i in await _queue(mk)] == ["dispute", "held"]


# ── with the order's note ─────────────────────────────────────────────────

@each
async def test_the_ledgers_own_row_says_what_became_of_a_noted_payout(mk, ledger, monkeypatch, leg):
    """Nothing kept under the key, no number noted on the order: the row under the note settles it, and the payout is not sent again."""
    monkeypatch.setattr(held_payout, "claim_note", CLAIM_NOTE)
    oid = await _held(mk, ledger, leg)
    said = await _no(mk, _end, oid, NOT_PAID)
    assert "can only be ended as paid" in said and "is recorded for it" in said, said

