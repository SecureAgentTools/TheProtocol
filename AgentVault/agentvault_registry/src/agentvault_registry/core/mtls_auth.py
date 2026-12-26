"""mTLS Authentication Dependencies for FastAPI

This module provides FastAPI dependencies for extracting and validating
SPIFFE IDs from client certificates in mTLS connections.
"""

import hmac
import logging
import os
import time
from typing import Optional
from fastapi import HTTPException, Request, status, Depends
from cryptography import x509
from cryptography.hazmat.backends import default_backend
from cryptography.x509.oid import NameOID, ExtensionOID

TRUSTED_SPIFFE_DOMAIN = os.getenv("SPIRE_TRUST_DOMAIN", "agentvault.com")


def get_trusted_spiffe_domains() -> list:
    """Return list of trusted SPIFFE trust domains.

    Reads from TRUSTED_SPIFFE_DOMAINS (comma-separated) first,
    falls back to SPIRE_TRUST_DOMAIN (single domain).
    """
    raw = os.getenv("TRUSTED_SPIFFE_DOMAINS", "")
    if raw:
        return [d.strip() for d in raw.split(",") if d.strip()]
    return [TRUSTED_SPIFFE_DOMAIN]


TRUSTED_SPIFFE_DOMAINS = get_trusted_spiffe_domains()

logger = logging.getLogger(__name__)


# ── §HELLOFRAME (2026-09-18): the trust list follows the ACTIVE frame peer rows, not only the env.
# Measured on a runner-built frame federated with the sandbox through the invitation rail: the approve wrote the peer
# row and the SPIRE relationship on both sides, every mTLS handshake passed, and BOTH registries answered 401
# "Client SPIFFE ID from untrusted domain" to each other, because TRUSTED_SPIFFE_DOMAINS is a static env list that
# only a standup driver ever filled (the sandbox pair's and EU/ASIA's name each other by hand). A stranger's frame
# holds only its own domain, the network's frames do not hold the stranger's, and nobody edits either env at an
# approve, so card mirrors were 0 both ways for as long as the pair existed. The trust domain of every ACTIVE
# `peer_registries` row of type `frame` is now trusted too (an approve inserts or revives such a row, a revoke sets
# it INACTIVE, so a revoke also stops trusting within one refresh), read at most once per PEER_TRUST_TTL_SECONDS.
PEER_TRUST_TTL_SECONDS = float(os.getenv("PEER_TRUST_TTL_SECONDS", "60"))
# V0687 87-PC: the oldest copy of the peer rows the licence verdicts route answers from. The route is what this registry's TEG
# copies, and it judges the age of every partner check against the clock now: from a copy up to PEER_TRUST_TTL_SECONDS old, a
# partner whose last check is a minute older than the copy's read was left out, though the table said it was checked seconds
# ago (after a restart both coincide: one answer without the partner). The route reads the rows when its copy is older than
# this, so a caller cannot make it read more often than that (never under 2 s).
def route_peer_copy_max_age_seconds(raw=None) -> float:
    """V0687 87-PC: PEER_TRUST_ROUTE_MAX_AGE_SECONDS as a number: 5 when unset, empty or no number, never under 2."""
    try:
        v = float(raw) if raw not in (None, "") else 5.0
    except ValueError:
        v = 5.0
    return max(2.0, v)


ROUTE_PEER_COPY_MAX_AGE_SECONDS = route_peer_copy_max_age_seconds(os.getenv("PEER_TRUST_ROUTE_MAX_AGE_SECONDS"))
_PEER_TRUST_DOMAINS: frozenset = frozenset()
_PEER_TRUST_READ_AT: float = 0.0
_PEER_TRUST_LAST_ERROR: str = ""
_PEER_TRUST_EVER_READ: bool = False   # V0685 85-B2: the peer rows were read without an error at least once, here


# V0685 85-B1: a frame of a partner root holds a row of its own type, `partner`: its trust domain is trusted like a
# frame's (the invitation rail made it a peer), and on this registry's federation lane it reaches only the route list
# below (PARTNER_FEDERATION_ROUTES)
_DIRECT_PEER_TYPES = ("frame", "partner")
_PARTNER_TRUST_DOMAINS: frozenset = frozenset()


def domains_from_peer_rows(rows) -> frozenset:
    """The trust domains of ACTIVE frame and partner rows. `rows` are (peer_type, status, trust_domain[, licence_state])
    tuples."""
    out = set()
    for row in rows:
        peer_type, status_, td = row[0], row[1], row[2]
        if str(peer_type or "").lower() in _DIRECT_PEER_TYPES and str(status_ or "").upper() == "ACTIVE":
            td = (td or "").strip().lower().removeprefix("spiffe://").strip("/")
            if td:
                out.add(td)
    return frozenset(out)


def partner_domains_from_peer_rows(rows) -> frozenset:
    """V0685 85-B1: the trust domains of the ACTIVE rows of frames of a partner root: rows typed `partner`, and rows whose
    verdict reads `partner` (or `draining`, V0685 85-B3) before a cycle typed them (any row of a trust domain is enough:
    fail closed)."""
    from ..services.federation_licence import PARTNER, is_partner_verdict
    out = set()
    for row in rows:
        peer_type, status_, td = row[0], row[1], row[2]
        lic = row[3] if len(row) > 3 else None
        if str(status_ or "").upper() != "ACTIVE":
            continue
        if str(peer_type or "").lower() == PARTNER or is_partner_verdict(lic):
            td = (td or "").strip().lower().removeprefix("spiffe://").strip("/")
            if td:
                out.add(td)
    return frozenset(out)


def _verdict_rank(v: str) -> int:
    from ..services.federation_licence import PASSING_STATES, REFUSED_STATES
    return 0 if v in REFUSED_STATES else (1 if v in PASSING_STATES else 2)


def licence_states_from_peer_rows(rows) -> dict:
    """§FEDLICENCE: trust domain -> the licence verdict this registry last reached about it. ACTIVE `frame` rows decide
    (and `partner` rows, V0685 85-B1; other row types only when a trust domain has no such row), and several rows for one
    trust domain resolve the same way whatever order the query returns them in (agentvault2-41's review): a refused
    verdict wins, then a passing one, then anything else. Rows without the 4th element contribute nothing."""
    by_td: dict = {}
    for row in rows:
        if len(row) < 4 or not row[3]:
            continue
        peer_type, status_, td, lic = row[0], row[1], row[2], row[3]
        if str(status_ or "").upper() != "ACTIVE":
            continue
        td = (td or "").strip().lower().removeprefix("spiffe://").strip("/")
        if td:
            by_td.setdefault(td, {"frame": [], "other": []})[
                "frame" if str(peer_type or "").lower() in _DIRECT_PEER_TYPES else "other"].append(str(lic))
    out: dict = {}
    for td, groups in by_td.items():
        pool = groups["frame"] or groups["other"]
        out[td] = sorted(pool, key=lambda v: (_verdict_rank(v), v))[0]
    return out


# V0685 85-B2: a frame of a partner root is ACTIVE for this registry's TEG (the snapshot's `partner` list) while the
# licence cycle's verdict about its trust domain reads `partner` and every ACTIVE row of that domain holding the verdict
# was checked recently. The cycle stamps every peer row each sync cycle, so a cycle that stops running, or a registry
# that can no longer read its rows, lets the stamps age and the frame drops out of the list on its own.
_PARTNER_CHECKED_AT: dict = {}


def _as_utc(value):
    from datetime import datetime, timezone
    if not isinstance(value, datetime):
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def partner_checked_at_from_peer_rows(rows, *, verdict: Optional[str] = None) -> dict:
    """V0685 85-B2: trust domain -> the OLDEST licence check among its ACTIVE rows whose verdict reads `partner` (or
    `verdict`: V0685 85-B3 asks it for `draining`); None when one of them carries no check time (rows without the 5th
    element, licence_checked_at, carry none)."""
    from ..services.federation_licence import PARTNER
    want = verdict or PARTNER
    out: dict = {}
    for row in rows:
        if len(row) < 4 or row[3] != want or str(row[1] or "").upper() != "ACTIVE":
            continue
        td = (row[2] or "").strip().lower().removeprefix("spiffe://").strip("/")
        if not td:
            continue
        at = _as_utc(row[4]) if len(row) > 4 else None
        if td not in out:
            out[td] = at
        elif out[td] is not None:
            out[td] = None if at is None else min(out[td], at)
    return out


