"""V0691 90-SM C15: units that come back to an agent of a deleted account are owed to the treasury again, through the
forfeitures that are there (forfeitures_owed and background_tasks/forfeiture_retry). A real database; the ledger is a
dictionary."""
from __future__ import annotations

import contextlib
import datetime
import os
import types
from decimal import Decimal

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.background_tasks import forfeiture_retry as fr  # noqa: E402
from agentvault_registry.routers import account_deletion as ad  # noqa: E402
from agentvault_registry.services import escrow, funds_hold  # noqa: E402
from agentvault_registry.teg_client import TEGClientError  # noqa: E402

GONE = "did:theprotocol:here.example:11111111-1111-1111-1111-111111111111"
HERE = "did:theprotocol:here.example:22222222-2222-2222-2222-222222222222"
ORG = "did:theprotocol:org-33333333-3333-3333-3333-333333333333-treasury"


@pytest.fixture
async def world(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.datetime.now(datetime.timezone.utc)
    ledger = {GONE: Decimal("5"), HERE: Decimal("3"), ORG: Decimal("7")}
    sent, unread, held = [], set(), set()
    async with sessions() as db:
        db.add(models.Developer(id=1, name="deleted-1", email="deleted-1@anonymized.example", hashed_password="x",
                                handle="a", is_verified=True, anonymized_at=now, deletion_status="anonymized"))
        db.add(models.Developer(id=2, name="here", email="b@example.org", hashed_password="x", handle="b", is_verified=True))
        await db.flush()
        for did, owner, n in ((GONE, 1, "gone"), (ORG, 1, "org"), (HERE, 2, "here")):
            db.add(models.Agent(did=did, creator_developer_id=owner, client_id=f"c-{n}", hashed_client_secret="x",
                                status="revoked", liquid_balance=ledger[did]))
        await db.commit()

    class _Teg:
        async def get_balances_admin(self, did):
            if did in unread:
                raise TEGClientError("balance read failed")
            return ledger.get(did, Decimal("0")), Decimal("0")

    async def _deposit(did, amount, ref, reason):
        sent.append((did, Decimal(str(amount)), ref, reason))
        ledger[did] -= Decimal(str(amount))

    async def _nothing_sent(db, due):
        return set()

    async def _wait(db, dids, site):
        return types.SimpleNamespace(enforced=True, message="held") if set(dids) & held else None

    @contextlib.asynccontextmanager
    async def _context():
        async with sessions() as db:
            yield db
    monkeypatch.setattr(ad, "get_teg_client", lambda: _Teg())
    monkeypatch.setattr(escrow, "escrow_deposit", _deposit)
    monkeypatch.setattr(escrow, "sent_already", _nothing_sent)
    monkeypatch.setattr(funds_hold, "deletion_wait", _wait)
    monkeypatch.setattr(fr, "get_db_context", _context)

    async def look(limit=50):
        async with sessions() as db:
            return await ad.owe_what_came_back(db, limit)

    async def rows():
        async with sessions() as db:
            return (await db.execute(select(models.ForfeitureOwed).order_by(models.ForfeitureOwed.created_at))).scalars().all()

    async def cached(did=GONE):
        async with sessions() as db:
            return (await db.execute(select(models.Agent.liquid_balance).where(models.Agent.did == did))).scalar_one()

    async def bounty(amount):
        ledger[GONE] += Decimal(amount)
        async with sessions() as db:
            (await db.execute(select(models.Agent).where(models.Agent.did == GONE))).scalar_one().liquid_balance = ledger[GONE]
            await db.commit()
    yield types.SimpleNamespace(look=look, rows=rows, cached=cached, bounty=bounty, ledger=ledger, sent=sent, unread=unread,
                                held=held, retry=lambda: fr.ForfeitureRetry()._cycle_once(), sessions=sessions)
    await engine.dispose()


async def test_what_came_back_is_taken_once_and_what_comes_back_later_under_another_id(world):
    assert await world.look() == {"came_back_looked": 1, "came_back_owed": 1}
    (row,) = await world.rows()
    assert (row.agent_did, row.developer_id, row.amount, row.reason) == (GONE, 1, Decimal("5"), "came_back")
    assert row.id == ad._forfeit_ref(row.deletion_id, GONE)
    assert await world.look() == {"came_back_looked": 0, "came_back_owed": 0}, "an open row is waited for"
    await world.retry()
    assert world.sent == [(GONE, Decimal("5"), row.id, "account_deletion_forfeit")] and world.ledger[GONE] == 0
    assert await world.look() == {"came_back_looked": 1, "came_back_owed": 0}, "the ledger holds nothing"
    assert await world.cached() == 0 and await world.look() == {"came_back_looked": 0, "came_back_owed": 0}
    await world.bounty("2")
    assert await world.look() == {"came_back_looked": 1, "came_back_owed": 1}
    await world.retry()
    assert [s[1] for s in world.sent] == [Decimal("5"), Decimal("2")] and world.sent[0][2] != world.sent[1][2]


async def test_only_an_agent_of_a_deleted_account_is_looked_at(world):
    await world.look()
    assert [r.agent_did for r in await world.rows()] == [GONE], "not the organization's account, not a living account's"
    assert await world.cached(ORG) == 7 and await world.cached(HERE) == 3


async def test_held_funds_wait_on_their_row(world):
    world.held.add(GONE)
    await world.look()
    await world.retry()
    (row,) = await world.rows()
    assert world.sent == [] and row.done_at is None and row.dead_at is None and row.last_error.startswith("waits:")
    assert await world.look() == {"came_back_looked": 0, "came_back_owed": 0}


async def test_the_ledger_decides_and_a_read_that_fails_changes_nothing(world):
    world.unread.add(GONE)
    assert await world.look() == {"came_back_looked": 1, "came_back_owed": 0}
    assert await world.cached() == 5 and await world.rows() == []
    world.unread.clear()
    world.ledger[GONE] = Decimal("0")
    assert await world.look() == {"came_back_looked": 1, "came_back_owed": 0}
    assert await world.cached() == 0 and await world.rows() == []


async def test_a_round_asks_for_no_more_than_its_limit(world):
    more = [f"did:theprotocol:here.example:44444444-4444-4444-4444-44444444444{i}" for i in range(3)]
    async with world.sessions() as db:
        for i, did in enumerate(more):
            world.ledger[did] = Decimal("1")
            db.add(models.Agent(did=did, creator_developer_id=1, client_id=f"m-{i}", hashed_client_secret="x",
                                status="revoked", liquid_balance=Decimal("1")))
        await db.commit()
    assert (await world.look(limit=2))["came_back_looked"] == 2
    assert (await world.look(limit=2))["came_back_looked"] == 2
    assert len(await world.rows()) == 4


async def test_one_that_cannot_be_read_does_not_stand_in_front_of_the_rest_for_ever(world):
    later = "did:theprotocol:here.example:55555555-5555-5555-5555-555555555555"
    async with world.sessions() as db:
        world.ledger[later] = Decimal("1")
        db.add(models.Agent(did=later, creator_developer_id=1, client_id="m-later", hashed_client_secret="x", status="revoked",
                            liquid_balance=Decimal("1")))
        await db.commit()
    world.unread.add(GONE)          # the first one made
    for _ in range(40):             # one a round, in no order: that 40 rounds all miss the second one is under 1 in 10^11
        await world.look(limit=1)
        if await world.rows():
            break
    assert [r.agent_did for r in await world.rows()] == [later]
