"""§FEDLICENCE (2026-09-28; the cross-TEG cut-off on a revoke): the TEG refuses a federated frame whose
network licence its own registry refuses.

A cross-registry transfer runs registry -> its own TEG -> the peer's TEG (/api/v1/cross-teg/*, through the peer's
nginx-teg), and a TEG accepted any certificate of a domain in TRUSTED_SPIFFE_DOMAINS. So after a licence revoke the
registry lanes refused the frame while the TEG legs still passed (DESIGN_2026-09-28_FEDERATION_LICENCE.md § 10 point 3).

The TEG never evaluates a certificate itself. It copies its registry's verdicts (GET /api/v1/federation/licence/verdicts
on REGISTRY_URL, every TEG_LICENCE_REFRESH_SECONDS) and refuses, in extract_spiffe_from_request, a FOREIGN trust domain
the registry lists as refused while the mode is enforce. The registry's rules hold here too: this TEG's own trust domain
is never checked, a peer the registry could not verify or has not evaluated passes, a failed read keeps the last copy,
and with no copy nobody is refused (a registry outage must never partition the TEGs).

V0682 82-S1 (D33 B): the TEG keeps the copy it holds in its own database (system_config, key
federation_licence_verdicts) whenever the copy changes, and each worker starts from it (main.py's lifespan loads it
before the TEG serves), so a refused frame stays refused from the first request after a restart instead of crossing
until the registry is read. The first good read replaces the kept copy; a missing or unreadable copy, or a database that
cannot be read at start, starts as before (no copy).

V0685 85-B2: the registry's answer also lists the frames of a partner root it holds ACTIVE (`partner`, beside
`refused`, which names every partner root's frame, active or not, so a TEG without the partner fence refuses them all).
A partner root's frame passes the refused list here only while the live list holds it active and TEG_FX_PARTNERS names
it; it moves and reads only while that list is fresh and names it (partner_refusal). The list counts only from a live read of the registry: the copy kept in the
database never carries it, so after a restart no partner passes until the registry has been read; a missing, stale or
unreadable list refuses partners (the opposite of the refused list, which refuses nobody without a copy).
The answer's `binding` names every trust domain the registry holds a partner root's frame row for, in any status: the
partner fence keeps its certificate binding and its route fence on for them while such a row exists, even after the row
leaves ACTIVE (core/partner_fence). It only ever refuses more, so the kept copy carries it.
V0685 85-B3: the answer's `draining` lists the frames of partner roots whose treaty with this frame drains. Like
`partner` it counts only from a live read (the kept copy never carries it). A draining frame passes the refused list
only while the live list naming it is fresh and TEG_FX_PARTNERS names it, so it reaches the FX move to have a move it
already made answered (core/partner_fence); every new move and every reserve read is refused (partner_refusal).
V0685 85-B3X: the answer's `bundle_domains` is the registry's view of this frame's trust bundles by trust domain: the
SHA-256 of each CA certificate, under the trust domain SPIRE filed its bundle under. While a partner is named, the
partner fence binds a forwarded certificate to a CA of its own trust domain only when this view lists that CA there
(core/partner_fence.issuer_refusal). Only a live read carries it (the kept copy never does); an answer without it keeps
the last one, and a view of the wrong shape is set aside with a warning while the rest of the answer applies. The CAs a
live view lists under this frame's own trust domain are kept with the copy (`own_cas`), so a certificate of this frame's
own trust domain is bound to them after a restart before the registry is read (core/partner_fence.own_ca_fingerprints).
V0686 86-TX: the answer's `acts_on` names the treaty acts this frame's registry has switched on, and `draining_until` when
the treaty of each draining frame ends (epoch seconds). A room is reserved for a partner's payout only while a fresh live
read names its act (act_refusal, core/fx_reservations). Like `partner`, both count only from a live read.

TEG_FEDERATION_LICENCE_MODE: follow (default, the registry's mode) | off | observe | enforce.
TEG_PARTNER_LIST_MAX_AGE_SECONDS: how old the live partner list may be (default 180, at least two refresh periods).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

VERDICTS_PATH = "/api/v1/federation/licence/verdicts"
STORE_KEY = "federation_licence_verdicts"   # V0682 82-S1: the copy kept in this TEG's database (system_config)
_MODES = ("off", "observe", "enforce")
_WARN_WINDOW = 600.0

_STATE: Dict[str, Any] = {
    "mode": "off",           # the registry's mode, as last read
    "local": "",             # the registry's own trust domain, as last read
    "refused": frozenset(),  # the trust domains the registry refuses
    "verdicts": {},          # trust domain -> verdict, for the log line and the status block
    "loaded_at": 0.0,        # monotonic time of the last good read (0 = never)
    "last_error": "",
    # V0682 82-S1: "registry" (the last good read) or "stored" (the copy kept in the database, loaded at start);
    # stored_at is when that copy was kept; kept is the content last written or loaded (a write only when it changes)
    "partner": frozenset(),  # V0685 85-B2: the partner root frames the registry holds active, as last read
    "partner_read_at": 0.0,  # monotonic time of the last LIVE read that carried the list (0 = never)
    "binding": frozenset(),  # V0685 85-B2: every partner root frame the registry holds a row of, in any status
    "draining": frozenset(),  # V0685 85-B3: the partner root frames whose treaty drains, as last read live
    "acts_on": frozenset(),   # V0686 86-TX: the treaty acts this frame's registry has switched on, as last read live
    "draining_until": {},     # V0686 86-TX: {trust domain: when its treaty ends, epoch seconds}, as last read live
    "bundle_view": None,     # V0685 85-B3X: {trust domain: SHA-256 of its CAs}, from the last live answer carrying it
    "own_cas": frozenset(),  # V0685 85-B3X: SHA-256 of this frame's own trust domain's CAs, as a live view last listed them
}
_WARNED: Dict[str, float] = {}

try:
    from prometheus_client import Counter as _Counter

    TEG_LICENCE_CROSSINGS_TOTAL = _Counter(
        "teg_federation_licence_crossings_total",
        "Foreign-domain identities seen by the TEG's certificate reader, by the registry's licence verdict and what the "
        "TEG's mode did with them",
        labelnames=["verdict", "outcome"],
    )
except Exception:  # pragma: no cover  (no metrics library: no counter)
    TEG_LICENCE_CROSSINGS_TOTAL = None


def _norm_td(value: Any) -> str:
    return str(value or "").strip().lower().removeprefix("spiffe://").strip("/")


def refresh_seconds() -> float:
    try:
        return max(5.0, float(os.getenv("TEG_LICENCE_REFRESH_SECONDS", "60")))
    except ValueError:
        return 60.0


def effective_mode() -> str:
    """The mode this TEG acts in: TEG_FEDERATION_LICENCE_MODE when it names one, else the registry's (off until read)."""
    override = (os.getenv("TEG_FEDERATION_LICENCE_MODE", "follow") or "follow").strip().lower()
    if override in _MODES:
        return override
    return _STATE["mode"] if _STATE["loaded_at"] else "off"


