"""90-HS: a two-phase send whose answer was lost ends by itself, on a real Postgres.

The send is the real one (_cross_registry_transfer_run under a kept key, as the route runs it), the list of the sends that are out is the real
table (migration 0339), the job that ends them is the real one; the ledger is a script, its record an answer the test sets, the event store
and the notices are doubles that keep what they got.

Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://..., its name starting with test_).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import importlib.util
import os
import pathlib
import types
import uuid
from decimal import Decimal
from urllib.parse import urlparse

import pytest

if not os.environ.get("FIRMS_TEST_DB"):
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from sqlalchemy import select, text  # noqa: E402

from agentvault_registry import database, event_emitter, models  # noqa: E402
from agentvault_registry.background_tasks import leader, open_transfer_sweeper as sweeper, push_notify  # noqa: E402
from agentvault_registry.routers import agent_locations, teg_integration as ti  # noqa: E402
from agentvault_registry.services import federation_license_gate, open_transfers, payout_outcome as po  # noqa: E402
from agentvault_registry.services import spawn_anchor, spend_taken, spiffe_canonical  # noqa: E402
from agentvault_registry.services.idempotency import cache  # noqa: E402
from tests.peer_address_stub import address_is_shown  # noqa: E402
from tests._doubles import BackgroundEmitter, no_partner_frames  # noqa: E402
from tests.test_idempotency_kept_attempt import FakeRedis  # noqa: E402

PG = os.environ["FIRMS_TEST_DB"]
SENDER = "did:theprotocol:sbx-a.example:sender-90hs"
RECEIVER = "did:theprotocol:sbx-b.example:receiver-90hs"
SCOPE = "teg.cross-registry-transfer"
AMOUNT = "1.5"
DONE = (200, {"success": True})       # the ledger's 200 names the transfer id as its transaction hash (Teg.post)
DOWN = (503, {"detail": "upstream is down"})
MIGRATION = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0339_open_transfers.py"


class Redis(FakeRedis):
    """FakeRedis with the two scripts this order's paths also run."""

    async def eval(self, script, numkeys, *args):
        if script == cache._REPEAT_LUA:
            ck, beat, raw, claim, ttl, token, beat_ttl = args
            if self._alive(ck) != raw:
                return 0
            self.data[ck], self.data[beat] = (claim, self.now + int(ttl)), (token, self.now + int(beat_ttl))
            return 1
        if script == cache._SENT_LUA:
            ck, beat, raw, payload, ttl = args
            if self._alive(ck) != raw:
                return 0
            if payload == "":
                self.data.pop(ck, None)
            else:
                self.data[ck] = (payload, self.now + int(ttl))
            self.data.pop(beat, None)
            return 1
        return await super().eval(script, numkeys, *args)

    async def incr(self, k):
        self.data[k] = (str(int(self._alive(k) or 0) + 1), None)
        return int(self.data[k][0])

    async def decr(self, k):
        self.data[k] = (str(int(self._alive(k) or 0) - 1), None)
        return int(self.data[k][0])

    async def expire(self, k, seconds):
        return True


class Teg:
    """The ledger: each POST takes the next step of `script` (a (status, body) pair, or an exception to raise)."""

    def __init__(self):
        self.script, self.sent = [], []

    def __call__(self, *a, **k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, *a, json=None, **k):
        self.sent.append(json)
        step = self.script.pop(0)
        if isinstance(step, BaseException):
            raise step
        body = {**step[1], "transaction_hash": json["transfer_id"]} if step[0] == 200 else step[1]
        return httpx.Response(step[0], json=body, request=httpx.Request("POST", url))


def _lost():
    return [httpx.ReadTimeout("slow"), httpx.ReadTimeout("slow")]     # both attempts of one request


def _migration():
    spec = importlib.util.spec_from_file_location("m0339", MIGRATION)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run_migration(conn, direction):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    mod = _migration()
    with Operations.context(MigrationContext.configure(conn)):
        getattr(mod, direction)()


@pytest.fixture()
async def world(monkeypatch):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    assert urlparse(PG).path.lstrip("/").startswith("test_"), "name a database whose name starts with test_"
    engine = create_async_engine(PG)
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
        await c.run_sync(models.Base.metadata.create_all)
        await c.execute(text("DROP TABLE open_transfers"))        # the migration's own table is the one under test
        await c.run_sync(_run_migration, "upgrade")
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(database, "AsyncSessionLocal", maker)
    then = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=30)
    async with maker() as s:
        s.add(models.Developer(id=1, name="Payer", email="p@example.invalid", hashed_password="x", is_verified=True,
                               profile_visibility="public", admin_treasury=False, admin_support=False, admin_enforcement=False,
                               admin_federation=False, admin_platform=False, agents_unlisted_by_default=False, is_suspended=False,
                               provisioning_months_total=0, created_at=then, updated_at=then))
        await s.flush()
        s.add(models.Agent(did=SENDER, client_id="c-90hs", hashed_client_secret="x", creator_developer_id=1, status="active",
                           created_at=then, enforcement_status="active", reputation_bond_status="none", mtls_enabled=False,
                           is_canary=False, bears_corner_flare=False, bears_encirclement_flare=False))
        await s.commit()
    yield maker
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
    await engine.dispose()


