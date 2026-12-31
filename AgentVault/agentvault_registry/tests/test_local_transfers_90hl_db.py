"""90-HL: a payment inside this registry whose answer was lost ends by itself, on a real Postgres.

The payment is the real one (POST /transfer as the route runs it, under a kept key, through the in-process list sender), the list of the
sends that are out is the real table (migration 0339), the job that ends them is the real one. The ledger is a small model of the real one:
it books a move under the caller's id, answers the question about an id and closes it, and loses answers when a test says so.

Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://..., its name starting with test_).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import inspect
import os
import types
import uuid
from decimal import Decimal
from urllib.parse import urlparse

import pytest

if not os.environ.get("FIRMS_TEST_DB"):
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from fastapi import HTTPException, Response  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from agentvault_registry import database, event_emitter, models  # noqa: E402
from agentvault_registry.background_tasks import a2a_payment_expiry, leader  # noqa: E402
from agentvault_registry.background_tasks import open_transfer_sweeper as sweeper, push_notify  # noqa: E402
from agentvault_registry.routers import a2a_payment, teg_integration as ti  # noqa: E402
from agentvault_registry.services import regulated_transfers, spawn_anchor, spend_taken, transaction_fee_service  # noqa: E402
from agentvault_registry.services import payout_outcome as po  # noqa: E402
from agentvault_registry.services.idempotency import cache  # noqa: E402
from tests._doubles import BackgroundEmitter  # noqa: E402
from tests.test_open_transfers_90hs_db import Redis, _run_migration  # noqa: E402

PG = os.environ["FIRMS_TEST_DB"]
SENDER = "did:theprotocol:sbx-a.example:sender-90hl"
RECEIVER = "did:theprotocol:sbx-a.example:receiver-90hl"
SCOPE = "teg.transfer"
AMOUNT = "1.5"
FEE = Decimal("0.01")


class Ledger:
    """The ledger as far as these tests need it: its list route, its question about an id, and a balance. `next` says what happens to
    the next lists: ok, refuse, lost (booked, the answer lost), lost_unbooked, later (it arrives when the test says), commit_failed
    (a commit that failed), commit_failed_booked, 500, hang_before, hang_after, hang_until_released (then lost, nothing booked)."""

    def __init__(self):
        self.takes_ids, self.answers, self.question_status = True, True, None
        self.moves, self.bal = {}, {SENDER: Decimal("100"), RECEIVER: Decimal("0")}
        self.next, self.late, self.asked, self.sent = [], [], [], []
        self.hanging, self.released = asyncio.Event(), asyncio.Event()

    def __call__(self, *a, **k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    @staticmethod
    def _http(status, body, url):
        return httpx.Response(status, json=body, request=httpx.Request("POST", url))

    def _book(self, item, tx):
        amount, fee = Decimal(item["amount"]), Decimal(item.get("fee_amount", "0"))
        payer, payee = item["sender_agent_id"], item["receiver_agent_id"]
        self.bal[payer] -= amount
        self.bal[payee] += amount - fee
        self.moves[tx] = {"status": "completed", "sender": payer, "receiver": payee, "amount": str(amount), "fee_amount": str(fee),
                          "message": item.get("message")}
        return {"transaction_id": tx, "status": "completed", "sender_agent_id": payer, "receiver_agent_id": payee,
                "amount": str(amount), "fee_amount": str(fee), "new_sender_balance": str(self.bal[payer]),
                "timestamp": "2026-12-27T12:00:00+00:00", "attached_message": item.get("message")}

    def made(self):
        return [tx for tx, m in self.moves.items() if m["status"] == "completed"]

    def arrive(self):
        """The send that was still on its way arrives now."""
        out = []
        for item in self.late:
            tx = item["transaction_id"]
            out.append("move_id_closed" if self.moves.get(tx, {}).get("status") == "failed" else self._book(item, tx)["status"])
        self.late = []
        return out

    def _question(self, body, url):
        self.asked.append(body)
        if self.question_status:
            return self._http(self.question_status, {"detail": "no"}, url)
        if not self.takes_ids:
            return self._http(404, {"detail": "Not Found"}, url)
        if not self.answers:
            raise httpx.ConnectError("the ledger is away")
        tx, row = body["transaction_id"], self.moves.get(body["transaction_id"])
        if row is None:
            if not body["close"]:
                return self._http(200, {"outcome": "none", "transaction_id": tx}, url)
            row = self.moves[tx] = {"status": "failed"}
        if row["status"] == "failed":
            return self._http(200, {"outcome": "never", "transaction_id": tx, "status": "failed"}, url)
        same = ((row["sender"], row["receiver"]) == (body["sender_agent_id"], body["receiver_agent_id"])
                and Decimal(row["amount"]) == Decimal(body["amount"])
                and ("fee_amount" not in body or Decimal(row["fee_amount"]) == Decimal(body["fee_amount"])))
        return self._http(200, {
            "outcome": "moved" if same else "other_move", "transaction_id": tx, "status": "completed", "sender_agent_id": row["sender"],
            "receiver_agent_id": row["receiver"], "amount": row["amount"], "fee_amount": row["fee_amount"],
            "timestamp": "2026-12-27T12:00:00+00:00", "attached_message": row["message"]}, url)

    async def post(self, url, *a, json=None, **k):
        if url.endswith("/token/transfer/outcome"):
            return self._question(json, url)
        assert url.endswith("/token/transfer/bulk"), url
        items = json["transfers"]
        self.sent.extend(items)
        how = self.next.pop(0) if self.next else "ok"
        if how == "500":
            return self._http(500, {"detail": "Internal Server Error"}, url)
        if how == "lost_unbooked":
            raise httpx.ReadTimeout("slow")
        if how == "later":
            self.late.extend(items)
            raise httpx.ReadTimeout("slow")
        if how == "hang_before":
            self.hanging.set()
            await asyncio.sleep(3600)
        if how == "hang_until_released":
            self.hanging.set()
            await self.released.wait()
            raise httpx.ReadTimeout("slow")
        results = []
        for item in items:
            tx = item.get("transaction_id") if self.takes_ids else str(uuid.uuid4())
            refused = {"status": "failed", "sender_agent_id": item["sender_agent_id"], "receiver_agent_id": item["receiver_agent_id"],
                       "amount": item["amount"]}
            if how == "refuse":
                results.append({**refused, "error": "Insufficient balance: have 0.1"})
            elif how == "commit_failed":
                results.append({**refused, "error": "Bulk commit failed: the connection was lost"})
            elif self.moves.get(tx, {}).get("status") == "failed":
                results.append({**refused, "error": "move_id_closed: closed, nothing moves under it"})
            else:
                booked = self._book(item, tx)
                results.append({**refused, "error": "Bulk commit failed: the connection was lost"}
                               if how == "commit_failed_booked" else booked)
        if how == "hang_after":
            self.hanging.set()
            await asyncio.sleep(3600)
        if how == "lost":
            raise httpx.ReadTimeout("slow")
        return self._http(200, {"results": results}, url)

    async def get(self, url, *a, headers=None, **k):
        did = (headers or {}).get("Authorization", "").removeprefix("Bearer t:")
        return self._http(200, {"balance": str(self.bal[did])}, url) if did in self.bal else self._http(404, {}, url)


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
        for n, did in ((1, SENDER), (2, RECEIVER)):
            s.add(models.Developer(id=n, name=f"Owner {n}", email=f"o{n}@example.invalid", hashed_password="x", is_verified=True,
                                   profile_visibility="public", admin_treasury=False, admin_support=False, admin_enforcement=False,
                                   admin_federation=False, admin_platform=False, agents_unlisted_by_default=False, is_suspended=False,
                                   provisioning_months_total=0, created_at=then, updated_at=then))
            await s.flush()
            s.add(models.Agent(did=did, client_id=f"c-90hl-{n}", hashed_client_secret="x", creator_developer_id=n, status="active",
                               created_at=then, enforcement_status="active", reputation_bond_status="none", mtls_enabled=False,
                               is_canary=False, bears_corner_flare=False, bears_encirclement_flare=False))
        await s.commit()
    yield maker
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
    await engine.dispose()


@pytest.fixture()
async def rig(monkeypatch, world):
    """Everything around the payment: the gate takes a permit's budget and a day's row, the fee is 0.01, the ledger is `rig.ledger`."""
    redis, ledger, emitter, told = Redis(), Ledger(), BackgroundEmitter(), []
    rig = types.SimpleNamespace(maker=world, redis=redis, ledger=ledger, emitter=emitter, told=told)

    async def _get_redis():
        return redis
    monkeypatch.setattr(leader, "get_redis", _get_redis)
    monkeypatch.setattr(cache, "IDEMPOTENCY_INFLIGHT_WAIT_SECONDS", 0.05)
    monkeypatch.setattr(cache, "IDEMPOTENCY_INFLIGHT_POLL_SECONDS", 0.005)
    monkeypatch.setenv("IDEMPOTENCY_DURABLE", "off")
    monkeypatch.delenv("TEG_BULK_PROXY_BACKEND", raising=False)
    monkeypatch.setattr(event_emitter, "get_event_emitter", lambda: emitter)

    async def _take(db, did, amount, **k):
        permit = (await db.execute(text(
            "INSERT INTO agent_capability_tokens (token_hash, token_prefix, issuer_agent_did, holder_agent_did, depth, caveats, budget_total, "
            "budget_spent, max_uses, uses, status, created_at, expires_at) VALUES (:h, 'p', :d, :d, 0, '{}'::jsonb, 100, :a, 5, 1, 'active', "
            "now(), now() + interval '1 day') RETURNING id"), {"h": uuid.uuid4().hex, "d": SENDER, "a": Decimal(amount)})).scalar()
        day = (await db.execute(text("INSERT INTO agent_spend_admitted (agent_did, amount) VALUES (:d, :a) RETURNING id"),
                                {"d": SENDER, "a": Decimal(amount)})).scalar()
        return spend_taken.Taken(permit=(permit, Decimal(amount)), day=[day])

    async def _purse(db, agent, request):
        return agent, agent.did

    async def _token(agent_id, did, purpose=None):
        return f"t:{did}"

    async def _tell(type_key, dids, **k):
        told.append((type_key, list(dids), k["title"]))
        return 1

    class _Fees(transaction_fee_service.TransactionFeeService):
        async def get_fee_for_transfer(self, **k):
            return FEE, 0.67

    monkeypatch.setattr(ti, "enforce_agent_spend", _take)
    monkeypatch.setattr(spawn_anchor, "resolve_spend_purse_agent", _purse)
    monkeypatch.setattr(ti, "get_teg_token_for_agent", _token)
    monkeypatch.setattr(push_notify, "notify_agent_owners", _tell)
    monkeypatch.setattr(transaction_fee_service, "get_transaction_fee_service", lambda: _Fees())
    monkeypatch.setattr(ti, "_get_teg_client", ledger)
    monkeypatch.setattr(ti.httpx, "AsyncClient", ledger)
    monkeypatch.setattr(ti, "_LEDGER_TAKES_IDS", None)
    proxy = ti.TEGBulkProxy()
    await proxy.start()
    monkeypatch.setattr(ti, "get_teg_bulk_proxy", lambda: proxy)
    yield rig
    await proxy.stop()


async def press(rig, key="key-1", amount=AMOUNT, message="hello", receiver=RECEIVER, settles=False):
    """One press of the sender on POST /transfer, as the route runs it. `settles`: as a payment's settlement sends it, with its marker."""
    request = types.SimpleNamespace(state=types.SimpleNamespace(), headers={})
    if settles:
        raw, headers = regulated_transfers.settlement_request({"receiver_agent_id": receiver, "amount": str(amount), "message": message}, key)

        async def body():
            return raw
        request = types.SimpleNamespace(state=types.SimpleNamespace(), headers=headers, body=body)
    route = inspect.unwrap(ti.transfer_teg_tokens)
    async with rig.maker() as db:
        sender = (await db.execute(select(models.Agent).where(models.Agent.did == SENDER))).scalar_one()
        return await route(transfer_request=ti.TEGTransferRequest(receiver_agent_id=receiver, amount=amount, message=message),
                           request=request, current_agent=sender, db=db, idempotency_key=key, http_response=Response())


