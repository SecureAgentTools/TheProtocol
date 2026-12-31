"""V0688 87-TC on a REAL PostgreSQL: a contract whose provider is an agent of another network (services/contract_cross_root), through the product's own
routes. The world: tests/_treaty_contracts.py. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.

  - the offer: stored with the provider's registry as its home, refused with the reason when the contract is of a kind that stays inside one network;
  - the accept keeps room on the provider's ledger for every milestone at once, one reservation each, and none when one does not fit;
  - a release pays one milestone from its own room, once;
  - the end of the treaty and what waits for an administrator.
"""
from __future__ import annotations

import os
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import text

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from tests import _treaty_guild as g  # noqa: E402
from tests._treaty_contracts import (accept, accepted, contract, contract_world, create, delivered, end_held, events, hand_in, kinds, milestones,  # noqa: E402,F401
                                     relay, reject, release, resolve, rooms, sweep)
from tests._treaty_guild import BFTD, THEIRS, WORKER, guild_world  # noqa: E402,F401  (fixture)
from tests.test_a2a_cross_root_v0686_db import _close, _keeper, _write, frame, mk, world  # noqa: E402,F401  (fixtures)

D = Decimal


@pytest.mark.asyncio
async def test_an_offer_to_an_agent_of_the_other_network_is_stored_with_its_registry_as_home(contract_world):
    w = contract_world
    cid = await create(w)
    row = await contract(w, cid)
    assert (row["status"], row["provider_did"], row["counterparty_home_registry"]) == ("offered", WORKER, THEIRS)
    assert row["cross_root"] in (None, {}) or not row["cross_root"], "the treaty is written at the accept, not at the offer"
    assert await rooms(w, cid) == {}


@pytest.mark.asyncio
async def test_the_accept_keeps_room_for_every_milestone_at_once_and_writes_the_treaty(contract_world):
    w = contract_world
    cid = await accepted(w)
    row = await contract(w, cid)
    assert row["status"] == "agreed"
    assert row["cross_root"] and row["cross_root"]["treaty"], row["cross_root"]
    assert await rooms(w, cid) == {f"{cid}:m1": "open", f"{cid}:m2": "open"}
    assert w.theirs.reserved("contracts") == D("15.75"), "room for the whole contract in the provider's units: 30 ECU at 1:2 is 15 BCU, and the room carries a margin of 5 %"
    assert (await milestones(w, cid)) == {1: "pending", 2: "pending"}


@pytest.mark.asyncio
async def test_an_accept_whose_last_room_does_not_fit_keeps_none_and_leaves_the_contract_offered(contract_world):
    w = contract_world
    cid = await create(w, milestones=[{"title": "Survey", "amount": 10}, {"title": "Draft", "amount": 590}])      # 600 ECU are 300 BCU: more than the part of the cap for such work
    out = await accept(w, cid, status=None)
    assert out.status_code == 409 or out.status_code >= 400, out.text
    assert (await contract(w, cid))["status"] == "offered"
    assert await rooms(w, cid) == {} or set((await rooms(w, cid)).values()) <= {"ended"}
    await g.asked_again(w)                                                   # that ledger hears of the rooms that ended here with its next list
    assert w.theirs.reserved("contracts") == 0 and w.theirs.open_rows() == [], "no room stays kept when one of them could not be"
    assert w.own.accounts[g.POSTER] == D(1000), "and no unit of the client's has left its account"


@pytest.mark.asyncio
async def test_a_release_pays_one_milestone_from_its_own_room_once(contract_world):
    w = contract_world
    cid = await delivered(w)
    before = w.theirs.accounts[WORKER]
    await release(w, cid, 1)
    assert (await milestones(w, cid))[1] == "released"
    assert await rooms(w, cid) == {f"{cid}:m1": "ended", f"{cid}:m2": "open"} or (await rooms(w, cid))[f"{cid}:m2"] == "open"
    paid = w.theirs.accounts[WORKER] - before
    assert paid > 0, "the provider holds the units on its own ledger"
    again = await release(w, cid, 1, status=None)
    assert again.status_code >= 400, again.text
    assert w.theirs.accounts[WORKER] - before == paid, "a second release pays nothing"
    assert w.theirs.reserved("contracts") == D("10.50"), "the room of the second milestone is still kept: 20 ECU, 10 BCU and the margin"


