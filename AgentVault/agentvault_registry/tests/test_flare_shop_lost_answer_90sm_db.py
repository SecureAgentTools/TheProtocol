"""V0691 90-SM B6: a flare purchase whose answer is lost is finished once, at its own price, and never charged twice.
The shop's route on a real database; the ledger is a script."""
from __future__ import annotations

import os
import types
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import asyncio  # noqa: E402

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models, security  # noqa: E402
from agentvault_registry.routers import flare_shop as fs  # noqa: E402
from agentvault_registry.services import forensic_readers, spend_taken  # noqa: E402

BUYER = "did:theprotocol:net.example:33333333-3333-3333-3333-333333333333"
SECOND = "did:theprotocol:net.example:44444444-4444-4444-4444-444444444444"


class Ledger:
    """What the shop sends, and what it is told: `answers` for the charges, `record` for the ledger's rows under a
    reference. The record is answered whole, as a ledger that does not know the word `booked` answers it."""

    def __init__(self):
        self.sent, self.reads, self.answers, self.record, self.delay = [], [], [], [], 0

    def client(self, *a, **k):
        ledger = self

        class _Client:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def post(self, url, json=None, headers=None, timeout=None):
                ledger.sent.append((headers["Idempotency-Key"], json["amount"]))
                answer = ledger.answers.pop(0)
                await asyncio.sleep(ledger.delay)
                if isinstance(answer, Exception):
                    raise answer
                code, body = answer
                return httpx.Response(code, json=body)
        return _Client()

    async def rows_read(self, *, attached_messages, booked=False, **k):
        self.reads.append((list(attached_messages), booked))
        if self.record is None:
            raise forensic_readers.ReadFailed("no answer")
        mark = next(m for m in attached_messages if "|" not in m)
        return ([{**row, "attached_message": mark} for row in self.record],
                {"fee_collector": "fee-account", "messages_truncated": False})


def row(tx, *, sender=BUYER, amount="500", status="completed", kind="treasury_admin_clawback"):
    return {"transaction_id": tx, "sender": sender, "receiver": "treasury", "amount": amount, "status": status, "type": kind}


OK = (200, {"transaction_id": "tx-1", "new_source_balance": "100"})
LOST = httpx.ReadTimeout("no answer")


