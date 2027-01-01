"""
Enhanced Staking API endpoints for Operation Beta Forge.

This module implements the Economic Engine (Strike Package 1) with:
- Idempotent operations
- Atomic transactions
- Governance integration hooks
- Comprehensive error handling
- Real-time TEG Layer integration
"""
from typing import Annotated, Optional, Dict, Any, List
from fastapi import APIRouter, Depends, HTTPException, status, Header, BackgroundTasks, Query, Response, Security
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_, func
from decimal import Decimal
from datetime import datetime, timedelta, timezone
import uuid
import logging

from ..database import get_db
from ..core.network_profile import money_knob  # §MONEY-M2: the profile owns this amount
from ..core.staking_gate import (  # §BAFIN
    require_staking_enabled, require_staking_rewards_enabled, staking_rewards_enabled, disabled_tiers_payload,
    staking_enabled,
)
from ..models import (
    Agent,
    Developer,
    Stake,
    StakeTransaction,
    StakingReward,
    StakingApyTier
)

from ..schemas_enhanced import (
    StakeRequest,
    UnstakeRequest,
    StakeTransactionRead,
    StakeBalanceResponse,
    StakingStatusResponse
)
from .utils import get_current_agent
from agentvault_registry.security import require_agent_permission  # IRONKEY
from agentvault_registry.core.frame_currency import frame_currency
from ..teg_client import get_teg_client, TEGBalanceError, TEGClientError, TEGNumberUsedError
from ..services.units_number import move_number
from ..event_emitter import get_event_emitter, said as _emit_said
# from ..crud import crud_governance  # For voting power calculations - TODO: Implement

logger = logging.getLogger(__name__)

# OWL20-PREP: Event Store integration for bank-grade ledger
event_emitter = get_event_emitter()

router = APIRouter()


def get_agent_staked_balance(agent) -> Decimal:
    """Get staked balance from agent, with fallback for missing attribute."""
    return Decimal(str(getattr(agent, 'staked_balance', 0)))


async def _hold_agent(db: AsyncSession, agent) -> None:
    """92-UK2: the agent's row, held until this transaction ends and read as it is now: two releases of one agent take
    turns, so the second one reads what the first one left. A slash takes the same hold (services/force_unstake)."""
    await db.execute(select(Agent).where(Agent.id == agent.id).with_for_update(key_share=True)
                     .execution_options(populate_existing=True))


async def _recorded_lock(db: AsyncSession, teg_client, agent, number: str) -> Optional["StakeTransactionRead"]:
    """92-UK2: the answer of the lock recorded here under `number`, or None when it is not recorded (yet)."""
    if (await db.execute(select(Stake).where(Stake.id == number))).scalar_one_or_none() is None:
        return None
    made = (await db.execute(select(StakeTransaction).where(and_(
        StakeTransaction.stake_id == number, StakeTransaction.transaction_type == "stake")))).scalar_one()
    return StakeTransactionRead(
        transaction_id=made.id, stake_id=number, agent_did=agent.did, amount=str(made.amount),
        transaction_type="stake", timestamp=made.timestamp.isoformat(), status="completed",
        new_staked_balance=str(get_agent_staked_balance(agent)),
        new_liquid_balance=str(await teg_client.get_balance(agent.did)))


async def dispatch_position_updated(agent_did: str, remainders, transaction_id) -> int:
    """D6-763: tell the holder of each position that continues after a partial release (webhook staking.position_updated).
    Returns how many events it sent. A failure to deliver is the dispatcher's own (it logs and counts); this never raises."""
    if not remainders:
        return 0
    from agentvault_registry.background_tasks.reactor_helpers import dispatch_webhook_for_agents
    sent = 0
    for pos in remainders:
        try:
            await dispatch_webhook_for_agents(
                "staking.position_updated",
                {"agent_did": agent_did, "position_id": pos.id, "amount": str(pos.amount),
                 "lock_period_days": pos.lock_period_days, "transaction_id": transaction_id},
                [agent_did], source_label="staking.unstake")
            sent += 1
        except Exception as exc:  # noqa: BLE001 - a webhook must never fail the release that already committed
            logger.warning("position_updated webhook for %s not sent: %r", getattr(pos, "id", "?"), exc)
    return sent