def _bundle_view_of(raw: Any) -> Optional[Dict[str, frozenset]]:
    """V0685 85-B3X: the registry's view of the trust bundles by trust domain, or None when the answer carries none or
    one of the wrong shape (the last view then stands)."""
    if raw is None:
        return None
    if not isinstance(raw, dict) or not all(isinstance(v, list) for v in raw.values()):
        _warn_once("_view", "[TEG-LICENCE] the registry's view of the trust bundles by trust domain has the wrong "
                            "shape: the last one stands")
        return None
    out: Dict[str, frozenset] = {}
    for k, v in raw.items():
        td = _norm_td(k)
        if td:
            out[td] = frozenset(x.strip().lower() for x in v if isinstance(x, str) and x.strip())
    return out


def bundle_view() -> Optional[Dict[str, frozenset]]:
    """V0685 85-B3X: SHA-256 of each CA by the trust domain SPIRE filed its bundle under, as this TEG's registry last
    answered; None until an answer carried one."""
    return _STATE.get("bundle_view")


def own_cas() -> frozenset:
    """V0685 85-B3X: SHA-256 of the CAs the registry's view last listed under this frame's own trust domain (kept with
    the copy)."""
    return frozenset(_STATE.get("own_cas") or ())


def apply_payload(payload: Any, *, now: float) -> bool:
    """Take the registry's answer. A payload of the wrong shape changes nothing and says so (False). An answer without
    `partner` lists no partner."""
    if not isinstance(payload, dict) or not isinstance(payload.get("verdicts"), dict) \
            or not isinstance(payload.get("refused"), list):
        _STATE["last_error"] = "the registry's answer has no verdicts/refused"
        return False
    if not isinstance(payload.get("partner", []), list):
        _STATE["last_error"] = "the registry's answer has a partner list of the wrong shape"
        return False
    if not isinstance(payload.get("binding", []), list):
        _STATE["last_error"] = "the registry's answer has a binding list of the wrong shape"
        return False
    if not isinstance(payload.get("draining", []), list):
        _STATE["last_error"] = "the registry's answer has a draining list of the wrong shape"
        return False
    view = _bundle_view_of(payload.get("bundle_domains"))
    if view is not None:
        _STATE["bundle_view"] = view
    _local = _norm_td(payload.get("local_trust_domain"))
    if view is not None and _local and view.get(_local):
        _STATE["own_cas"] = frozenset(view[_local])
    elif isinstance(payload.get("own_cas"), list) and not _STATE.get("own_cas"):   # the kept copy's, at a start
        _STATE["own_cas"] = frozenset(x.strip().lower() for x in payload["own_cas"] if isinstance(x, str) and x.strip())
    _STATE["draining"] = frozenset(td for td in (_norm_td(x) for x in payload.get("draining") or []) if td)
    acts, until = payload.get("acts_on"), payload.get("draining_until")   # V0686 86-TX; another shape names none
    _STATE["acts_on"] = frozenset(a.strip().lower() for a in acts if isinstance(a, str) and a.strip()) \
        if isinstance(acts, list) else frozenset()
    _STATE["draining_until"] = {_norm_td(td): float(end) for td, end in until.items()
                                if _norm_td(td) and isinstance(end, (int, float)) and not isinstance(end, bool)} \
        if isinstance(until, dict) else {}
    _STATE["partner"] = frozenset(td for td in (_norm_td(x) for x in payload.get("partner") or []) if td)
    _STATE["binding"] = frozenset(td for td in (_norm_td(x) for x in payload.get("binding") or []) if td)
    mode = str(payload.get("mode") or "off").strip().lower()
    _STATE["mode"] = mode if mode in _MODES else "off"
    _STATE["local"] = _norm_td(payload.get("local_trust_domain"))
    _STATE["refused"] = frozenset(td for td in (_norm_td(x) for x in payload["refused"]) if td)
    _STATE["verdicts"] = {_norm_td(k): str(v) for k, v in payload["verdicts"].items() if _norm_td(k)}
    _STATE["loaded_at"] = now
    _STATE["last_error"] = ""
    return True


