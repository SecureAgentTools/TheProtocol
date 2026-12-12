"""V0684 83-EA: one approval pays for one act, and one act asks once, on a REAL Postgres.

- Two citations of one approval at once: one passes, the other waits for it (the approval's row is held while it is
  read) and is refused as spent (a 403, never a 500, never a second pass).
- With that hold skipped, the database itself refuses the second pass (the unique index of migration
  0315_gate_pass_once), and the gate answers that refusal the same way.
- The migration counts the passes that name one approval before it builds the index, and stops naming them.
- A blocked act retried with the same facts is answered with the confirmation already waiting for it: nobody is asked
  again, and retries that arrive together ask once. Past its hourly number of prompts a mandate's gate asks nobody.
- The hourly cap on a new device's prompts is counted under one lock per account and kind: requests that arrive
  together cannot pass it together.
- The create route refuses a compared fact (the unit, the counterparty, its home) that is not text (a 422, saying so).
- One lock order per mandate: a hand's record waiting to commit on its principal's chain, the principal's own blocked
  act, the hand citing its confirmation while the person approves or declines it or the expiry sweep lapses it: each
  is answered (a 403 or the decision), never a 500, no decision is lost, and an approval pays for one pass. An approved
  confirmation does not count toward the gate's hourly number, and the refusal past it says what it counted and when
  the next can be asked. A statement the database refuses while the gate asks leaves the block standing.

Presence is asked as production asks it today: the registry in enforce with no threshold of its own, an
organization's threshold above 0. RED on fe0bba062 (BASE): every test here but the control named in its docstring.
The tests of the section "one lock order per mandate" are RED on d764c64fd, but those whose docstrings say otherwise.

Skipped unless DISPUTES_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import asyncio
import datetime
import importlib.util
import json
import os
import pathlib
import re
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest

DB = os.environ.get("DISPUTES_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres it may wipe: set DISPUTES_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from alembic.operations import Operations  # noqa: E402
from alembic.runtime.migration import MigrationContext  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

VERSIONS = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions"
PAYEE = "did:theprotocol:test:payee-0001"
HOLD = 3.0          # seconds the first citation keeps its transaction open waiting for the second to read


@pytest.fixture
async def world(monkeypatch):
    from agentvault_registry.models import Base
    from agentvault_registry.services import liability as liab
    from agentvault_registry.services import org_policy
    from agentvault_registry.config import settings
    engine = create_async_engine(DB, pool_size=6)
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
    pushed = []

    async def org_settings(db, agent_did):
        return {"liability": {"mode": "enforce", "presence_threshold_avt": 1}}

    async def resolve(db, mandate, dev):
        return {"valid": True, "effective_scope": ["contracts.engage", "a2a.pay"], "reasons": []}

    async def present(dev_id):
        return "present"

    async def notify(kind, *a, **k):
        pushed.append(kind)
        return 1

    async def broadcast(*a, **k):
        return None
    monkeypatch.setattr(org_policy, "get_org_settings", org_settings)
    monkeypatch.setattr(liab, "resolve_mandate", resolve)
    monkeypatch.setattr(liab, "presence_state", present)
    monkeypatch.setattr("agentvault_registry.background_tasks.push_notify.notify", notify)
    monkeypatch.setattr("agentvault_registry.routers.websocket.manager.broadcast", broadcast)
    yield SimpleNamespace(engine=engine, maker=maker, liab=liab, pushed=pushed)
    await asyncio.sleep(0)          # the notices the gate left scheduled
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


def _act(amount="40", ref="a2a-pay:once-1"):
    return dict(action_ref=ref, amount=Decimal(amount), currency="AVT", counterparty_did=PAYEE)


async def _gate(w, m, act, chid=None):
    presence = {"method": "challenge", "challenge_id": chid} if chid else None
    async with w.maker() as s:
        await w.liab.check_liability_gate(s, m.agent, "a2a.pay", presence=presence, **act)
        await s.commit()


async def _refused(w, m, act, chid=None) -> str:
    with pytest.raises(HTTPException) as e:
        await _gate(w, m, act, chid)
    assert e.value.status_code == 403, e.value.detail
    return e.value.detail


def _asked_in(detail):
    found = re.search(r"presence challenge (lch_[0-9a-f]+) pushed", detail)
    return found.group(1) if found else None


async def _approve(w, chid):
    async with w.maker() as s:
        await s.execute(text("UPDATE liability_challenges SET status = 'approved', method = 'webauthn' WHERE id = :c"),
                        {"c": chid})
        await s.commit()


async def _count(w, sql, **params):
    async with w.maker() as s:
        return (await s.execute(text(sql), params)).scalar()


def _reason(detail):
    found = re.search(r"presence_required:([a-z_]+)", detail)
    assert found, detail
    return found.group(1)


async def _cite_together(w, m, monkeypatch, act, chid):
    """Two citations of one approval at once. The first passes the gate and keeps its transaction open until the
    second has read the approval (or HOLD seconds pass), then commits. Returns (the first's outcome, the second's
    outcome, the order in which the first began to commit and the second finished reading)."""
    order = []
    first_gated, second_read = asyncio.Event(), asyncio.Event()
    real = w.liab.verify_presence_citation

    async def verify(db, dev, presence, **kw):
        out = await real(db, dev, presence, **kw)
        if asyncio.current_task().get_name() == "second":
            order.append("second read")
            second_read.set()
        return out
    monkeypatch.setattr(w.liab, "verify_presence_citation", verify)
    presence = {"method": "challenge", "challenge_id": chid}

    async def first():
        async with w.maker() as s:
            await w.liab.check_liability_gate(s, m.agent, "a2a.pay", presence=presence, **act)
            first_gated.set()
            try:
                await asyncio.wait_for(second_read.wait(), HOLD)
            except asyncio.TimeoutError:
                pass
            order.append("first commits")
            await s.commit()
            return "passed"

    async def second():
        await first_gated.wait()
        async with w.maker() as s:
            try:
                await w.liab.check_liability_gate(s, m.agent, "a2a.pay", presence=presence, **act)
                await s.commit()
                return "passed"
            except HTTPException as e:
                return e

    a, b = await asyncio.gather(asyncio.create_task(first(), name="first"),
                                asyncio.create_task(second(), name="second"))
    return a, b, order


async def _approved_once(w, m):
    act = _act()
    chid = _asked_in(await _refused(w, m, act))
    assert chid
    await _approve(w, chid)
    return act, chid


async def _passes(w, chid):
    return await _count(w, "SELECT count(*) FROM liability_evidence WHERE event_type = 'gate_pass' "
                           "AND payload->>'presence_challenge_id' = :c", c=chid)


# ── one approval, one pass ───────────────────────────────────────────────────────────────────────────────────────────

async def test_two_citations_of_one_approval_at_once_pass_once_and_the_second_waits(world, monkeypatch):
    w = world
    m = await _mandate(w)
    act, chid = await _approved_once(w, m)
    first, second, order = await _cite_together(w, m, monkeypatch, act, chid)
    assert first == "passed"
    assert isinstance(second, HTTPException) and second.status_code == 403
    assert _reason(second.detail) == "challenge_already_spent"
    assert await _passes(w, chid) == 1
    assert order == ["first commits", "second read"]          # the second read the approval only once the first was done


async def test_with_the_hold_skipped_the_database_refuses_the_second_pass(world, monkeypatch):
    """With both holds skipped (the cited row's and the mandate's own), the database itself refuses the second pass."""
    w = world
    m = await _mandate(w)
    act, chid = await _approved_once(w, m)

    async def no_hold(*a, **k):
        return None
    monkeypatch.setattr(w.liab, "_hold_cited", no_hold)
    monkeypatch.setattr(w.liab, "hold_mandate", no_hold)
    first, second, order = await _cite_together(w, m, monkeypatch, act, chid)
    assert order == ["second read", "first commits"]          # both read the approval before either pass was written
    assert first == "passed"
    assert isinstance(second, HTTPException) and second.status_code == 403
    assert _reason(second.detail) == "challenge_already_spent"
    assert await _passes(w, chid) == 1


async def test_a_spent_approval_cited_again_later_is_refused(world):
    """Control (green on BASE as well): a citation after the pass was committed reads it and is refused."""
    w = world
    m = await _mandate(w)
    act, chid = await _approved_once(w, m)
    await _gate(w, m, act, chid)
    assert _reason(await _refused(w, m, act, chid)) == "challenge_already_spent"
    assert await _passes(w, chid) == 1


# ── the migration ────────────────────────────────────────────────────────────────────────────────────────────────────

def _mig():
    path = VERSIONS / "0315_gate_pass_once.py"
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


async def _run(conn, mod, fn):
    def go(sync_conn):
        ctx = MigrationContext.configure(sync_conn)
        with Operations.context(ctx):
            getattr(mod, fn)()
    await conn.run_sync(go)


async def _evidence(c, mid, seq, chid):
    await c.execute(text(
        "INSERT INTO liability_evidence (mandate_id, seq, event_type, payload, digest, prev_hash, chain_hash) "
        "VALUES (:m, :s, 'gate_pass', CAST(:p AS JSONB), 'd', '', 'c')"),
        {"m": mid, "s": seq, "p": json.dumps({"needed": "a2a.pay", "presence_challenge_id": chid})})


async def _index(w, name):
    async with w.engine.connect() as c:
        return (await c.execute(text("SELECT indexdef FROM pg_indexes WHERE indexname = :n"), {"n": name})).scalar()


async def test_the_migration_stops_on_an_approval_two_passes_name_and_names_them(world):
    w = world
    mig = _mig()
    assert (mig.revision, mig.down_revision) == ("0315_gate_pass_once", "0314_tutorial_achievements")
    m = await _mandate(w)
    async with w.engine.begin() as c:
        await c.execute(text(f"DROP INDEX {mig.INDEX}"))
        await _evidence(c, m.mid, 0, "lch_twice")
        await _evidence(c, m.mid, 1, "lch_twice")
        await _evidence(c, m.mid, 2, None)                  # passes no confirmation paid for are not counted
        await _evidence(c, m.mid, 3, None)
        await _evidence(c, m.mid, 4, "lch_once")
    with pytest.raises(RuntimeError) as e:
        async with w.engine.begin() as c:
            await _run(c, mig, "upgrade")
    said = str(e.value)
    assert "1 confirmation(s)" in said and "lch_twice: 2 passes" in said
    assert f"{m.mid}#0" in said and f"{m.mid}#1" in said and "lch_once" not in said
    assert await _index(w, mig.INDEX) is None
    async with w.engine.begin() as c:
        await c.execute(text("DELETE FROM liability_evidence WHERE mandate_id = :m AND seq = 1"), {"m": m.mid})
        await _run(c, mig, "upgrade")
    made = await _index(w, mig.INDEX)
    assert made and "UNIQUE" in made and "gate_pass" in made
    async with w.engine.begin() as c:
        await _run(c, mig, "downgrade")
    assert await _index(w, mig.INDEX) is None


# ── one act, one prompt ──────────────────────────────────────────────────────────────────────────────────────────────

async def _gate_prompts(w, m):
    return await _count(w, "SELECT count(*) FROM liability_challenges WHERE mandate_id = :m", m=m.mid)


async def test_a_blocked_act_retried_with_the_same_facts_asks_once(world):
    w = world
    m = await _mandate(w)
    first = await _refused(w, m, _act())
    retry = await _refused(w, m, _act())
    await asyncio.sleep(0.05)                                  # the pushes the gate scheduled
    assert _asked_in(first) and _asked_in(retry) == _asked_in(first)
    assert "nobody was asked again" in retry and "nobody was asked again" not in first
    assert await _gate_prompts(w, m) == 1
    assert w.pushed.count("security.liability_challenge") == 1
    # the act on other facts is another question
    other = await _refused(w, m, _act(amount="41"))
    assert _asked_in(other) not in (None, _asked_in(first))
    assert await _gate_prompts(w, m) == 2


async def test_blocked_retries_that_arrive_together_ask_once(world, monkeypatch):
    w = world
    m = await _mandate(w)
    real = w.liab._waiting_gate_prompt
    read = []
    both = asyncio.Event()

    async def waiting(*a, **k):
        out = await real(*a, **k)
        read.append(out)
        if len(read) == 2:
            both.set()
        try:                                                   # the other cannot read while this one holds the mandate
            await asyncio.wait_for(both.wait(), HOLD)
        except asyncio.TimeoutError:
            pass
        return out
    monkeypatch.setattr(w.liab, "_waiting_gate_prompt", waiting)
    details = await asyncio.gather(_refused(w, m, _act()), _refused(w, m, _act()))
    assert {_asked_in(d) for d in details} != {None}
    assert len({_asked_in(d) for d in details}) == 1
    assert await _gate_prompts(w, m) == 1


async def test_past_its_hourly_number_of_prompts_a_mandates_gate_asks_nobody(world, monkeypatch):
    w = world
    monkeypatch.setattr(w.liab, "GATE_PROMPTS_PER_MANDATE_HOUR", 2)
    m = await _mandate(w)
    asked = [await _refused(w, m, _act(amount=str(40 + i))) for i in range(3)]
    assert _asked_in(asked[0]) and _asked_in(asked[1])
    assert _asked_in(asked[2]) is None
    assert "no confirmation was asked" in asked[2] and "gate_prompt_limit" in asked[2]
    assert await _gate_prompts(w, m) == 2
    # the ones asked are still answered: a retry of the first act names its waiting confirmation
    assert _asked_in(await _refused(w, m, _act(amount="40"))) == _asked_in(asked[0])


# ── the hourly cap on a new device's prompts ─────────────────────────────────────────────────────────────────────────

async def _device_prompt(w, dev_id, n=1):
    async with w.maker() as s:
        for _ in range(n):
            await s.execute(text(
                "INSERT INTO liability_challenges (id, mandate_id, developer_id, action_type, action_ref, facts, nonce, "
                "challenge_hash, status, expires_at) VALUES (:id, NULL, :d, 'device_add', NULL, CAST('{}' AS JSONB), "
                "'n', 'h', 'pending', now() + interval '5 minutes')"), {"id": f"lch_{uuid.uuid4().hex}", "d": dev_id})
        await s.commit()


async def test_requests_that_arrive_together_cannot_pass_the_hourly_cap_together(world):
    from agentvault_registry.services import device_enrollment as de
    w = world
    m = await _mandate(w)
    await _device_prompt(w, m.dev_id, de.PROMPTS_PER_HOUR - 1)
    counted = []
    both = asyncio.Event()

    async def ask():
        """As a route asks: the cap, then its prompt, committed together."""
        async with w.maker() as s:
            try:
                await de.prompt_cap(s, SimpleNamespace(id=m.dev_id), action_type=de.CONFIRM_ACTION)
            except HTTPException as e:
                return e.status_code
            counted.append(1)
            if len(counted) == 2:
                both.set()
            try:                                               # the other cannot count while this one holds the account
                await asyncio.wait_for(both.wait(), HOLD)
            except asyncio.TimeoutError:
                pass
            await s.execute(text(
                "INSERT INTO liability_challenges (id, mandate_id, developer_id, action_type, action_ref, facts, nonce, "
                "challenge_hash, status, expires_at) VALUES (:id, NULL, :d, 'device_add', NULL, CAST('{}' AS JSONB), "
                "'n', 'h', 'pending', now() + interval '5 minutes')"), {"id": f"lch_{uuid.uuid4().hex}", "d": m.dev_id})
            await s.commit()
            return 200
    results = await asyncio.gather(ask(), ask())
    assert sorted(results) == [200, 429]
    assert await _count(w, "SELECT count(*) FROM liability_challenges WHERE developer_id = :d "
                           "AND action_type = 'device_add'", d=m.dev_id) == de.PROMPTS_PER_HOUR


# ── the create route: compared facts are text ────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("key,value", [("counterparty_did", {"did": PAYEE}), ("counterparty_did", [PAYEE]),
                                       ("counterparty_home_registry", 7), ("currency", {"unit": "AVT"})])
async def test_the_create_route_refuses_a_compared_fact_that_is_not_text(world, key, value):
    from agentvault_registry.models import Developer
    from agentvault_registry.routers import liability as L
    w = world
    m = await _mandate(w)
    facts = {"amount": "5", "currency": "AVT", "counterparty_did": PAYEE, key: value}
    async with w.maker() as s:
        dev = await s.get(Developer, m.dev_id)
        with pytest.raises(HTTPException) as e:
            await L.create_challenge(L.ChallengeCreateIn(mandate_id=m.mid, action_type="a2a.pay", action_ref="r-1",
                                                         facts=facts), dev=dev, db=s)
    assert e.value.status_code == 422
    assert e.value.detail["error"] == f"facts_v2_not_text:{key}"
    assert "text, or null" in e.value.detail["hint"]
    assert await _gate_prompts(w, m) == 0


# ── one lock order per mandate ───────────────────────────────────────────────────────────────────────────────────────

HAND = "did:theprotocol:test:hand-0001"
STEP = 15.0     # seconds a step of these tests waits for the other transaction's step before it fails


async def _waits_on_a_lock(w, timeout=10.0) -> bool:
    """True once another session of this database waits on a lock (pg_stat_activity); False after `timeout` seconds."""
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while loop.time() < end:
        async with w.engine.connect() as c:
            if (await c.execute(text(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                    "AND wait_event_type = 'Lock' AND pid <> pg_backend_pid()"))).scalar():
                return True
        await asyncio.sleep(0.05)
    return False


async def _answer(coro):
    """What a caller is answered: the call's result (None for a gate that passed), its HTTPException, or the database
    error a route would answer with a 500."""
    try:
        return await coro
    except Exception as e:      # noqa: BLE001
        return e


def _403(outcome) -> str:
    assert isinstance(outcome, HTTPException) and outcome.status_code == 403, repr(outcome)
    return outcome.detail


async def _hand_gate(w, m, s, ref, presence=None):
    """The gate a hand site asks after the hand's record: the principal's mandate, the hand among the facts."""
    await w.liab.check_liability_gate(s, m.agent, "a2a.pay", acting_hand_did=HAND, presence=presence, **_act(ref=ref))


async def _hand_act(w, m, ref, presence=None):
    """A hand's whole attempt in one transaction, as a hand site makes it: its record, then the gate."""
    async with w.maker() as s:
        await w.liab.record_hand_action(s, principal_did=m.agent, hand_did=HAND, action="a2a.pay", action_ref=ref)
        out = await _answer(_hand_gate(w, m, s, ref, presence))
        if out is None:
            await s.commit()
        return out


