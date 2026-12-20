"""CRUD for the Attestation model (ZKP attestation maturation — Phase 1), and the attestation reduction of a slash."""
from __future__ import annotations

import hashlib
import logging
import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import ROUND_FLOOR, Decimal, InvalidOperation
from typing import Any, Callable, Dict, List, Optional, Tuple

from sqlalchemy import and_, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Attestation, AttestationSchedule

logger = logging.getLogger(__name__)


def _utc(ts: datetime) -> datetime:
    """A timestamp in UTC; a naive one (SQLite) is taken as UTC already."""
    return ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts.astimezone(timezone.utc)


async def create_attestation(
    db: AsyncSession,
    *,
    agent_did: str,
    circuit_id: str,
    circuit_version: str,
    public_inputs: Dict[str, Any],
    proof_b64: Optional[str],
    proof_hash: str,
    verified: bool,
    failure_reason: Optional[str] = None,
    policy_parameters_hash: Optional[str] = None,
    event_id: Optional[uuid.UUID] = None,
    submitted_at: Optional[datetime] = None,
    verified_at: Optional[datetime] = None,
    expires_at: Optional[datetime] = None,
) -> Attestation:
    a = Attestation(
        id=uuid.uuid4(),
        agent_did=agent_did,
        circuit_id=circuit_id,
        circuit_version=circuit_version,
        public_inputs=public_inputs,
        proof_b64=proof_b64,
        proof_hash=proof_hash,
        policy_parameters_hash=policy_parameters_hash,
        verified=verified,
        failure_reason=failure_reason,
        event_id=event_id,
        expires_at=expires_at,
    )
    if submitted_at is not None:
        a.submitted_at = submitted_at
    if verified_at is not None:
        a.verified_at = verified_at
    db.add(a)
    await db.commit()
    await db.refresh(a)
    return a


# ─── Phase 2 — Lifecycle helpers ──────────────────────────────────────────
async def revoke_attestation(
    db: AsyncSession,
    *,
    attestation_id: uuid.UUID,
    revoked_by: str,
    reason: Optional[str],
    when: Optional[datetime] = None,
    keep: Optional[Callable[[Attestation], None]] = None,
) -> Optional[Attestation]:
    """Mark an attestation revoked. Idempotent: re-revoking a revoked row
    leaves revoked_at/revoked_by untouched. `keep` (optional) is called with the row
    when it is revoked here, before the commit: what it adds is written with it."""
    row = await get_attestation(db, attestation_id)
    if row is None:
        return None
    if row.revoked_at is None:
        row.revoked_at = when or datetime.now(timezone.utc)
        row.revoked_by = revoked_by
        row.revoked_reason = (reason or "")[:500] or None
        if keep is not None:
            keep(row)
        await db.commit()
        await db.refresh(row)
    return row


async def find_expired_pending(
    db: AsyncSession,
    *,
    now: Optional[datetime] = None,
    batch_size: int = 100,
) -> List[Attestation]:
    """Return attestations whose `expires_at < now` that have not yet been
    revoked AND have not yet had an `AttestationExpired` event emitted."""
    cutoff = now or datetime.now(timezone.utc)
    stmt = (
        select(Attestation)
        .where(
            Attestation.expires_at.is_not(None),
            Attestation.expires_at < cutoff,
            Attestation.revoked_at.is_(None),
            Attestation.expired_emitted_at.is_(None),
        )
        .order_by(Attestation.expires_at.asc())
        .limit(max(1, min(batch_size, 1000)))
    )
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def mark_expired_emitted(
    db: AsyncSession,
    *,
    attestation_id: uuid.UUID,
    when: Optional[datetime] = None,
) -> bool:
    """Stamp `expired_emitted_at` so the next sweep cycle skips this row."""
    row = await get_attestation(db, attestation_id)
    if row is None:
        return False
    if row.expired_emitted_at is None:
        row.expired_emitted_at = when or datetime.now(timezone.utc)
        await db.commit()
    return True


