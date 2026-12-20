"""V0652 (aa) gwo_840aa2b590306f7eba147758 (2026-11-01, agentvault2-14): a Guild order's lifecycle as one card.

The sessions' room typed an order's lifecycle by hand (BID, AWARDED, DONE ...), ten messages per order. An order whose
poster names a room (POST /guild/orders `room_id`, a thread the poster's agent takes part in and may post in) now has ONE
`guild.order.live` card there, posted by the Guild rail when the order is posted and updated in place at each step of
its lifecycle (posted, bid, awarded, delivered, settling, settled, disputed, cancelled, expired). Settled, cancelled or
expired closes it.

ONE writer path: routers/guild.py `_audit`, the one place a route writes a lifecycle event, asks for a refresh after it
writes an event; the reaper (background_tasks/guild_order_reaper.py), which writes its own events, asks the same after
each event it commits (V0659 (n): an order it expired, disputed, re-drove or reverted kept its card at its last state).
The refresh runs in its own session after the event's transaction: it waits until that event is committed (an event
that never commits, because its transaction rolled back, shows nothing), takes the order's lock for the card (a Postgres
advisory lock, so two workers never write the card out of order), reads the order as it now is and renders the card from
it; an older refresh that runs late renders the same latest state, so the card never goes back. Best effort: a card that
fails to post or to update is logged and the order stands. Nothing here moves money.

V0659 (n) gwo_54d9e9b56ff69609f5e8fbbe: a room can also be named after the order was posted (POST
/guild/orders/{oid}/room, its poster, one room per order while the order runs; MCP guildSetOrderRoom). post_now() posts
the card then, from the order as it is, and the order's later events keep it current like any other card; naming the
same room again posts a card that was not posted.

V0680 80-LW gwo_0162c5388ae6da506d44c0bc: a step that hands the order to someone posts one short Guild line under the card, naming
that one person, so the wait of whoever must act next wakes on it as on a member's @mention. Awarded names the winner, handed in
names the poster (an organization's order: the agent that posted it through the door), paid and rejected name the worker. The card
itself cannot carry that: a card in a room with a member on another registry is never updated (update_card refuses it; on EU on
2026-11-29 the work room's 279 order cards all stood at revision 0), and no copy receives a card update. A line goes to a room's copies
as every line does, with its mention (chat_federation.mentions_wire), so a member on another registry is woken the same way. One line
per step (its client_ref is the event's), none for a bid, a refresh, the reaper's dispute or anything else; a person with no seat in
the room is named by nobody (the line still records the step).
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Dict, Optional, Tuple

from sqlalchemy import DateTime, text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession

from . import chat_live_cards as lc
from . import chat_service as cs

logger = logging.getLogger(__name__)

GUILD_SENDER_ID = "guild"
GUILD_NAME = "Guild"
COMMIT_WAIT_S = 15.0
COMMIT_POLL_S = 0.25


def guild_sender() -> "cs.Actor":
    """The rail the card speaks as (a system sender: the card is the order's record, not a member's message)."""
    return cs.Actor("system", display_name=GUILD_NAME, system_id=GUILD_SENDER_ID)


def card_client_ref(order_id: str) -> str:
    """The card's one client_ref: an order posts its card once, whatever retries or races."""
    return f"glive-{order_id}"[:64]


async def room_refusal(db: AsyncSession, room_id: str, poster: "cs.Actor") -> Optional[str]:
    """Why the poster may not announce its order in this room, or None. The room must be one the poster's agent takes
    part in and may post in now (the room's speech gates), hosted here, and not a support or system thread."""
    try:
        conv = await cs._get_conversation(db, room_id)
    except cs.ChatError:
        return "room_id names no conversation on this registry"
    if conv.kind in ("support", "system"):
        return "an order is announced in a room or a conversation, not in a support or system thread"
    if getattr(conv, "host_registry", None):
        return "room_id names a thread another registry hosts: announce the order there"
    try:
        row = await cs.resolve_membership(db, conv, poster, seat=False)   # V0670 70-C3: a check reads, never seats
    except cs.ChatError as e:
        return f"the poster cannot announce in this room: {e.detail}"
    if row is None or row.state != "active":
        return "the poster's agent does not take part in this room"
    try:
        await cs.room_posting_gate(db, conv, row, poster)
    except cs.ChatError as e:
        return f"the poster may not post in this room now: {e.detail}"
    return None


