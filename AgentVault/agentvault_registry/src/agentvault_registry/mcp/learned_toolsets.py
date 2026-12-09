"""The learned tool listing (V0683 83-SB): the tool groups an account's MCP sessions loaded or used, listed for that account
at its next start when it asks for it (?mode=learned, or the X-MCP-Mode: learned header).

What is recorded, per account (the developer a key or developer token names; a call made with an agent token counts for
the agent's owner):
- a group a call enables (enableToolset), and the group of a tool reached through invokeTool;
- nothing for a search, a description or a listing: only a load or a use counts;
- a direct call of a tool keeps the last use of its learned groups fresh, at most once a day per group (a direct call
  reaches only a listed tool, so it never adds a group);
- disableToolset removes the named groups (an empty list removes them all);
- a group unused for KEEP_DAYS days is no longer listed, and is deleted at the account's next record.
One row per account and group: first and last use and a count. No tool name, argument or answer of a call is kept.

The listing is a preference, never an authorization boundary: every tool stays callable through invokeTool whatever is
listed. MCP_LEARNED_TOOLSETS=off stops the recording and the reading: ?mode=learned then lists the gateway listing (the
core tools and the six gateway tools), the session's own selection and any ?toolsets= named; default on. When the store
does not answer a read, the listing is the same and says so (GET /mcp/tools: learned_status "failed").

Every recording function here swallows its own failure (logged, never raised): a listing preference must never change
the answer of the call that carried it. The server waits for a recording at most NOTE_WAIT_S (note_call_bounded,
note_selection_bounded); a slower store holds no answer longer, and the recording goes on after it. While RUNNING_MAX
recordings are running in the process, a new one is skipped, never queued, and counted (mcp_learned_toolsets_skipped_total):
the call's answer does not wait for it.
"""
from __future__ import annotations

import asyncio
import datetime as _dt
import logging
import os
import re
from typing import Any, Dict, Iterable, Optional, Set, Tuple

from sqlalchemy import text

from ..database import get_db_context
from .auth_bridge import MCPAuthError, MCPAuthUnavailable, authenticate_mcp_token
from .tool_categories import PUBLIC_OVERLAY_BUCKETS, bare_name, expand_selection, get_category

logger = logging.getLogger(__name__)

TABLE = "mcp_learned_toolsets"
KEEP_DAYS = 60
FRESH_EVERY = _dt.timedelta(days=1)
# core is always listed; misc means the category map has fallen behind the catalog: neither is a group to learn
NOT_LEARNED = frozenset({"core", "misc"})
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_FRESH_SEEN_MAX = 20000
_fresh_seen: Dict[Tuple[str, str], _dt.date] = {}   # (caller, groups) -> the day of its last attempt
# How a learned listing found its groups (GET /mcp/tools reports it as learned_status): read from the account's rows;
# none for no credential; none while MCP_LEARNED_TOOLSETS=off; none because the store did not answer.
READ, ANONYMOUS, OFF, FAILED = "read", "anonymous", "off", "failed"
# The longest a call's answer waits for its recording. A recording still running then goes on (it is kept referenced in
# _running until it ends); the answer does not wait for it, so a client that times out never resends a call that ran.
NOTE_WAIT_S = 1.0
# The most recordings running at once in this process (each one that outlived its wait stays here until it ends). Past it
# a recording is skipped and counted, so a slow store never gathers an unbounded number of them.
RUNNING_MAX = 256
_running: Set["asyncio.Future[None]"] = set()

try:
    from prometheus_client import Counter as _Counter

    SKIPPED_TOTAL = _Counter(
        "mcp_learned_toolsets_skipped_total",
        "Learned tool listing recordings skipped because RUNNING_MAX recordings were already running in the process",
    )
except Exception:  # pragma: no cover - metrics are best-effort
    SKIPPED_TOTAL = None


def enabled() -> bool:
    return (os.getenv("MCP_LEARNED_TOOLSETS") or "on").strip().lower() != "off"


def _now(now: Optional[_dt.datetime] = None) -> _dt.datetime:
    return now or _dt.datetime.now(_dt.timezone.utc)


def _cutoff(now: _dt.datetime) -> _dt.datetime:
    return now - _dt.timedelta(days=KEEP_DAYS)


def _groups(names: Iterable[str]) -> Set[str]:
    """The names a selection stores: an old bucket name becomes the families it became, core is never stored."""
    return {n for n in expand_selection(n for n in names if isinstance(n, str)) if _NAME.match(n) and n not in NOT_LEARNED}


def freshness_groups(tool_name: str) -> Set[str]:
    """Every learned name that lists this tool: its group and each preset that holds it (an old bucket name is stored as
    the families it became, so it is never a learned name)."""
    bare = bare_name(tool_name)
    out = {get_category(tool_name)} - NOT_LEARNED
    out |= {name for name, (_desc, members) in PUBLIC_OVERLAY_BUCKETS.items() if bare in members}
    return out