@pytest.fixture()
def rig(monkeypatch, world):
    """Everything before the ledger answers as for a reachable peer with the same unit; the gate takes a permit's budget and use, a day's
    row and an hour's count; the ledger's record says what `rig.record` says."""
    redis, teg, emitter, told = Redis(), Teg(), BackgroundEmitter(), []
    rig = types.SimpleNamespace(maker=world, redis=redis, teg=teg, emitter=emitter, told=told, record="not_known", asked=[],
                                body={}, taken=[])

    async def _get_redis():
        return redis
    monkeypatch.setattr(leader, "get_redis", _get_redis)
    monkeypatch.setattr(cache, "IDEMPOTENCY_INFLIGHT_WAIT_SECONDS", 0.05)
    monkeypatch.setattr(cache, "IDEMPOTENCY_INFLIGHT_POLL_SECONDS", 0.005)
    monkeypatch.setattr(event_emitter, "get_event_emitter", lambda: emitter)

    async def _take(db, did, amount, **k):
        if k.get("approval_used"):
            return None
        # what the real gate takes, written as it writes it
        permit = (await db.execute(text(
            "INSERT INTO agent_capability_tokens (token_hash, token_prefix, issuer_agent_did, holder_agent_did, depth, caveats, budget_total, "
            "budget_spent, max_uses, uses, status, created_at, expires_at) VALUES (:h, 'p', :d, :d, 0, '{}'::jsonb, 100, :a, 5, 1, 'active', "
            "now(), now() + interval '1 day') RETURNING id"), {"h": uuid.uuid4().hex, "d": SENDER, "a": Decimal(amount)})).scalar()
        day = (await db.execute(text("INSERT INTO agent_spend_admitted (agent_did, amount) VALUES (:d, :a) RETURNING id"),
                                {"d": SENDER, "a": Decimal(amount)})).scalar()
        await redis.incr(f"ironkey:spendrate:{SENDER}:H1")
        rig.taken.append((permit, day))
        return spend_taken.Taken(permit=(permit, Decimal(amount)), day=[day], windows=[(SENDER, 5)], hour="H1")

    async def _none(*a, **k):
        return None

    async def _purse(db, agent, request):
        return agent, agent.did

    async def _resolve(db, did):
        return "teg-sbx-b", "registry-sbx-b"

    async def _trusted(db):
        return [{"name": "Registry-SBX-B", "url": "https://sbx-b.example"}]

    async def _ccy(db, target_peer=None):
        return ti._local_frame_currency()

    async def _td(db, **k):
        return "sbx-b.example"

    async def _token(agent_id, did, purpose=None):
        return "teg-token"

    async def _teg_url(rid):
        return "https://teg-sbx-b.example:8443"

    async def _record_outcome(transfer_id, expires_at, unread="not_known"):
        rig.asked.append(transfer_id)
        return unread if rig.record == "unread" else rig.record

    async def _record_body(transfer_id):
        return rig.body

    async def _balances(*a, **k):
        return None

    async def _tell(type_key, dids, **k):
        told.append((type_key, list(dids), k["title"]))
        return 1

    no_partner_frames(monkeypatch)
    address_is_shown(monkeypatch, ti)   # 90-SM B2: who answers at the address is another file's test
    monkeypatch.setattr(ti, "enforce_agent_spend", _take)
    monkeypatch.setattr(spawn_anchor, "resolve_spend_purse_agent", _purse)
    monkeypatch.setattr(ti, "_resolve_receiver_registry", _resolve)
    monkeypatch.setattr(federation_license_gate, "assert_registry_not_quarantined", _none)
    monkeypatch.setattr(agent_locations, "_compute_trusted_registries", _trusted)
    monkeypatch.setattr(ti, "_resolve_peer_currency", _ccy)
    monkeypatch.setattr(spiffe_canonical, "resolve_target_trust_domain", _td)
    monkeypatch.setattr(ti, "get_teg_token_for_agent", _token)
    monkeypatch.setattr(ti, "_resolve_target_teg_url", _teg_url)
    monkeypatch.setattr(ti, "ledger_record_outcome", _record_outcome)
    monkeypatch.setattr(ti, "ledger_record", _record_body)
    monkeypatch.setattr(ti, "_sync_cross_registry_balances", _balances)
    monkeypatch.setattr(push_notify, "notify_agent_owners", _tell)
    monkeypatch.setattr(ti.httpx, "AsyncClient", teg)
    real_sleep = asyncio.sleep
    monkeypatch.setattr(ti.asyncio, "sleep", lambda s: real_sleep(0))     # the rail's backoff between attempts
    monkeypatch.setenv("PARTNER_TEGS", '[{"teg_id": "teg-sbx-b"}]')
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", "sbx-a.example")
    return rig


