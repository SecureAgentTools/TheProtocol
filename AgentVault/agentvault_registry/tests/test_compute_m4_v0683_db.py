"""V0683 83-PH: a compute job settles through the tolerance check with its canaries, on a REAL PostgreSQL, through the
Guild's own submit, a contract milestone's submit_as, the opening route and the one gate.

- the agreed test tolerance (services/acceptance_tolerance, services/numeric_tolerance): no verdict while the
  opening is hidden, and the gate says the poster shows it; the opening is the poster's (the client's) to show, after a
  delivery and never before; a wrong opening is refused by its digest; the right one records the registry's verdict on
  the delivery standing, its evidence the opening's digest, once (showing it again answers the same verdict);
- a provider twice epsilon off on the canaries fails and the gate refuses; once the opening was shown, no other delivery
  of the work is checked against it, and it does not pay through the test: failed, and the gate refuses;
- a tolerance test gates a payout only under COMPUTE_WORKLOADS_MODE on: under shadow the gate logs what on would refuse;
- a float in a result is refused at its delivery under on, and nothing is stored;
- a contract milestone settles the same way; off, the route refuses and nothing is read.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE. RED on v0683/83-ph's M3 tip (3c69972f4): the kind is
refused as unknown and the opening route does not exist.
"""
from __future__ import annotations

import datetime as dt
import json
import os
from fractions import Fraction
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
from agentvault_registry.services import numeric_tolerance as nt  # noqa: E402
from agentvault_registry.services import quantum_receipts as qr  # noqa: E402

POSTER, WORKER, CLIENT = "did:a:poster", "did:a:worker", "did:a:client"
THEN = dt.datetime(2026, 11, 1, tzinfo=dt.timezone.utc)
ORDERS = ("gwo_c1", "gwo_c2", "gwo_c3", "gwo_c4", "gwo_c5")
EPS = Fraction(1, 100)
TRUTH = [[f"{i}.000", f"{i}.500"] for i in range(8)]
CANARIES = (1, 4, 6)
SALT = "3c" * 16


def _plus(x, d):
    n = int((Fraction(x) + d) * 1000)
    return f"{n // 1000}.{n % 1000:03d}"


CLOSE = [[_plus(x, EPS / 2) for x in row] for row in TRUTH]           # half epsilon off: within
CHEAP = [[_plus(x, 2 * EPS) for x in row] for row in TRUTH]           # twice epsilon off everywhere


def _committed(salt=SALT):
    opening = {"checked": [{"index": i, "reference": TRUTH[i]} for i in CANARIES], "salt": salt}
    params = {"template": "numeric-tolerance/v1.0", "metric": "linf", "epsilon": "1/100", "scale": 3, "items": len(TRUTH),
              "checked": {"count": 3, "min_passed": 3}, "opening_digest": nt.digest_of(opening),
              "rates": {"false_accept": "0", "false_reject": "0"}}
    return {"kind": "tolerance", "params": params}, opening


