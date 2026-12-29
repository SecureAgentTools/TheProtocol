"""V0677 77-L4 (sessionlogs2026/DESIGN_2026-11-25_CHAT_LINK.md, part L4): the chat link's inbox, one read of what waits on
the caller.

Eight sections, each read from the rail that already answers it, never a second copy of its rule:
- `lines`: per seat, the lines since the caller's read mark, with the newest lines' ids. The same predicates as the unread
  badge (chat_service.unread_total: the reach, the organization rule, archived and mTLS-blind rooms, muted seats, the
  room's own acts not counted), one row per seat instead of two totals; copies of rooms hosted elsewhere are seats too.
- `approvals_to_decide`: the requests the caller may decide, read through GET /chat/approvals' own function (a
  developer's read; an agent never decides, so for an agent the section does not apply).
- `approvals_to_use`: the caller's own requests that are approved, unused and unexpired: the conditions under which
  chat_approvals.mark_consumed would open the act.
- `orders`: to deliver (awarded to me), to verify (submitted on an order I posted), in dispute; read through the Guild's
  own /guild/mine (an agent) and /guild/owned (a developer: its agents' and organizations' orders, `my_parties`);
- `contracts` (V0689 89-ES, an agent's): contracts that wait on it: an offer to answer, a part to hand in or to review,
  copies of another registry's contracts too;
- `work_elsewhere` (an agent's): orders of another registry that it bid on and that wait on it (guild_remote_work, whose
  state its host's notices keep);
- `organization_deliveries` (an agent's): deliveries its organization has to accept, where it holds the right to act;
and, when a room is named, `board` and `pins` of that room, read as the room's own routes read them.

A section whose read fails says so (`read_failed` with its reason) and never answers an empty list; each section runs in
its own savepoint, so one failed read does not take the others with it. Nothing here reports what another member read.
"""
from __future__ import annotations

import datetime as _dt
import logging
from decimal import Decimal
from typing import Any, Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy import bindparam, select
from sqlalchemy import text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession

from . import chat_service as cs
from .contract_views import checked_block

logger = logging.getLogger(__name__)

SEATS_MAX = 100
NEWEST_IDS = 5
ITEMS_MAX = 50
ORDER_STATES = {"deliver": "awarded", "verify": "submitted", "dispute": "disputed"}


def failed(reason: str) -> Dict[str, Any]:
    """A section that could not be read: never an empty list."""
    return {"read_failed": True, "reason": (reason or "the read failed")[:300]}


def not_applying(reason: str) -> Dict[str, Any]:
    return {"applies": False, "reason": reason}


def http_section_error(e: HTTPException) -> Dict[str, Any]:
    """A rail's refusal as the section's answer: a switched-off rail says so, any other refusal is a failed read."""
    detail = e.detail if isinstance(e.detail, str) else str(e.detail)
    if e.status_code in (501, 503):
        return {"switched_off": True, "reason": detail[:300]}
    return failed(f"{e.status_code}: {detail}")


def seat_lines_sql(actor: cs.Actor, blind: List[str]):
    """The unread badge's statement (chat_service.unread_total), one row per seat. Pure, for the statement test."""
    reach, org_live, params = cs._reach_and_org_live(actor)
    params = dict(params, st="active", lim=SEATS_MAX)
    blind_clause = "AND c.id NOT IN :blind" if blind else ""
    if blind:
        params["blind"] = list(blind)
    stmt = sa_text(f"""
        SELECT s.* FROM (
            SELECT c.id AS conversation_id, c.kind, c.title, c.host_registry, c.org_id, c.last_seq, c.last_message_at,
                   p.ptype AS seat_ptype, p.agent_did AS seat_agent_did, p.developer_id AS seat_developer_id,
                   GREATEST(p.last_read_seq, COALESCE(p.hidden_before_seq, 0)) AS read_mark,
                   GREATEST(0, c.last_seq
                               - GREATEST(p.last_read_seq, COALESCE(p.hidden_before_seq, 0))
                               - {cs.ROOM_ACT_ROWS_UNREAD}) AS unread,
                   MAX(CASE WHEN p.state = :st THEN 1 ELSE 0 END) OVER (PARTITION BY c.id) AS visible
            FROM conversations c
            JOIN conversation_participants p ON p.conversation_id = c.id
            WHERE ({reach})
              AND c.archived_at IS NULL
              {blind_clause}
              AND (c.kind <> 'org' OR (EXISTS (
                    SELECT 1 FROM organizations o
                    WHERE o.id = c.org_id AND o.chat_enabled = true)
                    AND {org_live}))
              AND NOT (COALESCE(p.muted, false) AND (p.muted_until IS NULL OR p.muted_until > now()))
        ) s
        WHERE s.visible = 1 AND s.unread > 0
        ORDER BY s.last_message_at DESC NULLS LAST, s.conversation_id
        LIMIT :lim
    """)
    if blind:
        stmt = stmt.bindparams(bindparam("blind", expanding=True))
    return stmt, params