@router.post("/stake", summary="Lock units in a position", response_model=StakeTransactionRead, dependencies=[Depends(require_staking_enabled)])  # §BAFIN
async def stake_tokens(
    stake_request: StakeRequest,
    background_tasks: BackgroundTasks,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_agent: Annotated[Agent, Security(require_agent_permission("staking.manage"))],
    idempotency_key: Annotated[Optional[str], Header()] = None,
    http_response: Response = None,
) -> StakeTransactionRead:
    """
    Lock units in a position (an amount and a lock period in days) for the calling agent.

    Locking is a switch per registry (`STAKING_ENABLED`): where it is off, as on the public network, this answers
    403 and nothing is locked. Where a registry counts votes by locked units, the position carries voting weight. A
    payout on locked units is a separate switch (`STAKING_REWARDS_ENABLED`): discretionary, paid in platform units,
    off on the public network; with it off the position carries no rate.

    The amount must be at least the registry's minimum (`STAKING_MIN_STAKE_AMOUNT`, 10 by default) and at most the
    agent's liquid balance (400 otherwise); 503 when the TEG cannot be reached. With an `Idempotency-Key` header the
    request locks once: a repeat answers the first result (24 hours), and a repeat after an answer that was lost
    writes the missing position without locking again. A key whose lock was not recorded yet answers 409 to another
    amount. Needs an agent token with the `staking.manage` permission.
    """
    from ..services.idempotency.cache import agent_caller, run_once

    # 92-UK2: the TEG keeps this number on the lock's row, so asking it again under one key locks nothing more. The attempt
    # is therefore never marked as sent: a repeat after an answer that was lost runs, and writes the missing position
    number = move_number("lock", current_agent.did, idempotency_key) if idempotency_key else None

    async def _act(_attempt):
        # Validate stake amount
        if stake_request.amount <= Decimal("0"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Lock amount must be positive"
            )
    
        # Check minimum stake requirement
        MIN_STAKE_AMOUNT = money_knob("STAKING_MIN_STAKE_AMOUNT", "10.0")
        if stake_request.amount < MIN_STAKE_AMOUNT:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Minimum lock amount is {MIN_STAKE_AMOUNT} {frame_currency()}"
            )
    
        # Begin atomic transaction
        try:
            # Get current TEG balance
            teg_client = get_teg_client()
            current_balance = await teg_client.get_balance(current_agent.did)
        
            # 92-UK2: with a key the TEG is asked even so: it may answer from the lock this key has made already
            if current_balance < stake_request.amount and not number:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Insufficient balance. Available: {current_balance} {frame_currency()}, Requested: {stake_request.amount} {frame_currency()}"
                )
        
            # Compute dynamic APY for this lock period. §BAFIN (2026-10-01): a position opened while staking rewards are
            # switched off carries no rate (it is a lock for governance weight, nothing more), so none is stored.
            # §DOCSFIX review (CB-124): computed BEFORE the TEG locks anything. It reads the policy document, the
            # registry's locked total and the TEG treasury, none of which this lock changes, and a read that fails after the
            # lock left locked units on the TEG with no position here to unstake them from.
            if staking_rewards_enabled():
                from ..services.dynamic_apy_engine import policy_apy_engine   # §DOCSFIX CB-124: the rate the policy pays
                apy_engine = await policy_apy_engine(db)
                dynamic_apy = await apy_engine.calculate_current_apy(
                    db, stake_request.lock_period
                )
            else:
                dynamic_apy = 0.0

            # Lock tokens in TEG Layer
            stake_result = await teg_client.stake_tokens(
                agent_id=current_agent.did,
                amount=stake_request.amount,
                **({"transaction_id": number} if number else {}),
            )
            await _hold_agent(db, current_agent)
            if number:
                recorded = await _recorded_lock(db, teg_client, current_agent, number)
                if recorded is not None:
                    await db.rollback()
                    return recorded
        
            # Create stake record in Registry
            # P3/D2: Compute lock_expiry_at and ve_power_snapshot
            stake_time = datetime.now(timezone.utc)
            lock_expiry = stake_time + timedelta(days=stake_request.lock_period) if stake_request.lock_period > 0 else None
        
            from ..services.vetoken_calculator import vetoken_calculator
            ve_snapshot = vetoken_calculator.calculate_position_power(
                amount=stake_request.amount,
                lock_period_days=stake_request.lock_period,
                staked_at=stake_time,
                now=stake_time
            )
        
            stake = Stake(
                id=number or str(uuid.uuid4()),
                agent_id=current_agent.id,
                agent_did=current_agent.did,
                amount=stake_request.amount,
                staked_at=stake_time,
                is_active=True,
                teg_stake_id=stake_result.get("stake_id"),
                lock_period_days=stake_request.lock_period,
                apy_rate=Decimal(str(dynamic_apy)),
                lock_expiry_at=lock_expiry,
                ve_power_snapshot=ve_snapshot
            )
            db.add(stake)
        
            # Create transaction record
            transaction = StakeTransaction(
                id=str(uuid.uuid4()),
                agent_id=current_agent.id,
                stake_id=stake.id,
                transaction_type="stake",
                amount=stake_request.amount,
                timestamp=datetime.now(timezone.utc),
                teg_transaction_id=stake_result.get("transaction_id")
            )
            db.add(transaction)
        
            # Update agent's staked balance
            current_staked = get_agent_staked_balance(current_agent)
            new_staked_balance = current_staked + stake_request.amount
        
            if hasattr(current_agent, 'staked_balance'):
                current_agent.staked_balance = new_staked_balance
            # Also update liquid_balance cache so DB stays in sync with ES/TEG
            if hasattr(current_agent, 'liquid_balance'):
                current_agent.liquid_balance = max(Decimal("0"), Decimal(str(current_agent.liquid_balance)) - stake_request.amount)

            # Commit database changes
            await db.commit()
            await db.refresh(stake)
            await db.refresh(transaction)
        
            # Prepare response
            response_data = {
                "transaction_id": transaction.id,
                "stake_id": stake.id,
                "agent_did": current_agent.did,
                "amount": str(stake_request.amount),
                "transaction_type": "stake",
                "timestamp": transaction.timestamp.isoformat(),
                "status": "completed",
                "new_staked_balance": str(new_staked_balance),
                "new_liquid_balance": str(stake_result.get("new_available_balance", current_balance - stake_request.amount))
            }
        
            # OWL20-PREP: Emit TokensStaked to Event Store (async)
            background_tasks.add_task(
                emit_staking_event,
                event_type="stake.completed",
                agent_did=current_agent.did,
                amount=stake_request.amount,
                # §PlanB-① (2026-06-01): emit the TEG transaction id (what getMyTegTransactions
                # returns — the lock movement), NOT the local StakeTransaction.id, so
                # getTegTransactionDetail resolves the id the user actually sees.
                transaction_id=(transaction.teg_transaction_id or transaction.id),
                stake_id=stake.id,
                # §MEMBERSHIP (agentvault2-15's finding): every TokensStaked said 7 days, the helper's default.
                lock_period_days=stake.lock_period_days,
            )
        
            logger.info(f"Stake completed: {transaction.id} for agent {current_agent.did}")
            # A1 (2026-07-24): staking.position_created was subscribable but never fired.
            import asyncio as _aio
            from agentvault_registry.background_tasks.reactor_helpers import dispatch_webhook_for_agents
            _aio.create_task(dispatch_webhook_for_agents(
                "staking.position_created",
                {"agent_did": current_agent.did, "amount": str(stake_request.amount),
                 "stake_id": stake.id, "transaction_id": transaction.teg_transaction_id or transaction.id},
                [current_agent.did], source_label="staking.stake"))
            return StakeTransactionRead(**response_data)
        
        except TEGNumberUsedError as e:
            await db.rollback()
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=(
                f"A lock of {e.amount} {frame_currency()} went through under this Idempotency-Key and is not recorded here yet: "
                f"ask again with that amount to record it. Nothing was locked now." if e.amount is not None else
                "This Idempotency-Key stands for another move. Nothing was locked."))
        except TEGBalanceError:
            await db.rollback()
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=(
                f"Insufficient balance. Requested: {stake_request.amount} {frame_currency()}. Nothing was locked."))
        except TEGClientError as e:
            logger.error(f"TEG communication error during staking: {str(e)}")
            await db.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="TEG Layer temporarily unavailable. Please try again."
            )
        except HTTPException:
            # §DOCSTRIAGE D1: the route's own refusal (400 "Insufficient balance...") is the answer, as in unstake below;
            # the catch-all turned it into a 500 "Failed to process the lock request".
            await db.rollback()
            raise
        except Exception as e:
            logger.exception(f"Unexpected error during staking: {str(e)}")
            await db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to process the lock request"
            )

    return await run_once("staking.stake", idempotency_key, stake_request.model_dump(mode="json"),
                          principal=agent_caller(current_agent.did), response=http_response, run=_act)