@pytest.fixture
async def w(monkeypatch):
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    monkeypatch.setenv("COMPUTE_WORKLOADS_MODE", "on")            # the kind opens where the registry serves compute workloads
    monkeypatch.setenv("GUILD_ENABLED", "true")
    monkeypatch.setenv("CONTRACTS_V2_ENABLED", "true")
    from agentvault_registry.background_tasks import push_notify
    from agentvault_registry.routers import acceptance as A
    from agentvault_registry.routers import guild as G
    from agentvault_registry.services import code_changes as cc
    from agentvault_registry.services import contract_settlement as cs
    from agentvault_registry.services import deal_thread_events as dte
    from agentvault_registry.services import guild_live_card
    from agentvault_registry.services import quantum_acceptance as qa

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(qa, "settlement_gate", nothing)          # their own gates run before, untouched
    monkeypatch.setattr(cc, "settlement_gate", nothing)
    for mod, name in ((G, "_emit"), (G, "_guild_webhook"), (cs, "emit"), (cs, "webhook"), (guild_live_card, "refresh_soon")):
        monkeypatch.setattr(mod, name, lambda *a, **k: None)     # what a delivery tells others once committed: not this test's
    monkeypatch.setattr(push_notify, "notify_agent_owners", nothing)
    monkeypatch.setattr(dte, "post_milestone", nothing)
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as s:
        for i in (1, 2, 3):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True))
        await s.flush()
        for did, dev in ((POSTER, 1), (WORKER, 2), (CLIENT, 3)):
            s.add(models.Agent(did=did, client_id=f"c-{did.split(':')[-1]}", hashed_client_secret="x", creator_developer_id=dev,
                               status="active", created_at=THEN))
        await s.flush()
        for oid in ORDERS:
            s.add(models.GuildWorkOrder(id=oid, poster_did=POSTER, title=f"order {oid}", spec="run the batch", bounty=5,
                                        currency="ECU", status="open", created_at=THEN))
        s.add(models.Contract(id="ctr_c1", client_did=CLIENT, title="a compute contract", currency="ECU", total_amount=5,
                              status="offered", created_at=THEN))
        await s.flush()
        s.add(models.ContractMilestone(id="ctm_c1", contract_id="ctr_c1", seq=1, title="the batch", amount=5, status="pending"))
        await s.commit()
    yield SimpleNamespace(mk=mk, G=G, A=A)
    await engine.dispose()


async def _agree(w, ref, doc, *, rail="guild_work_order", seq=None, actor=POSTER):
    async with w.mk() as s:
        out = await acc.agree(s, rail=rail, ref=ref, seq=seq, actor_did=actor, doc=doc)
        await s.commit()
        return out


async def _award(w, oid):
    async with w.mk() as s:
        await s.execute(text("UPDATE guild_work_orders SET status='awarded', worker_did=:w, awarded_at=now() WHERE id=:o"),
                        {"w": WORKER, "o": oid})
        await s.commit()


async def _submit(w, oid, deliverable):
    async with w.mk() as s:
        return await w.G.submit(oid, w.G.SubmitIn(deliverable=deliverable), agent=SimpleNamespace(did=WORKER), db=s)


async def _show(w, ref, opening, *, actor=POSTER, rail="guild_work_order", seq=None):
    """The opening route's own function, as a request reaches it."""
    async with w.mk() as s:
        return await w.A.opening(w.A.OpeningIn(rail=rail, ref=ref, seq=seq, opening=opening), agent=SimpleNamespace(did=actor), db=s)


async def _gate(w, ref, rail="guild_work_order", seq=None):
    async with w.mk() as s:
        await acc.settlement_gate(s, rail, ref, seq)
        await s.commit()


async def _refusal(coro):
    with pytest.raises((acc.AcceptanceRefusal, HTTPException)) as e:
        await coro
    return getattr(e.value, "code", None) or str(getattr(e.value, "detail", ""))


async def _events(w, ref, etype, rail="guild_work_order"):
    async with w.mk() as s:
        if rail == "guild_work_order":
            rows = (await s.execute(text("SELECT actor_did, payload FROM guild_order_events WHERE order_id=:o AND event_type=:e "
                                         "ORDER BY seq"), {"o": ref, "e": etype})).all()
        else:
            rows = (await s.execute(text("SELECT actor_did, payload FROM contract_events WHERE contract_id=:o AND event_type=:e "
                                         "ORDER BY seq"), {"o": ref, "e": etype})).all()
    return [(a, p if isinstance(p, dict) else json.loads(p)) for a, p in rows]


async def _order(w, oid):
    async with w.mk() as s:
        o = dict((await s.execute(text("SELECT status, deliverable, acceptance_kind, acceptance_state FROM guild_work_orders "
                                       "WHERE id=:o"), {"o": oid})).mappings().one())
    if isinstance(o["deliverable"], str):
        o["deliverable"] = json.loads(o["deliverable"])
    return o


