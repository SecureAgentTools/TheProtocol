"""V0677 77-OI (order gwo_24baeb7443c4454e438f7d7d; session-planner's suggestion 7, SUGGESTIONS_2026-11-25_WHAT_NEXT.md): five invariants,
measured in shadow before any of them binds.

  O1 approval_decider_ok        an approval's asker never decides it, and a key never decides one     routers/chat.py decide_approvals
  O2 regulator_caller_write_ok  a call from a regulator frame writes only its named documents        core/federation_auth.get_federation_identity
  O3 issuance_ok                an operator's registry never issues units                           routers/teg_integration.py (the issue gate,
                                                                                                    and the cross-TEG fund's mint on demand)
  O4 mandate_payment_ok         a payment under a mandate never exceeds its maximum                 services/liability.check_liability_gate
  O5 audit_read_logged_ok       an audit-grant read is answered only after its log row exists        services/audit_grants.serve_read

Each is already true in the code: Python decides, as before. The policies (the stack's identity-fabric/policies/agentvault_invariants_shadow.rego,
package agentvault.invariants) state each one a second way, and this module asks the sidecar at the real call site and counts every
disagreement with Python's decision:

  opa_invariant_checks_total{invariant, outcome}          agree | disagree | unanswered | no_input
  opa_invariant_disagreements_total{invariant, python, opa}

WHAT IT MUST NEVER DO: change a request. `observe_invariant` is a plain function that schedules a detached task and returns None at once;
nothing awaits OPA on the request's path and nothing reads OPA's answer back into a decision, whatever OPA_ENFORCE says (opa_shadow.shadow_check
tightens Python's decision under enforce: these do not go through it). A failure anywhere in here is logged at debug and swallowed. With
OPA_ENABLED off it does nothing at all. Binding any invariant is a later decision, on its own card.

`observe_invariant_later` takes a coroutine function that builds the input inside the detached task, so a fact that needs the database (the
caller's verified licence, this registry's held licence, the read log) is read on a session of its own, off the request's transaction.
opa_policy_check (V0676 76-OP) reads the literal first argument of both calls, so the sidecar check covers these five paths too.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Awaitable, Callable, Dict, Optional

from agentvault_registry import opa_client

logger = logging.getLogger(__name__)

PREFIX = "agentvault/invariants/"
INVARIANTS = ("approval_decider_ok", "regulator_caller_write_ok", "issuance_ok", "mandate_payment_ok", "audit_read_logged_ok")
READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

try:
    from prometheus_client import Counter

    CHECKS = Counter("opa_invariant_checks_total", "V0677 77-OI: shadow invariant observations by outcome",
                     labelnames=["invariant", "outcome"])
    DISAGREEMENTS = Counter("opa_invariant_disagreements_total",
                            "V0677 77-OI: shadow invariants whose OPA answer differs from Python's decision",
                            labelnames=["invariant", "python", "opa"])
except Exception:  # pragma: no cover - prometheus_client is a requirement
    CHECKS = DISAGREEMENTS = None

_TASKS: set = set()                     # held so the loop does not collect a detached observation mid-flight
_WARNED: Dict[str, list] = {}           # invariant -> [last warning (monotonic), disagreements held back since]
_WARN_EVERY = 60.0


def _name(policy_path: str) -> str:
    return policy_path.strip("/").rsplit("/", 1)[-1]


def _count(invariant: str, outcome: str) -> None:
    try:
        if CHECKS is not None:
            CHECKS.labels(invariant=invariant, outcome=outcome).inc()
    except Exception:  # noqa: BLE001
        pass


def _warn_disagreement(invariant: str, label: str, python: bool, opa: bool, data: Dict[str, Any]) -> None:
    """One WARNING line per invariant a minute, naming how many it held back: a disagreement is the finding, but a busy call site must not
    flood the log (the counter has every one)."""
    now = time.monotonic()
    last = _WARNED.get(invariant)
    if last is not None and now - last[0] < _WARN_EVERY:
        last[1] += 1
        return
    held = last[1] if last is not None else 0
    _WARNED[invariant] = [now, 0]
    logger.warning("[OPA-INVARIANT] invariant=%s label=%s python=%s opa=%s input=%s%s", invariant, label, str(python).lower(),
                   str(opa).lower(), {k: data[k] for k in sorted(data)[:8]}, f" (+{held} more in the last minute)" if held else "")


async def _observe(policy_path: str, build: Callable[[], Awaitable[Optional[Dict[str, Any]]]], python_decision: bool, label: str) -> None:
    invariant = _name(policy_path)
    try:
        data = await build()
        if data is None:
            _count(invariant, "no_input")
            return
        body = await opa_client.query_opa(policy_path, data)
        raw = body.get("result") if isinstance(body, dict) else None
        opa = raw if isinstance(raw, bool) else None
        latency = body.get("_latency_ms") if isinstance(body, dict) else None
        if opa is None:
            _count(invariant, "unanswered")
            match = None
            logger.debug("[OPA-INVARIANT] invariant=%s label=%s unanswered cause=%s", invariant, label,
                         opa_client.last_error_cause() or "no_result")
        elif opa == bool(python_decision):
            _count(invariant, "agree")
            match = True
        else:
            _count(invariant, "disagree")
            match = False
            if DISAGREEMENTS is not None:
                DISAGREEMENTS.labels(invariant=invariant, python=str(bool(python_decision)).lower(), opa=str(opa).lower()).inc()
            _warn_disagreement(invariant, label, bool(python_decision), opa, data)
        try:
            from agentvault_registry import opa_shadow
            opa_shadow._record_decision(policy_path, label, data, bool(python_decision), opa, match, latency)
        except Exception:  # noqa: BLE001
            pass
    except Exception as exc:  # noqa: BLE001 - an observation never reaches the request
        logger.debug("[OPA-INVARIANT] %s observation failed (non-fatal): %r", invariant, exc)


def _spawn(coro) -> None:
    try:
        task = asyncio.get_running_loop().create_task(coro)
    except RuntimeError:
        coro.close()                    # no running loop (a sync context): nothing observed, nothing broken
        return
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)


def observe_invariant(policy_path: str, input_data: Dict[str, Any], python_decision: bool, label: str) -> None:
    """Ask the sidecar `policy_path` about `input_data` beside Python's decision, detached; returns None at once and never changes a request."""
    if not opa_client.opa_enabled():
        return
    data = dict(input_data)

    async def _build() -> Optional[Dict[str, Any]]:
        return data
    _spawn(_observe(policy_path, _build, python_decision, label))


