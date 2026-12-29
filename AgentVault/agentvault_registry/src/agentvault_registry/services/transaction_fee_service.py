"""
TransactionFeeService — Economic Engine §4.8

Calculates and records dynamic transaction fees on agent-to-agent AVT transfers.

Fee model (every number comes from the active policy document's transaction_fees block):
  base_rate  = base_rate_percent (0.5% by default)
  velocity   = if the sender's velocity index > 0.7 the rate rises linearly to max_rate; the part above the
               threshold is multiplied by velocity_scaling_factor (1.0 by default: unchanged; 0 turns the rise off)
  max_rate   = max_rate_percent (5% by default), which the rate never passes, and the rate never falls under the lower
               of the two rates either
  fee limits (V0685 85-FL): a federated registry charges the network's locked base rate, maximum rate, velocity factor
               and destination, and an operator of a standalone frame its frame's own, whatever its document says
               (core/base_network_params.fee_limits); a standalone registry charges what its document says
  destination = where the fee moves; the audit row says it. Only "treasury_recycle" has a mover (the fee goes to the
               registry's fee account with the transfer, and the reward waterfall drains that to the treasury), so a
               document naming another destination is refused at write (crud_enforcement.validate_policy_json)

Integration point:
  Called from teg_integration.py in the /teg/transfer handler BEFORE the TEG
  proxy call. The fee moves to the registry's fee account through the TEG with the transfer,
  and a TransactionFeeRecord row is the audit trail.

Velocity index:
  background_tasks/velocity_snapshot.py writes one per sender per hour: 0 unless the hour had enough senders to
  compare with and this sender moved far more than the hour's median (velocity_indices). A sender without a row in
  the last 7 days reads 0: there is no estimate from ratings any more (an agent that moved nothing could reach the
  maximum rate through it).
"""
import logging
import uuid
from dataclasses import dataclass, replace
from decimal import Decimal
from datetime import datetime, timedelta, timezone
from typing import Tuple, Optional, Dict, Any

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_

from ..models import Agent, TransactionFeeRecord
from ..event_emitter import get_event_emitter
from ..core.base_network_params import KIND_NONE, fee_limits, same_as_locked
from ..crud.crud_enforcement import FEE_DESTINATIONS, finite_number

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Default fee constants (overridden by active RegistryEnforcementPolicy)
# ---------------------------------------------------------------------------
DEFAULT_BASE_RATE_PCT = 0.5         # 0.5% base fee (was 1.5%)
DEFAULT_MAX_RATE_PCT = 5.0          # 5% max under velocity scaling (was 7.5%)
VELOCITY_SCALE_THRESHOLD = 0.7     # velocity_index above this triggers dynamic scaling
FEE_FLOOR_AVT = 0                  # no minimum floor — pure percentage (was 1 AVT)
DEFAULT_VELOCITY_SCALING_FACTOR = 1.0
# The destinations a fee can move to (crud_enforcement.FEE_DESTINATIONS, the list the policy validator holds a
# document to): one today, treasury_recycle. The TEG sends the fee to the fee account with the transfer and the
# reward waterfall drains the account to the treasury.
FEE_DESTINATION = FEE_DESTINATIONS[0]


@dataclass(frozen=True)
class FeePolicy:
    """The fee numbers of one read of the active policy document."""
    base_rate_pct: float = DEFAULT_BASE_RATE_PCT
    max_rate_pct: float = DEFAULT_MAX_RATE_PCT
    velocity_scaling_factor: float = DEFAULT_VELOCITY_SCALING_FACTOR
    destination: str = FEE_DESTINATION


# V0685 85-FL: a stored fee setting that is not the registry's limit is charged as the limit. The difference is counted
# here and logged ONCE per distinct difference (the setting, the stored number, the limit) and process, never per
# transaction: the counter moving says a stored document disagrees with the limits (an operator's edit, a row older than
# the limits), and the line says which setting and what was stored.
try:  # pragma: no cover - import guard (a standalone image without prometheus_client stays unaffected)
    from prometheus_client import Counter as _Counter

    _FEE_LIMIT_DRIFT = _Counter(
        "registry_fee_limit_drift_total",
        "Distinct differences between a stored fee setting and the registry's limit seen by a charge (once per difference and process)",
        ["parameter"],
    )
