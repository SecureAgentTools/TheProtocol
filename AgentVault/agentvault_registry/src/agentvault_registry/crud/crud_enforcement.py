"""
CRUD operations for the Enforcement Engine (Sprint 1 §4.2–§4.5).

Functions here are intentionally thin — no business logic.
Business logic lives in services/enforcement_engine.py.

DEFAULT_POLICY_JSON is the canonical factory-default enforcement policy
used when no DB row exists. It is also seeded by f029_enforcement_foundation.
"""
import copy
import math
import uuid
import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Callable, Optional, List, Dict, Any

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_, func

from ..models import RegistryEnforcementPolicy, EnforcementAction, ReputationBond
from ..core.base_network_params import frame_lock_problems, is_federated_frame, setting_limit_problems

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Factory defaults — single source of truth
# ---------------------------------------------------------------------------

DEFAULT_POLICY_JSON: Dict[str, Any] = {
    "dispute_escalation": {
        "offense_window_days": 90,
        "levels": {
            "1": {
                "slash_percent": 10,
                "action_types": ["slash_liquid", "warn"],
                "pause_days": 0,
                "admin_review_required": False
            },
            "2": {
                "slash_percent": 20,
                "action_types": ["slash_liquid", "pause_rewards"],
                "pause_days": 7,
                "admin_review_required": False
            },
            "3": {
                "slash_percent": 30,
                "action_types": ["slash_liquid", "pause_rewards"],
                "pause_days": 30,
                "admin_review_required": True
            },
            "4": {
                "slash_percent": 50,
                "action_types": ["slash_stake", "suspend"],
                "pause_days": 0,
                "admin_review_required": True
            }
        },
        "avt_volume_tiers": {
            "minor": {"max_amount": 100, "slash_percent_override": 5},
            "major": {"min_amount": 10000, "slash_percent_override_multiplier": 1.5}
        }
    },
    "staking_rewards": {
        "enabled": True,
        "distribution_schedule_cron": "0 0 * * *",
        "auto_compound_enabled": True,
        "auto_compound_fee_percent": 0.0,
        "reputation_floor_for_rewards": 0.05,
        "min_eigentrust_for_rewards": 0.0,
        "paused_agents_skip": True,
        "max_apy_percent": 15.0,
        "min_apy_percent": 1.0,
        "tvl_target_percent": 40.0,
        "decay_steepness_k": 0.05,
        "circuit_breaker_tvl_percent": 75.0,
        "treasury_buffer_warning_days": 30,
        "treasury_minimum_reserve_avt": 0,
        "lock_premium_base_rate_percent": 2.0,
        "slashing_insurance_prohibited": True,
        "lock_tiers": [
            {"days": 0,   "label": "flex",  "premium_percent": 0.0, "ve_multiplier": 0.01},
            {"days": 30,  "label": "30d",   "premium_percent": 1.4, "ve_multiplier": 0.08},
            {"days": 90,  "label": "90d",   "premium_percent": 2.8, "ve_multiplier": 0.25},
            {"days": 180, "label": "180d",  "premium_percent": 3.9, "ve_multiplier": 0.49},
            {"days": 365, "label": "365d",  "premium_percent": 5.2, "ve_multiplier": 1.00},
        ],
    },
    # §FRAMEPOLICY. The fee is charged from this block: services/transaction_fee_service._load_fee_policy reads
    # base_rate_percent, max_rate_percent, velocity_scaling_factor (it multiplies the rise above the velocity
    # threshold: 1.0 leaves every fee as it was, 0 turns the rise off) and destination (recorded on each fee row;
    # FEE_DESTINATIONS below lists the ones that have a mover), the active policy's, else these defaults. Read by the
    # fee since V0685 85-WI (before that the last two were declared and published and no charge path read them:
    # §DOCSFIX D6-462, D6-393).
    # The block was aligned with LOCKED_PARAMS (2026-09-11) because our own factory default FAILED our own admission
    # validator on two HIGH violations: velocity_scaling_factor 0.1 against a locked 1.0, and a `destination` the
    # locked set requires and the document never carried. A frame submitting its real running policy would have been
    # refused.
    # ⚠ The two rates here are the running fee wherever no active policy names its own: changing them changes what
    # every transfer pays.
    "transaction_fees": {
        "base_rate_percent": 0.5,
        "max_rate_percent": 5.0,
        "velocity_scaling_factor": 1.0,
        "destination": "treasury_recycle"
    },
    # §BONDFILL-3 (2026-09-11) — this section used to hold a SECOND copy of every bond rule
    # (`amount_avt`, `min_transactions`, `min_age_days`, `min_eigentrust`), and it was the copy
    # the gate read while the card published the `enforcement.*` one. One rule, one key: the
    # canonical keys live under `enforcement` below, and the old names are read-only aliases
    # (services/frame_policy.DEPRECATED_ALIASES). The section stays so a frame's own document,
    # which may carry the old keys, still validates.
    "reputation_bond": {},
    # §REPBOND (2026-09-05) — the ORDER a slash drains from, per registry (the
    # Commander: "configurable like the treasury and fee pools … relevant to
    # security"). Executed by enforcement_engine under ENFORCEMENT_SLASH_MODE
    # (cache = today's cache-only write, shadow = plan + log, enforce = move).
    # max_percent caps each source at a share of the REQUESTED amount.
    # V0658 (k): every slash drains it (a peer's accepted slash request too:
    # services/slash_order), each step's capacity read from the TEG. A fourth
    # source, "cascade" (the same developer's other agents on this registry, never
    # a service account's), is off by default: it is not listed here, and a frame
    # that lists it puts it last; any step may say "enabled": false.
    "slash_waterfall": [
        {"source": "bond", "max_percent": 100},
        {"source": "stake", "max_percent": 100},
        {"source": "liquid", "max_percent": 100},
    ],
    # §REPBOND — whether and how a matured bond / earned volume lifts the staking
    # payout (a MULTIPLIER on the APY at payout time, capped; default off — every
    # registry decides for its own providers).
    "staking_reputation": {
        "enabled": False,
        "matured_bond_multiplier": 1.0,
        "volume_tiers": [],
        "cap": 1.0,
    },
    # §FRAMEPOLICY (2026-09-11) — EVERY number here is the number the live code
    # already used, so a frame with no policy row does not move when governance
    # starts reading this block. Measured before the change: the document said
    # standard_quorum 20.0 and policy_change_quorum 33.0 while
    # routers/governance.py used 10.0 and 20.0 — and had, unread, since April.
    # The document lost that argument on purpose: a default that does not match
    # the running system is not a default, it is a silent behaviour change
    # waiting for the roll that finally reads it.
    # ⚠ `policy_proposal_{quorum,pass}_percent` were a SECOND name for the
    # policy-change thresholds. Removed here, still accepted on input as a
    # deprecated alias (services/frame_policy.DEPRECATED_ALIASES) so a frame
    # that wrote the old key keeps its meaning.
    "governance": {
        "policy_change_requires_proposal": True,
        "min_stake_to_propose_policy": 1000,
        "standard_quorum_percent": 10.0,
        "standard_pass_percent": 50.0,
        "min_stake_to_propose_avt": 100,
        "policy_change_quorum_percent": 20.0,
        "policy_change_pass_percent": 66.0,
        "max_lock_days": 365,
        "flexible_stake_ve_multiplier_max": 0.01,
    },
    "reputation": {
        "eigentrust": {
            "teleportation_alpha": 0.15,
            "convergence_epsilon": 1e-6,
            "max_iterations": 100,
            "cosine_similarity_threshold": 0.30,
            "epoch_decay": 0.95,
            "volume_weight_exponent": 0.3,
        },
        "epoch_duration_hours": 1,
    },
    "supply_integrity": {
        "supply_invariant_check_enabled": True,
        "auto_lockdown_on_invariant_breach": True,
        "opa_minting_ban_for_federated_teg": True,
        "eventstore_double_entry_validation": True,
        "genesis_only_minting": True,
        "cryptographic_mint_signatures_required": True,
    },
    "enforcement": {
        "force_unstake_enabled": True,
        "force_unstake_min_penalty_percent": 10,
        "fourth_offense_auto_suspend": True,
        "slashing_insurance": "PROHIBITED",
        "reputation_bond_min_avt": 50,
        "bond_maturity_min_transactions": 10,
        "bond_maturity_min_age_days": 30,
        # §BONDFILL-3 — the relative trust gate and the maturity unlock. Defaults are the floor of
        # the percentile bound (the median), the floor of the evidence bound, and the share he
        # approved: 60 % back at maturity, 40 % stays bonded.
        "bond_maturity_min_trust_percentile": 50,
        "bond_maturity_min_rated_peers": 3,
        "bond_maturity_releases_percent": 60,
        "offense_window_days": 90,
        "frozen_balance_release_days": 90,
    },
    # §TRUSTPOLICY (2026-09-11) — what this frame DOES about a peer it has come to
    # distrust. Until now `bayesian_discount` was written by the settlement
    # reactor, rendered on three surfaces, and consumed for a decision in exactly
    # ONE place in the whole system (the EventStore's federation vote weight), so
    # a peer could settle badly for a month and the only consequence was a smaller
    # number on a page.
    #
    # ⚠ `mode` DEFAULTS TO "observe": every threshold is evaluated, every crossing
    # is reported, and NOTHING is refused. This is money-adjacent and fail-open is
    # the correct posture until a frame opts in, exactly like ENFORCEMENT_SLASH_MODE.
    #
    # ⚠ `min_interactions` IS LOAD-BEARING, NOT A TUNING KNOB. Measured on EU:
    # hochiminh and shenzhen sit at 0.5000 with ZERO interactions because that is
    # the Beta(1,1) prior — "no evidence either way" — and a threshold that reads
    # 0.5 as the worst peers on the frame would punish the two nobody has ever
    # transacted with. Below this count a peer is UNMEASURED and no action fires
    # whatever the number says.
    "peer_trust": {
        "mode": "observe",
        "min_interactions": 10,
        "warn_below": 0.70,
        "restrict_below": 0.50,
        "suspend_below": 0.30,
        "recover_margin": 0.05,
    },
    "correlation_penalty": {
        "same_registry_multiplier": 2.0,
        "window_hours": 24
    }
}