async def refused(rig, **k):
    with pytest.raises(HTTPException) as e:
        await press(rig, **k)
    return e.value


async def rows(rig):
    async with rig.maker() as db:
        return list((await db.execute(select(models.OpenTransfer).order_by(models.OpenTransfer.sent_at))).scalars().all())


async def counted(rig):
    """(what the permits' budgets say is spent, the day's rows)"""
    async with rig.maker() as db:
        spent = (await db.execute(text("SELECT COALESCE(SUM(budget_spent), 0) FROM agent_capability_tokens"))).scalar()
        days = (await db.execute(text("SELECT count(*) FROM agent_spend_admitted"))).scalar()
    return Decimal(spent), int(days)


async def records(rig):
    """(the trust signals, their volume, the fee audits, what they add up to)"""
    async with rig.maker() as db:
        signals, volume = (await db.execute(text(
            "SELECT COALESCE(SUM(satisfactory), 0), COALESCE(SUM(tx_volume), 0) FROM local_trust_scores"))).one()
        audits, fees = (await db.execute(text("SELECT count(*), COALESCE(SUM(amount), 0) FROM transaction_fee_records"))).one()
    return int(signals), Decimal(volume), int(audits), Decimal(fees)


async def sweep(rig):
    async with rig.maker() as db:
        await db.execute(text("UPDATE open_transfers SET sent_at = now() - make_interval(secs => 300)"))
        await db.commit()
    await sweeper.sweep_once()