# ── the store ─────────────────────────────────────────────────────────────────────────────────────────────────────────
async def learned_groups(db: Any, developer_id: int, *, now: Optional[_dt.datetime] = None) -> Set[str]:
    rows = await db.execute(text(f"SELECT toolset FROM {TABLE} WHERE developer_id = :d AND last_used_at >= :cutoff"),
                            {"d": developer_id, "cutoff": _cutoff(_now(now))})
    return {r[0] for r in rows}


async def record(db: Any, developer_id: int, groups: Iterable[str], *, now: Optional[_dt.datetime] = None) -> None:
    """Each group's use: the first use stays, the last use and the count move. A group unused for KEEP_DAYS days is
    deleted first, so learning it again starts it afresh."""
    now = _now(now)
    names = sorted({g for g in groups if isinstance(g, str) and _NAME.match(g) and g not in NOT_LEARNED})
    if not names:
        return
    await db.execute(text(f"DELETE FROM {TABLE} WHERE developer_id = :d AND last_used_at < :cutoff"),
                     {"d": developer_id, "cutoff": _cutoff(now)})
    for name in names:
        await db.execute(text(
            f"INSERT INTO {TABLE} (developer_id, toolset, first_used_at, last_used_at, use_count) "
            "VALUES (:d, :g, :now, :now, 1) "
            f"ON CONFLICT (developer_id, toolset) DO UPDATE SET last_used_at = EXCLUDED.last_used_at, "
            f"use_count = {TABLE}.use_count + 1"), {"d": developer_id, "g": name, "now": now})
    await db.commit()


async def forget(db: Any, developer_id: int, groups: Optional[Iterable[str]]) -> int:
    """Remove the named groups; None removes every group of the account."""
    if groups is None:
        res = await db.execute(text(f"DELETE FROM {TABLE} WHERE developer_id = :d"), {"d": developer_id})
    else:
        names = sorted(set(groups))
        if not names:
            return 0
        res = await db.execute(text(f"DELETE FROM {TABLE} WHERE developer_id = :d AND toolset = ANY(:g)"),
                               {"d": developer_id, "g": names})
    await db.commit()
    return res.rowcount or 0


async def refresh(db: Any, developer_id: int, groups: Iterable[str], *, now: Optional[_dt.datetime] = None) -> int:
    """A direct call's use: the last use of the account's learned groups among these, when it is a day old or older. A
    group already dropped (unused KEEP_DAYS days) stays dropped."""
    now = _now(now)
    names = sorted(set(groups))
    if not names:
        return 0
    res = await db.execute(text(
        f"UPDATE {TABLE} SET last_used_at = :now WHERE developer_id = :d AND toolset = ANY(:g) "
        "AND last_used_at < :stale_before AND last_used_at >= :cutoff"),
        {"d": developer_id, "g": names, "now": now, "stale_before": now - FRESH_EVERY, "cutoff": _cutoff(now)})
    await db.commit()
    return res.rowcount or 0


# ── whose account a call counts for ───────────────────────────────────────────────────────────────────────────────────
async def _account(db: Any, ctx: Any) -> Optional[int]:
    kind = getattr(ctx, "auth_type", "anonymous")
    if kind == "developer":
        return getattr(ctx, "developer_id", None)
    if kind == "agent" and getattr(ctx, "agent_id", None) is not None:
        row = (await db.execute(text("SELECT creator_developer_id FROM agents WHERE id = :a"),
                                {"a": ctx.agent_id})).first()
        return row[0] if row else None
    return None


def _caller_key(token: Optional[str], ctx: Any) -> str:
    """Who a call ran as, without a lookup: the developer or agent its context names, else its credential's hash."""
    kind = getattr(ctx, "auth_type", "anonymous")
    if kind == "developer" and getattr(ctx, "developer_id", None) is not None:
        return f"developer:{ctx.developer_id}"
    if kind == "agent" and getattr(ctx, "agent_id", None) is not None:
        return f"agent:{ctx.agent_id}"
    from .mcp_tasks import ctx_hash
    return "credential:" + ctx_hash(token)


async def _account_for(db: Any, token: Optional[str], ctx: Any = None) -> Optional[int]:
    if ctx is None or getattr(ctx, "auth_type", "anonymous") == "anonymous":
        if not token:
            return None
        ctx = await authenticate_mcp_token(token, db)
    return await _account(db, ctx)


