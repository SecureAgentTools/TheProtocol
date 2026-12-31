"""V0686 86-DS: an administrator ends a release that is held, on a REAL PostgreSQL through the route's own function.

  - `paid`: the milestone is released, nothing more goes to the provider, and what others are still due goes out once;
  - `not_paid`: the units come back from the client's account once, and the milestone can be released again;
  - an ending that a record contradicts is refused: the ledger's own transfer, an exchange that was set aside, the answer this registry kept;
  - where no record settles it, the administrator is told what may have carried the units, and nothing changes before they say that they
    have looked at the provider's account;
  - the first ending chosen is the only one, and it can be sent again; where nothing came back, both are open again;
  - nothing is changed while the ledger cannot be read, while a request may still be running, or while another ending is being made;
  - the administrators' queue shows what is held and what has not ended by itself within the hour.

The ledger is the double of test_contract_units_move_once_v0686_db with its record of the client's transfers. Skipped unless ORGS_TEST_DB
names a throwaway database it may WIPE.
"""
from __future__ import annotations

import asyncio
import functools
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from tests.test_contract_units_move_once_v0686_db import (FEES, TREASURY, Ledger, _events, _later, _no, _offer, _run, _sql, _sweep, body_of,  # noqa: E402,F401
                                                          install)
from tests.test_mirrored_contract_v0686_db import (AUTHOR, FULL, POSTER, REMOTE, THERE, WORKER, _contract, _order, _rows, _state, mk,  # noqa: E402,F401
                                                   older_approve, relayed_cancel, v2_release, v2_resolve_by_admin)

from sqlalchemy import text  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.background_tasks import leader  # noqa: E402
from agentvault_registry.routers import admin, contracts_v2 as v2, teg_integration as ti  # noqa: E402
from agentvault_registry.services import (admin_audit, admin_route_rule, contract_settlement as cs, dispute_queue, funds_hold,  # noqa: E402
                                          fx_held_close, held_release)
from agentvault_registry.services.idempotency import cache  # noqa: E402

PAID, NOT_PAID = "paid", "not_paid"
BOTH = {PAID, NOT_PAID}