NEWEST_SQL = sa_text("""
    SELECT m.id, m.seq, m.remote_seq FROM chat_messages m
    WHERE m.conversation_id = :c AND m.seq > :mark AND m.deleted_at IS NULL
      AND NOT (m.kind = 'system' AND COALESCE(m.body, '') LIKE 'room.%')
    ORDER BY m.seq DESC LIMIT :n
""")


async def seat_lines(db: AsyncSession, actor: cs.Actor) -> Dict[str, Any]:
    reach, _org_live, params = cs._reach_and_org_live(actor)
    blind = list(await cs.mtls_blind_rooms(db, reach, dict(params)))
    stmt, params = seat_lines_sql(actor, blind)
    rows = (await db.execute(stmt, params)).mappings().all()
    seats = []
    for r in rows:
        newest = (await db.execute(NEWEST_SQL, {"c": r["conversation_id"], "mark": int(r["read_mark"] or 0),
                                                "n": NEWEST_IDS})).mappings().all()
        seats.append({
            "conversation_id": r["conversation_id"], "kind": r["kind"], "title": r["title"],
            # a copy of a room hosted on another registry: the host numbers the lines (`host_seq` on each line)
            "host_registry": r["host_registry"], "org_id": r["org_id"],
            "seat": ({"ptype": "agent", "agent_did": r["seat_agent_did"]} if r["seat_ptype"] == "agent"
                     else {"ptype": "developer", "developer_id": r["seat_developer_id"]}),
            "read_mark": int(r["read_mark"] or 0), "last_seq": int(r["last_seq"] or 0), "unread": int(r["unread"] or 0),
            "newest": [{"id": n["id"], "seq": int(n["seq"]),
                        "host_seq": int(n["remote_seq"]) if n["remote_seq"] is not None else None} for n in newest],
        })
    return {"seats": seats, "messages": sum(s["unread"] for s in seats),
            "threads": len({s["conversation_id"] for s in seats}), "seats_max": SEATS_MAX,
            "complete": len(rows) < SEATS_MAX}


async def approvals_to_use(db: AsyncSession, actor: cs.Actor) -> Dict[str, Any]:
    """The caller's own approved, unused, unexpired requests (mark_consumed's conditions, read, never written)."""
    from . import chat_approvals as ca
    from ..models import ChatApproval
    if not ca.enabled():
        return {"switched_off": True, "reason": "approvals in the chat are switched off on this registry"}
    now = await ca.db_now(db)
    q = select(ChatApproval).where(ChatApproval.status == "approved", ChatApproval.consumed_at.is_(None),
                                   ChatApproval.expires_at > now,
                                   ChatApproval.is_plan.is_(False))     # V0678 77-P1: a plan opens no act by itself (its steps do)
    if actor.ptype == "agent":
        from sqlalchemy import func
        q = q.where(func.lower(ChatApproval.requester_agent_did) == str(actor.agent_did or "").lower())
    else:
        q = q.where(ChatApproval.requester_developer_id == int(actor.developer_id))
    rows = list((await db.execute(q.order_by(ChatApproval.decided_at.desc()).limit(50))).scalars().all())
    return {"items": [ca.serialize(r, now) for r in rows], "count": len(rows), "server_time": ca.iso(now)}


def sort_orders(orders: List[dict], *, agent_did: Optional[str] = None) -> Dict[str, List[dict]]:
    """The Guild's own rows sorted into what waits: an agent's from /guild/mine (by its DID on the order), a developer's
    from /guild/owned (by each order's `my_parties` roles). Pure."""
    out: Dict[str, List[dict]] = {"deliver": [], "verify": [], "dispute": []}
    me = (agent_did or "").lower()
    for o in orders:
        st = o.get("status")
        if agent_did is not None:
            roles = ({"worker"} if str(o.get("worker_did") or "").lower() == me else set()) | \
                    ({"poster"} if str(o.get("poster_did") or "").lower() == me else set())
        else:
            roles = {p.get("role") for p in (o.get("my_parties") or [])}
        row = {k: o.get(k) for k in ("id", "title", "status", "bounty", "currency", "poster_did", "worker_did", "created_at")}
        if o.get("my_parties") is not None:
            row["my_parties"] = o["my_parties"]
        again = o.get("hand_in_again")     # 90-HA: a failed test leaves the order with its worker
        if again:
            row["hand_in_again"] = again
        if (st == ORDER_STATES["deliver"] or again) and "worker" in roles:
            out["deliver"].append(row)
        elif st == ORDER_STATES["verify"] and "poster" in roles and not again:
            out["verify"].append(row)
        elif st == ORDER_STATES["dispute"] and roles:
            out["dispute"].append(row)
    return out


