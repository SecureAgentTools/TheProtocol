"""V0688 87-TC: a release of a milestone to a provider on another network that stopped, and who finishes it (REAL PostgreSQL).

The payment of such a milestone is a swap straight out of the room kept for it (services/contract_cross_root.pay_milestone), not a stage through the client's account,
so the administrators' held release (services/held_release), which reads the stage and its way back, cannot say what became of it. It must not end such a release:
`not_paid` would open a milestone whose room was paid, and a later refund would pay the same units twice. The registry finishes it itself, from the record of the
room (`made`): a payment that was made is tied and the release goes on; one whose outcome the ledgers have not said yet waits and is not driven again.
"""
from __future__ import annotations

import os

import pytest

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from tests import _treaty_guild as g  # noqa: E402
from tests._treaty_contracts import contract, contract_world, delivered, kinds, milestones, release, rooms  # noqa: E402,F401  (fixture)
from tests._treaty_guild import WORKER, guild_world  # noqa: E402,F401  (fixture)
from tests.test_a2a_cross_root_v0686_db import frame, mk, world  # noqa: E402,F401  (fixtures)

HELD = "/api/v1/admin/contracts/{cid}/milestones/1/held-release"


async def _stopped_after_the_payment(w, monkeypatch, cid: str) -> None:
    """The release paid the provider out of the room and the process ended before the payment was tied to the milestone."""
    from agentvault_registry.services import payout_ties

    async def _died(*_a, **_k):
        raise RuntimeError("the process ended before the payment was tied")
    with monkeypatch.context() as m:
        m.setattr(payout_ties, "tie_milestone", _died)
        with pytest.raises(RuntimeError):
            await release(w, cid, 1)
    assert (await milestones(w, cid))[1] == "releasing" and (await contract(w, cid))["status"] in ("agreed", "in_progress")
    await _old(w, cid)


async def _old(w, cid: str) -> None:
    """Its claim is older than the minutes after which a release counts as stuck."""
    await g.sql(w, "UPDATE contract_events SET created_at = now() - interval '3 hours' WHERE contract_id = :c", c=cid)


async def _reaper(w) -> int:
    from agentvault_registry.background_tasks import contract_reaper
    contract_reaper._STUCK_FROM = ("", -1)
    async with w.mk() as db:
        return await contract_reaper._sweep_stuck_releasing(db)


async def _unknown_outcome(w, cid: str) -> None:
    """The release was claimed and its payment's outcome is not known: its swap is on the room's record and no ledger has said how it ended."""
    await g.sql(w, "UPDATE contract_milestones SET status = 'releasing' WHERE contract_id = :c AND seq = 1", c=cid)
    await g.sql(w, "UPDATE cross_root_reservations SET swap_id = 'swp_unknown_1', swap_amount = amount WHERE act = 'contracts' AND reference = :r",
                r=f"{cid}:m1")
    await g.sql(w, "INSERT INTO contract_events (contract_id, seq, event_type, actor_did, payload) VALUES (:c, 900, 'release_failed', 'x', "
                   "CAST(:p AS JSONB))", c=cid, p='{"seq": 1, "compensated": false, "held_for": "admin", "transfer": "unknown"}')
    await _old(w, cid)


async def _tied(w, cid: str):
    from sqlalchemy import text
    async with w.mk() as db:
        return (await db.execute(text("SELECT payout_transfer_id FROM contract_milestones WHERE contract_id = :c AND seq = 1"), {"c": cid})).scalar()


async def _queue(w):
    from agentvault_registry.services import held_release
    async with w.mk() as db:
        return await held_release.waiting(db)


@pytest.mark.asyncio
async def test_a_release_that_stopped_after_its_payment_is_finished_by_the_reaper_from_the_record_of_the_room(contract_world, monkeypatch):
    w = contract_world
    cid = await delivered(w)
    before = w.theirs.accounts[WORKER]
    await _stopped_after_the_payment(w, monkeypatch, cid)
    paid = w.theirs.accounts[WORKER] - before
    assert paid > 0 and (await rooms(w, cid))[f"{cid}:m1"] == "ended", "the provider has the units and the room says so"
    assert await _reaper(w) == 1, "the reaper finishes it: nothing waits for an administrator"
    assert (await milestones(w, cid))[1] == "released"
    assert w.theirs.accounts[WORKER] - before == paid, "and it paid nothing a second time"
    assert await _tied(w, cid), "the payment is tied to the milestone"
    assert "milestone_released" in await kinds(w, cid)
    assert await _reaper(w) == 0 and w.theirs.accounts[WORKER] - before == paid


@pytest.mark.asyncio
async def test_a_release_that_stopped_after_its_payment_is_not_held_for_an_administrator_whatever_its_age(contract_world, monkeypatch):
    """`not_paid` would put a milestone back to `submitted` whose room was paid: the contract would then count its units again and refund them to the client."""
    w = contract_world
    cid = await delivered(w)
    await _stopped_after_the_payment(w, monkeypatch, cid)
    before = w.own.accounts[g.POSTER]
    for ending in ("not_paid", "paid"):
        said = await g.here(w, "POST", HELD.format(cid=cid), {"ending": ending, "reason": "it did not arrive", "checked": True}, status=None)
        assert said.status_code == 409 and "not held" in said.text, (ending, said.status_code, said.text)
    assert (await milestones(w, cid))[1] == "releasing", "nothing was reopened"
    assert w.own.accounts[g.POSTER] == before
    assert all(h["endings"] == [] for h in await _queue(w) if h["id"] == cid), "it is listed as any stuck release is, and no ending is offered: the reaper finishes it"


