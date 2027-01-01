"""90-ER (V0690): erase a line of a room for good.

"Take back" (chat_service.delete_message) keeps the text for the record. Erasing removes it: the text, its earlier
versions, the names it mentioned, its preview, its file when no other line uses it, and every kept copy of the words on
this registry (the queue to other registries, the notices, the webhook deliveries). The line keeps its place, its author,
its time and a mark that says who erased it, when and why, with a reason picked from five words and never typed.

Every registry that has the thread does the same to its own rows: the host sends the event `erase` to each, and a
copy that was away gets the mark and never the words. A copy whose registry does not know the event is told to take the
line back instead, and the mark says so. A member of a copy asks the host, which judges.

The author erases their own lines, a person those of their own agents, a room's owner the lines of others in their room,
an administrator of the registry that holds the thread any line. A card that records units, work or a decision, a system
line, a support thread's line, and a party's line under an open dispute are not erased.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import delete as sa_delete
from sqlalchemy import select, text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry.models import ChatCardUpdate, ChatMessage, ChatMessageEdit, ChatPin, Conversation
from agentvault_registry.services import chat_service as cs
from agentvault_registry.services.admin_audit import log_chat_action

logger = logging.getLogger(__name__)

REASONS = ("personal_data", "secret", "insult", "mistake", "other")
MARK_NOTICE = "[erased]"          # what a notice that carried the words shows instead

NOT_HERE = "no such message in this thread"
NOT_YOURS = "only its author, the room's owner or an administrator of this registry can erase this line"
ERASED_ALREADY = "this line is already erased"
OLD_HOST = "the registry that holds this thread cannot erase yet: take your line back instead"
CAPACITIES = ("author", "owner", "admin")
SUPPORT = "a support thread is the desk's record: ask the desk to remove the words from the ticket"
SYSTEM_LINE = "a line the registry wrote is the record of what happened and is not erased"
APPROVAL_CARD = "an approval card is the record of a decision and is not erased"
OTHER_CARD = "only a written line and a shared file can be erased; other cards can be taken back"
DISPUTED = "this line belongs to an open dispute: it can be erased when the dispute has ended"


def backup_days() -> int:
    """For how many days this registry's backups keep a line after it was erased (the sentence before the press says it).
    CHAT_BACKUP_KEEP_DAYS, 0 by default: no number is said, because a number nobody checked would be a promise. Set it only
    after you looked how old your oldest copy of the database AND of the chat's files is."""
    try:
        return max(0, int(os.getenv("CHAT_BACKUP_KEEP_DAYS", "0")))
    except ValueError:
        return 0


def card_type(card: Any) -> str:
    return str(card.get("type") or "") if isinstance(card, dict) else ""


def line_refusal(conv: Any, msg: Any) -> Optional[str]:
    """Why this line cannot be erased, whoever asks; None when it can. Pure."""
    if msg.erased_at is not None:
        return ERASED_ALREADY
    if conv.kind == "support":
        return SUPPORT
    if msg.sender_ptype == "system" or msg.kind == "system" or cs.is_step_line(msg):
        return SYSTEM_LINE
    if msg.kind == "text":
        return None
    if msg.kind == "card" and card_type(msg.card) == "media":
        return None
    if msg.kind == "card" and card_type(msg.card).split(".")[0] in ("approval", "choice"):
        return APPROVAL_CARD
    return OTHER_CARD


async def capacity(db: AsyncSession, conv: Any, msg: Any, actor: "cs.Actor", my_row: Any, is_admin: bool) -> Optional[str]:
    """In which capacity the caller erases this line: "author" (their own, or their own agent's), "owner" (a room's owner,
    another's line), "admin" (an administrator of this registry, which holds the thread); None when they may not."""
    sender = cs.sender_key_of(msg)
    if sender == cs.principal_key(actor.ptype, actor.sender_id):
        return "author"
    if actor.ptype == "developer" and msg.sender_ptype == "agent":
        owner = (await db.execute(sa_text("SELECT creator_developer_id FROM agents WHERE did = :d"), {"d": msg.sender_id})).scalar()
        if owner is not None and int(owner) == int(actor.developer_id):
            return "author"
    if conv.kind in ("room", "org") and my_row is not None and my_row.state == "active" and my_row.role == "owner":
        return "owner"
    if is_admin and actor.ptype == "developer":
        return "admin"
    return None


