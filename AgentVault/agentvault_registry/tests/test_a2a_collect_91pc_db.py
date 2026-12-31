"""V0691 91-PC (DESIGN_91PC.md): a service collects what it was promised. REAL Postgres (ORGS_TEST_DB), the payment routes and the sweep
as they run; the only double is the ledger behind /teg/transfer (it moves the two balances and remembers what it was asked)."""
from __future__ import annotations

import asyncio
import base64
import datetime as dt
import json
import os
from decimal import Decimal
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from fastapi import Depends, FastAPI, Request  # noqa: E402
from sqlalchemy import select, text, update  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.routers import a2a_collect as routes, a2a_payment as a2a  # noqa: E402
from tests import _audit_log_table  # noqa: E402
from tests import _bell_table  # noqa: E402
from tests._doubles import StrictEmitter  # noqa: E402

try:
    from agentvault_registry.background_tasks import a2a_payment_expiry as sweep
    from agentvault_registry.services import a2a_collect as collect
except ImportError:   # RED on the base: there is no such module
    collect = None

UTC = dt.timezone.utc
PAYER, SERVICE, OTHER = ("did:theprotocol:frame:payer", "did:theprotocol:frame:service", "did:theprotocol:frame:other")
T = models.A2APaymentAuthorization


def _now():
    return dt.datetime.now(UTC)