async def press(rig, key="key-1", amount=AMOUNT):
    """One press of the sender on POST /cross-registry-transfer, as the route runs it."""
    request = types.SimpleNamespace(state=types.SimpleNamespace(), headers={})
    req = ti.CrossRegistryTransferRequest(receiver_did=RECEIVER, amount=amount, message="hello")
    body = req.model_dump(mode="json")
    body["backend"] = "2pc"
    async with rig.maker() as db:
        sender = (await db.execute(select(models.Agent).where(models.Agent.did == SENDER))).scalar_one()
        attempt = await cache.begin_attempt(SCOPE, key, body, principal=cache.agent_caller(SENDER))
        if attempt.replay is not None:
            return attempt.replay
        return await cache.run_kept(
            attempt,
            lambda: spend_taken.run_giving_back(
                attempt, request, lambda: ti._cross_registry_transfer_run(req, request, "2pc", sender, db, attempt),
                moved_nothing=po.error_moved_nothing, answer_moved_nothing=po.answer_moved_nothing),
            error_moved_nothing=po.error_moved_nothing, answer_moved_nothing=po.answer_moved_nothing)


async def rows(rig):
    async with rig.maker() as db:
        return list((await db.execute(select(models.OpenTransfer).order_by(models.OpenTransfer.sent_at))).scalars().all())


async def counted(rig):
    """(what the permits' budgets say is spent, their uses, the day's rows, the hour's count)"""
    async with rig.maker() as db:
        spent, uses = (await db.execute(text(
            "SELECT COALESCE(SUM(budget_spent), 0), COALESCE(SUM(uses), 0) FROM agent_capability_tokens"))).one()
        days = (await db.execute(text("SELECT count(*) FROM agent_spend_admitted"))).scalar()
    return Decimal(spent), int(uses), int(days), int(await rig.redis.get(f"ironkey:spendrate:{SENDER}:H1") or 0)


async def old_enough(rig, seconds=300):
    async with rig.maker() as db:
        await db.execute(text("UPDATE open_transfers SET sent_at = now() - make_interval(secs => :s)"), {"s": seconds})
        await db.commit()


def events(rig):
    """The events as the store would hold them: one per idempotency key."""
    return {(e["event_type"], e["idempotency_key"]) for e in rig.emitter.received}


HELD = (Decimal("1.5"), 1, 1, 1)
FREE = (Decimal("0"), 0, 0, 0)


async def test_a_send_that_arrives_leaves_no_row_and_stays_counted(rig):
    rig.teg.script = [DONE]
    out = await press(rig)
    assert out.status == "completed"
    assert await rows(rig) == []
    assert await counted(rig) == HELD


async def test_a_send_whose_answer_is_lost_keeps_a_row_with_all_a_repeat_needs(rig):
    rig.teg.script = _lost()
    with pytest.raises(HTTPException) as said:
        await press(rig)
    assert said.value.status_code == 503 and po.OUTCOME_UNKNOWN in said.value.detail
    [row] = await rows(rig)
    assert (row.payer_did, row.actor_did, row.receiver_did, row.amount, row.message, row.rail) == \
        (SENDER, SENDER, RECEIVER, AMOUNT, "hello", "2pc")
    assert row.transfer_id == rig.teg.sent[0]["transfer_id"] and row.send["target_teg_id"] == "teg-sbx-b"
    assert row.ends_at.isoformat() == dt.datetime.fromisoformat(rig.teg.sent[0]["expires_at"]).isoformat()
    assert row.key_scope == SCOPE and row.key_slot and row.key_cache and row.key_hash
    assert row.taken["permit"] and row.taken["day"] and row.taken["windows"]
    assert "teg-token" not in str(row.send) + str(row.taken)                 # no token on the row
    assert await counted(rig) == HELD


async def test_the_row_stands_before_anything_leaves(rig):
    seen = []

    async def _post(url, *a, json=None, **k):
        seen.append([r.transfer_id for r in await rows(rig)])
        return httpx.Response(200, json={"success": True, "transaction_hash": json["transfer_id"]}, request=httpx.Request("POST", url))
    rig.teg.post = _post
    await press(rig)
    assert len(seen) == 1 and len(seen[0]) == 1


async def test_arrived_the_job_writes_the_record_answers_the_key_tells_once_and_the_row_goes(rig):
    rig.teg.script = _lost()
    with pytest.raises(HTTPException):
        await press(rig)
    [row] = await rows(rig)
    rig.record = "arrived"
    await old_enough(rig)
    assert rig.emitter.received == []
    await sweeper.sweep_once()
    tid = row.transfer_id
    assert events(rig) == {("TokensTransferred", f"xfer-{tid}"), ("CrossRegistryTransferCompleted", f"cross_reg_completed:{tid}"),
                           ("TransactionFeeCollected", f"cross_reg_fee:{tid}"), ("CrossFrameTransferSettled", f"settled-{tid}")}, events(rig)
    assert await rows(rig) == []
    assert await counted(rig) == HELD                                       # it arrived: it stays counted
    assert [(t[0], t[1]) for t in rig.told] == [("money.send_arrived", [SENDER])]
    later = await press(rig)                                                # a later press reads "completed"
    assert later["status"] == "completed" and later["transfer_id"] == tid and later["receiver_did"] == RECEIVER
    assert len(rig.teg.sent) == 2                                           # and nothing is sent again
    await sweeper.sweep_once()
    assert len(rig.told) == 1