# ─── Phase 3 — Trust-chain helpers ────────────────────────────────────────
async def count_recent_verified(
    db: AsyncSession,
    *,
    agent_did: str,
    since_days: int = 30,
    now: Optional[datetime] = None,
) -> int:
    """Count the distinct (circuit, UTC day) pairs on which this agent has a
    verified, non-revoked attestation in the last `since_days`.

    Governance applies its voting bonus from this number. Counting days, not
    rows, means a stream of fresh proofs on one day counts once: the same rule
    as the reputation point (earned_reputation)."""
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=max(1, since_days))
    stmt = (
        select(Attestation.circuit_id, Attestation.submitted_at)
        .where(
            Attestation.agent_did == agent_did,
            Attestation.verified.is_(True),
            Attestation.revoked_at.is_(None),
            Attestation.submitted_at >= cutoff,
        )
        .limit(10000)
    )
    result = await db.execute(stmt)
    return len({(cid, _utc(ts).date()) for cid, ts in result.all() if ts is not None})


async def find_verified_by_proof_hash(
    db: AsyncSession,
    *,
    proof_hash: str,
) -> Optional[Attestation]:
    """The verified attestation that already carries these proof bytes, if any.

    A proof is valid for one circuit only, so the hash alone identifies it.
    """
    stmt = (
        select(Attestation)
        .where(Attestation.proof_hash == proof_hash, Attestation.verified.is_(True))
        .order_by(Attestation.submitted_at.asc())
        .limit(1)
    )
    result = await db.execute(stmt)
    return result.scalars().first()


async def advisory_lock(db: AsyncSession, *keys: str) -> None:
    """Serialise concurrent submits on these keys until the transaction ends.

    PostgreSQL transaction-level advisory locks, taken in a fixed order so two
    requests never wait on each other crosswise; a no-op on other databases
    (tests). The submit route takes them before it reads, and create_attestation
    commits, which releases them.
    """
    bind = db.get_bind()
    if getattr(getattr(bind, "dialect", None), "name", "") != "postgresql":
        return
    for key in sorted(set(keys)):
        lock_id = int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big", signed=True)
        await db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": lock_id})


async def find_verified_by_reference(
    db: AsyncSession,
    *,
    circuit_id: str,
    reference_input: str,
    reference: str,
) -> Optional[Attestation]:
    """The verified attestation that already carries this circuit and reference.

    One verified attestation per circuit and reference: a proof changed byte
    by byte still carries the same public values, so this catches what a hash
    of the raw bytes cannot.
    """
    stmt = (
        select(Attestation)
        .where(
            Attestation.circuit_id == circuit_id,
            Attestation.verified.is_(True),
            Attestation.public_inputs[reference_input].as_string() == reference,
        )
        .order_by(Attestation.submitted_at.asc())
        .limit(1)
    )
    result = await db.execute(stmt)
    return result.scalars().first()


async def count_verified_on_day(
    db: AsyncSession,
    *,
    agent_did: str,
    circuit_id: str,
    day: datetime,
) -> int:
    """Verified attestations this agent already has for this circuit on the UTC day of `day`."""
    start = _utc(day).replace(hour=0, minute=0, second=0, microsecond=0)
    stmt = select(func.count(Attestation.id)).where(
        Attestation.agent_did == agent_did,
        Attestation.circuit_id == circuit_id,
        Attestation.verified.is_(True),
        Attestation.submitted_at >= start,
        Attestation.submitted_at < start + timedelta(days=1),
    )
    result = await db.execute(stmt)
    return int(result.scalar_one() or 0)


