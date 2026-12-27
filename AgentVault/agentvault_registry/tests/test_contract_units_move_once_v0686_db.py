"""V0686 86-DS: a contract's units leave its escrow once, on a REAL PostgreSQL through the routes' own functions.

  - one act at a time: a release, a cancellation, a ruling, an administrator's split and the deadline sweep wait for each other on the contract's
    row, and the second one is answered by how the first left the contract;
  - nothing ends a contract, and nothing is delivered on it, while its accept still takes the client's units;
  - a release to another registry leaves once for each claim; one whose outcome is not known is held, and a proven failure can be tried again;
  - a refund or a split that did not go through stays owed, and the reaper finishes it, one that was claimed before it did so excepted;
  - whatever is sent a second time is asked for first in the ledger's own rows, so it is sent once after the ledger has forgotten its key too.

The ledger and the client's cross-registry transfer are a double at the HTTP client: it keeps rows and keys as the TEG does and can refuse a
request, lose its answer or never receive it. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from tests.test_mirrored_contract_v0686_db import (AUTHOR, FULL, POSTER, REMOTE, THERE, WORKER, _contract, _order, _record, _rows, _rule, _state,  # noqa: E402,F401
                                                   mk, older_accept, older_approve, older_failed_by_poster, older_failed_by_worker, older_malpractice, older_submit,
                                                   relayed_accept, relayed_cancel, relayed_submit, v2_accept, v2_cancel_by_poster,
                                                   v2_cancel_by_worker, v2_release, v2_resolve_by_admin, v2_submit)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402

from agentvault_registry import event_emitter, models, teg_client  # noqa: E402
from agentvault_registry.background_tasks import contract_reaper as reaper, guild_order_reaper as guild_reaper, push_notify  # noqa: E402
from agentvault_registry.config import settings  # noqa: E402
from agentvault_registry.crud import crud_disputes  # noqa: E402
from agentvault_registry.routers import contracts as older, guild  # noqa: E402
from agentvault_registry.services import contract_settlement as cs, dispute_settlement, funds_hold, held_release  # noqa: E402
from tests._doubles import StrictEmitter  # noqa: E402

TREASURY, FEES = settings.TEG_SYSTEM_TREASURY_DID, "did:theprotocol:here:fees"


class Pause:
    """A request held in the ledger until the test lets it go."""

    def __init__(self):
        self.reached, self.go = asyncio.Event(), asyncio.Event()


def body_of(kw) -> dict:
    """The body of a request, however it was handed to the client."""
    return kw.get("json") or json.loads(kw.get("content") or "{}")


class Ledger:
    """What the TEG does with a contract's units, at the HTTP client. A request names its leg (the reference after the contract's id); `ends`
    says how its next requests end: refused (400, nothing moved), barred (a 403: the account is suspended), unsent (no connection), unanswered
    (a timeout, nothing moved), lost (a timeout after it moved), broken (a 500, nothing moved), elsewhere (a 409: a request under its key is
    still running). A transfer can also end `failed`, with the answer that says nothing moved."""

    def __init__(self):
        self.rows, self.keys, self.ends, self.pauses, self.readable, self.transfers = [], {}, {}, {}, True, []
        self.whole, self.cap = True, 400     # an answer about its rows holds all of them, and never more than this
        self.leaves_out = True               # asked for what it booked itself, it leaves an agent's own transfers out; an older one does not
        self.transfer_keys = []      # of every transfer that was asked for, whatever became of it

    # ── for the tests ──
    def pause(self, leg: str) -> Pause:
        self.pauses[leg] = Pause()
        return self.pauses[leg]

    def forget(self) -> None:
        """More than 24 hours later: the keys are gone, the rows are not."""
        self.keys.clear()

    def row(self, message, kind, sender, receiver, amount) -> None:
        self.rows.append({"transaction_id": f"t-{len(self.rows)}", "sender": sender, "receiver": receiver, "amount": str(amount), "fee": "0",
                          "status": "completed", "type": kind, "attached_message": message, "at": datetime.now(timezone.utc).isoformat()})

    def took(self, cid) -> Decimal:
        return sum((Decimal(r["amount"]) for r in self.rows if r["receiver"] == TREASURY and f":{cid}:" in r["attached_message"]), Decimal(0))

    def paid(self, cid) -> dict:
        """Who got what out of the escrow for this contract or order."""
        got: dict = {}
        for r in self.rows:
            if r["sender"] == TREASURY and f":{cid}:" in r["attached_message"]:
                got[r["receiver"]] = got.get(r["receiver"], Decimal(0)) + Decimal(r["amount"])
        return got

    def out(self, cid) -> Decimal:
        return sum(self.paid(cid).values(), Decimal(0))

    # ── the HTTP client ──
    def __call__(self, *a, **kw):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, **kw):
        raise httpx.ConnectError("not in this test")

    async def post(self, url, **kw):
        url, body, headers = str(url), body_of(kw), {k.lower(): v for k, v in (kw.get("headers") or {}).items()}

        def answer(code, said):
            return httpx.Response(code, json=said, request=httpx.Request("POST", url))
        if url.endswith("/admin/forensics/rows"):
            if not self.readable:
                return answer(503, {"detail": "busy"})
            rows = [r for r in self.rows if r["attached_message"] in body["attached_messages"]
                    and (not (body.get("booked") and self.leaves_out) or r["sender"] in (TREASURY, FEES) or r["type"].startswith(("treasury_", "reward_fund_")))]
            return answer(200, {"rows": rows[:self.cap], "missing_ids": [], "fee_collector": FEES,
                                "messages_truncated": not self.whole or len(rows) > self.cap})
        if url.endswith("/admin/treasury/receive"):
            ref, sender, receiver = body["reference_id"], body["source_agent_id"], TREASURY
            message, kind = f"ref:{ref}", f"treasury_{body['reason']}"
        elif url.endswith("/admin/reward-fund"):
            ref, sender, receiver = body["reference_id"], TREASURY, body["target_agent_id"]
            message, kind = f"ref:{ref}|via:treasury", f"reward_fund_{body['reason']}"
        elif url.endswith("/teg/cross-registry-transfer"):
            ref, sender, receiver, message, kind = "ctrref:x:transfer", POSTER, body["receiver_did"], body.get("message"), "cross"
            self.transfer_keys.append(headers.get("idempotency-key"))
        else:
            raise httpx.ConnectError("not in this test")
        leg = ref.split(":", 2)[2]
        part = leg.removeprefix("m1:")
        if part.startswith(("xf_stage", "xfd_stage")):      # without its claim's number, or the random part of an order's
            leg = leg[:len(leg) - len(part)] + part.partition(":")[0]
        ends = (self.ends.get(leg) or ["ok"]).pop(0)
        pause = self.pauses.pop(leg, None)
        if pause is not None:
            pause.reached.set()
            await pause.go.wait()
        if ends == "refused":
            return answer(400, {"detail": "Insufficient balance"})
        if ends == "barred":
            return answer(403, {"detail": "The account is suspended"})
        if ends == "elsewhere":
            return answer(409, {"detail": "A request with this key is still running"})
        if ends == "broken":
            return answer(500, {"detail": "Internal Server Error"})
        if ends == "failed":
            return answer(200, {"status": "failed", "error_message": "the receiving registry refused it (no funds moved)"})
        if ends in ("unsent", "unanswered"):
            raise (httpx.ConnectError if ends == "unsent" else httpx.ReadTimeout)(ends, request=httpx.Request("POST", url))
        key, asked = headers.get("idempotency-key"), json.dumps(body, sort_keys=True)
        if key in self.keys:
            before, said = self.keys[key]
            return answer(200, said) if before == asked else answer(409, {"detail": "the key was used for another request"})
        if kind == "cross":
            self.transfers.append((receiver, Decimal(body["amount"])))
            said = {"status": "completed", "transfer_id": f"x-{len(self.transfers)}", "transaction_id": f"x-{len(self.transfers)}"}
        else:
            self.row(message, kind, sender, receiver, body["amount"])
            said = {"status": "completed", "legs": [{"transaction_id": self.rows[-1]["transaction_id"]}], "new_target_balance": "0"}
        self.keys[key] = (asked, said)
        if ends == "lost":
            raise httpx.ReadTimeout("lost", request=httpx.Request("POST", url))
        return answer(200, said)


def install(monkeypatch, led):
    """Put this ledger behind every client of the registry, and keep what the acts announce from leaving the test."""
    async def nothing(*a, **kw):
        return None
    monkeypatch.setattr(httpx, "AsyncClient", led)
    monkeypatch.setattr(teg_client, "get_teg_client", lambda: SimpleNamespace(base_url="http://teg", api_prefix="/api/v1", _client=led))
    announced = StrictEmitter()
    monkeypatch.setattr(event_emitter, "get_event_emitter", lambda: announced)
    monkeypatch.setattr(push_notify, "notify_agent_owners", nothing)
    for where, names in ((cs, ("emit", "webhook")), (guild, ("_emit", "_guild_webhook", "_ship_guild_notice")), (older, ("_fire_contract_webhook",))):
        for name in names:
            monkeypatch.setattr(where, name, lambda *a, **kw: None)
    monkeypatch.setattr(older, "_emit_legacy", nothing)
    monkeypatch.setattr(guild, "_ship_work_credential", nothing)
    return led


@pytest.fixture
def ledger(monkeypatch):
    return install(monkeypatch, Ledger())


# ── small helpers ─────────────────────────────────────────────────────────────────────────────

async def _run(mk, act, *args):
    async with mk() as db:
        return await act(db, *args)


async def _no(mk, act, *args, code=409) -> str:
    """The act, tried and refused with this status. The answer's sentence."""
    with pytest.raises(HTTPException) as e:
        await asyncio.wait_for(_run(mk, act, *args), 20)
    assert e.value.status_code == code, (e.value.status_code, e.value.detail)
    return str(e.value.detail)


