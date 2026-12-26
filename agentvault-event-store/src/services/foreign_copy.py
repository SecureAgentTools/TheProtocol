"""87-ES2: which of a peer network's events this store copies, and where its copy may move to.

Today the copy (`foreign_events`) holds every event of every peer from its first one, forever, so it grows with the square of the number of
networks. With `CROSS_FRAME_COPY_MODE=read` a store copies only the event types some reader on this network reads from another network
(`src/foreign_copy_types.json`, written by `scripts/foreign_copy_list.py` from what the registry's readers declare, and checked in CI against the
registry's pinned commit). What was copied stays; nothing is deleted from a copy; a type added to the list later is copied from then on.

THE SWITCH
  CROSS_FRAME_COPY_MODE   `all` (the default, and what an unset or unknown word reads as) copies every event exactly as before this order.
                          `read` copies only the types of the list. An unknown word reads as `all` and says so in the log, and so does a `read`
                          whose list file cannot be read: the unsafe direction of a mistake is a copy that lacks an event, never one that has too many.

WHAT A PEER ANSWERS (routers/events.py, GET /events/export)
  `event_types` (comma separated) is the filter; an older peer ignores it and answers every type. A peer that applied it says so in
  `X-Event-Types-Applied: sha256:<16 hex of the sorted names>;n=<count>`, which this store compares with its own list's: only an equal header makes
  the answer a filtered one. `window` bounds the positions the peer looks at in one request; `X-Scanned-Through-Seq` is how far it looked, and
  with `settled=true` it never passes `X-Settled-Seq` (V0686). A store whose peer did not apply the filter filters the page itself.

WHERE THE POSITION MAY MOVE TO (next_position, pure)
  A page that could not be stored leaves the position. A filtered page moves it to the seq the peer scanned through, which is at or below the
  peer's settled seq, even when no event of the page was kept: a quiet type must not make the next request start from the same place and scan the
  same range again. An unfiltered page moves it to its highest seq, as before. The position never moves back and never passes a seq the peer did
  not say it had looked through.

Pure on purpose (the loader reads one file): no database, no network, no clock, so the rules are testable without a store.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

MODE_ALL = "all"
MODE_READ = "read"
ENV_MODE = "CROSS_FRAME_COPY_MODE"
ENV_FILE = "FOREIGN_COPY_TYPES_FILE"
DEFAULT_FILE = Path(__file__).resolve().parent.parent / "foreign_copy_types.json"

# The types the STORE ITSELF reads from a peer's copy, and where (the third source of scripts/foreign_copy_list.py, beside the registry's reactors and
# modules). The cross-frame audit page counts the bridge events of each peer; the cross-frame reputation projection folds the peers' ReputationChanged.
# A type read here and not named here is not copied on `read`; a type named here and read nowhere any more leaves the list one release later.
STORE_READS_FOREIGN = {
    "ReputationChanged": "routers/projections.py, the cross-frame reputation projection (/projections/cross-frame-reputation)",
    "WrappedTokensMinted": "routers/projections.py, cross_frame_audit: the bridge events counted per peer",
    "WrappedTokensBurned": "routers/projections.py, cross_frame_audit: the bridge events counted per peer",
    "TokensBridgeLocked": "routers/projections.py, cross_frame_audit: the bridge events counted per peer (and its other live name)",
    "TokensBridgeUnlocked": "routers/projections.py, cross_frame_audit: the bridge events counted per peer (and its other live name)",
}

# One event type name: the characters the store's own event types use. A name outside this reaches neither a query string nor SQL.
NAME_RE = re.compile(r"^[A-Za-z0-9_.:\-]{1,100}$")
MAX_TYPES = 300
HEADER_APPLIED = "X-Event-Types-Applied"
HEADER_SCANNED = "X-Scanned-Through-Seq"
HEADER_SETTLED = "X-Settled-Seq"


class CopyListError(Exception):
    """The list file is missing or does not hold a list of valid type names."""


def resolve_mode(raw: Optional[str]) -> Tuple[str, bool]:
    """(mode, recognised). An unset word is `all` and recognised; a word that is neither `all` nor `read` is `all` and not recognised."""
    word = (raw or "").strip().lower()
    if word == "":
        return MODE_ALL, True
    if word in (MODE_ALL, MODE_READ):
        return word, True
    return MODE_ALL, False


def digest(types: Iterable[str]) -> str:
    """sha256 (hex) of the sorted, de-duplicated names joined by newlines: one value for one set, whatever order it came in."""
    return hashlib.sha256("\n".join(sorted(set(types))).encode("utf-8")).hexdigest()


def applied_header(types: Sequence[str]) -> str:
    """The value of X-Event-Types-Applied for a filter of `types`."""
    names = sorted(set(types))
    return f"sha256:{digest(names)[:16]};n={len(names)}"


def parse_types_param(raw: Optional[str]) -> List[str]:
    """The names of a comma separated `event_types` query value; raises ValueError for an empty or invalid one, or one over MAX_TYPES."""
    if raw is None:
        return []
    names = [part.strip() for part in raw.split(",")]
    names = [n for n in names if n != ""]
    if not names:
        raise ValueError("event_types names no type")
    if len(set(names)) > MAX_TYPES:
        raise ValueError(f"event_types names more than {MAX_TYPES} types")
    for name in names:
        if not NAME_RE.match(name):
            raise ValueError(f"not an event type name: {name[:40]!r}")
    return sorted(set(names))


def validate_types(types: object) -> Tuple[str, ...]:
    """The list file's `types` as a sorted tuple; raises CopyListError when it is not a non-empty list of valid names."""
    if not isinstance(types, list) or not types:
        raise CopyListError("`types` must be a non-empty list")
    out = []
    for name in types:
        if not isinstance(name, str) or not NAME_RE.match(name):
            raise CopyListError(f"not an event type name: {str(name)[:40]!r}")
        out.append(name)
    if len(set(out)) != len(out):
        raise CopyListError("`types` holds a name twice")
    if len(out) > MAX_TYPES:
        raise CopyListError(f"`types` holds more than {MAX_TYPES} names")
    return tuple(sorted(out))