def events(rig):
    """The events as the store would hold them: one per idempotency key."""
    return sorted({(e["event_type"], e["idempotency_key"]) for e in rig.emitter.received})


def made_events(tx):
    return [("TokensTransferred", f"xfer-{tx}"), ("TransactionFeeCollected", f"fee-{tx}")]


HELD = (Decimal(AMOUNT), 1)
FREE = (Decimal("0"), 0)
ONCE = (1, Decimal(AMOUNT), 1, FEE)
NONE = (0, Decimal("0"), 0, Decimal("0"))


# --- an answer that is there -------------------------------------------------------------------------------------------------------

async def test_a_payment_is_sent_under_the_rows_id_and_ends_it_with_its_records_once(rig):
    seen = []
    post = rig.ledger.post

    async def _look(url, *a, **k):
        if url.endswith("/bulk"):
            seen.append([(r.transfer_id, r.rail, r.amount) for r in await rows(rig)])
        return await post(url, *a, **k)
    rig.ledger.post = _look
    out = await press(rig)
    [tx] = rig.ledger.made()
    assert out.transaction_id == tx == rig.ledger.sent[0]["transaction_id"]
    assert seen == [[(tx, "local", AMOUNT)]], "the row stands before anything leaves"
    assert await rows(rig) == []
    assert (await counted(rig), await records(rig), events(rig), rig.told) == (HELD, ONCE, made_events(tx), [])
    assert sorted(e["idempotency_key"] for e in rig.emitter.received) == [f"fee-{tx}", f"xfer-{tx}"]