async def disputed(db: AsyncSession, conv: Any, msg: Any) -> bool:
    """A party's line, written since the card of a disputed order or contract stands in this thread."""
    rows = (await db.execute(sa_text(
        "SELECT d.complainant_did, d.defendant_did, m.seq FROM disputes d "
        "JOIN (SELECT id AS work, announce_message_id AS card FROM guild_work_orders WHERE announce_conversation_id = :c "
        "      UNION ALL SELECT id, announce_message_id FROM contracts WHERE announce_conversation_id = :c) w "
        "  ON w.work = d.guild_order_id OR w.work = d.contract_ref "
        "LEFT JOIN chat_messages m ON m.id = w.card AND m.conversation_id = :c "
        "WHERE d.status <> 'CLOSED'"), {"c": conv.id})).all()
    for complainant, defendant, since in rows:
        if msg.seq < int(since or 0):
            continue
        parties = [d for d in (complainant, defendant) if d]
        people = (await db.execute(sa_text("SELECT creator_developer_id FROM agents WHERE did = ANY(:d)"), {"d": parties})).all()
        keys = {cs.principal_key("agent", d) for d in parties} | {cs.principal_key("developer", p) for (p,) in people if p}
        if cs.sender_key_of(msg) in keys:
            return True
        if msg.sender_ptype == "remote" and any(str(msg.sender_id).startswith(f"{d}@") for d in parties):
            return True
    return False


async def _scrub_outbox(db: AsyncSession, conv_id: str, msg_id: str, seq: int, mark: Dict[str, Any]) -> None:
    """Every queued or kept envelope of the line, delivered ones too: a registry that was away gets the mark and no word of it.
    A line not delivered yet travels as a written line that reads MARK_NOTICE, never as a card without its card: a copy that
    does not know `erased` can then take it, and the take-back that follows finds it."""
    rows = (await db.execute(sa_text(
        "SELECT id, payload FROM chat_federation_outbox WHERE conversation_id = :c AND "
        "(payload->'message'->>'id' = :m OR payload->'event'->>'message_seq' = :s)"), {"c": conv_id, "m": msg_id, "s": str(seq)})).all()
    for row_id, payload in rows:
        doc = dict(payload or {})
        for part in ("message", "event"):
            if isinstance(doc.get(part), dict):
                inner = dict(doc[part])
                for field in ("body", "card", "live_card", "preview"):
                    if field in inner:
                        inner[field] = None
                for field in ("mentions", "mention_names"):
                    if field in inner:
                        inner[field] = type(inner[field])() if isinstance(inner[field], (dict, list)) else None
                if part == "message":
                    inner["kind"], inner["body"] = "text", MARK_NOTICE
                inner["erased"] = mark
                doc[part] = inner
        await db.execute(sa_text("UPDATE chat_federation_outbox SET payload = CAST(:p AS jsonb) WHERE id = :i"),
                         {"p": json.dumps(doc), "i": row_id})


async def _scrub_notices(db: AsyncSession, texts: List[str], moments: List[Any]) -> None:
    """The notices that quoted the line carry no message id: a chat notice with exactly that text, made within ten minutes
    after the line was posted or edited, is the line's."""
    previews = sorted({str(t)[:cs.PREVIEW_LEN] for t in texts if t})
    if not previews:
        return
    for when in moments:
        params = {"t": previews, "a": when, "x": MARK_NOTICE}
        between = "created_at >= CAST(:a AS timestamptz) - interval '5 seconds' AND created_at <= CAST(:a AS timestamptz) + interval '10 minutes'"
        await db.execute(sa_text(f"UPDATE notification_log SET message = :x WHERE type_key LIKE 'chat.%' AND message = ANY(:t) AND {between}"), params)
        await db.execute(sa_text(f"UPDATE notification_feed SET body = :x WHERE type_key LIKE 'chat.%' AND body = ANY(:t) AND {between}"), params)