async def _sql(mk, statement, **values):
    async with mk() as db:
        await db.execute(text(statement), values)
        await db.commit()


async def _later(mk, cid, minutes) -> None:
    """This many minutes pass for the contract."""
    for statement in ("UPDATE contract_events SET created_at = created_at - make_interval(mins => CAST(:m AS INTEGER)) WHERE contract_id = :c",
                      "UPDATE contracts SET agreed_at = agreed_at - make_interval(mins => CAST(:m AS INTEGER)) WHERE id = :c"):
        await _sql(mk, statement, c=cid, m=minutes)


async def _events(mk, cid) -> list:
    return [(e["event_type"], e["payload"]) for e in (await _rows(mk, cid))["events"]]


async def _sweep(mk) -> None:
    """One round of the reaper's sweeps that touch units, in its own order."""
    async with mk() as db:
        await reaper._sweep_stuck_escrow(db)
        await reaper._sweep_stuck_releasing(db)
        owed = getattr(reaper, "_sweep_owed_payouts", None)
        if owed is not None:
            await owed(db)


async def _offer(mk, *, remote=False) -> str:
    """An offer of 100 that names its provider, not accepted yet."""
    cid = await _contract(mk, "offered", "pending", remote=remote)
    await _sql(mk, "UPDATE contracts SET escrow_ref = NULL, agreed_at = NULL WHERE id = :c", c=cid)
    return cid


async def _by_ruling(db, cid):
    """A ruling for the provider, through the route an administrator uses."""
    record = (await db.execute(text("SELECT id FROM disputes WHERE contract_ref = :c"), {"c": cid})).scalar()
    return await _rule(db, record)


async def _by_deadline(db, cid):
    return await reaper._sweep_deadline_disputes(db)


async def _claimed_elsewhere(db, cid, *, status=None, milestone=None, event=None) -> None:
    """Another act on the contract: its row is locked, its claim written and not committed yet."""
    await db.execute(text("SELECT 1 FROM contracts WHERE id = :c FOR NO KEY UPDATE"), {"c": cid})
    if status:
        await db.execute(text("UPDATE contracts SET status = :s WHERE id = :c"), {"c": cid, "s": status})
    if milestone:
        await db.execute(text("UPDATE contract_milestones SET status = :s WHERE contract_id = :c"), {"c": cid, "s": milestone})
    await db.execute(text("INSERT INTO contract_events (contract_id, seq, event_type, actor_did, payload) VALUES (:c, 1, :e, 'x', "
                          "CAST(:p AS JSONB))"), {"c": cid, "e": event, "p": json.dumps({"seq": 1})})


# ── a release to another registry leaves once ─────────────────────────────────────────────────

async def test_a_release_to_another_registry_that_is_under_way_is_not_sent_again(mk, ledger):
    cid = await _contract(mk, remote=True)
    held = ledger.pause("transfer")
    first = asyncio.create_task(_run(mk, older_approve, cid))
    await asyncio.wait_for(held.reached.wait(), 20)
    for _ in range(3):
        assert "already under way" in await _no(mk, older_approve, cid)
    held.go.set()
    await asyncio.wait_for(first, 20)
    assert ledger.out(cid) == FULL and ledger.transfers == [(REMOTE, FULL)]
    assert await _state(mk, cid) == ("completed", "released")


@pytest.mark.parametrize("release", [v2_release, older_approve])
@pytest.mark.parametrize("leg, ends, reached", [("transfer", "lost", 1), ("transfer", "unanswered", 0), ("transfer", "broken", 0),
                                                ("m1:xf_stage", "lost", 0), ("m1:xf_stage", "unanswered", 0), ("m1:xf_stage", "broken", 0)])