def refusal(spiffe_id: Optional[str]) -> Optional[str]:
    """None when this identity may cross, else why not (enforce only). Observe names the crossing and refuses nothing.
    Never raises: a fault here must not decide a money leg."""
    try:
        m = str(spiffe_id or "")
        if not m.startswith("spiffe://"):
            return None
        td = _norm_td(m[len("spiffe://"):].split("/", 1)[0])
        own = {_norm_td(os.getenv("SPIRE_TRUST_DOMAIN")), _STATE["local"]} - {""}
        if not td or td in own:
            return None
        mode = effective_mode()
        if mode not in ("observe", "enforce"):
            return None
        verdict = _STATE["verdicts"].get(td) or "unevaluated"
        refused = td in _STATE["refused"]
        if refused and td in (_STATE.get("partner") or ()):
            # V0685 85-B2: the registry lists every partner root's frame as refused (a TEG without the partner fence
            # must refuse it) and the active ones in its partner list; this TEG lets an active one through only when
            # TEG_FX_PARTNERS names it and the live list naming it is fresh, so the partner fence holds it to the FX
            # routes (core/partner_fence)
            from .partner_fence import active_refusal
            if active_refusal(td) is None:
                refused = False
        elif refused and td in (_STATE.get("draining") or ()):
            # V0685 85-B3: a frame whose treaty drains passes only to have a move it already made answered on the FX
            # move (the partner fence holds it to the FX routes; the routes refuse every new move and every read but, since
            # V0686 86-TX, a payout it holds a reservation for, core/fx_reservations)
            from .partner_fence import draining_refusal
            if draining_refusal(td) is None:
                refused = False
        outcome = ("refused" if mode == "enforce" else "would_refuse") if refused else "allowed"
        if TEG_LICENCE_CROSSINGS_TOTAL is not None:
            try:
                TEG_LICENCE_CROSSINGS_TOTAL.labels(verdict=verdict, outcome=outcome).inc()
            except Exception:  # noqa: BLE001  (a metric never decides a request)
                pass
        if not refused:
            return None
        t = time.monotonic()
        if t - _WARNED.get(td, -1e9) > _WARN_WINDOW:
            _WARNED[td] = t
            logger.warning(f"[TEG-LICENCE] {outcome.upper()}: {m} (trust domain {td}, the registry's licence verdict "
                           f"{verdict}, mode {mode})")
        return f"{td} ({verdict})" if mode == "enforce" else None
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[TEG-LICENCE] check failed, the crossing is not refused by it: {type(exc).__name__}: {exc}")
        return None