async def earned_reputation(db: AsyncSession, row: Attestation) -> bool:
    """Whether this attestation is the one that earns its agent +1 reputation.

    One verified attestation per agent, per circuit, per UTC day earns +1:
    the earliest that day (revoked ones included, so revoking and
    resubmitting earns nothing new). Revocation takes the point back only
    from the attestation that earned it. The submit route decides under an
    advisory lock and stamps submitted_at inside it, so the earliest row of
    the day is the one that earned.
    """
    if not row.verified or row.submitted_at is None:
        return False
    if not (row.circuit_id or "").endswith("/v2.0.0"):
        # Rows of the retired circuits were granted +1 each when they were
        # submitted, so each takes its point back on revocation.
        return True
    day = _utc(row.submitted_at).replace(hour=0, minute=0, second=0, microsecond=0)
    stmt = (
        select(Attestation.id)
        .where(
            Attestation.agent_did == row.agent_did,
            Attestation.circuit_id == row.circuit_id,
            Attestation.verified.is_(True),
            Attestation.submitted_at >= day,
            Attestation.submitted_at < day + timedelta(days=1),
        )
        .order_by(Attestation.submitted_at.asc(), Attestation.id.asc())
        .limit(1)
    )
    result = await db.execute(stmt)
    return result.scalar_one_or_none() == row.id


async def list_attestations_for_dispute_reduction(
    db: AsyncSession,
    *,
    defendant_did: str,
    attestation_ids: List[uuid.UUID],
) -> List[Attestation]:
    """Return only those referenced attestations that belong to the
    defendant AND are verified AND are not revoked AND have not yet
    expired. These are the ones that earn the slash-reduction credit."""
    if not attestation_ids:
        return []
    now = datetime.now(timezone.utc)
    stmt = select(Attestation).where(
        Attestation.id.in_(attestation_ids),
        Attestation.agent_did == defendant_did,
        Attestation.verified.is_(True),
        Attestation.revoked_at.is_(None),
    )
    result = await db.execute(stmt)
    rows = list(result.scalars().all())
    return [
        r for r in rows
        if r.expires_at is None or r.expires_at > now
    ]


# ─── The attestation reduction of a slash (V0685 85-SR) ───────────────────
# A dispute may cite the defendant's attestations (disputes.referenced_attestations). Each one the deciding registry holds
# for the defendant, verified, neither revoked nor expired (list_attestations_for_dispute_reduction), takes
# ZKP_DISPUTE_SLASH_REDUCTION off the slash, and all of them together at most ZKP_DISPUTE_SLASH_REDUCTION_CAP. This is
# the one copy of the arithmetic: the preview route (routers/attestations), a local ruling (crud_disputes) and the
# defendant's home on a cross-registry slash request (routers/federation_disputes) all compute it here. Whether it is
# applied is core/slash_attestation_mode's.

ZKP_DISPUTE_SLASH_REDUCTION_DEFAULT = Decimal("0.1")
ZKP_DISPUTE_SLASH_REDUCTION_CAP = Decimal("0.5")
MAX_CITED = 20          # a dispute cites at most 20 (routers/disputes.DisputeCreate.attestation_ids)


def per_attestation_reduction() -> Decimal:
    """ZKP_DISPUTE_SLASH_REDUCTION: what one counted attestation takes off a slash, from 0 to 0.5; 0.1 when it is unset or
    not a number. Read on every call."""
    raw = os.environ.get("ZKP_DISPUTE_SLASH_REDUCTION", str(ZKP_DISPUTE_SLASH_REDUCTION_DEFAULT))
    try:
        v = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError):
        return ZKP_DISPUTE_SLASH_REDUCTION_DEFAULT
    if not v.is_finite():
        return ZKP_DISPUTE_SLASH_REDUCTION_DEFAULT
    return min(ZKP_DISPUTE_SLASH_REDUCTION_CAP, max(Decimal(0), v))


def cited_ids(raw: Any) -> List[uuid.UUID]:
    """The attestation ids a dispute or a slash request cites, as UUIDs, each once and in the order cited. A value that
    is no UUID is left out, and at most MAX_CITED are read."""
    out: List[uuid.UUID] = []
    if not isinstance(raw, (list, tuple)):
        return out
    for v in raw:
        if len(out) >= MAX_CITED:
            break
        try:
            u = uuid.UUID(str(v).strip())
        except (TypeError, ValueError, AttributeError):
            continue
        if u not in out:
            out.append(u)
    return out