def load_types(path: Optional[os.PathLike] = None) -> Tuple[str, ...]:
    """The types of the list file (FOREIGN_COPY_TYPES_FILE, else the file shipped next to this package); raises CopyListError when unreadable."""
    target = Path(path) if path is not None else Path(os.getenv(ENV_FILE) or DEFAULT_FILE)
    try:
        doc = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CopyListError(f"{target}: {exc}") from exc
    if not isinstance(doc, dict):
        raise CopyListError(f"{target}: not an object")
    return validate_types(doc.get("types"))


def effective_copy(raw_mode: Optional[str] = None, path: Optional[os.PathLike] = None) -> Tuple[str, Optional[Tuple[str, ...]], List[str]]:
    """(mode, types, notes) this store copies by now. `types` is None under `all`. `notes` say, in plain words, each reason the answer is
    `all` although `read` was meant (an unknown word, an unreadable list): the caller logs them."""
    mode, recognised = resolve_mode(os.getenv(ENV_MODE) if raw_mode is None else raw_mode)
    notes: List[str] = []
    if not recognised:
        notes.append(f"{ENV_MODE} reads {raw_mode if raw_mode is not None else os.getenv(ENV_MODE)!r}, which is neither 'all' nor 'read': copying everything ('all')")
    if mode != MODE_READ:
        return MODE_ALL, None, notes
    try:
        return MODE_READ, load_types(path), notes
    except CopyListError as exc:
        notes.append(f"{ENV_MODE}=read but the list of types cannot be read ({exc}): copying everything ('all')")
        return MODE_ALL, None, notes


def filter_events(events: Optional[Iterable[dict]], types: Iterable[str]) -> Tuple[List[dict], int]:
    """(the events whose type is on the list, how many were dropped). An event with no type is dropped."""
    wanted = set(types)
    kept: List[dict] = []
    dropped = 0
    for event in events or ():
        if isinstance(event, dict) and event.get("event_type") in wanted:
            kept.append(event)
        else:
            dropped += 1
    return kept, dropped


def answer_applied_filter(headers: Dict[str, str], types: Sequence[str]) -> bool:
    """True only when the peer's answer names exactly the filter this store asked for."""
    got = headers.get(HEADER_APPLIED) or headers.get(HEADER_APPLIED.lower())
    return bool(got) and got == applied_header(types)


def _int(value) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def next_position(last_seq: Optional[int], events: Optional[Iterable[dict]], stored: bool, applied: bool,
                  scanned_through: Optional[int], settled: Optional[int]) -> int:
    """The peer's position after one page.

    `stored` False (the page could not be stored): the position stays. A page the peer filtered (`applied`, with a scanned-through seq): the
    position moves to that seq, never past the peer's settled seq when it named one, never back. Any other page: its highest seq (the rule of
    replication_cursor.next_cursor), the page being unfiltered or filtered here.
    """
    last = int(last_seq or 0)
    if not stored:
        return last
    top = None
    for event in events or ():
        n = _int(event.get("seq")) if isinstance(event, dict) else None
        if n is not None and (top is None or n > top):
            top = n
    through = _int(scanned_through)
    if applied and through is not None:
        bound = _int(settled)
        if bound is not None:
            through = min(through, bound)
        return max(last, through)
    return top if top is not None and top > last else last