async def test_a_release_whose_outcome_is_not_known_is_held_and_nothing_more_is_sent(mk, ledger, release, leg, ends, reached):
    cid = await _contract(mk, remote=True)
    ledger.ends[leg] = [ends]
    assert "held for admin review" in await _no(mk, release, cid, code=502)
    staged = ledger.out(cid)
    assert staged == (0 if (leg, ends) in (("m1:xf_stage", "unanswered"), ("m1:xf_stage", "broken")) else FULL)
    await _no(mk, older_approve, cid)
    await _no(mk, v2_release, cid)
    for leave in (relayed_cancel, v2_cancel_by_poster, older_failed_by_poster):
        assert "held for an administrator" in await _no(mk, leave, cid)
    await _later(mk, cid, 60 * 24 * 3)
    ledger.forget()
    await _sweep(mk)
    assert await _state(mk, cid) == ("in_progress", "releasing")
    assert ledger.out(cid) == staged and len(ledger.transfers) == reached, "held: nothing more is sent by anyone"


@pytest.mark.parametrize("release", [v2_release, older_approve])
@pytest.mark.parametrize("leg, ends", [("transfer", "failed"), ("transfer", "unsent"), ("m1:xf_stage", "unsent")])
async def test_after_proven_failures_the_next_try_pays_the_provider_once(mk, ledger, release, leg, ends):
    """Twice, so the return of the second try is told from that of the first; and each try's transfer has a key of its own, for the
    route that takes it may still hold an earlier try's answer."""
    cid = await _contract(mk, remote=True)
    for _ in range(2):
        ledger.ends[leg] = [ends]
        with pytest.raises(HTTPException) as e:
            await _run(mk, release, cid)
        assert e.value.status_code in (502, 503), (e.value.status_code, e.value.detail)
        assert await _state(mk, cid) == ("in_progress", "submitted")
        assert ledger.out(cid) == ledger.took(cid), "the units are back in the escrow"
    await _run(mk, release, cid)
    assert await _state(mk, cid) == ("completed", "released")
    assert ledger.out(cid) - ledger.took(cid) == FULL and ledger.transfers == [(REMOTE, FULL)]
    assert len(set(ledger.transfer_keys)) == len(ledger.transfer_keys) == (3 if leg == "transfer" else 1), ledger.transfer_keys


async def test_a_return_that_is_not_confirmed_holds_the_release(mk, ledger):
    cid = await _contract(mk, remote=True)
    ledger.ends.update({"transfer": ["failed"], "m1:xf_stage_return": ["unanswered"]})
    assert "held for admin review" in await _no(mk, v2_release, cid, code=502)
    assert await _state(mk, cid) == ("in_progress", "releasing")
    await _no(mk, older_approve, cid)
    assert ledger.out(cid) == FULL and ledger.transfers == []


async def test_a_release_that_was_cut_off_is_held_once_its_request_has_ended(mk, ledger):
    """The process went away in the middle: the claim stands, and nothing says how far it came."""
    cid = await _contract(mk, "in_progress", "releasing", remote=True)
    await _sql(mk, "INSERT INTO contract_events (contract_id, seq, event_type, actor_did, payload) VALUES (:c, 1, 'releasing', :a, '{\"seq\": 1}')",
               c=cid, a=POSTER)
    assert "is under way" in await _no(mk, relayed_cancel, cid)
    await _later(mk, cid, 31)
    assert "held for an administrator" in await _no(mk, relayed_cancel, cid)
    await _no(mk, older_approve, cid)
    await _sweep(mk)
    assert await _state(mk, cid) == ("in_progress", "releasing") and ledger.out(cid) == 0


async def test_what_is_left_after_a_recorded_transfer_is_finished_by_the_reaper(mk, ledger):
    """The provider was paid on its registry and the author's share stopped: only that share is left."""
    cid = await _contract(mk, remote=True, origin="template")
    ledger.ends["m1:settle_tpl"] = ["unanswered"]
    with pytest.raises(HTTPException):
        await _run(mk, v2_release, cid)
    assert ledger.transfers == [(REMOTE, Decimal(95))] and ledger.paid(cid) == {POSTER: Decimal(95)}
    await _later(mk, cid, 31)
    ledger.forget()
    await _sweep(mk)
    assert ledger.paid(cid) == {POSTER: Decimal(95), AUTHOR: Decimal(5)} and len(ledger.transfers) == 1
    assert await _state(mk, cid) == ("completed", "released")


# ── one act at a time ─────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("release", [v2_release, older_approve])
async def test_nothing_is_released_from_a_contract_that_has_ended(mk, ledger, release):
    cid = await _contract(mk)
    refund = ledger.pause("refund")
    leaving = asyncio.create_task(_run(mk, v2_cancel_by_worker, cid))
    await asyncio.wait_for(refund.reached.wait(), 20)
    with pytest.raises(HTTPException) as e:
        await _run(mk, release, cid)
    assert e.value.status_code in (400, 409)
    refund.go.set()
    await asyncio.wait_for(leaving, 20)
    assert ledger.paid(cid) == {POSTER: FULL} and await _state(mk, cid) == ("cancelled", "cancelled")


EXITS = [(v2_cancel_by_worker, "in_progress"), (older_failed_by_worker, "in_progress"), (older_failed_by_worker, "disputed"),
         (v2_resolve_by_admin, "disputed"), (_by_ruling, "disputed"), (_by_deadline, "in_progress")]


@pytest.mark.parametrize("leave, status", EXITS, ids=[f"{a.__name__.strip('_')}-{s}" for a, s in EXITS])
async def test_an_act_that_ends_a_contract_waits_for_a_release_that_is_being_claimed(mk, ledger, leave, status):
    cid = await _contract(mk, status, "submitted", days_late=30)
    record = await _record(mk, cid)
    async with mk() as other, mk() as db:
        await _claimed_elsewhere(other, cid, milestone="releasing", event="releasing")
        act = asyncio.create_task(leave(db, cid))
        await asyncio.sleep(0.6)
        waited = not act.done()
        await other.commit()
        try:
            said = await asyncio.wait_for(act, 20)
        except HTTPException as e:
            assert e.status_code == 409 and "is under way" in e.detail, e.detail
        else:      # the sweep passes it over; a ruling that was read just before the claim is made and waits for the contract
            assert leave in (_by_deadline, _by_ruling), said
            assert leave is _by_deadline or said["compensation"]["contract"]["split"].startswith("waits: "), said
    assert ledger.out(cid) == 0 and await _state(mk, cid) == (status, "releasing"), "the release keeps its units"
    assert waited or leave is _by_ruling
    assert record