def partner_max_age() -> float:
    try:
        value = float(os.getenv("TEG_PARTNER_LIST_MAX_AGE_SECONDS", "180"))
    except ValueError:
        value = 180.0
    return max(value, 2 * refresh_seconds())


def partner_refusal(caller: Optional[str], *, now=time.monotonic) -> Optional[str]:
    """V0685 85-B2: None only while this TEG's live copy of the registry's partner list is fresh and names the caller's
    trust domain (a SPIFFE id or a bare trust domain); else why the partner root's frame may not move or read here.
    Fails closed: an error is a refusal."""
    try:
        raw = str(caller or "")
        td = _norm_td(raw[len("spiffe://"):].split("/", 1)[0] if raw.startswith("spiffe://") else raw)
        if not td:
            return "the caller names no trust domain"
        read_at = float(_STATE.get("partner_read_at") or 0.0)
        if not read_at:
            return f"this TEG has not read its registry's partner list yet, so {td} is no active partner here"
        age = now() - read_at
        limit = partner_max_age()
        if age > limit:
            return (f"this TEG's copy of its registry's partner list is {int(age)} s old (the limit is {int(limit)} s), "
                    f"so {td} is no active partner here")
        if td not in _STATE.get("partner", frozenset()):
            if td in _STATE.get("draining", frozenset()):
                return (f"{td}'s treaty with this frame is draining: no new move starts and nothing is read here; a move "
                        f"it already made is still answered")
            return f"{td} is no active partner of this frame's registry"
        return None
    except Exception as exc:  # noqa: BLE001  fail closed
        return f"the partner list could not be read ({type(exc).__name__})"


def draining_list_refusal(caller: Optional[str], *, now=time.monotonic) -> Optional[str]:
    """V0685 85-B3: None only while this TEG's live copy of the registry's lists is fresh and names the caller's trust
    domain as draining; else why it may not even have a move it made answered here. Fails closed."""
    try:
        raw = str(caller or "")
        td = _norm_td(raw[len("spiffe://"):].split("/", 1)[0] if raw.startswith("spiffe://") else raw)
        if not td:
            return "the caller names no trust domain"
        read_at = float(_STATE.get("partner_read_at") or 0.0)
        if not read_at:
            return f"this TEG has not read its registry's lists yet, so {td} is no draining partner here"
        age = now() - read_at
        limit = partner_max_age()
        if age > limit:
            return (f"this TEG's copy of its registry's lists is {int(age)} s old (the limit is {int(limit)} s), "
                    f"so {td} is no draining partner here")
        if td not in _STATE.get("draining", frozenset()):
            return f"{td} is no draining partner of this frame's registry"
        return None
    except Exception as exc:  # noqa: BLE001  fail closed
        return f"the draining list could not be read ({type(exc).__name__})"


def act_refusal(act: Optional[str], *, now=time.monotonic) -> Optional[str]:
    """V0686 86-TX: None only while this TEG's live copy of its registry's answer is fresh and names the treaty act `act`
    as switched on; else why no room is reserved for it here. Fails closed."""
    try:
        name = str(act or "").strip().lower()
        read_at = float(_STATE.get("partner_read_at") or 0.0)
        if not read_at:
            return "this TEG has not read its registry's switches yet"
        age, limit = now() - read_at, partner_max_age()
        if age > limit:
            return f"this TEG's copy of its registry's switches is {int(age)} s old (the limit is {int(limit)} s)"
        if not name or name not in _STATE.get("acts_on", frozenset()):
            return f"this frame has not switched on {name or 'that act'} under its treaties"
        return None
    except Exception as exc:  # noqa: BLE001  fail closed
        return f"this TEG's copy of its registry's switches could not be read ({type(exc).__name__})"