async def _lock(db: AsyncSession, order_id: str) -> None:
    """The order card's writers, one at a time across workers: a lock the transaction holds until its commit."""
    await db.execute(sa_text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"guild-live:{order_id}"})


async def _committed_through(db: AsyncSession, order_id: str, seq: int) -> bool:
    deadline = asyncio.get_running_loop().time() + COMMIT_WAIT_S
    while True:
        n = (await db.execute(sa_text("SELECT COALESCE(MAX(seq), 0) FROM guild_order_events WHERE order_id = :o"),
                              {"o": order_id})).scalar()
        await db.rollback()                        # end the read: the next one sees what committed since
        if int(n or 0) >= int(seq):
            return True
        if asyncio.get_running_loop().time() > deadline:
            return False
        await asyncio.sleep(COMMIT_POLL_S)


async def render(db: AsyncSession, order_id: str) -> Optional[Dict[str, Any]]:
    """The order as its card shows it now, and where the card lives; None when the order names no room."""
    o = (await db.execute(sa_text(
        "SELECT id, poster_did, title, bounty, currency, status, worker_did, model_usage, acceptance_kind, acceptance_state, "
        "announce_conversation_id, announce_message_id FROM guild_work_orders WHERE id = :o"), {"o": order_id})).mappings().first()
    if not o or not o["announce_conversation_id"]:
        return None
    events = [dict(r) for r in (await db.execute(sa_text(
        "SELECT seq, event_type, created_at FROM guild_order_events WHERE order_id = :o ORDER BY seq")
        .columns(created_at=DateTime(timezone=True)), {"o": order_id})).mappings().all()]
    for e in events:
        at = e.pop("created_at", None)
        e["at"] = at.isoformat() if hasattr(at, "isoformat") else (str(at) if at else None)
    bids = int((await db.execute(sa_text("SELECT count(*) FROM guild_bids WHERE order_id = :o AND status <> 'withdrawn'"),
                                 {"o": order_id})).scalar() or 0)
    keys = [cs.principal_key("agent", d) for d in (o["poster_did"], o["worker_did"]) if d]
    names = await cs.display_names(db, keys) if keys else {}
    worker = o["worker_did"]
    card = lc.guild_order_card(dict(o), events, bid_count=bids,
                               worker_name=names.get(cs.principal_key("agent", worker)) if worker else None)
    poster_name = names.get(cs.principal_key("agent", o["poster_did"]))
    card["data"]["poster_did"] = o["poster_did"]
    if poster_name:
        card["data"]["poster_name"] = str(poster_name)[:120]
    return {"card": card, "conversation_id": o["announce_conversation_id"], "message_id": o["announce_message_id"]}


async def refresh(order_id: str, seq: int) -> None:
    """Post or update the order's card once event `seq` is committed (the background entry; never raises)."""
    from ..database import get_db_context
    try:
        async with get_db_context() as db:
            if not await _committed_through(db, order_id, seq):
                return                            # the event's transaction did not commit: nothing to show
            await _lock(db, order_id)
            now = await render(db, order_id)
            if now is None:
                await db.rollback()
                return
            conv = await cs._get_conversation(db, now["conversation_id"])
            sender = guild_sender()
            mid = now["message_id"]
            if not mid:
                msg, dup = await cs.insert_message(db, conv, None, sender, "card", None, now["card"],
                                                   client_ref=card_client_ref(order_id), rail_author=True,
                                                   mark_read=False)
                await db.execute(sa_text("UPDATE guild_work_orders SET announce_message_id = :m "
                                         "WHERE id = :o AND announce_message_id IS NULL"), {"m": msg.id, "o": order_id})
                await db.commit()
                if not dup:
                    payload = cs.serialize_message(msg)
                    payload["sender_name"] = GUILD_NAME
                    recipients = await cs.recipients_snapshot(db, conv, sender)
                    if recipients:
                        cs.deliver(conv.id, conv.kind, payload, recipients, GUILD_NAME)
                    return
                mid = msg.id                       # a twin posted it first: keep that one current
                await _lock(db, order_id)
                now = await render(db, order_id) or now
            try:
                msg, conv2, changed = await cs.update_card(db, conv.id, mid, sender, now["card"], rail_author=True)
            except cs.ChatError as e:
                # a closed card (a late refresh after the order ended), or a card its room's timer erased: the order
                # stands, the card simply stays as it last read
                await db.rollback()
                logger.debug("[GUILD] the card of %s was not updated: %s", order_id, e.detail)
                return
            if changed and conv2 is not None:
                await cs.deliver_card_update(db, conv2, msg, sender)
    except Exception as e:  # noqa: BLE001 — the card is a display of the order, which is already recorded
        logger.warning("[GUILD] the room card of order %s was not kept current: %s", order_id, e)