def _without_line(node: Any, msg_id: str) -> Any:
    """A webhook payload with the words of one message taken out, wherever in it that message stands."""
    if isinstance(node, list):
        return [_without_line(v, msg_id) for v in node]
    if not isinstance(node, dict):
        return node
    out = {k: _without_line(v, msg_id) for k, v in node.items()}
    if out.get("id") == msg_id:
        for field in ("body", "card", "preview"):
            if field in out:
                out[field] = None
        if "mentions" in out:
            out["mentions"] = []
        out["erased"] = True
    return out


async def _scrub_webhooks(db: AsyncSession, msg_id: str) -> None:
    """The kept deliveries of chat.message.received, and a waiting retry: it goes out without the words. A receiver's
    answer can repeat what it was sent, so it goes too."""
    rows = (await db.execute(sa_text(
        "SELECT id, payload FROM webhook_deliveries WHERE event_type LIKE 'chat.%' AND CAST(payload AS text) LIKE :like"),
        {"like": f"%{msg_id}%"})).all()
    for row_id, payload in rows:
        doc = payload if isinstance(payload, (dict, list)) else json.loads(payload)
        await db.execute(sa_text("UPDATE webhook_deliveries SET payload = CAST(:p AS json), response_body = NULL, error_message = NULL "
                                 "WHERE id = :i"), {"p": json.dumps(_without_line(doc, msg_id)), "i": row_id})


# ── what is written after a line's commit: notices and webhooks ──────────────────────
# They go out one person after another, for up to half a minute each, so a line can be erased while they are on their way.
# Each writer asks right before it starts and once more after it has written.

async def line_state(db: AsyncSession, message_id: Any) -> str:
    """"erased", "gone" (taken back) or "stands" (also for a line this registry does not hold). The row is held in share until
    the caller's commit, so an erase that is running is waited for, and one that comes later finds what the caller wrote."""
    if not message_id:
        return "stands"
    row = (await db.execute(sa_text("SELECT deleted_at, erased_at FROM chat_messages WHERE id = :i FOR SHARE"),
                            {"i": str(message_id)})).first()
    if row is None:
        return "stands"
    return "erased" if isinstance(row[1], datetime) else "gone" if isinstance(row[0], datetime) else "stands"


async def still_stands(message_id: Any) -> bool:
    """False when the line was taken back or erased since it was posted: nothing more of it goes out. A read that fails lets
    it go: a slow database does not silence a notice."""
    if not message_id:
        return True
    from agentvault_registry import database
    try:
        async with database.AsyncSessionLocal() as db:
            state = await line_state(db, message_id)
            await db.rollback()
        return state == "stands"
    except Exception as e:  # noqa: BLE001
        logger.warning("[CHAT] whether message %s still stands could not be read: %s", message_id, type(e).__name__)
        return True


async def unquote_if_erased(message: Any) -> None:
    """After a notice was written: when the line was erased meanwhile, what quotes it goes too. A large room is told over many
    minutes, so the window is taken from now as well as from the line's own time."""
    line_id, body = (message or {}).get("id"), (message or {}).get("body")
    if not line_id or not body:
        return
    from agentvault_registry import database
    try:
        async with database.AsyncSessionLocal() as db:
            if await line_state(db, line_id) != "erased":
                return
            posted = str(message.get("created_at") or "")
            moments = [cs.message_clock() - timedelta(seconds=cs.NOTIFY_BOUND_S)]
            if posted:
                moments.append(datetime.fromisoformat(posted))
            await _scrub_notices(db, [body], moments)
            await db.commit()
    except Exception as e:  # noqa: BLE001
        logger.warning("[CHAT] the notice of the erased message %s was not cleared: %s", line_id, type(e).__name__)