# ---------------------------------------------------------------------------
# RegistryEnforcementPolicy CRUD
# ---------------------------------------------------------------------------

async def get_active_policy(db: AsyncSession) -> Optional[RegistryEnforcementPolicy]:
    """Return the currently active enforcement policy row, or None."""
    result = await db.execute(
        select(RegistryEnforcementPolicy).where(
            RegistryEnforcementPolicy.is_active == True
        )
    )
    return result.scalar_one_or_none()


async def get_policy_defaults() -> Dict[str, Any]:
    """Return a copy of the factory default policy JSON."""
    return copy.deepcopy(DEFAULT_POLICY_JSON)


SLASH_WATERFALL_SOURCES = ("bond", "stake", "liquid", "cascade")
# V0685 85-WI (D6-393): where a fee can move. The TEG takes the fee with the transfer into the fee account and the
# reward waterfall drains that account to the treasury ("treasury_recycle"); no other destination has a mover, so a
# document naming one is refused at write, with that reason, rather than recorded on fee rows that never went there.
# The design of 2026-04 (PRODUCTION_DOCS/ARCHIVE/2026-07-10/ROADMAP/Federated_Registry_Economics_And_Policy_Enforcement.md
# 6.1) lists only this one, locked for a federated frame.
FEE_DESTINATIONS = ("treasury_recycle",)


