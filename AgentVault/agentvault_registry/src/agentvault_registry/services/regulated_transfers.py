"""V0680 79-RB (order gwo_ef18aa8836a52b08fa0a1c18; DESIGN_2026-11-29_MORE_REGULATED_ACTS.md release 1, the lead's picks): two more acts a
regulator can certify, `fx.conversion` and `transfer.cross_registry`, and the jurisdiction profile's `fx` and `cross_transfer` features kept where
the money moves.

  - THE FX ACT and the `fx` feature are checked at the five places of POST /teg/cross-registry-transfer that send FX money (the gateway route
    for a receiver or a currency it cannot resolve, the gateway route with no local booth, the reserve-frame route and the booth swap), each
    before `attempt.mark_dispatched()`. Before, the `fx` feature was read at the quote only, which moves nothing.
  - THE CROSS-REGISTRY ACT and the `cross_transfer` feature are checked where the payment is COMMITTED, never where it is SETTLED after the
    work is delivered: an agent's own transfer (the route itself), the A2A authorization to a payee on another registry, and the Guild award to
    a bid from another registry (an organization's door awards through it). A settlement of an earlier commitment (the A2A settle, the Guild's
    settle and dispute payouts, the replay of a held payout) carries this registry's own marker and is not checked again.
  - THE MARKER: HMAC-SHA256 over the request's Idempotency-Key and the SHA-256 of its exact body, under a key derived from API_KEY_SECRET,
    which is refused by shape (at least 32 characters, no placeholder word) and never logged. Compared in constant time. A marker that is
    absent, forged, or replayed on another key or body is no marker: that request is checked as a commitment (and parks if the act is declared
    and nothing covers it).

Every check is inert until a registry declares something: with JURISDICTION_MODE off, or nothing denied, limited or declared, it reads one cached
profile at most and changes nothing.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
from decimal import Decimal
from typing import Any, Dict, Optional, Tuple

from fastapi import HTTPException

logger = logging.getLogger(__name__)

FX_ACT = "fx.conversion"
CROSS_REGISTRY_ACT = "transfer.cross_registry"
MARKER_HEADER = "X-Settles-Commitment"
_CONTEXT = b"tp-regauth-settlement-marker-v1"
MIN_SECRET_LENGTH = 32
_PLACEHOLDER_WORDS = ("changeme", "change-me", "placeholder", "example", "your-key", "secret-here")
_refusal_logged = False


# ---- the settlement marker ------------------------------------------------------------------------------------------------------

def _marker_key() -> Optional[bytes]:
    """The marker's key, derived from API_KEY_SECRET, or None when the secret is unset or refused by shape (logged once, never the value)."""
    global _refusal_logged
    secret = (os.getenv("API_KEY_SECRET") or "").strip()
    if len(secret) < MIN_SECRET_LENGTH or any(w in secret.lower() for w in _PLACEHOLDER_WORDS):
        if not _refusal_logged:
            logger.error("[REGAUTH] API_KEY_SECRET is unset or refused by shape (need >= %d characters and no placeholder word): no "
                         "settlement marker is made or accepted on this registry, so a settlement is checked as a commitment",
                         MIN_SECRET_LENGTH)
            _refusal_logged = True
        return None
    return hmac.new(secret.encode("utf-8"), _CONTEXT, hashlib.sha256).digest()


def can_mark() -> bool:
    """Whether this registry can mark its own settlements at all. Without a marker a settlement is checked as a new commitment, and one to
    another network cannot name the promise it pays (services/cross_root_reservations): such a promise is refused before it is made."""
    return _marker_key() is not None


def settlement_marker(idempotency_key: Optional[str], body: bytes) -> Optional[str]:
    """The marker a settlement of an earlier commitment carries, bound to its Idempotency-Key and the SHA-256 of its exact body."""
    key = _marker_key()
    if key is None or not idempotency_key:
        return None
    msg = idempotency_key.encode("utf-8") + b"\n" + hashlib.sha256(body or b"").hexdigest().encode("ascii")
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def marker_settles(presented: Optional[str], idempotency_key: Optional[str], body: bytes) -> bool:
    """True only for this registry's own marker over this very key and body; constant-time."""
    expected = settlement_marker(idempotency_key, body)
    if not expected or not presented:
        return False
    return hmac.compare_digest(str(presented).encode("utf-8"), expected.encode("utf-8"))


def settlement_request(payload: Dict[str, Any], idempotency_key: Optional[str]) -> Tuple[bytes, Dict[str, str]]:
    """The exact body and the headers a settlement caller sends (Content-Type, Idempotency-Key and the marker); the marker covers these bytes."""
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    marker = settlement_marker(idempotency_key, body)
    if marker:
        headers[MARKER_HEADER] = marker
    return body, headers


async def request_settles(request: Any, idempotency_key: Optional[str]) -> bool:
    """Whether a request is a settlement of an earlier commitment: it carries this registry's marker over its own key and body."""
    headers = getattr(request, "headers", None)
    presented = headers.get(MARKER_HEADER) if headers is not None else None
    if not presented:
        return False
    try:
        body = await request.body()
    except Exception:  # noqa: BLE001 -- a body that cannot be read is no settlement
        return False
    ok = marker_settles(presented, idempotency_key, body)
    if not ok:
        logger.warning("[REGAUTH] a settlement marker that does not match its request (forged, or replayed on another key or body): the "
                       "request is checked as a commitment")
    return ok


