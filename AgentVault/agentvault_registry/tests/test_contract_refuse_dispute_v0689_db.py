"""V0689 89-CS: an offer can be refused by the side it was made to, a running contract can be disputed without a rejected delivery, and a
contract that runs past its deadline gets its dispute record and tells both sides and the rulers. On a REAL PostgreSQL through the product's
own routes, with the provider on this registry (NEIGHBOUR) and on the partner's network (WORKER).

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import asyncio
import os
from decimal import Decimal

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.background_tasks import contract_reaper as reaper, push_notify  # noqa: E402
from agentvault_registry.services import contract_settlement as cs  # noqa: E402
from tests import _treaty_guild as g  # noqa: E402
from tests._treaty_contracts import (accept, contract, contract_world, create, delivered, events, hand_in, kinds, relay)  # noqa: E402,F401
from tests._treaty_guild import BFTD, NEIGHBOUR, POSTER, WORKER, guild_world  # noqa: E402,F401  (fixtures and names)
from tests.test_a2a_cross_root_v0686_db import frame, mk, world  # noqa: E402,F401  (fixtures)

STRANGER = "did:theprotocol:here:stranger"      # an agent of this registry that is no party to anything

@pytest.fixture
async def w(contract_world, monkeypatch):
    """The contract world, with what the registry announces kept: the public events, and every notice with its title and words."""
    world = contract_world
    world.public, world.told = [], []
    monkeypatch.setattr(cs, "emit", lambda event_type, cid, data: world.public.append((event_type, cid, data)))

    async def _owners(kind, dids, **kw):
        world.told.append((kind, list(dids), kw.get("title"), kw.get("message")))
        return 0

    async def _people(kind, developers, **kw):
        world.told.append((kind, list(developers), kw.get("title"), kw.get("message")))
        return 0
    monkeypatch.setattr(push_notify, "notify_agent_owners", _owners)
    monkeypatch.setattr(push_notify, "notify", _people)
    async with world.mk() as db:
        db.add(models.Agent(did=STRANGER, client_id="c-stranger", hashed_client_secret="x", creator_developer_id=2, status="active",
                            liquid_balance=Decimal(0)))
        await db.commit()
    return world


async def _sql(w, statement, **values):
    async with w.mk() as db:
        await db.execute(text(statement), values)
        await db.commit()


async def _row(w, table, where, value):
    return await g.row(w, table, where, value)


async def _record(w, cid):
    """The contract's dispute record and its evidence, or None."""
    async with w.mk() as db:
        d = (await db.execute(text("SELECT * FROM disputes WHERE contract_ref=:c ORDER BY id DESC LIMIT 1"), {"c": cid})).mappings().first()
        if d is None:
            return None, []
        ev = (await db.execute(text("SELECT submitter_did, evidence_data FROM evidence WHERE dispute_id=:i ORDER BY id"),
                               {"i": d["id"]})).mappings().all()
    return dict(d), [dict(e) for e in ev]


def _money(w):
    return dict(w.own.accounts), dict(w.theirs.accounts)


def _told(w, kind):
    return [t for t in w.told if t[0] == kind]


async def _refuse(w, cid, *, agent=NEIGHBOUR, reason="I have no time this month", status=200):
    return await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/refuse", {"reason": reason}, agent=agent, status=status)


# -- refuse -------------------------------------------------------------------------------------------------------------------------------