@pytest.mark.parametrize("release", [v2_release, older_approve])
@pytest.mark.parametrize("remote", [False, True])
async def test_a_release_waits_for_an_end_that_is_being_claimed(mk, ledger, release, remote):
    cid = await _contract(mk, remote=remote)
    async with mk() as other:
        await _claimed_elsewhere(other, cid, status="cancelled", event="cancelling")
        act = asyncio.create_task(_run(mk, release, cid))
        await asyncio.sleep(0.6)
        assert not act.done(), "it waits for the other act"
        await other.commit()
        with pytest.raises(HTTPException) as e:
            await asyncio.wait_for(act, 20)
    assert e.value.status_code == 409 and "cancelled" in e.value.detail, e.value.detail
    assert ledger.out(cid) == 0 and ledger.transfers == [] and await _state(mk, cid) == ("cancelled", "submitted")


@pytest.mark.parametrize("milestone", ["releasing", "held"])
async def test_the_deadline_sweep_passes_over_a_contract_whose_release_is_not_settled(mk, ledger, milestone):
    cid, late = await _contract(mk, "in_progress", "releasing", days_late=30), await _contract(mk, "in_progress", "submitted", days_late=30)
    await _sql(mk, "INSERT INTO contract_events (contract_id, seq, event_type, payload) VALUES (:c, 1, :e, '{\"seq\": 1}')", c=cid,
               e="releasing" if milestone == "releasing" else "release_failed")
    assert await _run(mk, _by_deadline, None) == 1
    assert await _state(mk, cid) == ("in_progress", "releasing") and (await _state(mk, late))[0] == "disputed"


async def test_a_ruling_is_not_written_while_a_release_is_held(mk, ledger):
    cid = await _contract(mk, "disputed", "releasing", remote=True)
    record = await _record(mk, cid)
    await _sql(mk, "INSERT INTO contract_events (contract_id, seq, event_type, payload) VALUES (:c, 1, 'release_failed', '{\"seq\": 1}')", c=cid)
    before = await _rows(mk, cid)
    async with mk() as db:
        shown = (await dispute_settlement.preview(db, await db.get(models.Dispute, record), "IN_FAVOR_OF_DEFENDANT"))["money"]
    assert shown["moves"] is False and "held for an administrator" in shown["why"], shown
    assert await _no(mk, _by_ruling, cid) == shown["why"], "the preview and the refusal say the same"
    assert await _no(mk, v2_resolve_by_admin, cid) == shown["why"]
    assert await _rows(mk, cid) == before and before["records"][0]["status"] == "OPEN" and ledger.out(cid) == 0


# ── an accept that takes the client's units ───────────────────────────────────────────────────

@pytest.mark.parametrize("accept", [v2_accept, older_accept])
@pytest.mark.parametrize("leave", [v2_cancel_by_poster, v2_cancel_by_worker, older_failed_by_poster, older_failed_by_worker])
async def test_nothing_ends_a_contract_while_its_units_are_being_set_aside(mk, ledger, accept, leave):
    cid = await _offer(mk)
    hold = ledger.pause("hold")
    accepting = asyncio.create_task(_run(mk, accept, cid))
    await asyncio.wait_for(hold.reached.wait(), 20)
    assert "still being set aside" in await _no(mk, leave, cid)
    for deliver in (v2_submit, older_submit):
        assert "still being set aside" in await _no(mk, deliver, cid)
    hold.go.set()
    await asyncio.wait_for(accepting, 20)
    assert ledger.took(cid) == FULL and await _state(mk, cid) == ("agreed", "pending")
    await _run(mk, leave, cid)
    assert ledger.paid(cid) == {POSTER: FULL} and await _state(mk, cid) == ("cancelled", "cancelled"), "the client has its units back"


ACCEPTS = [(v2_accept, False), (older_accept, False), (relayed_accept, True)]


@pytest.mark.parametrize("accept, remote", ACCEPTS, ids=[a.__name__ for a, _r in ACCEPTS])
@pytest.mark.parametrize("ends", ["lost", "unanswered", "broken", "elsewhere"])
async def test_an_accept_whose_deposit_is_not_confirmed_is_ended_by_the_ledgers_word(mk, ledger, accept, remote, ends):
    cid = await _offer(mk, remote=remote)
    ledger.ends["hold"] = [ends]
    assert "is not known yet" in await _no(mk, accept, cid, code=502)
    assert await _state(mk, cid) == ("agreed", "pending") and ledger.took(cid) == (FULL if ends == "lost" else 0)
    assert "still being set aside" in await _no(mk, v2_cancel_by_poster, cid)
    await _sweep(mk)
    assert await _state(mk, cid) == ("agreed", "pending"), "not before its request has ended"
    await _later(mk, cid, 31)
    ledger.readable = False
    await _sweep(mk)
    assert await _state(mk, cid) == ("agreed", "pending") and (await _rows(mk, cid))["contract"][0]["escrow_ref"] is None, "nor without an answer"
    ledger.readable = True
    await _sweep(mk)
    row = (await _rows(mk, cid))["contract"][0]
    if ends == "lost":
        assert (row["status"], row["escrow_ref"]) == ("agreed", f"ctrref:{cid}"), "the units are in the escrow: the accept is finished"
        await _run(mk, relayed_submit if remote else v2_submit, cid)
        await _run(mk, v2_release, cid)
        assert ledger.out(cid) == FULL and await _state(mk, cid) == ("completed", "released")
    else:
        assert (row["status"], row["escrow_ref"]) == ("offered", None), "nothing was taken: the offer is open again"
        assert ledger.took(cid) == 0


@pytest.mark.parametrize("ends", ["lost", "unanswered"])
async def test_a_relayed_accept_that_is_sent_again_hears_whether_the_units_are_set_aside(mk, ledger, ends):
    """The provider's registry lost the answer and asks again: nothing is agreed before the client's units are in the escrow."""
    cid = await _offer(mk, remote=True)
    ledger.ends["hold"] = [ends]
    await _no(mk, relayed_accept, cid, code=502)
    for _ in range(2):
        assert "still being set aside" in await _no(mk, relayed_accept, cid)
    await _later(mk, cid, 31)
    await _sweep(mk)
    said = await _run(mk, relayed_accept, cid)
    assert (said["applied"], said.get("reason")) == ((False, "already_applied") if ends == "lost" else (True, None)), said
    assert ledger.took(cid) == FULL and await _state(mk, cid) == ("agreed", "pending")


@pytest.mark.parametrize("accept", [v2_accept, older_accept])
@pytest.mark.parametrize("ends", ["refused", "unsent"])
async def test_an_accept_whose_deposit_took_nothing_opens_the_offer_at_once(mk, ledger, accept, ends):
    cid = await _offer(mk)
    ledger.ends["hold"] = [ends]
    assert "The client cannot commit units at the moment" in await _no(mk, accept, cid, code=402)      # 89-LH: no reason
    assert await _state(mk, cid) == ("offered", "pending") and ledger.took(cid) == 0
    await _run(mk, accept, cid)
    assert ledger.took(cid) == FULL and await _state(mk, cid) == ("agreed", "pending")