async def test_a_compute_job_settles_through_the_tolerance_check_with_its_canaries(w):
    doc, opening = _committed()
    await _agree(w, "gwo_c1", doc)
    assert (await _order(w, "gwo_c1"))["acceptance_kind"] == "tolerance"
    await _award(w, "gwo_c1")
    assert (await _refusal(_show(w, "gwo_c1", opening))).startswith("no_delivery")       # hidden until a delivery stands
    delivery = {"outputs": CLOSE, "note": "batch 7"}
    assert (await _submit(w, "gwo_c1", delivery))["status"] == "submitted"
    assert await _events(w, "gwo_c1", "test_verdict") == []                               # the opening is still the poster's
    got = await _refusal(_gate(w, "gwo_c1"))
    assert got.startswith("acceptance_verdict_required") and "POST /api/v1/acceptance/openings" in got, got
    assert (await _refusal(_show(w, "gwo_c1", opening, actor=WORKER))).startswith("not_the_payer")
    wrong = {**opening, "salt": "4d" * 16}
    got = await _refusal(_show(w, "gwo_c1", wrong))
    assert got == "opening_invalid: the opening's digest is not the one committed in the agreement", got
    out = await _show(w, "gwo_c1", opening)
    assert (out["outcome"], out["counts"], out["rung"], out["already"]) == ("passed", {"checked": 3, "within": 3}, 2, False)
    assert out["reason"] == "3 of 3 checked outputs within linf 1/100 (at least 3 needed)"
    [(actor, ev)] = await _events(w, "gwo_c1", "test_verdict")
    v = ev["verdict"]
    assert actor is None and v["checker"] == {"kind": "registry"} and v["outcome"] == "passed"
    assert v["evidence_digest"] == doc["params"]["opening_digest"] and v["delivery_digest"] == qr.digest_of(delivery)
    again = await _show(w, "gwo_c1", opening)
    assert again["already"] is True and again["verdict_digest"] == out["verdict_digest"] == ev["verdict_digest"]
    assert len(await _events(w, "gwo_c1", "test_verdict")) == 1
    await _gate(w, "gwo_c1")                                                                # settles
    assert (await _order(w, "gwo_c1"))["acceptance_state"] == "passed"


async def test_twice_epsilon_off_on_the_canaries_fails_and_a_spent_opening_checks_no_later_delivery(w):
    doc, opening = _committed()
    await _agree(w, "gwo_c2", doc)
    await _award(w, "gwo_c2")
    await _submit(w, "gwo_c2", {"outputs": CHEAP})
    out = await _show(w, "gwo_c2", opening)
    assert (out["outcome"], out["counts"]) == ("failed", {"checked": 3, "within": 0})
    got = await _refusal(_gate(w, "gwo_c2"))
    assert got.startswith("acceptance_verdict_failed") and "0 of 3 checked outputs" in got, got
    # the references are out now: a delivery stored after it is not checked against them, and does not pay through the test
    async with w.mk() as s:
        await s.execute(text("UPDATE guild_work_orders SET status='awarded' WHERE id='gwo_c2'"))
        await s.commit()
    await _submit(w, "gwo_c2", {"outputs": TRUTH})
    verdicts = [p["verdict"] for _a, p in await _events(w, "gwo_c2", "test_verdict")]
    assert [x["outcome"] for x in verdicts] == ["failed", "failed"]
    from agentvault_registry.services import acceptance_tolerance as tol
    assert verdicts[1]["reason"] == tol.SPENT_REASON and verdicts[1]["evidence_digest"] == verdicts[1]["delivery_digest"]
    again = await _show(w, "gwo_c2", opening)
    assert (again["outcome"], again["already"]) == ("failed", True)
    got = await _refusal(_gate(w, "gwo_c2"))                                                # refuses, at any time
    assert got.startswith("acceptance_verdict_failed") and "does not pay through the test" in got, got
    assert await _events(w, "gwo_c2", "test_not_measured") == []
    assert (await _order(w, "gwo_c2"))["acceptance_state"] == "failed"