def _positions_for_unstake(active_stakes, position_id, amount, now):
    """§FESUITE: the positions an unstake may touch.

    The console lists positions and offers Unstake on each, while this endpoint took only an amount and released it from
    the unlocked positions oldest first: a person who pressed Unstake on a locked position saw "Unstaked." while a
    different position was released. Without position_id the original contract stands (every existing caller). With
    it, only that position: a locked one is refused with its unlock date, an amount above it is refused, and an id that
    is not an active position of this agent is a 404. Nothing is touched on any refusal.
    """
    if not position_id:
        return list(active_stakes)
    chosen = [s for s in active_stakes if str(s.id) == str(position_id)]
    if not chosen:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No active lock position with that id for this agent. Nothing was unlocked.",
        )
    pos = chosen[0]
    lock_days = getattr(pos, "lock_period_days", 0) or 0
    if lock_days > 0:
        unlock_at = pos.staked_at + timedelta(days=lock_days)
        if now < unlock_at:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    f"This position is locked until {unlock_at.date().isoformat()} ({lock_days}-day lock). "
                    "Nothing was unlocked."
                ),
            )
    if amount > pos.amount:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"This position holds {pos.amount} {frame_currency()}; {amount} {frame_currency()} was asked. "
                "Nothing was unlocked."
            ),
        )
    return [pos]