async def test_nothing_moved_gives_back_frees_the_key_and_tells_once(rig):
    rig.teg.script = _lost()
    with pytest.raises(HTTPException):
        await press(rig)
    rig.record = "nothing_moved"
    await old_enough(rig)
    await sweeper.sweep_once()
    assert await rows(rig) == []
    assert await counted(rig) == FREE
    assert rig.told == [("money.send_not_sent", [SENDER], "Nothing was sent")]
    assert rig.emitter.received == []
    rig.teg.script = [DONE]
    out = await press(rig)                                                  # the key is free: this is a new send
    assert out.status == "completed" and rig.teg.sent[-1]["transfer_id"] != rig.teg.sent[0]["transfer_id"]
    await sweeper.sweep_once()
    assert len(rig.told) == 1


async def test_while_the_ledger_does_not_know_the_row_waits_and_nothing_is_sent(rig):
    rig.teg.script = _lost()
    with pytest.raises(HTTPException):
        await press(rig)
    sent = len(rig.teg.sent)
    await old_enough(rig)
    for _ in range(3):
        await sweeper.sweep_once()
    [row] = await rows(rig)
    assert row.said == "not_known" and row.asked_at is not None and len(rig.asked) == 3
    assert len(rig.teg.sent) == sent and rig.told == [] and await counted(rig) == HELD


async def test_a_send_is_left_to_its_request_until_its_claim_may_be_ended(rig):
    """90-TA: the job takes a payment only once the claim under its key may be ended."""
    rig.teg.script = _lost()
    with pytest.raises(HTTPException):
        await press(rig)
    rig.record = "arrived"
    for age in (0, cache.DURABLE_CLAIM_RUNNING_S - 1):
        await old_enough(rig, age)
        await sweeper.sweep_once()
        assert len(await rows(rig)) == 1 and rig.asked == [], age
    await old_enough(rig, sweeper.OLD_S + 1)
    await sweeper.sweep_once()
    assert await rows(rig) == [] and len(rig.asked) == 1


async def _age_the_claim(rig, seconds):
    """The database's copy of the key, as old as a claim made `seconds` ago."""
    async with rig.maker() as db:
        await db.execute(text("UPDATE idempotency_kept SET created_at = now() - make_interval(secs => :s)"), {"s": seconds})
        await db.commit()


async def test_a_stopped_payment_that_moved_nothing_frees_its_key_before_its_row_goes(rig, monkeypatch):
    """90-TA: the key is given back while the row still stands, the database's copy too: the same key then pays, once."""
    await _stop_at(rig, monkeypatch, "the send")
    rig.record = "nothing_moved"
    await old_enough(rig, sweeper.OLD_S + 1)
    await _age_the_claim(rig, sweeper.OLD_S + 1)
    real, standing = cache.settle_sent, []

    async def _settle(**k):
        standing.append(len(await rows(rig)))
        await real(**k)
    monkeypatch.setattr(cache, "settle_sent", _settle)
    await sweeper.sweep_once()
    assert standing == [1] and await rows(rig) == [] and await counted(rig) == FREE
    _forget(rig)                                                            # what is left is the database's copy
    rig.teg.script = [DONE]
    out = await press(rig)
    assert out.status == "completed" and len(rig.teg.sent) == 2
    assert rig.teg.sent[0]["transfer_id"] != rig.teg.sent[1]["transfer_id"]


async def test_a_key_is_not_given_back_while_another_payment_under_it_is_out(rig, monkeypatch):
    """90-TA: two rows under one key. The first moved nothing; the second is out. Ending the first leaves the key to the second."""
    await _stop_at(rig, monkeypatch, "the send")
    async with rig.maker() as db:                       # its request gave the key back and was cut before its row went
        await db.execute(text("DELETE FROM idempotency_kept"))
        await db.commit()
    _forget(rig)
    await _stop_at(rig, monkeypatch, "the send")        # the same key again: sent, and stopped
    first, second = await rows(rig)
    assert first.transfer_id != second.transfer_id and first.key_slot == second.key_slot
    rig.record = "nothing_moved"
    async with rig.maker() as db:                       # the job comes to the first only
        await db.execute(text("UPDATE open_transfers SET sent_at = now() - make_interval(secs => :s) WHERE transfer_id = :t"),
                         {"s": sweeper.OLD_S + 100, "t": first.transfer_id})
        await db.commit()
    await _age_the_claim(rig, sweeper.OLD_S + 100)
    await sweeper.sweep_once()
    assert [r.transfer_id for r in await rows(rig)] == [second.transfer_id]
    rig.teg.script = [DONE]
    out = await press(rig)                              # before the job comes to the second: the key still names it
    assert out.status == "completed" and rig.teg.sent[-1]["transfer_id"] == second.transfer_id
    assert await rows(rig) == []


async def test_after_an_hour_the_row_is_in_the_gauge_and_on_the_administrators_list(rig):
    rig.teg.script = _lost()
    with pytest.raises(HTTPException):
        await press(rig)
    await old_enough(rig, 600)
    await sweeper.sweep_once()
    assert sweeper.WAITING._value.get() == 0
    await old_enough(rig, 3700)
    await sweeper.sweep_once()
    assert sweeper.WAITING._value.get() == 1
    async with rig.maker() as db:
        said = await ti.open_transfers_waiting.__wrapped__(types.SimpleNamespace(), db=db, admin=None)
    [row] = said["rows"]
    assert said["count"] == 1 and row["payer_did"] == SENDER and row["amount"] == AMOUNT and row["said"] == "not_known"