async def _hand_waiting_then(w, m, ref, decide, presence=None):
    """The hand's record waits to commit on the principal's chain while `decide` (another transaction) runs into it;
    once that one waits on a lock, the hand's gate runs in the same transaction as its record. Returns (the hand's
    answer, the decision's answer)."""
    recorded, go = asyncio.Event(), asyncio.Event()

    async def hand():
        async with w.maker() as s:
            await w.liab.record_hand_action(s, principal_did=m.agent, hand_did=HAND, action="a2a.pay", action_ref=ref)
            recorded.set()
            await go.wait()
            out = await _answer(_hand_gate(w, m, s, ref, presence))
            if out is None:
                await s.commit()
            return out

    async def decision():
        await asyncio.wait_for(recorded.wait(), STEP)
        return await _answer(decide())

    h, d = asyncio.create_task(hand()), asyncio.create_task(decision())
    try:
        await asyncio.wait_for(recorded.wait(), STEP)
        waited = await _waits_on_a_lock(w)
    finally:
        go.set()
        await asyncio.wait({h, d})      # each of its waits is bounded: no transaction outlives the test
    out = await asyncio.gather(h, d)
    assert waited, "the second transaction never waited on the hand's"
    return out


def _decide_by_code(w, monkeypatch, m):
    """The approve route as it runs, a person's code standing in for the enrolled device, under a posture with no read
    floor."""
    from agentvault_registry.routers import liability as L

    async def posture(db, ch):
        return "test", {"read_floor_ms": 0, "method_floor": "totp"}, m.agent
    monkeypatch.setattr(L, "_posture_for_challenge", posture)
    monkeypatch.setattr(w.liab, "verify_totp_for_dev", lambda dev, code: True)