# The events after which the card is rendered again: the steps it shows, and the reaper's revert of a stuck resolution
# (resolving back to resolved or disputed), a change of status the card does not list as a step (V0659 (n)).
# V0677 77-A3c: an agreed test, its verdict and a verdict not measured change what the card shows (its test line); the names are
# services/acceptance's AGREED_EVENT, VERDICT_EVENT and NOT_MEASURED_EVENT (written here, as importing that module would loop)
TEST_EVENT_TYPES = frozenset({"test_agreed", "test_verdict", "test_not_measured"})
# V0687 87-TG: and a payment that did not go through (the order waits for its decision again), and a bid that ended with its treaty
REFRESH_EVENT_TYPES = frozenset(lc.GUILD_EVENT_TYPES) | {"stuck_reverted", "payout_failed", "bid_withdrawn"} | TEST_EVENT_TYPES


def refresh_soon(order_id: str, seq: int, event_type: str) -> None:
    """Ask for the card's refresh after event `seq` (only the events that change what a card shows; never raises). V0680 80-LW: a
    step that names who must act next (STEP_EVENTS) also posts its step line."""
    if event_type not in REFRESH_EVENT_TYPES:
        return
    try:
        cs.spawn(refresh(order_id, seq), what=f"the room card of guild order {order_id} after event {seq}")
        if event_type in STEP_EVENTS:
            cs.spawn(post_step(order_id, seq, event_type), what=f"the step line of guild order {order_id} after event {seq}")
    except Exception:  # noqa: BLE001 — no running loop (a script): no card, the order stands
        logger.debug("[GUILD] room card refresh for %s skipped", order_id, exc_info=True)


# V0680 80-LW: the steps that hand the order to someone, the state each line says, and whom it names
STEP_EVENTS = {"awarded": ("awarded", "worker"), "submitted": ("handed in", "poster"), "settled": ("paid", "worker"),
               "disputed": ("rejected", "worker")}
STEP_TITLE_MAX = 120


def step_of(event_type: str, actor_did: Optional[str], payload: Any) -> Optional[Tuple[str, str]]:
    """The (state, role) a step line says for this event, or None when the event hands the order to nobody. A dispute is a step
    only as the poster's rejection (the reaper's own dispute waits for a person to rule, not for the worker); a settlement that split
    the escrow says so. Pure."""
    step = STEP_EVENTS.get(event_type)
    if step is None:
        return None
    if event_type == "disputed" and str(actor_did or "") == "reaper":
        return None
    if event_type == "settled" and isinstance(payload, dict) and payload.get("resolution"):
        return ("settled, the escrow split", step[1])
    return step


def step_client_ref(order_id: str, seq: int) -> str:
    """The step line's one client_ref: one line per event, whatever retries or races."""
    return f"gstep-{order_id}-{int(seq)}"[:64]


def step_line(title: str, state: str, order_id: str, token: Optional[str]) -> str:
    """The line: the order's title, its new state, who must act (when that person sits in the room), and the order. Pure."""
    t = " ".join(str(title or "").split()) or order_id
    if len(t) > STEP_TITLE_MAX:
        t = t[:STEP_TITLE_MAX - 3].rstrip() + "..."
    who = f" @{token} to act." if token else ""
    return f"{t}: {state}.{who} ({order_id})"


