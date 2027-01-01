"""92-UK2: a lock and a release of staked units happen once, also when the answer is lost on the way.

The live route functions, the real TEG client and a real Postgres. The TEG is a small ledger behind httpx that does what the
real one does with a move's number (the TEG's own test is test_move_number_92uk.py): a number it has seen is answered from
the move's row, another amount under it is refused, and it can apply a move and lose the answer.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import asyncio
import json
import os
import inspect
import uuid
from decimal import Decimal

import pytest

DB = os.environ.get("ORGS_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

import httpx  # noqa: E402
from fastapi import BackgroundTasks, HTTPException, Response  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import teg_client as tc  # noqa: E402
from agentvault_registry.models import Agent, Base, Developer, Stake, StakeTransaction  # noqa: E402
from agentvault_registry.routers import staking_enhanced as se  # noqa: E402
from agentvault_registry.services import force_unstake as fu  # noqa: E402
from agentvault_registry.services.idempotency import cache  # noqa: E402
from agentvault_registry.background_tasks import leader, reactor_helpers  # noqa: E402
from tests._doubles import StrictEmitter  # noqa: E402
from tests.test_idempotency_per_caller import FakeRedis  # noqa: E402

D = Decimal
_Client = httpx.AsyncClient


class Ledger:
    """The TEG's locked and available units of one agent, with the number of each move."""

    def __init__(self, available="1000"):
        self.available, self.locked, self.rows = D(available), D(0), {}
        self.lose = 0      # this many moves are made and their answer lost
        self.treasury = D(0)

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/admin/agent-locked-balance"):
            return httpx.Response(200, json={"token_balance": str(self.available), "locked_balance": str(self.locked)})
        if "/tokenomics/balance/" in path:
            return httpx.Response(200, json={"balance": str(self.available)})
        body = json.loads(request.content or b"{}")
        if path.endswith("/admin/treasury/receive"):
            amount = D(body["amount"])
            self.available -= amount
            self.treasury += amount
            return httpx.Response(200, json={"transaction_id": "r", "new_source_balance": str(self.available)})
        kind = path.rsplit("/", 1)[1]
        assert kind in ("lock", "unlock"), path
        amount, number = D(body["amount"]), body.get("transaction_id")
        if number in self.rows:
            seen_kind, seen = self.rows[number]
            if seen_kind != kind or seen != amount:
                return httpx.Response(409, json={"detail": {
                    "error": "number_used", "message": "the number stands for another move",
                    **({"amount": str(seen)} if seen_kind == kind else {})}})
        else:
            held = self.available if kind == "lock" else self.locked
            if held < amount:
                return httpx.Response(400, json={"detail": f"Insufficient balance: {held} there, {amount} asked"})
            sign = 1 if kind == "lock" else -1
            self.available -= sign * amount
            self.locked += sign * amount
            self.rows[number or str(uuid.uuid4())] = (kind, amount)
        if self.lose:
            self.lose -= 1
            raise httpx.ReadTimeout("the answer was lost", request=request)
        return httpx.Response(200, json={
            "transaction_id": number or str(uuid.uuid4()), "agent_id": body["agent_did"], "amount": str(amount),
            "locked": True, "unlocked": True,
            "new_available_balance": str(self.available), "new_locked_balance": str(self.locked)})

    def made(self, kind):
        return [a for k, a in self.rows.values() if k == kind]


@pytest.fixture
def world(monkeypatch):
    ledger, store, events = Ledger(), FakeRedis(), []

    async def _redis():
        return store

    async def _nothing(*a, **k):
        return None

    async def _event(**kw):
        events.append((kw["event_type"], D(str(kw["amount"]))))

    def _client(*a, **k):
        k.pop("verify", None)
        return _Client(transport=httpx.MockTransport(ledger.handler), **k)

    monkeypatch.setattr(leader, "get_redis", _redis)
    monkeypatch.setenv("IDEMPOTENCY_DURABLE", "off")
    monkeypatch.setenv("FRAME_CURRENCY", "ECU")
    monkeypatch.setattr(httpx, "AsyncClient", _client)
    monkeypatch.setattr(se, "get_teg_client", lambda: tc.TEGClient("http://teg.test"))
    monkeypatch.setattr(fu, "get_teg_client", lambda: tc.TEGClient("http://teg.test"))
    emitter = StrictEmitter()
    monkeypatch.setattr(fu, "get_event_emitter", lambda: emitter)
    monkeypatch.setattr(se, "emit_staking_event", _event)
    monkeypatch.setattr(se, "staking_rewards_enabled", lambda: False)
    monkeypatch.setattr(se, "dispatch_position_updated", _nothing)
    monkeypatch.setattr(reactor_helpers, "dispatch_webhook_for_agents", _nothing)
    return type("World", (), {"ledger": ledger, "store": store, "events": events})()