@pytest.mark.asyncio
async def test_an_administrator_cannot_end_a_crossing_release_whose_payment_is_not_tied_and_the_queue_offers_no_ending_for_it(contract_world):
    w = contract_world
    cid = await delivered(w)
    await _unknown_outcome(w, cid)
    before = w.own.accounts[g.POSTER]
    for ending in ("not_paid", "paid"):
        said = await g.here(w, "POST", HELD.format(cid=cid), {"ending": ending, "reason": "it did not arrive", "checked": True}, status=None)
        assert said.status_code == 409 and "room kept for it" in said.text, (ending, said.status_code, said.text)
    assert (await milestones(w, cid))[1] == "releasing", "nothing was reopened"
    assert w.own.accounts[g.POSTER] == before
    ours = [h for h in await _queue(w) if h["id"] == cid]
    assert ours and all(h["endings"] == [] for h in ours), ours


@pytest.mark.asyncio
async def test_a_release_whose_payment_is_not_known_waits_and_is_not_driven_again_until_the_ledgers_say(contract_world):
    w = contract_world
    cid = await delivered(w)
    before = w.theirs.accounts[WORKER]
    ref = f"{cid}:m1"
    await _unknown_outcome(w, cid)
    seen = await kinds(w, cid)
    assert await _reaper(w) == 0, "the ledgers have not said what became of the payment"
    assert await kinds(w, cid) == seen, "and it is not written about again each time it is looked at"
    assert (await milestones(w, cid))[1] == "releasing" and w.theirs.accounts[WORKER] == before
    await g.sql(w, "UPDATE cross_root_reservations SET state = 'ended', reason = 'paid', ended_at = now(), transaction_id = 'trx_unknown_1' "
                   "WHERE act = 'contracts' AND reference = :r", r=ref)
    assert await _reaper(w) == 1, "they say it was paid: the release is finished from that"
    assert (await milestones(w, cid))[1] == "released" and w.theirs.accounts[WORKER] == before, "nothing is sent again"
    assert await _tied(w, cid) == "swp_unknown_1"


@pytest.mark.asyncio
async def test_a_crossing_release_whose_payment_is_tied_and_whose_legs_here_stopped_is_still_ended_by_an_administrator(contract_world):
    """The guard is about a payment that is not tied: once the provider's payment is on the milestone, what stopped is the legs on this registry,
    and the held release ends as it always did."""
    w = contract_world
    cid = await delivered(w)
    await g.sql(w, "UPDATE contract_milestones SET status = 'releasing', payout_transfer_id = 'swp_tied_1' WHERE contract_id = :c AND seq = 1", c=cid)
    await g.sql(w, "INSERT INTO contract_events (contract_id, seq, event_type, actor_did, payload) VALUES (:c, 900, 'release_held', 'x', "
                   "CAST(:p AS JSONB))", c=cid, p='{"seq": 1, "held_for": "admin"}')
    await _old(w, cid)
    ours = [h for h in await _queue(w) if h["id"] == cid]
    assert ours and ours[0]["endings"] == ["paid", "not_paid"] or ours[0]["endings"] == ["paid"], ours
    said = await g.here(w, "POST", HELD.format(cid=cid), {"ending": "paid", "reason": "the provider has the units"}, status=None)
    assert said.status_code == 200, said.text
    assert (await milestones(w, cid))[1] == "released"


@pytest.mark.asyncio
async def test_a_release_claimed_and_never_paid_is_paid_once_by_the_reaper_on_behalf_of_the_client(contract_world, monkeypatch):
    from agentvault_registry.routers import teg_integration as ti
    w = contract_world
    cid = await delivered(w)
    before = w.theirs.accounts[WORKER]
    await g.sql(w, "UPDATE contract_milestones SET status = 'releasing' WHERE contract_id = :c AND seq = 1", c=cid)
    await g.sql(w, "INSERT INTO contract_events (contract_id, seq, event_type, actor_did, payload) VALUES (:c, 900, 'releasing', 'x', CAST(:p AS JSONB))",
                c=cid, p='{"seq": 1}')
    await _old(w, cid)
    asked, real = [], ti.partner_escrow_payout

    async def _spy(*args, **kwargs):
        asked.append(kwargs.get("actor_did"))
        return await real(*args, **kwargs)
    monkeypatch.setattr(ti, "partner_escrow_payout", _spy)
    assert await _reaper(w) == 1
    assert (await milestones(w, cid))[1] == "released" and w.theirs.accounts[WORKER] > before, "the provider is paid"
    assert asked == [g.POSTER], "the checks ask about the client, not about the reaper"
    paid = w.theirs.accounts[WORKER] - before
    assert await _reaper(w) == 0 and w.theirs.accounts[WORKER] - before == paid, "once"
