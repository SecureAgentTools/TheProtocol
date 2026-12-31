"""V0687 87-SP2: an organization's agent ends the payout of a Guild order that is held with it, on a REAL PostgreSQL through the function of its own
door, beside the administrators' route.

  - `replay`: the units are sent on to the worker once more, under the key of their first transfer, and the order is settled. Nothing is sent when
    a record says that they arrived, nor while this registry would answer from what it keeps under that key;
  - `return`: the units go from the agent to the organization's treasury once, and not at all when they had come back to the escrow already. The
    rest of the bounty follows, and the order is closed unpaid;
  - the records are asked first, and an ending they contradict is refused. Where none settles it, the agent looks at the worker's account first;
  - both doors see the same payout: a decision made at one is the only ending at the other. A replay and a return are attempts, and keep the
    other endings out only while their request may be running. A return that has moved units is only finished, at either door, whatever has
    become of the agent;
  - units that an exchange converted for the worker are never taken back and never sent again;
  - who may use the door is as before.

Each for both payouts an order can have. The ledger is the double of test_held_release_v0686_db, with the two moves by which an agent's units reach
its organization; what is kept under a transfer's key is kept as the registry's own route keeps it. Skipped unless ORGS_TEST_DB names a throwaway
database it may WIPE.
"""
from __future__ import annotations

import asyncio
import json
import os
from decimal import Decimal

import httpx
import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from tests.test_contract_split_remote_v0686_db import GATEWAY, market  # noqa: E402,F401
from tests.test_contract_units_move_once_v0686_db import AUTHOR, FULL, POSTER, REMOTE, TREASURY, _no, _run, _sql, body_of, install, mk  # noqa: E402,F401
from tests.test_guild_split_v0687_db import _row, _status, _trail, board  # noqa: E402,F401
from tests.test_held_guild_payout_v0687_db import (DUE, NOT_PAID, PAID, STAGE, Frame, _back, _both_refused, _brought, _end, _end_unlooked,  # noqa: E402,F401
                                                   _left, _moved, _out, _pass, _pay, _payable, _records, _rest, each, told)
from tests.test_held_release_v0686_db import CONVERTED, LOCKED, UNKNOWN  # noqa: E402
from tests.test_mirrored_contract_v0686_db import WORKER, _agent, _request  # noqa: E402

from fastapi import HTTPException  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.background_tasks import leader  # noqa: E402
from agentvault_registry.routers import org_commission as door  # noqa: E402
from agentvault_registry.routers.teg_integration import CrossRegistryTransferRequest  # noqa: E402
from agentvault_registry.services import admin_audit, funds_hold, held_ending, held_payout, org_treasury  # noqa: E402
from agentvault_registry.services import backlog as backlog_service  # noqa: E402
from agentvault_registry.services.exchange_service import EXCHANGE_ESCROW_SENTINEL as THROUGH  # noqa: E402
from agentvault_registry.services.forensic_outflow import EXCHANGE_ESCROW as HUB  # noqa: E402
from agentvault_registry.services.idempotency import cache  # noqa: E402
from agentvault_registry.services.ledger_unavailable import MARKER, SENTENCE  # noqa: E402

ORG, SCOPE = "org-of-the-poster", "teg.cross-registry-transfer"
REPLAY, RETURN = "replay", "return"
A_DAY = 24 * 60
MAY_RUN = "that request may still be running"
BEGUN = "Its return to the organization has begun, and only that can be finished."
ROUTE = "7d2f7c3e-0c53-4a6b-9a55-0d8c0f6a9b11"       # of the transfer that became an exchange, and what its answer says of it
CONVERTS = f"FX route egress to registry-there failed post-conversion; 8.25 BCU parked at did:theprotocol:there:fx-router (route_id={ROUTE})"
# How the ledger refuses a move before anything moves: by its own words
REFUSALS = {"held": (423, "agent_funds_held: the account's funds are held (hold fh_1); nothing was moved"),
            "suspended": (403, "agent_suspended: the account is suspended and cannot move units; nothing was moved"),
            "gated": (503, f"{MARKER} {SENTENCE}")}
# What it answers where a move may have been made, or still be made
NOT_KNOWN = {"broken": (500, "Internal Server Error"), "elsewhere": (409, "exchange/move: a move with this key is still running"),
             "late": (408, "Request Timeout")}


class Desk(Frame):
    """The ledger, with the moves through the exchange's escrow, and what this registry keeps under the key of every transfer it was asked for: a
    claim while the request runs, then its answer, and nothing once that answer proves that nothing moved."""

    def __init__(self):
        super().__init__()
        self.payer, self.asked, self.kept, self.kept_readable = AUTHOR, [], {}, True

    def forget(self) -> None:
        super().forget()
        self.kept.clear()

    def keeps(self, answer) -> None:
        """What the registry holds for the last transfer."""
        (name, kept), = self.kept.items()
        self.kept[name] = json.dumps({"body_hash": json.loads(kept)["body_hash"], **answer})

    async def redis(self):
        return _Kept(self.kept) if self.kept_readable else None

    async def get(self, url, **kw):
        if "/admin/exchange/balance/" not in str(url):
            return await super().get(url, **kw)
        return httpx.Response(200, json={"balance": "12"}, request=httpx.Request("GET", str(url)))

    async def post(self, url, **kw):
        if str(url).endswith("/admin/exchange/move"):
            return await self.moved(str(url), body_of(kw))
        if str(url).endswith("/teg/cross-registry-transfer"):
            return await self.carried(str(url), kw)
        return await super().post(url, **kw)

    async def moved(self, url, body):
        """One move with the exchange's escrow on one side. One that is done is answered from its row for good."""
        request = httpx.Request("POST", url)
        message, out = f"exref:{body['idempotency_key']}", body["to_did"] == THROUGH
        ends = (self.ends.get("remit_out" if out else "remit_in") or ["ok"]).pop(0)
        pause = self.pauses.pop("remit_out" if out else "remit_in", None)
        if pause is not None:
            pause.reached.set()
            await pause.go.wait()
        if not any(r["attached_message"] == message for r in self.rows):
            if ends in REFUSALS:
                code, why = REFUSALS[ends]
                return httpx.Response(code, json={"detail": why}, request=request)
            if ends == "refused":
                why = "exchange/move transfer failed: Insufficient balance" if out else "exchange_escrow solvency gate: it holds less than that"
                return httpx.Response(400, json={"detail": why}, request=request)
            if ends in NOT_KNOWN:
                code, why = NOT_KNOWN[ends]
                return httpx.Response(code, json={"detail": why}, request=request)
            if ends == "unanswered":
                raise httpx.ReadTimeout(ends, request=request)
            self.row(message, body["reason"], *(HUB if did == THROUGH else did for did in (body["from_did"], body["to_did"])), body["amount"])
            if ends == "lost":
                raise httpx.ReadTimeout(ends, request=request)
        return httpx.Response(200, json={"status": "completed"}, request=request)

    async def carried(self, url, kw):
        """The agent's own transfer, as this registry's route answers it."""
        headers, body, made = {k.lower(): v for k, v in kw["headers"].items()}, body_of(kw), len(self.transfers)
        key, caller = headers["idempotency-key"], cache.agent_caller(self.payer)
        self.asked.append((headers["authorization"], key, body["receiver_did"], body["amount"]))
        name = cache._cache_key(SCOPE, key, caller)
        record = {"body_hash": cache._record_hash(caller, {**CrossRegistryTransferRequest(**body).model_dump(mode="json"), "backend": None})}
        self.kept.setdefault(name, json.dumps({**record, "pending": True}))
        if (self.ends.get("transfer") or [""])[0].startswith("converted"):
            return self.converted(url, body, name, record)
        try:
            answer = await super().post(url, **kw)
        except httpx.ConnectError:      # never sent
            del self.kept[name]
            raise
        finally:
            if len(self.transfers) > made:
                tid = f"x-{len(self.transfers)}"
                self.sent[-1]["transfer_id"] = self.debits[-1]["transaction_id"] = tid
                self.kept[name] = json.dumps({**record, "response": {"status": "completed", "transfer_id": tid}})
        if answer.status_code == 500:
            self.kept[name] = json.dumps({**record, "error": {"status_code": 500, "detail": "Internal Server Error"}})
        elif answer.status_code == 200 and answer.json()["status"] == "failed":
            del self.kept[name]
        return answer

    def converted(self, url, body, name, record):
        """The transfer became an exchange. Its units left the agent's account, were converted for the worker, and wait at the gateway of the
        worker's side. "converted late": the registry says so after the payout stopped waiting for it."""
        late = self.ends["transfer"].pop(0) == "converted late"
        self.spend("x-exchange", "did:theprotocol:here:fx-router", body["amount"], sender=self.payer)
        self.kept[name] = json.dumps({**record, "error": {"status_code": 409, "detail": CONVERTS}})
        request = httpx.Request("POST", url)
        if late:
            raise httpx.ReadTimeout("late", request=request)
        return httpx.Response(409, request=request, json={"error": {"detail": CONVERTS, "type": "http_error"}, "type": "about:blank", "title": "Conflict",
                                                          "status": 409, "detail": CONVERTS, "instance": "/api/v1/teg/cross-registry-transfer"})


