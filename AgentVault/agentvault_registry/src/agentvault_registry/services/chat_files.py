"""V0690 90-CT (C13): all files of a thread in one list: name, who, when, size, a next page.

One entry per line that carries a file, newest first, under the thread read's own rules: a seat sees only the files of the
lines it may read (not before its floor, not after the line where it stopped, none while it waits to be let in). A line that
was taken back and a file that was removed are not listed. The file itself is fetched as before, by its own route, which
asks again."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy import column, exists, select, table
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import ChatMessage
from . import chat_service as cs
from . import chat_speaker

PAGE_DEFAULT = 40
PAGE_MAX = 100

_ATTACHMENTS = table("chat_attachments", column("id"), column("deleted_at"))    # raw SQL elsewhere: no model


async def list_files(db: AsyncSession, conversation_id: str, actor: "cs.Actor", *, before_seq: Optional[int] = None,
                     limit: int = PAGE_DEFAULT) -> Dict[str, Any]:
    """{"conversation_id", "files": [...newest first], "next_before": the `before_seq` of the next page, or None}."""
    conv = await cs._get_conversation(db, conversation_id)
    my_row = await cs.resolve_reader(db, conv, actor)                    # the thread read's own door
    await cs.require_room_mtls(db, conv, actor)                          # a file is a read
    limit = max(1, min(int(limit or PAGE_DEFAULT), PAGE_MAX))
    out: Dict[str, Any] = {"conversation_id": conv.id, "files": [], "next_before": None}
    if cs.room_seat_waits(conv, my_row):
        return out

    aid = ChatMessage.card["data"]["attachment_id"].as_string()
    q = select(ChatMessage).where(
        ChatMessage.conversation_id == conv.id, ChatMessage.seq > int(my_row.hidden_before_seq or 0),
        ChatMessage.kind == "card", ChatMessage.deleted_at.is_(None),
        ChatMessage.card["type"].as_string() == "media", aid.is_not(None),
        ~exists().where(_ATTACHMENTS.c.id == aid, _ATTACHMENTS.c.deleted_at.is_not(None)))      # a removed file is gone
    if before_seq is not None:
        q = q.where(ChatMessage.seq < int(before_seq))
    window = cs.room_read_window(conv, my_row)
    if window is not None:
        q = q.where(ChatMessage.seq >= window[0], ChatMessage.seq <= window[1])
    rows = list((await db.execute(q.order_by(ChatMessage.seq.desc()).limit(limit + 1))).scalars().all())
    if len(rows) > limit:
        rows = rows[:limit]
        out["next_before"] = int(rows[-1].seq)
    if not rows:
        return out

    data = [(m, (m.card or {}).get("data") or {}) for m in rows]
    names = await cs.display_names(db, [k for k in (cs.sender_key_of(m) for m, _ in data) if k])
    files: List[Dict[str, Any]] = []
    for m, d in data:
        files.append({
            "attachment_id": str(d.get("attachment_id")), "name": str(d.get("name") or "file"), "mime": d.get("mime"),
            "bytes": d.get("bytes"), "seq": int(m.seq), "message_id": m.id,
            "created_at": m.created_at.isoformat() if m.created_at else None,
            "sender_ptype": m.sender_ptype, "sender_id": m.sender_id,
            "sender_name": names.get(cs.sender_key_of(m) or "", "") or cs.system_sender_name(m),
            "conversation_id": conv.id, "sent_by_owner": bool(getattr(m, "sent_by_developer_id", None))})
    await chat_speaker.mark(db, actor, files,                            # for an agent: whose file it would open
                            {m.id: m.sent_by_developer_id for m, _ in data})
    out["files"] = files
    return out