def webhook_line_id(event_type: str, data: Any) -> Optional[str]:
    """The line a chat webhook's data carries, or None."""
    if not str(event_type).startswith("chat.") or not isinstance(data, dict) or not isinstance(data.get("message"), dict):
        return None
    return data["message"].get("id")


async def unquoted_delivery(db: AsyncSession, delivery: Any, line_id: Any) -> None:
    """Before a delivery's row is committed: when its line was erased while it was on the way, the row keeps no word of it."""
    if not line_id or await line_state(db, line_id) != "erased":
        return
    delivery.payload = _without_line(delivery.payload, str(line_id))
    delivery.response_body = None
    delivery.error_message = None


async def _drop_file(db: AsyncSession, conv: Any, attachment_id: Optional[str]) -> None:
    """The line's file, when no other live line of the thread names it: its bytes, and its name."""
    if not attachment_id:
        return
    from agentvault_registry.services import chat_room_files
    if await chat_room_files.live_message_naming(db, conv, attachment_id) is not None:
        return
    row = (await db.execute(sa_text("SELECT storage_path FROM chat_attachments WHERE id = :i AND conversation_id = :c"),
                            {"i": attachment_id, "c": conv.id})).first()
    if row is None:
        return
    if row[0]:
        from pathlib import Path
        try:
            Path(row[0]).unlink(missing_ok=True)
        except OSError as e:
            logger.warning("[CHAT] the erased line's file %s could not be removed: %s", attachment_id, e)
    await db.execute(sa_text("UPDATE chat_attachments SET filename = 'erased', sha256 = :s, storage_path = '', "
                             "deleted_at = COALESCE(deleted_at, now()) WHERE id = :i"),
                     {"i": attachment_id, "s": f"gone:{attachment_id}"[:64]})


async def _wipe(db: AsyncSession, conv: Any, msg: Any, *, by_key: str, as_: str, reason: str, when: Any,
                by_author: Optional[bool] = None) -> None:
    """The line's words and every kept copy of them on this registry. The row is locked by the caller. Commits nothing."""
    edits = (await db.execute(select(ChatMessageEdit).where(ChatMessageEdit.message_id == msg.id))).scalars().all()
    in_turn = sorted(edits, key=lambda e: e.rev)         # each wording with the moment it appeared (92-M2's memory asks)
    said = list(zip([e.body_before for e in in_turn] + [msg.body], [msg.created_at] + [e.created_at for e in in_turn]))
    texts = [msg.body] + [e.body_before for e in edits]
    moments = [msg.created_at] + [e.created_at for e in edits]
    attachment = (msg.card or {}).get("data", {}).get("attachment_id") if msg.kind == "card" else None
    msg.body, msg.card, msg.mentions = None, None, None
    msg.deleted_at = when                              # every reader already treats a deleted line as a tombstone
    msg.erased_at, msg.erased_by, msg.erased_as, msg.erase_reason = when, str(by_key)[:320], as_, reason
    for table in (ChatMessageEdit, ChatCardUpdate, ChatPin):
        await db.execute(sa_delete(table).where(table.message_id == msg.id))
    if int(conv.last_seq or 0) == int(msg.seq):
        conv.last_preview = ""
    await db.flush()
    await _scrub_outbox(db, conv.id, msg.id, int(msg.seq), cs.erased_mark(msg)["erased"])
    await _scrub_notices(db, texts, moments)
    await _scrub_webhooks(db, msg.id)
    await _drop_file(db, conv, attachment)
    from agentvault_registry.services import memory_store      # V0692 92-M2: an agent's memory keeps no copy either
    await memory_store.line_erased(db, conversation_id=str(conv.id), message_id=str(msg.id), said=said,
                                   sender_ptype=msg.sender_ptype, sender_id=msg.sender_id,
                                   by_author=as_ == "author" if by_author is None else by_author)