class _Kept(dict):
    async def get(self, name):
        return dict.get(self, name)


@pytest.fixture
async def ledger(board, mk, monkeypatch):
    """Two agents of an organization, whose orders its own treasury posts."""
    async with mk() as db:
        org = await db.get(models.Organization, ORG)
        if org is None:
            org = models.Organization(id=ORG, name="Posters", slug=ORG, owner_id=1, settings={}, treasury_agent_did=POSTER)
            db.add(org)
        org.is_active = True
        await db.flush()
        for did in (AUTHOR, WORKER):
            agent = await _agent(db, did)
            agent.organization_id, agent.status = ORG, "active"
        await db.commit()
    desk = install(monkeypatch, Desk())
    monkeypatch.setattr(leader, "get_redis", desk.redis)
    return desk


# ── a payout that is held with the agent ──────────────────────────────────────────────────────

async def _held(mk, ledger, leg, ends="unanswered", *, at="transfer", minutes=6) -> str:
    """The organization's agent pays, and the transfer (or the leg named) ends this way, this many minutes ago."""
    oid = await _payable(mk, leg)
    ledger.ends[at] = [ends]
    assert "held for admin review" in await _no(mk, _pay(leg, AUTHOR), oid, code=502)
    await _pass(mk, ledger, oid, minutes)
    return oid


async def _stayed(mk, ledger, leg, ends="refused", *, minutes=0) -> str:
    """The transfer was refused, with the proof that nothing moved, and then the way back to the escrow ended this way."""
    ledger.ends["transfer"] = ["failed"]
    return await _held(mk, ledger, leg, ends, at=f"{STAGE[leg]}_return", minutes=minutes)


async def _by(db, oid, ending, checked=False, who=AUTHOR, org=ORG):
    """The agent ends it. `checked`: it has looked at the worker's account, and says so."""
    return await door.end_held_payout(body=door.OrgHeldPayoutIn(ending=ending, checked=checked), request=_request(), org_id=org, oid=oid,
                                      agent=await _agent(db, who), db=db)


async def _asked_to_look(mk, oid, ending) -> str:
    """The ending is refused for one reason: the agent has not said that it looked at the worker's account. What it is told."""
    before = await _left(mk, oid)
    with pytest.raises(HTTPException) as e:
        await _run(mk, _by, oid, ending)
    detail = e.value.detail
    assert e.value.status_code == 409 and isinstance(detail, dict) and detail["error"] == held_ending.UNCHECKED, detail
    assert await _left(mk, oid) == before, "nothing has changed"
    for words in ("Look at the worker's account on its own registry. If the units are there, an administrator ends this payout as paid.",
                  "If they are not, send the ending again and say that you have checked."):
        assert words in detail["message"], detail["message"]
    return detail["message"]


async def _refused(mk, oid, *words, code=409) -> None:
    """Either ending, also after a look, and nothing has changed."""
    before = await _left(mk, oid)
    for ending in (REPLAY, RETURN):
        said = await _no(mk, _by, oid, ending, True, code=code)
        assert all(w in said for w in words), (ending, said)
    assert await _left(mk, oid) == before


def _remitted(ledger) -> list:
    """What went from an agent to the organization, by its moves."""
    return [(r["sender"], r["receiver"], Decimal(r["amount"])) for r in ledger.rows if str(r["attached_message"]).startswith("exref:")]


def _home(leg) -> list:
    """The payout's units, from the agent to the organization's treasury, once."""
    return [(AUTHOR, HUB, DUE[leg]), (HUB, POSTER, DUE[leg])]


def _given_back(leg) -> dict:
    """The payout's units left the escrow, and the rest of the bounty went to the organization."""
    return {**_out(leg, AUTHOR), "held_return_rest": [(POSTER, FULL - DUE[leg])]}


async def _ended(mk, ledger, oid, leg, ending, transfer=None) -> None:
    """How the order and everybody's units stand after this ending."""
    status, tied, fee, trail = await _left(mk, oid)
    last = trail[-1] if ending == REPLAY else trail[-2]
    assert last[:2] == ("settled" if ending == REPLAY else "stage_returned", AUTHOR) and last[2]["ending"] == ending
    if ending != REPLAY:    # V0688 87-FU: the order's own record that its bounty is back, written after the money moved
        assert trail[-1][:2] == ("refunded", AUTHOR) and Decimal(trail[-1][2]["refund"]) == FULL
        async with mk() as s:
            assert await backlog_service._bounty_back(s, oid) is True, "a backlog item linked to this order does not read a refund owed"
    if ending == REPLAY:
        assert (status, tied, fee) == ("settled", transfer, FULL - DUE[leg] if leg == "settle" else None)
        assert _moved(ledger, oid) == {**_out(leg, AUTHOR), **_rest(leg)} and _remitted(ledger) == []
    else:
        assert (status, tied, fee) == ("cancelled", None, None)
        assert _moved(ledger, oid) == _given_back(leg) and _remitted(ledger) == _home(leg)


# ── replay: sent on once more ─────────────────────────────────────────────────────────────────

@each
async def test_units_that_stayed_are_sent_on_under_the_key_of_their_first_transfer(mk, ledger, told, leg):
    """At once, and without a look: the first transfer's answer proves that it moved nothing."""
    oid, due = await _stayed(mk, ledger, leg), DUE[leg]
    assert await _run(mk, _by, oid, REPLAY) == {"ok": True, "order_id": oid, "status": "settled", "ending": REPLAY, "amount": float(due),
                                                "records": "The units were sent on now, with transfer x-1."}
    assert ledger.asked == [("Bearer the-callers-own", held_payout.KEYS[leg].format(oid), REMOTE, f"{due:.10f}")] * 2, "the same request, twice"
    assert ledger.transfers == [(REMOTE, due)]
    await _ended(mk, ledger, oid, leg, REPLAY, "x-1")
    what = {"ending": REPLAY, "amount": f"{due:.10f}"}
    ruled = {"resolution": "split_paid", "worker": what["amount"], "poster": f"{FULL - due:.10f}"} if leg == "dispute_payout" else {}
    assert (await _trail(mk, oid))[-2:] == [("held_payout_ending", AUTHOR, {**what, "leg": leg}),
                                            ("settled", AUTHOR, {**what, "via": "held_payout", "payee": REMOTE, **ruled})]
    assert told.stakes == ([(oid, REMOTE, "release")] if leg == "settle" else []), "a ruling had decided about the stake"
    assert [(kind, key) for kind, _oid, _data, key in told.events] == [("GuildOrderSettled", f"guild-settled-{oid}")]
    assert (await _row(mk, "contracts", "origin_ref", oid))["status"] == "completed"
    await _refused(mk, oid, "Order is settled: no payout of it is held")