async def _route(w, m, verb, chid):
    from agentvault_registry.models import Developer
    from agentvault_registry.routers import liability as L
    async with w.maker() as s:
        dev = await s.get(Developer, m.dev_id)
        if verb == "approve":
            return await L.approve_challenge(chid, L.ChallengeApproveIn(totp_code="123456"), request=None, dev=dev,
                                             db=s)
        return await L.deny_challenge(chid, None, dev=dev, db=s)


async def _status(w, chid):
    return await _count(w, "SELECT status FROM liability_challenges WHERE id = :c", c=chid)


async def _chain_ok(w, m):
    async with w.maker() as s:
        return (await w.liab.verify_chain(s, m.mid))[0]


async def test_a_hands_record_and_its_principals_blocked_act_are_each_answered_with_their_confirmation(world):
    """The hand's record waits to commit while its principal's own blocked act asks a confirmation, then the hand's
    gate asks one too: both are answered 403 with their own confirmation, neither with a 500."""
    w = world
    m = await _mandate(w)

    async def own_act():
        async with w.maker() as s:
            await w.liab.check_liability_gate(s, m.agent, "a2a.pay", **_act(ref="a2a-pay:own-1"))
    hand, own = await _hand_waiting_then(w, m, "a2a-pay:hand-1", own_act)
    asked = {_asked_in(_403(hand)), _asked_in(_403(own))}
    assert None not in asked and len(asked) == 2
    assert await _gate_prompts(w, m) == 2
    assert await _count(w, "SELECT count(*) FROM liability_evidence WHERE mandate_id = :m "
                           "AND event_type = 'hand_action'", m=m.mid) == 1
    assert await _chain_ok(w, m)