async def _record(db: AsyncSession, msg: Any, *, actor_type: str, actor_id: str, for_agent: Optional[str] = None) -> None:
    """Who, when, which line and which reason word: never the words. A person who erases their agent's line is named for it."""
    details = {"conversation_id": msg.conversation_id, "reason": msg.erase_reason, "as": msg.erased_as}
    if for_agent:
        details["for_agent"] = for_agent
    await log_chat_action(db, action="message_erased", actor_type=actor_type, actor_id=str(actor_id), target_type="chat_message",
                          target_id=msg.id, details=details)


async def _locked(db: AsyncSession, conv_id: str, message_id: str) -> Any:
    """The line, locked: of two erases at the same moment the second reads the first one's mark."""
    return (await db.execute(select(ChatMessage).where(
        ChatMessage.id == str(message_id), ChatMessage.conversation_id == conv_id).with_for_update()
        .execution_options(populate_existing=True))).scalars().first()   # never the copy this session read before the lock


async def erase_message(db: AsyncSession, conversation_id: str, message_id: str, actor: "cs.Actor", reason: Any, *,
                        is_admin: bool = False) -> Tuple[Dict[str, Any], Conversation]:
    """Erase one line for good. Returns (the line as it now reads, the conversation). COMMITS; the caller tells the thread."""
    if reason not in REASONS:
        raise cs.ChatError(422, f"reason is one of: {', '.join(REASONS)}")
    conv = await cs._get_conversation(db, conversation_id)
    my_row = await cs._my_row(db, conv.id, actor)
    if conv.host_registry:
        return await _erase_through_host(db, conv, my_row, str(message_id), actor, reason)
    msg = await _locked(db, conv.id, message_id)
    as_ = await capacity(db, conv, msg, actor, my_row, is_admin) if msg is not None else None
    if as_ is None:
        # a stranger is told what a stranger is told, whether the line exists or not
        if msg is None or my_row is None:
            raise cs.ChatError(404, NOT_HERE)
        raise cs.ChatError(403, NOT_YOURS)
    why = line_refusal(conv, msg)
    if why:
        raise cs.ChatError(409, why)
    if await disputed(db, conv, msg):
        raise cs.ChatError(409, DISPUTED)
    when = cs.message_clock()
    await _wipe(db, conv, msg, by_key=cs.principal_key(actor.ptype, actor.sender_id), as_=as_, reason=reason, when=when)
    await _record(db, msg, actor_type=actor.ptype, actor_id=actor.sender_id,
                  for_agent=msg.sender_id if as_ == "author" and actor.ptype == "developer" and msg.sender_ptype == "agent" else None)
    from agentvault_registry.services import chat_fed_events as fev
    await fev.publish(db, conv, await _event(db, msg, None if as_ == "admin" else await fev.local_actor_key(db, actor)))
    await db.commit()
    return cs.serialize_message(msg), conv


async def _event(db: AsyncSession, msg: Any, actor_key: Optional[str]) -> Dict[str, Any]:
    """What the copies are sent: the mark, never a word. An administrator stays unnamed."""
    return {"type": "erase", "message_seq": int(msg.seq), "at": msg.erased_at.isoformat(), "as": msg.erased_as,
            "reason": msg.erase_reason, "actor": actor_key or ""}


