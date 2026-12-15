"""V0685 85-B3: a frame of a partner root whose treaty drains stops starting moves on this TEG at once.

Right after a treaty's withdrawal the registry names the trust domains of the partner root's frames here (POST
/api/v1/admin/licence/partner-stop). They are kept in this TEG's database (system_config, key partner_moves_stopped),
each until a time, so every worker refuses their new moves and their reserve reads from the next request on, before its
own copy of the registry's lists has caught up (core/licence_gate reads them every TEG_LICENCE_REFRESH_SECONDS). A stop
only ever refuses more: it never lets anything through, a replay of a move already made is still answered (the FX move
answers replays before it asks), and an entry ends by itself. It is read only for a partner root's frame.
"""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Dict, Iterable, Optional

logger = logging.getLogger(__name__)

STORE_KEY = "partner_moves_stopped"
STOP_SECONDS_DEFAULT = 600
STOP_SECONDS_MIN = 60
STOP_SECONDS_MAX = 3600
MAX_DOMAINS = 64
_TD_RE = re.compile(r"^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$")


def _norm(value) -> str:
    return str(value or "").strip().lower().removeprefix("spiffe://").strip("/")


def _read(db) -> Dict[str, float]:
    from ..database.models import SystemConfig
    raw = db.query(SystemConfig.value).filter(SystemConfig.key == STORE_KEY).scalar()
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
         _tries: int = 0) -> Dict[str, float]:
    """Keep `domains` stopped until now + seconds (clamped to STOP_SECONDS_MIN..STOP_SECONDS_MAX and never shorter than
    floor_seconds(); an entry already kept longer keeps its later end); ended entries are dropped. Returns the map kept (trust domain -> end, epoch seconds).
    Raises on a database error: the caller answers it."""
    from sqlalchemy.exc import IntegrityError
    from ..database.models import SystemConfig
    t = now()
    span = max(STOP_SECONDS_MIN, min(int(seconds), STOP_SECONDS_MAX), floor_seconds())
    kept = {td: end for td, end in _read(db).items() if end > t}
    for item in domains:
        td = _norm(item)
        if td:
            kept[td] = max(kept.get(td, 0.0), t + span)
    value = json.dumps(dict(sorted(kept.items())), sort_keys=True)
    row = db.query(SystemConfig).filter(SystemConfig.key == STORE_KEY).first()
    try:
        if row is None:
            db.add(SystemConfig(key=STORE_KEY, value=value))
        else:
            row.value = value
        db.commit()
    except IntegrityError:   # another worker kept its list first: merge again on top of it (a few times at most)
        db.rollback()
        if _tries >= 3:
            raise
        return stop(db, list(kept), span, now=now, _tries=_tries + 1)
    return kept


def refusal(db, trust_domain: Optional[str], *, now=time.time) -> Optional[str]:
    """Why a partner root's frame may not start a move or read here now: its stop has not ended. None otherwise. A list
    that cannot be read refuses (the caller is a partner root's frame: fail closed)."""
    td = _norm(trust_domain)
    if not td:
        return None
    try:
        end = _read(db).get(td)
    except Exception as exc:  # noqa: BLE001  fail closed
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
        return f"this TEG's stop list could not be read ({type(exc).__name__})"
    if end is not None and end > now():
        return (f"{td}'s treaty with this frame drains or has ended: its registry stopped its new moves here until "
                f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(end))}; a move it already made is still answered")
    return None


__all__ = ["STORE_KEY", "STOP_SECONDS_DEFAULT", "floor_seconds", "valid_domains", "stop", "refusal"]