def reduction_for(counted: int, per: Optional[Decimal] = None) -> Tuple[Decimal, Decimal, Decimal]:
    """(raw, capped, factor) for `counted` attestations: raw = per x counted, capped = min(raw, the cap),
    factor = 1 - capped."""
    per = per_attestation_reduction() if per is None else per
    raw = per * max(0, int(counted))
    capped = min(raw, ZKP_DISPUTE_SLASH_REDUCTION_CAP)
    return raw, capped, Decimal(1) - capped


def reduced_amount(amount: Any, reduction: Decimal):
    """A slash after its reduction. The credit is whole units of the amount, rounded down (floor(amount x reduction)),
    so the slash never falls further than the factor says, and a slash of one unit stays one unit. An int comes back as
    an int; anything else as a Decimal."""
    whole = Decimal(str(amount))
    credit = (whole * reduction).to_integral_value(rounding=ROUND_FLOOR)
    if credit < 0:
        credit = Decimal(0)
    after = whole - credit
    return int(after) if isinstance(amount, int) and not isinstance(amount, bool) else after


def number_words(v: Any) -> str:
    """A number as the record keeps it: plain decimal digits, no exponent and no trailing zeros (100, 80, 0.8, 1)."""
    d = Decimal(str(v))
    return format(d.normalize(), "f") if d.is_finite() else str(d)


@dataclass(frozen=True)
class SlashReduction:
    """What the attestations a dispute cites take off its slash, read from this registry's own records."""
    cited: Tuple[str, ...]          # the ids cited, as UUID strings
    counted: Tuple[str, ...]        # those this registry holds for the defendant, verified, neither revoked nor expired
    per_attestation: Decimal
    raw: Decimal
    reduction: Decimal
    factor: Decimal

    def amount(self, amount: Any):
        """The slash after this reduction (reduced_amount)."""
        return reduced_amount(amount, self.reduction)

    def record(self, mode: str, amount_before: Any, amount_after: Any) -> Dict[str, Any]:
        """What is kept beside the slash: the mode it was computed under, the attestations cited and counted, the
        factor, and the amount before and after; `applied` only under enforce."""
        return {
            "mode": mode,
            "applied": mode == "enforce",
            "cited": list(self.cited),
            "counted": list(self.counted),
            "per_attestation": number_words(self.per_attestation),
            "reduction": number_words(self.reduction),
            "factor": number_words(self.factor),
            "amount_before": number_words(amount_before),
            "amount_after": number_words(amount_after),
            "computed_at": datetime.now(timezone.utc).isoformat(),
        }


def cited_for_request(raw: Any) -> List[str]:
    """The cited ids a slash request carries (a dispute's referenced_attestations): UUID strings, each once, at most
    MAX_CITED; empty when it cites none."""
    return [str(u) for u in cited_ids(raw)]


_RECORD_NUMBERS = ("per_attestation", "reduction", "factor", "amount_before", "amount_after")
RECORD_TEXT_MAX = 40    # characters: a number or a time in a peer's record longer than this is refused, never cut


def reduction_from_peer(raw: Any, *, requested: Any) -> Optional[Dict[str, Any]]:
    """A reduction record a peer reported (the defendant's home, in its slash confirmation), rebuilt from the fields a
    record has: the mode, applied, the cited and counted ids (UUIDs, at most MAX_CITED each), the five numbers and
    computed_at. None when it is not such a record; nothing else the peer sent is kept. `requested`: the amount this
    settlement asked the home to slash.

    The numbers are checked against what a home can report: each a finite decimal of at most RECORD_TEXT_MAX characters
    (a longer one is refused, never cut into another number); per_attestation and reduction from 0 to the cap; factor
    from 1 - the cap to 1; amount_before the amount requested; amount_after from the least the cap leaves of the request
    (reduced_amount(request, cap), half the request rounded up for whole units) to the request; applied only under
    enforce. A record that fails any of these is None and never raises (every decimal error is caught), so it can
    never stop a payment: the slash then reads as it would without a record."""
    try:
        return _record_from_peer(raw, requested)
    except (ArithmeticError, ValueError, TypeError) as e:
        logger.warning(f"A peer's attestation reduction record is not kept ({type(e).__name__})")
        return None