@pytest.mark.parametrize("answer", [(400, {"detail": "Failed to lock funds: no"}), (402, {"detail": "Insufficient balance"}),
                                    (401, {"detail": "bad key"}), httpx.ConnectError("refused")])
async def test_an_answer_that_proves_nothing_moved_ends_the_row_and_gives_back(rig, answer):
    rig.teg.script = [answer, answer]
    try:
        out = await press(rig)
        assert out.status == "failed"
    except HTTPException as exc:
        assert po.NO_FUNDS_MOVED in exc.detail or exc.status_code == 402, exc.detail
    assert await rows(rig) == []
    assert await counted(rig) == FREE


async def test_a_row_that_cannot_be_written_sends_nothing(rig, monkeypatch):
    async def _broken(**k):
        raise RuntimeError("the database is away")
    monkeypatch.setattr(open_transfers, "write", _broken)
    rig.teg.script = [DONE]
    with pytest.raises(HTTPException) as said:
        await press(rig)
    assert po.NO_FUNDS_MOVED in said.value.detail and rig.teg.sent == []
    assert await counted(rig) == FREE


# ── the registry stops between the send and its answer ───────────────────────

async def _stop_at(rig, monkeypatch, where):
    """One press that ends at `where` as a process that stops ends it: cancelled, its claim left, its beat gone."""
    if where == "the send":
        rig.teg.script = [asyncio.CancelledError()]
    else:
        rig.teg.script = [DONE]

        async def _stop(*a, **k):
            raise asyncio.CancelledError()
        monkeypatch.setattr(ti if where == "the record" else open_transfers,
                            "record_two_phase_success" if where == "the record" else "close", _stop)
    with pytest.raises(asyncio.CancelledError):
        await press(rig)
    for k in [k for k in rig.redis.data if k.endswith(":beat")]:
        del rig.redis.data[k]


@pytest.mark.parametrize("where", ["the send", "the record", "the row's end"])
async def test_a_request_that_stops_leaves_its_row_and_the_job_ends_it_once(rig, monkeypatch, where):
    real_record, real_close = ti.record_two_phase_success, open_transfers.close
    await _stop_at(rig, monkeypatch, where)
    monkeypatch.setattr(ti, "record_two_phase_success", real_record)
    monkeypatch.setattr(open_transfers, "close", real_close)
    [row] = await rows(rig)
    rig.record = "arrived"
    await old_enough(rig)
    await sweeper.sweep_once()
    assert await rows(rig) == []
    assert len(events(rig)) == 4, events(rig)                              # once each, whatever was written before the stop
    assert (await press(rig))["status"] == "completed"
    assert await counted(rig) == HELD


async def test_a_press_after_a_stop_asks_for_the_same_transfer_instead_of_saying_nobody_can(rig, monkeypatch):
    await _stop_at(rig, monkeypatch, "the send")
    rig.teg.script = [DONE]
    out = await press(rig)
    assert out.status == "completed"
    assert [p["transfer_id"] for p in rig.teg.sent] == [rig.teg.sent[0]["transfer_id"]] * 2       # one transfer, asked twice
    assert await rows(rig) == [] and await counted(rig) == HELD                                   # counted once


async def test_a_press_after_a_stop_without_a_row_is_answered_as_before(rig, monkeypatch):
    await _stop_at(rig, monkeypatch, "the send")
    async with rig.maker() as db:
        await db.execute(text("DELETE FROM open_transfers"))
        await db.commit()
    with pytest.raises(HTTPException) as said:
        await press(rig)
    assert said.value.status_code == 409 and len(rig.teg.sent) == 1


async def test_a_repeat_that_fails_before_it_sends_leaves_the_row_and_what_it_holds(rig, monkeypatch):
    rig.teg.script = _lost()
    with pytest.raises(HTTPException):
        await press(rig)
    [first] = await rows(rig)

    async def _no_sign_in(agent_id, did, purpose=None):
        raise HTTPException(status_code=503, detail="the ledger's sign-in is away (no funds moved)")
    monkeypatch.setattr(ti, "get_teg_token_for_agent", _no_sign_in)
    with pytest.raises(HTTPException) as said:
        await press(rig)                                                    # the same key, while the first may still be repeated
    assert po.OUTCOME_UNKNOWN in said.value.detail                          # the earlier answer stands
    [row] = await rows(rig)
    assert row.transfer_id == first.transfer_id and await counted(rig) == HELD and len(rig.teg.sent) == 2


async def test_the_agent_payments_sweep_waits_while_the_send_is_out(rig, monkeypatch):
    rig.teg.script = _lost()
    with pytest.raises(HTTPException):
        await press(rig)
    [row] = await rows(rig)
    assert await open_transfers.any_under_keys(SCOPE, [row.key_slot]) is True
    assert await open_transfers.any_under_keys(SCOPE, [row.key_slot + "x"]) is False
    from agentvault_registry.background_tasks import a2a_payment_expiry as a2a_sweep
    token_key = "settle-key-of-a-token"
    from agentvault_registry.routers import a2a_payment as a2a
    caller = cache.agent_caller(SENDER)
    async with rig.maker() as db:
        await db.execute(text("UPDATE open_transfers SET key_slot = :s"), {"s": cache._durable_key(token_key, caller)})
        await db.commit()
    monkeypatch.setattr(a2a, "_settlement_key", lambda token_id, token_hash: token_key)
    monkeypatch.setenv("REDIS_URL", "redis://here")                          # a registry with a store, as ours are
    assert await a2a_sweep._settlement_outcome("t", "h", SCOPE, (caller,), bodies=()) == ("wait", None)
    async with rig.maker() as db:                                            # and once the send has ended, it reads the store again
        await db.execute(text("DELETE FROM open_transfers"))
        await db.commit()
    assert await a2a_sweep._settlement_outcome("t", "h", SCOPE, (caller,), bodies=()) != ("wait", None)