@pytest.mark.parametrize("verb", ["approve", "deny"])
async def test_a_hand_citing_its_confirmation_while_the_person_decides_it(world, monkeypatch, verb):
    """The hand's record waits to commit while the person approves (or declines) the hand's confirmation, and the hand
    cites it in that transaction: the decision is kept, the hand is answered 403 (the confirmation was still waiting
    when it read it), never a 500, and after an approval the hand's next attempt passes once."""
    w = world
    m = await _mandate(w)
    _decide_by_code(w, monkeypatch, m)
    ref = "a2a-pay:hand-2"
    chid = _asked_in(_403(await _hand_act(w, m, ref)))
    assert chid
    presence = {"method": "challenge", "challenge_id": chid}
    hand, decided = await _hand_waiting_then(w, m, ref, lambda: _route(w, m, verb, chid), presence)
    assert isinstance(decided, dict) and decided["status"] == {"approve": "approved", "deny": "denied"}[verb], decided
    assert _reason(_403(hand)) == "challenge_pending"
    assert await _status(w, chid) == decided["status"]
    if verb == "approve":
        assert await _hand_act(w, m, ref, presence) is None
        assert _reason(_403(await _hand_act(w, m, ref, presence))) == "challenge_already_spent"
        assert await _passes(w, chid) == 1
    else:
        assert _reason(_403(await _hand_act(w, m, ref, presence))) == "challenge_denied"
        assert await _passes(w, chid) == 0
    assert await _chain_ok(w, m)


