"""
EnforcementEngine — Economic Engine Phase 1 §4.6

Evaluates agents against the active RegistryEnforcementPolicy and applies
the correct escalation level when a dispute is lost.

Entry points:
  evaluate_dispute_outcome(db, defendant_did, dispute_id, disputed_amount)
      Called by crud_disputes.update_dispute_ruling() when ruling=IN_FAVOR_OF_COMPLAINANT.

  check_reputation_thresholds(db, agent_did)
      NOT CALLED (§DOCSFIX CB-513): nothing in the registry wires it to the
      EigenTrust recompute (core/reputation_manager.py does not call it), so a
      reputation threshold creates no enforcement action. Wiring it is a
      product decision, not made here.

  execute_enforcement_action(db, action)
      Execute a single EnforcementAction that is in pending_approval state
      (after admin approval) or immediately when no review is required.
"""
import logging
import uuid
from decimal import Decimal
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_, func, text

from ..models import Agent, EnforcementAction, GlobalTrustVector
from ..crud.crud_enforcement import (
    get_policy_defaults,
    create_enforcement_action,
    get_enforcement_action_by_id,
    DEFAULT_POLICY_JSON,
)
from ..event_emitter import get_event_emitter
from ..identifiers import act_id

logger = logging.getLogger(__name__)

# The least a planned slash takes (plan_dispute_outcome), also after an attestation reduction of it.
MIN_SLASH = Decimal("1")
# V0685 85-SR: a reduction of a planned slash: called with the slash, it returns (its record or None, the slash after it).
SlashReduction = Callable[[Decimal], Awaitable[Tuple[Optional[Dict[str, Any]], Any]]]

# §MONEY-R21: how often a "slash" touched only the registry cache and left the TEG
# untouched. Non-zero here means enforcement is cosmetic — the number an operator
# needs before deciding whether to make slashes real (HARD STOP 4).
try:
    from prometheus_client import Counter as _R21Counter
    ENFORCEMENT_CACHE_ONLY_SLASH = _R21Counter(
        "registry_enforcement_cache_only_slash_total",
        "Enforcement slashes applied to the registry balance cache only, with no TEG movement",
        ["kind"],
    )
except Exception:  # noqa: BLE001 — metrics never break enforcement
    ENFORCEMENT_CACHE_ONLY_SLASH = None

class _HeldBack(Exception):
    """V0683 83-FE: a funds hold stopped the slash before anything was taken (services/funds_hold.slash_gate)."""

    def __init__(self, gate: Any):
        super().__init__(getattr(gate, "message", "the agent's funds are held"))
        self.gate = gate


class _Stopped(Exception):
    """V0683 83-FF: the decision's lock ended before the decision did: the slash stopped before its next step
    (services/slash_order.DecisionStopped)."""


# V0658 (k): the order a slash drains from (the one default included), its counters and the drain itself live in
# services/slash_order, the one path every slash takes (a local ruling here, a peer's slash request, an
# administrator's approval of one).


async def tell_admins(type_key: str, title: str, message: str, agent_did: str) -> None:
    """V0683 83-FF: tells this registry's administrators, urgently, about a slash a person has to decide (never raises:
    a notice that could not be sent is logged)."""
    try:
        from ..background_tasks.push_notify import notify, resolve_audience_developer_ids
        people = sorted(set(await resolve_audience_developer_ids("admin")))
        await notify(type_key, people, title=title, message=message[:1000], tags="lock", priority="max",
                     click=f"/ui/#/admin/enforcement?agent={agent_did}")
    except Exception as e:  # noqa: BLE001
        logger.error("[EnforcementEngine] the notice %s was not sent (%s): %s", type_key, type(e).__name__, message)