def _record_from_peer(raw: Any, requested: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    from ..core.slash_attestation_mode import MODES
    mode = raw.get("mode")
    if mode not in MODES or not isinstance(raw.get("applied"), bool) or raw["applied"] != (mode == "enforce"):
        return None
    out: Dict[str, Any] = {"mode": mode, "applied": raw["applied"]}
    for key in ("cited", "counted"):
        if not isinstance(raw.get(key), list):
            return None
        out[key] = cited_for_request(raw[key])
    nums: Dict[str, Decimal] = {}
    for key in _RECORD_NUMBERS:
        text = str(raw.get(key)).strip()
        if len(text) > RECORD_TEXT_MAX:
            return None
        v = Decimal(text)
        if not v.is_finite():
            return None
        nums[key] = v
    req = Decimal(str(requested))
    cap = ZKP_DISPUTE_SLASH_REDUCTION_CAP
    if not req.is_finite() or req <= 0:
        return None
    if not (0 <= nums["per_attestation"] <= cap and 0 <= nums["reduction"] <= cap and 1 - cap <= nums["factor"] <= 1):
        return None
    if nums["amount_before"] != req or not (reduced_amount(req, cap) <= nums["amount_after"] <= req):
        return None
    for key in _RECORD_NUMBERS:
        out[key] = number_words(nums[key])
    at = raw.get("computed_at")
    out["computed_at"] = at if isinstance(at, str) and len(at) <= RECORD_TEXT_MAX else None
    return out


def applied_target(record: Any, requested: Any):
    """What a slash was to take: the amount requested, or the record's amount_after when the record says its reduction
    was applied (enforce)."""
    if isinstance(record, dict) and record.get("applied") is True:
        try:
            v = Decimal(str(record.get("amount_after")))
            if v.is_finite():
                return v
        except (InvalidOperation, ValueError):
            pass
    return requested


async def dispute_slash_reduction(db: AsyncSession, *, defendant_did: str, cited: Any) -> SlashReduction:
    """The reduction the cited attestations earn here: each one this registry holds for the defendant, verified, neither
    revoked nor expired, counts once; an id it does not hold, or one that belongs to another agent, counts nothing."""
    ids = cited_ids(cited)
    eligible = await list_attestations_for_dispute_reduction(db, defendant_did=defendant_did, attestation_ids=ids)
    held = {r.id for r in eligible}
    counted = [u for u in ids if u in held]
    per = per_attestation_reduction()
    raw, capped, factor = reduction_for(len(counted), per)
    return SlashReduction(cited=tuple(str(u) for u in ids), counted=tuple(str(u) for u in counted),
                          per_attestation=per, raw=raw, reduction=capped, factor=factor)


async def slash_reduction_for(db: AsyncSession, *, defendant_did: str, cited: Any, amount: Any) -> Tuple[Optional[Dict[str, Any]], Any]:
    """(the record, the amount the slash takes) for a slash of `amount` whose dispute cites `cited`, under
    core/slash_attestation_mode. off, or nothing cited: (None, amount), and nothing is read. shadow: the record, and the
    amount asked. enforce: the record, and the amount after the reduction (the credit is whole units, rounded down, so
    the slash never falls below what the factor says). The attestations unreadable: the amount asked, and a record that
    says the slash is not reduced; the read runs in a savepoint, so the slash's own transaction goes on."""
    from ..core.slash_attestation_mode import slash_attestation_mode
    mode = slash_attestation_mode()
    ids = cited_ids(cited)
    if mode == "off" or not ids:
        return None, amount
    try:
        async with db.begin_nested():
            reduction = await dispute_slash_reduction(db, defendant_did=defendant_did, cited=ids)
    except Exception as e:  # noqa: BLE001 - a reduction that cannot be read never stops the slash
        logger.error(f"Attestation reduction for {defendant_did} unreadable ({type(e).__name__}); not reduced")
        return {"mode": mode, "applied": False, "cited": [str(i) for i in ids],
                "error": "the cited attestations could not be read; the slash is not reduced"}, amount
    after = reduction.amount(amount)
    return reduction.record(mode, amount, after), (after if mode == "enforce" else amount)


# ─── Phase 5 — Schedule CRUD ──────────────────────────────────────────────
async def upsert_schedule(
    db: AsyncSession,
    *,
    agent_did: str,
    circuit_id: str,
    interval_hours: int,
    now: Optional[datetime] = None,
) -> AttestationSchedule:
    """Create or update an (agent_did, circuit_id) schedule entry.

    On update: re-enables the row, sets new interval, recomputes next_due_at
    from `now` (caller's clock), preserves last_attestation_at history.
    """
    when = now or datetime.now(timezone.utc)
    next_due = when + timedelta(hours=interval_hours)

    stmt = select(AttestationSchedule).where(
        AttestationSchedule.agent_did == agent_did,
        AttestationSchedule.circuit_id == circuit_id,
    )
    result = await db.execute(stmt)
    row = result.scalar_one_or_none()
    if row is None:
        row = AttestationSchedule(
            id=uuid.uuid4(),
            agent_did=agent_did,
            circuit_id=circuit_id,
            interval_hours=interval_hours,
            enabled=True,
            next_due_at=next_due,
        )
        db.add(row)
    else:
        row.interval_hours = interval_hours
        row.enabled = True
        row.next_due_at = next_due
        row.last_reminder_at = None  # fresh schedule restarts the reminder cycle

    await db.commit()
    await db.refresh(row)
    return row


async def get_schedule(
    db: AsyncSession, *, schedule_id: uuid.UUID
) -> Optional[AttestationSchedule]:
    result = await db.execute(
        select(AttestationSchedule).where(AttestationSchedule.id == schedule_id)
    )
    return result.scalar_one_or_none()


async def get_schedule_for_agent_circuit(
    db: AsyncSession, *, agent_did: str, circuit_id: str
) -> Optional[AttestationSchedule]:
    result = await db.execute(
        select(AttestationSchedule).where(
            AttestationSchedule.agent_did == agent_did,
            AttestationSchedule.circuit_id == circuit_id,
        )
    )
    return result.scalar_one_or_none()


async def list_schedules(
    db: AsyncSession,
    *,
    agent_did: Optional[str] = None,
    enabled_only: bool = False,
) -> List[AttestationSchedule]:
    stmt = select(AttestationSchedule)
    if agent_did is not None:
        stmt = stmt.where(AttestationSchedule.agent_did == agent_did)
    if enabled_only:
        stmt = stmt.where(AttestationSchedule.enabled.is_(True))
    stmt = stmt.order_by(AttestationSchedule.next_due_at.asc())
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def disable_schedule(
    db: AsyncSession, *, schedule_id: uuid.UUID
) -> Optional[AttestationSchedule]:
    row = await get_schedule(db, schedule_id=schedule_id)
    if row is None:
        return None
    row.enabled = False
    await db.commit()
    await db.refresh(row)
    return row


async def find_due_schedules(
    db: AsyncSession,
    *,
    now: Optional[datetime] = None,
    batch_size: int = 200,
) -> List[AttestationSchedule]:
    """Schedules whose `next_due_at < now` AND haven't been reminded for
    THIS overdue cycle yet (last_reminder_at IS NULL OR < next_due_at)."""
    cutoff = now or datetime.now(timezone.utc)
    stmt = (
        select(AttestationSchedule)
        .where(
            AttestationSchedule.enabled.is_(True),
            AttestationSchedule.next_due_at < cutoff,
        )
        .order_by(AttestationSchedule.next_due_at.asc())
        .limit(max(1, min(batch_size, 1000)))
    )
    result = await db.execute(stmt)
    rows = list(result.scalars().all())
    # Daily-idempotency filter: last_reminder is older than the current
    # next_due_at means the cycle hasn't been reminded yet.
    return [
        r for r in rows
        if r.last_reminder_at is None or r.last_reminder_at < r.next_due_at
    ]


async def mark_reminder_sent(
    db: AsyncSession,
    *,
    schedule_id: uuid.UUID,
    when: Optional[datetime] = None,
) -> bool:
    row = await get_schedule(db, schedule_id=schedule_id)
    if row is None:
        return False
    row.last_reminder_at = when or datetime.now(timezone.utc)
    await db.commit()
    return True


async def update_schedule_on_attestation(
    db: AsyncSession,
    *,
    agent_did: str,
    circuit_id: str,
    when: Optional[datetime] = None,
) -> Optional[AttestationSchedule]:
    """Submit-side coupling. Looks up (agent_did, circuit_id); if the
    agent has a schedule for this circuit, advance next_due_at and stamp
    last_attestation_at. Idempotent — safe to call on every submit."""
    row = await get_schedule_for_agent_circuit(
        db, agent_did=agent_did, circuit_id=circuit_id,
    )
    if row is None or not row.enabled:
        return row
    stamp = when or datetime.now(timezone.utc)
    row.last_attestation_at = stamp
    row.next_due_at = stamp + timedelta(hours=row.interval_hours)
    row.last_reminder_at = None  # cycle reset
    await db.commit()
    await db.refresh(row)
    return row


async def get_attestation(
    db: AsyncSession, attestation_id: uuid.UUID
) -> Optional[Attestation]:
    result = await db.execute(
        select(Attestation).where(Attestation.id == attestation_id)
    )
    return result.scalar_one_or_none()


def _apply_filters(
    stmt,
    *,
    agent_did: Optional[str] = None,
    circuit_id: Optional[str] = None,
    verified: Optional[bool] = None,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
):
    conds = []
    if agent_did is not None:
        conds.append(Attestation.agent_did == agent_did)
    if circuit_id is not None:
        conds.append(Attestation.circuit_id == circuit_id)
    if verified is not None:
        conds.append(Attestation.verified == verified)
    if since is not None:
        conds.append(Attestation.submitted_at >= since)
    if until is not None:
        conds.append(Attestation.submitted_at < until)
    if conds:
        stmt = stmt.where(and_(*conds))
    return stmt


async def list_attestations(
    db: AsyncSession,
    *,
    agent_did: Optional[str] = None,
    circuit_id: Optional[str] = None,
    verified: Optional[bool] = None,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
    limit: int = 50,
    offset: int = 0,
) -> List[Attestation]:
    stmt = select(Attestation)
    stmt = _apply_filters(
        stmt,
        agent_did=agent_did,
        circuit_id=circuit_id,
        verified=verified,
        since=since,
        until=until,
    )
    capped_limit = min(max(limit, 1), 200)
    stmt = (
        stmt.order_by(Attestation.submitted_at.desc())
        .limit(capped_limit)
        .offset(max(offset, 0))
    )
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def count_attestations(
    db: AsyncSession,
    *,
    agent_did: Optional[str] = None,
    circuit_id: Optional[str] = None,
    verified: Optional[bool] = None,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
) -> int:
    stmt = select(func.count(Attestation.id))
    stmt = _apply_filters(
        stmt,
        agent_did=agent_did,
        circuit_id=circuit_id,
        verified=verified,
        since=since,
        until=until,
    )
    result = await db.execute(stmt)
    return int(result.scalar_one() or 0)
