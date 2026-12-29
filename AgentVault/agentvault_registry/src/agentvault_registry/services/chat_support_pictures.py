"""V0690 90-CT (C19): pictures in a support thread, for the two sides only.

The two sides are the person who filed the ticket and the support desk. A picture is a media line of the ticket's thread
that names the ticket message it belongs to (`support_message_id` on its card), so there is no new table: the person reads
it in the thread like any file there, and the desk, which is no participant of the thread, reads it through the ticket
(routers/support.py, behind admin_support). The ticket stays the record: a picture belongs to a message written on it
first. A support thread takes no line from a client (chat_service.insert_message), so only the rail writes these."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy import column, exists, select, table, text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import ChatMessage, Conversation
from . import chat_media, chat_support
from . import chat_service as cs

PICTURE_MIME = frozenset({"image/png", "image/jpeg", "image/webp", "image/gif"})
PICTURES_MAX = 5
ONLY_PICTURES = "a support thread takes pictures only (PNG, JPEG, WebP or GIF)"

_ATTACHMENTS = table("chat_attachments", column("id"), column("deleted_at"))    # raw SQL elsewhere: no model


def require_picture(mime: Any) -> None:
    if str(mime or "").split(";")[0].strip().lower() not in PICTURE_MIME:
        raise cs.ChatError(400, ONLY_PICTURES)


def line_for(pictures: List[dict]) -> str:
    """The ticket's words for a reply that is only pictures."""
    return ("Picture: " if len(pictures) == 1 else "Pictures: ") + ", ".join(p["filename"] for p in pictures)


async def chosen(db: AsyncSession, conversation_id: str, attachment_ids: Optional[List[str]]) -> List[dict]:
    """The pictures named, each one of THIS thread and still here, in the order given and once each. Asked before anything
    is written, so a refused picture leaves the ticket and the thread as they were."""
    out: List[dict] = []
    for aid in dict.fromkeys(str(a) for a in attachment_ids or []):
        row = (await db.execute(sa_text(
            "SELECT id, filename, mime, bytes, sha256 FROM chat_attachments "
            "WHERE id = :i AND conversation_id = :c AND deleted_at IS NULL"), {"i": aid, "c": conversation_id})).first()
        if row is None:
            raise cs.ChatError(404, "no such picture in this thread")
        require_picture(row[2])
        out.append({"attachment_id": row[0], "filename": row[1], "mime": row[2], "bytes": int(row[3]), "sha256": row[4]})
    return out


async def post(db: AsyncSession, ticket: Any, sender: "cs.Actor", pictures: List[dict], message_id: int,
               *, mark_read: bool) -> None:
    """One media line per picture in the ticket's thread, each naming the ticket message it belongs to. CALL AFTER THE
    TICKET MESSAGE IS COMMITTED."""
    conv = await chat_support.ensure_thread(db, ticket)
    if conv is None:
        return
    for att in pictures:
        card = chat_media.media_card(att)
        card["data"]["support_message_id"] = int(message_id)
        payload = await chat_support._write(db, conv, sender=sender, kind="card", body=None, card=card,
                                            client_ref=f"support-pic:{int(message_id)}:{att['attachment_id']}",
                                            mark_read=mark_read)
        if payload:
            await chat_support._announce(db, conv, sender, payload)


async def _thread_id(db: AsyncSession, ticket_id: int) -> Optional[str]:
    return (await db.execute(select(Conversation.id).where(
        Conversation.dm_pair_key == chat_support.support_pair_key(ticket_id)))).scalar()


async def by_message(db: AsyncSession, ticket_id: int) -> Dict[int, List[dict]]:
    """{ticket message id: its pictures}. A removed picture and a line that was taken back are not among them."""
    conv_id = await _thread_id(db, ticket_id)
    if conv_id is None:
        return {}
    aid = ChatMessage.card["data"]["attachment_id"].as_string()
    rows = (await db.execute(select(ChatMessage).where(
        ChatMessage.conversation_id == conv_id, ChatMessage.kind == "card", ChatMessage.deleted_at.is_(None),
        ChatMessage.card["type"].as_string() == "media",
        ~exists().where(_ATTACHMENTS.c.id == aid, _ATTACHMENTS.c.deleted_at.is_not(None)))
        .order_by(ChatMessage.seq))).scalars().all()
    out: Dict[int, List[dict]] = {}
    for m in rows:
        data = (m.card or {}).get("data") or {}
        mid = data.get("support_message_id")
        if mid is None or str(data.get("mime") or "") not in PICTURE_MIME:
            continue
        out.setdefault(int(mid), []).append({"attachment_id": str(data.get("attachment_id")), "name": str(data.get("name") or ""),
                                             "mime": str(data.get("mime")), "bytes": int(data.get("bytes") or 0)})
    return out


async def sent_picture(db: AsyncSession, ticket_id: int, attachment_id: str) -> Optional[dict]:
    """The file of a picture that was SENT in this ticket's thread, for the desk: {"filename", "path"}, else None."""
    sent = {p["attachment_id"] for pictures in (await by_message(db, ticket_id)).values() for p in pictures}
    if str(attachment_id) not in sent:
        return None
    return await chat_media.held(db, await _thread_id(db, ticket_id), attachment_id)