def draining_until(trust_domain: Optional[str]) -> Optional[float]:
    """V0686 86-TX: when the treaty of a draining frame ends here (epoch seconds), as the registry last said; None when it
    named no time."""
    try:
        return dict(_STATE.get("draining_until") or {}).get(_norm_td(trust_domain))
    except Exception:  # noqa: BLE001
        return None


def status() -> Dict[str, Any]:
    """What the TEG holds, for /health and the proofs (no secrets: trust domains and states only)."""
    return {
        "mode": effective_mode(),
        "registry_mode": _STATE["mode"],
        "override": (os.getenv("TEG_FEDERATION_LICENCE_MODE", "follow") or "follow").strip().lower(),
        "refused": sorted(_STATE["refused"]),
        "peers": len(_STATE["verdicts"]),
        "loaded_seconds_ago": round(time.monotonic() - _STATE["loaded_at"], 1) if _STATE["loaded_at"] else None,
        "last_error": _STATE["last_error"] or None,
        "source": _STATE.get("source"),
        "stored_at": _STATE.get("stored_at"),
        "partner": sorted(_STATE.get("partner") or ()),
        "partner_read_seconds_ago": (round(time.monotonic() - _STATE["partner_read_at"], 1)
                                     if _STATE.get("partner_read_at") else None),
        "binding": sorted(_STATE.get("binding") or ()),
        "draining": sorted(_STATE.get("draining") or ()),
        "acts_on": sorted(_STATE.get("acts_on") or ()),
        "bundle_view": (sorted(_STATE["bundle_view"]) if _STATE.get("bundle_view") is not None else None),
        "own_cas": len(_STATE.get("own_cas") or ()),
    }


def _content() -> Dict[str, Any]:
    """The copy this worker holds, in the registry's answer's shape (apply_payload takes it back). Never the partner list
    (V0685 85-B2): it counts only from a live read. The binding list, which only refuses more, is kept, and (V0685
    85-B3X) the CAs of this frame's own trust domain."""
    return {"mode": _STATE["mode"], "local_trust_domain": _STATE["local"], "refused": sorted(_STATE["refused"]),
            "verdicts": dict(sorted(_STATE["verdicts"].items())), "binding": sorted(_STATE.get("binding") or ()),
            "own_cas": sorted(_STATE.get("own_cas") or ())}


def _session_factory():
    from ..database import db_session
    return db_session.SessionLocal


def _warn_once(key: str, message: str) -> None:
    t = time.monotonic()
    if t - _WARNED.get(key, -1e9) > _WARN_WINDOW:
        _WARNED[key] = t
        logger.warning(message)


def save_copy(content: Dict[str, Any]) -> bool:
    """Keep `content` in this TEG's database (blocking: run it in a thread). Never raises; False when not kept."""
    record = json.dumps({**content, "saved_at": datetime.now(timezone.utc).isoformat()}, sort_keys=True)
    try:
        from sqlalchemy.exc import IntegrityError
        from ..database.models import SystemConfig
        db = _session_factory()()
        try:
            try:
                row = db.query(SystemConfig).filter(SystemConfig.key == STORE_KEY).first()
                if row is None:
                    db.add(SystemConfig(key=STORE_KEY, value=record))
                else:
                    row.value = record
                db.commit()
            except IntegrityError:   # another worker kept its copy first: this one is as new
                db.rollback()
                db.query(SystemConfig).filter(SystemConfig.key == STORE_KEY).update({"value": record})
                db.commit()
        finally:
            db.close()
        return True
    except Exception as exc:  # noqa: BLE001  (keeping the copy never decides a request)
        _warn_once("_keep", f"[TEG-LICENCE] the verdicts were not kept in the database (the copy in memory still "
                            f"applies): {type(exc).__name__}: {str(exc)[:160]}")
        return False


