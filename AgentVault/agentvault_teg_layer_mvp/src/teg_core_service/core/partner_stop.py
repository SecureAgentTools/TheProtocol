"""V0685 85-B3: a frame of a partner root whose treaty drains stops starting moves on this TEG at once.

Right after a treaty's withdrawal the registry names the trust domains of the partner root's frames here (POST
/api/v1/admin/licence/partner-stop). They are kept in this TEG's database (system_config, key partner_moves_stopped),
each until a time, so every worker refuses their new moves and their reserve reads from the next request on, before its
own copy of the registry's lists has caught up (core/licence_gate reads them every TEG_LICENCE_REFRESH_SECONDS). A stop
only ever refuses more: it never lets anything through, a replay of a move already made is still answered (the FX move
answers replays before it asks), and an entry ends by itself. It is read only for a partner root's frame.

V0686 86-TX: a stop has two kinds. While a treaty winds down, a payout promised before may still run: a move that names
its reservation (core/fx_reservations). Once the treaty has ended (a sever, an emergency withdrawal) the registry says
`ended`: kept under ended_moves, it holds those moves too, and the frame's open reservations are closed with it.
"""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Dict, Iterable, Optional, Tuple

logger = logging.getLogger(__name__)

STORE_KEY = "partner_moves_stopped"
ENDED_KEY = "partner_moves_ended"   # V0686 86-TX: the frames whose treaty has ended, each until a time
STOPPED, ENDED, UNREADABLE = "stopped", "ended", "unreadable"
STOP_SECONDS_DEFAULT = 600
STOP_SECONDS_MIN = 60
STOP_SECONDS_MAX = 3600
MAX_DOMAINS = 64
_TD_RE = re.compile(r"^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$")


def _norm(value) -> str:
    return str(value or "").strip().lower().removeprefix("spiffe://").strip("/")


def _read(db, key: str = STORE_KEY, *, keep: bool = False) -> Dict[str, float]:
    """The map kept under `key`; `keep` holds its row until this transaction ends, for a caller that writes it back."""
    from ..database.models import SystemConfig
    from ..database.row_locks import locking
    asked = db.query(SystemConfig.value).filter(SystemConfig.key == key)
    raw = (locking(db, asked) if keep else asked).scalar()
    if not raw:
        return {}
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("the stop list is not a map")
    return {_norm(k): float(v) for k, v in data.items() if _norm(k) and isinstance(v, (int, float))}


def floor_seconds() -> int:
    """The shortest stop that outlasts every worker's own copy of the registry's lists: until each has read them again
    (TEG_LICENCE_REFRESH_SECONDS), or found its copy too old to let a partner through (TEG_PARTNER_LIST_MAX_AGE_SECONDS).
    At most STOP_SECONDS_MAX."""
    from .licence_gate import partner_max_age, refresh_seconds
    try:
        return int(min(STOP_SECONDS_MAX, partner_max_age() + refresh_seconds()))
    except Exception:  # noqa: BLE001
        return STOP_SECONDS_MAX


def valid_domains(domains: Iterable[str]) -> Optional[str]:
    """None when every entry is a bare trust domain (at most MAX_DOMAINS); else why not. Pure."""
    items = list(domains or [])
    if not items or len(items) > MAX_DOMAINS:
        return f"name 1 to {MAX_DOMAINS} trust domains"
    for item in items:
        td = _norm(item)
        if not _TD_RE.match(td) or ".." in td:
            return f"{str(item)[:80]!r} is not a trust domain"
    return None


