"""What a peer's replication reports, per peer frame (V0677 77-S2).

The copy of a peer's events is each frame's own early warning, never the source of a verdict. These facts say whether
the copy is moving and how far behind it is:
  position_seq           the peer seq the copy holds up to (cross_frame_peers.last_seq, which moves only after a batch
                         was stored: replication_cursor.next_cursor)
  newest_event_at        the newest stored event's own timestamp (cross_frame_peers.last_timestamp)
  lag_seconds            now minus newest_event_at. A quiet peer's lag grows as well: it reads "nothing new arrived",
                         which a stopped copy and a peer that wrote nothing both are
  last_stored_batch_at   when the poller last stored a fetched batch
  store_failures         fetched batches the poller could not store (the position stayed and the batch is asked again)
The first three come from the peer row, which every worker reads. The last two are held by the worker that polls and
shared through Redis; None means they could not be read, which is not 0.

Pure on purpose: no database, no network, no clock (the caller passes `now`), so the rule can be tested without a store.
"""
from datetime import datetime, timezone
from typing import Dict, Iterable, Optional


def _utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def lag_seconds(now: datetime, newest: Optional[datetime]) -> Optional[float]:
    """Seconds from the newest stored event's own timestamp to now; None when no event was stored (unknown, not 0).

    Not clamped: a negative value says the peer's clock is ahead of this one.
    """
    newest = _utc(newest)
    if newest is None:
        return None
    return (_utc(now) - newest).total_seconds()


def _iso_from_unix(value) -> Optional[str]:
    try:
        return datetime.fromtimestamp(float(value), tz=timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def peer_facts(peers: Iterable, failures: Optional[Dict[str, int]], last_stored: Optional[Dict[str, float]],
               now: datetime) -> Dict[str, dict]:
    """The facts per peer frame id. `peers` are cross_frame_peers rows (frame_id, status, last_seq, last_timestamp);
    `failures` and `last_stored` (unix seconds) are the poller's shared state, or None when it could not be read.

    The peer's URL is not part of the answer: the facts are labelled by the frame id only.
    """
    out: Dict[str, dict] = {}
    for p in peers or ():
        fid = getattr(p, "frame_id", None)
        if not fid:
            continue
        newest = _utc(getattr(p, "last_timestamp", None))
        stored_at = None if last_stored is None else last_stored.get(fid)
        out[fid] = {
            "status": getattr(p, "status", None),
            "position_seq": int(getattr(p, "last_seq", 0) or 0),
            "newest_event_at": newest.isoformat() if newest is not None else None,
            "lag_seconds": lag_seconds(now, newest),
            "last_stored_batch_at": _iso_from_unix(stored_at) if stored_at is not None else None,
            "store_failures": None if failures is None else int(failures.get(fid, 0) or 0),
        }
    return out