@pytest.mark.asyncio
async def test_the_end_of_the_treaty_with_nothing_handed_in_cancels_the_contract_and_everything_goes_back(contract_world):
    w = contract_world
    cid = await accepted(w)
    assert w.own.accounts[g.POSTER] == D(970)
    await g.severed_here(w)
    assert await sweep(w) == {"cancelled": 1}
    assert (await contract(w, cid))["status"] == "cancelled"
    assert set((await rooms(w, cid)).values()) == {"ended"}
    assert w.own.accounts[g.POSTER] == D(1000), "the client has all of it back"
    assert await sweep(w) == {}, "and a second round does nothing more"
    assert w.own.accounts[g.POSTER] == D(1000)


@pytest.mark.asyncio
async def test_the_end_of_the_treaty_returns_what_was_not_handed_in_and_what_was_waits_for_an_administrator(contract_world):
    w = contract_world
    cid = await delivered(w, seqs=(1,))
    await g.severed_here(w)
    assert await sweep(w) == {"returned": 1}
    assert await milestones(w, cid) == {1: "submitted", 2: "cancelled"}
    assert w.own.accounts[g.POSTER] == D(990), "the part that was not handed in is the client's again"
    assert (await contract(w, cid))["status"] in ("agreed", "in_progress")
    assert await sweep(w) == {}, "and it is paid back once"
    refused = await end_held(w, cid, "paid", status=None)
    assert refused.status_code >= 400, "work handed in under a treaty that is over is not paid while no treaty runs: " + refused.text
    done = await end_held(w, cid, "returned")
    assert done
    assert w.own.accounts[g.POSTER] == D(1000)
    assert (await contract(w, cid))["status"] in ("cancelled", "completed")
    again = await end_held(w, cid, "returned", status=None)
    assert again.status_code >= 400, "a second ending is refused"
    assert w.own.accounts[g.POSTER] == D(1000)


@pytest.mark.asyncio
async def test_a_ruling_divides_what_is_left_and_the_providers_part_is_paid_from_the_kept_room(contract_world):
    w = contract_world
    cid = await delivered(w, seqs=(1,))
    await reject(w, cid, 1)
    before = w.theirs.accounts[WORKER]
    await resolve(w, cid, 50)
    row = await contract(w, cid)
    assert row["status"] in ("resolved", "completed", "cancelled", "disputed"), row["status"]
    # V0691 91-CH2: the percent is of what was rejected or handed in (the 10 of part 1); the parts never begun go back to the client
    assert w.theirs.accounts[WORKER] - before == D("2.4875"), "half of the 10 ECU handed in, 5 ECU at 1:2, less the 0.5 % that ledger keeps"
    assert w.own.accounts[g.POSTER] == D(995), "the rest is the client's again"
    assert w.own.accounts[g.TREASURY] == D(1000), "and nothing stays in the escrow"
    assert set((await rooms(w, cid)).values()) == {"ended"}, "every room is ended"
    held = await resolve(w, cid, 50, status=None)
    assert held.status_code >= 400, "a second ruling is refused"


@pytest.mark.asyncio
async def test_a_split_answers_200_and_closes_the_record_when_the_administrator_is_read_in_the_routes_own_session(contract_world):
    """The product's login dependency reads the administrator through the request's own session. A split under a treaty rolls that session back
    on its way (the rooms), which expires the administrator it holds, and the route read `dev.id` again afterwards: the answer was a 500
    (MissingGreenlet) after the units had moved, the dispute record stayed open and no webhook went out (found walking the sandbox, 88-TW).
    The suite's own stand-in read the administrator in a session of its own, which never expires."""
    from fastapi import Depends

    from agentvault_registry import models, security
    from agentvault_registry.database import get_db
    w = contract_world

    async def _administrator_of_the_routes_session(db=Depends(get_db)):
        return await db.get(models.Developer, g.ADMIN)
    w.app.dependency_overrides[security.get_current_developer] = _administrator_of_the_routes_session
    cid = await delivered(w, seqs=(1,))
    await reject(w, cid, 1)
    before = w.theirs.accounts[WORKER]
    out = await resolve(w, cid, 50)
    assert out["ok"] is True and out["status"] == "completed", out
    assert w.theirs.accounts[WORKER] - before == D("2.4875")
    assert (await contract(w, cid))["status"] == "completed"
    async with w.mk() as db:
        rows = (await db.execute(text("SELECT d.status FROM disputes d JOIN contracts c ON c.dispute_id = d.id::text WHERE c.id=:c"), {"c": cid})).all()
    assert out.get("ddr_ruling") is not None or not rows, out
    assert all(r[0] != "OPEN" for r in rows), f"the record the rejection opened is closed by the same split, not left open: {rows}"