@router.post("/unstake", summary="Release locked units", response_model=StakeTransactionRead)
async def unstake_tokens(
    unstake_request: UnstakeRequest,
    background_tasks: BackgroundTasks,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_agent: Annotated[Agent, Security(require_agent_permission("staking.manage"))],
    idempotency_key: Annotated[Optional[str], Header()] = None,
    http_response: Response = None,
) -> StakeTransactionRead:
    """
    Release locked units of the calling agent back to its liquid balance.

    Without `position_id`, the amount is taken from the agent's positions whose lock has ended, oldest first, and
    may span several positions (a partly released position keeps the rest locked); 403 when the unlocked positions
    hold less than the amount. With `position_id`, only that position is touched: a position still locked is refused
    (403, with its unlock date), an amount above the position is refused (400), and an id that is not an active
    position of this agent answers 404. Nothing is released on any refusal.

    This works where locking is switched off, so locked units are never stuck. A position is released once: a repeat
    after an answer that was lost records that release and releases nothing more (and answers 409 when it asks another
    amount of that position). With an `Idempotency-Key` header a repeat answers the first result for 24 hours. Needs
    an agent token with the `staking.manage` permission.
    """
    from ..services.idempotency.cache import agent_caller, run_once

    # 92-UK2: every release carries the number of its position, so asking again releases nothing more: never marked as
    # sent, a repeat after an answer that was lost runs and records the release
    async def _act(_attempt):
        # Validate unstake amount
        if unstake_request.amount <= Decimal("0"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Unlock amount must be positive"
            )
    
        # Check current staked balance
        await _hold_agent(db, current_agent)     # 92-UK2: held until the release is written
        current_staked = get_agent_staked_balance(current_agent)
        if current_staked < unstake_request.amount:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Insufficient locked balance. Locked: {current_staked} {frame_currency()}, Requested: {unstake_request.amount} {frame_currency()}"
            )
    
        try:
            # Get active stakes for partial unstaking
            result = await db.execute(
                select(Stake).where(
                    and_(
                        Stake.agent_id == current_agent.id,
                        Stake.is_active == True
                    )
                ).order_by(Stake.staked_at.asc())  # FIFO unstaking
            )
            active_stakes = result.scalars().all()
        
            if not active_stakes:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="No active locks found"
                )
        
            # Pre-validate: check which positions are unlocked and available (dry run)
            now = datetime.now(timezone.utc)
            # §FESUITE: one named position, or the original oldest-first walk (refusals touch nothing)
            active_stakes = _positions_for_unstake(active_stakes, unstake_request.position_id, unstake_request.amount, now)
            available_unlocked = Decimal("0")
            for stake in active_stakes:
                lock_days = getattr(stake, 'lock_period_days', 0) or 0
                if lock_days > 0:
                    unlock_at = stake.staked_at + timedelta(days=lock_days)
                    if now < unlock_at:
                        continue  # Still locked, skip
                available_unlocked += stake.amount
        
            if available_unlocked < unstake_request.amount:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Insufficient unlocked balance. Available: {available_unlocked} {frame_currency()}, Requested: {unstake_request.amount} {frame_currency()}. Some positions are still locked."
                )
        
            # Unlock tokens in the TEG (safe: validated above). 92-UK2: position by position, each under the number of its
            # position, so one position is released once, and a repeat after a lost answer is answered from the TEG's rows
            takes, wanted = [], unstake_request.amount
            for stake in active_stakes:
                if wanted <= 0:
                    break
                lock_days = getattr(stake, 'lock_period_days', 0) or 0
                if lock_days > 0 and now < stake.staked_at + timedelta(days=lock_days):
                    continue
                takes.append((stake, min(stake.amount, wanted)))
                wanted -= takes[-1][1]
            teg_client = get_teg_client()
            releases = []
            for stake, take in takes:
                try:
                    made = await teg_client.unstake_tokens(
                        agent_id=current_agent.did, amount=take,
                        transaction_id=move_number("release", current_agent.did, stake.id))
                except TEGNumberUsedError as e:
                    raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=(
                        f"A release of {e.amount} {frame_currency()} from position {stake.id} went through and is not recorded "
                        f"here yet: ask to unlock {e.amount} {frame_currency()} from that position to record it. Nothing was "
                        f"unlocked now." if e.amount is not None else
                        f"Position {stake.id} has a release that stands for another move. Nothing was unlocked."))
                except TEGBalanceError:
                    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=(
                        f"The TEG holds less locked than asked. Nothing was recorded here for position {stake.id}."))
                releases.append((stake, take, made.get("transaction_id")))
        
            # Process unstaking (FIFO) — lock_period_days controls cooldown per position
            remaining_to_unstake = unstake_request.amount
            unstaked_stakes = []
            remainder_stakes = []   # D6-763: positions that go on after a partial release (their holder is told: position_updated)
        
            for stake, _take, _teg_tx in releases:
                if stake.amount <= remaining_to_unstake:
                    # Fully unstake this stake
                    stake.is_active = False
                    stake.unstaked_at = now
                    remaining_to_unstake -= stake.amount
                    unstaked_stakes.append(stake)
                else:
                    # Partially unstake
                    unstake_amount = remaining_to_unstake
                    # §V0048 F6 fix: `remaining_amount` was referenced below but NEVER defined
                    # → NameError → 500 on EVERY partial unstake (any unstake that splits a
                    # larger FIFO position), AFTER the TEG unlock had already committed → the
                    # registry stake was rolled back while TEG/ES decremented → staked drift.
                    # It is the staked amount left in this position after the partial removal.
                    remaining_amount = stake.amount - unstake_amount

                    # Create new stake for remaining amount
                    # P3/D2: Preserve lock_expiry_at, recalculate ve_power for reduced amount
                    # (ve scales linearly with the remaining principal: V_new = V * remaining/original).
                    new_stake = Stake(
                        id=str(uuid.uuid4()),
                        agent_id=current_agent.id,
                        agent_did=current_agent.did,
                        amount=remaining_amount,
                        staked_at=stake.staked_at,
                        is_active=True,
                        teg_stake_id=stake.teg_stake_id,
                        lock_period_days=stake.lock_period_days,
                        apy_rate=stake.apy_rate,
                        lock_expiry_at=getattr(stake, 'lock_expiry_at', None),
                        ve_power_snapshot=float(remaining_amount) * (getattr(stake, 've_power_snapshot', 0.0) / max(float(stake.amount), 1.0))
                    )
                    db.add(new_stake)
                    remainder_stakes.append(new_stake)
                
                    # Update original stake
                    stake.amount = unstake_amount
                    stake.is_active = False
                    stake.unstaked_at = now
                    unstaked_stakes.append(stake)
                
                    remaining_to_unstake = Decimal("0")
        
            # One record per position released, each naming the TEG's row of its release
            transactions = [StakeTransaction(
                id=str(uuid.uuid4()),
                agent_id=current_agent.id,
                stake_id=stake.id,
                transaction_type="unstake",
                amount=take,
                timestamp=datetime.now(timezone.utc),
                teg_transaction_id=teg_tx
            ) for stake, take, teg_tx in releases]
            db.add_all(transactions)
            transaction = transactions[0]
        
            # Update agent's staked balance
            new_staked_balance = get_agent_staked_balance(current_agent) - unstake_request.amount
            if hasattr(current_agent, 'staked_balance'):
                current_agent.staked_balance = new_staked_balance
            # Also update liquid_balance cache so DB stays in sync with ES/TEG
            if hasattr(current_agent, 'liquid_balance'):
                current_agent.liquid_balance = Decimal(str(current_agent.liquid_balance)) + unstake_request.amount

            # Commit changes
            await db.commit()
            await db.refresh(transaction)

            # Get new liquid balance from TEG
            new_liquid_balance = await teg_client.get_balance(current_agent.did)
        
            # Prepare response
            response_data = {
                "transaction_id": transaction.id,
                "stake_id": transaction.stake_id,
                "agent_did": current_agent.did,
                "amount": str(unstake_request.amount),
                "transaction_type": "unstake",
                "timestamp": transaction.timestamp.isoformat(),
                "status": "completed",
                "new_staked_balance": str(new_staked_balance),
                "new_liquid_balance": str(new_liquid_balance)
            }
        
            # OWL20-PREP: Emit TokensUnstaked to Event Store (async), one per release the TEG made
            for released in transactions:
                background_tasks.add_task(
                    emit_staking_event,
                    event_type="unstake.completed",
                    agent_did=current_agent.did,
                    amount=released.amount,
                    # §PlanB-① (2026-06-01): emit the TEG transaction id (what getMyTegTransactions shows), not the local row id.
                    transaction_id=(released.teg_transaction_id or released.id),
                    stake_id=released.stake_id
                )
        
            logger.info(f"Unstake completed: {transaction.id} for agent {current_agent.did}")
            # A1 (2026-07-24): staking.position_closed was subscribable but never fired.
            import asyncio as _aio
            from agentvault_registry.background_tasks.reactor_helpers import dispatch_webhook_for_agents
            _aio.create_task(dispatch_webhook_for_agents(
                "staking.position_closed",
                {"agent_did": current_agent.did, "amount": str(unstake_request.amount),
                 "transaction_id": transaction.teg_transaction_id or transaction.id},
                [current_agent.did], source_label="staking.unstake"))
            # D6-763 (V0663): a position released in part goes on as a smaller one: that is what staking.position_updated says
            # (it was subscribable and documented "accepted but never sent"). One event per remainder, after the commit.
            _aio.create_task(dispatch_position_updated(
                current_agent.did, remainder_stakes, transaction.teg_transaction_id or transaction.id))
            return StakeTransactionRead(**response_data)
        
        except HTTPException:
            await db.rollback()
            raise
        except Exception as e:
            logger.exception(f"Unexpected error during unstaking: {str(e)}")
            await db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to process the unlock request"
            )

    return await run_once("staking.unstake", idempotency_key, unstake_request.model_dump(mode="json"),
                          principal=agent_caller(current_agent.did), response=http_response, run=_act)