def finite_number(raw: Any, *, minimum: Optional[float] = None, strings: bool = False) -> Optional[float]:
    """`raw` as a finite float, or None when it is not one the fee or the engine can use.

    A bool is not a number here; neither is NaN, an infinity, a value under `minimum`, or an integer too large for a
    float (`float(10**400)` raises OverflowError, which a plain `float()` call lets out of whatever it sits in).
    `strings=True` also takes a numeric string, as the fee's two rates always were read.
    """
    if isinstance(raw, bool):
        return None
    if isinstance(raw, str):
        if not strings:
            return None
    elif not isinstance(raw, (int, float, Decimal)):
        return None
    try:
        x = float(raw)
    except (OverflowError, ValueError, TypeError):
        return None
    if not math.isfinite(x) or (minimum is not None and x < minimum):
        return None
    return x


def validate_policy_json(policy_json: Dict[str, Any]) -> List[str]:
    """§REPBOND — shape checks for the sections a wrong value would turn into a money
    defect. Returns the list of problems (empty = valid). Structural only: it never
    decides taste, only whether the engine can execute what is written."""
    errs: List[str] = []
    if not isinstance(policy_json, dict):
        return ["policy_json must be an object"]
    fees = policy_json.get("transaction_fees")
    if fees is not None:
        if not isinstance(fees, dict):
            errs.append("transaction_fees must be an object")
        else:
            dest = fees.get("destination")
            if dest is not None and dest not in FEE_DESTINATIONS:
                errs.append(f"transaction_fees.destination {dest!r} has no mover: a fee moves only to "
                            f"{' or '.join(repr(d) for d in FEE_DESTINATIONS)} (the fee account, which the reward "
                            f"waterfall drains to the treasury), so a document naming another destination is refused")
            vsf = fees.get("velocity_scaling_factor")
            if vsf is not None and finite_number(vsf, minimum=0.0) is None:
                errs.append("transaction_fees.velocity_scaling_factor must be a finite number of zero or more "
                            "(it multiplies the rise above the velocity threshold; 1.0 changes nothing)")
            # V0685 85-WI (D6-393, F2): a rate below zero is a free transfer and a maximum under the base is a rate
            # that runs backwards, so each rate is a finite number of zero or more and the maximum is not under the base.
            rates = {}
            for key in ("base_rate_percent", "max_rate_percent"):
                raw = fees.get(key)
                if raw is None:
                    continue
                rate = finite_number(raw, minimum=0.0)
                if rate is None:
                    errs.append(f"transaction_fees.{key} must be a finite number of zero or more")
                else:
                    rates[key] = rate
            if len(rates) == 2 and rates["max_rate_percent"] < rates["base_rate_percent"]:
                errs.append(f"transaction_fees.max_rate_percent ({fees.get('max_rate_percent')!r}) is below "
                            f"base_rate_percent ({fees.get('base_rate_percent')!r}): the maximum is the most a "
                            f"transfer pays, so it cannot be under the base")
    wf = policy_json.get("slash_waterfall")
    if wf is not None:
        if not isinstance(wf, list) or not wf:
            errs.append("slash_waterfall must be a non-empty list of {source, max_percent}")
        else:
            seen = set()
            draining = 0
            for i, step in enumerate(wf):
                if not isinstance(step, dict):
                    errs.append(f"slash_waterfall[{i}] must be an object"); continue
                src = step.get("source")
                if src not in SLASH_WATERFALL_SOURCES:
                    errs.append(f"slash_waterfall[{i}].source must be one of {SLASH_WATERFALL_SOURCES}")
                elif src in seen:
                    errs.append(f"slash_waterfall repeats source {src!r}")
                seen.add(src)
                pct = step.get("max_percent", 100)
                if not isinstance(pct, (int, float)) or isinstance(pct, bool) or pct < 0 or pct > 100:
                    errs.append(f"slash_waterfall[{i}].max_percent must be a number in 0..100")
                # V0658 (k): a step can stay configured and switched off ("enabled": false; absent = on)
                on = step.get("enabled", True)
                if not isinstance(on, bool):
                    errs.append(f"slash_waterfall[{i}].enabled must be a boolean")
                # V0658 (k): the cascade (the owner's other agents) takes only what the agent's own steps could not,
                # so it is the last step
                if src == "cascade" and i != len(wf) - 1:
                    errs.append("slash_waterfall: the cascade step must be the last step")
                if src in ("bond", "stake", "liquid") and on is not False:
                    draining += 1
            if draining == 0 and not any(e.startswith("slash_waterfall[") for e in errs):
                errs.append("slash_waterfall must keep at least one of bond, stake or liquid switched on")
    sr = policy_json.get("staking_reputation")
    if sr is not None:
        if not isinstance(sr, dict):
            errs.append("staking_reputation must be an object")
        else:
            if not isinstance(sr.get("enabled", False), bool):
                errs.append("staking_reputation.enabled must be a boolean")
            for k in ("matured_bond_multiplier", "cap"):
                v = sr.get(k, 1.0)
                if not isinstance(v, (int, float)) or isinstance(v, bool) or v < 1.0 or v > 10.0:
                    errs.append(f"staking_reputation.{k} must be a number in 1.0..10.0")
            tiers = sr.get("volume_tiers", [])
            if not isinstance(tiers, list):
                errs.append("staking_reputation.volume_tiers must be a list")
            else:
                last = -1.0
                for i, t in enumerate(tiers):
                    if not isinstance(t, dict):
                        errs.append(f"staking_reputation.volume_tiers[{i}] must be an object"); continue
                    mv, mult = t.get("min_volume"), t.get("multiplier")
                    if not isinstance(mv, (int, float)) or isinstance(mv, bool) or mv < 0:
                        errs.append(f"staking_reputation.volume_tiers[{i}].min_volume must be a number >= 0")
                    elif mv <= last:
                        errs.append("staking_reputation.volume_tiers must be strictly ascending by min_volume")
                    else:
                        last = mv
                    if not isinstance(mult, (int, float)) or isinstance(mult, bool) or mult < 1.0 or mult > 10.0:
                        errs.append(f"staking_reputation.volume_tiers[{i}].multiplier must be a number in 1.0..10.0")
    rb = policy_json.get("reputation_bond")
    if rb is not None:
        if not isinstance(rb, dict):
            errs.append("reputation_bond must be an object")
        else:
            amt = rb.get("amount_avt")
            if amt is not None and (not isinstance(amt, (int, float)) or isinstance(amt, bool) or amt < 0):
                errs.append("reputation_bond.amount_avt must be a number >= 0")
    # V0685 85-WI (F3, F4): the limits the network declares for the engine's settings bind every frame; the values it
    # locks bind a federated frame (the card says `locked_by_network`), at write here and at read where they are used.
    errs.extend(setting_limit_problems(policy_json))
    if is_federated_frame():
        errs.extend(frame_lock_problems(policy_json))
    # V0685 85-FL: the fee settings are held to this registry's fee limits (core/base_network_params.fee_limits: the
    # network's on a federated registry, the frame's own on an operator of a standalone frame, none on a standalone
    # registry). This function is the one door of every write of the policy document: the admin edit, a governance
    # policy_change at propose and at execute, and the standup/seed writers all pass here.
    from ..services.federation_policy_validator import fee_limit_problems
    errs.extend(fee_limit_problems(policy_json))
    return errs


