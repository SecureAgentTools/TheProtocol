"""V0677 77-WF1 (order gwo_9868cd8c59f6ccd83a49956b; DESIGN_2026-11-25_WAVE_WORKFLOW_AND_HANDS.md, part WF1): the run of an organization's
workflow as one live card in its room.

A run names its room when its workflow is made (agent_workflows.room_id). Every step's order carries that room (the order's own
`guild.order.live` card is the Guild's), and the run keeps ONE `progress` card there: the card a session posts with postChatProgress and
keeps current with updateChatProgress (services/chat_live_cards.py holds its rules). It is posted and updated here through the same chat
service calls those routes make (chat_service.insert_message, chat_service.update_card), as the run's commissioner, the agent that started
the run: the card speaks as it, only it updates it, and the room's rules for its posts apply. Its verdict closes it: passed once every
step holds its receipt, cancelled with the run.

One writer path, like the Guild's order card (services/guild_live_card.py): the engine (services/workflows.py) asks for a refresh after its
own commit; the refresh runs in its own session, takes the run's lock for the card (an advisory lock on PostgreSQL), renders the card from the
run as it is now, and posts it (once, whatever the retries: its client_ref) or updates it in place. Best effort: a card that is not kept is
logged and the run stands. Nothing here moves money.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import bindparam, text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession

from . import chat_live_cards as lc
from . import chat_service as cs

logger = logging.getLogger(__name__)

CARD_BYTES_MAX = 7000              # under the chat service's card limit (chat_service.CARD_MAX_BYTES), with room to spare
_ENDED = ("cancelled", "refunded", "expired")


def card_client_ref(wid: str) -> str:
    """The card's one client_ref: a run posts its card once, whatever retries or races."""
    return f"wflive-{wid}"[:64]


def _step_state(s: Dict[str, Any], order_status: Optional[str]) -> Tuple[str, Optional[str]]:
    oid = s.get("order_id")
    if s.get("receipt"):
        return "done", (f"order {oid}" if oid else None)
    if s.get("parked_reason"):
        return "failed", f"parked: {s['parked_reason']}"
    if oid and order_status is None:
        return "running", "being posted"
    if oid and order_status in _ENDED:
        return "failed", f"order {oid}: {order_status}"
    if oid:
        return "running", f"order {oid}: {order_status}"
    return "pending", None


def run_card(w: Dict[str, Any], steps: List[Dict[str, Any]], orders: Dict[str, Optional[str]]) -> Dict[str, Any]:
    """The run's `progress` card: its title, its verdict (running; passed when the run is done; cancelled with it), each step's state (done
    with its receipt, running while its order runs, failed when it parked or its order ended unpaid, pending before it posts) and a note.
    Within the progress card's rules and the chat service's size, whatever the run holds. Pure."""
    rows: List[Dict[str, Any]] = []
    for s in steps:
        state, note = _step_state(s, orders.get(s.get("order_id") or ""))
        row: Dict[str, Any] = {"label": f"{s['step_key']}: {s['role']}"[:lc.STEP_LABEL_MAX], "state": state}
        if note:
            row["note"] = note[:lc.STEP_NOTE_MAX]
        rows.append(row)
    if len(rows) > lc.PROGRESS_STEPS_MAX:
        more = len(rows) - (lc.PROGRESS_STEPS_MAX - 1)
        rows = rows[:lc.PROGRESS_STEPS_MAX - 1] + [{"label": f"and {more} more steps", "state": "pending"}]
    done = sum(1 for s in steps if s.get("receipt"))
    parked = sum(1 for s in steps if s.get("parked_reason"))
    note = f"{done} of {len(steps)} steps settled"
    if parked:
        note += f"; {parked} parked, waiting for the organization"
    state = {"done": "passed", "cancelled": "cancelled"}.get(str(w.get("status") or ""), "running")
    card = {"v": 1, "type": "progress", "data": {"title": f"Workflow: {w.get('title') or w.get('id')}"[:lc.TITLE_MAX], "state": state,
                                                  "steps": rows, "note": note[:lc.NOTE_MAX]}}
    for cut in (80, 0):                 # the step notes shorten first, then go: a card is never refused for its size
        if len(json.dumps(card)) <= CARD_BYTES_MAX:
            break
        for row in rows:
            if cut and "note" in row:
                row["note"] = row["note"][:cut]
            else:
                row.pop("note", None)
    return card