async def test_a_hand_citing_its_confirmation_while_the_sweep_lapses_it(world):
    """The same with the expiry sweep deciding: the hand is answered 403 and asked again, the sweep keeps its denial on
    the chain, neither fails."""
    from agentvault_registry.background_tasks import liability_expiry as le
    w = world
    m = await _mandate(w)
    ref = "a2a-pay:hand-3"
    chid = _asked_in(_403(await _hand_act(w, m, ref)))
    async with w.maker() as s:
        await s.execute(text("UPDATE liability_challenges SET expires_at = now() - interval '1 second' WHERE id = :c"),
                        {"c": chid})
        await s.commit()

    async def sweep():
        async with w.maker() as s:
            swept = await le._sweep_challenges(s)
            await s.commit()
            return swept
    presence = {"method": "challenge", "challenge_id": chid}
    hand, swept = await _hand_waiting_then(w, m, ref, sweep, presence)
    assert swept == 1, repr(swept)
    assert _reason(_403(hand)) == "challenge_pending"
    assert _asked_in(hand.detail) not in (None, chid)
    assert await _status(w, chid) == "expired"
    assert await _count(w, "SELECT count(*) FROM liability_evidence WHERE mandate_id = :m AND event_type = "
                           "'challenge_denied' AND payload->>'challenge_id' = :c", m=m.mid, c=chid) == 1
    assert await _chain_ok(w, m)


