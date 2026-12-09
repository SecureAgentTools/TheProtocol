"""V0683 83-DZ: the liability gate passes a cited confirmation only for the act it asked about, on a REAL Postgres.

Each kind of reference the gate is called with (a contract's creation, legacy and v2; an A2A payment under one
Idempotency-Key; an engagement; an acceptance; a milestone's release), through check_liability_gate itself: the gate's
403 asks for a confirmation of the act, the confirmation is approved, and the same reference with another amount,
unit, counterparty, counterparty home or acting hand is refused, naming the fact that differs; the act it was asked
about passes, once. A confirmation asked for another verb, the console's self-test, one made through the create route
(even with the act's own facts) and one whose hash is not made over its facts do not pass; a caller's facts never
name an acting hand.

Presence is asked as production asks it today: the registry in enforce with no threshold of its own, an
organization's threshold above 0. The mandate's own standing (resolve_mandate) is not what is read here.
RED on d60701ab7 (83-DY's tip before this change): every test here.

Skipped unless DISPUTES_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import asyncio
import os
import re
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest

DB = os.environ.get("DISPUTES_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres it may wipe: set DISPUTES_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

HAND, HAND2 = "did:theprotocol:test:hand-0001", "did:theprotocol:test:hand-0002"
PAYEE, PAYEE2 = "did:theprotocol:test:payee-0001", "did:theprotocol:test:payee-0002"
PROVIDER, PROVIDER2 = "did:theprotocol:test:provider-0001", "did:theprotocol:test:provider-0002"
CLIENT, CLIENT2 = "did:theprotocol:test:client-0001", "did:theprotocol:test:client-0002"


@pytest.fixture
async def world(monkeypatch):
    from agentvault_registry.models import Base
    from agentvault_registry.services import liability as liab
    from agentvault_registry.services import org_policy
    from agentvault_registry.config import settings
    engine = create_async_engine(DB, pool_size=4)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
        from agentvault_registry.security_oauth import audit_logger as al
        values = ", ".join(f"'{e.value}'" for e in al.SecurityEventType)
        await conn.execute(text(f"CREATE TYPE security_event_type AS ENUM ({values})"))
        await conn.run_sync(al.Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(settings, "LIABILITY_MODE", "enforce", raising=False)
    monkeypatch.setattr(settings, "LIABILITY_PRESENCE_THRESHOLD_AVT", 0.0, raising=False)

    async def org_settings(db, agent_did):
        return {"liability": {"mode": "enforce", "presence_threshold_avt": 1}}

    async def resolve(db, mandate, dev):
        return {"valid": True, "effective_scope": ["contracts.engage", "a2a.pay"], "reasons": []}

    async def present(dev_id):
        return "present"

    async def notify(*a, **k):
        return 1

    async def broadcast(*a, **k):
        return None
    monkeypatch.setattr(org_policy, "get_org_settings", org_settings)
    monkeypatch.setattr(liab, "resolve_mandate", resolve)
    monkeypatch.setattr(liab, "presence_state", present)
    monkeypatch.setattr("agentvault_registry.background_tasks.push_notify.notify", notify)
    monkeypatch.setattr("agentvault_registry.routers.websocket.manager.broadcast", broadcast)
    yield SimpleNamespace(maker=maker, liab=liab)
    await asyncio.sleep(0)          # the notices the gate and the create route left scheduled
    await engine.dispose()


async def _mandate(w):
    """A developer and one signed mandate underwriting one agent."""
    from agentvault_registry.models import Developer, LiabilityMandate
    tag = uuid.uuid4().hex[:8]
    async with w.maker() as s:
        dev = Developer(name=f"owner-{tag}", email=f"o{tag}@test.local", hashed_password="x", is_verified=True)
        s.add(dev)
        await s.flush()
        m = LiabilityMandate(id=f"lm_{uuid.uuid4().hex}", developer_id=dev.id, agent_did=f"did:theprotocol:test:agent-{tag}",
                             tier="T1", scope=["contracts.engage", "a2a.pay"], limits={}, status="signed",
                             presence_method="totp", authority_snapshot={}, content_hash="0" * 64)
        s.add(m)
        await s.commit()
        return SimpleNamespace(dev_id=dev.id, mid=m.id, agent=m.agent_did)


async def _gate(w, m, needed, act, chid=None):
    """One act through the gate, the confirmation `chid` cited when given."""
    presence = {"method": "challenge", "challenge_id": chid} if chid else None
    async with w.maker() as s:
        await w.liab.check_liability_gate(s, m.agent, needed, presence=presence, **act)
        await s.commit()


async def _refused(w, m, needed, act, chid=None) -> str:
    with pytest.raises(HTTPException) as e:
        await _gate(w, m, needed, act, chid)
    assert e.value.status_code == 403, e.value.detail
    return e.value.detail


async def _asked(w, m, needed, act) -> str:
    """The gate's own question for this act: its 403 names the confirmation it asked for."""
    detail = await _refused(w, m, needed, act)
    found = re.search(r"presence challenge (lch_[0-9a-f]+) pushed", detail)
    assert found, detail
    return found.group(1)


