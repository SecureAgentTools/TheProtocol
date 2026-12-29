"""90-ER: the one-time cleaning of the stored tool records, on a real Postgres.

The table is the real model's, the job is the real one with its own paging and writes. A room tool's old row holds words in
its details and its error message; after one run no row of a room tool holds them, a row of another tool is as it was, and a
second run writes nothing.
Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://..., its name starting with test_).
"""
from __future__ import annotations

import json
import os
import uuid
from urllib.parse import urlparse

import pytest

if not os.environ.get("FIRMS_TEST_DB"):
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import database  # noqa: E402
from agentvault_registry.background_tasks import audit_words_cleanup as cleanup  # noqa: E402
from agentvault_registry.security_oauth.audit_logger import SecurityAuditLog, SecurityEventType  # noqa: E402

PG = os.environ["FIRMS_TEST_DB"]
WORD = "zyxmarker"


def _row(n, tool, target_type="mcp_tool", words=WORD):
    return SecurityAuditLog(
        id=f"{n:04d}-{uuid.uuid4().hex[:8]}", event_type=SecurityEventType.MCP_TOOL_INVOKED, action="invoke", outcome="failure",
        severity="warning", target_type=target_type, target_id=tool, error_message=f"{tool[12:]} returned HTTP 404: {words}",
        details=json.dumps({"tool": tool, "args": {"conversation_id": "3f2b6c1e-9a4d-4f0e-8c1a-2b7d5e9f0a11", "body": words},
                            "error": f"{tool[12:]} returned HTTP 404: {words}"}))


@pytest.fixture
async def table(monkeypatch):
    assert (urlparse(PG.replace("+asyncpg", "")).path.lstrip("/")).startswith("test_"), "not a throwaway database"
    engine = create_async_engine(PG)
    values = ", ".join(f"'{e.value}'" for e in SecurityEventType)
    async with engine.begin() as conn:
        await conn.execute(text("DROP TABLE IF EXISTS security_audit_logs"))
        await conn.execute(text("DROP TYPE IF EXISTS security_event_type"))
        await conn.execute(text(f"CREATE TYPE security_event_type AS ENUM ({values})"))
        await conn.run_sync(lambda c: SecurityAuditLog.__table__.create(c))
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(database, "AsyncSessionLocal", maker)
    yield maker
    await engine.dispose()


async def _stored(maker):
    async with maker() as db:
        rows = (await db.execute(select(SecurityAuditLog).order_by(SecurityAuditLog.id))).scalars().all()
        return [(r.id, r.target_id, r.target_type, r.details, r.error_message) for r in rows]


@pytest.mark.asyncio
async def test_every_room_row_is_cleaned_once_and_no_other_row_is_touched(table):
    async with table() as db:
        for n in range(5):
            db.add(_row(n, "theprotocol_readThread" if n % 2 else "theprotocol_sendChatMessage"))
        db.add(_row(7, "theprotocol_getMyMcpAuditLog"))                   # it answered with other rows' words
        db.add(_row(5, "theprotocol_discoverAgents"))
        db.add(_row(6, "theprotocol_readThread", target_type="token"))    # not a tool's row, whatever its target says
        await db.commit()
    before = await _stored(table)
    assert all(WORD in r[3] and WORD in r[4] for r in before)

    assert await cleanup.clean_all(pause=0, batch=2) == {"rows": 6, "cleaned": 6}
    after = await _stored(table)
    assert [WORD in (r[3] + r[4]) for r in after] == [False] * 5 + [True, True, False]
    assert after[5:7] == before[5:7]
    for r in after[:5]:
        doc = json.loads(r[3])
        assert doc["args"] == {"conversation_id": "3f2b6c1e-9a4d-4f0e-8c1a-2b7d5e9f0a11", "body": "<9 chars>"}
        assert doc["words"] == "removed" and r[4].endswith("returned HTTP 404: <9 chars>")

    assert await cleanup.clean_all(pause=0, batch=2) == {"rows": 6, "cleaned": 0}
    assert await _stored(table) == after


@pytest.mark.asyncio
async def test_a_start_cleans_only_with_the_switch_on(table, monkeypatch):
    async with table() as db:
        db.add(_row(0, "theprotocol_sendChatMessage"))
        await db.commit()
    monkeypatch.delenv(cleanup.SWITCH, raising=False)
    await cleanup.start_audit_words_cleanup()
    assert WORD in (await _stored(table))[0][3]
    monkeypatch.setenv(cleanup.SWITCH, "true")
    await cleanup.start_audit_words_cleanup()
    assert WORD not in (await _stored(table))[0][3]