@each
async def test_the_units_go_to_the_account_that_the_order_names(mk, ledger, leg):
    """The account of the worker's organization, with the first transfer and with the replay."""
    oid, firm = await _payable(mk, leg), "did:theprotocol:there:firm"
    await _sql(mk, "UPDATE guild_work_orders SET payee_did = :p WHERE id = :o", p=firm, o=oid)
    ledger.ends.update({"transfer": ["failed"], f"{STAGE[leg]}_return": ["refused"]})
    await _no(mk, _pay(leg, AUTHOR), oid, code=502)
    await _run(mk, _by, oid, REPLAY)
    assert ledger.asked[0] == ledger.asked[1] and ledger.transfers == [(firm, DUE[leg])]


# 91-AR: an order's payment carries its number, so the ledger's own row says what became of it, with or without the kept answer
BY_THE_NOTE = "The ledger debited the payer for transfer x-1, and the payee's ledger confirmed the credit."


async def _from_before(mk, oid) -> None:
    """The claim as it was written before the note: the records are then asked without one."""
    await _sql(mk, "UPDATE guild_order_events SET payload = payload - 'note' WHERE order_id = :o", o=oid)


@each
async def test_the_note_lets_the_ledger_say_it_when_the_kept_answer_is_gone(mk, ledger, leg):
    oid = await _held(mk, ledger, leg, "lost")
    ledger.forget()
    assert await _no(mk, _by, oid, RETURN, True) == f"This payout can only be ended by replay. {BY_THE_NOTE}"
    assert _remitted(ledger) == []


@each
async def test_units_that_arrived_are_not_sent_again(mk, ledger, leg):
    """Only the transfer's answer was lost on its way to the agent's door: this registry kept it."""
    oid = await _held(mk, ledger, leg, "lost")
    before = await _left(mk, oid)
    assert await _no(mk, _by, oid, RETURN, True) == f"This payout can only be ended by replay. {BY_THE_NOTE}"
    assert await _left(mk, oid) == before and _remitted(ledger) == []
    said = await _run(mk, _by, oid, REPLAY)
    assert said["records"] == BY_THE_NOTE and len(ledger.asked) == 1
    await _ended(mk, ledger, oid, leg, REPLAY, "x-1")


@each
@pytest.mark.parametrize("how, transfer", [("converted", None), ("noted", "x-noted")])
async def test_no_other_record_of_their_arrival_lets_them_be_sent_again(mk, ledger, leg, how, transfer):
    oid = await _held(mk, ledger, leg)
    if how == "converted":
        ledger.keeps(CONVERTED)
    else:
        await _sql(mk, "UPDATE guild_work_orders SET payout_transfer_id = 'x-noted' WHERE id = :o", o=oid)
    ledger.kept_readable = how == "converted"      # what a record says already needs no other
    assert "can only be ended by replay" in await _no(mk, _by, oid, RETURN, True)
    await _run(mk, _by, oid, REPLAY)
    assert len(ledger.asked) == 1
    await _ended(mk, ledger, oid, leg, REPLAY, transfer)


@each
@pytest.mark.parametrize("kept", ["claim", "locked", "unknown", "unmatched"])
async def test_nothing_is_sent_under_a_key_this_registry_still_answers_for(mk, ledger, leg, kept):
    """It would give the answer it keeps and send nothing, whatever the agent has looked at. The units can go back."""
    oid = await _held(mk, ledger, leg)
    if kept == "unmatched":      # written before a record named its caller
        (_name, record), = ledger.kept.items()
        ledger.kept = {cache._unscoped_cache_key(SCOPE, held_payout.KEYS[leg].format(oid)): record}
    elif kept != "claim":
        ledger.keeps(LOCKED if kept == "locked" else UNKNOWN)
    for checked in (False, True):
        said = await _no(mk, _by, oid, REPLAY, checked)
        assert said.endswith("This registry does not send the same transfer again within a day. Look at the worker's account on its own registry. If the "
                             "units are there, an administrator ends this payout as paid. If they are not, end it by return."), said
        assert ("x-kept" in said) == (kept in ("locked", "unknown"))
    await _asked_to_look(mk, oid, RETURN)
    await _run(mk, _by, oid, RETURN, True)
    assert len(ledger.asked) == 1
    await _ended(mk, ledger, oid, leg, RETURN)


@each
async def test_units_that_stayed_go_back_while_the_key_is_kept_for_another_reason(mk, ledger, leg):
    """The refusal of the first transfer proves that they stayed, and somebody used the key since."""
    oid = await _stayed(mk, ledger, leg)
    ledger.kept[cache._unscoped_cache_key(SCOPE, held_payout.KEYS[leg].format(oid))] = "{}"
    said = await _no(mk, _by, oid, REPLAY, True)
    assert said == ("Its units were not sent on to the worker. This registry does not send the same transfer again within a day. End it by return.")
    await _run(mk, _by, oid, RETURN)
    await _ended(mk, ledger, oid, leg, RETURN)


@each
@pytest.mark.parametrize("minutes, looks", [(22 * 60, False), (23 * 60 + 5, True), (3 * A_DAY, True)])
async def test_a_free_key_says_that_nothing_went_through_for_a_day(mk, ledger, leg, minutes, looks):
    """This registry would still know of a transfer it was asked for within the day. Of an older one nobody knows anything."""
    oid = await _held(mk, ledger, leg, minutes=minutes)
    ledger.forget()
    if looks:
        assert (await _asked_to_look(mk, oid, REPLAY)).startswith("No record says whether the transfer went through. Look at")
    await _run(mk, _by, oid, REPLAY, looks)
    assert ledger.transfers == [(REMOTE, DUE[leg])]
    assert [data.get("checked") for kind, _by_, data in await _trail(mk, oid) if kind == "held_payout_ending"] == [True if looks else None]
    await _ended(mk, ledger, oid, leg, REPLAY, "x-1")


@each
async def test_the_day_begins_with_the_last_time_they_were_sent(mk, ledger, leg):
    oid = await _held(mk, ledger, leg, minutes=20 * 60)
    ledger.forget()
    ledger.ends["transfer"] = ["unanswered"]
    await _no(mk, _by, oid, REPLAY, code=502)
    await _pass(mk, ledger, oid, 20 * 60)
    ledger.forget()
    await _run(mk, _by, oid, REPLAY)
    await _ended(mk, ledger, oid, leg, REPLAY, "x-1")


@each
async def test_a_payment_that_may_have_carried_them_is_looked_at_first(mk, ledger, leg):
    """The answer that was kept is gone, and the agent's account shows a payment of the same amount."""
    oid = await _held(mk, ledger, leg, "lost")
    await _from_before(mk, oid)
    ledger.forget()
    for ending in (REPLAY, RETURN):
        said = await _asked_to_look(mk, oid, ending)
        assert f"The payer's account sent the same amount in that time: x-1 to {REMOTE} at 20" in said and "a step of an exchange" not in said
    await _run(mk, _by, oid, RETURN, True)      # its word counts
    await _ended(mk, ledger, oid, leg, RETURN)


@each
async def test_a_payment_at_the_time_of_a_later_attempt_is_looked_at_as_well(mk, ledger, leg):
    oid = await _held(mk, ledger, leg, minutes=20 * 60)
    await _from_before(mk, oid)
    ledger.forget()
    ledger.ends["transfer"] = ["lost"]
    await _no(mk, _by, oid, REPLAY, code=502)
    await _pass(mk, ledger, oid, 6)
    ledger.forget()
    assert f"The payer's account sent the same amount in that time: x-1 to {REMOTE} at 20" in await _asked_to_look(mk, oid, RETURN)


# ── units that an exchange converted ──────────────────────────────────────────────────────────

