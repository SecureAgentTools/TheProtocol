"""V0674 74-AT (sessionlogs2026/DESIGN_2026-11-23_ROOM_COPY_ATTACHMENTS.md, option 4; the order gwo_f2b9341b7eef27894a3933c3): a file posted in a
cross-registry room reaches the room's copies, fetched on first view, as the registry, over the federation lane, the host checking every fetch.

Nothing is pushed. A room's file lives on its HOST. A member's home keeps a COPY of the room's lines; when a seated member there opens a file the
copy does not hold, the copy asks the host for it (GET /api/v1/federation/chat/rooms/{room}/files/{id}, routers/chat_federation.py), as itself,
with its own SVID, never as the member and never by a link.

THE HOST decides at every fetch (serve_to_copy), in this order, and only the last steps can tell a registry anything about a file:
  1. the asking registry is its client certificate alone (no licence header, no internal secret), bound to exactly ONE active peer row by the
     federation gate's own rule (core.federation_auth.identity_is_peer_row): a frame's registry identity is its trust domain's FRAME row, an
     operator's identity (spiffe://<td>/operator/<op>/...) is the row named <op> and nothing else. An operator sharing a frame's trust domain is
     only itself (the 73-F3 rule), and an identity in this registry's own trust domain that is not one of its operators binds to nothing;
  2. a revoked operator licence refuses (the shared gate's S4 check);
  3. the room is hosted here and does not keep its files on its host (`files_stay_on_host`);
  4. that registry seats at least one CURRENT member of the room (an active remote seat whose home is that same row);
  5. the room's organization allows that registry's region (pack_rules.residency_gate, the compliance packs' residency rule).
  Every "no" so far is ONE answer, 404 NOT_AVAILABLE, the same bytes for a file that exists and one that does not: an outsider learns nothing.
  6. the file is this room's, a live message names it (not deleted, inside the room's window and its organization's enforced one), and its
     bytes are still here: else 410 GONE (only an entitled registry ever sees a 410, and it drops its copy);
  7. the file is within this registry's limits (its size cap, its type allowlist): else the same 404.
  Every fetch is one row in chat_file_fetches (log_fetch, the one writer): served, refused with a fixed reason word, or gone.

THE COPY (file_on_copy, called by the member download route after the seat checks it already makes):
  - fetches only when a seated member opens the file and only if the room does not keep its files on its host (409 STAYS_ON_HOST: the copy
    never asks);
  - reads at most its OWN size cap (copy_max_bytes: 413), and checks the sha256 and the size the message's card names, and the upload type
    rules, before anything is stored or shown (502, nothing kept);
  - keeps the file as an ordinary attachment row under the card's id, its uploader_key `host:<host>` (FETCHED_PREFIX), and serves it through the
    same route as any file: octet-stream, attachment, nosniff, a sandbox CSP. Nothing renders on the registry's origin (the console shows a
    picture from an authenticated blob; a PDF and everything else is a download);
  - drops it (bytes deleted, the row a tombstone) with its message: the host's delete event (chat_fed_events.receive_event), the copy's own
    expiry sweep (chat_retention_sweeper), at view time when no live line names it any more, and on a 410 from the host.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy import text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import ChatFileFetch, Conversation, ConversationParticipant, PeerRegistry
from . import chat_service as cs

logger = logging.getLogger(__name__)

NOT_AVAILABLE = "this file is not available here"
GONE = "this file is no longer available"
STAYS_ON_HOST = "this room keeps its files on its host: they are not copied to other registries"
FETCHED_PREFIX = "host:"
DROP_BATCH = 200


def copy_max_bytes() -> int:
    """The copy's own size cap: its upload cap (CHAT_MEDIA_MAX_BYTES)."""
    from . import chat_media
    return int(chat_media.MAX_BYTES)


def _size_words(n: int) -> str:
    return f"{n // (1024 * 1024)} MB" if n >= 1024 * 1024 else f"{max(1, n // 1024)} KB"


