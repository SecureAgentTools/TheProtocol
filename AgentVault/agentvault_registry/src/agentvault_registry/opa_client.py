"""
OPA (Open Policy Agent) HTTP client.

Sandbox-only shadow-mode integration shipped 2026-04-30. Master kill switch is
``OPA_ENABLED`` env (default false) — when off, ``query_opa`` short-circuits
before any network call so the registry has zero OPA overhead.

Since V0665 (2026-11-16) the production frames and their operators run OPA in enforce (security.py keeps OPA's answer for its three
permission checks; an OPA that does not answer leaves the Python check alone deciding).
"""
from __future__ import annotations

import contextlib
import contextvars
import logging
import math
import os
import time
from typing import Any, AsyncIterator, Dict, Optional, Tuple

import httpx

from agentvault_registry.es_ssl_helper import get_httpx_verify, spire_trust_loaded, svid_stamp

logger = logging.getLogger(__name__)

_DEFAULT_OPA_URL = "http://opa:8181"
_DEFAULT_TIMEOUT_SECONDS = 1.0
# V0672 72-OPA1: the deadline of every query is a setting (OPA_TIMEOUT_SECONDS, seconds, default 1.0 as before). A larger value than
# _MAX_TIMEOUT_SECONDS is held at it: a request path must never wait longer than that on an authorization side check.
_MAX_TIMEOUT_SECONDS = 30.0

_client: Optional[httpx.AsyncClient] = None
_client_stamp: tuple = ()

# V0667 (gwo_25771cc56f472ec72ed05673; session-release room seq 5385): a client replaced after an SVID refresh is RETIRED, never closed
# under a request: it closes when its last request leaves. A request lasts at most the client's timeout, so the grace below (well above
# it) only closes a client something kept busy that long, and the error that causes is counted as client_rotated, apart from any other.
RETIRE_GRACE_SECONDS = 5.0
_inflight: Dict[int, int] = {}                                          # id(client) -> requests running on it
_retired: Dict[int, Tuple[httpx.AsyncClient, float]] = {}               # id(client) -> (client, when retired)
# clients the grace closed under requests: every request it cut off is counted client_rotated; the client object is held so its id is
# never reused while it is marked, and the mark is dropped a minute later (any request on it ended long before)
_closed_by_rotation: Dict[int, Tuple[httpx.AsyncClient, float]] = {}
_MARK_SECONDS = 60.0
_errors: Dict[str, int] = {}                                            # cause -> count, this process

# V0680 80-OK: the pooled client keeps its connections to the sidecar alive. httpx's default keep-alive expiry is 5 s, so a worker that asked
# OPA less often than that opened a new TLS connection for its next decision (measured on EU, 2026-11-29: 24 new connections to eu-opa in
# 60 s at 69 decisions a minute), and a handshake under load is what timed out at the 1.0 s deadline (the V0678 console proof). The
# sidecar keeps an idle connection open (measured: answered on the same connection after 120 s idle); a connection it closes is seen as
# closed before reuse and replaced.
KEEPALIVE_SECONDS = 90.0
MAX_KEEPALIVE_CONNECTIONS = 20
# every query that got no answer is counted by policy and cause, and said once per window per (policy, cause): the first at once, the
# rest of the window in the next line, so a run of timeouts is never silent and never floods the log
FAILURE_LOG_WINDOW_SECONDS = 60.0
_failure_log: Dict[Tuple[str, str], Tuple[float, int]] = {}            # (policy, cause) -> (when last said, how many since)

try:
    from prometheus_client import Counter

    OPA_CLIENT_ERRORS_TOTAL = Counter("opa_client_errors_total", "OPA queries that got no answer, by cause "
                                      "(client_rotated: its client was closed by an SVID refresh while it ran)", labelnames=["cause"])
except Exception:  # pragma: no cover - prometheus_client is in requirements; a duplicate registration in a re-import is not fatal
    OPA_CLIENT_ERRORS_TOTAL = None
try:
    from prometheus_client import Counter as _Counter

    OPA_QUERY_FAILURES_TOTAL = _Counter("opa_query_failures_total", "OPA queries that got no answer, by policy and cause (V0680 80-OK)",
                                        labelnames=["policy", "cause"])
except Exception:  # pragma: no cover
    OPA_QUERY_FAILURES_TOTAL = None


def _monotonic() -> float:
    return time.monotonic()