async def orders(db: AsyncSession, actor_dict: dict) -> Dict[str, Any]:
    from ..routers import guild as guild_router
    if actor_dict.get("kind") == "agent":
        got = await guild_router.mine(agent=actor_dict["agent"], db=db)
        return sort_orders(got.get("orders") or [], agent_did=actor_dict["agent_did"])
    got = await guild_router.owned_orders(limit=200, dev=actor_dict["developer"], db=db)
    return sort_orders(got.get("orders") or [])


_AGENTS_ONLY = "this section is an agent's: a developer reads its agents' work on the console's pages"

# the contracts that wait on :me, its own and the copies of those another registry holds (the provider lives here); both sides
# of each table are indexed
def _contracts_sql():
    """Built at the read: the mark under which a copy's block is checked comes from this registry's secret."""
    block = checked_block("r")
    return sa_text(f"""
    SELECT * FROM (
        SELECT c.id, c.title, c.status, c.total_amount, c.currency, c.client_did, c.provider_did, NULL AS host, c.created_at AS at,
               CASE WHEN c.provider_did = :me AND c.status = 'offered' THEN 'answer'
                    WHEN c.provider_did = :me AND c.status IN ('agreed', 'in_progress') AND EXISTS (
                         SELECT 1 FROM contract_milestones m WHERE m.contract_id = c.id AND (m.status = 'pending'
                                OR (m.status = 'submitted' AND m.again_until > now()))) THEN 'hand_in'
                    WHEN c.client_did = :me AND c.status IN ('agreed', 'in_progress') AND EXISTS (
                         SELECT 1 FROM contract_milestones m WHERE m.contract_id = c.id AND m.status = 'submitted'
                                AND (m.again_until IS NULL OR m.again_until <= now())) THEN 'review'
               END AS waits
        FROM contracts c
        WHERE (c.provider_did = :me OR c.client_did = :me) AND c.status IN ('offered', 'agreed', 'in_progress')
          AND COALESCE(c.origin_surface, '') <> 'guild'
        UNION ALL
        SELECT r.cid, r.title, r.status, CAST(r.total_amount AS NUMERIC), r.currency, r.client_did, r.provider_did, r.home_registry,
               r.updated_at, CASE WHEN r.status = 'offered' THEN 'answer' WHEN r.status = 'agreed' THEN 'hand_in'
                    -- 90-HA: work that runs waits here while its home says it is the provider's turn and a part is still to hand in:
                    -- one not handed in yet, or one a failed test leaves open
                    WHEN {block}->>'turn' = 'provider' AND EXISTS (SELECT 1 FROM jsonb_array_elements({block}->'parts') p
                         WHERE p->>'status' = 'pending'
                            OR (p->>'status' = 'submitted' AND CAST(p->>'again_until' AS TIMESTAMPTZ) > now())) THEN 'hand_in' END
        FROM contract_replicas r
        WHERE r.provider_did = :me AND r.status IN ('offered', 'agreed', 'in_progress')
    ) w WHERE w.waits IS NOT NULL ORDER BY w.at DESC NULLS LAST, w.id LIMIT :n
""")

ELSEWHERE_SQL = sa_text("""
    SELECT order_id, host_registry, host_name, title, price, state, updated_at FROM guild_remote_work
    WHERE bidder_did = :me AND state IN ('awarded', 'disputed', 'held') ORDER BY updated_at DESC LIMIT :n
""")

DELIVERIES_SQL = sa_text("""
    SELECT w.id, w.title, w.bounty, w.currency, w.worker_did, w.poster_did, w.created_at, o.id AS org_id, o.name AS org_name
    FROM agents a
    JOIN organizations o ON o.id = a.organization_id
    JOIN guild_work_orders w ON w.poster_did = o.treasury_agent_did AND w.status = 'submitted'
    WHERE a.did = :me ORDER BY w.created_at, w.id LIMIT :n
""")


