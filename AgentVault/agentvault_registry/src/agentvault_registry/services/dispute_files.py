"""V0689 89-CS: a file as evidence in a dispute, under the rules of files in a room (services/chat_media): the same types, the same check that
the contents are what they claim, the same size limit and the same daily limits.

A file is kept once per dispute under its content hash, beside the rooms' files, and its evidence row holds what is known of it under
`stored_file`, a key only the registry writes. Whoever may read the dispute may download it, and only as a download. A row whose file is gone
or cannot be read says so (`available: false`).
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from . import chat_media
from .chat_service import ChatError

logger = logging.getLogger(__name__)

KEY = "stored_file"
DESCRIPTION_MAX = 500
_SHA256 = re.compile(r"[0-9a-f]{64}")


def root() -> Path:
    return chat_media.DATA_ROOT.parent / "dispute_evidence"


def path_of(dispute_id: int, evidence_data: Any) -> Optional[Path]:
    """Where the file of this evidence row is kept, or None when the row names no file of this registry's."""
    stored = evidence_data.get(KEY) if isinstance(evidence_data, dict) else None
    if not isinstance(stored, dict):
        return None
    sha, ext = str(stored.get("sha256") or ""), chat_media.ALLOWED_MIME.get(stored.get("mime"))
    if not ext or not _SHA256.fullmatch(sha):
        return None
    return root() / str(int(dispute_id)) / f"{sha}{ext}"


def shown(dispute_id: int, evidence_data: Any) -> Any:
    """The row as a reader gets it: a file says whether it can still be downloaded."""
    path = path_of(dispute_id, evidence_data)
    if path is None:
        return evidence_data
    return {**evidence_data, KEY: {**evidence_data[KEY], "available": path.is_file() and os.access(path, os.R_OK)}}


async def _used_today(db: AsyncSession, submitter_did: str) -> tuple[int, int]:
    row = (await db.execute(text(
        "SELECT COUNT(*), COALESCE(SUM(CAST(evidence_data -> 'stored_file' ->> 'bytes' AS BIGINT)), 0) FROM evidence "
        "WHERE submitter_did = :d AND evidence_data -> 'stored_file' IS NOT NULL AND created_at > now() - interval '24 hours'"),
        {"d": submitter_did})).first()
    return int(row[0] or 0), int(row[1] or 0)


async def checked(db: AsyncSession, submitter_did: str, filename: str, declared_mime: str, data: bytes) -> Dict[str, Any]:
    """What this file is stored as, or the refusal a room would give it. Nothing is written."""
    try:
        mime = chat_media._checked_type(declared_mime, data)
    except ChatError as e:
        raise HTTPException(e.status_code, detail=e.detail)
    files, used = await _used_today(db, submitter_did)
    if files >= chat_media.DAILY_FILES:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, detail=f"daily limit of {chat_media.DAILY_FILES} files reached")
    if used + len(data) > chat_media.DAILY_BYTES:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                            detail=f"daily upload limit of {chat_media.DAILY_BYTES // (1024 * 1024)} MB reached")
    return {"filename": chat_media.safe_filename(filename), "mime": mime, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def write(dispute_id: int, stored: Dict[str, Any], data: bytes) -> None:
    """Put the bytes where `path_of` looks, before the row that names them. Called under the dispute's lock, after every refusal
    (crud_disputes.add_evidence_to_dispute): a file, once written, is never taken away."""
    path = path_of(dispute_id, {KEY: stored})
    try:
        if path.is_file():
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        part.write_bytes(data)
        os.chmod(part, 0o640)
        part.replace(path)
    except OSError as e:
        logger.error("[DISPUTEFILE] write failed for dispute %s: %s", dispute_id, e)
        raise HTTPException(status.HTTP_507_INSUFFICIENT_STORAGE, detail="this registry could not store the file just now")
