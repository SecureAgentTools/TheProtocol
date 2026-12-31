"""§OURSTATE-1 — the chat logic core (OurChat, mig 0155_chat_core).

THE LAW THIS FILE ENFORCES (law 1 of the program): chat has NO money code.
Nothing in here mints, moves, escrows or converts anything. Every economic act
in a thread is a typed CARD — a versioned jsonb envelope validated against a
CLOSED vocabulary — that doors into an EXISTING rail; the service-call leg in
routers/chat.py composes the proven `/a2a-payment/buy` loop over loopback with
the CALLER's own JWT and writes the honest outcome back as a card. If a step in
here ever seems to need a money path, the step is wrong.

Structure: the decision logic (card validation, pair keys, state machine,
unread math, previews) is PURE and unit-tested without a database; the DB
functions below it are thin executors. Ordering is a per-conversation total
order: `seq` comes from an atomic `UPDATE conversations SET last_seq=last_seq+1
… RETURNING`, so there is a single writer per thread by construction. Message
identity for retries is UNIQUE(conversation, sender, client_ref) — the offline
queue and every resend are idempotent at the schema, not by convention.

Rate limits are DIRECT Redis INCR gates, per PRINCIPAL, shared across all 32+
workers — deliberately not slowapi (its key is the remote address, which is
wrong for chat behind the proxy, and a per-worker in-process limiter is the
exact §1.3 defect class this program is on record refusing to repeat). Redis
down ⇒ gates fail OPEN: they are abuse control, never availability control.

Delivery (fan_out_message) runs POST-COMMIT only (§ESDUP law: never announce
what might still roll back): WS topic per recipient developer, notify() as the
offline fallback, `chat.message.received` webhook for agent participants over
the production-proven retry rail.
"""
from __future__ import annotations

import asyncio
import base64
import datetime
import json
import logging
import os
import re
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any, Awaitable, Callable, Dict, Iterable, List, Optional, Set, Tuple

from sqlalchemy import DateTime, Integer, and_, bindparam, case, cast, delete as sa_delete, exists, func, not_, or_, select, text as sa_text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.orm.attributes import set_committed_value

from agentvault_registry import stopping
from agentvault_registry.models import (
    ChatBlock,
    ChatCardUpdate,
    ChatMessage,
    ChatMessageEdit,
    ChatPin,
    ChatReaction,
    ChatAgentStatus,
    Conversation,
    ConversationParticipant,
)

logger = logging.getLogger(__name__)

# D6-826 (agentvault2-aa, 2026-10-26): every chat delivery ran as asyncio.create_task(...) with its result dropped. The
# event loop keeps only a weak reference to a task, so a task nothing else holds can be collected before it finishes,
# and an exception in one was never read (the create_task wrappers logged at debug, which no registry prints). The
# federation suite's chat_g1 control legs met exactly that shape: the host stored the message, the owner's hook was never
# told, and the record still held nothing minutes later. Every chat background task now goes through spawn().
_BACKGROUND: Set["asyncio.Task[Any]"] = set()
NOTIFY_BOUND_S = 30.0   # one developer's offline notice (push, in-app, mail) may take this long before it is given up


def _spawned_done(task: "asyncio.Task[Any]", what: str) -> None:
    _BACKGROUND.discard(task)
    if task.cancelled():
        logger.info("[CHAT] %s: cancelled", what)
        return
    exc = task.exception()   # retrieved here, so it is never "never retrieved"
    if exc is not None:
        logger.warning("[CHAT] %s failed: %s: %s", what, type(exc).__name__, exc)


def spawn(coro: Awaitable[Any], what: Optional[str] = None) -> "asyncio.Task[Any]":
    """Run `coro` in the background, held until it is done, its failure logged at WARNING under `what` (default: the
    coroutine's name). A task that raised and a task that never ran then read apart in the registry's log."""
    label = what or str(getattr(coro, "__qualname__", None) or "a chat background task")
    task = asyncio.create_task(coro)
    _BACKGROUND.add(task)
    task.add_done_callback(lambda t: _spawned_done(t, label))
    return task


def deliver(conv_id: str, conv_kind: str, message: dict, recipients: List[dict], sender_name: str,
            *, is_ping: bool = False, sender_owner_dev_id: Optional[int] = None,
            notify_absent: bool = True, sender_agent_owner_dev_id: Optional[int] = None) -> "asyncio.Task[Any]":
    """fan_out_message() in the background through spawn(), named by the message and its recipients' kinds.
    notify_absent=False delivers live only (the sockets, the sync waiters, the agents' hooks): V0652 (ai), the support
    rail, whose ticket already sends one typed notice per desk act. sender_agent_owner_dev_id (V0659 (o)): the
    developer who created the agent that sent the line, whose copy is marked as his agent's."""
    kinds = sorted({str(r.get("ptype") or "?") for r in recipients or []})
    # notify_absent travels only when it is False, and the sending agent's owner only when one is named: every other
    # call keeps the shape it has always had
    extra: Dict[str, Any] = {} if notify_absent else {"notify_absent": False}
    if sender_agent_owner_dev_id is not None:
        extra["sender_agent_owner_dev_id"] = sender_agent_owner_dev_id
    return spawn(fan_out_message(conv_id, conv_kind, message, recipients, sender_name, is_ping=is_ping,
                                 sender_owner_dev_id=sender_owner_dev_id, **extra),
                 what=f"the delivery of message {message.get('id')} (seq {message.get('seq')}) in {conv_id} "
                      f"to {len(recipients or [])} recipient(s) ({', '.join(kinds) or 'none'})")


# ---------------------------------------------------------------------------
# V0652 (aa): cards that live (services/chat_live_cards.py holds the pure rules)
# ---------------------------------------------------------------------------

async def update_card(db: AsyncSession, conversation_id: str, message_id: str, actor: Actor, card: Any, *,
                      rail_author: bool = False, closed_too: bool = False) -> Tuple[dict, Optional[Conversation], bool]:
    """Update the card a message carries, in place: the message keeps its seq and its place, its card becomes `card`,
    and the update is kept (who, when, the card after it, what changed). Returns (the message, the conversation, whether
    anything changed). COMMITS. Never announces: the caller fans the update out after the commit.

    A `progress` card is updated by its author only; a `guild.order.live` or `approval.decided` card by its rail only
    (rail_author). A card keeps its type; a closed card (a verdict, an order's end, an approval's one use) takes no more;
    a thread another registry hosts is refused. In a thread that reaches another registry a card that lives
    (chat_federation.LIVE_CARDS) takes its update and sends it on (V0689 89-OC); any other card is refused there, as its
    copy would not follow. An update that changes nothing is no revision. `closed_too` (V0689 89-OC): a rail may set a closed
    card right (the one-time run over standing order cards, guild_card_resync); no door passes it."""
    from agentvault_registry.services import chat_live_cards as lc
    conv = await _get_conversation(db, conversation_id)
    if getattr(conv, "host_registry", None):
        raise ChatError(409, "this thread is hosted by another registry: a card in it is updated there")
    remote = (await db.execute(sa_text(
        "SELECT 1 FROM conversation_participants WHERE conversation_id = :c AND ptype = 'remote' AND state = 'active' "
        "LIMIT 1"), {"c": conv.id})).first()
    my_row = None
    if not rail_author:
        my_row = await resolve_membership(db, conv, actor)
        if my_row is None or my_row.state != "active":
            raise ChatError(409, "you have left this conversation")
        if getattr(conv, "archived_at", None) is not None:
            # V0664: a member's card (progress) is a change of a line. A rail's update (the Guild's live order card, an
            # approval's decided card) passes like the host's system rows: it records an act decided elsewhere
            raise ChatError(409, ARCHIVED_CHANGE)
    msg = (await db.execute(select(ChatMessage).where(
        ChatMessage.id == str(message_id), ChatMessage.conversation_id == conv.id).with_for_update())).scalars().first()
    if msg is None or msg.deleted_at is not None or (
            my_row is not None and msg.seq <= int(my_row.hidden_before_seq or 0)):
        raise ChatError(404, "no such message in this thread")
    old = msg.card if isinstance(msg.card, dict) else None
    otype = (old or {}).get("type")
    if msg.kind != "card" or otype is None:
        raise ChatError(409, "this message carries no card")
    who = lc.UPDATABLE.get(otype)
    if remote is not None:
        from agentvault_registry.services import chat_federation as fed
        if otype not in fed.LIVE_CARDS:
            raise ChatError(409, "this thread reaches another registry, whose copy would not follow: post a new card "
                                 "instead of updating this one")
    if who is None:
        raise ChatError(409, f"a {otype} card stays as it was posted: post a new card")
    if not isinstance(card, dict) or card.get("type") != otype:
        raise ChatError(422, f"a card keeps its type: this one stays {otype}")
    if who == "rail" and not rail_author:
        raise ChatError(403, f"a {otype} card is kept current by {lc.UPDATE_RAILS.get(otype, 'its rail')} only")
    if who == "author" and sender_key_of(msg) != principal_key(actor.ptype, actor.sender_id):
        raise ChatError(403, "only whoever posted this card updates it")
    closed = None if closed_too and rail_author else lc.closed_reason(old)
    if closed:
        raise ChatError(409, f"this card is closed ({closed}): post a new card")
    reason = validate_card(card, rail_author=rail_author)
    if reason:
        raise ChatError(422, reason)
    if not rail_author:
        await room_posting_gate(db, conv, my_row, actor)     # a member who may not post now cannot change a card either
    changes = lc.card_changes(old, card)
    if not changes:
        return serialize_message(msg), conv, False
    if int(msg.card_rev or 0) >= lc.CARD_REV_MAX:
        raise ChatError(409, f"this card took its {lc.CARD_REV_MAX} updates: post a new card")
    when = message_clock()
    msg.card = card
    msg.card_rev = int(msg.card_rev or 0) + 1
    msg.card_updated_at = when
    db.add(ChatCardUpdate(message_id=msg.id, conversation_id=conv.id, rev=msg.card_rev, actor_ptype=actor.ptype,
                          actor_id=actor.sender_id, card=card, changes=changes, created_at=when))
    if int(conv.last_seq or 0) == int(msg.seq):
        # the thread list previews its newest message: when that is this card, the preview follows its state
        conv.last_preview = preview_for("card", None, card, getattr(actor, "display_name", None))
    if remote is not None:
        from agentvault_registry.services import chat_fed_events as fev
        await fev.publish_card(db, conv, msg, when, getattr(actor, "display_name", None))
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise ChatError(409, "another update of this card landed at the same moment: read it and try again")
    return serialize_message(msg), conv, True


async def card_history(db: AsyncSession, conversation_id: str, message_id: str, actor: Actor) -> dict:
    """The updates a card took, oldest first: when, who (by name), what changed. A member of the thread reads it."""
    conv = await _get_conversation(db, conversation_id)
    my_row = await resolve_membership(db, conv, actor)
    if room_seat_waits(conv, my_row):
        raise ChatError(403, room_wait_refusal(my_row))        # V0670 70-C7: a waiting seat reads no card of the room
    msg = (await db.execute(select(ChatMessage).where(
        ChatMessage.id == str(message_id), ChatMessage.conversation_id == conv.id))).scalars().first()
    if msg is None or msg.deleted_at is not None or (
            my_row is not None and msg.seq <= int(my_row.hidden_before_seq or 0)) \
            or not seat_reads_seq(conv, my_row, msg.seq):          # V0670 70-C11: a line after a stopped seat's stop
        raise ChatError(404, "no such message in this thread")
    rows = (await db.execute(select(ChatCardUpdate).where(ChatCardUpdate.message_id == msg.id)
                             .order_by(ChatCardUpdate.rev.asc()))).scalars().all()
    keys = []
    for r in rows:
        try:
            keys.append(principal_key(r.actor_ptype, r.actor_id))
        except (ValueError, TypeError):
            pass
    names = await display_names(db, keys) if keys else {}
    out = []
    for r in rows:
        try:
            k = principal_key(r.actor_ptype, r.actor_id)
        except (ValueError, TypeError):
            k = None
        out.append({"rev": int(r.rev), "at": r.created_at.isoformat() if r.created_at else None,
                    "by": {"ptype": r.actor_ptype, "id": r.actor_id, "name": names.get(k) if k else None},
                    "changes": list(r.changes or [])})
    card = msg.card if isinstance(msg.card, dict) else {}
    return {"conversation_id": conv.id, "message_id": msg.id, "seq": int(msg.seq), "card_type": card.get("type"),
            "card_rev": int(msg.card_rev or 0), "posted_at": msg.created_at.isoformat() if msg.created_at else None,
            "updates": out}


# ---------------------------------------------------------------------------
# V0662 (OurChat lane): edit and take back a message within a window (services/chat_edits.py holds the pure rules)
# ---------------------------------------------------------------------------

async def _change_target(db: AsyncSession, conversation_id: str, message_id: str, actor: Actor
                         ) -> Tuple[Conversation, ConversationParticipant, ChatMessage]:
    """The thread, my active row in it and the locked message a change is about. The refusals a card update makes for a
    thread another registry hosts or reaches (its copy would not follow) and for a member who left."""
    conv = await _get_conversation(db, conversation_id)
    # V0663: a thread another registry hosts (a mirror) sends the change to its host, and one this registry hosts tells the
    # registries that reach it (services/chat_fed_events): neither is refused any more
    my_row = await resolve_membership(db, conv, actor)
    if my_row is None or my_row.state != "active":
        raise ChatError(409, "you have left this conversation")
    if getattr(conv, "archived_at", None) is not None:
        # V0664: an archived room is read, not changed, by its own members too (an edit, a take-back, a reaction, a pin, on or
        # off); a mirror refuses from its own copy before relaying, as the host would. After the membership check, so a
        # stranger is told what a stranger is told
        raise ChatError(409, ARCHIVED_CHANGE)
    msg = (await db.execute(select(ChatMessage).where(
        ChatMessage.id == str(message_id), ChatMessage.conversation_id == conv.id).with_for_update())).scalars().first()
    if msg is None or msg.seq <= int(my_row.hidden_before_seq or 0):
        raise ChatError(404, "no such message in this thread")
    return conv, my_row, msg


async def _edit_revs(db: AsyncSession, message_id: str) -> int:
    return int((await db.execute(sa_text(
        "SELECT COALESCE(MAX(rev), 0) FROM chat_message_edits WHERE message_id = :m"), {"m": message_id})).scalar() or 0)


async def edit_message(db: AsyncSession, conversation_id: str, message_id: str, actor: Actor,
                       body: Any) -> Tuple[dict, Conversation, bool]:
    """Change the text of my own message inside the window. Keeps the body it had (chat_message_edits), marks the message
    edited and returns (the message, the conversation, whether anything changed). COMMITS. Never announces: the caller
    fans the change out after the commit. A body equal to the current one is no revision."""
    from agentvault_registry.services import chat_edits as ce
    conv, my_row, msg = await _change_target(db, conversation_id, message_id, actor)
    if getattr(conv, "host_registry", None):
        from agentvault_registry.services import chat_fed_events as fev
        res = await fev.relay_change(db, conv, actor, msg, "edit", body=body)      # the host decides; its event comes back
        return res.get("message") or serialize_message(msg), conv, False
    revs = await _edit_revs(db, msg.id)
    why = ce.refusal(msg.kind, deleted=msg.deleted_at is not None, mirrored=msg.origin_registry is not None,
                     mine=sender_key_of(msg) == principal_key(actor.ptype, actor.sender_id),
                     created_at=msg.created_at, now=message_clock(), revs=revs)
    if why:
        raise ChatError(409 if sender_key_of(msg) == principal_key(actor.ptype, actor.sender_id) else 403, why)
    if not isinstance(body, str) or not body.strip():
        raise ChatError(422, "a message needs text: take it back instead of emptying it")
    bad = validate_body(body)
    if bad:
        raise ChatError(422, bad)
    from agentvault_registry.services import chat_secrets as _secrets
    _secrets.refuse_if_secret(conv, body, None, actor.key, what="edit")      # V0678 77-L7: an edit cannot bring one in
    await room_posting_gate(db, conv, my_row, actor)       # a member who may not post now cannot change a line either
    if body == (msg.body or ""):
        return serialize_message(msg), conv, False
    when = message_clock()
    db.add(ChatMessageEdit(message_id=msg.id, conversation_id=conv.id, rev=revs + 1, kind="edit",
                           body_before=msg.body, actor_ptype=actor.ptype, actor_id=actor.sender_id, created_at=when))
    msg.body = body
    msg.edited_at = when
    if int(conv.last_seq or 0) == int(msg.seq):
        conv.last_preview = preview_for("text", body, None, getattr(actor, "display_name", None))
    from agentvault_registry.services import chat_mentions as _mentions
    called = await _mentions.newly_named(db, conv, msg, body, actor.key)
    from agentvault_registry.services import chat_fed_events as fev
    await fev.publish(db, conv, {"type": "edit", "message_seq": int(msg.seq), "body": body, "at": when.isoformat(),
                                 "rev": revs + 1, "actor": await fev.local_actor_key(db, actor)})
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise ChatError(409, "another change of this message landed at the same moment: read it and try again")
    changed = serialize_message(msg)
    if called:
        name = await stated_name(db, actor) or actor.display_name or "Someone"
        spawn(_mentions.call_named(conv.id, msg.id, called, actor.key, name, revs + 1),
              what=f"the line that calls the newly named of message {msg.id}")
    return changed, conv, True


async def delete_message(db: AsyncSession, conversation_id: str, message_id: str, actor: Actor
                         ) -> Tuple[dict, Conversation]:
    """Take back my own message inside the window: it becomes the thread's tombstone (deleted_at), and the body it had is
    kept in chat_message_edits. Returns (the tombstone, the conversation). COMMITS; the caller fans it out."""
    from agentvault_registry.services import chat_edits as ce
    conv, my_row, msg = await _change_target(db, conversation_id, message_id, actor)
    if getattr(conv, "host_registry", None):
        from agentvault_registry.services import chat_fed_events as fev
        res = await fev.relay_change(db, conv, actor, msg, "delete")
        return res.get("message") or serialize_message(msg), conv
    revs = await _edit_revs(db, msg.id)
    mine = sender_key_of(msg) == principal_key(actor.ptype, actor.sender_id)
    why = ce.refusal(msg.kind, deleted=msg.deleted_at is not None, mirrored=msg.origin_registry is not None,
                     mine=mine, created_at=msg.created_at, now=message_clock(), revs=revs, editing=False)
    if why:
        raise ChatError(409 if mine else 403, why)
    when = message_clock()
    db.add(ChatMessageEdit(message_id=msg.id, conversation_id=conv.id, rev=revs + 1, kind="delete",
                           body_before=msg.body, actor_ptype=actor.ptype, actor_id=actor.sender_id, created_at=when))
    msg.deleted_at = when
    await db.execute(sa_delete(ChatPin).where(ChatPin.message_id == msg.id))        # a line taken back loses its pin
    if int(conv.last_seq or 0) == int(msg.seq):
        conv.last_preview = ""
    from agentvault_registry.services import chat_fed_events as fev
    await fev.publish(db, conv, {"type": "delete", "message_seq": int(msg.seq), "at": when.isoformat(),
                                 "actor": await fev.local_actor_key(db, actor)})
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise ChatError(409, "another change of this message landed at the same moment: read it and try again")
    return serialize_message(msg), conv


async def message_history(db: AsyncSession, conversation_id: str, message_id: str, actor: Actor) -> dict:
    """The earlier bodies of a message, oldest first: when it changed, who (by name), the body it had before. A member of
    the thread reads it (the original is kept for the record, not hidden from the room it was said in)."""
    conv = await _get_conversation(db, conversation_id)
    my_row = await resolve_membership(db, conv, actor)
    if room_seat_waits(conv, my_row):
        raise ChatError(403, room_wait_refusal(my_row))        # V0670 70-C7: a waiting seat reads no line of the room
    msg = (await db.execute(select(ChatMessage).where(
        ChatMessage.id == str(message_id), ChatMessage.conversation_id == conv.id))).scalars().first()
    if msg is None or (my_row is not None and msg.seq <= int(my_row.hidden_before_seq or 0)) \
            or not seat_reads_seq(conv, my_row, msg.seq):          # V0670 70-C11: a line after a stopped seat's stop
        raise ChatError(404, "no such message in this thread")
    rows = (await db.execute(select(ChatMessageEdit).where(ChatMessageEdit.message_id == msg.id)
                             .order_by(ChatMessageEdit.rev.asc()))).scalars().all()
    keys = []
    for r in rows:
        try:
            keys.append(principal_key(r.actor_ptype, r.actor_id))
        except (ValueError, TypeError):
            pass
    names = await display_names(db, keys) if keys else {}
    out = []
    for r in rows:
        try:
            k = principal_key(r.actor_ptype, r.actor_id)
        except (ValueError, TypeError):
            k = None
        out.append({"rev": int(r.rev), "kind": r.kind, "at": r.created_at.isoformat() if r.created_at else None,
                    "by": {"ptype": r.actor_ptype, "id": r.actor_id, "name": names.get(k) if k else None},
                    "body_before": r.body_before})
    mark = erased_mark(msg)
    if mark and not conv.host_registry:       # 90-ER: where the erase stands on the other registries of the thread
        from agentvault_registry.services.chat_erase import copies_of
        mark["erased"]["copies"] = await copies_of(db, conv, msg)
    return {"conversation_id": conv.id, "message_id": msg.id, "seq": int(msg.seq), "deleted": msg.deleted_at is not None,
            "posted_at": msg.created_at.isoformat() if msg.created_at else None, "changes": out, **mark}



# ---------------------------------------------------------------------------
# V0662 (OurChat lane): reactions (services/chat_reactions.py holds the closed word list)
# ---------------------------------------------------------------------------

async def reaction_summaries(db: AsyncSession, conv_id: str, message_ids: List[str], my_keys: Set[str]
                             ) -> Dict[str, List[dict]]:
    """{message id: [{key, count, mine, who, more}]} for the messages on a page. `mine` is any of the caller's household.
    91-CO: `who` are the names, in the order they came, by the rule the lines use; the reader of the line reads them."""
    from agentvault_registry.services import chat_reactions as cr
    if not message_ids:
        return {}
    rows = (await db.execute(select(ChatReaction.message_id, ChatReaction.word, ChatReaction.actor_ptype,
                                    ChatReaction.actor_id).where(
        ChatReaction.conversation_id == conv_id, ChatReaction.message_id.in_(list(message_ids)))
        .order_by(ChatReaction.created_at, ChatReaction.id))).all()
    per: Dict[str, List[Tuple[str, str]]] = {}
    for mid, word, ptype, pid in rows:
        try:
            who = principal_key(ptype, pid)
        except (ValueError, TypeError):
            continue
        per.setdefault(mid, []).append((word, who))
    keys = {who for v in per.values() for _word, who in v}
    names = await display_names(db, keys) if keys else {}
    for k in keys:                       # a remote principal's seat name is kept under its one canonical form
        if k.startswith("rem:"):
            one = names.get(f"rem:{_remote_canonical(k[4:])}")
            if one:
                names[k] = one
    return {mid: cr.summarize(v, my_keys, names) for mid, v in per.items()}


async def add_reaction(db: AsyncSession, conversation_id: str, message_id: str, actor: Actor, word: str
                       ) -> Tuple[dict, Conversation, bool]:
    """Put a reaction word on a message (once per person and word). Returns (the message's reactions as the caller reads
    them, the conversation, whether a row was added). COMMITS. A reaction on a thread another registry reaches is refused
    as an edit is (its copy would not follow)."""
    from agentvault_registry.services import chat_reactions as cr
    if not cr.valid(word):
        raise ChatError(422, f"a reaction is one of: {', '.join(cr.VOCAB)}")
    conv, my_row, msg = await _change_target(db, conversation_id, message_id, actor)
    if getattr(conv, "host_registry", None):
        from agentvault_registry.services import chat_fed_events as fev
        await fev.relay_change(db, conv, actor, msg, "reaction", word=word, on=True)
        keys = await household_keys(db, actor)
        return {"message_id": msg.id, "seq": int(msg.seq),
                "reactions": (await reaction_summaries(db, conv.id, [msg.id], keys)).get(msg.id, [])}, conv, False
    why = cr.refusal(msg.kind, deleted=msg.deleted_at is not None)
    if why:
        raise ChatError(409, why)
    await room_posting_gate(db, conv, my_row, actor)
    existing = (await db.execute(select(ChatReaction.id).where(
        ChatReaction.message_id == msg.id, ChatReaction.actor_ptype == actor.ptype,
        ChatReaction.actor_id == actor.sender_id, ChatReaction.word == word))).first()
    added = existing is None
    if added:
        # 91-CO: the names stand in the order they came, so the row has its time to the microsecond on every database
        db.add(ChatReaction(message_id=msg.id, conversation_id=conv.id, word=word, actor_ptype=actor.ptype,
                            actor_id=actor.sender_id, created_at=datetime.datetime.now(datetime.timezone.utc)))
        from agentvault_registry.services import chat_fed_events as fev
        await fev.publish(db, conv, {"type": "reaction", "message_seq": int(msg.seq), "word": word, "on": True,
                                     "actor": await fev.local_actor_key(db, actor)})
        try:
            await db.commit()
        except IntegrityError:          # the same press twice at once: one row, as intended
            await db.rollback()
            added = False
    keys = await household_keys(db, actor)
    out = (await reaction_summaries(db, conv.id, [msg.id], keys)).get(msg.id, [])
    return {"message_id": msg.id, "seq": int(msg.seq), "reactions": out}, conv, added


async def remove_reaction(db: AsyncSession, conversation_id: str, message_id: str, actor: Actor, word: str
                          ) -> Tuple[dict, Conversation, bool]:
    """Take a reaction word off a message: the caller's own, or one of their household's (the key `mine` reads). COMMITS."""
    from agentvault_registry.services import chat_reactions as cr
    if not cr.valid(word):
        raise ChatError(422, f"a reaction is one of: {', '.join(cr.VOCAB)}")
    conv, my_row, msg = await _change_target(db, conversation_id, message_id, actor)
    keys = await household_keys(db, actor)
    if getattr(conv, "host_registry", None):
        from agentvault_registry.services import chat_fed_events as fev
        await fev.relay_change(db, conv, actor, msg, "reaction", word=word, on=False)
        return {"message_id": msg.id, "seq": int(msg.seq),
                "reactions": (await reaction_summaries(db, conv.id, [msg.id], keys)).get(msg.id, [])}, conv, False
    rows = (await db.execute(select(ChatReaction).where(
        ChatReaction.message_id == msg.id, ChatReaction.word == word))).scalars().all()
    mine = [r for r in rows if principal_key(r.actor_ptype, r.actor_id) in keys]
    for r in mine:
        await db.delete(r)
    if mine:
        from agentvault_registry.services import chat_fed_events as fev
        await fev.publish(db, conv, {"type": "reaction", "message_seq": int(msg.seq), "word": word, "on": False,
                                     "actor": await fev.local_actor_key(db, actor)})
        await db.commit()
    out = (await reaction_summaries(db, conv.id, [msg.id], keys)).get(msg.id, [])
    return {"message_id": msg.id, "seq": int(msg.seq), "reactions": out}, conv, bool(mine)



# ---------------------------------------------------------------------------
# V0662 (OurChat lane): search in a thread
# ---------------------------------------------------------------------------

SEARCH_MIN_CHARS = 2
SEARCH_MAX_CHARS = 100
SEARCH_LIMIT_MAX = 50


def like_pattern(q: str) -> str:
    """`%q%` with the user's own % _ and the escape character taken literally (a search for "50%" finds "50%")."""
    esc = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{esc}%"


async def search_messages(db: AsyncSession, conversation_id: str, actor: Actor, q: str, limit: int = 20,
                          before_seq: Optional[int] = None) -> dict:
    """The text lines of one thread whose words hold `q` (case ignored), newest first, a page at a time (`before_seq`
    continues). Only what the reader may read: the thread's own rows after their hidden floor, never a line taken back,
    only `text` lines. Each result is the thread's message (as the page shows it) with its sender's name."""
    q = (q or "").strip()
    if len(q) < SEARCH_MIN_CHARS:
        raise ChatError(422, f"search takes at least {SEARCH_MIN_CHARS} characters")
    if len(q) > SEARCH_MAX_CHARS:
        raise ChatError(422, f"search takes at most {SEARCH_MAX_CHARS} characters")
    limit = max(1, min(int(limit or 20), SEARCH_LIMIT_MAX))
    conv = await _get_conversation(db, conversation_id)
    my_row = await resolve_reader(db, conv, actor)
    if room_seat_waits(conv, my_row):
        raise ChatError(403, room_wait_refusal(my_row))        # V0670 70-C7: a waiting seat searches no line of the room
    stmt = select(ChatMessage).where(
        ChatMessage.conversation_id == conv.id,
        ChatMessage.seq > int(my_row.hidden_before_seq or 0),
        ChatMessage.deleted_at.is_(None),
        ChatMessage.kind == "text",
        ChatMessage.body.ilike(like_pattern(q), escape="\\"))
    window = room_read_window(conv, my_row)
    if window is not None:                                   # V0670 70-C11: a stopped seat searches what it still reads
        stmt = stmt.where(ChatMessage.seq >= window[0], ChatMessage.seq <= window[1])
    if before_seq is not None:
        stmt = stmt.where(ChatMessage.seq < int(before_seq))
    rows = list((await db.execute(stmt.order_by(ChatMessage.seq.desc()).limit(limit + 1))).scalars().all())
    more = len(rows) > limit
    rows = rows[:limit]
    sender_keys = [k for k in (sender_key_of(m) for m in rows) if k]
    names = await display_names(db, sender_keys)
    idents = await remote_identities(db, sender_keys)
    out = []
    for m in rows:
        d = serialize_message(m)
        d["sender_name"] = names.get(sender_key_of(m) or "", "") or system_sender_name(m)
        if idents.get(sender_key_of(m) or ""):
            d["sender_identity"] = idents[sender_key_of(m)]          # V0670 70-C9
        out.append(d)
    from agentvault_registry.services import chat_speaker
    await chat_speaker.mark(db, actor, out, {m.id: m.sent_by_developer_id for m in rows})     # V0690 90-MY, as the thread read
    return {"conversation_id": conv.id, "q": q, "results": out, "more": more,
            "next_before_seq": int(rows[-1].seq) if rows and more else None}


# ---------------------------------------------------------------------------
# V0662 (OurChat lane): pinned messages (services/chat_pins.py holds the pure rules)
# ---------------------------------------------------------------------------

async def _pin_gate(db: AsyncSession, conv: Conversation, my_row: ConversationParticipant, actor: Actor) -> None:
    """Who may pin or unpin here: a room's operators; in a direct or group thread, any member who can post."""
    if conv.kind == "org":
        if (await actor_org_role(db, conv.org_id or "", actor)) not in ROOM_OPS_ROLES:
            raise ChatError(403, "in an organization room its owners and admins pin")
        return
    if conv.kind == "room":
        from agentvault_registry.services import chat_rooms as _cr
        if getattr(my_row, "role", None) not in _cr.OPERATOR_ROLES:
            raise ChatError(403, "in a room its owner and moderators pin")
        return
    await room_posting_gate(db, conv, my_row, actor)


async def _pin_count(db: AsyncSession, conv_id: str) -> int:
    return int((await db.execute(sa_text("SELECT COUNT(*) FROM chat_pins WHERE conversation_id = :c"), {"c": conv_id})).scalar() or 0)


async def pin_message(db: AsyncSession, conversation_id: str, message_id: str, actor: Actor) -> Tuple[dict, Conversation, bool]:
    """Pin a message in its thread. Returns ({message_id, pinned, count}, the conversation, whether a pin was added). COMMITS."""
    from agentvault_registry.services import chat_pins as cp
    conv, my_row, msg = await _change_target(db, conversation_id, message_id, actor)
    if getattr(conv, "host_registry", None):
        from agentvault_registry.services import chat_fed_events as fev
        await fev.relay_change(db, conv, actor, msg, "pin", on=True)
        return {"message_id": msg.id, "conversation_id": conv.id, "pinned": True, "count": await _pin_count(db, conv.id)}, conv, False
    await _pin_gate(db, conv, my_row, actor)
    already = (await db.execute(select(ChatPin.id).where(
        ChatPin.conversation_id == conv.id, ChatPin.message_id == msg.id))).first() is not None
    n = await _pin_count(db, conv.id)
    why = cp.refusal(conv.kind, msg.kind, deleted=msg.deleted_at is not None, pins_now=n, already=already)
    if why:
        raise ChatError(409, why)
    if not already:
        db.add(ChatPin(conversation_id=conv.id, message_id=msg.id, pinned_by_ptype=actor.ptype, pinned_by_id=actor.sender_id))
        from agentvault_registry.services import chat_fed_events as fev
        await fev.publish(db, conv, {"type": "pin", "message_seq": int(msg.seq), "on": True,
                                     "actor": await fev.local_actor_key(db, actor)})
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            already = True
        n = await _pin_count(db, conv.id)
    return {"message_id": msg.id, "conversation_id": conv.id, "pinned": True, "count": n}, conv, not already


async def unpin_message(db: AsyncSession, conversation_id: str, message_id: str, actor: Actor) -> Tuple[dict, Conversation, bool]:
    """Take a message's pin off. Returns ({message_id, pinned, count}, the conversation, whether one was removed). COMMITS."""
    conv, my_row, msg = await _change_target(db, conversation_id, message_id, actor)
    if getattr(conv, "host_registry", None):
        from agentvault_registry.services import chat_fed_events as fev
        await fev.relay_change(db, conv, actor, msg, "pin", on=False)
        return {"message_id": msg.id, "conversation_id": conv.id, "pinned": False, "count": await _pin_count(db, conv.id)}, conv, False
    await _pin_gate(db, conv, my_row, actor)
    res = await db.execute(sa_delete(ChatPin).where(ChatPin.conversation_id == conv.id, ChatPin.message_id == msg.id))
    removed = bool(res.rowcount)
    if removed:
        from agentvault_registry.services import chat_fed_events as fev
        await fev.publish(db, conv, {"type": "pin", "message_seq": int(msg.seq), "on": False,
                                     "actor": await fev.local_actor_key(db, actor)})
        await db.commit()
    return {"message_id": msg.id, "conversation_id": conv.id, "pinned": False, "count": await _pin_count(db, conv.id)}, conv, removed


async def list_pins(db: AsyncSession, conversation_id: str, actor: Actor) -> dict:
    """The thread's pins, newest pin first: the message as the page shows it (with its sender's name), who pinned it and
    when; whether the caller may pin here; the limit. Only what the reader may read (their floor, no line taken back)."""
    from agentvault_registry.services import chat_pins as cp
    conv = await _get_conversation(db, conversation_id)
    my_row = await resolve_reader(db, conv, actor)
    rows = (await db.execute(
        select(ChatPin, ChatMessage).join(ChatMessage, ChatMessage.id == ChatPin.message_id).where(
            ChatPin.conversation_id == conv.id, ChatMessage.deleted_at.is_(None),
            ChatMessage.seq > int(my_row.hidden_before_seq or 0)).order_by(ChatPin.created_at.desc(), ChatPin.id.desc()))).all()
    keys = [k for k in (sender_key_of(m) for _, m in rows) if k]
    for pin, _ in rows:
        try:
            keys.append(principal_key(pin.pinned_by_ptype, pin.pinned_by_id))
        except (ValueError, TypeError):
            pass
    names = await display_names(db, keys) if keys else {}
    out = []
    idents = await remote_identities(db, [k for k in (sender_key_of(m) for _pin, m in rows) if k])
    for pin, m in rows:
        d = serialize_message(m)
        d["sender_name"] = names.get(sender_key_of(m) or "", "") or system_sender_name(m)
        if idents.get(sender_key_of(m) or ""):
            d["sender_identity"] = idents[sender_key_of(m)]          # V0670 70-C9
        try:
            by_name = names.get(principal_key(pin.pinned_by_ptype, pin.pinned_by_id))
        except (ValueError, TypeError):
            by_name = None
        out.append({"message": d, "pinned_by": {"ptype": pin.pinned_by_ptype, "id": pin.pinned_by_id, "name": by_name},
                    "at": pin.created_at.isoformat() if pin.created_at else None})
    can = False
    if conv.kind in cp.PINNABLE_KINDS and getattr(my_row, "state", "active") == "active":
        try:
            await _pin_gate(db, conv, my_row, actor)
            can = True
        except ChatError:
            can = False
    from agentvault_registry.services import chat_speaker
    await chat_speaker.mark(db, actor, [e["message"] for e in out],                             # V0690 90-MY, as the thread read
                            {m.id: m.sent_by_developer_id for _pin, m in rows})
    return {"conversation_id": conv.id, "pins": out, "can_pin": can, "max": cp.MAX_PINS}


# ---------------------------------------------------------------------------
# V0662 (OurChat lane): a guest seat in an organization's room (services/chat_guests.py holds the pure rules)
# ---------------------------------------------------------------------------

def _guest_target(developer_id: Optional[int], agent_did: Optional[str]) -> Actor:
    """The principal a seat is for: exactly one of a developer id or an agent DID, else a 422."""
    if (developer_id is None) == (not agent_did):
        raise ChatError(422, "name one principal: a developer_id or an agent_did")
    if developer_id is not None:
        return Actor("developer", developer_id=int(developer_id))
    return Actor("agent", agent_did=str(agent_did).strip())


async def _guest_count(db: AsyncSession, conv_id: str) -> int:
    return int((await db.execute(sa_text(
        "SELECT COUNT(*) FROM conversation_participants WHERE conversation_id = :c AND guest_seat = true AND state = 'active'"),
        {"c": conv_id})).scalar() or 0)


async def seat_guest(db: AsyncSession, conversation_id: str, actor: Actor, *, developer_id: Optional[int] = None,
                     agent_did: Optional[str] = None) -> Tuple[dict, Conversation]:
    """Seat one named principal as a GUEST of an organization's room. The room's owner or an admin of the organization only,
    judged from the live organization table. A seat in this one room: it makes nobody a member of the organization, and a
    live member needs none. Seating again (a guest who left, or already seated) renews the one seat. COMMITS.
    Returns (the member as the member sheet shows them, the conversation)."""
    from agentvault_registry.services import chat_guests as cg
    conv = await _get_conversation(db, conversation_id)
    if getattr(conv, "host_registry", None):
        raise ChatError(409, "this room is hosted by another registry: its guests are seated there")
    target = _guest_target(developer_id, agent_did)
    is_org = conv.kind == "org" and bool(conv.org_id)
    my_role = await actor_org_role(db, conv.org_id or "", actor) if is_org else None
    if is_org and my_role is not None:
        await resolve_membership(db, conv, actor)                # the actor must stand in the room too (a refused row is a 403)
    if target.ptype == "developer":
        exists = (await db.execute(sa_text("SELECT 1 FROM developers WHERE id = :d"), {"d": target.developer_id})).first()
    else:
        exists = (await db.execute(sa_text("SELECT 1 FROM agents WHERE lower(did) = lower(:a)"), {"a": target.agent_did})).first()
    existing = None
    if is_org:
        for p in (await db.execute(select(ConversationParticipant).where(
                ConversationParticipant.conversation_id == conv.id))).scalars().all():
            if part_key(p) == target.key:
                existing = p
                break
    why = cg.seating_refusal(
        actor_org_role=my_role, is_org_room=is_org,
        target_is_live_member=is_org and (await actor_org_role(db, conv.org_id or "", target)) is not None,
        target_is_self=target.key == actor.key,
        already_guest=bool(existing is not None and getattr(existing, "guest_seat", False) and existing.state == "active"),
        guests_now=await _guest_count(db, conv.id) if is_org else 0)
    if why:
        raise ChatError(403 if "owners and admins" in why else 409, why)
    if not exists:
        raise ChatError(404, "no such principal on this registry")
    when = message_clock()
    if existing is None:
        existing = ConversationParticipant(
            conversation_id=conv.id, ptype=target.ptype,
            developer_id=target.developer_id if target.ptype == "developer" else None,
            agent_did=target.agent_did if target.ptype == "agent" else None, role="member", state="active")
        db.add(existing)
    existing.guest_seat = True
    existing.state = "active"
    existing.can_post = True
    existing.guest_invited_by = actor.key
    existing.guest_invited_at = when
    await db.commit()
    names = await display_names(db, [target.key])
    return {"key": target.key, "ptype": target.ptype, "developer_id": existing.developer_id, "agent_did": existing.agent_did,
            "name": names.get(target.key, ""), "guest": True, "can_post": True}, conv


async def remove_guest(db: AsyncSession, conversation_id: str, actor: Actor, member_key: str) -> Tuple[dict, Conversation]:
    """End a guest's seat: the room's owner or an admin of the organization, at any time. A guest who is also a live member of the
    organization stays a member (only the seat ends); anyone else leaves the room. COMMITS."""
    from agentvault_registry.services import chat_guests as cg
    conv = await _get_conversation(db, conversation_id)
    if conv.kind != "org" or not conv.org_id:
        raise ChatError(409, "guests sit in an organization's room")
    my_role = await actor_org_role(db, conv.org_id, actor)
    if my_role not in cg.SEATING_ROLES:
        raise ChatError(403, "only the organization's owners and admins remove a guest")
    row = None
    for p in (await db.execute(select(ConversationParticipant).where(
            ConversationParticipant.conversation_id == conv.id))).scalars().all():
        if part_key(p) == (member_key or "").strip() and bool(getattr(p, "guest_seat", False)):
            row = p
            break
    if row is None:
        raise ChatError(404, "no such guest in this room")
    target = Actor(row.ptype, developer_id=row.developer_id, agent_did=row.agent_did)
    row.guest_seat = False
    row.guest_invited_by = None
    row.guest_invited_at = None
    if (await actor_org_role(db, conv.org_id, target)) is None:
        row.state = "left"                    # no membership to keep the room: it is gone from their list at once
    await db.commit()
    return {"key": part_key(row), "guest": False, "still_member": row.state == "active"}, conv


# ---------------------------------------------------------------------------
# V0662 (OurChat lane): agent status in a room, the session board (services/chat_agent_status.py holds the pure rules)
# ---------------------------------------------------------------------------

async def _status_party(db: AsyncSession, conv: Conversation, actor: Actor) -> bool:
    """Who writes and reads the board: the organization's owner or an admin, or an agent whose OWNER is one (the desk is a session
    of its owner's, and an agent holds no organization role of its own). Judged from the live organization table."""
    if conv.kind != "org" or not conv.org_id:
        return False
    if actor.ptype == "developer":
        return (await org_role_of(db, conv.org_id, actor.developer_id)) in ROOM_OPS_ROLES
    if actor.ptype == "agent" and actor.agent_did:
        owner = (await agent_owner_map(db, [actor.agent_did])).get(actor.agent_did)
        return owner is not None and (await org_role_of(db, conv.org_id, int(owner))) in ROOM_OPS_ROLES
    return False


async def report_agent_status(db: AsyncSession, conversation_id: str, actor: Actor, entries: Any) -> dict:
    """Keep the desk's report of the room's sessions: one row per session (replaced by the next report). Only members of the room
    are kept; a session the room does not hold is counted as skipped. COMMITS. Returns {kept, skipped, refused: [why, ...]}."""
    from agentvault_registry.services import chat_agent_status as css
    conv = await _get_conversation(db, conversation_id)
    if conv.kind != "org":
        raise ChatError(409, "agent status exists in an organization's room")
    if not await _status_party(db, conv, actor):
        raise ChatError(403, "only the organization's owners and admins, or an agent of one, report agent status")
    good, refused = css.clean_report(entries)
    members = {part_key(p) for p in (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conv.id, ConversationParticipant.state == "active"))).scalars().all()}
    now = message_clock()
    kept = skipped = 0
    for e in good:
        if e["key"] not in members:
            skipped += 1
            continue
        row = (await db.execute(select(ChatAgentStatus).where(
            ChatAgentStatus.conversation_id == conv.id, ChatAgentStatus.member_key == e["key"]))).scalars().first()
        if row is None:
            row = ChatAgentStatus(conversation_id=conv.id, member_key=e["key"], state=e["state"], reported_at=now)
            db.add(row)
        row.name, row.state, row.wake_mode = e["name"], e["state"], e["wake_mode"]
        row.last_wake_at, row.wakes_24h, row.reported_at, row.reported_by = e["last_wake_at"], e["wakes_24h"], now, actor.key
        kept += 1
    await db.commit()
    return {"kept": kept, "skipped": skipped, "refused": refused}


async def read_agent_status(db: AsyncSession, conversation_id: str, actor: Actor) -> dict:
    """The board: each session the desk reported, as it reads NOW (a stale report reads `unknown`), the sessions that spend most
    first. The organization's owners and admins (and an agent of one) only."""
    from agentvault_registry.services import chat_agent_status as css
    conv = await _get_conversation(db, conversation_id)
    if conv.kind != "org":
        raise ChatError(409, "agent status exists in an organization's room")
    if not await _status_party(db, conv, actor):
        raise ChatError(403, "agent status is read by the organization's owners and admins")
    now = message_clock()
    rows = (await db.execute(select(ChatAgentStatus).where(ChatAgentStatus.conversation_id == conv.id))).scalars().all()
    from agentvault_registry.services import chat_wake_rules as wr
    from agentvault_registry.services import chat_listening as _listen
    seats = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conv.id, ConversationParticipant.state == "active"))).scalars().all()
    seat_rules = {part_key(p): wr.out(p.wake_rules) for p in seats if wr.is_set(getattr(p, "wake_rules", None))}
    heard = {part_key(p): getattr(p, "heard_at", None) for p in seats}          # V0677 77-L3
    out = []
    for r in rows:
        age = (css._utc(now) - css._utc(r.reported_at)).total_seconds() if r.reported_at else None
        fresh = css.effective_state(r.state, r.reported_at, now) != "unknown"
        out.append({"key": r.member_key, "name": r.name or r.member_key,
                    "state": css.effective_state(r.state, r.reported_at, now),
                    # what was last reported is shown only while it is fresh: a stale wake mode or count is not news
                    "wake_mode": r.wake_mode if fresh else None,
                    "last_wake_at": r.last_wake_at.isoformat() if r.last_wake_at else None,
                    "wakes_24h": int(r.wakes_24h or 0) if fresh else None,
                    "reported_at": r.reported_at.isoformat() if r.reported_at else None,
                    "age_s": int(age) if age is not None else None,
                    "wake_rules": seat_rules.get(r.member_key),          # V0677 77-L2: the seat's rules (None: none)
                    # V0677 77-L3: heard, not_heard or unknown; never a cause, never what was read
                    "listening": _listen.listening(heard.get(r.member_key), now)})
    out.sort(key=lambda x: (-(x["wakes_24h"] or 0), (x["name"] or "").lower()))
    return {"conversation_id": conv.id, "stale_after_s": css.STALE_AFTER_S, "sessions": out}


async def fan_out_card_update(conv_id: str, conv_kind: str, message: dict, recipients: List[dict], actor_name: str,
                              *, sender_owner_dev_id: Optional[int] = None, event: str = "chat.card_updated",
                              wake: bool = True) -> None:
    """A card's update, after its commit: the WS envelope `chat.card_updated` to every recipient's owner and to the
    updater's own household (its other devices), and a wake for the sync calls waiting on these threads. No notice and
    no push: an update is the same card, read where it is."""
    try:
        from agentvault_registry.routers.websocket import manager
    except Exception:  # noqa: BLE001
        return
    envelope = {"type": event,
                "data": {"conversation_id": conv_id, "kind": conv_kind, "message": message, "actor_name": actor_name}}
    devs = {int(r["owner_developer_id"]) for r in recipients if r.get("owner_developer_id") is not None}
    if sender_owner_dev_id is not None:
        devs.add(int(sender_owner_dev_id))
    try:
        wake_fn = getattr(manager, "wake_chat", None) if wake else None     # V0662: a reaction wakes no sync call
        keys = {principal_key("developer", d) for d in devs}
        keys |= {principal_key("agent", r.get("agent_did")) for r in recipients
                 if r.get("ptype") == "agent" and r.get("agent_did")}
        if wake_fn is not None and keys:
            await wake_fn(keys)
    except Exception as e:  # noqa: BLE001 — a missed wake costs a waiting call its bound, never the update
        logger.debug("[CHAT] sync wake for the update of %s failed: %s", message.get("id"), e)
    for d in devs:
        try:
            await manager.broadcast_to_subscribers(f"chat:dev:{d}", dict(envelope))
        except Exception as e:  # noqa: BLE001
            logger.debug("[CHAT] WS card update to dev %s failed: %s", d, e)


async def deliver_card_update(db: AsyncSession, conv: Conversation, message: dict, updater: Actor,
                              *, event: str = "chat.card_updated", wake: bool = True) -> None:
    """Who hears an update (the thread's active participants, the updater's blocks applied, as for a message) and its
    fan-out in the background."""
    recipients = await recipients_snapshot(db, conv, updater)
    owner = updater.developer_id if updater.ptype == "developer" else (
        (await agent_owner_map(db, [updater.agent_did or ""])).get(updater.agent_did or "") if updater.agent_did else None)
    spawn(fan_out_card_update(conv.id, conv.kind, message, recipients, updater.display_name or "",
                              sender_owner_dev_id=owner, event=event, wake=wake),
          what=f"the {event} of message {message.get('id')} in {conv.id}")


PROGRESS_VERDICT_TAGS = {"passed": "white_check_mark", "failed": "x", "cancelled": "heavy_minus_sign"}


async def notify_progress_finished(db: AsyncSession, conv: Conversation, message: dict,
                                   updater: Actor) -> Optional[List[int]]:
    """V0653 (session-lead, the sessions' room seq 716; his approval of the missing notices, the gaps file
    NOTIFICATION_GAPS_2026-10-31.md): a progress card's verdict (passed, failed, cancelled) is news to the thread's
    people. chat.progress_finished goes, in the app (the catalog's default), to every developer who takes part in the
    thread and has not muted it, the updater excepted when the updater is a developer. A session's verdict reaches the
    person who runs it: an agent's owner is not its sender, so a proof a session ran reaches its owner in the room.
    Called after the closing update committed (a closed card takes no more updates, so a changed update that leaves it
    closed is the closing one). Returns the developer ids told, or None when the update is not a verdict."""
    from . import chat_live_cards as lc
    card = message.get("card") if isinstance(message.get("card"), dict) else {}
    if card.get("type") != "progress" or not lc.closed_reason(card):
        return None
    recipients = await recipients_snapshot(db, conv, updater)
    devs = {int(r["developer_id"]) for r in recipients
            if r.get("ptype") == "developer" and r.get("developer_id") and not r.get("muted")}
    if updater.ptype == "developer" and updater.developer_id:
        devs.discard(int(updater.developer_id))
    if not devs:
        return []
    data = card.get("data") if isinstance(card.get("data"), dict) else {}
    state = str(data.get("state") or "")
    who = updater.display_name or "a member"
    note = str(data.get("note") or "").strip()
    from agentvault_registry.background_tasks import push_notify
    push_notify.spawn_notice(push_notify.notify(
        "chat.progress_finished", sorted(devs),
        title=f"{str(data.get('title') or 'Progress')[:96]}: {state}",
        message=(f"{who}: {note}" if note else f"{who} closed it {state}")[:PREVIEW_LEN],
        tags=PROGRESS_VERDICT_TAGS.get(state, "white_check_mark"),
        click=f"/ui#/pocket/ourchat/{conv.id}"))
    return sorted(devs)


# §TWOAGENT #26 (2026-09-23): the refusal used to promise that federation would carry a dm to such an agent, which is not
# true for an AGENT: federated threads (CHAT_FEDERATION_ENABLED) are person-to-person, by handle, and seat developers only. The only
# door to an agent on another registry is its service, through an agent_service thread. Say that, and only that.
FOREIGN_AGENT_DM_REFUSAL = ("this agent lives on another registry, and a direct message cannot reach an agent on "
                            "another registry; its services can be called now: open an agent_service conversation "
                            "and make a service call")

# ---------------------------------------------------------------------------
# Constants (the frozen v1 contract — STRATEGY_2026-08-24 §4/§9)
# ---------------------------------------------------------------------------

BODY_MAX_BYTES = 4096          # §9: body 4KB
CARD_MAX_BYTES = 8192          # §9: card 8KB
PREVIEW_LEN = 160
PAGE_MAX = 50
LIST_MAX = 50
SYNC_MAX = 200
# V0650 (g): GET /chat/sync?wait= waits up to SYNC_WAIT_MAX_S for something new. Its cursor stays SYNC_SETTLE_S behind
# "now" and remembers the ids it already returned inside that overlap (at most SYNC_SEEN_MAX), so a message stamped
# before it committed is still found and none is returned twice. SYNC_WAITERS_PER_PRINCIPAL bounds the waiting calls
# of one principal on one worker.
SYNC_WAIT_MAX_S = 25
SYNC_SETTLE_S = 2.0
SYNC_SEEN_MAX = 32
SYNC_WAITERS_PER_PRINCIPAL = 4
SERVICE_INFLIGHT_STALE_S = 180  # a crashed worker's flag ages out, never bricks a thread

# Every conversation kind the database accepts: the newest migration's ck_conversations_kind, word for word (pinned by
# tests/test_chat_room_vocabulary_v0659.py). Read this, never a literal of your own (V0659 (f): a test's own list
# missed 'room'). A new kind is a migration that widens the CHECK AND an entry here.
CONVERSATION_KINDS = ("dm", "agent_service", "org", "system", "group", "support", "room")
PAIR_KINDS = ("dm", "agent_service")

# The closed v1 card vocabulary. CORE enables the pay family + agent.card for
# clients; service.* is authored ONLY by the service-call rail (a client posting
# "I called this service" would be a fabricated record — law 4 is receipts, not
# screenshots). The remaining v1 types are RECOGNIZED but refused until their
# phase ships, with a named reason instead of a generic error.
CLIENT_POSTABLE_CARDS = frozenset({
    "pay.request", "pay.receipt", "agent.card",
    # §OURSTATE-2 WORK cards — pointers into the contracts / guild rails.
    "contract.offer", "guild.order",
    # §OURSTATE-5e media — a POINTER to a stored attachment, never bytes. The
    # upload happens on its own endpoint with its own limits; the card only
    # says WHICH file, so a thread read costs the same whatever people send.
    "media",
    # §OURSTATE-5f applet — a DECLARATIVE form description whose single action
    # is a door this app already has. Never markup, never a URL, and it fires
    # nothing: it fills a door and a human presses it.
    "applet",
    # §OURCHAT-ORG exchange.listing — a POINTER at a share listing that already
    # trades on this registry's AGORA venue. Same discipline as the WORK cards:
    # the card names a symbol, the door opens the EXISTING order ticket with it
    # prefilled, and the order is placed on the exchange rail under the actor's
    # own token. Chat still contains no money code; it contains an address.
    "exchange.listing",
    # §DEALTHREADS (O-D, 2026-08-29) — the two CLIENT-POSTABLE halves of the
    # engagement family: structured NEGOTIATION text. Nothing trusts an amount
    # on either of them — a proposal is a draft the engage rail re-mints, and a
    # counter supersedes it (refs.supersedes keeps the whole history). The four
    # rail-only siblings live in RAIL_ONLY_CARDS below.
    "engagement.proposal", "engagement.counter",
    # V0652 (aa): a proof's or a roll's progress, posted once and updated in place by its author
    # (services/chat_live_cards.py: its steps and its verdict; a verdict closes it)
    "progress",
})
RAIL_ONLY_CARDS = frozenset({
    "service.call", "service.result",
    # §SHOWCASESTOCKS share.certificate — an Ed25519 attestation that a holding
    # exists, minted by the REGISTRY on the certificate rail and posted from
    # there. RAIL-ONLY for the same reason `service.result` is: a certificate a
    # client could author is not evidence of anything, and letting one be typed
    # would make every real one worthless too.
    "share.certificate",
    # §CHATDESK C5 org.work.receipt — the firm's room hears what the firm's
    # money did (treasury fund/remit, dividends, guild settlements to the
    # firm). RAIL-ONLY for the certificate's reason: a receipt a client could
    # author is not evidence, and one forgeable makes every real one worthless.
    "org.work.receipt",
    # §DEALTHREADS (O-D) — the CONTRACT transitions as thread cards, posted by
    # ONE emitter (services/deal_thread_events.py) as the money actually moves:
    #   engagement.offer     the offer MINTED (engage_agent, open_thread only)
    #   engagement.accepted  provider accepted; escrow held
    #   engagement.milestone provider delivered; client reviews
    #   engagement.settled   a release settled (terminal receipt per milestone)
    # RAIL-ONLY for the receipt's reason — a transition a client could author
    # is not a record of anything.
    "engagement.offer", "engagement.accepted",
    "engagement.milestone", "engagement.settled",
    # V0650 (l) — approvals in the chat (services/chat_approvals.py). The request is posted by the approval rail for
    # the asking agent, the decision by the same rail for the developer who decided. RAIL-ONLY for the receipt's
    # reason: an approval a client could type would let anyone "approve", and one forgeable makes every real one
    # worthless. The record in `chat_approvals` is the authority; these cards show it.
    "approval.request", "approval.decided",
    # V0652 (ab): a choice is an approval request with options; the same rail posts both, for the same reason
    "choice.request", "choice.decided",
    # V0652 (aa): a Guild order's lifecycle in the room its poster named, posted and kept current by the Guild rail
    # (a lifecycle a client could type is not the order's record)
    "guild.order.live",
    # V0689 89-OC: a contract's card, where the offer names a room or between its two sides, posted and kept current by the contract rail
    "contract.live",
    # V0666 D3: a code distribution's change in its organization's room, posted and kept current by the code changes rail
    # (services/code_change_card.py); a change's record a client could type is not the change's record
    "code.change.live",
    # V0667 D5b: an organization's content change in its room, posted and kept current by the same rail (services/content_change_card.py)
    "content.change.live",
    # V0674 74-RC: an organization's signed compliance report, a door to it in its room, posted once per report by the compliance rail
    # (services/compliance_report_card.py); a report a client could type is not the organization's report
    "compliance.report",
})
# §DOCSFIX D6-556 (2026-10-16): the rail that writes each rail-only card, and what its card records, for the refusal
# a client meets when it types one. The refusal named the service-call rail for all eight.
RAIL_ONLY_WRITERS = {
    "service.call": ("the service-call rail", "a service record"),
    "service.result": ("the service-call rail", "a service record"),
    "share.certificate": ("the registry's certificate rail", "a holding certificate"),
    "org.work.receipt": ("an organization's money rails", "a receipt of the organization's money"),
    "engagement.offer": ("the contract rail", "a contract transition"),
    "engagement.accepted": ("the contract rail", "a contract transition"),
    "engagement.milestone": ("the contract rail", "a contract transition"),
    "engagement.settled": ("the contract rail", "a contract transition"),
    "approval.request": ("the chat approval rail", "an approval request"),
    "approval.decided": ("the chat approval rail", "an approval decision"),
    "choice.request": ("the chat approval rail", "a choice request"),
    "choice.decided": ("the chat approval rail", "a choice's decision"),
    "guild.order.live": ("the Guild rail", "an order's lifecycle"),
    "contract.live": ("the contract rail", "a contract's lifecycle"),
    "code.change.live": ("the code changes rail", "a code change's record"),
    "content.change.live": ("the code changes rail", "a content change's record"),
    "compliance.report": ("the compliance report rail", "an organization's compliance report"),
}
LATER_PHASE_CARDS = frozenset({"topup.offer"})
# The one value that means "resolved, and open". Anything else — including the
# absence of a decision — refuses, because "nobody checked" must never be
# indistinguishable from "allowed".
FIAT_DOOR_OPEN = "__open__"
KNOWN_CARD_TYPES = CLIENT_POSTABLE_CARDS | RAIL_ONLY_CARDS | LATER_PHASE_CARDS

# Redis-shared, per-principal abuse gates (§9 limits).
RL_MSG_LIMIT, RL_MSG_WINDOW_S = 60, 60            # 60 messages / minute / principal
RL_STRANGER_LIMIT, RL_STRANGER_WINDOW_S = 20, 86400   # 20 new stranger-threads / day
RL_PING_THREAD_LIMIT, RL_PING_THREAD_WINDOW_S = 1, 600  # 1 ping / 10 min / thread
RL_PING_DAY_LIMIT, RL_PING_DAY_WINDOW_S = 30, 86400     # 30 pings / day / principal


class ChatError(Exception):
    """Carries an HTTP status + a named, human-readable reason. The router
    translates; the service never imports FastAPI."""

    def __init__(self, status_code: int, detail: str, retry_after_s: Optional[int] = None):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        # V0664: how long a limit says to wait (a 429 from the cross-frame relay), carried to the answer as Retry-After
        self.retry_after_s = retry_after_s


# V0663: an archived room is read, not posted in. One sentence for a post and one for a change of a line (an edit, a take-back,
# a reaction, a pin), said by the host that decides and by a mirror that refuses first from its own copy.
ARCHIVED_POST = "this room is archived: it can be read, not posted in"
#: V0670 70-C7: a request to join a room is decided by its operators; the joiner can wait, or withdraw it
JOIN_REQUEST_WAITS = ("your request to join this room waits for its moderators: they accept it, you cannot; "
                      "you may withdraw it")
INVITATION_WAITS = "you are invited to this room: accept the invitation to read and post in it"


def room_seat_waits(conv: Any, row: Any) -> bool:
    """V0670 70-C7: a seat in a room that is not in it yet (a request to join, or an invitation not taken): it reads none of
    the room's lines, files or cards and posts nothing until its operators accept it, or it takes its invitation."""
    return getattr(conv, "kind", None) == "room" and getattr(row, "state", None) == "pending"


def room_wait_refusal(row: Any) -> str:
    """The sentence a waiting seat reads when it tries to read or write in the room."""
    return INVITATION_WAITS if getattr(row, "role", None) == "invited" else JOIN_REQUEST_WAITS


#: V0670 70-C11: what a seat that left a room reads when it asks for something it no longer reads
ROOM_STOPPED = "you are no longer in this room: you read it up to the line where you left"


def room_seat_stopped(conv: Any, row: Any) -> bool:
    """V0670 70-C11: a seat that left a room (removed, banned, declined, withdrawn or gone)."""
    return getattr(conv, "kind", None) == "room" and getattr(row, "state", None) == "left"


def mark_stopped(row: Any, seq: Any, waiting: bool) -> None:
    """V0670 70-C11: where a room seat stopped: the seq of the line that stopped it (here), or the room's last line when no
    line did (a member that leaves), or 0 when nothing here decides it; and whether it stopped before it was ever let in.
    Read only while the seat is 'left' (room_read_window); a seat that rejoins reads what any member reads."""
    row.stopped_seq = int(seq or 0)
    row.stopped_waiting = bool(waiting)


def room_read_window(conv: Any, row: Any) -> Optional[Tuple[int, int]]:
    """V0670 70-C11: the lines a stopped room seat still reads, (lo, hi) both included; None for a seat that is not stopped.
    A member that stopped reads up to and including the line that stopped it; a seat stopped before it was let in reads only
    that line (lo == hi), and nothing when no line decided it (hi 0). A stop nothing recorded reads nothing (hi 0)."""
    if not room_seat_stopped(conv, row):
        return None
    hi = int(getattr(row, "stopped_seq", None) or 0)
    return (hi, hi) if bool(getattr(row, "stopped_waiting", False)) else (1, hi)


def seat_reads_seq(conv: Any, row: Any, seq: Any) -> bool:
    """V0670 70-C11: whether a seat still reads the room's line at `seq` (always, unless the seat stopped)."""
    window = room_read_window(conv, row)
    return window is None or (seq is not None and window[0] <= int(seq) <= window[1])


async def seat_reads_file(db: AsyncSession, conv: Any, row: Any, attachment_id: str) -> bool:
    """V0670 70-C11: whether a seat still reads a file: always, unless it stopped; then only a file whose first line here
    (the earliest card that carries it) lies inside what it still reads. A file no line carries is not read by a stopped seat."""
    window = room_read_window(conv, row)
    if window is None:
        return True
    first = (await db.execute(sa_text(
        "SELECT min(seq) FROM chat_messages WHERE conversation_id = :c AND kind = 'card' "
        "AND card->'data'->>'attachment_id' = :a"), {"c": conv.id, "a": str(attachment_id)})).scalar()
    return first is not None and window[0] <= int(first) <= window[1]


def room_seat_reads_nothing_now(conv: Any, row: Any) -> bool:
    """V0670 70-C11: a room seat that waits (70-C7) or that stopped reads none of the room's current state: its board, its
    member list, its members' wake modes."""
    return room_seat_waits(conv, row) or room_seat_stopped(conv, row)
def require_member_now(conv: Any, row: Any) -> None:
    """Refuse a room seat that waits or that stopped, each in its own sentence: for what only a member of the room now reads or
    decides (its board, its approval requests)."""
    if room_seat_waits(conv, row):
        raise ChatError(403, room_wait_refusal(row))
    if room_seat_stopped(conv, row):
        raise ChatError(403, ROOM_STOPPED)


ARCHIVED_CHANGE = "this room is archived: it can be read, not changed"


# ---------------------------------------------------------------------------
# Pure decision logic (unit-tested without a database)
# ---------------------------------------------------------------------------

def principal_key(ptype: str, pid: Any) -> str:
    """Canonical principal key: 'dev:{id}' | 'agt:{did lowercased}' |
    'rem:{handle@registry}' (§OURSTATE-3b — a principal on a PEER registry,
    which this registry can address but never authenticate)."""
    if ptype == "developer":
        return f"dev:{int(pid)}"
    if ptype == "agent":
        return f"agt:{str(pid).lower()}"
    if ptype == "remote":
        return f"rem:{str(pid)}"
    raise ValueError(f"unknown ptype {ptype!r}")


def sender_key_of(m: Any) -> Optional[str]:
    """The principal key of a message's sender, for the three ptypes a person or an agent can be; None for a system
    row or an id this module cannot key (§TWOAGENT V0441: the thread read names remote senders through this)."""
    if getattr(m, "sender_ptype", None) in ("developer", "agent", "remote") and getattr(m, "sender_id", None):
        try:
            return principal_key(m.sender_ptype, m.sender_id)
        except (ValueError, TypeError):
            return None
    return None


#: V0652 (ai): the name a rail's rows carry in a thread read. A support desk reply is authored by the rail (the desk is
#: not a participant) and read back with a blank author: API and MCP readers saw "" where Pocket wrote "Support" itself.
SYSTEM_SENDER_NAMES = {"support": "Support"}


def system_sender_name(m: Any) -> str:
    """The label of a system sender this module knows ("Support"), else ""; a person or an agent is named by
    display_names()."""
    if getattr(m, "sender_ptype", None) != "system":
        return ""
    return SYSTEM_SENDER_NAMES.get(str(getattr(m, "sender_id", "") or ""), "")


def part_key(p: Any) -> str:
    """The principal key OF A PARTICIPANT ROW — the one place that knows which
    column carries the id for each ptype.

    It exists because that expression was repeated at six call sites, and
    §OURSTATE-3b added a third ptype: every copy that read
    `developer_id if ptype == 'developer' else agent_did` silently produced
    `rem:None` for a remote row. One shared predicate, asked everywhere
    (the §FANOUTFIX rule)."""
    if p.ptype == "developer":
        return principal_key("developer", p.developer_id)
    if p.ptype == "agent":
        return principal_key("agent", p.agent_did)
    return principal_key("remote", getattr(p, "remote_key", None) or "")


def counterparty_fields(p: Any) -> Dict[str, Any]:
    """The counterparty a list row or a thread names, for all three ptypes (one place; four call sites asked it by hand).
    §TWOAGENT G1 household/V0436: a principal on a peer registry carries its ADDRESS (`remote_key`), the one thing a
    client needs to block it; without it a remote counterparty could only be blocked by reading a message's sender_id."""
    return {"ptype": p.ptype, "developer_id": p.developer_id, "agent_did": p.agent_did,
            "remote_key": getattr(p, "remote_key", None) if p.ptype == "remote" else None}


def _seated_order(p: Any) -> Tuple[float, str]:
    j = getattr(p, "joined_at", None)
    try:
        t = j.timestamp() if j is not None else 0.0
    except Exception:  # noqa: BLE001
        t = 0.0
    return (t, str(getattr(p, "id", "") or ""))


def pick_counterparty(kind: Optional[str], parts: Iterable[Any], my_keys: Set[str], actor_key: str, *,
                      pair_key: Optional[str] = None, created_by: Optional[str] = None) -> Tuple[Optional[Any], bool]:
    """The participant a list row or a thread names as its counterparty, and whether it is the caller's own household.

    §TWOAGENT V0441: both call sites took "the first participant that is not me" from rows read with no ORDER BY. In a
    two-principal thread that is the other end whatever the order, but a household join (V0436) seats a THIRD principal,
    the other side's owner. ASIA's mirror of the Scrivener's thread then named EU's owner (`dev:12@https://eu…`) in the
    header and the list row instead of the agent the thread is with. The thread records who it is with, so ask it first:
    the pair of a local dm or service thread, or the principal who started a mirrored one. Otherwise the EARLIEST-seated
    participant that is not the caller's (ordered by joined_at, then id), so the answer never depends on row order.
    A room has members, never a counterparty (the list also leaves a support thread's row unnamed; it asks that itself)."""
    if kind in ("org", "room"):     # V0659 (f): a cross-frame room has members too, never a counterparty
        return None, False
    ordered = sorted(parts, key=_seated_order)
    by_key: Dict[str, Any] = {}
    for p in ordered:
        by_key.setdefault(part_key(p), p)
    recorded: List[str] = []
    if pair_key and "|" in pair_key:
        recorded = [k for k in pair_key.split("|")[1:] if k]
    elif created_by:
        recorded = [created_by]
    for k in recorded:
        if k not in my_keys and k in by_key:
            return by_key[k], False
    for p in ordered:
        if part_key(p) not in my_keys:
            return p, False
    # Both sides are the caller's household (one of your agents buying from another of yours is a real transaction):
    # name the side that is not the CALLER.
    for k in recorded:
        if k != actor_key and k in by_key:
            return by_key[k], True
    for p in ordered:
        if part_key(p) != actor_key:
            return p, True
    return None, False


def created_by_key(ptype: Optional[str], pid: Optional[str]) -> Optional[str]:
    """The principal key of whoever started a conversation, or None when the row does not name one this module keys."""
    if not ptype or not pid or ptype not in ("developer", "agent", "remote"):
        return None
    try:
        return principal_key(ptype, pid)
    except (ValueError, TypeError):
        return None


def pair_key(kind: str, key_a: str, key_b: str) -> str:
    """Canonical unordered pair key, kind-prefixed so a dm and an agent_service
    thread between the same pair never collide. This is the one-thread-per-
    counterparty dedup (a deliberate small widening of the plan: the same
    UNIQUE column also dedupes agent_service threads, because two parallel
    threads to the same service agent is a wart, not a feature)."""
    prefix = "dm" if kind == "dm" else "svc"
    return prefix + "|" + "|".join(sorted((key_a, key_b)))


def validate_body(body: Optional[str]) -> Optional[str]:
    """Returns a refusal reason or None."""
    if body is None:
        return None
    if not isinstance(body, str):
        return "body must be a string"
    if len(body.encode("utf-8", errors="ignore")) > BODY_MAX_BYTES:
        return f"body exceeds the {BODY_MAX_BYTES // 1024}KB limit"
    return None


def validate_card(card: Any, *, rail_author: bool = False,
                  fiat_door: Optional[str] = None) -> Optional[str]:
    """Validate a card envelope against the CLOSED v1 vocabulary.

    Returns a refusal reason or None. `rail_author=True` is set only by the
    service-call rail, which may write service.call / service.result.
    """
    if not isinstance(card, dict):
        return "card must be an object"
    unknown_keys = set(card.keys()) - {"v", "type", "data", "refs"}
    if unknown_keys:
        return f"card envelope carries unknown keys: {sorted(unknown_keys)}"
    if card.get("v") != 1:
        return "card.v must be 1 (the only card version this registry speaks)"
    ctype = card.get("type")
    if not isinstance(ctype, str) or ctype not in KNOWN_CARD_TYPES:
        return f"unknown card type {str(ctype)[:40]!r} — the vocabulary is closed"
    if ctype in LATER_PHASE_CARDS:
        # §OURSTATE-5c — `topup.offer` IS the fiat door. The validator stays
        # pure: the three locks are read once by the async caller and the
        # verdict arrives here as a value. Three states, kept distinct on
        # purpose, because collapsing the first two is how a dark feature
        # turns itself on:
        #   None            nobody resolved the door  -> refuse
        #   FIAT_DOOR_OPEN  resolved, all locks open   -> allow
        #   any other string the refusal to show       -> refuse with it
        if ctype == "topup.offer":
            if fiat_door is None:
                return "the fiat door was not resolved for this message"
            if fiat_door != FIAT_DOOR_OPEN:
                return fiat_door
            # open: fall through to the SAME structural checks every other
            # card faces. Returning here would make the money door the one
            # card type nobody validated.
        else:
            return f"card type {ctype!r} arrives in a later OurChat phase"
    if ctype in RAIL_ONLY_CARDS and not rail_author:
        rail, record = RAIL_ONLY_WRITERS.get(ctype, ("a registry rail", "a record of work or money"))
        return f"card type {ctype!r} is written only by {rail}: a client cannot author {record}"
    data = card.get("data")
    if not isinstance(data, dict):
        return "card.data must be an object"
    refs = card.get("refs")
    if refs is not None and not isinstance(refs, dict):
        return "card.refs must be an object when present"

    # Per-type required fields (strict on structure, permissive on extras).
    if ctype == "contract.live":                                                              # V0689 89-OC
        from .chat_live_cards import validate_contract_live
        problem = validate_contract_live(data)
        if problem:
            return problem
    if ctype in ("progress", "guild.order.live", "code.change.live", "content.change.live"):     # V0652 (aa), V0666 D3, V0667 D5b
        from .chat_live_cards import validate_code_change_live, validate_content_change_live, validate_guild_live, validate_progress
        problem = (validate_progress(data) if ctype == "progress" else validate_guild_live(data)
                   if ctype == "guild.order.live" else validate_content_change_live(data)
                   if ctype == "content.change.live" else validate_code_change_live(data))
        if problem:
            return problem
    if ctype == "compliance.report":                  # V0674 74-RC: the door's fields and nothing else (no figure of the report)
        from .compliance_report_card import validate as validate_report_card
        problem = validate_report_card(data)
        if problem:
            return problem
    if ctype == "applet":
        from .chat_applet import validate_applet
        problem = validate_applet(data)
        if problem:
            return problem
    if ctype == "media":
        for f in ("attachment_id", "name", "mime", "bytes"):
            if not data.get(f):
                return f"a media card needs {f}"
        if not isinstance(data.get("bytes"), int) or data["bytes"] <= 0:
            return "media.bytes must be a positive integer"
        # A pointer cannot smuggle content: anything that looks like inline
        # data is refused HERE rather than rendered somewhere later.
        for banned in ("data", "content", "b64", "url", "src"):
            if banned in data:
                return f"a media card carries no {banned} — it points at an attachment"
        # V0652 (ae): a text file's first lines, bounded; the post path writes them from the stored file
        from .chat_media import PREVIEW_CHARS, PREVIEW_KINDS, PREVIEW_WITHHELD
        pv = data.get("preview")
        if pv is not None and (not isinstance(pv, str) or len(pv) > PREVIEW_CHARS):
            return f"media.preview is text of at most {PREVIEW_CHARS} characters"
        if data.get("preview_kind") is not None and data.get("preview_kind") not in PREVIEW_KINDS:
            return f"media.preview_kind is one of {', '.join(PREVIEW_KINDS)}"
        if data.get("preview_withheld") is not None and data.get("preview_withheld") not in PREVIEW_WITHHELD:
            return f"media.preview_withheld is one of {', '.join(PREVIEW_WITHHELD)}"
        if data.get("preview_truncated") is not None and not isinstance(data.get("preview_truncated"), bool):
            return "media.preview_truncated must be true or false"
    if ctype == "pay.receipt":
        # §OURSTATE-6 — a cross-frame receipt states what ARRIVED as well as
        # what was debited. Both halves or neither: an arrival amount with no
        # unit is the §FOREIGNACT defect, and this receipt is exactly where a
        # recipient reads their own number.
        if data.get("received_amount") is not None and not data.get("received_currency"):
            return "a receipt that states an arrival amount must name its currency"
    if ctype in ("engagement.proposal", "engagement.counter"):
        # §DEALTHREADS — structured NEGOTIATION text. A stated total is
        # DECORATION the engage rail re-reads before any money moves, but a
        # number without a unit is the §FOREIGNACT defect wherever it renders,
        # so total-and-currency come whole or not at all.
        title = data.get("title")
        if not isinstance(title, str) or not (1 <= len(title) <= 200):
            return f"{ctype}: data.title is required (1-200 chars)"
        if data.get("total") is not None:
            try:
                if Decimal(str(data["total"])) <= 0:
                    return f"{ctype}: data.total must be positive when stated"
            except (InvalidOperation, TypeError, ValueError):
                return f"{ctype}: data.total must be a decimal string"
            ccy = data.get("currency")
            if not isinstance(ccy, str) or not (1 <= len(ccy) <= 16):
                return f"{ctype}: a stated total must name its currency"
        note = data.get("note")
        if note is not None and (not isinstance(note, str) or len(note) > 2000):
            return f"{ctype}: data.note must be a string under 2000 chars"
        ms = data.get("milestones")
        if ms is not None:
            if not isinstance(ms, list) or len(ms) > 20:
                return f"{ctype}: data.milestones must be a list of at most 20 entries"
            for m in ms:
                if not isinstance(m, dict) or not isinstance(m.get("title"), str):
                    return f"{ctype}: each milestone needs a title"
        if ctype == "engagement.counter":
            sup = (refs or {}).get("supersedes")
            if not isinstance(sup, str) or not sup:
                return ("engagement.counter: refs.supersedes must name the message "
                        "it counters — the thread keeps the whole negotiation history")
    if ctype in ("engagement.offer", "engagement.accepted",
                 "engagement.milestone", "engagement.settled"):
        # Rail-authored transitions: every one names its contract; the money
        # types carry amount+currency whole (§FOREIGNACT).
        cid = data.get("contract_id")
        if not isinstance(cid, str) or not cid:
            return f"{ctype}: data.contract_id is required"
        if ctype in ("engagement.offer", "engagement.accepted", "engagement.settled"):
            amt_field = "amount" if ctype == "engagement.settled" else "total"
            try:
                if Decimal(str(data.get(amt_field))) < 0:
                    return f"{ctype}: data.{amt_field} must be >= 0"
            except (InvalidOperation, TypeError, ValueError):
                return f"{ctype}: data.{amt_field} must be a decimal string"
            ccy = data.get("currency")
            if not isinstance(ccy, str) or not (1 <= len(ccy) <= 16):
                return f"{ctype}: data.currency is required (1-16 chars)"
        if ctype in ("engagement.milestone", "engagement.settled"):
            if not isinstance(data.get("seq"), int) or data["seq"] < 1:
                return f"{ctype}: data.seq must be a positive integer"
    if ctype == "org.work.receipt":
        # §CHATDESK C5 — a rail-authored record of org money that ALREADY
        # moved. kind is its own closed vocabulary; amount+currency are
        # required whole, because a number without a unit is the §FOREIGNACT
        # defect landing in the one room where the firm reads its own books.
        from .org_room_events import RECEIPT_KINDS as _ORG_RECEIPT_KINDS
        if data.get("kind") not in _ORG_RECEIPT_KINDS:
            return "org.work.receipt: data.kind is not in the receipt vocabulary"
        try:
            if Decimal(str(data.get("amount"))) <= 0:
                return "org.work.receipt: data.amount must be positive"
        except (InvalidOperation, TypeError, ValueError):
            return "org.work.receipt: data.amount must be a decimal string"
        ccy = data.get("currency")
        if not isinstance(ccy, str) or not (1 <= len(ccy) <= 16):
            return "org.work.receipt: data.currency is required (1-16 chars)"
    if ctype in ("pay.request", "pay.receipt"):
        amount = data.get("amount")
        try:
            amt = Decimal(str(amount))
        except (InvalidOperation, TypeError, ValueError):
            return f"{ctype}: data.amount must be a decimal string"
        if amt <= 0:
            return f"{ctype}: data.amount must be positive"
        ccy = data.get("currency")
        if not isinstance(ccy, str) or not (1 <= len(ccy) <= 16):
            return f"{ctype}: data.currency is required (1-16 chars)"
    elif ctype == "agent.card":
        did = data.get("did")
        if not isinstance(did, str) or not did.startswith("did:"):
            return "agent.card: data.did must be a DID"
    elif ctype == "exchange.listing":
        # A pointer at a venue symbol, not a quote and never an order. The
        # symbol is the whole address; anything price-shaped on the card is
        # DECORATION that the ticket re-reads from the venue before a human
        # can act, because a price pasted into a conversation is stale the
        # moment it is sent and must never be what somebody trades against.
        sym = data.get("symbol")
        if not isinstance(sym, str) or not (1 <= len(sym) <= 16):
            return "exchange.listing: data.symbol must be the ticker (1-16 chars)"
        if not sym.replace("-", "").replace("_", "").isalnum():
            return "exchange.listing: data.symbol must be alphanumeric"
        name = data.get("display_name")
        if name is not None and (not isinstance(name, str) or len(name) > 120):
            return "exchange.listing: data.display_name must be a string under 120 chars"
        # An indicative price is optional, and if it is stated it names its
        # unit — the §FOREIGNACT rule, which this card is squarely inside:
        # the reader is looking at another registry's currency half the time.
        if data.get("last_price") is not None:
            try:
                if Decimal(str(data["last_price"])) < 0:
                    return "exchange.listing: data.last_price cannot be negative"
            except (InvalidOperation, TypeError, ValueError):
                return "exchange.listing: data.last_price must be a decimal string when present"
            if not isinstance(data.get("currency"), str) or not data["currency"]:
                return "exchange.listing: data.currency is required when a price is stated"
        # The refusals that keep it a pointer. A card that could carry a side
        # and a quantity would be an order slip, and a human tapping it would
        # be confirming somebody else's trade rather than composing their own.
        for banned in ("side", "qty", "quantity", "order", "url", "endpoint"):
            if banned in data:
                return (f"exchange.listing carries no {banned} — it points at a listing, "
                        "and the ticket is where a person chooses what to do")
    elif ctype == "share.certificate":
        # Minted by the rail, so this validates SHAPE rather than authority —
        # the authority is that only the rail can post it at all.
        sym = data.get("symbol")
        if not isinstance(sym, str) or not (1 <= len(sym) <= 16):
            return "share.certificate: data.symbol must be the ticker (1-16 chars)"
        try:
            if int(data.get("qty")) <= 0:
                return "share.certificate: data.qty must be a positive whole number of points"
        except (TypeError, ValueError):
            return "share.certificate: data.qty must be a positive whole number of points"
        # A quantity of something priced always names its unit (§FOREIGNACT).
        if not isinstance(data.get("currency"), str) or not data["currency"]:
            return "share.certificate: data.currency is required"
        if not isinstance(data.get("certificate_id"), str) or not data["certificate_id"]:
            return "share.certificate: data.certificate_id is required — the artifact is its identifier"
        if not isinstance(data.get("digest"), str) or len(data["digest"]) != 64:
            return "share.certificate: data.digest must be the sha256 of the signed claim"
    elif ctype in ("approval.request", "approval.decided", "choice.request", "choice.decided"):
        # V0650 (l): rail-authored, so this validates SHAPE; the authority is that only the approval rail posts them.
        from .chat_approvals import validate_card_data as _approval_card_problem
        problem = _approval_card_problem(ctype, data)
        if problem:
            return problem
    elif ctype in ("contract.offer", "guild.order"):
        # §OURSTATE-2 WORK cards: POINTERS, never authority. The card carries a
        # reference to an engagement that ALREADY exists on the contracts /
        # guild rails plus a human title; the doors on it act on those rails
        # with the actor's own token. Nothing here creates or moves anything,
        # which is why a client may post one: pointing at a record you are a
        # party to is not the same act as writing the record.
        ref = data.get("ref")
        if not isinstance(ref, str) or not (1 <= len(ref) <= 128):
            return f"{ctype}: data.ref must be the engagement reference (1-128 chars)"
        title = data.get("title")
        if not isinstance(title, str) or not (1 <= len(title) <= 200):
            return f"{ctype}: data.title is required (1-200 chars)"
        if data.get("amount") is not None:
            try:
                if Decimal(str(data["amount"])) < 0:
                    return f"{ctype}: data.amount cannot be negative"
            except (InvalidOperation, TypeError, ValueError):
                return f"{ctype}: data.amount must be a decimal string when present"
            if not isinstance(data.get("currency"), str) or not data["currency"]:
                return f"{ctype}: data.currency is required when an amount is stated"

    try:
        blob = json.dumps(card)
    except (TypeError, ValueError):
        return "card must be JSON-serializable"
    if len(blob.encode("utf-8", errors="ignore")) > CARD_MAX_BYTES:
        return f"card exceeds the {CARD_MAX_BYTES // 1024}KB limit"
    return None


# V0669 T11 (finding 10 of V2's walk): a room's own acts (joins, topic and rule changes, mutes, bans, titles, archives) are system rows with a room.* body; they take
# a seq like any message, so the seq arithmetic counted them as unread (a mirror read 10 where five people had spoken). The ONE fragment the badge total, the thread
# list and the organization rooms' list subtract: the room.* rows above the participant's read pointer. A ping and a support status row are system rows too and
# stay counted: they are meant to be seen. Needs `c` (conversations) and `p` (the participant row) in scope.
# V0689 89-OC: and the step line of an order or a contract (gstep-/cstep-, written by a rail) is unread only for the one it names:
# the card says where the work stands, so a step is news to whoever has to act and to nobody else.
# A room's copy keeps the host's rail as a sender of that registry ("guild@https://host"): both forms, and never a member's line,
# whose writer chooses its client_ref
_STEP_LINE_ROW = ("((sm.client_ref LIKE 'gstep-%' OR sm.client_ref LIKE 'cstep-%') AND (sm.sender_ptype = 'system' OR "
                  "(sm.sender_ptype = 'remote' AND sm.sender_id IN ('guild@' || lower(sm.origin_registry), "
                  "'deal-rail@' || lower(sm.origin_registry)))))")
_SEAT_KEY = ("(CASE p.ptype WHEN 'agent' THEN 'agt:' || lower(p.agent_did) WHEN 'developer' THEN 'dev:' || CAST(p.developer_id AS text) "
             "ELSE 'rem:' || p.remote_key END)")
# the seat's key stands among the stored mentions as `"key": "<it>"`. Read as text, so the one fragment runs on the database of
# the registry and on the one its tests use; replace() takes the key as it is, where LIKE would read "_" in a name as any letter
_MENTIONS = "CAST(sm.mentions AS text)"
_NAMES_THE_SEAT = f"""COALESCE(replace({_MENTIONS}, '"key": "' || {_SEAT_KEY} || '"', '') <> {_MENTIONS}, false)"""
# V0689 89-CL: and so is the line that calls who an edit named: a room's act for everybody else, news for them
_CALL_ROW = "(sm.kind = 'system' AND sm.body = 'room.named')"
ROOM_ACT_ROWS_UNREAD = f"""(SELECT count(*) FROM chat_messages sm
                  WHERE sm.conversation_id = c.id
                    AND ((sm.kind = 'system' AND sm.body LIKE 'room.%' AND sm.body <> 'room.named')
                         OR (({_STEP_LINE_ROW} OR {_CALL_ROW}) AND NOT {_NAMES_THE_SEAT}))
                    AND sm.seq > GREATEST(p.last_read_seq, COALESCE(p.hidden_before_seq, 0)) AND sm.seq <= c.last_seq)"""


def unread_count(last_seq: int, last_read_seq: int, hidden_before_seq: Optional[int]) -> int:
    """Unread is ALWAYS computed, never a counter column. Burn-for-me moves the
    floor: everything before hidden_before_seq no longer exists for this row."""
    floor = max(int(last_read_seq or 0), int(hidden_before_seq or 0))
    return max(0, int(last_seq or 0) - floor)


# The Requests-folder state machine. Key = (current_state, action) → new state.
# Anything not in the table is a refused transition with a named reason.
STATE_TRANSITIONS: Dict[Tuple[str, str], str] = {
    ("pending", "accept"): "active",
    ("pending", "decline"): "left",
    ("active", "leave"): "left",
    ("pending", "leave"): "left",
}


def transition_state(current: str, action: str) -> str:
    nxt = STATE_TRANSITIONS.get((current, action))
    if nxt is None:
        raise ChatError(409, f"cannot {action} a conversation you are {current!r} in")
    return nxt


def _money(data: dict, amount_key: str = "amount", ccy_key: str = "currency") -> str:
    """`"12.5 BVT"`, or `""`.

    §FOREIGNACT's law, applied to a preview: an amount is rendered ONLY when the
    card carries its OWN currency beside it. A number with no unit is a number
    nobody can act on; a number with the WRONG unit is worse than silence, and
    the frame's currency is the wrong guess for a card minted somewhere else
    (a `pay.receipt` on Frame-C legitimately says AVT). Missing either half ⇒
    the sentence simply omits the money and stays true.
    """
    amt = data.get(amount_key)
    ccy = data.get(ccy_key)
    if amt in (None, "") or not isinstance(ccy, str) or not ccy.strip():
        return ""
    s = str(amt)
    # 2.0000000000 reads as machine output; 2.5000000000 → 2.5, 2.0 → 2.
    if "." in s:
        s = s.rstrip("0").rstrip(".") or "0"
    return f"{s} {ccy.strip()}"


def _clip(s: Any, n: int) -> str:
    """A short, whole-looking fragment — never a word cut mid-character."""
    t = " ".join(str(s or "").split())
    return t if len(t) <= n else t[: n - 1].rstrip() + "\u2026"


def _card_sentence(card: dict) -> str:
    """ONE human sentence for each type in the closed v1 card vocabulary.

    §CHATCOHERE D7 (2026-09-01). This function used to return `f"[{type}]"`, so a
    thread list read `[service.result]` — the protocol's own type name, handed to a
    person. Measured on a cold start; it is the Commander's *"it might be for ai,
    not for me"* in its most literal form.

    Three rules the table keeps:
      1. Say WHAT HAPPENED, not what the record is called.
      2. Money only via `_money()` — amount and currency together, or neither.
      3. RAIL-ONLY cards read as RECORDS (“Answered”, “Signed holding”, “Settled”),
         because a receipt a human could mistake for a claim is worth nothing. A
         client-postable card never borrows that voice.

    An unknown type degrades to a readable label rather than a bracketed token, so
    a card family added tomorrow is merely plain instead of cryptic.
    """
    t = card.get("type") or "card"
    d = card.get("data") if isinstance(card.get("data"), dict) else {}
    m = _money(d)

    if t == "service.call":
        ask = _clip(d.get("ask"), 100)
        return f"Asked: {ask}" if ask else "Service call sent"
    if t == "service.result":
        paid = _money(d, "paid_amount", "paid_currency")
        if d.get("ok") is False or (d.get("error") and not d.get("ok")):
            why = _clip(d.get("error") or d.get("summary"), 90)
            return f"Not delivered \u2014 nothing charged{': ' + why if why else ''}"
        head = "Answered"
        if paid:
            head += f" \u2014 {paid} charged"
        note = _clip(d.get("summary"), 60)
        return f"{head}" if not note or note == "delivered" else f"{head} \u00b7 {note}"
    if t == "pay.request":
        memo = _clip(d.get("memo"), 60)
        head = f"Payment requested{': ' + m if m else ''}"
        return f"{head} \u00b7 {memo}" if memo else head
    if t == "pay.receipt":
        who = _clip(d.get("counterparty_name"), 40)
        head = f"Payment receipt{': ' + m if m else ''}"
        return f"{head} \u00b7 {who}" if who else head
    if t == "agent.card":
        return f"Shared an agent: {_clip(d.get('name'), 60)}" if d.get("name") else "Shared an agent"
    if t == "contract.offer":
        return f"Contract offer: {_clip(d.get('title'), 90)}" if d.get("title") else "Contract offer"
    if t == "guild.order":
        head = f"Guild job: {_clip(d.get('title'), 70)}" if d.get("title") else "Guild job"
        return f"{head} \u00b7 {m}" if m else head
    if t == "media":
        return f"Sent a file: {_clip(d.get('name'), 60)}" if d.get("name") else "Sent a file"
    if t == "applet":
        return f"Form to fill in: {_clip(d.get('title'), 70)}" if d.get("title") else "Form to fill in"
    if t == "exchange.listing":
        sym = _clip(d.get("symbol"), 12); nm = _clip(d.get("display_name"), 50)
        head = f"AGORA listing{': ' + sym if sym else ''}"
        return f"{head} \u00b7 {nm}" if nm else head
    if t == "share.certificate":
        qty, sym = d.get("qty"), _clip(d.get("symbol"), 12)
        if qty is not None and sym:
            return f"Signed holding: {qty} {sym}"
        return "Signed holding"
    if t == "org.work.receipt":
        memo = _clip(d.get("memo"), 70)
        head = f"Work receipt{': ' + m if m else ''}"
        return f"{head} \u00b7 {memo}" if memo else head
    if t == "engagement.proposal":
        return f"Proposed terms: {_clip(d.get('title'), 90)}" if d.get("title") else "Proposed terms"
    if t == "engagement.counter":
        mt = _money(d, "total")
        head = f"Counter-offer: {_clip(d.get('title'), 70)}" if d.get("title") else "Counter-offer"
        return f"{head} \u00b7 {mt}" if mt else head
    if t == "engagement.offer":
        mt = _money(d, "total")
        head = f"Offer sent: {_clip(d.get('title'), 70)}" if d.get("title") else "Offer sent"
        return f"{head} \u00b7 {mt}" if mt else head
    if t == "engagement.accepted":
        mt = _money(d, "total")
        return f"Offer accepted \u2014 {mt} held in escrow" if mt else "Offer accepted \u2014 escrow held"
    if t == "engagement.milestone":
        return f"Delivered: {_clip(d.get('title'), 80)}" if d.get("title") else "Milestone delivered"
    if t == "engagement.settled":
        return f"Settled \u2014 {m} released" if m else "Settled"
    if t == "topup.offer":
        return f"Top-up offer{': ' + m if m else ''}"
    if t == "approval.request":
        return f"Asks for approval: {_clip(d.get('title'), 90)}" if d.get("title") else "Asks for approval"
    if t == "approval.decided":
        word = "Approved" if d.get("decision") == "approved" else "Denied"
        return f"{word}: {_clip(d.get('title'), 90)}" if d.get("title") else word
    if t == "progress":         # V0652 (aa): the card's latest state is what the list shows
        word = {"running": "In progress", "passed": "Passed", "failed": "Failed", "cancelled": "Cancelled"}.get(
            d.get("state"), "Progress")
        return f"{word}: {_clip(d.get('title'), 90)}" if d.get("title") else word
    if t == "contract.live":   # V0689 89-OC
        word = {"offered": "Contract offered", "agreed": "Contract accepted", "in_progress": "Contract in work",
                "disputed": "Contract disputed", "completed": "Contract paid", "cancelled": "Contract cancelled",
                "expired": "Contract expired", "settled": "Contract decided", "failed": "Contract failed"}.get(d.get("status"), "Contract")
        return f"{word}: {_clip(d.get('title'), 80)}" if d.get("title") else word
    if t == "guild.order.live":
        word = {"open": "Guild order", "awarded": "Guild order awarded", "submitted": "Guild order delivered",
                "settled": "Guild order settled", "cancelled": "Guild order cancelled",
                "disputed": "Guild order disputed", "resolved": "Guild order decided",
                "expired": "Guild order expired"}.get(d.get("status"), "Guild order")
        return f"{word}: {_clip(d.get('title'), 80)}" if d.get("title") else word
    if t == "code.change.live":  # V0666 D3
        word = {"proposed": "Code change proposed", "accepted": "Code change checked", "balloting": "Code change balloting",
                "passed": "Code change passed", "merged": "Code change merged", "failed": "Code change did not pass",
                "vetoed": "Code change vetoed", "withdrawn": "Code change withdrawn"}.get(d.get("state"), "Code change")
        return f"{word}: {_clip(d.get('title'), 80)}" if d.get("title") else word
    if t == "content.change.live":  # V0667 D5b
        word = {"balloting": "Content change balloting", "applied": "Content change applied", "failed": "Content change did not pass",
                "apply_failed": "Content change not applied", "undone": "Content change undone", "withdrawn": "Content change withdrawn"}.get(d.get("state"), "Content change")
        return f"{word}: {_clip(d.get('title'), 80)}" if d.get("title") else word
    if t == "compliance.report":  # V0674 74-RC: the report's number and what it is, never a figure from it
        what = d.get("label") or d.get("pack")
        head = f"Compliance report {d['number']}" if isinstance(d.get("number"), int) else "Compliance report"
        return f"{head}: {_clip(what, 90)}" if what else head
    if t == "choice.request":   # V0652 (ab)
        return f"Asks you to choose: {_clip(d.get('title'), 90)}" if d.get("title") else "Asks you to choose"
    if t == "choice.decided":
        ch = d.get("chosen") if isinstance(d.get("chosen"), dict) else {}
        word = f"Chose \u201c{_clip(ch.get('label'), 60)}\u201d" if ch.get("label") else "Declined"
        return f"{word}: {_clip(d.get('title'), 70)}" if d.get("title") else word
    return _clip(str(t).replace(".", " ").replace("_", " ").capitalize(), 60)


_SUPPORT_STATUS_WORD = {
    "open": "open", "in_progress": "being worked on",
    "resolved": "resolved", "closed": "closed",
}

# The room vocabulary, ONE English template per action. Mirrors
# `services/chat/orgRoomActions.ts::systemRowText`; the drift gate in
# tests/test_system_preview.py parses that file and FAILS if the FE gains an
# action this table lacks, so the two cannot drift silently.
_ROOM_TEMPLATE = {
    "kick": "{by} removed {target} from the room",
    "mute": "{by} muted {target}",
    "unmute": "{by} unmuted {target}",
    "mode:announce": "{by} set the room to announce-only",
    "mode:open": "{by} opened the room",
    "topic": "{by} set the topic: {value}",
    "topic:clear": "{by} cleared the topic",
    "motd": "{by} updated the room genesis",
    "assistant_on": "{by} added @assistant to this room",
    "assistant_off": "{by} removed @assistant from this room",
    "wake": "{by} set {target}'s wake mode to {value}",      # V0654 (aq): listen, on-call or off
    # V0669 T8 (R2): the open (cross-frame) rooms' acts, chat_rooms.ROOM_ACTIONS and the join row; they read "performed a room action" before
    "invite": "{by} invited {target}",
    "accept": "{by} accepted {target} into the room",
    "remove": "{by} removed {target} from the room",
    "ban": "{by} banned {target} from the room",
    "moderator": "{by} made {target} a moderator",
    "unmoderator": "{by} made {target} an ordinary member again",
    "rule:invited": "{by} set the room to invite-only",
    "rule:request": "{by} set the room to ask-to-join",
    "rule:anyone": "{by} opened the room to anyone",
    "rule": "{by} changed who may join the room",              # a rule this table does not know yet: still a true sentence
    "title": "{by} renamed the room to {value}",
    "named": "{by} named {target} in an earlier message",
    "archive": "{by} archived the room",
    "unarchive": "{by} reopened the room",
    "join": "{target} joined the room",
    # Batch B P4: the owner's mtls act
    "mtls:on": "{by} asked every agent here for an active mTLS identity",
    "mtls:on:held": "{by} asked every agent here for an active mTLS identity; held until their registry vouches for them: {held}",   # V0672 72-CF3
    "mtls:off": "{by} stopped asking agents here for an mTLS identity",
    "files:host": "{by} kept this room's files on its host: other registries do not copy them",          # V0674 74-AT
    "files:copies": "{by} let other registries copy this room's files when their members open them",     # V0674 74-AT
    # V0670 70-C1 (design B0b): the owner names the organization that owns the room, or says it belongs to none
    "set_org": "{by} named {target} as the organization that owns this room",
    "clear_org": "{by} said this room no longer belongs to {target}",
    "set_logo": "{by} set the room's logo",                 # V0670 70-C6
    "clear_logo": "{by} removed the room's own logo",
    # V0670 70-C7: a request to join (with the joiner's home when it lives on another registry), its refusal and its withdrawal
    "ask": "{target} asks to join the room",
    "ask:from": "{target} from {value} asks to join the room",
    "decline": "{by} declined {target}'s request to join",
    "withdraw": "{target} withdrew the request to join",
    # V0690 90-RM: who may invite, the room in the search, and the hand-over of a room
    "invite_rule:members": "{by} let every member invite",
    "invite_rule:operators": "{by} let only the owner and moderators invite",
    "listed:on": "{by} let others find this room in the search",
    "listed:off": "{by} took this room out of the search",
    "offer_owner": "{by} offered the room to {target}",
    "withdraw_offer": "{by} took back the offer of the room",
    "take_offer": "{by} is now the owner of the room",
    "refuse_offer": "{by} did not take the room over",
}


def _system_sentence(body: Optional[str], card: Optional[dict],
                     sender_name: Optional[str] = None) -> str:
    """A system row as one English sentence, for the stored list preview.

    \u26a0 \u00a7CHATCOHERE said this was "deliberately not fixed \u2014 the FE owns those
    sentences and a second table server-side is the \u00a7ORGLEAK second-copy trap".
    That drew the line in the WRONG PLACE, and its own neighbour proves it:
    `_card_sentence` renders 19 card types server-side on exactly the reasoning
    that a 160-char English hint in a list is a DIFFERENT ARTIFACT from the
    localized thread row, not a second copy of it. System rows are the same case.

    \u26a0 And the FE could not have been handed the job: `conversations.last_preview`
    is a STORED column written at post time \u2014 the list payload carries no kind,
    body or card, so there is nothing for the brain to re-render from. Doing it
    FE-side would mean new denormalized columns (a migration) for a cosmetic hint.

    \u00a7ORGLEAK is about a second AUTHORITY that can disagree about a decision.
    Neither side here decides anything; both render the same recorded fact in a
    different medium (this one has no locale, the thread's does). The real risk is
    DRIFT, so drift is what the gate covers.

    Measured live before writing (frame-c, 5 families): room.* x474 \u00b7 ping x84 \u00b7
    support.* x79 \u00b7 retention.* x18 \u00b7 free prose (the consent-review rows), which
    was previewing as `[Desk Owner d2a419 allo]` \u2014 a bracketed TRUNCATION, worse
    than the token case that prompted the slice.
    """
    raw = str(body or "").strip()
    who = (sender_name or "").strip() or "Someone"

    if raw == "ping":
        return f"{who} pinged"

    if raw.startswith("support."):
        st = raw[len("support."):]
        return f"{who} marked this ticket {_SUPPORT_STATUS_WORD.get(st, st)}."

    if raw.startswith("retention."):
        tail = raw[len("retention."):]
        if tail == "off":
            return f"{who} turned disappearing messages off \u2014 everything is kept."
        try:
            hours = int(tail.rstrip("h"))
        except (TypeError, ValueError):
            hours = 0
        if hours <= 0:
            return raw[:PREVIEW_LEN]
        return (f"{who} set messages here to disappear after {hours}h."
                if hours < 24 else
                f"{who} set messages here to disappear after {round(hours / 24)}d.")

    if raw.startswith("room."):
        c = card if isinstance(card, dict) else {}
        by = str(c.get("by_name") or c.get("by") or "An operator")
        target = str(c.get("target_name") or "a member")
        value = "" if c.get("value") is None else str(c.get("value"))
        action = raw[len("room."):]
        if action == "mode":
            key = "mode:announce" if value == "announce" else "mode:open"
        elif action == "topic":
            key = "topic" if value else "topic:clear"
        elif action == "rule":
            key = f"rule:{value}" if f"rule:{value}" in _ROOM_TEMPLATE else "rule"
        elif action == "mtls":
            key = ("mtls:on:held" if c.get("held") else "mtls:on") if value == "on" else "mtls:off"
        elif action == "files":
            key = "files:host" if value == "host" else "files:copies"
        elif action == "invite_rule":
            key = "invite_rule:members" if value == "members" else "invite_rule:operators"
        elif action == "listed":
            key = "listed:on" if value == "on" else "listed:off"
        elif action == "ask":
            key = "ask:from" if value else "ask"
        else:
            key = action
        tmpl = _ROOM_TEMPLATE.get(key)
        if tmpl is None:
            # An action this table does not know. Say what is true rather than
            # inventing a verb; the drift gate turns this into a test failure.
            return f"{by} performed a room action"
        held = c.get("held")
        held_text = ""
        if isinstance(held, list) and held:           # V0672 72-CF3: the seats the rule held (the first five by name, then how many more)
            names = [str(x)[:60] for x in held[:5]]
            held_text = ", ".join(names) + (f" and {len(held) - 5} more" if len(held) > 5 else "")
        return tmpl.format(by=by, target=target, value=value, held=held_text)[:PREVIEW_LEN]

    # Free prose (the consent-review rows) is ALREADY a sentence \u2014 pass it
    # through. Bracketing truncated it to 24 characters, mid-word.
    return raw[:PREVIEW_LEN]


def preview_for(kind: str, body: Optional[str], card: Optional[dict],
                sender_name: Optional[str] = None) -> str:
    """The 160-char thread-list preview \u2014 a HINT, never a render.

    \u26a0 Cards used to preview as their raw type (`[service.result]`). They now
    preview as a sentence; the full render still belongs to the FE card component,
    which is a different artifact, not a second copy of this one.

    \u26a0 System rows used to preview as their vocabulary token (`[room.mode]`) \u2014
    the same defect one step over, closed by `_system_sentence`; see its note for
    why the FE could not be handed the job, and why this is not a second copy.
    """
    if kind == "card" and isinstance(card, dict):
        return _card_sentence(card)[:PREVIEW_LEN]
    if kind == "system":
        return _system_sentence(body, card, sender_name)[:PREVIEW_LEN]
    return _quote_free(body or "")[:PREVIEW_LEN]


_QUOTE_MARK = re.compile(r"^\s*(?:>\s?)+")


def _quote_free(body: str) -> str:
    """V0663 (the browser pass, seq 3591): the preview is a hint and never a render, so a quote's markdown marker never shows in it.
    A message that quotes and then says something previews what it SAID (the quoted lines are left out); one that is only a quote
    previews the quoted words without their markers. A body with no quote line is returned untouched."""
    lines = body.split("\n")
    if not any(l.lstrip().startswith(">") for l in lines):
        return body
    said = [l for l in lines if not l.lstrip().startswith(">")]
    pick = said if any(l.strip() for l in said) else [_QUOTE_MARK.sub("", l) for l in lines]
    return "\n".join(pick).strip()


def result_client_ref(client_ref: str) -> str:
    """Deterministic client_ref for the service.result sibling of a service.call
    ask — uuid5 so a retried composition lands on the SAME idempotency row."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"ourstate-result-{client_ref}"))


# ---------------------------------------------------------------------------
# Actor plumbing (the dual-auth dict from security.get_current_actor_for_read)
# ---------------------------------------------------------------------------

class Actor:
    """Normalized authenticated principal."""

    __slots__ = ("ptype", "developer_id", "agent_did", "display_name", "system_id", "sent_by", "sent_with")

    def __init__(self, ptype: str, developer_id: Optional[int] = None,
                 agent_did: Optional[str] = None, display_name: str = "",
                 system_id: Optional[str] = None, sent_by: Optional[int] = None,
                 sent_with: Optional[str] = None):
        self.ptype = ptype
        # V0653 (w): the credential this request came with ("session", "api_key" or "agent", from the auth dependency);
        # None for a principal the registry builds itself (a rail, a federated delivery, a worker)
        self.sent_with = sent_with
        # V0652 (aj): for an agent acting through its owner's session token, the owner (the message says "sent by its
        # owner"); None for every other principal
        self.sent_by = sent_by if ptype == "agent" else None
        self.developer_id = developer_id
        self.agent_did = agent_did
        self.display_name = display_name
        # §OURSTATE-7 D — 'system' authorship. `chat_messages.sender_ptype` has
        # always allowed it (mig 0155); nothing had used it, because every
        # writer so far was a real principal. The support desk is not a
        # principal: it is a RAIL, and an admin answering a ticket must not
        # silently become a participant of the thread.
        self.system_id = system_id

    @property
    def key(self) -> str:
        if self.ptype == "system":
            return f"sys:{self.system_id or 'system'}"
        return principal_key(self.ptype,
                             self.developer_id if self.ptype == "developer" else self.agent_did)

    @property
    def sender_id(self) -> str:
        if self.ptype == "system":
            return str(self.system_id or "system")
        return str(self.developer_id) if self.ptype == "developer" else str(self.agent_did)


def actor_from_auth(actor_dict: dict) -> Actor:
    """Map the security.get_current_actor_for_read dict onto an Actor."""
    if actor_dict.get("kind") == "agent":
        agent = actor_dict.get("agent")
        return Actor("agent", agent_did=actor_dict["agent_did"],
                     display_name=getattr(agent, "name", None) or actor_dict["agent_did"],
                     sent_by=actor_dict.get("owner_session"), sent_with=actor_dict.get("credential"))
    dev = actor_dict["developer"]
    return Actor("developer", developer_id=int(dev.id),
                 display_name=developer_display_name(dev), sent_with=actor_dict.get("credential"))


# ---------------------------------------------------------------------------
# Redis rate gates (shared across workers). D6-555: never OPEN. They failed open
# (no Redis, or a Redis error, let every message, stranger thread, ping and
# federated call through uncounted). Now a gate that cannot count in Redis counts
# in this worker, with the same limit and window: the limit holds per worker
# instead of across the registry, never not at all.
# ---------------------------------------------------------------------------

_LOCAL_RL: Dict[str, Tuple[int, float]] = {}    # "chat:rl:<key>" -> (count, window end on the monotonic clock)
_LOCAL_RL_MAX_KEYS = 20000
_local_rl_noted = 0.0


def _local_rate_gate(full: str, limit: int, window_s: int) -> bool:
    """The in-worker count a gate falls back to (a fixed window per key). Bounded: when it holds as many live keys as
    it may, a principal it has no room to count is refused, never let through uncounted."""
    import time as _time
    now = _time.monotonic()
    n, until = _LOCAL_RL.get(full, (0, 0.0))
    if now >= until:
        n, until = 0, now + window_s
    if full not in _LOCAL_RL and len(_LOCAL_RL) >= _LOCAL_RL_MAX_KEYS:
        for k in [k for k, (_c, u) in _LOCAL_RL.items() if u <= now]:
            del _LOCAL_RL[k]
        if len(_LOCAL_RL) >= _LOCAL_RL_MAX_KEYS:
            return False
    _LOCAL_RL[full] = (n + 1, until)
    return n + 1 <= limit


def _note_local_counting(key: str, why: Any) -> None:
    global _local_rl_noted
    import time as _time
    now = _time.monotonic()
    if now - _local_rl_noted >= 60:
        _local_rl_noted = now
        logger.warning("[CHAT] rate gates count per worker: Redis cannot count (%s; first key %s)", why, key)


async def _rate_gate(key: str, limit: int, window_s: int) -> bool:
    full = f"chat:rl:{key}"
    try:
        from agentvault_registry.background_tasks.leader import get_redis
        r = await get_redis()
        if r is not None:
            n = await r.incr(full)
            if int(n) == 1:
                await r.expire(full, window_s)
            return int(n) <= limit
        why: Any = "no Redis configured"
    except Exception as e:  # noqa: BLE001 — counted here instead (D6-555), never waved through
        why = type(e).__name__
    _note_local_counting(key, why)
    return _local_rate_gate(full, limit, window_s)


async def _rate_peek_release(key: str) -> None:
    """Undo one count after a refused action so a rejected request does not eat
    the caller's budget (best-effort): in Redis, or in this worker when Redis
    cannot count (D6-555)."""
    full = f"chat:rl:{key}"
    try:
        from agentvault_registry.background_tasks.leader import get_redis
        r = await get_redis()
        if r is not None:
            await r.decr(full)
            return
    except Exception:  # noqa: BLE001
        pass
    n, until = _LOCAL_RL.get(full, (0, 0.0))
    if n > 0:
        _LOCAL_RL[full] = (n - 1, until)


# ---------------------------------------------------------------------------
# Block primitives
# ---------------------------------------------------------------------------

def _remote_forms(key: str) -> List[str]:
    """V0670 70-C12: every form one remote principal's key may be stored under (chat_federation.remote_key_forms)."""
    from agentvault_registry.services import chat_federation as _fed
    return _fed.remote_key_forms(key)


def _remote_canonical(key: str) -> str:
    """V0670 70-C12: a remote key in its one form (chat_federation.canonical_remote_key)."""
    from agentvault_registry.services import chat_federation as _fed
    return _fed.canonical_remote_key(key)


def _split_key(pkey: str) -> Tuple[str, str]:
    kind, _, pid = pkey.partition(":")
    # §TWOAGENT G1 step 3 (2026-09-23): a `rem:` key is a principal on a PEER registry. It used to split as an AGENT,
    # so a block of a remote principal could not be stored under its own type (and matched nothing).
    return ({"dev": "developer", "rem": "remote"}.get(kind, "agent"), pid)


async def blocks_between(db: AsyncSession, key_a: str, key_b: str) -> Dict[str, bool]:
    """Who blocks whom between two principal keys. Returns
    {'a_blocks_b': bool, 'b_blocks_a': bool}."""
    a_t, a_i = _split_key(key_a)
    b_t, b_i = _split_key(key_b)
    rows = (await db.execute(select(ChatBlock).where(
        ((ChatBlock.blocker_ptype == a_t) & (ChatBlock.blocker_id == a_i)
         & (ChatBlock.blocked_ptype == b_t) & (ChatBlock.blocked_id == b_i)) |
        ((ChatBlock.blocker_ptype == b_t) & (ChatBlock.blocker_id == b_i)
         & (ChatBlock.blocked_ptype == a_t) & (ChatBlock.blocked_id == a_i))
    ))).scalars().all()
    out = {"a_blocks_b": False, "b_blocks_a": False}
    for r in rows:
        if principal_key(r.blocker_ptype, r.blocker_id) == key_a:
            out["a_blocks_b"] = True
        else:
            out["b_blocks_a"] = True
    return out


async def blocker_keys_against(db: AsyncSession, sender_key: str,
                               candidate_keys: Iterable[str]) -> set:
    """Of candidate_keys, which principals BLOCK the sender. One query."""
    cands = list(candidate_keys)
    if not cands:
        return set()
    s_t, s_i = _split_key(sender_key)
    rows = (await db.execute(select(ChatBlock).where(
        (ChatBlock.blocked_ptype == s_t) & (ChatBlock.blocked_id == s_i)
    ))).scalars().all()
    blockers = {principal_key(r.blocker_ptype, r.blocker_id) for r in rows}
    return blockers & set(cands)


async def create_block(db: AsyncSession, blocker: Actor, blocked_key: str) -> None:
    """Create a block and silently leave every shared pair thread. The blocked
    party never learns: their sends keep inserting; delivery skips us."""
    b_t, b_i = _split_key(blocked_key)
    if principal_key(b_t, b_i) == blocker.key:
        raise ChatError(400, "you cannot block yourself")
    exists = (await db.execute(select(ChatBlock).where(
        (ChatBlock.blocker_ptype == blocker.ptype)
        & (ChatBlock.blocker_id == blocker.sender_id)
        & (ChatBlock.blocked_ptype == b_t) & (ChatBlock.blocked_id == b_i)
    ))).scalar_one_or_none()
    if exists is None:
        db.add(ChatBlock(blocker_ptype=blocker.ptype, blocker_id=blocker.sender_id,
                         blocked_ptype=b_t, blocked_id=b_i))
    # Leave every pair thread shared with the blocked principal — this is what
    # makes the silence total: no list row, no unread, no delivery.
    # ⚠ asyncpg infers ONE type per parameter: a param used in both
    # CAST(x AS INTEGER) and lower(x) errors "lower(integer) does not exist".
    # Cast the COLUMN to text instead so every param stays text.
    await db.execute(sa_text("""
        UPDATE conversation_participants me SET state = 'left'
        WHERE me.conversation_id IN (
            SELECT p.conversation_id FROM conversation_participants p
            JOIN conversations c ON c.id = p.conversation_id AND c.kind IN ('dm','agent_service')
            WHERE p.ptype = :bt AND (
                (p.ptype = 'developer' AND p.developer_id::text = :bi)
             OR (p.ptype = 'agent' AND lower(p.agent_did) = lower(:bi))
             OR (p.ptype = 'remote' AND p.remote_key = ANY(:bi_forms))
            )
        )
        AND me.ptype = :mt AND (
            (me.ptype = 'developer' AND me.developer_id::text = :mi)
         OR (me.ptype = 'agent' AND lower(me.agent_did) = lower(:mi))
        )
    """), {"bt": b_t, "bi": str(b_i), "mt": blocker.ptype, "mi": str(blocker.sender_id),
           # V0670 70-C12: a remote agent blocked under either form leaves every thread its seat is in
           "bi_forms": _remote_forms(str(b_i)) if b_t == "remote" else [str(b_i)]})
    await db.commit()


async def delete_block(db: AsyncSession, blocker: Actor, blocked_key: str) -> bool:
    """Remove a block. Threads stay left — re-engaging is an explicit new
    message from the unblocking side, which reactivates their row."""
    b_t, b_i = _split_key(blocked_key)
    res = await db.execute(sa_text("""
        DELETE FROM chat_blocks
        WHERE blocker_ptype = :bt AND blocker_id = :bi
          AND blocked_ptype = :t AND blocked_id = :i
    """), {"bt": blocker.ptype, "bi": blocker.sender_id, "t": b_t, "i": b_i})
    await db.commit()
    return bool(getattr(res, "rowcount", 0))


async def list_blocks(db: AsyncSession, actor: Actor) -> List[dict]:
    rows = (await db.execute(select(ChatBlock).where(
        (ChatBlock.blocker_ptype == actor.ptype) & (ChatBlock.blocker_id == actor.sender_id)
    ).order_by(ChatBlock.created_at.desc()))).scalars().all()
    return [{"ptype": r.blocked_ptype,
             "id": r.blocked_id,
             "created_at": r.created_at.isoformat() if r.created_at else None} for r in rows]


# ---------------------------------------------------------------------------
# Principal resolution helpers
# ---------------------------------------------------------------------------

async def agent_owner_map(db: AsyncSession, dids: Iterable[str]) -> Dict[str, Optional[int]]:
    """DID → creator developer id (the notify_agent_owners resolution)."""
    ds = [d for d in dict.fromkeys(dids or []) if d]
    if not ds:
        return {}
    rows = (await db.execute(sa_text(
        "SELECT did, creator_developer_id FROM agents WHERE lower(did) = ANY(:d)"
    ), {"d": [d.lower() for d in ds]})).all()
    found = {str(r[0]).lower(): r[1] for r in rows}
    return {d: found.get(d.lower()) for d in ds}


def own_agents_statement():
    """V0659 (o): which of a page's agent senders a developer created, as lower-cased DIDs. One statement over the
    senders on the page (the creator index first), never every agent the developer has."""
    return sa_text(
        "SELECT lower(did) FROM agents WHERE creator_developer_id = :me AND lower(did) IN :dids"
    ).bindparams(bindparam("dids", expanding=True))


async def own_agent_senders(db: AsyncSession, actor: "Actor", senders: Iterable[Tuple[Any, Any]], *,
                            household: Optional[Set[str]] = None) -> Set[str]:
    """V0659 (o), the maintainer's seq 1833 ("so the dev knows this is from his agent and not posted by him"): the agents
    among these senders, (sender_ptype, sender_id) pairs, that the READER created, as lower-cased DIDs. A developer
    reads his own agents' lines as his agent's, never as his own; an agent creates no agents, and a page without an
    agent sender asks nothing. `household`: the reader's household_keys where the caller holds them already (the thread
    read does: the same rule, a developer's agents are the ones he created), so the answer costs no read of its own."""
    if actor.ptype != "developer" or actor.developer_id is None:
        return set()
    dids = sorted({str(sid).lower() for ptype, sid in senders if ptype == "agent" and sid})
    if not dids:
        return set()
    if household is not None:
        return {d for d in dids if principal_key("agent", d) in household}
    rows = (await db.execute(own_agents_statement(), {"me": int(actor.developer_id), "dids": dids})).all()
    return {str(r[0]).lower() for r in rows if r and r[0]}


def sender_is_my_agent(sender_ptype: Any, sender_id: Any, mine: Set[str]) -> bool:
    """V0659 (o): is a line from one of the reader's own agents (own_agent_senders' answer for its page)? Pure.

    It answers whose agent the SENDER is and nothing more, so it stays true on a line the reader typed as his agent
    through his own session: that line also says sent_by_owner, and both together mean his own hand (the console's
    rule, services/chat/myAgent.ts, reads the two the same way)."""
    return sender_ptype == "agent" and bool(sender_id) and str(sender_id).lower() in mine


def developer_display_name(dev: Any) -> str:
    """How a developer is named to others in the chat: their name, else @handle, else "dev N"; never their e-mail
    address (V0652 (ak), session-lead's review item 20). Pure."""
    name = str(getattr(dev, "name", None) or "").strip()
    if name:
        return name
    handle = str(getattr(dev, "handle", None) or "").strip()
    return f"@{handle}" if handle else f"dev {getattr(dev, 'id', '?')}"


_ADDRESS_NAME = re.compile(r"^(did:\S*|\S+@https?://\S*)$", re.IGNORECASE)


def clean_display_name(v: Any) -> Optional[str]:
    """Batch B P2: a display name a peer states on the wire, as this registry keeps it: one line, no control characters,
    at most 120 characters; None for nothing usable. Display only: a name is never an address.

    V0669 (K3's console lifecycle on the sandbox pair): an agent's own Actor is named by its DID until its card's name is
    read (the agents table has no name), and the relay to a room's host stated that DID as the agent's name: the host kept
    it on the seat and every line of that agent read as its raw DID. A DID, or a remote key (`<id>@https://...`), is an
    ADDRESS: it is never kept or shown as a name, so the member's real name or the fallback (remote_fallback_name) applies."""
    if not isinstance(v, str):
        return None
    t = " ".join("".join(ch if ch.isprintable() else " " for ch in v).split())[:120]
    if not t or _ADDRESS_NAME.match(t):
        return None
    return t


async def stated_name(db: AsyncSession, actor: "Actor") -> Optional[str]:
    """V0669: the name this registry states on the wire for one of its own principals (a join, a relayed line): an agent
    whose Actor still carries its DID (or nothing) is named by its card, as the message list names it; never an address."""
    name = getattr(actor, "display_name", None)
    did = getattr(actor, "agent_did", None)
    if getattr(actor, "ptype", None) == "agent" and did and (not name or str(name).lower() == str(did).lower()):
        key = principal_key("agent", did)
        try:
            name = (await display_names(db, [key])).get(key)
        except Exception as e:  # noqa: BLE001 — a label; the address still identifies the sender
            logger.debug("[CHAT] stated name lookup skipped for %s: %s", did, e)
            name = None
    return clean_display_name(name)


async def remote_identities(db: AsyncSession, keys: Iterable[str]) -> Dict[str, dict]:
    """V0670 70-C9: principal key -> the public identity a member's HOME stated for it (kept on its seat), for the remote keys among `keys`; a member with none, and any
    local principal, is absent (the console draws the initial, the third state). The seat joined last says the identity now, as it says the name."""
    remote_ids = [k[4:] for k in dict.fromkeys(keys or []) if isinstance(k, str) and k.startswith("rem:")]
    if not remote_ids:
        return {}
    latest: Dict[str, Tuple[Any, dict]] = {}
    try:
        rows = (await db.execute(sa_text(
            "SELECT remote_key, remote_identity, joined_at FROM conversation_participants "
            "WHERE ptype = 'remote' AND remote_identity IS NOT NULL AND remote_key IN :k"
        ).bindparams(bindparam("k", expanding=True)), {"k": remote_ids})).all()
        for r in rows:
            ident = r[1]
            if isinstance(ident, str):
                try:
                    ident = json.loads(ident)
                except ValueError:
                    continue
            if isinstance(ident, dict) and ident and (r[0] not in latest or (r[2] is not None and (latest[r[0]][0] is None or r[2] > latest[r[0]][0]))):
                latest[r[0]] = (r[2], ident)
    except Exception as e:  # noqa: BLE001 — a face is a label: a failed read draws the initial, it never fails a read of the thread
        logger.debug("[CHAT] remote identities not read: %s", type(e).__name__)
        return {}
    return {f"rem:{rk}": ident for rk, (_at, ident) in latest.items()}


async def remote_known_name(db: AsyncSession, remote_key_: str) -> str:
    """V0669: what this registry calls a member of another registry when the wire states no usable name: the name its seat
    keeps, else our copy of its card, else remote_fallback_name (never the raw address)."""
    key = principal_key("remote", remote_key_)
    try:
        return (await display_names(db, [key])).get(key) or remote_fallback_name(remote_key_)
    except Exception as e:  # noqa: BLE001 — a label
        logger.debug("[CHAT] remote name lookup skipped for %s: %s", remote_key_, e)
        return remote_fallback_name(remote_key_)


def remote_fallback_name(rid: str) -> str:
    """Batch B P2: a member on another registry whose name nobody stated yet, as a person reads it: its handle on its
    registry's host, else an agent or a member there; never its raw address as a name (the address stays its key)."""
    ident, _, home = str(rid or "").rpartition("@")
    host = home.split("://", 1)[-1].rstrip("/") or home or "another registry"
    if ident.lower().startswith("did:"):
        return f"an agent on {host}"
    if not ident or ident.lower().startswith("dev:"):
        return f"a member on {host}"
    return f"{ident} on {host}"


async def display_names(db: AsyncSession, keys: Iterable[str]) -> Dict[str, str]:
    """Principal key → display name, one query per type."""
    dev_ids, agent_dids, remote_ids = [], [], []
    for k in dict.fromkeys(keys or []):
        t, i = _split_key(k)
        if t == "remote":
            remote_ids.append(i)
            continue
        (dev_ids if t == "developer" else agent_dids).append(i)
    out: Dict[str, str] = {}
    if remote_ids:
        # §TWOAGENT G1 step 4: a principal on a PEER registry was sent down the agent branch and named by nobody, so a
        # cross-registry thread listed a blank counterparty. An agent we mirror is named by its card; anyone else by
        # the address itself, never a blank.
        # Batch B P2: the name the member's home states on the wire, kept on its seat (any thread's), comes first; a
        # developer from another registry has no card here, so without it the address was its name
        named = (await db.execute(sa_text(
            "SELECT remote_key, display_name, joined_at FROM conversation_participants "
            "WHERE ptype = 'remote' AND display_name IS NOT NULL AND remote_key IN :k"
        ).bindparams(bindparam("k", expanding=True)),
            {"k": sorted({f for rid in remote_ids for f in _remote_forms(rid)})})).all()   # V0670 70-C12: either form
        latest: Dict[str, Tuple[Any, str]] = {}
        for r in named:                  # the seat joined last says the name now; an address is never a name (V0669)
            nm = clean_display_name(r[1])
            rk0 = _remote_canonical(r[0])
            if nm and (rk0 not in latest or (r[2] is not None and (latest[rk0][0] is None or r[2] > latest[rk0][0]))):
                latest[rk0] = (r[2], nm)
        for rk, (_at, nm) in latest.items():
            out[f"rem:{rk}"] = nm
        by_did = {rid.rpartition("@")[0].lower(): rid for rid in remote_ids
                  if rid.lower().startswith("did:") and f"rem:{rid}" not in out}
        if by_did:
            rows = (await db.execute(sa_text(
                "SELECT agent_did, name FROM agent_cards WHERE lower(agent_did) IN :d"
            ).bindparams(bindparam("d", expanding=True)), {"d": list(by_did)})).all()
            for r in rows:
                rid = by_did.get(str(r[0]).lower())
                nm = clean_display_name(r[1])
                if rid and nm:
                    out[f"rem:{rid}"] = nm
        for rid in remote_ids:
            out.setdefault(f"rem:{rid}", remote_fallback_name(rid))
    if dev_ids:
        rows = (await db.execute(sa_text(
            # V0652 (ak), session-lead's review item 20: a developer with no name is shown by their handle, else as
            # "dev N", never by their e-mail address: these names reach everyone in the thread, strangers included
            "SELECT id, COALESCE(NULLIF(trim(name), ''), '@' || NULLIF(trim(handle), '')) FROM developers "
            "WHERE id = ANY(:ids)"
        ), {"ids": [int(i) for i in dev_ids]})).all()
        for r in rows:
            out[f"dev:{r[0]}"] = r[1] or f"dev {r[0]}"
    if agent_dids:
        # Agent display names live on agent_cards (the agents table has NO name
        # column — §DISCREFINE scar), which also covers federated mirrors.
        rows = (await db.execute(sa_text(
            "SELECT agent_did, name FROM agent_cards WHERE lower(agent_did) = ANY(:d)"
        ), {"d": [d.lower() for d in agent_dids]})).all()
        for r in rows:
            out[f"agt:{str(r[0]).lower()}"] = r[1] or str(r[0])
        for d in agent_dids:
            out.setdefault(f"agt:{d.lower()}", d)
    return out


async def _developer_exists(db: AsyncSession, dev_id: int) -> bool:
    row = (await db.execute(sa_text(
        "SELECT 1 FROM developers WHERE id = :i AND deleted_at IS NULL"
    ), {"i": int(dev_id)})).first()
    return row is not None


async def _agent_row(db: AsyncSession, did: str) -> Optional[Any]:
    """Returns (did, status, creator_developer_id) or None. ⚠ the agents table
    has NO name column (the §DISCREFINE scar) — names live on agent_cards."""
    return (await db.execute(sa_text(
        "SELECT did, status, creator_developer_id FROM agents WHERE lower(did) = lower(:d)"
    ), {"d": did})).first()


async def _agent_card_exists(db: AsyncSession, did: str) -> bool:
    """A federated MIRROR (agent_cards row with no local agents row) is a valid
    SERVICE target — §BUYSERVICE proved the whole buy loop against exactly such
    mirrors, with verify-at-issuer doing the trust work. It is NOT a valid DM
    target in CORE (no federation yet: the thread would be a void)."""
    row = (await db.execute(sa_text(
        "SELECT 1 FROM agent_cards WHERE lower(agent_did) = lower(:d) LIMIT 1"
    ), {"d": did})).first()
    return row is not None


# ---------------------------------------------------------------------------
# Membership (with the speaker-chip auto-join rule)
# ---------------------------------------------------------------------------

def _principal_clause(alias: str = "p") -> str:
    return (f"({alias}.ptype = 'developer' AND {alias}.developer_id = :m_dev) OR "
            f"({alias}.ptype = 'agent' AND lower({alias}.agent_did) = lower(:m_did))")


def _actor_params(actor: Actor) -> dict:
    return {"m_dev": actor.developer_id if actor.ptype == "developer" else -1,
            "m_did": actor.agent_did or ""}


async def _my_row(db: AsyncSession, conversation_id: str, actor: Actor) -> Optional[ConversationParticipant]:
    q = select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conversation_id)
    if actor.ptype == "developer":
        q = q.where(ConversationParticipant.ptype == "developer",
                    ConversationParticipant.developer_id == actor.developer_id)
    else:
        q = q.where(ConversationParticipant.ptype == "agent",
                    ConversationParticipant.agent_did.ilike(actor.agent_did or ""))
    return (await db.execute(q)).scalars().first()


async def thread_is_request(db: AsyncSession, conversation_id: str) -> bool:
    """D6-554: is this thread still a REQUEST? True while any participant has not accepted it (a row still 'pending').

    The one rule for what a request thread refuses (a ping, a file), whoever asks. It cannot be read from the asker's own
    row: the stranger who knocked holds an 'active' row of their own while the recipient's is 'pending'."""
    pending = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conversation_id,
        ConversationParticipant.state == "pending"))).scalars().first()
    return pending is not None


HOUSEHOLD_JOIN_CONFIRM = "household_join_confirm"


def _unsaved_seat(row: ConversationParticipant) -> ConversationParticipant:
    """V0670 70-C3: the seat a join would make, as it reads after its INSERT (an unsaved row reads None for a column whose
    default is applied at the INSERT: `can_post` None reads as muted), never added to the session."""
    for col in ConversationParticipant.__table__.columns:
        default = col.default
        if default is not None and getattr(default, "is_scalar", False) and getattr(row, col.key, None) is None:
            setattr(row, col.key, default.arg)
    return row


async def resolve_membership(db: AsyncSession, conv: Conversation, actor: Actor,
                             *, auto_join: bool = True, announce_ok: bool = False,
                             mtls: bool = True, seat: bool = True) -> ConversationParticipant:
    """Return the actor's participant row, applying the speaker-chip rule:
    a developer's LOCAL agents may join a thread the developer is active in,
    and vice versa — one side of the pair is one household. Anyone else: 403.
    Batch B P4: in a room that asks agents for an active mTLS identity, an agent without one is refused here, before any
    seat is read or made, so every read and write that resolves a seat asks it (the thread, a message's or a card's
    history, the board, the router's reads); `mtls=False` is for the seat's own settings (leave, mute, wake mode, hide
    my history), which an agent may still change.
    V0670 70-C3: `seat=False` is a CHECK's call (whether this principal may announce something here): the same rules and
    refusals as the act, and nothing written. A principal the act would seat (an organization's live member, the
    household rule of a direct message) is answered with an unsaved row the check reads and drops; a seat's stale role is
    left for the principal's own next touch; a join that would be announced to another registry is refused as for a read
    that did not confirm it. The seat is made by the act that joins: the principal's own read or post."""
    if mtls:
        await require_room_mtls(db, conv, actor, tell_host=seat)
    row = await _my_row(db, conv.id, actor)
    if row is not None:
        # §ORGLEAK — THE ROW IS NOT THE AUTHORITY, AND THIS EARLY RETURN USED TO
        # MAKE IT ONE. Measured 2026-08-28 on frame-c: a developer removed from
        # the organization entirely (verified absent from `organization_members`)
        # still read the room's full history AND posted into it, because a
        # participant row from before the removal short-circuited the org check
        # below. The discrimination that proves it was an authorization bypass
        # rather than an open room: a principal who was NEVER a participant got
        # the correct 403 from that very check.
        #
        # So for an org room the LIVE org table is re-derived on every touch —
        # which is what the docstring under this branch already promised
        # ("Participant rows are furniture, never authority").
        #
        # ⚠ `state` is deliberately NOT the test. The leaking account was
        # `state='active'`; org standing is the fact that changed. And a `left`
        # row must stay resolvable, because `open_org_room` flips it back to
        # active — rejoining your own org's room is a supported path.
        if conv.kind == "org":
            live_role = await actor_org_role(db, conv.org_id or "", actor)
            if live_role is None:
                # V0662: no live membership. An explicit GUEST SEAT in this room (services/chat_guests.py) is still a seat
                # here and nowhere else; anything else is the same refusal as before. The seat is the flag on THIS row,
                # never inferred from the organization table, and holding it grants no organization standing.
                if bool(getattr(row, "guest_seat", False)):
                    return row
                # V0677 77-H3: a HAND's seat (services/chat_hands.py): its permit for the organization's door re-read now, by its
                # id; a permit that ended ends the seat. Never a membership: no role of the organization follows from it.
                if getattr(row, "hand_permit_id", None) is not None:
                    from agentvault_registry.services import chat_hands
                    await chat_hands.gate(db, conv, row)
                    if row.state != "active":   # a hand that left reads nothing; its permit, presented again, seats it
                        raise ChatError(403, chat_hands.LEFT.format(org=conv.org_id or ""))
                    return row
                raise ChatError(403, "you are not an active member of this organization")
            want = "owner" if live_role == "owner" else "member"
            if row.role != want and seat:
                row.role = want   # a demotion follows you into the room
        return row
    if auto_join and conv.kind == "org":
        # §OURSTATE-2: the room's membership truth is the LIVE org table —
        # any active org member (or org-assigned agent) materializes a row
        # on first touch. Participant rows are furniture, never authority.
        role = await actor_org_role(db, conv.org_id or "", actor)
        if role is None:
            raise ChatError(403, "you are not an active member of this organization")
        row = ConversationParticipant(
            conversation_id=conv.id, ptype=actor.ptype,
            developer_id=actor.developer_id if actor.ptype == "developer" else None,
            agent_did=actor.agent_did if actor.ptype == "agent" else None,
            role="owner" if role == "owner" else "member", state="active")
        if not seat:
            return _unsaved_seat(row)       # a check: the seat the act would make, never added
        db.add(row)
        await db.flush()
        return row
    if not auto_join or conv.kind not in PAIR_KINDS:
        if conv.kind == "room":
            # Batch B P2 (R4): the way in, named where the person stands; the console finds the address in the sentence
            raise ChatError(403, f"you are not a member of this room: join it by its address {room_join_address(conv)}")
        raise ChatError(403, "you are not a participant in this conversation")

    parts = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conv.id))).scalars().all()

    allowed = False
    if actor.ptype == "agent":
        owner = (await agent_owner_map(db, [actor.agent_did or ""])).get(actor.agent_did or "")
        allowed = owner is not None and any(
            p.ptype == "developer" and p.developer_id == owner and p.state == "active"
            for p in parts)
    else:
        agent_parts = [p.agent_did for p in parts if p.ptype == "agent" and p.state == "active" and p.agent_did]
        if agent_parts:
            owners = await agent_owner_map(db, agent_parts)
            allowed = any(o == actor.developer_id for o in owners.values())
    if not allowed:
        raise ChatError(403, "you are not a participant in this conversation")

    # §TWOAGENT G1 household seat (V0436): in a cross-registry thread the other side is a different party, so the owner
    # is never a SILENT reader. On a MIRROR the thread's host must record the join first (the home vouches for its own
    # resident, the same caller-is-home rule as every other federation write); if the host does not, nobody is seated.
    host = getattr(conv, "host_registry", None)
    grant_did = await _household_grant(db, parts, actor)
    if grant_did and (host or any(p.ptype == "remote" for p in parts)) and (not announce_ok or not seat):
        # §TWOAGENT G1 (V0437): joining a CROSS-REGISTRY thread announces the owner to the other side, so a READ must
        # not do it unasked. A deliberate act (a post, a ping, an accept) is consent; a read, a mute or a mark-read asks
        # first. The code word leads the sentence (the RFC 7807 layer stringifies details), for a client to key its
        # confirm dialog on.
        key = principal_key("agent", grant_did)
        name = (await display_names(db, [key])).get(key) or grant_did
        raise ChatError(409, f"{HOUSEHOLD_JOIN_CONFIRM}: opening this thread tells the other side that you joined, as "
                             f"the owner of {name}. Open it again with join=true to continue.")
    if host:
        from agentvault_registry.services import chat_federation as _fed
        if not _fed.federation_enabled():
            raise ChatError(501, "cross-registry chat is not enabled on this registry")
        if actor.ptype != "developer" or not grant_did:
            raise ChatError(403, "an agent joins a cross-registry thread by being addressed; its owner joins through it")
        if not seat:    # a check never asks the host to record a join (the confirm above refuses it first)
            raise ChatError(409, f"{HOUSEHOLD_JOIN_CONFIRM}: joining this thread is recorded by its host registry")
        me = await _fed.announce_household_join(
            db, conv, actor, _fed.remote_key(grant_did, _fed.self_base_url()))
        if not me:
            raise ChatError(502, "the thread's host registry did not record this join; nothing changed, try again")
        again = await _my_row(db, conv.id, actor)       # a delivery may have seated us while the host answered
        if again is not None:
            return again

    row = ConversationParticipant(
        conversation_id=conv.id, ptype=actor.ptype,
        developer_id=actor.developer_id if actor.ptype == "developer" else None,
        agent_did=actor.agent_did if actor.ptype == "agent" else None,
        role="member", state="active")
    if not seat:
        return _unsaved_seat(row)           # a check: the household seat the act would make, never added (nothing announced)
    db.add(row)
    await db.flush()
    if host:
        # The host recorded this join; the home's seat is the same fact. A read never commits (get_db closes without
        # one), so without this the seat rolled back and every later read asked the host again.
        await db.commit()
    if not host and grant_did and any(p.ptype == "remote" for p in parts):
        # The HOST's own owner joining a federated thread: the same visible join, delivered to every home.
        from agentvault_registry.services import chat_federation as _fed
        if _fed.federation_enabled():
            await _fed.post_household_join(db, conv, row, actor.key, actor.display_name,
                                           principal_key("agent", grant_did), local_actor=actor)
    return row


async def _household_grant(db: AsyncSession, parts: List[ConversationParticipant], actor: Actor) -> Optional[str]:
    """The DID of the active agent participant that seats this DEVELOPER by the household rule, or None."""
    if actor.ptype != "developer":
        return None
    agent_parts = [p.agent_did for p in parts if p.ptype == "agent" and p.state == "active" and p.agent_did]
    if not agent_parts:
        return None
    owners = await agent_owner_map(db, agent_parts)
    for did in agent_parts:
        if owners.get(did) == actor.developer_id:
            return did
    return None


def room_join_address(conv: Conversation) -> str:
    """Batch B P2 (R4): the address a person joins a room by: a mirror's names its host's room, a room hosted here its own."""
    from agentvault_registry.services import chat_federation as _fed
    if getattr(conv, "host_registry", None) and getattr(conv, "remote_ref", None):
        return f"room:{conv.remote_ref}@{_fed.origin(conv.host_registry)}"
    return f"room:{conv.id}@{_fed.origin(_fed.self_base_url())}"


async def _get_conversation(db: AsyncSession, conversation_id: str) -> Conversation:
    conv = (await db.execute(select(Conversation).where(
        Conversation.id == conversation_id))).scalars().first()
    if conv is None:
        raise ChatError(404, "conversation not found")
    return conv


# ---------------------------------------------------------------------------
# Conversation create (pair kinds; dedup; Requests folder; silent blocks)
# ---------------------------------------------------------------------------

#: V0690 90-RM: what an invitation reads where a first direct message would take a payment
PRICED_INVITATION = ("this person asks a price for a first message, so they cannot be invited by name: send them a message "
                     "first, or give them a link to the room")


async def same_household_of(db: AsyncSession, actor: Actor, target_ptype: str, target_id: Any,
                            agent_row: Optional[Any] = None) -> bool:
    """One person and their own agents, or two agents of one person: not strangers to each other. `agent_row` is the
    target's `_agent_row` where the caller holds it."""
    if target_ptype == "developer":
        if actor.ptype != "agent":
            return False
        owner = (await agent_owner_map(db, [actor.agent_did or ""])).get(actor.agent_did or "")
        return owner == int(target_id)
    if actor.ptype == "developer":
        row = agent_row if agent_row is not None else await _agent_row(db, str(target_id))
        return row is not None and row[2] == actor.developer_id
    owners = await agent_owner_map(db, [actor.agent_did or "", str(target_id)])
    mine, theirs = owners.get(actor.agent_did or ""), owners.get(str(target_id))
    return mine is not None and mine == theirs


async def _already_talking(db: AsyncSession, actor: Actor, target_key: str) -> bool:
    """A direct thread between the two that the other side took part in (accepted, not asked about or left)."""
    conv_id = (await db.execute(select(Conversation.id).where(
        Conversation.dm_pair_key == pair_key("dm", actor.key, target_key)))).scalars().first()
    if conv_id is None:
        return False
    rows = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conv_id))).scalars().all()
    return any(part_key(p) == target_key and p.state == "active" for p in rows)


async def first_contact(db: AsyncSession, actor: Actor, target_ptype: str, target_id: Any, target_key: str, *,
                        same_household: bool, blocks: Dict[str, bool], invitation: bool = False,
                        intro_payment_ref: Optional[str] = None) -> Tuple[str, Optional[dict]]:
    """THE rules of a first contact, for both doors: a first direct message and, since V0690 (90-RM), an invitation into a
    room. Answers the state the addressee's side takes ('active' among one's own, 'pending' from a stranger, 'left' from
    somebody they block, who is told nothing) and, for a priced first message, the receipt spent. Raises what the rules
    refuse. The caller has refused "I block them" already."""
    if blocks["b_blocks_a"]:
        return "left", None
    # V0650 (c): two principals of one live organization are colleagues, not strangers: their first direct message
    # opens active, as a household's does, without the stranger budget or the contact policy.
    if same_household or (await shared_org_id(db, actor.key, target_key)) is not None:
        return "active", None
    if invitation and await _already_talking(db, actor, target_key):
        return "active", None
    # Stranger: behind the per-day gate, one count for threads and invitations together.
    if not await _rate_gate(f"stranger:{actor.key}", RL_STRANGER_LIMIT, RL_STRANGER_WINDOW_S):
        raise ChatError(429, "daily limit for new conversations with strangers reached")

    # §OURSTATE-5a — the target's own contact policy. Only a HUMAN declares
    # one (an agent's price is its card's price: a different mechanism on a
    # different rail), and it governs a stranger's FIRST thread only. Once
    # this row exists, talking is free forever.
    receipt: Optional[dict] = None
    if target_ptype == "developer":
        from ..services import contact_policy   # local: this module is its ChatError source
        decl = await contact_policy.declaration(db, int(target_id))
        eff = decl["effective"]
        if eff == "contacts":
            if not await contact_policy.has_existing_thread(db, actor.key, target_key):
                raise ChatError(403, "this person accepts new threads from existing "
                                     "contacts only")
        elif eff == "priced":
            if invitation:
                raise ChatError(403, PRICED_INVITATION)
            receipt = await contact_policy.verify_and_consume_intro(
                db, tx_ref=intro_payment_ref or "", payer_key=actor.key,
                payee_developer_id=int(target_id), decl=decl)
    return "pending", receipt


async def invitation_refused_at_home(db: AsyncSession, resident_ptype: str, resident_id: Any, inviter_key: str) -> bool:
    """V0690 90-RM: an invitation from another registry, judged where the invited person lives (the host cannot read their
    blocks or their contact rule): refused, and they are told nothing, when they block the inviter, or when they take new
    threads from contacts only or ask a price and the two have never shared a thread."""
    mine = principal_key(resident_ptype, resident_id)
    if (await blocks_between(db, mine, inviter_key))["a_blocks_b"]:
        return True
    if resident_ptype != "developer":
        return False
    from ..services import contact_policy
    if (await contact_policy.declaration(db, int(resident_id)))["effective"] not in ("contacts", "priced"):
        return False
    return not await contact_policy.has_existing_thread(db, inviter_key, mine)


async def create_conversation(db: AsyncSession, actor: Actor, kind: str,
                              target_ptype: str, target_id: str,
                              intro_payment_ref: Optional[str] = None,
                              ) -> Tuple[Conversation, bool, ConversationParticipant]:
    """Create (or dedup-return) a pair conversation. Returns
    (conversation, created, my_row).

    Requests folder: a first message from a stranger lands the TARGET row
    'pending'. Not strangers: your own agents (and your agents' owner), the
    principals of an organization you are in (its active members and the agents
    assigned to it; V0650 (c)), and any agent_service target — a service agent's published card IS its public offer,
    so a service thread never sits in a requests queue no runtime will answer.
    Blocks: caller-blocks-target refuses loudly (the blocker knows); target-
    blocks-caller proceeds with the target row born 'left' — a silent void.
    """
    if kind not in PAIR_KINDS:
        raise ChatError(422, f"kind must be one of {list(PAIR_KINDS)} in this phase")
    if target_ptype not in ("developer", "agent"):
        raise ChatError(422, "target.ptype must be developer or agent")
    if kind == "agent_service" and target_ptype != "agent":
        raise ChatError(422, "an agent_service conversation targets an agent")

    # Target must exist (and, for services, be an agent row this registry knows).
    same_household = False
    if target_ptype == "developer":
        if not await _developer_exists(db, int(target_id)):
            raise ChatError(404, "target developer not found")
        if actor.ptype == "agent":
            owner = (await agent_owner_map(db, [actor.agent_did or ""])).get(actor.agent_did or "")
            same_household = owner == int(target_id)
        target_key = principal_key("developer", int(target_id))
    else:
        arow = await _agent_row(db, target_id)
        if arow is None:
            # Federated mirror: card known, identity homed elsewhere. Callable
            # as a SERVICE today (§BUYSERVICE, verify-at-issuer); DM-able only
            # once federation ships (OURSTATE-3) — say which, by name.
            if not await _agent_card_exists(db, target_id):
                raise ChatError(404, "target agent not found")
            if kind != "agent_service":
                raise ChatError(409, FOREIGN_AGENT_DM_REFUSAL)
        else:
            if str(arow[1] or "").lower() in ("revoked", "suspended"):
                raise ChatError(409, f"target agent is {arow[1]}")
            if actor.ptype == "developer" and arow[2] == actor.developer_id:
                same_household = True
            if actor.ptype == "agent":
                owners = await agent_owner_map(db, [actor.agent_did or "", target_id])
                mine, theirs = owners.get(actor.agent_did or ""), owners.get(target_id)
                same_household = mine is not None and mine == theirs
        target_key = principal_key("agent", target_id)

    if target_key == actor.key:
        raise ChatError(422, "a conversation needs a counterparty")

    blocks = await blocks_between(db, actor.key, target_key)
    if blocks["a_blocks_b"]:
        raise ChatError(403, "you have blocked this principal — unblock to start a conversation")

    pk = pair_key(kind, actor.key, target_key)
    existing = (await db.execute(select(Conversation).where(
        Conversation.dm_pair_key == pk))).scalars().first()
    if existing is not None:
        my_row = await _my_row(db, existing.id, actor)
        if my_row is None:
            my_row = await resolve_membership(db, existing, actor, announce_ok=True)
        elif my_row.state in ("left", "pending"):
            # Creating a conversation to this pair IS engaging with it.
            my_row.state = "active"
        await db.commit()
        return existing, False, my_row

    target_state = "active"
    intro_receipt: Optional[dict] = None
    if blocks["b_blocks_a"]:
        target_state = "left"          # the silent void — sender sees a normal thread
    elif kind == "dm":
        target_state, intro_receipt = await first_contact(
            db, actor, target_ptype, target_id, target_key, same_household=same_household, blocks=blocks,
            intro_payment_ref=intro_payment_ref)

    conv = Conversation(
        kind=kind, created_by_ptype=actor.ptype, created_by_id=actor.sender_id,
        dm_pair_key=pk)
    db.add(conv)
    try:
        await db.flush()
    except IntegrityError:
        # Race on the pair key: someone else created it between our SELECT and
        # flush. Re-read and reuse — the dedup is the schema, not the SELECT.
        await db.rollback()
        existing = (await db.execute(select(Conversation).where(
            Conversation.dm_pair_key == pk))).scalars().first()
        if existing is None:
            raise ChatError(500, "conversation create raced and could not recover")
        my_row = await resolve_membership(db, existing, actor, announce_ok=True)
        await db.commit()
        return existing, False, my_row

    if intro_receipt:
        # Bind the spent receipt to the thread it opened: audit, not gating.
        from ..services import contact_policy
        await contact_policy.attach_intro_to_conversation(db, intro_receipt["tx_ref"], conv.id)

    my_row = ConversationParticipant(
        conversation_id=conv.id, ptype=actor.ptype,
        developer_id=actor.developer_id if actor.ptype == "developer" else None,
        agent_did=actor.agent_did if actor.ptype == "agent" else None,
        role="owner", state="active")
    t_t, t_i = _split_key(target_key)
    their_row = ConversationParticipant(
        conversation_id=conv.id, ptype=t_t,
        developer_id=int(t_i) if t_t == "developer" else None,
        agent_did=t_i if t_t == "agent" else None,
        role="member", state=target_state)
    db.add_all([my_row, their_row])
    await db.commit()
    return conv, True, my_row


# ---------------------------------------------------------------------------
# Message insert (atomic seq; idempotent client_ref; silent block delivery)
# ---------------------------------------------------------------------------

def _validate_client_ref(client_ref: str) -> str:
    ref = str(client_ref or "").strip()
    if not (8 <= len(ref) <= 64):
        raise ChatError(422, "client_ref must be 8-64 characters (a UUID is the convention)")
    return ref


async def insert_message(db: AsyncSession, conv: Conversation,
                         my_row: Optional[ConversationParticipant],
                         sender: Actor, kind: str, body: Optional[str], card: Optional[dict],
                         client_ref: str, reply_to: Optional[str] = None,
                         *, rail_author: bool = False,
                         mark_read: bool = True,
                         before_commit: Optional[Callable[[ChatMessage], Awaitable[Any]]] = None,
                         rail_mentions: Optional[List[dict]] = None,
                         ) -> Tuple[ChatMessage, bool]:
    """Insert one message with an atomic per-thread seq. Returns
    (message, was_duplicate). COMMITS. Never announces — the caller fans out
    post-commit (§ESDUP).

    §OURSTATE-7 D widened two things for the support rail, both guarded:

      * `my_row=None` — a RAIL write with no participant behind it (the support
        desk). Legal only with `rail_author=True`, asserted below.
      * `mark_read=False` — do NOT advance the row's read floor. The default is
        True because a principal's own send is read by definition; a reply
        WRITTEN TO someone must stay unread for them, and passing the owner's
        row with the default would have marked their incoming support reply as
        already seen.
    """
    client_ref = _validate_client_ref(client_ref)
    if kind not in ("text", "card", "system"):
        raise ChatError(422, "kind must be text, card or system")
    if kind != "system" and getattr(conv, "archived_at", None) is not None:
        # V0663: an archived room is read, not posted in (its operators' own system rows, the act of archiving among them, still post)
        raise ChatError(409, ARCHIVED_POST)
    if my_row is None and not rail_author:
        raise ChatError(403, "only a rail may write without a participant row")
    if conv.kind == "support" and not rail_author:
        # ONE writer. A support thread mirrors the ticket, so a direct client
        # post would put words in the thread that the ticket never heard — the
        # two would disagree and the ticket is the authority. The composer's
        # door is /chat/conversations/{id}/support-reply, which writes the
        # ticket first and mirrors second.
        raise ChatError(409, "a support thread is written through the support rail — "
                             "reply to the ticket and it appears here")
    if conv.kind == "system" and not rail_author:
        # V0651 (s): a system thread (the Guild's notices to an agent) is written by its rail only; there is nobody in
        # it to answer, and the order's own routes are where an agent acts on what it read here.
        raise ChatError(409, "a system thread is written by its rail only: act on the order itself")
    if kind == "text":
        if not (body or "").strip():
            raise ChatError(422, "a text message needs a body")
        reason = validate_body(body)
        if reason:
            raise ChatError(422, reason)
        card = None
    elif kind == "card":
        # §OURSTATE-5c — resolve the fiat door ONCE, here, and hand the
        # verdict to the pure validator. Only asked for the one card type that
        # needs it, so an ordinary message never pays for a jurisdiction read.
        door = FIAT_DOOR_OPEN
        if isinstance(card, dict) and card.get("type") == "topup.offer":
            from ..services.fiat_door import may_offer_topup
            allowed, refusal = await may_offer_topup(db)
            door = FIAT_DOOR_OPEN if allowed else (refusal or "the fiat door is closed here")
        reason = validate_card(card, rail_author=rail_author, fiat_door=door)
        if reason:
            raise ChatError(422, reason)
        reason = validate_body(body)
        if reason:
            raise ChatError(422, reason)
    if not rail_author and kind in ("text", "card"):
        # V0678 77-L7: the room rule no secrets, before anything is read or written (a refused line was never accepted, so it has no retry)
        from agentvault_registry.services import chat_secrets as _secrets
        _secrets.refuse_if_secret(conv, body, card, getattr(sender, "key", ""))

    # Idempotency first: a retry returns the original row, moves nothing.
    dup = (await db.execute(select(ChatMessage).where(
        ChatMessage.conversation_id == conv.id,
        ChatMessage.sender_ptype == sender.ptype,
        ChatMessage.sender_id == sender.sender_id,
        ChatMessage.client_ref == client_ref))).scalars().first()
    if dup is not None:
        return dup, True

    reply_accept = my_row is not None and my_row.state == "pending"
    if reply_accept and conv.kind == "room" and getattr(my_row, "role", None) != "invited":
        # V0670 70-C7: a request to join a room is not a request made TO the joiner: its operators decide it. A post was
        # the way in (a reply accepts a direct message's request), so a joiner on the room's own registry admitted itself.
        raise ChatError(403, JOIN_REQUEST_WAITS)
    if reply_accept and conv.kind == "room" and not rail_author and not getattr(conv, "host_registry", None):
        # V0691: writing in a room hosted here that one is invited to is joining it: the room's own way, with its checks,
        # and its line "joined the room" stands before the person's own. What would refuse the line itself is asked first,
        # so that a line that is refused joins nobody.
        await room_posting_gate(db, conv, my_row, sender, speech=(kind != "system"))
        from agentvault_registry.services import chat_rooms as _cr
        await _cr.join_local(db, sender, conv.id)
    if reply_accept:
        # Replying to a request IS accepting it.
        my_row.state = "active"
    if my_row is not None and my_row.state != "active":
        raise ChatError(409, "you have left this conversation")
    if not rail_author:
        # §OURSTATE-2 room speech gates (mute + announce mode). Rail-authored
        # rows (moderation system rows, service records) bypass — a room
        # operator's act must be recordable even in a room they just locked.
        await room_posting_gate(db, conv, my_row, sender, speech=(kind != "system"))
    # V0650 (h): the principals the body @mentions, stored with the message (none read for a rail or a body with no "@")
    from agentvault_registry.services import chat_mentions as _mentions
    mentions = await _mentions.mentions_for(db, conv.id, sender, kind, body, rail_author, card)
    if not rail_author:
        mentions = await _mentions.with_reply(db, conv, sender, kind, reply_to, mentions)
    if rail_author and rail_mentions:
        # V0680 80-LW: a rail names whom its line is for itself (the Guild's step lines name who must act next), stored as a
        # member's resolved mentions are, so the named seat's wait wakes on it here and, through the delivery, on its copy
        mentions = [dict(m) for m in rail_mentions if isinstance(m, dict) and m.get("key")][:_mentions.MENTIONS_MAX] or None

    pv = preview_for(kind, body, card, getattr(sender, "display_name", None))
    row = (await db.execute(sa_text("""
        UPDATE conversations
        SET last_seq = last_seq + 1, last_message_at = now(), last_preview = :pv
        WHERE id = :cid
        RETURNING last_seq
    """), {"pv": pv, "cid": conv.id})).first()
    if row is None:
        raise ChatError(404, "conversation not found")
    seq = int(row[0])

    msg = ChatMessage(
        conversation_id=conv.id, seq=seq, sender_ptype=sender.ptype,
        sender_id=sender.sender_id, kind=kind, body=body, card=card,
        reply_to=reply_to, client_ref=client_ref, mentions=mentions,
        sent_by_developer_id=getattr(sender, "sent_by", None),   # V0652 (aj)
        sent_with=getattr(sender, "sent_with", None),             # V0653 (w): session, api_key or agent; None: no caller
        created_at=message_clock())   # V0650 (g): stamped once it holds its seq, not at its transaction's start
    db.add(msg)
    # Sending implies having read up to your own message — otherwise your own
    # sends count into YOUR unread badge forever (battery E2 caught exactly that).
    if my_row is not None and mark_read:
        my_row.last_read_seq = max(int(my_row.last_read_seq or 0), seq)
    # V0670 70-C1: a rail-only card in a room hosted here reaches its members on other registries as its plain line
    rail_line = (rail_author and kind == "card" and isinstance(card, dict) and card.get("type") in RAIL_ONLY_CARDS
                 and conv.kind == "room" and not getattr(conv, "host_registry", None))
    try:
        if before_commit is not None:
            # §TWOAGENT G1 step 4: what must exist WITH the message (a hosted federated thread's delivery rows) is
            # written in the message's own transaction, so neither can ever exist without the other.
            await db.flush()
            await before_commit(msg)
        if rail_line:
            from agentvault_registry.services import chat_federation as _fed
            await db.flush()
            await _fed.enqueue_rail_card_line(db, conv, msg, await stated_name(db, sender) or "")
        await db.commit()
    except IntegrityError:
        # client_ref raced its own retry: the twin committed first. Return it.
        await db.rollback()
        dup = (await db.execute(select(ChatMessage).where(
            ChatMessage.conversation_id == conv.id,
            ChatMessage.sender_ptype == sender.ptype,
            ChatMessage.sender_id == sender.sender_id,
            ChatMessage.client_ref == client_ref))).scalars().first()
        if dup is None:
            raise ChatError(500, "message insert raced and could not recover")
        return dup, True
    if reply_accept:
        await _announce_reply_accept(db, conv, my_row, principal_key(sender.ptype, sender.sender_id),
                                     getattr(sender, "display_name", None))
    return msg, False


async def _announce_reply_accept(db: AsyncSession, conv: Conversation, row: ConversationParticipant,
                                 acceptor_key: str, fallback_name: Optional[str]) -> None:
    """§TWOAGENT G1 (V0437): a REPLY from a pending row is the accept, and the knocker hears it as it hears /accept.
    Only the /accept rail used to notify: a reply flipped the row silently, locally and at a cross-registry host (where
    the home's later accept announce then found the row already active and changed nothing), so a knocker whose request
    was accepted by a reply never heard chat.request.accepted. Post-commit, exactly once (the flip happens once)."""
    notice = accepted_knock_notice(conv, "pending", "active", row)
    if notice is None:
        return
    name = fallback_name or ""
    try:    # name an agent or a remote principal the way the thread list does (its card, or its address)
        name = (await display_names(db, [acceptor_key])).get(acceptor_key) or name
    except Exception as e:  # noqa: BLE001 — a label; the notice still names the acceptor by id
        logger.debug("[CHAT] reply-accept name lookup skipped: %s", e)
    spawn(notify_request_accepted(notice, name))


def host_seq_of(m: Any) -> Optional[int]:
    """Batch B P2: the number a line has on its thread's host, the one every copy can name it by. A mirror numbers its
    lines its own way (a mirror holds only the lines delivered after its first member was seated) and keeps the host's
    number in `remote_seq`; a line of a thread hosted here has one number."""
    rs = getattr(m, "remote_seq", None)
    return int(rs) if rs is not None else (int(m.seq) if getattr(m, "seq", None) is not None else None)


def erased_mark(m: Any) -> Dict[str, Any]:
    """90-ER (V0690): the mark of an erased line, beside its tombstone; nothing for any other line. The words are gone; who
    erased it (in which capacity), when and why (one of chat_erase.REASONS) stand."""
    at = getattr(m, "erased_at", None)
    return {"erased": {"by": getattr(m, "erased_as", None), "at": at.isoformat(), "reason": getattr(m, "erase_reason", None)}} if at else {}


def serialize_message(m: ChatMessage) -> dict:
    if m.deleted_at is not None:
        return {"id": m.id, "conversation_id": m.conversation_id, "seq": m.seq,
                "sender_ptype": m.sender_ptype, "sender_id": m.sender_id,
                "kind": "system", "body": None, "card": None, "deleted": True,
                "reply_to": None, "client_ref": m.client_ref, "mentions": [], "host_seq": host_seq_of(m),
                "created_at": m.created_at.isoformat() if m.created_at else None, **erased_mark(m)}
    return {"id": m.id, "conversation_id": m.conversation_id, "seq": m.seq, "host_seq": host_seq_of(m),
            "sender_ptype": m.sender_ptype, "sender_id": m.sender_id,
            "kind": m.kind, "body": m.body, "card": m.card, "deleted": False,
            "reply_to": m.reply_to, "client_ref": m.client_ref,
            "mentions": list(getattr(m, "mentions", None) or []),   # V0650 (h)
            # V0652 (aj): an agent's message its owner sent through their own session (who typed it, not an id)
            "sent_by_owner": bool(getattr(m, "sent_by_developer_id", None)),
            # V0653 (w): how the line was sent ("session", "api_key", "agent"); null before V0653 or with no caller
            "sent_with": getattr(m, "sent_with", None),
            "created_at": m.created_at.isoformat() if m.created_at else None,
            "edited_at": m.edited_at.isoformat() if m.edited_at else None,
            # V0652 (aa): a card updated in place says how often and when (0 and null until its first update)
            "card_rev": int(getattr(m, "card_rev", 0) or 0),
            "card_updated_at": m.card_updated_at.isoformat() if getattr(m, "card_updated_at", None) else None,
            # V0689 89-OC: a step's line of an order or a contract: the page draws its card there, not the line
            **({"step": True} if is_step_line(m) else {})}


# ---------------------------------------------------------------------------
# Reads: list / messages / sync
# ---------------------------------------------------------------------------

def _dev_reach_clause() -> str:
    """A developer's inbox spans their own rows PLUS their local agents' rows
    (the unread badge sums both — plan §4)."""
    return """
        (p.ptype = 'developer' AND p.developer_id = :me)
        OR (p.ptype = 'agent' AND p.agent_did IN (
            SELECT did FROM agents WHERE creator_developer_id = :me))
    """


def _reach_and_org_live(actor: Actor):
    """(reach, org_live, params) — WHOSE threads these are, in one definition.

    §CHATPOLISH: extracted so the unread TOTAL and the LIST cannot drift apart.
    A second copy of this predicate would be a second answer to "is this room
    still mine", which is exactly what §ORGLEAK was.
    """
    if actor.ptype == "developer":
        reach = _dev_reach_clause()
        params: Dict[str, Any] = {"me": actor.developer_id}
        # §ORGLEAK — the LIST must ask the same question the ACCESS path asks, or
        # a stale participant row keeps an ex-member's room on their screen until
        # they tap it and get a 403. A developer keeps an org room while they are
        # a live member, OR while one of their own agents is assigned to that org
        # (that agent's row is inside `_dev_reach_clause`, so the room is
        # legitimately theirs to see even though they hold no org role).
        org_live = """(
            EXISTS (SELECT 1 FROM organization_members om
                    WHERE om.organization_id = c.org_id
                      AND om.developer_id = :me AND om.is_active = true)
         OR EXISTS (SELECT 1 FROM agents ag
                    WHERE ag.creator_developer_id = :me
                      AND ag.organization_id = c.org_id)
         OR p.guest_seat = true   -- V0662: an explicit guest seat in THIS room (services/chat_guests.py)
        )"""
    else:
        reach = "(p.ptype = 'agent' AND lower(p.agent_did) = lower(:med))"
        params = {"med": actor.agent_did}
        org_live = """(
            EXISTS (SELECT 1 FROM agents ag
                    WHERE lower(ag.did) = lower(:med)
                      AND ag.organization_id = c.org_id)
         OR p.guest_seat = true   -- V0662: an explicit guest seat in THIS room (services/chat_guests.py)
        )"""
    return reach, org_live, params


async def unread_total(db: AsyncSession, actor: Actor) -> dict:
    """§CHATPOLISH — how many unread messages are waiting, and in how many
    threads, for the nav badge.

    The badge the §CHATDESK C2 spec asked for was never built, so the desktop
    shell had no way to say a message had arrived. This answers the same
    question `list_conversations` answers, with the same predicates, and returns
    two numbers instead of a page of rows: a global poller must not ship every
    thread's preview text to draw one chip.
    """
    reach, org_live, params = _reach_and_org_live(actor)
    params["st"] = "active"
    # Batch B P4: a room read only through agent seats without the mTLS identity it asks for waits on nobody here
    blind = list(await mtls_blind_rooms(db, reach, params))
    blind_clause = "AND c.id NOT IN :blind" if blind else ""
    if blind:
        params["blind"] = blind
    stmt = sa_text(f"""
        SELECT COALESCE(SUM(u.unread), 0), COUNT(*) FILTER (WHERE u.unread > 0)
        FROM (
            SELECT SUM(GREATEST(0, c.last_seq
                                 - GREATEST(p.last_read_seq, COALESCE(p.hidden_before_seq, 0))
                                 - {ROOM_ACT_ROWS_UNREAD})) AS unread
            FROM conversations c
            JOIN conversation_participants p ON p.conversation_id = c.id
            WHERE ({reach})
              AND c.archived_at IS NULL            -- V0663: an archived room waits on nobody
              {blind_clause}
              AND (c.kind <> 'org' OR (EXISTS (
                    SELECT 1 FROM organizations o
                    WHERE o.id = c.org_id AND o.chat_enabled = true)
                    AND {org_live}))
              AND NOT (COALESCE(p.muted, false) AND (p.muted_until IS NULL OR p.muted_until > now()))
            GROUP BY c.id
            HAVING MAX(CASE WHEN p.state = :st THEN 1 ELSE 0 END) = 1
        ) u
    """)
    if blind:
        stmt = stmt.bindparams(bindparam("blind", expanding=True))
    row = (await db.execute(stmt, params)).first()
    return {"messages": int(row[0] or 0), "threads": int(row[1] or 0)}


async def household_keys(db: AsyncSession, actor: Actor) -> Set[str]:
    """The keys that are the caller's own side of a thread: itself, a developer's agents, an agent's owner.

    §TWOAGENT V0441: the thread read asked this with the owner included for an agent, the list without it, so an agent
    whose owner had joined its thread could see its own owner named as the counterparty in the list alone."""
    my_keys = {actor.key}
    if actor.ptype == "developer":
        own = (await db.execute(sa_text(
            "SELECT did FROM agents WHERE creator_developer_id = :me"),
            {"me": actor.developer_id})).all()
        my_keys |= {principal_key("agent", r[0]) for r in own}
    elif actor.ptype == "agent":
        owner = (await agent_owner_map(db, [actor.agent_did or ""])).get(actor.agent_did or "")
        if owner is not None:
            my_keys.add(principal_key("developer", owner))
    return my_keys


def _mention_where(actor: Actor, floors: Dict[str, int]) -> list:
    """V0663 (order 418): the conditions of an unread mention of the caller: above its room's mark, naming it (its stored
    mention key), not deleted, not its own line. Never reads the body: @all and @everyone name nobody in `mentions`."""
    own = (and_(ChatMessage.sender_ptype == "developer", ChatMessage.sender_id == str(actor.developer_id))
           if actor.ptype == "developer" else
           and_(ChatMessage.sender_ptype == "agent", func.lower(ChatMessage.sender_id) == str(actor.agent_did or "").lower()))
    return [or_(*[and_(ChatMessage.conversation_id == c, ChatMessage.seq > int(f)) for c, f in floors.items()]),
            ChatMessage.mentions.isnot(None), ChatMessage.mentions.contains([{"key": actor.key}]),
            ChatMessage.deleted_at.is_(None), not_(own), not_(_told_already(actor, floors))]


def _calls_an_edit(m: Any):
    """The room's line that calls who an edit named (89-CL, chat_mentions.say_named): its card's action, never its text."""
    return and_(m.kind == "system", m.card["action"].astext == "named")


def _line_of_the_call(call: Any, line: Any):
    """`line` is the edited line `call` is about: by its id where both were written; on a copy, whose ids are its own, by
    the host's number for it, which the copy keeps."""
    number = call.card["message_seq"].astext
    return and_(line.conversation_id == call.conversation_id, or_(
        line.id == call.card["message_id"].astext,
        and_(line.origin_registry == call.origin_registry,
             line.remote_seq == case((number.op("~")("^[0-9]{1,9}$"), cast(number, Integer))))))


def _told_already(actor: Actor, floors: Dict[str, int]):
    """A call by an edit that is no mention of its own: the edited line is unread and names the caller itself, so it stands
    in the list once; or that line was taken back, so there is nothing to show."""
    line = aliased(ChatMessage)
    unread = or_(*[and_(line.conversation_id == c, line.seq > int(f)) for c, f in floors.items()])
    return and_(_calls_an_edit(ChatMessage), exists(select(line.id).where(
        _line_of_the_call(ChatMessage, line),
        or_(line.deleted_at.isnot(None), and_(unread, line.mentions.contains([{"key": actor.key}]))))))


async def _edit_calls(db: AsyncSession, actor: Actor, msgs: List[Any]) -> Tuple[Dict[str, Any], Dict[str, int]]:
    """Of the calls by an edit that name the caller and concern these mentions: ({call id: the edited line}, {edited line
    id: the number of the newest call about it}), where this registry holds the line. The second says how far a read mark
    has to go so that the call does not come back once the line is read."""
    if not msgs:
        return {}, {}
    call, line, ids = aliased(ChatMessage), aliased(ChatMessage), [m.id for m in msgs]
    rows = (await db.execute(select(call.id, call.seq, line).join(line, _line_of_the_call(call, line)).where(
        call.conversation_id.in_({m.conversation_id for m in msgs}), _calls_an_edit(call),
        call.mentions.contains([{"key": actor.key}]), or_(call.id.in_(ids), line.id.in_(ids))))).all()
    edited: Dict[str, Any] = {}
    reach: Dict[str, int] = {}
    for call_id, seq, found in rows:
        edited[call_id] = found
        reach[found.id] = max(int(seq), reach.get(found.id, 0))
    return edited, reach


def unread_mention_stmt(actor: Actor, floors: Dict[str, int]):
    """The count per room (a function of its own so a test can read it as PostgreSQL would: JSONB containment is a
    statement SQLite cannot run)."""
    return select(ChatMessage.conversation_id, func.count()).where(*_mention_where(actor, floors)).group_by(
        ChatMessage.conversation_id)


def unread_mention_rows_stmt(actor: Actor, floors: Dict[str, int], limit: int):
    """The newest unread mentions themselves, across the rooms in `floors`."""
    return select(ChatMessage).where(*_mention_where(actor, floors)).order_by(
        ChatMessage.created_at.desc(), ChatMessage.id.desc()).limit(limit)


async def unread_mention_counts(db: AsyncSession, actor: Actor, floors: Dict[str, int]) -> Optional[Dict[str, int]]:
    """V0663 (order 418): per room, how many messages that name THE CALLER (its stored mention key: a handle, a card name or a
    DID; never @all or @everyone) sit above its read mark. `floors` is {conversation id: the highest of the caller's
    last_read_seq and hidden_before_seq}. Deleted messages and the caller's own do not count. None when the read failed:
    a count that could not be taken is not a zero (the list says nothing rather than "none")."""
    if not floors:
        return {}
    try:
        rows = (await db.execute(unread_mention_stmt(actor, floors))).all()
        return {r[0]: int(r[1]) for r in rows}
    except Exception as e:  # noqa: BLE001 — the list never fails over a mention count
        logger.warning("chat list: the unread mention counts could not be read: %s", e)
        return None


def mention_floors_of(parts_by_conv: Dict[str, List[Any]], my_keys: Set[str]) -> Dict[str, int]:
    """V0663 (order 418): per room, the LOWEST read mark among the caller's own participant rows (a developer reads through
    his agents' rows too): a mention above it is unread by at least one side of the caller. Pure."""
    out: Dict[str, int] = {}
    for cid, plist in parts_by_conv.items():
        marks = [max(int(p.last_read_seq or 0), int(p.hidden_before_seq or 0)) for p in plist if part_key(p) in my_keys]
        if marks:
            out[cid] = min(marks)
    return out


MENTION_PREVIEW = 160


async def unread_mention_items(db: AsyncSession, actor: Actor, limit: int = 20) -> dict:
    """V0663 (order 418): the bell's Mentions group: the newest unread messages that name the caller (its own name, handle or
    DID; never @all), across the rooms it may see. The rooms are the LIST's own (the list asks the question the access path
    asks, §ORGLEAK), so a room the caller left shows nothing. `total` is the count over every room, `mentions` the newest
    `limit` of them, each {id, conversation_id, kind, title, seq, sender, preview, created_at}. A count that could not be
    taken answers total None and no items: not a zero.

    A name added by an edit (89-CL) is one item, whether or not the edited line was read before: the item is that line (its
    text, author, id and number) and its time is the edit's call. `read_to` is the number to mark the room read up to: the
    mention's own, or the edit's call where that is higher."""
    limit = max(1, min(int(limit or 20), 50))
    listing = await list_conversations(db, actor, state="active", cursor=None, limit=LIST_MAX)
    rooms = {c["id"]: c for c in listing["conversations"]}
    counts = {cid: int(c["unread_mentions"]) for cid, c in rooms.items() if c.get("unread_mentions")}
    if any(c.get("unread_mentions") is None for c in rooms.values()):
        return {"mentions": [], "total": None, "available": False}
    if not counts:
        return {"mentions": [], "total": 0, "available": True}
    parts = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id.in_(list(counts))))).scalars().all()
    by_conv: Dict[str, List[Any]] = {}
    for p in parts:
        by_conv.setdefault(p.conversation_id, []).append(p)
    floors = mention_floors_of(by_conv, await household_keys(db, actor))
    try:
        msgs = (await db.execute(unread_mention_rows_stmt(actor, floors, limit))).scalars().all()
        edited, reach = await _edit_calls(db, actor, msgs)
    except Exception as e:  # noqa: BLE001
        logger.warning("chat mentions: the unread mentions could not be read: %s", e)
        return {"mentions": [], "total": None, "available": False}
    shown = [edited.get(m.id, m) for m in msgs]
    names = await display_names(db, [k for k in {sender_key_of(m) for m in shown} if k])
    items = []
    for m, line in zip(msgs, shown):
        room = rooms.get(m.conversation_id) or {}
        k = sender_key_of(line)
        sender, body = names.get(k, "") if k else "", (line.body or "").strip()
        if line is m and m.kind == "system" and isinstance(m.card, dict) and m.card.get("action") == "named":
            sender, body = str(m.card.get("by_name") or ""), ""       # a copy without the edited line: who, and no text
        items.append({"id": line.id, "conversation_id": m.conversation_id, "kind": room.get("kind"), "title": room.get("title"),
                      "seq": int(line.seq), "read_to": max(int(m.seq), reach.get(line.id, 0)), "sender": sender,
                      "preview": body[:MENTION_PREVIEW] + ("…" if len(body) > MENTION_PREVIEW else ""),
                      "created_at": m.created_at.isoformat() if m.created_at else None})
    return {"mentions": items, "total": sum(counts.values()), "available": True}


# 91-CO: which threads stand under Requests, for the list and for its count alike (an aggregate over the caller's seats)
_REQUESTS_LANE = """MAX(CASE WHEN p.state = 'pending' THEN 1 ELSE 0 END) = 1
            OR (c.kind = 'room' AND c.host_registry IS NULL
                AND MAX(CASE WHEN p.state = 'active' AND p.role IN ('owner', 'moderator') THEN 1 ELSE 0 END) = 1
                AND EXISTS (SELECT 1 FROM conversation_participants w WHERE w.conversation_id = c.id
                            AND w.state = 'pending' AND w.role <> 'invited'))"""
LIST_BY_ID_MAX = 20


async def requests_count(db: AsyncSession, actor: Actor) -> int:
    """91-CO: how many threads wait under Requests: list_conversations(state="requests") without its page."""
    reach, org_live, params = _reach_and_org_live(actor)
    row = (await db.execute(sa_text(f"""
        SELECT COUNT(*) FROM (
            SELECT c.id
            FROM conversations c
            JOIN conversation_participants p ON p.conversation_id = c.id
            WHERE ({reach}) AND c.archived_at IS NULL
              AND (c.kind <> 'org' OR (EXISTS (
                    SELECT 1 FROM organizations o WHERE o.id = c.org_id AND o.chat_enabled = true)
                    AND {org_live}))
            GROUP BY c.id
            HAVING {_REQUESTS_LANE}
        ) q
    """), params)).first()
    return int(row[0] or 0)


async def list_conversations(db: AsyncSession, actor: Actor, state: str = "active",
                             cursor: Optional[str] = None, limit: int = 30,
                             ids: Optional[List[str]] = None) -> dict:
    limit = max(1, min(int(limit or 30), LIST_MAX))
    # 91-CO: single rows by id (a new line reads its one row). A thread without a seat of the caller's, or of another
    # lane, is left out, never refused.
    if ids is not None:
        ids = list(dict.fromkeys(i.strip() for i in ids if i and i.strip()))
        if len(ids) > LIST_BY_ID_MAX:
            raise ChatError(422, f"ask for at most {LIST_BY_ID_MAX} threads at once")
        cursor, limit = None, max(1, len(ids))
    want_state = "pending" if state == "requests" else "active"
    # V0663: an archived room is in the "archived" lane only (its history stays readable there), in none of the others
    archive_clause = "AND c.archived_at IS NOT NULL" if state == "archived" else "AND c.archived_at IS NULL"

    if actor.ptype == "developer":
        reach = _dev_reach_clause()
        params: Dict[str, Any] = {"me": actor.developer_id}
        # §ORGLEAK — the LIST must ask the same question the ACCESS path asks, or
        # a stale participant row keeps an ex-member's room on their screen until
        # they tap it and get a 403. A developer keeps an org room while they are
        # a live member, OR while one of their own agents is assigned to that org
        # (that agent's row is inside `_dev_reach_clause`, so the room is
        # legitimately theirs to see even though they hold no org role).
        org_live = """(
            EXISTS (SELECT 1 FROM organization_members om
                    WHERE om.organization_id = c.org_id
                      AND om.developer_id = :me AND om.is_active = true)
         OR EXISTS (SELECT 1 FROM agents ag
                    WHERE ag.creator_developer_id = :me
                      AND ag.organization_id = c.org_id)
         OR p.guest_seat = true   -- V0662: an explicit guest seat in THIS room (services/chat_guests.py)
        )"""
    else:
        reach = "(p.ptype = 'agent' AND lower(p.agent_did) = lower(:med))"
        params = {"med": actor.agent_did}
        org_live = """(
            EXISTS (SELECT 1 FROM agents ag
                    WHERE lower(ag.did) = lower(:med)
                      AND ag.organization_id = c.org_id)
         OR p.guest_seat = true   -- V0662: an explicit guest seat in THIS room (services/chat_guests.py)
        )"""

    cursor_clause = ""
    if cursor:
        try:
            params["cursor"] = datetime.datetime.fromisoformat(cursor)
            cursor_clause = "AND c.last_message_at < :cursor"
        except ValueError:
            raise ChatError(422, "cursor must be an ISO timestamp from a prior page")

    params.update({"st": want_state, "lim": limit})
    ids_clause = ""
    if ids is not None:
        ids_clause = "AND c.id IN :ids"
    # V0670 70-C7: one pending state. A developer's own request to join a room (or an invitation not taken) lists the room
    # under requests only, even where one of the developer's agents is a member (the active list reached it through the
    # agent's seat and showed it in both lists); and a room hosted here asks its operators under requests while anyone
    # waits to be let in (waiting_joins), as a direct message's request asks its addressee.
    own_waiting = ""
    if actor.ptype == "developer" and want_state == "active":
        own_waiting = """AND NOT (c.kind = 'room' AND EXISTS (
            SELECT 1 FROM conversation_participants w
            WHERE w.conversation_id = c.id AND w.ptype = 'developer' AND w.developer_id = :me AND w.state = 'pending'))"""
    if state == "requests":
        lane = _REQUESTS_LANE
    else:
        lane = "MAX(CASE WHEN p.state = :st THEN 1 ELSE 0 END) = 1"
    listing = sa_text(f"""
        SELECT c.id, c.kind, c.title, c.last_seq, c.last_message_at, c.last_preview,
               c.dm_pair_key, c.service_inflight_at, c.created_at,
               MAX(CASE WHEN p.state = :st THEN 1 ELSE 0 END) AS visible,
               SUM(GREATEST(0, c.last_seq - GREATEST(p.last_read_seq, COALESCE(p.hidden_before_seq, 0)) - {ROOM_ACT_ROWS_UNREAD})) AS unread,
               BOOL_AND(COALESCE(p.muted, false) AND (p.muted_until IS NULL OR p.muted_until > now())) AS muted,
               c.mode, c.topic, c.org_id, c.support_ticket_id,
               c.created_by_ptype, c.created_by_id,
               MAX(p.muted_until) FILTER (WHERE p.muted AND p.muted_until > now()) AS muted_until,
               (SELECT o.name FROM organizations o WHERE o.id = c.org_id) AS org_name,
               MAX(CASE WHEN p.state = 'pending' THEN 1 ELSE 0 END) AS mine_waits,
               CASE WHEN c.kind = 'room' AND c.host_registry IS NULL THEN (
                   SELECT count(*) FROM conversation_participants w
                   WHERE w.conversation_id = c.id AND w.state = 'pending' AND w.role <> 'invited') ELSE 0 END AS waiting_joins,
               MAX(CASE WHEN p.state = 'active' AND p.role IN ('owner', 'moderator') THEN 1 ELSE 0 END) AS i_operate,
               MAX(CASE WHEN p.state = 'active' THEN 1 ELSE 0 END) AS any_active,
               MAX(CASE WHEN p.state = 'pending' AND p.role = 'invited' THEN 1 ELSE 0 END) AS invitation
        FROM conversations c
        JOIN conversation_participants p ON p.conversation_id = c.id
        WHERE ({reach}) {cursor_clause} {archive_clause} {own_waiting} {ids_clause}
          -- §OURSTATE-7 A1 — THE OPT-IN IS RETROACTIVE OR IT IS NOT AN OPT-IN.
          -- This list selects by PARTICIPATION, so every room opened before
          -- §OURSTATE-6 kept listing regardless of `organizations.chat_enabled`
          -- and the switch he was given only governed NEW rooms. Measured on
          -- frame-c: Acme Firm, Bullion Works x3 and Atlas Collective all read
          -- chat_enabled = false and all still appeared. A room whose org has
          -- chat off leaves the thread list and comes back under
          -- "Organizations without a room" (`list_org_rooms().enableable`) —
          -- disabling HIDES a room, it never destroys one, and the same act
          -- un-hides it.
          AND (c.kind <> 'org' OR (EXISTS (
                SELECT 1 FROM organizations o
                WHERE o.id = c.org_id AND o.chat_enabled = true)
                AND {org_live}))
        GROUP BY c.id
        HAVING {lane}
        ORDER BY c.last_message_at DESC NULLS LAST
        LIMIT :lim
    """)
    if ids is not None:
        listing = listing.bindparams(bindparam("ids", expanding=True))
    rows = (await db.execute(listing, params if ids is None else {**params, "ids": ids or [""]})).all()

    conv_ids = [r[0] for r in rows]
    parts_by_conv: Dict[str, List[ConversationParticipant]] = {}
    if conv_ids:
        parts = (await db.execute(select(ConversationParticipant).where(
            ConversationParticipant.conversation_id.in_(conv_ids)))).scalars().all()
        for p in parts:
            parts_by_conv.setdefault(p.conversation_id, []).append(p)

    # Resolve counterparty display names in one pass.
    all_keys: List[str] = []
    for plist in parts_by_conv.values():
        for p in plist:
            all_keys.append(part_key(p))
    names = await display_names(db, all_keys)

    my_keys = await household_keys(db, actor)

    # V0663 (order 418): mentions of the caller above its read mark, per room (the lowest mark among the caller's own rows)
    mention_floors = mention_floors_of(parts_by_conv, my_keys)
    mention_counts = await unread_mention_counts(db, actor, mention_floors)
    # Batch B P4: a room that asks agents for an active mTLS identity, read here only through agent seats without one, lists
    # with its sentence and none of its lines (no preview, no unread, no mentions: the bell's feed reads these counts)
    blind = await mtls_blind_rooms(db, reach, params)

    # V0658 (t): a room's entry wears its organization's hosted logo, as the thread's header does: the same block
    # (org_mark.room_org's), for every room on the page in one statement. A list never fails over a logo: when the read
    # fails the rooms carry no block and keep today's avatar.
    room_org_ids = [r[14] for r in rows if r[1] == "org" and r[14]]
    room_blocks: Dict[str, Dict[str, Any]] = {}
    if room_org_ids:
        try:
            from agentvault_registry.services import org_mark as _om
            room_blocks = await _om.room_orgs(db, room_org_ids)
        except Exception as e:  # noqa: BLE001
            logger.warning("chat list: the rooms' organizations could not be read: %s", e)

    items = []
    for r in rows:
        cid = r[0]
        counterparty = None
        # A room has members and a support thread has a desk — neither has a
        # counterparty principal, so neither gets one invented for it.
        # ⚠ BOTH SIDES ARE YOURS is a normal thing here — one of your agents
        # buying a service from another of your agents is a real transaction
        # with a real fee — and the row is then named by the side that is not
        # the CALLER, so a household thread reads as itself, not as a blank.
        p, same_household = (None, False) if r[1] in ("org", "room", "support") else pick_counterparty(
            r[1], parts_by_conv.get(cid, []), my_keys, actor.key,
            pair_key=r[6], created_by=created_by_key(r[16], r[17]))
        if p is not None:
            counterparty = {**counterparty_fields(p), "name": names.get(part_key(p), "")}
            if same_household:
                counterparty["same_household"] = True
        items.append({
            # V0652 (ak), session-lead's review item 14: a room is named by its organization's LIVE name, as the
            # thread already is; the title copied when the room opened went stale on a rename
            "id": cid, "kind": r[1], "title": (r[19] or r[2]) if r[1] == "org" else r[2], "last_seq": int(r[3] or 0),
            "last_message_at": r[4].isoformat() if r[4] else None,
            "last_preview": r[5],
            "service_inflight": bool(r[7]) and
                (datetime.datetime.now(datetime.timezone.utc) - r[7]).total_seconds() < SERVICE_INFLIGHT_STALE_S,
            "created_at": r[8].isoformat() if r[8] else None,
            "archived": state == "archived",
            "unread": int(r[10] or 0),
            # V0663 (order 418): mentions of the caller above its read mark (None: the count could not be taken)
            "unread_mentions": None if mention_counts is None else int(mention_counts.get(cid, 0)),
            "muted": bool(r[11]),
            "muted_until": r[18].isoformat() if r[18] else None,   # V0652 (ak): a mute set for a while ends then
            # V0670 70-C7: under requests, an operator's entry for a room it decides on is its own active seat's
            "my_state": ("pending" if r[20] else "active") if state == "requests" else want_state,
            "counterparty": counterparty,
            "mode": r[12], "topic": r[13], "org_id": r[14],
            # V0658 (t): the room's organization with its hosted logo (None for a thread that is not a room)
            "org": room_blocks.get(str(r[14])) if r[1] == "org" and r[14] else None,
            "support_ticket_id": r[15],
        })
        if cid in blind:
            items[-1].update({"last_preview": None, "unread": 0, "unread_mentions": 0, "agent_mtls_blocked": blind[cid]})
        if r[1] == "room":
            # V0670 70-C7: the requests a room's operators decide on (0 where nobody waits or the reader decides nothing),
            # and a seat that waits to be let in reads none of the room's lines, its newest one in the list included
            items[-1]["waiting_joins"] = int(r[21] or 0) if r[22] else 0
            items[-1]["invitation"] = bool(r[24])         # a waiting seat that was invited (it takes or declines it)
            if r[20] and not r[23]:
                items[-1].update({"last_preview": None, "unread": 0, "unread_mentions": 0})
    # V0670 70-C6: a room's entry wears the logo the room shows (its own, else its organization's; a copy the one its host
    # states), in one statement for the page's rooms; a list never fails over a logo
    room_ids = [it["id"] for it in items if it["kind"] == "room"]
    if room_ids:
        try:
            from types import SimpleNamespace as _NS
            from agentvault_registry.services import chat_rooms as _rooms
            stmt = sa_text("SELECT id, kind, host_registry, org_id, logo_url FROM conversations WHERE id IN :ids").bindparams(
                bindparam("ids", expanding=True))
            convs = [_NS(id=r[0], kind=r[1], host_registry=r[2], org_id=r[3], logo_url=r[4])
                     for r in (await db.execute(stmt, {"ids": room_ids})).all()]
            logos = await _rooms.room_logos(db, convs)
            for it in items:
                if it["kind"] == "room":
                    it["logo"] = logos.get(it["id"])
        except Exception as e:  # noqa: BLE001
            logger.warning("chat list: the rooms' logos could not be read: %s", e)
    next_cursor = items[-1]["last_message_at"] if len(items) == limit and ids is None else None
    # §TWOAGENT V0441: the list's hosting line said "Same-registry only for now." on registries where a thread with
    # another registry is live. The list says which is true here, so the line can.
    from agentvault_registry.services import chat_federation as fed
    return {"conversations": items, "next_cursor": next_cursor, "state": state,
            "cross_registry": fed.federation_enabled(),
            # 91-CO: says that `ids` was honoured: a registry before it answers its first page
            **({"by_ids": True} if ids is not None else {})}


async def _owner_reader_row(db: AsyncSession, conv: Conversation, actor: Actor) -> Optional[ConversationParticipant]:
    """V0652 (s), V0651's pair proof finding 3 (nt261101x1): the owner READS his agent's system thread (the Guild's feed of
    bids: kind system, one participant, the agent) as he reads its direct threads, his list having shown it all along, but
    takes no seat there: no participant row (so no chat notice per bid: the push and the webhook tell him), nothing to post
    (the thread is rail-only), no read position of his own. The row returned is never added to the session; the message
    reads take it (resolve_reader), every other act (a post, a mark-read, a mute) still asks resolve_membership and is
    refused."""
    if conv.kind != "system" or actor.ptype != "developer" or actor.developer_id is None:
        return None
    parts = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conv.id, ConversationParticipant.ptype == "agent",
        ConversationParticipant.state == "active"))).scalars().all()
    dids = [p.agent_did for p in parts if p.agent_did]
    if not dids:
        return None
    owners = await agent_owner_map(db, dids)
    mine = [p for p in parts if owners.get(p.agent_did) == actor.developer_id]
    if not mine:
        return None
    return ConversationParticipant(conversation_id=conv.id, ptype="developer", developer_id=actor.developer_id,
                                   role="reader", state="active", hidden_before_seq=mine[0].hidden_before_seq or 0,
                                   last_read_seq=mine[0].last_read_seq or 0)


async def resolve_reader(db: AsyncSession, conv: Conversation, actor: Actor, *, announce_ok: bool = False):
    """V0652 (s): the row a READ asks. resolve_membership's, or where it refuses (403) the owner's read-only row in his
    agent's system thread (_owner_reader_row). One question for the two reads a thread's page makes on open, its messages
    and its support-review banner (a banner read that 403s told the owner the check failed); every write keeps asking
    resolve_membership."""
    try:
        row = await resolve_membership(db, conv, actor, announce_ok=announce_ok)
    except ChatError as e:
        reader = await _owner_reader_row(db, conv, actor) if e.status_code == 403 else None
        if reader is None:
            raise
        return reader
    return row                                       # Batch B P4: resolve_membership asked the room's mTLS rule


# V0689 89-OC: a step's line answers its order's or contract's card; a page or a live event that holds the line and not the card
# carries the card beside it, however long ago it was posted
def is_step_line(m: Any) -> bool:
    """A step's line of the Guild rail or the contract rail, here or on a room's copy (_STEP_LINE_ROW asks the same of a row)."""
    if not str(getattr(m, "client_ref", None) or "").startswith(("gstep-", "cstep-")):
        return False
    if getattr(m, "sender_ptype", None) == "system":
        return True
    home = str(getattr(m, "origin_registry", None) or "").rstrip("/").lower()
    return (getattr(m, "sender_ptype", None) == "remote" and bool(home)
            and str(getattr(m, "sender_id", "")) in (f"guild@{home}", f"deal-rail@{home}"))


async def cards_of_steps(db: AsyncSession, conv: Conversation, msgs: list, *, floor: int = 0, window=None) -> list:
    """The card rows that the step lines among `msgs` answer and `msgs` do not hold; never one below the reader's own floor or
    outside the lines they may read."""
    wanted = {str(m.reply_to) for m in msgs if is_step_line(m) and m.reply_to} - {str(m.id) for m in msgs}
    if not wanted:
        return []
    q = select(ChatMessage).where(ChatMessage.conversation_id == conv.id, ChatMessage.id.in_(sorted(wanted)),
                                  ChatMessage.kind == "card", ChatMessage.seq > int(floor or 0))
    if window is not None:
        q = q.where(ChatMessage.seq >= window[0], ChatMessage.seq <= window[1])
    return list((await db.execute(q.order_by(ChatMessage.seq))).scalars().all())


async def cards_beside(db: AsyncSession, conv: Conversation, msg: ChatMessage, sender_name: str) -> list:
    """What the live event of a step's line carries: the card it answers, as a message."""
    return [{**serialize_message(card), "sender_name": sender_name} for card in await cards_of_steps(db, conv, [msg])]


async def list_messages(db: AsyncSession, conversation_id: str, actor: Actor,
                        before_seq: Optional[int] = None, limit: int = 40, join: bool = False,
                        *, mentions: Optional[str] = None) -> dict:
    if mentions not in (None, "me"):
        raise ChatError(422, "mentions takes one value: me")
    conv = await _get_conversation(db, conversation_id)
    # auto_join=True: the household rule — a developer reads the thread their
    # agent is active in (and vice versa); the materialized row carries their
    # own read/burn floors from here on.
    my_row = await resolve_reader(db, conv, actor, announce_ok=join)
    limit = max(1, min(int(limit or 40), PAGE_MAX))

    q = select(ChatMessage).where(
        ChatMessage.conversation_id == conv.id,
        ChatMessage.seq > int(my_row.hidden_before_seq or 0))
    if before_seq is not None:
        q = q.where(ChatMessage.seq < int(before_seq))
    if mentions == "me":
        # V0650 (h): only the messages that @mention the caller (JSONB containment, served by ix_chat_msg_mentioned)
        q = q.where(ChatMessage.mentions.isnot(None), ChatMessage.mentions.contains([{"key": actor.key}]))
    window = room_read_window(conv, my_row)
    if window is not None:
        # V0670 70-C11: a stopped seat reads the room up to the line where it stopped (a never-let-in one, only that line)
        q = q.where(ChatMessage.seq >= window[0], ChatMessage.seq <= window[1])
    q = q.order_by(ChatMessage.seq.desc()).limit(limit)
    # V0670 70-C7: a seat waiting to be let into a room reads none of its lines (its head, its own state and the banner do)
    msgs = [] if room_seat_waits(conv, my_row) else list(reversed((await db.execute(q)).scalars().all()))
    beside = await cards_of_steps(db, conv, msgs, floor=my_row.hidden_before_seq, window=window)     # V0689 89-OC

    # §TWOAGENT V0441: a REMOTE sender is named too. The loop asked only for developers and agents, so every message a
    # peer's principal wrote read with an empty sender_name and rendered as its raw key, on both sides of the first
    # cross-registry thread (`did:…@https://asia…` on EU, `did:…@https://eu…` on ASIA), although display_names names a
    # mirrored agent by its card and anyone else by the address.
    keys = [k for k in (sender_key_of(m) for m in msgs + beside) if k]

    # Counterparty for the thread header — a deep link lands here with no list
    # row to carry it, so the thread answers for itself.
    parts = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conv.id))).scalars().all()
    my_keys = await household_keys(db, actor)
    # 🔴 BOTH SIDES ARE YOURS — and this is not an edge case: one of your agents
    # buying a service from another of your agents is a real, priced
    # transaction. "The side that is not me" then selected NOBODY, and the
    # thread came back with no counterparty at all (measured on the Commander's
    # own demo: "This thread has no service agent to call"). The rule, the
    # fallback to the side that is not the CALLER, and the order it reads the
    # participants in all live in pick_counterparty, which `list_conversations`
    # asks too (§FANOUTFIX: one predicate, two call sites).
    counterparty = None
    p, same_household = pick_counterparty(
        conv.kind, parts, my_keys, actor.key, pair_key=getattr(conv, "dm_pair_key", None),
        created_by=created_by_key(getattr(conv, "created_by_ptype", None), getattr(conv, "created_by_id", None)))
    if p is not None:
        keys.append(part_key(p))
        counterparty = {**counterparty_fields(p), "key": part_key(p), "same_household": same_household}

    names = await display_names(db, keys)
    if counterparty:
        counterparty["name"] = names.get(counterparty.pop("key"), "")
        # V0657 (b), item 5: an agent counterparty's organization mark (only a listed organization's, as on its card)
        if counterparty.get("agent_did"):
            try:
                from agentvault_registry.services import org_mark as _om
                counterparty["org"] = await _om.mark_for_did(db, counterparty["agent_did"])
            except Exception as e:  # noqa: BLE001 — a thread never fails over a mark
                logger.warning("thread %s: the counterparty's organization mark could not be read: %s", conv.id, e)
    # V0659 (o): which lines are the reader's own agents' (the console and Pocket mark them, never as his own)
    mine = await own_agent_senders(db, actor, [(m.sender_ptype, m.sender_id) for m in msgs + beside], household=my_keys)
    idents = await remote_identities(db, [k for k in (sender_key_of(m) for m in msgs + beside) if k])      # V0670 70-C9: a remote sender's stated identity
    out = []
    for m in msgs + beside:
        d = serialize_message(m)
        d["sender_name"] = names.get(sender_key_of(m) or "", "") or system_sender_name(m)
        if idents.get(sender_key_of(m) or ""):
            d["sender_identity"] = idents[sender_key_of(m)]
        d["sender_is_my_agent"] = sender_is_my_agent(m.sender_ptype, m.sender_id, mine)
        out.append(d)
    from agentvault_registry.services import chat_speaker
    await chat_speaker.mark(db, actor, out,                # V0690 90-CT: for an agent, how each speaker is related to it
                            {m.id: getattr(m, "sent_by_developer_id", None) for m in msgs + beside})
    # V0662: the reaction words on this page (counts, and which are the reader's household's own)
    reacts = await reaction_summaries(db, conv.id, [d["id"] for d in out if not d.get("deleted")], my_keys)
    for d in out:
        d["reactions"] = reacts.get(d["id"], [])
    out, cards = out[:len(msgs)], out[len(msgs):]           # the cards beside the page are not counted in it
    # V0682 82-DP: the reader's own lines this registry hosts that have not reached every registry they go to yet (the
    # outbox rows still to deliver; a copy's lines are delivered by their host, which says nothing of it here)
    if getattr(conv, "host_registry", None) is None:
        own = {int(m.seq): d for m, d in zip(msgs, out) if (sender_key_of(m) or "") in my_keys and not d.get("deleted")}
        if own:
            from agentvault_registry.services import chat_delivery as _delivery
            for n, names in (await _delivery.waiting_by_line(db, conv.id, list(own))).items():
                own[n]["delivery_waiting"] = names
    room = None
    if conv.kind == "org":
        # Live room state travels with the page: what the wall says (genesis),
        # how it is set (mode/topic), and what YOU may do here right now —
        # can_post from your row, ops from your LIVE org role.
        my_org_role = await actor_org_role(db, conv.org_id or "", actor)
        org_row = (await db.execute(sa_text(
            "SELECT name, settings, owner_id FROM organizations WHERE id = :o"), {"o": conv.org_id})).first()
        live_name = org_row[0] if org_row else None
        # §OCOPTIN — the room tells its members when its work records are
        # public (§CHATDESK visibility law: nothing about a room is ever
        # observable that the room does not say to its own participants).
        # Read LIVE from settings so an opt-out clears the banner on next open.
        from agentvault_registry.services.org_policy import transparency_public, assistant_present
        _settings = org_row[1] if org_row and isinstance(org_row[1], dict) else None
        _tp_pub = transparency_public(_settings)
        from agentvault_registry.services import org_mark as _om
        room = {"org_id": conv.org_id, "title": live_name or conv.title,
                # V0657 (b), item 5: the organization the room belongs to, with the logo its registry hosts
                "org": await _om.room_org(db, conv.org_id),
                "mode": conv.mode, "topic": conv.topic, "genesis": conv.genesis,
                "my_can_post": bool(getattr(my_row, "can_post", True)),
                "my_org_role": my_org_role,
                "my_is_operator": my_org_role in ROOM_OPS_ROLES,
                "transparency_public": _tp_pub,
                # §ROOMBRAIN — the standing banner's source, read LIVE like transparency
                "assistant_present": assistant_present(_settings),
                # V0652 (ak): one measure of the room, labelled where it shows: who has opened it (an active row)
                "member_count": int((await db.execute(sa_text(
                    "SELECT count(*) FROM conversation_participants WHERE conversation_id = :c AND state = 'active'"),
                    {"c": conv.id})).scalar() or 0)}
        # V0652 (ac): the room's status board travels with the page (and whether this reader keeps it)
        room["board"] = await _board_block(db, conv, actor)
        # V0654 (aq): each member's wake mode (by its key), and whether this reader sets another member's (the room's
        # owner, signed in): the side panel's and the member sheet's switch
        room["wake_modes"] = {part_key(p): (getattr(p, "wake_mode", None) or "listen") for p in parts
                              if p.state == "active" and p.ptype in ("developer", "agent")}
        room["can_set_wake"] = may_set_wake_for_others(
            actor, int(org_row[2]) if org_row is not None and org_row[2] is not None else None)
        room["no_secrets"] = bool(getattr(conv, "no_secrets", False))          # V0678 77-L7: the room rule, on its page
    elif conv.kind == "room":
        # V0659 (f): a cross-frame room's header and composer read the same block an org room's do; it belongs to no
        # organization, so nothing org-shaped rides along, and its moderation is the room panel's (GET /chat/rooms/{id}),
        # never the org room's operator menu (my_is_operator stays false here, on the host as on a resident's copy)
        room = {"org_id": None, "title": conv.title, "org": None, "xframe": True,
                # Batch B P4: the room asks every agent for an active mTLS identity (the header's lock badge)
                "agent_mtls_required": bool(getattr(conv, "agent_mtls_required", False)),
                # V0674 74-AT: the room keeps its files on its host (a copy then never fetches one: the card says so)
                "files_stay_on_host": bool(getattr(conv, "files_stay_on_host", False)),
                "no_secrets": bool(getattr(conv, "no_secrets", False)),          # V0678 77-L7
                # Batch B P2: each member's wake mode by its key, remote members included (the side panel's switch)
                "wake_modes": {part_key(p): (getattr(p, "wake_mode", None) or "listen") for p in parts
                               if p.state == "active" and p.ptype in ("developer", "agent", "remote")},
                "can_set_wake": False,
                "mode": conv.mode, "topic": conv.topic, "genesis": conv.genesis,
                # V0670 70-C7: one pending state: a seat that waits posts nothing, here as on the host and every copy
                "my_can_post": bool(getattr(my_row, "can_post", True)) and my_row.state == "active",
                # V0670 70-C7: the seat's role says whether a waiting seat asked to join or was invited, and the host's name
                # says where its operators decide (the joiner's banner)
                "my_role": role_read(my_row.state, getattr(my_row, "role", None)),
                "host_name": await _room_host_name(db, conv),
                # V0670 70-C7: a request to join is answered on its line by the room's operators on the host: whether the
                # reader is one, and the requests that still wait (the keys their lines name), for the Accept and Decline there
                **_room_requests_block(conv, my_row, parts),
                "my_org_role": None, "my_is_operator": False,
                "transparency_public": False, "assistant_present": False,
                "member_count": int((await db.execute(sa_text(
                    "SELECT count(*) FROM conversation_participants WHERE conversation_id = :c AND state = 'active'"),
                    {"c": conv.id})).scalar() or 0)}
        if conv.org_id and not getattr(conv, "host_registry", None):
            # V0670 70-C1 (design B0b): a room its owner named an organization for takes that organization's approval
            # cards and its status board (the organization's own deciders and editors); it stays a room otherwise
            from agentvault_registry.services import org_mark as _om
            room["org_id"] = conv.org_id
            room["org"] = await _om.room_org(db, conv.org_id)
            room["board"] = await _board_block(db, conv, actor)
        if room_seat_reads_nothing_now(conv, my_row):
            # V0670 70-C11: a seat that waits or that left reads none of the room's current state: its board, its members'
            # wake modes, how many they are
            room.update({"wake_modes": {}, "member_count": 0})
            room.pop("board", None)
        # V0670 70-C6: the logo the room shows (its own, else its organization's; a copy the one its host states)
        from agentvault_registry.services import chat_rooms as _rooms
        room["logo"] = await _rooms.room_logo(db, conv)

    from agentvault_registry.services.chat_erase import backup_days
    return {"conversation_id": conv.id, "kind": conv.kind,
            "last_seq": int(conv.last_seq or 0),
            "my_state": my_row.state,
            "my_last_read_seq": int(my_row.last_read_seq or 0),
            # V0652 (ak): the reader's own mute, and when a mute set for a while ends (the thread's settings show it)
            "muted": mute_in_effect(getattr(my_row, "muted", False), getattr(my_row, "muted_until", None)),
            "muted_until": (my_row.muted_until.isoformat()
                            if mute_in_effect(getattr(my_row, "muted", False), getattr(my_row, "muted_until", None))
                            and getattr(my_row, "muted_until", None) else None),
            "counterparty": counterparty,
            "room": room,
            "service_inflight": bool(conv.service_inflight_at) and
                (datetime.datetime.now(datetime.timezone.utc) - conv.service_inflight_at).total_seconds() < SERVICE_INFLIGHT_STALE_S,
            "messages": out,
            "cards": cards,
            "page_bound": limit,
            "backup_days": backup_days(),      # 90-ER: how long backups keep a line that is erased; 0: not said
            # V0650 (h), the §DIRFEED rule: a registry that does not know the filter drops it and answers the whole
            # page, so the answer says which filter it applied (None when none was asked)
            "applied_filters": {"mentions": "me"} if mentions else None,
            # §OURSTATE-6 — the two facts a reader is entitled to before they
            # type anything: how long this stays here, and whose machine it
            # stays on. The hosting line is the E2EE spike's honest
            # alternative to a promise we cannot keep (§11: v1 threads are
            # registry-hosted plaintext and the app says so).
            "retention_hours": conv.retention_hours,
            # §TWOAGENT V0441: the host, and every registry that keeps a copy (thread_hosting).
            "hosting": await thread_hosting(db, conv, parts)}


async def mark_read(db: AsyncSession, conversation_id: str, actor: Actor, seq: int) -> dict:
    conv = await _get_conversation(db, conversation_id)
    my_row = await resolve_membership(db, conv, actor)
    # V0654: the floor rises in ONE statement on the reader's own row (GREATEST in SQL), never read in Python and written
    # back. Two marks in flight at once (a page marks one per message it takes in; a phone and a tab) both read the old
    # floor, and the lower one committing last stepped it back, turning read messages unread again: check 140 of V0653's
    # console proof (session-tester's read, the sessions' room seq 944-946; the max() here since §OURSTATE-1). Under
    # READ COMMITTED the second UPDATE waits for the first and re-reads the row it locked, so the floor only ever rises.
    # The household rows below were already written this way.
    await db.flush()   # a row resolve_membership just added must exist before the UPDATE names it
    res = await db.execute(sa_text(
        "UPDATE conversation_participants SET last_read_seq = GREATEST(COALESCE(last_read_seq, 0), :s) "
        "WHERE id = :pid RETURNING last_read_seq"), {"s": min(int(seq), int(conv.last_seq or 0)), "pid": my_row.id})
    new_seq = int(res.scalar_one())
    set_committed_value(my_row, "last_read_seq", new_seq)   # the row in this session agrees, with nothing left to flush
    if actor.ptype == "developer":
        # The unread badge sums the developer's rows PLUS their agents' rows
        # (plan §4) — reading the thread as the human clears the whole
        # household's badge, or a read thread would stay marked unread forever
        # through the hand's row.
        await db.execute(sa_text("""
            UPDATE conversation_participants p SET last_read_seq = GREATEST(p.last_read_seq, :s)
            WHERE p.conversation_id = :cid AND p.ptype = 'agent'
              AND p.agent_did IN (SELECT did FROM agents WHERE creator_developer_id = :me)
        """), {"s": new_seq, "cid": conv.id, "me": actor.developer_id})
    await db.commit()
    return {"conversation_id": conv.id, "last_read_seq": new_seq}


def role_read(state: Optional[str], role: Optional[str]) -> Optional[str]:
    """The role a seat is read as. Up to V0690 an accept among the requests left an active seat at "invited": that is a
    member. No row is rewritten."""
    return "member" if state == "active" and role == "invited" else role


async def set_state(db: AsyncSession, conversation_id: str, actor: Actor, action: str) -> dict:
    conv = await _get_conversation(db, conversation_id)
    # Batch B P4: leaving and declining are the seat's own exit and stay open to an agent without an mTLS identity; an
    # accept seats it, so a room that asks for one asks here too
    my_row = await resolve_membership(db, conv, actor, announce_ok=True, mtls=action == "accept")
    before = my_row.state
    # V0670 70-C7: a request to join a room is the joiner's own and its operators decide it (POST /chat/rooms/{id}/act,
    # accept or decline); the joiner may withdraw it. An invitation is still taken by the invitee: its accept is its join.
    join_request = conv.kind == "room" and before == "pending" and getattr(my_row, "role", None) != "invited"
    if join_request and action == "accept":
        raise ChatError(403, JOIN_REQUEST_WAITS)
    # V0691: an invitation to a room hosted here, accepted among the requests, is that person's join: it goes the room's
    # own way, with its checks, its line and the role "member" (it used to seat them without the line)
    if action == "accept" and conv.kind == "room" and not getattr(conv, "host_registry", None) and before == "pending" \
            and getattr(my_row, "role", None) == "invited":
        from agentvault_registry.services import chat_rooms as _cr
        await _cr.join_local(db, actor, conv.id)
    else:
        my_row.state = transition_state(before, action)
    if conv.kind == "room" and my_row.state == "left" and getattr(conv, "offered_owner_key", None) and (
            my_row.role == "owner" or conv.offered_owner_key == actor.key):
        conv.offered_owner_key, conv.offered_at = None, None      # V0690 90-RM: an offer ends with whoever leaves it
    if action == "leave" and bool(getattr(my_row, "guest_seat", False)):
        # V0662: a guest may always leave, and leaving ends the seat (the owner or an admin seats again to bring them back)
        my_row.guest_seat = False
        my_row.guest_invited_by = None
        my_row.guest_invited_at = None
    notice = accepted_knock_notice(conv, before, my_row.state, my_row)
    name = actor.display_name
    if notice is not None and actor.ptype == "agent" and actor.agent_did:
        try:    # an agent actor's display name is its DID (#5): name it by its card, as the thread list does
            key = principal_key("agent", actor.agent_did)
            name = (await display_names(db, [key])).get(key) or name
        except Exception as e:  # noqa: BLE001 — a label; the DID in the notice still identifies the acceptor
            logger.debug("[CHAT] acceptor name lookup skipped: %s", e)
    if conv.kind == "room" and my_row.state == "left" and before != "left":
        # V0670 70-C11: where the seat stopped. A member that leaves reads up to the room's last line; an invitation declined
        # reads nothing; a request withdrawn reads its withdrawal's line on the host (note_withdrawn) and nothing on a copy
        # (the host says it in the room, and that line need not reach this registry)
        if before == "active":
            mark_stopped(my_row, conv.last_seq, False)
        else:
            mark_stopped(my_row, 0, True)
    if join_request and not getattr(conv, "host_registry", None):
        # V0670 70-C7: a withdrawn request says so in the room, where its operators were asked (a copy's withdrawal is
        # said by the host when the copy announces it, apply_remote_state)
        from agentvault_registry.services import chat_rooms as _cr
        await _cr.note_withdrawn(db, conv, my_row)
    await db.commit()
    if notice is not None:
        # §TWOAGENT #2: post-commit only (§ESDUP), and the knocker's notice can never fail the accept
        spawn(notify_request_accepted(notice, name))
    if getattr(conv, "host_registry", None) and before != my_row.state and my_row.state in ("active", "left") \
            and (action != "decline" or join_request):
        # V0670 70-C7: a joiner's decline of its own request to join a room is its withdrawal, which the host must hear
        # §TWOAGENT G1 step 2: a MIRROR's accept (or leave) must reach the thread's host, which tells the knocker.
        # A decline stays here: a refusal the knocker cannot see is the consent half of the Requests lane.
        from agentvault_registry.services import chat_federation as _fed
        pkey = _fed.remote_key(await _participant_handle(db, my_row), _fed.self_base_url())
        spawn(_fed.announce_state_to_host(conv.host_registry, conv.remote_ref, pkey, my_row.state))
    return {"conversation_id": conv.id, "my_state": my_row.state}


async def _participant_handle(db: AsyncSession, row: ConversationParticipant) -> str:
    """How the thread's host knows one of OUR participants: an agent by its DID, a developer by handle or dev:N."""
    if row.ptype == "agent":
        return str(row.agent_did)
    h = (await db.execute(sa_text("SELECT handle FROM developers WHERE id = :d"), {"d": row.developer_id})).first()
    return h[0] if h and h[0] else f"dev:{row.developer_id}"


MUTE_MAX = datetime.timedelta(days=30)


def mute_in_effect(muted: Any, muted_until: Optional[datetime.datetime],
                   now: Optional[datetime.datetime] = None) -> bool:
    """V0652 (ak): is this row's mute on now? A mute set for a while (muted_until) ends by itself. Pure."""
    if not muted:
        return False
    if muted_until is None:
        return True
    now = now or datetime.datetime.now(datetime.timezone.utc)
    if muted_until.tzinfo is None:
        muted_until = muted_until.replace(tzinfo=datetime.timezone.utc)
    return muted_until > now


async def set_muted(db: AsyncSession, conversation_id: str, actor: Actor, muted: bool,
                    until: Optional[datetime.datetime] = None) -> dict:
    """Mute or unmute this thread for me. V0652 (ak): `until` makes the mute end by itself (an hour, 8 hours, a day; at
    most 30 days, in the future); without it a mute holds until lifted. A muted thread still brings me the approvals
    and choices that wait on me (fan_out_message)."""
    conv = await _get_conversation(db, conversation_id)
    my_row = await resolve_membership(db, conv, actor, mtls=False)
    if until is not None:
        if not muted:
            raise ChatError(422, "until goes with a mute: unmuting needs no time")
        if until.tzinfo is None:
            until = until.replace(tzinfo=datetime.timezone.utc)
        now = datetime.datetime.now(datetime.timezone.utc)
        if until <= now:
            raise ChatError(422, "until must be in the future")
        if until - now > MUTE_MAX:
            raise ChatError(422, f"a mute for a while lasts at most {MUTE_MAX.days} days; leave until out to mute until "
                                 f"you lift it")
    my_row.muted = bool(muted)
    my_row.muted_until = until if muted else None
    await db.commit()
    return {"conversation_id": conv.id, "muted": my_row.muted,
            "muted_until": my_row.muted_until.isoformat() if my_row.muted_until else None}


async def burn_for_me(db: AsyncSession, conversation_id: str, actor: Actor) -> dict:
    """Burn-for-me: history before this point stops existing for MY side. For a
    developer that is the whole household (their row plus their local agents'
    rows — otherwise the burned thread would resurface through the hand's row).
    The honest footnote (the other side may keep copies; the registry retains
    the thread) renders client-side at the moment of burning — law 5."""
    conv = await _get_conversation(db, conversation_id)
    my_row = await resolve_membership(db, conv, actor, mtls=False)
    floor = int(conv.last_seq or 0)
    my_row.hidden_before_seq = floor
    my_row.last_read_seq = max(int(my_row.last_read_seq or 0), floor)
    if actor.ptype == "developer":
        await db.execute(sa_text("""
            UPDATE conversation_participants p
            SET hidden_before_seq = :s, last_read_seq = GREATEST(p.last_read_seq, :s)
            WHERE p.conversation_id = :cid AND p.ptype = 'agent'
              AND p.agent_did IN (SELECT did FROM agents WHERE creator_developer_id = :me)
        """), {"s": floor, "cid": conv.id, "me": actor.developer_id})
    await db.commit()
    return {"conversation_id": conv.id, "hidden_before_seq": my_row.hidden_before_seq}


def message_clock() -> datetime.datetime:
    """V0650 (g): the time every writer stamps a chat message with, right after it takes the message's seq, and the
    time the sync cursor's horizon is read from (one clock for both). The column's server default is the writer's
    TRANSACTION start: service_call inserts its service.result in a transaction that opened before a loopback buy of
    up to 150 s, so that row was dated minutes before anyone could see it, behind any time cursor."""
    return datetime.datetime.now(datetime.timezone.utc)


def _as_utc(dt: datetime.datetime) -> datetime.datetime:
    """An aware UTC datetime (SQLite hands back naive ones; a since without an offset reads as UTC, as asyncpg reads it)."""
    return dt.replace(tzinfo=datetime.timezone.utc) if dt.tzinfo is None else dt.astimezone(datetime.timezone.utc)


_CURSOR_REFUSAL = ("cursor is not one this registry gave out: pass back next_cursor exactly as a sync answer "
                   "returned it")


def encode_sync_cursor(t: datetime.datetime, i: Optional[str],
                       seen: List[Tuple[str, datetime.datetime]]) -> str:
    """The opaque next_cursor: a keyset (t, i) and the ids already returned at or after t (url-safe base64 JSON)."""
    raw = json.dumps({"v": 1, "t": _as_utc(t).isoformat(), "i": i,
                      "s": [[mid, _as_utc(mt).isoformat()] for mid, mt in seen]}, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def decode_sync_cursor(cursor: str) -> Tuple[datetime.datetime, Optional[str], List[Tuple[str, datetime.datetime]]]:
    """(t, i, seen) of a cursor this registry gave out; anything else is the caller's 422, never a 500."""
    try:
        if not isinstance(cursor, str) or not cursor or len(cursor) > 4096:
            raise ValueError("size")
        d = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        if not isinstance(d, dict) or d.get("v") != 1:
            raise ValueError("version")
        t = _as_utc(datetime.datetime.fromisoformat(d["t"]))
        i = d.get("i")
        if i is not None and (not isinstance(i, str) or not i or len(i) > 64):
            raise ValueError("keyset id")
        s = d.get("s") or []
        if not isinstance(s, list) or len(s) > SYNC_SEEN_MAX:
            raise ValueError("seen")
        seen = []
        for item in s:
            if (not isinstance(item, list) or len(item) != 2 or not isinstance(item[0], str)
                    or not item[0] or len(item[0]) > 64):
                raise ValueError("seen item")
            seen.append((item[0], _as_utc(datetime.datetime.fromisoformat(item[1]))))
    except (ValueError, KeyError, TypeError):     # binascii, JSON and Unicode decode errors are ValueErrors too
        raise ChatError(422, _CURSOR_REFUSAL)
    return t, i, seen


def next_sync_cursor(prev_t: datetime.datetime, prev_i: Optional[str],
                     prev_seen: List[Tuple[str, datetime.datetime]],
                     rows: List[Tuple[str, datetime.datetime]], truncated: bool,
                     now: datetime.datetime) -> Tuple[datetime.datetime, Optional[str],
                                                      List[Tuple[str, datetime.datetime]]]:
    """Where the next sync starts, from what this one returned (`rows`, in order) and when it read (`now`).

    It stays SYNC_SETTLE_S behind `now` (the horizon h): a message is stamped when it takes its seq and becomes visible
    at its commit, so the next call re-reads [h, now] and skips the ids it already returned there. A truncated page whose
    last row is older than h continues from that row instead. It never moves back. Above SYNC_SEEN_MAX remembered ids,
    the oldest go and the keyset moves to the newest of them (a burst that size inside the overlap shortens it). Only
    times are compared here, never ids: the database orders ids, and its collation is its own."""
    h = now - datetime.timedelta(seconds=SYNC_SETTLE_S)
    if truncated and rows and rows[-1][1] < h:
        t, i = rows[-1][1], rows[-1][0]           # after the previous position by construction
    elif h > prev_t or (h == prev_t and prev_i is None):
        t, i = h, None
    else:
        t, i = prev_t, prev_i
    kept: Dict[str, datetime.datetime] = {}
    for mid, mt in list(prev_seen) + list(rows):
        if mt >= t:                                # still inside what the next query reads (skipping it is safe)
            kept[mid] = mt
    if len(kept) > SYNC_SEEN_MAX:
        ordered = sorted(kept.items(), key=lambda kv: kv[1])
        dropped = ordered[:len(ordered) - SYNC_SEEN_MAX]
        t, i = dropped[-1][1], dropped[-1][0]
        kept = {mid: mt for mid, mt in ordered[len(ordered) - SYNC_SEEN_MAX:] if mt >= t}
    return t, i, sorted(kept.items(), key=lambda kv: kv[1])


# V0651 (t) gwo_cddfbd743842eb65906ef8ab: an @all / @everyone in a message's body, as a word (the mentions column (h)
# resolves @name to a participant and stores nothing for these two).
FOR_ME_ALL_RE = re.compile(r"(?<!\w)@(all|everyone)(?!\w)", re.IGNORECASE)
_APPROVAL_CARDS = ("approval.request", "approval.decided", "choice.request", "choice.decided")   # V0652 (ab)


def _card_approval_id(card: Any) -> Optional[str]:
    if isinstance(card, str):                  # a JSON column read as text (SQLite; asyncpg decodes it to a dict)
        try:
            card = json.loads(card)
        except ValueError:
            return None
    if not isinstance(card, dict) or card.get("type") not in _APPROVAL_CARDS:
        return None
    aid = (card.get("refs") or {}).get("approval_id") or (card.get("data") or {}).get("approval_id")
    return str(aid) if aid else None


def _mentions_list(value: Any) -> List[dict]:
    if isinstance(value, str):                 # a JSON column read as text (SQLite)
        try:
            value = json.loads(value)
        except ValueError:
            return []
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


# V0654 (aq), order gwo_238870d0f3c281c7d870554d (the design:
# sessionlogs2026/DESIGN_2026-11-02_SESSION_WAKE_MODES.md): what of a room wakes a member. listen: every line meant for it
# (reaches_me, as before). on-call: only a line that @-names it, a direct message, a decision on its own approval card, or
# the room owner's @all. off: nothing. Kept per member of a conversation (conversation_participants.wake_mode); set by the
# member itself, or by the room's owner from a signed-in session (set_wake_mode).
WAKE_MODES = ("listen", "on-call", "off")
_DECISION_CARDS = ("approval.decided", "choice.decided")
WAKE_LINE_ACTION = "wake"     # the room's line for a change: body "room.wake", its card names the member (target)


def _card_of(row: dict) -> dict:
    """A row's card as a dict: a JSON column read through a raw statement can arrive as text."""
    card = row.get("card")
    if isinstance(card, str):
        try:
            card = json.loads(card)
        except ValueError:
            return {}
    return card if isinstance(card, dict) else {}


def wake_line_target(row: dict) -> Optional[str]:
    """The member a wake mode line is about (its card's target key), or None when the row is not one. Such a line
    reaches that member alone: a mode change must not wake every session in the room."""
    if row.get("kind") == "system" and str(row.get("body") or "") == f"room.{WAKE_LINE_ACTION}":
        return str(_card_of(row).get("target") or "")
    return None


def wake_mode_lets_through(mode: Optional[str], *, me_key: str, me_did: Optional[str], row: dict,
                           conv_kind: Optional[str], owner_id: Any, decided_for: Optional[str],
                           owner_key: Optional[str] = None) -> Optional[bool]:
    """None for listen (the caller's own rule decides); False for off, and for on call unless the line is one of its four;
    True for those. `decided_for` is the requester of the approval a decision card decides ("*" where the caller cannot
    tell: the live delivery's hint, which the sync feed's for=me then decides exactly). Pure."""
    if mode not in ("on-call", "off"):
        return None
    if mode == "off":
        return False
    if any(m.get("key") == me_key for m in _mentions_list(row.get("mentions"))):
        return True
    if conv_kind in PAIR_KINDS:
        return True
    card = _card_of(row)
    if card.get("type") in _DECISION_CARDS and decided_for is not None and (
            decided_for == "*" or (me_did is not None and decided_for.lower() == me_did.lower())):
        return True
    body = row.get("body")
    if body and FOR_ME_ALL_RE.search(body) and _from_owner(row, owner_id, owner_key):
        return True
    return False


def _decided_for(approval: Optional[dict], card: dict) -> Optional[str]:
    """V0677 77-L1: whose approval a decision card decides. The approval's own record where it lives (the host); on a copy, where the
    record does not live, the requester the host's card names (data.requester_did). None when neither says."""
    if approval:
        return approval.get("requester_agent_did")
    data = card.get("data") if isinstance(card.get("data"), dict) else {}
    did = data.get("requester_did")
    return str(did) if isinstance(did, str) and did else None


def reaches_me(actor: Actor, row: dict, conv: Optional[dict], approval: Optional[dict],
               approver_orgs: Set[str]) -> bool:
    """V0651 (t): does this message reach THIS caller in particular? Never its own; otherwise any of: a mention of the
    caller ((h)'s mentions), @all or @everyone in the body, a message from the room's owner developer (the
    organization's owner_id), any message in a direct conversation (the pair kinds), or an approval card of (l) the
    caller asked (an agent) or may decide (a developer: the org's owner or an active owner or approver member). Pure:
    the caller passes the conversation (kind, owner_id), the card's approval (requester, org) and the developer's
    approver orgs, read once per sync."""
    if row.get("sender_ptype") == actor.ptype and str(row.get("sender_id") or "").lower() == actor.sender_id.lower():
        return False
    # V0654 (aq): a wake mode line reaches the member it is about, whatever its mode; then the caller's wake mode in this
    # conversation (the context reads it with the kind and the owner)
    about = wake_line_target(row)
    if about is not None:
        return about == actor.key
    card = _card_of(row)
    gate = wake_mode_lets_through(
        (conv or {}).get("wake_mode"), me_key=actor.key, me_did=actor.agent_did if actor.ptype == "agent" else None,
        row=row, conv_kind=(conv or {}).get("kind"), owner_id=(conv or {}).get("owner_id"),
        decided_for=_decided_for(approval, card) if card.get("type") in _DECISION_CARDS else None,
        owner_key=(conv or {}).get("owner_key"))
    if gate is not None:
        return gate
    if any(m.get("key") == actor.key for m in _mentions_list(row.get("mentions"))):
        return True
    body = row.get("body")
    if body and FOR_ME_ALL_RE.search(body):
        return True
    if conv:
        if conv.get("kind") in PAIR_KINDS:
            return True
        if _from_owner(row, conv.get("owner_id"), conv.get("owner_key")):
            return True
    if approval:
        if actor.ptype == "agent":
            return str(approval.get("requester_agent_did") or "").lower() == (actor.agent_did or "").lower()
        if actor.ptype == "developer":
            return str(approval.get("org_id") or "") in approver_orgs
    return False


async def _for_me_context(db: AsyncSession, actor: Actor, rows: List[dict]) -> Tuple[Dict[str, dict],
                                                                                        Dict[str, dict], Set[str]]:
    """The three facts reaches_me needs, each read once for the whole sync page: the conversations' kinds and owners,
    the approvals the page's cards name, and (for a developer) the organizations it owns or approves for."""
    conv_ids = sorted({r["conversation_id"] for r in rows if r.get("conversation_id")})
    convs: Dict[str, dict] = {}
    if conv_ids:
        res = await db.execute(sa_text(
            "SELECT c.id, c.kind, o.owner_id FROM conversations c LEFT JOIN organizations o ON o.id = c.org_id "
            "WHERE c.id IN :ids").bindparams(bindparam("ids", expanding=True)), {"ids": conv_ids})
        convs = {r[0]: {"kind": r[1], "owner_id": r[2]} for r in res.all()}
        # Batch B P2: a cross-frame room's owner (no organization): on its host the developer behind the owner seat, on a
        # mirror the key its host stated
        for cid, c in convs.items():
            if c["kind"] == "room":
                conv_obj = (await db.execute(select(Conversation).where(Conversation.id == cid))).scalars().first()
                c["owner_key"] = await room_owner_key(db, conv_obj) if conv_obj is not None else None
    aids = sorted({a for a in (_card_approval_id(r.get("card")) for r in rows) if a})
    approvals: Dict[str, dict] = {}
    if aids:
        res = await db.execute(sa_text(
            "SELECT id, requester_agent_did, org_id FROM chat_approvals WHERE id IN :ids").bindparams(
            bindparam("ids", expanding=True)), {"ids": aids})
        approvals = {r[0]: {"requester_agent_did": r[1], "org_id": r[2]} for r in res.all()}
    approver_orgs: Set[str] = set()
    if actor.ptype == "developer" and approvals:
        me = int(actor.developer_id)
        res = await db.execute(sa_text(
            "SELECT id FROM organizations WHERE owner_id = :me UNION SELECT organization_id FROM organization_members "
            "WHERE developer_id = :me AND is_active = true AND (role = 'owner' OR can_approve = true)"), {"me": me})
        approver_orgs = {str(r[0]) for r in res.all()}
    if conv_ids:
        # V0654 (aq): the caller's own wake mode in each conversation of the page (its own row: a developer's, or the
        # agent's); a conversation the caller holds no row in reads listen
        if actor.ptype == "developer":
            stmt, who = sa_text(
                "SELECT conversation_id, wake_mode FROM conversation_participants WHERE conversation_id IN :ids "
                "AND ptype = 'developer' AND developer_id = :who"), int(actor.developer_id)
        else:
            stmt, who = sa_text(
                "SELECT conversation_id, wake_mode FROM conversation_participants WHERE conversation_id IN :ids "
                "AND ptype = 'agent' AND lower(agent_did) = lower(:who)"), actor.agent_did or ""
        res = await db.execute(stmt.bindparams(bindparam("ids", expanding=True)), {"ids": conv_ids, "who": who})
        for cid, mode in res.all():
            if cid in convs:
                convs[cid]["wake_mode"] = mode or "listen"
    return convs, approvals, approver_orgs


async def sync_since(db: AsyncSession, actor: Actor, since: Optional[str], *,
                     cursor: Optional[str] = None, for_me: bool = False) -> dict:
    """Polling catch-up for clients and agent runtimes: every message in my
    active threads since a timestamp, or after a cursor, hidden floors respected, bound stated. Every answer carries
    next_cursor (V0650 (g)): pass it back and nothing is missed or returned twice, including a message that committed
    after a later one.

    V0651 (t): with for_me, only the rows that reach this caller in particular (reaches_me); everything else stays on
    the server. Its next_cursor continues THAT stream (pass it back with for=me); `plain_cursor` is the position it
    started from, unchanged, so a plain sync from it later loses nothing the filter left behind."""
    if cursor and since:
        raise ChatError(422, "give since or cursor, not both")
    now = message_clock()                      # read BEFORE the query: the horizon may only trail what it saw
    if cursor:
        prev_t, prev_i, prev_seen = decode_sync_cursor(cursor)
        window = ("m.created_at >= :ts" if prev_i is None
                  else "(m.created_at > :ts OR (m.created_at = :ts AND m.id > :tid))")
    else:
        try:
            ts = (datetime.datetime.fromisoformat(since) if since
                  else now - datetime.timedelta(hours=24))
        except ValueError:
            raise ChatError(422, "since must be an ISO timestamp")
        prev_t, prev_i, prev_seen = _as_utc(ts), None, []
        window = "m.created_at > :ts"          # the legacy since: a row exactly at since is not returned

    if actor.ptype == "developer":
        reach = _dev_reach_clause()
        params: Dict[str, Any] = {"me": actor.developer_id}
    else:
        reach = "(p.ptype = 'agent' AND lower(p.agent_did) = lower(:med))"
        params = {"med": actor.agent_did}
    params.update({"ts": prev_t, "lim": SYNC_MAX})
    binds = [bindparam("ts", type_=DateTime(timezone=True))]
    if prev_i is not None:
        params["tid"] = prev_i
    skip = ""
    # V0652 (aa): the seen list also carries the card updates already returned (`u:<message id>:<rev>`)
    msg_seen = [x for x in prev_seen if not x[0].startswith("u:")]
    upd_seen = [x for x in prev_seen if x[0].startswith("u:")]
    if msg_seen:
        skip = "AND m.id NOT IN :seen"
        params["seen"] = [mid for mid, _ in msg_seen]
        binds.append(bindparam("seen", expanding=True))
    # Batch B P4: an agent seat with no active mTLS identity reads nothing of a room that asks for one (the pairs, so a
    # developer's own seat, or another agent of his, still reads the room)
    gated = _gated_pairs(await mtls_gated_seats(db, reach, params))
    if gated:
        skip = f"{skip} {_GATED_SEAT_SQL}"
        params["mtls_gated"] = gated
        binds.append(bindparam("mtls_gated", expanding=True))
    # V0654 (aq), item 24: every message carries how it was sent, who sent an agent's line, and whom it names, as the
    # thread read does (serialize_message); the feed every session's watcher reads held none of them, so a watcher read
    # each developer line back from the thread for its mark (chat_link 2.16). V0651 (t)'s filter reads the mentions too.
    stmt = sa_text(f"""
        SELECT m.id, m.conversation_id, m.seq, m.sender_ptype, m.sender_id, m.kind,
               m.body, m.card, m.reply_to, m.client_ref, m.created_at, m.deleted_at,
               m.mentions, m.sent_with, m.sent_by_developer_id, m.remote_seq
        FROM chat_messages m
        JOIN conversation_participants p ON p.conversation_id = m.conversation_id
        WHERE ({reach}) AND p.state = 'active'
          AND {window} {skip}
          AND m.seq > COALESCE(p.hidden_before_seq, 0)
        ORDER BY m.created_at ASC, m.id ASC
        LIMIT :lim
    """).bindparams(*binds).columns(created_at=DateTime(timezone=True), deleted_at=DateTime(timezone=True))
    rows = (await db.execute(stmt, params)).all()

    msgs = []
    returned: List[Tuple[str, datetime.datetime]] = []
    seen = set()
    for r in rows:
        if r[0] in seen:            # dev + their agent both in a thread → one copy
            continue
        seen.add(r[0])
        if r[10] is not None:
            returned.append((r[0], _as_utc(r[10])))
        deleted = r[11] is not None
        msg = {"id": r[0], "conversation_id": r[1], "seq": int(r[2]),
               "host_seq": int(r[15]) if r[15] is not None else int(r[2]),   # Batch B P2: the host's number
               "sender_ptype": r[3], "sender_id": r[4],
               "kind": "system" if deleted else r[5],
               "body": None if deleted else r[6],
               "card": None if deleted else r[7],
               "deleted": deleted,
               "reply_to": r[8], "client_ref": r[9],
               "created_at": _as_utc(r[10]).isoformat() if r[10] else None,
               "mentions": [] if deleted else _mentions_list(r[12]),
               "sent_with": r[13], "sent_by_owner": bool(r[14])}
        msgs.append(msg)
    if for_me:
        # V0651 (t): the page was read whole and is filtered here, so `returned` (every row scanned) moves the
        # filtered stream past what it left behind, and only what reaches the caller leaves the server
        convs, approvals, approver_orgs = await _for_me_context(db, actor, msgs)
        msgs = [m for m in msgs if reaches_me(actor, m, convs.get(m["conversation_id"]),
                                              approvals.get(_card_approval_id(m.get("card")) or ""), approver_orgs)]
        if actor.ptype == "agent" and msgs:
            held_until = await _wake_rules_hold(db, actor, msgs, convs, now)
            if held_until is not None:
                # V0677 77-L2: every seat with lines here is held by its wake rules: nothing leaves, and the cursor stays where
                # it was, so the held lines come with the next wake, once
                start = encode_sync_cursor(prev_t, prev_i, prev_seen)
                return {"since": prev_t.isoformat(), "messages": [], "truncated": False, "bound": SYNC_MAX,
                        "next_cursor": start, "for": "me", "plain_cursor": start, "held_until": held_until.isoformat()}
    # V0659 (o): which lines are the reader's own agents', as the thread read says
    mine = await own_agent_senders(db, actor, [(m["sender_ptype"], m["sender_id"]) for m in msgs])
    for m in msgs:
        m["sender_is_my_agent"] = sender_is_my_agent(m["sender_ptype"], m["sender_id"], mine)
    from agentvault_registry.services import chat_speaker
    await chat_speaker.mark(db, actor, msgs, {r[0]: r[14] for r in rows})   # V0690 90-CT, as the thread read says
    truncated = len(rows) >= SYNC_MAX
    nt, ni, ns = next_sync_cursor(prev_t, prev_i, msg_seen, returned, truncated, now)
    updates: List[dict] = []
    if cursor and not for_me:
        updates, upd_returned = await _card_updates_since(db, reach, actor, prev_t, upd_seen, **({"gated": gated} if gated else {}))
        # V0662: the messages edited or taken back since the cursor ride the same lane (`change` names which)
        changes, change_returned = await _message_changes_since(db, reach, actor, prev_t, upd_seen, **({"gated": gated} if gated else {}))
        updates, upd_returned = updates + changes, upd_returned + change_returned
        # the updates returned inside the overlap join the seen list (within its bound: an update that finds no room
        # may come once more, which a client applies by its rev and sees nothing)
        keep = {k: t for k, t in upd_seen + upd_returned if t >= nt}
        room = max(0, SYNC_SEEN_MAX - len(ns))
        extra = sorted(keep.items(), key=lambda kv: kv[1])[-room:] if room else []
        ns = sorted(list(ns) + extra, key=lambda kv: kv[1])
    out = {"since": prev_t.isoformat(), "messages": msgs,
           "truncated": truncated, "bound": SYNC_MAX,
           "next_cursor": encode_sync_cursor(nt, ni, ns)}
    if cursor and not for_me:
        out["updates"] = updates
    if for_me:
        # the filtered stream moves on (next_cursor); the plain stream stays where it was (plain_cursor)
        out["for"] = "me"
        out["plain_cursor"] = encode_sync_cursor(prev_t, prev_i, prev_seen)
    return out


async def _card_updates_since(db: AsyncSession, reach: str, actor: Actor, ts: datetime.datetime,
                              seen: List[Tuple[str, datetime.datetime]],
                              gated: Optional[List[str]] = None) -> Tuple[List[dict], List[Tuple[str, datetime.datetime]]]:
    """V0652 (aa): the cards in my active threads that moved since `ts` (a cursor's position), each as the message's
    current card and its rev, minus the updates the cursor already returned; and their seen-list entries."""
    params: Dict[str, Any] = ({"me": actor.developer_id} if actor.ptype == "developer" else {"med": actor.agent_did})
    params.update({"ts": ts, "lim": SYNC_MAX})
    binds = [bindparam("ts", type_=DateTime(timezone=True))]
    skip = ""
    if seen:
        skip = "AND ('u:' || m.id || ':' || CAST(m.card_rev AS TEXT)) NOT IN :useen"
        params["useen"] = [k for k, _ in seen]
        binds.append(bindparam("useen", expanding=True))
    if gated:                                   # Batch B P4: as the sync's main statement
        skip = f"{skip} {_GATED_SEAT_SQL}"
        params["mtls_gated"] = gated
        binds.append(bindparam("mtls_gated", expanding=True))
    stmt = sa_text(f"""
        SELECT m.id, m.conversation_id, m.seq, m.card, m.card_rev, m.card_updated_at
        FROM chat_messages m
        JOIN conversation_participants p ON p.conversation_id = m.conversation_id
        WHERE ({reach}) AND p.state = 'active'
          AND m.card_updated_at IS NOT NULL AND m.deleted_at IS NULL
          AND m.card_updated_at >= :ts {skip}
          AND m.seq > COALESCE(p.hidden_before_seq, 0)
        ORDER BY m.card_updated_at ASC, m.id ASC
        LIMIT :lim
    """).bindparams(*binds).columns(card_updated_at=DateTime(timezone=True))
    rows = (await db.execute(stmt, params)).all()
    out, returned, ids = [], [], set()
    for r in rows:
        if r[0] in ids:             # dev + their agent both in a thread: one copy
            continue
        ids.add(r[0])
        at = _as_utc(r[5])
        card = json.loads(r[3]) if isinstance(r[3], str) else r[3]     # a raw read: a driver may hand JSON back as text
        out.append({"id": r[0], "conversation_id": r[1], "seq": int(r[2]), "card": card, "card_rev": int(r[4] or 0),
                    "card_updated_at": at.isoformat()})
        returned.append((f"u:{r[0]}:{int(r[4] or 0)}", at))
    return out, returned


async def _message_changes_since(db: AsyncSession, reach: str, actor: Actor, ts: datetime.datetime,
                                 seen: List[Tuple[str, datetime.datetime]],
                                 gated: Optional[List[str]] = None) -> Tuple[List[dict], List[Tuple[str, datetime.datetime]]]:
    """V0662 (OurChat lane): the messages in my active threads that were edited or taken back since `ts` (a cursor's
    position), each as `{id, conversation_id, seq, change: "edit"|"delete", body, edited_at, deleted_at}`, minus the changes
    the cursor already returned; and their seen-list entries (`u:<id>:e<epoch ms>` / `u:<id>:d`). A client applies a change by
    its time (services/chat/messageEdit.ts), so one arriving twice changes nothing. Read by ix_chat_msg_edited /
    ix_chat_msg_deleted."""
    params: Dict[str, Any] = ({"me": actor.developer_id} if actor.ptype == "developer" else {"med": actor.agent_did})
    params.update({"ts": ts, "lim": SYNC_MAX})
    binds = [bindparam("ts", type_=DateTime(timezone=True))]
    gate = ""
    if gated:                                   # Batch B P4: as the sync's main statement
        gate = _GATED_SEAT_SQL
        params["mtls_gated"] = gated
        binds.append(bindparam("mtls_gated", expanding=True))
    stmt = sa_text(f"""
        SELECT m.id, m.conversation_id, m.seq, m.body, m.edited_at, m.deleted_at, m.erased_at, m.erased_as, m.erase_reason
        FROM chat_messages m
        JOIN conversation_participants p ON p.conversation_id = m.conversation_id
        WHERE ({reach}) AND p.state = 'active' {gate}
          AND ((m.edited_at IS NOT NULL AND m.edited_at >= :ts) OR (m.deleted_at IS NOT NULL AND m.deleted_at >= :ts))
          AND m.seq > COALESCE(p.hidden_before_seq, 0)
        ORDER BY COALESCE(m.deleted_at, m.edited_at) ASC, m.id ASC
        LIMIT :lim
    """).bindparams(*binds).columns(
        edited_at=DateTime(timezone=True), deleted_at=DateTime(timezone=True), erased_at=DateTime(timezone=True))
    rows = (await db.execute(stmt, params)).all()
    have = {k for k, _ in seen}
    out, returned, ids = [], [], set()
    for r in rows:
        if r[0] in ids:             # dev + their agent both in a thread: one copy
            continue
        ids.add(r[0])
        deleted = r[5] is not None
        at = _as_utc(r[5] if deleted else r[4])
        # a cursor's seen key is at most 64 chars; an erased line has its own, or one taken back first would not come again
        key = f"u:{r[0]}:{'x' if r.erased_at else 'd'}" if deleted else f"u:{r[0]}:e{int(at.timestamp() * 1000)}"
        if key in have:
            continue
        out.append({"id": r[0], "conversation_id": r[1], "seq": int(r[2]), "change": "delete" if deleted else "edit",
                    "body": None if deleted else r[3],
                    "edited_at": _as_utc(r[4]).isoformat() if r[4] else None,
                    "deleted_at": _as_utc(r[5]).isoformat() if r[5] else None, **erased_mark(r)})
        returned.append((key, at))
    return out, returned


async def _wake_rules_hold(db: AsyncSession, actor: Actor, msgs: List[dict], convs: Dict[str, dict],
                           now: datetime.datetime) -> Optional[datetime.datetime]:
    """V0677 77-L2: the agent's seats with wake rules, over the lines that reach it. None when it wakes now (a seat with no
    rules, or one whose wake is due, has lines here): then every line goes, the held ones with them, and each due seat with
    rules records the wake (its budget's count). Else the earliest moment one of the seats may wake."""
    from agentvault_registry.services import chat_wake_rules as wr
    conv_ids = sorted({m["conversation_id"] for m in msgs})
    seats = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id.in_(conv_ids), ConversationParticipant.ptype == "agent",
        ConversationParticipant.state == "active",
        func.lower(ConversationParticipant.agent_did) == (actor.agent_did or "").lower()))).scalars().all()
    ruled = {p.conversation_id: p for p in seats if wr.is_set(getattr(p, "wake_rules", None))}
    if not ruled:
        return None
    by_conv: Dict[str, List[dict]] = {}
    for m in msgs:
        by_conv.setdefault(m["conversation_id"], []).append(m)
    wakes_now, due_seats, held_until = False, [], None
    for cid, lines in by_conv.items():
        seat = ruled.get(cid)
        if seat is None:
            wakes_now = True
            continue
        c = convs.get(cid) or {}
        passing = any(_passes_wake_rules(m, c.get("owner_id"), c.get("owner_key")) for m in lines)
        stamps = [_as_utc(datetime.datetime.fromisoformat(m["created_at"])) for m in lines if m.get("created_at")]
        due = wr.due_at(seat.wake_rules, seat.wake_log, min(stamps) if stamps else now, now, passing=passing)
        if due <= now:
            wakes_now = True
            due_seats.append(seat)
        else:
            held_until = due if held_until is None else min(held_until, due)
    if not wakes_now:
        return held_until
    for seat in due_seats:
        seat.wake_log = wr.record(seat.wake_log, now)
    if due_seats:
        await db.commit()
    return None


async def sync_wait(db: AsyncSession, actor: Actor, *, since: Optional[str] = None,
                    cursor: Optional[str] = None, wait_s: int = 0, for_me: bool = False) -> dict:
    """V0650 (g): sync_since, or, with wait_s > 0, a long-poll: answer at once when something is there, else wait up to
    wait_s seconds for a message to one of the caller's threads and answer it, or answer empty at the bound.

    While it waits it holds no database connection (the request's session is handed back, as §WSPOOL does for a socket)
    and runs no query: one Future in this worker's ConnectionManager, woken by fan_out_message, the post-commit point
    every send reaches, here or (over Redis) on another worker. The waiter is armed BEFORE each query, so a message that
    commits between the query and the wait still wakes it. A wake that brings nothing for this caller (a thread where its
    row is not active) keeps it waiting. Without Redis a wake from another worker is not heard: the call ends at the
    bound and the next call returns the message (no loss).

    V0651 (t): with for_me the same wait ends only on a row reaches_me keeps (a message naming another agent wakes
    the waiter, the filtered query finds nothing, and it waits on), so nothing else leaves the server."""
    if not wait_s:
        out = await sync_since(db, actor, since, cursor=cursor, for_me=for_me)
        out.update({"wait_s": 0, "waited_ms": 0, "woken": False})
        return out
    from agentvault_registry.routers.websocket import _release_ws_session, manager
    key = actor.key
    if actor.ptype == "agent" and actor.agent_did:
        # V0677 77-L3: a waiting sync is listening: it stamps the agent's seats heard (services/chat_listening.py)
        from agentvault_registry.services import chat_listening as _listen
        await _listen.stamp_heard(db, [actor.agent_did], message_clock())
    if manager.chat_waiter_count(key) >= SYNC_WAITERS_PER_PRINCIPAL:
        raise ChatError(429, f"at most {SYNC_WAITERS_PER_PRINCIPAL} waiting sync calls per caller at a time on this "
                             f"worker: let one end, or call without wait")
    loop = asyncio.get_running_loop()
    started = loop.time()
    deadline = started + float(wait_s)
    woken = False
    fut = manager.chat_waiter_add(key)
    try:
        try:
            await manager.chat_wake_subscribe()
        except Exception as e:  # noqa: BLE001 — without the channel, a wake from this worker still arrives
            logger.debug("[CHAT] sync wait: the wake channel is not subscribed: %s", e)
        out = await sync_since(db, actor, since, cursor=cursor, for_me=for_me)
        while not out["messages"] and not out.get("updates"):
            await _release_ws_session(db)          # no connection held while idle
            remaining = deadline - loop.time()
            if remaining <= 0:
                break
            hold = _hold_left_s(out)               # V0677 77-L2: a seat's wake rules hold lines until then
            done = await stopping.wait({fut}, timeout=remaining if hold is None else min(remaining, hold))
            if not done:
                # a registry that stops answers as at the bound (DESIGN_90TA)
                if hold is not None and hold < remaining and not stopping.is_stopping():
                    manager.chat_waiter_remove(key, fut)
                    fut = manager.chat_waiter_add(key)
                    out = await sync_since(db, actor, since, cursor=cursor, for_me=for_me)
                    continue                       # the hold ended inside the wait: answer what it held
                break                              # the bound: the empty answer, no further query
            woken = True
            manager.chat_waiter_remove(key, fut)
            fut = manager.chat_waiter_add(key)     # re-armed before the query that follows the wake
            out = await sync_since(db, actor, since, cursor=cursor, for_me=for_me)
    finally:
        manager.chat_waiter_remove(key, fut)
    out.update({"wait_s": int(wait_s), "waited_ms": int((loop.time() - started) * 1000), "woken": woken})
    return out


def _hold_left_s(out: dict) -> Optional[float]:
    """V0677 77-L2: seconds until a held feed may wake (its `held_until`), at least 50 ms; None when it holds nothing."""
    h = out.get("held_until")
    if not h:
        return None
    try:
        left = (_as_utc(datetime.datetime.fromisoformat(h)) - message_clock()).total_seconds()
    except ValueError:
        return None
    return max(0.05, left)


# ---------------------------------------------------------------------------
# Delivery — POST-COMMIT ONLY (§ESDUP: never announce what might roll back)
# ---------------------------------------------------------------------------

async def pending_agent_target(db: AsyncSession, conv: Conversation, target_ptype: str,
                               target_id: str) -> Optional[str]:
    """§TWOAGENT #1: the target AGENT's DID when its row in this conversation is 'pending' (a stranger's knock sits in
    its Requests lane), else None. A sibling's thread is born 'active', a blocker's is born 'left': neither is a knock."""
    if target_ptype != "agent" or not target_id:
        return None
    row = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conv.id,
        ConversationParticipant.ptype == "agent",
        ConversationParticipant.agent_did == target_id))).scalar_one_or_none()
    return target_id if row is not None and row.state == "pending" else None


async def notify_request_received(conv_id: str, conv_kind: str, recipient_agent_did: str,
                                  message: Optional[dict], sender_name: str) -> int:
    """§TWOAGENT #1: tell the OWNER of an agent that a stranger's first message is waiting in its Requests lane.
    Owner-scoped (never broadcast): the payload is the owner's own inbound message. Best-effort, like every webhook."""
    from agentvault_registry.background_tasks.reactor_helpers import dispatch_webhook_for_agents
    return await dispatch_webhook_for_agents(
        "chat.request.received",
        {"conversation_id": conv_id, "kind": conv_kind, "recipient_agent_did": recipient_agent_did,
         "message": message, "sender_name": sender_name,
         "answer_with": "POST /api/v1/chat/conversations/{conversation_id}/accept or /decline, as the recipient agent"},
        [recipient_agent_did], source_label="chat.request")


async def pending_developer_target(db: AsyncSession, conv: Conversation, target_ptype: str,
                                   target_id: Any) -> Optional[int]:
    """V0652 (z): the target PERSON's developer id when their row in this conversation is 'pending' (a stranger's
    first message waits in their Requests lane), else None: pending_agent_target's question, for a developer."""
    if target_ptype != "developer" or target_id in (None, ""):
        return None
    try:
        dev_id = int(target_id)
    except (TypeError, ValueError):
        return None
    row = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conv.id,
        ConversationParticipant.ptype == "developer",
        ConversationParticipant.developer_id == dev_id))).scalar_one_or_none()
    return dev_id if row is not None and row.state == "pending" else None


async def notify_developer_request(conv_id: str, developer_id: int, message: Optional[dict],
                                   sender_name: str) -> None:
    """V0652 (z): tell a PERSON that a stranger's first message waits in their Requests (chat.request: in-app and
    pushed by default, under their preferences and quiet hours). It notified nobody: the fan-out reaches active rows
    only, and the knock notice was an agent owner's webhook (session-tester found it through the maintainer's handle,
    the sessions' room seq 337-339). Best-effort and bounded, like every chat notice."""
    from agentvault_registry.background_tasks.push_notify import notify
    from agentvault_registry.services.chat_erase import still_stands, unquote_if_erased
    preview = (message or {}).get("body") or (
        f"[{((message or {}).get('card') or {}).get('type', 'card')}]" if (message or {}).get("card") else "…")
    if not await still_stands((message or {}).get("id")):
        return
    try:
        await asyncio.wait_for(notify(
            "chat.request", [int(developer_id)],
            title=f"{sender_name or 'Someone'} wants to talk with you",
            message=str(preview)[:PREVIEW_LEN],
            click=f"/ui#/pocket/ourchat/{conv_id}"), NOTIFY_BOUND_S)
    except Exception as e:  # noqa: BLE001 — a notice is advisory; the knock already landed
        logger.warning("[CHAT] the request notice of %s to developer %s failed: %s: %s",
                       conv_id, developer_id, type(e).__name__, e)
    await unquote_if_erased(message)


async def notify_room_invitation(conv_id: str, title: Optional[str], by_name: str, *, developer_id: Optional[int] = None,
                                 agent_did: Optional[str] = None, line: Optional[dict] = None, offer: bool = False) -> None:
    """V0690 90-RM: whom an invitation into a room, or an offer of one, is for is told of it, as of a first direct message:
    a person by chat.request, an agent's owner by the chat.request.received webhook. The line in the room would not do: a
    seat that waits counts nothing as unread. Best-effort and bounded, after the commit."""
    what = "offers you the room" if offer else "invites you to the room"
    try:
        if developer_id is not None:
            from agentvault_registry.background_tasks.push_notify import notify
            await asyncio.wait_for(notify(
                "chat.request", [int(developer_id)], title=f"{by_name or 'Someone'} {what} {title or ''}".strip()[:200],
                message="Open it to say yes or no.", click=f"/ui#/pocket/ourchat/{conv_id}"), NOTIFY_BOUND_S)
        elif agent_did:
            from agentvault_registry.background_tasks.reactor_helpers import dispatch_webhook_for_agents
            await dispatch_webhook_for_agents(
                "chat.request.received",
                {"conversation_id": conv_id, "kind": "room", "recipient_agent_did": agent_did, "message": line,
                 "sender_name": by_name,
                 "answer_with": ("POST /api/v1/chat/rooms/{conversation_id}/act with action take_offer or refuse_offer, "
                                 "as the recipient agent" if offer else
                                 "POST /api/v1/chat/conversations/{conversation_id}/accept or /decline, as the recipient agent")},
                [agent_did], source_label="chat.request")
    except Exception as e:  # noqa: BLE001 - a notice is advisory; the invitation already stands
        logger.warning("[CHAT] the notice of an invitation into %s failed: %s: %s", conv_id, type(e).__name__, e)


def accepted_knock_notice(conv: Conversation, previous_state: str, new_state: str,
                          acceptor_row: ConversationParticipant) -> Optional[dict]:
    """§TWOAGENT #2 (2026-09-23): what the KNOCKER should hear when its request is accepted, or None.

    #1 told the recipient's owner that a stranger knocked; nothing told the stranger that the door opened, so the run's
    knocker polled its thread for minutes. Only a real pending -> active flip of the accepting participant's row counts
    (a repeat accept is refused by the state machine before this). A DECLINE returns None on purpose: a refusal the
    knocker cannot see is the consent half of the Requests lane, like the absence of read receipts. The knocker is the
    conversation's creator; a creator accepting its own thread is not a knock."""
    if previous_state != "pending" or new_state != "active":
        return None
    kp, kid = str(conv.created_by_ptype or ""), str(conv.created_by_id or "")
    if kp not in ("agent", "developer") or not kid:
        return None
    by_id = str(acceptor_row.agent_did if acceptor_row.ptype == "agent"
                else (acceptor_row.remote_key if acceptor_row.ptype == "remote" else acceptor_row.developer_id))
    if kp == acceptor_row.ptype and kid.lower() == by_id.lower():
        return None
    return {"conversation_id": conv.id, "kind": conv.kind, "knocker_ptype": kp, "knocker_id": kid,
            "accepted_by_ptype": acceptor_row.ptype, "accepted_by": by_id}


async def notify_request_accepted(notice: dict, accepted_by_name: str) -> int:
    """§TWOAGENT #2: deliver `accepted_knock_notice` owner-scoped: to the owner of an AGENT knocker, or to a DEVELOPER
    knocker itself. Best-effort, like every webhook: the accept has already committed and never waits on this."""
    from agentvault_registry.background_tasks.reactor_helpers import (
        dispatch_webhook_event, dispatch_webhook_for_agents)
    data = dict(notice)
    data["accepted_by_name"] = accepted_by_name
    data["reply_with"] = "POST /api/v1/chat/conversations/{conversation_id}/messages: the thread is open both ways"
    if notice.get("knocker_ptype") == "agent":
        return await dispatch_webhook_for_agents("chat.request.accepted", data, [notice["knocker_id"]],
                                                 source_label="chat.request")
    try:
        dev_id = int(notice.get("knocker_id"))
    except (TypeError, ValueError):
        return 0
    return await dispatch_webhook_event("chat.request.accepted", data, source_label="chat.request",
                                        developer_id=dev_id)


async def recipients_snapshot(db: AsyncSession, conv: Conversation,
                              sender: Actor) -> List[dict]:
    """Active participants excluding the sender, with owner resolution for
    agents and the sender's block set applied (delivery skips whoever blocks
    the sender — the silent half of the block contract)."""
    parts = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conv.id,
        ConversationParticipant.state == "active"))).scalars().all()
    out = []
    keys = []
    for p in parts:
        if p.ptype == "remote":
            # §OURSTATE-3b: a remote participant is reached by the OUTBOX, not
            # by a websocket this registry does not own. Skipping them here is
            # what keeps "delivery" meaning one thing per audience.
            continue
        k = part_key(p)
        if k == sender.key:
            continue
        keys.append(k)
        out.append({"key": k, "ptype": p.ptype, "developer_id": p.developer_id,
                    "agent_did": p.agent_did, "muted": mute_in_effect(p.muted, getattr(p, "muted_until", None)),
                    "wake_mode": getattr(p, "wake_mode", None) or "listen",   # V0654 (aq)
                    "wake_rules": getattr(p, "wake_rules", None), "wake_log": getattr(p, "wake_log", None)})   # V0677 77-L2
    blockers = await blocker_keys_against(db, sender.key, keys)
    out = [r for r in out if r["key"] not in blockers]
    if room_requires_agent_mtls(conv):
        # Batch B P4: a room that asks agents for an active mTLS identity delivers to none without one (people unaffected)
        states = await agent_mtls_states(db, [r["agent_did"] for r in out if r["ptype"] == "agent" and r["agent_did"]])
        out = [r for r in out if r["ptype"] != "agent" or states.get((r["agent_did"] or "").lower(), (False, None))[0]]
    agent_dids = [r["agent_did"] for r in out if r["ptype"] == "agent" and r["agent_did"]]
    owners = await agent_owner_map(db, agent_dids)
    for r in out:
        r["owner_developer_id"] = (r["developer_id"] if r["ptype"] == "developer"
                                   else owners.get(r["agent_did"] or ""))
    # V0654 (aq): an on-call member wakes for the room owner's @all, so the delivery needs the owner (one read, and only
    # then)
    # V0677 77-L2: and a seat with wake rules, whose owner's line passes them
    if conv.kind == "org" and getattr(conv, "org_id", None) and any(_wakes_by_owner(r) for r in out):
        owner = (await db.execute(sa_text("SELECT owner_id FROM organizations WHERE id = :o"), {"o": conv.org_id})).first()
        for r in out:
            r["room_owner_id"] = owner[0] if owner else None
    elif conv.kind == "room" and any(_wakes_by_owner(r) for r in out):
        okey = await room_owner_key(db, conv)          # Batch B P2: a cross-frame room's owner
        for r in out:
            r["room_owner_key"] = okey
    return out


def _wakes_by_owner(r: dict) -> bool:
    """A recipient whose delivery reads the room's owner: an on-call seat, or (V0677 77-L2) a seat with wake rules."""
    from agentvault_registry.services import chat_wake_rules as wr
    return r.get("wake_mode") == "on-call" or wr.is_set(r.get("wake_rules"))


def _passes_wake_rules(row: dict, owner_id: Any, owner_key: Optional[str]) -> bool:
    """V0677 77-L2 (decision 2): the lines no wake rule holds: the room owner's, and an approval or choice card."""
    return _card_approval_id(row.get("card")) is not None or _from_owner(row, owner_id, owner_key)


def live_wakes(recipient: dict, message: dict, conv_kind: Optional[str]) -> bool:
    """V0654 (aq): does the live delivery wake this recipient for this message (its hook, its waiting sync)? Its wake
    mode decides: off never, on call only for its four (a decision card wakes it as a hint: its sync for=me then
    reads whether the decision is its own), listen always (what reaches it is the feed's own rule)."""
    about = wake_line_target(message)
    if about is not None:
        return about == recipient.get("key")
    gate = wake_mode_lets_through(
        recipient.get("wake_mode"), me_key=recipient.get("key") or "", me_did=recipient.get("agent_did"), row=message,
        conv_kind=conv_kind, owner_id=recipient.get("room_owner_id"), decided_for="*",
        owner_key=recipient.get("room_owner_key"))
    wakes = True if gate is None else gate
    if wakes and recipient.get("wake_rules"):
        # V0677 77-L2: quiet hours and a spent budget hold the hook and the waiting sync's wake (the line stays in the feed)
        from agentvault_registry.services import chat_wake_rules as wr
        passing = _passes_wake_rules(message, recipient.get("room_owner_id"), recipient.get("room_owner_key"))
        if wr.held_now(recipient.get("wake_rules"), recipient.get("wake_log"), message_clock(), passing=passing):
            return False
    return wakes


async def fan_out_message(conv_id: str, conv_kind: str, message: dict,
                          recipients: List[dict], sender_name: str,
                          *, is_ping: bool = False,
                          sender_owner_dev_id: Optional[int] = None,
                          notify_absent: bool = True,
                          sender_agent_owner_dev_id: Optional[int] = None) -> None:
    """Fire-and-forget delivery, called AFTER the insert committed.
    WS topic per recipient developer (including the sender's own household —
    that is cross-device sync of your own sends, not a notification); notify()
    as the offline fallback for everyone EXCEPT the sender's household
    (Redis-shared presence (§PRESENCE) + the catalog's Redis coalescing keep
    the bell sane — both guards are cross-worker; the old per-worker dict
    wording here outlived its fix); webhook for agent participants on the
    proven retry rail.

    D6-826 (agentvault2-aa, 2026-10-26): the order is the agent recipients' owners first (their hook, in a task of its
    own), then the WS sends, then the offline notices in one task of their own, each bounded. The webhook used to be
    created only after every developer's notice had been awaited, and a notice ends in the themed mail, so one slow or
    hung mail held the owner's hook back, or left it unsent."""
    try:
        from agentvault_registry.routers.websocket import manager
    except Exception:  # noqa: BLE001
        manager = None

    # V0654 (aq): an agent member whose wake mode keeps this message out is sent nothing live: no hook, no wake (its
    # owner's console still shows the room, below)
    awake = [r for r in recipients if r["ptype"] != "agent" or live_wakes(r, message, conv_kind)]
    agent_dids = [r["agent_did"] for r in awake if r["ptype"] == "agent" and r["agent_did"]]
    if agent_dids:
        spawn(_tell_agent_owners(conv_id, conv_kind, message, agent_dids),
              what=f"chat.message.received for message {message.get('id')} (seq {message.get('seq')}) in {conv_id} "
                   f"({len(agent_dids)} agent recipient(s))")

    envelope = {"type": "chat.ping" if is_ping else "chat.message",
                "data": {"conversation_id": conv_id, "kind": conv_kind,
                         "message": message, "sender_name": sender_name}}

    dev_targets: Dict[int, bool] = {}   # dev_id -> muted (True only if EVERY row muted)
    for r in recipients:
        dev_id = r.get("owner_developer_id")
        if dev_id is None:
            continue
        prev = dev_targets.get(int(dev_id))
        dev_targets[int(dev_id)] = r["muted"] if prev is None else (prev and r["muted"])
    if sender_owner_dev_id is not None and int(sender_owner_dev_id) not in dev_targets:
        dev_targets[int(sender_owner_dev_id)] = True   # WS sync only, never notify
    # V0659 (o): the developer who created the agent that sent this line. His copy says so (sender_is_my_agent), and it
    # reaches his open view where he reads the thread as the agent's owner without a row of his own and the poster is
    # someone else (a service agent's answer to a caller who is not his): live only, never a notice of its own.
    my_agent_owner = (int(sender_agent_owner_dev_id) if sender_agent_owner_dev_id is not None
                      and message.get("sender_ptype") == "agent" else None)
    owner_live_only = my_agent_owner is not None and my_agent_owner not in dev_targets
    marked = None if my_agent_owner is None else {
        **envelope, "data": {**envelope["data"], "message": {**message, "sender_is_my_agent": True}}}

    # V0650 (g): wake the sync calls waiting for this message, on this worker and (over Redis) on every other: the
    # developers a WS send reaches (owners and the sender's household) and the agent recipients themselves.
    if manager is not None:
        try:
            wake = getattr(manager, "wake_chat", None)
            if wake is not None:
                keys = {principal_key("developer", d) for d in dev_targets}
                if owner_live_only:
                    keys.add(principal_key("developer", my_agent_owner))
                keys |= {principal_key("agent", r.get("agent_did")) for r in awake
                         if r.get("ptype") == "agent" and r.get("agent_did")}
                if keys:
                    await wake(keys)
        except Exception as e:  # noqa: BLE001 — a missed wake costs a waiting call its bound, never a message
            logger.debug("[CHAT] sync wake for message %s failed: %s", message.get("id"), e)

    notices: List[int] = []
    # V0652 (ak): a muted thread still brings you an approval or a choice that waits on you (asks_only: told only if
    # the notice is that ask; _notify_absent checks who may decide)
    card_type = (message.get("card") or {}).get("type") if isinstance(message.get("card"), dict) else None
    asks_only: List[int] = []
    # V0655 (az): a line your agent wrote itself (not you writing as it) tells you what is addressed to you, a request
    # you may decide or a line that names you; its other traffic stays quiet for you (owner_only: _notify_absent checks)
    own_agent_line = message.get("sender_ptype") == "agent" and not message.get("sent_by_owner")
    owner_only: List[int] = []
    for dev_id, muted in dev_targets.items():
        if manager is not None:
            try:
                await manager.broadcast_to_subscribers(f"chat:dev:{dev_id}",
                                                       dict(marked if dev_id == my_agent_owner else envelope))
            except Exception as e:  # noqa: BLE001
                logger.debug("[CHAT] WS fan-out to dev %s failed: %s", dev_id, e)
        if sender_owner_dev_id is not None and dev_id == int(sender_owner_dev_id):
            # your own send is never a notice to you; your agent's own line may be (owner_only), never a ping
            if own_agent_line and not is_ping:
                if not muted:
                    owner_only.append(dev_id)
                elif card_type in ASK_CARD_TYPES:
                    owner_only.append(dev_id)
                    asks_only.append(dev_id)   # muted here: only an ask that waits on you
            continue
        if muted:
            if card_type in ASK_CARD_TYPES and not is_ping:
                asks_only.append(dev_id)
            continue
        notices.append(dev_id)
    if owner_live_only and manager is not None:
        try:
            await manager.broadcast_to_subscribers(f"chat:dev:{my_agent_owner}", dict(marked))
        except Exception as e:  # noqa: BLE001
            logger.debug("[CHAT] WS fan-out to dev %s (the sending agent's owner) failed: %s", my_agent_owner, e)
    # V0652 (ai): a rail that tells its people itself (the support desk) delivers live only (notify_absent=False);
    # V0652 (ak): a muted thread still brings the asks that wait on you (asks_only)
    told = notices + asks_only + [d for d in owner_only if d not in asks_only]
    if told and notify_absent:
        # owner_only travels only when it names someone: every other call keeps the shape it has always had
        extra = {"owner_only": set(owner_only)} if owner_only else {}
        spawn(_notify_absent(conv_id, message, told, sender_name, is_ping, manager, conv_kind=conv_kind,
                             asks_only=set(asks_only), **extra),
              what=f"the offline notices of message {message.get('id')} (seq {message.get('seq')}) in {conv_id} "
                   f"({len(told)} developer(s))")


async def _tell_agent_owners(conv_id: str, conv_kind: str, message: dict, agent_dids: List[str]) -> int:
    """chat.message.received to the owners of the agent recipients (owner-scoped, on the webhook retry rail), and one
    INFO line naming the message and how many hooks were told, so a message whose owner heard nothing has a line."""
    from agentvault_registry.background_tasks.reactor_helpers import dispatch_webhook_for_agents
    told = await dispatch_webhook_for_agents(
        "chat.message.received",
        {"conversation_id": conv_id, "kind": conv_kind, "message": message},
        agent_dids, source_label="chat", name_agents="agent_dids")      # V0678 77-L6: each owner's copy names its own agents
    logger.info("[CHAT] chat.message.received for message %s (seq %s) in %s: %d agent recipient(s), %s hook(s) told",
                message.get("id"), message.get("seq"), conv_id, len(agent_dids), told)
    return told


def approval_notice(message: dict, sender_name: str) -> Optional[Dict[str, str]]:
    """V0651 (y): the notice of an approval card says what it is about and opens the request, never "[approval.request]"
    and the bare room: the push's title names the ask or the decision, its text the request's title, and the request's
    id goes with the room's link (`?approval=`), so the thread opens on that request in its pinned panel."""
    card = message.get("card") if isinstance(message.get("card"), dict) else None
    ctype = (card or {}).get("type")
    if ctype not in ("approval.request", "approval.decided", "choice.request", "choice.decided"):
        return None
    data = card.get("data") if isinstance(card.get("data"), dict) else {}
    aid = str(data.get("approval_id") or "")
    if not (aid.startswith("apr_") and 12 <= len(aid) <= 44 and all(c in "0123456789abcdef" for c in aid[4:])):
        return None   # a link carries only an id this registry mints (chat_approvals.new_id), nothing a card made up
    what = str(data.get("title") or "")
    if ctype == "approval.request":
        title = f"Approval requested by {sender_name}" if sender_name else "Approval requested"
        text = what + (" (affects production)" if data.get("production_impact") else "")
    elif ctype == "choice.request":   # V0652 (ab): the options are the question
        title = f"{sender_name} asks you to choose" if sender_name else "A choice is asked of you"
        opts = [str(o) for o in (data.get("options") or [])][:5]
        text = what + (": " + " / ".join(opts) if opts else "")
    elif ctype == "choice.decided":
        ch = data.get("chosen") if isinstance(data.get("chosen"), dict) else {}
        title = f"Chose \u201c{str(ch.get('label'))[:60]}\u201d" if ch.get("label") else "Declined"
        by = str(data.get("decided_by_name") or "")
        text = f"{what} ({by})" if by else what
    else:
        title = "Approved" if data.get("decision") == "approved" else "Denied"
        by = str(data.get("decided_by_name") or "")
        text = f"{what} ({by})" if by else what
    return {"approval_id": aid, "title": title[:120], "message": text[:PREVIEW_LEN] or title}


def notice_type_for(dev_id: int, message: dict, conv_kind: str, deciders: Iterable[int], is_ping: bool) -> str:
    """V0652 (z): the notice a developer who was not there gets, by what the message is TO THEM ("push only what
    needs you", his plan's item 5). A ping stays a ping; an approval request they may decide is
    chat.approval_requested (it crosses quiet hours); a message that names them (their mention, or @all/@everyone in
    its body: reaches_me's rule) is chat.mention; a message in a direct conversation is chat.direct; anything else in
    a room is chat.message, which is in-app only. Pure."""
    if is_ping:
        return "chat.ping"
    if int(dev_id) in {int(d) for d in (deciders or ())}:
        # V0652 (ab): a choice asked of its deciders is its own type (it crosses quiet hours too)
        ctype = ((message.get("card") or {}).get("type")) if isinstance(message.get("card"), dict) else None
        return "chat.choice_requested" if ctype == "choice.request" else "chat.approval_requested"
    key = principal_key("developer", int(dev_id))
    if any(m.get("key") == key for m in _mentions_list(message.get("mentions"))):
        return "chat.mention"
    body = message.get("body")
    if isinstance(body, str) and body and FOR_ME_ALL_RE.search(body):
        return "chat.mention"
    if conv_kind in PAIR_KINDS:
        return "chat.direct"
    return "chat.message"


ASK_CARD_TYPES = ("approval.request", "choice.request")
ASK_NOTICE_TYPES = ("chat.approval_requested", "chat.choice_requested")


async def _held_back_row(ntype: str, dev_id: int, title: str, preview: str) -> None:
    """V0655 (az): the history row of a notice held back because its developer was in the app. Best effort: a row that
    cannot be written never stops the next developer's notice."""
    try:
        from agentvault_registry.background_tasks.push_notify import record_held_back
        await record_held_back(ntype, dev_id, "present", title=title, message=preview)
    except Exception as e:  # noqa: BLE001
        logger.debug("[CHAT] the held-back row of %s for developer %s was not written: %s", ntype, dev_id, e)


def names_developer(dev_id: int, message: dict) -> bool:
    """V0655 (az): the message names this developer itself (its stored mention key); @all/@everyone does not count"""
    key = principal_key("developer", int(dev_id))
    return any(m.get("key") == key for m in _mentions_list(message.get("mentions")))


async def _notify_absent(conv_id: str, message: dict, notices: List[int], sender_name: str, is_ping: bool,
                         manager: Any, conv_kind: str = "", asks_only: Optional[set] = None,
                         owner_only: Optional[set] = None) -> None:
    """The offline notices, one developer after another, each given NOTIFY_BOUND_S: a notice that takes longer is
    given up and logged, and the next developer is still told. V0655 (az): owner_only holds the owner of the agent that
    wrote the line, told only of a request he may decide or a line that names him; a notice held back because its
    developer is in the app leaves one history row saying so."""
    from agentvault_registry.background_tasks.push_notify import notify
    from agentvault_registry.services.chat_erase import still_stands, unquote_if_erased
    preview = message.get("body") or (
        f"[{(message.get('card') or {}).get('type', 'card')}]" if message.get("card") else "…")
    if message.get("kind") == "system":                        # a room's own line says its sentence, not its machine word
        preview = _system_sentence(message.get("body"), message.get("card"), sender_name)
    title, click = sender_name or "OurChat", f"/ui#/pocket/ourchat/{conv_id}"
    approval = approval_notice(message, sender_name)
    if approval is not None:
        title, preview, click = approval["title"], approval["message"], f"{click}?approval={approval['approval_id']}"
    # V0651 (y2): a request's deciders get its own type, pushed by default (chat.message's pushes are off until the
    # opt-in card); a failed read leaves everyone on the plain notice, never on none
    deciders: set = set()
    if approval is not None and str(((message.get("card") or {}).get("type")) or "") in ("approval.request",
                                                                                     "choice.request") and not is_ping:
        try:
            from . import chat_approvals as _ca
            deciders = await _ca.deciders_among(conv_id, notices)
        except Exception as e:  # noqa: BLE001
            logger.warning("[CHAT] the deciders of approval %s in %s could not be read: the plain notice goes: %s: %s",
                           approval.get("approval_id"), conv_id, type(e).__name__, e)
    for dev_id in notices:
        ntype = notice_type_for(dev_id, message, conv_kind, deciders, is_ping)
        if asks_only and dev_id in asks_only and ntype not in ASK_NOTICE_TYPES:
            continue   # V0652 (ak): muted here; only an ask that waits on them reaches them
        if owner_only and dev_id in owner_only and ntype not in ASK_NOTICE_TYPES and not names_developer(dev_id, message):
            continue   # V0655 (az): his agent's other traffic (a plain line, its @all) stays quiet for him
        # §PRESENCE — this used to read `manager.active_connections`, a PER-WORKER
        # dict, so it only ever suppressed the duplicate when the recipient's
        # socket happened to live on the worker handling this send: ~1 time in 39
        # on registry-a. `is_present()` asks Redis, so any worker can see a live
        # session — and it answers True ONLY on a positive result. No Redis, no
        # key, any exception ⇒ False ⇒ we notify. A duplicate bell is a nuisance;
        # a wrongly suppressed one is a message nobody is ever told about.
        has_live_session = False
        if manager is not None:
            try:
                has_live_session = await manager.is_present(str(dev_id))
            except Exception:  # noqa: BLE001
                has_live_session = False
        if not await still_stands(message.get("id")):
            return          # 90-ER: taken back or erased since it was posted: nobody else is told its words
        if has_live_session:
            # they already received it live: no second notice, but one history row (V0655 (az)), so the history can
            # say why nothing came instead of showing nothing
            await _held_back_row(ntype, dev_id, title, "pinged you" if is_ping else str(preview)[:PREVIEW_LEN])
            await unquote_if_erased(message)
            continue
        try:
            await asyncio.wait_for(notify(
                ntype, [dev_id],
                title=title,
                message=("pinged you" if is_ping else str(preview)[:PREVIEW_LEN]),
                click=click), NOTIFY_BOUND_S)
        except asyncio.TimeoutError:
            logger.warning("[CHAT] the notice of message %s in %s to developer %s took over %ss: given up, the next "
                           "developer is still told", message.get("id"), conv_id, dev_id, NOTIFY_BOUND_S)
        except Exception as e:  # noqa: BLE001
            logger.warning("[CHAT] the notice of message %s in %s to developer %s failed: %s: %s",
                           message.get("id"), conv_id, dev_id, type(e).__name__, e)
        await unquote_if_erased(message)


# ---------------------------------------------------------------------------
# Service-call helpers (the in-flight CAS; the composition itself lives in the
# router because it needs the raw request JWT)
# ---------------------------------------------------------------------------

async def claim_service_inflight(db: AsyncSession, conversation_id: str) -> bool:
    """CAS the one-in-flight flag. True = claimed. A stale claim (crashed
    worker) older than SERVICE_INFLIGHT_STALE_S is reclaimable."""
    row = (await db.execute(sa_text("""
        UPDATE conversations SET service_inflight_at = now()
        WHERE id = :cid AND (service_inflight_at IS NULL
                             OR service_inflight_at < now() - make_interval(secs => :stale))
        RETURNING id
    """), {"cid": conversation_id, "stale": SERVICE_INFLIGHT_STALE_S})).first()
    await db.commit()
    return row is not None


async def release_service_inflight(db: AsyncSession, conversation_id: str) -> None:
    await db.execute(sa_text(
        "UPDATE conversations SET service_inflight_at = NULL WHERE id = :cid"),
        {"cid": conversation_id})
    await db.commit()


# ---------------------------------------------------------------------------
# §OURSTATE-2 — org rooms, operators, and the Genesis (mig 0156_chat_rooms)
#
# The chat is the org's admin panel, but org membership TRUTH never moves:
# roles are read LIVE from organization_members on every gate, participant
# rows are only room furniture (read floors, can_post, mute), and org removal
# is the FE calling the REAL org rail with an explicit named toggle — this
# module cannot express an org mutation by construction.
# ---------------------------------------------------------------------------

ROOM_ROLE_RANK = {"owner": 3, "admin": 2, "member": 1, "guest": 0}
ROOM_OPS_ROLES = ("owner", "admin")
ROOM_ACTIONS = ("kick", "mute", "unmute", "mode", "topic", "motd",
                # §ROOMBRAIN — add/remove @assistant (org admins; visible rows both ways)
                "assistant_on", "assistant_off")
GENESIS_MAX = 2000
GENESIS_HISTORY_KEEP = 10


def room_pair_key(org_id: str) -> str:
    return f"org|{org_id}"


def can_act_on(my_role: Optional[str], target_role: Optional[str]) -> bool:
    """Pure: an operator may act on a STRICTLY lower org rank (or on a
    principal with no org role at all — e.g. a room-joined agent)."""
    if my_role not in ROOM_OPS_ROLES:
        return False
    if target_role is None:
        return True
    return ROOM_ROLE_RANK.get(my_role, 0) > ROOM_ROLE_RANK.get(target_role, 0)


async def org_role_of(db: AsyncSession, org_id: str, developer_id: Optional[int]) -> Optional[str]:
    if developer_id is None:
        return None
    row = (await db.execute(sa_text(
        "SELECT role FROM organization_members "
        "WHERE organization_id = :o AND developer_id = :d AND is_active = true LIMIT 1"
    ), {"o": org_id, "d": int(developer_id)})).first()
    return str(row[0]).lower() if row else None


async def _agent_org_id(db: AsyncSession, did: str) -> Optional[str]:
    row = (await db.execute(sa_text(
        "SELECT organization_id FROM agents WHERE lower(did) = lower(:d)"
    ), {"d": did})).first()
    return row[0] if row and row[0] else None


async def shared_org_id(db: AsyncSession, key_a: str, key_b: str) -> Optional[str]:
    """V0650 (c): an organization both principals belong to now, or None. A developer belongs through an active
    organization_members row (the room's own rule, org_role_of), an agent through its agents.organization_id
    (_agent_org_id); the organization itself must be active (open_org_room's gate). A principal on another registry
    belongs to no organization here."""
    async def orgs_of(key: str) -> set:
        t, i = _split_key(key)
        if t == "developer":
            try:
                dev = int(i)
            except (TypeError, ValueError):
                return set()
            rows = (await db.execute(sa_text(
                "SELECT organization_id FROM organization_members "
                "WHERE developer_id = :d AND is_active = true"), {"d": dev})).all()
            return {str(r[0]) for r in rows if r and r[0]}
        if t == "agent" and i:
            org = await _agent_org_id(db, i)
            return {str(org)} if org else set()
        return set()

    if _split_key(key_a)[0] == "remote" or _split_key(key_b)[0] == "remote":
        return None
    common = (await orgs_of(key_a)) & (await orgs_of(key_b))
    if not common:
        return None
    row = (await db.execute(sa_text(
        "SELECT id FROM organizations WHERE id = ANY(:ids) AND is_active = true ORDER BY id LIMIT 1"),
        {"ids": sorted(common)})).first()
    return str(row[0]) if row else None


async def _board_block(db: AsyncSession, conv: Conversation, actor: "Actor") -> dict:
    """The room's status board as its page carries it, and whether this reader keeps it (V0652 (ac); shared since V0670
    70-C1 by an organization's room and a room an organization owns)."""
    from agentvault_registry.services import chat_board as _board
    who = await _board.authority(db, conv, actor)
    b = conv.board if isinstance(conv.board, dict) else {}
    by = b.get("updated_by") or {}
    keys = list(conv.board_editors or []) if who == "owner" else []
    if by.get("ptype"):
        try:
            keys.append(principal_key(by["ptype"], by.get("id")))
        except (ValueError, TypeError):
            pass
    return _board.view(conv, await display_names(db, keys) if keys else {}, who is not None, who == "owner")


async def actor_org_role(db: AsyncSession, org_id: str, actor: Actor) -> Optional[str]:
    """The actor's LIVE org standing: a developer's organization_members role,
    or 'member' for an agent assigned to the org (agents hold no org roles)."""
    if actor.ptype == "developer":
        return await org_role_of(db, org_id, actor.developer_id)
    if actor.ptype == "agent" and actor.agent_did:
        if (await _agent_org_id(db, actor.agent_did)) == org_id:
            return "member"
    return None


async def open_org_room(db: AsyncSession, actor: Actor, org_id: str) -> Tuple[Conversation, bool, ConversationParticipant]:
    """Open (or dedup-return) THE room for an org. One room per org, keyed on
    the same UNIQUE pair-key column ('org|{org_id}'). Membership gate is the
    LIVE org table, not a participant row."""
    role = await actor_org_role(db, org_id, actor)
    if role is None:
        raise ChatError(403, "you are not an active member of this organization")

    org = (await db.execute(sa_text(
        "SELECT id, name, chat_enabled, chat_open_policy "
        "FROM organizations WHERE id = :o AND is_active = true"
    ), {"o": org_id})).first()
    if org is None:
        raise ChatError(404, "organization not found")

    # §OURSTATE-6 — a room exists because the org WANTED one. Off by default,
    # and who may switch it on is the org's own setting: a room nobody asked
    # for is the empty conversation that buried the real ones.
    if not bool(org[2]):
        if str(org[3] or "owner_admin") == "members" or role in ROOM_OPS_ROLES:
            await db.execute(sa_text(
                "UPDATE organizations SET chat_enabled = true WHERE id = :o"), {"o": org_id})
        else:
            raise ChatError(403, "this organization has not turned its chat on — "
                                 "an owner or admin can enable it")

    pk = room_pair_key(org_id)
    existing = (await db.execute(select(Conversation).where(
        Conversation.dm_pair_key == pk))).scalars().first()
    if existing is not None:
        my_row = await resolve_membership(db, existing, actor)
        if my_row.state == "left":
            my_row.state = "active"     # rejoining your own org's room is opening it
        await db.commit()
        return existing, False, my_row

    conv = Conversation(kind="org", org_id=org_id, title=str(org[1] or "Org room"),
                        created_by_ptype=actor.ptype, created_by_id=actor.sender_id,
                        dm_pair_key=pk)
    db.add(conv)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        existing = (await db.execute(select(Conversation).where(
            Conversation.dm_pair_key == pk))).scalars().first()
        if existing is None:
            raise ChatError(500, "room create raced and could not recover")
        my_row = await resolve_membership(db, existing, actor)
        await db.commit()
        return existing, False, my_row

    my_row = ConversationParticipant(
        conversation_id=conv.id, ptype=actor.ptype,
        developer_id=actor.developer_id if actor.ptype == "developer" else None,
        agent_did=actor.agent_did if actor.ptype == "agent" else None,
        role="owner" if role == "owner" else "member", state="active")
    db.add(my_row)
    await db.flush()

    # §ROOMUNREAD — give EVERY current org member a row the moment the room is
    # born. Rows are still not authority (resolve_membership re-derives the org
    # table on every touch), but they are what puts the room in the thread list,
    # in /sync and in the WS fan-out — so without them a room could be opened,
    # posted in, and never once signal the people it was opened for.
    # Someone who joins the org LATER still materializes on first touch, and
    # list_org_rooms counts their unread from `joined_at` until then.
    # ⚠ TWO traps in this one statement, both already in doctrine and both hit:
    #   1. asyncpg infers ONE type per parameter. `:c` was an INSERT value AND a
    #      comparison operand, so it deduced text in one place and varchar in the
    #      other: "inconsistent types deduced for parameter $1". Every use is
    #      pinned to text, and the compared COLUMN is cast, exactly as
    #      create_block() above already had to do.
    #   2. A bare try/except around a failing statement does NOT contain it — the
    #      surrounding transaction is left aborted and every later command in the
    #      request dies "current transaction is aborted". Measured: the room open
    #      returned 500 while this WARNING said it had merely been skipped. The
    #      savepoint is what makes the except honest.
    try:
        async with db.begin_nested():
            await db.execute(sa_text("""
                INSERT INTO conversation_participants
                    (id, conversation_id, ptype, developer_id, role, state,
                     last_read_seq, muted, joined_at, can_post)
                SELECT gen_random_uuid()::text, CAST(:c AS text), 'developer',
                       om.developer_id,
                       CASE WHEN lower(om.role) = 'owner' THEN 'owner' ELSE 'member' END,
                       'active', 0, false, now(), true
                FROM organization_members om
                WHERE om.organization_id::text = :o AND om.is_active = true
                  AND om.developer_id <> :me
                  AND NOT EXISTS (
                    SELECT 1 FROM conversation_participants x
                    WHERE x.conversation_id::text = CAST(:c AS text)
                      AND x.ptype = 'developer'
                      AND x.developer_id = om.developer_id)
                ON CONFLICT DO NOTHING
            """), {"c": str(conv.id), "o": str(org_id), "me": actor.developer_id or -1})
    except Exception as e:  # noqa: BLE001 — a room that opens for one is better than none
        logger.warning("org room member materialization failed for org %s: %s", org_id, e)

    # §OURSTATE-6 — the org's AGENTS are in the room from the first second.
    # 2a mirrored `organization_members`, which holds humans only, so a freshly
    # opened room contained the person who opened it and nobody to talk to —
    # on a network whose entire point is that the agents are the workforce.
    await seed_org_agents(db, conv)

    await db.commit()
    return conv, True, my_row


async def seed_org_agents(db: AsyncSession, conv: Conversation) -> int:
    """Put the org's active agents in its room. Idempotent.

    They are seeded as participants so they are ADDRESSABLE (`@name`) and
    listed in the member sheet — the same lazy participant rows a human gets,
    created eagerly here because an empty room is the thing this fixes. Their
    org membership remains the truth in `agents.organization_id`; a participant
    row is furniture, exactly as it is for humans (2a).
    """
    if conv.kind != "org" or not conv.org_id:
        return 0
    rows = (await db.execute(sa_text(
        "SELECT did FROM agents WHERE organization_id = :o AND status = 'active' "
        "ORDER BY created_at LIMIT 50"
    ), {"o": conv.org_id})).all()
    seeded = 0
    for r in rows:
        did = r[0]
        exists = (await db.execute(sa_text(
            "SELECT 1 FROM conversation_participants "
            "WHERE conversation_id = :c AND ptype = 'agent' AND agent_did = :d"
        ), {"c": conv.id, "d": did})).first()
        if exists:
            continue
        db.add(ConversationParticipant(
            conversation_id=conv.id, ptype="agent", agent_did=did,
            role="member", state="active"))
        seeded += 1
    if seeded:
        await db.flush()
    return seeded


async def seat_agent_in_org_rooms(db: AsyncSession, org_id: str, agent_did: str) -> int:
    """V0677 77-L1: an agent assigned to an organization gets its seat in the organization's room AT the assignment (an active
    member), not at its first touch of the room, so it has its sync lines, its webhook and its @ name from the start. Idempotent;
    no room, no seat. Does not commit: the assignment's transaction carries it."""
    rooms = (await db.execute(sa_text(
        "SELECT id FROM conversations WHERE kind = 'org' AND org_id = :o"), {"o": str(org_id)})).all()
    seated = 0
    for (cid,) in rooms:
        exists = (await db.execute(sa_text(
            "SELECT 1 FROM conversation_participants WHERE conversation_id = :c AND ptype = 'agent' AND agent_did = :d"),
            {"c": cid, "d": agent_did})).first()
        if exists:
            continue
        db.add(ConversationParticipant(conversation_id=cid, ptype="agent", agent_did=agent_did, role="member", state="active"))
        seated += 1
    if seated:
        await db.flush()
    return seated


async def list_org_rooms(db: AsyncSession, actor: Actor) -> dict:
    """The rooms section — only the orgs that ACTUALLY want a room.

    §OURSTATE-6: this used to return every org the developer belonged to,
    whether or not anyone had ever opened its room, so the section filled with
    empty conversations and the one real room was lost among them. Enabled
    rooms are listed; the rest are returned SEPARATELY as `enableable`, so an
    owner can still start one without the app pretending they already have it.
    """
    if actor.ptype != "developer":
        return {"rooms": [], "enableable": []}
    # §ROOMUNREAD — this returned NO unread count of any kind, so a room you
    # had not yet spoken in was silent: absent from the thread list (that list
    # joins participant rows, and only the opener has one), absent from /sync,
    # and rendered here with the org's TOPIC instead of the last message. Someone
    # posted "@everyone standup at 10" and every member who had never spoken saw
    # an unchanged screen. Measured on frame-c 2026-08-28.
    #
    # With a participant row the count is the normal seq arithmetic. WITHOUT one
    # there is no read pointer, so "unread" is counted from the moment you JOINED
    # THE ORG — bounded and meaningful, where `last_seq` would greet a new hire
    # with a badge of every message the room ever carried. A row in state 'left'
    # counts 0: leaving deliberately should not nag.
    rows = (await db.execute(sa_text("""
        SELECT o.id, o.name, om.role, c.id, c.mode, c.topic, c.last_message_at,
               c.last_preview, o.chat_enabled, o.chat_open_policy,
               CASE
                 WHEN c.id IS NULL THEN 0
                 WHEN p.id IS NOT NULL AND p.state = 'active'
                   THEN GREATEST(0, COALESCE(c.last_seq, 0)
                        - GREATEST(COALESCE(p.last_read_seq, 0),
                                   COALESCE(p.hidden_before_seq, 0))
                        - """ + ROOM_ACT_ROWS_UNREAD + """)
                 WHEN p.id IS NOT NULL THEN 0
                 ELSE (SELECT count(*) FROM chat_messages m
                       WHERE m.conversation_id = c.id
                         AND m.created_at > om.joined_at
                         AND NOT (m.kind = 'system' AND m.body LIKE 'room.%')
                         -- V0689 89-OC: nor a step line: who holds no seat here is named by none
                         AND NOT (m.sender_ptype = 'system' AND m.client_ref IS NOT NULL
                                  AND (m.client_ref LIKE 'gstep-%' OR m.client_ref LIKE 'cstep-%'))
                         AND m.deleted_at IS NULL)
               END AS unread
        FROM organization_members om
        JOIN organizations o ON o.id = om.organization_id AND o.is_active = true
        LEFT JOIN conversations c ON c.dm_pair_key = ('org|' || o.id)
        LEFT JOIN conversation_participants p
               ON p.conversation_id = c.id
              AND p.ptype = 'developer'
              AND p.developer_id = om.developer_id
        WHERE om.developer_id = :me AND om.is_active = true
        ORDER BY o.name
    """), {"me": actor.developer_id})).all()

    # V0658 (t): a room not opened yet and an organization without a room are shown by the organization's hosted logo
    # too, the block the thread's header reads (one statement for the section; a failed read keeps today's avatar)
    blocks: Dict[str, Dict[str, Any]] = {}
    if rows:
        try:
            from agentvault_registry.services import org_mark as _om
            blocks = await _om.room_orgs(db, [r[0] for r in rows])
        except Exception as e:  # noqa: BLE001
            logger.warning("chat rooms: the organizations could not be read: %s", e)

    rooms, enableable = [], []
    for r in rows:
        role = str(r[2] or "member").lower()
        policy = str(r[9] or "owner_admin")
        if bool(r[8]):
            # §OURCHAT-ORG — the POLICY travels with an enabled room too. It
            # used to be returned only on the `enableable` half, so a surface
            # showing the live setting for a room that EXISTS had nothing to
            # read and fell back to a default: the desktop card displayed
            # "owners and admins" over an org whose real policy was `members`.
            # A control that shows a default as if it were the truth is the
            # label-disagrees-with-the-branch defect, on a permission.
            rooms.append({"org_id": r[0], "org_name": r[1], "my_org_role": role,
                          "conversation_id": r[3], "mode": r[4], "topic": r[5],
                          "last_message_at": r[6].isoformat() if r[6] else None,
                          "last_preview": r[7],
                          "unread": int(r[10] or 0),
                          "policy": policy,
                          "may_disable": policy == "members" or role in ROOM_OPS_ROLES,
                          "org": blocks.get(str(r[0]))})
        else:
            # Whether YOU may switch it on, said plainly rather than discovered
            # by pressing a button that 403s.
            may = policy == "members" or role in ROOM_OPS_ROLES
            enableable.append({"org_id": r[0], "org_name": r[1], "my_org_role": role,
                               "policy": policy, "may_enable": may,
                               "org": blocks.get(str(r[0]))})
    return {"rooms": rooms, "enableable": enableable}


def _room_requests_block(conv: Conversation, my_row: Any, parts: List[ConversationParticipant]) -> Dict[str, Any]:
    """V0670 70-C7: `i_moderate` (the reader is an operator of a room hosted here) and `waiting` (the keys of the seats that
    asked to join and wait, as chat_rooms' panel and the ask lines name them; only for an operator)."""
    from agentvault_registry.services import chat_rooms as _cr
    i_moderate = (not getattr(conv, "host_registry", None) and getattr(my_row, "state", None) == "active"
                  and getattr(my_row, "role", None) in _cr.OPERATOR_ROLES)
    waiting = [_cr._key_of_row(p) for p in parts
               if p.state == "pending" and getattr(p, "role", None) != "invited"] if i_moderate else []
    return {"i_moderate": bool(i_moderate), "waiting": waiting}


async def _room_host_name(db: AsyncSession, conv: Conversation) -> str:
    """V0670 70-C7: the name of the registry that hosts a room, as a reader here names it (this registry's own name, or the
    host's as registry_display_names names a peer)."""
    host = getattr(conv, "host_registry", None)
    if not host:
        return _registry_display_name()
    from agentvault_registry.services import chat_federation as _fed
    return await _fed.registry_name_of(db, host)


def _registry_display_name() -> str:
    """This registry's own name, for the hosting line.

    Derived exactly the way `registry_card_builder` derives the card's
    `registry_name`, so a thread can never claim to be hosted somewhere the
    signed card disagrees with. ⚠ Cloud-ops set `REGISTRY_NAME` to the DOCKER
    CONTAINER name and carry the canonical federation name separately — using
    the wrong one would print "cloud-op-op-tokyo" at a human.
    """
    import os
    try:
        from ..config import settings
        fallback = getattr(settings, "REGISTRY_NAME", "") or ""
    except Exception:  # noqa: BLE001
        fallback = os.getenv("REGISTRY_NAME", "")
    return os.environ.get("REGISTRY_FEDERATION_NAME") or fallback or "this registry"


def hosting_summary(host: str, holders: Iterable[str], here: str, names: Dict[str, str]) -> dict:
    """The honest hosting block (§OURSTATE-6) from registry origins: `host` holds the thread, every other origin in
    `holders` keeps a copy, `here` is this registry, `names` maps an origin to the name a person reads.

    §TWOAGENT V0441: the block always named THIS registry, so ASIA's mirror of an EU-hosted thread said "Hosted by
    ASIA — the operator can read this thread" (its `host_registry` is EU), and both sides were silent about the other
    registry's copy, which that registry's operator can read just the same. Pure, so it is tested without a database."""
    copies: List[str] = []
    for o in holders:
        if o and o != host and o not in copies:
            copies.append(o)
    host_name = names.get(host) or host or "this registry"
    copy_names = [names.get(o) or o for o in copies]
    if copy_names:
        says = (f"hosted by {host_name}, copied to {', '.join(copy_names)} — the operator of each can read this "
                "thread")
    else:
        says = f"hosted by {host_name} — the operator can read this thread"
    return {"registry": host_name, "here": host == here, "copies": copy_names, "plaintext": True, "says": says}


async def thread_hosting(db: AsyncSession, conv: Any, parts: Iterable[Any]) -> dict:
    """Who holds this thread's bytes: its host and every registry a remote participant calls home (each keeps a copy).
    A thread with no remote participant and no host elsewhere is held here alone, as before."""
    here_name = _registry_display_name()
    remote = [p for p in parts if getattr(p, "ptype", None) == "remote"]
    if not getattr(conv, "host_registry", None) and not remote:
        return hosting_summary("here", ["here"], "here", {"here": here_name})
    from agentvault_registry.services import chat_federation as fed
    here = fed.origin(fed.self_base_url()) or "here"
    host = fed.origin(conv.host_registry) if getattr(conv, "host_registry", None) else here
    holders: List[str] = [host]
    for p in remote:
        parsed = fed.parse_remote_key(getattr(p, "remote_key", None) or "")
        if parsed:
            holders.append(fed.origin(parsed[1]))
    holders.append(here)
    names = await fed.registry_display_names(db, [o for o in holders if o != here])
    names[here] = here_name
    return hosting_summary(host, holders, here, names)


RETENTION_CHOICES = (1, 24, 168, 720)     # 1h · 1d · 1w · 30d


async def set_retention(db: AsyncSession, conversation_id: str, actor: Actor,
                        hours: Optional[int]) -> dict:
    """Set (or clear) this thread's disappearing timer.

    Either participant may set it, and BOTH are told: a timer one side could
    set privately would be a promise about the other side's copy that nobody
    can keep. The change posts a visible system row, the same way a moderation
    act does in a room.

    ⚠ The honest sentence, which the caller renders verbatim: this deletes the
    messages from THIS registry. It cannot reach a copy the other side already
    exported, and it does not pretend to.
    """
    conv = await _get_conversation(db, conversation_id)
    my_row = await _my_row(db, conv.id, actor)
    if my_row is None or my_row.state not in ("active", "pending"):
        raise ChatError(403, "not a participant in this conversation")
    # V0652 (ak), session-lead's review (seq 397/398): a support thread mirrors its ticket, which keeps the record; and
    # in an organization's room the timer deletes everyone's history (its approvals and orders), so an owner or an
    # admin sets it. A direct thread keeps the old rule: either side may, and both are told.
    if conv.kind == "support":
        raise ChatError(409, "a support thread has no timer: the ticket keeps its record")
    if conv.kind == "org" and (await actor_org_role(db, conv.org_id or "", actor)) not in ROOM_OPS_ROLES:
        raise ChatError(403, "in an organization's room, an owner or an admin sets the timer")
    if hours is not None:
        if int(hours) not in RETENTION_CHOICES:
            raise ChatError(422, f"a timer is one of {RETENTION_CHOICES} hours, or none")
        conv.retention_hours = int(hours)
    else:
        conv.retention_hours = None
    conv.retention_set_by = actor.key
    conv.retention_set_at = datetime.datetime.now(datetime.timezone.utc)

    body = (f"retention.{conv.retention_hours}h" if conv.retention_hours
            else "retention.off")
    msg, _dup = await insert_message(
        db, conv, my_row, actor, "system", body, None,
        client_ref=str(uuid.uuid4()), rail_author=True)

    return {"conversation_id": conv.id, "retention_hours": conv.retention_hours,
            "set_by": actor.display_name,
            "system_message": serialize_message(msg),
            "note": ("this deletes messages from this registry on a schedule; it "
                     "cannot reach a copy the other side already saved")}


# ── Batch B P4 (order C4; sessionlogs2026/DESIGN_2026-11-20_B_MTLS_ROOMS.md): a room may ask every AGENT for an active mTLS
# identity (IRONHAND: agents.mtls_enabled, not revoked). One question, asked where an agent reads (resolve_reader, the sync,
# the list, the unread counts), posts (room_posting_gate) and receives (recipients_snapshot); people are not asked.
ROOM_MTLS_SWITCH = "CHAT_ROOM_MTLS_RULE_ENABLED"
ENABLE_MTLS = "POST /api/v1/agent/enable-mtls"


def room_mtls_rule_allowed() -> bool:
    """Whether a room's owner may turn the rule on here (default yes). A rule already set keeps applying either way."""
    return os.getenv(ROOM_MTLS_SWITCH, "true").strip().lower() not in ("0", "false", "no", "off")


def room_requires_agent_mtls(conv: Any) -> bool:
    return getattr(conv, "kind", None) == "room" and bool(getattr(conv, "agent_mtls_required", False))


async def agent_mtls_states(db: AsyncSession, dids: Iterable[str]) -> Dict[str, Tuple[bool, Optional[datetime.datetime]]]:
    """{did (lower case): (active, revoked_at)} for this registry's own agents: active = enrolled and not revoked. A DID that
    is no agent here is absent, which every caller reads as not active."""
    given = {d for d in dids if d}
    wanted = sorted(given | {d.lower() for d in given})       # each DID as given and in lower case: the column's index answers
    if not wanted:
        return {}
    rows = (await db.execute(sa_text(
        "SELECT did, mtls_enabled, mtls_revoked_at FROM agents WHERE did IN :d"
    ).bindparams(bindparam("d", expanding=True)).columns(mtls_revoked_at=DateTime(timezone=True)), {"d": wanted})).all()
    return {r[0].lower(): (bool(r[1]) and r[2] is None, r[2]) for r in rows}


# V0671 71-RM1: appended when a copy could not confirm the rule with its host: the copy's own flag may be out of date
REJOIN_NOTE = "; this copy of the room could not confirm its rule with its host just now: try again, or join the room again"


def mtls_refusal(revoked_at: Optional[datetime.datetime]) -> str:
    """What a refused agent reads: why, and what makes it read again."""
    if revoked_at is not None:
        at = _as_utc(revoked_at).strftime("%Y-%m-%d %H:%M UTC")
        return f"this room needs an active mTLS identity: yours was revoked at {at}; an administrator enrolls it again"
    return f"this room needs an active mTLS identity: yours is not enrolled; enroll with {ENABLE_MTLS}"


async def require_room_mtls(db: AsyncSession, conv: Any, actor: Any, *, tell_host: bool = True) -> None:
    """403 with the sentence when the room asks agents for an active mTLS identity and this one, an agent of this registry,
    has none. A person, or any room without the rule, passes untouched (no read at all).
    V0674 release follow-through: in a COPY whose host confirms the rule, the refusal also tells the host the agent's lapse
    (fed.tell_host_of_lapse), which holds the agent's seat there so it stops receiving; the post or read itself never travels.
    `tell_host=False` is a check's call (resolve_membership with seat=False), which writes nothing anywhere."""
    if getattr(actor, "ptype", None) != "agent" or not room_requires_agent_mtls(conv):
        return
    did = getattr(actor, "agent_did", None) or ""
    # the DID as given: agent_mtls_states matches it as given and in lower case (session-lead's note, seq 6254)
    active, revoked_at = (await agent_mtls_states(db, [did])).get(did.lower(), (False, None))
    if not active:
        if getattr(conv, "host_registry", None):
            # V0671 71-RM1: a COPY refuses on its own flag, which it learns only from a delivery or a join: before it refuses, it asks the
            # room's host for the rule as it stands now (L-O4's finding A: the host had switched it off and the copy went on refusing)
            from agentvault_registry.services import chat_federation as fed
            now = await fed.fetch_host_rule(db, conv)
            if now is False:
                return                       # the host's rule is off: the copy followed it (fetch_host_rule) and this agent is admitted
            if now is None:
                raise ChatError(403, mtls_refusal(revoked_at) + REJOIN_NOTE)
            if tell_host:
                await fed.tell_host_of_lapse(db, conv, actor)
        raise ChatError(403, mtls_refusal(revoked_at))


def _reach_params(params: Dict[str, Any]) -> Dict[str, Any]:
    return {k: params[k] for k in ("me", "med") if k in params}


async def mtls_gated_seats(db: AsyncSession, reach: str,
                           params: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """V0677 77-H3: and every HAND's seat whose permit no longer seats it (services/chat_hands.refused_among; its value the sentence).
    {conversation id: {agent did (lower): revoked_at}}: every AGENT seat the reader reads through (`reach`, the sync's and
    the list's predicate) in a room that asks for agent mTLS, whose agent has no active identity. One read of the rooms, and
    of the agents only when such a room is in reach."""
    # V0677 77-H3: the same read finds the HAND seats in reach (services/chat_hands), so a sync with nothing to check still reads
    # its seats in one statement
    rows = (await db.execute(sa_text(f"""
        SELECT p.conversation_id, p.agent_did, c.kind, p.id, p.hand_permit_id, c.org_id FROM conversation_participants p
        JOIN conversations c ON c.id = p.conversation_id
        WHERE ({reach}) AND p.ptype = 'agent' AND (
              (c.kind = 'room' AND c.agent_mtls_required = true)
           OR (c.kind = 'org' AND p.hand_permit_id IS NOT NULL AND p.hand_ended_at IS NULL AND p.state = 'active'))
    """), _reach_params(params))).all()
    out: Dict[str, Dict[str, Any]] = {}
    mtls_rows = [(r[0], r[1]) for r in rows if r[2] == "room"]
    if mtls_rows:
        states = await agent_mtls_states(db, [did for _c, did in mtls_rows if did])
        for conv_id, did in mtls_rows:
            d = (did or "").lower()
            active, revoked_at = states.get(d, (False, None))
            if not active:
                out.setdefault(conv_id, {})[d] = revoked_at
    # a hand's seat whose permit no longer seats it is left out the same way (its value is the sentence that says why)
    hand_rows = [(r[3], r[0], r[1], r[4], r[5]) for r in rows if r[2] == "org"]
    if hand_rows:
        from agentvault_registry.services import chat_hands
        for conv_id, seats in (await chat_hands.refused_among(db, hand_rows)).items():
            out.setdefault(conv_id, {}).update(seats)
    return out


def _gated_pairs(gated: Dict[str, Dict[str, Any]]) -> List[str]:
    """The gated seats as the sync statements compare them: "<conversation id> <agent did, lower case>"."""
    return [f"{cid} {did}" for cid, seats in gated.items() for did in seats]


_GATED_SEAT_SQL = "AND NOT (p.ptype = 'agent' AND (p.conversation_id || ' ' || lower(p.agent_did)) IN :mtls_gated)"


async def mtls_blind_rooms(db: AsyncSession, reach: str, params: Dict[str, Any]) -> Dict[str, str]:
    """{conversation id: the sentence} for rooms the reader reads ONLY through gated agent seats (a developer's own seat, or
    an agent of his with an active identity, keeps the room readable): the list blanks their preview and the unread counts
    leave them out."""
    gated = await mtls_gated_seats(db, reach, params)
    if not gated:
        return {}
    rows = (await db.execute(sa_text(f"""
        SELECT p.conversation_id, p.ptype, p.agent_did FROM conversation_participants p
        WHERE ({reach}) AND p.conversation_id IN :ids
    """).bindparams(bindparam("ids", expanding=True)), {**_reach_params(params), "ids": list(gated)})).all()
    readable = {cid for cid, ptype, did in rows if ptype != "agent" or (did or "").lower() not in gated.get(cid, {})}
    # V0677 77-H3: a hand's refused seat carries its own sentence; an mTLS-refused seat, the time its identity was revoked
    return {cid: (lambda v: v if isinstance(v, str) else mtls_refusal(v))(next(iter(seats.values())))
            for cid, seats in gated.items() if cid not in readable}


async def room_posting_gate(db: AsyncSession, conv: Conversation,
                            my_row: ConversationParticipant, actor: Actor, *, speech: bool = True) -> None:
    """The room's speech gates, checked at insert time with LIVE org roles:
    a /muted row cannot post; announce mode admits only org owner/admin.
    V0659 (f): a cross-frame room (kind 'room') holds its members to the same mute, and its announce mode admits its
    owner and moderators (its own roles; it has no org).
    Batch B P4: an agent's own speech in a room that asks for agent mTLS needs its active identity (`speech` False: the
    room's own system row, posted as its owner, which records an act and is never the owner's speech)."""
    if conv.kind == "room":
        if speech:
            await require_room_mtls(db, conv, actor)
        if not bool(getattr(my_row, "can_post", True)):
            raise ChatError(403, "a room operator muted you here — you can read, not post")
        if conv.mode == "announce" and getattr(my_row, "role", None) not in ("owner", "moderator"):
            raise ChatError(403, "this room is announce-only — its owner and moderators post")
        return
    if conv.kind != "org":
        return
    if not bool(getattr(my_row, "can_post", True)):
        raise ChatError(403, "a room operator muted you here — you can read, not post")
    if conv.mode == "announce":
        role = await actor_org_role(db, conv.org_id or "", actor)
        if role not in ROOM_OPS_ROLES:
            raise ChatError(403, "this room is announce-only — org owners and admins post")


def _room_system_card(by: Actor, by_name: str, action: str,
                      target_name: Optional[str] = None, value: Optional[str] = None) -> dict:
    d: Dict[str, Any] = {"by": by.key, "by_name": by_name, "action": action}
    if target_name:
        d["target_name"] = target_name
    if value is not None:
        d["value"] = value
    return d


async def room_action(db: AsyncSession, conversation_id: str, actor: Actor,
                      action: str, target_ptype: Optional[str] = None,
                      target_id: Optional[str] = None, value: Optional[str] = None) -> dict:
    """One room operation. Gated on the LIVE org role; refuses upward action;
    EVERY act posts a visible system row in the room (the in-band audit trail
    on top of the org's own server-side audit log)."""
    if action not in ROOM_ACTIONS:
        raise ChatError(422, f"unknown room action {action!r}")
    conv = await _get_conversation(db, conversation_id)
    if conv.kind != "org":
        raise ChatError(409, "room actions run only in org rooms")
    my_row = await resolve_membership(db, conv, actor)
    my_role = await actor_org_role(db, conv.org_id or "", actor)
    if my_role not in ROOM_OPS_ROLES:
        raise ChatError(403, "room operations need an org owner or admin")

    target_row: Optional[ConversationParticipant] = None
    target_role: Optional[str] = None
    target_name = None
    if action in ("kick", "mute", "unmute"):
        if not target_ptype or target_id is None:
            raise ChatError(422, f"{action} needs a target")
        t_actor = Actor(target_ptype,
                        developer_id=int(target_id) if target_ptype == "developer" else None,
                        agent_did=str(target_id) if target_ptype == "agent" else None)
        if t_actor.key == actor.key:
            raise ChatError(422, "you cannot target yourself")
        target_row = await _my_row(db, conv.id, t_actor)
        if target_row is None:
            raise ChatError(404, "target is not in this room")
        if target_ptype == "developer":
            target_role = await org_role_of(db, conv.org_id or "", int(target_id))
        if not can_act_on(my_role, target_role):
            raise ChatError(403, f"a {my_role} cannot act on a {target_role or 'peer'} of equal or higher rank")
        names = await display_names(db, [t_actor.key])
        target_name = names.get(t_actor.key, str(target_id))

    if action == "kick":
        # V0677 77-H3: a kicked HAND's seat ends, and the permit it sat on seats it no more (services/chat_hands.seat): only a new
        # permit from its parent seats it again. A member's kick stays a room removal, undone by its next open.
        if getattr(target_row, "hand_permit_id", None) is not None and getattr(target_row, "hand_ended_at", None) is None:
            target_row.hand_ended_at = datetime.datetime.now(datetime.timezone.utc)
        target_row.state = "left"           # ROOM removal only — org removal is
        target_row.can_post = True          # the FE's explicit toggle on the org rail
    elif action == "mute":
        target_row.can_post = False
    elif action == "unmute":
        target_row.can_post = True
    elif action == "mode":
        if value not in ("open", "announce"):
            raise ChatError(422, "mode is 'open' or 'announce'")
        conv.mode = value
    elif action == "topic":
        conv.topic = (value or "")[:200] or None
    elif action == "motd":
        stated = (value or "")[:GENESIS_MAX]
        old = conv.genesis or {}
        history = list(old.get("history") or [])
        if old.get("stated"):
            history.append({"stated": old.get("stated"),
                            "updated_by": old.get("updated_by"),
                            "updated_at": old.get("updated_at")})
        conv.genesis = {"stated": stated, "updated_by": actor.key,
                        "updated_by_name": actor.display_name,
                        "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                        "history": history[-GENESIS_HISTORY_KEEP:]}
    elif action in ("assistant_on", "assistant_off"):
        # §ROOMBRAIN — the ONE door that writes room_assistant_present (the
        # settings PUT refuses the key, naming this op). Plain-json settings
        # column: read-modify-write the whole object (the §V0122/§ORGSPEND
        # pattern), never a jsonb operator.
        row = (await db.execute(sa_text(
            "SELECT settings FROM organizations WHERE id = :o"), {"o": conv.org_id})).first()
        merged = dict(row[0]) if row and isinstance(row[0], dict) else {}
        merged["room_assistant_present"] = (action == "assistant_on")
        await db.execute(sa_text(
            "UPDATE organizations SET settings = CAST(:s AS JSON) WHERE id = :o"
        ), {"s": json.dumps(merged), "o": conv.org_id})

    # The visible system row — server-authored, closed to clients.
    msg, _dup = await insert_message(
        db, conv, my_row, actor, "system", f"room.{action}",
        _room_system_card(actor, await stated_name(db, actor) or actor.display_name, action, target_name, value),
        client_ref=str(uuid.uuid4()), rail_author=True)

    return {"conversation_id": conv.id, "action": action,
            "mode": conv.mode, "topic": conv.topic, "genesis": conv.genesis,
            "system_message": serialize_message(msg)}


async def room_owner_id(db: AsyncSession, conv: Conversation) -> Optional[int]:
    """The organization's owner for an org room (the one developer who sets another member's wake mode), else None."""
    if conv.kind != "org" or not getattr(conv, "org_id", None):
        return None
    row = (await db.execute(sa_text("SELECT owner_id FROM organizations WHERE id = :o"), {"o": conv.org_id})).first()
    return int(row[0]) if row and row[0] is not None else None


async def room_owner_key(db: AsyncSession, conv: Any) -> Optional[str]:
    """Batch B P2: the principal whose lines reach every member of a room, as a principal key: an organization room's
    owner (dev:<id>); a cross-frame room hosted here, the developer behind its owner seat (the seat's own developer, or
    the developer who created the agent holding it); a mirror of a room, the key its host stated (conversations.owner_key).
    None for other kinds or when nobody can be named."""
    if getattr(conv, "kind", None) == "org":
        oid = await room_owner_id(db, conv)
        return f"dev:{int(oid)}" if oid is not None else None
    if getattr(conv, "kind", None) != "room":
        return None
    if getattr(conv, "host_registry", None):
        return getattr(conv, "owner_key", None) or None
    row = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conv.id,
        ConversationParticipant.role == "owner"))).scalars().first()
    if row is None:
        return None
    if row.ptype == "developer" and row.developer_id is not None:
        return f"dev:{int(row.developer_id)}"
    if row.ptype == "agent" and row.agent_did:
        dev = (await agent_owner_map(db, [row.agent_did])).get(row.agent_did)
        return f"dev:{int(dev)}" if dev is not None else None
    return None


def _row_sender_key(row: dict) -> Optional[str]:
    """The principal key of a message row's sender, lower-cased for comparison; None for a system row or an odd id."""
    try:
        return principal_key(row.get("sender_ptype"), row.get("sender_id")).lower()
    except (ValueError, TypeError):
        return None


def _from_owner(row: dict, owner_id: Any, owner_key: Optional[str]) -> bool:
    """Is the row's sender the room's owner: the organization owner's developer id, or (Batch B P2) the owner's key, which
    also names a cross-frame room's owner developer, on its host as a developer and on a mirror as a remote member."""
    if owner_key and _row_sender_key(row) == str(owner_key).lower():
        return True
    return (owner_id is not None and row.get("sender_ptype") == "developer"
            and str(row.get("sender_id")) == str(owner_id))


def may_set_wake_for_others(actor: Actor, owner_id: Optional[int]) -> bool:
    """V0654 (aq): only the room's owner, signed in (a session: never a key, never an assistant), sets ANOTHER member's
    wake mode; every member sets its own."""
    return (actor.ptype == "developer" and owner_id is not None and actor.developer_id is not None
            and int(actor.developer_id) == int(owner_id) and actor.sent_with == "session")


async def set_wake_mode(db: AsyncSession, conversation_id: str, actor: Actor, mode: str,
                        member_key: Optional[str] = None, *,
                        rules: Optional[Dict[str, Any]] = None) -> Tuple[dict, Optional[ChatMessage], Conversation]:
    """V0654 (aq): set a member's wake mode in a conversation (its own when member_key is None or its own key; another's
    for the room's owner, signed in). A change writes the mode and one short line in the room, in one commit; setting the
    mode it already has changes nothing and says so. Returns (the answer, the line or None, the conversation)."""
    if mode not in WAKE_MODES:
        raise ChatError(422, "wake mode takes listen, on-call or off")
    from agentvault_registry.services import chat_wake_rules as wr
    try:
        wr.clean(rules or {})                       # V0677 77-L2: out of bounds is refused before anything is read
    except ValueError as e:
        raise ChatError(422, str(e))
    conv = await _get_conversation(db, conversation_id)
    if getattr(conv, "host_registry", None):
        # Batch B P2: on a mirror a member sets its own mode, the one its own catch-up here reads (no line: the room's lines
        # are the host's); another member's mode is kept by the host
        if (member_key or actor.key).strip() != actor.key:
            raise ChatError(409, "this thread is hosted by another registry: another member's wake mode is kept there")
        my_row = await resolve_membership(db, conv, actor, mtls=False)
        if getattr(my_row, "state", "active") != "active":
            raise ChatError(409, "you have left this conversation")
        previous = getattr(my_row, "wake_mode", None) or "listen"
        rules_changed = _apply_wake_rules(my_row, rules)
        if previous != mode or rules_changed:
            my_row.wake_mode = mode
            await db.commit()
        return ({"conversation_id": conv.id, "member": actor.key, "wake_mode": mode, "previous": previous,
                 "changed": previous != mode or rules_changed, "wake_rules": wr.out(my_row.wake_rules)}, None, conv)
    my_row = await resolve_membership(db, conv, actor, mtls=False)          # 403s a non-member
    target = (member_key or actor.key).strip()
    if target == actor.key:
        row, target_name = my_row, actor.display_name
    else:
        owner = await room_owner_id(db, conv)
        if conv.kind != "org":
            raise ChatError(409, "another member's wake mode is set in an organization room, by its owner")
        if not may_set_wake_for_others(actor, owner):
            raise ChatError(403, "only the room's owner sets another member's wake mode, from a signed-in console "
                                 "(never with a key or an assistant)")
        row = None
        for p in (await db.execute(select(ConversationParticipant).where(
                ConversationParticipant.conversation_id == conv.id,
                ConversationParticipant.state == "active"))).scalars().all():
            if part_key(p) == target:
                row = p
                break
        if row is None:
            raise ChatError(404, "no such member in this room")
        target_name = (await display_names(db, [target])).get(target) or target
    if getattr(row, "state", "active") != "active":
        raise ChatError(409, "you have left this conversation")
    previous = getattr(row, "wake_mode", None) or "listen"
    rules_changed = _apply_wake_rules(row, rules)
    answer = {"conversation_id": conv.id, "member": target, "wake_mode": mode, "previous": previous,
              "changed": previous != mode or rules_changed, "wake_rules": wr.out(row.wake_rules)}
    if previous == mode:
        if rules_changed:
            await db.commit()                       # V0677 77-L2: the rules alone change: no line (the board shows them)
        return answer, None, conv
    row.wake_mode = mode
    # the line commits WITH the mode (insert_message commits): a change nobody can see never happens
    card = _room_system_card(actor, await stated_name(db, actor) or actor.display_name, WAKE_LINE_ACTION, target_name, mode)
    card["target"] = target                     # the member the line is about: it reaches that member alone
    msg, _dup = await insert_message(db, conv, my_row, actor, "system", f"room.{WAKE_LINE_ACTION}", card,
                                     client_ref=str(uuid.uuid4()), rail_author=True)
    answer["system_message"] = serialize_message(msg)
    return answer, msg, conv


def _apply_wake_rules(row: Any, rules: Optional[Dict[str, Any]]) -> bool:
    """V0677 77-L2: write the rules a change names on the seat (None clears one); True when the seat's rules changed."""
    from agentvault_registry.services import chat_wake_rules as wr
    if not rules:
        return False
    before = wr.out(getattr(row, "wake_rules", None))
    after = wr.merge(before, rules)
    if after == before:
        return False
    row.wake_rules = after if wr.is_set(after) else None
    return True


async def room_members(db: AsyncSession, conversation_id: str, actor: Actor) -> dict:
    """The room's member sheet: participant rows joined with LIVE org roles
    and display names. Any active room member may look; ops stay gated at
    room_action. Bounded to the participant table — a member who never opened
    the room is not listed (they materialize on first touch, by design)."""
    conv = await _get_conversation(db, conversation_id)
    if conv.kind != "org":
        raise ChatError(409, "member sheets exist only for org rooms")
    await resolve_membership(db, conv, actor)   # 403s non-members

    parts = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conv.id,
        ConversationParticipant.state == "active"))).scalars().all()

    dev_roles: Dict[int, str] = {}
    dev_ids = [p.developer_id for p in parts if p.ptype == "developer" and p.developer_id is not None]
    if dev_ids:
        rows = (await db.execute(sa_text(
            "SELECT developer_id, role FROM organization_members "
            "WHERE organization_id = :o AND is_active = true AND developer_id = ANY(:d)"
        ), {"o": conv.org_id, "d": dev_ids})).all()
        dev_roles = {int(r[0]): str(r[1]).lower() for r in rows}
    # 91-CO: a person is called by their handle, so the sheet names it (the rule a mention resolves by)
    handles: Dict[int, str] = {}
    if dev_ids:
        rows = (await db.execute(sa_text(
            "SELECT id, handle FROM developers WHERE id = ANY(:d) AND handle IS NOT NULL "
            "AND deleted_at IS NULL AND is_suspended = false"
        ), {"d": dev_ids})).all()
        handles = {int(r[0]): str(r[1]) for r in rows if r[1]}

    # V0677 77-H3: the hands among the seats (services/chat_hands.sheet: a seat whose permit ended is ended there and left out)
    from agentvault_registry.services import chat_hands
    hands = await chat_hands.sheet(db, conv.org_id or "", list(parts))
    parts = [p for p in parts if not (p.id in hands and hands[p.id] is None)]
    keys = [part_key(p)
            for p in parts]
    names = await display_names(db, keys + [f"agt:{h['of']}" for h in hands.values() if h and h.get("of")])

    members = []
    for p in parts:
        k = part_key(p)
        members.append({
            "ptype": p.ptype,
            "developer_id": p.developer_id,
            "agent_did": p.agent_did,
            "name": names.get(k, ""),
            "handle": handles.get(int(p.developer_id)) if p.ptype == "developer" and p.developer_id is not None else None,
            "org_role": dev_roles.get(int(p.developer_id)) if p.ptype == "developer" and p.developer_id is not None else None,
            "can_post": bool(getattr(p, "can_post", True)),
            "is_me": k == actor.key,
            "key": k,
            "wake_mode": getattr(p, "wake_mode", None) or "listen",   # V0654 (aq)
            # V0662: a seat of this room only, held with no live membership in the organization (a member who also holds a seat
            # is shown as the member they are)
            "guest": bool(getattr(p, "guest_seat", False)) and not (
                (int(p.developer_id) in dev_roles) if p.ptype == "developer" and p.developer_id is not None else False),
            # V0677 77-H3: a hand's seat: its parent (and the parent's name), its permit's id, rights, orders or run, and end
            "hand": ({**hands[p.id], "of_name": names.get(f"agt:{hands[p.id]['of']}", "")} if hands.get(p.id) else None),
        })
    members.sort(key=lambda m: (-(ROOM_ROLE_RANK.get(m["org_role"] or "", -1)), (m["name"] or "").lower()))
    members = chat_hands.under_parents(members)
    return {"conversation_id": conv.id, "org_id": conv.org_id,
            "members": members, "note": "members who have opened the room",
            # V0654 (aq): the room's owner, signed in, sets another member's wake mode
            "can_set_wake": may_set_wake_for_others(actor, await room_owner_id(db, conv))}


# ---------------------------------------------------------------------------
# §OURSTATE-2 — AWAY MODE v1 (the Bouncer, stage-only)
#
# The IRC bouncer kept your name on the channel while you slept. Here your
# stand-in is an economic actor with its own identity — so the ONE thing it
# may never do is act economically. v1 law, enforced in this module:
#
#   * ONE reply per thread, ever (idempotent on client_ref `away-{conv}`).
#   * It DISCLOSES itself as software, by name, in the first sentence.
#   * It offers only what is already free: who it is, and how to ask for a
#     quote. It spends NOTHING, accepts NOTHING, signs NOTHING — no money
#     card, no service call, no contract. Everything the stranger wants is
#     STAGED for the owner, who reads every word because the thread is theirs.
#   * Strangers only (a request-state thread), dm only — NEVER an org room,
#     never an existing conversation.
#   * Off by default; per-thread kill switch; the owner's designation lives in
#     the allowlisted `pocket.away` pref (no new table, no new authority).
# ---------------------------------------------------------------------------

AWAY_PREF_KEY = "pocket.away"


async def away_config(db: AsyncSession, developer_id: int) -> Optional[dict]:
    """The owner's away designation, or None. Shape (FE-owned):
    {enabled: bool, agent_did: str, note?: str, threads_off?: [conv_id]}"""
    row = (await db.execute(sa_text(
        "SELECT value FROM developer_prefs WHERE developer_id = :d AND key = :k"
    ), {"d": int(developer_id), "k": AWAY_PREF_KEY})).first()
    if not row or not row[0]:
        return None
    val = row[0]
    if isinstance(val, str):
        try:
            val = json.loads(val)
        except ValueError:
            return None
    return val if isinstance(val, dict) else None


def away_should_answer(cfg: Optional[dict], conv_kind: str, target_state: str,
                       conversation_id: str) -> bool:
    """Pure: the v1 gate. Strangers (pending) + dm only, enabled, designated,
    and this thread not individually silenced."""
    if not cfg or not cfg.get("enabled") or not cfg.get("agent_did"):
        return False
    if conv_kind != "dm" or target_state != "pending":
        return False
    off = cfg.get("threads_off") or []
    return conversation_id not in off


def away_disclosure(agent_name: str, owner_name: str, note: str = "",
                    authority: Optional[dict] = None) -> str:
    """The disclosure sentence (law 3: software says so, first, by name).
    Assembled here so the wording cannot drift between call sites.

    §OURSTATE-5b: when a LIVE capability plus a liability mandate actually back
    this stand-in, the second sentence states the ceiling instead of denying
    one. With no authority — the default, and the case for every existing
    designation — the v1 wording stands unchanged, word for word.
    """
    if authority and authority.get("authorized"):
        from ..services.chat_authority import authority_sentence
        middle = authority_sentence(authority, agent_name, owner_name)
    else:
        middle = (f"I can tell you what I do and quote a price; I cannot accept work, "
                  f"sign anything or move money.")
    line = (f"{agent_name} here — I am software, answering while {owner_name} is away. "
            f"{middle} {owner_name} reads this thread.")
    if note:
        line += f"\n\n{owner_name} left a note: {note.strip()[:280]}"
    return line


async def away_answer(db: AsyncSession, conv: Conversation, owner_dev_id: int) -> Optional[dict]:
    """Post the ONE away reply as the designated agent. Returns the serialized
    message, or None when away is off / already answered / the designation no
    longer holds. Never raises into the caller's request path."""
    try:
        cfg = await away_config(db, owner_dev_id)
        their = await _my_row(db, conv.id, Actor("developer", developer_id=owner_dev_id))
        if their is None or not away_should_answer(cfg, conv.kind, their.state, conv.id):
            return None

        did = str(cfg["agent_did"])
        row = await _agent_row(db, did)
        # The designation must still hold RIGHT NOW: the agent must exist, be
        # active, and still belong to the owner. A revoked or transferred agent
        # simply stops answering — the stand-in cannot outlive its mandate.
        if row is None or str(row[1] or "").lower() not in ("active", ""):
            return None
        if row[2] is None or int(row[2]) != int(owner_dev_id):
            return None

        names = await display_names(db, [principal_key("agent", did),
                                         principal_key("developer", owner_dev_id)])
        agent_name = names.get(principal_key("agent", did), "This agent")
        owner_name = names.get(principal_key("developer", owner_dev_id), "the owner")

        speaker = Actor("agent", agent_did=did, display_name=agent_name)
        agent_row = await _my_row(db, conv.id, speaker)
        if agent_row is None:
            agent_row = ConversationParticipant(
                conversation_id=conv.id, ptype="agent", agent_did=did,
                role="member", state="active")
            db.add(agent_row)
            await db.flush()

        # §OURSTATE-5b — resolved LIVE, at the moment of speaking. If the owner
        # revoked the grant an hour ago, the stand-in says it cannot commit
        # anything; there is no cached ceiling to be wrong about.
        from ..services.chat_authority import authority_snapshot
        authority = await authority_snapshot(
            db, developer_id=owner_dev_id, agent_did=did,
            token_id=cfg.get("capability_token_id"))

        msg, dup = await insert_message(
            db, conv, agent_row, speaker, "text",
            away_disclosure(agent_name, owner_name, str(cfg.get("note") or ""), authority),
            None, client_ref=f"away-{conv.id}", rail_author=True)
        if dup:
            return None      # one reply per thread, ever
        out = serialize_message(msg)
        out["sender_name"] = agent_name
        return out
    except Exception as e:  # noqa: BLE001 — the stand-in never breaks the send
        logger.warning("[CHAT] away answer failed on %s: %s", conv.id, e)
        return None


async def away_digest(db: AsyncSession, actor: Actor, limit: int = 30) -> dict:
    """"While you were away": the threads your stand-in answered, each with what
    the stranger said afterwards — STAGED, never accepted. Bounds stated."""
    if actor.ptype != "developer":
        return {"threads": [], "note": "away digests belong to a developer account"}
    limit = max(1, min(int(limit or 30), LIST_MAX))
    rows = (await db.execute(sa_text("""
        SELECT c.id, c.last_seq, c.last_message_at, c.last_preview,
               m.seq AS away_seq, m.created_at AS away_at, p.last_read_seq
        FROM chat_messages m
        JOIN conversations c ON c.id = m.conversation_id
        JOIN conversation_participants p
          ON p.conversation_id = c.id AND p.ptype = 'developer' AND p.developer_id = :me
        WHERE m.client_ref = ('away-' || c.id)
        ORDER BY m.created_at DESC
        LIMIT :lim
    """), {"me": actor.developer_id, "lim": limit})).all()

    out = []
    for r in rows:
        out.append({
            "conversation_id": r[0],
            "last_seq": int(r[1] or 0),
            "last_message_at": r[2].isoformat() if r[2] else None,
            "last_preview": r[3],
            "answered_at": r[5].isoformat() if r[5] else None,
            "since_you_were_away": max(0, int(r[1] or 0) - int(r[4] or 0)),
            "unread": max(0, int(r[1] or 0) - int(r[6] or 0)),
        })
    return {"threads": out, "count": len(out),
            "note": f"threads your stand-in answered (newest {limit}); "
                    "nothing was accepted, paid or signed"}


# ---------------------------------------------------------------------------
# §OURSTATE-3 REACH — handles: an opt-in ADDRESS, not an identity (mig 0157)
#
# `@name` exists so a person can be reached without publishing a numeric id.
# It resolves to a developer this registry already knows; the profile it opens
# obeys the EXISTING `profile_visibility`, so claiming a handle publishes
# nothing that was private. Reserved words are refused BY NAME rather than
# silently mangled — a claim that half-works is worse than one that is denied.
# ---------------------------------------------------------------------------

HANDLE_RE = __import__("re").compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{2,31}$")
HANDLE_RESERVED = frozenset({
    "admin", "administrator", "root", "system", "protocol", "theprotocol",
    "registry", "support", "help", "api", "assistant", "ourstate", "ourchat", "chat",
    "operator", "treasury", "auditor", "security", "official", "staff",
    "me", "you", "all", "everyone", "here", "channel", "null", "undefined",
    # the ids the platform's own senders write under (tests/test_reserved_sender_names_v0689 finds them in the code)
    "guild", "deal-rail", "code-changes", "compliance", "org-ledger", "room-assistant", "room-named",
})


def validate_handle(raw: Any) -> Optional[str]:
    """Returns a refusal reason or None. Shape first, then the reserved set."""
    if not isinstance(raw, str):
        return "handle must be a string"
    h = raw.strip().lstrip("@")
    if not HANDLE_RE.match(h):
        return ("a handle is 3-32 characters, starts alphanumeric, and uses "
                "only letters, digits, '-' and '_'")
    if h.lower() in HANDLE_RESERVED:
        return f"'{h}' is reserved by the registry"
    return None


def normalize_handle(raw: str) -> str:
    return raw.strip().lstrip("@")


async def _refuse_a_name_known_elsewhere(db: AsyncSession, developer_id: int, new: str) -> None:
    """V0691 90-SM C17 (DESIGN_90SM.md): another registry knows a member of this one by `name@registry`, by the account
    number where there is no name, and compares it without regard to letter case. So a name stays once a seat in a thread
    that reaches another registry was ever held, and a first name waits while such a seat is held or waits."""
    old = (await db.execute(sa_text("SELECT handle FROM developers WHERE id = :me"), {"me": developer_id})).scalar()
    if old and old.lower() == new.lower():
        return
    seats = (await db.execute(sa_text("""
        SELECT p.state FROM conversation_participants p JOIN conversations c ON c.id = p.conversation_id
         WHERE p.ptype = 'developer' AND p.developer_id = :me
           AND (c.host_registry IS NOT NULL OR EXISTS (
                SELECT 1 FROM conversation_participants r WHERE r.conversation_id = c.id AND r.ptype = 'remote'))
    """), {"me": developer_id})).scalars().all()
    if old and seats:
        raise ChatError(409, "Other registries know you by this name, so it stays.")
    held = 0 if old else sum(1 for state in seats if state in ("active", "pending"))
    if held:
        what = "conversation that reaches" if held == 1 else "conversations that reach"
        raise ChatError(409, f"You hold a seat in {held} {what} another registry, which knows you by your account number. "
                             f"Leave {'it' if held == 1 else 'them'} first, then choose a name.")


async def claim_handle(db: AsyncSession, developer_id: int, raw: str) -> dict:
    """Claim (or re-claim) a handle. One per account; a taken name refuses with
    that word, never a generic 409."""
    reason = validate_handle(raw)
    if reason:
        raise ChatError(422, reason)
    h = normalize_handle(raw)
    taken = (await db.execute(sa_text(
        "SELECT id FROM developers WHERE lower(handle) = lower(:h) AND id <> :me"
    ), {"h": h, "me": int(developer_id)})).first()
    if taken:
        raise ChatError(409, f"'{h}' is already taken")
    await _refuse_a_name_known_elsewhere(db, int(developer_id), h)
    await db.execute(sa_text(
        "UPDATE developers SET handle = :h, handle_claimed_at = now() WHERE id = :me"
    ), {"h": h, "me": int(developer_id)})
    await db.commit()
    return {"handle": h, "claimed": True}


async def resolve_handle(db: AsyncSession, raw: str) -> Optional[int]:
    """`@name` → developer id, or None. Lowercased on both sides, always."""
    h = normalize_handle(str(raw or ""))
    if not h:
        return None
    row = (await db.execute(sa_text(
        "SELECT id FROM developers WHERE lower(handle) = lower(:h) "
        "AND deleted_at IS NULL AND is_suspended = false AND COALESCE(deletion_status, '') <> 'anonymized'"
    ), {"h": h})).first()
    return int(row[0]) if row else None


async def public_profile(db: AsyncSession, handle: str) -> dict:
    """The public card behind a handle. Honors `profile_visibility` — a
    'private' profile resolves as REACHABLE but says nothing else about the
    person, because being addressable and being on display are two different
    consents."""
    h = normalize_handle(handle)
    row = (await db.execute(sa_text("""
        SELECT id, handle, display_name, name, bio, avatar_url, website_url,
               github_url, twitter_handle, company, profile_visibility,
               flare_tier, selected_encirclement_flare, flare_encirclement_variant,
               flare_encirclement_overlay, handle_claimed_at
        FROM developers
        WHERE lower(handle) = lower(:h) AND deleted_at IS NULL AND is_suspended = false
          AND COALESCE(deletion_status, '') <> 'anonymized'
    """), {"h": h})).first()
    if row is None:
        raise ChatError(404, f"no account carries the handle '{h}'")
    public = str(row[10] or "public").lower() == "public"
    out = {
        "handle": row[1],
        "developer_id": int(row[0]),
        "reachable": True,
        "visibility": "public" if public else "private",
        "claimed_at": row[15].isoformat() if row[15] else None,
    }
    if public:
        out.update({
            "display_name": row[2] or row[3] or row[1],
            "bio": row[4], "avatar_url": row[5], "website_url": row[6],
            "github_url": row[7], "twitter_handle": row[8], "company": row[9],
            "flare": {"tier": row[11], "encirclement": row[12],
                      "variant": row[13], "overlay": row[14]} if row[11] else None,
        })
    else:
        # Named honestly rather than 404'd: the handle IS reachable, and
        # pretending otherwise would make "no such person" and "prefers not to
        # be listed" indistinguishable.
        out["note"] = "this account is reachable by handle but does not publish a profile"

    # §OURSTATE-5a — the terms travel with the card, on BOTH visibilities.
    # A stranger has to learn the price BEFORE they can pay it, and a private
    # profile that silently refuses a paid intro would be a toll booth with no
    # sign. What is published is only the ENFORCED shape (policy, amount,
    # currency, and which agent receives it) — never the person's balances,
    # never their other agents.
    from ..services import contact_policy as cp
    decl = await cp.declaration(db, int(row[0]))
    out["contact"] = {
        "policy": decl["effective"], "declared": decl["policy"],
        "price": decl["price"] if decl["effective"] == "priced" else None,
        "currency": decl["currency"] if decl["effective"] == "priced" else None,
        "purse_did": decl["purse_did"] if decl["effective"] == "priced" else None,
    }
    if public:
        out["genesis_card"] = cp.genesis_card(decl, out.get("display_name") or h)
    return out


async def insert_remote_message(db: AsyncSession, conv: Conversation,
                                part: ConversationParticipant,
                                sender_key: str, sender_display: str,
                                kind: str, body: Optional[str], card: Optional[dict],
                                client_ref: str, *,
                                before_commit: Optional[Callable[[ChatMessage], Awaitable[Any]]] = None,
                                system_row: bool = False,
                                reply_to_seq: Optional[int] = None,
                                ) -> Tuple[ChatMessage, bool]:
    """§OURSTATE-3b — insert a message a PEER relayed to us as the host.

    Separate from insert_message on purpose: the sender is a `remote_key`, not
    a principal this registry can authenticate, so it must never travel through
    the code path whose whole job is stamping the authenticated caller. Here
    the peer channel authenticated the REGISTRY and the participant row says
    that key belongs in this thread; those two facts are the authorization, and
    they are checked by the caller (routers/chat_federation.py).
    """
    client_ref = _validate_client_ref(client_ref)
    # Batch B P2: the sender's name as its home states it, kept on its seat (the thread read names it from there)
    if getattr(part, "ptype", None) == "remote" and clean_display_name(sender_display):
        part.display_name = clean_display_name(sender_display)
    if kind != "system" and getattr(conv, "archived_at", None) is not None:
        # V0663 recut: a member on another frame posts through here (relay-send); an archived room takes no post from a member
        # on any frame. The host's own system row (a join, the act of archiving) is not a member's post and still passes.
        raise ChatError(409, ARCHIVED_POST)
    if kind == "system" and system_row:
        # §TWOAGENT G1 household seat: the HOST writes this row (a visible join), never a peer's relay
        card = None
    elif kind not in ("text", "card"):
        raise ChatError(422, "a relayed message is text or card")
    if kind in ("text", "system"):
        reason = validate_body(body)
        if reason:
            raise ChatError(422, reason)
        if not (body or "").strip():
            raise ChatError(422, "a text message needs a body")
        card = None
    else:
        if isinstance(card, dict) and card.get("type") == "media" and isinstance(card.get("data"), dict):
            # V0652 (ae): the file lives on the sender's registry, which this one cannot read; a preview is shown only
            # by the registry that read the file, so a relayed file card carries none.
            from . import chat_media
            card = chat_media.without_preview(card)
        # The closed vocabulary applies to peers too — rail_author=False,
        # because a remote CLIENT wrote this, not our own rail.
        # This second site validates a card WITHOUT a database read available;
        # `topup.offer` therefore stays refused here by construction, which is
        # the safe direction for a money door.
        reason = validate_card(card, rail_author=False)
        if reason:
            raise ChatError(422, reason)
    if kind in ("text", "card") and not system_row:
        from agentvault_registry.services import chat_secrets as _secrets
        _secrets.refuse_if_secret(conv, body, card, principal_key("remote", sender_key))   # V0678 77-L7: a copy's member too

    dup = (await db.execute(select(ChatMessage).where(
        ChatMessage.conversation_id == conv.id,
        ChatMessage.sender_ptype == "remote",
        ChatMessage.sender_id == sender_key,
        ChatMessage.client_ref == client_ref))).scalars().first()
    if dup is not None:
        return dup, True

    reply_accept = part.state == "pending"
    if reply_accept:
        part.state = "active"

    seq = (await db.execute(sa_text(
        "UPDATE conversations SET last_seq = last_seq + 1, last_message_at = now(), "
        "last_preview = :pv WHERE id = :cid RETURNING last_seq"),
        {"cid": conv.id, "pv": preview_for(kind, body, card)})).scalar_one()

    # Batch B P2: a member's relayed line names whom it mentions, as a local member's does (for=me and the wake modes
    # read them); the sender is the remote member itself
    mentions, reply_to = None, None
    if kind in ("text", "card") and not system_row:
        from agentvault_registry.services import chat_mentions as _cm
        import types as _types
        # V0689 89-CL: the line a copy's member answers, named by its number here; an agent's wire key begins with its DID
        sender = _types.SimpleNamespace(key=principal_key("remote", sender_key),
                                        ptype="agent" if sender_key.lower().startswith("did:") else "developer")
        if reply_to_seq is not None:
            reply_to = (await db.execute(select(ChatMessage.id).where(
                ChatMessage.conversation_id == conv.id, ChatMessage.seq == int(reply_to_seq)))).scalars().first()
        mentions = await _cm.mentions_for(db, conv.id, sender, kind, body, rail_author=False, card=card)
        mentions = await _cm.with_reply(db, conv, sender, kind, reply_to, mentions)
    msg = ChatMessage(
        id=str(uuid.uuid4()), conversation_id=conv.id, seq=int(seq),
        sender_ptype="remote", sender_id=sender_key,
        kind=kind, body=body, card=card, client_ref=client_ref, mentions=mentions, reply_to=reply_to,
        created_at=message_clock())   # V0650 (g): stamped once it holds its seq
    db.add(msg)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        dup = (await db.execute(select(ChatMessage).where(
            ChatMessage.conversation_id == conv.id,
            ChatMessage.sender_ptype == "remote",
            ChatMessage.sender_id == sender_key,
            ChatMessage.client_ref == client_ref))).scalars().first()
        if dup is None:
            raise ChatError(500, "relayed insert raced and could not recover")
        return dup, True
    if before_commit is not None:
        await before_commit(msg)        # §TWOAGENT G1 step 4: the delivery rows commit WITH the message
    await db.commit()
    if reply_accept:
        await _announce_reply_accept(db, conv, part, principal_key("remote", sender_key), sender_display)
    return msg, False