async def test_the_named_provider_refuses_an_offer_and_the_client_hears_why(w):
    cid = await create(w, provider=NEIGHBOUR)
    before = _money(w)
    out = await _refuse(w, cid)

    assert out["status"] == "cancelled" and out["contract_id"] == cid
    assert (await contract(w, cid))["status"] == "cancelled"
    refused = [e for e in await events(w, cid) if e[0] == "refused"]
    assert refused == [("refused", NEIGHBOUR, {"reason": "I have no time this month"})]
    (notice,) = _told(w, "contract.refused")
    assert notice[1] == [POSTER], "the client alone is told"
    assert "I have no time this month" in notice[3]
    assert not _told(w, "contract.cancelled"), "one notice for one act"
    assert ("contract.cancelled", cid, "cancelled") in w.notices, "a subscriber of cancellations hears it too"
    (public,) = [p for p in w.public if p[0] == "ContractCancelled"]
    assert public[2] == {"by": NEIGHBOUR, "phase": "offer", "refused": True}, "the public event carries no reason"
    assert _money(w) == before


async def test_only_the_named_provider_refuses_and_only_a_waiting_offer(w):
    cid = await create(w, provider=NEIGHBOUR)
    assert (await _refuse(w, cid, agent=POSTER, status=403))["detail"]
    await _refuse(w, cid, agent=STRANGER, status=403)
    await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/refuse", {"reason": ""}, agent=NEIGHBOUR, status=422)
    await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/refuse", {}, agent=NEIGHBOUR, status=422)
    assert (await contract(w, cid))["status"] == "offered"
    await _refuse(w, cid)
    assert "cancelled" in (await _refuse(w, cid, status=409))["detail"]

    taken = await create(w, provider=NEIGHBOUR)
    await g.here(w, "POST", f"/api/v1/contracts/v2/{taken}/accept", agent=NEIGHBOUR)
    assert "agreed" in (await _refuse(w, taken, status=409))["detail"]

    opened = await create(w, provider=None)
    assert "anybody" in (await _refuse(w, opened, status=409))["detail"]


async def test_a_provider_on_the_other_network_refuses_through_its_own_registry(w):
    cid = await create(w)      # WORKER, homed on the partner's network
    before = _money(w)
    courier = await g.there(w, "GET", "/api/v1/federation/contract-courier")
    assert "offer.refuse" in courier["actions"]
    out = await relay(w, cid, "offer.refuse", payload={"reason": "not my trade"})

    assert out["applied"] is True
    assert (await contract(w, cid))["status"] == "cancelled"
    assert [e[2] for e in await events(w, cid) if e[0] == "refused"] == [{"reason": "not my trade"}]
    again = await relay(w, cid, "offer.refuse", payload={"reason": "not my trade"})
    assert again["applied"] is False and again["reason"] == "already_applied"
    assert _money(w) == before


async def _replica(w, cid, *, status="offered", provider=NEIGHBOUR):
    """A contract that lives on the partner's frame, as this registry holds it for its own provider."""
    await _sql(w, "INSERT INTO contract_replicas (cid, home_registry, client_did, provider_did, title, currency, total_amount, status, seq, "
                  "digest, payload) VALUES (:c, 'Partner Frame', :cl, :p, 'Far work', 'BCU', 30, :s, 2, :d, '{}'::jsonb)",
               c=cid, cl="did:theprotocol:there:client", p=provider, s=status, d="0" * 64)


async def test_refusing_a_far_offer_is_carried_to_its_home_with_the_reason(w):
    await _replica(w, "ctr_far1")
    w.there.says["/api/v1/federation/contract-command"] = {"ok": True, "cid": "ctr_far1", "action": "offer.refuse", "applied": True, "status": "cancelled"}
    out = await _refuse(w, "ctr_far1", reason="too far")
    assert out["relayed_to"] == "Partner Frame" and out["action"] == "offer.refuse"
    (sent,) = w.there.asked_for("/api/v1/federation/contract-command")
    assert sent["body"]["action"] == "offer.refuse" and sent["body"]["actor_did"] == NEIGHBOUR
    assert sent["body"]["payload"] == {"reason": "too far"}


async def test_a_home_that_cannot_take_a_refusal_yet_is_said_in_words(w):
    await _replica(w, "ctr_far2")
    w.there.says["/api/v1/federation/contract-command"] = (400, {"detail": "Action 'offer.refuse' is not relayable"})
    out = await _refuse(w, "ctr_far2", status=409)
    assert "cannot take a refusal" in out["detail"] and "lapses by itself" in out["detail"]
    assert "relayable" not in out["detail"]


