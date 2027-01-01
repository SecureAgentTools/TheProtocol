"""92-UK2: the exchange's acts under an Idempotency-Key, through their routes on a REAL PostgreSQL. A treasury move that stopped
between its two legs goes on under the same key; an act that committed and then failed does not run a second time.

The ledger is stood in for by the mover of test_listing_treasury_limits_90sm_db (it keeps balances and honours its keys) and by
its rows, the store by the fake of test_idempotency_per_caller. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import inspect
import json
import os

import pytest

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from decimal import Decimal  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from fastapi import HTTPException, Response  # noqa: E402
from sqlalchemy import text  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.background_tasks import leader  # noqa: E402
from agentvault_registry.routers import exchange as ex  # noqa: E402
from agentvault_registry.services import exchange_service as xs  # noqa: E402
from agentvault_registry.services import forensic_readers  # noqa: E402
from agentvault_registry.services.idempotency import cache  # noqa: E402
from tests.test_idempotency_per_caller import FakeRedis  # noqa: E402
from tests.test_listing_treasury_limits_90sm_db import ELSEWHERE, OWNER, TREASURY, Mover, _settings  # noqa: E402
from tests.test_pack_hold_v0673_db import ORG, PAYER, world  # noqa: E402,F401


class Ledger(Mover):
    def __init__(self):
        super().__init__()
        self.balances = {TREASURY: Decimal("100"), PAYER: Decimal("100")}
        self.amounts, self.fails = {}, []          # fails: the ends of keys whose next move gets no answer

    async def move(self, src, dst, amount, reason, key):
        for end in list(self.fails):
            if key.endswith(end):
                self.fails.remove(end)
                raise self.error
        out = await super().move(src, dst, amount, reason, key)
        self.amounts[key] = amount
        return out


@pytest.fixture
async def venue(world, monkeypatch):
    ledger, store = Ledger(), FakeRedis()
    ledger.error = xs.MoverError(502, "exchange mover timeout")

    class Rows:
        def __init__(self, db):
            pass

        async def rows(self, *, attached_messages, **_kw):
            return [{"attached_message": m, "status": "completed", "amount": str(ledger.amounts[m[len("exref:"):]])}
                    for m in attached_messages if m[len("exref:"):] in ledger.amounts]

    async def _redis():
        return store

    async def _yes(*_a, **_k):
        return None

    monkeypatch.setattr(xs, "EXCHANGE_ENABLED", True)
    monkeypatch.setattr(xs, "ExchangeMover", lambda: ledger)
    monkeypatch.setattr(xs, "mover", ledger)
    monkeypatch.setattr(forensic_readers, "FrameReaders", Rows)
    monkeypatch.setattr(leader, "get_redis", _redis)
    monkeypatch.setenv("IDEMPOTENCY_DURABLE", "off")
    monkeypatch.setattr(ex, "enforce_agent_spend", _yes)
    monkeypatch.setattr(ex, "_permit_trades", _yes)
    async with world.mk() as db:
        db.add(models.ExchangeListing(id="L-UK", organization_id=ORG, symbol="UKA", display_name="UKA", total_shares=1000,
                                      treasury_agent_did=TREASURY, ipo_price=Decimal("1"), ipo_float=100, approved=True,
                                      status="trading", created_by_dev=OWNER))
        await db.commit()
    world.ledger, world.store = ledger, store
    return world


def _later(store):
    """Ninety seconds later: a claim that no kept attempt holds has run out, and the beat of a stopped request is gone."""
    for k in list(store.data):
        if k.endswith(":beat"):
            del store.data[k]
            continue
        try:
            rec = json.loads(store.data[k])
        except ValueError:
            continue
        if rec.get("pending") and not rec.get("kept"):
            del store.data[k]


def _answer_of(route):
    """The route's `response`, where it takes one (a tree without it is measured by the same tests)."""
    route = route.__wrapped__
    return {"response": Response()} if "response" in inspect.signature(route).parameters else {}


async def _transfer(venue, amount="60", key="uk-t-1"):
    """(status, answer or detail) of the treasury transfer route."""
    body = ex.TreasuryTransferRequest(dest_did=ELSEWHERE, amount=amount)
    async with venue.mk() as db:
        try:
            return 200, await ex.treasury_transfer.__wrapped__(ORG, "UKA", body, None, SimpleNamespace(id=OWNER), db, key,
                                                               **_answer_of(ex.treasury_transfer))
        except HTTPException as e:
            return e.status_code, e.detail
        except Exception as e:  # noqa: BLE001 - what the server would answer 500
            return 500, type(e).__name__