async def test_a_citation_holds_its_mandate_before_the_confirmation_it_reads(world, monkeypatch):
    """Green on d764c64fd as well (no lock of a mandate there to wait on): the act cites its own confirmation, still
    waiting, and pauses holding it while the person approves it. The approval waits for the act, the act is answered
    403, the approval is kept; holding the confirmation's row before its mandate's lock, they waited for each other."""
    w = world
    m = await _mandate(w)
    _decide_by_code(w, monkeypatch, m)
    act = _act(ref="a2a-pay:own-2")
    chid = _asked_in(await _refused(w, m, act))
    real, held, go = w.liab._hold_cited, asyncio.Event(), asyncio.Event()

    async def hold_then_pause(*a, **k):
        await real(*a, **k)
        held.set()
        await go.wait()
    monkeypatch.setattr(w.liab, "_hold_cited", hold_then_pause)

    async def cite():
        async with w.maker() as s:
            await w.liab.check_liability_gate(s, m.agent, "a2a.pay",
                                              presence={"method": "challenge", "challenge_id": chid}, **act)

    async def approve():
        await asyncio.wait_for(held.wait(), STEP)
        return await _route(w, m, "approve", chid)
    c, a = asyncio.create_task(_answer(cite())), asyncio.create_task(_answer(approve()))
    try:
        await asyncio.wait_for(held.wait(), STEP)
        waited = await _waits_on_a_lock(w)
    finally:
        go.set()
        await asyncio.wait({c, a})      # each of its waits is bounded: no transaction outlives the test
    cited, approved = await asyncio.gather(c, a)
    assert waited
    assert _reason(_403(cited)) == "challenge_pending"
    assert isinstance(approved, dict) and approved["status"] == "approved", approved
    assert await _status(w, chid) == "approved"
    assert await _chain_ok(w, m)