async def update_policy(
    db: AsyncSession,
    new_policy_json: Dict[str, Any],
    modified_by: str,
    keep: Optional[Callable[[RegistryEnforcementPolicy], None]] = None,
) -> RegistryEnforcementPolicy:
    """
    Deactivate current policy, create new version.
    Returns the new active policy.

    `keep` (optional) is called with the new version before the commit: what it adds to the session is written with it.
    """
    problems = validate_policy_json(new_policy_json)
    if problems:
        raise ValueError("; ".join(problems))
    current = await get_active_policy(db)
    previous_id = None

    if current:
        previous_id = current.id
        current.is_active = False
        new_version = current.version + 1
    else:
        new_version = 1

    new_policy = RegistryEnforcementPolicy(
        policy_json=new_policy_json,
        version=new_version,
        modified_by=modified_by,
        modified_at=datetime.now(timezone.utc),
        is_active=True,
        previous_version=previous_id
    )
    db.add(new_policy)
    if keep is not None:
        await db.flush()
        keep(new_policy)
    await db.commit()
    await db.refresh(new_policy)
    logger.info(f"[crud_enforcement] Policy updated to v{new_version} by {modified_by}")
    return new_policy


# ---------------------------------------------------------------------------
# EnforcementAction CRUD
# ---------------------------------------------------------------------------