@router.get("/balance", response_model=StakeBalanceResponse, summary="Get the locked balance")
async def get_stake_balance(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_agent: Annotated[Agent, Security(get_current_agent)]
) -> StakeBalanceResponse:
    """
    The calling agent's balance in the frame's units: liquid (from the TEG), locked and total, with the number of
    active locks and any pending payout on locked units.

    `voting_power` is computed from locked units only; where the registry counts votes by membership, as on the
    public network, read GET /api/v1/governance/voting-power instead. When the TEG cannot be reached, the answer
    carries a `warning` and a liquid balance of 0.
    """
    try:
        # Get liquid balance from TEG Layer
        teg_client = get_teg_client()
        liquid_balance = await teg_client.get_balance(current_agent.did)
        
        # Get staking rewards (if any)
        try:
            rewards_info = await teg_client.get_pending_rewards(current_agent.did)
            pending_rewards = rewards_info.get("pending_rewards", Decimal("0"))
        except Exception:
            pending_rewards = Decimal("0")
        
        # Get staked balance safely
        staked_balance = get_agent_staked_balance(current_agent)
        
        # Calculate voting power based on stake
        voting_power = calculate_voting_power(staked_balance)
        
        # Get active stakes count
        result = await db.execute(
            select(Stake).where(
                and_(
                    Stake.agent_id == current_agent.id,
                    Stake.is_active == True
                )
            )
        )
        active_stakes = result.scalars().all()
        
        return StakeBalanceResponse(
            agent_did=current_agent.did,
            liquid_balance=liquid_balance,
            staked_balance=staked_balance,
            total_balance=liquid_balance + staked_balance,
            pending_rewards=pending_rewards,
            voting_power=voting_power,
            active_stakes_count=len(active_stakes),
            last_updated=datetime.now(timezone.utc)
        )
        
    except TEGClientError as e:
        logger.error(f"Failed to get TEG balance: {str(e)}")
        # Return cached data if TEG is unavailable
        return StakeBalanceResponse(
            agent_did=current_agent.did,
            liquid_balance=Decimal("0"),  # Unknown
            staked_balance=staked_balance,
            total_balance=staked_balance,  # Minimum known
            pending_rewards=Decimal("0"),
            voting_power=calculate_voting_power(staked_balance),
            active_stakes_count=0,
            last_updated=datetime.now(timezone.utc),
            warning="TEG Layer temporarily unavailable. Showing cached data."
        )


@router.get("/status", response_model=StakingStatusResponse, summary="Get the lock status")
async def get_staking_status(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_agent: Annotated[Agent, Security(get_current_agent)]
) -> StakingStatusResponse:
    """
    Get the detailed lock status for debugging and monitoring.
    
    This endpoint provides comprehensive information about:
    - System integration status
    - Agent's balance across systems
    - Active locks and their details
    - Lock parameters and limits
    - Recent lock activity
    
    Returns:
        StakingStatusResponse: Detailed system and agent status
    """
    teg_client = get_teg_client()
    
    # Get active stakes
    result = await db.execute(
        select(Stake).where(
            and_(
                Stake.agent_id == current_agent.id,
                Stake.is_active == True
            )
        ).order_by(Stake.staked_at.desc())
    )
    active_stakes = result.scalars().all()
    
    # Get recent transactions
    tx_result = await db.execute(
        select(StakeTransaction).where(
            StakeTransaction.agent_id == current_agent.id
        ).order_by(StakeTransaction.timestamp.desc()).limit(10)
    )
    recent_transactions = tx_result.scalars().all()
    
    # Check TEG connection
    teg_status = {
        "connected": False,
        "balance": None,
        "error": None
    }
    
    try:
        teg_balance = await teg_client.get_balance(current_agent.did)
        teg_status["connected"] = True
        teg_status["balance"] = str(teg_balance)
    except Exception as e:
        teg_status["error"] = str(e)
    
    # Get staked balance safely
    staked_balance = get_agent_staked_balance(current_agent)
    
    # Calculate statistics
    total_staked = sum(stake.amount for stake in active_stakes)
    oldest_stake = min((stake.staked_at for stake in active_stakes), default=None)
    
    return StakingStatusResponse(
        # §MEMBERSHIP (2026-10-02, agentvault2-15's finding): these were literals (staking always on, a 10.0
        # minimum, a 7-day cooldown nothing enforces, daily rewards). They now say what this registry does:
        # the switches, the minimum knob, and no cooldown beyond each position's own lock period.
        system_status={
            "integration_active": True,
            "teg_connection": teg_status,
            "staking_enabled": staking_enabled(),
            "staking_rewards_enabled": staking_rewards_enabled(),
            "min_stake_amount": str(money_knob("STAKING_MIN_STAKE_AMOUNT", "10.0")),
            "unstake_cooldown_days": None,
            "lock_period_enforced_per_position": True,
            "reward_distribution_frequency": "daily" if staking_rewards_enabled() else None
        },
        agent_status={
            "agent_did": current_agent.did,
            "registry_staked_balance": str(staked_balance),
            "teg_liquid_balance": teg_status["balance"],
            "active_stakes_count": len(active_stakes),
            "total_staked": str(total_staked),
            "oldest_stake_date": oldest_stake.isoformat() if oldest_stake else None,
            "voting_power": str(calculate_voting_power(staked_balance))
        },
        recent_activity={
            "transactions": [
                {
                    "id": tx.id,
                    "type": tx.transaction_type,
                    "amount": str(tx.amount),
                    "timestamp": tx.timestamp.isoformat()
                }
                for tx in recent_transactions
            ]
        },
        active_stakes_detail=[
            {
                "stake_id": stake.id,
                "amount": str(stake.amount),
                "staked_at": stake.staked_at.isoformat(),
                "days_staked": (datetime.now(timezone.utc) - stake.staked_at).days,
                "can_unstake": (datetime.now(timezone.utc) - stake.staked_at).days >= (getattr(stake, 'lock_period_days', 0) or 0)
            }
            for stake in active_stakes
        ]
    )


