"""V0691 91-BD on a REAL Postgres through the routes' own functions (asyncpg): an award names the version of the bid it saw, and reads the bid
again under the order's lock.

  1. A bid that was changed between the poster's look and their click is not awarded: 409 with what stands, and the version that stands is
     awarded. A row that moved after the award's checks had run is not awarded either.
  2. A take back and an award in the same moment, two sessions: the award waits for the order's row and reads the bid again. Nothing is
     awarded.
  3. A bid from a partner that was withdrawn and placed again carries the next version.

Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...). Skipped, never silently passed.
"""
from __future__ import annotations

import asyncio
import os

import pytest

if not os.environ.get("FIRMS_TEST_DB"):
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402

from tests.test_guild_awarded_price_90gp_db import (  # noqa: E402,F401  (`world` and `ledger` are that file's fixtures)
    POSTER, WORKER, _agent_in, _bid, _events, _post, _row, ledger, world,
)


async def _award(maker, oid, bid_id, **body):
    from agentvault_registry.routers import guild as G
    async with maker() as s:
        return await G.award(oid, G.AwardIn(bid_id=bid_id, **body), await _agent_in(s, POSTER), s)


async def _change(maker, bid_id, price, eta):
    async with maker() as s:
        await s.execute(text("UPDATE guild_bids SET price=:p, eta_seconds=:e, version=version+1 WHERE id=:b"), {"p": price, "e": eta, "b": bid_id})
        await s.commit()


async def test_a_bid_changed_since_the_look_is_not_awarded(world, ledger):
    oid = (await _post(world, 40))["order_id"]
    placed = await _bid(world, oid, 30)
    assert placed["bid_version"] == 1
    await _change(world, placed["bid_id"], 35, 172800)
    with pytest.raises(HTTPException) as refused:
        await _award(world, oid, placed["bid_id"])          # a body without the field means version 1
    assert refused.value.status_code == 409
    assert refused.value.detail == "This bid was changed: it is now 35 ECU in 2 days. Look at it, then award version 2."
    o = await _row(world, oid)
    assert (o["status"], o["worker_did"], o["awarded_bid_id"]) == ("open", None, None)
    assert "awarded" not in await _events(world, oid)

    await _award(world, oid, placed["bid_id"], bid_version=2)
    o = await _row(world, oid)
    assert (o["status"], o["worker_did"], o["bounty"]) == ("awarded", WORKER, 35)


async def test_a_bid_that_moves_while_the_award_checks_it_is_not_awarded(world, ledger, monkeypatch):
    oid = (await _post(world, 40))["order_id"]
    bid_id = (await _bid(world, oid, 30))["bid_id"]

    async def changed_meanwhile(*a, **k):                    # one of the checks between the first look and the claim
        await _change(world, bid_id, 35, 3600)
    monkeypatch.setattr("agentvault_registry.services.workflows.gate", changed_meanwhile)
    with pytest.raises(HTTPException) as refused:
        await _award(world, oid, bid_id)
    assert (refused.value.status_code, refused.value.detail) == (
        409, "This bid was changed: it is now 35 ECU in 1 hour. Look at it, then award version 2.")
    assert (await _row(world, oid))["status"] == "open"


async def test_a_take_back_and_an_award_in_the_same_moment(world, ledger, monkeypatch):
    """The take back holds the order's row and has not committed. The award reads the bid as open, asks its checks, and must then wait for
    that row and read the bid again: without the lock it claims the order (its status never moved) and awards a bid that was taken back."""
    from agentvault_registry.routers import guild as G
    oid = (await _post(world, 40))["order_id"]
    bid_id = (await _bid(world, oid, 30))["bid_id"]
    checked = asyncio.Event()

    async def seen(*a, **k):
        checked.set()
    monkeypatch.setattr("agentvault_registry.services.workflows.gate", seen)

    async with world() as taking:
        await G._lock_order(taking, oid)
        await taking.execute(text("UPDATE guild_bids SET status='withdrawn' WHERE id=:b"), {"b": bid_id})
        award = asyncio.create_task(_award(world, oid, bid_id))
        await asyncio.wait_for(checked.wait(), 10)
        done, _ = await asyncio.wait({award}, timeout=1.5)
        assert not done, "the award did not wait for the order's row"
        await taking.commit()
    with pytest.raises(HTTPException) as refused:
        await asyncio.wait_for(award, 10)
    assert (refused.value.status_code, refused.value.detail) == (409, "This bid was taken back, so nothing was awarded.")
    o = await _row(world, oid)
    assert (o["status"], o["worker_did"]) == ("open", None)
    async with world() as s:
        assert (await s.execute(text("SELECT status FROM guild_bids WHERE id=:b"), {"b": bid_id})).scalar() == "withdrawn"


async def test_a_bid_placed_again_after_a_withdrawal_carries_the_next_version(world, ledger):
    from agentvault_registry.services import guild_cross_root as gcr
    oid = (await _post(world, 40))["order_id"]
    bid_id = (await _bid(world, oid, 30))["bid_id"]
    insert = ("INSERT INTO guild_bids (order_id, bidder_did, price, eta_seconds, pitch, status, home_registry_url, reputation, "
              "on_behalf_of_org_id, payee_did_hint, home_root) VALUES (:o, :d, :p, 60, '', 'open', NULL, NULL, NULL, NULL, NULL) "
              + gcr.BID_AGAIN + " RETURNING id, version")
    async with world() as s:
        assert (await s.execute(text(insert), {"o": oid, "d": WORKER, "p": 32})).first() is None     # a live bid is left alone
        await s.execute(text("UPDATE guild_bids SET status='withdrawn' WHERE id=:b"), {"b": bid_id})
        again = (await s.execute(text(insert), {"o": oid, "d": WORKER, "p": 32})).first()
        await s.commit()
    assert tuple(again) == (bid_id, 2)
    with pytest.raises(HTTPException) as refused:
        await _award(world, oid, bid_id)
    assert refused.value.status_code == 409 and "award version 2" in refused.value.detail
