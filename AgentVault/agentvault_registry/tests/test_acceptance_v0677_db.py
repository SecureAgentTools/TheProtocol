"""V0677 77-A1 (order gwo_4896314c8c1859832137d95b; DESIGN_2026-11-25_AGREED_TESTS.md, part A1): agreed tests on a REAL PostgreSQL.

The design's proof for A1, each on the order's own event log:
  - an accept without a verdict is refused (on), logged (shadow), untouched (off);
  - a passing verdict settles; a failed one is refused, the order stays submitted for the reject step and a person, and the dispute's note
    names the verdict;
  - a verdict for another delivery or another agreement is refused, and a new delivery needs its own verdict;
  - a test named after the first bid is refused, and a test is never changed;
  - the checker is never a party or related to one, and a verdict counts only with the agreed checker's key;
  - no verdict by its time falls back to the poster's own check and the record says not measured, once;
  - the reaper leaves an order alone while its test waits for its verdict (switch off: as before);
  - a contract milestone carries a test on the contract's own log.
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE. Red before: no module acceptance.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import os
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import acceptance as acc  # noqa: E402
from agentvault_registry.services import quantum_receipts as qr  # noqa: E402

POSTER, WORKER, ATTESTOR, OWN_ATTESTOR, CLIENT = "did:a:poster", "did:a:worker", "did:a:attestor", "did:a:own-attestor", "did:a:client"
THEN = dt.datetime(2026, 11, 1, tzinfo=dt.timezone.utc)


def _key():
    ed25519, _s, _i = qr._crypto()
    return ed25519.Ed25519PrivateKey.generate()


@pytest.fixture
async def w(monkeypatch):
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    from agentvault_registry.services import code_changes as cc
    from agentvault_registry.services import quantum_acceptance as qa

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(qa, "settlement_gate", nothing)          # their own gates run before, untouched (the unit test pins that)
    monkeypatch.setattr(cc, "settlement_gate", nothing)
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    k, k_own, k_other = _key(), _key(), _key()
    async with mk() as s:
        for i in (1, 2, 3, 5):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True))
        await s.flush()
        for did, dev, key in ((POSTER, 1, None), (WORKER, 2, None), (ATTESTOR, 3, k), (OWN_ATTESTOR, 1, k_own), (CLIENT, 5, None)):
            s.add(models.Agent(did=did, client_id=f"c-{did.split(':')[-1]}", hashed_client_secret="x", creator_developer_id=dev, status="active",
                               created_at=THEN, public_key_jwk=qr.public_jwk(key) if key else None))
        await s.flush()
        # 77-A4: a checker holds the attestor role, as an admin of this registry (developer 9) granted it to an agent it did not create
        s.add(models.Developer(id=9, name="d9", email="d9@example.org", hashed_password="x", handle="d9", is_verified=True, is_admin=True))
        await s.flush()
        for did in (ATTESTOR, OWN_ATTESTOR):
            s.add(models.AgentRoleGrant(agent_did=did, grant_type="role", value="attestor", granted_by_dev_id=9))
        for oid in ("gwo_a1", "gwo_a2", "gwo_a3", "gwo_bid"):
            s.add(models.GuildWorkOrder(id=oid, poster_did=POSTER, title=f"order {oid}", spec="deliver a report", bounty=5,
                                        currency="ECU", status="open", created_at=THEN))
        await s.flush()
        s.add(models.GuildBid(order_id="gwo_bid", bidder_did=WORKER, price=5, status="open"))
        s.add(models.Contract(id="ctr_a1", client_did=CLIENT, title="a contract", currency="ECU", total_amount=5, status="offered",
                              created_at=THEN))
        await s.flush()
        s.add(models.ContractMilestone(id="ctm_a1", contract_id="ctr_a1", seq=1, title="part one", amount=5, status="pending"))
        await s.commit()
    yield SimpleNamespace(mk=mk, key=k, key_own=k_own, key_other=k_other)
    await engine.dispose()


ATTESTED = {"kind": "attested", "checker": {"kind": "agent", "did": ATTESTOR}}


async def _agree(w, ref, doc=ATTESTED, *, rail="guild_work_order", seq=None, actor=POSTER):
    async with w.mk() as s:
        out = await acc.agree(s, rail=rail, ref=ref, seq=seq, actor_did=actor, doc=doc)
        await s.commit()
        return out


async def _deliver(w, oid, deliverable, *, hours_ago=0):
    async with w.mk() as s:
        await s.execute(text("UPDATE guild_work_orders SET status='submitted', worker_did=:w, deliverable=CAST(:d AS JSONB), "
                             "submitted_at=now() - make_interval(hours => :h) WHERE id=:o"),
                        {"w": WORKER, "d": __import__("json").dumps(deliverable), "h": hours_ago, "o": oid})
        await s.commit()


async def _verdict(w, oid, outcome, *, key=None, delivery=None, agreement=None, checker=None, rail="guild_work_order", seq=None):
    async with w.mk() as s:
        row = await acc.work_row(s, rail, oid, seq)
        agreed, _v = await acc.recorded(s, rail, oid, seq)
        v = {"type": acc.VERDICT_TYPE, "agreement_digest": agreement or agreed["agreement_digest"],
             "delivery_digest": delivery or acc.delivery_digest(rail, row), "outcome": outcome, "evidence_digest": "sha256:" + "e" * 64,
             "checker": checker or {"kind": "agent", "did": ATTESTOR}, "signed_at": "2026-11-25T18:00:00+00:00"}
        out = await acc.file_verdict(s, rail=rail, ref=oid, seq=seq, verdict=acc.sign_verdict(v, key or w.key), actor_did=ATTESTOR)
        await s.commit()
        return out


async def _gate(w, oid, rail="guild_work_order", seq=None):
    async with w.mk() as s:
        await acc.settlement_gate(s, rail, oid, seq)
        await s.commit()


async def _refusal(coro):
    with pytest.raises((acc.AcceptanceRefusal, HTTPException)) as e:
        await coro
    return getattr(e.value, "code", None) or str(getattr(e.value, "detail", ""))


async def _state(w, oid):
    async with w.mk() as s:
        return tuple((await s.execute(text("SELECT status, acceptance_kind, acceptance_state FROM guild_work_orders WHERE id=:o"),
                                      {"o": oid})).one())


async def test_an_accept_without_a_verdict_is_refused_on_logged_in_shadow_untouched_off(w, monkeypatch, caplog):
    await _agree(w, "gwo_a1")
    await _deliver(w, "gwo_a1", {"report": "v1"})
    assert (await _refusal(_gate(w, "gwo_a1"))).startswith("acceptance_verdict_required")
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "shadow")
    with caplog.at_level(logging.WARNING):
        await _gate(w, "gwo_a1")
    assert "would be refused under GUILD_ACCEPTANCE_MODE=on: acceptance_verdict_required" in caplog.text
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "off")
    await _gate(w, "gwo_a1")
    assert await _state(w, "gwo_a1") == ("submitted", "attested", "agreed")


async def test_a_passing_verdict_settles_and_a_failed_one_is_refused_and_left_to_a_person(w):
    await _agree(w, "gwo_a1")
    await _deliver(w, "gwo_a1", {"report": "good"})
    assert (await _verdict(w, "gwo_a1", "passed"))["outcome"] == "passed"
    await _gate(w, "gwo_a1")
    assert await _state(w, "gwo_a1") == ("submitted", "attested", "passed")
    await _agree(w, "gwo_a2")
    await _deliver(w, "gwo_a2", {"report": "bad"})
    await _verdict(w, "gwo_a2", "failed")
    assert (await _refusal(_gate(w, "gwo_a2"))).startswith("acceptance_verdict_failed")
    assert await _state(w, "gwo_a2") == ("submitted", "attested", "failed"), "the order stays for the reject step and a person"
    async with w.mk() as s:
        note = await acc.dispute_note(s, "guild_work_order", "gwo_a2")
    assert note["outcome"] == "failed" and note["kind"] == "attested" and note["verdict_digest"].startswith("sha256:")


async def test_a_verdict_for_another_delivery_or_another_agreement_is_refused(w):
    await _agree(w, "gwo_a1")
    await _deliver(w, "gwo_a1", {"report": "v1"})
    other = qr.digest_of({"report": "something else"})
    assert await _refusal(_verdict(w, "gwo_a1", "passed", delivery=other)) == "other_delivery"
    assert await _refusal(_verdict(w, "gwo_a1", "passed", agreement="sha256:" + "0" * 64)) == "other_agreement"
    await _verdict(w, "gwo_a1", "passed")
    assert await _refusal(_verdict(w, "gwo_a1", "failed")) == "already_decided", "one verdict per delivery"
    await _deliver(w, "gwo_a1", {"report": "v2"})
    assert (await _refusal(_gate(w, "gwo_a1"))).startswith("acceptance_verdict_required"), "a new delivery needs its own verdict"


async def test_a_test_named_after_the_first_bid_is_refused_and_a_test_is_never_changed(w):
    assert await _refusal(_agree(w, "gwo_bid")) == "too_late"
    await _agree(w, "gwo_a1")
    assert await _refusal(_agree(w, "gwo_a1", {"kind": "schema"})) == "already_agreed"
    assert await _refusal(_agree(w, "gwo_a3", actor=WORKER)) == "not_the_payer"


async def test_the_checker_is_never_a_party_or_related_and_counts_only_with_its_key(w):
    own = {"kind": "attested", "checker": {"kind": "agent", "did": OWN_ATTESTOR}}
    assert await _refusal(_agree(w, "gwo_a1", own)) == "checker_related"
    assert await _refusal(_agree(w, "gwo_a1", {"kind": "attested", "checker": {"kind": "agent", "did": POSTER}})) in ("checker_unknown", "checker_related")
    await _agree(w, "gwo_a1")
    await _deliver(w, "gwo_a1", {"report": "v1"})
    assert await _refusal(_verdict(w, "gwo_a1", "passed", key=w.key_other)) == "bad_signature"
    assert await _refusal(_verdict(w, "gwo_a1", "passed", key=w.key_own, checker={"kind": "agent", "did": OWN_ATTESTOR})) == "not_the_checker"


async def test_no_verdict_by_its_time_falls_back_and_the_record_says_not_measured_once(w):
    await _agree(w, "gwo_a1", {**ATTESTED, "verdict_within_hours": 2})
    await _deliver(w, "gwo_a1", {"report": "v1"}, hours_ago=3)
    await _gate(w, "gwo_a1")
    await _gate(w, "gwo_a1")
    assert await _state(w, "gwo_a1") == ("submitted", "attested", "not_measured")
    async with w.mk() as s:
        n = (await s.execute(text("SELECT count(*) FROM guild_order_events WHERE order_id='gwo_a1' AND event_type='test_not_measured'"))).scalar()
    assert n == 1


async def test_the_reaper_leaves_an_order_alone_while_its_test_waits(w, monkeypatch):
    from agentvault_registry.background_tasks import guild_order_reaper as reaper
    flagged = []

    async def flag(db, oid, *a, **k):
        flagged.append(oid)
        return True
    monkeypatch.setattr(reaper, "_flag_disputed", flag)
    await _agree(w, "gwo_a1", {**ATTESTED, "verdict_within_hours": 720})
    await _deliver(w, "gwo_a1", {"report": "v1"}, hours_ago=8 * 24)
    async with w.mk() as s:
        await reaper._sweep_abandoned_submitted(s)
    assert flagged == [], "its verdict is still due"
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "off")
    async with w.mk() as s:
        await reaper._sweep_abandoned_submitted(s)
    assert flagged == ["gwo_a1"], "switched off, as before"


async def test_a_contract_milestone_carries_its_test_on_the_contracts_own_log(w):
    out = await _agree(w, "ctr_a1", ATTESTED, rail="contract_milestone", seq=1, actor=CLIENT)
    assert out["agreement"]["binding"] == {"rail": "contract_milestone", "ref": "ctr_a1", "seq": 1,
                                           "spec_digest": qr.digest_of({"title": "part one", "terms": {}})}
    async with w.mk() as s:
        await s.execute(text("UPDATE contract_milestones SET status='submitted', deliverable=CAST(:d AS JSONB), submitted_at=now() "
                             "WHERE contract_id='ctr_a1' AND seq=1"), {"d": '{"part": 1}'})
        await s.execute(text("UPDATE contracts SET status='active', provider_did=:p WHERE id='ctr_a1'"), {"p": WORKER})
        await s.commit()
    assert (await _refusal(_gate(w, "ctr_a1", "contract_milestone", 1))).startswith("acceptance_verdict_required")
    await _verdict(w, "ctr_a1", "passed", rail="contract_milestone", seq=1)
    await _gate(w, "ctr_a1", "contract_milestone", 1)


async def test_a_bid_in_flight_and_an_agreed_test_serialize_on_the_order(w):
    """The review's race (work room seq 2008): a bid holds the order's lock (as both bid routes now take it) and inserts its row; the
    agreement waits for that lock, then counts the bid and refuses. Without the bid's lock both would commit: a test named after a bid."""
    from agentvault_registry.routers import guild as G
    async with w.mk() as s1:
        await G._lock_order(s1, "gwo_a3")                     # as both bid routes take it
        await s1.execute(text("INSERT INTO guild_bids (order_id, bidder_did, price, status) VALUES ('gwo_a3', :w, 5, 'open')"), {"w": WORKER})
        agreeing = asyncio.create_task(_agree(w, "gwo_a3"))
        await asyncio.sleep(1.0)
        assert not agreeing.done(), "the agreement waits for the bid's lock"
        await s1.commit()
    assert await _refusal(asyncio.wait_for(agreeing, 30)) == "too_late"