# Background task functions — OWL20-PREP: Real Event Store emission
async def emit_staking_event(event_type: str, agent_did: str, amount: Decimal, transaction_id: str, **kwargs):
    """Emit staking event to Event Store for immutable ledger."""
    try:
        if event_type == "stake.completed":
            success = await event_emitter.emit_tokens_staked(
                agent_did=agent_did,
                amount=str(amount),
                pool_id=kwargs.get("stake_id", transaction_id),
                lock_period_days=kwargs.get("lock_period_days", 7),
                expected_apy=kwargs.get("expected_apy"),
                transaction_id=transaction_id,  # §PlanB-① carry tx id → detail resolves
            )
        elif event_type == "unstake.completed":
            success = await event_emitter.emit_tokens_unstaked(
                agent_did=agent_did,
                amount=str(amount),
                pool_id=kwargs.get("stake_id", transaction_id),
                rewards_earned=kwargs.get("rewards_earned"),
                transaction_id=transaction_id,  # §PlanB-① carry tx id → detail resolves
            )
        elif event_type == "claim_reward.completed":
            success = await event_emitter.emit_tokens_issued(
                agent_did=agent_did,
                amount=str(amount),
                transaction_id=transaction_id,
                issued_by="staking_rewards",
                reason="reward_claim"
            )
        else:
            success = await event_emitter.emit(
                event_type=event_type,
                aggregate_id=agent_did,
                data={"amount": str(amount), "transaction_id": transaction_id}
            )
        
        if success:
            logger.info(f"✅ Event Store: {_emit_said(success, event_type)} for {agent_did}, amount={amount}")
        else:
            logger.error(f"❌ Event Store: Failed to emit {event_type} for {agent_did}")
    except Exception as e:
        logger.error(f"❌ Event Store emission error ({event_type}): {str(e)}")


async def update_voting_power(agent_id: str, new_stake_amount: Decimal):
    """Legacy no-op. Governance now uses VeTokenCalculator for time-weighted power."""
    pass


def calculate_voting_power(staked_amount: Decimal) -> Decimal:
    """
    LEGACY: Calculate voting power based on staked amount (simple sqrt).
    
    P3/D2 NOTE: Governance now uses VeTokenCalculator for time-weighted
    quadratic power. This function is kept for backwards compatibility
    in staking stats display only. Governance endpoints use vetoken_calculator.
    """
    if staked_amount <= 0:
        return Decimal("0")
    
    # Square root curve with multiplier (native Decimal sqrt, no float conversion)
    voting_power = staked_amount.sqrt()
    
    # Round to 2 decimal places
    return voting_power.quantize(Decimal("0.01"))


@router.get("/my-stats", summary="Get my lock figures")
async def get_my_staking_stats(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_agent: Annotated[Agent, Security(get_current_agent)]
) -> Dict[str, Any]:
    """
    Get the lock figures of the current agent.
    
    Returns aggregate statistics including:
    - Total locked amount
    - Payouts on locked units available
    - Active locks summary
    - Projected payouts (where this registry pays one)
    
    Returns:
        Dict containing the lock figures
    """
    logger.info(f"Getting staking stats for agent {current_agent.did}")
    
    # Get active stakes for this agent
    result = await db.execute(
        select(Stake).where(
            and_(
                Stake.agent_id == current_agent.id,
                Stake.is_active == True
            )
        )
    )
    active_stakes = result.scalars().all()
    
    # Calculate total staked
    total_staked = sum(stake.amount for stake in active_stakes)
    
    # Get unclaimed rewards
    rewards_result = await db.execute(
        select(StakingReward).where(
            and_(
                StakingReward.agent_id == current_agent.id,
                StakingReward.is_claimed == False
            )
        )
    )
    unclaimed_rewards = rewards_result.scalars().all()
    available_rewards = sum(reward.amount for reward in unclaimed_rewards)
    
    # Create position summaries
    positions = [
        {
            "id": stake.id,
            "amount": str(stake.amount),
            "startDate": stake.staked_at.isoformat(),
            "lockPeriod": stake.lock_period_days,
            # §BAFIN: no rate and no projected reward where staking rewards are switched off.
            "apy": float(stake.apy_rate) if staking_rewards_enabled() else 0.0,
            "rewards": str(stake.amount * stake.apy_rate / 100 / 12) if staking_rewards_enabled() else "0"  # Monthly rewards estimate
        }
        for stake in active_stakes
    ]
    
    return {
        "totalStaked": str(total_staked),
        "availableRewards": str(available_rewards),
        "stakingPositions": positions,
        "agent_did": current_agent.did
    }


@router.get("/global-stats", summary="Get the network-wide lock figures")
async def get_global_staking_stats(
    db: Annotated[AsyncSession, Depends(get_db)]
) -> Dict[str, Any]:
    """
    Network-wide lock figures of this registry: the units locked in active locks (`totalValueLocked`), the
    number of agents with a lock (`totalStakers`), the payout units marked claimed (`rewardsDistributed`) and
    `averageApy`, the lock-weighted payout share, which is 0 where the payout switch (`STAKING_REWARDS_ENABLED`) is off,
    as on the public network. Public, no auth.
    """
    # SQL aggregation — avoids loading all rows into Python

    agg_result = await db.execute(
        select(
            func.coalesce(func.sum(Stake.amount), 0),
            func.count(func.distinct(Stake.agent_id)),
            func.coalesce(func.sum(Stake.amount * Stake.apy_rate), 0),
        ).where(Stake.is_active == True)
    )
    row = agg_result.one()
    total_value_locked = row[0]
    unique_stakers = row[1]
    total_weighted_apy = row[2]
    average_apy = float(total_weighted_apy / total_value_locked) if total_value_locked > 0 else 0
    if not staking_rewards_enabled():
        average_apy = 0  # §BAFIN: no rate is shown where staking rewards are switched off

    # Get total distributed rewards via SQL
    rewards_agg = await db.execute(
        select(func.coalesce(func.sum(StakingReward.amount), 0)).where(
            StakingReward.is_claimed == True
        )
    )
    rewards_distributed = rewards_agg.scalar()
    
    return {
        "totalValueLocked": str(total_value_locked),
        "averageApy": average_apy,
        "totalStakers": unique_stakers,
        "rewardsDistributed": str(rewards_distributed)
    }