async def create_enforcement_action(
    db: AsyncSession,
    agent_did: str,
    action_type: str,
    trigger: str,
    trigger_reference: Optional[str],
    amount: Optional[int],
    escalation_level: int,
    policy_version: int,
    correlation_count: int = 0,
    correlation_multi: float = 1.0,
    status: str = 'pending_approval'
) -> EnforcementAction:
    """Create and persist a new EnforcementAction record."""
    action = EnforcementAction(
        id=str(uuid.uuid4()),
        agent_did=agent_did,
        action_type=action_type,
        trigger=trigger,
        trigger_reference=trigger_reference,
        amount=amount,
        status=status,
        escalation_level=escalation_level,
        policy_version=policy_version,
        correlation_count=correlation_count,
        correlation_multi=correlation_multi,
        created_at=datetime.now(timezone.utc)
    )
    db.add(action)
    await db.commit()
    await db.refresh(action)
    return action


async def get_enforcement_action_by_id(
    db: AsyncSession,
    action_id: str
) -> Optional[EnforcementAction]:
    """Fetch a single enforcement action by PK."""
    result = await db.execute(
        select(EnforcementAction).where(EnforcementAction.id == action_id)
    )
    return result.scalar_one_or_none()


async def get_pending_enforcement_actions(
    db: AsyncSession,
    action_type: Optional[str] = None,
    page: int = 1,
    per_page: int = 20
) -> List[EnforcementAction]:
    """Return paginated list of actions with status='pending_approval', newest first. V0682 82-SM: the id breaks a
    tie between actions filed at the same moment, so the pages partition the queue (no action on two pages, none on
    neither)."""
    offset = (page - 1) * per_page
    stmt = select(EnforcementAction).where(
        EnforcementAction.status == 'pending_approval'
    )
    if action_type:
        stmt = stmt.where(EnforcementAction.action_type == action_type)
    stmt = stmt.order_by(EnforcementAction.created_at.desc(), EnforcementAction.id.desc()).offset(offset).limit(per_page)
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def count_pending_enforcement_actions(db: AsyncSession, action_type: Optional[str] = None) -> int:
    """V0682 82-SM: how many actions wait in the queue (status='pending_approval'), under the list's own filter."""
    stmt = select(func.count()).select_from(EnforcementAction).where(EnforcementAction.status == 'pending_approval')
    if action_type:
        stmt = stmt.where(EnforcementAction.action_type == action_type)
    return int((await db.execute(stmt)).scalar() or 0)