@pytest.mark.asyncio
async def test_a_transfer_whose_second_leg_got_no_answer_is_finished_under_its_key(venue):
    venue.ledger.fails.append(":in")
    first = await _transfer(venue)
    assert first[0] >= 500 and venue.ledger.balances[TREASURY] == Decimal("40"), first
    _later(venue.store)
    again = await _transfer(venue)
    assert again[0] == 200, again                                          # the balance of 40 is not asked for the 60 that left
    assert venue.ledger.balances[ELSEWHERE] == Decimal("60") and venue.ledger.balances[TREASURY] == Decimal("40")
    assert (await _transfer(venue))[0] == 200 and venue.ledger.balances[ELSEWHERE] == Decimal("60")   # kept, moved once


@pytest.mark.asyncio
async def test_a_limit_lowered_after_the_first_leg_does_not_keep_the_units_in_the_escrow(venue, monkeypatch):
    monkeypatch.setenv("AGENT_RBAC_MODE", "enforce")
    venue.ledger.fails.append(":in")
    first = await _transfer(venue)
    assert first[0] >= 500 and venue.ledger.balances[TREASURY] == Decimal("40"), first
    await _settings(venue, org_spend_ceiling_avt=30, procurement_limit_default=30)
    _later(venue.store)
    again = await _transfer(venue)
    assert again[0] == 200 and venue.ledger.balances[ELSEWHERE] == Decimal("60"), again
    other = await _transfer(venue, amount="40", key="uk-t-3")               # a move that has not started still asks them
    assert other[0] == 403 and venue.ledger.balances[TREASURY] == Decimal("40"), other


@pytest.mark.asyncio
async def test_a_transfer_that_stopped_without_an_answer_goes_on_under_its_key(venue):
    body = ex.TreasuryTransferRequest(dest_did=ELSEWHERE, amount="60")
    payload = {"org_id": ORG, "symbol": "UKA", **body.model_dump()}
    await cache.begin_attempt("exchange.treasury_transfer", "uk-t-2", payload, principal=ex.developer_caller(OWNER))
    running = await _transfer(venue, key="uk-t-2")
    assert running[0] == 422 and venue.ledger.legs == {}, running          # it still runs: nothing else starts
    _later(venue.store)
    done = await _transfer(venue, key="uk-t-2")
    assert done[0] == 200 and venue.ledger.balances[ELSEWHERE] == Decimal("60"), done


@pytest.mark.asyncio
async def test_a_transfer_without_the_units_is_refused_and_its_key_stays_free(venue):
    refused = await _transfer(venue, amount="101", key="uk-t-3")
    assert refused[0] == 409 and "insufficient treasury" in refused[1] and venue.ledger.legs == {}, refused
    venue.ledger.balances[TREASURY] = Decimal("200")
    assert (await _transfer(venue, amount="101", key="uk-t-3"))[0] == 200


async def _buy(venue, qty=5, key="uk-b-1"):
    async with venue.mk() as db:
        try:
            return 200, await ex.ipo_buy.__wrapped__("L-UK", ex.IpoBuyRequest(qty=qty), None, SimpleNamespace(did=PAYER), db, key,
                                                     **_answer_of(ex.ipo_buy))
        except HTTPException as e:
            return e.status_code, e.detail
        except Exception as e:  # noqa: BLE001
            return 500, type(e).__name__


async def _purchases(venue):
    async with venue.mk() as db:
        return (await db.execute(text("SELECT count(*) FROM exchange_ipo_purchases"))).scalar_one()


@pytest.mark.asyncio
async def test_a_launch_purchase_that_failed_after_its_commit_is_not_bought_again(venue):
    venue.ledger.error = RuntimeError("the worker met an error")
    venue.ledger.fails.append(":dep")
    first = await _buy(venue)
    assert first[0] == 500 and await _purchases(venue) == 1, first
    _later(venue.store)
    again = await _buy(venue)
    assert again[0] >= 400 and await _purchases(venue) == 1, again
    assert (await _buy(venue, key="uk-b-2"))[0] == 200 and await _purchases(venue) == 2      # a new key is a new purchase


@pytest.mark.asyncio
async def test_a_launch_purchase_refused_before_its_row_keeps_no_key(venue):
    refused = await _buy(venue, qty=101, key="uk-b-3")
    assert refused[0] == 409 and await _purchases(venue) == 0, refused
    async with venue.mk() as db:
        await db.execute(text("UPDATE exchange_listings SET ipo_float = 200 WHERE id = 'L-UK'"))
        await db.commit()
    venue.ledger.balances[PAYER] = Decimal("500")
    assert (await _buy(venue, qty=101, key="uk-b-3"))[0] == 200