def observe_invariant_later(policy_path: str, build_input: Callable[[], Awaitable[Optional[Dict[str, Any]]]], python_decision: bool,
                            label: str) -> None:
    """The same, with the input built inside the detached task (a None input is counted `no_input` and not asked)."""
    if not opa_client.opa_enabled():
        return
    _spawn(_observe(policy_path, build_input, python_decision, label))


def _sessions():
    """The session factory the input builders read on (one of their own, off the request's transaction); a test points it at its database."""
    from agentvault_registry.database import AsyncSessionLocal
    return AsyncSessionLocal


# ── the facts the call sites hand the policies ─────────────────────────────────────────────────────────────────────

def approval_input(*, credential: str, asker_developer_id: Optional[int], decider_developer_id: int) -> Dict[str, Any]:
    """O1: who asked the approval and who decides it, and with what credential (session or api_key)."""
    return {"credential": credential, "asker_developer_id": int(asker_developer_id) if asker_developer_id is not None else None,
            "decider_developer_id": int(decider_developer_id)}


def mandate_input(limits: Optional[dict], *, amount: Any, currency: Optional[str]) -> Dict[str, Any]:
    """O4: the action's amount and currency beside the mandate's max_per_tx and currency, as decimal strings (as the mandate stores them)."""
    lim = limits or {}
    return {"amount": None if amount is None else str(amount),
            "max_per_tx": None if lim.get("max_per_tx") is None else str(lim.get("max_per_tx")),
            "currency": None if currency in (None, "") else str(currency),
            "mandate_currency": None if lim.get("currency") in (None, "") else str(lim.get("currency"))}


async def holds_operator_licence(db) -> bool:
    """O3: does this registry hold an operator licence (role held_operator, issued by its frame)? A frame holds a frame licence (held)."""
    from agentvault_registry.services import federation_licence as fl
    return await fl.get_cert(db, "held_operator") is not None


async def issuance_input() -> Optional[Dict[str, Any]]:
    """O3's input, on a session of its own."""
    async with _sessions()() as db:
        return {"holds_operator_licence": await holds_operator_licence(db)}


_REGULATOR_TD: Dict[str, tuple] = {}     # trust domain -> (is a regulator, checked monotonic); a licence change reaches it within a minute
_REGULATOR_TTL = 60.0
_REGULATOR_MAX = 512