@pytest.mark.parametrize("accept, remote, stays", [(v2_accept, False, WORKER), (relayed_accept, True, REMOTE), (older_accept, False, None)],
                         ids=["v2", "relayed", "older"])
async def test_an_offer_that_named_its_provider_is_open_again_for_that_provider_alone(mk, ledger, accept, remote, stays):
    """As the accept's own way back does it: the older accept opens the offer to everyone."""
    cid = await _offer(mk, remote=remote)
    ledger.ends["hold"] = ["unanswered"]
    await _no(mk, accept, cid, code=502)
    await _later(mk, cid, 31)
    await _sweep(mk)
    row = (await _rows(mk, cid))["contract"][0]
    assert (row["status"], row["provider_did"], row["counterparty_home_registry"]) == ("offered", stays, THERE if remote else None)


async def test_an_accept_that_ends_while_the_reaper_asks_is_ended_once(mk, ledger, monkeypatch):
    """Two rounds read the same contract, and the other one is done first: this one finds the accept ended and leaves it."""
    cid = await _offer(mk)
    ledger.ends["hold"] = ["lost"]
    await _no(mk, v2_accept, cid, code=502)
    await _later(mk, cid, 31)
    asked = reaper.escrow.moved_under

    async def asked_twice(db, refs):
        took = await asked(db, refs)
        if cid not in ended:
            ended.append(cid)
            assert await _run(mk, reaper._end_accept, cid, took[f"ctrref:{cid}:hold"]) == 1
        return took
    ended: list = []
    monkeypatch.setattr(reaper.escrow, "moved_under", asked_twice)
    async with mk() as db:
        assert await reaper._sweep_stuck_escrow(db) == 0
    assert ended == [cid] and [e for e, _p in await _events(mk, cid)].count("escrowed") == 1


async def test_a_dispute_filed_during_an_accept_leaves_the_contract_to_the_accept(mk, ledger):
    """It is on record; the contract itself is disputed only once its units are set aside."""
    cid = await _offer(mk)
    hold = ledger.pause("hold")
    accepting = asyncio.create_task(_run(mk, v2_accept, cid))
    await asyncio.wait_for(hold.reached.wait(), 20)
    await _run(mk, older_malpractice, cid)
    assert (await _state(mk, cid))[0] == "agreed"
    hold.go.set()
    await asyncio.wait_for(accepting, 20)
    assert ledger.took(cid) == FULL and await _state(mk, cid) == ("agreed", "pending")
    await _run(mk, older_malpractice, cid)
    assert (await _state(mk, cid))[0] == "disputed"


async def test_a_deposit_of_another_amount_is_held(mk, ledger):
    cid = await _offer(mk)
    await _sql(mk, "UPDATE contracts SET status = 'agreed', agreed_at = now() - interval '31 minutes' WHERE id = :c", c=cid)
    ledger.row(f"ref:ctrref:{cid}:hold", "treasury_contract_escrow", POSTER, TREASURY, 40)
    for _ in range(2):
        await _sweep(mk)
    assert await _state(mk, cid) == ("agreed", "pending")
    assert [(e, p["due"], p["moved"]) for e, p in await _events(mk, cid)] == [("escrow_held", str(Decimal("100.0000000000")), "40")]


# ── an end that was claimed is owed until it is paid ──────────────────────────────────────────

ENDS = [(v2_cancel_by_worker, "in_progress", {POSTER: FULL}, "refund"), (older_failed_by_worker, "in_progress", {POSTER: FULL}, "refund"),
        (relayed_cancel, "in_progress", {POSTER: FULL}, "refund"), (v2_resolve_by_admin, "disputed", {WORKER: FULL / 2, POSTER: FULL / 2}, "resolve_provider"),
        (v2_resolve_by_admin, "disputed", {WORKER: FULL / 2, POSTER: FULL / 2}, "resolve_client"),
        (_by_ruling, "disputed", {WORKER: FULL}, "resolve_provider")]


async def _stopped(mk, act, cid) -> None:
    """The act, whose payout stops on the way: an act that ends the contract says so, a ruling is answered as made."""
    if act is _by_ruling:
        said = await _run(mk, act, cid)
        assert said["status"] == "CLOSED" and said["compensation"]["applied"] is False, said
        assert said["compensation"]["contract"]["split"].startswith("owed when the ruling was made: "), said
    else:
        assert "its payout is not confirmed" in await _no(mk, act, cid, code=502)


@pytest.mark.parametrize("act, status, pays, leg", ENDS, ids=[f"{a.__name__.strip('_')}-{leg}" for a, _s, _p, leg in ENDS])
@pytest.mark.parametrize("ends", ["lost", "unanswered", "unsent", "refused"])
async def test_an_end_whose_payout_stopped_is_finished_once(mk, ledger, monkeypatch, act, status, pays, leg, ends):
    async def never(*a, **kw):
        raise AssertionError("no wallet pays for a contract with its own escrow")
    monkeypatch.setattr(crud_disputes, "process_compensation", never)
    cid = await _contract(mk, status, "submitted", remote=act is relayed_cancel)
    await _sql(mk, "UPDATE contracts SET dispute_id = :d WHERE id = :c", c=cid, d=str(await _record(mk, cid)))
    ledger.ends[leg] = [ends]
    await _stopped(mk, act, cid)
    end = "completed" if status == "disputed" else "cancelled"
    assert await _state(mk, cid) == (end, "submitted"), "the end stands and its payout is owed"
    for again in (v2_release, v2_cancel_by_worker, v2_resolve_by_admin):
        with pytest.raises(HTTPException):
            await _run(mk, again, cid)
    sent = ledger.out(cid)
    await _sweep(mk)
    assert ledger.out(cid) == sent and await _state(mk, cid) == (end, "submitted"), "not at once"

    await _later(mk, cid, 6)
    ledger.forget()      # and the key has run out, as after a day
    ledger.readable = False
    await _sweep(mk)
    assert ledger.out(cid) == sent and await _state(mk, cid) == (end, "submitted"), "nothing is sent while the ledger cannot be asked"
    ledger.readable, ledger.whole = True, False
    await _later(mk, cid, 6)
    await _sweep(mk)
    assert await _state(mk, cid) == (end, "submitted"), "the second try comes later than the first"
    await _later(mk, cid, 6)
    await _sweep(mk)
    assert ledger.out(cid) == sent and await _state(mk, cid) == (end, "submitted"), "nor on an answer that leaves rows out"
    ledger.whole = True
    await _later(mk, cid, 21)
    await _sweep(mk)
    assert ledger.paid(cid) == pays and await _state(mk, cid) == (end, "cancelled")
    if act is v2_resolve_by_admin:
        assert [(r["status"], r["ruling"]) for r in (await _rows(mk, cid))["records"]] == [("CLOSED", "DISMISSED")], "and its record is closed"
    await _later(mk, cid, 60 * 24 * 2)
    ledger.forget()
    await _sweep(mk)
    assert ledger.paid(cid) == pays, "and it is over"