class Records(Ledger):
    """The ledger with its record of the client's two-phase transfers (their state, a debit for one that was completed, and how far the two
    commits got), and with what else left the client's account."""

    def __init__(self):
        super().__init__()
        self.sent, self.debits, self.all_sent = [], [], True      # all_sent: an answer about transfers leaves none out
        self.spent, self.all_out, self.out_readable = [], True, True      # all_out: nor does one about what left an account
        self.payer = POSTER      # whose transfers the cross-registry route makes

    def record(self, status, message, *, minutes=0, sender=POSTER, receiver=REMOTE, amount=FULL, debited=None, decided=None, confirmed=None,
               told=True) -> str:
        """A transfer that began this many minutes ago. `decided`: somebody was told to commit it; `confirmed`: both ledgers said that they
        did; `told`: whether the ledger says either (an older one does not)."""
        at, tid = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat(), f"x-{uuid.uuid4().hex[:8]}"
        far = {"commit_decided": status in ("committed", "completed") if decided is None else decided,
               "confirmed": status == "completed" if confirmed is None else confirmed}
        self.sent.append({"transfer_id": tid, "sender": sender, "receiver": receiver, "receiver_registry": THERE, "amount": str(amount), "status": status,
                          "memo": message, "initiated_at": at, "completed_at": at if status == "completed" else None, "window": 0, **(far if told else {})})
        if debited or (debited is None and status == "completed"):
            self.debits.append({"transaction_id": tid, "sender": sender, "receiver": receiver, "amount": str(amount), "fee": "0", "status": "completed",
                                "type": "cross_teg_send", "attached_message": message, "at": at})
        return tid

    def spend(self, tid, receiver, amount=FULL, *, minutes=0, sender=POSTER, status="completed") -> None:
        """Another payment out of an account, this many minutes ago."""
        self.spent.append({"transaction_id": tid, "sender": sender, "receiver": receiver, "amount": str(amount), "fee": "0", "status": status,
                           "type": "transfer", "attached_message": None, "at": (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()})

    async def post(self, url, **kw):
        body, made = body_of(kw), len(self.transfers)
        if str(url).endswith("/admin/forensics/outflows"):
            return self.left_accounts(url, body)
        if str(url).endswith("/admin/forensics/rows"):
            said = self.transfers_sent(url, body["sent_with_memo"][0]) if body.get("sent_with_memo") and self.readable else await super().post(url, **kw)
            reading = self.pauses.pop("read", None)
            if reading is not None:      # its answer is on its way
                reading.reached.set()
                await reading.go.wait()
            return said
        try:
            return await super().post(url, **kw)
        finally:
            if len(self.transfers) > made:
                self.record("completed", body.get("message"), amount=Decimal(body["amount"]), sender=self.payer)

    def transfers_sent(self, url, asked):
        since, until = datetime.fromisoformat(asked["since"]), datetime.fromisoformat(asked["until"])
        sent = [t for t in self.sent if t["sender"] == asked["sender"] and t["memo"] in asked["memos"]
                and since <= datetime.fromisoformat(t["initiated_at"]) <= until]
        ids = {t["transfer_id"] for t in sent}
        return httpx.Response(200, request=httpx.Request("POST", str(url)), json={
            "rows": [r for r in self.debits if r["transaction_id"] in ids], "missing_ids": [], "fee_collector": FEES, "sent": sent,
            "sent_truncated": not self.all_sent})

    def left_accounts(self, url, body):
        request = httpx.Request("POST", str(url))
        if not (self.readable and self.out_readable):
            return httpx.Response(503, request=request, json={"detail": "busy"})
        return httpx.Response(200, request=request, json={"limit": body["limit"], "accounts": [{
            **a, "truncated": not self.all_out, "rows": [
                r for r in (*self.rows, *self.debits, *self.spent) if r["sender"] == a["agent_id"] != r["receiver"]
                and datetime.fromisoformat(a["since"]) <= datetime.fromisoformat(r["at"]) <= datetime.fromisoformat(a["until"])]}
            for a in body["accounts"]]})


def _keeps(monkeypatch, kept: dict) -> None:
    """What this registry keeps under the keys of its transfers: a record as JSON, by its name in the store."""
    class Redis:
        async def get(self, name):
            return kept.get(name)

    async def redis():
        return Redis()
    monkeypatch.setattr(leader, "get_redis", redis)


@pytest.fixture
def ledger(monkeypatch):
    _keeps(monkeypatch, {})
    return install(monkeypatch, Records())


# ── small helpers ─────────────────────────────────────────────────────────────────────────────

async def _end(db, cid, ending, reason="read on both ledgers", seq=1, who=3, checked=True):
    """The administrator's act. They have looked at the provider's account, and say so."""
    return await v2.admin_end_held_release(cid, seq, v2.HeldReleaseIn(ending=ending, reason=reason, checked=checked),
                                           dev=await db.get(models.Developer, who), db=db)


_end_unlooked = functools.partial(_end, checked=False)      # the same act, without a word about the provider's account


async def _asked_to_look(mk, cid, ending) -> str:
    """The ending is refused for one reason: nobody said that they looked at the provider's account. What the administrator is told."""
    before = await _rows(mk, cid)
    with pytest.raises(v2.HTTPException) as e:
        await _run(mk, _end_unlooked, cid, ending)
    detail = e.value.detail
    assert e.value.status_code == 409 and isinstance(detail, dict) and detail["error"] == held_release.UNCHECKED, detail
    assert "Look at the provider's account on its own registry" in detail["message"] and await _rows(mk, cid) == before, "nothing has changed"
    return detail["message"]


async def _held(mk, ledger, ends="unanswered", *, leg="transfer", origin="direct") -> str:
    """A release to another registry that stopped this way and is held, a few minutes later."""
    cid = await _contract(mk, remote=True, origin=origin)
    ledger.ends[leg] = [ends]
    assert "held for admin review" in await _no(mk, v2_release, cid, code=502)
    await _later(mk, cid, 6)
    return cid


async def _cut_off(mk, ledger, leg) -> str:
    """The process goes away while this request is on its way: the claim stands, and nothing says how far it came."""
    cid = await _contract(mk, remote=True)
    sending = ledger.pause(leg)
    act = asyncio.create_task(_run(mk, v2_release, cid))
    await asyncio.wait_for(sending.reached.wait(), 20)
    act.cancel()
    await asyncio.gather(act, return_exceptions=True)
    await _later(mk, cid, 31)
    return cid


async def _names(mk, cid) -> cs.SentOn:
    """What the contract's last release named its moves."""
    claim = [p["claim"] for e, p in await _events(mk, cid) if e == "releasing"][-1]
    return cs.sent_on(cid, 1, claim)


async def _both_refused(mk, cid, *words) -> None:
    for ending in (PAID, NOT_PAID):
        said = await _no(mk, _end, cid, ending)
        assert all(w in said for w in words), said


async def _tie(mk, cid):
    return (await _rows(mk, cid))["milestones"][0]["payout_transfer_id"]


# ── the two endings ───────────────────────────────────────────────────────────────────────────

async def test_a_release_whose_transfer_went_through_can_only_be_ended_as_paid(mk, ledger):
    cid = await _held(mk, ledger, "lost")
    before = await _rows(mk, cid)
    assert "can only be ended as paid" in await _no(mk, _end, cid, NOT_PAID)
    assert await _rows(mk, cid) == before, "a refused ending writes nothing"
    said = await _run(mk, _end_unlooked, cid, PAID)
    tid = ledger.sent[0]["transfer_id"]
    assert (said["status"], said["completed"], said["ending"]) == ("released", True, PAID) and tid in said["records"]
    assert await _state(mk, cid) == ("completed", "released") and await _tie(mk, cid) == tid
    assert ledger.out(cid) == FULL and ledger.took(cid) == 0 and ledger.transfers == [(REMOTE, FULL)], "nothing more moved"
    events = await _events(mk, cid)
    assert [e for e, _p in events] == ["releasing", "release_failed", "release_ending", "milestone_released"]
    assert {k: events[2][1][k] for k in ("ending", "reason", "claim")} == {"ending": PAID, "reason": "read on both ledgers", "claim": events[0][1]["claim"]}
    assert events[3][1]["driver"] == "admin:3" and events[3][1]["settled"] == ["m1:settle"]
    for ending in (PAID, NOT_PAID):
        assert "is not held" in await _no(mk, _end, cid, ending)


@pytest.mark.parametrize("status", ["failed", "compensated"])
async def test_a_release_whose_transfer_ended_without_a_debit_can_only_be_ended_as_not_paid(mk, ledger, status):
    cid = await _held(mk, ledger, "broken")
    ledger.record(status, (await _names(mk, cid)).message, minutes=5)
    assert "End it as not paid" in await _no(mk, _end, cid, PAID)
    said = await _run(mk, _end_unlooked, cid, NOT_PAID)
    assert said["status"] == "submitted" and Decimal(said["returned"]) == FULL
    assert await _state(mk, cid) == ("in_progress", "submitted") and ledger.took(cid) == ledger.out(cid) == FULL
    assert [e for e, _p in await _events(mk, cid)][2:] == ["release_ending", "milestone_reopened"]
    await _run(mk, v2_release, cid)
    assert await _state(mk, cid) == ("completed", "released")
    assert ledger.out(cid) - ledger.took(cid) == FULL and ledger.transfers == [(REMOTE, FULL)], "the second release paid the provider once"


@pytest.mark.parametrize("ending", [PAID, NOT_PAID])
async def test_where_no_record_knows_the_administrators_word_counts(mk, ledger, ending):
    """They are told so first, and nothing changes until they say that they have looked."""
    cid = await _held(mk, ledger)
    assert (await _asked_to_look(mk, cid, ending)).startswith("No record says whether the transfer went through. Look at")
    said = await _run(mk, _end, cid, ending)
    assert said["records"] == "No record says whether the transfer went through."
    assert [p["checked"] for e, p in await _events(mk, cid) if e == "release_ending"] == [True]
    if ending == PAID:
        assert await _state(mk, cid) == ("completed", "released") and ledger.took(cid) == 0 and await _tie(mk, cid) is None
    else:
        assert await _state(mk, cid) == ("in_progress", "submitted") and ledger.took(cid) == FULL
        await _run(mk, relayed_cancel, cid)      # and the contract can be ended again
        assert ledger.paid(cid) == {POSTER: FULL * 2} and await _state(mk, cid) == ("cancelled", "cancelled")
    assert ledger.transfers == []


@pytest.mark.parametrize("leg, ends, staged", [("m1:xf_stage", "unanswered", 0), ("m1:xf_stage", "lost", FULL)])
async def test_a_release_whose_units_were_never_sent_on_was_not_paid(mk, ledger, leg, ends, staged):
    """Whether its units had left the escrow was not known: the ledger says it now, and they come back if they had."""
    cid = await _held(mk, ledger, ends, leg=leg)
    assert "were not sent on" in await _no(mk, _end, cid, PAID)
    await _run(mk, _end, cid, NOT_PAID)
    assert ledger.took(cid) == ledger.out(cid) == staged and await _state(mk, cid) == ("in_progress", "submitted")


async def test_a_transfer_that_provably_failed_was_not_paid(mk, ledger):
    """Only the return of its units was not confirmed."""
    cid = await _contract(mk, remote=True)
    ledger.ends.update({"transfer": ["failed"], "m1:xf_stage_return": ["lost"]})
    assert "held for admin review" in await _no(mk, v2_release, cid, code=502)
    await _later(mk, cid, 6)
    ledger.forget()
    assert "were not sent on" in await _no(mk, _end, cid, PAID)
    await _run(mk, _end, cid, NOT_PAID)
    assert ledger.took(cid) == FULL and await _state(mk, cid) == ("in_progress", "submitted"), "they were back already: nothing is taken twice"


@pytest.mark.parametrize("leg, staged", [("m1:xf_stage", 0), ("transfer", FULL)])
async def test_a_release_that_was_cut_off_can_be_ended_as_not_paid(mk, ledger, leg, staged):
    cid = await _cut_off(mk, ledger, leg)
    assert [e for e, _p in await _events(mk, cid)] == ["releasing"] and ledger.out(cid) == staged
    if not staged:
        assert "were not sent on" in await _no(mk, _end, cid, PAID)
    await _run(mk, _end, cid, NOT_PAID)
    assert ledger.took(cid) == staged and await _state(mk, cid) == ("in_progress", "submitted")
    await _run(mk, older_approve, cid)
    assert ledger.transfers == [(REMOTE, FULL)] and ledger.out(cid) - ledger.took(cid) == FULL and await _state(mk, cid) == ("completed", "released")


async def test_a_release_that_was_cut_off_after_its_units_came_back_was_not_paid(mk, ledger):
    """Its transfer failed, and the process went away while the units were on their way back. They arrived."""
    ledger.ends["transfer"] = ["failed"]
    cid = await _cut_off(mk, ledger, "m1:xf_stage_return")
    ledger.row(f"ref:{(await _names(mk, cid)).back}", "treasury_contract_escrow", POSTER, TREASURY, FULL)
    assert "are back in the escrow" in await _no(mk, _end, cid, PAID)
    await _run(mk, _end, cid, NOT_PAID)
    assert ledger.took(cid) == FULL and await _state(mk, cid) == ("in_progress", "submitted"), "nothing is taken twice"


@pytest.mark.parametrize("known", [True, False])
async def test_a_release_that_was_cut_off_can_be_ended_as_paid(mk, ledger, known):
    cid = await _cut_off(mk, ledger, "transfer")
    if known:
        tid = ledger.record("completed", (await _names(mk, cid)).message, minutes=30)
        assert "can only be ended as paid" in await _no(mk, _end, cid, NOT_PAID)
    await _run(mk, _end, cid, PAID)
    assert await _state(mk, cid) == ("completed", "released") and ledger.out(cid) == FULL and await _tie(mk, cid) == (tid if known else None)


# ── what the ledger's record says ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("status, age, record, allowed", [
    ("completed", 2, {}, {PAID}), ("failed", 2, {}, {NOT_PAID}), ("compensated", 2, {}, {NOT_PAID}),
    ("initiated", 2, {}, set()), ("committed", 2, {}, set()), ("initiated", 59, {}, set()), ("initiated", 61, {}, BOTH), ("committed", 61, {}, BOTH),
    # the two ledgers commit side by side: one of them may have done it alone
    ("completed", 2, {"confirmed": False}, BOTH), ("failed", 2, {"decided": True}, BOTH), ("compensated", 2, {"decided": True}, BOTH),
    ("failed", 2, {"debited": True}, BOTH), ("committed", 2, {"debited": True}, BOTH),
    # a ledger of an earlier release does not say how far it got
    ("completed", 2, {"told": False}, BOTH), ("failed", 2, {"told": False}, BOTH)])
