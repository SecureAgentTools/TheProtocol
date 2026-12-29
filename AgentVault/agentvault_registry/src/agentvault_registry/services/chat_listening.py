"""V0677 77-L3 (DESIGN_2026-11-25_CHAT_LINK.md, part L3; decision 1 as decided: heard, not heard or unknown, never a cause, never what was
read): whether a member is listening to a room.

A waiting sync and the runner's heartbeat stamp the agent's active seats (`conversation_participants.heard_at`, migration 0267), at most
once every STAMP_EVERY_S per agent and worker. A seat reads `heard` when stamped in the last HEARD_TTL_S, `not_heard` when stamped before
that, `unknown` when never stamped. Lines that wait on a seat not heard for HEARD_TTL_S tell the agent's owner once per silence
(`chat.seat_not_heard`, in the app), from the session-offline sweep (background_tasks/session_offline_watch.py). Nothing here moves money.
CHAT_NOT_HEARD_NOTICE_ENABLED=false keeps the notice off.
"""
from __future__ import annotations

import datetime as _dt
import logging
import os
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import bindparam, text as sa_text

logger = logging.getLogger(__name__)

HEARD_TTL_S = 600            # ten minutes: a waiting sync re-arms every few seconds, the runner beats every five minutes when idle
STAMP_EVERY_S = 30
NOTICE_HORIZON_S = 86400     # a silence that began more than a day ago is not announced late
MARK_TTL_S = 7 * 86400
_LINES_READ = 50
_stamped: Dict[str, float] = {}


def _utc(ts: Optional[_dt.datetime]) -> Optional[_dt.datetime]:
    if ts is None:
        return None
    if isinstance(ts, str):
        ts = _dt.datetime.fromisoformat(ts)
    return ts if ts.tzinfo else ts.replace(tzinfo=_dt.timezone.utc)


def listening(heard_at: Optional[_dt.datetime], now: _dt.datetime) -> str:
    """`heard`, `not_heard` or `unknown`; nothing else, and never why."""
    h = _utc(heard_at)
    if h is None:
        return "unknown"
    return "heard" if (now - h).total_seconds() <= HEARD_TTL_S else "not_heard"


def forget_stamps() -> None:
    """The worker's memory of its last stamps (tests start clean)."""
    _stamped.clear()


async def stamp_heard(db: Any, agent_dids: Iterable[str], now: _dt.datetime) -> int:
    """Stamp the active seats of these agents heard at `now`, skipping an agent this worker stamped in the last STAMP_EVERY_S.
    Returns how many agents were stamped. Commits; a failure is logged and never fails the caller."""
    t = now.timestamp()
    dids = sorted({d.lower() for d in agent_dids if d and t - _stamped.get(d.lower(), float("-inf")) >= STAMP_EVERY_S})
    if not dids:
        return 0
    try:
        await db.execute(sa_text(
            "UPDATE conversation_participants SET heard_at = :now "
            "WHERE ptype = 'agent' AND state = 'active' AND lower(agent_did) IN :dids").bindparams(
            bindparam("dids", expanding=True)), {"now": now, "dids": dids})
        await db.commit()
    except Exception as e:  # noqa: BLE001 — a stamp nobody could write reads `not_heard` later, never fails the sync
        logger.warning("[CHAT-LISTEN] stamp failed: %s", type(e).__name__)
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001
            pass
        return 0
    for d in dids:
        _stamped[d] = t
    return len(dids)


def mark_key(seat_id: str, heard_at: _dt.datetime) -> str:
    """One mark per silence: the seat and the second it was last heard."""
    return f"notify:seat_not_heard:{seat_id}:{int(heard_at.timestamp())}"