async def _erase_through_host(db: AsyncSession, conv: Any, my_row: Any, message_id: str, actor: "cs.Actor",
                              reason: str, recorded_as: Optional[Tuple[str, str]] = None,
                              as_key: Optional[str] = None) -> Tuple[Dict[str, Any], Conversation]:
    """A thread another registry holds: the host judges and erases; this copy wipes its own rows as soon as the host has
    said yes. A person asks for their agent's line in the agent's name, which is what the host knows the line by."""
    from agentvault_registry.services import chat_fed_events as fev
    msg = (await db.execute(select(ChatMessage).where(
        ChatMessage.id == message_id, ChatMessage.conversation_id == conv.id))).scalars().first()
    if msg is None or my_row is None:
        raise cs.ChatError(404, NOT_HERE)
    if msg.erased_at is not None:
        raise cs.ChatError(409, ERASED_ALREADY)
    asker, for_agent = actor, None
    if actor.ptype == "developer" and msg.sender_ptype == "agent":
        owner = (await db.execute(sa_text("SELECT creator_developer_id FROM agents WHERE did = :d"), {"d": msg.sender_id})).scalar()
        if owner is not None and int(owner) == int(actor.developer_id):
            for_agent = msg.sender_id
            asker = cs.Actor("agent", agent_did=msg.sender_id, display_name=actor.display_name)
    answer = await fev.relay_change(db, conv, asker, msg, "erase", reason=reason, as_key=as_key)
    mark = (answer.get("message") or {}).get("erased") or {}
    msg = await _locked(db, conv.id, message_id)
    if msg.erased_at is None:                            # the host's own event may have come first
        # who the host took the asker for, for the memory's copies: a room's owner who erases another's line is not its author
        by_author = mark.get("by") == "author" if mark.get("by") else cs.sender_key_of(msg) == cs.principal_key(asker.ptype, asker.sender_id)
        await _wipe(db, conv, msg, by_key=cs.principal_key(actor.ptype, actor.sender_id), as_="author", reason=reason,
                    when=fev._parse_dt(mark.get("at")) or cs.message_clock(), by_author=by_author)
        actor_type, actor_id = recorded_as or (actor.ptype, actor.sender_id)
        await _record(db, msg, actor_type=actor_type, actor_id=actor_id,
                      for_agent=for_agent or (msg.sender_id if recorded_as and msg.sender_ptype == "agent" else None))
        await db.commit()
    return cs.serialize_message(msg), conv


async def erase_of_deleted_account(db: AsyncSession, conversation_id: str, message_id: str, actor: "cs.Actor",
                                   account_id: int, *, without_host: bool = False,
                                   as_key: Optional[str] = None) -> Optional[Tuple[Dict[str, Any], Conversation]]:
    """91-DL: a line of a deleted account or of its agent, erased by the account-deletion worker: as its author, for
    "personal_data", by the same rules as any erase. None where the line stays (line_refusal, a party's line under an open
    dispute, already erased). `without_host`: the thread's host does not answer, so this copy loses the words by itself, with
    the same record. `as_key`: the address the line was posted with, for one the copy holds under an address.
    Returns (the line as it now reads, the conversation). COMMITS."""
    conv = await cs._get_conversation(db, conversation_id)
    msg = await _locked(db, conv.id, message_id)
    if msg is None or line_refusal(conv, msg):
        await db.rollback()
        return None
    who = ("system", f"account_deletion_worker:{int(account_id)}")
    if conv.host_registry and not without_host:
        await db.rollback()                             # the host is asked without the row's lock
        conv = await cs._get_conversation(db, conversation_id)
        my_row = await cs._my_row(db, conv.id, actor)
        try:
            return await _erase_through_host(db, conv, my_row, str(message_id), actor, "personal_data", recorded_as=who,
                                             as_key=as_key)
        except cs.ChatError as e:
            if e.detail != ERASED_ALREADY:              # the host has erased it and this copy missed the word
                raise
        msg = await _locked(db, conv.id, message_id)
    elif await disputed(db, conv, msg):
        await db.rollback()
        return None
    await _wipe(db, conv, msg, by_key=cs.principal_key(actor.ptype, actor.sender_id), as_="author", reason="personal_data",
                when=cs.message_clock())
    await _record(db, msg, actor_type=who[0], actor_id=who[1], for_agent=msg.sender_id if msg.sender_ptype == "agent" else None)
    if not conv.host_registry:
        from agentvault_registry.services import chat_fed_events as fev
        await fev.publish(db, conv, await _event(db, msg, await fev.local_actor_key(db, actor)))
    await db.commit()
    return cs.serialize_message(msg), conv