async def test_the_ledger_is_asked_once_whether_it_takes_ids_before_the_first_payment(rig):
    await press(rig, key="a")
    await press(rig, key="b")
    assert [q["close"] for q in rig.ledger.asked] == [False] and ti._LEDGER_TAKES_IDS is True


async def test_a_refusal_ends_the_row_gives_back_what_was_counted_and_frees_the_key(rig):
    rig.ledger.next = ["refuse"]
    e = await refused(rig)
    assert e.status_code == 400 and "Insufficient balance" in e.detail
    assert (await rows(rig), await counted(rig), await records(rig), events(rig)) == ([], FREE, NONE, [])
    assert (await press(rig)).status == "completed"          # the same key runs again


@pytest.mark.parametrize("how", ["no such recipient", "the token step fails"])
async def test_what_stops_a_payment_before_it_leaves_leaves_no_row_and_nothing_counted(rig, monkeypatch, how):
    """The row stands before the token is made and the recipient is looked at: a stop there takes it away again."""
    if how == "the token step fails":
        async def _no_token(*a, **k):
            raise RuntimeError("the signing key cannot be read")
        monkeypatch.setattr(ti, "get_teg_token_for_agent", _no_token)
        with pytest.raises(RuntimeError):
            await press(rig)
    else:
        assert (await refused(rig, receiver="did:theprotocol:sbx-a.example:nobody")).status_code == 404
    assert rig.ledger.sent == [] and await rows(rig) == [] and await counted(rig) == FREE


async def test_a_row_that_cannot_be_written_sends_nothing(rig):
    async with rig.maker() as db:
        await db.execute(text("CREATE FUNCTION no_row() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'no row'; END $$"))
        await db.execute(text("CREATE TRIGGER no_row BEFORE INSERT ON open_transfers FOR EACH ROW EXECUTE FUNCTION no_row()"))
        await db.commit()
    e = await refused(rig)
    assert e.status_code == 503 and po.NO_FUNDS_MOVED in e.detail
    assert rig.ledger.sent == [] and await counted(rig) == FREE


# --- the first question ------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("how", ["no answer", 500, 503, 429, 408])
async def test_nothing_is_sent_while_the_first_question_gets_no_answer(rig, how):
    """A row written without knowing whether the ledger takes ids could never be ended by its "never": so no row and no send."""
    if how == "no answer":
        rig.ledger.answers = False
    else:
        rig.ledger.question_status = how
    e = await refused(rig)
    assert e.status_code == 503 and po.NO_FUNDS_MOVED in e.detail
    assert rig.ledger.sent == [] and await rows(rig) == [] and await counted(rig) == FREE and ti._LEDGER_TAKES_IDS is None
    rig.ledger.answers, rig.ledger.question_status = True, None
    assert (await press(rig)).status == "completed" and len(rig.ledger.made()) == 1          # the same key, once it answers


@pytest.mark.parametrize("status", [401, 403, 422])
async def test_a_ledger_that_refuses_the_question_is_paid_as_one_that_takes_no_ids(rig, status):
    rig.ledger.question_status = status
    rig.ledger.next = ["lost_unbooked"]
    await refused(rig)
    [row] = await rows(rig)
    assert row.send["ids"] is False and ti._LEDGER_TAKES_IDS is False


# --- the database's copy of a key follows the request that takes a send over -------------------------------------------------------

def _forget(rig):
    """The cache no longer has any record of a key."""
    for k in [k for k in rig.redis.data if k.startswith("idempotency")]:
        del rig.redis.data[k]