async def render(db: AsyncSession, wid: str) -> Optional[Dict[str, Any]]:
    """The run's card as it reads now and where it lives; None for a run with no room or not started (no commissioner to speak as)."""
    w = (await db.execute(sa_text("SELECT id, title, status, commissioner_did, room_id, card_message_id FROM agent_workflows WHERE id = :i"),
                          {"i": wid})).mappings().first()
    if not w or not w["room_id"] or not w["commissioner_did"]:
        return None
    steps = [dict(r) for r in (await db.execute(sa_text(
        "SELECT step_key, role, order_id, receipt, parked_reason FROM agent_workflow_steps WHERE workflow_id = :i ORDER BY position"),
        {"i": wid})).mappings().all()]
    ids = sorted({s["order_id"] for s in steps if s["order_id"]})
    orders: Dict[str, Optional[str]] = {}
    if ids:
        stmt = sa_text("SELECT id, status FROM guild_work_orders WHERE id IN :ids").bindparams(bindparam("ids", expanding=True))
        orders = {r["id"]: r["status"] for r in (await db.execute(stmt, {"ids": ids})).mappings().all()}
    return {"card": run_card(dict(w), steps, orders), "conversation_id": w["room_id"], "message_id": w["card_message_id"],
            "commissioner_did": w["commissioner_did"]}


async def _lock(db: AsyncSession, wid: str) -> None:
    """The run card's writers, one at a time across workers: a lock the transaction holds until its commit (on PostgreSQL; a session with
    no PostgreSQL bind, a test's, has no such lock to take)."""
    bind = getattr(db, "bind", None)
    if bind is None and hasattr(db, "get_bind"):
        try:
            bind = db.get_bind()
        except Exception:  # noqa: BLE001
            bind = None
    if getattr(getattr(bind, "dialect", None), "name", "") != "postgresql":
        return
    await db.execute(sa_text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"workflow-live:{wid}"})


async def _speaker(db: AsyncSession, did: str) -> "cs.Actor":
    """The run's commissioner as the card's sender, named by its card's name where it has one (the chat routes' own naming)."""
    name = did
    try:
        key = cs.principal_key("agent", did)
        name = (await cs.display_names(db, [key])).get(key) or did
    except Exception:  # noqa: BLE001 — a label; the DID still names the sender
        logger.debug("[WORKFLOWS] sender name lookup skipped for %s", did, exc_info=True)
    return cs.Actor("agent", agent_did=did, display_name=name)


async def refresh_in(db: AsyncSession, wid: str) -> Optional[str]:
    """Post or update the run's card now, in this session (it commits). The card's message id, or None when the run has no card to keep
    (no room, not started) or the card could not be kept (logged: the run stands)."""
    try:
        await _lock(db, wid)
        now = await render(db, wid)
        if now is None:
            await db.rollback()
            return None
        conv = await cs._get_conversation(db, now["conversation_id"])
        sender = await _speaker(db, now["commissioner_did"])
        mid = now["message_id"]
        if not mid:
            row = await cs.resolve_membership(db, conv, sender, seat=False)
            if row is None or row.state != "active":
                await db.rollback()
                logger.info("[WORKFLOWS] run %s: its commissioner takes no part in room %s, so the run has no card there", wid, conv.id)
                return None
            msg, dup = await cs.insert_message(db, conv, row, sender, "card", None, now["card"], card_client_ref(wid))
            await db.execute(sa_text("UPDATE agent_workflows SET card_message_id = :m WHERE id = :i AND card_message_id IS NULL"),
                             {"m": msg.id, "i": wid})
            await db.commit()
            if not dup:
                payload = cs.serialize_message(msg)
                payload["sender_name"] = sender.display_name
                recipients = await cs.recipients_snapshot(db, conv, sender)
                if recipients:
                    cs.deliver(conv.id, conv.kind, payload, recipients, sender.display_name)
                return str(msg.id)
            mid = msg.id                          # a twin posted it first: keep that one current
            await _lock(db, wid)
            now = await render(db, wid) or now
        msg, conv2, changed = await cs.update_card(db, conv.id, str(mid), sender, now["card"])
        if changed and conv2 is not None:
            await cs.deliver_card_update(db, conv2, msg, sender)
            try:
                await cs.notify_progress_finished(db, conv2, msg, sender)
            except Exception:  # noqa: BLE001 — the update is committed and delivered; its notice is a courtesy
                logger.warning("[WORKFLOWS] the verdict notice of run %s's card was not sent", wid, exc_info=True)
        return str(mid)
    except cs.ChatError as e:
        # a closed card (a late refresh after the run ended), a room that went away, a commissioner who may not post there now: the run
        # stands, the card stays as it last read
        await db.rollback()
        logger.info("[WORKFLOWS] the card of run %s was not kept: %s", wid, e.detail)
        return None


async def refresh(wid: str) -> None:
    """refresh_in on a session of its own (the background entry; never raises)."""
    from ..database import get_db_context
    try:
        async with get_db_context() as db:
            await refresh_in(db, wid)
    except Exception as e:  # noqa: BLE001 — the card is a display of the run, which is already recorded
        logger.warning("[WORKFLOWS] the card of run %s was not kept current: %s", wid, e)


def refresh_soon(wid: str) -> None:
    """Ask for the run card's refresh after the engine's commit (never raises)."""
    try:
        cs.spawn(refresh(wid), what=f"the card of workflow run {wid}")
    except Exception:  # noqa: BLE001 — no running loop (a script): no card, the run stands
        logger.debug("[WORKFLOWS] the card refresh of run %s was skipped", wid, exc_info=True)