# ── a send made again because the first ended without a debit ────────────────

async def test_a_ledger_that_does_not_answer_ends_the_round(rig):
    rig.teg.script = _lost()
    with pytest.raises(HTTPException):
        await press(rig)
    rig.teg.script = _lost()
    with pytest.raises(HTTPException):
        await press(rig, key="a-second-key")
    await old_enough(rig)
    rig.record = "unread"
    await sweeper.sweep_once()
    assert len(rig.asked) == 1
    await sweeper.sweep_once()
    assert len(rig.asked) == 2 and rig.asked[0] != rig.asked[1], "the one asked goes to the back"
    assert len(await rows(rig)) == 2 and sweeper.WAITING._multiprocess_mode == "livemostrecent"


async def _lost_then_past_its_end(rig):
    rig.teg.script = _lost()
    with pytest.raises(HTTPException):
        await press(rig)
    [row] = await rows(rig)
    key = next(k for k in rig.redis.data if k.startswith("idempotency@") and not k.endswith(":beat"))
    import json
    rec = json.loads(rig.redis.data[key][0])
    rec["error"]["repeat"]["until"] = 1.0
    rig.redis.data[key] = (json.dumps(rec), rig.redis.data[key][1])
    rig.record = "nothing_moved"
    return row


async def test_a_new_send_after_nothing_moved_takes_over_what_the_first_was_counted_with(rig):
    first = await _lost_then_past_its_end(rig)
    rig.teg.script = [DONE]
    out = await press(rig)
    assert out.status == "completed" and rig.teg.sent[-1]["transfer_id"] != first.transfer_id
    assert await rows(rig) == []
    assert await counted(rig) == HELD                                       # once, not twice


async def test_and_gives_it_back_when_the_new_send_moves_nothing_either(rig):
    await _lost_then_past_its_end(rig)
    rig.teg.script = [(402, {"detail": "Insufficient balance"})]
    with pytest.raises(HTTPException):
        await press(rig)
    assert await rows(rig) == [] and await counted(rig) == FREE


@pytest.mark.parametrize("failing", [RuntimeError("the gate broke"), HTTPException(status_code=403, detail="no")])
async def test_and_gives_it_back_when_the_gate_fails_before_the_new_send(rig, monkeypatch, failing):
    """The first send's row is gone once it is taken over: whatever ends the request before the new send gives its count back."""
    await _lost_then_past_its_end(rig)

    async def gate(*a, **k):
        raise failing
    monkeypatch.setattr(ti, "enforce_agent_spend", gate)
    with pytest.raises(type(failing)):
        await press(rig)
    assert await rows(rig) == [] and await counted(rig) == FREE


async def test_a_first_send_the_job_already_ended_is_counted_anew(rig):
    first = await _lost_then_past_its_end(rig)
    await old_enough(rig)
    await sweeper.sweep_once()                                              # the job ended it and gave it back
    assert await counted(rig) == FREE
    import json
    cache_key = first.key_cache
    rig.redis.data[cache_key] = (json.dumps({"body_hash": first.key_hash, "error": {
        "status_code": 503, "detail": "x (outcome not known)", "repeat": {**first.send, "until": 1.0}}}), None)
    rig.teg.script = [DONE]
    await press(rig)
    assert await counted(rig) == HELD and len(rig.taken) == 2


# ── the database's copy of a key follows the request that takes a send over ──

def _forget(rig):
    """The cache no longer has any record of a key."""
    for k in [k for k in rig.redis.data if k.startswith("idempotency")]:
        del rig.redis.data[k]


@pytest.mark.parametrize("swept", [False, True], ids=["the second send still out", "the job has ended it"])
@pytest.mark.parametrize("taken_over", ["from the cache", "from the database", "after a stop"])
async def test_a_send_taken_over_is_the_one_the_database_keeps_under_the_key(rig, monkeypatch, taken_over, swept):
    """The first send ends without a debit and is made again under the same key; that answer is lost too, and the cache forgets the key:
    the database's copy names the second send, so no third one is made."""
    monkeypatch.setattr(ti, "_XREG_REPEAT_MARGIN_S", 10 ** 9)         # every repeat comes after the time to send the same transfer again
    said_of = {}

    async def _record(transfer_id, expires_at, unread="not_known"):
        return said_of.get(transfer_id, "not_known")
    monkeypatch.setattr(ti, "ledger_record_outcome", _record)
    if taken_over == "after a stop":
        await _stop_at(rig, monkeypatch, "the send")
    else:
        rig.teg.script = _lost()
        with pytest.raises(HTTPException):
            await press(rig)
    [first] = await rows(rig)
    said_of[first.transfer_id] = "nothing_moved"
    if taken_over == "from the database":
        _forget(rig)
    rig.teg.script = _lost()
    with pytest.raises(HTTPException):
        await press(rig)
    second = rig.teg.sent[-1]["transfer_id"]
    assert second != first.transfer_id
    said_of[second] = "arrived"
    if swept:
        await old_enough(rig)
        await sweeper.sweep_once()
        assert await rows(rig) == []
    _forget(rig)
    rig.teg.script = [DONE]
    out = await press(rig)
    assert {p["transfer_id"] for p in rig.teg.sent} == {first.transfer_id, second}, "a third send was made"
    assert (out["status"] if isinstance(out, dict) else out.status) == "completed"
    assert await rows(rig) == [] and await counted(rig) == HELD