def partner_verdict_max_age_seconds() -> float:
    """V0685 85-B2: how old the licence cycle's check of a partner frame may be while it counts as active. The env
    FEDERATION_PARTNER_VERDICT_MAX_AGE_SECONDS, else three sync intervals; never under two (the cycle runs once per
    FEDERATION_SYNC_INTERVAL_SECONDS, 600 when unset)."""
    try:
        interval = max(float(os.getenv("FEDERATION_SYNC_INTERVAL_SECONDS", "") or 600), 1.0)
    except ValueError:
        interval = 600.0
    try:
        value = float(os.getenv("FEDERATION_PARTNER_VERDICT_MAX_AGE_SECONDS", "") or 3 * interval)
    except ValueError:
        value = 3 * interval
    return max(value, 2 * interval)


def active_partners_from(states: dict, checked_at: dict, *, now=None, local: str = "",
                         verdict: Optional[str] = None) -> frozenset:
    """V0685 85-B2: the trust domains whose resolved verdict (`states`, licence_states_from_peer_rows) reads `partner`
    (or `verdict`) and whose rows holding it were all checked within partner_verdict_max_age_seconds() of `now` (a check
    dated further ahead than that counts as stale too). Never this registry's own trust domain. Pure."""
    from datetime import datetime, timezone
    from ..services.federation_licence import PARTNER
    want = verdict or PARTNER
    t = _as_utc(now) or datetime.now(timezone.utc)
    limit = partner_verdict_max_age_seconds()
    out = set()
    for td, at in (checked_at or {}).items():
        if not td or td == local or at is None or (states or {}).get(td) != want:
            continue
        if abs((t - at).total_seconds()) <= limit:
            out.add(td)
    return frozenset(out)


def active_partner_domains(*, now=None) -> frozenset:
    """V0685 85-B2: the frames of partner roots this registry holds active, from the peer rows as last refreshed."""
    local = (os.getenv("SPIRE_TRUST_DOMAIN", "") or "").strip().lower().removeprefix("spiffe://").strip("/")
    return active_partners_from(_LICENCE_STATE_BY_TD, _PARTNER_CHECKED_AT, now=now, local=local)


# V0685 85-B3: a frame of a partner root whose treaty with this frame drains (verdict `draining`, checked recently, as
# above). The TEG lets one through to the FX move only to answer a move already started: no new move starts.
_DRAINING_CHECKED_AT: dict = {}


def draining_partner_domains(*, now=None) -> frozenset:
    """V0685 85-B3: the frames of partner roots whose treaty drains, from the peer rows as last refreshed."""
    from ..services.federation_licence import DRAINING
    local = (os.getenv("SPIRE_TRUST_DOMAIN", "") or "").strip().lower().removeprefix("spiffe://").strip("/")
    return active_partners_from(_LICENCE_STATE_BY_TD, _DRAINING_CHECKED_AT, now=now, local=local, verdict=DRAINING)


# V0686 86-TX: when each of those treaties ends at the latest (epoch seconds), for this frame's TEG: it names the end to a
# frame that still holds a reservation there. Read with the answer the TEG copies, never by the trust check.
_DRAINING_UNTIL: dict = {}


async def _fetch_draining_until() -> dict:
    from ..database import get_db_context
    from ..services import partner_treaty
    async with get_db_context() as db:
        return await partner_treaty.draining_until(db)


async def refresh_draining_until(*, fetch=None) -> dict:
    """V0686 86-TX: read the ends of the treaties that drain, while this frame holds a partner. A failed read names no end
    (the other side keeps the one it was told last). Never raises."""
    global _DRAINING_UNTIL
    ends: dict = {}
    if partner_binding_active():
        try:
            ends = dict(await (fetch or _fetch_draining_until)())
        except Exception as exc:  # noqa: BLE001
            logger.warning("[mtls-auth] the ends of the draining treaties could not be read: %s", type(exc).__name__)
    _DRAINING_UNTIL = ends
    return ends


# V0685 85-B2X: while this frame holds a partner, a client certificate counts only when it names exactly one SPIFFE
# trust domain and a CA root of that same trust domain in the trust bundle signed it directly
# (issuer_binding_refusal). The bundle is one flat file holding every federated trust domain's root, a partner root's
# among them once a treaty federates the two SPIRE servers, and the chain check asks only that SOME root signed the
# leaf: a partner root could otherwise sign a leaf naming this frame's own trust domain, or a same-root peer's, and be
# read as that identity. A frame that holds no partner checks nothing more than before.
_PARTNER_BINDING_DOMAINS: frozenset = frozenset()


def partner_binding_domains_from_peer_rows(rows) -> frozenset:
    """V0685 85-B2X: the trust domains of rows typed partner or holding the partner verdict, in ANY status: a revoked
    partner's root can stay in the trust bundle after its row goes INACTIVE, so the binding stays on with it."""
    from ..services.federation_licence import PARTNER, is_partner_verdict
    out = set()
    for row in rows:
        lic = row[3] if len(row) > 3 else None
        if str(row[0] or "").lower() == PARTNER or is_partner_verdict(lic):
            td = (row[2] or "").strip().lower().removeprefix("spiffe://").strip("/")
            if td:
                out.add(td)
    return frozenset(out)


async def partner_domains_for_operator_births(*, fetch=None) -> list:
    """V0685 85-B2: the trust domains of every frame of a partner root this frame holds a row of, in ANY status, read
    now in a session of its own (never the cached set): an operator this frame provisions is never federated with
    them. Raises when the rows cannot be read; the caller builds no bundle rather than guess."""
    rows = await (fetch or _fetch_peer_rows)()
    return sorted(partner_binding_domains_from_peer_rows(rows))


def partner_binding_active() -> bool:
    """V0685 85-B2X: does this frame hold a partner (as the peer rows were last read)?"""
    return bool(_PARTNER_BINDING_DOMAINS) or bool(_PARTNER_TRUST_DOMAINS)


# V0685 85-B3X: the binding also switches on from state kept BEFORE the bundle of a partner root's frame is imported into
# this frame's SPIRE server: a hold for that frame's trust domain (federation_partner_binding_holds, kept by
# services/partner_binding before the invitation rail or the host script imports the bundle), or an opt-in to a partner
# root in any state (federation_partner_opt_ins). Each worker reads them at most binding_read_seconds() apart, right
# before the check (get_client_spiffe_id). Once a worker is armed (main.py's startup arms it), it binds whenever its last
# good read began more than binding_stale_seconds() ago, or before its first good read: a worker that cannot read the
# holds binds rather than guess. So a hold committed at time t is honoured by every worker from t +
# binding_stale_seconds() on, and services/partner_binding lets the import run only after that.
_BINDING_HOLDS: frozenset = frozenset()
_BINDING_READ_STARTED: float = 0.0   # wall clock when this worker's last good read of the holds began (0: never)
_BINDING_LAST_TRY: float = 0.0       # monotonic time of the last attempt, good or not
_BINDING_LAST_ERROR: str = ""
_BINDING_ARMED: bool = False
_BINDING_WARNED: dict = {}


def _warn_binding_once(key: str, message: str) -> None:
    t = time.monotonic()
    if t - _BINDING_WARNED.get(key, -1e9) > 600.0:
        _BINDING_WARNED[key] = t
        logger.warning(message)


def binding_read_seconds() -> float:
    """How often each worker reads the binding holds at most: PARTNER_BINDING_READ_SECONDS, from 1 to 30 (default 2)."""
    try:
        return min(30.0, max(1.0, float(os.getenv("PARTNER_BINDING_READ_SECONDS", "2"))))
    except ValueError:
        return 2.0