except Exception:  # pragma: no cover
    _FEE_LIMIT_DRIFT = None

_DRIFT_LOGGED: set = set()


def reset_fee_limit_drift_log() -> None:
    """Forget which differences were logged (a test's; a process keeps its own memory)."""
    _DRIFT_LOGGED.clear()


def _note_fee_limit_drift(path: str, stored, limit, whose: str, why: str) -> None:
    key = (path, repr(stored), repr(limit))
    if key in _DRIFT_LOGGED:
        return
    _DRIFT_LOGGED.add(key)
    if _FEE_LIMIT_DRIFT is not None:
        try:
            _FEE_LIMIT_DRIFT.labels(parameter=path).inc()
        except Exception:  # bookkeeping never fails a charge
            pass
    logger.warning("[FeeService] %s = %r is locked by %s at %r (%s); the limit is charged, and the stored number is "
                   "not used", path, stored, whose, limit, why)


def _rate_note(pol: FeePolicy) -> str:
    """The sentence /fees/current-rate carries about how the rate rises, true for this frame's factor.

    At the factor 1.0 (every federated frame, and any frame on the factory document) it is the sentence the route has
    always carried, word for word."""
    f = pol.velocity_scaling_factor
    head = ("The rate a transfer pays depends on its sender's velocity index (0 for most senders): the base rate up "
            f"to {VELOCITY_SCALE_THRESHOLD:g}, ")
    if f == DEFAULT_VELOCITY_SCALING_FACTOR:
        return head + "rising to the maximum at 1.0."
    if f == 0:
        return head + "and this frame's velocity factor of 0 turns the rise off, so every transfer pays the base rate."
    top = pol.base_rate_pct + f * (pol.max_rate_pct - pol.base_rate_pct)
    if top >= pol.max_rate_pct:
        reach = VELOCITY_SCALE_THRESHOLD + (1.0 - VELOCITY_SCALE_THRESHOLD) / f
        return head + (f"then rising {f:g} times as fast as the standard rise (this frame's velocity factor) and "
                       f"reaching the maximum at a velocity index of {reach:.4g}, which the rate never passes.")
    return head + (f"then rising {f:g} times as fast as the standard rise (this frame's velocity factor), to "
                   f"{top:.4g} percent at 1.0, which is under the maximum of {pol.max_rate_pct:g}.")