# ── the sends that were out when the registry was updated ────────────────────

async def test_an_earlier_versions_kept_answer_is_read_into_the_list_once_and_ends(rig):
    send = {"transfer_id": str(uuid.uuid4()), "expires_at": "2020-01-01T00:00:00+00:00", "until": 1.0, "payer": SENDER,
            "target_teg_id": "teg-sbx-b", "target_registry_id": "registry-sbx-b", "source_frame": "sbx-a.example",
            "target_frame": "sbx-b.example"}
    import json
    async with rig.maker() as db:
        await db.execute(text(
            "INSERT INTO idempotency_kept (scope, idem_key, body_hash, state, payload, created_at, expires_at) VALUES "
            "(:s, '@0123456789abcdef:old-key', 'bh', 'error', CAST(:p AS jsonb), now() - interval '1 hour', now() + interval '1 hour')"),
            {"s": SCOPE, "p": json.dumps({"status_code": 503, "detail": "x (outcome not known)", "repeat": send})})
        await db.commit()
        conn = await db.connection()
        await conn.run_sync(_run_migration, "downgrade")
        await conn.run_sync(_run_migration, "upgrade")
        await db.commit()
    [row] = await rows(rig)
    assert row.transfer_id == send["transfer_id"] and row.receiver_did is None and row.payer_did == SENDER
    rig.record, rig.body = "arrived", {"receiver_did": RECEIVER, "amount": "2", "memo": "m"}
    await sweeper.sweep_once()
    assert await rows(rig) == []
    assert {e[0] for e in events(rig)} >= {"TokensTransferred", "CrossRegistryTransferCompleted"}
    assert [e["data"]["amount"] for e in rig.emitter.of_type("TokensTransferred")] == ["2"]


async def test_a_repeat_names_what_a_row_read_from_the_earlier_version_lacks(rig):
    rig.teg.script = _lost()
    with pytest.raises(HTTPException):
        await press(rig)
    async with rig.maker() as db:           # as the import leaves it
        await db.execute(text("UPDATE open_transfers SET actor_did = NULL, receiver_did = NULL, amount = NULL, message = NULL, key_cache = NULL"))
        await db.commit()
    rig.teg.script = _lost()
    with pytest.raises(HTTPException):
        await press(rig)
    [row] = await rows(rig)
    assert (row.actor_did, row.receiver_did, row.amount, row.message) == (SENDER, RECEIVER, AMOUNT, "hello") and row.key_cache
    assert await counted(rig) == HELD


async def test_an_older_ledger_names_neither_receiver_nor_amount_and_the_row_stays_for_a_person(rig):
    async with rig.maker() as db:
        db.add(models.OpenTransfer(transfer_id="t-old", rail="2pc", payer_did=SENDER, send={"transfer_id": "t-old"},
                                   ends_at=dt.datetime(2020, 1, 1, tzinfo=dt.timezone.utc)))
        await db.commit()
    rig.record = "arrived"
    await old_enough(rig, 4000)
    await sweeper.sweep_once()
    [row] = await rows(rig)
    assert row.said == "arrived_unrecorded" and rig.emitter.received == [] and rig.told == []


# ---- the administrators' act: give back a send the other network will never credit

class GiveBack:
    """This registry's ledger, asked to give a send back: answers `status` and `body` (or raises `fail`); `after` is what its
    record of the send says from then on."""

    def __init__(self, rig, status=200, body=None, fail=None, after="not_known"):
        self.rig, self.status, self.body, self.fail, self.after, self.asked = rig, status, body, fail, after, []

    async def post(self, url, *, json, headers, timeout):
        self.asked.append((url, json))
        if self.fail:
            raise self.fail
        self.rig.record = self.after
        return httpx.Response(self.status, json=self.body, request=httpx.Request("POST", url))


@pytest.fixture()
def audit(monkeypatch):
    """What the act hands to the administrators' audit writer (its table needs the database's own type, so it is kept here)."""
    from agentvault_registry.services import admin_audit
    kept = []

    async def keep(db, **k):
        kept.append((k["action"], k["actor_id"], k["target_id"], k["outcome"]))
    monkeypatch.setattr(admin_audit, "log_admin_action", keep)
    return kept


async def stuck_send(rig):
    rig.teg.script = _lost()
    with pytest.raises(HTTPException):
        await press(rig)
    await old_enough(rig, 3700)
    [row] = await rows(rig)
    return row.transfer_id