def binding_stale_seconds() -> float:
    """How old an armed worker's last good read of the holds may be before it binds as if a trust domain were held."""
    return 2 * binding_read_seconds() + 1


def arm_binding_holds() -> None:
    """From now on a missing or stale copy of the binding holds binds every certificate (main.py's startup)."""
    global _BINDING_ARMED
    _BINDING_ARMED = True


async def _fetch_binding_holds():
    from sqlalchemy import text
    from ..database import get_db_context
    async with get_db_context() as db:
        res = await db.execute(text("SELECT trust_domain FROM federation_partner_binding_holds "
                                    "UNION SELECT partner_trust_domain FROM federation_partner_opt_ins"))
        return [r[0] for r in res.all()]


async def refresh_binding_holds(*, fetch=None, now=time.time, mono=time.monotonic, force: bool = False) -> frozenset:
    """Read the binding holds (and the partner roots opted in to) at most once per binding_read_seconds(), or now when
    forced; a process that was never armed (no server) reads them only when forced. A failed read keeps the last copy,
    which goes stale (and so binds, once armed). Never raises."""
    global _BINDING_HOLDS, _BINDING_READ_STARTED, _BINDING_LAST_TRY, _BINDING_LAST_ERROR
    m = mono()
    if not force and (not _BINDING_ARMED
                      or (_BINDING_LAST_TRY and (m - _BINDING_LAST_TRY) < binding_read_seconds())):
        return _BINDING_HOLDS
    _BINDING_LAST_TRY = m
    started = now()
    try:
        rows = await (fetch or _fetch_binding_holds)()
        _BINDING_HOLDS = frozenset(td for td in (str(r or "").strip().lower().removeprefix("spiffe://").strip("/")
                                                 for r in rows) if td)
        _BINDING_READ_STARTED = started
        _BINDING_LAST_ERROR = ""
    except Exception as exc:  # noqa: BLE001  (an armed worker binds once its copy is stale)
        _BINDING_LAST_ERROR = f"{type(exc).__name__}: {str(exc)[:160]}"
        _warn_binding_once("read", f"[mtls-auth] the binding holds could not be read (once armed, this worker binds every "
                                   f"certificate when its copy is {binding_stale_seconds():.0f} s old): {_BINDING_LAST_ERROR}")
    return _BINDING_HOLDS


def binding_holds_stale(*, now=time.time) -> bool:
    """True when this worker is armed and its last good read of the holds is missing or older than
    binding_stale_seconds()."""
    if not _BINDING_ARMED:
        return False
    return (not _BINDING_READ_STARTED) or (now() - _BINDING_READ_STARTED > binding_stale_seconds())


def binding_hold_domains() -> frozenset:
    """The trust domains held, and the partner roots opted in to, as this worker last read them."""
    return _BINDING_HOLDS


def binding_on(*, now=time.time) -> bool:
    """V0685 85-B3X: must every client certificate be bound to a CA of its own trust domain here? While this frame holds
    a partner row (partner_binding_active), while a trust domain is held or a partner root opted in to, and while an
    armed worker's copy of those is missing or stale. Never raises (an error binds)."""
    try:
        return partner_binding_active() or bool(_BINDING_HOLDS) or binding_holds_stale(now=now)
    except Exception:  # noqa: BLE001  fail closed
        return True


def partner_rows_held() -> Optional[bool]:
    """V0685 85-B2: True when the peer rows, as last read, hold a frame of a partner root in any status; False when they
    hold none; None when this process never read them without an error (the caller then reads them itself)."""
    if not _PEER_TRUST_EVER_READ:
        return None
    return partner_binding_active()


async def _fetch_peer_rows():
    from sqlalchemy import text
    from ..database import get_db_context
    async with get_db_context() as db:
        global _LICENCE_VERDICTS_AVAILABLE
        try:
            # V0685 85-B2: + licence_checked_at, how recent each verdict is (active_partner_domains)
            res = await db.execute(text("SELECT peer_type, status, trust_domain, licence_state, licence_checked_at "
                                        "FROM peer_registries WHERE trust_domain IS NOT NULL"))
            _LICENCE_VERDICTS_AVAILABLE = True
        except Exception as exc:
            # ONLY a database without 0182 (the column is missing) falls back, so the trust set still refreshes; any
            # other failure propagates and the caller keeps the last set, as before (agentvault2-41's review: a broad
            # fallback would load no verdicts and let enforce allow everyone, silently)
            if not any(c in str(exc) for c in ("licence_state", "licence_checked_at")) or (
                    "does not exist" not in str(exc) and "UndefinedColumn" not in type(exc).__name__
                    and "UndefinedColumn" not in repr(getattr(exc, "orig", ""))):
                raise
            await db.rollback()
            _LICENCE_VERDICTS_AVAILABLE = False
            logger.warning("[fedlicence] peer_registries has no licence_state column (migration 0182 not applied): "
                           "the trust set refreshes, NO licence verdicts are loaded, enforce refuses nobody")
            res = await db.execute(text("SELECT peer_type, status, trust_domain FROM peer_registries WHERE trust_domain IS NOT NULL"))
        return [tuple(r) for r in res.all()]


async def refresh_peer_trust_domains(*, fetch=_fetch_peer_rows, now=time.monotonic, force: bool = False,
                                      max_age: Optional[float] = None) -> frozenset:
    """Refresh the peer-row trust domains at most once per TTL. A failed read keeps the last set (and says so once per TTL).
    V0687 87-PC: `max_age` is the oldest copy this caller accepts (never above the TTL): the licence verdicts route asks
    ROUTE_PEER_COPY_MAX_AGE_SECONDS, and the copy it reads stays what every other caller reads until its own TTL."""
    global _PEER_TRUST_DOMAINS, _PEER_TRUST_READ_AT, _PEER_TRUST_LAST_ERROR, _PARTNER_TRUST_DOMAINS, _PARTNER_BINDING_DOMAINS
    global _PEER_TRUST_EVER_READ
    t = now()
    _accept = PEER_TRUST_TTL_SECONDS if max_age is None else min(PEER_TRUST_TTL_SECONDS, max_age)
    if not force and _PEER_TRUST_READ_AT and (t - _PEER_TRUST_READ_AT) < _accept:
        return _PEER_TRUST_DOMAINS
    _PEER_TRUST_READ_AT = t
    try:
        _rows = await fetch()
        _PEER_TRUST_DOMAINS = domains_from_peer_rows(_rows)
        _PARTNER_TRUST_DOMAINS = partner_domains_from_peer_rows(_rows)
        _PARTNER_BINDING_DOMAINS = partner_binding_domains_from_peer_rows(_rows)
        _LICENCE_STATE_BY_TD.clear()
        _LICENCE_STATE_BY_TD.update(licence_states_from_peer_rows(_rows))
        _PARTNER_CHECKED_AT.clear()
        _PARTNER_CHECKED_AT.update(partner_checked_at_from_peer_rows(_rows))
        from ..services.federation_licence import DRAINING
        _DRAINING_CHECKED_AT.clear()
        _DRAINING_CHECKED_AT.update(partner_checked_at_from_peer_rows(_rows, verdict=DRAINING))
        _PEER_TRUST_LAST_ERROR = ""
        _PEER_TRUST_EVER_READ = True
    except Exception as exc:  # the last set stands; a registry with no database is not a registry that trusts nobody new
        # V0688 87-FU: the public verdicts route answers with this; the type of the error says what kind of read failed, its words stay in the log
        _PEER_TRUST_LAST_ERROR = type(exc).__name__
        logger.warning(f"[mtls-auth] peer trust domains not refreshed, keeping {len(_PEER_TRUST_DOMAINS)}: {type(exc).__name__}: {str(exc)[:160]}")
    return _PEER_TRUST_DOMAINS