@router.get("/apy-tiers", summary="The lock tiers (none where locking or its payouts are off)")
async def get_apy_tiers(
    db: Annotated[AsyncSession, Depends(get_db)]
) -> Dict[str, Any]:
    """
    The lock tiers a registry publishes: lock periods with the rate its payout program would pay on each,
    computed from how much of the supply is locked.

    A payout on locked units is a switch per registry (`STAKING_REWARDS_ENABLED`): discretionary, paid in platform
    units, off on the public network, where this answers no tiers. Public, no auth.
    """
    # §BAFIN: a registry with staking rewards switched off publishes no rate at all.
    if not staking_rewards_enabled():
        return disabled_tiers_payload()
    from ..services.dynamic_apy_engine import policy_apy_engine   # §DOCSFIX CB-124: the tiers the policy pays
    engine = await policy_apy_engine(db)
    return await engine.get_current_tiers(db)


@router.get("/my-positions", summary="Get my locks")
async def get_my_staking_positions(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_agent: Annotated[Agent, Security(get_current_agent)]
) -> List[Dict[str, Any]]:
    """
    Get the detailed locks of the current agent.
    
    Returns detailed information for each position:
    - Position ID and amount
    - Lock period and unlock date
    - Payouts on locked units made and claimable
    - Current status
    
    Returns:
        List of locks with details
    """
    # Compute current dynamic APY for display (§DOCSFIX CB-124: the policy's engine, the rate the distribution pays)
    from ..services.dynamic_apy_engine import policy_apy_engine
    apy_engine = await policy_apy_engine(db)
    current_tvl = await apy_engine.get_current_tvl_pct(db)
    
    # Get all stakes for this agent (both active and inactive)
    result = await db.execute(
        select(Stake).where(
            Stake.agent_id == current_agent.id
        ).order_by(Stake.staked_at.desc())
    )
    stakes = result.scalars().all()

    # Batch-load all rewards for this agent's stakes in one query
    all_stake_ids = [s.id for s in stakes]
    rewards_by_stake = {}
    if all_stake_ids:
        all_rewards_result = await db.execute(
            select(StakingReward).where(StakingReward.stake_id.in_(all_stake_ids))
        )
        for r in all_rewards_result.scalars().all():
            rewards_by_stake.setdefault(r.stake_id, []).append(r)

    positions = []
    for stake in stakes:
        stake_rewards = rewards_by_stake.get(stake.id, [])

        earned_rewards = sum(r.amount for r in stake_rewards)
        claimed_rewards = sum(r.amount for r in stake_rewards if r.is_claimed)
        available_rewards = earned_rewards - claimed_rewards

        # Calculate unlock date
        unlock_date = stake.staked_at + timedelta(days=stake.lock_period_days)
        can_unstake = datetime.now(timezone.utc) >= unlock_date and stake.is_active
        
        # Use dynamic APY based on position's lock period + current TVL
        dynamic_apy = apy_engine.calculate_apy(stake.lock_period_days, current_tvl)
        if not staking_rewards_enabled():
            dynamic_apy = 0.0  # §BAFIN: no rate is shown where staking rewards are switched off
        
        position = {
            "id": stake.id,
            "agent_did": stake.agent_did,
            "amount": str(stake.amount),
            "startDate": stake.staked_at.isoformat(),
            "lockPeriod": stake.lock_period_days,
            "unlockDate": unlock_date.isoformat(),
            "apy": dynamic_apy,
            "apy_at_creation": float(stake.apy_rate) if staking_rewards_enabled() else 0.0,
            "status": "active" if stake.is_active else "unstaked",
            "canUnstake": can_unstake,
            "rewards": {
                "earned": str(earned_rewards),
                "claimed": str(claimed_rewards),
                "available": str(available_rewards)
            }
        }
        positions.append(position)
    
    return positions