async def test_a_bid_read_while_a_test_is_being_agreed_waits_and_then_sees_the_test(w):
    """Session-lead's gap on 77-A1 (work room seq 2109): the order the bid routes' lock exists for. The agreement holds the order (it read it
    FOR UPDATE and has not committed); a bid route's read, as both routes do it (G._lock_order, then G._load), waits for it and then sees the
    agreed test. The control, the same read without _lock_order, does not wait and sees no test: a bid placed on an order whose test is being
    named, without the bidder ever seeing that test. (The other order, a bid holding the order while the agreement reads it, is blocked by the
    bid row's foreign key even without the lock: test_a_bid_in_flight_and_an_agreed_test_serialize_on_the_order.)"""
    from agentvault_registry.routers import guild as G

    async def bid_read(oid, lock):
        async with w.mk() as s2:
            if lock:
                await G._lock_order(s2, oid)
            o = await G._load(s2, oid)
            await s2.rollback()
            return o.get("acceptance_kind")

    for oid, lock in (("gwo_a3", True), ("gwo_a2", False)):
        async with w.mk() as s1:
            await acc.agree(s1, rail="guild_work_order", ref=oid, seq=None, actor_did=POSTER, doc=ATTESTED)   # holds the order, uncommitted
            reading = asyncio.create_task(bid_read(oid, lock))
            await asyncio.sleep(1.0)
            waited = not reading.done()
            await s1.commit()
        seen = await asyncio.wait_for(reading, 30)
        if lock:
            assert waited and seen == "attested", ("the bid's read waits for the agreement and then sees its test", waited, seen)
        else:
            assert not waited and seen is None, ("the control: without the lock the read neither waits nor sees the test", waited, seen)


