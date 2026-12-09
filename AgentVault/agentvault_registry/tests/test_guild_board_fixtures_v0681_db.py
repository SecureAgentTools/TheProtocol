"""V0681 80-F2 (order gwo_04aab06be9d3a1446055510f), pocket 12: Pocket's network Payments board listed test-suite fixtures as the market
("phase3 guild_award fixture", "phase3-mcp-tester order", "Firms-count probe 005e6c"). Measured on sbx-alpha 2026-11-30: all 7 of its open orders
were test litter. THE MARKER: a `fixture:<suite>` tag in the order's required_skills, the list that already carries the `for-org:` tag (§FIRMHIRE),
so it is visible on the order to anyone who reads it. The board (the console's list, the federation board peers read, the MCP list) leaves such an
order out; the order itself still opens by its id. RED before: the board lists it.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.routers import guild  # noqa: E402

POSTER = "did:theprotocol:sandbox-a.theprotocol.cloud:aaaaaaaa-0000-4000-8000-00000000000a"
ORDERS = {
    "gwo_plain": None,
    "gwo_skills": ["python", "for-org:org-1"],
    "gwo_fixture": ["fixture:mcp-lifecycle"],
    "gwo_fixture_mixed": ["python", "fixture:console-suite"],
    "gwo_lookalike": ["fixture-design", "fixtures"],
}


@pytest.fixture
async def maker(monkeypatch):
    monkeypatch.setenv("GUILD_ENABLED", "true")
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as s:
        for oid, skills in ORDERS.items():
            s.add(models.GuildWorkOrder(id=oid, poster_did=POSTER, title=f"order {oid}", bounty=5, currency="SBXA", fee_bps=0,
                                        status="open", required_skills=skills))
        await s.commit()
    yield mk
    await engine.dispose()


async def _board(mk) -> set[str]:
    async with mk() as s:
        return {r["id"] for r in await guild._board_rows("open", 50, s)}


async def test_the_board_leaves_out_a_fixture(maker):
    board = await _board(maker)
    assert "gwo_fixture" not in board and "gwo_fixture_mixed" not in board


async def test_every_other_open_order_stays_on_the_board(maker):
    assert await _board(maker) == {"gwo_plain", "gwo_skills", "gwo_lookalike"}


def test_the_marker_is_named_once():
    assert guild.FIXTURE_TAG_PREFIX == "fixture:"