@pytest.mark.parametrize("act, status, ended, kind", [(v2_cancel_by_worker, "in_progress", "cancelled", "cancelled"),
                                                      (older_failed_by_worker, "in_progress", "cancelled", "cancelled"),
                                                      (v2_resolve_by_admin, "disputed", "completed", "resolved")])
async def test_a_contract_that_never_held_units_gives_none_back(mk, ledger, act, status, ended, kind):
    """A record from before the escrow (origin legacy): nothing was ever set aside for it, so its end moves nothing and says so."""
    cid = await _contract(mk, status, "submitted", origin="legacy")
    await _sql(mk, "UPDATE contracts SET escrow_ref = NULL WHERE id = :c", c=cid)
    await _run(mk, act, cid)
    assert ledger.rows == [] and (await _state(mk, cid))[0] == ended
    told = dict(await _events(mk, cid))[kind]
    assert [Decimal(told[k]) for k in ("refunded", "provider_amt", "client_amt") if k in told] == [0] * (1 if kind == "cancelled" else 2), told


async def test_an_end_that_was_cut_off_after_its_claim_is_paid(mk, ledger):
    cid = await _contract(mk, "cancelled", "submitted")
    await _sql(mk, "INSERT INTO contract_events (contract_id, seq, event_type, actor_did, payload) VALUES (:c, 1, 'cancelling', :a, '{\"owed\": true}')",
               c=cid, a=WORKER)
    await _sweep(mk)
    assert ledger.out(cid) == 0, "its own call may still be under way"
    await _later(mk, cid, 31)
    await _sweep(mk)
    assert ledger.paid(cid) == {POSTER: FULL} and await _state(mk, cid) == ("cancelled", "cancelled")


async def test_no_wallet_pays_when_the_split_of_a_ruling_stops(mk, ledger, monkeypatch):
    """Whatever stopped it: the ruling stands, and the escrow stays the one settlement of a contract."""
    async def stops(*a, **kw):
        raise RuntimeError("stopped")

    async def never(*a, **kw):
        raise AssertionError("no wallet pays for a contract with its own escrow")
    monkeypatch.setattr(cs, "settle_linked_contract_for_ruling", stops)
    monkeypatch.setattr(crud_disputes, "process_compensation", never)
    cid = await _contract(mk, "disputed", "submitted")
    await _record(mk, cid)
    said = await _run(mk, _by_ruling, cid)
    assert said["status"] == "CLOSED" and said["compensation"]["applied"] is False, said
    assert said["compensation"]["contract"]["split"].startswith("stopped: ") and ledger.out(cid) == 0, said


async def test_a_payout_the_ledger_shows_with_another_amount_is_held(mk, ledger):
    cid = await _contract(mk, "cancelled", "submitted")
    await _sql(mk, "INSERT INTO contract_events (contract_id, seq, event_type, actor_did, payload) VALUES (:c, 1, 'cancelling', :a, '{\"owed\": true}')",
               c=cid, a=WORKER)
    ledger.row(f"ref:ctrref:{cid}:refund|via:fee_collector", "transfer", FEES, POSTER, 30)
    await _later(mk, cid, 31)
    for _ in range(3):
        await _sweep(mk)
        await _later(mk, cid, 60 * 24)
    assert ledger.out(cid) == 0 and await _state(mk, cid) == ("cancelled", "submitted")
    assert [e for e, _p in await _events(mk, cid)] == ["cancelling", "payout_held"]


@pytest.mark.parametrize("ended, claim, leg, part, rest, pays", [
    ("cancelled", ("cancelling", {}), "refund", 30, 70, {POSTER: FULL}),
    ("completed", ("resolving", {"provider_pct": 50}), "resolve_provider", 30, 20, {WORKER: FULL / 2, POSTER: FULL / 2})], ids=["refund", "split"])
async def test_a_held_payout_is_finished_once_what_was_missing_was_sent_by_hand(mk, ledger, ended, claim, leg, part, rest, pays):
    """Under the same reference, so the ledger shows what was due. What the end still owes others goes out then."""
    cid, (event, said), payee = await _contract(mk, ended, "submitted"), claim, POSTER if leg == "refund" else WORKER
    await _sql(mk, "INSERT INTO contract_events (contract_id, seq, event_type, actor_did, payload) VALUES (:c, 1, :e, 'x', CAST(:p AS JSONB))",
               c=cid, e=event, p=json.dumps({**said, "owed": True}))
    ledger.row(f"ref:ctrref:{cid}:{leg}|via:fee_collector", "transfer", FEES, payee, part)
    await _later(mk, cid, 31)
    for _ in range(2):
        await _sweep(mk)
    assert [e for e, _p in await _events(mk, cid)] == [event, "payout_held"] and ledger.out(cid) == 0
    ledger.row(f"ref:ctrref:{cid}:{leg}|via:treasury", f"reward_fund_contract_{leg}", TREASURY, payee, rest)
    ledger.readable = False
    await _sweep(mk)
    assert await _state(mk, cid) == (ended, "submitted") and ledger.out(cid) == rest, "not while the ledger cannot be asked"
    ledger.readable = True
    await _sweep(mk)
    assert await _state(mk, cid) == (ended, "cancelled")
    assert {**ledger.paid(cid), payee: ledger.paid(cid)[payee] + part} == pays, "nobody is sent anything twice"


async def test_a_split_whose_second_share_is_held_too_waits_for_that_one(mk, ledger):
    cid = await _contract(mk, "completed", "submitted")
    await _sql(mk, "INSERT INTO contract_events (contract_id, seq, event_type, payload) VALUES (:c, 1, 'resolving', '{\"provider_pct\": 50, \"owed\": true}')", c=cid)
    shares = {"resolve_provider": WORKER, "resolve_client": POSTER}
    for leg, payee in shares.items():
        ledger.row(f"ref:ctrref:{cid}:{leg}|via:fee_collector", "transfer", FEES, payee, 30)
    await _later(mk, cid, 31)
    held = []
    for _ in shares:
        for _again in range(2):      # nothing is tried, and nothing is written, before the share that is held shows what was due
            await _sweep(mk)
            assert [p["ref"] for e, p in await _events(mk, cid) if e == "payout_held"][:-1] == held
        held.append([p["ref"] for e, p in await _events(mk, cid) if e == "payout_held"][-1])
        leg = held[-1].rsplit(":", 1)[1]
        ledger.row(f"ref:{held[-1]}|via:treasury", f"reward_fund_contract_{leg}", TREASURY, shares[leg], 20)
    await _sweep(mk)
    assert sorted(held) == sorted(f"ctrref:{cid}:{leg}" for leg in shares)
    assert await _state(mk, cid) == ("completed", "cancelled") and ledger.paid(cid) == {WORKER: Decimal(20), POSTER: Decimal(20)}