# -- dispute ------------------------------------------------------------------------------------------------------------------------------

async def _running(w):
    """A contract with a local provider, accepted: the client's units are set aside."""
    cid = await create(w, provider=NEIGHBOUR)
    await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/accept", agent=NEIGHBOUR)
    return cid


async def _dispute(w, cid, *, agent=POSTER, reason="nothing has happened for two weeks", status=200):
    return await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/dispute", {"reason": reason}, agent=agent, status=status)


async def test_the_client_disputes_a_running_contract_and_the_reason_is_its_first_evidence(w):
    cid = await _running(w)
    before = _money(w)
    out = await _dispute(w, cid)

    assert out["status"] == "disputed" and out["ddr_dispute_id"]
    c = await contract(w, cid)
    assert c["status"] == "disputed" and c["dispute_id"] == str(out["ddr_dispute_id"])
    record, evidence = await _record(w, cid)
    assert (record["complainant_did"], record["defendant_did"], record["reason"], record["filed_by"]) == (POSTER, NEIGHBOUR, "filed_by_party", "party")
    (first,) = evidence
    assert first["submitter_did"] == POSTER and first["evidence_data"]["content"] == "nothing has happened for two weeks"
    (public,) = [p for p in w.public if p[0] == "ContractDisputed"]
    assert "nothing has happened" not in str(public[2]), "the public event carries no reason"
    (step,) = [e[2] for e in await events(w, cid) if e[0] == "disputed"]
    assert step["reason"] == "nothing has happened for two weeks", "the contract's own step keeps the words, as a rejection's does"
    assert ("contract.disputed", cid, "disputed") in w.notices, "the webhook says the state after the act"
    assert _told(w, "dispute.filed_against_you") and _told(w, "dispute.desk") and len(_told(w, "contract.disputed")) == 1
    assert _money(w) == before
    assert "disputed" in (await _dispute(w, cid, status=409))["detail"]


async def test_a_provider_disputes_only_while_a_delivery_of_its_own_waits(w):
    cid = await _running(w)
    assert "delivery" in (await _dispute(w, cid, agent=NEIGHBOUR, status=409))["detail"]
    assert (await contract(w, cid))["status"] in ("agreed", "in_progress")
    await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/milestones/1/submit", {"deliverable": {"text": "done"}}, agent=NEIGHBOUR)
    out = await _dispute(w, cid, agent=NEIGHBOUR)
    record, _ = await _record(w, cid)
    assert (record["complainant_did"], record["defendant_did"]) == (NEIGHBOUR, POSTER)
    assert out["status"] == "disputed"


async def test_no_dispute_from_a_stranger_from_an_offer_or_while_units_are_set_aside(w):
    offered = await create(w, provider=NEIGHBOUR)
    assert "offered" in (await _dispute(w, offered, status=409))["detail"]
    cid = await _running(w)
    await _dispute(w, cid, agent=STRANGER, status=403)
    await _sql(w, "UPDATE contracts SET escrow_ref=NULL WHERE id=:c", c=cid)
    assert "set aside" in (await _dispute(w, cid, status=409))["detail"]
    await _sql(w, "UPDATE contracts SET escrow_ref=:r, origin_surface='guild', origin_ref='gwo_x' WHERE id=:c", c=cid, r=f"ctrref:{cid}")
    assert "Guild order" in (await _dispute(w, cid, status=409))["detail"]
    assert await _record(w, cid) == (None, [])