def run(w, scenario):
    """One event loop for the engine, the seed and the calls: `scenario(press)` where press gives (status, answer)."""

    async def _go():
        engine = create_async_engine(DB)
        try:
            async with engine.begin() as conn:
                await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
                await conn.execute(text("CREATE SCHEMA public"))
                await conn.run_sync(Base.metadata.create_all)
            Session = async_sessionmaker(engine, expire_on_commit=False)
            tag = uuid.uuid4().hex[:8]
            did = f"did:theprotocol:test:{tag}"
            async with Session() as s:
                owner = Developer(name=f"o-{tag}", email=f"{tag}@test.local", hashed_password="x", is_verified=True)
                s.add(owner)
                await s.flush()
                s.add(Agent(did=did, client_id=f"c-{tag}", hashed_client_secret="x", creator_developer_id=owner.id,
                            status="active", enforcement_status="active", liquid_balance=D("1000"),
                            staked_balance=D(0)))
                await s.commit()

            class Press:
                agent_did = did

                async def call(self, route, request, key):
                    async with Session() as s:
                        agent = (await s.execute(select(Agent).where(Agent.did == did))).scalar_one()
                        tasks = BackgroundTasks()
                        try:
                            # the routes of 92-UK2 set a replay header: the older ones take no response
                            extra = {"http_response": Response()} if "http_response" in inspect.signature(route).parameters else {}
                            out = await route(request, tasks, s, agent, idempotency_key=key, **extra)
                        except HTTPException as exc:
                            return exc.status_code, str(exc.detail)
                        await tasks()
                        return 200, out.model_dump(mode="json") if hasattr(out, "model_dump") else out

                async def lock(self, amount="100", key="k-lock"):
                    return await self.call(se.stake_tokens, se.StakeRequest(amount=D(amount), lock_period=0), key)

                async def unlock(self, amount="100", key="k-unlock", position=None):
                    return await self.call(se.unstake_tokens,
                                           se.UnstakeRequest(amount=D(amount), position_id=position), key)

                async def slash(self, amount, key="slash-1"):
                    async with Session() as s:
                        service = fu.ForceUnstakeService()
                        try:
                            out = await service.force_unstake_for_slash(s, did, amount, slash_ref=key, slash_key=key,
                                                                        hold_gate=None)
                        except (fu.TegUnlockError, fu.NoActiveStakeError) as exc:
                            return type(exc).__name__, str(exc)
                        return 200, out

                async def rows(self):
                    async with Session() as s:
                        stakes = (await s.execute(select(Stake))).scalars().all()
                        moves = (await s.execute(select(StakeTransaction))).scalars().all()
                        agent = (await s.execute(select(Agent).where(Agent.did == did))).scalar_one()
                    return {"open": sorted(D(x.amount) for x in stakes if x.is_active),
                            "positions": len(stakes),
                            "stake": sorted(D(x.amount) for x in moves if x.transaction_type == "stake"),
                            "unstake": sorted(D(x.amount) for x in moves if x.transaction_type == "unstake"),
                            "forced": sorted(D(x.amount) for x in moves if x.transaction_type == "force_unstake"),
                            "locked": D(agent.staked_balance), "liquid": D(agent.liquid_balance)}

            return await scenario(Press())
        finally:
            await engine.dispose()

    return asyncio.run(_go())


# -- a lock -------------------------------------------------------------------------------------------------------

def test_a_lock_whose_answer_was_lost_is_made_once_and_recorded(world):
    async def scenario(press):
        world.ledger.lose = 1
        first = await press.lock()
        second = await press.lock()
        third = await press.lock()
        return first, second, third, await press.rows()

    first, second, third, rows = run(world, scenario)
    assert first[0] == 503, first
    assert second[0] == 200 and third[0] == 200 and third[1]["stake_id"] == second[1]["stake_id"], (second, third)
    assert world.ledger.made("lock") == [D(100)] and world.ledger.locked == D(100)
    assert rows["open"] == [D(100)] and rows["stake"] == [D(100)], rows
    assert rows["locked"] == D(100) and rows["liquid"] == D(900), rows
    assert world.events == [("stake.completed", D(100))]


def test_a_lost_lock_answer_holds_its_amount_under_the_key(world):
    async def scenario(press):
        world.ledger.lose = 1
        await press.lock("100")
        other = await press.lock("40")
        same = await press.lock("100")
        return other, same, await press.rows()

    other, same, rows = run(world, scenario)
    assert other[0] == 409 and "100" in other[1] and "Nothing was locked now" in other[1], other
    assert same[0] == 200 and rows["open"] == [D(100)] and world.ledger.locked == D(100), (same, rows)