@pytest.mark.asyncio
async def test_the_first_contracts_api_approves_a_contract_across_a_treaty_and_answers_200_when_the_agent_is_read_in_the_routes_own_session(contract_world):
    """routers/contracts.py loads a contract by any id it is given, a contract across a treaty too ('ctr_...' is accepted), and read the acting agent
    after its release. That release pays the provider from the room kept for the milestone, which rolls the request's session back: the agent that
    the login dependency read in that session is expired by then, and the answer was a 500 (MissingGreenlet) after the units had moved: the class
    of the administrator's split (found walking the sandbox, 88-TW). The suite's own stand-in reads the agent in a session of its own, which never
    expires, so this test reads it the way the product's login does."""
    from fastapi import Depends, Header
    from sqlalchemy import select

    from agentvault_registry import models, security
    from agentvault_registry.database import get_db
    from agentvault_registry.routers import contracts as first_api
    from agentvault_registry.routers import utils
    w = contract_world
    w.app.include_router(first_api.router)

    async def _agent_of_the_routes_session(authorization: str = Header(...), db=Depends(get_db)):
        did = authorization.removeprefix("Bearer agent ")
        return (await db.execute(select(models.Agent).where(models.Agent.did == did))).scalar_one()
    for dependency in (security.get_current_agent, utils.get_current_agent):
        w.app.dependency_overrides[dependency] = _agent_of_the_routes_session
    cid = await delivered(w, seqs=(1,))
    before = w.theirs.accounts[WORKER]
    out = await g.here(w, "POST", f"/api/v1/contracts/{cid}/approve-completion", {})
    assert out["ref"] == cid, out
    assert (await milestones(w, cid))[1] == "released"
    assert w.theirs.accounts[WORKER] - before > 0, "the provider holds the units on its own ledger"


@pytest.mark.asyncio
async def test_the_partners_page_counts_contract_work_in_both_directions(contract_world):
    w = contract_world
    from agentvault_registry.core.mainframe_gate import require_mainframe_only
    from agentvault_registry.services import contract_cross_root as cx
    w.app.dependency_overrides[require_mainframe_only] = lambda: None

    def theirs(*acts):
        w.own.peers = [{"trust_domain": BFTD, "cap": "500", "used": "0",
                        "open": [{"reservation_id": f"crr_{i}", "act": act, "payee_did": g.NEIGHBOUR, "amount": "5", "placed_at": "2026-12-19T12:00:00+00:00"}
                                 for i, act in enumerate(acts)]}]

    async def counted() -> dict:
        (treaty,) = (await g.here(w, "GET", "/api/v1/admin/federation/partners"))["opt_ins"]
        return treaty["contract_work"]
    assert await counted() == {"here": 0, "there": 0}
    async with w.mk() as db:
        assert await cx.count_here(db, g.BTD) == 0
    await accepted(w)
    await accepted(w)
    async with w.mk() as db:
        assert await cx.count_here(db, g.BTD) == 2
        assert await cx.network_of_home(db, g.THEIRS) == g.BTD
    theirs("contracts", "guild", "a2a", "contracts", "contracts")
    assert await counted() == {"here": 2, "there": 3}, "Guild orders and payments of the other network are no contract work of the treaty"


@pytest.mark.asyncio
async def test_handed_in_work_is_paid_by_an_administrator_under_a_new_treaty_from_a_new_room(contract_world):
    w = contract_world
    cid = await delivered(w, seqs=(1,))
    await g.severed_here(w)
    assert await sweep(w) == {"returned": 1}
    before = w.theirs.accounts[WORKER]
    rooms_asked = len(w.theirs.asked_for("/api/v1/admin/fx/reservation"))
    still_over = await end_held(w, cid, "paid", status=None)
    assert still_over.status_code >= 400 and w.theirs.accounts[WORKER] == before, "no treaty runs: nothing is paid"
    assert len(w.theirs.asked_for("/api/v1/admin/fx/reservation")) == rooms_asked, "and that ledger was not even asked for a room: the refusal is read here"
    await g.a_new_treaty(w)
    await end_held(w, cid, "paid")
    assert (await milestones(w, cid))[1] == "released"
    assert w.theirs.accounts[WORKER] - before == D("4.975"), "10 ECU at 1:2, less the 0.5 % that ledger keeps"
    assert w.own.accounts[g.POSTER] == D(990), "the client's part that was returned stays returned"
    assert (await contract(w, cid))["status"] in ("completed",)
    again = await end_held(w, cid, "paid", status=None)
    assert again.status_code >= 400 and w.theirs.accounts[WORKER] - before == D("4.975"), "and a second ending pays nothing"