def stop(db, domains: Iterable[str], seconds: int = STOP_SECONDS_DEFAULT, *, now=time.time,
         _tries: int = 0, ended: bool = False) -> Dict[str, float]:
    """Keep `domains` stopped until now + seconds (clamped to STOP_SECONDS_MIN..STOP_SECONDS_MAX and never shorter than
    floor_seconds(); an entry already kept longer keeps its later end); ended entries are dropped. Returns the map kept (trust domain -> end, epoch seconds).
    `ended` (V0686 86-TX) keeps them under ENDED_KEY instead, and closes the frames' open reservations in the same
    transaction, under each frame's own lock: a move that names one either took it before or is refused.
    Raises on a database error: the caller answers it."""
    from sqlalchemy.exc import IntegrityError
    from ..database.models import SystemConfig
    domains = list(domains or ())
    store = ENDED_KEY if ended else STORE_KEY
    t = now()
    span = max(STOP_SECONDS_MIN, min(int(seconds), STOP_SECONDS_MAX), floor_seconds())
    if ended:
        from . import fx_reservations
        fx_reservations.close_all(db, [_norm(d) for d in domains])
    kept = {td: end for td, end in _read(db, store, keep=True).items() if end > t}   # two stops at once: the second adds to the first
    for item in domains:
        td = _norm(item)
        if td:
            kept[td] = max(kept.get(td, 0.0), t + span)
    value = json.dumps(dict(sorted(kept.items())), sort_keys=True)
    row = db.query(SystemConfig).filter(SystemConfig.key == store).first()
    try:
        if row is None:
            db.add(SystemConfig(key=store, value=value))
        else:
            row.value = value
        db.commit()
    except IntegrityError:   # another worker kept its list first: merge again on top of it (a few times at most)
        db.rollback()
        if _tries >= 3:
            raise
        return stop(db, list(kept), span, now=now, _tries=_tries + 1, ended=ended)
    return kept


def _held(db, td: str, key: str, *, now=time.time) -> Tuple[Optional[float], Optional[str]]:
    """(until when `td` is stopped under `key`, None); (None, None) when it is not; (None, why) when the list cannot be
    read (the caller is a partner root's frame: fail closed)."""
    try:
        end = _read(db, key).get(td)
    except Exception as exc:  # noqa: BLE001  fail closed
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
        return None, f"this TEG's stop list could not be read ({type(exc).__name__})"
    return (end, None) if end is not None and end > now() else (None, None)


def _drains(td: str, end: float) -> str:
    return (f"{td}'s treaty with this frame drains or has ended: its registry stopped its new moves here until "
            f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(end))}; a move it already made is still answered")


def refusal(db, trust_domain: Optional[str], *, now=time.time) -> Optional[str]:
    """Why a partner root's frame may not start a move or read here now: its stop has not ended. None otherwise. A list
    that cannot be read refuses (the caller is a partner root's frame: fail closed)."""
    td = _norm(trust_domain)
    if not td:
        return None
    end, unreadable = _held(db, td, STORE_KEY, now=now)
    return unreadable or (_drains(td, end) if end is not None else None)


def standing(db, trust_domain: Optional[str], *, now=time.time) -> Tuple[Optional[str], Optional[str]]:
    """V0686 86-TX: (kind, why) of the stop that holds for a partner root's frame: ENDED (nothing new moves, a move that
    names its reservation included), STOPPED (only such a move), UNREADABLE (a list could not be read: nothing, fail
    closed), or (None, None) without one."""
    td = _norm(trust_domain)
    if not td:
        return None, None
    end, unreadable = _held(db, td, ENDED_KEY, now=now)
    if unreadable:
        return UNREADABLE, unreadable
    if end is not None:
        return ENDED, (f"{td}'s treaty with this frame has ended: its registry stopped every new move here; a move it "
                       f"already made is still answered")
    end, unreadable = _held(db, td, STORE_KEY, now=now)
    if unreadable:
        return UNREADABLE, unreadable
    return (STOPPED, _drains(td, end)) if end is not None else (None, None)


__all__ = ["STORE_KEY", "ENDED_KEY", "STOPPED", "ENDED", "UNREADABLE", "STOP_SECONDS_DEFAULT", "floor_seconds",
           "valid_domains", "stop", "refusal", "standing"]
