"""Where a peer's replication may move to after one batch (V0677 77-S2).

The copy of a peer's events is each frame's own early warning, so it must never skip an event without a trace. The
cursor moves only when the batch was stored. A batch that could not be stored leaves the cursor where it was: the next
poll asks the peer for the same events again, and the insert is idempotent on (frame_id, source_event_id), so asking
twice stores nothing twice.

Each copied event also keeps its seq on the peer (foreign_events.source_seq, V0677 77-S2), so the copy can say which of
the peer's positions it holds, and seq_gaps names the ones it does not.

Pure on purpose: no database, no network, no clock, so the rule can be tested without a store.
"""
from typing import Iterable, List, Optional, Tuple


def event_seq(event) -> Optional[int]:
    """One exported event's seq on its own store, or None when it carries no usable one."""
    if not isinstance(event, dict):
        return None
    try:
        return int(event.get("seq"))
    except (TypeError, ValueError):
        return None


def batch_max_seq(events: Optional[Iterable[dict]]) -> Optional[int]:
    """The highest seq a batch carries, or None when no event in it carries a usable one."""
    best: Optional[int] = None
    for event in events or ():
        n = event_seq(event)
        if n is not None and (best is None or n > best):
            best = n
    return best


def seq_gaps(held: Iterable, after: int, up_to: int) -> List[Tuple[int, int]]:
    """The ranges (first, last), both inclusive, of the window after < seq <= up_to that `held` does not contain.

    `held` is the source seqs the copy holds for one peer frame (read in any order; repeats, None and values outside
    the window are ignored), as `SELECT source_seq FROM foreign_events WHERE frame_id = :f AND source_seq > :after AND
    source_seq <= :up_to` returns them (the partial index idx_foreign_frame_source_seq serves it).

    A gap is a question for the peer, not yet a loss: the peer's seq comes from a sequence, and a number drawn by an
    insert that rolled back (a duplicate idempotency key, for one) is never used. Only the peer's own export for that
    range can say whether a gap is a number it never used or an event the copy lacks.
    """
    lo, hi = int(after), int(up_to)
    if hi <= lo:
        return []
    have = set()
    for value in held or ():
        try:
            n = int(value)
        except (TypeError, ValueError):
            continue
        if lo < n <= hi:
            have.add(n)
    gaps: List[Tuple[int, int]] = []
    expected = lo + 1
    for n in sorted(have):
        if n > expected:
            gaps.append((expected, n - 1))
        expected = n + 1
    if expected <= hi:
        gaps.append((expected, hi))
    return gaps


def next_cursor(last_seq: Optional[int], events: Optional[Iterable[dict]], stored: bool) -> int:
    """The cursor after one batch: the batch's highest seq when the batch was stored, else the cursor unchanged.

    It never moves back, and a batch that carries no seq leaves it where it was.
    """
    last = int(last_seq or 0)
    if not stored:
        return last
    top = batch_max_seq(events)
    return top if top is not None and top > last else last