async def _approve(w, chid):
    """The human's approval (the approve route's checks are not what is read here)."""
    async with w.maker() as s:
        await s.execute(text("UPDATE liability_challenges SET status = 'approved', method = 'webauthn' WHERE id = :c"),
                        {"c": chid})
        await s.commit()


async def _made_by_hand(w, m, action_type, action_ref, facts) -> str:
    """A confirmation made through the create route (POST /api/v1/liability/challenges), as its caller makes one."""
    from agentvault_registry.models import Developer
    from agentvault_registry.routers import liability as L
    async with w.maker() as s:
        dev = await s.get(Developer, m.dev_id)
        out = await L.create_challenge(L.ChallengeCreateIn(mandate_id=m.mid, action_type=action_type,
                                                           action_ref=action_ref, facts=facts), dev=dev, db=s)
    return out["id"]


def _reason(detail):
    found = re.search(r"presence_required:([a-z_]+(?::[a-z_,]+)?)", detail)
    assert found, detail
    return found.group(1)


async def _spent_by(w, chid):
    async with w.maker() as s:
        return (await s.execute(text("SELECT count(*) FROM liability_evidence WHERE event_type = 'gate_pass' "
                                     "AND payload->>'presence_challenge_id' = :c"), {"c": chid})).scalar()


KINDS = [
    pytest.param("contracts.engage",
                 dict(action_ref="contract-create", amount=Decimal("40"), currency="AVT", counterparty_did=None,
                      acting_hand_did=HAND),
                 [("amount", dict(amount=Decimal("41"))), ("counterparty_did", dict(counterparty_did=PROVIDER)),
                  ("acting_hand_did", dict(acting_hand_did=HAND2)), ("currency", dict(currency="BVT"))],
                 id="contract-create"),
    pytest.param("contracts.engage",
                 dict(action_ref="contract-create", amount=Decimal("40"), currency="AVT", counterparty_did=PROVIDER,
                      counterparty_home_registry=None, acting_hand_did=HAND),
                 [("amount", dict(amount=Decimal("400"))), ("counterparty_did", dict(counterparty_did=PROVIDER2)),
                  ("counterparty_home_registry", dict(counterparty_home_registry="https://other.example.test"))],
                 id="contract-create-v2"),
    pytest.param("a2a.pay",
                 dict(action_ref="a2a-pay:key-0001", amount=40.0, currency="AVT", counterparty_did=PAYEE),
                 [("amount", dict(amount=41.0)), ("counterparty_did", dict(counterparty_did=PAYEE2)),
                  ("acting_hand_did", dict(acting_hand_did=HAND))],
                 id="a2a-pay-same-key"),
    pytest.param("contracts.engage",
                 dict(action_ref=f"contract-engage:{PROVIDER}", amount=Decimal("40"), currency="AVT",
                      counterparty_did=PROVIDER, counterparty_home_registry="https://peer.example.test",
                      acting_hand_did=HAND),
                 [("amount", dict(amount=Decimal("40.01"))),
                  ("counterparty_home_registry", dict(counterparty_home_registry="https://other.example.test")),
                  ("acting_hand_did", dict(acting_hand_did=None))],
                 id="engage"),
    pytest.param("contracts.engage",
                 dict(action_ref="contract-accept:ctr_0001", amount=Decimal("40.000000000000000000"), currency="AVT",
                      counterparty_did=CLIENT, counterparty_home_registry=None, acting_hand_did=HAND),
                 [("amount", dict(amount=Decimal("40.5"))), ("counterparty_did", dict(counterparty_did=CLIENT2)),
                  ("acting_hand_did", dict(acting_hand_did=HAND2))],
                 id="accept"),
    pytest.param("contracts.engage",
                 dict(action_ref="ctr_0001:m1", amount=Decimal("10.000000000000000000"), currency="BVT",
                      counterparty_did=PROVIDER, counterparty_home_registry=None, acting_hand_did=HAND),
                 [("amount", dict(amount=Decimal("100.000000000000000000"))), ("currency", dict(currency="AVT")),
                  ("counterparty_did", dict(counterparty_did=PROVIDER2))],
                 id="milestone"),
]