async def test_a_statement_refused_while_the_gate_asks_leaves_the_block_standing(world, monkeypatch):
    """A statement the database refuses while the gate asks: nobody is asked, and the block is still written and
    answered 403, never a 500."""
    w = world
    m = await _mandate(w)

    async def refused(db, *a, **k):
        await db.execute(text("SELECT 1 / 0"))
    monkeypatch.setattr(w.liab, "_waiting_gate_prompt", refused)
    detail = await _refused(w, m, _act())
    assert _asked_in(detail) is None
    assert await _gate_prompts(w, m) == 0
    assert await _count(w, "SELECT count(*) FROM liability_evidence WHERE mandate_id = :m "
                           "AND event_type = 'gate_block'", m=m.mid) == 1


async def test_an_approved_confirmation_does_not_count_toward_the_hourly_number(world, monkeypatch):
    w = world
    monkeypatch.setattr(w.liab, "GATE_PROMPTS_PER_MANDATE_HOUR", 2)
    m = await _mandate(w)
    for amount in ("40", "41"):
        await _approve(w, _asked_in(await _refused(w, m, _act(amount=amount))))
    third = await _refused(w, m, _act(amount="42"))
    assert _asked_in(third), third
    assert await _gate_prompts(w, m) == 3


async def test_past_its_number_the_refusal_says_what_it_counted_and_when_the_next_can_be_asked(world, monkeypatch):
    w = world
    monkeypatch.setattr(w.liab, "GATE_PROMPTS_PER_MANDATE_HOUR", 2)
    m = await _mandate(w)
    first = _asked_in(await _refused(w, m, _act(amount="40")))
    second = _asked_in(await _refused(w, m, _act(amount="41")))
    async with w.maker() as s:
        await s.execute(text("UPDATE liability_challenges SET status = 'denied' WHERE id = :c"), {"c": second})
        await s.execute(text("UPDATE liability_challenges SET created_at = created_at - interval '10 minutes' "
                             "WHERE id = :c"), {"c": first})       # the next ask opens from the oldest one counted
        await s.commit()
    refused = await _refused(w, m, _act(amount="42"))
    assert _asked_in(refused) is None
    oldest = await _count(w, "SELECT created_at FROM liability_challenges WHERE id = :c", c=first)
    opens = (oldest + datetime.timedelta(hours=1)).astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert ("asked 2 that are not approved (1 waiting, 1 declined; an approved one is not counted), and it asks at "
            "most 2 an hour") in refused, refused
    assert f"the next can be asked from {opens}, or sooner once one that waits is approved." in refused, refused
    assert "still waiting; retry later" not in refused
