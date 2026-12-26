"""V0685 85-B3X: this TEG binds every forwarded certificate before a partner root's frame enters its trust bundle.

Before this frame's registry (the invitation rail, or the route the host script calls) imports the bundle of a frame of a
partner root into this frame's SPIRE server, it keeps a hold for that frame's trust domain here (POST
/api/v1/admin/licence/partner-hold). The holds are kept in this TEG's database (system_config, key partner_binding_held:
trust domain -> when it was first held, epoch seconds) and never removed. Every worker reads them every
TEG_PARTNER_HOLD_READ_SECONDS (default 2, from 1 to 30) and binds every forwarded certificate to a CA of its own trust
domain (core/partner_fence.issuer_refusal) while any trust domain is held; once armed (main.py's lifespan arms each
worker before it serves), also before its first good read and whenever its last good read began more than
stale_seconds() ago (twice the read period, and one second): a worker that cannot read the holds binds rather than
guess. A held trust domain is fenced like a partner root's frame (core/partner_fence).

So a hold committed at time t is honoured by every worker from t + stale_seconds() on: a worker whose last good read began
after t has read it, and one whose last good read began before t binds as stale by then. The POST answers how long to
wait for that (ready_in, counted from its answer), and the registry imports the bundle only after that wait and after the
GET answers that the hold is kept and the binding is on. A hold only ever refuses more.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from typing import Dict, Iterable, Optional

logger = logging.getLogger(__name__)

STORE_KEY = "partner_binding_held"
MAX_DOMAINS = 64
# a trust domain first held this recently gets the whole wait again (a hold's first time is taken before its commit)
COMMIT_SLACK_SECONDS = 30.0
_TD_RE = re.compile(r"^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$")
_WARN_WINDOW = 600.0

# this worker's copy: the holds as of when its last good read began (wall clock, epoch seconds)
_STATE: Dict[str, object] = {"held": {}, "read_started": 0.0, "ever_read": False, "last_error": "", "armed": False}
_WARNED: Dict[str, float] = {}


def _norm(value) -> str:
    return str(value or "").strip().lower().removeprefix("spiffe://").strip("/")


def _warn_once(key: str, message: str) -> None:
    t = time.monotonic()
    if t - _WARNED.get(key, -1e9) > _WARN_WINDOW:
        _WARNED[key] = t
        logger.warning(message)


def read_seconds() -> float:
    """How often each worker reads the holds: TEG_PARTNER_HOLD_READ_SECONDS, from 1 to 30 (default 2)."""
    try:
        return min(30.0, max(1.0, float(os.getenv("TEG_PARTNER_HOLD_READ_SECONDS", "2"))))
    except ValueError:
        return 2.0


def stale_seconds() -> float:
    """How old a worker's last good read may be before it binds as if a trust domain were held."""
    return 2 * read_seconds() + 1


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


def _parse(raw) -> Dict[str, float]:
    """The kept map. An entry whose time cannot be read stays held (time 0). Raises when the list is not a map."""
    if not raw:
        return {}
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("the hold list is not a map")
    out: Dict[str, float] = {}
    for k, v in data.items():
        td = _norm(k)
        if td:
            out[td] = float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0
    return out


def _read(db) -> Dict[str, float]:
    from ..database.models import SystemConfig
    return _parse(db.query(SystemConfig.value).filter(SystemConfig.key == STORE_KEY).scalar())


def _session_factory():
    from ..database import db_session
    return db_session.SessionLocal