async def test_the_reaper_waits_for_the_current_deliverys_verdict_only(w, monkeypatch):
    from agentvault_registry.background_tasks import guild_order_reaper as reaper
    flagged = []

    async def flag(db, oid, *a, **k):
        flagged.append(oid)
        return True
    monkeypatch.setattr(reaper, "_flag_disputed", flag)
    await _agree(w, "gwo_a1", {**ATTESTED, "verdict_within_hours": 720})
    await _deliver(w, "gwo_a1", {"report": "v1"}, hours_ago=9 * 24)
    await _verdict(w, "gwo_a1", "failed")                          # a verdict on the first delivery ...
    async with w.mk() as s:                                          # ... then a second delivery, also older than the sweep's days
        await s.execute(text("UPDATE guild_work_orders SET deliverable=CAST(:d AS JSONB), submitted_at=now() - interval '8 days' "
                             "WHERE id='gwo_a1'"), {"d": '{"report": "v2"}'})
        await s.execute(text("UPDATE guild_order_events SET created_at = now() - interval '9 days' WHERE order_id='gwo_a1' "
                             "AND event_type='test_verdict'"))
        await s.commit()
    async with w.mk() as s:
        await reaper._sweep_abandoned_submitted(s)
    assert flagged == [], "the earlier delivery's verdict does not end the wait for this one"
    await _verdict(w, "gwo_a1", "failed")
    async with w.mk() as s:
        await reaper._sweep_abandoned_submitted(s)
    assert flagged == [], "90-HA: the failed test leaves the work open, so the poster is not the one to act yet"
    async with w.mk() as s:      # ... the time to hand in again ended more than the sweep's days ago
        done = await s.execute(text("UPDATE guild_work_orders SET again_until = now() - interval '8 days' "
                                    "WHERE id='gwo_a1' AND again_until IS NOT NULL"))
        assert done.rowcount == 1, "the verdict opened that time"
        await s.commit()
    async with w.mk() as s:
        await reaper._sweep_abandoned_submitted(s)
    assert flagged == ["gwo_a1"], "the current delivery's verdict ends the wait"