# ---- the settlement's own key ----------------------------------------------------------------------------------------------------

SETTLEMENT_KEY_PREFIX = "a2a-settle-"       # routers/a2a_payment._settlement_key


def check_settlement_key(idempotency_key: Optional[str], settles: bool) -> None:
    """A payment's settlement keeps its answer under a key of its own, and a transfer endpoint keeps a key for whoever sends it
    first: where this registry can mark its settlements, such a key is taken only from one of them (422)."""
    if idempotency_key and idempotency_key.startswith(SETTLEMENT_KEY_PREFIX) and not settles and can_mark():
        raise HTTPException(status_code=422,
                            detail="This Idempotency-Key belongs to the settlement of a payment. Choose another.")


# ---- the gates -------------------------------------------------------------------------------------------------------------------

def _fx_touched(profile: Optional[Dict[str, Any]]) -> bool:
    """Whether a profile denies `fx` or declares `fx.conversion`."""
    from . import jurisdiction as _juris
    from . import regulatory_auth as _regauth
    if not profile:
        return False
    return "fx" in (_juris.features_denied(profile) or []) or _regauth.declared_requirement(profile, FX_ACT) is not None


async def check_fx(db: Any, *, actor: str = "") -> None:
    """The `fx` feature, then the `fx.conversion` act: deny-only, before any FX money moves. A profile that says nothing about fx is read
    once (cached) and nothing else happens: before V0680 the `fx` feature was read at the quote only, so these places counted no decision."""
    from . import jurisdiction as _juris
    from . import regulatory_auth as _regauth
    if _juris.mode() == "off" or not _fx_touched(await _juris.get_profile(db)):
        return
    await _juris.check_jurisdiction(db, "fx", actor=actor)
    await _regauth.check_regulatory_authorization(db, FX_ACT, actor=actor)


async def check_cross_registry(db: Any, *, amount: Any, actor: str = "") -> None:
    """The `cross_transfer` feature (with its amount limit), then the `transfer.cross_registry` act: deny-only, before the commitment. The
    feature is read as the route read it before V0680 (its decision counted); the act returns at once while nothing declares it."""
    from . import jurisdiction as _juris
    from . import regulatory_auth as _regauth
    await _juris.check_jurisdiction(db, "cross_transfer", amount=float(Decimal(str(amount))), actor=actor)
    await _regauth.check_regulatory_authorization(db, CROSS_REGISTRY_ACT, actor=actor)


def mark_settles(request: Any, settles: bool) -> None:
    """Remember on the request whether it settles an earlier commitment, for the FX dispatches the same route reaches."""
    state = getattr(request, "state", None)
    if state is not None:
        state.regauth_settles = settles


async def check_fx_dispatch(db: Any, request: Any, *, actor: str = "") -> None:
    """At each FX dispatch of the cross-registry route: the FX checks, unless the request settles an earlier commitment."""
    if getattr(getattr(request, "state", None), "regauth_settles", False):
        return
    await check_fx(db, actor=actor)


def _profile_touches(profile: Optional[Dict[str, Any]]) -> bool:
    """Whether a profile says anything the commitment checks read: `fx` or `cross_transfer` denied, a transfer limit, or either act declared."""
    from . import jurisdiction as _juris
    from . import regulatory_auth as _regauth
    if not profile:
        return False
    if {"fx", "cross_transfer"} & set(_juris.features_denied(profile) or []):
        return True
    if isinstance(profile.get("limits"), dict) and profile["limits"].get("max_transfer_amount") is not None:
        return True
    return any(_regauth.declared_requirement(profile, a) is not None for a in (FX_ACT, CROSS_REGISTRY_ACT))


async def check_commitment(db: Any, *, sender_did: str, payee_did: str, amount: Any, actor: str = "") -> None:
    """Where a payment to `payee_did` is committed (pre-escrow): a payee on another registry is a cross-registry transfer (its feature and act),
    and one in another currency, or one whose route cannot be told, is FX too. Inert unless the profile says something these checks read."""
    from . import jurisdiction as _juris
    if _juris.mode() == "off":
        return
    if not _profile_touches(await _juris.get_profile(db)):
        return
    method = "unknown"
    try:
        from .smart_transfer import derive_route
        dec = await derive_route(db, sender_did=sender_did, receiver_did=payee_did, amount=str(amount))
        method = str(getattr(dec, "method", "") or "unknown")
    except Exception as e:  # noqa: BLE001 -- a route that cannot be told is checked as the strictest one, never let through
        logger.warning("[REGAUTH] the route to %s was not told at the commitment (%s): checked as cross-registry and FX", payee_did, type(e).__name__)
    if method == "local":
        return
    await check_cross_registry(db, amount=amount, actor=actor)
    if method not in ("2pc", "async"):                  # fx, refused or unknown
        await check_fx(db, actor=actor)