# V0685 85-B1: what a frame of a partner root may call on this registry's federation lane (method, path): the licence
# reads, the card and its keys, and the FX ledger read. Every other route that asks the caller's federation identity
# answers 403 naming the treaty's scope. Inert without partner rows.
# V0686 86-AG: the routes of an act (services/treaty_acts.ACT_ROUTES) join this list while that act's switch is `on` or
# `closing`; with every switch off the list is exactly this set.
PARTNER_FEDERATION_ROUTES = frozenset({
    ("GET", "/.well-known/registry-card.json"),
    ("GET", "/.well-known/registry-jwks.json"),
    ("GET", "/api/v1/federation/licence/own"),
    ("GET", "/api/v1/federation/licence/list"),
    ("GET", "/api/v1/federation/licence/root-list"),
    ("GET", "/api/v1/federation/fx/ledger"),
    # V0686 86-PJ: the registry's picture belongs to its card: a partner may read it wherever it may read the card
    ("GET", "/api/v1/federation/registry-card/icon"),
})


class TreatyScopeRefusal(HTTPException):
    """A caller of a partner root on a route outside the treaty's scope (403). Never taken for a missing certificate:
    the federation identity's other lanes re-raise it."""

    def __init__(self, td: str, method: str, path: str):
        from ..services.treaty_acts import scope_sentence
        super().__init__(status_code=status.HTTP_403_FORBIDDEN, detail=(
            f"{td} is a frame of a partner root: on this registry's federation lane a partner reaches only "
            f"{scope_sentence()}, not {method} {path}"))


def partner_trust_domains() -> frozenset:
    return _PARTNER_TRUST_DOMAINS


def _route_line(method: str, path: str) -> tuple:
    return str(method or "").upper(), "/" + str(path or "").split("?", 1)[0].strip("/")


def on_partner_list(method: str, path: str) -> bool:
    """Is (method, path) a route a partner reaches: the fixed list, and the routes of an act whose switch is on or closing (V0686 86-AG). Asked of
    a partner's call to this registry, and (V0687 87-TG) of this registry's own call to a partner's: the same list on both sides."""
    m, pth = _route_line(method, path)
    if (m, pth) in PARTNER_FEDERATION_ROUTES or (m == "HEAD" and ("GET", pth) in PARTNER_FEDERATION_ROUTES):
        return True
    from ..services.treaty_acts import route_act
    return route_act(m, pth) is not None


def treaty_scope_refusal_for_td(td: str, method: str, path: str) -> Optional[TreatyScopeRefusal]:
    """The refusal when trust domain `td` is a frame of a partner root and (method, path) is not on the route list."""
    td = (td or "").strip().lower().removeprefix("spiffe://").strip("/")
    if not td or td not in _PARTNER_TRUST_DOMAINS or on_partner_list(method, path):
        return None
    return TreatyScopeRefusal(td, *_route_line(method, path))


def request_line(request) -> tuple:
    """(method, path) of a request; empty strings when the object carries neither (the route list then refuses a
    partner's caller: fail closed)."""
    method = str(getattr(request, "method", "") or "")
    url = getattr(request, "url", None)
    path = str(getattr(url, "path", "") or "") if url is not None else ""
    if not path:
        scope = getattr(request, "scope", None)
        path = str((scope.get("path") if isinstance(scope, dict) else "") or "")
    return method, path


def treaty_scope_refusal(spiffe_id: str, method: str, path: str) -> Optional[TreatyScopeRefusal]:
    if not _PARTNER_TRUST_DOMAINS:
        return None
    m = str(spiffe_id or "")
    td = m[len("spiffe://"):].split("/", 1)[0] if m.startswith("spiffe://") else ""
    return treaty_scope_refusal_for_td(td, method, path)


def trusted_spiffe_domains() -> tuple:
    """The env list plus the ACTIVE frame peers' trust domains, as last refreshed."""
    return tuple(TRUSTED_SPIFFE_DOMAINS) + tuple(sorted(_PEER_TRUST_DOMAINS - set(TRUSTED_SPIFFE_DOMAINS)))


def is_trusted_spiffe_id(spiffe_id: str) -> bool:
    # V0677 77-XP: the federation licence namespace (core/licence_identity.py) is RESERVED, so it is never trusted here,
    # whatever the env list or a peer row says: an identity under it is then the licence lane's alone, and no client
    # certificate or internal-lane id can wear a frame licence's identity (a legal SPIFFE id since V0677).
    from .licence_identity import in_licence_namespace
    if in_licence_namespace(spiffe_id):
        return False
    if not any(str(spiffe_id or "").startswith(f"spiffe://{d}/") for d in trusted_spiffe_domains()):
        return False
    return licence_allows(spiffe_id)


# ── §FEDLICENCE (2026-09-28): crossing between two trust domains needs a network licence on the other side. This is the
# one check every frame-to-frame call already passes (mTLS here, the internal-secret lane in federation_auth), so it is
# where FEDERATION_LICENCE_MODE acts: `observe` counts and names every crossing whose peer's verdict would be refused
# and refuses nothing, `enforce` refuses those. Inside one trust domain (a frame and its own operators) nothing is
# checked, and `unverified` / not-yet-evaluated peers are NOT refused: a genesis outage must never partition the
# network. The verdicts come from the peer rows (written by the sync worker), refreshed with the trust set.
_LICENCE_STATE_BY_TD: dict = {}
_LICENCE_VERDICTS_AVAILABLE: Optional[bool] = None   # False = the trust refresh could not read verdicts (no 0182)
_LICENCE_WARNED: dict = {}
_LICENCE_WARN_WINDOW = 600.0
try:
    from prometheus_client import Counter as _LicCounter
    FEDERATION_LICENCE_CROSSINGS_TOTAL = _LicCounter(
        "federation_licence_crossings_total",
        "Frame-to-frame crossings seen by the trust check, by the peer's licence verdict and what the mode did",
        labelnames=["verdict", "outcome"],
    )
except Exception:  # pragma: no cover — no metrics library, no counter
    FEDERATION_LICENCE_CROSSINGS_TOTAL = None


def licence_allows(spiffe_id: str) -> bool:
    mode = (os.getenv("FEDERATION_LICENCE_MODE", "off") or "off").strip().lower()
    if mode not in ("observe", "enforce"):
        return True
    m = str(spiffe_id or "")
    td = m[len("spiffe://"):].split("/", 1)[0].strip().lower() if m.startswith("spiffe://") else ""
    local = (os.getenv("SPIRE_TRUST_DOMAIN", "") or "").strip().lower().removeprefix("spiffe://").strip("/")
    if not td or td == local:
        return True
    from ..services.federation_licence import REFUSED_STATES
    verdict = _LICENCE_STATE_BY_TD.get(td) or "unevaluated"
    refused = verdict in REFUSED_STATES
    outcome = ("refused" if mode == "enforce" else "would_refuse") if refused else "allowed"
    if FEDERATION_LICENCE_CROSSINGS_TOTAL is not None:
        try:
            FEDERATION_LICENCE_CROSSINGS_TOTAL.labels(verdict=verdict, outcome=outcome).inc()
        except Exception:  # noqa: BLE001 — a metric never decides a request
            pass
    if refused:
        t = time.monotonic()
        if t - _LICENCE_WARNED.get(td, -1e9) > _LICENCE_WARN_WINDOW:
            _LICENCE_WARNED[td] = t
            logger.warning(f"[fedlicence] {outcome.upper()}: {spiffe_id} (trust domain {td}, licence verdict {verdict}, "
                           f"mode {mode})")
    return not (refused and mode == "enforce")