class EnforcementActionDecided(Exception):
    """V0682 82-S2 (F12): the action is no longer open to a decision (an administrator approved it, or it was executed,
    rejected or failed)."""

    def __init__(self, action: EnforcementAction):
        self.action = action
        state = "approved" if action.status == "pending_approval" else action.status
        super().__init__(f"enforcement action {action.id} is already {state}")


async def _lock_undecided(db: AsyncSession, action_id: str) -> Optional[EnforcementAction]:
    """V0682 82-S2 (F12): lock the action's row (SELECT ... FOR UPDATE, re-read) and return it while it is pending and
    no administrator approved it; raise EnforcementActionDecided otherwise; None when there is no such action. Two
    decisions on one action are serialised by the lock, and the second finds the first's outcome."""
    result = await db.execute(
        select(EnforcementAction).where(EnforcementAction.id == action_id)
        .with_for_update().execution_options(populate_existing=True)
    )
    action = result.scalar_one_or_none()
    if action is None:
        return None
    if action.status != 'pending_approval' or action.approved_by is not None:
        raise EnforcementActionDecided(action)
    return action


async def approve_enforcement_action(
    db: AsyncSession,
    action_id: str,
    approved_by: str
) -> Optional[EnforcementAction]:
    """Record the approver of a pending action, under its row lock, and DO NOT commit: the caller executes the action in
    the same transaction (engine.execute_enforcement_action commits), so the lock holds until the action ran.

    V0682 82-S2 (F12): this read the action with no lock, committed the approval and left the execution to a second
    step, so two administrators approving at once both passed and the action ran twice, and an approved action not yet
    executed could be approved, and run, again. Raises EnforcementActionDecided for an action no longer open; None when
    there is no such action."""
    action = await _lock_undecided(db, action_id)
    if action is None:
        return None
    action.approved_by = approved_by
    # status stays pending_approval until execute_enforcement_action sets it to 'executed', in this transaction
    return action