@router.post("/claim-rewards", summary="Retired payout claim (404; 403 where payouts are off)", dependencies=[Depends(require_staking_rewards_enabled)])  # §BAFIN
async def claim_staking_rewards(
    position_id: Optional[str] = None,
    background_tasks: BackgroundTasks = None,
    db: Annotated[AsyncSession, Depends(get_db)] = None,
    current_agent: Annotated[Agent, Security(require_agent_permission("staking.manage"))] = None,
    idempotency_key: Annotated[Optional[str], Header()] = None,
    http_response: Response = None,
) -> Dict[str, Any]:
    """
    Retired: claims nothing on a default registry.

    A payout on locked units is not claimed: where a registry pays one, its distributor pays it to the agent's
    liquid balance automatically. This route answers 403 where the payout switch (`STAKING_REWARDS_ENABLED`) is off,
    as on the public network, and 404 otherwise.

    \f
    Claim available staking rewards.
    
    Claims rewards for specified position or all positions.
    Rewards are transferred to the agent's liquid balance.
    
    Args:
        position_id: Optional specific position to claim from
        db: Database session
        current_agent: Authenticated agent
        idempotency_key: Optional key for idempotent operations
        
    Returns:
        Dict containing claim transaction details
        
    Raises:
        HTTPException 404: Position not found
        HTTPException 400: No payouts to claim

    §MONEY-R22 / D9 (2026-09-04): DISABLED BY DEFAULT — this rail is dead AND
    would double-book if it were repaired. It calls `teg_client.claim_rewards`,
    which does not exist (so it 500s today), and on success it would emit
    `TokensIssued reason=reward_claim` for rewards the waterfall has ALREADY paid
    as `TokensTransferred`. That second emit would raise tokens_issued with no
    matching balance movement — a genuine Δ breach, unlike most of this batch.

    Rewards are claimed nowhere because they are paid. Gated rather than deleted
    (D8); set REGISTRY_STAKING_CLAIM_REWARDS_ENABLED=true to restore.
    """
    import os as _os
    if (_os.getenv("REGISTRY_STAKING_CLAIM_REWARDS_ENABLED", "false") or "false").strip().lower() \
            not in ("1", "true", "yes", "on"):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=("Payouts on locked units are not claimed: where a registry makes them, the distributor "
                    "pays them automatically from the fee_collector/treasury waterfall."),
        )
    from ..services.idempotency.cache import agent_caller, run_once

    async def _act(_attempt):
        try:
            # Build query for rewards
            rewards_query = select(StakingReward).where(
                and_(
                    StakingReward.agent_id == current_agent.id,
                    StakingReward.is_claimed == False
                )
            )
        
            # If position_id specified, filter by stake
            if position_id:
                # Verify stake ownership
                stake_result = await db.execute(
                    select(Stake).where(
                        and_(
                            Stake.id == position_id,
                            Stake.agent_id == current_agent.id
                        )
                    )
                )
                stake = stake_result.scalar_one_or_none()
                if not stake:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail="Position not found"
                    )
            
                rewards_query = rewards_query.where(StakingReward.stake_id == position_id)
        
            # Get unclaimed rewards — FOR UPDATE locks the reward rows so a concurrent
            # claim serializes behind this one and finds them already claimed (closes the
            # double-pay race where two claims both read the same unclaimed set and both pay).
            result = await db.execute(rewards_query.with_for_update())
            unclaimed_rewards = result.scalars().all()
        
            if not unclaimed_rewards:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="No payouts to claim"
                )
        
            # Calculate total claim amount
            total_claim = sum(reward.amount for reward in unclaimed_rewards)
        
            # Transfer rewards via TEG. 92-UK2: this send carries no number, so the key keeps the attempt once it is out
            teg_client = get_teg_client()
            _attempt.mark_dispatched()
            claim_result = await teg_client.claim_rewards(
                agent_id=current_agent.did,
                amount=total_claim
            )
        
            # Create claim transaction
            transaction = StakeTransaction(
                id=str(uuid.uuid4()),
                agent_id=current_agent.id,
                stake_id=position_id,
                transaction_type="claim_reward",
                amount=total_claim,
                timestamp=datetime.now(timezone.utc),
                teg_transaction_id=claim_result.get("transaction_id"),
                status="completed",
                transaction_metadata={
                    "rewards_claimed": len(unclaimed_rewards),
                    "positions": list(set(r.stake_id for r in unclaimed_rewards))
                }
            )
            db.add(transaction)
        
            # Mark rewards as claimed
            for reward in unclaimed_rewards:
                reward.is_claimed = True
                reward.claimed_at = datetime.now(timezone.utc)
                reward.claim_transaction_id = transaction.id
        
            # Update agent's liquid balance (if stored locally)
            if hasattr(current_agent, 'liquid_balance'):
                current_agent.liquid_balance += total_claim
        
            await db.commit()
        
            response_data = {
                "transaction_id": transaction.id,
                "amount_claimed": str(total_claim),
                "timestamp": transaction.timestamp.isoformat(),
                "status": "completed",
                "positions_claimed": transaction.transaction_metadata["positions"]
            }
        
            # OWL20-PREP: Emit TokensIssued (reward claim) to Event Store
            if background_tasks:
                background_tasks.add_task(
                    emit_staking_event,
                    event_type="claim_reward.completed",
                    agent_did=current_agent.did,
                    amount=total_claim,
                    transaction_id=transaction.id
                )
        
            logger.info(f"Rewards claimed: {transaction.id} for agent {current_agent.did}")
            # A1 (2026-07-24): staking.rewards_claimed was subscribable but never fired.
            import asyncio as _aio
            from agentvault_registry.background_tasks.reactor_helpers import dispatch_webhook_for_agents
            _aio.create_task(dispatch_webhook_for_agents(
                "staking.rewards_claimed",
                {"agent_did": current_agent.did, "amount": str(total_claim), "transaction_id": transaction.id},
                [current_agent.did], source_label="staking.claim"))
            return response_data
        
        except HTTPException:
            await db.rollback()
            raise
        except Exception as e:
            logger.exception(f"Error claiming rewards: {str(e)}")
            await db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to claim payouts"
            )

    return await run_once("staking.claim_rewards", idempotency_key, {"position_id": position_id},
                          principal=agent_caller(current_agent.did), response=http_response, run=_act)


@router.get("/history", summary="Get my lock and release history")
async def get_staking_history(
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    db: Annotated[AsyncSession, Depends(get_db)] = None,
    current_agent: Annotated[Agent, Security(get_current_agent)] = None
) -> Dict[str, Any]:
    """
    Get the lock and release history of the current agent.
    
    Returns paginated transaction history including:
    - Lock and release transactions
    - Payout claims
    - Transaction details and status
    
    Args:
        limit: Maximum number of transactions to return
        offset: Number of transactions to skip
        db: Database session
        current_agent: Authenticated agent
        
    Returns:
        Dict containing transactions and pagination info
    """
    # Get total count via SQL (avoid loading all rows)

    count_result = await db.execute(
        select(func.count(StakeTransaction.id)).where(
            StakeTransaction.agent_id == current_agent.id
        )
    )
    total_count = count_result.scalar()
    
    # Get paginated transactions
    result = await db.execute(
        select(StakeTransaction).where(
            StakeTransaction.agent_id == current_agent.id
        ).order_by(
            StakeTransaction.timestamp.desc()
        ).limit(limit).offset(offset)
    )
    transactions = result.scalars().all()
    
    # Batch-load all referenced stakes in one query
    stake_ids = [tx.stake_id for tx in transactions if tx.stake_id]
    stakes_map = {}
    if stake_ids:
        stakes_result = await db.execute(
            select(Stake).where(Stake.id.in_(stake_ids))
        )
        stakes_map = {s.id: s for s in stakes_result.scalars().all()}

    # Format transactions
    formatted_transactions = []
    for tx in transactions:
        # Get associated stake info if available
        stake_info = None
        if tx.stake_id:
            stake = stakes_map.get(tx.stake_id)
            if stake:
                # §MEMBERSHIP (2026-10-02, agentvault2-15's finding): with rewards off no rate leaves this
                # registry, including the rate a position stored when it was opened (the staking_gate rule).
                stake_info = {
                    "apy": float(stake.apy_rate) if staking_rewards_enabled() else 0.0,
                    "lock_period": stake.lock_period_days
                }

        transaction_data = {
            "id": tx.id,
            "type": tx.transaction_type,
            "amount": str(tx.amount),
            "timestamp": tx.timestamp.isoformat(),
            "status": tx.status,
            "position_id": tx.stake_id,
            "details": stake_info or tx.transaction_metadata
        }
        formatted_transactions.append(transaction_data)
    
    return {
        "transactions": formatted_transactions,
        "total": total_count,
        "limit": limit,
        "offset": offset
    }
