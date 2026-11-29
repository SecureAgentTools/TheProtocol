"""V0674 74-RA (order gwo_1249377068bfa0267db35e26; V0674 row 10, 73-P2's question, work room seq 818): a chat approval asked by a DEVELOPER, so a
member's own treasury draw above the organization's threshold gets a card. On a REAL PostgreSQL through the REAL hold and the REAL approval routes
(73-P2's harness, tests/test_pack_hold_v0673_db.py).

Measured on V0673: an approval was asked only by an agent (chat_approvals.requester_agent_did NOT NULL), so a member's draw above the threshold was
refused outright ("a member's draw cannot ask one"; blocker state decider_only) unless the member was the owner or a named approver. And the
member's fund route answered the hold's 409 as a 502 ("treasury move failed"): its catch-all swallowed it.

Pinned:
  - a member's draw asks in the organization's room as that member and waits (409, state pending, the approval naming exactly this act); a retry
    under the same Idempotency-Key finds the same approval;
  - a decider's approval releases it once: the retry passes and consumes it (one use, by the member); the same act again passes (released
    already); another act asks again;
  - the asker cannot decide their own request, even once made an approver; the owner can;
  - a consumed card cannot be reused: another act naming it is refused, and the agents' consume route cannot use a member's approval;
  - the fund route answers the hold as a 409 with its blockers, never a 502;
  - the agent path is unchanged: an agent-asked approval reads back field for field as on V0673 (facts, card, record, statement keys).
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import select, text  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.middleware import request_facts as rq  # noqa: E402
from agentvault_registry.services import chat_approvals as ca  # noqa: E402
from agentvault_registry.services import pack_rules as pr  # noqa: E402
from tests.test_pack_hold_v0673_db import (  # noqa: E402,F401  (`world` is 73-P2's fixture)
    ORG, PAYER, _approvals, _approve, _events, _pay, _request, world,
)
from tests.test_room_org_approvals_v0670_db import Caller  # noqa: E402

FUND = "/api/v1/organizations/org-a/treasury/fund"
MEMBER = 3


async def _draw(w, amount=500, *, key="k-m1", developer=MEMBER, approval=None):
    """A member's treasury draw as the fund route's hold sees it; None when it may proceed, else the HTTPException."""
    token = _request(key, approval, FUND)
    try:
        async with w.mk() as db:
            await pr.hold_treasury_draw(db, org_id=ORG, developer_id=developer, agent_did=None, amount=amount, currency="AVT")
        return None
    except HTTPException as e:
        return e
    finally:
        rq._FACTS.reset(token)


def _state(e):
    assert isinstance(e, HTTPException) and e.status_code == 409, e
    b = e.detail["blockers"][0]
    return b.get("state"), b.get("approval_id")


async def _set_member(w, **cols):
    sets = ", ".join(f"{k} = :{k}" for k in cols)
    async with w.mk() as s:
        await s.execute(text(f"UPDATE organization_members SET {sets} WHERE developer_id = :d"), {**cols, "d": MEMBER})
        await s.commit()


@pytest.mark.asyncio
async def test_a_members_draw_asks_in_the_room_and_waits(world):
    w = world
    state, aid = _state(await _draw(w))
    assert state == "pending" and aid, aid                                                  # red before: decider_only, nothing asked
    [a] = await _approvals(w)
    assert (a.id, a.requester_agent_did, a.requester_developer_id, a.conversation_id) == (aid, None, MEMBER, w.room)
    assert a.artifact_sha256 and a.status == "pending"
    async with w.mk() as s:
        msg = (await s.execute(select(models.ChatMessage).where(models.ChatMessage.id == a.request_message_id))).scalars().one()
    assert (msg.kind, msg.card["type"], msg.sender_ptype, msg.sender_id) == ("card", "approval.request", "developer", str(MEMBER))
    assert msg.card["data"]["requester_developer_id"] == MEMBER and "requester_did" not in msg.card["data"]
    assert _state(await _draw(w)) == ("pending", aid)                                       # the retry finds the same approval
    assert len(await _approvals(w)) == 1
    assert [(o, ap, actor) for o, ap, _s, actor in await _events(w)] == [("held", aid, f"developer:{MEMBER}")]   # a retry while pending writes nothing


@pytest.mark.asyncio
async def test_a_deciders_approval_releases_it_once(world):
    w = world
    _st, aid = _state(await _draw(w))
    await _approve(w, aid)                                                                  # the owner decides
    assert await _draw(w) is None                                                           # the retry under its key passes
    [a] = await _approvals(w)
    assert a.consumed_at is not None and a.consumed_by_developer_id == MEMBER and a.consumed_by_agent_did is None
    assert await _draw(w) is None                                                           # the same act again: released already
    state, aid2 = _state(await _draw(w, key="k-m2"))                                        # another act asks again
    assert state == "pending" and aid2 != aid
    outcomes = [o for o, _ap, _s, _a in await _events(w)]
    assert outcomes == ["held", "released", "held"], outcomes


@pytest.mark.asyncio
async def test_the_asker_cannot_decide_their_own_request_even_as_an_approver(world):
    w = world
    _st, aid = _state(await _draw(w))
    await _set_member(w, can_approve=True)                                                  # made an approver after asking
    r = await Caller(w.mk).as_dev(MEMBER).call("POST", f"/conversations/{w.room}/approvals/decide",
                                                {"approval_ids": [aid], "decision": "approve"})
    assert r.status_code == 403 and "asked" in r.text, r.text
    [a] = await _approvals(w)
    assert a.status == "pending" and a.decided_by_developer_id is None
    await _approve(w, aid)                                                                  # the owner still can
    assert (await _approvals(w))[0].status == "approved"


@pytest.mark.asyncio
async def test_a_consumed_card_cannot_be_reused(world):
    w = world
    _st, aid = _state(await _draw(w))
    await _approve(w, aid)
    assert await _draw(w) is None
    e = await _draw(w, amount=700, key="k-m3", approval=aid)                                # another act naming the used approval
    assert e.status_code == 409 and "does not release" in e.detail["message"], e.detail
    r = await Caller(w.mk).as_agent(PAYER).call("POST", f"/approvals/{aid}/consume",
                                                 {"act_label": "anything", "act_sha256": (await _approvals(w))[0].artifact_sha256})
    assert r.status_code in (403, 409) and r.json().get("detail") is not None, r.text      # an agent cannot use a member's approval
    [a] = await _approvals(w)
    assert a.consumed_by_developer_id == MEMBER and a.consumed_by_agent_did is None


@pytest.mark.asyncio
async def test_the_fund_route_answers_the_hold_as_a_409_never_a_502(world, monkeypatch):
    w = world
    from agentvault_registry.routers import organizations as orgs
    from agentvault_registry.services import org_treasury
    await _set_member(w, role="admin")                                                      # an admin, not an approver
    monkeypatch.setattr(orgs, "get_organization_with_permission", _allowed)

    async def fund(db, **kw):                                                               # the hold, as fund_agent_from_org reaches it
        await pr.hold_treasury_draw(db, org_id=ORG, developer_id=MEMBER, agent_did=None, amount=500, currency="AVT")
        raise AssertionError("the hold should have answered")
    monkeypatch.setattr(org_treasury, "fund_agent_from_org", fund)
    token = _request("k-route", None, FUND)
    try:
        async with w.mk() as db:
            dev = await db.get(models.Developer, MEMBER)
            with pytest.raises(HTTPException) as e:
                await orgs.fund_org_agent(orgs.OrgFundRequest(agent_did=PAYER, amount="500"), org_id=ORG, idempotency_key="k-route",
                                          current_developer=dev, db=db)
    finally:
        rq._FACTS.reset(token)
    assert e.value.status_code == 409 and e.value.detail["blockers"][0]["state"] == "pending", e.value.detail   # red before: 502


async def _allowed(*a, **k):
    return None


AGENT_FACTS = ["type", "approval_id", "conversation_id", "org_id", "requester_agent_did", "title", "reason", "unlocks", "artifact_sha256",
               "artifact_label", "production_impact", "created_at", "expires_at", "client_ref"]
AGENT_CARD = {"approval_id", "title", "expires_at", "production_impact", "requester_did", "reason", "unlocks", "artifact_sha256", "artifact_label"}
AGENT_RECORD = ["id", "conversation_id", "status", "title", "reason", "unlocks", "artifact_sha256", "artifact_label", "production_impact",
                "requester", "created_at", "expires_at", "request_message_id", "request_digest", "consumed"]


@pytest.mark.asyncio
async def test_the_agent_path_reads_back_as_on_v0673(world):
    """An agent-asked approval: its facts, card, record and the requester's fields exactly as V0673 wrote them (no developer key anywhere)."""
    w = world
    e = await _pay(w, 500)
    assert e.status_code == 409
    [a] = await _approvals(w)
    assert (a.requester_agent_did, a.requester_developer_id, a.consumed_by_developer_id) == (PAYER, None, None)
    assert set(a.facts) == set(AGENT_FACTS) and a.facts["requester_agent_did"] == PAYER   # a JSONB column keeps the keys, not their order
    assert a.facts_digest == ca.digest(a.facts)
    card = ca.request_card(a)
    assert card["type"] == "approval.request" and set(card["data"]) == AGENT_CARD and card["data"]["requester_did"] == PAYER
    rec = ca.serialize(a, await _now(w), requester_name="payer")
    assert list(rec) == AGENT_RECORD and rec["requester"] == {"agent_did": PAYER, "name": "payer"}
    await _approve(w, a.id)
    [a] = await _approvals(w)
    stmt = a.decision_statement
    assert "requester_developer_id" not in stmt and stmt["requester_agent_did"] == PAYER
    assert await _pay(w, 500) is None                                                       # the agent's retry releases it, as before
    [a] = await _approvals(w)
    assert a.consumed_by_agent_did == PAYER and a.consumed_by_developer_id is None
    rec = ca.serialize(a, await _now(w))
    assert set(rec["consumed"]) == {"at", "by_agent_did", "act", "act_sha256"}


