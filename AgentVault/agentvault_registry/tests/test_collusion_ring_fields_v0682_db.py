"""V0682 82-S3 (F7): the collusion rings read shows the size and score the detector wrote, and a ring is flagged once a day.

The detector (services/collusion_detector.py) writes each ring it flags as an AuditorFlagLog row whose details carry
`ring_size` and `collusion_score`. The admin rings read (GET /admin/collusion/rings, which MCP getCollusionRings calls)
read `scc_size` and `score` from those details, names the detector never writes, so every ring showed no size and no
score in the console and in MCP. The read takes the detector's names now (its answer keeps its own keys).

The detector skipped a ring "already flagged today" by its anchor, the first member of a list made from a set, whose
order is not fixed. The same ring found again with its members in another order was flagged again, and a different
ring whose list began with the same member was not flagged at all. The duplicate check reads the ring's sorted key
(`nodes_key`, written beside the members), and the anchor is the ring's first member in sorted order.

Through the real detector and the real rings route on a REAL Postgres. RED on F10 (4c86405f6): the read shows no size
and no score; the same ring in another order is flagged twice, under an anchor that is not its first member; a second
ring beginning with the same member is not flagged. Controls: the same ring in the same order is flagged once; a ring
flagged yesterday is flagged again today.

Skipped unless DISPUTES_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

DB = os.environ.get("DISPUTES_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres it may wipe: set DISPUTES_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from sqlalchemy import func, select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

A, B, C, D, E = (f"did:theprotocol:ring.test:{x}-0001" for x in "abcde")


@pytest.fixture
async def session():
    from agentvault_registry.models import Base
    engine = create_async_engine(DB)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as db:
        yield db
    await engine.dispose()


async def _flags(db):
    from agentvault_registry.models import AuditorFlagLog
    rows = (await db.execute(select(AuditorFlagLog).where(AuditorFlagLog.flag_type == "CollusionRingDetected")
                             .order_by(AuditorFlagLog.id))).scalars().all()
    return list(rows)


async def _rings(db):
    from agentvault_registry.routers.collusion_admin import rings_endpoint
    return await rings_endpoint(severity=None, agent_did=None, since=None, limit=50, db=db, _admin=SimpleNamespace(id=1))


def _detector():
    from agentvault_registry.services.collusion_detector import CollusionDetector
    return CollusionDetector()


async def test_the_rings_read_shows_the_size_and_score_the_detector_wrote(session):
    from agentvault_registry.models import LocalTrustScore
    for a, b in ((A, B), (B, C), (C, A)):          # a closed ring, every transfer inside it
        session.add(LocalTrustScore(id=str(uuid.uuid4()), from_did=a, to_did=b, satisfactory=20))
    await session.commit()
    flagged = await _detector().run(session)
    assert [f["nodes"] for f in flagged] == [[A, B, C]], flagged
    ring = (await _rings(session))["rings"]
    assert len(ring) == 1, ring
    assert (ring[0]["scc_size"], ring[0]["score"]) == (3, 1.0), ring[0]
    assert sorted(ring[0]["members"]) == [A, B, C]


async def test_the_same_ring_in_another_order_is_flagged_once_a_day_under_its_first_member(session):
    det = _detector()
    assert await det._write_flag(session, [B, C, A], 0.9) is not None
    assert await det._write_flag(session, [C, A, B], 0.9) is None, "the same ring was flagged twice in one day"
    rows = await _flags(session)
    assert len(rows) == 1, [(r.flagged_agent_did, r.details.get("nodes_key")) for r in rows]
    assert rows[0].flagged_agent_did == A
    assert rows[0].details["nodes_key"] == ",".join([A, B, C])


async def test_a_second_ring_beginning_with_the_same_member_is_flagged(session):
    det = _detector()
    assert await det._write_flag(session, [A, B, C], 0.9) is not None
    assert await det._write_flag(session, [A, D, E], 0.9) is not None, "a different ring was taken for a duplicate"
    assert sorted(r.details["nodes_key"] for r in await _flags(session)) == [",".join([A, B, C]), ",".join([A, D, E])]


async def test_control_the_same_ring_in_the_same_order_is_flagged_once(session):
    det = _detector()
    assert await det._write_flag(session, [A, B, C], 0.9) is not None
    assert await det._write_flag(session, [A, B, C], 0.9) is None
    assert len(await _flags(session)) == 1


async def test_control_a_ring_flagged_yesterday_is_flagged_again_today(session):
    from agentvault_registry.models import AuditorFlagLog
    yesterday = datetime.now(timezone.utc) - timedelta(days=1, hours=1)
    session.add(AuditorFlagLog(flagged_agent_did=A, flag_type="CollusionRingDetected", severity="HIGH",
                               details={"ring_members": [A, B, C], "ring_size": 3, "collusion_score": 0.9,
                                        "nodes_key": ",".join([A, B, C])},
                               created_at=yesterday))
    await session.commit()
    assert await _detector()._write_flag(session, [C, B, A], 0.9) is not None
    n = (await session.execute(select(func.count()).select_from(AuditorFlagLog))).scalar_one()
    assert n == 2