@pytest.mark.parametrize("ending", [PAID, NOT_PAID])
async def test_an_ending_the_transfers_record_contradicts_is_refused(mk, ledger, ending, status, age, record, allowed):
    cid = await _held(mk, ledger)
    await _later(mk, cid, 60)
    tid = ledger.record(status, (await _names(mk, cid)).message, minutes=age, **record)
    if ending in allowed:
        if allowed == BOTH:
            assert (await _asked_to_look(mk, cid, ending)).count(tid) == 1
        await _run(mk, _end if allowed == BOTH else _end_unlooked, cid, ending)
        assert (await _state(mk, cid))[1] == ("released" if ending == PAID else "submitted")
        assert ledger.took(cid) == (0 if ending == PAID else FULL)
    else:
        said = await _no(mk, _end, cid, ending)
        assert ("cannot be ended yet" in said) == (not allowed), said
        assert (await _state(mk, cid))[1] == "releasing" and ledger.took(cid) == 0 and len(await _events(mk, cid)) == 2


async def test_of_two_transfers_the_one_both_ledgers_confirmed_decides(mk, ledger):
    cid = await _held(mk, ledger)
    message = (await _names(mk, cid)).message
    ledger.record("completed", message, minutes=3, confirmed=False)
    tid = ledger.record("completed", message, minutes=2)
    assert tid in await _no(mk, _end, cid, NOT_PAID)
    await _run(mk, _end_unlooked, cid, PAID)
    assert await _tie(mk, cid) == tid


async def test_a_debit_that_is_not_confirmed_is_not_noted_as_the_payout(mk, ledger):
    """The administrator found the units with the provider: that is their word, and not this transfer's record."""
    cid = await _held(mk, ledger)
    ledger.record("completed", (await _names(mk, cid)).message, minutes=2, confirmed=False)
    await _run(mk, _end, cid, PAID)
    assert await _state(mk, cid) == ("completed", "released") and await _tie(mk, cid) is None


@pytest.mark.parametrize("other", [{"receiver": WORKER}, {"amount": 99}, {"sender": AUTHOR}])
async def test_a_transfer_of_an_agents_own_that_carries_the_message_says_nothing(mk, ledger, other):
    """Anyone may write any text on a transfer of their own. One of the client's with the same amount is named, as any payment of it is."""
    cid = await _held(mk, ledger)
    tid = ledger.record("completed", (await _names(mk, cid)).message, minutes=2, **other)
    said = await _run(mk, _end, cid, NOT_PAID)
    assert said["records"].startswith("No record says whether the transfer went through.") and ledger.took(cid) == FULL
    assert (f"{tid} to {WORKER}" in said["records"]) == ("receiver" in other) == (tid in said["records"]), said["records"]


async def test_what_else_left_the_clients_account_with_the_same_amount_is_named(mk, ledger):
    """An exchange that went through and the first step of a longer route carry nothing of the payout on the ledger."""
    cid = await _held(mk, ledger)
    ledger.spend("t-lock", "@fx_reserve", minutes=4)
    for tid, what in (("t-less", {"amount": 99}), ("t-open", {"status": "pending"}), ("t-his", {"sender": AUTHOR}), ("t-long-ago", {"minutes": 60 * 24})):
        ledger.spend(tid, WORKER, **what)
    ledger.spend("t-escrow", TREASURY)
    said = await _asked_to_look(mk, cid, NOT_PAID)
    assert "sent the same amount in that time: t-lock to @fx_reserve at 20" in said and said.count("t-") == 1, said
    for n in range(4):
        ledger.spend(f"t-more-{n}", WORKER, minutes=3)
    assert " and 2 more." in await _asked_to_look(mk, cid, NOT_PAID)
    ledger.spent, ledger.all_out = [], False
    assert "sent more in that time than one answer carries" in await _asked_to_look(mk, cid, NOT_PAID)
    ledger.out_readable = False
    assert "could not be asked" in await _no(mk, _end, cid, NOT_PAID, code=503)
    assert len(await _events(mk, cid)) == 2 and ledger.took(cid) == 0


