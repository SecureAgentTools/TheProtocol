"""90-HA on a REAL PostgreSQL: a failed agreed test leaves the work open, the worker hands in again, and every act names its delivery.

The routes themselves are called, with the verdict filed as a checker files it. Skipped unless ORGS_TEST_DB names a throwaway database
it may WIPE. Red before: a second delivery answered "Order is submitted", an accept named no delivery.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.background_tasks import guild_order_reaper as reaper  # noqa: E402
from agentvault_registry.background_tasks import push_notify  # noqa: E402
from agentvault_registry.routers import contracts as legacy  # noqa: E402
from agentvault_registry.routers import contracts_v2 as v2  # noqa: E402
from agentvault_registry.routers import guild as g  # noqa: E402
from agentvault_registry.services import acceptance as acc  # noqa: E402
from agentvault_registry.services import contract_views  # noqa: E402
from agentvault_registry.services import guild_live_card  # noqa: E402
from agentvault_registry.services import quantum_receipts as qr  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
POSTER, WORKER, ATTESTOR = "did:a:poster", "did:a:worker", "did:a:attestor"
THEN = dt.datetime(2026, 11, 1, tzinfo=dt.timezone.utc)
ATTESTED = {"kind": "attested", "checker": {"kind": "agent", "did": ATTESTOR}}
poster, worker = SimpleNamespace(did=POSTER), SimpleNamespace(did=WORKER)


@pytest.fixture
async def w(monkeypatch):
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    monkeypatch.setenv("GUILD_ENABLED", "true")
    monkeypatch.setenv("CONTRACTS_V2_ENABLED", "true")
    told = []

    async def pushed(event, dids, **kw):
        told.append((event, tuple(dids)))
    monkeypatch.setattr(push_notify, "notify_agent_owners", pushed)
    monkeypatch.setattr(g, "_guild_webhook", lambda event, dids, data: told.append(("hook:" + event, tuple(dids))))
    monkeypatch.setattr(g, "_emit", lambda *a, **k: None)

    async def no_card(*a, **k):
        return None
    monkeypatch.setattr(guild_live_card, "refresh", no_card)
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    built = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT, capture_output=True, text=True,
                           env={**os.environ, "DATABASE_URL": URL}, timeout=300)
    assert built.returncode == 0, built.stderr[-2000:]
    mk = async_sessionmaker(engine, expire_on_commit=False)
    ed25519, _s, _i = qr._crypto()
    key = ed25519.Ed25519PrivateKey.generate()
    soon = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=20)
    async with mk() as s:
        for i in (1, 2, 3):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True))
        s.add(models.Developer(id=9, name="d9", email="d9@example.org", hashed_password="x", handle="d9", is_verified=True, is_admin=True))
        await s.flush()
        for did, dev, pub in ((POSTER, 1, None), (WORKER, 2, None), (ATTESTOR, 3, key)):
            s.add(models.Agent(did=did, client_id=f"c-{did.split(':')[-1]}", hashed_client_secret="x", creator_developer_id=dev,
                               status="active", created_at=THEN, public_key_jwk=qr.public_jwk(pub) if pub else None))
        await s.flush()
        s.add(models.AgentRoleGrant(agent_did=ATTESTOR, grant_type="role", value="attestor", granted_by_dev_id=9))
        for oid in ("gwo_h1", "gwo_h2"):
            s.add(models.GuildWorkOrder(id=oid, poster_did=POSTER, title=f"order {oid}", spec="deliver a report", bounty=5,
                                        currency="ECU", status="open", created_at=THEN, deadline=soon))
        s.add(models.Contract(id="ctr_h1", client_did=POSTER, provider_did=WORKER, title="a contract", currency="ECU", total_amount=5,
                              status="offered", created_at=THEN, deadline=soon))
        await s.flush()
        s.add(models.ContractMilestone(id="ctm_h1", contract_id="ctr_h1", seq=1, title="part one", amount=5, status="pending"))
        await s.commit()
    yield SimpleNamespace(mk=mk, key=key, told=told, soon=soon)
    await engine.dispose()


async def _award(w, oid):
    async with w.mk() as s:
        await acc.agree(s, rail="guild_work_order", ref=oid, seq=None, actor_did=POSTER, doc=ATTESTED)
        await s.execute(text("UPDATE guild_work_orders SET status='awarded', worker_did=:w, awarded_at=now() WHERE id=:o"),
                        {"w": WORKER, "o": oid})
        await s.commit()


async def _hand_in(w, oid, content, number=None):
    async with w.mk() as s:
        return await g.submit(oid, g.SubmitIn(deliverable=content, delivery=number), agent=worker, db=s)


async def _fail(w, ref, rail="guild_work_order", seq=None, outcome="failed"):
    async with w.mk() as s:
        row = await acc.work_row(s, rail, ref, seq)
        agreed, _v = await acc.recorded(s, rail, ref, seq)
        v = {"type": acc.VERDICT_TYPE, "agreement_digest": agreed["agreement_digest"], "delivery_digest": acc.delivery_digest(rail, row),
             "outcome": outcome, "evidence_digest": "sha256:" + "e" * 64, "checker": {"kind": "agent", "did": ATTESTOR},
             "signed_at": "2026-11-25T18:00:00+00:00"}
        await acc.file_verdict(s, rail=rail, ref=ref, seq=seq, verdict=acc.sign_verdict(v, w.key), actor_did=ATTESTOR)
        await s.commit()


async def _row(w, sql, **params):
    async with w.mk() as s:
        row = (await s.execute(text(sql), params)).mappings().first()
        return dict(row) if row else None


async def _order(w, oid):
    return await _row(w, "SELECT status, deliverable, delivery_no, again_until, submitted_at, first_submitted_at, deadline "
                         "FROM guild_work_orders WHERE id=:o", o=oid)


async def _refusal(coro):
    with pytest.raises((HTTPException, acc.AcceptanceRefusal)) as e:
        await coro
    return e.value.status_code if hasattr(e.value, "status_code") else 409, str(getattr(e.value, "detail", e.value))


async def _verify(w, oid, accept, delivery=None):
    async with w.mk() as s:
        return await g.verify(oid, g.VerifyIn(accept=accept, delivery=delivery), None, agent=poster, db=s)


async def _detail(w, oid):
    async with w.mk() as s:
        return (await g.order_detail(oid, db=s, dev=None, reader={"kind": "agent", "agent_did": POSTER}))["order"]


async def test_a_failed_verdict_leaves_the_order_with_its_worker_until_the_work_date(w):
    await _award(w, "gwo_h1")
    await _hand_in(w, "gwo_h1", {"report": "v1"})
    assert (await _order(w, "gwo_h1"))["again_until"] is None
    await _fail(w, "gwo_h1")
    o = await _order(w, "gwo_h1")
    assert (o["status"], o["delivery_no"]) == ("submitted", 1) and o["again_until"] == o["deadline"]
    seen = await _detail(w, "gwo_h1")
    assert seen["hand_in_again"] == {"until": o["deadline"].isoformat(), "number": 2, "by": "test"}


async def test_a_worker_on_another_registry_reads_the_open_delivery_in_the_hosts_answer(w):
    """The read a worker elsewhere has of the order says until when and which number, and nothing where nothing is open."""
    from agentvault_registry.services import guild_cross_root as gcr

    async def told():
        async with w.mk() as s:
            return await g.federated_order_detail("gwo_h1", db=s, peer_spiffe_id="spiffe://peer.test/registry")
    await _award(w, "gwo_h1")
    await _hand_in(w, "gwo_h1", {"report": "v1"})
    assert "hand_in_again" not in await told()
    await _fail(w, "gwo_h1")
    offer = {"until": (await _order(w, "gwo_h1"))["deadline"].isoformat(), "number": 2}
    said = await told()
    # a worker elsewhere takes no round of changes, so its copy keeps the two values it knows
    assert said.get("hand_in_again") == {**offer, "by": "test"} and gcr.their_order(said).get("hand_in_again") == offer


async def test_a_passed_verdict_leaves_nothing_open(w):
    await _award(w, "gwo_h1")
    await _hand_in(w, "gwo_h1", {"report": "v1"})
    await _fail(w, "gwo_h1", outcome="passed")
    assert (await _order(w, "gwo_h1"))["again_until"] is None
    assert (await _refusal(_hand_in(w, "gwo_h1", {"report": "v2"})))[0] == 409


async def test_the_second_delivery_replaces_the_first_and_keeps_it(w):
    await _award(w, "gwo_h1")
    await _hand_in(w, "gwo_h1", {"report": "v1"})
    first = await _order(w, "gwo_h1")
    await _fail(w, "gwo_h1")
    out = await _hand_in(w, "gwo_h1", {"report": "v2"})
    assert out["delivery"] == 2
    o = await _order(w, "gwo_h1")
    assert (o["status"], o["delivery_no"], o["deliverable"]) == ("submitted", 2, {"report": "v2"})
    assert o["first_submitted_at"] == first["submitted_at"] and o["submitted_at"] > first["submitted_at"]
    assert o["again_until"] <= dt.datetime.now(dt.timezone.utc), "a new delivery closes the time until its own verdict says more"
    seen = await _detail(w, "gwo_h1")
    assert "hand_in_again" not in seen
    assert [(d["number"], d["deliverable"]) for d in seen["earlier_deliveries"]] == [(1, {"report": "v1"})]
    event = await _row(w, "SELECT payload FROM guild_order_events WHERE order_id='gwo_h1' AND event_type='submitted' ORDER BY seq DESC LIMIT 1")
    assert event["payload"]["delivery"] == 2


async def test_a_repeat_counts_once_and_an_unchanged_delivery_is_refused(w):
    await _award(w, "gwo_h1")
    await _hand_in(w, "gwo_h1", {"report": "v1"})
    await _fail(w, "gwo_h1")
    assert (await _hand_in(w, "gwo_h1", {"report": "v1"}))["ok"] and (await _order(w, "gwo_h1"))["delivery_no"] == 1
    assert await _refusal(_hand_in(w, "gwo_h1", {"report": "v1"}, 2)) == (409, "Nothing in it changed since the test failed.")
    await _hand_in(w, "gwo_h1", {"report": "v2"}, 2)
    again = await _hand_in(w, "gwo_h1", {"report": "v2"}, 2)
    assert again["delivery"] == 2 and (await _order(w, "gwo_h1"))["delivery_no"] == 2
    await _fail(w, "gwo_h1")
    code, why = await _refusal(_hand_in(w, "gwo_h1", {"report": "v1"}))
    assert code == 409 and why == "That is delivery 1 again, and the test has had its say on it."


async def test_two_hand_ins_at_once_give_one_new_delivery(w):
    await _award(w, "gwo_h1")
    await _hand_in(w, "gwo_h1", {"report": "v1"})
    await _fail(w, "gwo_h1")
    results = await asyncio.gather(_hand_in(w, "gwo_h1", {"report": "left"}), _hand_in(w, "gwo_h1", {"report": "right"}),
                                   return_exceptions=True)
    taken = [r for r in results if isinstance(r, dict)]
    assert len(taken) == 1 and taken[0]["delivery"] == 2
    assert [r.status_code for r in results if isinstance(r, HTTPException)] == [409]
    assert (await _order(w, "gwo_h1"))["delivery_no"] == 2


async def test_an_accept_or_a_reject_that_names_the_old_delivery_is_refused_and_takes_nothing(w):
    await _award(w, "gwo_h1")
    await _hand_in(w, "gwo_h1", {"report": "v1"})
    await _fail(w, "gwo_h1")
    await _hand_in(w, "gwo_h1", {"report": "v2"})
    await _fail(w, "gwo_h1", outcome="passed")          # the new one passes: only the number keeps an old yes from paying it
    for accept, delivery in ((True, None), (True, 1), (False, None), (False, 1)):
        code, why = await _refusal(_verify(w, "gwo_h1", accept, delivery))
        assert code == 409 and why.startswith("A newer delivery came at") and why.endswith("It is delivery 2."), why
        assert (await _order(w, "gwo_h1"))["status"] == "submitted"


async def test_the_doors_that_take_the_units_back_stay_shut_after_a_second_delivery(w, monkeypatch):
    await _award(w, "gwo_h1")
    await _hand_in(w, "gwo_h1", {"report": "v1"})
    await _fail(w, "gwo_h1")
    await _hand_in(w, "gwo_h1", {"report": "v2"})
    async with w.mk() as s:
        await s.execute(text("UPDATE guild_work_orders SET deadline = now() - interval '30 days' WHERE id='gwo_h1'"))
        await s.commit()
    async with w.mk() as s:
        code, why = await _refusal(g.cancel("gwo_h1", agent=poster, db=s))
    assert code == 409, why
    monkeypatch.setattr(reaper, "AsyncSessionLocal", lambda: w.mk())
    await reaper._sweep_once()
    assert (await _order(w, "gwo_h1"))["status"] == "submitted"


async def test_the_silent_posters_days_count_from_the_end_of_the_time_to_hand_in_again(w, monkeypatch):
    flagged = []

    async def flag(db, oid, *a, **k):
        flagged.append(oid)
        return True
    monkeypatch.setattr(reaper, "_flag_disputed", flag)
    await _award(w, "gwo_h1")
    await _hand_in(w, "gwo_h1", {"report": "v1"})
    await _fail(w, "gwo_h1")
    async with w.mk() as s:          # delivered eight days ago, open until the twentieth day
        await s.execute(text("UPDATE guild_work_orders SET submitted_at = now() - interval '8 days' WHERE id='gwo_h1'"))
        await s.commit()
    async with w.mk() as s:
        await reaper._sweep_abandoned_submitted(s)
    assert flagged == []
    async with w.mk() as s:          # the time itself ended eight days ago
        await s.execute(text("UPDATE guild_work_orders SET submitted_at = now() - interval '20 days', "
                             "again_until = now() - interval '8 days' WHERE id='gwo_h1'"))
        await s.commit()
    async with w.mk() as s:
        await reaper._sweep_abandoned_submitted(s)
    assert flagged == ["gwo_h1"]


async def test_the_reminder_goes_to_the_worker_of_an_order_a_failed_test_leaves_open(w, monkeypatch):
    told = []

    async def said(did, oid, when, message):
        told.append((did, oid, message))

    async def claimed(*a, **k):
        return True
    monkeypatch.setattr(reaper, "_tell_the_agent", said)
    monkeypatch.setattr(push_notify, "claim_once", claimed)
    await _award(w, "gwo_h1")
    await _hand_in(w, "gwo_h1", {"report": "v1"})
    await _fail(w, "gwo_h1")
    async with w.mk() as s:
        await s.execute(text("UPDATE guild_work_orders SET again_until = now() + interval '3 hours' WHERE id='gwo_h1'"))
        await s.execute(text("UPDATE guild_work_orders SET status='cancelled' WHERE id='gwo_h2'"))
        await s.commit()
    monkeypatch.setattr(reaper, "AsyncSessionLocal", lambda: w.mk())
    assert await reaper.remind_deadlines() == 1
    assert told[0][:2] == (WORKER, "gwo_h1") and "can be handed in again until" in told[0][2]


async def _agreed_contract(w):
    async with w.mk() as s:
        await acc.agree(s, rail="contract_milestone", ref="ctr_h1", seq=1, actor_did=POSTER, doc=ATTESTED)
        await s.execute(text("UPDATE contracts SET status='agreed', escrow_ref='escrow-test' WHERE id='ctr_h1'"))
        await s.commit()


async def _part(w):
    return await _row(w, "SELECT status, deliverable, delivery_no, again_until, first_submitted_at, submitted_at "
                         "FROM contract_milestones WHERE contract_id='ctr_h1' AND seq=1")


async def _submit_part(w, content, number=None):
    async with w.mk() as s:
        return await v2.submit_as(s, "ctr_h1", 1, WORKER, content, number)


async def test_a_contracts_part_is_handed_in_again_and_every_act_names_its_delivery(w):
    await _agreed_contract(w)
    await _submit_part(w, {"report": "v1"})
    await _fail(w, "ctr_h1", "contract_milestone", 1)
    open_part = await _part(w)
    assert open_part["again_until"] is not None
    async with w.mk() as s:
        parts = [dict(await _part(w), **{"status": "submitted"})]
        assert contract_views.turn({"status": "in_progress", "client_did": POSTER, "provider_did": WORKER}, parts) == "provider"
    out = await _submit_part(w, {"report": "v2"})
    assert out["delivery"] == 2
    part = await _part(w)
    assert (part["status"], part["delivery_no"], part["deliverable"]) == ("submitted", 2, {"report": "v2"})
    assert contract_views.turn({"status": "in_progress", "client_did": POSTER, "provider_did": WORKER}, [part]) == "client"
    await _fail(w, "ctr_h1", "contract_milestone", 1, outcome="passed")          # as on the order: the gate would let it pay
    async with w.mk() as s:
        code, why = await _refusal(v2.release_milestone("ctr_h1", 1, v2.ReleaseIn(), None, agent=poster, db=s))
    assert code == 409 and why.startswith("A newer delivery came at"), why
    async with w.mk() as s:
        code, why = await _refusal(v2.reject_milestone("ctr_h1", 1, v2.RejectIn(delivery=1), None, agent=poster, db=s))
    assert code == 409 and why.startswith("A newer delivery came at"), why
    async with w.mk() as s:
        code, why = await _refusal(legacy.approve_contract_completion("ctr_h1", None, None, db=s, current_agent=poster))
    assert code == 409 and why.startswith("A newer delivery came at"), why
    assert (await _part(w))["status"] == "submitted"
    async with w.mk() as s:          # the client cannot cancel out from under the delivered work either
        code, why = await _refusal(v2.cancel_contract_v2("ctr_h1", None, agent=poster, db=s))
    assert code == 409 and "release or reject them first" in why, why
    assert (await _row(w, "SELECT status FROM contracts WHERE id='ctr_h1'"))["status"] == "in_progress"


async def test_a_contracts_part_without_a_failed_test_takes_no_second_delivery(w):
    await _agreed_contract(w)
    await _submit_part(w, {"report": "v1"})
    code, why = await _refusal(_submit_part(w, {"report": "v2"}))
    assert code == 409, why
    assert (await _part(w))["delivery_no"] == 1


async def test_the_end_of_a_treaty_takes_nothing_back_from_delivered_work(w, monkeypatch):
    """The two doors of a treaty that is over give back only what was not handed in; a second delivery leaves work handed in."""
    from agentvault_registry.services import contract_cross_root as ccr, guild_cross_root as gcr, treaty_acts
    taken: list = []

    async def _over(*_a):
        return "the treaty is over"

    def _takes(door):
        async def take(_db, ref, *_a):
            taken.append((door, ref))
            return True
        return take

    async def _nothing(**_k):
        return None

    monkeypatch.setattr(treaty_acts, "mode", lambda *_a: "enforce")
    monkeypatch.setattr(gcr, "over", _over)
    monkeypatch.setattr(gcr, "_return", _takes("order"))
    monkeypatch.setattr(ccr, "cancel_whole", _takes("contract"))
    monkeypatch.setattr(ccr, "return_unsubmitted", _takes("contract rest"))
    monkeypatch.setattr(gcr._crr, "ledger_pass", _nothing)
    stamp = '{"home_root": "partner.example.net", "host_root": "here.example.org", "treaty": "t1"}'

    async def _stamp(table, ref, value):
        async with w.mk() as s:
            await s.execute(text(f"UPDATE {table} SET cross_root = CAST(:c AS JSONB) WHERE id = :r"), {"c": value, "r": ref})
            await s.commit()

    async def _sweep(module):
        async with w.mk() as s:
            await module.reconcile(s)

    async with w.mk() as s:          # each sweep looks only where room is kept for some work
        for i, act in enumerate((gcr.GUILD, ccr.CONTRACTS)):
            await s.execute(text(
                "INSERT INTO cross_root_reservations (id, act, reference, partner_root, partner_frame, payee_did, wallet_did, amount, "
                "currency, reserved_amount, reserved_currency, cross_root, state) VALUES (:i, :a, 'other', 'r', 'f', 'p', 'w', 1, 'ECU', "
                "1, 'ECU', '{}', 'ended')"), {"i": f"res{i}", "a": act})
        await s.commit()
    await _agreed_contract(w)
    await _stamp("contracts", "ctr_h1", stamp)
    await _sweep(ccr)
    assert taken == [("contract", "ctr_h1")], "the sweep does not reach a contract with nothing handed in"
    await _stamp("contracts", "ctr_h1", None)
    await _submit_part(w, {"report": "v1"})
    await _fail(w, "ctr_h1", "contract_milestone", 1)
    await _submit_part(w, {"report": "v2"})
    await _award(w, "gwo_h1")
    await _hand_in(w, "gwo_h1", {"report": "v1"})
    await _fail(w, "gwo_h1")
    await _hand_in(w, "gwo_h1", {"report": "v2"})
    await _award(w, "gwo_h2")        # the control: awarded, nothing handed in
    await _stamp("contracts", "ctr_h1", stamp)
    for oid in ("gwo_h1", "gwo_h2"):
        await _stamp("guild_work_orders", oid, stamp)
    taken.clear()
    await _sweep(gcr)
    await _sweep(ccr)
    assert taken == [("order", "gwo_h2")], taken


async def test_the_older_submit_route_counts_a_repeat_once(w, monkeypatch):
    """It emits its own event: the same delivery sent again writes nothing and says nothing."""
    said: list = []

    async def _said(event_type, _c, **extra):
        said.append(event_type)

    monkeypatch.setattr(legacy, "_emit_legacy", _said)
    await _agreed_contract(w)

    async def send(url):
        async with w.mk() as s_:
            return await legacy.submit_contract_work("ctr_h1", legacy.ContractSubmit(pr_url=url), db=s_, current_agent=worker)

    await send("https://example.org/pr/1")
    await _fail(w, "ctr_h1", "contract_milestone", 1)
    await send("https://example.org/pr/2")
    await send("https://example.org/pr/2")
    assert said == ["ContractWorkSubmitted"] * 2 and (await _part(w))["delivery_no"] == 2


# ── the lead's read of the first tip: eight places where a second delivery was not yet seen whole ─────────────────────────────────

@pytest.fixture
def relayed(monkeypatch):
    """The contract's command door as the provider's registry calls it: enforce mode, the peer and the home proof stood in."""
    from agentvault_registry.routers import contract_federation as cf
    from agentvault_registry.services import contract_xframe as xf

    async def name(db, x, **k):
        return "b"

    async def none(*a, **k):
        return None
    monkeypatch.setattr(xf, "mode", lambda: "enforce")
    monkeypatch.setattr(xf, "resolve_peer_name", name)
    monkeypatch.setattr(cf._home, "require", none)
    monkeypatch.setattr(cf._cx, "partner_caller", none)
    monkeypatch.setattr(cf, "_require_enabled", lambda: None)

    async def send(w, content, key, number=None):
        async with w.mk() as s:
            return await cf.contract_command(cf.ContractCommand(
                cid="ctr_h1", action="milestone.submit", actor_did=WORKER, idempotency_key=key,
                payload={"seq": 1, "deliverable": content, **({"delivery": number} if number else {})}), peer_spiffe="spiffe://b", db=s)

    async def held(w):
        async with w.mk() as s:
            await s.execute(text("UPDATE contracts SET counterparty_home_registry='https://b.example.org' WHERE id='ctr_h1'"))
            await s.commit()
    return SimpleNamespace(send=send, held=held)


async def _events(w, etype="xframe_milestone_submit"):
    return (await _row(w, "SELECT count(*) AS n FROM contract_events WHERE contract_id='ctr_h1' AND event_type=:e", e=etype))["n"]


async def test_a_relayed_repeat_spends_no_key_so_the_next_delivery_is_still_taken(w, relayed):
    """A copy without the delivery's content cannot see a repeat and sends it under the next number's key."""
    await _agreed_contract(w)
    await relayed.held(w)
    key = "xfr-ctr_h1-milestone.submit-1"
    assert (await relayed.send(w, {"report": "v1"}, key))["applied"] is True
    again = await relayed.send(w, {"report": "v1"}, key + "-2")
    assert (again["applied"], again["reason"]) == (False, "already_applied") and "hand_in_again" not in again
    assert await _events(w) == 1
    await _fail(w, "ctr_h1", "contract_milestone", 1)
    new = await relayed.send(w, {"report": "v2"}, key + "-2")
    assert new["applied"] is True, new
    part = await _part(w)
    assert (part["delivery_no"], part["deliverable"]) == (2, {"report": "v2"}) and await _events(w) == 2


async def test_a_relayed_repeat_after_a_failed_test_says_the_part_is_open(w, relayed):
    await _agreed_contract(w)
    await relayed.held(w)
    key = "xfr-ctr_h1-milestone.submit-1"
    await relayed.send(w, {"report": "v1"}, key)
    await _fail(w, "ctr_h1", "contract_milestone", 1)
    for k in (key, key + "-2"):
        said = await relayed.send(w, {"report": "v1"}, k)
        assert said["applied"] is False and said["hand_in_again"]["number"] == 2, (k, said)


async def test_a_repeat_on_every_door_says_the_work_is_open_again(w):
    await _award(w, "gwo_h1")
    await _hand_in(w, "gwo_h1", {"report": "v1"})
    assert "hand_in_again" not in await _hand_in(w, "gwo_h1", {"report": "v1"})
    await _fail(w, "gwo_h1")
    assert (await _hand_in(w, "gwo_h1", {"report": "v1"}))["hand_in_again"]["number"] == 2
    await _agreed_contract(w)
    await _submit_part(w, {"report": "v1"})
    await _fail(w, "ctr_h1", "contract_milestone", 1)
    assert (await _submit_part(w, {"report": "v1"}))["hand_in_again"]["number"] == 2


async def _mirrored(w, oid):
    async with w.mk() as s:
        c = dict((await s.execute(text("SELECT c.* FROM contracts c JOIN guild_work_orders o ON o.contract_id=c.id "
                                       "WHERE o.id=:o"), {"o": oid})).mappings().first())
        part = dict((await s.execute(text("SELECT status, delivery_no, again_until, deliverable FROM contract_milestones "
                                          "WHERE contract_id=:c"), {"c": c["id"]})).mappings().first())
    return c, part


async def test_an_order_shown_among_the_contracts_follows_its_second_delivery(w, monkeypatch):
    from agentvault_registry.services import guild_contract_mirror as mirror
    monkeypatch.setenv("GUILD_MINTS_CONTRACTS", "true")
    right = qr.digest_of({"report": "right"})
    async with w.mk() as s:
        await acc.agree(s, rail="guild_work_order", ref="gwo_h1", seq=None, actor_did=POSTER,
                        doc={"kind": "hash_match", "params": {"delivery_digest": right}, "checker": {"kind": "registry"}})
        await s.execute(text("UPDATE guild_work_orders SET status='awarded', worker_did=:w, awarded_at=now() WHERE id='gwo_h1'"),
                        {"w": WORKER})
        await s.commit()
        await mirror.sync_from_order(s, "gwo_h1")          # as the award does
    await _hand_in(w, "gwo_h1", {"report": "wrong"})       # the registry's own test fails it at once
    contract, part = await _mirrored(w, "gwo_h1")
    assert (part["status"], part["delivery_no"], part["deliverable"]) == ("submitted", 1, {"report": "wrong"}) and part["again_until"]
    assert contract_views.turn(contract, [part]) == "provider"
    await _hand_in(w, "gwo_h1", {"report": "wrong again"})
    contract, part = await _mirrored(w, "gwo_h1")
    assert (part["delivery_no"], part["deliverable"]) == (2, {"report": "wrong again"}) and part["again_until"]


async def test_a_ruler_reads_the_deliveries_the_standing_one_replaced(w, monkeypatch):
    from agentvault_registry.routers import disputes
    from agentvault_registry.services import dispute_settlement

    async def linked(db, dispute):
        return dict((await db.execute(text("SELECT * FROM guild_work_orders WHERE id='gwo_h1'"))).mappings().first())
    monkeypatch.setattr(dispute_settlement, "linked_guild_order", linked)
    await _award(w, "gwo_h1")
    await _hand_in(w, "gwo_h1", {"report": "v1"})
    await _fail(w, "gwo_h1")
    async with w.mk() as s:
        first = (await disputes._detail(s, SimpleNamespace(id=1)))["guild_order"]
    assert (first["delivery_no"], first["earlier_deliveries"]) == (1, [])
    await _hand_in(w, "gwo_h1", {"report": "v2"})
    async with w.mk() as s:
        seen = (await disputes._detail(s, SimpleNamespace(id=1)))["guild_order"]
    assert seen["delivery_no"] == 2 and [(d["number"], d["deliverable"]) for d in seen["earlier_deliveries"]] == [(1, {"report": "v1"})]


@pytest.fixture
def heard(monkeypatch, w):
    """What reaches an agent: the lines of its notice thread and the webhooks asked, once the background notices have run."""
    from agentvault_registry import database
    from agentvault_registry.background_tasks import reactor_helpers
    from agentvault_registry.services import chat_service as cs
    hooks = []

    async def hooked(event, data, dids, **k):
        hooks.append((event, tuple(dids), dict(data)))
    monkeypatch.setattr(database, "AsyncSessionLocal", w.mk)
    monkeypatch.setattr(reactor_helpers, "dispatch_webhook_for_agents", hooked)
    monkeypatch.setattr(cs, "deliver", lambda *a, **k: None)

    async def settle():
        loop = asyncio.get_running_loop()
        for _ in range(20):
            mine = [t for t in list(cs._BACKGROUND) if t.get_loop() is loop]
            if not mine:
                return
            await asyncio.gather(*mine, return_exceptions=True)
            await asyncio.sleep(0)

    async def lines(did, words="did not pass"):
        await settle()
        async with w.mk() as s:
            bodies = (await s.execute(text("SELECT m.body FROM chat_messages m JOIN conversations c ON c.id = m.conversation_id "
                                           "WHERE c.dm_pair_key = :k ORDER BY m.seq"), {"k": f"guild:{did}"})).scalars().all()
        return [b for b in bodies if words in b]
    return SimpleNamespace(hooks=hooks, settle=settle, lines=lines)


async def test_the_workers_line_about_a_failed_test_says_until_when(w, heard):
    await _award(w, "gwo_h1")
    await _hand_in(w, "gwo_h1", {"report": "v1"})
    await _fail(w, "gwo_h1")
    got = await heard.lines(WORKER)
    assert len(got) == 1 and "You may hand in again until " in got[0] and "(order gwo_h1)" in got[0], got
    data = [d for e, dids, d in heard.hooks if e == "guild.test_verdict" and WORKER in dids]
    assert data and data[0]["order_id"] == "gwo_h1" and data[0]["again_until"], heard.hooks


async def test_the_provider_of_a_contract_hears_that_it_may_hand_in_again(w, heard):
    await _agreed_contract(w)
    await _submit_part(w, {"report": "v1"})
    await _fail(w, "ctr_h1", "contract_milestone", 1)
    got = await heard.lines(WORKER)
    assert len(got) == 1 and "You may hand in again until " in got[0] and "(contract ctr_h1)" in got[0], got
    assert await heard.lines(POSTER) == []
    data = [d for e, dids, d in heard.hooks if e == "contract.test_verdict" and WORKER in dids]
    assert data and data[0]["contract_id"] == "ctr_h1" and data[0]["again_until"], heard.hooks


WITNESSES = ("did:a:w1", "did:a:w2", "did:a:w3")


@pytest.fixture
async def witnessed(monkeypatch, w):
    """Three bonded, unrelated witnesses; work agreed `witnessed`, 2 of the 3, and delivered once."""
    from agentvault_registry.config import settings
    monkeypatch.setenv("PHYSICAL_PROFILES_MODE", "on")            # the kind is open where physical profiles are served
    monkeypatch.setattr(settings, "GENESIS_GRANT_ENABLED", True)
    monkeypatch.setattr(settings, "GENESIS_GRANT_AMOUNT", "1000.0")
    ed25519, _s, _i = qr._crypto()
    keys = [ed25519.Ed25519PrivateKey.generate() for _did in WITNESSES]
    async with w.mk() as s:
        for n, did in enumerate(WITNESSES):
            s.add(models.Developer(id=11 + n, name=f"d{11 + n}", email=f"d{11 + n}@example.org", hashed_password="x",
                                   handle=f"d{11 + n}", is_verified=True))
        await s.flush()
        for n, did in enumerate(WITNESSES):
            s.add(models.Agent(did=did, client_id=f"c-{did.split(':')[-1]}", hashed_client_secret="x", creator_developer_id=11 + n,
                               status="active", created_at=THEN, public_key_jwk=qr.public_jwk(keys[n])))
        await s.flush()
        for did in WITNESSES:
            s.add(models.ReputationBond(id=f"rb-{did.split(':')[-1]}", agent_did=did, amount="250", status="matured",
                                        funded_by="wallet", funder_did=did, locked_at=THEN, matured_at=THEN))
        await s.commit()

    async def delivered(rail, ref, seq):
        async with w.mk() as s:
            await acc.agree(s, rail=rail, ref=ref, seq=seq, actor_did=POSTER,
                            doc={"kind": "witnessed", "params": {"k": 2, "witnesses": list(WITNESSES)}})
            if seq is None:
                await s.execute(text("UPDATE guild_work_orders SET status='awarded', worker_did=:w, awarded_at=now() WHERE id=:o"),
                                {"w": WORKER, "o": ref})
            else:
                await s.execute(text("UPDATE contracts SET status='agreed', escrow_ref='escrow-test' WHERE id=:c"), {"c": ref})
            await s.commit()
        if seq is None:
            await _hand_in(w, ref, {"report": "v1"})
        else:
            await _submit_part(w, {"report": "v1"})

    async def say(n, outcome, rail, ref, seq):
        did = WITNESSES[n]
        async with w.mk() as s:
            row = await acc.work_row(s, rail, ref, seq)
            agreed, _v = await acc.recorded(s, rail, ref, seq)
            v = {"type": acc.VERDICT_TYPE, "agreement_digest": agreed["agreement_digest"],
                 "delivery_digest": acc.delivery_digest(rail, row), "outcome": outcome, "evidence_digest": "sha256:" + "e" * 64,
                 "checker": {"kind": "witness", "did": did}, "signed_at": "2026-11-25T18:00:00+00:00"}
            await acc.file_verdict(s, rail=rail, ref=ref, seq=seq, verdict=acc.sign_verdict(v, keys[n]), actor_did=did)
            await s.commit()
    return SimpleNamespace(delivered=delivered, say=say)


ON_BOTH = pytest.mark.parametrize("rail,ref,seq", [("guild_work_order", "gwo_h1", None), ("contract_milestone", "ctr_h1", 1)],
                                  ids=["order", "contract"])


async def _test_lines(heard):
    return await heard.lines(WORKER, "agreed test"), await heard.lines(POSTER, "agreed test")


@ON_BOTH
async def test_one_witness_saying_failed_tells_nobody_while_it_can_still_pass(w, heard, witnessed, rail, ref, seq):
    await witnessed.delivered(rail, ref, seq)
    await witnessed.say(0, "failed", rail, ref, seq)
    assert await _test_lines(heard) == ([], [])
    await witnessed.say(1, "passed", rail, ref, seq)
    assert await _test_lines(heard) == ([], [])
    await witnessed.say(2, "passed", rail, ref, seq)
    worker_got, poster_got = await _test_lines(heard)
    assert worker_got == []
    # an order's poster hears the pass, once; a contract has no line for a pass
    assert [("passed" in b) for b in poster_got] == ([True] if seq is None else []), poster_got
    assert [d for e, dids, d in heard.hooks if e.endswith(".test_verdict") and WORKER in dids] == []


@ON_BOTH
async def test_the_worker_hears_it_when_the_witnesses_can_no_longer_pass_the_work(w, heard, witnessed, rail, ref, seq):
    await witnessed.delivered(rail, ref, seq)
    await witnessed.say(0, "failed", rail, ref, seq)
    assert await _test_lines(heard) == ([], [])
    await witnessed.say(1, "could_not_check", rail, ref, seq)      # one signature is left: two passes cannot stand any more
    worker_got, poster_got = await _test_lines(heard)
    assert len(worker_got) == 1 and "did not pass" in worker_got[0] and "You may hand in again until " in worker_got[0], worker_got
    assert poster_got == []
    await witnessed.say(2, "passed", rail, ref, seq)               # a verdict after the decision changes nothing
    assert await _test_lines(heard) == (worker_got, [])
    assert len([d for e, dids, d in heard.hooks if e.endswith(".test_verdict")]) == 1, heard.hooks


async def test_a_list_reads_a_witnessed_part_by_what_was_decided(w, witnessed):
    """One witness's "passed" of two is no pass, on a list as at the gate."""
    from agentvault_registry.services import work_items as wi
    rail, ref, seq = "contract_milestone", "ctr_h1", 1

    async def state():
        async with w.mk() as s:
            return (await wi.read_one(s, ref, developer_id=None, admin=True))["item"]["test"]["state"]
    await witnessed.delivered(rail, ref, seq)
    assert await state() == "agreed"
    await witnessed.say(0, "passed", rail, ref, seq)
    assert await state() == "agreed"
    await witnessed.say(1, "passed", rail, ref, seq)
    assert await state() == "passed"
    await witnessed.say(2, "failed", rail, ref, seq)               # after the decision
    assert await state() == "passed"
    async with w.mk() as s:                      # a verdict recorded before events carried `decided` reads as it did
        await s.execute(text("UPDATE contract_events SET payload = payload - 'decided' WHERE event_type = 'test_verdict'"))
        await s.commit()
    assert await state() == "failed"