@pytest.mark.parametrize("swept", [False, True], ids=["the second send still out", "the job has ended it"])
@pytest.mark.parametrize("taken_over", ["from the cache", "from the database", "after a stop"])
async def test_a_send_taken_over_is_the_one_the_database_keeps_under_the_key(rig, monkeypatch, taken_over, swept):
    """Two answers lost under one key (the first send moved nothing, the second paid), then a cache without the record: the database's
    copy names the second send, so the third press hears that it paid and pays nothing."""
    monkeypatch.setenv("IDEMPOTENCY_DURABLE", "on")
    if taken_over == "after a stop":
        rig.ledger.next = ["hang_until_released"]
        task = asyncio.ensure_future(press(rig))
        await asyncio.wait_for(rig.ledger.hanging.wait(), 10)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        rig.ledger.released.set()                      # the stopped request's list ends lost, so the next list can leave
        for k in [k for k in rig.redis.data if k.endswith(":beat")]:
            del rig.redis.data[k]
    else:
        rig.ledger.next = ["lost_unbooked"]
        await refused(rig)
    if taken_over == "from the database":
        _forget(rig)
    rig.ledger.next = ["lost"]
    await refused(rig)
    [tx] = rig.ledger.made()
    if swept:
        await sweep(rig)
        assert await rows(rig) == []
    _forget(rig)
    out = await press(rig)
    assert rig.ledger.made() == [tx] and rig.ledger.bal[SENDER] == Decimal("98.5")
    assert (out["transaction_id"] if isinstance(out, dict) else out.transaction_id) == tx
    assert await rows(rig) == [] and await counted(rig) == HELD


async def test_a_takeover_leaves_an_answer_and_another_bodys_record_alone(rig, monkeypatch):
    monkeypatch.setenv("IDEMPOTENCY_DURABLE", "on")
    from agentvault_registry.services.idempotency import durable

    async def held(key):
        got = await durable.get(SCOPE, key)
        return got and (got["state"], got["owner"], got["body_hash"])
    await durable.claim(SCOPE, "claimed", "body", "first", 60)
    await durable.claim(SCOPE, "error", "body", "first", 60)
    await durable.settle(SCOPE, "error", "first", "error", {"status_code": 503}, 60)
    await durable.store(SCOPE, "answer", "body", {"status": "completed"}, 60)
    await durable.claim(SCOPE, "other", "another body", "first", 60)
    await durable.claim(SCOPE, "ran out", "another body", "first", -1)
    for key in ("claimed", "error", "answer", "other", "ran out", "none yet"):
        await durable.take_over(SCOPE, key, "body", "second", 60)
    assert [await held(k) for k in ("claimed", "error", "ran out", "none yet")] == [("claimed", "second", "body")] * 4
    assert await held("answer") == ("answer", None, "body") and await held("other") == ("claimed", "first", "another body")


# --- in a list of payments ---------------------------------------------------------------------------------------------------------

async def test_a_batch_item_with_a_lost_answer_reads_unknown_with_the_id_of_its_row(rig, monkeypatch):
    from agentvault_registry.routers import teg_transactions as txs
    monkeypatch.setattr(ti, "transfer_teg_tokens", inspect.unwrap(ti.transfer_teg_tokens))     # the route without its rate limit
    rig.ledger.next = ["lost", "refuse"]
    item = {"from": SENDER, "to": RECEIVER, "amount": AMOUNT}
    async with rig.maker() as db:
        owner = (await db.execute(select(models.Developer).where(models.Developer.id == 1))).scalar_one()
        out = await txs._run_batch_transfers([item, item, item], owner, types.SimpleNamespace(state=types.SimpleNamespace(), headers={}), db)
    [row] = await rows(rig)
    assert [r["status"] for r in out["results"]] == ["unknown", "failed", "completed"], out
    assert (out["total"], out["succeeded"], out["failed"], out["unknown"]) == (3, 1, 1, 1)
    assert out["results"][0]["transaction_id"] == row.transfer_id and po.OUTCOME_UNKNOWN in out["results"][0]["error"]


# --- a lost answer -----------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("how", ["lost", "500", "commit_failed_booked"])
async def test_an_answer_that_says_nothing_certain_keeps_the_row_and_names_the_id(rig, how):
    rig.ledger.next = [how]
    e = await refused(rig)
    [row] = await rows(rig)
    assert e.status_code == 503 and po.OUTCOME_UNKNOWN in e.detail and f"(transaction_id={row.transfer_id})" in e.detail
    assert (row.rail, row.payer_did, row.actor_did, row.receiver_did, row.amount, row.message) == \
        ("local", SENDER, SENDER, RECEIVER, AMOUNT, "hello")
    assert row.send["ids"] is True and row.send["fee"] == str(FEE) and row.key_scope == SCOPE and row.taken["day"]
    assert await counted(rig) == HELD


async def test_a_payment_that_was_made_is_recorded_once_answers_the_key_and_tells_once(rig):
    rig.ledger.next = ["lost"]
    await refused(rig)
    [tx] = rig.ledger.made()
    await sweep(rig)
    await sweep(rig)
    assert [q for q in rig.ledger.asked if q["close"]] == [rig.ledger.asked[-1]]
    assert rig.ledger.asked[-1]["fee_amount"] == str(FEE), "the question names the fee"
    assert await rows(rig) == []
    assert (await counted(rig), await records(rig), events(rig)) == (HELD, ONCE, made_events(tx))
    assert rig.told == [("money.send_arrived", [SENDER], "Your send arrived")]
    again = await press(rig)                                   # the key answers the success, nothing is sent again
    assert again["transaction_id"] == tx and again["status"] == "completed" and len(rig.ledger.sent) == 1