async def erase_for_member(db: AsyncSession, conv: Any, msg: Any, actor_key: str, reason: Any) -> Dict[str, Any]:
    """HOST: a member of another registry asks for their own line (their registry vouches for who asks). The row is locked
    by the caller. Returns the event for the copies; commits nothing."""
    if reason not in REASONS:
        raise cs.ChatError(422, f"reason is one of: {', '.join(REASONS)}")
    me = cs.principal_key("remote", actor_key)
    if cs.sender_key_of(msg) != me:
        raise cs.ChatError(403, NOT_YOURS)
    why = line_refusal(conv, msg)
    if why:
        raise cs.ChatError(409, why)
    if await disputed(db, conv, msg):
        raise cs.ChatError(409, DISPUTED)
    await _wipe(db, conv, msg, by_key=me, as_="author", reason=reason, when=cs.message_clock())
    await _record(db, msg, actor_type="remote", actor_id=actor_key)
    return await _event(db, msg, actor_key)


def wire_mark(told: Any, host: str) -> Dict[str, Any]:
    """The mark a host stated, as this copy keeps it: words outside the two closed lists are not stored."""
    told = told if isinstance(told, dict) else {}
    from agentvault_registry.services import chat_fed_events as fev
    by = told.get("as") or told.get("by")
    return {"when": fev._parse_dt(told.get("at")) or cs.message_clock(),
            "as_": by if by in CAPACITIES else "admin",
            "reason": told.get("reason") if told.get("reason") in REASONS else "other", "by_key": host}


async def apply_to_copy(db: AsyncSession, conv: Any, msg: Any, event: Dict[str, Any], host: str) -> None:
    """RESIDENT: the host erased the line; this copy does the same to its own rows. Commits nothing."""
    await _wipe(db, conv, msg, **wire_mark(event, str(event.get("actor") or "") or host))
    await _record(db, msg, actor_type="registry", actor_id=host)


def taken_back_instead(payload: Any, detail: Any) -> Optional[Dict[str, Any]]:
    """The same delivery as a take-back, when the other registry answered that it knows no `erase`; else None."""
    event = (payload or {}).get("event") or {}
    if event.get("type") != "erase" or "unknown event type 'erase'" not in str(detail):
        return None
    return {**payload, "event": {**event, "type": "delete", "was": "erase"}}


def carries_erase(payload: Any) -> bool:
    """A queued delivery that is an erase, or the take-back made out of one."""
    event = (payload or {}).get("event") or {}
    return "erase" in (event.get("type"), event.get("was"))


def nothing_to_take_back(payload: Any, detail: Any) -> Optional[Dict[str, Any]]:
    """A registry of an earlier release was asked to take back a line it does not hold: the queue sends a thread in its order, so
    that line is not on its way any more. The delivery is finished, and reads as the erase it was; else None."""
    event = (payload or {}).get("event") or {}
    if event.get("was") != "erase" or "has not been delivered here yet" not in str(detail):
        return None
    return {**payload, "event": {**{k: v for k, v in event.items() if k != "was"}, "type": "erase"}}


async def copies_of(db: AsyncSession, conv: Any, msg: Any) -> List[Dict[str, str]]:
    """Where the erase of this line stands on each other registry of the thread, read from the queue's own rows:
    "erased", "taken_back" (there, not erased), "waiting" or "set_aside" (it will not be tried again)."""
    if conv.host_registry or msg.erased_at is None:
        return []
    rows = (await db.execute(sa_text(
        "SELECT peer_base_url, payload->'event'->>'was', delivered_at, dropped_at FROM chat_federation_outbox "
        "WHERE conversation_id = :c AND payload->'event'->>'message_seq' = :s "
        "AND (payload->'event'->>'type' = 'erase' OR payload->'event'->>'was' = 'erase') ORDER BY peer_base_url"),
        {"c": conv.id, "s": str(int(msg.seq))})).all()
    return [{"registry": peer, "state": "set_aside" if dropped else "waiting" if not delivered
             else "taken_back" if was else "erased"} for peer, was, delivered, dropped in rows]