def _note_failure(policy: str, cause: str, latency_ms: float) -> None:
    """Count a query that got no answer by policy and cause, and say it once per window (FAILURE_LOG_WINDOW_SECONDS) per (policy, cause)."""
    if OPA_QUERY_FAILURES_TOTAL is not None:
        try:
            OPA_QUERY_FAILURES_TOTAL.labels(policy=policy, cause=cause).inc()
        except Exception:  # noqa: BLE001 - a metric never stops a query
            pass
    now = _monotonic()
    key = (policy, cause)
    said, since = _failure_log.get(key, (None, 0))
    since += 1
    if said is not None and now - said < FAILURE_LOG_WINDOW_SECONDS:
        _failure_log[key] = (said, since)
        return
    _failure_log[key] = (now, 0)
    logger.warning(f"[OPA] {since} quer{'y' if since == 1 else 'ies'} on {policy} got no answer ({cause}; the last after "
                   f"{latency_ms:.0f} ms, deadline {opa_timeout_seconds():.1f} s) since this was last said: the Python check decided "
                   f"alone (an infrastructure failure fails open)")


def opa_timeout_seconds() -> float:
    """The deadline of one OPA query, read at each call: OPA_TIMEOUT_SECONDS when it is a number above 0 and finite (held at
    _MAX_TIMEOUT_SECONDS), else the default. An empty, textual, zero, negative, nan or inf value is the default, never a crash and never no deadline."""
    raw = os.getenv("OPA_TIMEOUT_SECONDS", "")
    try:
        value = float(raw.strip())
    except (TypeError, ValueError):
        return _DEFAULT_TIMEOUT_SECONDS
    if not math.isfinite(value) or value <= 0:
        return _DEFAULT_TIMEOUT_SECONDS
    return min(value, _MAX_TIMEOUT_SECONDS)


# V0672 72-OPA1: the cause of the last query's failure in THIS task (None when it answered). opa_shadow reads it to put the cause on the
# [OPA-SHADOW] line of a decision with opa=null, so the proof's OPA window can name errors apart from blocks. A context variable, never a
# module field: two decisions in flight at once must not read each other's cause.
_last_cause: "contextvars.ContextVar[Optional[str]]" = contextvars.ContextVar("opa_last_error_cause", default=None)


def last_error_cause() -> Optional[str]:
    return _last_cause.get()


def errors_by_cause() -> Dict[str, int]:
    return dict(_errors)


def retired_count() -> int:
    return len(_retired)


def _count(cause: str) -> None:
    _errors[cause] = _errors.get(cause, 0) + 1
    _last_cause.set(cause)
    if OPA_CLIENT_ERRORS_TOTAL is not None:
        try:
            OPA_CLIENT_ERRORS_TOTAL.labels(cause=cause).inc()
        except Exception:  # noqa: BLE001 - a metric never stops a query
            pass


async def _close(client: httpx.AsyncClient) -> None:
    try:
        await client.aclose()
    except Exception as exc:
        logger.debug(f"OPA client close after an SVID rotation (non-fatal): {exc}")


async def _retire(client: httpx.AsyncClient) -> None:
    """An idle client closes now; a busy one when its last request leaves (or past the grace)."""
    if _inflight.get(id(client), 0) > 0:
        _retired[id(client)] = (client, time.monotonic())
    else:
        await _close(client)


async def _sweep() -> None:
    now = time.monotonic()
    for key, (_c, at) in list(_closed_by_rotation.items()):
        if now - at >= _MARK_SECONDS:
            _closed_by_rotation.pop(key, None)
    for key, (client, since) in list(_retired.items()):
        if now - since >= RETIRE_GRACE_SECONDS:
            _retired.pop(key, None)
            _closed_by_rotation[key] = (client, now)
            logger.warning(f"OPA client retired by an SVID refresh still had {_inflight.get(key, 0)} request(s) after "
                           f"{RETIRE_GRACE_SECONDS}s: closed under them")
            await _close(client)


@contextlib.asynccontextmanager
async def _lease() -> AsyncIterator[httpx.AsyncClient]:
    """The client a request runs on, held for the request: a refresh retires it, and only the last request out closes it."""
    client = await get_client()
    key = id(client)
    _inflight[key] = _inflight.get(key, 0) + 1
    try:
        yield client
    finally:
        left = _inflight.get(key, 1) - 1
        if left > 0:
            _inflight[key] = left
        else:
            _inflight.pop(key, None)
            if key in _retired:
                _retired.pop(key, None)
                await _close(client)


def opa_enabled() -> bool:
    """Master kill switch — read every call so compose env-var flips take effect on restart."""
    return os.getenv("OPA_ENABLED", "false").lower() == "true"


def opa_url() -> str:
    return os.getenv("OPA_URL", _DEFAULT_OPA_URL).rstrip("/")