# ── the host ─────────────────────────────────────────────────────────────────────────────────────────────────────────


async def log_fetch(db: AsyncSession, *, conversation_id: Optional[str], attachment_id: str, peer_identity: Optional[str],
                    peer_name: Optional[str], outcome: str, reason: Optional[str]) -> None:
    """The one writer of chat_file_fetches. Committed here: the route reads nothing else it would have to keep."""
    db.add(ChatFileFetch(conversation_id=conversation_id, attachment_id=str(attachment_id)[:64], peer_identity=(peer_identity or None) and peer_identity[:500],
                         peer_name=peer_name, outcome=outcome, reason=reason))
    await db.commit()


async def bind_caller(db: AsyncSession, peer_identity: Optional[str]) -> Tuple[Optional[PeerRegistry], Optional[str]]:
    """(the one ACTIVE peer row the presented registry identity is, None) or (None, the reason word)."""
    from ..core.federation_auth import identity_is_peer_row
    if not peer_identity:
        return None, "no_identity"
    rows = (await db.execute(select(PeerRegistry))).scalars().all()
    bound = [r for r in rows if str(r.status or "").upper() == "ACTIVE" and identity_is_peer_row(peer_identity, r)]
    if len(bound) != 1:
        return None, ("unbound" if not bound else "ambiguous")
    if "/operator/" in peer_identity:
        from fastapi import HTTPException
        from ..core.federation_auth import _assert_operator_license_not_revoked
        try:
            await _assert_operator_license_not_revoked(peer_identity)
        except HTTPException:
            return None, "licence"
    return bound[0], None


async def _seats_a_member(db: AsyncSession, conv: Conversation, row: PeerRegistry) -> bool:
    """Whether the bound row is the home of at least one ACTIVE remote seat of the room (its home address resolves to that same row)."""
    from . import chat_federation as fed
    from .contract_xframe import resolve_peer_name
    seats = (await db.execute(select(ConversationParticipant.remote_key).where(
        ConversationParticipant.conversation_id == conv.id, ConversationParticipant.ptype == "remote",
        ConversationParticipant.state == "active"))).scalars().all()
    homes = set()
    for key in seats:
        parsed = fed.parse_remote_key(fed.canonical_remote_key(key or ""))
        if parsed:
            homes.add(parsed[1])
    for home in homes:
        name = await resolve_peer_name(db, home)
        if name is not None and str(name).casefold() == str(row.name or "").casefold():
            return True
    return False


async def window_hours(db: AsyncSession, conv: Conversation) -> Optional[int]:
    """The room's window: the shorter of its own timer and, on the host, its organization's enforced pack window (a copy keeps the host's
    window as its own timer, chat_federation._follow_pack_window)."""
    hours = [int(conv.retention_hours)] if conv.retention_hours else []
    if not conv.host_registry:
        from . import pack_rules
        try:
            pw = await pack_rules.pack_window_hours(db, conv)
        except Exception:  # noqa: BLE001 - an unreadable pack window leaves the room's own timer in force
            pw = None
        if pw:
            hours.append(int(pw))
    return min(hours) if hours else None


async def live_message_naming(db: AsyncSession, conv: Conversation, attachment_id: str) -> Optional[str]:
    """The id of a live line of this conversation whose media card names the file (not deleted, inside the window), else None."""
    hours = await window_hours(db, conv)
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours) if hours else None
    row = (await db.execute(sa_text(
        "SELECT id FROM chat_messages WHERE conversation_id = :c AND kind = 'card' AND card->>'type' = 'media' "
        "AND card->'data'->>'attachment_id' = :a AND deleted_at IS NULL AND (CAST(:since AS timestamptz) IS NULL OR created_at >= :since) "
        "ORDER BY seq LIMIT 1"), {"c": conv.id, "a": str(attachment_id), "since": since})).first()
    return str(row[0]) if row else None