async def test_a_payment_that_was_not_made_is_given_back_and_the_key_runs_again(rig):
    rig.ledger.next = ["lost_unbooked"]
    await refused(rig)
    await sweep(rig)
    assert (await rows(rig), await counted(rig), await records(rig), events(rig)) == ([], FREE, NONE, [])
    assert rig.told == [("money.send_not_sent", [SENDER], "Nothing was sent")]
    out = await press(rig)
    assert out.status == "completed" and len(rig.ledger.made()) == 1 and len(rig.ledger.sent) == 2
    assert rig.ledger.sent[0]["transaction_id"] != rig.ledger.sent[1]["transaction_id"]


async def test_a_send_that_arrives_after_the_question_moves_nothing(rig):
    rig.ledger.next = ["later"]
    await refused(rig)
    await sweep(rig)
    assert rig.ledger.arrive() == ["move_id_closed"]
    assert rig.ledger.made() == [] and rig.ledger.bal[SENDER] == 100 and await counted(rig) == FREE


async def test_a_failed_commit_is_asked_about_and_never_answered_as_a_refusal(rig):
    rig.ledger.next = ["commit_failed"]
    e = await refused(rig)
    assert e.status_code == 503 and po.OUTCOME_UNKNOWN in e.detail and "connection was lost" not in e.detail
    await sweep(rig)
    assert (await rows(rig), await counted(rig), rig.ledger.made()) == ([], FREE, [])


async def test_while_the_ledger_cannot_be_asked_the_row_stays(rig):
    await press(rig, key="first")                              # the ledger is known to take ids
    rig.ledger.next = ["lost"]
    await refused(rig)
    rig.ledger.answers = False
    await sweep(rig)
    [row] = await rows(rig)
    assert row.said == "not_known" and row.asked_at is not None and rig.told == []


async def test_another_move_under_the_id_waits_for_an_administrator(rig, caplog):
    rig.ledger.next = ["lost"]
    await refused(rig)
    [tx] = rig.ledger.made()
    rig.ledger.moves[tx]["amount"] = "7"
    await sweep(rig)
    await sweep(rig)
    [row] = await rows(rig)
    assert row.said == "other_move" and await counted(rig) == HELD and rig.told == []
    assert len([r for r in caplog.records if "another move stands" in r.getMessage()]) == 1


# --- a press under the key while the row is out ------------------------------------------------------------------------------------

async def test_a_press_while_the_row_is_out_answers_the_payment_that_was_made(rig):
    rig.ledger.next = ["lost"]
    await refused(rig)
    [tx] = rig.ledger.made()
    out = await press(rig)
    assert out.transaction_id == tx and out.status == "completed" and out.new_sender_balance == "98.5"
    assert len(rig.ledger.sent) == 1 and await rows(rig) == []
    assert (await counted(rig), await records(rig), events(rig), rig.told) == (HELD, ONCE, made_events(tx), [])
    again = await press(rig)
    assert again["transaction_id"] == tx and len(rig.ledger.sent) == 1


async def test_a_press_while_the_row_is_out_sends_anew_when_nothing_moved(rig):
    rig.ledger.next = ["lost_unbooked"]
    await refused(rig)
    out = await press(rig)
    assert out.status == "completed" and len(rig.ledger.made()) == 1 and rig.ledger.made()[0] == out.transaction_id
    assert await rows(rig) == [] and (await counted(rig), rig.told) == (HELD, [])


async def test_a_press_while_the_ledger_cannot_say_answers_as_before_and_sends_nothing(rig):
    await press(rig, key="first")
    rig.ledger.next = ["lost"]
    first = await refused(rig)
    rig.ledger.answers = False
    second = await refused(rig)
    assert (second.status_code, second.detail) == (first.status_code, first.detail)
    assert len(rig.ledger.sent) == 2 and len(await rows(rig)) == 1
    rig.ledger.answers = True
    assert (await press(rig)).status == "completed" and len(rig.ledger.sent) == 2


# --- the request and the sweep end one payment once --------------------------------------------------------------------------------

async def test_a_request_that_finds_its_row_ended_writes_no_record_a_second_time(rig, monkeypatch):
    real = ti.end_local_payment

    async def _swept_first(transfer_id, **k):
        await sweeper.end_now(transfer_id)
        return await real(transfer_id, **k)
    monkeypatch.setattr(ti, "end_local_payment", _swept_first)
    out = await press(rig)
    assert out.status == "completed" and await rows(rig) == []
    assert (await records(rig), events(rig)) == (ONCE, made_events(out.transaction_id))


async def test_records_that_cannot_be_committed_leave_the_row_and_the_sweep_writes_them_once(rig, monkeypatch):
    real = ti.write_payment_records

    async def _broken(*a, **k):
        raise RuntimeError("the database is away")
    monkeypatch.setattr(ti, "write_payment_records", _broken)
    assert (await press(rig)).status == "completed"
    assert len(await rows(rig)) == 1 and await records(rig) == NONE
    monkeypatch.setattr(ti, "write_payment_records", real)
    await sweep(rig)
    assert await rows(rig) == [] and await records(rig) == ONCE and len(rig.ledger.made()) == 1