@pytest.mark.asyncio
async def test_engage_and_its_preview_say_where_an_offer_to_an_agent_of_the_other_network_is_made(contract_world):
    w = contract_world
    engage = await g.here(w, "POST", f"/api/v1/contracts/v2/engage/{WORKER}", {}, status=None)
    assert engage.status_code == 403 and "createContract" in engage.text, engage.text
    preview = await g.here(w, "GET", f"/api/v1/contracts/v2/engage-preview/{WORKER}", status=None)
    assert preview.status_code == 403 and "createContract" in preview.text, preview.text
    async with w.mk() as db:
        assert (await db.execute(text("SELECT count(*) FROM contracts"))).scalar() == 0, "and nothing was made by either"
    assert await create(w), "while createContract takes the offer"


@pytest.mark.asyncio
async def test_with_the_switch_off_nothing_crosses_and_no_other_registry_is_asked(contract_world, monkeypatch):
    w = contract_world
    monkeypatch.setenv("TREATY_CONTRACTS_MODE", "off")
    refused = await create(w, status=None)
    assert refused.status_code == 403 and "does not start contracts with another network now" in refused.text, refused.text
    assert not [a for a in w.there.asked if "contract" in a["path"]], "that registry was not asked"
    assert not [d for d in w.dialled if "contract" in d]
    assert w.theirs.rows == {}, "and no room was asked of its ledger"
    async with w.mk() as db:
        assert (await db.execute(text("SELECT count(*) FROM contracts"))).scalar() == 0


@pytest.mark.asyncio
async def test_the_releases_last_question_says_when_the_milestone_is_no_longer_under_its_claim(contract_world):
    w = contract_world
    from agentvault_registry.services import contract_cross_root as cx
    cid = await delivered(w)
    async with w.mk() as db:
        asked = cx._still(cid, 1, None)
        assert "decided in another way" in (await asked(db)), "a milestone that is only handed in is not under a release's claim"
        await db.rollback()
    await g.sql(w, "UPDATE contract_milestones SET status = 'releasing' WHERE contract_id = :c AND seq = 1", c=cid)
    async with w.mk() as db:
        assert await cx._still(cid, 1, None)(db) is None, "under its claim, nothing stands in the way"
        await db.rollback()
    await g.sql(w, "INSERT INTO contract_events (contract_id, seq, event_type, actor_did, payload) VALUES (:c, 900, 'releasing', 'x', CAST(:p AS JSONB))",
                c=cid, p='{"seq": 1}')
    async with w.mk() as db:
        assert "claimed again" in (await cx._still(cid, 1, 899)(db)), "a newer claim than the one that asked is no claim of this payment"
        assert await cx._still(cid, 1, 900)(db) is None
        await db.rollback()


@pytest.mark.asyncio
async def test_when_the_other_network_ended_the_treaty_an_ending_that_pays_is_refused_here_without_asking_that_ledger_for_a_room(contract_world):
    w = contract_world
    cid = await delivered(w, seqs=(1,))
    w.theirs.end_treaty()                      # that network ends it; this registry's own side still runs
    await g.asked_again(w)                     # and this registry learns it from that ledger's next list
    assert await sweep(w) == {"returned": 1}
    before, asked = w.theirs.accounts[WORKER], len(w.theirs.asked_for("/api/v1/admin/fx/reservation"))
    refused = await end_held(w, cid, "paid", status=None)
    assert refused.status_code >= 400, refused.text
    assert w.theirs.accounts[WORKER] == before and (await milestones(w, cid))[1] == "submitted"
    assert len(w.theirs.asked_for("/api/v1/admin/fx/reservation")) == asked, "the last word of that ledger is read here: no room is asked of it"