async def test_disputing_a_contract_held_elsewhere_is_carried_to_its_home_with_the_reason(w):
    await _replica(w, "ctr_far3", status="in_progress")
    w.there.says["/api/v1/federation/contract-command"] = {"ok": True, "cid": "ctr_far3", "action": "contract.dispute", "applied": True,
                                                          "status": "disputed", "ddr_dispute_id": 41}
    out = await _dispute(w, "ctr_far3", agent=NEIGHBOUR, reason="no answer to my delivery")
    assert out["relayed_to"] == "Partner Frame" and out["action"] == "contract.dispute" and out["ddr_dispute_id"] == 41
    (sent,) = w.there.asked_for("/api/v1/federation/contract-command")
    assert sent["body"]["action"] == "contract.dispute" and sent["body"]["actor_did"] == NEIGHBOUR
    assert sent["body"]["payload"] == {"reason": "no answer to my delivery"}


async def test_a_second_dispute_of_the_same_contract_is_its_own_act_at_the_home(w):
    """V0691 91-CH2: a contract can leave a dispute and go into another, so the courier's key carries the copy's number."""
    await _replica(w, "ctr_far4", status="in_progress")
    w.there.says["/api/v1/federation/contract-command"] = {"ok": True, "cid": "ctr_far4", "action": "contract.dispute", "applied": True,
                                                          "status": "disputed", "ddr_dispute_id": 41}
    keys = []
    for seq in (4, 9):
        await _sql(w, "UPDATE contract_replicas SET seq = :s WHERE cid = 'ctr_far4'", s=seq)
        await _dispute(w, "ctr_far4", agent=NEIGHBOUR, reason="no answer")
        keys.append(w.there.asked_for("/api/v1/federation/contract-command")[-1]["body"]["idempotency_key"])
    assert keys == ["xfr-ctr_far4-contract.dispute-4", "xfr-ctr_far4-contract.dispute-9"], keys


async def test_a_rejection_says_the_state_after_it_in_its_webhook(w):
    cid = await _running(w)
    await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/milestones/1/submit", {"deliverable": {"text": "done"}}, agent=NEIGHBOUR)
    await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/milestones/1/reject", {"reason": "half of it is missing"}, agent=POSTER)
    await g._idle()
    assert ("contract.disputed", cid, "disputed") in w.notices


async def test_only_the_provider_named_on_a_copy_carries_a_dispute_from_here(w):
    await _replica(w, "ctr_far4", status="in_progress")
    await _dispute(w, "ctr_far4", agent=STRANGER, status=403)
    assert not w.there.asked_for("/api/v1/federation/contract-command")


COPY_SAYS = ("Only the provider named on this contract can act on it from here; the client acts on the registry that holds it "
             "(Partner Frame).")


async def test_only_the_provider_named_on_a_copy_accepts_or_delivers_from_here(w):
    """91-MT group 1: acceptContractFederated, submitContractWorkFederated and crossRegistryContractProxy post to these routes. On a
    copy an agent that is not its provider is refused here with the copy's own words, nothing is asked of the home, and the copy's
    row and every balance read as before. The named provider's delivery on the same copy is carried: the control that this probe of
    the home sees a request when one is sent."""
    await _replica(w, "ctr_far6", status="offered")
    await _replica(w, "ctr_far7", status="in_progress")
    copies = {cid: await _row(w, "contract_replicas", "cid", cid) for cid in ("ctr_far6", "ctr_far7")}
    money = _money(w)
    accepted = await g.here(w, "POST", "/api/v1/contracts/v2/ctr_far6/accept", agent=STRANGER, status=403)
    delivered_ = await g.here(w, "POST", "/api/v1/contracts/v2/ctr_far7/milestones/1/submit", {"deliverable": {"text": "done"}},
                              agent=STRANGER, status=403)
    assert (accepted["detail"], delivered_["detail"]) == (COPY_SAYS, COPY_SAYS)
    assert not w.there.asked_for("/api/v1/federation/contract-command"), "a stranger's act is never carried to the home"
    assert {cid: await _row(w, "contract_replicas", "cid", cid) for cid in copies} == copies
    assert _money(w) == money
    w.there.says["/api/v1/federation/contract-command"] = {"ok": True, "cid": "ctr_far7", "action": "milestone.submit", "applied": True,
                                                          "status": "in_progress"}
    await g.here(w, "POST", "/api/v1/contracts/v2/ctr_far7/milestones/1/submit", {"deliverable": {"text": "done"}}, agent=NEIGHBOUR)
    (sent,) = w.there.asked_for("/api/v1/federation/contract-command")
    assert (sent["body"]["action"], sent["body"]["actor_did"], sent["body"]["cid"]) == ("milestone.submit", NEIGHBOUR, "ctr_far7")