# ── what the server calls ─────────────────────────────────────────────────────────────────────────────────────────────
async def listing(token: Optional[str]) -> Tuple[Set[str], str]:
    """The learned groups of the caller's account for ?mode=learned, and how they were found (READ, ANONYMOUS, OFF or
    FAILED: the store did not answer, logged, and the listing goes on without them). A credential this registry does not
    take: MCPAuthError (an empty learned listing would read as "nothing learned"); MCPAuthUnavailable when the credential
    store did not answer the credential check."""
    if not enabled():
        return set(), OFF
    if not token:
        return set(), ANONYMOUS
    refused: Optional[Exception] = None
    async with get_db_context() as db:
        try:
            ctx = await authenticate_mcp_token(token, db)
        except (MCPAuthError, MCPAuthUnavailable) as exc:
            refused = exc       # raised once the database context has closed: a refused credential is no database error
        else:
            try:
                developer_id = await _account(db, ctx)
                groups = await learned_groups(db, developer_id) if developer_id is not None else set()
            except Exception as exc:  # noqa: BLE001 — a listing preference never takes the listing down
                logger.warning("mcp.learned_toolsets: the learned groups were not read (%s); listed without them",
                               type(exc).__name__)
                return set(), FAILED
    if refused is not None:
        raise refused
    if developer_id is None:
        raise MCPAuthError("Authentication required: a learned listing (mode=learned) lists for the account of a "
                           "credential this registry accepts; this one was not accepted")
    return groups, READ


async def listing_groups(token: Optional[str]) -> Set[str]:
    """The learned groups alone (see listing)."""
    return (await listing(token))[0]


async def note_selection(token: Optional[str], names: Any, *, enable: bool) -> None:
    """enableToolset or disableToolset succeeded: record or remove its groups for the caller's account."""
    if not enabled() or not token or not isinstance(names, list):
        return
    try:
        async with get_db_context() as db:
            developer_id = await _account_for(db, token)
            if developer_id is None:
                return
            if enable:
                await record(db, developer_id, _groups(names))
            else:
                await forget(db, developer_id, _groups(names) if names else None)
    except Exception as exc:  # noqa: BLE001 — a listing preference never changes the answer
        logger.warning("mcp.learned_toolsets: the selection was not recorded (%s)", type(exc).__name__)


async def note_call(token: Optional[str], tool_name: str, ctx: Any = None, *, via_invoke: bool,
                    now: Optional[_dt.datetime] = None) -> None:
    """A call that ran: through invokeTool its tool's group is learned; a direct call keeps its learned groups fresh, at
    most once a day per caller and group in this process (and once a day in the table)."""
    if not enabled() or not token:
        return
    try:
        if via_invoke:
            groups = {get_category(tool_name)} - NOT_LEARNED
            if not groups:
                return
            async with get_db_context() as db:
                developer_id = await _account_for(db, token, ctx)
                if developer_id is not None:
                    await record(db, developer_id, groups, now=now)
            return
        groups = freshness_groups(tool_name)
        if not groups:
            return
        key = (_caller_key(token, ctx), ",".join(sorted(groups)))
        today = _now(now).date()
        if _fresh_seen.get(key) == today:
            return
        if len(_fresh_seen) >= _FRESH_SEEN_MAX:
            _fresh_seen.clear()
        _fresh_seen[key] = today            # one attempt a day, kept or failed: a failing store is not asked per call
        async with get_db_context() as db:
            developer_id = await _account_for(db, token, ctx)
            if developer_id is not None:
                await refresh(db, developer_id, groups, now=now)
    except Exception as exc:  # noqa: BLE001 — a listing preference never changes the answer
        logger.warning("mcp.learned_toolsets: the use of %s was not recorded (%s)", bare_name(tool_name),
                       type(exc).__name__)


# ── what the server awaits ────────────────────────────────────────────────────────────────────────────────────────────
async def _within_wait(recording: Any, what: str) -> None:
    """Wait for a recording at most NOTE_WAIT_S; past that it goes on, and nothing it raises reaches the caller. While
    RUNNING_MAX recordings are running, this one is skipped (counted) and never starts."""
    if len(_running) >= RUNNING_MAX:
        recording.close()      # never started: closed, so it is not reported as never awaited
        if SKIPPED_TOTAL is not None:
            SKIPPED_TOTAL.inc()
        logger.debug("mcp.learned_toolsets: %s skipped, %d recordings already running", what, len(_running))
        return
    task = asyncio.ensure_future(recording)
    _running.add(task)
    task.add_done_callback(_running.discard)
    try:
        await asyncio.wait_for(asyncio.shield(task), NOTE_WAIT_S)
    except asyncio.TimeoutError:
        logger.info("mcp.learned_toolsets: %s goes on past the %.1f s wait", what, NOTE_WAIT_S)
    except Exception as exc:  # noqa: BLE001 — a listing preference never changes the answer
        logger.warning("mcp.learned_toolsets: %s failed (%s)", what, type(exc).__name__)


async def note_call_bounded(token: Optional[str], tool_name: str, ctx: Any = None, *, via_invoke: bool) -> None:
    """note_call, waited for at most NOTE_WAIT_S."""
    if not enabled() or not token:
        return
    await _within_wait(note_call(token, tool_name, ctx, via_invoke=via_invoke), f"the use of {bare_name(tool_name)}")


async def note_selection_bounded(token: Optional[str], names: Any, *, enable: bool) -> None:
    """note_selection, waited for at most NOTE_WAIT_S."""
    if not enabled() or not token:
        return
    await _within_wait(note_selection(token, names, enable=enable), "the selection")
