"""90-ER (V0690): the rows of the room tools that were written with words are cleaned once.

From V0690 on mcp/audit.py writes a room tool's row without the words of the room (mcp/audit_words.py). The rows from
before hold what an agent sent and what every agent read, for up to a year, and an erase could never find a line in them.
This job applies the same rule to them: in small batches, one commit each, with a count at the end.

  MCP_AUDIT_WORDS_CLEANUP_ENABLED=true|false   (default false: the release that brings the rule sets it)

It runs once after a start with the switch on, in the one worker that holds the lock. It is harmless when it runs again:
a cleaned row says so in its details and is passed over, and the rule leaves its own marks as they are.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Any, Dict, Optional, Tuple

from sqlalchemy import bindparam, text

from ..database import get_db_context
from ..mcp import audit_words

logger = logging.getLogger(__name__)

WORKER_ID = "audit_words_cleanup"
SWITCH = "MCP_AUDIT_WORDS_CLEANUP_ENABLED"
BATCH = 200            # rows per commit
PAUSE_S = 0.2          # between two batches: the table is also the one being written


def enabled() -> bool:
    return os.getenv(SWITCH, "false").strip().lower() in ("true", "1", "yes")


_PAGE = text("SELECT id, target_id, details, error_message FROM security_audit_logs "
             "WHERE target_type = 'mcp_tool' AND target_id IN :tools AND id > :after ORDER BY id LIMIT :batch"
             ).bindparams(bindparam("tools", expanding=True))
_WRITE = text("UPDATE security_audit_logs SET details = :details, error_message = :error_message WHERE id = :id")


def cleaned(tool: str, details: Optional[str], error_message: Optional[str]) -> Optional[Tuple[Optional[str], Optional[str]]]:
    """A stored row as it has to stand, or None when nothing is to be done (cleaned already, or not a room's call)."""
    try:
        doc = json.loads(details) if details else {}
    except ValueError:
        doc = None
    message = audit_words.refusal(error_message) if error_message else error_message
    if not isinstance(doc, dict):                       # details nobody can read: they could say anything
        return json.dumps({"tool": tool, audit_words.MARK_KEY: audit_words.MARK_VALUE}), message
    if doc.get(audit_words.MARK_KEY) == audit_words.MARK_VALUE:
        return None
    args = doc.get("args")
    if not audit_words.carries_words(tool, args):
        return None
    if "args" in doc:
        doc["args"] = audit_words.arguments_without_words(args)
    if "result_summary" in doc:
        doc["result_summary"] = audit_words.answer_without_words(doc["result_summary"])
    if isinstance(doc.get("error"), str):
        doc["error"] = audit_words.refusal(doc["error"])
    doc[audit_words.MARK_KEY] = audit_words.MARK_VALUE
    return json.dumps(doc, default=str, ensure_ascii=False), message


async def clean_all(pause: float = PAUSE_S, batch: int = BATCH) -> Dict[str, int]:
    """Every room tool's row, page by page in the order of its id."""
    tools = sorted(audit_words.ROOM_TOOLS | {audit_words.ADMIN_REQUEST})
    seen = rewritten = 0
    after = ""
    while True:
        async with get_db_context() as db:
            rows = (await db.execute(_PAGE, {"tools": tools, "after": after, "batch": batch})).all()
            for row in rows:
                new = cleaned(row.target_id, row.details, row.error_message)
                if new is not None:
                    await db.execute(_WRITE, {"id": row.id, "details": new[0], "error_message": new[1]})
                    rewritten += 1
            await db.commit()
        seen += len(rows)
        if len(rows) < batch:
            return {"rows": seen, "cleaned": rewritten}
        after = rows[-1].id
        await asyncio.sleep(pause)


async def start_audit_words_cleanup() -> None:
    """Once after a start, when the switch is on; a failure is logged and the next start goes over the rows again."""
    if not enabled():
        return
    from . import vitals as _vitals
    from .leader import try_acquire_leadership
    try:
        if not await try_acquire_leadership(WORKER_ID):
            return
        async with _vitals.cycle(WORKER_ID) as ctx:       # one run, one stamp: the workers' page says how it ended
            summary = await clean_all()
            ctx.note(**summary)
        logger.info("[AuditWordsCleanup] done: %d rows of room tools read, %d cleaned", summary["rows"], summary["cleaned"])
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001: a start must not die on a cleaning
        logger.error("[AuditWordsCleanup] stopped: %s: %s", type(exc).__name__, exc)