@pytest.mark.parametrize("ender", ["the request", "the job"])
async def test_the_records_and_the_end_of_the_row_are_one_commit(rig, ender):
    """The commit that removes the row fails: no record stands either, and they are written once, later."""
    if ender == "the job":
        rig.ledger.next = ["lost"]
        await refused(rig)
    async with rig.maker() as db:
        await db.execute(text("CREATE FUNCTION no_end() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'no end'; END $$"))
        await db.execute(text("CREATE CONSTRAINT TRIGGER no_end AFTER DELETE ON open_transfers DEFERRABLE INITIALLY DEFERRED "
                              "FOR EACH ROW EXECUTE FUNCTION no_end()"))
        await db.commit()
    if ender == "the request":
        assert (await press(rig)).status == "completed"
    else:
        await sweep(rig)
    assert len(await rows(rig)) == 1 and await records(rig) == NONE
    async with rig.maker() as db:
        await db.execute(text("DROP TRIGGER no_end ON open_transfers"))
        await db.commit()
    await sweep(rig)
    assert await rows(rig) == [] and await records(rig) == ONCE and len(rig.ledger.made()) == 1


@pytest.mark.parametrize("where", ["before the ledger books", "after the ledger books", "at the balance rows", "at the records"])
async def test_a_request_that_is_ended_anywhere_after_its_row_leaves_an_end_and_moves_once(rig, monkeypatch, where):
    await press(rig, key="first")
    before = (await records(rig), rig.ledger.bal[SENDER])
    hanging = asyncio.Event()

    async def _hang(*a, **k):
        hanging.set()
        await asyncio.sleep(3600)
    real_sync, real_write = ti._sync_balances_after_transfer, ti.write_payment_records
    if where == "before the ledger books":
        rig.ledger.next, hanging = ["hang_before"], rig.ledger.hanging
    elif where == "after the ledger books":
        rig.ledger.next, hanging = ["hang_after"], rig.ledger.hanging
    elif where == "at the balance rows":
        monkeypatch.setattr(ti, "_sync_balances_after_transfer", _hang)
    else:
        monkeypatch.setattr(ti, "write_payment_records", _hang)
    task = asyncio.ensure_future(press(rig, key="second"))
    await asyncio.wait_for(hanging.wait(), 10)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    monkeypatch.setattr(ti, "_sync_balances_after_transfer", real_sync)
    monkeypatch.setattr(ti, "write_payment_records", real_write)
    assert len(await rows(rig)) == 1
    await sweep(rig)
    assert await rows(rig) == []
    moved = before[1] - rig.ledger.bal[SENDER]
    signals = (await records(rig))[0]
    if where == "before the ledger books":
        assert (moved, signals, await counted(rig)) == (0, before[0][0], HELD)
    else:
        assert (moved, signals, await counted(rig)) == (Decimal(AMOUNT), before[0][0] + 1, (2 * Decimal(AMOUNT), 2))


# --- an older ledger ---------------------------------------------------------------------------------------------------------------

async def test_an_older_ledger_answers_as_before(rig):
    rig.ledger.takes_ids = False
    out = await press(rig)
    [tx] = rig.ledger.made()
    assert out.transaction_id == tx != rig.ledger.sent[0]["transaction_id"]
    assert await rows(rig) == [] and await records(rig) == ONCE and ti._LEDGER_TAKES_IDS is False
    rig.ledger.next = ["commit_failed"]
    e = await refused(rig, key="second")
    assert e.status_code == 400 and await rows(rig) == []


async def test_an_older_ledger_is_never_believed_to_say_that_nothing_moved(rig):
    rig.ledger.takes_ids = False
    rig.ledger.next = ["lost"]
    await refused(rig)
    await sweep(rig)
    [row] = await rows(rig)
    assert row.send["ids"] is False and row.said == "not_known" and await counted(rig) == HELD and rig.told == []
    assert [q["close"] for q in rig.ledger.asked] == [False, False], "nothing is closed on it"


async def test_a_row_written_without_the_ledgers_word_is_not_ended_by_never(rig, monkeypatch):
    async def _unknown():
        return False
    monkeypatch.setattr(ti, "ledger_takes_ids", _unknown)
    rig.ledger.next = ["lost_unbooked"]
    await refused(rig)
    await sweep(rig)
    [row] = await rows(rig)
    assert row.said == "not_known" and await counted(rig) == HELD and [q["close"] for q in rig.ledger.asked] == [False]
    rig.ledger.moves[row.transfer_id] = {"status": "failed"}        # even where the ledger answers never for it
    await sweep(rig)
    assert len(await rows(rig)) == 1 and await counted(rig) == HELD