def _within_limits(att: Dict[str, Any]) -> bool:
    from . import chat_media
    return int(att.get("bytes") or 0) <= int(chat_media.MAX_BYTES) and str(att.get("mime") or "") in chat_media.ALLOWED_MIME


async def serve_to_copy(db: AsyncSession, room_ref: str, attachment_id: str, peer_identity: Optional[str]) -> Tuple[int, Dict[str, Any]]:
    """HOST: (200, the file: path, filename, sha256) or (404 NOT_AVAILABLE | 410 GONE, {detail}). Logs every outcome (see the module's rules)."""
    from . import chat_media

    row, why = await bind_caller(db, peer_identity)
    name = row.name if row is not None else None
    conv: Optional[Conversation] = None

    async def refuse(reason: str) -> Tuple[int, Dict[str, Any]]:
        await log_fetch(db, conversation_id=conv.id if conv is not None else None, attachment_id=attachment_id, peer_identity=peer_identity,
                        peer_name=name, outcome="refused", reason=reason)
        logger.info("[ROOMFILES] refused %s for %s (%s): %s", attachment_id, peer_identity, name, reason)
        return 404, {"detail": NOT_AVAILABLE}

    if row is None:
        return await refuse(why or "unbound")
    conv = (await db.execute(select(Conversation).where(Conversation.id == str(room_ref), Conversation.kind == "room",
                                                        Conversation.host_registry.is_(None)))).scalars().first()
    if conv is None:
        return await refuse("no_room")
    if bool(getattr(conv, "files_stay_on_host", False)):
        return await refuse("stays_on_host")
    if not await _seats_a_member(db, conv, row):
        return await refuse("no_member")
    if conv.org_id:
        from . import pack_rules
        refused = await pack_rules.residency_gate(db, far_registry=row.base_url, rail="chat.file", org_id=conv.org_id, actor=peer_identity,
                                                  detail={"room": conv.id, "attachment": str(attachment_id)})
        if refused is not None:
            return await refuse("residency")
    att = await chat_media.fetch(db, attachment_id)
    if att is None or str(att["conversation_id"]) != str(conv.id):
        return await refuse("not_in_room")
    live = None if att["deleted_at"] else await live_message_naming(db, conv, attachment_id)
    if att["deleted_at"] or live is None or not os.path.exists(att["path"]):
        reason = "removed" if att["deleted_at"] else ("message_gone" if live is None else "not_stored")
        await log_fetch(db, conversation_id=conv.id, attachment_id=attachment_id, peer_identity=peer_identity, peer_name=name,
                        outcome="gone", reason=reason)
        return 410, {"detail": GONE}
    if not _within_limits(att):
        return await refuse("limits")
    sha = (await db.execute(sa_text("SELECT sha256 FROM chat_attachments WHERE id = :i"), {"i": att["id"]})).scalar_one()
    await log_fetch(db, conversation_id=conv.id, attachment_id=attachment_id, peer_identity=peer_identity, peer_name=name,
                    outcome="served", reason=None)
    return 200, {**att, "sha256": sha}


# ── the copy ─────────────────────────────────────────────────────────────────────────────────────────────────────────


async def copies_naming(db: AsyncSession, attachment_id: str) -> List[str]:
    """The copies (rooms another registry hosts) whose live lines carry a media card naming a file this registry does not hold yet."""
    rows = (await db.execute(sa_text(
        "SELECT DISTINCT m.conversation_id FROM chat_messages m JOIN conversations c ON c.id = m.conversation_id "
        "WHERE (m.card->'data'->>'attachment_id') = :a AND m.kind = 'card' AND m.card->>'type' = 'media' AND m.deleted_at IS NULL "
        "AND c.host_registry IS NOT NULL LIMIT 5"), {"a": str(attachment_id)})).all()
    return [str(r[0]) for r in rows]


async def _card_of(db: AsyncSession, conv: Conversation, message_id: str) -> Dict[str, Any]:
    card = (await db.execute(sa_text("SELECT card FROM chat_messages WHERE id = :i"), {"i": message_id})).scalar_one()
    return dict((card or {}).get("data") or {})