async def test_held_payouts_take_turns_when_there_are_more_than_one_question_holds(mk, ledger, monkeypatch):
    monkeypatch.setattr(reaper, "OWED_READ", 1)
    cids = [await _contract(mk, "cancelled", "submitted") for _ in range(2)]
    for cid in cids:
        await _sql(mk, "INSERT INTO contract_events (contract_id, seq, event_type, payload) VALUES (:c, 1, 'cancelling', '{\"owed\": true}')", c=cid)
        ledger.row(f"ref:ctrref:{cid}:refund|via:fee_collector", "transfer", FEES, POSTER, 30)
        await _later(mk, cid, 31)
        await _sweep(mk)
    assert [[e for e, _p in await _events(mk, cid)] for cid in cids] == [["cancelling", "payout_held"]] * 2
    ledger.row(f"ref:ctrref:{cids[1]}:refund|via:treasury", "reward_fund_contract_refund", TREASURY, POSTER, 70)
    for _ in range(60):
        if await _state(mk, cids[1]) == ("cancelled", "cancelled"):
            break
        await _sweep(mk)
    assert await _state(mk, cids[1]) == ("cancelled", "cancelled") and await _state(mk, cids[0]) == ("cancelled", "submitted")


@pytest.mark.parametrize("event, said, ended", [("cancelling", {}, "cancelled"), ("resolving", {"provider_pct": 50}, "completed")])
async def test_an_end_from_before_its_payout_was_owed_is_left_as_it_is(mk, ledger, event, said, ended):
    """Nothing finished such an end then: somebody may have paid it by hand, under a reference that nobody knows here."""
    cid = await _contract(mk, ended, "submitted")
    await _sql(mk, "INSERT INTO contract_events (contract_id, seq, event_type, actor_did, payload) VALUES (:c, 1, :e, 'x', CAST(:p AS JSONB))",
               c=cid, e=event, p=json.dumps(said))
    await _later(mk, cid, 60 * 24 * 30)
    await _sweep(mk)
    assert ledger.rows == [] and await _state(mk, cid) == (ended, "submitted")
    async with mk() as db:
        assert await held_release.waiting(db) == [], "and the administrators are not asked about it"


async def test_an_agents_own_transfers_never_keep_the_ledger_from_answering(mk, ledger):
    """However many of them name the payout's reference: they are not in the answer."""
    ledger.cap = 3
    cid = await _contract(mk, "cancelled", "submitted")
    await _sql(mk, "INSERT INTO contract_events (contract_id, seq, event_type, payload) VALUES (:c, 1, 'cancelling', '{\"owed\": true}')", c=cid)
    for _ in range(4):
        ledger.row(f"ref:ctrref:{cid}:refund", "transfer", WORKER, AUTHOR, 1)
    await _later(mk, cid, 31)
    await _sweep(mk)
    assert ledger.paid(cid) == {POSTER: FULL} and await _state(mk, cid) == ("cancelled", "cancelled")


async def test_two_rows_of_one_payout_are_one_payout(mk, ledger):
    """The fee account paid a part and the treasury the rest."""
    cid = await _contract(mk, "cancelled", "submitted")
    await _sql(mk, "INSERT INTO contract_events (contract_id, seq, event_type, actor_did, payload) VALUES (:c, 1, 'cancelling', :a, '{\"owed\": true}')",
               c=cid, a=WORKER)
    ledger.row(f"ref:ctrref:{cid}:refund|via:fee_collector", "transfer", FEES, POSTER, 30)
    ledger.row(f"ref:ctrref:{cid}:refund|via:treasury", "transfer", TREASURY, POSTER, 70)
    await _later(mk, cid, 31)
    await _sweep(mk)
    assert ledger.out(cid) == 70 and await _state(mk, cid) == ("cancelled", "cancelled")


@pytest.mark.parametrize("leaves_out", [True, False], ids=["left-out", "answered"])
async def test_a_transfer_of_an_agents_own_is_not_taken_for_a_payout(mk, ledger, leaves_out):
    """Anyone may write any text on a transfer of their own. A ledger of an earlier version answers with such a row too."""
    ledger.leaves_out = leaves_out
    cid = await _contract(mk, "cancelled", "submitted")
    await _sql(mk, "INSERT INTO contract_events (contract_id, seq, event_type, actor_did, payload) VALUES (:c, 1, 'cancelling', :a, '{\"owed\": true}')",
               c=cid, a=WORKER)
    for message in (f"ref:ctrref:{cid}:refund", f"ref:ctrref:{cid}:refund|via:treasury", f"ref:ctrref:{cid}:refund|via:fee_collector"):
        ledger.row(message, "transfer", WORKER, AUTHOR, 100)
    ledger.row(f"ref:ctrref:{cid}:refund|via:treasury", "reward_fund_contract_refund", TREASURY, POSTER, 100)
    ledger.rows[-1]["status"] = "failed"
    ledger.rows[-1]["receiver"] = "nobody"
    await _later(mk, cid, 31)
    await _sweep(mk)
    assert ledger.paid(cid).get(POSTER) == FULL and await _state(mk, cid) == ("cancelled", "cancelled")


@pytest.mark.parametrize("waiting", [{POSTER}, None], ids=["held", "unreadable"])
async def test_an_owed_split_waits_for_a_hold_on_the_client_and_an_owed_refund_does_not(mk, ledger, monkeypatch, waiting):
    async def purses(db, grace=None):
        return waiting
    monkeypatch.setattr(funds_hold, "waiting_purses", purses)
    split, refund, back = [await _contract(mk, s, "submitted") for s in ("completed", "cancelled", "completed")]
    for cid, event, said in ((split, "resolving", {"provider_pct": 50}), (refund, "cancelling", {}), (back, "resolving", {"provider_pct": 0})):
        await _sql(mk, "INSERT INTO contract_events (contract_id, seq, event_type, actor_did, payload) VALUES (:c, 1, :e, 'x', CAST(:p AS JSONB))",
                   c=cid, e=event, p=json.dumps({**said, "owed": True}))
        await _later(mk, cid, 31)
    await _sweep(mk)
    assert ledger.out(split) == 0 and ledger.paid(refund) == {POSTER: FULL} and ledger.paid(back) == {POSTER: FULL}
    waiting = set()
    await _sweep(mk)
    assert ledger.paid(split) == {WORKER: FULL / 2, POSTER: FULL / 2}