def read_once(*, session_factory=None, now=time.time) -> bool:
    """One read of the holds (blocking: run it in a thread). On success this worker's copy is the database's as of when
    the read began; a failure keeps the last copy, which goes stale (and so binds) stale_seconds() after the last good
    read began. Never raises."""
    started = now()
    try:
        db = (session_factory or _session_factory())()
        try:
            held = _read(db)
        finally:
            db.close()
    except Exception as exc:  # noqa: BLE001  (a worker that cannot read binds once its copy is stale)
        _STATE["last_error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
        _warn_once("read", f"[TEG-PARTNER] the binding holds could not be read (this worker binds every certificate "
                           f"once its copy is {stale_seconds():.0f} s old): {_STATE['last_error']}")
        return False
    _STATE.update(held=held, read_started=started, ever_read=True, last_error="")
    return True


def arm() -> None:
    """From now on a missing or stale copy of the holds binds every forwarded certificate (main.py's lifespan)."""
    _STATE["armed"] = True


def stale(*, now=time.time) -> bool:
    """True, once armed, before this worker's first good read and when its last good read began more than
    stale_seconds() ago."""
    if not _STATE.get("armed"):
        return False
    if not _STATE.get("ever_read"):
        return True
    return now() - float(_STATE.get("read_started") or 0.0) > stale_seconds()


def held_domains() -> frozenset:
    """The trust domains held, as this worker last read them."""
    try:
        return frozenset(dict(_STATE.get("held") or {}))
    except Exception:  # noqa: BLE001
        return frozenset()


def binding_held(*, now=time.time) -> bool:
    """True while the holds keep this worker binding every forwarded certificate: a trust domain is held, or this
    worker's copy of the holds is missing or stale. Never raises (an error binds)."""
    try:
        return bool(_STATE.get("held")) or stale(now=now)
    except Exception:  # noqa: BLE001  fail closed
        return True


def hold(db, domains: Iterable[str], *, now=time.time, _tries: int = 0) -> Dict[str, float]:
    """Keep `domains` held; an entry already kept keeps its first time. The row is locked while the map is merged, so
    two holds at once both stay. Returns the map kept. Raises on a database error: the caller answers it."""
    from sqlalchemy.exc import IntegrityError
    from ..database.models import SystemConfig
    from ..database.row_locks import locking
    t = now()
    row = locking(db, db.query(SystemConfig).filter(SystemConfig.key == STORE_KEY)).first()
    kept = _parse(row.value if row is not None else None)
    for item in domains:
        td = _norm(item)
        if td and td not in kept:
            kept[td] = t
    value = json.dumps(dict(sorted(kept.items())), sort_keys=True)
    try:
        if row is None:
            db.add(SystemConfig(key=STORE_KEY, value=value))
        else:
            row.value = value
        db.commit()
    except IntegrityError:   # another worker kept the first hold at the same time: merge on top of it
        db.rollback()
        if _tries >= 3:
            raise
        return hold(db, list(kept), now=lambda: t, _tries=_tries + 1)
    return kept


def ready_in(kept: Dict[str, float], domains: Iterable[str], *, committed_at: float) -> float:
    """Seconds after `committed_at` (when the hold was committed) until every worker honours the holds on `domains`: the
    whole stale_seconds() and half a second for a trust domain first held within COMMIT_SLACK_SECONDS of it, else 0."""
    span = 0.0
    for item in domains:
        first = kept.get(_norm(item))
        if first is None or committed_at - first < stale_seconds() + COMMIT_SLACK_SECONDS:
            span = stale_seconds() + 0.5
    return span


def status(*, now=time.time) -> Dict[str, object]:
    """What this worker holds (trust domains and times only)."""
    started = float(_STATE.get("read_started") or 0.0)
    return {"held": {td: int(first) for td, first in sorted(dict(_STATE.get("held") or {}).items())},
            "read_seconds": read_seconds(), "stale_seconds": stale_seconds(),
            "read_seconds_ago": (round(now() - started, 1) if _STATE.get("ever_read") else None),
            "stale": stale(now=now), "last_error": _STATE.get("last_error") or None}


async def read_loop() -> None:
    """Each worker reads the holds every read_seconds() for as long as it runs."""
    while True:
        try:
            await asyncio.to_thread(read_once)
            await asyncio.sleep(read_seconds())
        except asyncio.CancelledError:
            break
        except Exception as exc:  # noqa: BLE001  (the loop outlives any one read)
            _warn_once("loop", f"[TEG-PARTNER] binding hold read loop error: {type(exc).__name__}: {exc}")
            await asyncio.sleep(read_seconds())


__all__ = ["STORE_KEY", "MAX_DOMAINS", "read_seconds", "stale_seconds", "valid_domains", "read_once", "arm", "stale",
           "held_domains", "binding_held", "hold", "ready_in", "status", "read_loop"]