@pytest.mark.parametrize("how", ["lost", "lost_unbooked"])
async def test_a_press_that_finds_no_row_asks_the_ledger_how_the_send_ended(rig, how):
    """The row was ended and the key could not be brought up to date (the store was away): the kept answer still names the send."""
    rig.ledger.next = [how]
    await refused(rig)
    async with rig.maker() as db:
        await db.execute(text("DELETE FROM open_transfers"))
        await db.commit()
    out = await press(rig)
    assert out.status == "completed" and len(rig.ledger.made()) == 1 and out.transaction_id == rig.ledger.made()[0]
    assert len(rig.ledger.sent) == (1 if how == "lost" else 2)
    assert (await records(rig))[0] == (0 if how == "lost" else 1), "who removed the row wrote its records"


# --- the two ends of an agent payment ----------------------------------------------------------------------------------------------

async def test_an_agent_payment_waits_while_its_send_is_out_and_reads_paid_afterwards(rig, monkeypatch):
    monkeypatch.setenv("REDIS_URL", "redis://test")
    monkeypatch.setenv("API_KEY_SECRET", "a-strong-test-secret-0123456789abcdef")     # V0691 91-PC: the settlement's key is its alone
    token_id, token_hash = "tok-90hl", "h" * 64
    key, message = a2a_payment._settlement_key(token_id, token_hash), a2a_payment._settlement_message(token_id, "task-1")
    callers = (cache.agent_caller(SENDER),)
    bodies = tuple(a2a_payment._settlement_record_bodies(RECEIVER, AMOUNT, message, True))

    async def state():
        return await a2a_payment_expiry._settlement_outcome(token_id, token_hash, SCOPE, callers, bodies=bodies)
    rig.ledger.next = ["lost"]
    await refused(rig, key=key, message=message, settles=True)
    assert await state() == ("wait", None)
    await sweep(rig)
    assert await state() == ("paid", rig.ledger.made()[0])


async def test_a_row_saved_although_the_save_failed_is_removed_and_counted_once(rig, monkeypatch):
    """The registry's own commit can be made and its answer lost: the send never leaves, so no row and nothing counted stays."""
    real = AsyncSession.commit

    async def saved_then_lost(self):
        the_one = any(isinstance(o, models.OpenTransfer) for o in self.new)
        await real(self)
        if the_one:
            raise ConnectionError("the database's answer was lost")
    monkeypatch.setattr(AsyncSession, "commit", saved_then_lost)
    e = await refused(rig)
    assert e.status_code == 503 and rig.ledger.sent == []
    assert await rows(rig) == [] and await counted(rig) == FREE


# --- the other two senders of the single route -------------------------------------------------------------------------------------

async def test_a_routes_last_leg_is_sent_under_an_id_made_from_its_key(monkeypatch):
    sent = []

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, *a, json=None, headers=None, **k):
            sent.append((json["transaction_id"], headers["Idempotency-Key"]))
            return httpx.Response(200, json={"transaction_id": json["transaction_id"]}, request=httpx.Request("POST", url))

    async def _token(agent_id, did, purpose=None):
        return "teg-token"
    monkeypatch.setattr(ti, "get_teg_token_for_agent", _token)
    monkeypatch.setattr(ti.httpx, "AsyncClient", lambda *a, **k: _Client())
    for route in ("r-1", "r-1", "r-2"):
        ok, err, credited, tx = await ti._fx_route_local_egress(None, types.SimpleNamespace(id=1), SENDER, RECEIVER, "2", route)
        assert ok and tx == sent[-1][0]
    assert sent[0] == sent[1] == (ti.move_id_of("fxroute:r-1:egress-local"), "fxroute:r-1:egress-local")
    assert sent[2][0] != sent[0][0] and str(uuid.UUID(sent[0][0])) == sent[0][0]


# --- the administrators ------------------------------------------------------------------------------------------------------------

async def test_the_administrators_see_the_rail_and_cannot_give_a_local_payment_back(rig):
    rig.ledger.next = ["lost"]
    await refused(rig)
    async with rig.maker() as db:
        await db.execute(text("UPDATE open_transfers SET sent_at = now() - interval '2 hours'"))
        await db.commit()
    admin = types.SimpleNamespace(id=1)
    async with rig.maker() as db:
        listed = await inspect.unwrap(ti.open_transfers_waiting)(request=None, db=db, admin=admin)
    [row] = listed["rows"]
    assert row["rail"] == "local" and row["amount"] == AMOUNT
    async with rig.maker() as db:
        with pytest.raises(HTTPException) as e:
            await inspect.unwrap(ti.open_transfer_return)(request=None, transfer_id=row["transfer_id"],
                                                          body=ti.OpenTransferReturnIn(reason="stuck"), db=db, admin=admin)
    assert e.value.status_code == 409 and e.value.detail.startswith("not_open")
    assert len(rig.ledger.sent) == 1