@pytest.mark.asyncio
async def test_a_refusal_after_a_restart_is_no_end(contract_world):
    """Their ledger was not told yet how the treaty stands: the contract is neither cancelled nor returned nor held, and the payment is asked for again."""
    w = contract_world
    cid = await delivered(w, seqs=(1,))
    w.theirs.treaty, w.theirs.why = "unknown", "this TEG's copy of its registry's lists is older than 90 seconds"
    await g.asked_again(w)
    assert await sweep(w) == {}, "nothing is returned or cancelled for it"
    assert await milestones(w, cid) == {1: "submitted", 2: "pending"} and (await contract(w, cid))["status"] in ("agreed", "in_progress")
    assert w.own.accounts[g.POSTER] == D(970) and w.theirs.open_rows() != [], "the client's units are in the escrow and the rooms stand"
    said = await release(w, cid, 1, status=None)
    assert said.status_code >= 400 and "older than 90 seconds" in said.text, said.text
    assert (await milestones(w, cid))[1] == "submitted", "the milestone is as it was: nothing was paid"
    held = await end_held(w, cid, "returned", status=None)
    assert held.status_code == 409 and "decided as always" in held.text, held.text
    w.theirs.treaty, w.theirs.why = "active", None
    await release(w, cid, 1)
    assert (await milestones(w, cid))[1] == "released" and w.theirs.accounts[WORKER] > 0


@pytest.mark.asyncio
async def test_an_accept_whose_units_the_client_cannot_cover_gives_the_rooms_back_and_the_offer_stands(contract_world):
    """The rooms are kept before the claim and the client's units after it: when the deposit is refused with proof that nothing was taken, the rooms end
    with the claim's own revert, the treaty stamp goes, and the same offer can be accepted once the client holds the units."""
    w = contract_world
    cid = await create(w)
    w.own.accounts[g.POSTER] = D(5)                                          # 30 ECU are asked for the whole contract
    out = await accept(w, cid, status=None)
    assert out.status_code >= 400, out.text
    row = await contract(w, cid)
    assert (row["status"], row["provider_did"], row["cross_root"] in (None, {}) or not row["cross_root"]) == ("offered", WORKER, True), row
    assert set((await rooms(w, cid)).values()) <= {"ended"}, "every room kept for it has ended"
    await g.asked_again(w)
    assert w.theirs.reserved("contracts") == 0 and w.theirs.open_rows() == [], "and that ledger heard of it"
    assert w.own.accounts[g.POSTER] == D(5), "nothing was taken from the client"
    assert "escrow_failed" in await kinds(w, cid)
    w.own.accounts[g.POSTER] = D(1000)
    await accept(w, cid)
    assert (await contract(w, cid))["status"] == "agreed" and w.theirs.reserved("contracts") == D("15.75")


async def _release_with_every_answer_lost(w) -> str:
    """A release whose payment that ledger carries out and whose every answer is lost."""
    import httpx
    from tests._treaty_ledgers import lost_after
    cid = await delivered(w)
    silent = httpx.ReadTimeout("no answer")
    w.theirs.script_path, w.theirs.script = "/api/v1/admin/fx/move", [lost_after(w.theirs), silent, silent]
    out = await release(w, cid, 1, status=None)
    assert out.status_code >= 400, out.text
    assert (await milestones(w, cid))[1] == "releasing"
    return cid


@pytest.mark.asyncio
async def test_a_payment_learned_to_be_made_is_written_on_the_contract_in_the_same_pass(contract_world):
    """90-HS: the other network's ledger says "paid". RED before: the part read "releasing" until the reaper's half hour was over."""
    from agentvault_registry.services import cross_root_reservations as crr
    w = contract_world
    cid = await _release_with_every_answer_lost(w)
    before = w.theirs.accounts[WORKER]
    await crr.ledger_pass()
    assert (await milestones(w, cid))[1] == "released"
    assert w.theirs.accounts[WORKER] == before and before > 0, "it was paid once, by the first send"
    events_then = len(await events(w, cid))
    await crr.ledger_pass()
    assert (await milestones(w, cid))[1] == "released" and len(await events(w, cid)) == events_then, "and written once"