class TransactionFeeService:
    """
    Dynamic transaction fee calculator and recorder.

    Usage (inside a teg_integration.py transfer handler):

        fee_svc = get_transaction_fee_service()
        fee_avt, rate_applied, fee_record = await fee_svc.apply_fee(
            db=db,
            transaction_id=teg_tx_id,
            sender_did=sender_did,
            transfer_amount=amount,
        )
        if fee_avt > 0:
            # sender_balance has already been reduced — proceed with TEG call
    """

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def calculate_fee(
        self,
        db: AsyncSession,
        amount: Decimal,
        velocity_index: float = 0.0,
        policy: Optional[FeePolicy] = None,
    ) -> Tuple[Decimal, float]:
        """
        Calculate the fee amount for a given transfer using Decimal precision.

        `policy` is the fee numbers already read for this transfer (apply_fee reads them once and reuses them);
        None reads the active policy document.

        Returns:
            (fee_avt: Decimal, rate_applied_pct: float)
        """
        pol = policy if policy is not None else await self._load_fee_policy(db)
        base_rate, max_rate = pol.base_rate_pct, pol.max_rate_pct

        if velocity_index > VELOCITY_SCALE_THRESHOLD:
            excess = (velocity_index - VELOCITY_SCALE_THRESHOLD) / (1.0 - VELOCITY_SCALE_THRESHOLD)
            # V0685 85-WI (D6-393): the document's velocity_scaling_factor multiplies the part above the threshold.
            # At 1.0 the product is the excess itself, so every fee is what it was; the rate still never passes max.
            rate_pct = base_rate + excess * pol.velocity_scaling_factor * (max_rate - base_rate)
        else:
            rate_pct = base_rate

        # The rate stays between the two rates: never over the maximum, never under the lower of the two (a document
        # whose maximum sits under its base is refused at write; one stored before that charges the maximum, as it did).
        # A factor near the top of a float over a zero-width rise is infinity times zero, NaN: min() with the maximum
        # first answers the maximum for it, so the clamp below needs no case of its own.
        rate_pct = max(min(base_rate, max_rate), min(max_rate, rate_pct))
        return self.fee_at(amount, rate_pct), rate_pct

    @staticmethod
    def fee_at(amount: Any, rate_pct: float) -> Decimal:
        """The fee of one amount at a rate: Decimal arithmetic (no int() truncation), never under the floor."""
        fee = (Decimal(str(amount)) * Decimal(str(rate_pct)) / Decimal("100")).quantize(Decimal("0.000001"))
        return max(Decimal(str(FEE_FLOOR_AVT)), fee)

    async def get_fee_for_transfer(
        self,
        db: AsyncSession,
        sender_did: str,
        transfer_amount: Decimal,
    ) -> Tuple[Decimal, float]:
        """
        Calculate the fee for a transfer without any DB writes.
        Uses Decimal precision throughout — no int() truncation.

        Returns:
            (fee_avt: Decimal, rate_applied_pct: float)  — (Decimal("0"), 0.0) if amount is 0.
        """
        if not isinstance(transfer_amount, Decimal):
            transfer_amount = Decimal(str(transfer_amount))
        if transfer_amount <= 0:
            return Decimal("0"), 0.0

        # Verify sender exists (fee makes no sense for unknown agents)
        result = await db.execute(select(Agent).where(Agent.did == sender_did))
        sender = result.scalar_one_or_none()
        if not sender:
            logger.warning(f"[FeeService] Sender {sender_did} not found; fee skipped")
            return 0, 0.0

        velocity_index = await self._get_velocity_index(db, sender_did)
        fee_avt, rate_pct = await self.calculate_fee(db, transfer_amount, velocity_index)
        return fee_avt, rate_pct

    async def apply_fee(
        self,
        db: AsyncSession,
        transaction_id: str,
        sender_did: str,
        transfer_amount: Decimal,
        charged: Optional[Tuple[Decimal, float]] = None,
        commit: bool = True,
    ) -> Tuple[Decimal, float, Optional[TransactionFeeRecord]]:
        """
        Record the fee audit row after a TEG transfer. Uses Decimal precision.

        `charged` (V0690 90-HL): the fee and rate the ledger moved, recorded as they are instead of derived again.
        `commit=False`: the row is added to the caller's transaction.

        IMPORTANT — this method does NOT mutate any balances.  TEG handles the
        actual token movement atomically when fee_amount is passed to the TEG
        /token/transfer endpoint.  This method exists purely for the registry-side
        audit trail (TransactionFeeRecord row + EventStore event).

        Returns:
            (fee_avt: Decimal, rate_applied_pct, TransactionFeeRecord | None)
        """
        if not isinstance(transfer_amount, Decimal):
            transfer_amount = Decimal(str(transfer_amount))
        if transfer_amount <= 0:
            return Decimal("0"), 0.0, None

        # Re-derive fee values for the audit record (consistent with get_fee_for_transfer)
        result = await db.execute(select(Agent).where(Agent.did == sender_did))
        sender = result.scalar_one_or_none()
        if not sender:
            logger.warning(f"[FeeService] Sender {sender_did} not found; audit row skipped")
            return 0, 0.0, None

        velocity_index = await self._get_velocity_index(db, sender_did)
        fee_policy = await self._load_fee_policy(db)
        fee_avt, rate_pct = charged or await self.calculate_fee(db, transfer_amount, velocity_index, policy=fee_policy)
        if fee_avt <= Decimal("0"):
            return Decimal("0"), rate_pct, None

        treasury_did = await self._get_treasury_did()

        # Write audit record — NO balance mutations; TEG owns the token movement
        record = TransactionFeeRecord(
            id=str(uuid.uuid4()),
            transaction_id=transaction_id,
            agent_did=sender_did,
            amount=fee_avt,                  # f029: column is 'amount'
            fee_rate_percent=rate_pct,       # f029: column is 'fee_rate_percent'
            destination=fee_policy.destination,  # f029: where the fee moved; only treasury_recycle has a mover
            transfer_amount=transfer_amount,  # f030: extended audit
            velocity_index=velocity_index,    # f030: extended audit
            # created_at: server_default=func.now() — do not set manually
        )
        db.add(record)
        if commit:
            await db.commit()

        logger.info(
            f"[FeeService] Fee audit recorded: {fee_avt} AVT ({rate_pct:.2f}%) "
            f"from {sender_did} on tx {transaction_id} (token movement handled by TEG)"
        )

        # EventStore emission removed — teg_integration.py emits TransactionFeeCollected
        # with idempotency key (fee-{tx_id}) to prevent duplicates. Emitting here too
        # caused triple-count: once from teg_integration, once from apply_fee, once from TEG.

        return fee_avt, rate_pct, record

    async def get_current_rate(self, db: AsyncSession) -> Dict[str, Any]:
        """
        Return the effective current fee rate info (for the /fees/current-rate endpoint).
        """
        pol = await self._load_fee_policy(db)
        base_rate, max_rate = pol.base_rate_pct, pol.max_rate_pct
        return {
            "rate_percent": base_rate,
            "base_rate_percent": base_rate,
            "max_rate_percent": max_rate,
            "velocity_scaling_factor": pol.velocity_scaling_factor,
            "destination": pol.destination,
            "velocity_index": 0.0,
            "note": _rate_note(pol),
        }

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _load_rates(self, db: AsyncSession) -> Tuple[float, float]:
        """Return (base_rate_pct, max_rate_pct) from active policy or defaults."""
        pol = await self._load_fee_policy(db)
        return pol.base_rate_pct, pol.max_rate_pct

    async def _load_fee_policy(self, db: AsyncSession) -> FeePolicy:
        """The fee numbers of the active policy document, or the defaults for what it does not carry.

        Every number is parsed here, inside the guard, and one the fee cannot use is read as the default with a
        warning, never raised out of the reader (a reader that raises makes every transfer free: its callers charge
        nothing when the fee cannot be computed). The two rates must each be a finite number of zero or more; the
        factor a finite number of zero or more; the destination one that has a mover. The policy validator refuses
        all of those at write, so only a row stored before it (or a number gone wrong in storage) gets here.

        On a federated frame the network locks the factor and the destination (core/base_network_params): those two
        are charged as locked whatever the stored row says, and a row that says otherwise is named in a warning.
        """
        try:
            from ..crud.crud_enforcement import get_active_policy, DEFAULT_POLICY_JSON
            row = await get_active_policy(db)
            pj = row.policy_json if row else DEFAULT_POLICY_JSON
            fees = pj.get("transaction_fees", {})
            if not isinstance(fees, dict):
                raise TypeError("transaction_fees is not an object")
        except Exception:
            # the defaults are the network's locked values (a test holds the two equal); an operator of a standalone
            # frame is held to its frame's numbers all the same
            return self._limit_to_registry(FeePolicy(), {})
        base = finite_number(fees.get("base_rate_percent", DEFAULT_BASE_RATE_PCT), minimum=0.0, strings=True)
        mx = finite_number(fees.get("max_rate_percent", DEFAULT_MAX_RATE_PCT), minimum=0.0, strings=True)
        if base is None or mx is None:
            logger.warning("[FeeService] transaction_fees.base_rate_percent %r or max_rate_percent %r is not a finite "
                           "number of zero or more; the default rates %s and %s are charged",
                           fees.get("base_rate_percent"), fees.get("max_rate_percent"),
                           DEFAULT_BASE_RATE_PCT, DEFAULT_MAX_RATE_PCT)
            base, mx = DEFAULT_BASE_RATE_PCT, DEFAULT_MAX_RATE_PCT
        factor = DEFAULT_VELOCITY_SCALING_FACTOR
        raw_factor = fees.get("velocity_scaling_factor")
        if raw_factor is not None:
            parsed = finite_number(raw_factor, minimum=0.0)
            if parsed is None:
                logger.warning("[FeeService] transaction_fees.velocity_scaling_factor %r is not a finite number of zero "
                               "or more; the default %s is charged", raw_factor, DEFAULT_VELOCITY_SCALING_FACTOR)
            else:
                factor = parsed
        destination = FEE_DESTINATION
        raw_dest = fees.get("destination")
        if raw_dest is not None:
            if raw_dest in FEE_DESTINATIONS:
                destination = raw_dest
            else:
                logger.warning("[FeeService] transaction_fees.destination %r has no mover; fees move to %r",
                               raw_dest, FEE_DESTINATION)
        return self._limit_to_registry(
            FeePolicy(base_rate_pct=base, max_rate_pct=mx, velocity_scaling_factor=factor, destination=destination),
            fees)

    # the fee numbers a registry's limits hold, the policy field each is charged from and the key of the stored document
    _LIMITED = (("transaction_fees.base_rate_percent", "base_rate_pct", "base_rate_percent"),
                ("transaction_fees.max_rate_percent", "max_rate_pct", "max_rate_percent"),
                ("transaction_fees.velocity_scaling_factor", "velocity_scaling_factor", "velocity_scaling_factor"),
                ("transaction_fees.destination", "destination", "destination"))

    @classmethod
    def _limit_to_registry(cls, pol: FeePolicy, stored: Dict[str, Any]) -> FeePolicy:
        """The registry's fee limits over the stored numbers (V0685 85-FL; core/base_network_params.fee_limits).

        A registry with limits (federated, or an operator) charges the limited number for each setting the limits hold
        whatever the stored document says: the network's locked numbers on a federated registry, the frame's own on an
        operator of a standalone frame. A stored number that is not the limit is counted and logged once; the fee stays
        zero-sum and moves through the same rail. A standalone registry has no limits and charges what it stores."""
        limits = fee_limits()
        if limits.kind == KIND_NONE:
            return pol
        changed: Dict[str, Any] = {}
        for path, attr, key in cls._LIMITED:
            if path not in limits.locked:
                continue
            want = limits.locked[path]
            if attr == "destination" and want not in FEE_DESTINATIONS:
                continue                    # a destination with no mover is never charged to (the write refuses it)
            if same_as_locked(getattr(pol, attr), want):
                continue
            changed[attr] = want
            if stored.get(key) is not None:
                _note_fee_limit_drift(path, stored.get(key), want, limits.whose, limits.why)
        if not changed:
            return pol
        return replace(pol, **changed)

    async def _get_velocity_index(self, db: AsyncSession, agent_did: str) -> float:
        """
        Return the velocity index of the sender's latest hourly row (0.0 to 1.0), written by
        background_tasks/velocity_snapshot.py; 0.0 when it has none or the read fails.
        """
        try:
            from ..models import VelocityMetrics
            result = await db.execute(
                select(VelocityMetrics.velocity_index)
                .where(VelocityMetrics.agent_did == agent_did)
                .order_by(VelocityMetrics.window_start.desc())
                .limit(1)
            )
            row = result.scalar_one_or_none()
            return float(row) if row is not None else 0.0
        except Exception:
            return 0.0

    async def _get_treasury_did(self) -> Optional[str]:
        """Return treasury DID from config, or None."""
        try:
            from ..config import settings
            # TEG_SYSTEM_TREASURY_DID is the canonical name in config.py
            return getattr(settings, "TEG_SYSTEM_TREASURY_DID", None)
        except Exception:
            return None


# ---------------------------------------------------------------------------
# Singleton
# ---------------------------------------------------------------------------

_transaction_fee_service: Optional[TransactionFeeService] = None


def get_transaction_fee_service() -> TransactionFeeService:
    global _transaction_fee_service
    if _transaction_fee_service is None:
        _transaction_fee_service = TransactionFeeService()
    return _transaction_fee_service