async def test_under_shadow_a_tolerance_test_gates_no_payout(w, monkeypatch, caplog):
    doc, opening = _committed()
    await _agree(w, "gwo_c5", doc)
    await _award(w, "gwo_c5")
    await _submit(w, "gwo_c5", {"outputs": CHEAP})
    assert (await _refusal(_gate(w, "gwo_c5"))).startswith("acceptance_verdict_required")     # on: no verdict yet
    monkeypatch.setenv("COMPUTE_WORKLOADS_MODE", "shadow")
    await _gate(w, "gwo_c5")                                                                # shadow: logs, never refuses
    out = await _show(w, "gwo_c5", opening)                                                 # still checked under shadow
    assert out["outcome"] == "failed"
    caplog.clear()
    await _gate(w, "gwo_c5")
    assert "[ACCEPTANCE-SHADOW]" in caplog.text and "acceptance_verdict_failed" in caplog.text
    monkeypatch.setenv("COMPUTE_WORKLOADS_MODE", "enforce")                                 # unknown: off, never refuses
    await _gate(w, "gwo_c5")
    monkeypatch.setenv("COMPUTE_WORKLOADS_MODE", "on")
    assert (await _refusal(_gate(w, "gwo_c5"))).startswith("acceptance_verdict_failed")


async def test_a_float_in_a_result_is_refused_at_its_delivery_and_nothing_is_stored(w):
    doc, _opening = _committed()
    await _agree(w, "gwo_c3", doc)
    await _award(w, "gwo_c3")
    floats = {"outputs": [[float(Fraction(x)) for x in row] for row in TRUTH]}
    got = await _refusal(_submit(w, "gwo_c3", floats))
    assert got.startswith("acceptance_delivery_not_canonical") and "floating-point" in got, got
    o = await _order(w, "gwo_c3")
    assert o["status"] == "awarded" and o["deliverable"] is None


async def test_a_contract_milestone_settles_through_the_tolerance_check(w):
    from agentvault_registry.routers import contracts_v2 as V2
    doc, opening = _committed()
    await _agree(w, "ctr_c1", doc, rail="contract_milestone", seq=1, actor=CLIENT)
    async with w.mk() as s:
        await s.execute(text("UPDATE contracts SET status='agreed', provider_did=:p, escrow_ref='ctrref:ctr_c1' WHERE id='ctr_c1'"), {"p": WORKER})
        await s.commit()
    async with w.mk() as s:
        assert (await V2.submit_as(s, "ctr_c1", 1, WORKER, {"outputs": CLOSE}))["status"] == "submitted"
    assert await _events(w, "ctr_c1", "test_verdict", rail="contract_milestone") == []
    assert (await _refusal(_show(w, "ctr_c1", opening, rail="contract_milestone", seq=1))).startswith("not_the_payer")
    out = await _show(w, "ctr_c1", opening, actor=CLIENT, rail="contract_milestone", seq=1)
    assert out["outcome"] == "passed"
    [(_a, ev)] = await _events(w, "ctr_c1", "test_verdict", rail="contract_milestone")
    assert ev["verdict"]["outcome"] == "passed" and ev["milestone"] == 1
    await _gate(w, "ctr_c1", "contract_milestone", 1)


async def test_off_the_opening_is_refused_and_nothing_is_read(w, monkeypatch):
    """Off, either switch: agreed tests switched off, or a registry that serves no compute workloads (a test agreed before
    it was switched off falls back as one with no verdict)."""
    doc, opening = _committed()
    await _agree(w, "gwo_c4", doc)
    await _award(w, "gwo_c4")
    await _submit(w, "gwo_c4", {"outputs": CLOSE})
    from agentvault_registry.services import acceptance_tolerance as tol
    for name, sentence in (("COMPUTE_WORKLOADS_MODE", "serves no compute workloads (COMPUTE_WORKLOADS_MODE)"),
                           ("GUILD_ACCEPTANCE_MODE", "agreed tests are switched off on this registry (GUILD_ACCEPTANCE_MODE)")):
        monkeypatch.setenv(name, "off")
        async with w.mk() as s:
            with pytest.raises(acc.AcceptanceRefusal) as e:
                await tol.show(s, rail="guild_work_order", ref="gwo_c4", seq=None, actor_did=POSTER, opening=opening)
        assert (e.value.status_code, e.value.code) == (403, "switched_off") and sentence in e.value.sentence, (name, e.value.sentence)
    with pytest.raises(HTTPException) as e2:
        w.A.require_acceptance_served()
    assert e2.value.status_code == 403
    assert await _events(w, "gwo_c4", "test_verdict") == []