def load_stored_verdicts(*, now=time.monotonic) -> bool:
    """Start from the copy kept in this TEG's database (blocking; main.py's lifespan runs it before the TEG serves).

    True when the kept copy now applies. A missing or unreadable copy, or a database that cannot be read, starts as
    before (no copy: nobody refused until the first read). A copy already read from the registry is never replaced.
    Never raises."""
    try:
        from ..database.models import SystemConfig
        db = _session_factory()()
        try:
            value = db.query(SystemConfig.value).filter(SystemConfig.key == STORE_KEY).scalar()
        finally:
            db.close()
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[TEG-LICENCE] the kept verdicts could not be read, starting without them: "
                       f"{type(exc).__name__}: {str(exc)[:160]}")
        return False
    if not value or _STATE["loaded_at"]:
        return False
    try:
        data = json.loads(value)
    except ValueError:
        data = None
    if isinstance(data, dict):
        data.pop("partner", None)   # V0685 85-B2: a kept copy never lists a partner (only a live read does)
        data.pop("draining", None)  # V0685 85-B3: nor a draining one
        data.pop("acts_on", None)   # V0686 86-TX: nor a switched-on act, nor the end of a wind-down
        data.pop("draining_until", None)
        data.pop("bundle_domains", None)  # V0685 85-B3X: nor the view of the trust bundles (only a live read)
    if not isinstance(data, dict) or not apply_payload(data, now=now()):
        _STATE["last_error"] = ""
        logger.warning("[TEG-LICENCE] the kept verdicts are unreadable, starting without them")
        return False
    _STATE["source"] = "stored"
    _STATE["stored_at"] = str(data.get("saved_at") or "") or None
    _STATE["kept"] = _content()
    logger.info(f"[TEG-LICENCE] started from the verdicts kept at {_STATE['stored_at']}: mode {_STATE['mode']}, "
                f"{len(_STATE['verdicts'])} peers, refused {sorted(_STATE['refused']) or 'none'}")
    return True


async def _fetch_payload() -> Any:
    import aiohttp
    base = (os.getenv("REGISTRY_URL", "http://registry-a:8000") or "").rstrip("/")
    ctx = None
    if base.startswith("https://"):
        try:
            from ..event_emitter import _svid_ssl_context  # the TEG's one client context toward its registry
            ctx, _ = _svid_ssl_context()
        except Exception:  # noqa: BLE001
            ctx = None
    connector = aiohttp.TCPConnector(ssl=ctx) if ctx is not None else None
    async with aiohttp.ClientSession(connector=connector) as session:
        async with session.get(f"{base}{VERDICTS_PATH}", timeout=aiohttp.ClientTimeout(total=5)) as resp:
            if resp.status != 200:
                raise RuntimeError(f"the registry answered {resp.status}")
            return await resp.json()


async def refresh_once(*, fetch=_fetch_payload, now=time.monotonic) -> bool:
    """One read. A failure keeps the last copy and is logged at most once per window."""
    try:
        read_at = now()
        ok = apply_payload(await fetch(), now=read_at)
        if ok:
            _STATE["source"], _STATE["stored_at"] = "registry", None
            _STATE["partner_read_at"] = read_at   # V0685 85-B2: only a live read makes the partner list fresh
        return ok
    except Exception as exc:  # noqa: BLE001
        _STATE["last_error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
        t = time.monotonic()
        if t - _WARNED.get("_fetch", -1e9) > _WARN_WINDOW:
            _WARNED["_fetch"] = t
            logger.warning(f"[TEG-LICENCE] verdicts not refreshed, keeping the last copy "
                           f"({'none yet' if not _STATE['loaded_at'] else 'mode ' + _STATE['mode']}): {_STATE['last_error']}")
        return False


async def refresh_and_keep(*, fetch=_fetch_payload, now=time.monotonic) -> bool:
    """One cycle: read the registry, and keep the copy in the database when it changed (V0682 82-S1, D33 B)."""
    ok = await refresh_once(fetch=fetch, now=now)
    if ok:
        content = _content()
        if content != _STATE.get("kept") and await asyncio.to_thread(save_copy, content):
            _STATE["kept"] = content
    return ok


async def refresh_loop() -> None:
    first = True
    while True:
        try:
            ok = await refresh_and_keep()
            if first and ok:
                logger.info(f"[TEG-LICENCE] verdicts loaded from the registry: mode {_STATE['mode']}, "
                            f"{len(_STATE['verdicts'])} peers, refused {sorted(_STATE['refused']) or 'none'}")
                first = False
            await asyncio.sleep(refresh_seconds())
        except asyncio.CancelledError:
            break
        except Exception as exc:  # noqa: BLE001  (the loop outlives any one cycle)
            logger.warning(f"[TEG-LICENCE] refresh loop error: {type(exc).__name__}: {exc}")
            await asyncio.sleep(refresh_seconds())
