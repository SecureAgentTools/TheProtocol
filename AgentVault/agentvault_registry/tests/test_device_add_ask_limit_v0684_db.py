"""V0684 84-DA: the hourly limit on new-device asks says when a new ask opens, on a REAL Postgres.

`device_enrollment.prompt_cap` refuses an account's fourth ask of a kind within an hour (unchanged: the same count, the
same window, every status counted). The refusal said Retry-After 3600 and "try again later" whatever the asks' times; it
now names the moment the oldest of the last three asks leaves the hour, in the header (seconds) and in the sentence
(UTC time, to the minute after the moment, and minutes), read by the query itself.

One press of "add this device" asks once: two sends of one press that arrive together are answered one at a time
(the press's registration row is held until the first commits), so the second is answered with the first's ask and
asks nobody again.

RED on fe0bba062: the two time tests. The count control passes there too. RED on 5764382d3: the two time tests (the
minute said rounded down) and the two sends of one press (each asked).

Skipped unless DISPUTES_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import os
import uuid
from types import SimpleNamespace

import pytest

DB = os.environ.get("DISPUTES_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres it may wipe: set DISPUTES_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402


@pytest.fixture
async def maker():
    from agentvault_registry.models import Base
    engine = create_async_engine(DB, pool_size=4)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def _account(maker) -> int:
    from agentvault_registry.models import Developer
    async with maker() as s:
        tag = uuid.uuid4().hex[:8]
        dev = Developer(name=f"owner-{tag}", email=f"o{tag}@test.local", hashed_password="x", is_verified=True)
        s.add(dev)
        await s.commit()
        return dev.id


async def _ask(maker, dev_id: int, action_type: str, *, minutes_ago: float, status: str = "pending") -> dt.datetime:
    """An ask the account received `minutes_ago` minutes ago; returns its creation time."""
    from agentvault_registry.models import LiabilityChallenge
    at = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=minutes_ago)
    async with maker() as s:
        s.add(LiabilityChallenge(id=f"lch_{uuid.uuid4().hex}", mandate_id=None, developer_id=dev_id,
                                 action_type=action_type, action_ref=f"device_add:wreg_{uuid.uuid4().hex[:8]}:x",
                                 facts={"action": "Add a new device to your account"}, nonce="0" * 32,
                                 challenge_hash=uuid.uuid4().hex * 2, status=status,
                                 expires_at=at + dt.timedelta(minutes=2), created_at=at))
        await s.commit()
    return at


def _said(at: dt.datetime) -> str:
    """The minute a moment is said as: the minute after it, unless it falls on a minute."""
    minute = at.replace(second=0, microsecond=0)
    return (minute if minute == at else minute + dt.timedelta(minutes=1)).strftime("%H:%M")


async def _refused(maker, dev_id: int, action_type: str) -> HTTPException:
    from agentvault_registry.services import device_enrollment as de
    async with maker() as s:
        with pytest.raises(HTTPException) as e:
            await de.prompt_cap(s, SimpleNamespace(id=dev_id), action_type)
    assert e.value.status_code == 429 and set(e.value.headers) == {"Retry-After"}
    assert isinstance(e.value.detail, str), "one sentence any client can show"
    return e.value


async def test_the_refusal_names_when_the_oldest_counted_ask_leaves_the_hour(maker):
    from agentvault_registry.services import device_enrollment as de
    dev = await _account(maker)
    oldest = await _ask(maker, dev, de.CONFIRM_ACTION, minutes_ago=40, status="expired")
    await _ask(maker, dev, de.CONFIRM_ACTION, minutes_ago=20, status="expired")
    await _ask(maker, dev, de.CONFIRM_ACTION, minutes_ago=5)
    e = await _refused(maker, dev, de.CONFIRM_ACTION)
    wait = int(e.headers["Retry-After"])
    assert 20 * 60 - 30 <= wait <= 20 * 60, wait
    opens = _said(oldest + dt.timedelta(hours=1))
    assert e.detail == ("This account was asked to approve 3 new devices in the last hour; a new one can be asked at "
                        f"{opens} UTC, in 20 minutes."), e.detail


async def test_with_more_asks_in_the_hour_the_third_newest_decides(maker):
    """Four asks in the hour (a first device's code step counts too): the limit lifts when only two remain, so when the
    third newest leaves the hour, not the oldest."""
    from agentvault_registry.services import device_enrollment as de
    dev = await _account(maker)
    await _ask(maker, dev, de.CONFIRM_ACTION, minutes_ago=50, status="expired")
    third = await _ask(maker, dev, de.CONFIRM_ACTION, minutes_ago=40, status="expired")
    await _ask(maker, dev, de.CONFIRM_ACTION, minutes_ago=20, status="denied")
    await _ask(maker, dev, de.CONFIRM_ACTION, minutes_ago=5)
    e = await _refused(maker, dev, de.CONFIRM_ACTION)
    assert 20 * 60 - 30 <= int(e.headers["Retry-After"]) <= 20 * 60
    assert f"at {_said(third + dt.timedelta(hours=1))} UTC, in 20 minutes." in e.detail


async def test_what_the_limit_counts_is_unchanged(maker):
    """Control: an ask older than the hour, another kind of ask, and another account's asks are not counted."""
    from agentvault_registry.services import device_enrollment as de
    dev, other = await _account(maker), await _account(maker)
    await _ask(maker, dev, de.CONFIRM_ACTION, minutes_ago=61, status="expired")
    await _ask(maker, dev, de.REMOVE_ACTION, minutes_ago=3)
    for m in (30, 10, 2):
        await _ask(maker, other, de.CONFIRM_ACTION, minutes_ago=m)
    await _ask(maker, dev, de.CONFIRM_ACTION, minutes_ago=30, status="expired")
    await _ask(maker, dev, de.CONFIRM_ACTION, minutes_ago=10)
    async with maker() as s:
        await de.prompt_cap(s, SimpleNamespace(id=dev), de.CONFIRM_ACTION)      # two in the hour: it goes on
    await _ask(maker, dev, de.CONFIRM_ACTION, minutes_ago=1)
    await _refused(maker, dev, de.CONFIRM_ACTION)                             # the third (one of them expired): refused
    async with maker() as s:
        await de.prompt_cap(s, SimpleNamespace(id=other), de.REMOVE_ACTION)   # the other account's other kind: none


async def test_two_sends_of_one_press_at_once_ask_once(maker):
    """The device sent its registration twice at once (a retry over a slow network): the first asks the enrolled
    devices; the second waits for the first to commit and is answered with that ask, asking nobody again."""
    from agentvault_registry.models import LiabilityChallenge
    from agentvault_registry.services import device_enrollment as de
    dev_id = await _account(maker)
    dev = SimpleNamespace(id=dev_id)
    registration = SimpleNamespace(id=f"lch_{uuid.uuid4().hex[:24]}")
    async with maker() as s:
        s.add(LiabilityChallenge(id=registration.id, mandate_id=None, developer_id=dev_id,
                                 action_type=de.REGISTER_ACTION, action_ref=None, facts={"rp_id": "localhost"},
                                 nonce="0" * 32, challenge_hash=uuid.uuid4().hex * 2, status="issued",
                                 expires_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=10)))
        await s.commit()
    send = dict(registration=registration, credential_id="b25lLXByZXNz", rp_id="localhost", confirm_challenge_id=None)
    async with maker() as first, maker() as second:
        ok, asked, minted = await de.device_approval(first, dev, **send)
        assert ok is False and minted is True
        later = asyncio.create_task(de.device_approval(second, dev, **send))
        await asyncio.sleep(0.5)
        assert not later.done(), "the second send waits for the first"
        await first.commit()
        ok2, answer, minted2 = await asyncio.wait_for(later, 15)
        await second.commit()
    assert ok2 is False and minted2 is False, "the second send asked nobody"
    assert answer["step_up"]["challenge_id"] == asked["step_up"]["challenge_id"]
    async with maker() as s:
        n = (await s.execute(text("SELECT count(*) FROM liability_challenges WHERE developer_id = :d AND action_type = :a"),
                             {"d": dev_id, "a": de.CONFIRM_ACTION})).scalar()
    assert n == 1, "one ask for one press"