def test_the_same_key_after_its_record_ended_locks_nothing_more(world):
    async def scenario(press):
        first = await press.lock()
        world.store.__init__()            # 24 hours later: the key's record is gone
        second = await press.lock()
        return first, second, await press.rows()

    first, second, rows = run(world, scenario)
    assert first[0] == 200 and second[0] == 200 and second[1]["stake_id"] == first[1]["stake_id"], (first, second)
    assert world.ledger.locked == D(100) and rows["positions"] == 1 and rows["stake"] == [D(100)], rows
    assert rows["liquid"] == D(900), rows


def test_two_presses_at_once_lock_once(world):
    async def scenario(press):
        answers = await asyncio.gather(press.lock(), press.lock())
        return answers, await press.rows()

    answers, rows = run(world, scenario)
    assert 200 in [a[0] for a in answers], answers
    assert world.ledger.made("lock") == [D(100)] and rows["open"] == [D(100)] and rows["positions"] == 1, (answers, rows)


def test_more_than_the_ledger_holds_is_a_400_with_a_key_too(world):
    async def scenario(press):
        return await press.lock("5000"), await press.rows()

    answer, rows = run(world, scenario)
    assert answer[0] == 400 and "Nothing was locked" in answer[1], answer
    assert world.ledger.locked == D(0) and rows["positions"] == 0


# -- a release ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("key", ["k-unlock", None])
def test_a_release_whose_answer_was_lost_is_made_once_and_recorded(world, key):
    async def scenario(press):
        await press.lock()
        world.ledger.lose = 1
        first = await press.unlock(key=key)
        second = await press.unlock(key=key)
        return first, second, await press.rows()

    first, second, rows = run(world, scenario)
    assert first[0] == 500 and second[0] == 200, (first, second)
    assert world.ledger.made("unlock") == [D(100)] and world.ledger.locked == D(0)
    assert rows["open"] == [] and rows["unstake"] == [D(100)], rows
    assert rows["locked"] == D(0) and rows["liquid"] == D(1000), rows
    assert world.events[1:] == [("unstake.completed", D(100))]


def test_two_positions_of_one_size_are_two_releases(world):
    async def scenario(press):
        await press.lock(key="a")
        await press.lock(key="b")
        answer = await press.unlock("200")
        return answer, await press.rows()

    answer, rows = run(world, scenario)
    assert answer[0] == 200 and answer[1]["amount"] == "200", answer
    assert world.ledger.made("unlock") == [D(100), D(100)] and world.ledger.locked == D(0)
    assert rows["unstake"] == [D(100), D(100)] and rows["open"] == [], rows
    assert world.events[2:] == [("unstake.completed", D(100))] * 2


def test_another_amount_after_a_lost_release_is_told_the_first_one(world):
    async def scenario(press):
        await press.lock()
        world.ledger.lose = 1
        await press.unlock("60", key="x")
        other = await press.unlock("10", key="y")
        same = await press.unlock("60", key="z")
        return other, same, await press.rows()

    other, same, rows = run(world, scenario)
    assert other[0] == 409 and "60" in other[1] and "Nothing was unlocked now" in other[1], other
    assert same[0] == 200 and rows["unstake"] == [D(60)] and rows["open"] == [D(40)], (same, rows)
    assert world.ledger.locked == D(40), world.ledger.locked


def test_two_releases_at_once_take_turns(world):
    async def scenario(press):
        await press.lock()
        await press.lock("100", key="second")
        answers = await asyncio.gather(press.unlock("200", key="p"), press.unlock("200", key="q"))
        return answers, await press.rows()

    answers, rows = run(world, scenario)
    assert sorted(a[0] for a in answers) == [200, 400], answers
    assert world.ledger.made("unlock") == [D(100), D(100)] and rows["unstake"] == [D(100), D(100)], rows
    assert rows["locked"] == D(0) and rows["liquid"] == D(1000), rows


# -- a slash's forced release -------------------------------------------------------------------------------------

def test_a_slash_run_again_after_a_lost_answer_releases_nothing_more(world):
    async def scenario(press):
        await press.lock("100", key="a")
        await press.lock("20", key="b")
        world.ledger.lose = 1
        first = await press.slash(100)
        second = await press.slash(100)
        return first, second, await press.rows()

    first, second, rows = run(world, scenario)
    assert first[0] == "TegUnlockError" and second[0] == 200, (first, second)
    released = world.ledger.made("unlock")
    assert len(released) == len(rows["forced"]) and sorted(released) == rows["forced"], (released, rows)
    assert world.ledger.locked == D(120) - sum(released), (world.ledger.locked, released)


def test_a_slash_takes_what_the_ledger_holds_and_no_more(world):
    async def scenario(press):
        await press.lock("100", key="a")
        world.ledger.locked = D(30)        # the registry's position says 100, the ledger holds 30
        answer = await press.slash(100)
        return answer, await press.rows()

    answer, rows = run(world, scenario)
    assert answer[0] == 200, answer
    assert world.ledger.made("unlock") == [D(30)] and rows["forced"] == [D(30)] and world.ledger.locked == D(0), rows