async def test_a_list_of_transfers_that_leaves_some_out_decides_nothing(mk, ledger):
    """The transfer it shows ended without a debit; the payout's own may be among those it left out."""
    cid = await _held(mk, ledger)
    ledger.record("failed", (await _names(mk, cid)).message, minutes=2)
    assert "was not paid" in await _no(mk, _end, cid, PAID)
    ledger.all_sent = False
    assert "more transfers with this message" in await _asked_to_look(mk, cid, PAID)
    said = await _run(mk, _end, cid, PAID)
    assert "more transfers with this message" in said["records"] and await _state(mk, cid) == ("completed", "released")


async def test_the_transfer_is_known_by_what_the_escrow_gave_out(mk, ledger):
    """A share that would be computed otherwise today changes nothing about the transfer that was made."""
    cid = await _cut_off(mk, ledger, "transfer")
    ledger.record("completed", (await _names(mk, cid)).message, minutes=30)
    await _sql(mk, "UPDATE contracts SET fee_bps = 200 WHERE id = :c", c=cid)
    assert "can only be ended as paid" in await _no(mk, _end, cid, NOT_PAID)


async def test_nothing_changes_while_the_ledger_cannot_be_read(mk, ledger):
    cid = await _held(mk, ledger)
    before, ledger.readable = await _rows(mk, cid), False
    for ending in (PAID, NOT_PAID):
        assert "could not be asked" in await _no(mk, _end, cid, ending, code=503)
    assert await _rows(mk, cid) == before and ledger.took(cid) == 0


# ── an exchange into the provider's currency ──────────────────────────────────────────────────

@pytest.fixture
async def exchanges(mk):
    """The exchanges this registry set aside: one row a route, as migration 0085 has it."""
    await _sql(mk, "CREATE UNIQUE INDEX IF NOT EXISTS ux_fx_route_dead_letters_route_id ON fx_route_dead_letters (route_id)")
    yield
    await _sql(mk, "DELETE FROM fx_route_dead_letters")


async def _exchange(mk, message, *, phase="swap_unknown", note=None, amount=100, status="pending", receiver=REMOTE, currency="ECU", payer=POSTER) -> str:
    """The client's transfer became an exchange that this registry set aside: its outcome could not be learned, or its units were not delivered."""
    rid = uuid.uuid4().hex
    async with mk() as db:
        db.add(models.FxRouteDeadLetter(
            route_id=rid, origin_did=payer, receiver_did=receiver, amount=Decimal(amount), currency=currency, parked_at_did="@fx_router", phase=phase,
            status=status, swap_stage="credit", dest_teg_id="there-teg", last_error=note or f"the credit's outcome is not known; swap {rid}: x; memo {message}"[:480]))
        await db.commit()
    return rid


def _converted(message, amount="100.0000000000") -> dict:
    """Its units were converted, and the far side could not deliver them."""
    return {"phase": "post_conversion_remote", "amount": "8.25", "currency": "BCU",
            "note": f"converted from {amount} ECU and not delivered by registry-there; memo {message}"}


def _legs(lock, credit, refund):
    def leg(name, answer, store):
        return {"key": name, "teg": {"answer": answer, "why": "down"}, "store": {"answer": store}}
    return {name: leg(name, answer, "recorded" if answer == "moved" else "none")
            for name, answer in (("lock", lock), ("credit", credit), ("refund", refund))}


@pytest.mark.parametrize("legs, allowed", [
    (("moved", "moved", "not_run"), {PAID}), (("moved", "not_run", "moved"), {NOT_PAID}), (("not_run", "not_run", "not_run"), {NOT_PAID}),
    (("moved", "not_run", "not_run"), set()), (("moved", "unreadable", "not_run"), BOTH)])
@pytest.mark.parametrize("ending", [PAID, NOT_PAID])
async def test_an_ending_a_held_exchange_contradicts_is_refused(mk, ledger, exchanges, monkeypatch, ending, legs, allowed):
    cid = await _held(mk, ledger)
    rid = await _exchange(mk, (await _names(mk, cid)).message)

    async def read(row, placed):
        assert row.route_id == rid and placed["stage"] == "credit"
        return _legs(*legs)
    monkeypatch.setattr(fx_held_close, "read_legs", read)
    if ending in allowed:
        if allowed == BOTH:
            assert rid in await _asked_to_look(mk, cid, ending)
        assert rid in (await _run(mk, _end if allowed == BOTH else _end_unlooked, cid, ending))["records"]
        assert await _tie(mk, cid) == (rid if legs[1] == "moved" else None)
    else:
        said = await _no(mk, _end, cid, ending)
        assert rid in said and ("cannot be ended yet" in said) == (not allowed), said


async def test_units_that_were_converted_and_wait_for_their_delivery_can_only_be_ended_as_paid(mk, ledger, exchanges):
    """They are delivered from the gateway of the provider's side and never return to the client."""
    cid = await _held(mk, ledger)
    rid = await _exchange(mk, "", **_converted((await _names(mk, cid)).message))
    said = await _no(mk, _end, cid, NOT_PAID)
    assert "can only be ended as paid" in said and rid in said and "8.25 BCU" in said and "never return to the payer" in said, said
    await _run(mk, _end_unlooked, cid, PAID)
    assert await _state(mk, cid) == ("completed", "released") and await _tie(mk, cid) == rid and ledger.took(cid) == 0