async def _now(w):
    async with w.mk() as s:
        return await ca.db_now(s)


def _migration():
    import importlib.util
    import pathlib
    path = pathlib.Path(__file__).resolve().parent.parent / "alembic" / "versions" / "0258_chat_approval_developer.py"
    spec = importlib.util.spec_from_file_location("m0258", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


async def _apply(w, step):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    mod = _migration()

    def run(sync_conn):
        with Operations.context(MigrationContext.configure(sync_conn)):
            getattr(mod, step)()
    async with w.mk() as s:
        await (await s.connection()).run_sync(run)
        await s.commit()


@pytest.mark.asyncio
async def test_the_migration_downgrades_and_upgrades(world):
    """0258 on the real table: the downgrade deletes the members' approvals and makes the agent column required again (the agents' kept); the
    upgrade brings the columns back, and the table refuses a row naming both requesters or neither."""
    w = world
    _st, _aid = _state(await _draw(w))                                                     # a member's approval
    assert (await _pay(w, 500)).status_code == 409                                         # an agent's
    await _apply(w, "downgrade")
    async with w.mk() as s:
        rows = (await s.execute(text("SELECT requester_agent_did FROM chat_approvals"))).all()
        nullable = (await s.execute(text("SELECT is_nullable FROM information_schema.columns WHERE table_schema = current_schema() "
                                         "AND table_name = 'chat_approvals' AND column_name = 'requester_agent_did'"))).scalar_one()
        cols = {r[0] for r in (await s.execute(text("SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() "
                                         "AND table_name = 'chat_approvals'"))).all()}
    assert [r[0] for r in rows] == [PAYER] and nullable == "NO"
    assert not {"requester_developer_id", "consumed_by_developer_id"} & cols
    await _apply(w, "upgrade")
    for agent, dev in (("did:x", 5), (None, None)):
        async with w.mk() as s:
            with pytest.raises(Exception) as e:
                await s.execute(text(
                    "INSERT INTO chat_approvals (id, conversation_id, requester_agent_did, requester_developer_id, client_ref, title, facts, "
                    "facts_digest, status, expires_at, production_impact) VALUES ('apr_x', :c, :a, :d, 'r', 't', '{}', 'd', 'pending', now(), false)"),
                    {"c": w.room, "a": agent, "d": dev})
            assert "ck_chat_approval_one_requester" in str(e.value)


@pytest.mark.asyncio
async def test_an_agent_cannot_use_a_members_approved_card_through_the_consume_route(world):
    """session-lead's review (work room seq 1223): on POST /chat/approvals/{id}/consume (agents only) the member check is the only thing that stops
    an agent in the room using up a member's approved card. Approved and unused, the agent naming its exact act: 403, and the card stays the member's."""
    w = world
    _st, aid = _state(await _draw(w))
    await _approve(w, aid)
    [a] = await _approvals(w)
    r = await Caller(w.mk).as_agent(PAYER).call("POST", f"/approvals/{aid}/consume", {"act_label": "the member's draw", "act_sha256": a.artifact_sha256})
    assert r.status_code == 403 and "only the member who asked" in r.text, r.text
    [a] = await _approvals(w)
    assert a.consumed_at is None and a.consumed_by_agent_did is None
    assert await _draw(w) is None                                                           # the member's own retry still uses it, once
    assert (await _approvals(w))[0].consumed_by_developer_id == MEMBER


@pytest.mark.asyncio
async def test_a_second_member_naming_the_approval_is_refused(world):
    """Another member (here the owner, who decided it) cannot use the member's approval: the rule refuses it and the one-use write repeats it."""
    w = world
    _st, aid = _state(await _draw(w))
    await _approve(w, aid)
    async with w.mk() as s:
        row = await ca.fetch(s, aid, fresh=True)
        now = await ca.db_now(s)
        refusal = ca.consume_refusal(row, agent_did=None, developer_id=1, act_sha256=row.artifact_sha256, now=now, role="owner",
                                     production=False)
        assert refusal is not None and refusal[0] == 403 and "only the member who asked" in refusal[1], refusal
        assert await ca.mark_consumed_by_developer(s, aid, developer_id=1, act_label="not theirs", act_sha256=row.artifact_sha256) is None
        await s.commit()
    [a] = await _approvals(w)
    assert a.consumed_at is None and a.consumed_by_developer_id is None