async def test_the_splits_that_wait_for_a_hold_leave_the_sweeps_read_to_the_others(mk, ledger, monkeypatch):
    async def purses(db, grace=None):
        return {POSTER}
    monkeypatch.setattr(funds_hold, "waiting_purses", purses)
    monkeypatch.setattr(reaper, "OWED_READ", 1, raising=False)
    split, refund = await _contract(mk, "completed", "submitted"), await _contract(mk, "cancelled", "submitted")
    for cid, event, said, ago in ((split, "resolving", {"provider_pct": 100}, 90), (refund, "cancelling", {}, 31)):
        await _sql(mk, "INSERT INTO contract_events (contract_id, seq, event_type, actor_did, payload) VALUES (:c, 1, :e, 'x', CAST(:p AS JSONB))",
                   c=cid, e=event, p=json.dumps({**said, "owed": True}))
        await _later(mk, cid, ago)
    await _sweep(mk)
    assert ledger.out(split) == 0 and ledger.paid(refund) == {POSTER: FULL}


async def test_a_split_without_its_share_on_record_is_not_guessed(mk, ledger):
    cid = await _contract(mk, "completed", "submitted")
    await _sql(mk, "INSERT INTO contract_events (contract_id, seq, event_type, payload) VALUES (:c, 1, 'resolving', '{\"owed\": true}')", c=cid)
    await _later(mk, cid, 31)
    await _sweep(mk)
    assert ledger.out(cid) == 0 and await _state(mk, cid) == ("completed", "submitted")


# ── a release on this registry, driven again ──────────────────────────────────────────────────

@pytest.mark.parametrize("ends", ["lost", "unanswered"])
@pytest.mark.parametrize("leg", ["m1:settle", "m1:settle_tpl"])
@pytest.mark.parametrize("by", ["the reaper", "the client"])
async def test_a_stopped_release_is_driven_again_and_each_share_is_paid_once(mk, ledger, by, leg, ends):
    cid = await _contract(mk, origin="template")
    ledger.ends[leg] = [ends]
    with pytest.raises(HTTPException):
        await _run(mk, v2_release, cid)
    assert await _state(mk, cid) == ("in_progress", "releasing")
    await _later(mk, cid, 60 * 24 * 2)
    ledger.forget()
    sent = ledger.out(cid)
    ledger.readable = False
    if by == "the client":
        assert "could not be asked" in await _no(mk, older_approve, cid, code=502)
    await _sweep(mk)
    assert ledger.out(cid) == sent and await _state(mk, cid) == ("in_progress", "releasing")
    ledger.readable = True
    await (_sweep(mk) if by == "the reaper" else _run(mk, older_approve, cid))
    assert ledger.paid(cid) == {WORKER: Decimal(95), AUTHOR: Decimal(5)} and await _state(mk, cid) == ("completed", "released")


async def test_a_release_the_ledger_shows_with_another_amount_is_held(mk, ledger):
    cid = await _contract(mk, "in_progress", "releasing")
    await _sql(mk, "INSERT INTO contract_events (contract_id, seq, event_type, actor_did, payload) VALUES (:c, 1, 'releasing', :a, '{\"seq\": 1}')",
               c=cid, a=POSTER)
    ledger.row(f"ref:ctrref:{cid}:m1:settle|via:fee_collector", "transfer", FEES, WORKER, 30)
    await _later(mk, cid, 31)
    for _ in range(2):
        await _sweep(mk)
        await _later(mk, cid, 31)
    assert [e for e, _p in await _events(mk, cid)] == ["releasing", "release_held"]
    assert ledger.out(cid) == 0 and await _state(mk, cid) == ("in_progress", "releasing")
    assert "held for an administrator" in await _no(mk, v2_cancel_by_worker, cid)


# ── the Guild's own second try ────────────────────────────────────────────────────────────────

async def _stopped_order(mk) -> str:
    """An order whose settlement stopped days ago."""
    await _sql(mk, "ALTER TABLE guild_work_orders ADD COLUMN IF NOT EXISTS resolved_worker_amt NUMERIC(30,10)")      # migration 0119
    oid, _cid = await _order(mk, "settling")
    await _sql(mk, "UPDATE guild_work_orders SET created_at = now() - interval '3 days' WHERE id = :c", c=oid)
    return oid


async def _guild_round(mk, oid) -> str:
    """One round of the Guild's reaper. The order's status afterwards."""
    async with mk() as db:
        await guild_reaper._sweep_stuck_money_states(db)
        return (await db.execute(text("SELECT status FROM guild_work_orders WHERE id = :i"), {"i": oid})).scalar()


@pytest.mark.parametrize("paid_before", [True, False])
async def test_the_guilds_reaper_asks_the_ledger_before_it_pays_a_stopped_order(mk, ledger, paid_before):
    oid = await _stopped_order(mk)
    if paid_before:
        ledger.row(f"ref:guildref:{oid}:settle|via:treasury", "reward_fund_guild_settle", TREASURY, WORKER, 100)
    before, ledger.readable = ledger.out(oid), False
    assert await _guild_round(mk, oid) == "settling" and ledger.out(oid) == before, "it waits while the ledger cannot be asked"
    ledger.readable = True
    assert await _guild_round(mk, oid) == "settled" and ledger.paid(oid) == {WORKER: FULL}


async def test_a_stopped_order_the_ledger_shows_with_another_amount_waits_for_the_rest(mk, ledger):
    """It stays as it is until the ledger shows what was due."""
    oid = await _stopped_order(mk)
    ledger.row(f"ref:guildref:{oid}:settle|via:fee_collector", "transfer", FEES, WORKER, 30)
    for _ in range(2):
        assert await _guild_round(mk, oid) == "settling" and ledger.out(oid) == 0
    ledger.row(f"ref:guildref:{oid}:settle|via:treasury", "reward_fund_guild_settle", TREASURY, WORKER, 70)
    assert await _guild_round(mk, oid) == "settled" and ledger.out(oid) == 70


@pytest.mark.parametrize("ends, sent", [("lost", FULL), ("unanswered", 0), ("broken", 0), ("elsewhere", 0), ("unsent", 0), ("refused", 0)])
async def test_a_stopped_order_whose_payout_is_not_confirmed_is_asked_about_again(mk, ledger, ends, sent):
    oid = await _stopped_order(mk)
    ledger.ends["settle"] = [ends]
    assert await _guild_round(mk, oid) == "settling" and ledger.out(oid) == sent
    ledger.forget()
    assert await _guild_round(mk, oid) == "settled" and ledger.paid(oid) == {WORKER: FULL}


async def test_a_stopped_order_whose_payee_is_refused_is_brought_before_an_administrator(mk, ledger):
    oid = await _stopped_order(mk)
    ledger.ends["settle"] = ["barred"]
    assert await _guild_round(mk, oid) == "disputed" and ledger.out(oid) == 0