async def test_the_route_that_could_not_deliver_writes_the_note_that_is_read_here(mk, ledger, exchanges, monkeypatch):
    cid = await _held(mk, ledger)
    names, amount = await _names(mk, cid), [p["amount"] for e, p in await _events(mk, cid) if e == "release_failed"][0]

    async def peer(db, registry):
        return SimpleNamespace(base_url="https://there.example")

    async def nothing(*a, **kw):
        return None

    async def no_failures(*a, **kw):
        return 0

    async def converts(**kw):
        return SimpleNamespace(status="completed", credited_amount="8.25", transfer_id="swap-1")

    async def refuses(*a, **kw):          # 91-SR: silence parks nothing any more; an answer that refuses does
        return {"status": "error", "http_status": 409, "detail": "no such receiver here", "open": False}
    for name, stub in (("_fx_route_enabled", lambda: True), ("_fx_route_local_router_did", lambda: "did:theprotocol:router-here"), ("_fx_route_find_active_peer", peer),
                       ("_fx_route_gateway_for_currency", lambda ccy: {"router_did": "did:theprotocol:router-there", "registry_id": "registry-there", "teg_id": "teg-there"}),
                       ("_partner_gateway_why", lambda registry, row: None), ("_fx_egress_breaker_state", no_failures), ("_fx_egress_breaker_record", no_failures),
                       ("_fx_route_gd_ledger_refusal", nothing), ("_fx_cross_currency_swap", converts), ("_fx_route_delegate", refuses),
                       ("_emit_fx_route_event", lambda *a, **kw: None)):
        monkeypatch.setattr(ti, name, stub)
    sent = ti.CrossRegistryTransferRequest(receiver_did=REMOTE, amount=amount, message=names.message)
    async with mk() as db:
        with pytest.raises(v2.HTTPException) as e:
            await ti._fx_route_origin_reserve(db, SimpleNamespace(did=POSTER, spiffe_id="", mtls_enabled=False), sent, dest_ccy="BCU")
    assert e.value.status_code == 409 and "failed post-conversion" in e.value.detail, e.value.detail
    assert "never return to the payer" in await _no(mk, _end, cid, NOT_PAID)
    await _run(mk, _end_unlooked, cid, PAID)
    assert await _tie(mk, cid) in e.value.detail


@pytest.mark.parametrize("legs, answer", [(("moved", "moved", "not_run"), "can only be ended as paid"), (("moved", "not_run", "not_run"), "cannot be ended yet")])
async def test_a_record_of_units_that_left_outweighs_one_of_units_that_stayed(mk, ledger, exchanges, monkeypatch, legs, answer):
    """The ledger ended one transfer with this message without a debit, and an exchange that carries it took the units."""
    cid = await _held(mk, ledger)
    message = (await _names(mk, cid)).message
    ledger.record("failed", message, minutes=2)
    await _exchange(mk, message)

    async def read(row, placed):
        return _legs(*legs)
    monkeypatch.setattr(fx_held_close, "read_legs", read)
    assert answer in await _no(mk, _end, cid, NOT_PAID)
    assert (await _state(mk, cid))[1] == "releasing" and ledger.took(cid) == 0


OF_A_ROUTE = "the credit's outcome is not known; swap x; memo fxroute:7c1e:fxcore"      # the exchange inside a longer route names the route


@pytest.mark.parametrize("what, named", [
    ({"message": "another message"}, False), ({"amount": 99}, False), ({"receiver": AUTHOR}, False), ({"payer": AUTHOR}, False),
    ({"note": "the credit's outcome is not known; " + "x" * 600}, True), ({"phase": "pre_conversion"}, True),
    ({"note": "closed by admin:3: read on both ledgers"}, True), ({"note": OF_A_ROUTE, "receiver": "@router-there"}, True),
    ({"note": OF_A_ROUTE, "receiver": "@router-there", "amount": 99}, False),
    # converted units: the note says what was given for them, until somebody delivers them or writes over it
    (_converted("another message"), False), ({**_converted("MESSAGE"), "receiver": AUTHOR}, False), (_converted("MESSAGE", "99"), False),
    ({**_converted("MESSAGE"), "note": "delivered by hand; memo MESSAGE"}, True), ({**_converted("MESSAGE"), "note": "released", "status": "delivered"}, True),
    ({**_converted("MESSAGE"), "note": "released", "receiver": AUTHOR}, False)])
async def test_an_exchange_that_may_be_anothers_is_named_and_decides_nothing(mk, ledger, exchanges, monkeypatch, what, named):
    async def never(*a, **kw):
        raise AssertionError("its legs are not read")
    monkeypatch.setattr(fx_held_close, "read_legs", never)
    cid = await _held(mk, ledger)
    message = (await _names(mk, cid)).message
    what = {**what, **({"note": what["note"].replace("MESSAGE", message)[:480]} if "note" in what else {})}
    rid = await _exchange(mk, what.pop("message", message), **what)
    assert (rid in await _asked_to_look(mk, cid, NOT_PAID)) == named
    said = await _run(mk, _end, cid, NOT_PAID)
    assert (rid in said["records"]) == named, said["records"]


async def test_more_exchanges_than_are_read_are_said_to_be_there(mk, ledger, exchanges, monkeypatch):
    from agentvault_registry.services import transfer_records
    monkeypatch.setattr(transfer_records, "EXCHANGES_READ", 2)
    cid = await _held(mk, ledger)
    for _ in range(2):
        await _exchange(mk, "another message")
    assert "than are read here" not in await _asked_to_look(mk, cid, NOT_PAID)
    await _exchange(mk, "another message")
    assert "were set aside then than are read here" in await _asked_to_look(mk, cid, NOT_PAID)


def test_a_note_that_was_cut_off_inside_the_message_names_nobody():
    from agentvault_registry.services.transfer_records import NOTE_LENGTH, _converted_from, _names as names
    message = "ctrref:ctr_1:m1:xf:7"
    assert _converted_from(_converted(message, "2.5")["note"]) == Decimal("2.5")
    assert _converted_from("x; memo " + message) is None and _converted_from("converted from two ECU") is None
    assert names(f"x; memo {message}", message) is True and names("x; memo other", message) is False and names("x", message) is None
    note = ("y" * (NOTE_LENGTH - 15) + f"; memo {message}")[:NOTE_LENGTH]
    assert names(note, message) is None, "the start of it may be this one's"
    assert names(note, "other") is False and names(note[1:], message) is False, "a whole note says what it names"


# ── the answer this registry kept ─────────────────────────────────────────────────────────────

DONE, LOCKED = {"response": {"status": "completed", "transfer_id": "x-kept"}}, {"response": {"status": "locked", "transfer_id": "x-kept"}}
CONVERTED = {"error": {"status_code": 409, "detail": "FX route egress to registry-there failed post-conversion; 8.25 BCU parked at @x (route_id=x-kept)"}}
UNKNOWN = {"error": {"status_code": 502, "detail": "the credit's outcome is not known (outcome not known): x-kept."}}
OBJECT = {"error": {"status_code": 423, "detail": {"code": "funds_hold_waits", "message": "x-kept"}}}


@pytest.mark.parametrize("answer, request_, allowed", [
    (DONE, {}, {PAID}), (CONVERTED, {}, {PAID}), (LOCKED, {}, BOTH), (UNKNOWN, {}, BOTH), (OBJECT, {}, BOTH),
    (DONE, {"amount": "1"}, None), (CONVERTED, {"amount": "1"}, None), (DONE, {"message": "my own"}, None)])