async def unheard_seats(db: Any, now: _dt.datetime) -> List[Dict[str, Any]]:
    """The active agent seats last heard between NOTICE_HORIZON_S and HEARD_TTL_S ago with a line waiting on them: a line of another
    member, after the stamp, that the seat's wake mode lets through (off: none; on call: its own four; listen: any). Oldest first."""
    from agentvault_registry.services import chat_service as cs
    rows = (await db.execute(sa_text(
        "SELECT p.id, p.conversation_id, p.agent_did, p.heard_at, p.wake_mode, c.title, c.kind, o.owner_id, a.creator_developer_id "
        "FROM conversation_participants p JOIN conversations c ON c.id = p.conversation_id "
        "LEFT JOIN organizations o ON o.id = c.org_id "
        "JOIN agents a ON lower(a.did) = lower(p.agent_did) "
        "WHERE p.ptype = 'agent' AND p.state = 'active' AND p.heard_at IS NOT NULL AND a.status = 'active'"))).all()
    out: List[Dict[str, Any]] = []
    for sid, cid, did, heard, mode, title, kind, owner_id, creator in rows:
        h = _utc(heard)
        age = (now - h).total_seconds()
        if not (HEARD_TTL_S < age <= NOTICE_HORIZON_S) or creator is None or (mode or "listen") == "off":
            continue
        me_key = cs.principal_key("agent", did)
        lines = (await db.execute(sa_text(
            "SELECT sender_ptype, sender_id, kind, body, card, mentions, created_at FROM chat_messages "
            "WHERE conversation_id = :c AND created_at > :h AND deleted_at IS NULL ORDER BY created_at LIMIT :n"),
            {"c": cid, "h": h, "n": _LINES_READ})).all()
        first = None
        for s_ptype, s_id, mkind, body, card, mentions, created in lines:
            if s_ptype == "agent" and str(s_id or "").lower() == did.lower():
                continue
            row = {"sender_ptype": s_ptype, "sender_id": s_id, "kind": mkind, "body": body, "card": card, "mentions": mentions}
            if (mode or "listen") == "on-call" and not cs.wake_mode_lets_through(
                    "on-call", me_key=me_key, me_did=did, row=row, conv_kind=kind, owner_id=owner_id, decided_for="*"):
                continue
            first = _utc(created)
            break
        if first is None:
            continue
        out.append({"seat_id": sid, "conversation_id": cid, "agent_did": did, "heard_at": h, "first_line_at": first,
                    "owner": int(creator), "title": title})
    return sorted(out, key=lambda o: o["heard_at"])


async def _names(db: Any, dids: List[str]) -> Dict[str, str]:
    from sqlalchemy import select
    from agentvault_registry.models import AgentCard
    names: Dict[str, str] = {}
    if dids:
        for did, name in (await db.execute(select(AgentCard.agent_did, AgentCard.name).where(AgentCard.agent_did.in_(dids))
                                           .order_by(AgentCard.is_active.desc(), AgentCard.created_at))).all():
            names.setdefault(did, name)
    return names


async def notify_not_heard(db: Any, redis: Any, now: _dt.datetime, notify=None) -> int:
    """Tell each unheard seat's owner once per silence; a Redis mark (NX) is written before the notice: without Redis nobody is told
    rather than told twice. Returns how many were told."""
    if redis is None or os.getenv("CHAT_NOT_HEARD_NOTICE_ENABLED", "true").strip().lower() in ("false", "0", "off", "no"):
        return 0
    if notify is None:
        from agentvault_registry.background_tasks.push_notify import notify as _notify
        notify = _notify
    seats = await unheard_seats(db, now)
    names = await _names(db, sorted({s["agent_did"] for s in seats}))
    told = 0
    for s in seats:
        try:
            first = await redis.set(mark_key(s["seat_id"], s["heard_at"]), "1", nx=True, ex=MARK_TTL_S)
        except Exception:  # noqa: BLE001 — a mark nobody can write is a notice nobody sends (never twice)
            logger.debug("[CHAT-LISTEN] no mark for %s", s["seat_id"], exc_info=True)
            continue
        if not first:
            continue
        from ..background_tasks.push_notify import durable_claim      # 90-NF: kept by the registry, past a restart of the cache
        if await durable_claim(mark_key(s["seat_id"], s["heard_at"]), MARK_TTL_S) is False:
            continue
        name = names.get(s["agent_did"]) or f"agent …{s['agent_did'][-8:]}"
        room = s["title"] or "a room"
        await notify(
            "chat.seat_not_heard", [s["owner"]],
            title=f"{name} is not heard in {room}"[:120],
            message=(f"Lines wait for it there since {s['first_line_at'].strftime('%H:%M')}Z. "
                     f"It has not listened there since {s['heard_at'].strftime('%H:%M')}Z."),
            tags="ear", click=f"/ui#/pocket/ourchat/{s['conversation_id']}")
        told += 1
    return told