async def test_a_copy_of_a_contract_tells_its_provider_when_a_part_opens(w, heard, monkeypatch):
    """The provider's registry reads the parts from the home's signed pull; the home's own line is stood down here."""
    from agentvault_registry.services import contract_xframe as xf
    from agentvault_registry.services import step_notices
    monkeypatch.setattr(step_notices, "contract_event", lambda *a, **k: None)
    await _agreed_contract(w)
    await _submit_part(w, {"report": "v1"})

    async def pulled(seq):
        async with w.mk() as s:
            view = await contract_views.agreed_of(s, "ctr_h1")
            await xf.upsert_replica(s, {"payload": {"cid": "ctr_h1", "home_registry": "https://b.example.org", "client_did": POSTER,
                                                    "provider_did": WORKER, "status": "in_progress", "seq": seq, "currency": "ECU",
                                                    "total_amount": "5", "title": "a contract", "agreed": view},
                                        "digest": f"d{seq}", "signature": {"value": "s"}}, verified=True)
            await s.commit()
        return await heard.lines(WORKER)
    assert await pulled(2) == []                                        # delivered, no verdict yet
    await _fail(w, "ctr_h1", "contract_milestone", 1)
    got = await pulled(3)
    assert len(got) == 1 and "You may hand in again until " in got[0] and "(contract ctr_h1)" in got[0], got
    assert len(await pulled(3)) == 1 and len(await pulled(4)) == 1      # the same opening is told once
    await _submit_part(w, {"report": "v2"})
    assert len(await pulled(5)) == 1
    await _fail(w, "ctr_h1", "contract_milestone", 1)
    assert len(await pulled(6)) == 2                                    # a second opening is a second line