def licence_verdicts_snapshot() -> dict:
    """§FEDLICENCE (2026-09-28; the cross-TEG cut-off on a revoke): what this registry decided about its
    peers, for its own TEG. The TEG never evaluates a certificate: it copies this and refuses the `refused` trust domains
    while `mode` is enforce, so the one list of refusing states (REFUSED_STATES) stays here. Read the verdicts as last
    refreshed; the route refreshes first (at most once per PEER_TRUST_TTL_SECONDS)."""
    from ..services.cross_root_reservations import acts_on
    from ..services.federation_licence import REFUSED_STATES, is_partner_verdict
    mode = (os.getenv("FEDERATION_LICENCE_MODE", "off") or "off").strip().lower()
    if mode not in ("observe", "enforce"):
        mode = "off"
    verdicts = dict(sorted(_LICENCE_STATE_BY_TD.items()))
    local = (os.getenv("SPIRE_TRUST_DOMAIN", "") or "").strip().lower().removeprefix("spiffe://").strip("/")
    # V0685 85-B2: every trust domain this registry holds a row of a partner root's frame for, in ANY status (typed
    # partner, or holding the partner verdict). A row that leaves ACTIVE can leave its root in the trust bundle, so the
    # TEG keeps its certificate binding on and its fence around these domains for as long as such a row exists; only the
    # `partner` list below (ACTIVE, checked recently) lets one of them move
    # V0685 85-B3X: and every trust domain held before a partner root's frame's bundle is imported, and every partner
    # root opted in to (binding_hold_domains)
    binding = (set(_PARTNER_BINDING_DOMAINS) | set(_PARTNER_TRUST_DOMAINS) | set(_BINDING_HOLDS)) - {local, ""}
    # V0685 85-B1: a frame of a partner root (its row typed partner, or its verdict partner) is refused on the TEG legs
    # whatever its verdict: no TEG route is open to another root's frames. V0685 85-B3: with its verdict `draining` too
    refused = ({td for td, v in verdicts.items() if v in REFUSED_STATES or is_partner_verdict(v)}
               | set(_PARTNER_TRUST_DOMAINS) | binding)
    return {
        "mode": mode,
        "local_trust_domain": local,
        "verdicts": verdicts,
        "refused": sorted(refused),
        "binding": sorted(binding),
        # V0685 85-B2: the frames of partner roots this registry holds active right now (verdict `partner`, checked
        # recently). They stay in `refused`: a TEG without the partner fence refuses them all, and a TEG with it lets
        # one reach the two FX routes only while it names it in TEG_FX_PARTNERS and this list, read live, is fresh
        "partner": sorted(active_partner_domains()),
        # V0685 85-B3: the frames of partner roots whose treaty drains (verdict `draining`, checked recently). They stay
        # in `refused`; a TEG with the partner fence lets one reach the FX move only to answer a move already started
        "draining": sorted(draining_partner_domains()),
        # V0686 86-TX: the treaty acts this frame has switched on (a TEG reserves room for a partner frame's payout only
        # under one of them), and when each draining treaty ends at the latest, epoch seconds
        "acts_on": acts_on(),
        "draining_until": dict(sorted(_DRAINING_UNTIL.items())),
        "verdicts_available": _LICENCE_VERDICTS_AVAILABLE,
        "refreshed_seconds_ago": (round(time.monotonic() - _PEER_TRUST_READ_AT, 1) if _PEER_TRUST_READ_AT else None),
        "last_error": _PEER_TRUST_LAST_ERROR or None,
        # V0685 85-B3X: SHA-256 of each CA by the trust domain SPIRE filed its bundle under (null without a Workload
        # API view). A TEG binds a forwarded certificate with it while it names a partner, and never reads it otherwise
        "bundle_domains": federated_ca_fingerprints(),
        # V0685 85-B3X: whether this worker binds every client certificate now, and how fresh its copy of the holds is
        "binding_on": binding_on(),
        "binding_holds_read_seconds_ago": (round(time.time() - _BINDING_READ_STARTED, 1) if _BINDING_READ_STARTED
                                           else None),
        # V0685 85-B3X: how old this worker's view (bundle_domains) is, and how often every worker re-reads it
        **_view_age(),
    }


def _view_age() -> dict:
    try:
        from ..identity.svid_client import svid_client
        at = float(getattr(svid_client, "bundle_domains_at", 0.0) or 0.0)
        return {"bundle_domains_read_seconds_ago": (round(time.time() - at, 1) if at else None),
                "bundle_domains_refresh_seconds": svid_client.view_refresh_seconds()}
    except Exception:  # noqa: BLE001
        return {"bundle_domains_read_seconds_ago": None, "bundle_domains_refresh_seconds": None}


# ─────────────────────────────────────────────────────────────────────────────
# findings row 197 — VERIFY A HEADER-SUPPLIED CERTIFICATE, DO NOT JUST PARSE IT.
#
# `get_client_spiffe_id` accepts a certificate out of the X-SSL-Client-Cert HEADER, because a
# reverse proxy that terminated mTLS has no other way to hand it over. Until now it PARSED that
# certificate and trusted the SPIFFE ID inside it — nothing checked that it chained to a CA we
# trust. That made the app's identity decision entirely dependent on every edge in front of it
# pinning the header (row 194: EU, ASIA and all four operators did not, and a self-signed
# certificate in a plain header authenticated from the internet).
#
# The edges are pinned now. This is the half that means a future vhost mistake is no longer an
# authentication bypass: the certificate must verify against the SPIRE trust bundle.
#
# WHAT THIS VALIDATES, and why that is the whole job HERE (measured 2026-09-07): a real SVID on
# this cluster is a SINGLE leaf signed DIRECTLY by a bundle root — no intermediate, path length
# one. `/certs/bundle.0.pem` holds both federated trust domains' self-signed roots, so an ASIA
# leaf verifies against EU's bundle and vice versa. So: the leaf's validity window, an issuer
# that IS one of those roots, that root being a CA and itself in date, and the leaf's signature
# verifying under that root's public key. A deeper chain cannot be built from what nginx forwards
# (it sends the leaf only), so an unmatched issuer is REFUSED rather than guessed at.
#
# ⚠ THE BUNDLE IS RE-READ FROM DISK, NOT SNAPSHOTTED (§BATCH7). A federation approved after boot
# reaches the cert-writer's bundle on its next cycle; a verifier holding a boot-time copy would
# refuse the new peer for up to 30 minutes. Cached on (path, mtime, size) so the common case is
# still cheap.
# ─────────────────────────────────────────────────────────────────────────────

CERT_CHAIN_MODE = (os.getenv("FEDERATION_CERT_CHAIN_MODE", "enforce") or "enforce").strip().lower()

_BUNDLE_CACHE: dict = {"key": None, "roots": []}

try:  # pragma: no cover - import guard, as elsewhere in this codebase
    from prometheus_client import Counter as _Counter

    _CHAIN_REFUSED = _Counter(
        "registry_federation_cert_chain_refused_total",
        "Header-supplied client certificates refused for not chaining to a trusted SPIFFE root",
    )
except Exception:  # pragma: no cover
    _CHAIN_REFUSED = None


def _inc_chain_refused() -> None:
    if _CHAIN_REFUSED is not None:
        try:
            _CHAIN_REFUSED.inc()
        except Exception:  # never let bookkeeping fail an auth decision
            pass


def _bundle_path() -> Optional[str]:
    """The trust bundle to verify against — the SAME rule the outbound client uses.

    Reuses `svid_client._freshest_bundle_path()` (§BATCH7: the SVID stays the boot snapshot's,
    trust follows the freshest file) so there is ONE answer to "which bundle is current" rather
    than two that drift. Falls back to the cert-writer's on-disk path when the singleton is not
    initialised — a fresh process holds an unloaded singleton, which is its own standing gotcha.
    """
    try:
        from ..identity.svid_client import svid_client
        p = svid_client._freshest_bundle_path()
        if p and os.path.exists(p) and os.path.getsize(p) > 0:
            return p
    except Exception:  # noqa: BLE001 - never let trust-path discovery raise into auth
        pass
    cert_dir = os.getenv("SVID_CERT_DIR", os.getenv("CERT_DIR", "/certs"))
    disk = os.path.join(cert_dir, "bundle.0.pem")
    return disk if os.path.exists(disk) and os.path.getsize(disk) > 0 else None