async def test_the_kept_answer_counts_only_for_the_release_own_request(mk, ledger, monkeypatch, answer, request_, allowed):
    """The client can derive the key and use it for a transfer of its own."""
    cid = await _held(mk, ledger)
    names, amount = await _names(mk, cid), [p["amount"] for e, p in await _events(mk, cid) if e == "release_failed"][0]
    caller = cache.agent_caller(POSTER)
    body = {"receiver_did": REMOTE, "amount": amount, "message": names.message, "backend": None, **request_}
    _keeps(monkeypatch, {cache._cache_key("teg.cross-registry-transfer", names.key, caller):
                         json.dumps({"body_hash": cache._record_hash(caller, body), **answer})})
    if allowed == {PAID}:
        assert "x-kept" in await _no(mk, _end, cid, NOT_PAID)
        await _run(mk, _end_unlooked, cid, PAID)
        assert await _tie(mk, cid) == ("x-kept" if answer is DONE else None)
    else:      # an answer that settles nothing is named, and one to another request is not this release's
        assert ("x-kept" in await _asked_to_look(mk, cid, NOT_PAID)) == (allowed == BOTH)
        await _run(mk, _end, cid, NOT_PAID)
        assert ledger.took(cid) == FULL


# ── the first ending chosen is the only one ───────────────────────────────────────────────────

@pytest.mark.parametrize("ends", ["lost", "unanswered", "broken"])
async def test_a_return_without_an_answer_is_finished_by_the_same_ending(mk, ledger, ends):
    cid = await _held(mk, ledger)
    ledger.ends["m1:xf_stage_return"] = [ends]
    assert "Send the same ending again" in await _no(mk, _end, cid, NOT_PAID, code=502)
    await _both_refused(mk, cid, "may still be running")
    await _later(mk, cid, 6)
    ledger.forget()
    await _sweep(mk)
    assert await _state(mk, cid) == ("in_progress", "releasing"), "nobody else finishes it"
    assert "is being ended as not paid" in await _no(mk, _end, cid, PAID)
    await _run(mk, _end_unlooked, cid, NOT_PAID)      # it was chosen after a look, and is only finished
    assert ledger.took(cid) == FULL and await _state(mk, cid) == ("in_progress", "submitted"), "they came back once"


@pytest.mark.parametrize("ending", [PAID, NOT_PAID])
async def test_when_the_client_no_longer_has_the_units_nothing_changes(mk, ledger, ending):
    cid = await _held(mk, ledger)
    ledger.ends["m1:xf_stage_return"] = ["refused"]
    said = await _no(mk, _end, cid, NOT_PAID)
    assert "Nothing changed" in said and "Insufficient balance" in said and "either ending can be chosen" in said, said
    assert await _state(mk, cid) == ("in_progress", "releasing") and ledger.took(cid) == 0
    await _asked_to_look(mk, cid, ending)
    await _run(mk, _end, cid, ending)      # either ending, at once
    assert (await _state(mk, cid))[1] == ("released" if ending == PAID else "submitted") and ledger.took(cid) == (0 if ending == PAID else FULL)


async def test_units_that_provably_stayed_come_back_once_the_client_holds_them_again(mk, ledger):
    """The transfer moved nothing, and the client has spent what the escrow gave it to send on."""
    cid = await _held(mk, ledger, "broken")
    ledger.record("failed", (await _names(mk, cid)).message, minutes=5)
    for _ in range(2):
        ledger.ends["m1:xf_stage_return"] = ["refused"]
        said = await _no(mk, _end_unlooked, cid, NOT_PAID)
        assert "can be ended as not paid once the units can be taken back from the client's account" in said and "either ending" not in said, said
        assert "was not paid" in await _no(mk, _end, cid, PAID)
    await _run(mk, _end_unlooked, cid, NOT_PAID)
    assert ledger.took(cid) == FULL and await _state(mk, cid) == ("in_progress", "submitted")


async def test_a_late_answer_does_not_open_a_milestone_that_was_released_again(mk, ledger):
    """The first call waits for the ledger so long that the same ending, sent again, is done before it, and the client releases anew."""
    cid = await _held(mk, ledger)
    back = ledger.pause("m1:xf_stage_return")
    slow = asyncio.create_task(_run(mk, _end, cid, NOT_PAID))
    await asyncio.wait_for(back.reached.wait(), 20)
    await _later(mk, cid, 6)
    await _run(mk, _end, cid, NOT_PAID)
    ledger.ends["transfer"] = ["unanswered"]
    await _no(mk, v2_release, cid, code=502)
    back.go.set()
    with pytest.raises(v2.HTTPException) as e:
        await asyncio.wait_for(slow, 20)
    assert e.value.status_code == 409 and "has ended in the meantime" in e.value.detail, e.value.detail
    assert await _state(mk, cid) == ("in_progress", "releasing"), "the second release is still held"
    assert ledger.took(cid) == FULL and ledger.out(cid) == 2 * FULL


async def test_an_ending_waits_until_the_release_last_request_has_ended(mk, ledger):
    cid = await _contract(mk, remote=True)
    ledger.ends["transfer"] = ["unanswered"]
    await _no(mk, v2_release, cid, code=502)
    await _both_refused(mk, cid, "may still be running")
    await _later(mk, cid, 4)
    await _both_refused(mk, cid, "may still be running")
    await _later(mk, cid, 2)
    await _run(mk, _end, cid, NOT_PAID)


@pytest.mark.parametrize("return_ends, said", [("ok", "is not held"), ("lost", "may still be running"), ("refused", "changed while its records were read")])
async def test_of_two_endings_at_once_one_is_made(mk, ledger, return_ends, said):
    cid = await _held(mk, ledger)
    ledger.ends["m1:xf_stage_return"] = [return_ends]
    reading = ledger.pause("read")
    first = asyncio.create_task(_run(mk, _end, cid, PAID))
    await asyncio.wait_for(reading.reached.wait(), 20)
    if return_ends == "ok":
        await _run(mk, _end, cid, NOT_PAID)
    else:
        await _no(mk, _end, cid, NOT_PAID, code=502 if return_ends == "lost" else 409)
    reading.go.set()
    with pytest.raises(v2.HTTPException) as e:
        await asyncio.wait_for(first, 20)
    assert e.value.status_code == 409 and said in e.value.detail, e.value.detail
    assert [p["ending"] for e_, p in await _events(mk, cid) if e_ == "release_ending"] == [NOT_PAID]


# ── what is left for others ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("sent_before", [False, True])
async def test_the_authors_share_goes_out_once_when_the_provider_was_paid(mk, ledger, sent_before):
    cid = await _held(mk, ledger, "lost", origin="template")
    if sent_before:
        ledger.row(f"ref:ctrref:{cid}:m1:settle_tpl|via:treasury", "reward_fund_contract_settle", TREASURY, AUTHOR, 5)
    await _run(mk, _end, cid, PAID)
    assert ledger.paid(cid) == {POSTER: Decimal(95), AUTHOR: Decimal(5)} and ledger.transfers == [(REMOTE, Decimal(95))]
    assert await _state(mk, cid) == ("completed", "released")


