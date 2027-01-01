"""
from ..es_ssl_helper import get_httpx_verify
TITANIUM VAULT D2: Force-Unstake Service

Bypasses time-lock on staking positions for enforcement slashing.
When a malicious agent has all AVT locked in veToken staking, the justice
system needs teeth — this service physically breaks the time-lock, applies
a 10% penalty to treasury, and liquidates to pay the victim.

Algorithm (from Economic Engine Spec §4.7):
  1. Calculate gross amount needed: required_amount / 0.9 (no more than the TEG holds locked)
  2. Select staking positions FIFO (oldest first)
  3. For each position: break lock, apply 10% penalty, net to liquid
  4. Move the penalty and the slashed units (required_amount, or what the release covers) to the
     treasury on the TEG (V0658 (k), D6-460: before, the slash was only a write to the cached balance)
  5. Emit events to EventStore

Guards:
  - Requires enforcement_action_id (or admin authorization)
  - ALL operations within a single DB transaction
  - If any step fails, entire transaction rolls back

Pattern precedent: vetoken_calculator.py, dynamic_apy_engine.py
"""
import logging
import uuid
from decimal import Decimal
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any, Tuple

from sqlalchemy import select, and_
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Agent, Stake, StakeTransaction
from ..teg_client import get_teg_client, TEGBalanceError, TEGClientError, TEGNumberUsedError
from ..event_emitter import get_event_emitter
from .units_number import move_number

logger = logging.getLogger(__name__)

# Penalty rate applied to force-unstaked positions
FORCE_UNSTAKE_PENALTY_RATE = Decimal("0.10")  # 10%


class ForceUnstakeError(Exception):
    """Base exception for force-unstake operations."""
    pass


class InsufficientStakeError(ForceUnstakeError):
    """Agent does not have enough staked to cover the required amount."""
    pass


# §MCPTEST30 (V0550): the slash route answered 400 "An internal error occurred" for every one of these, so an admin
# who slashed a DID with no agent, or an agent with nothing staked, read a server fault. Each reason has its class
# (still a ForceUnstakeError, so the enforcement engine's catchers are unchanged) and the route says which.
class AgentNotFoundError(ForceUnstakeError):
    """No agent has this DID."""


class NoActiveStakeError(ForceUnstakeError):
    """The agent has no active staking position to unstake."""


class TegUnlockError(ForceUnstakeError):
    """The TEG did not unlock a position; the transaction was rolled back and nothing was slashed."""


class FundsHeldError(ForceUnstakeError):
    """V0683 83-FE: a funds hold covers the agent and no escalation of it lets this slash take from it (services/
    funds_hold.slash_gate): nothing was released, nothing moved. `gate` says which holds and why."""

    def __init__(self, gate: Any):
        super().__init__(getattr(gate, "message", None) or "the agent's funds are held: nothing was taken")
        self.gate = gate


_UNASKED = object()