@each
@pytest.mark.parametrize("ends, minutes", [("converted", 6), ("converted late", 6), ("converted", A_DAY)])
async def test_units_that_were_converted_for_the_worker_are_never_sent_again_or_taken_back(mk, ledger, leg, ends, minutes):
    """They wait at a gateway for their delivery, and the worker's account does not show them. While this registry keeps the transfer's answer it says
    so; after that the transfer that was noted when the order came before the administrators does, or the payout's own event."""
    oid = await _held(mk, ledger, leg, ends, minutes=minutes)
    if minutes < A_DAY:
        assert "are delivered from the gateway of the payee's side: FX route egress" in await _no(mk, _by, oid, RETURN, True)
    else:
        ledger.forget()
    await _brought(mk, ledger, oid)
    await _pass(mk, ledger, oid, A_DAY)
    ledger.forget()
    noted = ROUTE if minutes < A_DAY else None
    why = f"Transfer {ROUTE} is recorded for it." if noted else (
        "Its transfer was answered: the units were converted for the worker. They are delivered from the gateway of the worker's side and never return to "
        "the account they were sent from.")
    assert await _no(mk, _by, oid, RETURN, True) == f"This payout can only be ended by replay. {why}"
    assert await _no(mk, _end, oid, NOT_PAID) == f"This payout can only be ended as paid. {why}"
    assert (await _run(mk, _by, oid, REPLAY))["records"] == why
    assert len(ledger.asked) == 1, "nothing is sent again"
    await _ended(mk, ledger, oid, leg, REPLAY, noted)


@each
@pytest.mark.parametrize("ends", ["converted", "converted late"])
async def test_a_replay_whose_units_are_converted_is_the_payment(mk, ledger, leg, ends):
    oid = await _brought(mk, ledger, await _stayed(mk, ledger, leg))
    ledger.ends["transfer"] = [ends]
    if ends == "converted late":
        await _no(mk, _by, oid, REPLAY, code=502)
        await _pass(mk, ledger, oid, 6)
        assert "can only be ended by replay" in await _no(mk, _by, oid, RETURN, True)
        assert "can only be ended as paid" in await _no(mk, _end, oid, NOT_PAID)
    said = await _run(mk, _by, oid, REPLAY)
    assert said["records"] == f"This registry kept the transfer's answer, and the units are delivered from the gateway of the payee's side: {CONVERTS}."
    assert len(ledger.asked) == 2, "the first time they were sent, and once more"
    await _ended(mk, ledger, oid, leg, REPLAY, ROUTE)


@each
async def test_a_payment_to_somebody_else_may_be_a_step_of_an_exchange(mk, ledger, leg):
    """Nobody knows any more what became of the transfer: the agent's account shows that the same amount went to a gateway's account."""
    oid = await _held(mk, ledger, leg, "converted late", minutes=A_DAY)
    ledger.forget()
    said = await _asked_to_look(mk, oid, RETURN)
    assert "sent the same amount in that time: x-exchange to did:theprotocol:here:fx-router at 20" in said
    assert "What did not go to the payee itself may be a step of an exchange, whose units can still wait at a gateway." in said


# ── a replay that does not end it ─────────────────────────────────────────────────────────────

@each
@pytest.mark.parametrize("then", [REPLAY, RETURN])
async def test_a_replay_that_provably_moved_nothing_leaves_both_endings_open(mk, ledger, leg, then):
    oid = await _stayed(mk, ledger, leg)
    ledger.ends["transfer"] = ["failed"]
    assert await _no(mk, _by, oid, REPLAY) == ("Nothing changed: the units were not sent on (the receiving registry refused it (no funds moved)). The "
                                              "payout is still held with you, and either ending can be chosen.")
    assert (await _trail(mk, oid))[-1] == ("held_ending_failed", AUTHOR, {"ending": REPLAY, "amount": f"{DUE[leg]:.10f}", "leg": leg})
    await _run(mk, _by, oid, then)      # at once
    await _ended(mk, ledger, oid, leg, then, "x-1")


@each
async def test_a_refused_replay_says_nothing_about_the_transfer_before_it(mk, ledger, leg):
    """Whether the first one went through is as unknown as it was."""
    oid = await _held(mk, ledger, leg)
    ledger.forget()
    ledger.ends["transfer"] = ["unsent"]
    assert "Nothing changed: the units were not sent on (the transfer did not answer (ConnectError))" in await _no(mk, _by, oid, REPLAY)
    await _asked_to_look(mk, oid, RETURN)


@each
async def test_of_two_replays_in_a_row_the_refusal_of_the_second_is_its_own(mk, ledger, leg):
    """The first one's outcome stays unknown, also when its units had provably stayed before it."""
    oid = await _stayed(mk, ledger, leg)
    ledger.ends["transfer"] = ["unanswered", "failed"]
    await _no(mk, _by, oid, REPLAY, code=502)
    await _pass(mk, ledger, oid, 2)
    ledger.forget()
    assert "Nothing changed" in await _no(mk, _by, oid, REPLAY)
    assert f"less than {held_ending.QUIET_MINUTES} minutes ago, and {MAY_RUN}" in await _no(mk, _by, oid, RETURN, True)
    await _pass(mk, ledger, oid, 6)
    await _asked_to_look(mk, oid, RETURN)
    await _run(mk, _by, oid, RETURN, True)
    await _ended(mk, ledger, oid, leg, RETURN)


@each
@pytest.mark.parametrize("ends, again", [("unanswered", MAY_RUN), ("elsewhere", MAY_RUN), ("broken", "within a day"), ("lost", None)])
async def test_a_replay_without_an_answer_keeps_the_other_endings_out_while_it_may_run(mk, ledger, leg, ends, again):
    """Nobody knows whether the units went: the records say what came of it, and then nobody is bound any more."""
    oid = await _brought(mk, ledger, await _stayed(mk, ledger, leg))
    ledger.ends["transfer"] = [ends]
    said = await _no(mk, _by, oid, REPLAY, code=502)
    assert said.startswith("Whether the units reached the worker is not known: ") and "Send an ending again in 5 minutes: the records are asked first" in said
    busy = f"is being ended by replay, and {MAY_RUN}. Try again a little later."
    assert busy in await _no(mk, _by, oid, RETURN, True)
    await _both_refused(mk, oid, busy)      # the administrators wait as well
    if again is not None:
        assert again in await _no(mk, _by, oid, REPLAY, True)
    await _pass(mk, ledger, oid, 6)
    if ends == "lost":
        assert "can only be ended as paid" in await _no(mk, _end, oid, NOT_PAID)
        assert "can only be ended by replay" in await _no(mk, _by, oid, RETURN, True)
        await _run(mk, _end, oid, PAID)
        assert (await _left(mk, oid))[:2] == ("settled", "x-1") and len(ledger.transfers) == 1
    else:
        await _run(mk, _end, oid, NOT_PAID)
        assert ledger.took(oid) == DUE[leg] and await _status(mk, oid) == "disputed" and ledger.transfers == []


@each
async def test_a_replay_whose_answer_was_lost_is_finished_at_once(mk, ledger, leg):
    """The same ending may follow a replay: the registry knows by then that the units went."""
    oid = await _stayed(mk, ledger, leg)
    ledger.ends["transfer"] = ["lost"]
    await _no(mk, _by, oid, REPLAY, code=502)
    await _run(mk, _by, oid, REPLAY)
    assert ledger.transfers == [(REMOTE, DUE[leg])] and len(ledger.asked) == 2
    assert [(kind, data.get("ending")) for kind, _who, data in (await _trail(mk, oid))[-3:]] == [
        ("held_payout_ending", REPLAY), ("held_payout_ending", REPLAY), ("settled", REPLAY)], "each attempt with its own event"
    await _ended(mk, ledger, oid, leg, REPLAY, "x-1")