async def test_an_ending_that_stopped_at_the_authors_share_is_finished(mk, ledger):
    cid = await _held(mk, ledger, "lost", origin="template")
    ledger.ends["m1:settle_tpl"] = ["lost"]
    with pytest.raises(v2.HTTPException):
        await _run(mk, _end, cid, PAID)
    assert await _state(mk, cid) == ("in_progress", "releasing")
    await _later(mk, cid, 6)
    ledger.forget()
    await _run(mk, _end, cid, PAID)
    assert ledger.paid(cid) == {POSTER: Decimal(95), AUTHOR: Decimal(5)} and await _state(mk, cid) == ("completed", "released")


async def test_a_release_held_for_the_authors_share_is_ended_as_paid(mk, ledger):
    """The provider was paid, its transfer is noted on the milestone, and the ledger shows another amount for the author's share. An
    exchange leaves no record on the ledger: the note alone says that the units arrived."""
    cid = await _contract(mk, remote=True, origin="template")
    ledger.ends["m1:settle_tpl"] = ["unsent"]
    with pytest.raises(v2.HTTPException):
        await _run(mk, v2_release, cid)
    noted = await _tie(mk, cid)
    ledger.sent.clear()
    ledger.row(f"ref:ctrref:{cid}:m1:settle_tpl|via:fee_collector", "transfer", FEES, AUTHOR, 2)
    await _later(mk, cid, 31)
    await _sweep(mk)
    assert (await _events(mk, cid))[-1][0] == "release_held"
    await _later(mk, cid, 6)
    said = await _no(mk, _end, cid, NOT_PAID)
    assert noted and f"Transfer {noted} is recorded for it" in said, said
    await _run(mk, _end, cid, PAID)
    assert await _state(mk, cid) == ("completed", "released")
    assert ledger.transfers == [(REMOTE, Decimal(95))] and ledger.paid(cid) == {POSTER: Decimal(95)}, "nothing more leaves the escrow"


@pytest.mark.parametrize("origin, waits", [("template", True), ("direct", False)])
async def test_a_share_for_someone_else_waits_for_a_hold_on_the_client(mk, ledger, monkeypatch, origin, waits):
    asked = []

    async def gate(db, payer, payee, site):
        asked.append((payer, payee, site))
        raise v2.HTTPException(423, detail="the client's funds are held")
    cid = await _held(mk, ledger, "lost", origin=origin)
    monkeypatch.setattr(funds_hold, "payout_gate", gate)
    before = await _rows(mk, cid)
    if waits:
        await _no(mk, _end, cid, PAID, code=423)
        assert asked == [(POSTER, REMOTE, "contract_release")] and await _rows(mk, cid) == before
    else:
        await _run(mk, _end, cid, PAID)
        assert asked == [] and await _state(mk, cid) == ("completed", "released")


async def test_a_release_on_this_registry_with_another_amount_is_ended_as_paid(mk, ledger):
    cid = await _contract(mk, "in_progress", "releasing", origin="template")
    await _sql(mk, "INSERT INTO contract_events (contract_id, seq, event_type, actor_did, payload) VALUES (:c, 1, 'releasing', :a, '{\"seq\": 1, \"claim\": 1}')",
               c=cid, a=POSTER)
    ledger.row(f"ref:ctrref:{cid}:m1:settle|via:fee_collector", "transfer", FEES, WORKER, 30)
    await _later(mk, cid, 31)
    await _sweep(mk)
    assert [e for e, _p in await _events(mk, cid)] == ["releasing", "release_held"]
    await _later(mk, cid, 6)
    assert "can only be ended as paid" in await _no(mk, _end, cid, NOT_PAID)
    await _run(mk, _end_unlooked, cid, PAID)
    assert ledger.paid(cid) == {AUTHOR: Decimal(5)} and await _state(mk, cid) == ("completed", "released"), "nothing more for the provider"


# ── which releases ────────────────────────────────────────────────────────────────────────────

async def test_a_release_claimed_before_its_moves_were_numbered_ends_as_paid_only(mk, ledger):
    cid = await _contract(mk, "in_progress", "releasing", remote=True)
    await _sql(mk, "INSERT INTO contract_events (contract_id, seq, event_type, actor_did, payload) VALUES (:c, 1, 'releasing', :a, '{\"seq\": 1}')",
               c=cid, a=POSTER)
    await _later(mk, cid, 31)
    assert "before its moves were numbered" in await _no(mk, _end, cid, NOT_PAID)
    assert "before its moves were numbered" in await _asked_to_look(mk, cid, PAID)
    await _run(mk, _end, cid, PAID)
    assert await _state(mk, cid) == ("completed", "released") and ledger.out(cid) == 0


async def test_a_release_of_nothing_that_was_cut_off_can_be_ended(mk, ledger):
    """An agreement without units, its provider on another registry: both ways out exist."""
    for claim, ending, end in (('{"seq": 1, "claim": 1}', NOT_PAID, "submitted"), ('{"seq": 1}', PAID, "released")):
        cid = await _contract(mk, "in_progress", "releasing", remote=True)
        await _sql(mk, "UPDATE contracts SET total_amount = 0, escrow_ref = NULL WHERE id = :c", c=cid)
        await _sql(mk, "UPDATE contract_milestones SET amount = 0 WHERE contract_id = :c", c=cid)
        await _sql(mk, "INSERT INTO contract_events (contract_id, seq, event_type, payload) VALUES (:c, 1, 'releasing', CAST(:p AS JSONB))", c=cid, p=claim)
        await _later(mk, cid, 31)
        await _run(mk, _end, cid, ending)
        assert (await _state(mk, cid))[1] == end and ledger.rows == []


async def test_only_a_held_release_can_be_ended(mk, ledger):
    open_ = await _contract(mk, remote=True)
    await _both_refused(mk, open_, "is not held")
    running = await _contract(mk, "in_progress", "releasing", remote=True)
    await _sql(mk, "INSERT INTO contract_events (contract_id, seq, event_type, payload) VALUES (:c, 1, 'releasing', '{\"seq\": 1, \"claim\": 1}')", c=running)
    await _later(mk, running, 10)
    await _both_refused(mk, running, "is under way, and not held")
    local = await _contract(mk, "in_progress", "releasing")
    await _sql(mk, "INSERT INTO contract_events (contract_id, seq, event_type, payload) VALUES (:c, 1, 'releasing', '{\"seq\": 1, \"claim\": 1}')", c=local)
    await _later(mk, local, 60)
    await _both_refused(mk, local, "is under way, and not held")
    assert await _no(mk, _end, "ctr_none", PAID, code=404)
    assert ledger.rows == []


async def test_a_guild_orders_contract_is_not_ended_here(mk, ledger):
    oid, cid = await _order(mk, "disputed", remote=True)
    for ending in (PAID, NOT_PAID):
        assert oid in await _no(mk, _end, cid, ending)


