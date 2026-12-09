"""V0682 82-O2: a regulator frame writes only its own documents on this registry, decided here as well as observed.

Rule O2 (opa_invariants, the policy agentvault.invariants.regulator_caller_write_ok): a caller whose VERIFIED licence carries the regulator
role may read, and may write only the routes its own clients call: the delivery of its regulatory certificates, their withdrawals, and an
audit read under a live grant (named_writes). Until this module the rule was only observed: the policy engine counted each other write and
refused nothing. REGULATOR_WRITE_MODE (env-only, read on every call) decides it in Python too:

  off      (the default, and any word this module does not know) as before: the observation only, nothing here reads or counts
  shadow   each non-read from a regulator frame outside the named routes is counted and logged, and goes on
  enforce  that request is refused (403) before its route runs, counted the same way

The gate runs where the observation runs (core/federation_auth.get_federation_identity, on each of its three lanes), so what a shadow count
measured is exactly what enforce refuses. It reads the caller the way the observation does (opa_invariants.regulator_of: the peer row the
federation sync verified, never anything the request says; this frame and an identity with no trust domain are never asked) and the route
as the matched route's path template (opa_invariants.route_of). It does not need the policy engine: with OPA off it decides the same.

A caller whose role cannot be read is counted "unreadable": refused in enforce (503, nothing done), never in shadow.

  federation_regulator_writes_total{mode, decision, method, route}    decision: named | outside | unreadable
  (outside under enforce is a refusal; only regulator callers are counted)
"""
from __future__ import annotations

import logging
import os
import time
from typing import Any, Dict, FrozenSet, Optional, Tuple

from fastapi import HTTPException, status

logger = logging.getLogger(__name__)

MODES = ("off", "shadow", "enforce")
READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

try:
    from prometheus_client import Counter

    WRITES = Counter("federation_regulator_writes_total",
                     "V0682 82-O2: non-read federation calls from a regulator frame, by the mode that decided them and the matched route",
                     labelnames=["mode", "decision", "method", "route"])
except Exception:  # pragma: no cover - prometheus_client is a requirement
    WRITES = None

_WARNED: Dict[Tuple[str, str, str], list] = {}      # (decision, method, route) -> [last warning (monotonic), held back since]
_WARN_EVERY = 60.0


def mode() -> str:
    """REGULATOR_WRITE_MODE; off unless set, and off for any word this module does not know."""
    word = str(os.getenv("REGULATOR_WRITE_MODE", "off")).strip().lower()
    return word if word in MODES else "off"


def named_writes() -> FrozenSet[Tuple[str, str]]:
    """The writes a regulator frame makes here: the routes its own clients call. The policy's regulator_write_routes equal these (a registry
    test keeps them so)."""
    from agentvault_registry.services import audit_passport
    from agentvault_registry.services import regulatory_certificates as rc
    return frozenset({("POST", rc.FEDERATION_PATH), ("POST", rc.WITHDRAWALS_PATH), ("POST", audit_passport.FEDERATION_PATH)})


def _count(m: str, decision: str, method: str, route: str) -> None:
    try:
        if WRITES is not None:
            WRITES.labels(mode=m, decision=decision, method=method, route=route).inc()
    except Exception:  # noqa: BLE001
        pass


def _warn(m: str, decision: str, method: str, route: str, spiffe_id: str) -> None:
    """One WARNING line per decision and route a minute, naming how many it held back (the counter has every one)."""
    key = (decision, method, route)
    now = time.monotonic()
    w = _WARNED.setdefault(key, [0.0, 0])
    if w[0] and now - w[0] < _WARN_EVERY:
        w[1] += 1
        return
    held, w[0], w[1] = w[1], now, 0
    logger.warning("[REGULATOR-WRITE] mode=%s decision=%s caller=%s %s %s%s", m, decision, spiffe_id, method, route,
                   f" (+{held} held back in the last minute)" if held else "")


async def gate(request: Any, spiffe_id: Optional[str]) -> None:
    """Decide one federation call from a verified peer identity under REGULATOR_WRITE_MODE; raises the refusal in enforce, returns
    otherwise. Reads are never asked."""
    m = mode()
    if m == "off" or not spiffe_id:
        return
    method = str(getattr(request, "method", "") or "").upper()
    if method in READ_METHODS:
        return
    from agentvault_registry import opa_invariants as oi
    route = oi.route_of(request)
    try:
        is_reg = await oi.regulator_of(spiffe_id)
    except Exception as exc:  # noqa: BLE001  fail closed in enforce
        _count(m, "unreadable", method, route)
        _warn(m, "unreadable", method, route, spiffe_id)
        logger.debug("[REGULATOR-WRITE] the caller's role could not be read: %r", exc)
        if m == "enforce":
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="regulator_role_unreadable: this registry could not read whether the calling frame is a regulator, so the request "
                       "was not run; nothing was done. Try again shortly.",
            )
        return
    if not is_reg:
        return
    if (method, route) in named_writes():
        _count(m, "named", method, route)
        return
    _count(m, "outside", method, route)
    _warn(m, "outside", method, route, spiffe_id)
    if m == "enforce":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"regulator_write_refused: a regulator frame writes here only its regulatory certificates, their withdrawals and its "
                   f"audit reads; {method} {route} is none of them, so it was not run.",
        )