async def test_a_home_that_cannot_take_a_dispute_yet_is_said_in_words(w):
    await _replica(w, "ctr_far5", status="in_progress")
    w.there.says["/api/v1/federation/contract-command"] = (400, {"detail": "Action 'contract.dispute' is not relayable"})
    out = await _dispute(w, "ctr_far5", agent=NEIGHBOUR, status=409)
    assert "cannot take a dispute" in out["detail"] and "Nothing changed" in out["detail"]
    assert "relayable" not in out["detail"]


async def test_the_provider_on_the_other_network_disputes_through_its_own_registry(w):
    cid = await create(w)      # WORKER, homed on the partner's network
    await accept(w, cid)
    early = await relay(w, cid, "contract.dispute", payload={"reason": "too early"}, status=409)
    assert "delivery" in early["detail"], "the rule a provider here meets holds for one that is relayed"
    await hand_in(w, cid, 1)
    before = _money(w)
    courier = await g.there(w, "GET", "/api/v1/federation/contract-courier")
    assert "contract.dispute" in courier["actions"]
    out = await relay(w, cid, "contract.dispute", payload={"reason": "no answer to my delivery"})

    assert out["applied"] is True and out["status"] == "disputed" and out["ddr_dispute_id"]
    record, evidence = await _record(w, cid)
    assert (record["complainant_did"], record["defendant_did"], record["filed_by"]) == (WORKER, POSTER, "party")
    assert evidence[0]["evidence_data"]["content"] == "no answer to my delivery"
    again = await relay(w, cid, "contract.dispute", payload={"reason": "no answer to my delivery"})
    assert again["applied"] is False and again["reason"] == "already_applied"
    other = await relay(w, cid, "contract.dispute", payload={"reason": "again"}, key="a-second-try")
    assert other["applied"] is False and other["status"] == "disputed", "the answer of a try that was lost is not a refusal"
    assert _money(w) == before

    await _sql(w, "UPDATE contracts SET status='completed' WHERE id=:c", c=cid)
    over = await relay(w, cid, "contract.dispute", payload={"reason": "later"}, key="a-third-try", status=409)
    assert "completed" in over["detail"], "a dispute that is over is not said to be open"


async def test_a_dispute_that_is_relayed_carries_its_reason(w):
    cid = await create(w)
    await accept(w, cid)
    await hand_in(w, cid, 1)
    await relay(w, cid, "contract.dispute", payload={}, status=422)
    assert (await contract(w, cid))["status"] != "disputed"


# -- the deadline -------------------------------------------------------------------------------------------------------------------------

async def _overdue(w, cid):
    await _sql(w, "UPDATE contracts SET deadline = now() - interval '72 hours' WHERE id=:c", c=cid)
    async with w.mk() as db:
        n = await reaper._sweep_deadline_disputes(db)
    await g._idle()
    return n