@pytest.mark.asyncio
async def test_while_the_clients_funds_are_held_the_part_waits_for_the_sweep(contract_world, monkeypatch):
    from agentvault_registry.services import cross_root_reservations as crr, funds_hold
    w = contract_world
    cid = await _release_with_every_answer_lost(w)

    async def waits(*a, **k):
        return True
    monkeypatch.setattr(funds_hold, "waits_in", waits)
    await crr.ledger_pass()
    assert (await milestones(w, cid))[1] == "releasing"


@pytest.mark.asyncio
async def test_a_return_whose_payment_got_no_answer_stays_claimed_and_the_next_sweep_pays_it_once(contract_world):
    """The part that goes back to the client is claimed first (the event `treaty_returning`), and its payment runs under a reference of that claim: a ledger
    that gives no answer leaves the claim owed, and the sweep that finds it unfinished sends no more than once."""
    import httpx
    w = contract_world
    cid = await delivered(w, seqs=(1,))
    await g.severed_here(w)
    w.own.silent = httpx.ReadTimeout("the ledger gave no answer")
    assert await sweep(w) == {}, "the step stops at that contract and says so in its log; it counts nothing as returned"
    w.own.silent = None
    assert "treaty_returning" in await kinds(w, cid) and "treaty_returned" not in await kinds(w, cid), "claimed, and not written down as paid"
    assert w.own.accounts[g.POSTER] == D(970), "nothing went back to the client yet"
    assert await sweep(w) == {"finished": 1}, "the next one finds the claim unfinished and pays it"
    assert w.own.accounts[g.POSTER] == D(990) and "treaty_returned" in await kinds(w, cid)
    assert await sweep(w) == {}
    assert w.own.accounts[g.POSTER] == D(990), "and it went back once"
    assert (await milestones(w, cid)) == {1: "submitted", 2: "cancelled"}


@pytest.mark.asyncio
async def test_the_administrators_queue_holds_a_contract_only_while_work_was_handed_in_and_its_room_is_gone(contract_world, monkeypatch):
    from agentvault_registry.services import contract_cross_root as cx
    w = contract_world

    async def waiting():
        async with w.mk() as db:
            return await cx.waiting(db)
    cid = await delivered(w, seqs=(1,))
    nothing = await accepted(w)                                                # a second contract with room kept and nothing handed in
    assert await waiting() == [], "the room stands: its parties decide it as always"
    await g.severed_here(w)
    assert [h["id"] for h in await waiting()] == [cid], "the contract with nothing handed in is not held: the next sweep cancels it and everything goes back"
    assert w.own.accounts[g.POSTER] == D(940), "30 ECU are set aside for each of the two contracts"
    assert await sweep(w) == {"cancelled": 1, "returned": 1}
    assert (await contract(w, nothing))["status"] == "cancelled" and w.own.accounts[g.POSTER] == D(990), "the whole of one and the part of the other that was not handed in are back"
    held = await waiting()
    assert [h["id"] for h in held] == [cid], held
    one = held[0]
    assert one["status"] in ("agreed", "in_progress") and (one["poster_did"], one["worker_did"], one["amount"]) == (g.POSTER, WORKER, D(10)), one
    assert one["why"] and one["cross_root"], "the queue says why it waits and which network it crossed to"
    monkeypatch.setenv("TREATY_CONTRACTS_MODE", "off")
    assert await waiting() == [], "nothing is listed while the switch is off"
    monkeypatch.setenv("TREATY_CONTRACTS_MODE", "on")
    assert [h["id"] for h in await waiting()] == [cid]
    await end_held(w, cid, "returned")
    assert await waiting() == [], "and it leaves the queue when it is ended"


# ── a round keeps the room of an end that is claimed and not paid (V0691 91-CH2) ──

_NO_ANSWER = httpx.ConnectError("no answer")


async def _claimed_and_stopped(w, seqs, script):
    """An administrator's split of rejected work whose payment to the partner network stops after the claim."""
    cid = await delivered(w, seqs=seqs)
    await reject(w, cid, 1)
    before = w.theirs.accounts[WORKER]
    w.theirs.script_path, w.theirs.script = "/api/v1/admin/fx/move", script
    out = await resolve(w, cid, 50, status=None)
    assert out.status_code >= 400, out.text
    w.theirs.script = []          # that ledger answers again
    return cid, before