async def test_nothing_comes_back_into_a_contract_that_has_ended(mk, ledger):
    cid = await _held(mk, ledger)
    await _sql(mk, "UPDATE contracts SET status = 'cancelled' WHERE id = :c", c=cid)
    assert "nothing is released from it any more" in await _no(mk, _end, cid, NOT_PAID)
    assert ledger.took(cid) == 0


def test_it_takes_the_right_that_the_queue_takes():
    flags = {r.name: admin_route_rule._flags(r.dependant, set()) for r in (*v2.router.routes, *admin.router.routes)}
    assert flags["admin_end_held_release"] == flags["dispute_queue"] == {"enforcement"}


async def test_the_administrator_says_why_and_the_audit_record_keeps_it(mk, ledger, monkeypatch):
    noted = []

    async def note(db, **kw):
        noted.append(kw)
    monkeypatch.setattr(admin_audit, "log_admin_action", note)
    cid = await _held(mk, ledger)
    for bad in ({"ending": "both", "reason": "read it"}, {"ending": PAID, "reason": "  a  "}, {"ending": PAID, "reason": "x" * 301}, {"ending": PAID}):
        with pytest.raises(ValidationError):
            v2.HeldReleaseIn(**bad)
    assert noted == []
    await _run(mk, _end, cid, NOT_PAID, "  the provider has nothing  ")
    assert [(n["action"], n["actor_id"], n["target_id"], *(n["details"][k] for k in ("reason", "ending", "checked"))) for n in noted] == [
        ("contract.held_release.end", "3", cid, "the provider has nothing", NOT_PAID, True)]
    monkeypatch.setenv("CONTRACTS_V2_ENABLED", "false")
    await _no(mk, _end, cid, PAID, code=503)


async def test_a_disputed_contract_can_be_split_once_its_release_has_ended(mk, ledger):
    cid = await _held(mk, ledger)
    await _sql(mk, "UPDATE contracts SET status = 'disputed' WHERE id = :c", c=cid)
    assert "held for an administrator" in await _no(mk, v2_resolve_by_admin, cid)
    await _run(mk, _end, cid, NOT_PAID)
    assert await _state(mk, cid) == ("disputed", "submitted") and ledger.took(cid) == FULL


# ── the administrators' queue ─────────────────────────────────────────────────────────────────

async def _queue(mk) -> dict:
    async with mk() as db:
        return await dispute_queue.queue(db)


async def test_the_queue_shows_a_held_release_with_the_act_that_ends_it(mk, ledger):
    cid = await _held(mk, ledger)
    q = await _queue(mk)
    item, = q["items"]
    assert q["counts"] == {"dispute": 0, "guild": 0, "contract": 0, "held": 1} and q["total"] == 1
    assert (item["kind"], item["id"], item["contract_ref"], item["seq"], item["endings"]) == ("held", f"{cid}:m1", cid, 1, [PAID, NOT_PAID])
    assert item["reason_text"] == dispute_queue.SENT_ON and Decimal(item["at_stake"]["amount"]) == FULL and item["complainant_did"] == POSTER
    await _run(mk, _end, cid, PAID)
    assert (await _queue(mk))["items"] == []


async def test_the_queue_shows_what_has_not_ended_by_itself_within_the_hour(mk, ledger):
    release = await _contract(mk, "in_progress", "releasing")
    end = await _contract(mk, "cancelled", "submitted")
    accept = await _offer(mk)
    await _sql(mk, "UPDATE contracts SET status = 'agreed', agreed_at = now() WHERE id = :c", c=accept)
    for cid, event in ((release, "releasing"), (end, "cancelling")):
        await _sql(mk, "INSERT INTO contract_events (contract_id, seq, event_type, payload) VALUES (:c, 1, :e, '{\"seq\": 1, \"claim\": 1, \"owed\": true}')",
                   c=cid, e=event)
    for cid in (release, end, accept):
        await _later(mk, cid, 59)
    assert (await _queue(mk))["items"] == []
    for cid in (release, end, accept):
        await _later(mk, cid, 2)
    items = {i["contract_ref"]: i for i in (await _queue(mk))["items"]}
    assert set(items) == {release, end, accept} and all(i["endings"] == [] for i in items.values())
    assert all("tries again by itself" in i["reason_text"] and Decimal(i["at_stake"]["amount"]) == FULL for i in items.values())
    await _sweep(mk)
    assert (await _queue(mk))["items"] == [], "the registry has ended them"


@pytest.mark.parametrize("what", ["release", "end", "accept"])
async def test_the_queue_says_when_the_ledger_shows_another_amount(mk, ledger, what):
    if what == "accept":
        cid, message = await _offer(mk), "hold"
        await _sql(mk, "UPDATE contracts SET status = 'agreed', agreed_at = now() WHERE id = :c", c=cid)
        ledger.row(f"ref:ctrref:{cid}:hold", "treasury_contract_escrow", POSTER, TREASURY, 40)
    else:
        cid = await _contract(mk, *(("in_progress", "releasing") if what == "release" else ("cancelled", "submitted")))
        message = "m1:settle" if what == "release" else "refund"
        await _sql(mk, "INSERT INTO contract_events (contract_id, seq, event_type, payload) VALUES (:c, 1, :e, '{\"seq\": 1, \"claim\": 1, \"owed\": true}')",
                   c=cid, e="releasing" if what == "release" else "cancelling")
        ledger.row(f"ref:ctrref:{cid}:{message}|via:fee_collector", "transfer", FEES, WORKER if what == "release" else POSTER, 30)
    await _later(mk, cid, 31)
    await _sweep(mk)
    item, = (await _queue(mk))["items"]
    assert "another amount" in item["reason_text"] and item["endings"] == ([PAID] if what == "release" else [])


async def test_units_on_their_way_are_not_at_stake_in_a_disputed_contract(mk, ledger):
    """What a ruling on the contract can still give is what the escrow holds."""
    held, plain, none = await _held(mk, ledger), await _contract(mk, "disputed", "submitted"), await _contract(mk, "disputed", "submitted")
    await _sql(mk, "UPDATE contracts SET status = 'disputed' WHERE id = :c", c=held)
    await _sql(mk, "UPDATE contracts SET escrow_ref = NULL WHERE id = :c", c=none)
    stakes = {i["id"]: Decimal(i["at_stake"]["amount"]) for i in (await _queue(mk))["items"]}
    assert stakes == {held: 0, f"{held}:m1": FULL, plain: FULL, none: 0}


def test_every_wait_the_queue_shows_has_its_sentence():
    # 91-CH3: a raise of a contract's terms that is under way waits too; the read never names it held
    assert set(dispute_queue.WAITS) == {(what, held) for what in ("release", "end", "accept") for held in (True, False)} | {("change", False)}
    assert held_release.SHOWN_AFTER_MINUTES > cs.stuck_minutes(), "the registry's own second try comes first"