@each
async def test_a_refused_replay_frees_nothing_while_another_one_runs(mk, ledger, monkeypatch, leg):
    """The same request came twice within a moment. The first one never reached the transfer's route, and the second one's transfer is running."""
    oid, sends, carried = await _brought(mk, ledger, await _stayed(mk, ledger, leg)), asyncio.Event(), ledger.carried
    waits = [asyncio.Event()]

    async def unsent_first(url, kw):
        if waits:
            first = waits.pop()
            sends.set()
            await first.wait()
            raise httpx.ConnectError("no connection", request=httpx.Request("POST", url))
        return await carried(url, kw)
    monkeypatch.setattr(ledger, "carried", unsent_first)
    held = waits[0]
    one = asyncio.create_task(_run(mk, _by, oid, REPLAY))
    await asyncio.wait_for(sends.wait(), 20)
    way = ledger.pause("transfer")
    two = asyncio.create_task(_run(mk, _by, oid, REPLAY))
    await asyncio.wait_for(way.reached.wait(), 20)
    held.set()
    with pytest.raises(HTTPException) as e:
        await asyncio.wait_for(one, 20)
    assert "Nothing changed: the units were not sent on" in e.value.detail
    assert MAY_RUN in await _no(mk, _by, oid, RETURN, True)
    await _both_refused(mk, oid, MAY_RUN)
    way.go.set()
    await asyncio.wait_for(two, 20)
    assert [kind for kind, _who, _data in await _trail(mk, oid)][-4:] == ["held_payout_ending", "held_payout_ending", "held_ending_failed", "settled"]
    await _ended(mk, ledger, oid, leg, REPLAY, "x-1")


@each
async def test_a_replay_that_is_sent_later_keeps_them_out_for_its_own_time(mk, ledger, leg):
    oid = await _brought(mk, ledger, await _stayed(mk, ledger, leg))
    ledger.ends["transfer"] = ["unanswered", "unanswered"]
    await _no(mk, _by, oid, REPLAY, code=502)
    await _pass(mk, ledger, oid, 2)
    ledger.forget()
    await _no(mk, _by, oid, REPLAY, code=502)
    await _pass(mk, ledger, oid, 4)      # six minutes after the first, four after the second
    assert MAY_RUN in await _no(mk, _by, oid, RETURN, True)
    await _both_refused(mk, oid, MAY_RUN)
    await _pass(mk, ledger, oid, 2)
    await _run(mk, _by, oid, RETURN, True)
    await _ended(mk, ledger, oid, leg, RETURN)


@each
@pytest.mark.parametrize("ends", ["lost", "unsent", "broken"])
@pytest.mark.parametrize("who", ["the agent", "an administrator"])
async def test_a_replay_that_stopped_after_its_transfer_is_finished_without_another(mk, ledger, told, leg, ends, who):
    """The worker has the units, and what else the escrow owes is not confirmed: the poster's part of a ruling, or the worker's stake."""
    oid = await _brought(mk, ledger, await _stayed(mk, ledger, leg))
    await _sql(mk, "UPDATE guild_bids SET stake_escrow_ref = 'guildref:x:stake' WHERE order_id = :o", o=oid)
    stops = "split_poster" if leg == "dispute_payout" else f"stake_release:{REMOTE[-12:]}"
    ledger.ends[stops] = [ends]
    said = await _no(mk, _by, oid, REPLAY, code=502)
    assert "is being ended by replay, but what else the order's escrow owes is not confirmed" in said and "Send the same ending again in 5 minutes" in said, said
    assert (await _left(mk, oid))[:2] == ("disputed", "x-1") and told.events == []
    await _pass(mk, ledger, oid, 6)
    ledger.forget()
    assert "can only be ended by replay. Transfer x-1 is recorded for it." in await _no(mk, _by, oid, RETURN, True)
    assert "can only be ended as paid. Transfer x-1 is recorded for it." in await _no(mk, _end, oid, NOT_PAID)
    await (_run(mk, _by, oid, REPLAY) if who == "the agent" else _run(mk, _end, oid, PAID))
    owed = {"split_poster": [(POSTER, FULL - DUE[leg])]} if leg == "dispute_payout" else {"stake_release": [(REMOTE, Decimal(10))]}
    assert _moved(ledger, oid) == {**_out(leg, AUTHOR), **owed} and ledger.transfers == [(REMOTE, DUE[leg])], "each once"
    assert await _status(mk, oid) == "settled" and len(told.events) == 1


# ── return: to the organization ───────────────────────────────────────────────────────────────

@each
async def test_units_that_stayed_go_to_the_organization_and_the_order_is_closed_unpaid(mk, ledger, told, leg):
    oid, due = await _stayed(mk, ledger, leg), DUE[leg]
    assert await _run(mk, _by, oid, RETURN) == {"ok": True, "order_id": oid, "status": "cancelled", "ending": RETURN, "amount": float(due),
                                                "records": "Its units were not sent on to the worker."}
    await _ended(mk, ledger, oid, leg, RETURN)
    what = {"ending": RETURN, "amount": f"{due:.10f}"}
    assert (await _trail(mk, oid))[-3:-1] == [("held_payout_ending", AUTHOR, {**what, "leg": leg}),
                                              ("stage_returned", AUTHOR, {**what, "via": "held_payout", "to": POSTER})]
    (kind, order, data, _key), = told.events
    assert (kind, order, Decimal(data["refund"]), data["via"]) == ("GuildOrderCancelled", oid, FULL, "held_payout")
    assert told.stakes == ([(oid, REMOTE, "release")] if leg == "settle" else [])
    assert (await _row(mk, "contracts", "origin_ref", oid))["status"] == "cancelled" and ledger.transfers == []
    await _refused(mk, oid, "Order is cancelled: no payout of it is held")


@each
async def test_units_that_had_come_back_are_not_taken_from_the_agent(mk, ledger, leg):
    """The transfer provably failed, the escrow took its units back, and only that was not confirmed."""
    oid = await _stayed(mk, ledger, leg, "broken", minutes=6)
    name = next(r for r in ledger.rows if STAGE[leg] in r["attached_message"])["attached_message"].partition("|")[0].rpartition(":")[2]
    ledger.row(f"ref:guildref:{oid}:{STAGE[leg]}_return:{name}", "treasury_guild_escrow", AUTHOR, TREASURY, DUE[leg])
    for checked in (False, True):
        assert await _no(mk, _by, oid, REPLAY, checked) == ("The worker was not paid by this payout. Its units are back in the escrow. End it by return.")
    said = await _run(mk, _by, oid, RETURN)
    assert (said["status"], said["amount"], said["records"]) == ("cancelled", float(DUE[leg]), "Its units are back in the escrow.")
    assert _remitted(ledger) == [] and ledger.transfers == []
    assert _moved(ledger, oid) == {**_out(leg, AUTHOR), f"{STAGE[leg]}_return": [(TREASURY, DUE[leg])], "held_return_rest": [(POSTER, FULL)]}


@each
@pytest.mark.parametrize("what", ["its transfer", "its way back"])
async def test_a_payout_that_stopped_just_now_is_waited_for(mk, ledger, leg, what):
    """A request of it may still be moving the units, so nothing else moves them in the meantime."""
    oid = await (_held(mk, ledger, leg, minutes=0) if what == "its transfer" else _stayed(mk, ledger, leg, "broken"))
    await _refused(mk, oid, f"was acted on less than {held_ending.QUIET_MINUTES} minutes ago, and {MAY_RUN}. Try again a little later.")
    await _pass(mk, ledger, oid, 6)
    await _run(mk, _by, oid, RETURN, what == "its transfer")
    await _ended(mk, ledger, oid, leg, RETURN)


@each
async def test_where_no_record_settles_it_the_agent_looks_first(mk, ledger, leg):
    oid = await _held(mk, ledger, leg, minutes=A_DAY)
    ledger.forget()
    assert (await _asked_to_look(mk, oid, RETURN)).startswith("No record says whether the transfer went through. Look at")
    ledger.ends["remit_out"] = ["lost"]
    await _no(mk, _by, oid, RETURN, True, code=502)
    assert (await _trail(mk, oid))[-1] == ("held_payout_ending", AUTHOR, {"ending": RETURN, "checked": True, "amount": f"{DUE[leg]:.10f}", "leg": leg})
    await _pass(mk, ledger, oid, 6)
    await _run(mk, _by, oid, RETURN)      # it was chosen after a look, and is only finished
    await _ended(mk, ledger, oid, leg, RETURN)