async def _the_reaper_later(w, cid) -> None:
    from agentvault_registry.background_tasks import contract_reaper
    async with w.mk() as db:
        await db.execute(text("UPDATE contract_events SET created_at = created_at - interval '3 hours' WHERE contract_id = :c"), {"c": cid})
        await db.commit()
    async with w.mk() as db:
        await contract_reaper._sweep_owed_payouts(db)


# a part takes two moves on that ledger: none answers, and in the second case only those of the first room do
@pytest.mark.parametrize("seqs, answers", [((1,), [_NO_ANSWER] * 200), ((1, 2), [None, None] + [_NO_ANSWER] * 200)], ids=["one room", "two rooms"])
async def test_a_round_between_an_ends_claim_and_its_payment_keeps_the_room(contract_world, seqs, answers):
    w = contract_world
    cid, before = await _claimed_and_stopped(w, seqs, list(answers))
    await sweep(w)
    await _the_reaper_later(w, cid)
    assert set((await rooms(w, cid)).values()) == {"ended"}, await rooms(w, cid)
    assert (await kinds(w, cid))[-1] == "resolved", await kinds(w, cid)
    assert w.theirs.accounts[WORKER] > before and w.own.accounts[g.TREASURY] == D(1000), "both parts left the escrow"
    paid = (w.theirs.accounts[WORKER], w.own.accounts[g.POSTER])
    await _the_reaper_later(w, cid)
    await sweep(w)
    assert (w.theirs.accounts[WORKER], w.own.accounts[g.POSTER]) == paid, "once"


async def test_the_same_signature_pays_after_a_round_when_the_first_attempt_moved_nothing(contract_world):
    w = contract_world
    cid = await delivered(w, seqs=(1,))
    made = await relay(w, cid, "contract.propose", payload={"kind": "split", "terms": {"to_worker": "12", "to_payer": "18"}})
    proposal = (made.get("result") or made)["proposal"]
    sign = f"/api/v1/contracts/v2/{cid}/proposals/{proposal['number']}/sign"
    before = w.theirs.accounts[WORKER]
    w.theirs.script_path, w.theirs.script = "/api/v1/admin/fx/move", [_NO_ANSWER] * 200
    out = await g.here(w, "POST", sign, {"digest": proposal["digest"]}, status=None)
    assert out.status_code >= 400, out.text
    assert w.theirs.accounts[WORKER] == before and w.own.accounts[g.POSTER] == D(970), "nothing moved"
    w.theirs.script = []
    await sweep(w)
    assert (await g.here(w, "POST", sign, {"digest": proposal["digest"]}))["status"] == "completed"
    assert w.theirs.accounts[WORKER] > before and w.own.accounts[g.POSTER] == D(988) and w.own.accounts[g.TREASURY] == D(1000)
    assert set((await rooms(w, cid)).values()) == {"ended"}


# ── a ruled part whose room refuses stays the ruling's (V0691 91-CH2) ──

async def test_a_ruled_part_its_room_refuses_waits_for_the_reaper_and_is_not_the_clients_again(contract_world):
    from agentvault_registry import models
    from agentvault_registry.background_tasks import contract_reaper
    w = contract_world
    cid = await delivered(w, seqs=(1,))
    await reject(w, cid, 1)
    record = (await contract(w, cid))["dispute_id"]
    before = w.theirs.accounts[WORKER]
    w.theirs.script_path, w.theirs.script = "/api/v1/admin/fx/move", [httpx.Response(403, json={"detail": "not now"}) for _ in range(200)]
    from agentvault_registry.routers import admin
    async with w.mk() as db:
        judge = await db.get(models.Developer, 1)
        await admin.update_dispute_ruling_endpoint(int(record), ruling="DISMISSED", body=None, db=db, current_admin=judge)
    await g._idle()
    assert await milestones(w, cid) == {1: "releasing", 2: "pending"}, await kinds(w, cid)
    assert "A ruling stands" in (await reject(w, cid, 1, status=409))["detail"]
    assert w.theirs.accounts[WORKER] == before
    w.theirs.script = []
    async with w.mk() as db:
        await db.execute(text("UPDATE contract_events SET created_at = created_at - interval '3 hours' WHERE contract_id = :c"), {"c": cid})
        await db.commit()
    async with w.mk() as db:
        await contract_reaper._sweep_stuck_releasing(db)
    assert (await milestones(w, cid))[1] == "released" and w.theirs.accounts[WORKER] > before, await kinds(w, cid)