async def get_client() -> httpx.AsyncClient:
    """Lazy-init a long-lived httpx client. First singleton in the registry.

    §MTLSHOPS V0378: TLS by scheme through es_ssl_helper (a T2 frame's OPA serves TLS and requires the registry's
    SVID; an http OPA_URL ignores the context). The client binds its context at construction, so it is rebuilt when
    the SVID file changes, the rule of teg_integration._get_teg_client (§SVIDRACE V0639: keyed on the cert, the key and
    the bundle, and recorded only for a SPIRE context)."""
    global _client, _client_stamp
    stamp = svid_stamp()
    if stamp and stamp != _client_stamp and _client is not None:
        stale, _client = _client, None
        await _retire(stale)            # V0667: never closed under a request (see RETIRE_GRACE_SECONDS)
    await _sweep()
    if _client is None or _client.is_closed:
        verify = get_httpx_verify()
        _client = httpx.AsyncClient(timeout=opa_timeout_seconds(), verify=verify,
                                    limits=httpx.Limits(max_keepalive_connections=MAX_KEEPALIVE_CONNECTIONS,
                                                        keepalive_expiry=KEEPALIVE_SECONDS))
        _client_stamp = stamp if spire_trust_loaded(verify, stamp) else ()
    return _client


async def close_client() -> None:
    """Called from main.py shutdown. Idempotent."""
    global _client
    if _client is not None and not _client.is_closed:
        try:
            await _client.aclose()
        except Exception as exc:
            logger.debug(f"OPA client close error (non-fatal): {exc}")
    _client = None


async def query_opa(policy_path: str, input_data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    POST input to OPA at /v1/data/{policy_path}, return the parsed body or None.

    ``policy_path`` is slash-delimited (e.g. ``agentvault/admin/allow``). OPA
    treats trailing path segments as the rule name. Returning the full body
    ``{"result": <bool|null|object>}`` lets callers extract whichever rule
    output they need; ``shadow_check`` reads ``body["result"]`` for boolean.

    Returns None when:
      - OPA_ENABLED=false (kill switch — no network call attempted)
      - HTTP / DNS / timeout error
      - Non-200 response
    Errors are logged at debug; this function never raises into a request handler.

    Latency from start of call to response (or short-circuit) is also surfaced
    for the caller via the optional ``_last_latency_ms`` attribute on the
    returned dict — keeps the public signature simple while letting metrics
    code observe timing without timing the call itself.
    """
    if not opa_enabled():
        return None

    url = f"{opa_url()}/v1/data/{policy_path.lstrip('/')}"
    _last_cause.set(None)
    started = time.perf_counter()
    leased: Optional[int] = None
    try:
        async with _lease() as client:
            leased = id(client)
            resp = await client.post(url, json={"input": input_data}, timeout=opa_timeout_seconds())
            latency_ms = (time.perf_counter() - started) * 1000.0
            if resp.status_code != 200:
                _count("status")
                _note_failure(policy_path, "status", latency_ms)
                logger.debug(
                    f"OPA query non-200: policy={policy_path} status={resp.status_code} "
                    f"latency_ms={latency_ms:.1f}"
                )
                return None
            body = resp.json()
        # Stash latency for caller (metrics code) without changing the contract.
        if isinstance(body, dict):
            body["_latency_ms"] = latency_ms
        return body
    except (httpx.HTTPError, httpx.TimeoutException, ValueError, RuntimeError) as exc:
        latency_ms = (time.perf_counter() - started) * 1000.0
        if leased is not None and leased in _closed_by_rotation:
            _count("client_rotated")
            _note_failure(policy_path, "client_rotated", latency_ms)
            logger.warning(f"OPA query failed because an SVID refresh closed its client: policy={policy_path} "
                           f"latency_ms={latency_ms:.1f}")
            return None
        cause = ("timeout" if isinstance(exc, httpx.TimeoutException) else "transport" if isinstance(exc, httpx.HTTPError)
                 else "body" if isinstance(exc, ValueError) else "other")
        _count(cause)
        _note_failure(policy_path, cause, latency_ms)
        logger.debug(
            f"OPA query failed: policy={policy_path} err={type(exc).__name__}:{exc} "
            f"latency_ms={latency_ms:.1f}"
        )
        return None
    except Exception as exc:
        # Last-resort guard. Shadow-mode must never bubble up.
        _count("other")
        _note_failure(policy_path, "other", (time.perf_counter() - started) * 1000.0)
        logger.debug(f"OPA query unexpected error (suppressed): {exc!r}")
        return None