async def _tombstone(db: AsyncSession, conversation_id: str, attachment_id: str, *, host: Optional[str] = None) -> None:
    """Drop a fetched file: its bytes deleted, its row a tombstone (a file the copy never held gets a tombstone row, so a view is answered
    without asking again). Not committed: the caller's transaction."""
    from . import chat_media
    att = await chat_media.fetch(db, attachment_id)
    now = dt.datetime.now(dt.timezone.utc)
    if att is None:
        await db.execute(sa_text(
            "INSERT INTO chat_attachments (id, conversation_id, uploader_key, filename, mime, bytes, sha256, storage_path, deleted_at) "
            "VALUES (:i, :c, :u, 'removed', 'application/octet-stream', 0, :s, '', :t) ON CONFLICT DO NOTHING"),
            {"i": str(attachment_id), "c": conversation_id, "u": f"{FETCHED_PREFIX}{host or ''}", "s": f"gone:{attachment_id}"[:64], "t": now})
        return
    if att["deleted_at"]:
        return
    if att["path"]:
        try:
            Path(att["path"]).unlink(missing_ok=True)
        except OSError as e:  # noqa: BLE001
            logger.warning("[ROOMFILES] could not unlink %s: %s", att["path"], e)
    await db.execute(sa_text("UPDATE chat_attachments SET deleted_at = :t WHERE id = :i"), {"t": now, "i": str(attachment_id)})


async def fetched_from(db: AsyncSession, attachment_id: str) -> Optional[str]:
    """The host a copy fetched this file from, or None for a file this registry holds for any other reason."""
    key = (await db.execute(sa_text("SELECT uploader_key FROM chat_attachments WHERE id = :i"), {"i": str(attachment_id)})).scalar_one_or_none()
    return key[len(FETCHED_PREFIX):] if isinstance(key, str) and key.startswith(FETCHED_PREFIX) else None


async def drop_unnamed(db: AsyncSession, conversation_id: Optional[str] = None, limit: int = DROP_BATCH) -> int:
    """Drop the fetched files (of one copy, or of every copy) that no live line names any more. Commits. Returns how many."""
    where = "a.uploader_key LIKE 'host:%' AND a.deleted_at IS NULL"
    params: Dict[str, Any] = {"n": int(limit)}
    if conversation_id:
        where += " AND a.conversation_id = :c"
        params["c"] = conversation_id
    rows = (await db.execute(sa_text(f"SELECT a.id, a.conversation_id FROM chat_attachments a WHERE {where} LIMIT :n"), params)).all()
    dropped = 0
    for aid, cid in rows:
        conv = (await db.execute(select(Conversation).where(Conversation.id == cid))).scalars().first()
        if conv is not None and await live_message_naming(db, conv, aid) is not None:
            continue
        await _tombstone(db, cid, aid)
        dropped += 1
    if dropped:
        await db.commit()
        logger.info("[ROOMFILES] dropped %d fetched file(s) no live line names (%s)", dropped, conversation_id or "every copy")
    return dropped


async def _fetch_from_host(db: AsyncSession, host: str, room_ref: str, attachment_id: str, max_bytes: int) -> Tuple[int, bytes]:
    """(status, body) from the room's host, through the federation lane (the active-peer allowlist and this registry's SVID). Read in chunks
    and given up past `max_bytes` (413)."""
    from . import chat_federation as fed
    target, kwargs, headers = await fed.federation_target(db, host)
    url = f"{target.rstrip('/')}/api/v1/federation/chat/rooms/{room_ref}/files/{attachment_id}"
    got = bytearray()
    try:
        async with fed.peer_client(target, kwargs).stream("GET", url, headers=headers) as r:
            if r.status_code != 200:
                return r.status_code, b""
            async for chunk in r.aiter_bytes():
                got.extend(chunk)
                if len(got) > max_bytes:
                    raise cs.ChatError(413, f"files are limited to {_size_words(max_bytes)} on this registry; this one was not copied here")
    except cs.ChatError:
        raise
    except Exception as e:  # noqa: BLE001
        logger.warning("[ROOMFILES] %s from %s not fetched: %s", attachment_id, host, type(e).__name__)
        raise cs.ChatError(502, "the room's host could not be reached for this file; try again later")
    return 200, bytes(got)