@pytest.mark.parametrize("needed,act,others", KINDS)
async def test_a_confirmation_passes_only_for_the_act_it_was_asked_about(world, needed, act, others):
    w = world
    m = await _mandate(w)
    chid = await _asked(w, m, needed, act)
    await _approve(w, chid)
    for axis, change in others:
        detail = await _refused(w, m, needed, {**act, **change}, chid)
        assert _reason(detail) == f"challenge_other_facts:{axis}", (axis, detail)
    assert await _spent_by(w, chid) == 0
    await _gate(w, m, needed, act, chid)                  # control: the act it was asked about passes
    assert await _spent_by(w, chid) == 1
    assert _reason(await _refused(w, m, needed, act, chid)) == "challenge_already_spent"


async def test_a_confirmation_asked_for_another_verb_does_not_pass(world):
    w = world
    m = await _mandate(w)
    act = dict(action_ref="ref-0001", amount=Decimal("40"), currency="AVT", counterparty_did=PAYEE)
    chid = await _asked(w, m, "a2a.pay", act)
    await _approve(w, chid)
    assert _reason(await _refused(w, m, "contracts.engage", act, chid)) == "challenge_other_verb"
    await _gate(w, m, "a2a.pay", act, chid)               # control: under its own verb it passes


async def test_a_callers_facts_never_name_an_acting_hand(world):
    """The confirm screen's hand line comes from the gate's own question only: the create route refuses it."""
    w = world
    m = await _mandate(w)
    facts = {"amount": "40", "currency": "AVT", "counterparty_did": None, "acting_hand_did": HAND}
    with pytest.raises(HTTPException) as e:
        await _made_by_hand(w, m, "contracts.engage", "contract-create", facts)
    assert e.value.status_code == 422 and e.value.detail["keys"] == ["acting_hand_did"], e.value.detail
    facts.pop("acting_hand_did")
    assert await _made_by_hand(w, m, "contracts.engage", "contract-create", facts)   # control: without it, made


async def test_the_create_route_cannot_make_a_confirmation_a_gate_accepts(world):
    """The create route's confirmation carries its caller's facts: even with the gate's verb, the act's reference and
    the act's own facts (or facts claiming the gate's mark) it is not the gate's question; the console's self-test for
    the act's reference is the self-test."""
    w = world
    m = await _mandate(w)
    act = dict(action_ref="contract-create", amount=Decimal("40"), currency="AVT", counterparty_did=None)
    facts = {"amount": "40", "currency": "AVT", "counterparty_did": None}
    same = await _made_by_hand(w, m, "contracts.engage", "contract-create", facts)
    marked = await _made_by_hand(w, m, "contracts.engage", "contract-create", {**facts, "auto_stepped_up": True})
    self_test = await _made_by_hand(w, m, "cockpit.test", "contract-create", {"note": "self-test"})
    for chid in (same, marked, self_test):
        await _approve(w, chid)
    assert _reason(await _refused(w, m, "contracts.engage", act, same)) == "challenge_not_from_the_gate"
    assert _reason(await _refused(w, m, "contracts.engage", act, marked)) == "challenge_not_from_the_gate"
    assert _reason(await _refused(w, m, "contracts.engage", act, self_test)) == "challenge_self_test"
    asked = await _asked(w, m, "contracts.engage", act)   # control: the gate's own question for the act
    await _approve(w, asked)
    await _gate(w, m, "contracts.engage", act, asked)


async def test_a_confirmation_whose_hash_is_not_made_over_its_facts_does_not_pass(world):
    w = world
    m = await _mandate(w)
    act = dict(action_ref="a2a-pay:key-0002", amount=40.0, currency="AVT", counterparty_did=PAYEE)
    chid = await _asked(w, m, "a2a.pay", act)
    await _approve(w, chid)
    async with w.maker() as s:
        await s.execute(text("UPDATE liability_challenges SET challenge_hash = :h WHERE id = :c"),
                        {"h": "0" * 64, "c": chid})
        await s.commit()
    assert _reason(await _refused(w, m, "a2a.pay", act, chid)) == "challenge_hash_other_facts"