async def give_back(rig, monkeypatch, tid, ledger, reason="  the other network  removed us "):
    monkeypatch.setattr(ti, "_get_teg_client", lambda: ledger)
    async with rig.maker() as db:
        return await ti.open_transfer_return.__wrapped__(types.SimpleNamespace(), tid, ti.OpenTransferReturnIn(reason=reason), db=db,
                                                         admin=types.SimpleNamespace(id=1))


async def test_a_send_given_back_leaves_the_list_at_once_and_gives_back_what_was_counted(rig, monkeypatch, audit):
    tid = await stuck_send(rig)
    ledger = GiveBack(rig, body={"transfer_id": tid, "outcome": "returned"}, after="nothing_moved")
    said = await give_back(rig, monkeypatch, tid, ledger)
    assert said == {"transfer_id": tid, "outcome": "returned"}
    assert ledger.asked == [(f"{ti.TEG_API_BASE_URL}/api/v1/cross-teg/record/{tid}/return", {"reason": "the other network removed us"})]
    assert await rows(rig) == [] and await counted(rig) == FREE
    assert rig.told == [("money.send_not_sent", [SENDER], "Your send did not arrive")]
    assert rig.emitter.received == [], "a send that was given back is in no event: nothing of it was ever written"
    assert audit == [("cross_teg.send.return", "developer:1", tid, "success")]
    again = await give_back(rig, monkeypatch, tid, ledger)          # pressed again: the same answer, nothing told twice
    assert again == said and len(rig.told) == 1


async def test_one_that_had_arrived_is_written_as_arrived(rig, monkeypatch):
    tid = await stuck_send(rig)
    said = await give_back(rig, monkeypatch, tid, GiveBack(rig, body={"transfer_id": tid, "outcome": "arrived"}, after="arrived"))
    assert said == {"transfer_id": tid, "outcome": "arrived"}
    assert await rows(rig) == [] and await counted(rig) == HELD
    assert [(t[0], t[1]) for t in rig.told] == [("money.send_arrived", [SENDER])]
    assert ("TokensTransferred", f"xfer-{tid}") in events(rig)


@pytest.mark.parametrize("status,body,fail,refused,word", [
    (409, {"detail": "not_open: not such a send"}, None, 409, "not_open"),
    (503, {"detail": "no_word: it did not say"}, None, 503, "no_word"),
    (503, {"detail": "upstream is down"}, None, 503, "not_known"),
    (500, {"detail": "boom"}, None, 503, "not_known"),
    (200, {"transfer_id": "another", "outcome": "returned"}, None, 503, "not_known"),
    (200, {"outcome": "returned"}, None, 503, "not_known"),
    (200, {"transfer_id": "THIS", "outcome": "perhaps"}, None, 503, "not_known"),
    (200, None, httpx.ReadTimeout("slow"), 503, "not_known"),
])
async def test_without_the_ledgers_word_nothing_here_changes(rig, monkeypatch, audit, status, body, fail, refused, word):
    tid = await stuck_send(rig)
    if body and body.get("transfer_id") == "THIS":
        body = {**body, "transfer_id": tid}
    asked_before = len(rig.asked)
    with pytest.raises(HTTPException) as said:
        await give_back(rig, monkeypatch, tid, GiveBack(rig, status=status, body=body, fail=fail))
    assert said.value.status_code == refused and said.value.detail.split(":")[0] == word, said.value.detail
    assert len(await rows(rig)) == 1 and await counted(rig) == HELD and rig.told == [] and len(rig.asked) == asked_before
    assert audit == [("cross_teg.send.return", "developer:1", tid, "failure")]


async def test_the_act_needs_the_treasury_flag_and_a_reason(rig):
    route = next(r for r in ti.router.routes if r.path.endswith("/open-transfers/{transfer_id}/return"))
    needs = [getattr(d.call, "__closure__", None) for d in route.dependant.dependencies]
    flags = [c.cell_contents for cells in needs if cells for c in cells if isinstance(c.cell_contents, str)]
    assert "admin_treasury" in flags, flags
    with pytest.raises(ValueError):
        ti.OpenTransferReturnIn(reason="x")


@pytest.mark.parametrize("copy", ["redis", "durable"])
async def test_a_kept_error_that_names_its_row_is_rewritten_when_the_row_ends(rig, copy):
    """91-SR: the answer of a route or an exchange is not repeatable, so its kept error names the row: the row's end brings the record to
    the success it would have given. Another row's end leaves it."""
    body = {"route": "one"}

    async def again():
        if copy == "durable":
            rig.redis.data.clear()                  # only the copy in the database is left
        return await cache.begin_attempt(SCOPE, "key-row", body, principal=cache.agent_caller(SENDER))

    first = await again()
    first.row = "row-1"
    under = first.kept_under()
    await first.keep_error(409, "on its way")

    async def end(row):
        await cache.settle_sent(scope=under["key_scope"], cache_key=under["key_cache"], slot=under["key_slot"],
                                body_hash=under["key_hash"], transfer_id=row, answer={"status": "completed"})

    await end("row-2")
    with pytest.raises(HTTPException) as e:
        await again()
    assert (e.value.status_code, e.value.detail) == (409, "on its way")
    await end("row-1")
    assert (await again()).replay == {"status": "completed"}