async def reject_enforcement_action(
    db: AsyncSession,
    action_id: str,
    rejected_reason: str
) -> Optional[EnforcementAction]:
    """Reject a pending enforcement action, under its row lock (V0682 82-S2 F12: an action an administrator approved is
    not rejected after the fact). Raises EnforcementActionDecided for an action no longer open; None when there is no
    such action."""
    action = await _lock_undecided(db, action_id)
    if action is None:
        return None
    action.status = 'rejected'
    action.rejected_reason = rejected_reason
    await db.commit()
    await db.refresh(action)
    return action


async def get_agent_enforcement_status(
    db: AsyncSession,
    agent_did: str,
    recent_limit: int = 10
) -> Dict[str, Any]:
    """
    Return a summary of an agent's enforcement state.
    Used by GET /admin/enforcement/agents/{did}/status.
    """
    from ..models import Agent, GlobalTrustVector
    from sqlalchemy import desc

    agent_result = await db.execute(select(Agent).where(Agent.did == agent_did))
    agent = agent_result.scalar_one_or_none()
    if not agent:
        return {}

    gtv_result = await db.execute(
        select(GlobalTrustVector).where(GlobalTrustVector.agent_did == agent_did)
    )
    gtv = gtv_result.scalar_one_or_none()

    bond_result = await db.execute(
        select(ReputationBond).where(ReputationBond.agent_did == agent_did)
    )
    bond = bond_result.scalar_one_or_none()

    actions_result = await db.execute(
        select(EnforcementAction)
        .where(EnforcementAction.agent_did == agent_did)
        .order_by(desc(EnforcementAction.created_at))
        .limit(recent_limit)
    )
    recent_actions = list(actions_result.scalars().all())

    return {
        'did': agent_did,
        'offense_count': agent.offense_count,
        'enforcement_level': agent.enforcement_level,
        'enforcement_status': agent.enforcement_status,
        'rewards_paused_until': (
            agent.rewards_paused_until.isoformat()
            if agent.rewards_paused_until else None
        ),
        'reputation_score': agent.reputation_score,
        'eigentrust_score': gtv.global_trust if gtv else 0.0,
        'reputation_bond_status': agent.reputation_bond_status,
        'reputation_bond_amount': agent.reputation_bond_amount,
        'bond': {
            'status': bond.status,
            'amount': bond.amount,
            'locked_at': bond.locked_at.isoformat() if bond else None,
        } if bond else None,
        'recent_actions': [
            {
                'id': a.id,
                'action_type': a.action_type,
                'trigger': a.trigger,
                'trigger_reference': a.trigger_reference,   # V0687 87-EV: as it was typed; the event says it only as an id
                'status': a.status,
                'amount': a.amount,
                'escalation_level': a.escalation_level,
                'created_at': a.created_at.isoformat()
            }
            for a in recent_actions
        ]
    }