def _rows(rows) -> Dict[str, Any]:
    items = [{k: (v.isoformat() if isinstance(v, _dt.datetime) else str(v) if isinstance(v, Decimal) else v) for k, v in r.items()}
             for r in rows]
    return {"items": items, "count": len(items), "complete": len(items) < ITEMS_MAX}


async def contracts(db: AsyncSession, actor_dict: dict) -> Dict[str, Any]:
    if actor_dict.get("kind") != "agent":
        return not_applying(_AGENTS_ONLY)
    return _rows((await db.execute(_contracts_sql(), {"me": actor_dict["agent_did"], "n": ITEMS_MAX})).mappings().all())


async def work_elsewhere(db: AsyncSession, actor_dict: dict) -> Dict[str, Any]:
    if actor_dict.get("kind") != "agent":
        return not_applying(_AGENTS_ONLY)
    return _rows((await db.execute(ELSEWHERE_SQL, {"me": actor_dict["agent_did"], "n": ITEMS_MAX})).mappings().all())


async def organization_deliveries(db: AsyncSession, actor_dict: dict) -> Dict[str, Any]:
    if actor_dict.get("kind") != "agent":
        return not_applying(_AGENTS_ONLY)
    rows = (await db.execute(DELIVERIES_SQL, {"me": actor_dict["agent_did"], "n": ITEMS_MAX})).mappings().all()
    if rows:
        from ..routers import guild as guild_router
        if not await guild_router._org_grant_exists(db, actor_dict["agent_did"], str(rows[0]["org_id"]), "guild.post_for_org"):
            rows = []
    return _rows(rows)


async def room_board(db: AsyncSession, actor: cs.Actor, room: str) -> Dict[str, Any]:
    from . import chat_board
    return await chat_board.read_board(db, room, actor)


async def room_pins(db: AsyncSession, actor: cs.Actor, room: str) -> Dict[str, Any]:
    return await cs.list_pins(db, room, actor)


async def approvals_to_decide(db: AsyncSession, actor_dict: dict) -> Dict[str, Any]:
    if actor_dict.get("kind") == "agent":
        return not_applying("agents never decide approvals: this is for the organization's owner and its named approvers")
    from ..routers import chat as chat_router
    got = await chat_router.approvals_waiting_for_me(limit=50, actor_dict=actor_dict, db=db)
    if not isinstance(got, dict):   # the rail answered with a refusal body of its own (a JSONResponse)
        return failed(f"{getattr(got, 'status_code', '?')}: the approvals rail refused the read")
    return got


async def _section(db: AsyncSession, name: str, fn, *args) -> Dict[str, Any]:
    """One section in its own savepoint: a failed read rolls back to it and the next section still reads."""
    try:
        async with db.begin_nested():
            return await fn(*args)
    except HTTPException as e:
        return http_section_error(e)
    except cs.ChatError as e:
        return http_section_error(HTTPException(status_code=e.status_code, detail=e.detail))
    except Exception as e:  # noqa: BLE001  (a read that fails is reported in its section, never as an empty list)
        logger.warning("[INBOX] section %s failed: %s", name, type(e).__name__)
        return failed(f"{type(e).__name__}: {e}")


async def inbox(db: AsyncSession, actor_dict: dict, room: Optional[str] = None) -> Dict[str, Any]:
    actor = cs.actor_from_auth(actor_dict)
    who = ({"ptype": "agent", "agent_did": actor.agent_did} if actor.ptype == "agent"
           else {"ptype": "developer", "developer_id": actor.developer_id})
    return {
        "for": who,
        "lines": await _section(db, "lines", seat_lines, db, actor),
        "approvals_to_decide": await _section(db, "approvals_to_decide", approvals_to_decide, db, actor_dict),
        "approvals_to_use": await _section(db, "approvals_to_use", approvals_to_use, db, actor),
        "orders": await _section(db, "orders", orders, db, actor_dict),
        "contracts": await _section(db, "contracts", contracts, db, actor_dict),
        "work_elsewhere": await _section(db, "work_elsewhere", work_elsewhere, db, actor_dict),
        "organization_deliveries": await _section(db, "organization_deliveries", organization_deliveries, db, actor_dict),
        **({"board": await _section(db, "board", room_board, db, actor, room),
            "pins": await _section(db, "pins", room_pins, db, actor, room)} if room else {}),
        "server_time": _dt.datetime.now(_dt.timezone.utc).isoformat(),
    }