class Ledger:
    """The double behind /teg/transfer: moves the units between the rows, or fails in the way asked for."""

    def __init__(self, maker):
        self.maker, self.how, self.sent = maker, "ok", []
        self.rows, self.unreadable = [], False      # the ledger's own rows, and whether they can be read
        self.asked: list = []                       # which sender, receiver and amount each look-up named

    async def handle(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/teg/transfer"
        claims = json.loads(base64.urlsafe_b64decode(request.headers["Authorization"].split(".")[1] + "=="))
        body = json.loads(request.content)
        self.sent.append(SimpleNamespace(payer=claims["sub"], act=claims.get("act"), to=body["receiver_agent_id"],
                                         amount=Decimal(body["amount"]), key=request.headers.get("Idempotency-Key")))
        if self.how == "lost":
            raise httpx.ReadTimeout("the answer is lost", request=request)
        if self.how == "refuse":
            return httpx.Response(400, json={"detail": "Insufficient balance"})
        if self.how == "held":
            return httpx.Response(423, json={"detail": "funds_hold_waits"})
        async with self.maker() as db:
            await db.execute(text("UPDATE agents SET liquid_balance = liquid_balance - :a WHERE did = :d"),
                             {"a": Decimal(body["amount"]), "d": claims["sub"]})
            await db.execute(text("UPDATE agents SET liquid_balance = liquid_balance + :a WHERE did = :d"),
                             {"a": Decimal(body["amount"]), "d": body["receiver_agent_id"]})
            await db.commit()
        tx = f"tx-{len(self.sent)}"
        self.row(claims["sub"], body["receiver_agent_id"], body["amount"], body.get("message"), tx)
        if self.how == "moved_lost":
            raise httpx.ReadTimeout("the units moved and the answer is lost", request=request)
        return httpx.Response(200, json={"transaction_id": tx})

    def row(self, sender, receiver, amount, message, tx, status="completed"):
        self.rows.append({"transaction_id": tx, "sender": sender, "receiver": receiver, "amount": str(amount), "status": status,
                          "type": "transfer", "at": _now().isoformat(), "attached_message": message})


@pytest.fixture
async def w(monkeypatch):
    assert collect is not None, "there is no services/a2a_collect"
    from agentvault_registry import event_emitter, security
    from agentvault_registry.background_tasks import push_notify, reactor_helpers
    from agentvault_registry.database import get_db
    from agentvault_registry.errors import register_error_handlers
    from agentvault_registry.routers import agent_authz_api, disputes, utils
    from agentvault_registry.services import forensic_readers

    for name in ("REDIS_URL", "A2A_SETTLE_VIA_SMART_SEND"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("A2A_COLLECT_MODE", "on")
    monkeypatch.setenv("A2A_COLLECT_OBJECT_MINUTES", "1440")
    engine = create_async_engine(URL, pool_size=10)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        await _audit_log_table.make(conn)
        await _bell_table.make(conn)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as db:
        for dev, admin in ((1, True), (2, False), (3, False)):
            db.add(models.Developer(id=dev, name=f"d{dev}", email=f"d{dev}@example.org", hashed_password="x", handle=f"d{dev}",
                                    is_verified=True, is_admin=admin))
        await db.commit()
        for did, dev, units in ((PAYER, 2, "100"), (SERVICE, 3, "0"), (OTHER, 3, "0")):
            db.add(models.Agent(did=did, client_id=f"c-{did[-8:]}", hashed_client_secret="x", creator_developer_id=dev, status="active",
                                liquid_balance=Decimal(units)))
        await db.commit()

    emitter, hooks = StrictEmitter(), []

    async def hook(event, data, dids, **_k):
        hooks.append((event, data, list(dids)))
        return 0

    async def push(*_a, **_k):
        return 0

    monkeypatch.setattr(event_emitter, "get_event_emitter", lambda: emitter)
    monkeypatch.setattr(a2a, "get_event_emitter", lambda: emitter)
    monkeypatch.setattr(reactor_helpers, "dispatch_webhook_for_agents", hook)
    monkeypatch.setattr(push_notify, "notify_agent_owners", push)
    monkeypatch.setattr(a2a, "AsyncSessionLocal", maker)
    monkeypatch.setattr(sweep, "async_session_factory", maker)
    ledger = Ledger(maker)

    async def rows_read(_self, *, transaction_ids=None, attached_messages=None, booked=False, between=None, timeout=None):
        ledger.asked.append(between)
        if ledger.unreadable:
            raise forensic_readers.ReadFailed("TEG rows: the TEG did not answer")
        return ([r for r in ledger.rows if r["attached_message"] in (attached_messages or [])],
                {"fee_collector": None, "messages_truncated": False})
    monkeypatch.setattr(forensic_readers.FrameReaders, "rows_read", rows_read)
    client = httpx.AsyncClient(transport=httpx.MockTransport(ledger.handle), base_url="http://localhost:8000")
    monkeypatch.setattr(a2a, "_get_settle_client", lambda: client)

    app = FastAPI()
    register_error_handlers(app)
    app.include_router(a2a.router)
    app.include_router(routes.router)
    app.include_router(agent_authz_api.router, prefix="/api/v1")
    app.include_router(disputes.router)

    async def _db():
        async with maker() as s:
            yield s

    async def _agent(request: Request, db=Depends(_db)):
        did = request.headers["Authorization"].removeprefix("Bearer agent.").split(".")[1]
        return (await db.execute(select(models.Agent).where(models.Agent.did == base64.urlsafe_b64decode(did).decode()))).scalar_one()

    async def _dev(request: Request, db=Depends(_db)):
        return await db.get(models.Developer, int(request.headers["X-Dev"]))

    app.dependency_overrides[get_db] = _db
    for dependency in (security.get_current_agent, utils.get_current_agent):
        app.dependency_overrides[dependency] = _agent
    app.dependency_overrides[security.get_current_developer] = _dev
    app.dependency_overrides[security.verify_agent_token] = lambda: {}
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://reg")
    world = SimpleNamespace(maker=maker, ledger=ledger, http=http, hooks=hooks, emitter=emitter)
    yield world
    await http.aclose()
    await client.aclose()
    await engine.dispose()


def _as(did: str) -> dict:
    # a header shaped like a token, so the settlement can forward it; the dependency override reads the DID from it
    claims = base64.urlsafe_b64encode(json.dumps({"sub": did}).encode()).decode().rstrip("=")
    name = base64.urlsafe_b64encode(did.encode()).decode()
    return {"Authorization": f"Bearer agent.{claims}.{name}"}


async def _permit(w, units="10", service=SERVICE, dev=2):
    r = await w.http.put(f"/api/v1/agents/{PAYER}/authz/collect/{service}", json={"units_per_day": units}, headers={"X-Dev": str(dev)})
    return r


async def _promise(w, amount="2", service=SERVICE, ttl=600):
    r = await w.http.post("/api/v1/a2a-payment/authorize", json={"target_agent_did": service, "amount": amount, "ttl_seconds": ttl},
                          headers=_as(PAYER))
    assert r.status_code == 200, r.text
    return r.json()


async def _take(w, token):
    r = await w.http.post("/api/v1/a2a-payment/verify", json={"token": token["token"]})
    assert r.status_code == 200 and r.json()["valid"], r.text
    return r.json()


async def _delivered(w, token_id, service=SERVICE, **more):
    return await w.http.post("/api/v1/a2a-payment/delivered", json={"token_id": token_id, **more}, headers=_as(service))


async def _answer(w, ids, answer, who=PAYER, **more):
    return await w.http.post("/api/v1/a2a-payment/claims/answer", json={"token_ids": ids, "answer": answer, **more}, headers=_as(who))


async def _settle(w, token, success=True):
    return await w.http.post("/api/v1/a2a-payment/settle", json={"token": token["token"], "success": success}, headers=_as(PAYER))


async def _row(w, token_id):
    async with w.maker() as db:
        return await db.get(T, token_id)


async def _set(w, token_id, **values):
    async with w.maker() as db:
        await db.execute(update(T).where(T.id == token_id).values(**values))
        await db.commit()


async def _units(w, did=PAYER):
    async with w.maker() as db:
        return (await db.execute(select(models.Agent.liquid_balance).where(models.Agent.did == did))).scalar_one()


async def _sweep():
    await sweep._expire_stale_tokens()


async def _end_promise(w, token_id):
    await _set(w, token_id, expires_at=_now() - dt.timedelta(seconds=5))


async def _claimed(w, amount="2", within_the_hour=False):
    """A payment of work delivered under a permission whose promise ran out, after one sweep. The payer is asked in it: the hour
    between two notices of a payer and a service is let run out first (`within_the_hour`: it is not)."""
    token = await _promise(w, amount)
    await _take(w, token)
    assert (await _delivered(w, token["token_id"])).status_code == 200
    await _end_promise(w, token["token_id"])
    if not within_the_hour:
        await _marks_run_out(w, "a2a.claimed:%")
    await _sweep()
    return token


async def _due(w, token_id):
    await _set(w, token_id, collect_at=_now() - dt.timedelta(seconds=5))


async def _settled_soon(w, token_id):
    for _ in range(100):
        row = await _row(w, token_id)
        if row.status != "settling":
            return row
        await asyncio.sleep(0.05)
    return await _row(w, token_id)


# ── the check of a token ────────────────────────────────────────────────────────────────────────────

async def test_without_a_permission_the_check_answers_as_before_and_the_payment_lapses(w):
    token = await _promise(w)
    first = await _take(w, token)
    assert set(first) == {"valid", "token_id", "caller_did", "target_agent_did", "amount", "currency", "contract_id", "expires_at",
                          "status", "error"}
    assert set(await _take(w, token)) == set(first)
    assert (await _delivered(w, token["token_id"])).json()["collect"] is False
    await _end_promise(w, token["token_id"])
    await _sweep()
    assert (await _row(w, token["token_id"])).status == "expired"
    assert [h for h in w.hooks if h[0] == "payment.claimed"] == []


async def test_of_three_promises_taken_up_at_once_only_what_a_day_allows_counts(w, monkeypatch):
    counted = collect.taken_in_day

    async def slowly(*args, **kwargs):     # every check has read the day's count before one of them writes
        got = await counted(*args, **kwargs)
        await asyncio.sleep(0.4)
        return got
    monkeypatch.setattr(collect, "taken_in_day", slowly)
    assert (await _permit(w, "5")).status_code == 200
    tokens = [await _promise(w, "2") for _ in range(3)]
    answers = await asyncio.gather(*(_take(w, t) for t in tokens))
    allowed = [a["collect"]["allowed"] for a in answers]
    assert sorted(allowed) == [False, True, True], answers
    assert all(a["collect"]["object_minutes"] == 1440 for a in answers)
    # asked again, the same answer
    assert [(await _take(w, t))["collect"]["allowed"] for t in tokens] == allowed
    async with w.maker() as db:
        taken = await collect.taken_in_day(db, PAYER, SERVICE, _now())
    assert taken == Decimal("4")


async def test_only_the_agent_that_did_the_work_can_say_so_and_only_once_and_in_time(w):
    await _permit(w)
    token = await _promise(w)
    await _take(w, token)
    for stranger in (PAYER, OTHER):
        assert (await _delivered(w, token["token_id"], service=stranger)).status_code == 403
    done = await _delivered(w, token["token_id"], answer_digest="a" * 64, note="the answer")
    assert done.status_code == 200 and done.json()["collect"] is True and done.json()["covered"] is True, done.text
    assert (await _delivered(w, token["token_id"], answer_digest="a" * 64, note="the answer")).status_code == 200
    assert (await _delivered(w, token["token_id"], answer_digest="b" * 64)).status_code == 409
    late = await _promise(w)
    await _take(w, late)
    await _set(w, late["token_id"], expires_at=_now() - dt.timedelta(seconds=1))
    assert (await _delivered(w, late["token_id"])).status_code == 409


async def test_delivered_work_without_word_of_delivery_lapses(w):
    await _permit(w)
    token = await _promise(w)
    await _take(w, token)
    await _end_promise(w, token["token_id"])
    await _sweep()
    assert (await _row(w, token["token_id"])).status == "expired"


# ── silence, and a no ───────────────────────────────────────────────────────────────────────────────

async def test_silence_pays_once_after_the_time_to_object_and_the_payer_is_told_first(w):
    await _permit(w)
    token = await _claimed(w)
    row = await _row(w, token["token_id"])
    assert row.status == "claimed" and abs((row.collect_at - _now()) - dt.timedelta(minutes=1440)) < dt.timedelta(minutes=2)
    assert [(h[0], h[2]) for h in w.hooks] == [("payment.claimed", [PAYER])]
    assert w.ledger.sent == []
    await _set(w, token["token_id"], collect_at=_now() + dt.timedelta(minutes=1))
    await _sweep()
    assert w.ledger.sent == []
    await _due(w, token["token_id"])
    await asyncio.gather(_sweep(), _sweep())
    row = await _settled_soon(w, token["token_id"])
    assert row.status == "settled" and row.settled_by == "silence", (row.status, row.settled_by)
    (sent,) = w.ledger.sent
    assert (sent.payer, sent.to, sent.amount) == (PAYER, SERVICE, Decimal("2")) and sent.act["reason"] == "collected"
    assert sent.key == a2a._settlement_key(token["token_id"], a2a._hash_token(token["token"]))
    assert await _units(w) == Decimal("98") and await _units(w, SERVICE) == Decimal("2")


async def test_a_payer_that_pays_in_time_is_never_claimed(w):
    await _permit(w)
    token = await _promise(w)
    await _take(w, token)
    await _delivered(w, token["token_id"])
    assert (await _settle(w, token)).json()["status"] == "settling"
    row = await _settled_soon(w, token["token_id"])
    assert row.status == "settled" and row.settled_by == "payer"
    await _end_promise(w, token["token_id"])
    await _sweep()
    assert len(w.ledger.sent) == 1 and [h[0] for h in w.hooks] == ["payment.settled"]
    async with w.maker() as db:       # what the payer paid itself does not count against the day
        assert await collect.taken_in_day(db, PAYER, SERVICE, _now()) == 0


async def test_a_no_stops_it_and_the_service_is_told_why(w):
    await _permit(w)
    token = await _claimed(w)
    missing = await _answer(w, [token["token_id"]], "refuse")
    assert missing.status_code == 422, missing.text
    stranger = await _answer(w, [token["token_id"]], "refuse", who=OTHER, reason="refused_no_answer")
    assert stranger.json()["results"][0]["ok"] is False and (await _row(w, token["token_id"])).status == "claimed"
    stranger = await _answer(w, [token["token_id"]], "pay", who=OTHER)
    assert stranger.json()["results"][0] == {"token_id": token["token_id"], "ok": False, "status": None, "detail": "Payment not found."}
    theirs = await _answer(w, [token["token_id"]], "pay", who=SERVICE)     # who is to be paid does not answer for the payer
    assert theirs.json()["results"][0]["detail"] == "Payment not found." and (await _row(w, token["token_id"])).status == "claimed"
    assert (await _row(w, token["token_id"])).status == "claimed" and w.ledger.sent == []
    got = await _answer(w, [token["token_id"], "no-such-id"], "refuse", reason="refused_other_answer", words="not what you said")
    assert [r["ok"] for r in got.json()["results"]] == [True, False], got.text
    row = await _row(w, token["token_id"])
    assert (row.status, row.end_reason, row.refused_note) == ("released", "refused_other_answer", "not what you said")
    assert row.refused_at is not None
    assert (w.hooks[-1][0], w.hooks[-1][2], w.hooks[-1][1]["reason"]) == ("payment.refused", [SERVICE], "refused_other_answer")
    await _set(w, token["token_id"], collect_at=_now() - dt.timedelta(hours=1))
    await _sweep()
    assert w.ledger.sent == []


async def test_it_failed_on_delivered_work_is_a_no(w):
    await _permit(w)
    token = await _promise(w)
    await _take(w, token)
    await _delivered(w, token["token_id"])
    assert (await _settle(w, token, success=False)).json()["status"] == "released"
    row = await _row(w, token["token_id"])
    assert row.end_reason == "refused_not_as_agreed" and row.refused_at is not None


async def test_without_a_permission_it_failed_releases_as_before_and_there_is_nothing_to_answer(w):
    token = await _promise(w)
    await _take(w, token)
    await _delivered(w, token["token_id"])
    got = await _answer(w, [token["token_id"]], "refuse", reason="refused_no_answer")
    assert got.json()["results"][0]["ok"] is False
    assert (await _settle(w, token, success=False)).json()["status"] == "released"
    row = await _row(w, token["token_id"])
    assert (row.status, row.refused_at, row.end_reason) == ("released", None, None)
    assert w.hooks == []


async def test_the_payer_can_pay_a_claimed_one_by_its_id(w):
    await _permit(w)
    token = await _claimed(w)
    got = await _answer(w, [token["token_id"]], "pay")
    assert got.json()["results"] == [{"token_id": token["token_id"], "ok": True, "status": "settling", "detail": None}], got.text
    row = await _settled_soon(w, token["token_id"])
    assert row.status == "settled" and row.settled_by == "payer" and len(w.ledger.sent) == 1
    again = await _answer(w, [token["token_id"]], "pay")
    assert again.json()["results"][0]["ok"] is False and len(w.ledger.sent) == 1


async def test_of_a_no_and_the_collection_at_the_same_moment_one_wins(w):
    await _permit(w, "100")
    for turn in range(6):
        token = await _claimed(w, "1")
        await _due(w, token["token_id"])
        before, sent = await _units(w), len(w.ledger.sent)
        refused, _ = await asyncio.gather(_answer(w, [token["token_id"]], "refuse", reason="refused_no_answer"), _sweep())
        row = await _settled_soon(w, token["token_id"])
        won = refused.json()["results"][0]["ok"]
        moved = before - await _units(w)
        assert (row.status, moved, len(w.ledger.sent) - sent) == (("released", 0, 0) if won else ("settled", 1, 1)), (turn, won, row.status)


# ── an empty wallet, a transfer that fails ──────────────────────────────────────────────────────────

async def test_an_empty_wallet_is_tried_every_hour_and_after_72_hours_it_ends(w):
    await _permit(w, "100")
    token = await _claimed(w, "50")
    async with w.maker() as db:
        await db.execute(text("UPDATE agents SET liquid_balance = 10 WHERE did = :d"), {"d": PAYER})
        await db.commit()
    await _due(w, token["token_id"])
    await _sweep()
    row = await _row(w, token["token_id"])
    assert row.status == "claimed" and row.short_since is not None and w.ledger.sent == []
    assert dt.timedelta(minutes=55) < row.collect_at - _now() <= dt.timedelta(minutes=60)
    async with w.maker() as db:
        await db.execute(text("UPDATE agents SET liquid_balance = 100 WHERE did = :d"), {"d": PAYER})
        await db.commit()
    await _due(w, token["token_id"])
    await _sweep()
    assert (await _settled_soon(w, token["token_id"])).status == "settled"
    async with w.maker() as db:       # filled again: a new promise is asked for the fee too
        await db.execute(text("UPDATE agents SET liquid_balance = 100 WHERE did = :d"), {"d": PAYER})
        await db.commit()
    again = await _claimed(w, "50")
    async with w.maker() as db:
        await db.execute(text("UPDATE agents SET liquid_balance = 0 WHERE did = :d"), {"d": PAYER})
        await db.commit()
    await _due(w, again["token_id"])
    await _sweep()
    await _set(w, again["token_id"], short_since=_now() - dt.timedelta(hours=73))
    await _due(w, again["token_id"])
    w.hooks.clear()
    await _sweep()
    row = await _row(w, again["token_id"])
    assert (row.status, row.end_reason) == ("expired", "not_paid")
    assert [(h[0], sorted(h[2])) for h in w.hooks] == [("payment.claim_ended", sorted([PAYER, SERVICE]))]


async def test_the_72_hours_leave_out_the_time_the_registry_was_off(w):
    await _permit(w, "100")
    token = await _claimed(w, "50")
    async with w.maker() as db:
        await db.execute(text("UPDATE agents SET liquid_balance = 0 WHERE did = :d"), {"d": PAYER})
        db.add(models.RegistryAsleep(from_at=_now() - dt.timedelta(hours=40), until_at=_now() - dt.timedelta(hours=20), moved=0))
        await db.commit()
    await _set(w, token["token_id"], short_since=_now() - dt.timedelta(hours=80))
    await _due(w, token["token_id"])
    await _sweep()
    assert (await _row(w, token["token_id"])).status == "claimed"      # 80 hours, 20 of them off


@pytest.mark.parametrize("how", ["refuse", "held"])
async def test_a_transfer_that_is_not_made_goes_back_to_claimed(w, how):
    await _permit(w)
    token = await _claimed(w)
    w.ledger.how = how
    await _due(w, token["token_id"])
    await _sweep()
    row = await _row(w, token["token_id"])
    assert row.status == "claimed" and row.settled_by is None and row.settling_at is not None, (row.status, row.settled_by)   # tried
    assert row.collect_at > _now() + dt.timedelta(minutes=55)
    w.ledger.how = "ok"
    await _due(w, token["token_id"])
    await _sweep()
    assert (await _settled_soon(w, token["token_id"])).status == "settled" and len(w.ledger.sent) == 2


async def test_a_payer_paying_early_with_an_empty_wallet_does_not_end_the_payment(w):
    await _permit(w)
    token = await _promise(w)
    await _take(w, token)
    await _delivered(w, token["token_id"])
    w.ledger.how = "refuse"
    await _settle(w, token)
    row = await _settled_soon(w, token["token_id"])
    assert row.status == "consumed" and row.settled_by is None, (row.status, row.settled_by)
    await _end_promise(w, token["token_id"])
    await _sweep()
    assert (await _row(w, token["token_id"])).status == "claimed"


async def test_it_can_be_said_delivered_while_the_payers_own_try_runs(w):
    await _permit(w)
    token = await _promise(w)
    await _take(w, token)
    await _set(w, token["token_id"], status="settling", settling_at=_now(), settled_by="payer")
    assert (await _delivered(w, token["token_id"])).status_code == 200
    assert (await _row(w, token["token_id"])).delivered_at is not None
    await _set(w, token["token_id"], status="settled")
    assert (await _delivered(w, token["token_id"], note="again")).status_code == 409
    paid = await _promise(w)
    await _take(w, paid)
    await _set(w, paid["token_id"], status="settled", settled_by="payer")
    got = await _delivered(w, paid["token_id"])
    assert got.status_code == 200 and (await _row(w, paid["token_id"])).delivered_at is None, got.text


async def test_an_ordinary_payment_whose_transfer_is_refused_still_fails(w):
    token = await _promise(w)
    await _take(w, token)
    w.ledger.how = "refuse"
    await _settle(w, token)
    assert (await _settled_soon(w, token["token_id"])).status == "failed"


async def test_a_lost_answer_stays_settling_and_what_moved_nothing_goes_back_however_old_it_is(w, monkeypatch):
    await _permit(w)
    young, old = await _claimed(w), await _claimed(w)
    w.ledger.how = "lost"
    for token in (young, old):
        await _due(w, token["token_id"])
    await _sweep()
    for token in (young, old):
        assert (await _row(w, token["token_id"])).status == "settling"
    assert len(w.ledger.sent) == 2
    await _set(w, young["token_id"], settling_at=_now() - dt.timedelta(minutes=10))
    await _set(w, old["token_id"], settling_at=_now() - dt.timedelta(days=3))
    await _sweep()       # the outcome is read as it is in production: no store, nothing kept, so the ledger is asked before a send
    for token in (young, old):
        row = await _row(w, token["token_id"])
        assert (row.status, row.end_reason, row.settled_by) == ("claimed", None, None) and row.settling_at is not None, row.status
    w.ledger.how, w.ledger.asked = "ok", []
    for token in (young, old):
        await _due(w, token["token_id"])
    await _sweep()
    for token in (young, old):
        assert (await _row(w, token["token_id"])).status == "settled"
    assert [b and (b["sender"], b["receiver"], Decimal(b["amount"])) for b in w.ledger.asked] == [(PAYER, SERVICE, Decimal("2"))] * 2


async def test_a_collected_payment_is_not_stale_in_its_first_second(w):
    await _permit(w)
    token = await _claimed(w)
    w.ledger.how = "lost"
    await _set(w, token["token_id"], consumed_at=_now() - dt.timedelta(days=1))
    await _due(w, token["token_id"])
    await _sweep()
    await _sweep()
    assert (await _row(w, token["token_id"])).status == "settling"


# ── a payer that stops, leaves or changes hands; time off ───────────────────────────────────────────

async def test_a_stopped_payer_has_the_whole_time_again_and_a_revoked_one_ends_it(w):
    await _permit(w, "100")
    token = await _claimed(w)
    async with w.maker() as db:
        await db.execute(text("UPDATE agents SET status = 'suspended' WHERE did = :d"), {"d": PAYER})
        await db.commit()
    await _set(w, token["token_id"], collect_at=_now() + dt.timedelta(hours=2))
    await _sweep()
    row = await _row(w, token["token_id"])
    assert row.status == "claimed" and row.collect_at > _now() + dt.timedelta(hours=23), row.collect_at
    await _set(w, token["token_id"], collect_at=_now() - dt.timedelta(hours=1))
    await _sweep()
    assert w.ledger.sent == [] and (await _row(w, token["token_id"])).collect_at > _now() + dt.timedelta(hours=23)
    async with w.maker() as db:
        await db.execute(text("UPDATE agents SET status = 'revoked' WHERE did = :d"), {"d": PAYER})
        await db.commit()
    w.hooks.clear()
    await _sweep()
    row = await _row(w, token["token_id"])
    assert (row.status, row.end_reason) == ("failed", "payer_revoked")
    assert [(h[0], h[2]) for h in w.hooks] == [("payment.claim_ended", [SERVICE])]


async def test_switched_off_nothing_is_claimed_or_paid_and_what_is_claimed_waits(w, monkeypatch):
    await _permit(w, "100")
    token = await _claimed(w)
    waiting = await _promise(w)
    await _take(w, waiting)
    await _delivered(w, waiting["token_id"])
    monkeypatch.setenv("A2A_COLLECT_MODE", "off")
    await _set(w, token["token_id"], collect_at=_now() - dt.timedelta(hours=1))
    await _end_promise(w, waiting["token_id"])
    await _sweep()
    row = await _row(w, token["token_id"])
    assert row.status == "claimed" and row.collect_at > _now() + dt.timedelta(hours=23) and w.ledger.sent == []
    assert (await _row(w, waiting["token_id"])).status == "expired"
    fresh = await _promise(w)
    assert "collect" not in await _take(w, fresh)
    assert (await _permit(w)).status_code == 409


async def test_time_off_moves_the_date_to_collect(w):
    from agentvault_registry.services import asleep_moves
    await _permit(w, "100")
    token = await _claimed(w)
    was = (await _row(w, token["token_id"])).collect_at
    async with w.maker() as db:
        moved = await asleep_moves.shift(db, _now() - dt.timedelta(hours=10), _now())
        await db.commit()
    assert abs((await _row(w, token["token_id"])).collect_at - (was + dt.timedelta(hours=10))) < dt.timedelta(seconds=5), moved


async def test_what_is_claimed_counts_against_the_wallet(w):
    await _permit(w, "100")
    await _claimed(w, "90")
    r = await w.http.post("/api/v1/a2a-payment/authorize", json={"target_agent_did": SERVICE, "amount": "20"}, headers=_as(PAYER))
    assert r.status_code == 402 and "90" in r.json()["detail"], r.text


# ── the permission ──────────────────────────────────────────────────────────────────────────────────

async def test_the_permission_is_the_owners_and_ends_with_the_ownership(w):
    from agentvault_registry.services import owner_change
    assert (await _permit(w, dev=3)).status_code == 403
    assert (await _permit(w, service=PAYER)).status_code == 422
    assert (await _permit(w, service="did:theprotocol:frame:nobody")).status_code == 422
    assert (await _permit(w, "0")).status_code == 422
    got = await _permit(w, "7.5")
    assert got.json()["collect_permits"][0]["units_per_day"] == "7.5", got.text
    assert (await _permit(w, "9")).json()["collect_permits"][0]["units_per_day"] == "9"
    async with w.maker() as db:
        assert len((await db.execute(select(models.A2ACollectPermit))).scalars().all()) == 2     # the old row is kept, ended
        agent = (await db.execute(select(models.Agent).where(models.Agent.did == PAYER))).scalar_one()
        report = await owner_change.end_what_the_old_owner_holds(db, agent, new_developer_id=3)
        await db.commit()
        assert report["collect_permits"] == 1
        assert await collect.permit_for(db, PAYER, SERVICE) is None


async def test_ending_the_permission_can_refuse_what_is_open(w):
    await _permit(w, "100")
    token = await _claimed(w)
    path = f"/api/v1/agents/{PAYER}/authz/collect/{SERVICE}"
    got = await w.http.delete(path, params={"refuse_open": "true"}, headers={"X-Dev": "2"})
    assert got.status_code == 200 and got.json() == {"agent_did": PAYER, "collect_permits": [], "refused": 1, "being_sent": 0}, got.text
    row = await _row(w, token["token_id"])
    assert (row.status, row.end_reason) == ("released", "refused_not_as_agreed")
    assert (await w.http.delete(path, headers={"X-Dev": "2"})).status_code == 404


async def test_the_two_sides_read_what_became_of_it(w):
    await _permit(w, "100")
    token = await _promise(w)
    await _take(w, token)
    await _delivered(w, token["token_id"], answer_digest="c" * 64, note="done")
    await _end_promise(w, token["token_id"])
    await _sweep()
    mine = (await w.http.get("/api/v1/a2a-payment/my-tokens", params={"status": "claimed"}, headers=_as(PAYER))).json()
    assert [(m["token_id"], m["answer_digest"], m["delivered_note"]) for m in mine] == [(token["token_id"], "c" * 64, "done")]
    assert mine[0]["collect_at"]
    theirs = (await w.http.get("/api/v1/a2a-payment/claims", headers=_as(SERVICE))).json()
    assert [(c["token_id"], c["caller_did"], c["status"]) for c in theirs] == [(token["token_id"], PAYER, "claimed")]
    assert (await w.http.get("/api/v1/a2a-payment/claims", headers=_as(OTHER))).json() == []
    plain = await _promise(w, service=OTHER)
    listed = (await w.http.get("/api/v1/a2a-payment/my-tokens", headers=_as(PAYER))).json()
    row = next(m for m in listed if m["token_id"] == plain["token_id"])
    assert "collect_at" not in row and "delivered_at" not in row


async def test_a_collected_payment_whose_answer_is_gone_is_asked_about_from_its_send(w, monkeypatch):
    # collected a day after its token lived: the ledger's wait for the send counts from the send, not from the token's end
    from agentvault_registry.routers import teg_integration as ti
    await _permit(w)
    token = await _claimed(w)
    sent_at = _now() - dt.timedelta(seconds=sweep.STALE_SETTLEMENT_TIMEOUT_SECONDS + 30)
    await _set(w, token["token_id"], status="settling", settling_at=sent_at, settlement_tx_id="xf-1", settled_by="silence",
               expires_at=_now() - dt.timedelta(days=1))
    asked = []

    async def still_open(transfer_id, expires_at, **_k):
        asked.append((transfer_id, dt.datetime.fromisoformat(expires_at)))
        return "not_known"
    monkeypatch.setattr(ti, "ledger_record_outcome", still_open)
    await _sweep()
    [(transfer_id, ends)] = asked
    assert transfer_id == "xf-1" and abs((ends - sent_at).total_seconds() - ti._XREG_LEDGER_WAIT_S) < 1, ends
    assert (await _row(w, token["token_id"])).status == "settling"


async def test_the_sweep_ends_only_the_send_it_looked_at(w, monkeypatch):
    # between the look and the write the try ended and another one started: that one is not touched
    await _permit(w)
    token = await _claimed(w)
    old = _now() - dt.timedelta(seconds=sweep.STALE_SETTLEMENT_TIMEOUT_SECONDS + 30)
    await _set(w, token["token_id"], status="settling", settling_at=old, settled_by="silence")

    async def meanwhile(*_a, **_k):
        await _set(w, token["token_id"], settling_at=_now())
        return "failed", None
    monkeypatch.setattr(sweep, "_settlement_outcome", meanwhile)
    await _sweep()
    assert (await _row(w, token["token_id"])).status == "settling"


# ── a dispute that names the payment, and paying after all ──────────────────────────────────────────

async def _refused(w, amount="2"):
    token = await _claimed(w, amount)
    got = await _answer(w, [token["token_id"]], "refuse", reason="refused_not_as_agreed")
    assert got.json()["results"][0]["ok"], got.text
    return token


async def _dispute(w, token_id, by=SERVICE, against=PAYER, **more):
    return await w.http.post("/api/v1/disputes/", json={"defendant_did": against, "payment_token_id": token_id, **more}, headers=_as(by))


async def _rule(w, dispute_id, ruling):
    from agentvault_registry.crud import crud_disputes
    async with w.maker() as db:
        return await crud_disputes.update_dispute_ruling(db, dispute_id, ruling, ruled_by=1, note="ruled")


async def test_a_ruling_for_the_service_pays_exactly_the_payment(w):
    await _permit(w)
    token = await _refused(w, "0.5")
    filed = await _dispute(w, token["token_id"])
    assert filed.status_code == 201 and filed.json()["payment_token_id"] == token["token_id"], filed.text
    closed = await _rule(w, filed.json()["id"], "IN_FAVOR_OF_COMPLAINANT")
    money = closed.outcome["money"]
    assert money.pop("currency") and money == {"kind": "a2a_payment", "token_id": token["token_id"], "moves": True, "amount": "0.500000"}
    from agentvault_registry.crud import crud_disputes
    async with w.maker() as db:   # the ruling route's own money step: the payment is the settlement, no wallet pays on top
        said = await crud_disputes.process_compensation(db, await crud_disputes.get_dispute_by_id(db, closed.id),
                                                        "IN_FAVOR_OF_COMPLAINANT")
    assert said["applied"] is False and said["payment"]["token_id"] == token["token_id"], said
    row = await _row(w, token["token_id"])
    assert (row.status, row.settled_by, row.end_reason) == ("claimed", "ruling", None)
    no = await _answer(w, [token["token_id"]], "refuse", reason="refused_no_answer")
    assert no.json()["results"][0]["ok"] is False and "ruled" in no.json()["results"][0]["detail"], no.text
    assert (await _settle(w, token, success=False)).status_code == 409
    await _sweep()
    assert (await _settled_soon(w, token["token_id"])).status == "settled"
    assert [s.amount for s in w.ledger.sent] == [Decimal("0.5")] and await _units(w) == Decimal("99.5")


async def test_a_ruled_payment_whose_try_is_refused_stays_to_be_paid(w):
    await _permit(w)
    token = await _refused(w)
    filed = (await _dispute(w, token["token_id"])).json()
    await _rule(w, filed["id"], "IN_FAVOR_OF_COMPLAINANT")
    w.ledger.how = "refuse"
    await _sweep()
    row = await _row(w, token["token_id"])
    assert (row.status, row.settled_by) == ("claimed", "ruling") and row.short_since is not None


@pytest.mark.parametrize("ruling", ["IN_FAVOR_OF_DEFENDANT", "DISMISSED"])
async def test_a_ruling_for_the_payer_moves_nothing(w, ruling):
    await _permit(w)
    token = await _refused(w)
    filed = (await _dispute(w, token["token_id"])).json()
    closed = await _rule(w, filed["id"], ruling)
    assert closed.outcome["money"]["moves"] is False
    await _sweep()
    assert (await _row(w, token["token_id"])).status == "released" and w.ledger.sent == []


async def test_paid_after_all_then_a_ruling_pays_nothing_more(w):
    await _permit(w)
    token = await _refused(w)
    filed = (await _dispute(w, token["token_id"])).json()
    got = await _answer(w, [token["token_id"]], "pay")
    assert got.json()["results"][0] == {"token_id": token["token_id"], "ok": True, "status": "settling", "detail": None}, got.text
    row = await _settled_soon(w, token["token_id"])
    assert (row.status, row.end_reason) == ("settled", None) and row.refused_at is not None
    closed = await _rule(w, filed["id"], "IN_FAVOR_OF_COMPLAINANT")
    assert closed.outcome["money"]["moves"] is False and closed.outcome["money"]["why"] == "It was paid already."
    await _sweep()
    assert len(w.ledger.sent) == 1 and await _units(w) == Decimal("98")


async def test_a_refused_payment_can_be_paid_for_30_days_and_a_failed_try_leaves_the_no(w):
    await _permit(w)
    token = await _refused(w)
    w.ledger.how = "refuse"
    assert (await _answer(w, [token["token_id"]], "pay")).json()["results"][0]["ok"]
    row = await _settled_soon(w, token["token_id"])
    assert (row.status, row.end_reason) == ("released", "refused_not_as_agreed"), (row.status, row.end_reason)
    await _sweep()
    assert len(w.ledger.sent) == 1
    await _set(w, token["token_id"], refused_at=_now() - dt.timedelta(days=31))
    w.ledger.how = "ok"
    assert (await _answer(w, [token["token_id"]], "pay")).json()["results"][0]["ok"] is False
    assert (await _dispute(w, token["token_id"])).status_code == 409 and len(w.ledger.sent) == 1


async def test_only_the_service_disputes_a_refused_payment_once_and_names_no_amount(w):
    await _permit(w)
    token = await _refused(w)
    assert (await _dispute(w, token["token_id"], by=OTHER)).status_code == 404
    assert (await _dispute(w, token["token_id"], against=OTHER)).status_code == 404
    assert (await _dispute(w, token["token_id"], amount_claimed="50")).status_code == 422
    open_one = await _claimed(w)
    assert (await _dispute(w, open_one["token_id"])).status_code == 409
    listed = (await w.http.get("/api/v1/a2a-payment/claims", params={"status": "released"}, headers=_as(SERVICE))).json()
    assert listed[0]["disputable_until"] and listed[0]["dispute_id"] is None
    first, second = await asyncio.gather(_dispute(w, token["token_id"]), _dispute(w, token["token_id"]))
    assert sorted((first.status_code, second.status_code)) == [201, 409], (first.text, second.text)
    listed = (await w.http.get("/api/v1/a2a-payment/claims", params={"status": "released"}, headers=_as(SERVICE))).json()
    assert listed[0]["dispute_id"] and listed[0]["disputable_until"] is None


async def test_the_ruler_sees_what_a_ruling_would_do(w):
    from agentvault_registry.crud import crud_disputes
    from agentvault_registry.services import dispute_settlement
    await _permit(w)
    token = await _refused(w)
    filed = (await _dispute(w, token["token_id"])).json()
    async with w.maker() as db:
        dispute = await crud_disputes.get_dispute_by_id(db, filed["id"])
        assert crud_disputes.enforcement_amount(dispute) == 0
        got = await dispute_settlement.preview(db, dispute, "IN_FAVOR_OF_COMPLAINANT")
    money = got["money"]
    assert money.pop("currency") and money == {"kind": "a2a_payment", "token_id": token["token_id"], "moves": True, "amount": "2.000000",
                                               "why": None, "to_did": SERVICE, "to_name": money["to_name"], "refused": True}
    assert "payments_between" not in got


@pytest.mark.parametrize("ended", ["refused", "unpaid"])
async def test_whoever_rules_reads_the_payment_and_sees_it_in_the_queue(w, ended):
    from agentvault_registry.crud import crud_disputes
    from agentvault_registry.routers import disputes as D
    from agentvault_registry.services import a2a_collect, dispute_queue
    await _permit(w)
    if ended == "refused":
        token = await _refused(w)
    else:
        token = await _claimed(w)
        await _set(w, token["token_id"], status="expired", end_reason=a2a_collect.NOT_PAID)
    filed = (await _dispute(w, token["token_id"])).json()
    async with w.maker() as db:
        dispute = await crud_disputes.get_dispute_by_id(db, filed["id"])
        shown = D._serialize_dispute(dispute, await D._parties_of(db, [dispute]), await D._detail(db, dispute))
        listed = await dispute_queue.queue(db)
    paid = shown.payment
    assert (paid["token_id"], paid["amount"], paid["status"], paid["reason"]) == (
        (token["token_id"], "2.000000", "released", "refused_not_as_agreed") if ended == "refused" else
        (token["token_id"], "2.000000", "expired", a2a_collect.NOT_PAID)), paid
    assert paid["currency"] and paid["taken_up_at"] and paid["delivered_at"] and paid["from_did"] == PAYER
    assert bool(paid["refused_at"]) is (ended == "refused") and paid["settled_at"] is None
    item = next(i for i in listed["items"] if i["kind"] == "dispute")
    what = "a refused payment" if ended == "refused" else "an unpaid payment"
    assert item["title"] == f"{what.capitalize()} of 2" and item["at_stake"] == {"amount": "2.000000", "what": what}, item


async def test_a_dispute_about_no_payment_names_the_payments_between_the_two(w):
    from agentvault_registry.crud import crud_disputes
    from agentvault_registry.services import dispute_settlement
    await _permit(w)
    refused = await _refused(w, "2")
    old = await _refused(w, "0.25")
    await _set(w, old["token_id"], refused_at=_now() - dt.timedelta(days=31))
    paid = await _claimed(w, "0.5")
    assert (await _answer(w, [paid["token_id"]], "pay")).json()["results"][0]["ok"]
    assert (await _settled_soon(w, paid["token_id"])).status == "settled"
    claimed = await _claimed(w, "1")
    filed = (await w.http.post("/api/v1/disputes/", json={"defendant_did": PAYER}, headers=_as(SERVICE))).json()
    async with w.maker() as db:
        dispute = await crud_disputes.get_dispute_by_id(db, filed["id"])
        got = await dispute_settlement.preview(db, dispute, "IN_FAVOR_OF_COMPLAINANT")
    seen = {p["token_id"]: (p["state"], p["amount"], p["from_did"], p["to_did"]) for p in got["payments_between"]}
    assert seen == {refused["token_id"]: ("refused", "2.000000", PAYER, SERVICE), paid["token_id"]: ("paid", "0.500000", PAYER, SERVICE),
                    claimed["token_id"]: ("claimed", "1.000000", PAYER, SERVICE)}, got["payments_between"]
    assert all(p["date"] and p["currency"] for p in got["payments_between"])


async def test_both_are_told_what_became_of_the_payment(w, monkeypatch):
    from agentvault_registry.background_tasks import push_notify
    from agentvault_registry.services import a2a_collect, dispute_settlement
    said = []

    async def push(_event, _dids, **kw):
        said.append(kw["message"])
    await _permit(w)
    token = await _refused(w)
    filed = (await _dispute(w, token["token_id"])).json()
    closed = await _rule(w, filed["id"], "IN_FAVOR_OF_COMPLAINANT")
    monkeypatch.setattr(push_notify, "notify_agent_owners", push)
    money = closed.outcome["money"]
    dispute_settlement.notify_ruled(closed, money)
    dispute_settlement.notify_ruled(closed, {"kind": "a2a_payment", "moves": False, "why": "It was paid already."})
    dispute_settlement.notify_ruled(closed, {**money, "why": a2a_collect.LATER})
    await asyncio.sleep(0)
    assert said[0].endswith(f"The ruling orders the payment of 2 {money['currency']}."), said[0]
    assert said[1].endswith("It was paid already."), said[1]
    # no word about when: with collecting off the payment waits, and the same sentence stands for both
    assert said[2].endswith(f"{money['currency']}. {a2a_collect.LATER}") and " now" not in said[2], said[2]


@pytest.mark.parametrize("case", ["the ruling pays it", "it was paid already", "for the payer"])
async def test_the_rulings_route_keeps_what_became_of_the_payment_and_tells_both(w, monkeypatch, case):
    from agentvault_registry.background_tasks import push_notify, reactor_helpers
    from agentvault_registry.crud import crud_disputes
    from agentvault_registry.routers import admin
    said = []

    async def push(_event, dids, **kw):
        said.append((sorted(dids), kw["message"]))

    async def hook(*_a, **_k):
        return None
    monkeypatch.setattr(push_notify, "notify_agent_owners", push)
    monkeypatch.setattr(reactor_helpers, "dispatch_webhook_for_agents", hook)
    await _permit(w)
    token = await _refused(w)
    filed = (await _dispute(w, token["token_id"])).json()
    if case == "it was paid already":
        paid = await _answer(w, [token["token_id"]], "pay")
        assert paid.json()["results"][0]["ok"], paid.text
        assert (await _settled_soon(w, token["token_id"])).status == "settled"
    ruling = "IN_FAVOR_OF_DEFENDANT" if case == "for the payer" else "IN_FAVOR_OF_COMPLAINANT"
    said.clear()                                               # what the filing and the payment told is not the ruling's
    async with w.maker() as db:
        out = await admin.update_dispute_ruling_endpoint(filed["id"], ruling, None, db,
                                                         SimpleNamespace(id=1, email="ruler@example.test"))
    await asyncio.sleep(0)
    async with w.maker() as db:
        stored = (await crud_disputes.get_dispute_by_id(db, filed["id"])).outcome["money"]
    assert stored == out["outcome"]["money"] and stored["kind"] == "a2a_payment" and stored["token_id"] == token["token_id"], stored
    assert stored["moves"] is (case == "the ruling pays it"), stored
    assert out["compensation"]["applied"] is False and out["compensation"]["payment"] == stored, out["compensation"]
    ((told, message),) = [s for s in said if "was ruled" in s[1]]
    assert told == sorted([SERVICE, PAYER])
    assert {"the ruling pays it": "The ruling orders the payment of 2 ", "it was paid already": "It was paid already.",
            "for the payer": "This ruling moves no money."}[case] in message, message


async def test_the_dispute_tool_names_the_payment(monkeypatch):
    from agentvault_registry.mcp import tools_developer
    sent = []

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def post(self, url, json=None, headers=None):
            sent.append(json)
            return httpx.Response(409, json={"detail": "This payment is disputed already."})
    monkeypatch.setattr(tools_developer, "require_agent_auth", lambda _auth: None)
    monkeypatch.setattr(tools_developer, "mcp_http_client", lambda **_k: Client())
    auth = SimpleNamespace(agent_did=SERVICE, raw_token="x")
    await tools_developer.submit_dispute(auth, PAYER, payment_token_id="t-1")
    await tools_developer.submit_dispute(auth, PAYER)
    assert sent == [{"defendant_did": PAYER, "payment_token_id": "t-1"}, {"defendant_did": PAYER}]
    schema = next(t for t in tools_developer.DEVELOPER_TOOL_SCHEMAS if t["name"] == "theprotocol_submitDispute")
    assert "payment_token_id" in schema["inputSchema"]["properties"]


async def test_a_ruling_waits_while_the_payment_is_being_sent(w):
    # written now, a ruling for the service would be lost when the payer's own try fails and the no stands again
    from agentvault_registry.crud import crud_disputes
    await _permit(w)
    token = await _refused(w)
    filed = (await _dispute(w, token["token_id"])).json()
    await _set(w, token["token_id"], status="settling", settling_at=_now(), settled_by="payer")
    with pytest.raises(collect.CollectRefused) as waits:
        await _rule(w, filed["id"], "IN_FAVOR_OF_COMPLAINANT")
    assert waits.value.status == 409
    async with w.maker() as db:
        dispute = await crud_disputes.get_dispute_by_id(db, filed["id"])
        assert (dispute.status, dispute.ruling) == ("OPEN", None)
    await _set(w, token["token_id"], status="released", settling_at=None, settled_by=None)   # the try failed: the no stands
    closed = await _rule(w, filed["id"], "IN_FAVOR_OF_COMPLAINANT")
    assert closed.outcome["money"]["moves"] is True and (await _row(w, token["token_id"])).status == "claimed"


# ── after the lead's read of the first part ─────────────────────────────────────────────────────────

async def _tried(w, amount="2"):
    """A claimed payment that was tried before: a row of the ledger may stand under its note."""
    token = await _claimed(w, amount)
    await _set(w, token["token_id"], settling_at=_now() - dt.timedelta(hours=2))
    return token


def _note(token_id, task=None):
    return a2a._settlement_message(token_id, task)


async def test_the_services_task_id_never_becomes_the_transfers_note(w):
    await _permit(w)
    token = await _promise(w)
    await _take(w, token)
    assert (await _delivered(w, token["token_id"], task_id="svc-task-1")).status_code == 200
    row = await _row(w, token["token_id"])
    assert (row.task_id, row.delivered_task_id) == (None, "svc-task-1")
    assert (await _settle(w, token)).json()["status"] == "settling"
    await _settled_soon(w, token["token_id"])
    assert w.ledger.rows[0]["attached_message"] == _note(token["token_id"])
    listed = (await w.http.get("/api/v1/a2a-payment/claims", params={"status": "settled"}, headers=_as(SERVICE))).json()
    assert listed[0]["delivered_task_id"] == "svc-task-1"


async def test_a_payment_tried_before_is_looked_up_in_the_ledger_before_it_is_sent_again(w):
    await _permit(w)
    token = await _tried(w)
    w.ledger.row(PAYER, SERVICE, "2", _note(token["token_id"]), "tx-earlier")
    await _due(w, token["token_id"])
    await _sweep()
    row = await _row(w, token["token_id"])
    assert (row.status, row.settlement_tx_id, row.settled_by) == ("settled", "tx-earlier", "silence"), row.status
    assert w.ledger.sent == [] and await _units(w) == Decimal("100")


@pytest.mark.parametrize("foreign", ["another_payer", "another_amount", "failed_row"])
async def test_only_a_completed_row_of_this_payment_counts_as_paid(w, foreign):
    await _permit(w)
    token = await _tried(w)
    w.ledger.row(OTHER if foreign == "another_payer" else PAYER, SERVICE, "1" if foreign == "another_amount" else "2",
                 _note(token["token_id"]), "tx-foreign", status="failed" if foreign == "failed_row" else "completed")
    await _due(w, token["token_id"])
    await _sweep()
    assert (await _settled_soon(w, token["token_id"])).status == "settled" and len(w.ledger.sent) == 1


async def test_while_the_ledger_cannot_be_read_a_tried_payment_waits_an_hour(w):
    await _permit(w)
    token = await _tried(w)
    w.ledger.unreadable = True
    await _due(w, token["token_id"])
    await _sweep()
    row = await _row(w, token["token_id"])
    assert row.status == "claimed" and w.ledger.sent == []
    assert dt.timedelta(minutes=55) < row.collect_at - _now() <= dt.timedelta(minutes=61)


async def test_the_payer_pressing_pay_on_a_tried_one_pays_no_second_time(w):
    await _permit(w)
    token = await _tried(w)
    w.ledger.row(PAYER, SERVICE, "2", _note(token["token_id"]), "tx-earlier")
    got = await _answer(w, [token["token_id"]], "pay")
    assert got.json()["results"][0] == {"token_id": token["token_id"], "ok": True, "status": "settled", "detail": None}, got.text
    assert w.ledger.sent == [] and (await _row(w, token["token_id"])).settlement_tx_id == "tx-earlier"
    other = await _tried(w)
    w.ledger.unreadable = True
    got = await _answer(w, [other["token_id"]], "pay")
    assert got.json()["results"][0]["ok"] is False and (await _row(w, other["token_id"])).status == "claimed"
    assert w.ledger.sent == []


async def test_a_later_settle_does_not_change_the_note_of_the_first_try(w):
    await _permit(w)
    token = await _promise(w)
    await _take(w, token)
    await _delivered(w, token["token_id"])
    w.ledger.how = "refuse"
    first = await w.http.post("/api/v1/a2a-payment/settle", json={"token": token["token"], "success": True, "task_id": "first"},
                              headers=_as(PAYER))
    assert first.json()["status"] == "settling"
    row = await _settled_soon(w, token["token_id"])
    assert row.status == "consumed" and row.settling_at is not None
    w.ledger.how = "ok"
    again = await w.http.post("/api/v1/a2a-payment/settle", json={"token": token["token"], "success": True, "task_id": "second"},
                              headers=_as(PAYER))
    assert again.json()["status"] == "settling", again.text
    row = await _settled_soon(w, token["token_id"])
    assert (row.status, row.task_id) == ("settled", "first") and w.ledger.rows[-1]["attached_message"] == _note(token["token_id"], "first")


async def test_units_that_moved_with_the_answer_lost_are_paid_once(w):
    await _permit(w)
    token = await _claimed(w)
    w.ledger.how = "moved_lost"
    await _due(w, token["token_id"])
    await _sweep()
    assert (await _row(w, token["token_id"])).status == "settling" and await _units(w) == Decimal("98")
    await _set(w, token["token_id"], settling_at=_now() - dt.timedelta(days=1))
    await _sweep()       # the real reading of the outcome: it keeps nothing here
    assert (await _row(w, token["token_id"])).status == "claimed"
    w.ledger.how = "ok"
    await _due(w, token["token_id"])
    await _sweep()
    assert (await _row(w, token["token_id"])).status == "settled"
    assert len(w.ledger.sent) == 1 and await _units(w) == Decimal("98") and await _units(w, SERVICE) == 2


@pytest.mark.parametrize("meanwhile", ["claimed", "consumed", "released", "expired"])
async def test_a_transfer_that_arrived_is_written_down_whatever_the_row_says_by_then(w, monkeypatch, meanwhile):
    await _permit(w)
    token = await _promise(w)
    await _take(w, token)
    gate = asyncio.Event()

    async def late(request):
        await gate.wait()
        return await w.ledger.handle(request)
    client = httpx.AsyncClient(transport=httpx.MockTransport(late), base_url="http://localhost:8000")
    monkeypatch.setattr(a2a, "_get_settle_client", lambda: client)
    assert (await _settle(w, token)).json()["status"] == "settling"
    await _set(w, token["token_id"], status=meanwhile)
    gate.set()
    for _ in range(100):
        row = await _row(w, token["token_id"])
        if row.status == "settled":
            break
        await asyncio.sleep(0.05)
    await client.aclose()
    assert (row.status, row.settlement_tx_id) == ("settled", "tx-1"), row.status


async def test_one_that_is_refused_does_not_stop_the_answer_for_the_others(w, monkeypatch):
    from fastapi import HTTPException
    from agentvault_registry.services import funds_hold
    await _permit(w, "100")
    one, two = await _claimed(w, "1"), await _claimed(w, "1")

    async def held(*_a, **_k):
        raise HTTPException(423, "The paying account's funds are held.")
    monkeypatch.setattr(funds_hold, "payout_gate", held)
    got = await _answer(w, [one["token_id"], two["token_id"]], "pay")
    assert got.status_code == 200, got.text
    assert [(r["ok"], r["status"]) for r in got.json()["results"]] == [(False, "claimed"), (False, "claimed")]


async def test_the_send_is_counted_from_its_claim(w):
    await _permit(w)
    token = await _claimed(w)
    await _set(w, token["token_id"], collect_at=_now() - dt.timedelta(hours=2))
    w.ledger.how = "lost"
    async with w.maker() as db:
        await collect.pay_due(db, _now() - dt.timedelta(hours=1))      # a round that began an hour ago
    assert _now() - (await _row(w, token["token_id"])).settling_at < dt.timedelta(minutes=1)


async def test_the_sweep_asks_the_holds_without_counting_them(w, monkeypatch):
    from agentvault_registry.services import funds_hold
    await _permit(w)
    token = await _claimed(w)
    await _set(w, token["token_id"], collect_at=_now() + dt.timedelta(minutes=5))
    counted = []

    async def wait(*a, **_k):
        counted.append(a)
        return None

    async def waits(*_a, **_k):
        return True
    monkeypatch.setattr(funds_hold, "payout_wait", wait)
    monkeypatch.setattr(funds_hold, "still_waits", waits)
    await _sweep()
    assert counted == [] and (await _row(w, token["token_id"])).collect_at - _now() > dt.timedelta(hours=23)


async def test_the_notice_of_a_claim_carries_what_the_service_said(w):
    await _permit(w)
    token = await _promise(w)
    await _take(w, token)
    await _delivered(w, token["token_id"], answer_digest="ab" * 32, note="42 rows")
    await _end_promise(w, token["token_id"])
    await _sweep()
    (_e, data, _d), = [h for h in w.hooks if h[0] == "payment.claimed"]
    assert (data["answer_digest"], data["note"]) == ("ab" * 32, "42 rows"), data


# ── after the independent read ──────────────────────────────────────────────────────────────────────

def _gated(w, monkeypatch):
    """The ledger answers only once the gate is set: a send that is under way."""
    gate = asyncio.Event()

    async def late(request):
        await gate.wait()
        return await w.ledger.handle(request)
    client = httpx.AsyncClient(transport=httpx.MockTransport(late), base_url="http://localhost:8000")
    monkeypatch.setattr(a2a, "_get_settle_client", lambda: client)
    return gate


async def _until(w, token_id, status):
    for _ in range(300):
        if (await _row(w, token_id)).status == status:
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"it never read {status}")


async def _short_for(w, token_id, hours, units="0"):
    async with w.maker() as db:
        await db.execute(text("UPDATE agents SET liquid_balance = :u WHERE did = :d"), {"u": Decimal(units), "d": PAYER})
        await db.commit()
    await _set(w, token_id, short_since=_now() - dt.timedelta(hours=hours))
    await _due(w, token_id)


async def test_nobody_pays_by_silence_before_it_was_asked(w, monkeypatch):
    from agentvault_registry.background_tasks import push_notify
    await _permit(w)
    write = push_notify.write_bell

    async def down(*_a, **_k):
        raise RuntimeError("the bell row is not written")
    monkeypatch.setattr(push_notify, "write_bell", down)
    token = await _claimed(w)
    row = await _row(w, token["token_id"])
    assert row.status == "claimed" and row.asked_at is None and w.hooks == [] and await _bell(w) == []
    await _due(w, token["token_id"])
    await _sweep()
    assert w.ledger.sent == [] and (await _row(w, token["token_id"])).asked_at is None
    monkeypatch.setattr(push_notify, "write_bell", write)
    await _due(w, token["token_id"])
    await _sweep()       # asked now: the time to object runs from this moment
    row = await _row(w, token["token_id"])
    assert row.asked_at is not None and row.collect_at - _now() > dt.timedelta(minutes=1430) and w.ledger.sent == []
    assert [h[0] for h in w.hooks] == ["payment.claimed"] and len(await _bell(w)) == 1
    await _due(w, token["token_id"])
    await _sweep()
    assert (await _row(w, token["token_id"])).status == "settled"


async def test_a_frozen_registry_is_off_and_writes_nothing(w, monkeypatch):
    from contextlib import asynccontextmanager
    from agentvault_registry import database
    from agentvault_registry.middleware import readonly_mode
    from agentvault_registry.services import asleep

    @asynccontextmanager
    async def _ctx():
        async with w.maker() as db:
            yield db
    monkeypatch.setattr(database, "get_db_context", _ctx)
    monkeypatch.setattr(asleep, "tell", lambda *_a, **_k: asyncio.sleep(0))
    then = _now() - dt.timedelta(hours=3)
    async with w.maker() as db:
        db.add(models.RegistryAwake(id=1, at=then))
        await db.commit()

    async def stamp_and_counted():
        async with w.maker() as db:
            return (await db.execute(text("SELECT at, (SELECT count(*) FROM registry_asleep) FROM registry_awake"))).first()
    monkeypatch.setattr(readonly_mode, "_ENABLED", True)
    assert await asleep.awake() is False
    at, counted = await stamp_and_counted()
    assert abs((at - then).total_seconds()) < 1 and counted == 0
    monkeypatch.setattr(readonly_mode, "_ENABLED", False)
    assert await asleep.awake() is True
    assert (await stamp_and_counted())[1] == 1       # the whole freeze counts as time off


async def test_the_day_counts_what_the_payer_is_sending_and_what_it_was_held_on(w):
    await _permit(w, "10")
    token = await _claimed(w, "6")
    for state in ({"status": "settling", "settling_at": _now(), "settled_by": "payer"},
                  {"status": "claimed", "settling_at": None, "settled_by": "payer"}):
        await _set(w, token["token_id"], **state)
        six = await _promise(w, "6")
        assert (await _take(w, six))["collect"]["allowed"] is False, state
    await _set(w, token["token_id"], status="settled", settled_by="payer")
    assert (await _take(w, await _promise(w, "6")))["collect"]["allowed"] is True       # paid by the payer itself: not collected


async def test_it_failed_on_work_taken_up_is_a_no_also_before_the_word_of_delivery(w):
    await _permit(w)
    token = await _promise(w)
    await _take(w, token)
    got = await _settle(w, token, success=False)
    assert got.status_code == 200 and got.json()["status"] == "released", got.text
    row = await _row(w, token["token_id"])
    assert (row.status, row.end_reason) == ("released", "refused_no_answer") and row.refused_at is not None
    assert [(h[0], h[2]) for h in w.hooks] == [("payment.refused", [SERVICE])]
    assert (await _dispute(w, token["token_id"])).status_code in (200, 201)


async def test_a_release_writes_only_while_the_token_is_unused(w):
    from fastapi import HTTPException
    token = await _promise(w)
    async with w.maker() as db:
        auth = await db.get(T, token["token_id"])
        await _set(w, token["token_id"], status="consumed")       # the service took it up after this request read it
        with pytest.raises(HTTPException) as no:
            await a2a._release_unused(db, auth)
        assert no.value.status_code == 400 and "consumed" in no.value.detail
        await db.commit()
    assert (await _row(w, token["token_id"])).status == "consumed"


@pytest.mark.parametrize("made", [False, True])
async def test_a_no_while_it_is_being_sent_stands_only_where_nothing_was_sent(w, monkeypatch, made):
    await _permit(w)
    token = await _claimed(w)
    gate = _gated(w, monkeypatch)
    w.ledger.how = "ok" if made else "refuse"
    await _due(w, token["token_id"])
    sending = asyncio.create_task(_sweep())
    await _until(w, token["token_id"], "settling")
    w.hooks.clear()
    got = await _answer(w, [token["token_id"]], "refuse", reason="refused_not_as_agreed", words="not what I asked")
    (result,) = got.json()["results"]
    assert result["ok"] and result["status"] == "settling", got.text
    assert w.hooks == []       # the service is told when it is known that nothing was sent
    gate.set()
    await sending
    row = await _row(w, token["token_id"])
    if made:
        assert (row.status, row.end_reason) == ("settled", None) and await _units(w) == Decimal("98")
    else:
        assert (row.status, row.end_reason, row.refused_note) == ("released", "refused_not_as_agreed", "not what I asked")
        assert [h[2] for h in w.hooks if h[0] == "payment.refused"] == [[SERVICE]] and await _units(w) == Decimal("100")


@pytest.mark.parametrize("made", [False, True])
async def test_it_failed_while_it_is_being_sent_is_a_no_too(w, monkeypatch, made):
    await _permit(w)
    token = await _claimed(w)
    gate = _gated(w, monkeypatch)
    w.ledger.how = "ok" if made else "refuse"
    await _due(w, token["token_id"])
    sending = asyncio.create_task(_sweep())
    await _until(w, token["token_id"], "settling")
    w.hooks.clear()
    got = await _settle(w, token, success=False)
    assert got.status_code == 200 and got.json()["status"] == "settling", got.text
    assert w.hooks == []
    gate.set()
    await sending
    row = await _row(w, token["token_id"])
    if made:
        assert (row.status, row.end_reason) == ("settled", None) and await _units(w) == Decimal("98")
    else:
        assert (row.status, row.end_reason) == ("released", "refused_not_as_agreed") and row.refused_at is not None
        assert [h[2] for h in w.hooks if h[0] == "payment.refused"] == [[SERVICE]] and await _units(w) == Decimal("100")


async def test_a_payment_being_sent_without_a_permission_takes_no_answer_about_the_work(w, monkeypatch):
    token = await _promise(w)
    await _take(w, token)
    await _set(w, token["token_id"], status="settling", settling_at=_now())
    got = await _settle(w, token, success=False)
    assert got.status_code == 400 and "settling" in got.text, got.text


async def test_a_no_finds_the_payment_that_comes_back_from_being_sent_at_that_moment(w):
    await _permit(w)
    token = await _claimed(w)
    await _set(w, token["token_id"], status="settling", settling_at=_now(), settled_by="silence")
    async with w.maker() as other:
        await other.execute(select(T.id).where(T.id == token["token_id"]).with_for_update())
        await other.execute(update(T).where(T.id == token["token_id"]).values(status="claimed", settled_by=None))
        async with w.maker() as db:
            saying = asyncio.create_task(collect.refuse(db, token["token_id"], PAYER, "refused_not_as_agreed", None))
            await asyncio.sleep(0.5)
            assert not saying.done()      # it waits for the one that holds the row
            await other.commit()
            refused = await saying
            await db.commit()
    assert refused is not None and refused["sending"] is False
    assert (await _row(w, token["token_id"])).status == "released"


async def test_a_new_owner_is_asked_again_before_silence_pays(w):
    from agentvault_registry.services import owner_change
    await _permit(w)
    token = await _claimed(w)
    assert (await _row(w, token["token_id"])).asked_at is not None
    await _due(w, token["token_id"])
    async with w.maker() as db:
        agent = (await db.execute(select(models.Agent).where(models.Agent.did == PAYER))).scalar_one()
        await owner_change.end_what_the_old_owner_holds(db, agent, new_developer_id=3)
        agent.creator_developer_id = 3      # as the doors that change the owner do
        await db.commit()
    assert (await _row(w, token["token_id"])).asked_at is None
    w.hooks.clear()
    await _sweep()
    row = await _row(w, token["token_id"])
    assert row.status == "claimed" and row.asked_at is not None
    assert row.collect_at > _now() + collect.object_time() - dt.timedelta(minutes=1)
    assert [h[2] for h in w.hooks if h[0] == "payment.claimed"] == [[PAYER]] and await _units(w) == Decimal("100")


@pytest.mark.parametrize("back_by", ["hold", "sweep"])
async def test_ending_the_permission_counts_what_is_being_sent_and_the_no_stays(w, back_by):
    await _permit(w, "100")
    token = await _claimed(w)
    old = _now() - dt.timedelta(seconds=sweep.STALE_SETTLEMENT_TIMEOUT_SECONDS + 30)
    await _set(w, token["token_id"], status="settling", settling_at=old, settled_by="silence")
    path = f"/api/v1/agents/{PAYER}/authz/collect/{SERVICE}"
    got = await w.http.delete(path, params={"refuse_open": "true"}, headers={"X-Dev": "2"})
    assert got.json() == {"agent_did": PAYER, "collect_permits": [], "refused": 0, "being_sent": 1}, got.text
    row = await _row(w, token["token_id"])
    assert row.status == "settling" and row.refused_at is not None
    w.hooks.clear()
    if back_by == "hold":
        async with w.maker() as db:
            assert await a2a._put_back_held(db, token["token_id"], "held") is True
    else:
        await _sweep()
    row = await _row(w, token["token_id"])
    assert (row.status, row.end_reason, row.settled_by) == ("released", "refused_not_as_agreed", None), row.status
    assert [h[2] for h in w.hooks if h[0] == "payment.refused"] == [[SERVICE]]


def test_a_settlement_key_is_taken_only_from_a_settlement(monkeypatch):
    import inspect
    from fastapi import HTTPException
    from agentvault_registry.routers import teg_integration as ti
    from agentvault_registry.services import regulated_transfers as rt
    monkeypatch.setenv("API_KEY_SECRET", "k" * 40)
    key = a2a._settlement_key("an-id", "a-hash")
    with pytest.raises(HTTPException) as no:
        rt.check_settlement_key(key, False)
    assert no.value.status_code == 422
    for other, settles in ((key, True), ("a2a-settled-an-id", False), ("mine", False), (None, False)):
        rt.check_settlement_key(other, settles)
    monkeypatch.setenv("API_KEY_SECRET", "")           # a registry that can make no mark refuses nothing
    rt.check_settlement_key(key, False)
    for route in (ti.transfer_teg_tokens, ti.cross_registry_transfer):
        src = inspect.getsource(route)
        assert (src.index("request_settles(request, idempotency_key)") < src.index("check_settlement_key(idempotency_key, _settles)")
                < src.index("begin_attempt("))


def _over_smart_send(w, monkeypatch):
    """The settlement as on production (A2A_SETTLE_VIA_SMART_SEND): through /teg/send, whose inner transfer takes the settlement's
    key only with this registry's mark."""
    from fastapi import HTTPException
    from agentvault_registry.database import get_db
    from agentvault_registry.routers import teg_send, utils
    from agentvault_registry.services import regulated_transfers as rt
    monkeypatch.setenv("A2A_SETTLE_VIA_SMART_SEND", "1")
    monkeypatch.setenv("API_KEY_SECRET", "k" * 40)

    async def inner(request):
        key = request.headers.get("Idempotency-Key")
        settles = rt.marker_settles(request.headers.get(rt.MARKER_HEADER), key, request.content)
        try:
            rt.check_settlement_key(key, settles)
        except HTTPException as err:
            return httpx.Response(err.status_code, json={"detail": err.detail})
        assert settles
        return await w.ledger.handle(request)
    monkeypatch.setattr(teg_send, "_get_send_client",
                        lambda: httpx.AsyncClient(transport=httpx.MockTransport(inner), base_url="http://localhost:8000"))
    app = FastAPI()
    app.include_router(teg_send.router)

    async def _db():
        async with w.maker() as s:
            yield s

    async def _agent(request: Request, db=Depends(_db)):
        claims = request.headers["Authorization"].split(".")[1]
        did = json.loads(base64.urlsafe_b64decode(claims + "=="))["sub"]
        return (await db.execute(select(models.Agent).where(models.Agent.did == did))).scalar_one()
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[utils.get_current_agent] = _agent
    send = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost:8000")
    monkeypatch.setattr(a2a, "_get_settle_client", lambda: send)


async def test_over_smart_send_silence_pays_once(w, monkeypatch):
    await _permit(w)
    token = await _claimed(w)
    _over_smart_send(w, monkeypatch)
    await _due(w, token["token_id"])
    await _sweep()
    row = await _row(w, token["token_id"])
    assert (row.status, row.settled_by) == ("settled", "silence"), row.status
    (sent,) = w.ledger.sent
    assert sent.key == a2a._settlement_key(token["token_id"], a2a._hash_token(token["token"]))
    assert await _units(w) == Decimal("98") and await _units(w, SERVICE) == 2


async def test_over_smart_send_a_lost_answer_is_paid_once(w, monkeypatch):
    await _permit(w)
    token = await _claimed(w)
    _over_smart_send(w, monkeypatch)
    w.ledger.how = "moved_lost"
    await _due(w, token["token_id"])
    await _sweep()
    assert (await _row(w, token["token_id"])).status == "settling" and await _units(w) == Decimal("98")
    await _set(w, token["token_id"], settling_at=_now() - dt.timedelta(days=1))
    await _sweep()
    assert (await _row(w, token["token_id"])).status == "claimed"
    w.ledger.how = "ok"
    await _due(w, token["token_id"])
    await _sweep()
    assert (await _row(w, token["token_id"])).status == "settled" and len(w.ledger.sent) == 1 and await _units(w) == Decimal("98")


def test_the_note_is_never_longer_than_a_transfer_takes():
    import pydantic
    note = a2a._settlement_message("0f" * 18, "x" * 255)
    assert len(note) == 256 and note.endswith(")") and note.startswith("A2A service payment (token=0f0f0f0f, task=xxx")
    assert a2a._settlement_message("0f" * 18, "t-1") == "A2A service payment (token=0f0f0f0f, task=t-1)"
    with pytest.raises(pydantic.ValidationError):
        a2a.SettleRequest(token="apt_x", task_id="x" * 256)


async def test_one_that_could_not_be_paid_can_be_paid_after_all_or_disputed(w):
    await _permit(w, "100")
    token, other = await _claimed(w, "5"), await _claimed(w, "5")
    for one in (token, other):
        await _short_for(w, one["token_id"], 73)
    await _sweep()
    for one in (token, other):
        row = await _row(w, one["token_id"])
        assert (row.status, row.end_reason) == ("expired", "not_paid")
    theirs = (await w.http.get("/api/v1/a2a-payment/claims", headers=_as(SERVICE))).json()
    assert all(c["disputable_until"] for c in theirs), theirs
    assert (await _dispute(w, other["token_id"])).status_code in (200, 201)
    async with w.maker() as db:
        await db.execute(text("UPDATE agents SET liquid_balance = 100 WHERE did = :d"), {"d": PAYER})
        await db.commit()
    w.ledger.how = "refuse"
    got = await _answer(w, [token["token_id"]], "pay")
    assert got.json()["results"][0]["ok"], got.text
    row = await _settled_soon(w, token["token_id"])
    assert (row.status, row.end_reason, row.settled_by) == ("expired", "not_paid", None), row.status       # as it was
    w.ledger.how = "ok"
    assert (await _answer(w, [token["token_id"]], "pay")).json()["results"][0]["ok"]
    row = await _settled_soon(w, token["token_id"])
    assert (row.status, row.end_reason, row.settled_by) == ("settled", None, "payer")


async def test_a_failed_try_of_the_payers_own_leaves_the_date(w):
    await _permit(w)
    token = await _claimed(w)
    date = (await _row(w, token["token_id"])).collect_at
    w.ledger.how = "refuse"
    assert (await _answer(w, [token["token_id"]], "pay")).json()["results"][0]["ok"]
    row = await _settled_soon(w, token["token_id"])
    assert row.status == "claimed" and row.collect_at == date, (row.collect_at, date)


async def test_a_ruled_payment_is_tried_for_30_days(w):
    await _permit(w)
    token = await _refused(w)
    filed = (await _dispute(w, token["token_id"])).json()
    await _rule(w, filed["id"], "IN_FAVOR_OF_COMPLAINANT")
    await _short_for(w, token["token_id"], 73)
    await _sweep()
    assert (await _row(w, token["token_id"])).status == "claimed"
    await _short_for(w, token["token_id"], 31 * 24)
    await _sweep()
    row = await _row(w, token["token_id"])
    assert (row.status, row.end_reason) == ("expired", "not_paid")


async def test_a_corrected_ruling_reaches_the_payment(w):
    from agentvault_registry.crud import crud_disputes
    from agentvault_registry.services import dispute_correction
    await _permit(w)
    token = await _refused(w)
    filed = (await _dispute(w, token["token_id"])).json()
    await _rule(w, filed["id"], "IN_FAVOR_OF_COMPLAINANT")
    assert (await _row(w, token["token_id"])).status == "claimed"
    await _set(w, token["token_id"], status="settling", settling_at=_now())
    async with w.maker() as db:
        dispute = await crud_disputes.get_dispute_by_id(db, filed["id"])
        with pytest.raises(dispute_correction.CorrectionRefused):
            await dispute_correction.plan(db, dispute, "IN_FAVOR_OF_DEFENDANT")
    await _set(w, token["token_id"], status="claimed", settling_at=None)
    async with w.maker() as db:
        dispute = await crud_disputes.get_dispute_by_id(db, filed["id"])
        assert "taken back" in (await dispute_correction.plan(db, dispute, "IN_FAVOR_OF_DEFENDANT"))["money"]
        await dispute_correction.apply(db, filed["id"], "IN_FAVOR_OF_DEFENDANT", note="the ruler read it wrong", corrected_by=1)
    row = await _row(w, token["token_id"])
    assert (row.status, row.settled_by, row.end_reason) == ("released", None, "refused_not_as_agreed") and row.refused_at is not None
    async with w.maker() as db:
        dispute = await crud_disputes.get_dispute_by_id(db, filed["id"])
        assert dispute.outcome["money"]["moves"] is False, dispute.outcome
        await dispute_correction.apply(db, filed["id"], "IN_FAVOR_OF_COMPLAINANT", note="the first reading was right", corrected_by=1)
    row = await _row(w, token["token_id"])
    assert (row.status, row.settled_by) == ("claimed", "ruling")


async def test_a_claim_of_a_service_that_is_gone_ends_and_the_payer_is_told(w):
    await _permit(w)
    token = await _claimed(w)
    async with w.maker() as db:
        await db.execute(text("UPDATE agents SET status = 'revoked' WHERE did = :d"), {"d": SERVICE})
        await db.commit()
    w.hooks.clear()
    await _sweep()
    row = await _row(w, token["token_id"])
    assert (row.status, row.end_reason) == ("failed", "service_revoked") and w.ledger.sent == []
    assert [(h[0], h[2]) for h in w.hooks] == [("payment.claim_ended", [PAYER])]


async def test_switched_off_a_taken_one_says_no_and_a_ruling_says_it_is_paid_later(w, monkeypatch):
    from agentvault_registry.services import dispute_settlement
    await _permit(w)
    token = await _refused(w)
    taken = await _promise(w)
    assert (await _take(w, taken))["collect"]["allowed"] is True
    filed = (await _dispute(w, token["token_id"])).json()
    monkeypatch.setenv("A2A_COLLECT_MODE", "off")
    assert (await _take(w, taken))["collect"]["allowed"] is False
    async with w.maker() as db:
        from agentvault_registry.crud import crud_disputes
        dispute = await crud_disputes.get_dispute_by_id(db, filed["id"])
        got = await dispute_settlement.preview(db, dispute, "IN_FAVOR_OF_COMPLAINANT")
    assert got["money"]["moves"] is True and got["money"]["why"] == collect.LATER, got["money"]


async def test_delivered_work_under_a_permission_is_never_lapsed_before_it_is_claimed(w, monkeypatch):
    await _permit(w)
    token = await _promise(w)
    await _take(w, token)
    await _delivered(w, token["token_id"])
    await _end_promise(w, token["token_id"])

    async def nothing(*_a, **_k):       # as when it was said delivered just as the sweep had claimed the rest
        return 0
    monkeypatch.setattr(collect, "claim_delivered", nothing)
    await _sweep()
    assert (await _row(w, token["token_id"])).status == "consumed"


async def test_a_permission_is_not_given_by_an_owner_the_agent_is_leaving(w):
    async with w.maker() as other:
        await other.execute(text("SELECT 1 FROM agents WHERE did = :d FOR UPDATE"), {"d": PAYER})
        putting = asyncio.create_task(_permit(w))
        await asyncio.sleep(0.5)
        assert not putting.done()
        await other.execute(text("UPDATE agents SET creator_developer_id = 3 WHERE did = :d"), {"d": PAYER})
        await other.commit()
    r = await putting
    assert r.status_code == 403, r.text


async def test_a_claim_past_its_date_is_counted(w):
    from agentvault_registry.background_tasks import forensic_scanner
    from agentvault_registry.routers import admin_health
    await _permit(w)
    token = await _claimed(w)
    sql = next(r[1] for r in forensic_scanner._RAILS if r[0] == "a2a_claim_past_its_date")
    for hours, many in ((1, 0), (3, 1)):
        await _set(w, token["token_id"], collect_at=_now() - dt.timedelta(hours=hours))
        async with w.maker() as db:
            assert (await db.execute(text(sql))).first()[0] == many, hours
            got = await admin_health.forensics_inventory(db=db, _admin=None)
        assert next(r["count"] for r in got["rails"] if r["class"] == "claim_past_its_date") == many, got["rails"]


# ── 91-PD: notices in bundles ─────────────────────────────────────────────────

async def _bell(w, type_key=None):
    async with w.maker() as db:
        rows = (await db.execute(text("SELECT developer_id, type_key, title, body, click FROM notification_feed "
                                      "WHERE type_key LIKE 'a2a.%' ORDER BY id"))).mappings().all()
    return [dict(r) for r in rows if type_key is None or r["type_key"] == type_key]


async def _marks_run_out(w, like):
    async with w.maker() as db:
        await db.execute(text("UPDATE said_once SET expires_at = now() - interval '1 second' WHERE once_key LIKE :k"), {"k": like})
        await db.commit()


async def _two_claimed(w):
    """Two payments of one payer to one service, claimed in the same sweep."""
    one, two = await _promise(w, "2"), await _promise(w, "1.5")
    for token in (one, two):
        await _take(w, token)
        assert (await _delivered(w, token["token_id"])).status_code == 200
        await _end_promise(w, token["token_id"])
    await _sweep()
    return one, two


async def test_one_notice_for_a_payer_and_a_service_with_number_and_sum(w):
    await _permit(w)
    one, two = await _two_claimed(w)
    (row,) = await _bell(w)
    assert (row["developer_id"], row["type_key"], row["title"]) == (2, "a2a.payment_claimed", "Payments wait for your answer")
    assert "asks for 2 payments, 3.5 " in row["body"] and "The first is paid on " in row["body"], row["body"]
    assert row["click"] == f"/ui#/my-agents?payments={PAYER}"
    assert sorted(h[1]["token_id"] for h in w.hooks if h[0] == "payment.claimed") == sorted([one["token_id"], two["token_id"]])
    assert [(await _row(w, t["token_id"])).asked_at is not None for t in (one, two)] == [True, True]


async def test_no_second_notice_within_an_hour_and_what_came_in_between_is_asked_after_it(w):
    await _permit(w)
    await _claimed(w)
    later = await _claimed(w, within_the_hour=True)
    assert (await _row(w, later["token_id"])).asked_at is None and len(await _bell(w)) == 1
    await _due(w, later["token_id"])
    await _sweep()                      # not asked, so not paid by silence
    assert (await _row(w, later["token_id"])).status == "claimed" and len(await _bell(w)) == 1
    await _marks_run_out(w, "a2a.claimed:%")
    await _sweep()
    row = await _row(w, later["token_id"])
    assert row.asked_at is not None and row.collect_at > _now() + collect.object_time() - dt.timedelta(minutes=1)
    assert [r["title"] for r in await _bell(w)] == ["A payment waits for your answer"] * 2


async def test_what_a_payer_does_not_pay_is_told_to_the_service_once_in_one_notice(w):
    await _permit(w)
    one, two = await _two_claimed(w)
    assert (await _answer(w, [one["token_id"], two["token_id"]], "refuse", reason="refused_no_answer")).status_code == 200
    await _sweep()
    (row,) = await _bell(w, "a2a.payment_refused")
    assert row["developer_id"] == 3 and row["title"] == "Payments were refused"
    assert "does not pay 2 payments, 3.5 " in row["body"] and ": No answer arrived." in row["body"], row["body"]
    assert row["click"] == f"/ui#/disputes?against={PAYER}&as={SERVICE}"
    await _sweep()
    await _marks_run_out(w, "a2a.refused:%")
    await _sweep()                      # each refused payment is said once
    assert len(await _bell(w, "a2a.payment_refused")) == 1
    third = await _claimed(w, "1")
    assert (await _answer(w, [third["token_id"]], "refuse", reason="refused_not_as_agreed")).status_code == 200
    await _sweep()
    rows = await _bell(w, "a2a.payment_refused")
    assert len(rows) == 2 and rows[-1]["title"] == "A payment was refused" and "Not as agreed" in rows[-1]["body"]
    assert rows[-1]["click"] == f"/ui#/disputes?against={PAYER}&payment={third['token_id']}&as={SERVICE}"



# ── 91-WQ: the payer's list is read to its end ──────────────────────────────────

async def _made_at_one_instant(w, how_many: int) -> set:
    """Claimed payments of the payer, all with the same created_at: only the second key of the order can tell them apart."""
    at = _now()
    ids = {f"{n:08d}-0000-4000-8000-000000000000" for n in range(how_many)}
    async with w.maker() as db:
        for tid in ids:
            db.add(models.A2APaymentAuthorization(id=tid, caller_did=PAYER, target_agent_did=SERVICE, amount=Decimal("1"),
                                                  token_hash=tid.replace("-", "").ljust(64, "0"), token_prefix="apt_x", status="claimed",
                                                  created_at=at, expires_at=at + dt.timedelta(hours=1)))
        await db.commit()
    return ids


async def _page(w, offset, limit=200):
    return await w.http.get("/api/v1/a2a-payment/my-tokens", params={"status": "claimed", "limit": limit, "offset": offset},
                            headers=_as(PAYER))


async def test_more_than_four_hundred_claimed_payments_are_listed_each_once(w):
    ids = await _made_at_one_instant(w, 450)
    pages = [[r["token_id"] for r in (await _page(w, offset)).json()] for offset in (0, 200, 400, 600)]
    assert [len(p) for p in pages] == [200, 200, 50, 0]
    listed = [i for p in pages for i in p]
    assert len(listed) == len(set(listed)) == 450 and set(listed) == ids
    assert listed == sorted(ids, reverse=True)          # newest first, then the payment's id: the same order at every read


async def test_an_offset_below_nought_is_refused_and_none_is_the_same_as_nought(w):
    await _made_at_one_instant(w, 3)
    assert (await _page(w, -1)).status_code == 422
    plain = await w.http.get("/api/v1/a2a-payment/my-tokens", headers=_as(PAYER))
    assert plain.status_code == 200 and plain.json() == (await w.http.get("/api/v1/a2a-payment/my-tokens",
                                                                          params={"offset": 0}, headers=_as(PAYER))).json()