@pytest.fixture
async def shop(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as db:
        db.add(models.Developer(id=1, name="a", email="a@example.org", hashed_password="x", handle="a", is_verified=True))
        await db.flush()
        db.add(models.Agent(did=BUYER, creator_developer_id=1, status="active", client_id="c-1",
                            hashed_client_secret="x"))
        db.add(models.Agent(did=SECOND, creator_developer_id=1, status="active", client_id="c-2",
                            hashed_client_secret="x"))
        await db.commit()
    ledger, given_back, gate = Ledger(), [], {"refuse": False}

    async def rows_read(self, **k):
        return await ledger.rows_read(**k)
    monkeypatch.setattr(forensic_readers.FrameReaders, "rows_read", rows_read)

    async def spend(*a, **k):
        if gate["refuse"]:
            raise HTTPException(403, "Agent spend policy violation: daily")
        return "taken"

    async def give_back(taken):
        given_back.append(taken)
    monkeypatch.setattr(security, "enforce_agent_spend", spend)
    monkeypatch.setattr(spend_taken, "give_back", give_back)
    monkeypatch.setattr(fs.httpx, "AsyncClient", ledger.client)
    monkeypatch.setenv("FLARE_LOCAL_PURCHASE_ENABLED", "true")
    monkeypatch.delenv("FLARE_SHOP_PRICES", raising=False)

    async def buy(buyer=BUYER, tier="sentinel"):
        async with sessions() as db:
            dev = (await db.execute(select(models.Developer).where(models.Developer.id == 1))).scalar_one()
            return await fs.purchase_flare(fs.FlarePurchaseRequest(tier=tier, buyer_agent_did=buyer), db=db,
                                           current_dev=dev)

    async def refused(code, **how):
        with pytest.raises(HTTPException) as said:
            await buy(**how)
        assert said.value.status_code == code
        return said.value.detail

    async def rows():
        async with sessions() as db:
            return [(r.status, r.teg_tx_id) for r in (await db.execute(
                select(models.FlareShopPurchase).order_by(models.FlareShopPurchase.created_at))).scalars().all()]

    async def reasons():
        async with sessions() as db:
            return [r.failure_reason for r in (await db.execute(select(models.FlareShopPurchase))).scalars().all()]

    async def age(seconds):
        async with sessions() as db:
            await db.execute(text("UPDATE flare_shop_purchases SET created_at = :t"),
                             {"t": datetime.now(timezone.utc) - timedelta(seconds=seconds)})
            await db.commit()

    async def wears(tier=None):
        async with sessions() as db:
            dev = (await db.execute(select(models.Developer).where(models.Developer.id == 1))).scalar_one()
            if tier:
                dev.flare_tier = tier
                await db.commit()
            return dev.flare_tier
    yield types.SimpleNamespace(ledger=ledger, given_back=given_back, buy=buy, refused=refused, rows=rows, age=age, reasons=reasons,
                                gate=gate, wears=wears)
    await engine.dispose()


@pytest.mark.parametrize("lost", [LOST, (502, {"detail": "bad gateway"}), (409, {"detail": "still running"})],
                         ids=["timeout", "5xx", "409"])
async def test_a_lost_answer_that_was_booked_is_finished_without_a_send(shop, monkeypatch, lost):
    shop.ledger.answers = [lost]
    assert await shop.refused(503) == fs.NO_ANSWER
    assert await shop.rows() == [("pending", None)] and shop.given_back == []
    monkeypatch.setenv("FLARE_SHOP_PRICES", '{"sentinel": "900"}')
    shop.ledger.record = [row("tx-f", status="failed"), row("tx-1", amount="500.000000000000000000")]
    out = await shop.buy()
    assert out["resumed"] is True and out["price"] == "500" and out["transaction_id"] == "tx-1"
    assert len(shop.ledger.sent) == 1 and await shop.wears() == "sentinel"
    [(asked, booked)] = shop.ledger.reads
    assert booked is True and f"ref:flareshop:{out['purchase_id']}" in asked
    assert await shop.rows() == [("completed", "tx-1")] and await shop.reasons() == [None]


async def test_a_booked_purchase_is_finished_with_its_own_payer_whoever_presses(shop):
    shop.ledger.answers = [LOST]
    await shop.refused(503)
    shop.ledger.record = [row("tx-1")]
    out = await shop.buy(buyer=SECOND)
    assert out["buyer_agent_did"] == BUYER and out["transaction_id"] == "tx-1" and out["resumed"] is True
    assert len(shop.ledger.sent) == 1 and await shop.rows() == [("completed", "tx-1")]


async def test_a_booked_purchase_is_finished_whatever_the_person_wears_by_now(shop):
    shop.ledger.answers = [LOST]
    await shop.refused(503)
    shop.ledger.record = [row("tx-1")]
    await shop.wears("founder")
    assert (await shop.buy())["transaction_id"] == "tx-1" and await shop.rows() == [("completed", "tx-1")]


@pytest.mark.parametrize("age", [0, 290])
@pytest.mark.parametrize("buyer", [BUYER, SECOND], ids=["the-same-agent", "another-agent"])
async def test_nothing_booked_a_moment_ago_waits_and_sends_nothing(shop, age, buyer):
    shop.ledger.answers = [LOST]
    await shop.refused(503)
    await shop.age(age)
    assert await shop.refused(503, buyer=buyer) == fs.NOT_ENDED
    assert len(shop.ledger.sent) == 1 and await shop.rows() == [("pending", None)] and shop.given_back == []


@pytest.mark.parametrize("record", [[], [row("tx-own", kind="transfer")], [row("tx-else", sender="did:other")],
                                    [row("tx-f", status="failed")]],
                         ids=["nothing", "the-buyers-own-payment", "from-somebody-else", "failed"])
async def test_nothing_booked_after_five_minutes_was_never_charged_and_the_press_buys_anew(shop, record):
    shop.ledger.answers, shop.ledger.record = [LOST, OK], record
    await shop.refused(503)
    await shop.age(320)
    out = await shop.buy()
    assert out["resumed"] is False and out["transaction_id"] == "tx-1"
    first, again = shop.ledger.sent
    assert first[0] != again[0], "a new purchase has its own key"
    assert await shop.rows() == [("failed", None), ("completed", "tx-1")]
    assert "never charged" in await shop.reasons()


@pytest.mark.parametrize("stops", ["a-higher-flare", "the-owners-limit", "the-full-founder-tier"])
async def test_the_new_purchase_after_a_never_charged_one_is_checked_again(shop, monkeypatch, stops):
    tier = "founder" if stops == "the-full-founder-tier" else "sentinel"
    shop.ledger.answers = [LOST]
    await shop.refused(503, tier=tier)
    await shop.age(320)
    if stops == "a-higher-flare":
        await shop.wears("founder")
    elif stops == "the-owners-limit":
        shop.gate["refuse"] = True
    else:
        async def full(db):
            return True
        monkeypatch.setattr(fs, "_founder_tier_full", full)
    await shop.refused(403 if stops == "the-owners-limit" else 409, tier=tier)
    assert len(shop.ledger.sent) == 1 and await shop.rows() == [("failed", None)]


@pytest.mark.parametrize("record", [None, [row("tx-small", amount="1")]], ids=["unreadable", "another-amount"])
@pytest.mark.parametrize("age", [0, 9000])
async def test_a_purchase_whose_record_does_not_settle_it_waits(shop, record, age):
    shop.ledger.answers = [LOST]
    await shop.refused(503)
    await shop.age(age)
    shop.ledger.record = record
    assert await shop.refused(503) == fs.NO_ANSWER
    assert len(shop.ledger.sent) == 1 and await shop.rows() == [("pending", None)]


async def test_two_presses_at_once_make_one_purchase_and_one_charge(shop):
    shop.ledger.answers, shop.ledger.delay = [OK, OK], 0.4

    async def second():
        await asyncio.sleep(0.05)
        return await shop.buy(buyer=SECOND)
    done = await asyncio.gather(shop.buy(), second(), return_exceptions=True)
    good = [r for r in done if isinstance(r, dict)]
    said = [r.detail for r in done if isinstance(r, HTTPException)]
    assert len(good) == 1 and said == [fs.NOT_ENDED], done
    assert len(shop.ledger.sent) == 1 and await shop.rows() == [("completed", "tx-1")] and await shop.wears() == "sentinel"


@pytest.mark.parametrize("answer,code", [(httpx.ConnectError("x"), 502), ((400, {"detail": "Insufficient agent balance"}), 402),
                                         ((422, {"detail": "no"}), 402), ((429, {"detail": "slow down"}), 402)],
                         ids=["never-sent", "refused", "body-refused", "limit"])
async def test_a_send_that_took_nothing_is_failed_and_says_so(shop, answer, code):
    shop.ledger.answers = [answer]
    said = await shop.refused(code)
    assert said != fs.NO_ANSWER
    assert await shop.rows() == [("failed", None)] and shop.given_back == ["taken"]


async def test_a_send_the_unavailable_ledger_refused_is_failed(shop):
    shop.ledger.answers = [(503, {"detail": "ledger_unavailable: Nothing was moved.", "code": "ledger_unavailable"})]
    assert await shop.refused(503) != fs.NO_ANSWER
    assert await shop.rows() == [("failed", None)] and shop.given_back == ["taken"]