class EnforcementEngine:
    """
    Loads the active RegistryEnforcementPolicy and executes the dispute
    escalation ladder, correlation multiplier, and AVT volume tier overrides.
    """

    # ------------------------------------------------------------------
    # Public entry points
    # ------------------------------------------------------------------

    async def plan_dispute_outcome(
        self,
        db: AsyncSession,
        defendant_did: str,
        disputed_amount: int = 0,
        *,
        slash_reduction: Optional[SlashReduction] = None,
    ) -> Dict[str, Any]:
        """V0657 (a): what evaluate_dispute_outcome would do, read only (the ruling preview shows it before the click;
        evaluate_dispute_outcome acts on the same plan, so the two cannot disagree): the offense count and the
        escalation level it reaches, the volume tier and the correlation multiplier, the actions, the slash percent and
        amount, the rewards pause, whether the level suspends, and whether an administrator must approve.

        V0685 85-SR: `slash_reduction` (a dispute's attestation reduction, crud_disputes.RulingReduction) is called with
        the slash this plan made from the amount as filed: the level, the volume tier and the correlation are that
        amount's, never a reduced one's. The plan then carries the slash it returned (slash_amount, never below
        MIN_SLASH), the slash before it (slash_amount_unreduced) and its record (attestation_reduction)."""
        policy = await self._load_policy(db)

        # Step 1 — count recent offenses
        offense_count = await self._count_recent_offenses(db, defendant_did, policy)
        escalation_level = self._determine_escalation_level(offense_count, policy)

        # Step 2 — AVT volume tier override
        volume_tier = self._check_avt_volume_tier(disputed_amount, policy)

        # Step 3 — correlation multiplier
        corr_count, corr_multi = await self._calculate_correlation_multiplier(
            db, defendant_did, policy
        )

        # Step 4 — resolve action types and slash percent from policy
        level_config = policy.get("dispute_escalation", {}).get(
            "levels", DEFAULT_POLICY_JSON["dispute_escalation"]["levels"]
        ).get(str(escalation_level), {})

        action_types: List[str] = level_config.get(
            "action_types", ["slash_liquid", "warn"]
        )
        slash_percent: float = level_config.get("slash_percent", 10)
        pause_days: int = level_config.get("pause_days", 0)
        # V0682 82-S2 (D30): a level waits for an administrator unless its policy says review is not required (the flag
        # set to false: the default policy's levels 1 and 2, which execute on the ruling). A level without the flag, or
        # a level the policy does not name, executed on the ruling with no review.
        admin_required: bool = level_config.get("admin_review_required") is not False

        # Apply volume tier slash override if any
        if volume_tier:
            if "slash_percent_override" in volume_tier:
                slash_percent = volume_tier["slash_percent_override"]
            elif "slash_percent_override_multiplier" in volume_tier:
                slash_percent = slash_percent * volume_tier["slash_percent_override_multiplier"]

        # Apply correlation multiplier
        slash_percent = min(100.0, slash_percent * corr_multi)

        # Step 8 (planned) — the slash amount and the primary action
        slash_amount: Optional[Decimal] = None
        primary_action = "warn"
        if disputed_amount > 0 and slash_percent > 0:
            # §DOCSFIX D6-439: the correlation multiplier is already in slash_percent (step 4, capped at 100%); it was
            # applied here a second time, which squared a correlated slash and took it past the disputed amount
            slash_amount = max(MIN_SLASH, Decimal(str(disputed_amount)) * Decimal(str(slash_percent)) / Decimal("100"))
            if "slash_stake" in action_types:
                primary_action = "slash_stake"
            elif "slash_liquid" in action_types:
                primary_action = "slash_liquid"
        plan = {
            "offense_count_before": offense_count,
            "escalation_level": escalation_level,
            "correlation_count": corr_count,
            "correlation_multiplier": corr_multi,
            "action_types": list(action_types),
            "slash_percent": slash_percent,
            "slash_amount": slash_amount,
            "action": primary_action,
            "pause_days": pause_days,
            "suspends": escalation_level >= 4 and "suspend" in action_types,
            "admin_review_required": admin_required,
        }
        if slash_reduction is not None and slash_amount is not None:
            # V0685 85-SR: the reduction comes off the slash planned above, after the tier and the percent are chosen
            record, reduced = await slash_reduction(slash_amount)
            plan.update(slash_amount=max(MIN_SLASH, Decimal(str(reduced))), slash_amount_unreduced=slash_amount,
                        attestation_reduction=record)
        return plan

    async def evaluate_dispute_outcome(
        self,
        db: AsyncSession,
        defendant_did: str,
        dispute_id: str,
        disputed_amount: int = 0,
        *,
        slash_reduction: Optional[SlashReduction] = None,
    ) -> Optional[EnforcementAction]:
        """
        Called by crud_disputes.update_dispute_ruling() when the ruling
        goes against the defendant.

        Returns the created EnforcementAction (status may be
        'pending_approval' or 'executed'). `slash_reduction`: as plan_dispute_outcome takes it (the action's amount is
        the plan's slash after it).
        """
        plan = await self.plan_dispute_outcome(db, defendant_did, disputed_amount, slash_reduction=slash_reduction)
        escalation_level = plan["escalation_level"]
        corr_count, corr_multi = plan["correlation_count"], plan["correlation_multiplier"]
        action_types: List[str] = plan["action_types"]
        pause_days: int = plan["pause_days"]
        admin_required: bool = plan["admin_review_required"]

        # Step 5 — update agent offense tracking
        agent = await self._get_agent(db, defendant_did)
        if not agent:
            logger.warning(f"[EnforcementEngine] Agent {defendant_did} not found — skipping")
            return None

        agent.offense_count = (agent.offense_count or 0) + 1
        agent.last_offense_at = datetime.now(timezone.utc)
        agent.enforcement_level = escalation_level

        # Step 6 — rewards pause
        if pause_days > 0:
            agent.rewards_paused_until = datetime.now(timezone.utc) + timedelta(days=pause_days)

        # Step 7 — auto-suspend at level 4. V0682 82-S2 (F1): through coordinated suspension, as an administrator's
        # suspension runs (the registry flip, the mTLS revoke, the TEG account and the cross-TEG block); it flipped the
        # registry only. No administrator acted, so no actor. V0682 82-S2 (F20): recorded as the policy's, also over a
        # suspension its owner's cascade placed, so the owner's reinstatement keeps it; an agent already suspended for
        # another reason of its own, or revoked, stays as it is.
        if escalation_level >= 4 and "suspend" in action_types:
            from .coordinated_suspension import SOURCE_DEVELOPER, SOURCE_ENFORCEMENT, SOURCE_OWNER, coordinated_agent_suspend
            # V0683 83-PH: also over an owner's freeze, which the policy's suspension replaces (the owner can then no
            # longer lift it)
            held = agent.status == "suspended" and agent.suspension_source not in (SOURCE_DEVELOPER, SOURCE_OWNER)
            if "revoked" not in (agent.status, agent.enforcement_status) and not held:
                await coordinated_agent_suspend(
                    db, agent, reason=f"enforcement level {escalation_level} (dispute {dispute_id})", actor=None,
                    source=SOURCE_ENFORCEMENT)

        # Step 8 — the slash amount and the primary action (the plan's)
        slash_amount = plan["slash_amount"]
        primary_action = plan["action"]

        # Step 9 — create EnforcementAction record
        action_status = "pending_approval"
        # We always create in pending_approval; caller executes if admin_required=False

        policy_version = await self._policy_version(db)

        action = await create_enforcement_action(
            db=db,
            agent_did=defendant_did,
            action_type=primary_action,
            trigger="dispute_ruling",
            trigger_reference=str(dispute_id),
            amount=slash_amount,
            escalation_level=escalation_level,
            policy_version=policy_version,
            correlation_count=corr_count,
            correlation_multi=round(corr_multi, 4),
            status="pending_approval",
        )

        await db.commit()

        # Step 10 — if no admin review required, execute immediately
        if not admin_required:
            from . import slash_order
            try:
                action = await self.execute_enforcement_action(db, action)
            except slash_order.DecisionRunning:
                # V0683 83-FE: an administrator's decision on the new action runs now; it decides it
                logger.info("[EnforcementEngine] %s is being decided by an administrator now", action.id)

        # Emit to EventStore
        try:
            emitter = get_event_emitter()
            await emitter.emit_event(
                aggregate_id=defendant_did,
                event_type="EnforcementActionCreated",
                event_data={
                    "action_id": action.id,
                    "agent_did": defendant_did,
                    "action_type": primary_action,
                    "trigger": "dispute_ruling",
                    # V0687 87-EV: an administrator types the reference of an offense; the action's record keeps it as it is
                    "dispute_id": act_id(str(dispute_id)),
                    "escalation_level": escalation_level,
                    "amount": slash_amount,
                    "status": action.status,
                },
            )
        except Exception as e:
            logger.warning(f"[EnforcementEngine] EventStore emit failed: {e}")

        return action

    async def _wait_for_hold(self, db: AsyncSession, action: EnforcementAction, gate: Any) -> EnforcementAction:
        """V0683 83-FE: a slash of a held agent waits for a person (services/funds_hold.slash_gate). What this
        transaction wrote for the action (an approval's approver) is undone, the action stays pending_approval, and
        the caller reads why on `action.funds_hold_wait`: an administrator escalates the hold for this slash
        (slash-<action id>) and approves again, or approves again once the hold ended."""
        await db.rollback()
        await db.refresh(action)
        action.funds_hold_wait = gate.detail()
        logger.warning("[EnforcementEngine] %s %s of %s WAITS for its funds hold: %s", action.action_type, action.id,
                       action.agent_did, gate.message)
        return action

    async def _decision_stopped(self, db: AsyncSession, action: EnforcementAction, words: str) -> EnforcementAction:
        """V0683 83-FF: the decision's lock ended before the decision did (services/slash_order.one_decision), and the
        slash stopped before its next step that forfeits or moves units. What it made stays made (services/slash_steps:
        the next decision makes only the steps not yet made); what this transaction wrote since is undone, and the
        approval this decision recorded is taken back (a step's commit had saved it), so the action stays
        pending_approval for a person to decide again. The caller reads why on `action.decision_stopped`."""
        from sqlalchemy import text
        await db.rollback()
        await db.refresh(action)        # the rollback expired it: read it back before any attribute is read
        if action.status == "pending_approval" and action.approved_by is not None:
            # a step's commit saved this decision's approval (no other one is recorded on an action still pending:
            # crud_enforcement refuses a second approval)
            await db.execute(text("UPDATE enforcement_actions SET approved_by = NULL WHERE id = :i "
                                  "AND status = 'pending_approval' AND approved_by = :m"),
                             {"i": action.id, "m": action.approved_by})
            await db.commit()
            await db.refresh(action)
        action.decision_stopped = {"error": "slash_decision_stopped", "message": words,
                                   "slash_ref": f"slash-{action.id}"}
        logger.error("[EnforcementEngine] %s %s of %s STOPPED before its next step: %s", action.action_type, action.id,
                     action.agent_did, words)
        return action

    async def _decision_conflict(self, db: AsyncSession, action: EnforcementAction,
                                 now_status: Optional[str]) -> EnforcementAction:
        """V0683 83-FF: another decision ended the action while this one made its steps (its lock ended during a step):
        nothing this decision would write is written over it. What this transaction wrote since is undone, the steps it
        made stay recorded (services/slash_steps), and the administrators are told: a person reads the action and its
        steps and decides what follows. The caller reads why on `action.decision_conflict`."""
        from . import slash_steps
        ref = f"slash-{action.id}"
        await db.rollback()
        await db.refresh(action)
        steps = await slash_steps.made_for(db, ref)
        took = [] if steps is slash_steps.UNREADABLE else slash_steps.taken(steps)
        words = (f"Another decision ended this action as {now_status or 'missing'} while this one made its steps"
                 + (f" ({slash_steps.words(took)})" if took else "") + ". Nothing was written over it: a person reads "
                 "the action and its steps and decides what follows.")
        action.decision_conflict = {"error": "slash_decision_conflict", "message": words, "slash_ref": ref,
                                    "steps_made": None if steps is slash_steps.UNREADABLE else [x.view() for x in steps]}
        logger.error("[EnforcementEngine] %s %s of %s: CONFLICT at its end (now %s): %s", action.action_type, action.id,
                     action.agent_did, now_status, words)
        await tell_admins("enforcement.slash_decision_conflict", "A slash decision met another decision",
                          f"Enforcement action {action.id} on {action.agent_did}: {words}", action.agent_did)
        return action

    async def execute_enforcement_action(
        self,
        db: AsyncSession,
        action: EnforcementAction,
    ) -> EnforcementAction:
        """
        Execute a single EnforcementAction.

        For slash_liquid:   deduct from agent.liquid_balance
        For slash_stake:    call ForceUnstakeService
        For pause_rewards:  set agent.rewards_paused_until
        For suspend:        set agent.enforcement_status = 'suspended'
        For reinstate:      set agent.enforcement_status = 'active'
        For warn:           no balance change, just mark executed

        Sets action.status = 'executed', action.executed_at = now().

        V0683 83-FE: a slash runs as one decision at a time (services/slash_order.one_decision, which raises
        DecisionRunning while another approval, or the rejection, of the same action runs): its drain commits between
        its steps, which ends the row lock below.
        """
        if action.action_type in ("slash_liquid", "slash_stake") and action.amount:
            from . import slash_order
            unreviewed = action.approved_by is None     # V0683 83-FF: a ruling's own execution, no person deciding it
            action_id, agent_did = action.id, action.agent_did
            async with slash_order.one_decision(db, f"enforcement-{action.id}"):
                done = await self._execute_enforcement_action(db, action)
            stopped = getattr(done, "decision_stopped", None)
            if unreviewed and stopped:
                # V0683 83-FF: no person decided this action, so no person read its stop: the administrators are told
                # (it waits in their queue, with the steps it made)
                await tell_admins("enforcement.slash_decision_stopped", "A slash stopped and waits for a person",
                                  f"Enforcement action {action_id} on {agent_did} ran without review and stopped before "
                                  f"its end: {stopped['message']} It waits in the enforcement queue.", agent_did)
            return done
        return await self._execute_enforcement_action(db, action)

    async def _execute_enforcement_action(self, db: AsyncSession, action: EnforcementAction) -> EnforcementAction:
        # V0682 82-S2 (F12): an action runs once. Lock its row and re-read it: an action another transaction executed,
        # rejected or failed while this one waited is returned as it stands, not run again (the approval route holds the
        # same lock from its approval on; the ruling's own execution of a level without review takes it here).
        locked = (await db.execute(
            select(EnforcementAction).where(EnforcementAction.id == action.id)
            .with_for_update().execution_options(populate_existing=True)
        )).scalar_one_or_none()
        if locked is None or locked.status != "pending_approval":
            return locked if locked is not None else action
        action = locked

        agent = await self._get_agent(db, action.agent_did)
        if not agent:
            action.status = "failed"
            await db.commit()
            return action

        if action.action_type in ("slash_liquid", "slash_stake") and action.amount:
            # V0683 83-FE: a funds hold over the agent: the slash waits for a person, in every slash mode, and takes
            # nothing (not the bond, not the locks, not the units)
            from . import funds_hold
            gate = await funds_hold.slash_gate(db, action.agent_did, f"slash-{action.id}", "enforcement")
            if gate is not None and gate.waits:
                return await self._wait_for_hold(db, action, gate)

        try:
            # §REPBOND (2026-09-05) — the per-registry SLASH WATERFALL (policy
            # `slash_waterfall`: bond → stake → liquid by default) behind its own knob
            # ENFORCEMENT_SLASH_MODE: cache = the branches below, byte-identical;
            # shadow = plan + log + the branches below; enforce = the plan MOVES money
            # through the escrow rails (R21's money half) and the branches are skipped.
            _wf_handled = False
            if action.action_type in ("slash_liquid", "slash_stake") and action.amount:
                from .reputation_bond import slash_mode as _slash_mode
                _mode = _slash_mode()
                if _mode in ("shadow", "enforce"):
                    _wf_handled = await self._slash_waterfall(db, agent, action, mode=_mode)
            if _wf_handled:
                pass
            elif action.action_type == "slash_liquid" and action.amount:
                # §MONEY-R21 (2026-09-04) — THE LOG USED TO LIE, AND ONLY THE LOG
                # IS CHANGED HERE.
                #
                # This writes the REGISTRY'S CACHE and nothing else: the TEG never
                # moves, so the next balance sync from TEG truth reverts it or
                # leaves drift. It said "Slashed {deduct} liquid from {did}", which
                # reads as money taken. Nothing was taken.
                #
                # Worse, `deduct` is capped by that same stale cache, so a ruling
                # under-slashes: MEASURED by the nightly money smoke 2026-09-03
                # (F13) — frame-c paid 0.3475 of the 1 requested while the
                # defendant actually held 1.3475 on the TEG.
                #
                # ⚠ MAKING THE SLASH REAL IS A SEPARATE, HIS-WORD CHANGE. It moves
                # real money on the live fleet the moment an enforcement action
                # fires (HARD STOP 4), so it is NOT done here. Until then the rail
                # reports honestly instead of claiming a slash it did not perform.
                deduct = min(action.amount, agent.liquid_balance or 0)
                agent.liquid_balance = (agent.liquid_balance or 0) - deduct
                if ENFORCEMENT_CACHE_ONLY_SLASH is not None:
                    try:
                        ENFORCEMENT_CACHE_ONLY_SLASH.labels(kind="slash_liquid").inc()
                    except Exception:  # noqa: BLE001
                        pass
                logger.warning(
                    "[EnforcementEngine] slash_liquid %s: wrote %s to the REGISTRY CACHE "
                    "ONLY for %s (requested %s, capped by the cached balance). The TEG did "
                    "NOT move and the next balance sync will revert this — the agent has "
                    "not actually been slashed. §MONEY-R21.",
                    action.id, deduct, action.agent_did, action.amount,
                )

            elif action.action_type == "slash_stake" and action.amount:
                from .force_unstake import get_force_unstake_service, ForceUnstakeError, FundsHeldError
                from .slash_order import DecisionStopped
                svc = get_force_unstake_service()
                try:
                    await svc.force_unstake_for_slash(
                        db=db,
                        agent_did=action.agent_did,
                        required_amount=action.amount,
                        enforcement_action_id=action.id,
                        reason=f"Enforcement level {action.escalation_level} dispute slash",
                    )
                except DecisionStopped as e:
                    raise _Stopped(str(e))
                except FundsHeldError as e:
                    raise _HeldBack(e.gate)
                except ForceUnstakeError as e:
                    logger.warning(
                        f"[EnforcementEngine] Force-unstake failed, falling back to liquid: {e}"
                    )
                    # §MONEY-R21: same cache-only write as slash_liquid above.
                    deduct = min(action.amount, agent.liquid_balance or 0)
                    agent.liquid_balance = (agent.liquid_balance or 0) - deduct
                    if ENFORCEMENT_CACHE_ONLY_SLASH is not None:
                        try:
                            ENFORCEMENT_CACHE_ONLY_SLASH.labels(kind="slash_stake_fallback").inc()
                        except Exception:  # noqa: BLE001
                            pass
                    logger.warning(
                        "[EnforcementEngine] slash_stake fallback %s: wrote %s to the "
                        "REGISTRY CACHE ONLY for %s. The TEG did NOT move. §MONEY-R21.",
                        action.id, deduct, action.agent_did,
                    )

            elif action.action_type == "pause_rewards":
                pause_days = 7  # default; policy already set rewards_paused_until in evaluate
                if not agent.rewards_paused_until or \
                        agent.rewards_paused_until < datetime.now(timezone.utc):
                    agent.rewards_paused_until = (
                        datetime.now(timezone.utc) + timedelta(days=pause_days)
                    )

            elif action.action_type == "resume_rewards":
                agent.rewards_paused_until = None

            elif action.action_type == "suspend":
                # V0682 82-S2 (F1): coordinated, as every suspension; a revoked agent stays revoked
                if "revoked" not in (agent.status, agent.enforcement_status):
                    from .coordinated_suspension import SOURCE_ENFORCEMENT, coordinated_agent_suspend
                    await coordinated_agent_suspend(db, agent, reason=f"enforcement action {action.id}", actor=None,
                                                    source=SOURCE_ENFORCEMENT)

            elif action.action_type == "reinstate":
                if "revoked" not in (agent.status, agent.enforcement_status):
                    from .coordinated_suspension import coordinated_agent_reinstate
                    await coordinated_agent_reinstate(db, agent, actor=None)
                agent.rewards_paused_until = None

            # warn: no balance change

            # V0683 83-FF: the end is written only on the action this decision still decides: its row read again under
            # its lock (a slash's drain committed between its steps, which ended the lock taken above) must still be
            # pending, and the decision must still hold its lock (services/slash_order.one_decision); otherwise nothing
            # is overwritten
            now_status = (await db.execute(text("SELECT status FROM enforcement_actions WHERE id = :i FOR UPDATE"),
                                           {"i": action.id})).scalar()
            if now_status != "pending_approval":
                return await self._decision_conflict(db, action, now_status)
            from .slash_order import STOPPED_WORDS, decision_holds
            if not await decision_holds(db):
                raise _Stopped(STOPPED_WORDS)

            action.status = "executed"
            action.executed_at = datetime.now(timezone.utc)
            await db.commit()

        except _HeldBack as held:
            return await self._wait_for_hold(db, action, held.gate)
        except _Stopped as stopped:
            return await self._decision_stopped(db, action, str(stopped))
        except Exception as e:
            logger.error(f"[EnforcementEngine] Execute failed: {e}", exc_info=True)
            action.status = "failed"
            await db.commit()

        return action

    async def check_reputation_thresholds(
        self,
        db: AsyncSession,
        agent_did: str,
    ) -> List[EnforcementAction]:
        """
        Check agent's eigentrust score against policy thresholds after
        an epoch recompute. Creates enforcement actions for crossed thresholds.

        Nothing calls this in this release (see the module docstring).
        """
        policy = await self._load_policy(db)
        rep_policy = policy.get("staking_rewards", {})
        rep_floor = rep_policy.get("min_eigentrust_for_rewards", 0.0)

        gtv_result = await db.execute(
            select(GlobalTrustVector).where(GlobalTrustVector.agent_did == agent_did)
        )
        gtv = gtv_result.scalar_one_or_none()
        if not gtv:
            return []

        actions: List[EnforcementAction] = []
        policy_version = await self._policy_version(db)

        if rep_floor > 0 and gtv.global_trust < rep_floor:
            agent = await self._get_agent(db, agent_did)
            if agent:
                now = datetime.now(timezone.utc)
                if not agent.rewards_paused_until or agent.rewards_paused_until < now:
                    agent.rewards_paused_until = now + timedelta(days=7)
                    await db.commit()

                action = await create_enforcement_action(
                    db=db,
                    agent_did=agent_did,
                    action_type="pause_rewards",
                    trigger="reputation_threshold",
                    trigger_reference=f"eigentrust={gtv.global_trust:.4f}<floor={rep_floor}",
                    amount=None,
                    escalation_level=1,
                    policy_version=policy_version,
                    status="executed",
                )
                action.executed_at = datetime.now(timezone.utc)
                await db.commit()
                actions.append(action)
                logger.info(
                    f"[EnforcementEngine] Rewards paused for {agent_did}: "
                    f"eigentrust={gtv.global_trust:.4f} < floor={rep_floor}"
                )

        return actions

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _policy_version(self, db: AsyncSession) -> int:
        """The version of the policy this frame is running, as `frame_policy.load()` reports it.

        §BATCH0911 (decision 2, 2026-09-11) — this was `row.version if row else 1`, and the
        first STORED row is also version 1 (`crud_enforcement.update_policy`), so an action taken
        under the factory default and one taken under the first amendment recorded the same number.
        The factory default is version 0 everywhere else (the card, the compliance endpoints, the
        tally), and now in this audit column too. Measured before the change: 0 enforcement actions
        on EU and on ASIA, so no stored row carries the old fallback.
        """
        from .frame_policy import load as _load_frame_policy
        return (await _load_frame_policy(db)).version

    async def _load_policy(self, db: AsyncSession) -> Dict[str, Any]:
        """The frame's RESOLVED policy document (the row deep-merged onto the defaults).

        §BATCH0911 — this returned the RAW row, so a frame whose row predates a section read nothing
        for it and each rule fell to this engine's own inline literal (`levels`, `offense_window_days`,
        `correlation_penalty`, the rewards floor): the partial-row defect `frame_policy.resolve`
        exists to close, still open in the one module that acts on it. Measured before the change,
        every value this engine reads is identical raw vs resolved on EU (its row carries these
        sections) and on ASIA (no row), so the switch is inert where it runs today.
        """
        from .frame_policy import load as _load_frame_policy
        return (await _load_frame_policy(db)).doc

    async def _slash_waterfall(self, db: AsyncSession, agent: Agent, action: EnforcementAction,
                               *, mode: str) -> bool:
        """§REPBOND — drain the requested slash in the registry's configured ORDER, each
        source capped at `max_percent` of the request. shadow: compute + log the plan,
        return False so today's cache-only write still runs. enforce: forfeit from the
        bond (bookkeeping — the treasury already holds it), release the locks and move the
        slashed units to the treasury (real), and move liquid agent → treasury (real,
        fee-free, Δ=0); return True. A shortfall is logged and counted, never invented.

        V0658 (k): through services/slash_order.drain, the one path every slash takes (a peer's
        slash request and an administrator's approval of one drain the same order): what each
        step can take is read from the TEG, the lock step moves the slashed units (D6-460), and
        a cascade step, where the order lists one, drains the same developer's other agents."""
        from . import slash_order
        drained = await slash_order.drain(
            db, agent, action.amount, ref=f"slash-{action.id}", reason="enforcement_slash",
            reference_id=f"slash-{action.id}", actor="enforcement_engine",
            why=f"enforcement {action.action_type} L{action.escalation_level}", mode=mode,
            enforcement_action_id=action.id)
        if drained.waited is not None:
            # V0683 83-FE: a funds hold came in after the action's own check: nothing was taken, the action waits
            raise _HeldBack(drained.waited)
        if drained.stopped:
            # V0683 83-FF: the decision's lock ended: what it made stays made, a person decides the slash again
            raise _Stopped(drained.stopped)
        requested, shortfall, plan = drained.requested, drained.shortfall, drained.plan()
        verb = "TOOK" if mode == "enforce" else "WOULD TAKE"
        logger.log(
            logging.INFO if mode == "enforce" else logging.WARNING,
            "[EnforcementEngine] slash waterfall (%s) %s: %s %s of %s for %s — plan=%s shortfall=%s",
            mode, action.id, verb, requested - shortfall, requested, action.agent_did, plan, shortfall,
        )
        try:
            emitter = get_event_emitter()
            _wf_data = {"action_id": action.id, "agent_did": action.agent_did, "mode": mode,
                        "requested": str(requested), "absorbed": str(requested - shortfall),
                        "shortfall": str(shortfall), "plan": plan,
                        "cascade": {"on": drained.cascade_on, "refused": drained.cascade_refused,
                                    "agents_asked": drained.cascade_asked},
                        "action_type": action.action_type, "escalation_level": action.escalation_level}
            if emitter is not None and mode == "enforce":
                await emitter.emit(  # §EMITKEY: emit(), not emit_event() — only emit() takes the key
                    event_type="EnforcementSlashWaterfallApplied",
                    aggregate_id=action.agent_did,
                    data=_wf_data,
                    idempotency_key=f"slashwf-applied-{action.id}",
                )
            elif emitter is not None:
                await emitter.emit(  # §EMITKEY
                    event_type="EnforcementSlashWaterfallPlanned",
                    aggregate_id=action.agent_did,
                    data=_wf_data,
                    idempotency_key=f"slashwf-planned-{action.id}",
                )
        except Exception as e:  # noqa: BLE001
            logger.error("[EnforcementEngine] waterfall event emit failed: %s", e)
        return mode == "enforce"

    async def _get_agent(self, db: AsyncSession, agent_did: str) -> Optional[Agent]:
        result = await db.execute(select(Agent).where(Agent.did == agent_did))
        return result.scalar_one_or_none()

    async def _count_recent_offenses(
        self, db: AsyncSession, agent_did: str, policy: Dict[str, Any]
    ) -> int:
        """Count EnforcementActions with trigger=dispute_ruling within offense_window_days."""
        window_days = (
            policy.get("dispute_escalation", {}).get("offense_window_days", 90)
        )
        cutoff = datetime.now(timezone.utc) - timedelta(days=window_days)

        result = await db.execute(
            select(func.count()).select_from(EnforcementAction).where(
                and_(
                    EnforcementAction.agent_did == agent_did,
                    EnforcementAction.trigger == "dispute_ruling",
                    EnforcementAction.created_at >= cutoff,
                    EnforcementAction.status.in_(["executed", "pending_approval"]),
                )
            )
        )
        return result.scalar() or 0

    def _determine_escalation_level(
        self, offense_count: int, policy: Dict[str, Any]
    ) -> int:
        """Map offense count (AFTER incrementing) to escalation level 1-4."""
        # offense_count is the count BEFORE this offense; we add 1
        nth = offense_count + 1
        if nth >= 4:
            return 4
        return max(1, nth)

    def _check_avt_volume_tier(
        self, amount: int, policy: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        """Return volume-tier override dict if amount qualifies, else None."""
        tiers = (
            policy.get("dispute_escalation", {})
            .get("avt_volume_tiers", {})
        )
        if not tiers or amount <= 0:
            return None

        minor = tiers.get("minor", {})
        major = tiers.get("major", {})

        if minor and amount <= minor.get("max_amount", 0):
            return minor
        if major and amount >= major.get("min_amount", float("inf")):
            return major

        return None

    async def _calculate_correlation_multiplier(
        self,
        db: AsyncSession,
        agent_did: str,
        policy: Dict[str, Any],
    ) -> Tuple[int, float]:
        """
        Count concurrent offenses from OTHER agents in the same window.
        Returns (count, multiplier).  Multiplier is capped at policy value.
        """
        corr_policy = policy.get("correlation_penalty", {})
        max_multi: float = corr_policy.get("same_registry_multiplier", 2.0)
        window_hours: int = corr_policy.get("window_hours", 24)
        cutoff = datetime.now(timezone.utc) - timedelta(hours=window_hours)

        result = await db.execute(
            select(func.count()).select_from(EnforcementAction).where(
                and_(
                    EnforcementAction.agent_did != agent_did,
                    EnforcementAction.trigger == "dispute_ruling",
                    EnforcementAction.created_at >= cutoff,
                )
            )
        )
        concurrent = result.scalar() or 0

        if concurrent == 0:
            return 0, 1.0

        # Scale: 1 concurrent → 1.2×, 2 → 1.5×, 3+ → max_multi
        if concurrent == 1:
            multi = min(1.2, max_multi)
        elif concurrent == 2:
            multi = min(1.5, max_multi)
        else:
            multi = max_multi

        return concurrent, multi


# ---------------------------------------------------------------------------
# Singleton
# ---------------------------------------------------------------------------

_enforcement_engine: Optional[EnforcementEngine] = None


def get_enforcement_engine() -> EnforcementEngine:
    global _enforcement_engine
    if _enforcement_engine is None:
        _enforcement_engine = EnforcementEngine()
    return _enforcement_engine
