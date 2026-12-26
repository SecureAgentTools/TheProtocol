"""V0688 87-TC: what the independent read of the order found in the end of a treaty (REAL PostgreSQL).

Finding 2: an administrator's `paid` under a new treaty keeps a new room, and the room's act rewrites the contract's treaty stamp; the receipt of the
release (`milestone_released`) must name the stamp that paid it, not the one the contract carried before.
Finding 3: the step that cancels a contract whose treaty is over decides that nothing was handed in before the contract is locked; it asks again after.
"""
from __future__ import annotations

import os
from decimal import Decimal

import pytest

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from tests import _treaty_guild as g  # noqa: E402
from tests._treaty_contracts import contract, contract_world, delivered, end_held, events, kinds, milestones, sweep  # noqa: E402,F401  (fixture)
from tests._treaty_guild import WORKER, guild_world  # noqa: E402,F401  (fixture)
from tests.test_a2a_cross_root_v0686_db import frame, mk, world  # noqa: E402,F401  (fixtures)

D = Decimal


@pytest.mark.asyncio
async def test_the_receipt_of_a_release_under_a_new_treaty_names_the_stamp_that_paid_it(contract_world):
    w = contract_world
    cid = await delivered(w, seqs=(1,))
    await g.severed_here(w)
    assert await sweep(w) == {"returned": 1}
    await g.sql(w, "UPDATE contracts SET cross_root = jsonb_set(cross_root, '{treaty}', '\"the-treaty-of-before\"') WHERE id = :c", c=cid)
    stamp_before = (await contract(w, cid))["cross_root"]
    await g.a_new_treaty(w)
    await end_held(w, cid, "paid")
    stamp_now = (await contract(w, cid))["cross_root"]
    assert stamp_now != stamp_before and stamp_before["treaty"] == "the-treaty-of-before", "the room kept under the new treaty rewrote the stamp"
    receipts = [says for kind, _who, says in await events(w, cid) if kind == "milestone_released"]
    assert len(receipts) == 1 and receipts[0].get("cross_root") == stamp_now, receipts


@pytest.mark.asyncio
async def test_a_contract_with_work_handed_in_is_not_cancelled_by_the_step_that_found_it_with_none(contract_world):
    """The decision that nothing was handed in is read again once the contract is locked: a milestone handed in between the two is work."""
    from agentvault_registry.services import contract_cross_root as cx
    w = contract_world
    cid = await delivered(w, seqs=(1,))
    before = w.own.accounts[g.POSTER]
    async with w.mk() as db:
        assert await cx.cancel_whole(db, cid, "the treaty is over") is False
    assert (await contract(w, cid))["status"] in ("agreed", "in_progress") and (await milestones(w, cid))[1] == "submitted"
    assert "cancelling" not in await kinds(w, cid) and w.own.accounts[g.POSTER] == before, "nothing was cancelled and nothing was refunded"
    nothing = await delivered(w, seqs=())
    async with w.mk() as db:
        assert await cx.cancel_whole(db, nothing, "the treaty is over") is True, "with nothing handed in it still cancels"
    assert (await contract(w, nothing))["status"] == "cancelled"