async def test_a_contract_past_its_deadline_gets_its_record_and_both_sides_and_the_rulers_hear_it(w):
    cid = await _running(w)
    before = _money(w)
    w.told.clear()
    assert await _overdue(w, cid) == 1

    c = await contract(w, cid)
    record, evidence = await _record(w, cid)
    assert c["status"] == "disputed" and c["dispute_id"] == str(record["id"])
    assert (record["complainant_did"], record["defendant_did"], record["reason"], record["filed_by"]) == (POSTER, NEIGHBOUR, "deadline_missed", "system")
    assert evidence == [], "nobody said anything yet"
    assert [t[1] for t in _told(w, "dispute.filed_against_you")] == [[NEIGHBOUR]]
    (mine,) = _told(w, "dispute.opened")
    assert mine[1] == [POSTER] and "contract" in mine[2]
    assert _told(w, "dispute.desk"), "the rulers hear it"
    assert "provider" in _told(w, "dispute.filed_against_you")[0][3].lower()
    (both,) = _told(w, "contract.disputed")
    assert set(both[1]) == {POSTER, NEIGHBOUR}
    assert ("contract.disputed", cid, "disputed") in w.notices
    assert _money(w) == before

    w.told.clear()
    assert await _overdue(w, cid) == 0
    assert not w.told


async def test_when_a_delivery_waits_the_deadline_record_says_the_client_did_not_check_it(w):
    cid = await _running(w)
    await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/milestones/1/submit", {"deliverable": {"text": "done"}}, agent=NEIGHBOUR)
    assert await _overdue(w, cid) == 1
    record, _ = await _record(w, cid)
    assert (record["reason"], record["filed_by"], record["defendant_did"]) == ("poster_silent", "system", NEIGHBOUR)
    from agentvault_registry.services import dispute_rules as rules
    assert rules.reputation_deltas("IN_FAVOR_OF_COMPLAINANT", POSTER, NEIGHBOUR, "system", record["reason"]) == []
    assert not rules.enforcement_applies("IN_FAVOR_OF_COMPLAINANT", "system", record["reason"])


async def test_a_contracts_reason_speaks_of_provider_and_client(w):
    cid = await _running(w)
    await _overdue(w, cid)
    record, _ = await _record(w, cid)
    from agentvault_registry.routers import disputes as routes
    async with w.mk() as db:
        from agentvault_registry.crud import crud_disputes
        dispute = await crud_disputes.get_dispute_by_id(db=db, dispute_id=record["id"])
        said = routes._serialize_dispute(dispute).reason_text
    assert "provider" in said.lower() and "worker" not in said.lower()


# -- two acts at the same moment ------------------------------------------------------------------------------------------------------------

async def test_a_dispute_that_meets_the_release_of_the_same_delivery_reads_after_it(w, monkeypatch):
    """The release holds the contract's row while it claims the delivery. A provider's dispute that comes then waits for that row and reads
    anew: no delivery waits any more. Read before the row is free, it would still see one and dispute a contract that is being paid."""
    cid = await _running(w)
    await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/milestones/1/submit", {"deliverable": {"text": "done"}}, agent=NEIGHBOUR)
    claimed, go = asyncio.Event(), asyncio.Event()
    claim = cs.claim_release

    async def _held_open(db, *args, **kwargs):
        number = await claim(db, *args, **kwargs)
        claimed.set()
        await go.wait()
        return number
    monkeypatch.setattr(cs, "claim_release", _held_open)

    def post(path, body, agent):
        return asyncio.create_task(w.client.post(f"/api/v1/contracts/v2/{cid}{path}", json=body, headers={"Authorization": f"Bearer agent {agent}"}))
    release = post("/milestones/1/release", {}, POSTER)
    await asyncio.wait_for(claimed.wait(), 30)
    dispute = post("/dispute", {"reason": "no answer to my delivery"}, NEIGHBOUR)
    await asyncio.sleep(1.5)
    assert not dispute.done(), "the dispute waits while the release holds the row"
    go.set()
    paid, refused = await asyncio.wait_for(asyncio.gather(release, dispute), 60)
    await g._idle()
    assert paid.status_code == 200, paid.text
    assert refused.status_code == 409 and "delivery" in refused.json()["detail"], refused.text
    assert (await contract(w, cid))["status"] != "disputed" and await _record(w, cid) == (None, [])

