"""V0673 73-P2 (order gwo_8e7473d75d80ac7a4d59a92c; design 2 section 3.2, amendment 2), on a REAL PostgreSQL through the REAL spend gate and the REAL
approval routes: a payment at or above the organization's enforced threshold is held until a consumed approval for exactly that act.

Pinned (the order's list): held at the threshold, and the hold asks the approval itself (held = asked); released once (the owner approves, the retry
under the same Idempotency-Key passes and consumes it); a second use refused (another act cannot use it, nor can the consume route); an approval
for another act refused; shadow allows and counts (would_hold, no approval asked). Beside them: below the threshold nothing happens; the frame's
off reads nothing; no Idempotency-Key is told to send one; a contract binds contract_amount; a member's treasury draw (the owner draws: released
as its own draw; another member: held) and an agent's draw (asks as the agent). Every decision is one org_compliance_events row.

RED before: no hold (every payment passed), no table, no writer. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.middleware import request_facts as rq  # noqa: E402
from agentvault_registry.services import chat_federation as fed  # noqa: E402
from agentvault_registry.services import chat_service as cs  # noqa: E402
from agentvault_registry.services import pack_rules as pr  # noqa: E402
from tests.test_room_org_approvals_v0670_db import Caller  # noqa: E402

ORG = "org-a"
PAYER = "did:theprotocol:a.example:0000000a-0000-4000-8000-0000000000p1"     # an agent of the organization
PAYEE = "did:theprotocol:a.example:0000000a-0000-4000-8000-0000000000p2"
LONER = "did:theprotocol:a.example:0000000a-0000-4000-8000-0000000000p3"     # an agent of no organization
PACK = {"board": {"approval_thresholds": {"payment_amount": 100, "contract_amount": 1000, "mode": "enforce"}}}


@pytest.fixture
async def world(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        await conn.execute(text("ALTER TABLE organizations ADD COLUMN chat_enabled boolean NOT NULL DEFAULT false"))
        await conn.execute(text("ALTER TABLE organizations ADD COLUMN chat_open_policy varchar(32) DEFAULT 'owner_admin'"))
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as s:
        for i in (1, 3):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True))
        await s.flush()
        s.add(models.Organization(id=ORG, name="TheProtocol Sessions", slug="sessions", owner_id=1, is_active=True,
                                  settings={"compliance_packs": PACK}))
        await s.flush()
        await s.execute(text("UPDATE organizations SET chat_enabled = true"))
        s.add(models.OrganizationMember(id="om-1", organization_id=ORG, developer_id=1, role="owner", is_active=True))
        s.add(models.OrganizationMember(id="om-3", organization_id=ORG, developer_id=3, role="member", is_active=True))
        for did, org in ((PAYER, ORG), (PAYEE, None), (LONER, None)):
            s.add(models.Agent(did=did, client_id=f"c-{did[-3:]}", hashed_client_secret="x", creator_developer_id=1, status="active",
                               enforcement_status="active", organization_id=org))
        await s.commit()
    async with mk() as db:
        conv, _created, _row = await cs.open_org_room(db, cs.Actor("developer", developer_id=1, display_name="d1"), ORG)
        db.add(models.ConversationParticipant(conversation_id=conv.id, ptype="agent", agent_did=PAYER, role="member", state="active"))
        await db.commit()
        room = conv.id
    monkeypatch.setattr(fed, "self_base_url", lambda: "https://a.example")
    monkeypatch.setattr(cs, "deliver", lambda *a, **k: None)
    monkeypatch.setattr(cs, "spawn", lambda coro, what=None: coro.close())
    monkeypatch.setattr(fed, "wake_after_commit", lambda db: None)
    monkeypatch.delenv("CHAT_APPROVALS_ENABLED", raising=False)
    from agentvault_registry.security_oauth import audit_logger as _al

    async def _no_audit(*a, **k):
        return None
    monkeypatch.setattr(_al.SecurityAuditor, "log_event", _no_audit)

    async def _iso():
        return mk()
    monkeypatch.setattr(pr, "_isolated", _iso)                      # the hold's own session, on this database
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "enforce")
    monkeypatch.setenv("AGENT_RBAC_MODE", "off")                     # IRONKEY is not under test: the gate returns after the pack
    yield type("W", (), {"mk": mk, "room": room})
    await engine.dispose()


def _request(key=None, approval=None, path="/api/v1/teg/transfer"):
    headers = {}
    if key:
        headers["idempotency-key"] = key
    if approval:
        headers["x-approval-id"] = approval
    return rq._FACTS.set(rq.RequestFacts("POST", path, headers))


async def _pay(w, amount, *, key="k-1", approval=None, payer=PAYER, kind="payment", path="/api/v1/teg/transfer"):
    """The spend gate as a rail calls it; None when the act may proceed, else the HTTPException."""
    from agentvault_registry.security import enforce_agent_spend
    token = _request(key, approval, path)
    try:
        async with w.mk() as db:
            await enforce_agent_spend(db, payer, amount, currency="AVT", counterparty_did=PAYEE, same_registry=None, request=None,
                                      pack_kind=kind)
        return None
    except HTTPException as e:
        return e
    finally:
        rq._FACTS.reset(token)


async def _events(w):
    async with w.mk() as s:
        rows = (await s.execute(select(models.OrgComplianceEvent).order_by(models.OrgComplianceEvent.id))).scalars().all()
        return [(r.outcome, r.approval_id, r.act_sha256, r.actor) for r in rows]


async def _approvals(w):
    async with w.mk() as s:
        return (await s.execute(select(models.ChatApproval).order_by(models.ChatApproval.created_at))).scalars().all()


async def _approve(w, aid):
    r = await Caller(w.mk).as_dev(1).call("POST", f"/conversations/{w.room}/approvals/decide", {"approval_ids": [aid], "decision": "approve"})
    assert r.status_code == 200, r.text


def _blocker(e):
    assert isinstance(e, HTTPException) and e.status_code == 409, e
    return e.detail["message"], e.detail["blockers"][0]


@pytest.mark.asyncio
async def test_held_at_the_threshold_released_once_by_the_owners_approval(world):
    w = world
    msg, b = _blocker(await _pay(w, 100))                                                   # exactly the threshold
    assert "is held" in msg and b["state"] == "pending" and b["pack"] == "board" and b["threshold"] == "100", (msg, b)
    [a] = await _approvals(w)
    assert (a.id, a.requester_agent_did, a.artifact_sha256, a.status) == (b["approval_id"], PAYER, b["act_sha256"], "pending")
    assert [e[0] for e in await _events(w)] == ["held"]
    msg, b2 = _blocker(await _pay(w, 100))                                                  # retried before the decision: still held, no second ask
    assert b2["approval_id"] == a.id and b2["state"] == "pending" and len(await _approvals(w)) == 1
    await _approve(w, a.id)
    assert await _pay(w, 100) is None                                                       # released: the approval is consumed for this act
    [a] = await _approvals(w)
    assert (a.consumed_act_sha256, a.consumed_by_agent_did) == (b["act_sha256"], PAYER)
    assert [e[0] for e in await _events(w)] == ["held", "released"]
    assert await _pay(w, 100) is None                                                       # the same act again (its key): passes, nothing new
    assert [e[0] for e in await _events(w)] == ["held", "released"]


@pytest.mark.asyncio
async def test_a_second_use_and_an_approval_for_another_act_are_refused(world):
    w = world
    _msg, b = _blocker(await _pay(w, 500, key="k-a"))
    await _approve(w, b["approval_id"])
    assert await _pay(w, 500, key="k-a") is None
    msg, other = _blocker(await _pay(w, 500, key="k-b"))                                    # another act: its own hold, its own approval
    assert other["approval_id"] != b["approval_id"] and other["act_sha256"] != b["act_sha256"]
    msg, named = _blocker(await _pay(w, 500, key="k-b", approval=b["approval_id"]))         # naming the used approval for it
    assert "does not release this payment" in msg and "another act" in msg, msg
    msg, _ = _blocker(await _pay(w, 600, key="k-a"))                                         # the same key, another amount: another act
    assert "is held" in msg
    r = await Caller(w.mk).as_agent(PAYER).call("POST", f"/approvals/{b['approval_id']}/consume",
                                               {"act_label": "anything else", "act_sha256": other["act_sha256"], "production": False})
    assert r.status_code == 409 and "already used" in r.text, r.text                        # the consume route sees the one use too


@pytest.mark.asyncio
async def test_below_the_threshold_nothing_happens_and_the_frames_off_reads_nothing(world, monkeypatch):
    w = world
    assert await _pay(w, 99.99) is None and await _events(w) == [] and await _approvals(w) == []
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "off")
    assert await _pay(w, 5000) is None and await _events(w) == []
    assert await _pay(w, 5000, payer=LONER) is None                                          # an agent of no organization: no pack binds it


@pytest.mark.asyncio
async def test_shadow_allows_and_counts(world, monkeypatch):
    w = world
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "shadow")                                    # the frame lowers the enforced rule
    assert await _pay(w, 500) is None
    assert [e[0] for e in await _events(w)] == ["would_hold"] and await _approvals(w) == []
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "enforce")
    async with w.mk() as s:                                                                  # the rule's own mode in shadow
        await s.execute(text("UPDATE organizations SET settings = CAST(:v AS json) WHERE id = :o"),
                        {"v": '{"compliance_packs": {"board": {"approval_thresholds": {"payment_amount": 100, "mode": "shadow"}}}}', "o": ORG})
        await s.commit()
    assert await _pay(w, 500, key="k-s") is None
    assert [e[0] for e in await _events(w)] == ["would_hold", "would_hold"] and await _approvals(w) == []


@pytest.mark.asyncio
async def test_no_idempotency_key_is_told_to_send_one_and_nothing_is_asked(world):
    w = world
    msg, b = _blocker(await _pay(w, 500, key=None))
    assert b["needs"] == "idempotency_key" and "Idempotency-Key" in msg
    assert await _approvals(w) == [] and await _events(w) == []


@pytest.mark.asyncio
async def test_a_contract_binds_its_total_by_contract_amount(world):
    w = world
    assert await _pay(w, 500, kind="contract", path="/api/v1/contracts/v2") is None         # under contract_amount 1000
    msg, b = _blocker(await _pay(w, 1000, kind="contract", path="/api/v1/contracts/v2"))
    assert "contract is held" in msg and b["threshold"] == "1000"


@pytest.mark.asyncio
async def test_a_treasury_draw_the_owner_draws_another_member_is_held_an_agent_asks(world):
    w = world
    token = _request("k-t", None, "/api/v1/organizations/org-a/treasury/fund")
    try:
        async with w.mk() as db:
            await pr.hold_treasury_draw(db, org_id=ORG, developer_id=1, agent_did=None, amount=500, currency="AVT")      # the owner: passes
            with pytest.raises(HTTPException) as e:
                await pr.hold_treasury_draw(db, org_id=ORG, developer_id=3, agent_did=None, amount=500, currency="AVT")  # a member
            assert e.value.status_code == 409 and e.value.detail["blockers"][0]["state"] == "pending"     # V0674 74-RA: it asks, as the member
            await pr.hold_treasury_draw(db, org_id=ORG, developer_id=3, agent_did=None, amount=50, currency="AVT")       # below: passes
            with pytest.raises(HTTPException) as e:
                await pr.hold_treasury_draw(db, org_id=ORG, developer_id=None, agent_did=PAYER, amount=500, currency="AVT")
            assert e.value.detail["blockers"][0]["state"] == "pending"
    finally:
        rq._FACTS.reset(token)
    events = await _events(w)
    assert [(o, a) for o, _ap, _s, a in events] == [("released", "developer:1"), ("held", "developer:3"), ("held", PAYER)]
    async with w.mk() as s:
        first = (await s.execute(select(models.OrgComplianceEvent).order_by(models.OrgComplianceEvent.id))).scalars().first()
    assert first.detail["reason"] == "decider's own draw" and first.detail["role"] == "owner"
    assert [(a.requester_agent_did, a.requester_developer_id) for a in await _approvals(w)] == [(None, 3), (PAYER, None)]   # V0674 74-RA