def _load_trust_roots() -> list:
    """Parse the trust bundle into certificates, re-reading when the file changes."""
    path = _bundle_path()
    if not path:
        return []
    try:
        st = os.stat(path)
        key = (path, st.st_mtime, st.st_size)
    except OSError:
        return []
    if _BUNDLE_CACHE.get("key") == key:
        return _BUNDLE_CACHE["roots"]
    roots = []
    try:
        raw = open(path, "rb").read()
        marker = b"-----END CERTIFICATE-----"
        for blk in raw.split(marker):
            if b"BEGIN CERTIFICATE" in blk:
                try:
                    roots.append(x509.load_pem_x509_certificate(blk + marker + b"\n", default_backend()))
                except Exception as e:  # noqa: BLE001
                    logger.warning(f"[cert-chain] skipping an unparseable entry in {path}: {e}")
    except OSError as e:
        logger.warning(f"[cert-chain] cannot read trust bundle {path}: {e}")
        return []
    _BUNDLE_CACHE["key"] = key
    _BUNDLE_CACHE["roots"] = roots
    logger.info(f"[cert-chain] trust bundle loaded: {len(roots)} root(s) from {path}")
    return roots


def _signature_verifies(leaf, issuer) -> bool:
    """Does `issuer`'s public key actually sign `leaf`? Covers the key types SPIRE issues."""
    from cryptography.hazmat.primitives.asymmetric import ec, rsa, ed25519, padding
    pub = issuer.public_key()
    try:
        if isinstance(pub, ec.EllipticCurvePublicKey):
            pub.verify(leaf.signature, leaf.tbs_certificate_bytes,
                       ec.ECDSA(leaf.signature_hash_algorithm))
        elif isinstance(pub, rsa.RSAPublicKey):
            pub.verify(leaf.signature, leaf.tbs_certificate_bytes,
                       padding.PKCS1v15(), leaf.signature_hash_algorithm)
        elif isinstance(pub, ed25519.Ed25519PublicKey):
            pub.verify(leaf.signature, leaf.tbs_certificate_bytes)
        else:
            logger.warning(f"[cert-chain] unsupported issuer key type {type(pub).__name__}")
            return False
        return True
    except Exception:  # noqa: BLE001 - an invalid signature raises; that is the answer
        return False


def _is_ca(cert) -> bool:
    try:
        bc = cert.extensions.get_extension_for_class(x509.BasicConstraints).value
        return bool(bc.ca)
    except x509.ExtensionNotFound:
        return False
    except Exception:  # noqa: BLE001
        return False


def verify_cert_against_bundle(cert_der: bytes) -> tuple:
    """(ok, reason) — does this certificate chain to a root in our SPIRE trust bundle?

    Returns (True, "") only when the leaf is in date, its issuer is a CA root we hold that is
    itself in date, and the leaf's signature verifies under that root's key.
    """
    import datetime as _dt
    try:
        leaf = x509.load_der_x509_certificate(cert_der, default_backend())
    except Exception as e:  # noqa: BLE001
        return False, f"unparseable certificate ({e.__class__.__name__})"

    now = _dt.datetime.now(_dt.timezone.utc)
    try:
        not_before = leaf.not_valid_before_utc
        not_after = leaf.not_valid_after_utc
    except AttributeError:  # cryptography < 42 exposes naive UTC datetimes
        not_before = leaf.not_valid_before.replace(tzinfo=_dt.timezone.utc)
        not_after = leaf.not_valid_after.replace(tzinfo=_dt.timezone.utc)
    if now < not_before:
        return False, f"certificate not yet valid (notBefore {not_before.isoformat()})"
    if now > not_after:
        return False, f"certificate expired (notAfter {not_after.isoformat()})"

    roots = _load_trust_roots()
    if not roots:
        # NEVER fail OPEN here. A node with no readable bundle cannot verify anything, and
        # "we could not check" must not read as "it was fine" — that is the whole class this
        # change exists to close.
        return False, "no trust bundle available to verify against"

    candidates = [r for r in roots if r.subject == leaf.issuer]
    if not candidates:
        return False, (f"issuer is not a root in our trust bundle "
                       f"({leaf.issuer.rfc4514_string()[:80]})")
    for root in candidates:
        if not _is_ca(root):
            continue
        try:
            r_after = root.not_valid_after_utc
        except AttributeError:
            r_after = root.not_valid_after.replace(tzinfo=_dt.timezone.utc)
        if now > r_after:
            continue
        if _signature_verifies(leaf, root):
            return True, ""
    return False, "signature does not verify against any trusted root"


def _spiffe_trust_domains(cert) -> set:
    """The trust domains a certificate's spiffe:// URI SANs name (a SPIRE CA names its own as spiffe://<td>)."""
    try:
        san = cert.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_ALTERNATIVE_NAME).value
    except Exception:  # noqa: BLE001 - no SAN: no SPIFFE name
        return set()
    out = set()
    for uri in san.get_values_for_type(x509.UniformResourceIdentifier):
        if str(uri).startswith("spiffe://"):
            out.add(str(uri)[len("spiffe://"):].split("/", 1)[0].strip().lower())
    out.discard("")
    return out


# V0685 85-B3X: the trust domain a CA counts for is the one whose bundle holds it. The SPIRE Workload API delivers this
# frame's own bundle under its own trust domain and each federated bundle under the trust domain this frame's SPIRE
# server federated it for (svid_client.domain_authorities_of).


def _federated_cas_by_domain():
    """{trust domain: its CA certificates} as this process last read them from the SPIRE Workload API; None when it
    holds none."""
    try:
        from ..identity.svid_client import svid_client
        return svid_client.domain_authorities()
    except Exception:  # noqa: BLE001 - no view: the binding refuses
        return None


def federated_ca_fingerprints() -> Optional[dict]:
    """V0685 85-B3X: {trust domain: sorted SHA-256 hex of each of its CA certificates}, by the trust domain SPIRE filed
    each bundle under; None when this process holds no Workload API view."""
    view = _federated_cas_by_domain()
    if view is None:
        return None
    from cryptography.hazmat.primitives import hashes
    return {td: sorted({c.fingerprint(hashes.SHA256()).hex() for c in cas or ()}) for td, cas in view.items() if td}


def _own_trust_domain() -> str:
    return (os.getenv("SPIRE_TRUST_DOMAIN", "") or "").strip().lower().removeprefix("spiffe://").strip("/")


def _own_svid_leaf():
    """This registry's own SVID leaf: the Workload API's (svid_client), else $SVID_CERT_DIR/svid.0.pem. None if none."""
    paths = []
    try:
        from ..identity.svid_client import svid_client
        if svid_client.cert_path and not svid_client.is_using_mock():
            paths.append(str(svid_client.cert_path))
    except Exception:  # noqa: BLE001
        pass
    paths.append(os.path.join(os.getenv("SVID_CERT_DIR", os.getenv("CERT_DIR", "/certs")), "svid.0.pem"))
    for path in paths:
        try:
            raw = open(path, "rb").read()
            marker = b"-----END CERTIFICATE-----"
            first = raw.split(marker)[0]
            if b"BEGIN CERTIFICATE" in first:
                return x509.load_pem_x509_certificate(first + marker + b"\n", default_backend())
        except Exception:  # noqa: BLE001
            continue
    return None


def own_ca_fingerprints(roots) -> frozenset:
    """V0685 85-B3X: SHA-256 of each CA of this frame's own trust domain in the trust bundle that signed this registry's
    own SVID directly: a source a partner cannot feed. Never raises."""
    from cryptography.hazmat.primitives import hashes
    out = set()
    own = _own_trust_domain()
    leaf = _own_svid_leaf()
    if not own or leaf is None:
        return frozenset()
    for root in roots or ():
        try:
            if root.subject == leaf.issuer and _is_ca(root) and _spiffe_trust_domains(root) == {own} \
                    and _signature_verifies(leaf, root):
                out.add(root.fingerprint(hashes.SHA256()).hex())
        except Exception:  # noqa: BLE001
            continue
    return frozenset(out)