@each
@pytest.mark.parametrize("stayed", [True, False])
async def test_when_the_agent_no_longer_holds_the_units_nothing_changes(mk, ledger, leg, stayed):
    oid = await (_stayed if stayed else _held)(mk, ledger, leg)
    if not stayed:
        ledger.forget()
    ledger.ends["remit_out"] = ["refused"]
    said = await _no(mk, _by, oid, RETURN, not stayed)
    assert said == (f"Nothing changed: the units did not come back from your account (insufficient agent balance: has 12, needs {DUE[leg]:.10f}). The "
                    f"payout is still held, and " + ("it can be ended by return once the units can be taken back from your account." if stayed
                                                     else "either ending can be chosen.")), said
    assert (await _trail(mk, oid))[-1][0] == "held_ending_failed" and await _status(mk, oid) != "cancelled" and _moved(ledger, oid) == _out(leg, AUTHOR)
    await _run(mk, _by, oid, REPLAY)      # the other ending, at once
    await _ended(mk, ledger, oid, leg, REPLAY, "x-1")


async def _stopped(mk, ledger, leg, at, ends) -> str:
    """The agent returns a payout whose units had stayed with it, and one step of that ends this way."""
    oid = await _brought(mk, ledger, await _stayed(mk, ledger, leg))
    ledger.ends[at] = [ends]
    said = await _no(mk, _by, oid, RETURN, code=502)
    assert ("what else the order's escrow owes is not confirmed" if at == "held_return_rest" else
            "Whether the units came back from your account is not known") in said and "Send the same ending again in 5 minutes" in said, said
    return oid


@each
@pytest.mark.parametrize("at, ends", [("remit_out", "lost"), ("remit_in", "lost"), ("remit_in", "unanswered"), ("remit_in", "refused"),
                                      ("remit_in", "held"), ("remit_in", "gated")])
async def test_a_return_that_has_moved_the_units_is_only_finished(mk, ledger, leg, at, ends):
    """They have left the agent's account, and may not have reached the organization. The ledger shows the first, whoever asks."""
    oid = await _stopped(mk, ledger, leg, at, ends)
    waits = f"is being ended by return, and {MAY_RUN}"
    await _refused(mk, oid, waits)
    await _both_refused(mk, oid, waits)
    await _pass(mk, ledger, oid, 6)
    ledger.forget()
    for checked in (False, True):
        assert await _no(mk, _by, oid, REPLAY, checked) == f"The worker was not paid by this payout. {BEGUN} End it by return."
    assert await _no(mk, _end, oid, PAID) == f"The worker was not paid by this payout. {BEGUN} End it as not paid."
    said = await _run(mk, _by, oid, RETURN)
    assert said["records"] == f"{BEGUN} It is finished: the organization has the whole bounty back, and the order is closed unpaid."
    await _ended(mk, ledger, oid, leg, RETURN)


@each
@pytest.mark.parametrize("ends", ["unanswered", *NOT_KNOWN])
@pytest.mark.parametrize("then", [REPLAY, RETURN, NOT_PAID])
async def test_a_return_that_moved_nothing_binds_nobody_for_long(mk, ledger, leg, ends, then):
    """Whether it did was not known. The records say that the units stayed, and any ending that fits that may follow, at either door."""
    oid = await _stopped(mk, ledger, leg, "remit_out", ends)
    await _refused(mk, oid, MAY_RUN)
    await _pass(mk, ledger, oid, 6)
    if then == NOT_PAID:
        await _run(mk, _end_unlooked, oid, NOT_PAID)
        assert await _status(mk, oid) == "disputed" and _moved(ledger, oid) == {**_out(leg, AUTHOR), **_back(leg)} and _remitted(ledger) == []
    else:
        await _run(mk, _by, oid, then)
        await _ended(mk, ledger, oid, leg, then, "x-1")


@each
@pytest.mark.parametrize("other", [{"sender": WORKER}, {"receiver": REMOTE}, {"amount": "1"}, {"status": "failed"}])
async def test_only_the_agents_own_payment_to_the_hub_says_that_a_return_has_begun(mk, ledger, leg, other):
    """Anyone can write the reference of a return on a payment of their own."""
    oid = await _brought(mk, ledger, await _stayed(mk, ledger, leg))
    first = f"exref:{org_treasury._remit_ref(ORG, AUTHOR, held_payout.RETURNED_BY.format(oid))}:out"
    ledger.row(first, "exchange_move", AUTHOR, HUB, DUE[leg])
    assert BEGUN in await _no(mk, _by, oid, REPLAY, True), "this one is"
    ledger.rows[-1].update(other)
    await _run(mk, _by, oid, REPLAY, True)
    assert await _status(mk, oid) == "settled"


@each
async def test_whether_a_return_has_begun_is_not_told_from_a_part_of_the_rows(mk, ledger, leg):
    """More rows carry its reference than one answer holds, and the agent's own payment is not among those it holds."""
    oid = await _brought(mk, ledger, await _stayed(mk, ledger, leg))
    first = f"exref:{org_treasury._remit_ref(ORG, AUTHOR, held_payout.RETURNED_BY.format(oid))}:out"
    for sender in (WORKER, AUTHOR):
        ledger.row(first, "exchange_move", sender, HUB, DUE[leg])
    ledger.cap = 1
    unread = "could not be asked what it holds for this payout, so nothing was changed"
    await _refused(mk, oid, unread, code=503)
    for ending in (PAID, NOT_PAID):
        assert unread in await _no(mk, _end, oid, ending, code=503)


GONE = {"left": "UPDATE agents SET organization_id = NULL WHERE did = :a",
        "switched off": "UPDATE agents SET status = 'revoked' WHERE did = :a",
        "closed": "UPDATE organizations SET is_active = false WHERE id = (SELECT organization_id FROM agents WHERE did = :a)"}


@each
@pytest.mark.parametrize("gone", GONE)
@pytest.mark.parametrize("at, ends", [("remit_out", "lost"), ("remit_in", "refused"), ("held_return_rest", "lost"), ("held_return_rest", "broken")])
async def test_an_administrator_finishes_a_return_whose_agent_is_gone(mk, ledger, told, leg, at, ends, gone):
    """It left the organization, or was switched off, or the organization was closed. The units have left the agent, and the treasury is still the
    organization's."""
    oid = await _stopped(mk, ledger, leg, at, ends)
    await _pass(mk, ledger, oid, 6)
    ledger.forget()
    await _sql(mk, GONE[gone], a=AUTHOR)
    said = await _run(mk, _end_unlooked, oid, NOT_PAID)
    assert {k: said[k] for k in ("status", "ending", "amount", "records")} == {
        "status": "cancelled", "ending": NOT_PAID, "amount": f"{DUE[leg]:.10f}",
        "records": f"{BEGUN} It is finished: the organization has the whole bounty back, and the order is closed unpaid."}
    assert _moved(ledger, oid) == _given_back(leg) and _remitted(ledger) == _home(leg), "each once"
    status, _tied, _fee, trail = await _left(mk, oid)
    assert status == "cancelled" and trail[-2] == ("stage_returned", "admin:3", {"via": "held_payout", "ending": NOT_PAID, "amount": f"{DUE[leg]:.10f}",
                                                                                 "to": POSTER}) and trail[-1][0] == "refunded"
    assert len(told.events) == 1 and (await _records(mk, oid))[0][:2] == ("stuck_payout", "CLOSED")