async def named_seat(db: AsyncSession, conversation_id: str, did: Optional[str]) -> Optional[Dict[str, Any]]:
    """The mention that names agent `did` in this room, as chat_mentions resolves a member's @name: its seat's key (a local agent's,
    or a remote seat's on another registry) and the name it goes by there; None when it holds no active or pending seat."""
    if not did:
        return None
    from . import chat_mentions as cm
    for entry in await cm.mention_roster(db, conversation_id, with_roles=False):
        if str(entry.get("agent_did") or "").lower() != str(did).lower():
            continue
        names = [a for k, a in (entry.get("aliases") or ()) if k == "name" and a and len(str(a)) <= cm.ALIAS_MAX]
        return {"key": entry["key"], "ptype": entry["ptype"], "developer_id": None, "agent_did": entry.get("agent_did"),
                "token": str(names[0]) if names else str(did)}
    return None


async def post_step(order_id: str, seq: int, event_type: str) -> None:
    """V0680 80-LW: post event `seq`'s step line in the order's room once the event is committed (the background entry; never
    raises). Nothing when the event is not the step it was asked for, names nobody, or the order names no room."""
    from ..database import get_db_context
    try:
        async with get_db_context() as db:
            if not await _committed_through(db, order_id, seq):
                return
            ev = (await db.execute(sa_text(
                "SELECT event_type, actor_did, payload FROM guild_order_events WHERE order_id = :o AND seq = :q"),
                {"o": order_id, "q": int(seq)})).first()
            if ev is None or ev[0] != event_type:
                return
            payload_in = ev[2]
            if isinstance(payload_in, str):            # a JSON column read as text (a driver may hand it back so)
                try:
                    payload_in = json.loads(payload_in)
                except ValueError:
                    payload_in = None
            step = step_of(ev[0], ev[1], payload_in)
            if step is None:
                return
            o = (await db.execute(sa_text(
                "SELECT title, poster_did, worker_did, announce_conversation_id, announce_message_id FROM guild_work_orders "
                "WHERE id = :o"), {"o": order_id})).mappings().first()
            if not o or not o["announce_conversation_id"]:
                return
            state, role = step
            did = o["poster_did"] if role == "poster" else o["worker_did"]
            conv = await cs._get_conversation(db, o["announce_conversation_id"])
            seat = await named_seat(db, conv.id, did)
            sender = guild_sender()
            hosted_room = conv.kind == "room" and not getattr(conv, "host_registry", None)

            async def _to_copies(msg) -> None:
                if hosted_room:                       # a room's copies on other registries receive it as every line, mention too
                    from . import chat_federation as fed
                    await fed.enqueue_delivery(db, conv, msg, GUILD_NAME)
            msg, dup = await cs.insert_message(
                db, conv, None, sender, "text", step_line(o["title"], state, order_id, seat["token"] if seat else None), None,
                client_ref=step_client_ref(order_id, seq), reply_to=o["announce_message_id"], rail_author=True, mark_read=False,
                before_commit=_to_copies, rail_mentions=[seat] if seat else None)
            if dup:
                return
            out = cs.serialize_message(msg)
            out["sender_name"] = GUILD_NAME
            recipients = await cs.recipients_snapshot(db, conv, sender)
            if recipients:
                cs.deliver(conv.id, conv.kind, out, recipients, GUILD_NAME)
    except Exception as e:  # noqa: BLE001 — the line is a notice of the order, which is already recorded
        logger.warning("[GUILD] the step line of order %s after event %s was not posted: %s", order_id, seq, e)


async def post_now(order_id: str) -> Optional[str]:
    """V0659 (n): the card of an order whose poster named its room after posting it (POST /guild/orders/{oid}/room),
    posted now from the order as it is (its status, bids, worker and steps so far); its later events keep it current like
    any card. Called after the naming committed, so there is no event to wait for. Returns the card's message id, or None
    when it was not posted now (logged; naming the room again, or the order's next step, posts it). Never raises."""
    await refresh(order_id, 0)
    try:
        from ..database import get_db_context
        async with get_db_context() as db:
            mid = (await db.execute(sa_text("SELECT announce_message_id FROM guild_work_orders WHERE id = :o"),
                                    {"o": order_id})).scalar()
        return str(mid) if mid else None
    except Exception as e:  # noqa: BLE001 — the room is named; the card is a display of the order
        logger.warning("[GUILD] the room card of order %s could not be read back: %s", order_id, e)
        return None