def issuer_binding_refusal(cert_der: bytes) -> Optional[str]:
    """V0685 85-B2X: why a client certificate does not count while the binding is on (binding_on): it must name exactly
    one SPIFFE trust domain, and a CA root in the trust bundle that names that same trust domain, is in date and signed
    it directly. V0685 85-B3X: and that CA must be one SPIRE delivered in that trust domain's own bundle
    (federated_ca_fingerprints); a certificate of this frame's own trust domain also counts under a CA of
    own_ca_fingerprints(), so a missing view never refuses this frame's own services. None when it counts, and always
    None while the binding is off."""
    if not binding_on():
        return None
    import datetime as _dt
    try:
        leaf = x509.load_der_x509_certificate(cert_der, default_backend())
    except Exception as e:  # noqa: BLE001
        return f"unparseable certificate ({e.__class__.__name__})"
    tds = _spiffe_trust_domains(leaf)
    if len(tds) != 1:
        return f"it names {len(tds)} SPIFFE trust domains, not one"
    td = next(iter(tds))
    roots = _load_trust_roots()
    if not roots:
        return "no trust bundle available to verify against"
    view = federated_ca_fingerprints()
    own_bundle = frozenset((view or {}).get(td) or ())
    if td == _own_trust_domain():
        own_bundle |= own_ca_fingerprints(roots)
        if view is None and not own_bundle:
            return ("this registry holds no trust bundle by trust domain from SPIRE, and no CA of its own trust domain "
                    "that signed its own SVID, to bind it with")
    elif view is None:
        return "this registry holds no trust bundle by trust domain from SPIRE to bind it with"
    from cryptography.hazmat.primitives import hashes
    filed_elsewhere = False
    now = _dt.datetime.now(_dt.timezone.utc)
    for root in roots:
        if root.subject != leaf.issuer or not _is_ca(root) or _spiffe_trust_domains(root) != {td}:
            continue
        try:
            r_before, r_after = root.not_valid_before_utc, root.not_valid_after_utc
        except AttributeError:
            r_before = root.not_valid_before.replace(tzinfo=_dt.timezone.utc)
            r_after = root.not_valid_after.replace(tzinfo=_dt.timezone.utc)
        if now < r_before or now > r_after:
            continue
        if _signature_verifies(leaf, root):
            if root.fingerprint(hashes.SHA256()).hex() in own_bundle:
                return None
            filed_elsewhere = True
    if filed_elsewhere:
        return f"the CA that signed it names {td} but is not in the trust bundle SPIRE holds for {td}"
    return f"no CA of {td} in the trust bundle signed it directly"


def extract_spiffe_id_from_cert(cert_der: bytes) -> Optional[str]:
    """Extract SPIFFE ID from X.509 certificate
    
    Args:
        cert_der: DER-encoded certificate bytes
        
    Returns:
        SPIFFE ID string or None if not found
    """
    try:
        # Parse the certificate
        cert = x509.load_der_x509_certificate(cert_der, default_backend())
        
        # Look for SPIFFE ID in Subject Alternative Names
        try:
            san_ext = cert.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_ALTERNATIVE_NAME)
            for san in san_ext.value:
                if isinstance(san, x509.UniformResourceIdentifier):
                    uri = san.value
                    if uri.startswith("spiffe://"):
                        logger.debug(f"Found SPIFFE ID in SAN: {uri}")
                        return uri
        except x509.ExtensionNotFound:
            pass
        
        # Fallback: Look for SPIFFE ID in Subject CN (less standard but sometimes used)
        for attribute in cert.subject:
            if attribute.oid == NameOID.COMMON_NAME:
                cn = attribute.value
                if cn.startswith("spiffe://"):
                    logger.debug(f"Found SPIFFE ID in CN: {cn}")
                    return cn
        
        logger.warning("No SPIFFE ID found in certificate")
        return None
        
    except Exception as e:
        logger.error(f"Error extracting SPIFFE ID from certificate: {e}")
        return None


# ─────────────────────────────────────────────────────────────────────────────
# §MTLSHOPS G2 (2026-09-15) — THE TERMINATOR VOUCHES FOR THE CERTIFICATE HEADERS.
#
# Row 197 made a header-supplied certificate CHAIN to our trust bundle, which proves the certificate is genuine. Whether the
# request came through this frame's own TLS terminator is a second question, answered by a marker: the headers count only
# beside X-Registry-Proxy-Auth equal to REGISTRY_PROXY_TRUST_SECRET, which only this frame's terminators set
# (nginx-federation, and the frame's own registry gateway), and only with the verdict SUCCESS. Without a usable secret (32+
# characters) the header path is OFF: a caller presenting a certificate is refused, never believed. The event store's rule
# (§SOVKIT T2) and the TEG's (G1). A reader asks forwarded_client_cert; a presence check (the admin path throttle's
# exemption, the admission lane) asks forwarded_cert_vouched.
# ─────────────────────────────────────────────────────────────────────────────

PROXY_MARKER_HEADER = "X-Registry-Proxy-Auth"
_MIN_PROXY_SECRET_LEN = 32
_UNVOUCHED = {"count": 0, "last": 0.0}

try:  # pragma: no cover - import guard, as above
    from prometheus_client import Counter as _UCounter

    _UNVOUCHED_TOTAL = _UCounter(
        "registry_forwarded_cert_unvouched_total",
        "Forwarded client certificates ignored because this frame's terminator did not vouch for them (marker and SUCCESS)",
    )
except Exception:  # pragma: no cover
    _UNVOUCHED_TOTAL = None


def proxy_secret_usable(value: Optional[str]) -> bool:
    """A marker secret counts only when it is long enough to be one; a short or trivial value counts as unset."""
    v = (value or "").strip()
    return len(v) >= _MIN_PROXY_SECRET_LEN and len(set(v)) > 4


def method1_proxy_trust() -> bool:
    """True when the header path is on: this registry holds a usable REGISTRY_PROXY_TRUST_SECRET."""
    return proxy_secret_usable(os.getenv("REGISTRY_PROXY_TRUST_SECRET"))


def forwarded_cert_vouched(headers) -> bool:
    """True only when the request carries a forwarded certificate AND this frame's own terminator vouched for it:
    X-Registry-Proxy-Auth equals a usable REGISTRY_PROXY_TRUST_SECRET (constant time) and nginx's verdict is SUCCESS.
    No side effects, so a presence check may ask it on every request."""
    if not headers.get("X-SSL-Client-Cert"):
        return False
    configured = (os.getenv("REGISTRY_PROXY_TRUST_SECRET") or "").strip()
    if not proxy_secret_usable(configured):
        return False
    presented = headers.get(PROXY_MARKER_HEADER)
    if not presented or not hmac.compare_digest(str(presented).encode(), configured.encode()):
        return False
    return (headers.get("X-SSL-Client-Verify") or "").strip() == "SUCCESS"


OPERATOR_LANE_REFUSAL = ("the operator lane is served only through this frame's mTLS federation terminator: a cloud operator "
                         "reaches it at its parent frame's federation address, presenting its SVID")


async def require_vouched_peer_cert(request: Request) -> None:
    """§OPLANE (V0614): the federation-lane aliases of an operator's licence-carrying calls (self-logs, self-restart, the
    IRONHAND proxy) answer only a request this frame's own terminator vouched for. On a public host a licence alone never
    reaches them; the licence stays the route's own check, the certificate is the second factor."""
    if not forwarded_cert_vouched(request.headers):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=OPERATOR_LANE_REFUSAL)
    # 87-TS: the certificate the terminator vouched for meets the same reader as every other door of the federation lane: the binding to a CA of its
    # own trust domain (a partner root's CA can sign a certificate that names OUR trust domain, and the gateway's flat bundle holds every federated
    # root), the trust set and the treaty's route list, in that order and with those words, BEFORE the route's own licence check. While nothing is
    # held, opted in to or partnered (binding_on() is false) nothing is parsed and the guard is the vouching alone, as before.
    await refresh_peer_trust_domains()
    await refresh_binding_holds()
    if binding_on():
        await get_client_spiffe_id(request)