class ForceUnstakeService:
    """
    Bypasses veToken time-lock for enforcement slashing.
    10% penalty applied to unstaked positions. All operations atomic.
    
    Only callable by:
    - EnforcementEngine (via enforcement_action_id)
    - Admin endpoint (via admin_did authorization)
    """
    
    def __init__(self):
        self.teg_client = get_teg_client()
        self.event_emitter = get_event_emitter()
    
    async def force_unstake_for_slash(
        self,
        db: AsyncSession,
        agent_did: str,
        required_amount: int,
        enforcement_action_id: Optional[str] = None,
        admin_did: Optional[str] = None,
        reason: str = "enforcement_slash",
        *,
        slash_ref: Optional[str] = None,
        slash_key: Optional[str] = None,
        treasury_reason: str = "enforcement_slash",
        reference_id: Optional[str] = None,
        hold_gate: Any = _UNASKED,
        act: Optional[Tuple[str, str]] = None,
    ) -> Dict[str, Any]:
        """
        Force-unstake staking positions and move the slashed units to the treasury.

        Process:
          1. Calculate gross needed (required / 0.9 to cover penalty), no more than the TEG holds locked
          2. Select positions FIFO (oldest first)
          3. For each position: break lock in the TEG, 10% penalty
          4. Move the penalty and the slashed units (required_amount, or what the release covers) agent -> treasury
             (V0658 (k), D6-460: before, only the penalty moved and the slash was a write to the cached balance;
             the units stayed with the agent on the TEG)
          5. Emit events

        Args:
            db: AsyncSession — caller manages the session
            agent_did: DID of the agent being slashed
            required_amount: AVT amount to slash (what the victim receives)
            enforcement_action_id: ID linking to enforcement action (from EnforcementEngine)
            admin_did: DID of admin authorizing (for admin-initiated slashes)
            reason: why, for the release's own record (its transactions' metadata) and the owner's notice. The event
                says `treasury_reason`, a code
            act: who ordered a direct release, (kind, id) as services/act_words names an actor: its reason is then kept in
                the audit log too, in the release's own transaction, and the event names that row (V0687 87-EV)
            slash_ref: the slash this release serves when it is no enforcement action (a peer's accepted slash
                request, an administrator's approval of one: services/slash_order)
            slash_key: the Idempotency-Key of the slashed units' move (the penalty's is the same with "-penalty");
                without one, an administrator's direct slash, a fresh key per call
            treasury_reason / reference_id: how the TEG labels the slashed units' move
            hold_gate: V0683 83-FE: services/funds_hold.slash_gate's answer for this slash, when the caller asked it
                (the slash order passes it with what the escalation still allows); asked here otherwise, under the
                slash it serves (slash_ref, else slash-<enforcement_action_id>; an administrator's direct slash names
                none, so it waits on any hold in enforce). Asked before any TEG call: a slash that waits releases
                nothing (FundsHeldError), and with an escalation what leaves the account (the penalty and the slashed
                units) stays within what it allows

        V0683 83-FF: a release is made once per slash step. Its record (services/slash_steps) is keyed like its moves
        (slash_key; else the step key of slash-<enforcement_action_id> or of slash_ref; an administrator's direct slash
        names none and gets a key of its own): written with the released positions, before the moves to the treasury,
        and marked done once both moved. A release asked again under a key that has one releases nothing: it answers
        what was made and asks the TEG again only for the moves not confirmed, under their own keys and bodies. The
        positions are locked while they are read, so two releases of one slash at once release once (the second waits
        for the first's record). Inside a decision (slash_order.one_decision), a decision whose lock ended releases
        nothing (slash_order.DecisionStopped).

        Returns:
            Dict with: unstaked, penalty, slashed (units moved to the treasury), remaining_stake,
                       remaining_liquid, positions_affected, deficit, penalty_moved, slash_transaction_id,
                       slash_error and slash_unknown (when the TEG did not confirm a move), teg_locked

        Raises:
            ForceUnstakeError: If agent not found or operation fails
        """
        # ── GUARD: Authorization ──────────────────────────────────────
        if not enforcement_action_id and not admin_did and not slash_ref:
            raise ForceUnstakeError(
                "Force-unlock requires an enforcement_action_id, an admin_did or the slash it serves"
            )

        if required_amount <= 0:
            raise ForceUnstakeError("required_amount must be positive")

        action_ref = enforcement_action_id or slash_ref or f"admin:{admin_did}"

        # ── V0683 83-FE: a funds hold, before any TEG call ─────────────
        asked_amount = int(required_amount)
        gate = hold_gate
        if gate is _UNASKED:
            from . import funds_hold
            bound = slash_ref or (f"slash-{enforcement_action_id}" if enforcement_action_id else None)
            gate = await funds_hold.slash_gate(db, agent_did, bound, "force_unstake")
        if gate is not None and gate.waits:
            raise FundsHeldError(gate)
        escalation_id = getattr(gate, "escalation_id", None) if gate is not None else None
        # ── V0683 83-FF: a release made before for this slash step is not made again ──
        from . import slash_steps
        from .slash_order import move_key
        if slash_key:
            key = slash_key
        elif enforcement_action_id:
            key = move_key(f"slash-{enforcement_action_id}", "stake")
        elif slash_ref:
            key = move_key(str(slash_ref), "stake")
        else:
            key = f"force-unstake-{uuid.uuid4().hex}"
        step_ref = slash_ref or (f"slash-{enforcement_action_id}" if enforcement_action_id else str(action_ref))
        await self._hold_agent(db, agent_did)
        made = await slash_steps.read(db, key, lock=True, slash_ref=step_ref, agent_did=agent_did, source="stake")
        if made is slash_steps.UNREADABLE:
            raise TegUnlockError("The record of this slash's release could not be read. Nothing was released.")
        if made is slash_steps.FOREIGN:
            raise ForceUnstakeError("This release's key names another slash's step. Nothing was released.")
        if made is not None:
            return await self._made_before(db, agent_did, made, key, asked=asked_amount, action_ref=action_ref,
                                           gate=gate, escalation_id=escalation_id)
        if escalation_id and gate.allowance is not None:
            from .slash_order import hold_lock_cap
            required_amount = min(int(required_amount), int(hold_lock_cap(gate.allowance)))
            if required_amount <= 0:
                raise FundsHeldError(gate)
        logger.info(
            f"[ForceUnstake] Starting: agent={agent_did}, "
            f"required={required_amount} AVT, ref={action_ref}"
        )

        # ── STEP 1: Load agent ────────────────────────────────────────
        # 92-UK2: held until the release is written, as the staking routes hold it: the agent's row first, then its positions
        result = await db.execute(
            select(Agent).where(Agent.did == agent_did)
            .with_for_update(key_share=True).execution_options(populate_existing=True)
        )
        agent = result.scalar_one_or_none()
        if not agent:
            raise AgentNotFoundError(f"Agent not found: {agent_did}")

        # ── STEP 2: Calculate gross amount needed ─────────────────────
        # required_amount / 0.9 = gross needed (10% penalty means 90% reaches liquid)
        gross_needed = int(Decimal(str(required_amount)) / (1 - FORCE_UNSTAKE_PENALTY_RATE))
        # The TEG is read first: a slash that cannot read it releases nothing (V0658 (k)). The bound of what it holds locked
        # is applied where it refuses (_release_position): taken here, it would make a step that runs again ask smaller
        # amounts than the first run released, and leave positions unrecorded
        try:
            _teg_liquid, teg_locked = await self.teg_client.get_balances_admin(agent_did)
        except TEGClientError as e:
            raise TegUnlockError(
                f"TEG locked balance unreadable: {e}. Nothing was released, transaction rolled back."
            )
        keep = Decimal(str(getattr(gate, "keep", 0) or 0)) if gate is not None else Decimal(0)
        if keep > 0 and Decimal(str(_teg_liquid)) < keep:
            # V0683 83-FE: other holds of stated amounts keep `keep` in the liquid balance. Releasing locks moves their
            # units through the liquid balance and out again (the penalty and the slash), so the TEG would refuse the
            # slash below `keep` after the positions were closed and the penalty taken: nothing is released
            import dataclasses
            raise FundsHeldError(dataclasses.replace(gate, waits=True, message=(
                f"The locks are not released for this slash: the funds holds {', '.join(gate.keep_ids or [])} keep "
                f"{keep} in the account's liquid balance, which holds {_teg_liquid}. Nothing was released.")))
        logger.info(
            f"[ForceUnstake] Gross needed: {gross_needed} AVT "
            f"(required={required_amount} + penalty overhead, TEG locked={teg_locked})"
        )

        # ── STEP 3: Select positions FIFO ─────────────────────────────
        # V0683 83-FF: locked while read: a second release of the same slash at the same moment waits here for the
        # first one's record, then answers what it made
        positions_result = await db.execute(
            select(Stake).where(
                and_(
                    Stake.agent_did == agent_did,
                    Stake.is_active == True
                )
            ).order_by(Stake.staked_at.asc())  # FIFO: oldest first
            .with_for_update().execution_options(populate_existing=True)
        )
        positions = list(positions_result.scalars().all())
        made = await slash_steps.read(db, key, lock=True, slash_ref=step_ref, agent_did=agent_did, source="stake")
        if made is slash_steps.UNREADABLE:
            raise TegUnlockError("The record of this slash's release could not be read. Nothing was released.")
        if made is slash_steps.FOREIGN:
            raise ForceUnstakeError("This release's key names another slash's step. Nothing was released.")
        if made is not None:
            return await self._made_before(db, agent_did, made, key, asked=asked_amount, action_ref=action_ref,
                                           gate=gate, escalation_id=escalation_id)

        if not positions:
            raise NoActiveStakeError(
                f"Agent {agent_did} has no active lock positions to unlock"
            )
        from .slash_order import DecisionStopped, STOPPED_WORDS, decision_holds
        if not await decision_holds(db):
            raise DecisionStopped(STOPPED_WORDS)

        # ── STEP 4: Process positions ─────────────────────────────────
        total_unstaked = 0
        total_penalty = 0
        total_net_to_liquid = 0
        remaining_needed = gross_needed
        positions_affected = 0
        affected_details = []

        for position in positions:
            if remaining_needed <= 0:
                break

            pos_amount = int(position.amount)
            take_amount = min(pos_amount, remaining_needed)
            if take_amount <= 0:
                continue

            # Calculate penalty and net
            penalty = int(Decimal(str(take_amount)) * FORCE_UNSTAKE_PENALTY_RATE)
            net_to_liquid = take_amount - penalty

            # TEG Layer: unlock tokens. 92-UK2: under the number of this slash step and position, so a step that runs again
            # (a crash before the commit) releases nothing more
            try:
                released = await self._release_position(agent_did, take_amount, move_number("slash-release", key, position.id))
            except TEGClientError as e:
                logger.error(
                    f"[ForceUnstake] TEG unlock failed for position {position.id}: {e}"
                )
                if total_unstaked > 0:
                    # V0683 83-FF: the TEG released the positions before this one: their release is recorded and
                    # committed now (the positions and the step's record), so neither a stop of the decision that
                    # follows (its rollback) nor the slash's next decision releases them again; the next decision
                    # moves their penalty and their slash to the treasury, as a release whose moves were not
                    # confirmed (_made_before)
                    await self._keep_partial(db, agent, key, step_ref, agent_did, total_unstaked, total_penalty,
                                             min(int(required_amount), total_net_to_liquid),
                                             {"reason": treasury_reason, "reference_id": reference_id or str(action_ref),
                                              "enforcement_ref": str(action_ref), "escalation_id": escalation_id,
                                              "partial": True})
                    raise TegUnlockError(
                        f"TEG unlock failed: {e}. The TEG released {total_unstaked} before it; that release is "
                        "recorded, and the slash's next decision moves its penalty and its slash without releasing it "
                        "again.")
                raise TegUnlockError(
                    f"TEG unlock failed: {e}. Transaction rolled back."
                )
            if released <= 0:
                break      # the TEG holds nothing locked for the agent any more
            if released != take_amount:
                take_amount = released
                penalty = int(Decimal(str(take_amount)) * FORCE_UNSTAKE_PENALTY_RATE)
                net_to_liquid = take_amount - penalty

            # Update position in DB
            if take_amount >= pos_amount:
                # Full position consumed
                position.is_active = False
                position.unstaked_at = datetime.now(timezone.utc)
            else:
                # Partial — reduce amount in-place
                position.amount = Decimal(str(pos_amount - take_amount))

            # Record transaction
            tx_id = str(uuid.uuid4())
            tx = StakeTransaction(
                id=tx_id,
                agent_id=agent.id,
                stake_id=position.id,
                transaction_type="force_unstake",
                amount=Decimal(str(take_amount)),
                status="completed",
                teg_transaction_id=None,
                transaction_metadata={
                    "enforcement_ref": action_ref,
                    "penalty": penalty,
                    "net_to_liquid": net_to_liquid,
                    "reason": reason
                }
            )
            db.add(tx)

            # Accumulate totals
            total_unstaked += take_amount
            total_penalty += penalty
            total_net_to_liquid += net_to_liquid
            remaining_needed -= take_amount
            positions_affected += 1

            affected_details.append({
                "stake_id": position.id,
                "amount_taken": take_amount,
                "penalty": penalty,
                "net_to_liquid": net_to_liquid,
                "fully_consumed": take_amount >= pos_amount
            })

            logger.info(
                f"[ForceUnstake] Position {position.id}: "
                f"took={take_amount}, penalty={penalty}, net={net_to_liquid}, "
                f"{'consumed' if take_amount >= pos_amount else 'partial'}"
            )

        if total_unstaked <= 0:
            raise NoActiveStakeError(
                f"Agent {agent_did} has no active lock positions to unlock: the TEG holds nothing locked for it"
            )

        # ── STEP 5: The released units are liquid on the TEG now ──────
        agent.staked_balance = Decimal(str(agent.staked_balance or 0)) - total_unstaked
        agent.liquid_balance = Decimal(str(agent.liquid_balance or 0)) + total_unstaked

        # Guard: staked_balance must not go negative
        if agent.staked_balance < 0:
            logger.warning(
                f"[ForceUnstake] staked_balance underflow corrected: "
                f"{agent.staked_balance} → 0"
            )
            agent.staked_balance = 0

        # ── STEP 6: Commit the released positions ─────────────────────
        # V0683 83-FF: with the release's record, before any move to the treasury (what the moves are to move, under
        # which keys and bodies, so a decision asked again asks the TEG for exactly those)
        ref_id = reference_id or str(action_ref)
        planned = min(int(required_amount), total_net_to_liquid)
        claimed = True
        if slash_steps.kept(db) and total_unstaked > 0:
            claimed = await slash_steps.claim(
                db, key, step_ref, agent_did, "stake", amount=0, planned=planned, unlocked=total_unstaked,
                penalty=total_penalty, penalty_moved=0, done=False,
                detail={"reason": treasury_reason, "reference_id": ref_id, "enforcement_ref": str(action_ref),
                        "escalation_id": escalation_id})
        named: Dict[str, str] = {}
        if act is not None:
            from . import act_words
            named["audit_id"] = act_words.keep(
                db, action="enforcement.locks_released", actor=act, target_type="agent", target_id=agent_did,
                words={"reason": reason}, severity="warning", slash_key=key, required_amount=str(asked_amount))
        await db.commit()
        if not claimed:
            # another slash's step was recorded under this key while the locks were released (a reference that meets
            # this one's): the released units stay liquid with the agent, and nothing moves under that key
            logger.error("[ForceUnstake] %s: the record under %s is another slash's step: the %s released units stay "
                         "liquid and nothing moves to the treasury", agent_did, key, total_unstaked)
        if claimed and slash_steps.kept(db) and total_unstaked > 0:
            # held through the moves: a decision asking for this release meanwhile waits for what they moved
            await self._hold_agent(db, agent_did)
            again = await slash_steps.read(db, key, lock=True, slash_ref=step_ref, agent_did=agent_did, source="stake")
            if isinstance(again, slash_steps.Step) and again.done:
                return await self._made_before(db, agent_did, again, key, asked=asked_amount, action_ref=action_ref,
                                               gate=gate, escalation_id=escalation_id)

        # ── STEP 7: Move the penalty and the slashed units to the treasury (V0658 (k), D6-460) ──
        # The same rail as every slash's other steps (services/slash_order.move_to_treasury: the TEG's
        # /admin/treasury/receive, fee-free, delta 0, under an Idempotency-Key, a lost answer asked once more).
        from .slash_order import move_to_treasury
        penalty_moved = 0
        slash_error = "" if claimed else "this release's key names another slash's step: nothing moved to the treasury"
        slash_unknown = False
        if total_penalty > 0 and claimed:
            got = await move_to_treasury(agent_did, Decimal(total_penalty), key=f"{key}-penalty",
                                         reason="force_unstake_penalty", reference_id=ref_id,
                                         escalation_id=escalation_id, slash_ref=gate.slash_ref if escalation_id else None)
            if got.ok:
                penalty_moved = total_penalty
                logger.info(f"[ForceUnstake] Penalty {total_penalty} AVT → treasury OK")
            else:
                slash_error = f"the penalty did not move ({got.error})"
                slash_unknown = got.unknown
                logger.warning(f"[ForceUnstake] Treasury penalty transfer failed: {got.error}")
        actual_slash = planned if claimed else 0
        slash_tx_id = ""
        if actual_slash > 0:
            got = await move_to_treasury(agent_did, Decimal(actual_slash), key=key,
                                         reason=treasury_reason, reference_id=ref_id,
                                         escalation_id=escalation_id, slash_ref=gate.slash_ref if escalation_id else None)
            if got.ok:
                slash_tx_id = got.tx_id
            else:
                logger.error(f"[ForceUnstake] The slashed units did not move: {got.error}")
                slash_error = "; ".join(x for x in (slash_error, f"the slashed units did not move ({got.error})") if x)
                slash_unknown = slash_unknown or got.unknown
                actual_slash = 0
        deficit = asked_amount - actual_slash

        if deficit > 0:
            logger.warning(
                f"[ForceUnstake] Deficit: {deficit} AVT of {required_amount} not slashed from the locks "
                f"(released {total_unstaked}, slashed {actual_slash})."
            )

        # The cached balance follows the TEG: what was released, less what moved to the treasury
        agent.liquid_balance = Decimal(str(agent.liquid_balance or 0)) - penalty_moved - actual_slash
        if agent.liquid_balance < 0:
            agent.liquid_balance = 0
        if claimed and slash_steps.kept(db) and total_unstaked > 0:
            await slash_steps.finish(db, key, amount=actual_slash, penalty_moved=penalty_moved,
                                     done=penalty_moved >= total_penalty and actual_slash >= planned,
                                     tx_id=slash_tx_id)
        await db.commit()

        logger.info(
            f"[ForceUnstake] Balances updated: "
            f"staked={agent.staked_balance}, liquid={agent.liquid_balance}"
        )

        # ── STEP 8: Emit events (post-commit, non-fatal) ─────────────
        try:
            await self.event_emitter.emit(
                event_type="StakeForceUnstaked",
                aggregate_id=agent_did,
                data={
                    "enforcement_ref": action_ref,
                    "required_amount": required_amount,
                    "total_unstaked": total_unstaked,
                    "total_penalty": total_penalty,
                    "penalty_moved": penalty_moved,
                    "total_net_to_liquid": total_net_to_liquid,
                    "actual_slash": actual_slash,
                    "slash_moved_to_treasury": actual_slash,
                    "slash_key": key,
                    "deficit": deficit,
                    "positions_affected": positions_affected,
                    "positions": affected_details,
                    "reason": treasury_reason,
                    **named,
                },
                # V0688 87-FU: a release an administrator makes by hand has no action or slash of its own, so its event is keyed by the
                # release (`key`); keyed by the administrator and the agent alone, a second release of the same pair sent no event
                idempotency_key=(f"force_unstake:{action_ref}:{agent_did}" if (enforcement_action_id or slash_ref)
                                 else f"force_unstake:{key}:{agent_did}")
            )
        except Exception as e:
            # Event emission failure is non-fatal — DB transaction already committed
            logger.error(f"[ForceUnstake] Event emission failed (non-fatal): {e}")

        # ── RETURN ────────────────────────────────────────────────────
        result = {
            "unstaked": total_unstaked,
            "penalty": total_penalty,
            "penalty_moved": penalty_moved,
            "slashed": actual_slash,
            "deficit": deficit,
            "remaining_stake": agent.staked_balance,
            "remaining_liquid": agent.liquid_balance,
            "positions_affected": positions_affected,
            "positions": affected_details,
            "enforcement_ref": action_ref,
            "teg_locked": str(teg_locked),
            "slash_transaction_id": slash_tx_id,
            "slash_error": slash_error,
            "slash_unknown": slash_unknown,
        }

        logger.info(f"[ForceUnstake] Complete: {result}")

        # §NOTIFV2 agent.slashed — wired HERE, at the service, not at the router: the admin route
        # (routers/enforcement_admin.py) and the AUTOMATIC path
        # (services/enforcement_engine.py) both land in this one method, so this is the choke
        # point. Fire-and-forget: losing stake is already bad news, a push must never make it worse.
        try:
            import asyncio as _aio
            from agentvault_registry.background_tasks.push_notify import notify_agent_owners
            _aio.create_task(notify_agent_owners(
                "agent.slashed", [agent_did],
                title="Agent stake slashed",
                message=(f"{agent_did[:40]} was slashed {actual_slash} "
                         f"(unstaked {total_unstaked}). Reason: {reason}"),
                amount=float(actual_slash or 0),
                # D6-781: the owner's agent list (the console has no #/agents; Pocket opens its own Agents tab)
                tags="warning", priority="high", click="/ui/#/my-agents"))
        except Exception:  # noqa: BLE001
            logger.debug("[NOTIFY] agent.slashed emit failed", exc_info=True)

        return result
    
    async def _hold_agent(self, db: AsyncSession, agent_did: str) -> None:
        """92-UK2: the agent's row, held for the rest of the transaction, as the staking routes hold it. Every path takes it
        before the step's record: the one that moves the units holds the record and writes this row afterwards."""
        await db.execute(select(Agent.id).where(Agent.did == agent_did).with_for_update(key_share=True))

    async def _release_position(self, agent_did: str, take: int, number: str) -> int:
        """92-UK2: one position's release for one slash step, under its own number. Returns what the TEG has released under
        that number: `take`; what an earlier run of this step released and did not record; or less, down to 0, where the
        TEG holds less locked than asked (V0658 (k): never more than it holds)."""
        try:
            await self.teg_client.unlock_tokens(agent_did, Decimal(str(take)), transaction_id=number)
            return take
        except TEGNumberUsedError as e:
            if e.amount is None:
                raise
            return int(e.amount)
        except TEGBalanceError:
            _liquid, locked = await self.teg_client.get_balances_admin(agent_did)
            left = min(take, int(locked))
            if left >= take:
                raise           # it holds enough by now: something else refused
            if left <= 0:
                return 0
            await self.teg_client.unlock_tokens(agent_did, Decimal(str(left)), transaction_id=number)
            return left

    async def _keep_partial(self, db: AsyncSession, agent: Any, key: str, step_ref: str, agent_did: str,
                            unlocked: int, penalty: int, planned: int, detail: Dict[str, Any]) -> None:
        """V0683 83-FF: a release the TEG made in part (an unlock failed after others): the positions it released, the
        cached balances and the step's record (not done: its moves to the treasury are still to be made) are committed
        together. A record another slash wrote under the key leaves the released units liquid with the agent."""
        from . import slash_steps
        agent.staked_balance = max(Decimal(str(agent.staked_balance or 0)) - unlocked, Decimal(0))
        agent.liquid_balance = Decimal(str(agent.liquid_balance or 0)) + unlocked
        if slash_steps.kept(db):
            claimed = await slash_steps.claim(db, key, step_ref, agent_did, "stake", amount=0, planned=planned,
                                              unlocked=unlocked, penalty=penalty, penalty_moved=0, done=False,
                                              detail=detail)
            if not claimed:
                logger.error("[ForceUnstake] %s: the record under %s is another slash's step: the %s released units "
                             "stay liquid", agent_did, key, unlocked)
        await db.commit()
        logger.error("[ForceUnstake] %s: the TEG released %s of the locks before an unlock failed: recorded under %s",
                     agent_did, unlocked, key)

    async def _made_before(self, db: AsyncSession, agent_did: str, made: Any, key: str, *, asked: int,
                           action_ref: Any, gate: Any, escalation_id: Optional[str]) -> Dict[str, Any]:
        """V0683 83-FF: the release recorded under `key` was made before (by an earlier decision of the slash, or by
        another one running at the same moment, whose moves are done once this answers). Nothing is released. The
        moves to the treasury its record does not mark confirmed are asked again, under their own keys and with the
        same bodies (the TEG answers a move it made as it did, and makes one it never ran); inside a decision whose lock
        ended, nothing is asked (DecisionStopped). Answers what the release made, as a release does, with `replayed`
        (and `asked_again` when a move was asked again)."""
        from . import slash_steps
        from .slash_order import DecisionStopped, STOPPED_WORDS, decision_holds, move_to_treasury
        penalty, planned = int(made.penalty), int(made.planned if made.planned is not None else made.amount)
        penalty_moved, slashed, tx_id = int(made.penalty_moved), int(made.amount), made.tx_id
        slash_error, slash_unknown, asked_again = "", False, False
        if not made.done:
            if not await decision_holds(db):
                raise DecisionStopped(STOPPED_WORDS)
            detail = made.detail or {}
            ref_id = str(detail.get("reference_id") or action_ref)
            esc = escalation_id or None
            via = {"escalation_id": esc, "slash_ref": gate.slash_ref if esc else None}
            if penalty_moved < penalty:
                asked_again = True
                got = await move_to_treasury(agent_did, Decimal(penalty), key=f"{key}-penalty",
                                             reason="force_unstake_penalty", reference_id=ref_id, **via)
                if got.ok:
                    penalty_moved = penalty
                else:
                    slash_error, slash_unknown = f"the penalty did not move ({got.error})", got.unknown
            if slashed < planned:
                asked_again = True
                got = await move_to_treasury(agent_did, Decimal(planned), key=key,
                                             reason=str(detail.get("reason") or "enforcement_slash"),
                                             reference_id=ref_id, **via)
                if got.ok:
                    slashed, tx_id = planned, got.tx_id
                else:
                    slash_error = "; ".join(x for x in (slash_error, f"the slashed units did not move ({got.error})")
                                            if x)
                    slash_unknown = slash_unknown or got.unknown
            now_moved = (penalty_moved - int(made.penalty_moved)) + (slashed - int(made.amount))
            if now_moved > 0:
                agent = (await db.execute(select(Agent).where(Agent.did == agent_did))).scalar_one_or_none()
                if agent is not None:
                    agent.liquid_balance = max(Decimal(str(agent.liquid_balance or 0)) - now_moved, Decimal(0))
            await slash_steps.finish(db, key, amount=slashed, penalty_moved=penalty_moved,
                                     done=penalty_moved >= penalty and slashed >= planned, tx_id=tx_id)
            await db.commit()
            logger.info("[ForceUnstake] the release under %s was made before: its moves not confirmed were asked again "
                        "(penalty %s of %s, slash %s of %s)", key, penalty_moved, penalty, slashed, planned)
        else:
            logger.info("[ForceUnstake] the release under %s was made before: nothing is released again", key)
        return {
            "unstaked": int(made.unlocked), "penalty": penalty, "penalty_moved": penalty_moved, "slashed": slashed,
            "deficit": max(int(asked) - slashed, 0), "remaining_stake": None, "remaining_liquid": None,
            "positions_affected": 0, "positions": [], "enforcement_ref": action_ref, "teg_locked": "",
            "slash_transaction_id": tx_id, "slash_error": slash_error, "slash_unknown": slash_unknown,
            "replayed": True, "asked_again": asked_again,
        }

    async def calculate_force_unstake_preview(
        self,
        db: AsyncSession,
        agent_did: str,
        required_amount: int
    ) -> Dict[str, Any]:
        """
        Dry-run preview of force-unstake. No side effects.
        Used by admin approval UI to show impact before execution.
        
        Args:
            db: AsyncSession
            agent_did: DID of the agent
            required_amount: Amount to slash
            
        Returns:
            Preview dict showing what would happen
        """
        # Load agent
        result = await db.execute(
            select(Agent).where(Agent.did == agent_did)
        )
        agent = result.scalar_one_or_none()
        if not agent:
            return {"error": f"Agent not found: {agent_did}"}
        
        # Load positions
        positions_result = await db.execute(
            select(Stake).where(
                and_(
                    Stake.agent_did == agent_did,
                    Stake.is_active == True
                )
            ).order_by(Stake.staked_at.asc())
        )
        positions = list(positions_result.scalars().all())
        
        if not positions:
            return {
                "error": "No active lock positions",
                "agent_did": agent_did,
                "current_staked": agent.staked_balance,
                "current_liquid": agent.liquid_balance,
                "required_amount": required_amount
            }
        
        # Simulate
        gross_needed = int(Decimal(str(required_amount)) / (1 - FORCE_UNSTAKE_PENALTY_RATE))
        # V0658 (k): the release is capped by what the TEG holds locked, as the slash itself is
        teg_locked = None
        try:
            _teg_liquid, teg_locked = await self.teg_client.get_balances_admin(agent_did)
            gross_needed = min(gross_needed, int(teg_locked))
        except TEGClientError as e:
            logger.warning(f"[ForceUnstake] preview: the TEG's locked balance is unreadable ({e}); positions only")
        remaining_needed = gross_needed
        
        sim_unstaked = 0
        sim_penalty = 0
        sim_net = 0
        sim_positions = []
        
        for pos in positions:
            if remaining_needed <= 0:
                break
            
            pos_amount = int(pos.amount)
            take = min(pos_amount, remaining_needed)
            penalty = int(Decimal(str(take)) * FORCE_UNSTAKE_PENALTY_RATE)
            net = take - penalty
            
            sim_unstaked += take
            sim_penalty += penalty
            sim_net += net
            remaining_needed -= take
            
            sim_positions.append({
                "stake_id": pos.id,
                "current_amount": pos_amount,
                "amount_taken": take,
                "penalty": penalty,
                "net_to_liquid": net,
                "fully_consumed": take >= pos_amount,
                "lock_period_days": pos.lock_period_days,
                "staked_at": pos.staked_at.isoformat() if pos.staked_at else None
            })
        
        # Project final balances. V0658 (k), D6-460: the slash takes the released units (the penalty on top), moved to
        # the treasury; the agent's liquid units are the slash order's own step, not this one's.
        projected_staked = agent.staked_balance - sim_unstaked
        actual_slash = min(required_amount, sim_net)
        projected_liquid_after_slash = agent.liquid_balance + sim_net - actual_slash
        deficit = required_amount - actual_slash
        
        return {
            "agent_did": agent_did,
            "required_amount": required_amount,
            "gross_needed": gross_needed,
            "current_staked": agent.staked_balance,
            "current_liquid": agent.liquid_balance,
            "total_unstaked": sim_unstaked,
            "total_penalty": sim_penalty,
            "total_net_to_liquid": sim_net,
            "actual_slash": actual_slash,
            "deficit": deficit,
            "projected_staked_balance": max(0, projected_staked),
            "projected_liquid_balance": max(0, projected_liquid_after_slash),
            "positions_affected": len(sim_positions),
            "positions": sim_positions,
            "teg_locked": str(teg_locked) if teg_locked is not None else None,
            "is_preview": True
        }


# ── Module-level singleton ──────────────────────────────────────────
_force_unstake_service: Optional[ForceUnstakeService] = None


def get_force_unstake_service() -> ForceUnstakeService:
    """Get or create the singleton ForceUnstakeService instance."""
    global _force_unstake_service
    if _force_unstake_service is None:
        _force_unstake_service = ForceUnstakeService()
    return _force_unstake_service