async def file_on_copy(db: AsyncSession, conv: Conversation, attachment_id: str, att: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """COPY, after the member's seat was checked: the file to serve (chat_media.fetch's shape), fetched from the host on its first view.
    `att` is what this registry already holds for the id (None: nothing). Raises cs.ChatError: 404 (no live line names it), 409 (the room
    keeps its files on its host), 410 (gone: dropped here), 413 (over this registry's cap), 502 (the host's bytes are not the card's)."""
    from . import chat_media
    # read once: a rollback below expires the row, and an expired attribute is a lazy load this async session cannot make
    cid, host, ref = str(conv.id), str(conv.host_registry or ""), str(conv.remote_ref or "")
    stays = bool(getattr(conv, "files_stay_on_host", False))
    message_id = await live_message_naming(db, conv, attachment_id)
    if att is not None:
        if att["deleted_at"]:
            raise cs.ChatError(410, "this file was removed")
        if message_id is None:
            await _tombstone(db, cid, attachment_id)
            await db.commit()
            raise cs.ChatError(410, "this file was removed")
        if os.path.exists(att["path"]):
            return att
    if message_id is None:
        raise cs.ChatError(404, "no such attachment")
    if stays:
        raise cs.ChatError(409, STAYS_ON_HOST)
    card = await _card_of(db, conv, message_id)
    want_sha, want_size = str(card.get("sha256") or "").lower(), card.get("bytes")
    same = (await db.execute(sa_text(
        "SELECT id FROM chat_attachments WHERE conversation_id = :c AND sha256 = :s AND deleted_at IS NULL"), {"c": cid, "s": want_sha})).scalar_one_or_none()
    if same is not None:                                  # this copy holds those very bytes in this room already: no host is asked
        held = await chat_media.fetch(db, same)
        if held is not None and os.path.exists(held["path"]):
            return held
    # one fetch per file at a time on this registry: a second viewer waits for the first and is then served from the copy
    await db.execute(sa_text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"roomfile:{attachment_id}"})
    have = await chat_media.fetch(db, attachment_id)
    if have is not None and not have["deleted_at"] and os.path.exists(have["path"]):
        await db.commit()
        return have
    status, data = await _fetch_from_host(db, host, ref, attachment_id, copy_max_bytes())
    if status == 410:
        await _tombstone(db, cid, attachment_id, host=host)
        await db.commit()
        raise cs.ChatError(410, "this file was removed")
    if status != 200:
        await db.rollback()
        raise cs.ChatError(404, NOT_AVAILABLE)
    if hashlib.sha256(data).hexdigest() != want_sha or (isinstance(want_size, int) and len(data) != want_size):
        await db.rollback()
        logger.warning("[ROOMFILES] %s from %s is not the file its card names; nothing kept", attachment_id, host)
        raise cs.ChatError(502, "the room's host sent a file that is not the file its message names; nothing was kept")
    try:
        kept = await chat_media.store_fetched(db, conversation_id=cid, attachment_id=attachment_id, host=host,
                                              filename=str(card.get("name") or "file"), declared_mime=str(card.get("mime") or ""),
                                              data=data, sha256=want_sha)
    except Exception as e:  # noqa: BLE001 - chat_media's refusals are HTTPExceptions; this route speaks ChatError
        await db.rollback()
        status_code = getattr(e, "status_code", None)
        if status_code is None:
            raise
        raise cs.ChatError(502 if int(status_code) == 422 else int(status_code), str(getattr(e, "detail", "") or "the file was refused"))
    await db.commit()
    return await chat_media.fetch(db, kept["attachment_id"])