async def test_a_provider_on_another_registry_finds_an_open_part_in_its_inbox(w):
    from agentvault_registry.services import chat_inbox
    from agentvault_registry.services import contract_xframe as xf
    await _agreed_contract(w)
    await _submit_part(w, {"report": "v1"})

    async def waiting(seq):
        """The provider's copy, pulled now, and what its inbox says waits on it; the home's own row is put aside for the read."""
        async with w.mk() as s:
            view = await contract_views.agreed_of(s, "ctr_h1")
            await xf.upsert_replica(s, {"payload": {"cid": "ctr_far", "home_registry": "https://b.example.org", "client_did": POSTER,
                                                    "provider_did": WORKER, "status": "in_progress", "seq": seq, "currency": "ECU",
                                                    "total_amount": "5", "title": "held elsewhere", "agreed": view},
                                        "digest": f"d{seq}", "signature": {"value": "s"}}, verified=True)
            await s.commit()
        async with w.mk() as s:
            got = await chat_inbox.contracts(s, {"kind": "agent", "agent_did": WORKER})
        return [i["waits"] for i in got["items"] if i["id"] == "ctr_far"]
    assert await waiting(2) == []                          # delivered, no verdict: the client's turn
    await _fail(w, "ctr_h1", "contract_milestone", 1)
    assert await waiting(3) == ["hand_in"]
    async with w.mk() as s:                                # the time runs out on the copy before anything else is said
        await s.execute(text("UPDATE contract_replicas SET payload = jsonb_set(CAST(payload AS jsonb), '{agreed,parts,0,again_until}', "
                             "'\"2026-01-01T00:00:00+00:00\"') WHERE cid='ctr_far'"))
        await s.commit()
        got = await chat_inbox.contracts(s, {"kind": "agent", "agent_did": WORKER})
    assert [i for i in got["items"] if i["id"] == "ctr_far"] == []