async def caller_is_regulator(db, trust_domain: str) -> bool:
    """O2: does the caller's licence carry the regulator role? Asked to LIMIT a caller, never to give it something, so the verdict's state is
    not asked (V0691 90-SM C13): an old list, a licence run out or revoked loosens nothing. Among this registry's ACTIVE frame rows of the
    caller's trust domain, a row whose card carries that very certificate (its hash equal to the verdict's), a frame licence whose
    payload holds a regulator claim. Read from the peer row the federation sync verified, never from anything the request says."""
    from sqlalchemy import func, select
    from agentvault_registry import models
    from agentvault_registry.services import federation_licence as fl
    from agentvault_registry.services.regulator_role import claim_in

    td = fl.normalize_trust_domain(trust_domain)
    if not td:
        return False
    rows = (await db.execute(select(models.PeerRegistry).where(
        func.lower(models.PeerRegistry.trust_domain) == td, models.PeerRegistry.status == "ACTIVE",
        func.lower(models.PeerRegistry.peer_type) == "frame"))).scalars().all()
    for p in rows:
        if not p.licence_hash:
            continue
        card = p.cached_registry_card if isinstance(p.cached_registry_card, dict) else {}
        lic = (card.get("federation") or {}).get("licence") or {}
        cert = lic.get("certificate") if isinstance(lic, dict) else None
        if not cert or fl.licence_hash(str(cert)) != str(p.licence_hash):
            continue
        try:
            lc = fl.load_cert(str(cert))
        except Exception:  # noqa: BLE001
            continue
        if lc.type == "frame" and claim_in(lc.payload):
            return True
    return False


async def regulator_of(spiffe_id: str) -> Optional[bool]:
    """O2's reading of one federation caller: None (not asked) for the registry's own frame or an identity with no trust domain, else
    whether its verified licence carries the regulator role (caller_is_regulator, on a session of its own, kept a minute per trust domain).
    A frame licence's identity (V0677 77-XP, core/licence_identity.py) is read as its frame's trust domain, which it names exactly as
    minted, never as the licence namespace's host: a frame writing through its licence is read as that frame. A database that cannot
    be read raises (the observation counts it; V0682 82-O2's gate, core/regulator_writes, decides on it), and nothing is kept for it."""
    import os
    from agentvault_registry.core.federation_auth import is_own_frame_identity
    from agentvault_registry.core.licence_identity import frame_licence_trust_domain
    from agentvault_registry.services.code_passport import trust_domain_of
    if is_own_frame_identity(spiffe_id):
        return None
    licence_td = frame_licence_trust_domain(spiffe_id)
    if licence_td and licence_td == (os.environ.get("SPIRE_TRUST_DOMAIN") or "").strip().lower():
        return None
    td = licence_td or (trust_domain_of(spiffe_id) or "").lower()
    if not td:
        return None
    hit = _REGULATOR_TD.get(td)
    now = time.monotonic()
    if hit is not None and now - hit[1] < _REGULATOR_TTL:
        return bool(hit[0])
    async with _sessions()() as db:
        is_reg = await caller_is_regulator(db, td)
    if len(_REGULATOR_TD) >= _REGULATOR_MAX:
        _REGULATOR_TD.clear()
    _REGULATOR_TD[td] = (is_reg, now)
    return bool(is_reg)


def regulator_write_input(*, spiffe_id: str, method: str, route: str) -> Callable[[], Awaitable[Optional[Dict[str, Any]]]]:
    """O2's input builder for one federation request: None (not asked) where regulator_of asks nothing (this frame, no trust domain)."""
    async def _build() -> Optional[Dict[str, Any]]:
        is_reg = await regulator_of(spiffe_id)
        if is_reg is None:
            return None
        return {"caller_is_regulator": bool(is_reg), "method": str(method or "").upper(), "route": str(route or "")}
    return _build


def route_of(request: Any) -> str:
    """The matched route's path template (the request's path when no route matched), so a path parameter cannot make a named route
    unnamed. One reading for the observation and V0682 82-O2's gate."""
    return getattr((getattr(request, "scope", None) or {}).get("route"), "path", None) or getattr(getattr(request, "url", None), "path", "")


def observe_regulator_write(request: Any, spiffe_id: Optional[str]) -> None:
    """O2 at the federation identity: every non-read request from a verified peer identity is observed (reads are allowed by the policy and
    are not asked). The route is the matched route's path template (route_of)."""
    try:
        method = str(getattr(request, "method", "") or "").upper()
        if not spiffe_id or method in READ_METHODS or not opa_client.opa_enabled():
            return
        route = route_of(request)
        observe_invariant_later("agentvault/invariants/regulator_caller_write_ok",
                                regulator_write_input(spiffe_id=spiffe_id, method=method, route=route), True, f"federation:{method} {route}")
    except Exception:  # noqa: BLE001
        pass


def audit_read_input(grant_id: str, answer_sha256: Optional[str]) -> Callable[[], Awaitable[Optional[Dict[str, Any]]]]:
    """O5's input: read back from the read log, on a session of its own, whether the row for this answer exists."""
    async def _build() -> Optional[Dict[str, Any]]:
        from sqlalchemy import select
        from agentvault_registry import models
        async with _sessions()() as db:
            q = select(models.AuditGrantRead.id).where(models.AuditGrantRead.grant_id == grant_id)
            if answer_sha256:
                q = q.where(models.AuditGrantRead.answer_sha256 == answer_sha256)
            found = (await db.execute(q.limit(1))).scalar_one_or_none()
        return {"log_row_exists": found is not None}
    return _build
