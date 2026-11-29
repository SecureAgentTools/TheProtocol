"""V0677 77-L2 (DESIGN_2026-11-25_CHAT_LINK.md, part L2; decision 2: the owner's lines and approvals always pass): a seat's wake rules.

Three rules beside a seat's wake mode, each optional, with the console's names and bounds (77-LA's AddSessionPanel):
  * gather_seconds (0..3600): lines that reach the member inside the window after the first one are one wake, at the window's end;
  * budget_per_hour (1..120): at most that many wakes in any hour; a line past the budget waits for the next wake;
  * quiet_hours ("HH:MM-HH:MM", UTC, may cross midnight): no wake inside them.
The room owner's line and an approval or choice card pass all three. A line a rule holds is never dropped: the feed answers empty
with its cursor where it was, and the line comes with the next wake. Pure: the feed and the live delivery call these.
"""
from __future__ import annotations

import datetime
import re
from typing import Any, Dict, Iterable, List, Optional

FIELDS = ("gather_seconds", "budget_per_hour", "quiet_hours")
GATHER_MAX = 3600
BUDGET_MIN, BUDGET_MAX = 1, 120
HOUR_S = 3600
LOG_MAX = BUDGET_MAX
_QUIET = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)$")


def _whole(v: Any, lo: int, hi: int) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi


def clean(changes: Dict[str, Any]) -> Dict[str, Any]:
    """The rules a change names, checked against their bounds (None clears a rule); ValueError names the field out of bounds."""
    out: Dict[str, Any] = {}
    for k, v in (changes or {}).items():
        if k not in FIELDS:
            raise ValueError(f"{k}: not a wake rule ({', '.join(FIELDS)})")
        if v is None:
            out[k] = None
        elif k == "gather_seconds" and not _whole(v, 0, GATHER_MAX):
            raise ValueError(f"gather_seconds: a whole number of seconds from 0 to {GATHER_MAX}")
        elif k == "budget_per_hour" and not _whole(v, BUDGET_MIN, BUDGET_MAX):
            raise ValueError(f"budget_per_hour: a whole number of wakes an hour from {BUDGET_MIN} to {BUDGET_MAX}")
        elif k == "quiet_hours":
            m = _QUIET.match(v) if isinstance(v, str) else None
            if m is None or (m.group(1), m.group(2)) == (m.group(3), m.group(4)):
                raise ValueError("quiet_hours: HH:MM-HH:MM in UTC, two different times (it may cross midnight)")
            out[k] = v
        else:
            out[k] = v
    return out


def out(rules: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The three rules as an answer names them: every field present, None where unset."""
    r = rules if isinstance(rules, dict) else {}
    return {k: r.get(k) for k in FIELDS}


def merge(old: Optional[Dict[str, Any]], changes: Dict[str, Any]) -> Dict[str, Any]:
    """The seat's rules after a change that names only what it changes."""
    new = out(old)
    new.update(clean(changes))
    return new


def is_set(rules: Optional[Dict[str, Any]]) -> bool:
    return any(v is not None for v in out(rules).values())


def quiet_until(quiet: Optional[str], now: datetime.datetime) -> Optional[datetime.datetime]:
    """The end of the quiet window `now` is in (UTC), or None when it is outside it (or there is none)."""
    m = _QUIET.match(quiet) if isinstance(quiet, str) else None
    if m is None:
        return None
    now = now.astimezone(datetime.timezone.utc)
    start = now.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
    end = now.replace(hour=int(m.group(3)), minute=int(m.group(4)), second=0, microsecond=0)
    if start < end:                                   # within a day: 13:00-14:00
        return end if start <= now < end else None
    if now >= start:                                  # across midnight, before it: 22:00-07:00 at 23:00
        return end + datetime.timedelta(days=1)
    if now < end:                                     # across midnight, after it: at 06:59
        return end
    return None


def recent(log: Optional[Iterable[Any]], now: datetime.datetime) -> List[float]:
    """The wakes of the last hour (epoch seconds), oldest first."""
    t = now.timestamp()
    return sorted(float(x) for x in (log or []) if isinstance(x, (int, float)) and not isinstance(x, bool) and t - float(x) < HOUR_S)


def due_at(rules: Optional[Dict[str, Any]], log: Optional[Iterable[Any]], first_line_at: datetime.datetime,
           now: datetime.datetime, *, passing: bool) -> datetime.datetime:
    """When a seat holding lines (the first of them at first_line_at) may wake: now for a passing line (the owner's, an approval)
    or a seat without rules; else the latest of the gather window's end, the budget's next free slot and quiet hours' end."""
    r = out(rules)
    if passing or not is_set(rules):
        return now
    due = now
    if r["gather_seconds"]:
        due = max(due, first_line_at + datetime.timedelta(seconds=int(r["gather_seconds"])))
    if r["budget_per_hour"]:
        woke = recent(log, now)
        if len(woke) >= int(r["budget_per_hour"]):
            free = woke[len(woke) - int(r["budget_per_hour"])] + HOUR_S
            due = max(due, datetime.datetime.fromtimestamp(free, tz=datetime.timezone.utc))
    q = quiet_until(r["quiet_hours"], now)
    if q is not None:
        due = max(due, q)
    return due


def held_now(rules: Optional[Dict[str, Any]], log: Optional[Iterable[Any]], now: datetime.datetime, *, passing: bool) -> bool:
    """The live delivery's question (the hook, a waiting sync's wake): does quiet hours or a spent budget hold this line now?
    The gather window is the feed's (its answer says `held_until`); the hook is a hint to read the feed."""
    if passing or not is_set(rules):
        return False
    r = out(rules)
    if quiet_until(r["quiet_hours"], now) is not None:
        return True
    return bool(r["budget_per_hour"]) and len(recent(log, now)) >= int(r["budget_per_hour"])


def record(log: Optional[Iterable[Any]], now: datetime.datetime) -> List[float]:
    """The seat's wake log after a wake at `now`: the last hour's wakes, at most LOG_MAX."""
    return (recent(log, now) + [now.timestamp()])[-LOG_MAX:]