def forwarded_client_cert(headers) -> Optional[str]:
    """The URL-escaped certificate nginx forwarded, only when forwarded_cert_vouched; otherwise None, counted and
    (throttled) logged. The registry's ONE reader of X-SSL-Client-Cert."""
    value = headers.get("X-SSL-Client-Cert")
    if not value:
        return None
    if forwarded_cert_vouched(headers):
        return value
    if _UNVOUCHED_TOTAL is not None:
        try:
            _UNVOUCHED_TOTAL.inc()
        except Exception:  # never let bookkeeping fail an auth decision
            pass
    _UNVOUCHED["count"] += 1
    now = time.monotonic()
    if now - _UNVOUCHED["last"] >= 60.0:
        logger.warning(
            "[mTLS] ignored X-SSL-Client-Cert without this frame's terminator marker and SUCCESS "
            "(%d since the last line; header path %s)",
            _UNVOUCHED["count"], "on" if method1_proxy_trust() else "OFF: REGISTRY_PROXY_TRUST_SECRET unset",
        )
        _UNVOUCHED["count"] = 0
        _UNVOUCHED["last"] = now
    return None


async def get_client_spiffe_id(request: Request) -> str:
    """FastAPI dependency to extract and validate client SPIFFE ID from mTLS connection
    
    Args:
        request: FastAPI request object
        
    Returns:
        Validated SPIFFE ID string
        
    Raises:
        HTTPException: If no valid client certificate or SPIFFE ID found
    """
    # Check if the request has client certificate info
    # This depends on how the ASGI server passes the client cert
    # Common patterns:
    # - Uvicorn with --ssl-cert-reqs: request.headers.get("X-SSL-Client-Cert")
    # - Direct TLS termination: request.scope.get("extensions", {}).get("tls", {})
    
    # Try to get client certificate from various possible locations
    client_cert_pem = None
    client_cert_der = None
    
    # Method 1: Check request extensions (Uvicorn with proper TLS)
    tls_info = request.scope.get("extensions", {}).get("tls", {})
    if tls_info and "client_cert_chain" in tls_info:
        # Get the first certificate in the chain (the client's certificate)
        client_cert_chain = tls_info.get("client_cert_chain", [])
        if client_cert_chain:
            client_cert_der = client_cert_chain[0]
    
    # Method 2: Check for X-SSL headers (reverse proxy setup)
    # ⚠ findings row 197 — THIS IS THE ONLY PATH WHERE THE CERTIFICATE IS HEARSAY. Methods 1 and 3
    # come from a TLS handshake this process took part in, so the certificate was verified by the
    # server that terminated it. A header is a claim, and `from_header` is what tells the check
    # below which of the two it is holding.
    from_header = False
    if not client_cert_der:
        client_cert_header = forwarded_client_cert(request.headers)
        if client_cert_header:
            from_header = True
            # The header usually contains URL-encoded PEM certificate
            import urllib.parse
            client_cert_pem = urllib.parse.unquote(client_cert_header)
            # Convert PEM to DER
            from cryptography.hazmat.primitives import serialization
            try:
                cert = x509.load_pem_x509_certificate(client_cert_pem.encode(), default_backend())
                client_cert_der = cert.public_bytes(serialization.Encoding.DER)
            except Exception as e:
                logger.error(f"Failed to parse client certificate from header: {e}")
    
    # Method 3: Check transport info (some ASGI servers)
    if not client_cert_der:
        transport = request.scope.get("transport", {})
        if "peercert_bin" in transport:
            client_cert_der = transport["peercert_bin"]
    
    if not client_cert_der:
        logger.warning("No client certificate found in request")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Client certificate required for mTLS authentication"
        )

    # findings row 197 — a header-supplied certificate must CHAIN to our trust bundle before any
    # identity is read out of it. `off` disables the check, `shadow` logs what it would have
    # refused (for a roll that wants to watch real traffic first), `enforce` is the default and
    # refuses. Certificates from a real handshake skip this: they were already verified.
    if from_header and CERT_CHAIN_MODE != "off":
        ok, why = verify_cert_against_bundle(client_cert_der)
        if not ok:
            if CERT_CHAIN_MODE == "shadow":
                logger.warning(
                    f"[cert-chain][SHADOW] would refuse a header-supplied certificate: {why}"
                )
            else:
                logger.warning(f"[cert-chain] refusing a header-supplied certificate: {why}")
                _inc_chain_refused()
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Client certificate does not chain to a trusted SPIFFE root",
                )
        elif CERT_CHAIN_MODE == "shadow":
            logger.debug("[cert-chain][SHADOW] header-supplied certificate verified")

    # Extract SPIFFE ID from certificate
    spiffe_id = extract_spiffe_id_from_cert(client_cert_der)

    if not spiffe_id:
        logger.warning("No SPIFFE ID found in client certificate")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Valid SPIFFE ID required in client certificate"
        )

    # the peer rows (the trust set, the verdicts and, V0685 85-B2X, the partners held) read at most once per
    # PEER_TRUST_TTL_SECONDS, right before the first check that depends on them; V0685 85-B3X: and the binding holds, at
    # most once per binding_read_seconds()
    await refresh_peer_trust_domains()
    await refresh_binding_holds()

    # V0685 85-B2X: while the binding is on (a partner held, V0685 85-B3X: or a hold kept before a partner's bundle is
    # imported), whichever way the certificate arrived and whatever the chain mode, it counts only when a CA of its own
    # trust domain signed it directly. Inert while the binding is off.
    _binding = issuer_binding_refusal(client_cert_der)
    if _binding:
        logger.warning(f"[cert-chain] refusing a client certificate while a partner is held: {_binding}")
        _inc_chain_refused()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Client certificate is not signed by a CA of its own trust domain",
        )

    # Validate SPIFFE ID format and trust domain (supports cross-frame federation): the env list plus every ACTIVE
    # frame peer row (§HELLOFRAME: an approve is what makes a peer trusted, a revoke what makes it untrusted), as read
    # above
    if not is_trusted_spiffe_id(spiffe_id):
        logger.warning(f"Client SPIFFE ID from untrusted domain: {spiffe_id} (trusted: {', '.join(trusted_spiffe_domains())})")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Client certificate from untrusted SPIFFE domain"
        )
    
    # V0685 85-B1: a frame of a partner root reaches only the treaty's route list
    _scope = treaty_scope_refusal(spiffe_id, *request_line(request))
    if _scope is not None:
        logger.warning(f"[treaty] refused {spiffe_id}: {_scope.detail}")
        raise _scope

    logger.info(f"Authenticated client with SPIFFE ID: {spiffe_id}")
    return spiffe_id


async def require_central_registry_health_checker(spiffe_id: str = Depends(get_client_spiffe_id)) -> str:
    """FastAPI dependency to require specific SPIFFE ID for health check access
    
    Args:
        spiffe_id: Client SPIFFE ID from mTLS authentication
        
    Returns:
        Validated SPIFFE ID
        
    Raises:
        HTTPException: If SPIFFE ID is not authorized for health checks
    """
    # Check if the SPIFFE ID is authorized for health checks
    # Accept both generic central registry ID and specific health checker ID
    allowed_ids = []
    for domain in TRUSTED_SPIFFE_DOMAINS:
        allowed_ids.append(f"spiffe://{domain}/service/central-registry")
        allowed_ids.append(f"spiffe://{domain}/service/central-registry-health-checker")
    
    if spiffe_id not in allowed_ids:
        logger.warning(f"Unauthorized SPIFFE ID for health check: {spiffe_id}")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Client not authorized for health check access"
        )
    
    return spiffe_id


if method1_proxy_trust():
    logger.info("[mTLS] header path on: X-SSL-Client-* counts only with X-Registry-Proxy-Auth from this frame's terminators and SUCCESS")
else:
    logger.warning(
        "[mTLS] header path OFF: REGISTRY_PROXY_TRUST_SECRET is unset or shorter than 32 characters, so a caller presenting "
        "a certificate through nginx-federation is refused until it is set and the terminators send X-Registry-Proxy-Auth"
    )