@each
@pytest.mark.parametrize("act, ending, how", [(_by, RETURN, "by return"), (_end, NOT_PAID, "as not paid")], ids=["agent", "administrator"])
@pytest.mark.parametrize("ends, code", [("unanswered", 502), ("suspended", 502), ("gated", 503)])
async def test_a_return_that_stops_again_on_its_way_is_finished_by_the_next_attempt(mk, ledger, leg, act, ending, how, ends, code):
    oid = await _stopped(mk, ledger, leg, "remit_in", "unanswered")
    await _pass(mk, ledger, oid, 6)
    ledger.forget()
    ledger.ends["remit_in"] = [ends]
    said = await _no(mk, act, oid, ending, code=code)
    assert said == (f"{MARKER} {SENTENCE}" if ends == "gated" else
                    f"The payout of Guild order {oid} is being ended {how}, but whether its units have reached the organization is not confirmed: the ledger "
                    f"refused or did not answer (HTTP 502). Send the same ending again in 5 minutes: the ledger is asked first.")
    assert await _status(mk, oid) == "disputed" and _remitted(ledger) == _home(leg)[:1]
    await _pass(mk, ledger, oid, 6)
    ledger.forget()
    await _run(mk, act, oid, ending)
    assert await _status(mk, oid) == "cancelled" and _moved(ledger, oid) == _given_back(leg) and _remitted(ledger) == _home(leg)


@each
@pytest.mark.parametrize("act, ending", [(_by, RETURN), (_end, NOT_PAID)], ids=["agent", "administrator"])
async def test_a_return_is_not_closed_on_another_rest_than_is_due(mk, ledger, told, leg, act, ending):
    """The ledger shows another amount under the rest's reference than this return leaves of the bounty. Nothing is added to it, and the order stays."""
    oid = await _stopped(mk, ledger, leg, "remit_in", "unanswered")
    await _pass(mk, ledger, oid, 6)
    ledger.forget()
    ledger.row(f"ref:guildref:{oid}:held_return_rest|via:treasury", "reward_fund_guild_settle", TREASURY, POSTER, Decimal(1))
    said = await _no(mk, act, oid, ending, code=502)
    assert "what else the order's escrow owes is not confirmed" in said and f"shows 1 under guildref:{oid}:held_return_rest" in said, said
    assert await _status(mk, oid) == "disputed" and told.events == []
    assert _moved(ledger, oid)["held_return_rest"] == [(POSTER, Decimal(1))] and _remitted(ledger) == _home(leg)


@each
async def test_a_return_of_units_that_had_come_back_is_finished_with_the_rest(mk, ledger, leg):
    """Nothing was to be taken from the agent, and the bounty's way to the organization was not confirmed."""
    oid = await _brought(mk, ledger, await _stayed(mk, ledger, leg, "broken"))
    name = next(r for r in ledger.rows if STAGE[leg] in r["attached_message"])["attached_message"].partition("|")[0].rpartition(":")[2]
    ledger.row(f"ref:guildref:{oid}:{STAGE[leg]}_return:{name}", "treasury_guild_escrow", AUTHOR, TREASURY, DUE[leg])
    ledger.ends["held_return_rest"] = ["lost"]
    await _no(mk, _by, oid, RETURN, code=502)
    await _pass(mk, ledger, oid, 6)
    ledger.forget()
    assert BEGUN in await _no(mk, _end, oid, PAID)
    await _run(mk, _end_unlooked, oid, NOT_PAID)
    assert await _status(mk, oid) == "cancelled" and _remitted(ledger) == []
    assert _moved(ledger, oid) == {**_out(leg, AUTHOR), **_back(leg), "held_return_rest": [(POSTER, FULL)]}


@each
@pytest.mark.parametrize("ends", REFUSALS)
@pytest.mark.parametrize("then", [REPLAY, NOT_PAID])
async def test_a_return_that_the_ledger_refuses_changes_nothing(mk, ledger, leg, ends, then):
    """A hold on the agent's account, its suspension, or a ledger that records nothing right now: said in the ledger's own words, and every ending
    is open at once."""
    oid, (code, why) = await _brought(mk, ledger, await _stayed(mk, ledger, leg)), REFUSALS[ends]
    ledger.ends["remit_out"] = [ends]
    said = await _no(mk, _by, oid, RETURN, code=503 if code == 503 else 409)
    assert said == (why if code == 503 else f"Nothing changed: the units did not come back from your account ({why}). The payout is still held, and it can "
                                            f"be ended by return once the units can be taken back from your account.")
    assert (await _trail(mk, oid))[-1][0] == "held_ending_failed" and _moved(ledger, oid) == _out(leg, AUTHOR) and _remitted(ledger) == []
    await (_run(mk, _by, oid, REPLAY) if then == REPLAY else _run(mk, _end_unlooked, oid, NOT_PAID))
    assert await _status(mk, oid) == ("settled" if then == REPLAY else "disputed")


@each
@pytest.mark.parametrize("ends", ["lost", "unsent", "broken"])
async def test_a_return_that_stopped_at_the_rest_of_the_bounty_is_finished(mk, ledger, told, leg, ends):
    oid = await _stayed(mk, ledger, leg)
    ledger.ends["held_return_rest"] = [ends]
    said = await _no(mk, _by, oid, RETURN, code=502)
    assert "is being ended by return, but what else the order's escrow owes is not confirmed" in said and "Send the same ending again in 5 minutes" in said, said
    assert told.events == [] and await _status(mk, oid) != "cancelled"
    await _pass(mk, ledger, oid, 6)
    ledger.forget()
    await _run(mk, _by, oid, RETURN)
    assert len(told.events) == 1
    await _ended(mk, ledger, oid, leg, RETURN)


@each
async def test_a_late_answer_does_not_close_an_order_that_is_closed(mk, ledger, told, leg):
    """The first call waits for the ledger so long that the same ending, sent again, is done before it."""
    oid = await _stayed(mk, ledger, leg)
    rest = ledger.pause("held_return_rest")
    slow = asyncio.create_task(_run(mk, _by, oid, RETURN))
    await asyncio.wait_for(rest.reached.wait(), 20)
    await _pass(mk, ledger, oid, 6)
    await _run(mk, _by, oid, RETURN)
    before = await _left(mk, oid)
    rest.go.set()
    with pytest.raises(HTTPException) as e:
        await asyncio.wait_for(slow, 20)
    assert e.value.status_code == 409 and "has ended in the meantime" in e.value.detail, e.value.detail
    assert await _left(mk, oid) == before and len(told.events) == 1
    await _ended(mk, ledger, oid, leg, RETURN)


# ── one payout, two doors ─────────────────────────────────────────────────────────────────────

@each
@pytest.mark.parametrize("ending", [PAID, NOT_PAID])
async def test_what_an_administrator_chose_is_the_only_ending_at_the_agents_door(mk, ledger, leg, ending):
    oid = await _brought(mk, ledger, await _held(mk, ledger, leg))
    await _sql(mk, "UPDATE guild_bids SET stake_escrow_ref = 'guildref:x:stake' WHERE order_id = :o", o=oid)
    owed = "split_poster" if leg == "dispute_payout" else f"stake_release:{REMOTE[-12:]}"
    ledger.ends[owed if ending == PAID else f"{STAGE[leg]}_return"] = ["lost"]
    await _no(mk, _end, oid, ending, code=502)
    how = "as paid" if ending == PAID else "as not paid"
    await _refused(mk, oid, f"is being ended {how}, and {MAY_RUN}")
    await _pass(mk, ledger, oid, 6)
    ledger.forget()
    await _refused(mk, oid, f"is being ended {how}: only that ending may follow")
    await _run(mk, _end, oid, ending)
    await _refused(mk, oid, "Order is settled: no payout of it is held" if ending == PAID else f"The payout of Guild order {oid} is not held.")
    assert _remitted(ledger) == [] and len(ledger.asked) == 1


