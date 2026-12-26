"""87-ES2: the points from which a peer's copy is partial (cross_frame_copy_points), written by the poller and read by the audit page.

A row is appended when this store's copy setting for a peer differs from the last row's: it starts to copy by `read`, goes back to `all`, or its
list changes while it reads. The row carries the peer's position at that moment, so "complete up to here, by this list from here" is a fact of the
store and not of whoever last read the environment. Nothing updates or deletes a row.

`setting_differs` is pure; `record_if_changed` and `facts` take the session.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import select

from ..models.db_models import CrossFrameCopyPointModel
from . import foreign_copy as fc

HISTORY_ROWS = 10


def setting_differs(last_mode: Optional[str], last_sha: Optional[str], mode: str, types: Optional[Sequence[str]]) -> bool:
    """Whether the setting (`mode`, `types`) is not the one the last row records. No row at all and `all`: nothing to record (a complete copy)."""
    sha = fc.digest(types) if (mode == fc.MODE_READ and types) else None
    if last_mode is None:
        return mode == fc.MODE_READ
    return (last_mode, last_sha) != (mode, sha)


async def record_if_changed(db, frame_id: str, mode: str, types: Optional[Sequence[str]], position: int) -> bool:
    """Append a row when the setting changed since the last one. Returns True when it did. The caller commits."""
    last = (await db.execute(
        select(CrossFrameCopyPointModel).where(CrossFrameCopyPointModel.frame_id == frame_id)
        .order_by(CrossFrameCopyPointModel.id.desc()).limit(1)
    )).scalar_one_or_none()
    if not setting_differs(getattr(last, "mode", None), getattr(last, "types_sha", None), mode, types):
        return False
    read = mode == fc.MODE_READ and bool(types)
    db.add(CrossFrameCopyPointModel(
        frame_id=frame_id, mode=mode, from_seq=int(position or 0), at=datetime.now(timezone.utc),
        types=sorted(set(types)) if read else None, types_sha=fc.digest(types) if read else None,
    ))
    return True


def _row_dict(r: Any) -> Dict[str, Any]:
    return {"mode": r.mode, "from_seq": int(r.from_seq), "at": r.at.isoformat() if r.at else None,
            "types_count": len(r.types) if r.types else None, "types_sha": r.types_sha}


async def latest_point(db, frame_id: str) -> Optional[Any]:
    """The newest row of one peer, or None when its copy was never switched."""
    return (await db.execute(
        select(CrossFrameCopyPointModel).where(CrossFrameCopyPointModel.frame_id == frame_id)
        .order_by(CrossFrameCopyPointModel.id.desc()).limit(1)
    )).scalar_one_or_none()


async def facts(db) -> Dict[str, Dict[str, Any]]:
    """Per peer frame: the current point (mode, from which peer seq, since when, by which list) and the last HISTORY_ROWS rows, newest first.

    `partial` is True from the first `read` row on, and stays True after a return to `all`: what was not on the list between the two points is
    missing for good, the history says where. A peer with no `read` row was copied whole; one with no row at all has none of these keys beyond
    `partial: False`.
    """
    rows: List[Any] = (await db.execute(select(CrossFrameCopyPointModel).order_by(CrossFrameCopyPointModel.id.asc()))).scalars().all()
    by_frame: Dict[str, List[Any]] = {}
    for r in rows:
        by_frame.setdefault(r.frame_id, []).append(r)
    out: Dict[str, Dict[str, Any]] = {}
    for fid, rs in by_frame.items():
        newest = rs[-1]
        out[fid] = {
            "partial": any(r.mode == fc.MODE_READ for r in rs),
            "mode": newest.mode,
            "from_seq": int(newest.from_seq),
            "since": newest.at.isoformat() if newest.at else None,
            "types": list(newest.types) if newest.types else None,
            "types_sha": newest.types_sha,
            "history": [_row_dict(r) for r in reversed(rs[-HISTORY_ROWS:])],
        }
    return out