@each
@pytest.mark.parametrize("ending", [REPLAY, RETURN])
async def test_what_the_agent_ended_is_over_for_the_administrators(mk, ledger, leg, ending):
    """With the record that the registry had filed for them."""
    oid = await _brought(mk, ledger, await _stayed(mk, ledger, leg))
    assert [r[:2] for r in await _records(mk, oid)] == [("stuck_payout", "OPEN")]
    await _run(mk, _by, oid, ending)
    await _both_refused(mk, oid, "is not held")
    assert await _records(mk, oid) == [("stuck_payout", "CLOSED", "DISMISSED", None)]


@each
@pytest.mark.parametrize("first, second, said", [((_by, RETURN, True), (_end, NOT_PAID), "is not held"), ((_by, REPLAY, True), (_end, NOT_PAID), "is not held"),
                                                 ((_end, NOT_PAID), (_by, RETURN, True), "is not held"), ((_by, RETURN, True), (_by, REPLAY, True), "no payout of it is held"),
                                                 ((_by, REPLAY, True), (_by, RETURN, True), "no payout of it is held")])
async def test_of_two_endings_at_once_one_is_made(mk, ledger, leg, first, second, said):
    """The first one reads the records while the second one is made."""
    oid = await _brought(mk, ledger, await _held(mk, ledger, leg))
    ledger.forget()
    looking = ledger.pause("look")
    act, *how = first
    slow = asyncio.create_task(_run(mk, act, oid, *how))
    await asyncio.wait_for(looking.reached.wait(), 20)
    act, *how = second
    await _run(mk, act, oid, *how)
    looking.go.set()
    with pytest.raises(HTTPException) as e:
        await asyncio.wait_for(slow, 20)
    assert e.value.status_code == 409 and said in e.value.detail, e.value.detail
    assert [p["ending"] for kind, _who, p in await _trail(mk, oid) if kind == "held_payout_ending"] == [how[0]]
    units = len(_remitted(ledger)) / 2 + len(ledger.transfers) + (ledger.took(oid) > 0)
    assert units == 1, "they went one way"


@each
@pytest.mark.parametrize("ending, at", [(REPLAY, "transfer"), (RETURN, "remit_out"), (RETURN, "held_return_rest")])
async def test_the_same_ending_sent_twice_at_once_is_made_once(mk, ledger, told, leg, ending, at):
    oid = await _stayed(mk, ledger, leg)
    way = ledger.pause(at)
    slow = asyncio.create_task(_run(mk, _by, oid, ending))
    await asyncio.wait_for(way.reached.wait(), 20)
    for other in (REPLAY, RETURN):
        assert f"is being ended by {ending}, and {MAY_RUN}" in await _no(mk, _by, oid, other, True)
    way.go.set()
    await asyncio.wait_for(slow, 20)
    assert len(told.events) == 1
    await _ended(mk, ledger, oid, leg, ending, "x-1")


# ── nothing changes without a whole answer ────────────────────────────────────────────────────

@each
async def test_nothing_changes_while_the_records_cannot_be_read(mk, ledger, leg):
    oid = await _held(mk, ledger, leg)
    unread = "could not be asked what it holds for this payout, so nothing was changed. Try again later."
    for what in ("readable", "out_readable", "kept_readable"):
        setattr(ledger, what, False)
        await _refused(mk, oid, unread, code=503)
        setattr(ledger, what, True)
    assert _moved(ledger, oid) == _out(leg, AUTHOR) and _remitted(ledger) == [] and len(ledger.asked) == 1
    await _asked_to_look(mk, oid, RETURN)


@each
@pytest.mark.parametrize("ending, stayed", [(REPLAY, True), (RETURN, True), (REPLAY, False)])
async def test_only_what_goes_to_the_worker_waits_while_the_organizations_funds_are_held(mk, ledger, monkeypatch, leg, ending, stayed):
    """As its payout would have waited. Units that stayed can go back, and a payout that arrived is ended."""
    asked = []

    async def gate(db, payer, payee, site):
        asked.append((payer, payee, site))
        raise HTTPException(423, detail="the organization's funds are held")
    oid = await (_stayed(mk, ledger, leg) if stayed else _held(mk, ledger, leg, "lost"))
    monkeypatch.setattr(funds_hold, "payout_gate", gate)
    before = await _left(mk, oid)
    if ending == REPLAY and stayed:
        assert await _no(mk, _by, oid, ending, code=423) == "the organization's funds are held"
        assert asked == [(POSTER, REMOTE, "guild_held_payout")] and await _left(mk, oid) == before
    else:
        await _run(mk, _by, oid, ending)
        assert asked == []
        await _ended(mk, ledger, oid, leg, ending, "x-1")


@each
async def test_where_a_split_was_begun_beside_it_an_administrator_ends_it(mk, ledger, leg):
    """The order has paid more than its bounty then, and who keeps what is not the agent's to say."""
    oid = await _brought(mk, ledger, await _stayed(mk, ledger, leg))
    for to, part in ((GATEWAY, "split_worker_xfge"), (POSTER, "split_poster")):
        ledger.row(f"ref:guildref:{oid}:{part}|via:treasury", "reward_fund_guild_settle", TREASURY, to, 50)
    await _refused(mk, oid, f"The payout of Guild order {oid} can only be ended by an administrator. Its units were not sent on to the worker. A split of the "
                            f"order was begun beside this payout: the ledger shows 50 for the worker and 50 for the poster.")
    await _run(mk, _end_unlooked, oid, NOT_PAID)
    assert ledger.took(oid) == DUE[leg] and await _status(mk, oid) == "disputed"


# ── who may use the door ──────────────────────────────────────────────────────────────────────

async def test_only_the_agent_it_is_held_with_ends_it(mk, ledger):
    for leg in DUE:
        oid = await _stayed(mk, ledger, leg)
        assert await _no(mk, _by, oid, RETURN, True, WORKER) == "no payout of this order is held with this agent"
        assert await _no(mk, _by, oid, RETURN, True, AUTHOR, "another", code=403) == "only the organization's own agents commission for it"
    assert await _no(mk, _by, "gwo_none", RETURN, True, code=404) == "No such work order for this organization"


@each
async def test_a_payout_that_names_no_agent_is_for_the_administrators(mk, ledger, leg):
    """Its request was cut off before it said with whom the units are."""
    oid = await _payable(mk, leg)
    way = ledger.pause("transfer")
    act = asyncio.create_task(_run(mk, _pay(leg, AUTHOR), oid))
    await asyncio.wait_for(way.reached.wait(), 20)
    act.cancel()
    await asyncio.gather(act, return_exceptions=True)
    await _pass(mk, ledger, oid, 6)
    await _refused(mk, oid, "is not held")
    await _brought(mk, ledger, oid)
    await _refused(mk, oid, "no payout of this order is held with this agent")
    await _run(mk, _end, oid, NOT_PAID)
    assert ledger.took(oid) == DUE[leg] and await _status(mk, oid) == "disputed"


async def test_the_organizations_record_keeps_how_its_agent_ended_it(mk, ledger, monkeypatch):
    noted = []

    async def note(db, **kw):
        noted.append(kw)
    monkeypatch.setattr(admin_audit, "log_admin_action", note)
    oid = await _held(mk, ledger, "settle")
    await _asked_to_look(mk, oid, RETURN)
    assert noted == []
    await _run(mk, _by, oid, RETURN, True)
    (entry,) = noted
    assert (entry["action"], entry["actor_id"], entry["target_type"], entry["target_id"]) == ("org.work_order_held_payout_ended", AUTHOR, "organization", ORG)
    assert {k: entry["details"][k] for k in ("order_id", "ending", "checked", "door")} == {"order_id": oid, "ending": RETURN, "checked": True, "door": "agent"}


async def test_an_order_without_a_held_payout_has_nothing_to_end(mk, ledger):
    for leg in DUE:
        oid = await _payable(mk, leg)
        await _refused(mk, oid, f"Order is {await _status(mk, oid)}: no payout of it is held" if leg == "settle" else "no payout of it is held")
    assert ledger.asked == [] and ledger.rows == []
