"""
OWL26: Treasury Transfer Endpoints
====================================
Dedicated endpoints for treasury-to-agent and agent-to-treasury transfers.

These replace the use of /admin/token/issue (minting) with proper treasury
accounting. All funding operations should flow through these endpoints.

Endpoints:
  POST /treasury/transfer  — Treasury → Agent (genesis grants, compensation, rewards)
  POST /treasury/receive   — Agent → Treasury (slashes, penalties, fees)
  GET  /treasury/info      — Real treasury balance + supply metrics
"""
import json
import re
from decimal import Decimal
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Security, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.status import (HTTP_400_BAD_REQUEST, HTTP_404_NOT_FOUND, HTTP_409_CONFLICT, HTTP_422_UNPROCESSABLE_ENTITY,
                              HTTP_500_INTERNAL_SERVER_ERROR)

from ...core.security import verify_admin_token
from ...core.external_credit import external_credit_gate as _external_credit_gate
from ...core.secure_config import get_settings
from ...core.structured_logging import get_logger, LogContext, log_performance, log_transaction
from ...core.error_handling import TEGException, ErrorCode
from ...core.ledger_gate import require_ledger
from ...core.move_replay import same_move, refuse_other_move, write_down_stale
from ...core.suspension import DRAIN_REASONS, refuse_if_suspended  # V0682 82-S1
from ...core import funds_hold as _funds_hold  # V0682 82-FH
from ...core import fx_peers  # V0682 82-S1 (D32 B)
from ...core import fx_reservations  # V0686 86-TX
from ...core import licence_gate  # V0686 86-TX
from ...core import partner_fence  # V0685 85-B2
from ...core import move_ids  # V0692 92-CN point 13
from ...database.home_frame_resolver import is_system_account
from ...core.idempotency import IdempotencyService
from ...database.db_session import get_db
from ...database.row_locks import lock_profile, locking, releases_locks, row_again
from ...database.crud import AgentCRUD, TransferService, SystemConfigCRUD
from ...database.models import AgentTEGProfile, TEGTransaction, TransactionStatus
from ... import event_emitter as emission
from ...event_emitter import EventEmitter

logger = get_logger(__name__)
settings = get_settings()

# Direct event emitter — bypasses monkey-patch (guaranteed emission for treasury ops)
_treasury_event_emitter = EventEmitter(
    event_store_url=getattr(settings, 'event_store_url', 'http://event-store:8200'),
    internal_api_key=getattr(settings, 'event_store_api_key', ''),
    source_service="teg"
)


def _refused_in_words(error: ValueError, short: str, other: str) -> str:
    """V0691 90-SM: the sentence for a move refused under the row lock: for too little balance the words of the check
    before the lock, for anything else `other`."""
    return short if str(error) == "Insufficient balance" else other


# --- Money-idempotency backstop (2026-07-24, theme-1 hardening) ---------------
# OPT-IN: engages only when the caller passes an `Idempotency-Key`. Additive —
# no key => behavior byte-identical to before. Claims the key in
# teg_idempotency_records (durable L2) in the same DB BEFORE the money move; a
# replay returns the cached response and moves nothing. This is the authoritative
# double-PAY guard the design (STRATEGY_2026-07-23_IDEMPOTENCY_HARDENING) calls
# layer-3 — one change protects every caller of these rails.
# 92-CN: after this long no request is still booking legs under its key, so what is booked of a funding is its answer
BOOKING_SETTLES = timedelta(minutes=10)


def _idem_claim(db: Session, key: Optional[str], op: str, params: Dict, answer=None, part=None) -> Optional[Dict]:
    """Cached response dict if `key` already ran this op (→ caller returns it and
    moves no money); None on a fresh claim. Clean 409 on a concurrent in-flight
    or PK-raced duplicate. No-op when key is falsy.

    V0692 92-CN point 13: a record still pending that was told of its booking (note_booking, in the booking's commit) is
    answered from the booked rows by `answer(rows)`, unless it says None; then, once BOOKING_SETTLES has passed, by
    `part(rows)`. Anything that fails here other than the claim's own refusals says nothing about what was booked: not
    known (503), and the record stays as it is."""
    if not key:
        return None
    try:
        return IdempotencyService.check_and_create(db, key, op, params)
    except TEGException as e:
        if answer is None or e.error_code != ErrorCode.IDEM_DUPLICATE_REQUEST:
            raise
        try:
            content = _booked_content(db, key, answer, part)
        except Exception as unread:
            raise _claim_not_known(db, key, unread) from unread
        if content is None:
            db.rollback()   # the record's lock
            raise
        return content
    except IntegrityError:
        # Two same-key claims raced the PK insert; the loser must NOT move money.
        db.rollback()
        raise TEGException(
            status_code=HTTP_409_CONFLICT,
            error_code=ErrorCode.SYS_INTERNAL_ERROR,
            message="Duplicate request in flight",
            detail="Another request with this Idempotency-Key is being processed",
        )
    except Exception as unread:
        raise _claim_not_known(db, key, unread) from unread


def _claim_not_known(db: Session, key: str, why: Exception) -> move_ids.NotKnown:
    logger.error(f"[Idem] the key's record or its booking cannot be read key={key}: {type(why).__name__}: {why}")
    try:
        db.rollback()
    except Exception:
        pass
    return move_ids.NotKnown()


def _booked_content(db: Session, key: str, answer, part) -> Optional[Dict]:
    """The answer of a pending record from the rows it names, written under the key in the same hold of its lock; None
    while there is none to give."""
    record = IdempotencyService.record(db, key, lock=True)
    if record is None or record.status != "pending":
        return json.loads(record.response_data) if record is not None and record.status == "completed" else None
    rows = [row_again(db, TEGTransaction, i) for i in IdempotencyService.booked(db, key)]
    if not rows or any(r is None or r.status != TransactionStatus.COMPLETED for r in rows):
        return None
    content, keep = answer(rows), False
    if content is None and part is not None and datetime.utcnow() - record.created_at > BOOKING_SETTLES:
        content, keep = part(rows), True
    if content is not None:
        _idem_complete(db, key, content, keep=keep)
    return content


def _idem_complete(db: Session, key: Optional[str], response_dict: Dict, keep: bool = False) -> None:
    if key:
        try:
            IdempotencyService.mark_completed(db, key, response_dict, keep=keep)
        except Exception as _e:
            logger.error(f"[Idem] mark_completed failed key={key}: {_e}")


def _idem_fail(db: Session, key: Optional[str], err: Dict) -> None:
    if key:
        try:
            IdempotencyService.mark_failed(db, key, err)
        except Exception:
            pass


def _idem_release(db: Session, key: Optional[str], err: Dict) -> None:
    """A refusal after the claim, before any unit moved: the key is freed for a retry (marked failed, which the next
    claim replaces). The refusing check may have left the session's transaction aborted, so it is rolled back first;
    the claim itself is already committed."""
    if not key:
        return
    try:
        db.rollback()
    except Exception:
        pass
    _idem_fail(db, key, err)


def _idem_cache_partial(db: Session, key: Optional[str], content: Dict) -> None:
    """A money leg COMMITTED but a LATER step of the same operation threw. Cache the
    accumulated partial as a COMPLETED idempotency record so a same-key retry returns
    it (never re-runs → never double-pays) instead of 409-ing 'pending' for the 24h
    TTL — the §2026-08-12 mid-waterfall sharp-edge. The throwing step may have left the
    session in a failed txn, so roll it back first: committed legs are DURABLE (each
    leg self-commits) and are unaffected, and the completion write then lands on a
    clean session. Δ-irrelevant — pure idempotency-record state, moves no money."""
    if not key:
        return
    try:
        db.rollback()   # discard only the throwing step's uncommitted txn; committed legs survive
    except Exception:
        pass
    try:
        IdempotencyService.mark_completed(db, key, content, keep=True)
    except Exception as _e:
        logger.error(f"[Idem] partial-cache mark_completed failed key={key}: {_e}")


def _booked_answer(db: Session, key: Optional[str], op: str, build_content, why: Exception) -> Dict:
    """V0686 86-DS (V0692 92-CN point 13: treasury/transfer and fee-collector/distribute as well): the answer of a booking
    whose units have MOVED when a later step of the request threw (`why`): the
    finished booking, read anew on a clean session and kept under the key, as on a normal run. When even that cannot be
    read, a 500 that says the units moved; the key then stays pending. Never a 4xx: a caller reads one as "nothing moved"."""
    logger.error(f"[{op}] a step after the booking failed (the booking stands): {type(why).__name__}: {why}", exc_info=True)
    try:
        db.rollback()   # only the failing step's own transaction: the booking is committed
    except Exception:
        pass
    try:
        content = build_content()
    except Exception as _e:
        logger.error(f"[{op}] the finished booking could not be read key={key}: {type(_e).__name__}: {_e}")
        raise TEGException(
            status_code=HTTP_500_INTERNAL_SERVER_ERROR,
            error_code=ErrorCode.SYS_INTERNAL_ERROR,
            message="The units moved, but the finished booking could not be read",
            detail="Look the booking up by its reference before this request is made again",
        )
    _idem_complete(db, key, content)
    return content


def _reward_partial_content(request, waterfall, legs, funded) -> Dict:
    """Exhausted-shaped body describing exactly what a reward_fund waterfall committed
    before it threw — cached under the key so a same-key retry replays this partial
    via the existing exhausted path (400 + partial legs), never re-paying."""
    remaining = request.amount - funded
    return {
        "status": "exhausted",
        "target_agent_id": request.target_agent_id,
        "total_amount": str(request.amount),
        "funded_amount": str(funded),
        "shortfall": str(remaining),
        "legs": legs,
        "waterfall_used": waterfall,
        "reason": request.reason,
        "reference_id": request.reference_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "detail": (
            f"Partial payout funding cached after a mid-waterfall error: "
            f"{funded}/{request.amount} applied from {[l['source'] for l in legs]}; "
            f"{remaining} not applied. A same-key retry returns this partial (no re-pay); "
            f"fund the remainder with a NEW idempotency key."
        ),
    }


async def _emit_treasury_transfer_event(
    sender_id: str, receiver_id: str, amount: str, transaction_id: str, memo: str = ""
):
    """Emit TokensTransferred event for treasury operations. Fire-and-forget."""
    try:
        success = await _treasury_event_emitter.emit_tokens_transferred(
            from_agent=sender_id, to_agent=receiver_id,
            amount=amount, transaction_id=transaction_id, memo=memo
        )
        if success and not emission._teg_policy_cache.get("TokensTransferred", False):   # a refresh replaces the dict
            logger.info(f"[TreasuryEventEmit] TokensTransferred of {transaction_id} left to the registry (emission policy)")
        elif success:
            logger.info(f"[TreasuryEventEmit] TokensTransferred emitted: {transaction_id}")
        else:
            logger.error(f"[TreasuryEventEmit] FAILED to emit TokensTransferred: {transaction_id}")
    except Exception as e:
        logger.error(f"[TreasuryEventEmit] Error: {e}")

router = APIRouter()


# --- Schemas ---

class TreasuryTransferRequest(BaseModel):
    """Request to transfer AVT from treasury to an agent."""
    target_agent_id: str = Field(..., description="Target agent DID to fund")
    amount: Decimal = Field(..., gt=0, description="Amount of AVT to transfer")
    reason: str = Field(..., description="Reason for transfer: genesis_grant, dispute_compensation, reward, admin_grant, tutorial_grant")
    reference_id: Optional[str] = Field(None, description="External reference (e.g., dispute ID, onboarding ID)")

    @field_validator('amount')
    def validate_amount(cls, v):
        if v <= 0:
            raise ValueError("Amount must be positive")
        if v.as_tuple().exponent < -18:
            raise ValueError("Amount has too many decimal places (max 18)")
        return v

    class Config:
        json_encoders = {Decimal: lambda v: str(v)}


class TreasuryTransferResponse(BaseModel):
    """Response from a treasury transfer."""
    transaction_id: str
    status: str
    amount: Decimal
    reason: str
    reference_id: Optional[str] = None
    new_treasury_balance: Decimal
    new_target_balance: Decimal
    treasury_did: str
    target_agent_id: str
    timestamp: datetime

    class Config:
        json_encoders = {Decimal: lambda v: str(v)}


class TreasuryReceiveRequest(BaseModel):
    """Request to return AVT from an agent to treasury."""
    source_agent_id: str = Field(..., description="Source agent DID (e.g., slashed defendant)")
    amount: Decimal = Field(..., gt=0, description="Amount of AVT to return to treasury")
    reason: str = Field(..., description="Reason: dispute_slash, penalty, fee_collection, admin_clawback")
    reference_id: Optional[str] = Field(None, description="External reference (e.g., dispute ID)")
    funds_hold_escalation_id: Optional[str] = Field(
        None, max_length=64,
        description="V0682 82-FH: the escalation the registry recorded on the source's funds hold (a slash through the "
                    "hold); without it a held source's units do not leave it (core/funds_hold)")
    funds_hold_slash_ref: Optional[str] = Field(
        None, max_length=200,
        description="V0683 83-FE: the slash this drain belongs to; an escalation lets only the slash it was recorded "
                    "for take a held source's units")
    returns_stage: bool = Field(
        False, description="89-LH: the units were staged on this account for a transfer that did not happen and go back to "
                           "where they came from; a suspension does not keep them on the account")

    @field_validator('amount')
    def validate_amount(cls, v):
        if v <= 0:
            raise ValueError("Amount must be positive")
        return v

    class Config:
        json_encoders = {Decimal: lambda v: str(v)}


class TreasuryReceiveResponse(BaseModel):
    """Response from a treasury receive (agent → treasury)."""
    transaction_id: str
    status: str
    amount: Decimal
    reason: str
    reference_id: Optional[str] = None
    new_treasury_balance: Decimal
    new_source_balance: Decimal
    treasury_did: str
    source_agent_id: str
    timestamp: datetime

    class Config:
        json_encoders = {Decimal: lambda v: str(v)}


class TreasuryInfoResponse(BaseModel):
    """Treasury balance and supply metrics."""
    treasury_did: str
    treasury_balance: Decimal
    total_supply: Decimal
    circulating_supply: Decimal
    locked_supply: Decimal
    agent_count: int
    last_updated: datetime

    class Config:
        json_encoders = {Decimal: lambda v: str(v)}


# --- Endpoints ---

@router.post(
    "/treasury/transfer",
    response_model=TreasuryTransferResponse,
    responses={
        400: {"description": "Bad Request — insufficient treasury balance or invalid agent"},
        403: {"description": "Forbidden — admin auth required"},
    }
)
@log_performance("treasury_transfer")
async def treasury_transfer(
    request: TreasuryTransferRequest,
    is_admin: Annotated[bool, Security(verify_admin_token)],
    db: Session = Depends(get_db),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
):
    """
    Transfer AVT from the system treasury to a target agent.
    
    This is the canonical way to fund agents. Used for:
    - Genesis grants (onboarding)
    - Dispute compensation
    - Rewards
    - Admin grants
    - Tutorial funding
    
    The treasury must have sufficient balance. If not, returns 400.
    Creates an auditable TEGTransaction record with the reason.
    """
    with LogContext(
        logger,
        operation="treasury_transfer",
        target_agent_id=request.target_agent_id,
        amount=str(request.amount),
        reason=request.reason,
        reference_id=request.reference_id
    ):
        def _booking(txid, stamp):
            did = SystemConfigCRUD.get_treasury_did(db)
            return TreasuryTransferResponse(
                transaction_id=txid, status="completed", amount=request.amount,
                reason=request.reason, reference_id=request.reference_id,
                new_treasury_balance=AgentCRUD.get_balance(db, did),
                new_target_balance=AgentCRUD.get_balance(db, request.target_agent_id),
                treasury_did=did, target_agent_id=request.target_agent_id,
                timestamp=stamp,
            ).model_dump(mode="json")

        try:
            _moved = False
            _cached = _idem_claim(db, idempotency_key, "treasury_transfer",
                                  {"target": request.target_agent_id, "amount": str(request.amount), "reason": request.reason},
                                  answer=lambda rows: _booking(rows[0].transaction_id, rows[0].timestamp))
            if _cached is not None:
                return TreasuryTransferResponse(**_cached)

            # Get treasury DID
            treasury_did = SystemConfigCRUD.get_treasury_did(db)

            # Verify target agent exists (get_or_create ensures it)
            target = AgentCRUD.get_or_create(db, request.target_agent_id)
            treasury = AgentCRUD.get_or_create(db, treasury_did)
            
            # Check treasury balance
            if treasury.token_balance < request.amount:
                raise TEGException(
                    status_code=HTTP_400_BAD_REQUEST,
                    error_code=ErrorCode.SYS_INTERNAL_ERROR,
                    message="Insufficient treasury balance",
                    detail=f"Treasury has {treasury.token_balance} AVT, requested {request.amount} AVT"
                )
            
            # Execute transfer: treasury → target agent (fee=0 for treasury ops)
            transaction = TransferService.execute_transfer(
                db=db,
                sender_id=treasury_did,
                receiver_id=request.target_agent_id,
                amount=request.amount,
                fee_amount=Decimal("0"),
                # §POCKETBRIDGE5 W-F — journal entry_type. PREFIXED so no reason
                # can ever collide with the auditor's four reserved kinds
                # (mint / dispute_comp / slash / burn are EXACT-match, and a
                # collision here is a Δ surface).
                entry_type=f"treasury_{request.reason}"[:48],
                booked_for=idempotency_key,
                # 92-CN: the row's type and reference, written with the row (a reference longer than the column is cut)
                attached_message=(f"ref:{request.reference_id}"[:TEGTransaction.__table__.c.attached_message.type.length]
                                  if request.reference_id else None),
                transaction_type=f"treasury_{request.reason}"[:50],
            )
            # §POCKETBRIDGE5 W-F (Window A): the money is DURABLE the moment
            # execute_transfer returns — it commits internally. _moved flips NOW.
            # Previously it flipped only after the cosmetic label commit below,
            # and a throw in that gap marked the key FAILED, which
            # check_and_create deletes-and-re-runs: a same-key retry RE-PAID.
            # Same class the reward_fund fix closed on 2026-08-12.
            _moved = True
            _txid, _txts = transaction.transaction_id, transaction.timestamp
            _booked = lambda: _booking(_txid, _txts)

            # Get updated balances
            new_treasury_balance = AgentCRUD.get_balance(db, treasury_did)
            new_target_balance = AgentCRUD.get_balance(db, request.target_agent_id)

            # Emit event to EventStore (guaranteed — not via monkey-patch)
            import asyncio
            try:
                await _emit_treasury_transfer_event(
                    sender_id=treasury_did,
                    receiver_id=request.target_agent_id,
                    amount=str(request.amount),
                    transaction_id=transaction.transaction_id,
                    memo=f"treasury:{request.reason}"
                )
            except Exception as e:
                logger.error(f"[TreasuryEventEmit] Schedule failed: {e}")

            # Log
            log_transaction(logger, "treasury_transfer", {
                "transaction_id": transaction.transaction_id,
                "treasury_did": treasury_did,
                "target_agent_id": request.target_agent_id,
                "amount": str(request.amount),
                "reason": request.reason,
                "new_treasury_balance": str(new_treasury_balance),
                "new_target_balance": str(new_target_balance),
            })

            logger.info(
                f"TREASURY TRANSFER: {request.amount} AVT → {request.target_agent_id} "
                f"(reason: {request.reason}, ref: {request.reference_id}, "
                f"tx: {transaction.transaction_id})"
            )
            
            _resp = TreasuryTransferResponse(
                transaction_id=transaction.transaction_id,
                status="completed",
                amount=request.amount,
                reason=request.reason,
                reference_id=request.reference_id,
                new_treasury_balance=new_treasury_balance,
                new_target_balance=new_target_balance,
                treasury_did=treasury_did,
                target_agent_id=request.target_agent_id,
                timestamp=transaction.timestamp
            )
            _idem_complete(db, idempotency_key, _resp.model_dump(mode="json"))
            return _resp

        except move_ids.NotKnown:
            raise          # 92-CN point 13: the key's record stays as it is; the same key finds the booking later
        except TEGException as e:
            # §POCKETBRIDGE5 W-F (Window B): the transfer committed and a LATER step threw. 92-CN point 13: the finished
            # booking is answered (_booked_answer), in all three branches.
            if _moved:
                return TreasuryTransferResponse(**_booked_answer(db, idempotency_key, "treasury_transfer", _booked, e))
            if getattr(e, "status_code", None) != HTTP_409_CONFLICT:
                _idem_fail(db, idempotency_key, {"status_code": getattr(e, "status_code", None), "detail": str(e)})
            raise
        except ValueError as e:
            # TransferService raises ValueError for insufficient balance
            if _moved:
                return TreasuryTransferResponse(**_booked_answer(db, idempotency_key, "treasury_transfer", _booked, e))
            _idem_fail(db, idempotency_key, {"error": str(e)})
            raise TEGException(
                status_code=HTTP_400_BAD_REQUEST,
                error_code=ErrorCode.SYS_INTERNAL_ERROR,
                message=_refused_in_words(e, "Insufficient treasury balance", "Treasury transfer failed"),
                detail=str(e)
            )
        except Exception as e:
            if _moved:
                return TreasuryTransferResponse(**_booked_answer(db, idempotency_key, "treasury_transfer", _booked, e))
            _idem_fail(db, idempotency_key, {"error": str(e)})
            logger.error(f"Treasury transfer failed: {e}", exc_info=True)
            raise TEGException(
                status_code=HTTP_400_BAD_REQUEST,
                error_code=ErrorCode.SYS_INTERNAL_ERROR,
                message="Treasury transfer failed",
                detail=str(e) if settings.debug else None
            )

@router.post(
    "/treasury/receive",
    response_model=TreasuryReceiveResponse,
    responses={
        400: {"description": "Bad Request — insufficient agent balance"},
        403: {"description": "Forbidden — admin auth required"},
    }
)
@log_performance("treasury_receive")
async def treasury_receive(
    request: TreasuryReceiveRequest,
    is_admin: Annotated[bool, Security(verify_admin_token)],
    db: Session = Depends(get_db),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
):
    """
    Return AVT from an agent to the system treasury.
    
    Used for:
    - Dispute slashes (defendant pays penalty)
    - Fee collection
    - Admin clawback
    
    The source agent must have sufficient balance. Partial slashes
    should be calculated by the caller — this endpoint transfers exactly
    the requested amount.

    V0686 86-DS: the transaction row carries its type ("treasury_<reason>") and its message ("ref:<reference_id>") from its
    creation, before the units move. A 4xx is answered only before they move; once they have, the answer is the finished
    booking, or a 500 when it cannot be read.
    """
    with LogContext(
        logger,
        operation="treasury_receive",
        source_agent_id=request.source_agent_id,
        amount=str(request.amount),
        reason=request.reason,
        reference_id=request.reference_id
    ):
        def _answer(rows):
            did = SystemConfigCRUD.get_treasury_did(db)
            return TreasuryReceiveResponse(
                transaction_id=rows[0].transaction_id, status="completed", amount=request.amount,
                reason=request.reason, reference_id=request.reference_id,
                new_treasury_balance=AgentCRUD.get_balance(db, did),
                new_source_balance=AgentCRUD.get_balance(db, request.source_agent_id),
                treasury_did=did, source_agent_id=request.source_agent_id,
                timestamp=rows[0].timestamp,
            ).model_dump(mode="json")

        try:
            _moved = False
            _cached = _idem_claim(db, idempotency_key, "treasury_receive",
                                  {"source": request.source_agent_id, "amount": str(request.amount), "reason": request.reason},
                                  answer=_answer)
            if _cached is not None:
                return TreasuryReceiveResponse(**_cached)

            treasury_did = SystemConfigCRUD.get_treasury_did(db)

            # Verify source agent exists
            source = AgentCRUD.get_or_create(db, request.source_agent_id)

            # 89-LH: a suspended account's units leave it this way only for a sanction, the end of the account or a return
            if not (request.returns_stage or request.reason in DRAIN_REASONS):
                refuse_if_suspended(db, request.source_agent_id, "/api/v1/admin/treasury/receive")

            # Check source balance
            if source.token_balance < request.amount:
                raise TEGException(
                    status_code=HTTP_400_BAD_REQUEST,
                    error_code=ErrorCode.SYS_INTERNAL_ERROR,
                    message="Insufficient agent balance for treasury receive",
                    detail=f"Agent has {source.token_balance} AVT, requested {request.amount} AVT"
                )
            
            # V0682 82-FH: a held source's units leave it only through an escalation the registry recorded on its hold;
            # the mark carries it into the debit's own transaction, where the database check counts it (core/funds_hold)
            _hold_mark = _funds_hold.check_drain(db, request.source_agent_id, "/api/v1/admin/treasury/receive",
                                                 request.amount, request.funds_hold_escalation_id,
                                                 slash_ref=request.funds_hold_slash_ref)

            # Execute transfer: agent → treasury (fee=0)
            transaction = TransferService.execute_transfer(
                db=db,
                sender_id=request.source_agent_id,
                receiver_id=treasury_did,
                amount=request.amount,
                fee_amount=Decimal("0"),
                # V0686 86-DS: the row's type and reference, written with the row (a reference longer than the column is
                # cut: its length never stopped a deposit)
                attached_message=(f"ref:{request.reference_id}"[:TEGTransaction.__table__.c.attached_message.type.length]
                                  if request.reference_id else None),
                transaction_type=f"treasury_{request.reason}"[:50],
                entry_type=f"treasury_rcv_{request.reason}"[:48],   # W-F: prefixed, never a reserved kind
                funds_hold_mark=_hold_mark,
                booked_for=idempotency_key,
            )
            # §POCKETBRIDGE5 W-F (Window A) — see treasury_transfer; same class.
            _moved = True

            def _booking():
                return TreasuryReceiveResponse(
                    transaction_id=transaction.transaction_id, status="completed", amount=request.amount,
                    reason=request.reason, reference_id=request.reference_id,
                    new_treasury_balance=AgentCRUD.get_balance(db, treasury_did),
                    new_source_balance=AgentCRUD.get_balance(db, request.source_agent_id),
                    treasury_did=treasury_did, source_agent_id=request.source_agent_id,
                    timestamp=transaction.timestamp,
                ).model_dump(mode="json")

            # Get updated balances
            new_treasury_balance = AgentCRUD.get_balance(db, treasury_did)
            new_source_balance = AgentCRUD.get_balance(db, request.source_agent_id)

            # Emit event to EventStore
            import asyncio
            try:
                await _emit_treasury_transfer_event(
                    sender_id=request.source_agent_id,
                    receiver_id=treasury_did,
                    amount=str(request.amount),
                    transaction_id=transaction.transaction_id,
                    memo=f"treasury_receive:{request.reason}"
                )
            except Exception as e:
                logger.error(f"[TreasuryEventEmit] Schedule failed: {e}")

            log_transaction(logger, "treasury_receive", {
                "transaction_id": transaction.transaction_id,
                "treasury_did": treasury_did,
                "source_agent_id": request.source_agent_id,
                "amount": str(request.amount),
                "reason": request.reason,
                "new_treasury_balance": str(new_treasury_balance),
                "new_source_balance": str(new_source_balance),
            })

            logger.info(
                f"TREASURY RECEIVE: {request.amount} AVT ← {request.source_agent_id} "
                f"(reason: {request.reason}, ref: {request.reference_id}, "
                f"tx: {transaction.transaction_id})"
            )
            
            _resp = TreasuryReceiveResponse(
                transaction_id=transaction.transaction_id,
                status="completed",
                amount=request.amount,
                reason=request.reason,
                reference_id=request.reference_id,
                new_treasury_balance=new_treasury_balance,
                new_source_balance=new_source_balance,
                treasury_did=treasury_did,
                source_agent_id=request.source_agent_id,
                timestamp=transaction.timestamp
            )
            _idem_complete(db, idempotency_key, _resp.model_dump(mode="json"))
            return _resp

        except move_ids.NotKnown:
            raise          # 92-CN point 13: the key's record stays as it is; the same key finds the booking later
        except TEGException as e:
            # §POCKETBRIDGE5 W-F (Window B): the transfer committed and a LATER step threw. V0686 86-DS: the finished
            # booking is kept under the key and answered (_booked_answer), in all three branches.
            if _moved:
                return TreasuryReceiveResponse(**_booked_answer(db, idempotency_key, "treasury_receive", _booking, e))
            if getattr(e, "status_code", None) != HTTP_409_CONFLICT:
                _idem_fail(db, idempotency_key, {"status_code": getattr(e, "status_code", None), "detail": str(e)})
            raise
        except ValueError as e:
            if _moved:
                return TreasuryReceiveResponse(**_booked_answer(db, idempotency_key, "treasury_receive", _booking, e))
            _idem_fail(db, idempotency_key, {"error": str(e)})
            raise TEGException(
                status_code=HTTP_400_BAD_REQUEST,
                error_code=ErrorCode.SYS_INTERNAL_ERROR,
                message=_refused_in_words(e, "Insufficient agent balance for treasury receive", "Treasury receive failed"),
                detail=str(e)
            )
        except Exception as e:
            if _moved:
                return TreasuryReceiveResponse(**_booked_answer(db, idempotency_key, "treasury_receive", _booking, e))
            _idem_fail(db, idempotency_key, {"error": str(e)})
            logger.error(f"Treasury receive failed: {e}", exc_info=True)
            raise TEGException(
                status_code=HTTP_400_BAD_REQUEST,
                error_code=ErrorCode.SYS_INTERNAL_ERROR,
                message="Treasury receive failed",
                detail=str(e) if settings.debug else None
            )


@router.get(
    "/treasury/info",
    response_model=TreasuryInfoResponse,
    responses={
        403: {"description": "Forbidden — admin auth required"},
    }
)
@log_performance("treasury_info")
async def treasury_info(
    is_admin: Annotated[bool, Security(verify_admin_token)],
    db: Session = Depends(get_db)
):
    """
    Get real treasury balance and supply metrics.
    
    Unlike the old computed treasury (10M - distributed), this reads
    the actual treasury profile balance after OWL26 seeding.
    """
    try:
        treasury_did = SystemConfigCRUD.get_treasury_did(db)
        treasury = AgentCRUD.get_or_create(db, treasury_did)
        
        # Total supply = treasury + all agent balances
        total_agent_balance = db.query(
            func.sum(AgentTEGProfile.token_balance)
        ).filter(
            AgentTEGProfile.agent_id != treasury_did
        ).scalar() or Decimal("0")
        
        total_supply = treasury.token_balance + total_agent_balance
        
        # Locked supply (staked tokens)
        from ...database.models import Stake
        locked_supply = db.query(
            func.sum(Stake.amount)
        ).filter(
            Stake.is_active == True
        ).scalar() or Decimal("0")
        
        # Agent count (excluding treasury and fee collector)
        fee_collector = SystemConfigCRUD.get_fee_collection_address(db)
        agent_count = db.query(AgentTEGProfile).filter(
            AgentTEGProfile.agent_id.notin_([treasury_did, fee_collector]),
            AgentTEGProfile.token_balance > 0
        ).count()
        
        return TreasuryInfoResponse(
            treasury_did=treasury_did,
            treasury_balance=treasury.token_balance,
            total_supply=total_supply,
            circulating_supply=total_agent_balance,
            locked_supply=locked_supply,
            agent_count=agent_count,
            last_updated=datetime.now(timezone.utc)
        )
    
    except Exception as e:
        logger.error(f"Treasury info failed: {e}", exc_info=True)
        raise TEGException(
            status_code=500,
            error_code=ErrorCode.SYS_INTERNAL_ERROR,
            message="Failed to retrieve treasury info",
            detail=str(e) if settings.debug else None
        )


# =============================================================================
# FEE COLLECTOR ENDPOINTS (Phase 1, 2026-05-08)
# =============================================================================
# fee_collector accumulates fees on every intra-registry + cross-TEG transfer.
# Until Phase 1 there was no admin path to query its balance OR move funds out;
# the docs (oracle/02_tokens.md:142) describe fees-funding-rewards as
# governance-configurable, but it was never wired. These endpoints are the
# foundation for that wiring (Phase 2 builds RewardFundingService on top).


class FeeCollectorInfoResponse(BaseModel):
    """fee_collector balance + identity snapshot."""
    fee_collector_did: str
    balance: Decimal
    last_updated: datetime

    class Config:
        json_encoders = {Decimal: lambda v: str(v)}


class FeeCollectorDistributeRequest(BaseModel):
    """Move AVT from fee_collector to a target agent (admin manual distribute)."""
    target_agent_id: str = Field(..., description="Target agent DID to receive funds")
    amount: Decimal = Field(..., gt=0, description="Amount of AVT to distribute")
    reason: str = Field(..., description="Reason: staking_reward, manual_payout, audit_correction, …")
    reference_id: Optional[str] = Field(None, description="External reference (e.g., distribution_id)")

    @field_validator('amount')
    def validate_amount(cls, v):
        if v <= 0:
            raise ValueError("Amount must be positive")
        if v.as_tuple().exponent < -18:
            raise ValueError("Amount has too many decimal places (max 18)")
        return v

    class Config:
        json_encoders = {Decimal: lambda v: str(v)}


class FeeCollectorDistributeResponse(BaseModel):
    """Response from a fee_collector → agent distribution."""
    transaction_id: str
    status: str
    amount: Decimal
    reason: str
    reference_id: Optional[str] = None
    new_fee_collector_balance: Decimal
    new_target_balance: Decimal
    fee_collector_did: str
    target_agent_id: str
    timestamp: datetime

    class Config:
        json_encoders = {Decimal: lambda v: str(v)}


@router.get(
    "/fee-collector/info",
    response_model=FeeCollectorInfoResponse,
    responses={
        403: {"description": "Forbidden — admin auth required"},
    }
)
@log_performance("fee_collector_info")
async def fee_collector_info(
    is_admin: Annotated[bool, Security(verify_admin_token)],
    db: Session = Depends(get_db)
):
    """Get the fee_collector balance + identity.

    fee_collector is `teg:system:fee_collector` by default (resolved via
    SystemConfigCRUD.get_fee_collection_address). The fee_collector profile
    is a regular AgentTEGProfile row that bypasses home-frame guards.
    """
    try:
        fee_collector_did = SystemConfigCRUD.get_fee_collection_address(db)
        fee_collector = AgentCRUD.get_or_create(db, fee_collector_did)

        return FeeCollectorInfoResponse(
            fee_collector_did=fee_collector_did,
            balance=fee_collector.token_balance,
            last_updated=datetime.now(timezone.utc),
        )
    except Exception as e:
        logger.error(f"fee_collector info failed: {e}", exc_info=True)
        raise TEGException(
            status_code=500,
            error_code=ErrorCode.SYS_INTERNAL_ERROR,
            message="Failed to retrieve fee_collector info",
            detail=str(e) if settings.debug else None,
        )


@router.post(
    "/fee-collector/distribute",
    response_model=FeeCollectorDistributeResponse,
    responses={
        400: {"description": "Bad Request — insufficient fee_collector balance"},
        403: {"description": "Forbidden — admin auth required"},
    }
)
@log_performance("fee_collector_distribute")
async def fee_collector_distribute(
    request: FeeCollectorDistributeRequest,
    is_admin: Annotated[bool, Security(verify_admin_token)],
    db: Session = Depends(get_db),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
):
    """Move AVT from fee_collector to a target agent (admin manual distribute).

    fee_collector → target_agent atomic transfer. fee=0 (this IS a system op,
    not a transfer that should generate further fees). Used by Phase 2's
    RewardFundingService when policy resolves source as fee_collector, AND
    by manual admin payouts via the Treasury → Fee Collector tab UI.
    """
    with LogContext(
        logger,
        operation="fee_collector_distribute",
        target_agent_id=request.target_agent_id,
        amount=str(request.amount),
        reason=request.reason,
        reference_id=request.reference_id,
    ):
        def _booking(txid, stamp):
            did = SystemConfigCRUD.get_fee_collection_address(db)
            return FeeCollectorDistributeResponse(
                transaction_id=txid, status="completed", amount=request.amount,
                reason=request.reason, reference_id=request.reference_id,
                new_fee_collector_balance=AgentCRUD.get_balance(db, did),
                new_target_balance=AgentCRUD.get_balance(db, request.target_agent_id),
                fee_collector_did=did, target_agent_id=request.target_agent_id,
                timestamp=stamp,
            ).model_dump(mode="json")

        try:
            _moved = False
            _cached = _idem_claim(db, idempotency_key, "fee_collector_distribute",
                                  {"target": request.target_agent_id, "amount": str(request.amount), "reason": request.reason},
                                  answer=lambda rows: _booking(rows[0].transaction_id, rows[0].timestamp))
            if _cached is not None:
                return FeeCollectorDistributeResponse(**_cached)

            fee_collector_did = SystemConfigCRUD.get_fee_collection_address(db)

            target = AgentCRUD.get_or_create(db, request.target_agent_id)
            fee_collector = AgentCRUD.get_or_create(db, fee_collector_did)

            if fee_collector.token_balance < request.amount:
                raise TEGException(
                    status_code=HTTP_400_BAD_REQUEST,
                    error_code=ErrorCode.SYS_INTERNAL_ERROR,
                    message="Insufficient fee_collector balance",
                    detail=f"fee_collector has {fee_collector.token_balance} AVT, requested {request.amount} AVT",
                )

            transaction = TransferService.execute_transfer(
                db=db,
                sender_id=fee_collector_did,
                receiver_id=request.target_agent_id,
                amount=request.amount,
                fee_amount=Decimal("0"),
                entry_type=f"fee_dist_{request.reason}"[:48],   # W-F: prefixed, never a reserved kind
                booked_for=idempotency_key,
                # 92-CN: the row's type and reference, written with the row (a reference longer than the column is cut)
                attached_message=(f"ref:{request.reference_id}"[:TEGTransaction.__table__.c.attached_message.type.length]
                                  if request.reference_id else None),
                transaction_type=f"fee_distribute_{request.reason}"[:50],
            )
            # §POCKETBRIDGE5 W-F (Window A) — see treasury_transfer; same class.
            _moved = True
            _txid, _txts = transaction.transaction_id, transaction.timestamp
            _booked = lambda: _booking(_txid, _txts)

            new_fee_balance = AgentCRUD.get_balance(db, fee_collector_did)
            new_target_balance = AgentCRUD.get_balance(db, request.target_agent_id)

            # Emit TokensTransferred event from TEG side. The treasury endpoint
            # uses the same _emit_treasury_transfer_event helper; we reuse it
            # because this is structurally identical (system → agent).
            import asyncio
            try:
                await _emit_treasury_transfer_event(
                    sender_id=fee_collector_did,
                    receiver_id=request.target_agent_id,
                    amount=str(request.amount),
                    transaction_id=transaction.transaction_id,
                    memo=f"fee_distribute:{request.reason}",
                )
            except Exception as e:
                logger.error(f"[FeeCollectorEventEmit] Schedule failed: {e}")

            log_transaction(logger, "fee_collector_distribute", {
                "transaction_id": transaction.transaction_id,
                "fee_collector_did": fee_collector_did,
                "target_agent_id": request.target_agent_id,
                "amount": str(request.amount),
                "reason": request.reason,
                "new_fee_collector_balance": str(new_fee_balance),
                "new_target_balance": str(new_target_balance),
            })

            logger.info(
                f"FEE DISTRIBUTE: {request.amount} AVT → {request.target_agent_id} "
                f"(reason: {request.reason}, ref: {request.reference_id}, "
                f"tx: {transaction.transaction_id})"
            )

            _resp = FeeCollectorDistributeResponse(
                transaction_id=transaction.transaction_id,
                status="completed",
                amount=request.amount,
                reason=request.reason,
                reference_id=request.reference_id,
                new_fee_collector_balance=new_fee_balance,
                new_target_balance=new_target_balance,
                fee_collector_did=fee_collector_did,
                target_agent_id=request.target_agent_id,
                timestamp=transaction.timestamp,
            )
            _idem_complete(db, idempotency_key, _resp.model_dump(mode="json"))
            return _resp

        except move_ids.NotKnown:
            raise          # 92-CN point 13: the key's record stays as it is; the same key finds the booking later
        except TEGException as e:
            # §POCKETBRIDGE5 W-F (Window B): the transfer committed and a LATER step threw. 92-CN point 13: the finished
            # booking is answered (_booked_answer), in all three branches.
            if _moved:
                return FeeCollectorDistributeResponse(**_booked_answer(db, idempotency_key, "fee_collector_distribute", _booked, e))
            if getattr(e, "status_code", None) != HTTP_409_CONFLICT:
                _idem_fail(db, idempotency_key, {"status_code": getattr(e, "status_code", None), "detail": str(e)})
            raise
        except ValueError as e:
            if _moved:
                return FeeCollectorDistributeResponse(**_booked_answer(db, idempotency_key, "fee_collector_distribute", _booked, e))
            _idem_fail(db, idempotency_key, {"error": str(e)})
            raise TEGException(
                status_code=HTTP_400_BAD_REQUEST,
                error_code=ErrorCode.SYS_INTERNAL_ERROR,
                message=_refused_in_words(e, "Insufficient fee_collector balance", "fee_collector distribute failed"),
                detail=str(e),
            )
        except Exception as e:
            if _moved:
                return FeeCollectorDistributeResponse(**_booked_answer(db, idempotency_key, "fee_collector_distribute", _booked, e))
            _idem_fail(db, idempotency_key, {"error": str(e)})
            logger.error(f"fee_collector distribute failed: {e}", exc_info=True)
            raise TEGException(
                status_code=HTTP_400_BAD_REQUEST,
                error_code=ErrorCode.SYS_INTERNAL_ERROR,
                message="fee_collector distribute failed",
                detail=str(e) if settings.debug else None,
            )


# =============================================================================
# REWARD FUNDING WATERFALL (Phase 2, 2026-05-08)
# =============================================================================
# Policy-driven funding for ALL treasury-funded reward / grant flows.
# Replaces direct calls to /admin/treasury/transfer with a waterfall that
# tries fee_collector first, then treasury, per the configured policy.
#
# system_config key: "reward_funding_waterfall" — JSON dict, e.g.:
#   {
#     "default":              ["fee_collector", "treasury"],
#     "staking_reward":       ["fee_collector", "treasury"],
#     "dispute_compensation": ["fee_collector", "treasury"],
#     "tutorial_grant":       ["treasury"],          // tutorial = treasury-only
#     "achievement":          ["fee_collector"],     // achievement = fee-only
#     ...
#   }
#
# Operators (admin_treasury) configure per-reason policies. Default is
# ["fee_collector", "treasury"] for any reason without an explicit entry.
# Minting (/admin/token/issue) is NEVER auto-invoked — only used by the
# manual /teg/treasury/mint admin button.

DEFAULT_WATERFALL = ["fee_collector", "treasury"]
WATERFALL_POLICY_KEY = "reward_funding_waterfall"


def _get_waterfall_policy(db: Session) -> Dict[str, list]:
    """Read the current per-reason waterfall config from system_config.

    Returns a dict mapping reason → list of source names. Always contains
    a "default" key (falls back to DEFAULT_WATERFALL if not configured).
    """
    import json
    raw = SystemConfigCRUD.get_value(db, WATERFALL_POLICY_KEY)
    if not raw:
        return {"default": list(DEFAULT_WATERFALL)}
    try:
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            logger.warning(f"[Waterfall] Invalid policy in system_config (not dict): {raw!r}")
            return {"default": list(DEFAULT_WATERFALL)}
        if "default" not in parsed:
            parsed["default"] = list(DEFAULT_WATERFALL)
        return parsed
    except json.JSONDecodeError:
        logger.warning(f"[Waterfall] Invalid policy JSON in system_config: {raw!r}")
        return {"default": list(DEFAULT_WATERFALL)}


def _resolve_waterfall_for_reason(db: Session, reason: str) -> list:
    """Resolve the source-order list for a given reason, falling back to default."""
    policy = _get_waterfall_policy(db)
    return list(policy.get(reason, policy.get("default", DEFAULT_WATERFALL)))


class RewardFundingPolicyResponse(BaseModel):
    """Current reward funding waterfall policy."""
    policy: Dict[str, list]
    default_waterfall: list
    valid_sources: list

    class Config:
        json_encoders = {Decimal: lambda v: str(v)}


class RewardFundingPolicyUpdate(BaseModel):
    """Update the reward funding policy. Only "reason → [source...]" pairs.

    Pass `policy` as a full replacement dict; partial updates are not supported
    so the caller's intent is unambiguous. To revert to defaults, send
    `policy: {"default": ["fee_collector", "treasury"]}`.
    """
    policy: Dict[str, list] = Field(
        ...,
        description="Map of reason → ordered source list. Must include 'default' key.",
    )

    @field_validator('policy')
    def validate_policy(cls, v):
        if "default" not in v:
            raise ValueError("policy must include a 'default' key")
        valid_sources = {"fee_collector", "treasury"}
        for reason, sources in v.items():
            if not isinstance(sources, list) or not sources:
                raise ValueError(f"policy[{reason}] must be a non-empty list of source names")
            for s in sources:
                if s not in valid_sources:
                    raise ValueError(
                        f"policy[{reason}] contains invalid source '{s}'. "
                        f"Valid sources: {sorted(valid_sources)}"
                    )
        return v


class RewardFundRequest(BaseModel):
    """Reward funding request — resolves the waterfall internally."""
    target_agent_id: str = Field(..., description="Target agent DID to receive funds")
    amount: Decimal = Field(..., gt=0, description="Amount of AVT to fund")
    reason: str = Field(..., description="Reason — looked up in waterfall policy")
    reference_id: Optional[str] = Field(None, description="External reference (e.g., distribution_id)")

    @field_validator('amount')
    def validate_amount(cls, v):
        if v <= 0:
            raise ValueError("Amount must be positive")
        if v.as_tuple().exponent < -18:
            raise ValueError("Amount has too many decimal places (max 18)")
        return v

    class Config:
        json_encoders = {Decimal: lambda v: str(v)}


class RewardFundLeg(BaseModel):
    """One leg of a waterfall execution — what was drawn from one source."""
    source: str               # "fee_collector" | "treasury"
    source_did: str
    amount: Decimal
    transaction_id: str
    new_source_balance: Decimal

    class Config:
        json_encoders = {Decimal: lambda v: str(v)}


class RewardFundResponse(BaseModel):
    """Reward funding response — describes the waterfall execution."""
    status: str  # "completed" | "exhausted"
    target_agent_id: str
    total_amount: Decimal
    funded_amount: Decimal           # may be < total_amount if exhausted
    shortfall: Decimal               # total_amount - funded_amount
    legs: list                       # list of RewardFundLeg
    new_target_balance: Decimal
    waterfall_used: list             # the resolved policy list for this reason
    reason: str
    reference_id: Optional[str] = None
    timestamp: datetime

    class Config:
        json_encoders = {Decimal: lambda v: str(v)}


@router.get(
    "/reward-funding/policy",
    response_model=RewardFundingPolicyResponse,
    responses={
        403: {"description": "Forbidden — admin auth required"},
    },
)
@log_performance("reward_funding_policy_get")
async def get_reward_funding_policy(
    is_admin: Annotated[bool, Security(verify_admin_token)],
    db: Session = Depends(get_db),
):
    """Get the current reward funding waterfall policy.

    Returns the per-reason policy dict + the canonical default + the list
    of valid source names so the frontend can render the editor UI without
    a second roundtrip.
    """
    policy = _get_waterfall_policy(db)
    return RewardFundingPolicyResponse(
        policy=policy,
        default_waterfall=list(DEFAULT_WATERFALL),
        valid_sources=["fee_collector", "treasury"],
    )


@router.put(
    "/reward-funding/policy",
    response_model=RewardFundingPolicyResponse,
    responses={
        400: {"description": "Bad Request — invalid policy"},
        403: {"description": "Forbidden — admin auth required"},
    },
)
@log_performance("reward_funding_policy_put")
async def put_reward_funding_policy(
    request: RewardFundingPolicyUpdate,
    is_admin: Annotated[bool, Security(verify_admin_token)],
    db: Session = Depends(get_db),
):
    """Update the reward funding waterfall policy (full replacement).

    Validates source names + presence of 'default' before persisting.
    """
    import json
    SystemConfigCRUD.set_value(db, WATERFALL_POLICY_KEY, json.dumps(request.policy))
    db.commit()
    logger.info(f"[Waterfall] Policy updated: {request.policy}")
    return RewardFundingPolicyResponse(
        policy=request.policy,
        default_waterfall=list(DEFAULT_WATERFALL),
        valid_sources=["fee_collector", "treasury"],
    )


# §REWARDRACE: how often one waterfall leg re-reads its source after a concurrent debit drained it under the leg
REWARD_LEG_ATTEMPTS = 3


@router.post(
    "/reward-fund",
    response_model=RewardFundResponse,
    responses={
        400: {"description": "Funding exhausted — neither fee_collector nor treasury can cover the request"},
        403: {"description": "Forbidden — admin auth required"},
    },
)
@log_performance("reward_fund")
async def reward_fund(
    request: RewardFundRequest,
    is_admin: Annotated[bool, Security(verify_admin_token)],
    db: Session = Depends(get_db),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
):
    """Fund a reward via the configured waterfall.

    Resolves the per-reason policy, drains sources in order. Each leg is an
    atomic TransferService.execute_transfer (fee=0). If a source has SOME
    but not enough, it's drained completely and the remainder rolls to the
    next source. If all sources are exhausted, returns 400 with a partial
    funded_amount + shortfall so the caller can decide how to handle it.

    Used by:
      - StakingRewardsService.distribute_rewards_to_agent (replaces issue_tokens)
      - Funding requests admin/approve
      - Dispute compensation mints (now drains pool first)
      - Tutorial / onboarding grants
      - Achievement rewards
    """
    with LogContext(
        logger,
        operation="reward_fund",
        target_agent_id=request.target_agent_id,
        amount=str(request.amount),
        reason=request.reason,
        reference_id=request.reference_id,
    ):
        def _legs_of(rows):
            fee_did = SystemConfigCRUD.get_fee_collection_address(db)
            return [{"source": "fee_collector" if r.sender_agent_id == fee_did else "treasury",
                     "source_did": r.sender_agent_id, "amount": str(r.amount), "transaction_id": r.transaction_id,
                     "new_source_balance": str(AgentCRUD.get_balance(db, r.sender_agent_id))} for r in rows]

        def _booked_whole(rows):
            """92-CN point 13: the answer of a funding whose booked legs add up to the asked amount. Else None."""
            if sum(r.amount for r in rows) != request.amount:
                return None
            return {"_kind": "ok", **RewardFundResponse(
                status="completed", target_agent_id=request.target_agent_id, total_amount=request.amount,
                funded_amount=request.amount, shortfall=Decimal("0"), legs=_legs_of(rows),
                new_target_balance=AgentCRUD.get_balance(db, request.target_agent_id),
                waterfall_used=_resolve_waterfall_for_reason(db, request.reason), reason=request.reason,
                reference_id=request.reference_id, timestamp=max(r.timestamp for r in rows),
            ).model_dump(mode="json")}

        def _booked_part(rows):
            """92-CN: what is booked of a funding that ended before the whole was: that part."""
            return {"_kind": "exhausted", **_reward_partial_content(
                request, _resolve_waterfall_for_reason(db, request.reason), _legs_of(rows), sum(r.amount for r in rows))}

        legs: list = []
        funded = Decimal("0")

        def _after_booking(why):
            """92-CN: a step failed after a leg was booked. The answer is what is booked, all of it or a part, never a
            refusal that says nothing about it."""
            if funded == request.amount:
                booked = [leg["transaction_id"] for leg in legs]
                content = _booked_answer(db, idempotency_key, "reward_fund", lambda: _booked_whole(
                    [row_again(db, TEGTransaction, i) for i in booked]), why)
                return RewardFundResponse(**{k: v for k, v in content.items() if k != "_kind"})
            logger.error(f"[reward_fund] a step failed after {funded} of {request.amount} was booked: "
                         f"{type(why).__name__}: {why}", exc_info=True)
            content = _reward_partial_content(request, waterfall, legs, funded)
            _idem_cache_partial(db, idempotency_key, {"_kind": "exhausted", **content})
            from fastapi.responses import JSONResponse
            return JSONResponse(status_code=HTTP_400_BAD_REQUEST, content=content)

        try:
            _moved = False
            _cached = _idem_claim(db, idempotency_key, "reward_fund",
                                  {"target": request.target_agent_id, "amount": str(request.amount), "reason": request.reason},
                                  answer=_booked_whole, part=_booked_part)
            if _cached is not None:
                _c = {k: v for k, v in _cached.items() if k != "_kind"}
                if _cached.get("_kind") == "exhausted":
                    from fastapi.responses import JSONResponse
                    return JSONResponse(status_code=HTTP_400_BAD_REQUEST, content=_c)
                return RewardFundResponse(**_c)

            waterfall = _resolve_waterfall_for_reason(db, request.reason)
            treasury_did = SystemConfigCRUD.get_treasury_did(db)
            fee_collector_did = SystemConfigCRUD.get_fee_collection_address(db)
            target = AgentCRUD.get_or_create(db, request.target_agent_id)

            remaining = request.amount

            for source in waterfall:
                if remaining <= 0:
                    break

                if source == "fee_collector":
                    sender_did = fee_collector_did
                elif source == "treasury":
                    sender_did = treasury_did
                else:
                    logger.warning(f"[Waterfall] Unknown source '{source}' in policy for {request.reason} — skipping")
                    continue

                _leg_msg = (f"ref:{request.reference_id}|via:{source}"
                            if request.reference_id else f"via:{source}")
                # §REWARDRACE (2026-10-06, agentvault2-09): the balance read below takes no lock, so a funding running
                # at the same moment can drain this source between the read and the leg's debit; execute_transfer
                # then refuses "Insufficient balance" (after its own rollback) and the whole funding used to fail 400
                # although the next source could cover it (measured on sbx-alpha: two 50 fundings 7 ms apart, the
                # second refused while the treasury held plenty). The leg re-reads the source and re-sizes; a source
                # left empty hands the remainder to the next one. The transfer keeps its own sorted lock order (a
                # pre-lock of the source here would take that row out of order and can deadlock against a
                # fee-bearing transfer into the fee collector).
                transaction = None
                leg_amount = Decimal("0")
                for _attempt in range(REWARD_LEG_ATTEMPTS):
                    sender = AgentCRUD.get_or_create(db, sender_did)
                    available = sender.token_balance
                    if available <= 0:
                        break

                    # How much can this source contribute? min(available, remaining)
                    leg_amount = min(available, remaining)
                    try:
                        transaction = TransferService.execute_transfer(
                            db=db,
                            sender_id=sender_did,
                            receiver_id=request.target_agent_id,
                            amount=leg_amount,
                            fee_amount=Decimal("0"),
                            attached_message=_leg_msg,
                            # W-F: the waterfall's journal kind. Prefixed — a reason of
                            # literally "dispute_compensation" tags as
                            # "reward_dispute_compensation", which the exact-match
                            # classifiers file under TRANSIT (a transfer, not a mint).
                            entry_type=f"reward_{request.reason}"[:48],
                            transaction_type=f"reward_fund_{request.reason}"[:50],
                            booked_for=idempotency_key,
                        )
                        break
                    except ValueError as _short:
                        if str(_short) != "Insufficient balance":
                            raise          # the integrity check and anything else: never retried
                        transaction = None
                        logger.warning(f"[RewardFund] {source} moved under the leg (attempt {_attempt + 1}): "
                                       f"read {available}, a concurrent debit left less; re-reading it")
                if transaction is None:
                    continue           # this source is empty now (or kept moving): the next source takes the remainder
                # execute_transfer commits the money atomically (it RAISES before any
                # commit on insufficient balance). The instant it returns COMPLETED a
                # same-key retry must NOT re-run this leg (double-pay), so flip _moved and
                # capture the leg accounting HERE — before the cosmetic label commit below.
                # Previously _moved flipped only AFTER that label commit, leaving a narrow
                # window where committed money read as "not moved" → the except deleted the
                # key → a retry re-paid the leg. Capturing accounting here also means a throw
                # past this point caches an ACCURATE partial (§2026-08-12 sharp-edge fix).
                if transaction.status != TransactionStatus.COMPLETED:
                    # Defensive: the waterfall pre-checks balance so this is unreachable, but
                    # never count a leg whose money did not commit.
                    logger.error(f"[RewardFund] leg via {source} status={transaction.status}; skipped")
                    continue
                _moved = True
                # 92-CN: the leg is counted the moment it is booked, before any read
                leg = {"source": source, "source_did": sender_did, "amount": str(leg_amount),
                       "transaction_id": transaction.transaction_id, "new_source_balance": None}
                legs.append(leg)
                funded += leg_amount
                remaining -= leg_amount
                leg["new_source_balance"] = str(AgentCRUD.get_balance(db, sender_did))

                # Emit TokensTransferred event
                import asyncio
                try:
                    await _emit_treasury_transfer_event(
                        sender_id=sender_did,
                        receiver_id=request.target_agent_id,
                        amount=str(leg_amount),
                        transaction_id=transaction.transaction_id,
                        memo=f"reward_fund:{request.reason}:via_{source}",
                    )
                except Exception as e:
                    logger.error(f"[RewardFund] event emit schedule failed: {e}")

            new_target_balance = AgentCRUD.get_balance(db, request.target_agent_id)
            shortfall = request.amount - funded
            status_str = "completed" if shortfall == 0 else "exhausted"

            log_transaction(logger, "reward_fund", {
                "target_agent_id": request.target_agent_id,
                "amount": str(request.amount),
                "funded_amount": str(funded),
                "shortfall": str(shortfall),
                "reason": request.reason,
                "reference_id": request.reference_id,
                "waterfall_used": waterfall,
                "legs": legs,
                "new_target_balance": str(new_target_balance),
            })

            logger.info(
                f"REWARD FUND: {funded}/{request.amount} AVT → {request.target_agent_id} "
                f"(reason: {request.reason}, status: {status_str}, "
                f"waterfall: {waterfall}, legs: {len(legs)})"
            )

            if status_str == "exhausted":
                # Return 400 BUT include the partial-fund details in the response.
                # Callers that want best-effort partial funding can inspect the
                # response body; callers that want all-or-nothing should treat
                # any 400 as a hard failure (they need to roll back the legs).
                #
                # NOTE: legs ARE already committed at this point — partial state
                # is on chain. Caller must reconcile.
                from fastapi.responses import JSONResponse
                _content = {
                    "status": "exhausted",
                    "target_agent_id": request.target_agent_id,
                    "total_amount": str(request.amount),
                    "funded_amount": str(funded),
                    "shortfall": str(shortfall),
                    "legs": legs,
                    "new_target_balance": str(new_target_balance),
                    "waterfall_used": waterfall,
                    "reason": request.reason,
                    "reference_id": request.reference_id,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "detail": (
                        f"Funding exhausted. Drained {funded} AVT from "
                        f"{[l['source'] for l in legs]}, but {shortfall} AVT "
                        f"could not be sourced from {waterfall}."
                    ),
                }
                # partial legs already committed → cache so a replay never re-pays. V0691 90-SM: nothing at all was paid
                # → the key is freed, so the same payment asked again after the sources were filled is made
                if funded > 0:
                    _idem_complete(db, idempotency_key, {"_kind": "exhausted", **_content}, keep=True)
                else:
                    _idem_fail(db, idempotency_key, {"status_code": HTTP_400_BAD_REQUEST, "detail": _content["detail"]})
                return JSONResponse(status_code=HTTP_400_BAD_REQUEST, content=_content)

            _resp = RewardFundResponse(
                status=status_str,
                target_agent_id=request.target_agent_id,
                total_amount=request.amount,
                funded_amount=funded,
                shortfall=shortfall,
                legs=legs,
                new_target_balance=new_target_balance,
                waterfall_used=waterfall,
                reason=request.reason,
                reference_id=request.reference_id,
                timestamp=datetime.now(timezone.utc),
            )
            _idem_complete(db, idempotency_key, {"_kind": "ok", **_resp.model_dump(mode="json")})
            return _resp

        except move_ids.NotKnown:
            raise          # 92-CN point 13: whether this leg moved is not known: no partial answer, the record stays pending
        except TEGException as e:
            if _moved:
                return _after_booking(e)
            if getattr(e, "status_code", None) != HTTP_409_CONFLICT:
                _idem_fail(db, idempotency_key, {"status_code": getattr(e, "status_code", None), "detail": str(e)})
            raise
        except ValueError as e:
            if _moved:
                return _after_booking(e)
            _idem_fail(db, idempotency_key, {"error": str(e)})
            raise TEGException(
                status_code=HTTP_400_BAD_REQUEST,
                error_code=ErrorCode.SYS_INTERNAL_ERROR,
                message="Payout funding failed",
                detail=str(e),
            )
        except Exception as e:
            if _moved:
                return _after_booking(e)
            _idem_fail(db, idempotency_key, {"error": str(e)})
            logger.error(f"reward_fund failed: {e}", exc_info=True)
            raise TEGException(
                status_code=HTTP_400_BAD_REQUEST,
                error_code=ErrorCode.SYS_INTERNAL_ERROR,
                message="Payout funding failed",
                detail=str(e) if settings.debug else None,
            )


# =============================================================================
# Cross-TEG Treasury Endpoints (one-way: origin TEG → satellite TEGs)
# =============================================================================

class CrossTEGTreasuryDebitRequest(BaseModel):
    """Debit local treasury for outbound cross-TEG transfer."""
    amount: Decimal = Field(..., gt=0, description="Amount to debit from treasury")
    target_teg_id: str = Field(..., description="Destination TEG identifier")
    reason: str = Field(default="cross_teg_fund", description="Reason for debit")
    correlation_id: Optional[str] = Field(None, description="Correlation ID for audit trail")

    @field_validator('amount')
    def validate_amount(cls, v):
        if v <= 0:
            raise ValueError("Amount must be positive")
        return v

    class Config:
        json_encoders = {Decimal: lambda v: str(v)}


class CrossTEGTreasuryCreditRequest(BaseModel):
    """Credit local treasury from inbound cross-TEG transfer."""
    amount: Decimal = Field(..., gt=0, description="Amount to credit to treasury")
    source_teg_id: str = Field(..., description="Source TEG identifier (must be origin TEG)")
    reason: str = Field(default="cross_teg_fund", description="Reason for credit")
    correlation_id: Optional[str] = Field(None, description="Correlation ID for audit trail")

    @field_validator('amount')
    def validate_amount(cls, v):
        if v <= 0:
            raise ValueError("Amount must be positive")
        return v

    class Config:
        json_encoders = {Decimal: lambda v: str(v)}


class CrossTEGTreasuryResponse(BaseModel):
    """Response from cross-TEG treasury operation."""
    transaction_id: str
    status: str
    amount: Decimal
    direction: str  # "debit" or "credit"
    new_treasury_balance: Decimal
    correlation_id: Optional[str] = None
    timestamp: datetime

    class Config:
        json_encoders = {Decimal: lambda v: str(v)}


@router.post(
    "/treasury/external-debit",
    response_model=CrossTEGTreasuryResponse,
    responses={
        400: {"description": "Insufficient treasury balance"},
        403: {"description": "Admin auth required"},
    }
)
@log_performance("treasury_external_debit")
@releases_locks
async def treasury_external_debit(
    request: CrossTEGTreasuryDebitRequest,
    is_admin: Annotated[bool, Security(verify_admin_token)],
    db: Session = Depends(get_db)
):
    """
    Debit local treasury for outbound cross-TEG fund transfer.

    Called by the origin registry (Registry-A) when sending treasury
    funds to a satellite TEG. Deducts from treasury balance and creates
    an auditable transaction record.
    """
    import uuid as _uuid
    with LogContext(logger, operation="treasury_external_debit",
                    amount=str(request.amount), target_teg=request.target_teg_id):
        try:
            treasury_did = SystemConfigCRUD.get_treasury_did(db)
            AgentCRUD.get_or_create(db, treasury_did)
            treasury = lock_profile(db, treasury_did)

            if treasury.token_balance < request.amount:
                raise TEGException(
                    status_code=HTTP_400_BAD_REQUEST,
                    error_code=ErrorCode.SYS_INTERNAL_ERROR,
                    message="Insufficient treasury balance for cross-TEG debit",
                    detail=f"Treasury has {treasury.token_balance} AVT, requested {request.amount} AVT"
                )

            # Debit treasury directly
            treasury.token_balance -= request.amount
            # Keep audited_balance in sync (treasury debit is a legitimate operation)
            treasury.audited_balance = treasury.token_balance

            # Create transaction record for audit
            tx_id = str(_uuid.uuid4())
            transaction = TEGTransaction(
                transaction_id=tx_id,
                sender_agent_id=treasury_did,
                receiver_agent_id=f"cross-teg:{request.target_teg_id}",
                amount=request.amount,
                fee_amount=Decimal("0"),
                status="completed",
                transaction_type=f"cross_teg_outflow_{request.reason}"[:50],
                attached_message=f"Cross-TEG debit → {request.target_teg_id} | corr:{request.correlation_id or 'none'}"
            )
            db.add(transaction)
            db.commit()
            db.refresh(treasury)

            new_balance = treasury.token_balance

            # Emit event for cross-TEG debit
            import asyncio
            try:
                await _emit_treasury_transfer_event(
                    sender_id=treasury_did,
                    receiver_id=f"cross-teg:{request.target_teg_id}",
                    amount=str(request.amount),
                    transaction_id=tx_id,
                    memo=f"cross_teg_debit:{request.reason}"
                )
            except Exception as e:
                logger.error(f"[TreasuryEventEmit] Schedule failed: {e}")

            logger.info(
                f"CROSS-TEG TREASURY DEBIT: {request.amount} AVT → {request.target_teg_id} "
                f"(treasury now: {new_balance}, corr: {request.correlation_id})"
            )

            return CrossTEGTreasuryResponse(
                transaction_id=tx_id,
                status="completed",
                amount=request.amount,
                direction="debit",
                new_treasury_balance=new_balance,
                correlation_id=request.correlation_id,
                timestamp=transaction.timestamp
            )

        except TEGException:
            raise
        except Exception as e:
            logger.error(f"Treasury external debit failed: {e}", exc_info=True)
            raise TEGException(
                status_code=HTTP_400_BAD_REQUEST,
                error_code=ErrorCode.SYS_INTERNAL_ERROR,
                message="Treasury external debit failed",
                detail=str(e) if settings.debug else None
            )


@router.post(
    "/treasury/external-credit",
    response_model=CrossTEGTreasuryResponse,
    responses={
        403: {"description": "Admin auth required"},
    }
)
@log_performance("treasury_external_credit")
@releases_locks
async def treasury_external_credit(
    request: CrossTEGTreasuryCreditRequest,
    http_request: Request,
    is_admin: Annotated[bool, Security(verify_admin_token)],
    _gate: None = Depends(_external_credit_gate),
    db: Session = Depends(get_db)
):
    """
    Credit local treasury from inbound cross-TEG fund transfer.

    Called on a satellite TEG when the origin TEG (TEG-A) sends
    treasury funds. Credits the local treasury balance and creates
    an auditable transaction record.
    """
    # §SECFIX-11 (2026-09-25): RETIRED behind a positive flag. It credits the treasury by the amount the caller states,
    # with a fresh id on every call (no idempotency) and no source check, and any internal identity of any trusted domain
    # passed its auth: a federated peer's registry reached it through this frame's nginx-teg (measured on the sandbox
    # pair: the peer's certificate got as far as body validation). Nothing calls it (the registry has no caller; one
    # legacy Frame A script, scripts/consolidate_dual_teg_profiles.py). Treasury-to-treasury funding is
    # /cross-teg/treasury-fund, which is idempotent on the correlation id and checks its source (§SECFIX-3).
    # TEG_EXTERNAL_CREDIT_ENABLED=true brings it back, for this TEG's own frame only: _external_credit_gate, a dependency,
    # so both answers come before the body is validated.
    import uuid as _uuid
    with LogContext(logger, operation="treasury_external_credit",
                    amount=str(request.amount), source_teg=request.source_teg_id):
        try:
            treasury_did = SystemConfigCRUD.get_treasury_did(db)
            AgentCRUD.get_or_create(db, treasury_did)
            treasury = lock_profile(db, treasury_did)

            # Credit treasury
            treasury.token_balance += request.amount
            # Keep audited_balance in sync (treasury credit is a legitimate operation)
            treasury.audited_balance = treasury.token_balance

            # Create transaction record for audit
            tx_id = str(_uuid.uuid4())
            transaction = TEGTransaction(
                transaction_id=tx_id,
                sender_agent_id=f"cross-teg:{request.source_teg_id}",
                receiver_agent_id=treasury_did,
                amount=request.amount,
                fee_amount=Decimal("0"),
                status="completed",
                transaction_type=f"cross_teg_inflow_{request.reason}"[:50],
                attached_message=f"Cross-TEG credit ← {request.source_teg_id} | corr:{request.correlation_id or 'none'}"
            )
            db.add(transaction)
            db.commit()
            db.refresh(treasury)

            new_balance = treasury.token_balance

            # Emit event for cross-TEG credit
            import asyncio
            try:
                await _emit_treasury_transfer_event(
                    sender_id=f"cross-teg:{request.source_teg_id}",
                    receiver_id=treasury_did,
                    amount=str(request.amount),
                    transaction_id=tx_id,
                    memo=f"cross_teg_credit:{request.reason}"
                )
            except Exception as e:
                logger.error(f"[TreasuryEventEmit] Schedule failed: {e}")

            logger.info(
                f"CROSS-TEG TREASURY CREDIT: {request.amount} AVT ← {request.source_teg_id} "
                f"(treasury now: {new_balance}, corr: {request.correlation_id})"
            )

            return CrossTEGTreasuryResponse(
                transaction_id=tx_id,
                status="completed",
                amount=request.amount,
                direction="credit",
                new_treasury_balance=new_balance,
                correlation_id=request.correlation_id,
                timestamp=transaction.timestamp
            )

        except Exception as e:
            logger.error(f"Treasury external credit failed: {e}", exc_info=True)
            raise TEGException(
                status_code=HTTP_400_BAD_REQUEST,
                error_code=ErrorCode.SYS_INTERNAL_ERROR,
                message="Treasury external credit failed",
                detail=str(e) if settings.debug else None
            )


# =============================================================================
# PB-2 (2026-05-10) — Cross-TEG treasury-fund SENDER (admin-keyed orchestrator)
#
# Architectural intent: this is the registry-orchestrator-callable primitive
# for treasury-to-treasury cross-TEG moves. It performs:
#   1. Local treasury debit (atomic DB).
#   2. mTLS-authed POST to peer's /api/v1/cross-teg/treasury-fund via the
#      existing CrossTEGClientFactory (uses SPIRE certs, prod-routed nginx
#      federation path — zero new nginx config).
#   3. Atomic rollback on peer 4xx (deterministic rejection).
#   4. Leave-pending on peer 5xx / network error (transient — caller retries
#      with same correlation_id; peer idempotency dedups on its side).
#
# Anti-abuse:
#   - Admin Bearer auth required.
#   - Sender/receiver agent_id are HARDCODED to treasury_did and
#     "cross-teg:<source_teg_id>" — caller cannot supply arbitrary endpoints.
#   - Cannot be repurposed for agent-to-agent / market trading bypass.
#   - All calls logged with sender + receiver + correlation + reason for audit.
#
# Fee posture: ARCHITECTURALLY FEE-EXEMPT. Treasury-to-treasury moves are
# internal protocol primitives, not market transactions. Trading-style
# transfers go through TransferService.execute_transfer (regular /teg/transfer)
# which charges fees. Do NOT add fee logic here.
# =============================================================================

class CrossTEGFundSendRequest(BaseModel):
    """Sender-side cross-TEG treasury fund request (registry orchestrator → local TEG)."""
    amount: Decimal = Field(..., gt=0, description="AVT to send to peer treasury")
    target_teg_id: str = Field(..., description="Target TEG identifier (must resolve via PARTNER_TEGS or target_url override)")
    target_url: Optional[str] = Field(None, description="Optional override for target TEG mTLS URL (e.g., https://nginx-federation:8443)")
    correlation_id: str = Field(..., description="Idempotency anchor — used as TEGTransaction.transaction_id on both sides")
    reason: str = Field(default="cross_teg_fund", max_length=64,   # V0688 87-FU: the row's message (column of 256) holds it with the target and the id
                        description="Reason tag for audit trail")

    @field_validator('amount')
    def validate_amount(cls, v):
        if v <= 0:
            raise ValueError("Amount must be positive")
        return v

    class Config:
        json_encoders = {Decimal: lambda v: str(v)}


class CrossTEGFundSendResponse(BaseModel):
    """Sender-side cross-TEG treasury fund response."""
    transaction_id: str
    status: str  # "completed" | "rolled_back" | "pending_uncertain"
    amount: Decimal
    direction: str = "debit"
    new_treasury_balance: Decimal
    correlation_id: str
    target_teg_id: str
    timestamp: datetime
    peer_response: Optional[Dict] = None

    class Config:
        json_encoders = {Decimal: lambda v: str(v)}


@router.post(
    "/treasury/cross-teg-fund-send",
    response_model=CrossTEGFundSendResponse,
    responses={
        400: {"description": "Bad request (insufficient balance, unknown peer, invalid amount)"},
        403: {"description": "Admin auth required"},
        409: {"description": "Pending state conflict — same correlation_id mid-flight"},
        502: {"description": "Peer rejected (deterministic; local debit rolled back)"},
        503: {"description": "Peer unreachable / 5xx (transient; local debit pending, caller may retry with same correlation_id)"},
    }
)
@log_performance("treasury_cross_teg_fund_send")
@releases_locks
async def treasury_cross_teg_fund_send(
    request: CrossTEGFundSendRequest,
    is_admin: Annotated[bool, Security(verify_admin_token)],
    db: Session = Depends(get_db),
):
    """PB-2 (2026-05-10): Sender-side cross-TEG treasury fund — admin orchestrator entry point.

    Flow:
      1. Idempotency: existing completed TEGTransaction → return idempotent success.
      2. Pre-flight: resolve target URL via PARTNER_TEGS or override, check balance.
      3. Phase 1: insert TEGTransaction(status='pending') + debit local treasury → commit.
      4. Phase 2: mTLS call peer's /api/v1/cross-teg/treasury-fund via CrossTEGClientFactory.
      5. Phase 3a (peer 200): update TEGTransaction → 'completed' → commit. Emit event.
      6. Phase 3b (peer 4xx): re-credit treasury + mark TEGTransaction 'reversed' → 502.
      7. Phase 3c (peer 5xx / network): leave 'pending' (transient — caller retries with same
         correlation_id; peer idempotency dedups; local commits on next attempt).
    §OPPROV (2026-09-27), a retry (the drain of an operator purge depends on it): the correlation id is bound to the
    amount and partner its row was first sent with (anything else is 409, nothing sent); resuming a 'pending' or
    'failed' row debits nothing, so it skips the balance check; and a 4xx on a resume is 409 with NO re-credit, the row
    left pending, because the first attempt may have landed (tests/test_fund_send_resume.py).
    """
    import uuid as _uuid
    import asyncio
    from ...core.cross_teg.client import CrossTEGClient
    # Local imports to avoid circular dependency at module load
    from ..cross_teg_router import resolve_partner_url, teg_client_factory

    correlation_id = request.correlation_id
    target_teg_id = request.target_teg_id

    with LogContext(
        logger,
        operation="treasury_cross_teg_fund_send",
        amount=str(request.amount),
        target_teg=target_teg_id,
        correlation_id=correlation_id,
    ):
        # ── Step 0: Idempotency replay check ──
        existing_tx = db.query(TEGTransaction).filter(
            TEGTransaction.transaction_id == correlation_id
        ).first()

        # §OPPROV (2026-09-27): a correlation id names ONE send, so a retry must name what its row was first sent with.
        # A resume paid the peer the REQUEST's amount and target, not the row's: a retry naming another amount moved a
        # value the ledger never debited, and one naming another partner paid a second peer for one debit; a replay of a
        # completed id with another amount was answered "completed" though nothing of it moved. Refused, nothing sent.
        if existing_tx is not None:
            _first_target = f"cross-teg:{target_teg_id}"
            if (existing_tx.receiver_agent_id != _first_target
                    or Decimal(str(existing_tx.amount)) != Decimal(str(request.amount))):
                logger.error(
                    f"[CROSS-TEG-FUND-SEND] REFUSED corr={correlation_id}: first sent as {existing_tx.amount} to "
                    f"{existing_tx.receiver_agent_id} ({existing_tx.status}); this request names {request.amount} to "
                    f"{_first_target}"
                )
                raise TEGException(
                    status_code=409,
                    error_code=ErrorCode.SYS_INTERNAL_ERROR,
                    message="Cross-TEG fund-send conflict: this correlation id was first used for a different send",
                    detail=(
                        f"correlation_id={correlation_id} was first sent as {existing_tx.amount} to "
                        f"{existing_tx.receiver_agent_id} (now {existing_tx.status}); this request names "
                        f"{request.amount} to {_first_target}. Nothing was sent; a different send takes a new id."
                    ),
                )

        def _prior_success(row):
            # True idempotent replay: peer + local both succeeded last time.
            cur_balance = AgentCRUD.get_balance(db, SystemConfigCRUD.get_treasury_did(db))
            logger.info(
                f"[CROSS-TEG-FUND-SEND] IDEMPOTENT replay corr={correlation_id} → returning prior success"
            )
            return CrossTEGFundSendResponse(
                transaction_id=correlation_id,
                status="completed",
                amount=row.amount,
                direction="debit",
                new_treasury_balance=cur_balance,
                correlation_id=correlation_id,
                target_teg_id=target_teg_id,
                timestamp=row.timestamp,
                peer_response=None,
            )

        def _sent():
            # the send's own record, under its row lock: whoever takes it and the treasury takes it first
            return locking(db, db.query(TEGTransaction).filter(TEGTransaction.transaction_id == correlation_id)).first()

        if existing_tx is not None and existing_tx.status == "completed":
            return _prior_success(existing_tx)

        # ── Step 1: Resolve target URL (PARTNER_TEGS or caller override) ──
        # The partner rule (2026-10-17): an override is the address of this one send and adds no partner (it used to add
        # the target, so a provisioning fund made the operator a partner of its frame's TEG as a side effect).
        try:
            target_url = resolve_partner_url(target_teg_id, request.target_url)
        except KeyError:
            raise TEGException(
                status_code=HTTP_400_BAD_REQUEST,
                error_code=ErrorCode.SYS_INTERNAL_ERROR,
                message=f"Unknown partner TEG: {target_teg_id}",
                detail=f"Not in PARTNER_TEGS config and no target_url override provided. correlation_id={correlation_id}",
            )

        if teg_client_factory is None:
            raise TEGException(
                status_code=HTTP_400_BAD_REQUEST,
                error_code=ErrorCode.SYS_INTERNAL_ERROR,
                message="Cross-TEG client factory not initialized (CROSS_TEG_ENABLED=false?)",
            )

        # ── Step 2: Pre-flight — balance check (a send that DEBITS) + Phase 1 atomic local debit ──
        # §OPPROV (2026-09-27): a resume ('pending', or 'failed' = written down by the stale-outflow sweeper) debits
        # nothing: its debit stands from the first attempt. It met the balance check all the same, so an operator purge's
        # drain, which sends the treasury's whole balance, could never resume its own stalled send: the treasury read 0
        # (its own debit) < the amount, and the value stayed in transit.
        treasury_did = SystemConfigCRUD.get_treasury_did(db)
        AgentCRUD.get_or_create(db, treasury_did)
        # V0688 88-OS: of two retries of one id the second decides from what the first left. Read before the treasury's
        # lock, both saw a reversed send and both debited it.
        if existing_tx is not None:
            existing_tx = _sent()
            if existing_tx.status == "completed":
                return _prior_success(existing_tx)
        treasury = lock_profile(db, treasury_did)
        resuming = existing_tx is not None and existing_tx.status in ("pending", "failed")

        if not resuming and treasury.token_balance < request.amount:
            raise TEGException(
                status_code=HTTP_400_BAD_REQUEST,
                error_code=ErrorCode.SYS_INTERNAL_ERROR,
                message="Insufficient treasury balance for cross-TEG fund-send",
                detail=(
                    f"Treasury has {treasury.token_balance} AVT, requested {request.amount} AVT. "
                    f"Mint-on-demand is the registry orchestrator's responsibility — call /admin/token/issue first."
                ),
            )

        # Insert pending TEGTransaction OR resume existing pending/reversed
        if existing_tx is None:
            treasury.token_balance -= request.amount
            treasury.audited_balance = treasury.token_balance
            tx = TEGTransaction(
                transaction_id=correlation_id,
                sender_agent_id=treasury_did,
                receiver_agent_id=f"cross-teg:{target_teg_id}",
                amount=request.amount,
                fee_amount=Decimal("0"),  # treasury-to-treasury fee-exempt by design
                status="pending",
                transaction_type=f"cross_teg_outflow_{request.reason}"[:50],
                attached_message=(
                    f"Cross-TEG fund-send → {target_teg_id} | corr:{correlation_id} | reason:{request.reason}"
                ),
            )
            db.add(tx)
        elif existing_tx.status in ("pending", "failed"):
            # 'failed' here means the stale-outflow sweeper wrote the row down
            # (status-only — it never re-credits), so the debit still stands and
            # a retry must NOT re-debit; it just re-attempts delivery, exactly
            # like 'pending'. Without this the `else` below would 409 and the
            # sweeper would silently make swept transfers unretryable.
            logger.warning(
                f"[CROSS-TEG-FUND-SEND] resuming {existing_tx.status} tx corr={correlation_id} — "
                f"prior peer call may have succeeded; relying on peer idempotency"
            )
            existing_tx.status = "pending"
            tx = existing_tx
        elif existing_tx.status == "reversed":
            # Caller is explicitly retrying after a prior rollback. Re-debit + flip back.
            # Was compared against "rolled_back", a value the enum cannot hold, so this
            # branch was unreachable and a retry fell through to the 409 below. (2026-07-29)
            logger.warning(
                f"[CROSS-TEG-FUND-SEND] retry after reversed corr={correlation_id} — re-debiting"
            )
            treasury.token_balance -= request.amount
            treasury.audited_balance = treasury.token_balance
            existing_tx.status = "pending"
            tx = existing_tx
        else:
            # Unknown status — fail safe
            raise TEGException(
                status_code=409,
                error_code=ErrorCode.SYS_INTERNAL_ERROR,
                message=f"Cross-TEG-fund-send conflict: unexpected tx status '{existing_tx.status}'",
            )

        try:
            db.commit()
        except Exception as e:
            db.rollback()
            logger.error(f"[CROSS-TEG-FUND-SEND] local commit failed: {e}", exc_info=True)
            raise TEGException(
                status_code=HTTP_400_BAD_REQUEST,
                error_code=ErrorCode.SYS_INTERNAL_ERROR,
                message="Local treasury debit commit failed",
                detail=str(e) if settings.debug else None,
            )

        # ── Step 3: Phase 2 — mTLS call to peer ──
        client = teg_client_factory.get_client(target_teg_id, target_url)
        peer_result = None
        peer_status_code = None
        peer_error_text = None

        try:
            peer_result = await client.treasury_fund(
                amount=str(request.amount),
                source_teg_id=settings.teg_id,
                correlation_id=correlation_id,
                reason=request.reason,
            )
        except Exception as call_err:
            # Detect 4xx vs 5xx via the underlying httpx exception (CrossTEGClient raises raw).
            import httpx as _httpx
            err_msg = str(call_err)[:500]
            if isinstance(call_err, _httpx.HTTPStatusError):
                peer_status_code = call_err.response.status_code
                try:
                    peer_error_text = call_err.response.text[:500]
                except Exception:
                    peer_error_text = err_msg
            else:
                # Network / timeout / unknown — treat as 5xx transient
                peer_error_text = err_msg

            if peer_status_code is not None and 400 <= peer_status_code < 500 and resuming:
                # §OPPROV (2026-09-27): a 4xx on a RESUME is not a rejection of the send it resumes. The first attempt's
                # outcome is unknown (that is why the row is pending), and the receiver answers a replayed id with its
                # prior success only after its own caller checks: a check that changed since the first attempt (an
                # operator's certificate that expired after its revoke is answered 400 by nginx before any TEG sees the
                # call) refuses a send the peer may already have credited. Re-crediting here would then pay twice. The
                # row stays pending and the treasury debited, for whoever can read the peer to settle.
                logger.error(
                    f"[CROSS-TEG-FUND-SEND] peer {target_teg_id} answered {peer_status_code} to a RESUMED send "
                    f"corr={correlation_id}: NOT re-credited (the first attempt may have landed); the row stays pending"
                )
                raise TEGException(
                    status_code=409,
                    error_code=ErrorCode.SYS_INTERNAL_ERROR,
                    message=(f"Peer TEG refused a resumed send (HTTP {peer_status_code}): not re-credited, because "
                             f"the first attempt may have landed; the send stays pending"),
                    detail=(peer_error_text or "")[:300],
                )
            if peer_status_code is not None and 400 <= peer_status_code < 500:
                # Phase 3b: deterministic peer rejection → rollback local debit
                logger.error(
                    f"[CROSS-TEG-FUND-SEND] peer {target_teg_id} REJECTED {peer_status_code}: {peer_error_text}"
                )
                # Re-credit treasury (Vector C compensation)
                # The record first, then the treasury (the one order), and only a send that still holds its debit is paid
                # back (V0688 88-OS).
                tx_after = _sent()
                if tx_after is not None and tx_after.status == "completed":
                    return _prior_success(tx_after)          # another attempt of this id landed meanwhile
                if tx_after is None or tx_after.status != "reversed":
                    treasury_after_rollback = lock_profile(db, treasury_did)
                    treasury_after_rollback.token_balance += request.amount
                    treasury_after_rollback.audited_balance = treasury_after_rollback.token_balance
                if tx_after is not None and tx_after.status != "reversed":
                    # MUST be a member of the transactionstatus PG enum
                    # (pending|completed|failed|reversed). Writing a non-member
                    # ("rolled_back") raised InvalidTextRepresentation on the
                    # commit below, which ALSO discarded the treasury re-credit
                    # staged above — stranding the debit in transit and masking
                    # the peer's real 4xx behind a 500. (2026-07-29)
                    tx_after.status = "reversed"
                    # attached_message is VARCHAR(256): the appended peer error
                    # overflowed it and raised StringDataRightTruncation on the
                    # commit below — the SAME failure mode as the enum bug above,
                    # discarding the re-credit. Truncate so the compensation can
                    # always commit; the full peer error is already in the log.
                    _msg = (
                        (tx_after.attached_message or "")
                        + f" | ROLLBACK after peer 4xx: {peer_error_text}"
                    )
                    tx_after.attached_message = _msg[:256]
                db.commit()

                raise TEGException(
                    status_code=502,
                    error_code=ErrorCode.SYS_INTERNAL_ERROR,
                    message=f"Peer TEG rejected (rolled back): HTTP {peer_status_code}",
                    detail=peer_error_text[:300],
                )
            else:
                # Phase 3c: peer 5xx / network → leave pending (transient)
                logger.warning(
                    f"[CROSS-TEG-FUND-SEND] peer {target_teg_id} TRANSIENT failure "
                    f"(status={peer_status_code}, err={peer_error_text}) — leaving tx pending; "
                    f"caller may retry with same correlation_id"
                )
                raise TEGException(
                    status_code=503,
                    error_code=ErrorCode.SYS_INTERNAL_ERROR,
                    message="Peer TEG unreachable or 5xx (status uncertain — retry-safe)",
                    detail=peer_error_text[:300],
                )

        # ── Step 4: Phase 3a — peer success → mark completed ──
        # 89-HC: under the record's lock, so it sees what another attempt of this id did meanwhile
        tx_completed = _sent()
        if tx_completed is not None:
            if tx_completed.status == "reversed":
                # another attempt was refused and returned the debit, and this one was accepted: the debit is taken again
                logger.warning(f"[CROSS-TEG-FUND-SEND] corr={correlation_id}: accepted after another attempt's refusal "
                               f"returned the debit; debiting {request.amount} again")
                treasury_again = lock_profile(db, treasury_did)
                treasury_again.token_balance -= request.amount
                treasury_again.audited_balance = treasury_again.token_balance
            tx_completed.status = "completed"
            # Same VARCHAR(256) ceiling as the rollback path: on a retry the
            # message already carries the prior ROLLBACK note, so appending
            # peer_tx overflowed and the commit failed AFTER the peer had
            # already taken the money — leaving a settled transfer recorded as
            # 'pending'. Truncate so the status can always be written.
            _cmsg = (
                (tx_completed.attached_message or "")
                + f" | peer_tx:{peer_result.get('transaction_id', 'unknown')[:60]}"
            )
            tx_completed.attached_message = _cmsg[:256]
        db.commit()

        # ── Step 5: Emit TokensTransferred event (fire-and-forget) ──
        try:
            await _emit_treasury_transfer_event(
                sender_id=treasury_did,
                receiver_id=f"cross-teg:{target_teg_id}",
                amount=str(request.amount),
                transaction_id=correlation_id,
                memo=f"cross_teg_treasury_fund_send:{request.reason}",
            )
        except Exception as e:
            logger.error(f"[CROSS-TEG-FUND-SEND] event schedule failed: {e}")

        # Refresh treasury balance for response
        new_balance = AgentCRUD.get_balance(db, treasury_did)

        logger.info(
            f"CROSS-TEG-FUND-SEND SUCCESS: {request.amount} AVT → {target_teg_id} "
            f"(treasury now: {new_balance}, corr: {correlation_id})"
        )

        return CrossTEGFundSendResponse(
            transaction_id=correlation_id,
            status="completed",
            amount=request.amount,
            direction="debit",
            new_treasury_balance=new_balance,
            correlation_id=correlation_id,
            target_teg_id=target_teg_id,
            timestamp=tx_completed.timestamp if tx_completed else datetime.now(timezone.utc),
            peer_response=peer_result,
        )


# ─────────────────────────────────────────────────────────────────────────
# Cross-Frame FX — reserve-leg primitive (WS-D, 2026-06-02)
#
# A single admin move the source registry's FX swap orchestrator uses to
# settle ONE leg of a cross-frame swap:
#   • agent       → fx_reserve     (source lock)
#   • fx_reserve  → recipient      (destination credit)
#   • fx_reserve  → fee_collector  (destination fee)
#   • fx_reserve  → agent          (compensation / refund)
# Hard constraint: the fx_reserve system account MUST be one side → this
# endpoint can only move value into/out of the FX reserve, never drain an
# arbitrary agent. Floor-aware (won't take the reserve below `floor`) +
# idempotent (dedup on idempotency_key). The ledger move is the standard
# execute_transfer (fee=0, exact) → emits LedgerBalanceChanged(kind=transfer)
# → transit_net → per-frame Δ=0 by construction (a transfer nets to zero).
# Used by routers/teg_integration._fx_cross_currency_swap on the registry.
# ─────────────────────────────────────────────────────────────────────────

_FX_RESERVE_DID = "did:theprotocol:teg_system_fx_reserve"


class FxMoveRequest(BaseModel):
    from_did: str = Field(..., description="Source DID, or sentinel @fx_reserve/@fee_collector/@treasury")
    to_did: str = Field(..., description="Target DID, or sentinel @fx_reserve/@fee_collector/@treasury")
    amount: Decimal = Field(..., gt=0)
    reason: str = Field("fx_swap", max_length=48)
    idempotency_key: str = Field(..., min_length=8, max_length=128)
    floor: Optional[Decimal] = Field(default=None, ge=0)
    # V0686 86-TX: the reservation this move is the payout of (a partner root's frame only, core/fx_reservations)
    reservation_id: Optional[str] = Field(default=None, pattern=r"^[A-Za-z0-9_-]{8,64}$")


class FxMoveResponse(BaseModel):
    transaction_id: str
    status: str
    from_did: str
    to_did: str
    amount: Decimal
    from_balance: Decimal
    to_balance: Decimal
    idempotent_replay: bool = False


class FxMoveExecution(BaseModel):
    """V0678 78-HS: one execution the TEG holds under an fx/move leg's key."""
    transaction_id: str
    status: str                       # completed | pending | failed (TransactionStatus)
    from_did: str                     # "@fx_reserve" / "@fee_collector" for the system accounts, as fx/move names them
    to_did: str
    amount: Decimal
    timestamp: Optional[str] = None


class FxMoveRead(BaseModel):
    idempotency_key: str
    executions: List[FxMoveExecution]
    moved: bool                       # an execution under the key COMPLETED: the leg moved
    in_flight: bool                   # one is PENDING: its outcome is not known yet


_FX_KEY_MAX = 128


class FxMoveOutcomeRequest(BaseModel):
    idempotency_key: str


def _fx_key(raw: str) -> str:
    key = (raw or "").strip()
    if not key or len(key) > _FX_KEY_MAX:
        raise TEGException(status_code=HTTP_422_UNPROCESSABLE_ENTITY, error_code=ErrorCode.VALIDATION_INVALID_INPUT,
                           message=f"an fx/move key is 1 to {_FX_KEY_MAX} characters")
    return key


def _fx_leg_rows(db: Session, key: str) -> list:
    return (db.query(TEGTransaction)
            .filter(TEGTransaction.attached_message == f"fxref:{key}")
            .order_by(TEGTransaction.timestamp.asc())
            .all())


def _fx_leg_said(key: str, rows: list) -> FxMoveRead:
    aliases = {_FX_RESERVE_DID: "@fx_reserve"}

    def _named(did: Optional[str]) -> str:
        return aliases.get(did or "", did or "")

    def _status(st: Any) -> str:
        return str(getattr(st, "value", st) or "").lower()

    executions = [FxMoveExecution(transaction_id=str(r.transaction_id), status=_status(r.status), from_did=_named(r.sender_agent_id),
                                  to_did=_named(r.receiver_agent_id), amount=Decimal(str(r.amount)),
                                  timestamp=r.timestamp.isoformat() if r.timestamp else None) for r in rows]
    return FxMoveRead(idempotency_key=key, executions=executions,
                      moved=any(e.status == "completed" for e in executions),
                      in_flight=any(e.status == "pending" for e in executions))


def _made_by(db: Session, key: str) -> Optional[str]:
    """The trust domain fx_peer_moves names for the move under `key`; 503 when that record cannot be read."""
    try:
        return fx_peers.recorded_by(db, key)
    except Exception as exc:  # noqa: BLE001  fail closed
        db.rollback()
        logger.error(f"[TEG-FX-PEER] the record of key {key[:40]} could not be read: {type(exc).__name__}")
        raise TEGException(status_code=503, error_code=ErrorCode.SYS_DATABASE_ERROR,
                           message="fx/move: the frame that made the move under this key could not be read. Try again shortly.")


@router.post("/fx/move/outcome", response_model=FxMoveRead)
async def fx_move_outcome(
    request: FxMoveOutcomeRequest,
    is_admin: Annotated[bool, Security(verify_admin_token)],
    db: Session = Depends(get_db),
    http_request: Request = None,
):
    """91-SI: what became of the fx/move leg under a key, answered to whoever asked for that leg. A frame whose exchange was cut
    between its lock and its credit reads the credit here, on the other frame's TEG, before it returns anything.

    Another frame (a peer TEG_FX_PEERS names, or a partner root's frame) hears only about its own move (fx_peer_moves); a key
    that holds somebody else's is refused, and a key that holds nothing answers that nothing is under it. This frame's own callers
    may ask about any key. A leg whose process stopped while it was pending is written down first, as POST /fx/move under the key
    does (core/move_replay.write_down_stale says why that moves nothing), so "in flight" does not stand for ever.
    Nothing moves here."""
    key = _fx_key(request.idempotency_key)
    peer = fx_peers.peer_of(http_request)
    asking = _partner_caller_domain(http_request) or (peer[0] if peer else None)
    rows = _fx_leg_rows(db, key)
    if asking and rows and _made_by(db, key) != asking:
        logger.warning(f"[TEG-FX-PEER] REFUSED fx/move/outcome for {asking}: key {key[:40]} names another frame's move")
        raise TEGException(status_code=403, error_code=ErrorCode.AUTH_INSUFFICIENT_PERMISSIONS,
                           message="fx/move: the move under this key is not this frame's")
    if any(r.status == TransactionStatus.PENDING for r in rows) and write_down_stale(db, [f"fxref:{key}"]):
        db.commit()
        rows = _fx_leg_rows(db, key)
    return _fx_leg_said(key, rows)


@router.get("/fx/move/{idempotency_key}", response_model=FxMoveRead)
async def fx_move_read(
    idempotency_key: str,
    is_admin: Annotated[bool, Security(verify_admin_token)],
    db: Session = Depends(get_db),
):
    """V0678 78-HS: what this TEG holds under ONE fx/move leg's idempotency key (its transactions under fxref:<key>), and
    nothing else: one SELECT, no write, no balance read, no event. A registry closing a held swap dead letter reads each
    of its legs here (the replay of POST /fx/move under a key is no read: on a leg that never ran it runs the leg).
    Admin-gated as the TEG's admin reads are (the registry's own identity over mTLS)."""
    key = _fx_key(idempotency_key)
    return _fx_leg_said(key, _fx_leg_rows(db, key))


@router.post("/fx/move", response_model=FxMoveResponse)
async def fx_move(
    request: FxMoveRequest,
    is_admin: Annotated[bool, Security(verify_admin_token)],
    db: Session = Depends(get_db),
    http_request: Request = None,
):
    """Move value into/out of the FX reserve for ONE leg of a cross-frame swap (WS-D).

    V0682 82-S1 (D32 B): a peer frame (another trusted domain, named in TEG_FX_PEERS) may only move units out of the
    reserve, to an agent or the fee collector, up to its cap per 24 hours (core/fx_peers). This frame's own callers are
    unchanged.

    V0685 85-B2: a partner root's frame (core/partner_fence) moves only while this TEG's live copy of its registry's
    partner list is fresh and names it; a replay of a move it already made is answered first, so a swap in flight
    settles. It is answered about a key only when the move under it is its own (fx_peer_moves), and it pays only an
    account this TEG already holds: a receiver with no account here is refused before anything moves, so the paying frame
    refunds its first leg.

    V0686 86-TX: a move may name the reservation it pays (core/fx_reservations): to its payee, once, in the room kept for
    it. Such a move of a partner root's frame also runs while the treaty winds down, up to the reservation's amount;
    every other new move is refused then, and all of them once the treaty has ended."""
    def _resolve(did: str) -> str:
        d = (did or "").strip()
        if d == "@fx_reserve":
            return _FX_RESERVE_DID
        if d == "@fee_collector":
            return SystemConfigCRUD.get_fee_collection_address(db)
        if d == "@treasury":
            return SystemConfigCRUD.get_treasury_did(db)
        return d

    from_did = _resolve(request.from_did)
    to_did = _resolve(request.to_did)

    if _FX_RESERVE_DID not in (from_did, to_did):
        raise TEGException(
            status_code=HTTP_400_BAD_REQUEST,
            error_code=ErrorCode.VALIDATION_INVALID_INPUT,
            message="fx/move requires the fx_reserve system account on one side",
        )
    if from_did == to_did:
        raise TEGException(
            status_code=HTTP_400_BAD_REQUEST,
            error_code=ErrorCode.VALIDATION_INVALID_INPUT,
            message="fx/move from_did and to_did must differ",
        )

    # V0682 82-S1 (D32 B): a peer frame's move goes only out of the reserve, to an agent or the fee collector
    peer = fx_peers.peer_of(http_request)
    if peer is not None:
        why = fx_peers.shape_refusal(from_did, to_did, reserve=_FX_RESERVE_DID,
                                     fee_collector=SystemConfigCRUD.get_fee_collection_address(db),
                                     treasury=SystemConfigCRUD.get_treasury_did(db))
        if why:
            fx_peers.refuse_shape(peer, why)

    ref = f"fxref:{request.idempotency_key}"
    _partner_td = _partner_caller_domain(http_request)
    if request.reservation_id and not _partner_td:   # a partner's frame moves only out of the reserve (its shape, above)
        raise TEGException(status_code=403, error_code=ErrorCode.AUTH_INSUFFICIENT_PERMISSIONS,
                           message="fx/move: only a partner root's frame pays out of the reserve under a reservation; "
                                   "nothing was moved")

    def _replay(txn: TEGTransaction) -> FxMoveResponse:
        # D6-808: a replay is answered from the row the key names, and only when this request is that row's move; a
        # different move under the same key is refused (core/move_replay.py). Both callers below: the lookup and the
        # concurrent attempt's winner.
        if not same_move(txn, from_did, to_did, request.amount):
            raise refuse_other_move("fx/move", request.idempotency_key, txn, from_did, to_did, request.amount)
        return FxMoveResponse(
            transaction_id=txn.transaction_id,
            status="completed",
            from_did=txn.sender_agent_id,
            to_did=txn.receiver_agent_id,
            amount=Decimal(str(txn.amount)),
            from_balance=AgentCRUD.get_balance(db, txn.sender_agent_id),
            to_balance=AgentCRUD.get_balance(db, txn.receiver_agent_id),
            idempotent_replay=True,
        )

    # Idempotency: replay a prior COMPLETED move with the same key (no re-move).
    # §2026-06-13 (fxref hardening, mirrors the exref backstop): a plain lookup
    # protects sequential retries but NOT concurrent/queued ones — under a TEG
    # pool-lock convoy a timed-out attempt can still commit later while the retry
    # lookup-misses and fires again. The status filter matters: a FAILED row moved
    # no money and must NOT satisfy the replay (the caller's retry must re-execute);
    # a PENDING row is mid-flight — too recent → tell the caller to retry; stale →
    # the process died between create_transfer and the balance commit (no money
    # moved), write it down to failed so the key frees up. uq_teg_tx_fxref_live
    # (migration 0006) is the real backstop for the concurrent case below.
    rows = (
        db.query(TEGTransaction)
        .filter(TEGTransaction.attached_message == ref)
        .order_by(TEGTransaction.timestamp.desc())
        .all()
    )
    if _partner_td and rows:
        # V0685 85-B2: before anything about a key is answered to a partner root's frame, the move under it must be its own
        _refuse_unless_partners_own(db, _partner_td, request.idempotency_key)
    completed = next((r for r in rows if r.status == TransactionStatus.COMPLETED), None)
    if completed is not None:
        return _replay(completed)
    pending = next((r for r in rows if r.status == TransactionStatus.PENDING), None)
    if pending is not None:
        if not write_down_stale(db, [ref]):
            raise TEGException(
                status_code=HTTP_409_CONFLICT,
                error_code=ErrorCode.VALIDATION_INVALID_INPUT,
                message="fx/move leg in flight for this idempotency key — retry shortly",
            )
        db.commit()

    # V0685 85-B2: a new move of a partner root's frame needs that frame active on the registry's live partner list
    # V0685 85-B3: and no stop the registry placed after a withdrawal (core/partner_stop)
    # V0686 86-TX: while the treaty winds down, a move that names its reservation still runs
    _winding_down = False
    if _partner_td:
        _standing, _why = fx_reservations.standing(db, _partner_caller(http_request))
        _winding_down = _standing == fx_reservations.WINDING_DOWN
        if _standing != fx_reservations.ACTIVE and not (_winding_down and request.reservation_id):
            _refuse_partner(_partner_td, "fx/move", _why, "nothing was moved")

    # §LEDGERGATE: money INTO the reserve starts a movement (a swap's first leg, the keeper's top-up) and waits for a
    # ledger that can record it; a leg OUT of the reserve finishes a swap already paid for and always runs.
    if to_did == _FX_RESERVE_DID:
        await require_ledger("/api/v1/admin/fx/move")

    # V0682 82-S1: a suspended agent source moves nothing (core/suspension). A completed move's replay answered above;
    # a system account (the reserve, the fee collector, the treasury) is never suspended.
    if not is_system_account(from_did) and from_did != SystemConfigCRUD.get_treasury_did(db):
        refuse_if_suspended(db, from_did, "/api/v1/admin/fx/move")
        # V0682 82-FH: nor does a held one (core/funds_hold)
        _funds_hold.refuse_if_held(db, from_did, "/api/v1/admin/fx/move", debit=request.amount)

    # V0685 85-B2: a partner root's frame pays only an account this TEG holds (it pays out of the reserve to an agent or to
    # the fee collector): a receiver with no account here, a mistyped DID, is refused before anything is recorded or moved
    if _partner_td and to_did != SystemConfigCRUD.get_fee_collection_address(db) and (
            db.query(AgentTEGProfile.agent_id).filter(AgentTEGProfile.agent_id == to_did).first() is None):
        logger.warning(f"[TEG-PARTNER] REFUSED fx/move for {_partner_td}: the receiver holds no account here")
        raise TEGException(status_code=HTTP_404_NOT_FOUND, error_code=ErrorCode.BIZ_AGENT_NOT_FOUND,
                           message="fx/move: the receiver holds no account on this TEG; nothing was moved")

    # Ensure both accounts exist (system rows are ordinary profiles).
    AgentCRUD.get_or_create(db, from_did)
    AgentCRUD.get_or_create(db, to_did)

    # Solvency / floor, only meaningful when the reserve is the SOURCE. Asked here to refuse early; the transfer asks
    # again under the row's lock (89-HC), where another move cannot get in between.
    floor_under_lock: Dict[str, Decimal] = {}
    if from_did == _FX_RESERVE_DID:
        reserve_bal = AgentCRUD.get_balance(db, _FX_RESERVE_DID)
        floor = request.floor if request.floor is not None else Decimal("0")
        floor_under_lock["min_balance"] = floor
        if (reserve_bal - request.amount) < floor:
            raise TEGException(
                status_code=HTTP_400_BAD_REQUEST,
                error_code=ErrorCode.VALIDATION_INVALID_INPUT,
                message=(
                    f"fx_reserve solvency gate: balance {reserve_bal} - {request.amount} "
                    f"< floor {floor}"
                ),
            )

    # V0682 82-S1 (D32 B): a peer frame's cap, its lock and the record of the move; nothing may commit between this step
    # and the transfer's first commit, which commits the record and releases the lock (core/fx_peers.take_within_cap)
    if peer is not None:
        fx_peers.take_within_cap(db, peer, request.idempotency_key, request.amount, reserve=_FX_RESERVE_DID,
                                 moving_out=(from_did == _FX_RESERVE_DID), payee=to_did,
                                 reservation=request.reservation_id or "", winding_down=_winding_down)

    try:
        txn = TransferService.execute_transfer(
            db=db,
            sender_id=from_did,
            receiver_id=to_did,
            amount=request.amount,
            fee_amount=Decimal("0"),
            attached_message=ref,
            entry_ref=request.idempotency_key,   # V0677 77-S1: the leg's own key is its journal reference (LBC `ref`)
            **floor_under_lock,
        )
    except IntegrityError:
        # uq_teg_tx_fxref_live (migration 0006): a concurrent attempt with the same
        # key already holds the row — this attempt rolled back and moved NO money.
        # Serve the winner if it completed, else signal in-flight.
        db.rollback()
        winner = (
            db.query(TEGTransaction)
            .filter(
                TEGTransaction.attached_message == ref,
                TEGTransaction.status == TransactionStatus.COMPLETED,
            )
            .order_by(TEGTransaction.timestamp.desc())
            .first()
        )
        if winner is not None:
            return _replay(winner)
        raise TEGException(
            status_code=HTTP_409_CONFLICT,
            error_code=ErrorCode.VALIDATION_INVALID_INPUT,
            message="fx/move leg in flight for this idempotency key — retry shortly",
        )
    except ValueError as e:
        raise TEGException(
            status_code=HTTP_400_BAD_REQUEST,
            error_code=ErrorCode.VALIDATION_INVALID_INPUT,
            message=f"fx/move transfer failed: {e}",
        )

    txn.transaction_type = f"fx_{request.reason}"[:50]
    db.commit()
    db.refresh(txn)

    _status = txn.status.value if hasattr(txn.status, "value") else str(txn.status)
    return FxMoveResponse(
        transaction_id=txn.transaction_id,
        status=_status,
        from_did=from_did,
        to_did=to_did,
        amount=request.amount,
        from_balance=AgentCRUD.get_balance(db, from_did),
        to_balance=AgentCRUD.get_balance(db, to_did),
    )


class FxReserveResponse(BaseModel):
    fx_reserve_did: str
    balance: Decimal


def _partner_caller(http_request) -> Optional[str]:
    """The SPIFFE id of the caller the admin check found, when it is a partner root's frame (core/partner_fence); None for
    every other caller."""
    try:
        caller = getattr(http_request.state, "teg_caller", None) if http_request is not None else None
    except Exception:  # noqa: BLE001
        caller = None
    spiffe = caller.get("spiffe") if isinstance(caller, dict) else None
    return spiffe if partner_fence.is_partner(spiffe) else None


def _partner_caller_domain(http_request) -> Optional[str]:
    """V0685 85-B2: the trust domain of the caller the admin check found, when it is a partner root's frame; None for every
    other caller."""
    return fx_peers.domain_of(_partner_caller(http_request))


def _refuse_unless_partners_own(db: Session, partner_td: str, key: str) -> None:
    """V0685 85-B2: 403 unless fx_peer_moves names `partner_td` for the move under `key` (a key this frame's own registry
    or another frame used is not answered to a partner root's frame); 503 when the record cannot be read."""
    try:
        made_by = fx_peers.recorded_by(db, key)
    except Exception as exc:  # noqa: BLE001  fail closed
        db.rollback()
        logger.error(f"[TEG-PARTNER] fx/move: the record of key {key[:40]} could not be read: {type(exc).__name__}")
        raise TEGException(status_code=503, error_code=ErrorCode.SYS_DATABASE_ERROR,
                           message="fx/move: the frame that made the move under this key could not be read; nothing "
                                   "was moved. Try again shortly.")
    if made_by != partner_td:
        logger.warning(f"[TEG-PARTNER] REFUSED fx/move for {partner_td}: key {key[:40]} names another frame's move")
        raise TEGException(status_code=403, error_code=ErrorCode.AUTH_INSUFFICIENT_PERMISSIONS,
                           message="fx/move: the move under this key is not this frame's; nothing was moved")


def _refuse_partner(partner_td: str, route: str, why: Optional[str], outcome: str) -> None:
    """403 for a partner root's frame that may not move or read here now (core/fx_reservations.standing: TEG_FX_PARTNERS
    does not name it, this TEG's live copy of its registry's lists is missing, stale or does not name it active, or a stop
    its registry placed after a withdrawal holds)."""
    logger.warning(f"[TEG-PARTNER] REFUSED {route} for {partner_td}: {why}")
    raise TEGException(status_code=403, error_code=ErrorCode.AUTH_INSUFFICIENT_PERMISSIONS,
                       message=f"{route}: {why}; {outcome}")


@router.get("/fx/peers")
async def fx_peers_usage(
    is_admin: Annotated[bool, Security(verify_admin_token)],
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """V0685 85-B3: each frame TEG_FX_PEERS names, the cap it has on this TEG's FX reserve per window and what it moved
    out of the reserve in the last one (core/fx_peers, the cap's own count). Read only. Not a peer route
    (TEG_PEER_ADMIN_ROUTES): this frame's own registry reads it for its partners page. V0686 86-TX: with what it moved
    under reservations, what it holds reserved and its open reservations, the oldest first (core/fx_reservations)."""
    out = []
    for domain, cap in sorted(fx_peers.named().items()):
        entry: Dict[str, Any] = {"trust_domain": domain, "cap": fx_reservations.plain(cap)}
        try:
            now = fx_reservations.numbers(db, domain, cap, reserve=_FX_RESERVE_DID)
            entry.update(used=fx_reservations.plain(now.moved), work_moved=fx_reservations.plain(now.work_moved),
                         reserved=fx_reservations.plain(now.reserved), room=fx_reservations.plain(now.room),
                         open=fx_reservations.open_rows(db, domain, reserve=_FX_RESERVE_DID, limit=fx_reservations.max_open())
                         if now.open else [])
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            entry["used"], entry["open"], entry["error"] = None, None, type(exc).__name__
        out.append(entry)
    return {"window_hours": fx_peers.WINDOW_HOURS, "peers": out}


@router.get("/fx/reserve", response_model=FxReserveResponse)
async def fx_reserve_balance(
    is_admin: Annotated[bool, Security(verify_admin_token)],
    db: Session = Depends(get_db),
    http_request: Request = None,
):
    """Read the FX reserve balance — used by the Phase-2 cross-frame AMM, which
    prices off BOTH frames' reserve balances (the source reads its local reserve
    + this endpoint on the dest frame's TEG for the counterparty reserve).

    V0685 85-B2: a partner root's frame reads it only while it is active on the registry's live partner list
    (V0685 85-B3: and while no stop its registry placed after a withdrawal holds, core/partner_stop). V0686 86-TX: while
    the treaty winds down it reads it as long as it holds a reservation open: a payout it promised is priced from it."""
    _reserve_partner_td = _partner_caller_domain(http_request)
    if _reserve_partner_td:
        _standing, _why = fx_reservations.standing(db, _partner_caller(http_request))
        if _standing != fx_reservations.ACTIVE and not (
                _standing == fx_reservations.WINDING_DOWN
                and fx_reservations.has_open(db, _reserve_partner_td, reserve=_FX_RESERVE_DID)):
            _refuse_partner(_reserve_partner_td, "fx/reserve", _why, "nothing was read")
    return FxReserveResponse(
        fx_reserve_did=_FX_RESERVE_DID,
        balance=AgentCRUD.get_balance(db, _FX_RESERVE_DID),
    )


_RESERVATION_ID = r"^[A-Za-z0-9_-]{8,64}$"


class FxReservationRequest(BaseModel):
    """V0686 86-TX: one payout a partner root's frame promises, and the shares of its cap it gives such work."""
    reservation_id: str = Field(..., pattern=_RESERVATION_ID, description="Made by the paying frame, used once")
    act: str = Field(..., pattern=r"^[a-z][a-z0-9_]{1,31}$")
    payee_did: str = Field(..., min_length=8, max_length=255)
    amount: Decimal = Field(..., gt=0, max_digits=36, decimal_places=18,
                            description="The most this payout moves out of this TEG's reserve, in its unit")
    work_share_pct: Decimal = Field(..., gt=0, le=100, description="The share of its cap payouts under reservations may use")
    act_share_pct: Optional[Decimal] = Field(default=None, gt=0, le=100,
                                             description="The part of that share this act may hold reserved at once")


class FxReservationsRequest(BaseModel):
    """V0686 86-TX: what a partner root's frame releases, and the whole list of what it still holds (or none)."""
    close: List[str] = Field(default_factory=list, max_length=fx_reservations.MAX_IDS)
    holds: Optional[List[str]] = Field(default=None, max_length=fx_reservations.MAX_IDS)
    renew: Dict[str, str] = Field(default_factory=dict, max_length=fx_reservations.MAX_RENEWED,
                                  description="V0687 87-TG: reservations whose payout never arrived, each with the new id its room goes on under")

    @field_validator("close", "holds", "renew")
    @classmethod
    def _ids(cls, value):
        for item in value or ():
            if not 8 <= len(item) <= 64:
                raise ValueError("a reservation id has 8 to 64 characters")
        return value

    @field_validator("renew")
    @classmethod
    def _new_ids(cls, value):
        new = set(value.values())
        if not all(re.fullmatch(_RESERVATION_ID, item) for item in new) or len(new) != len(value) or new & set(value):
            raise ValueError("each reservation goes on under a new id of its own, 8 to 64 letters, digits, - or _")
        return value


def _reservation_partner(http_request, route: str) -> str:
    """The partner root's frame a reservation route answers; 403 for every other caller."""
    td = _partner_caller_domain(http_request)
    if not td:
        raise TEGException(status_code=403, error_code=ErrorCode.AUTH_INSUFFICIENT_PERMISSIONS,
                           message=f"{route}: only a partner root's frame holds room here; nothing was reserved")
    return td


def _treaty_said(db: Session, http_request, partner_td: str) -> Dict[str, Any]:
    """How the treaty with the calling frame stands on this side, for its answer: the state, when a wind-down ends (None
    when this TEG does not know it yet), and why when it is not active."""
    standing, why = fx_reservations.standing(db, _partner_caller(http_request))
    until = licence_gate.draining_until(partner_td) if standing == fx_reservations.WINDING_DOWN else None
    return {"state": standing, "until": fx_reservations.utc(until), "why": why}


@router.post("/fx/reservation")
async def fx_reservation_place(
    request: FxReservationRequest,
    is_admin: Annotated[bool, Security(verify_admin_token)],
    db: Session = Depends(get_db),
    http_request: Request = None,
) -> Dict[str, Any]:
    """V0686 86-TX: keep room in a partner root's frame's cap for one payout it promises (core/fx_reservations). It moves
    nothing. The same id with the same values is answered again."""
    td = _reservation_partner(http_request, "fx/reservation")
    standing, why = fx_reservations.standing(db, _partner_caller(http_request))
    if standing != fx_reservations.ACTIVE:
        _refuse_partner(td, "fx/reservation", why, "nothing was reserved")
    switched_off = None if request.act == fx_reservations.SEND_ACT else licence_gate.act_refusal(request.act)   # 90-HS
    if switched_off:
        _refuse_partner(td, "fx/reservation", switched_off, "nothing was reserved")
    cap = fx_peers.named().get(td)
    if cap is None:
        _refuse_partner(td, "fx/reservation", f"{td} is not named as an FX peer of this TEG (TEG_FX_PEERS)",
                        "nothing was reserved")
    payee = request.payee_did.strip()
    unfit = fx_reservations.payee_refusal(db, payee, reserve=_FX_RESERVE_DID,
                                          fee_collector=SystemConfigCRUD.get_fee_collection_address(db),
                                          treasury=SystemConfigCRUD.get_treasury_did(db))
    if unfit:
        raise TEGException(status_code=unfit[0], error_code=ErrorCode.BIZ_AGENT_NOT_FOUND if unfit[0] == HTTP_404_NOT_FOUND
                           else ErrorCode.AUTH_INSUFFICIENT_PERMISSIONS,
                           message=f"fx/reservation: {unfit[1]}; nothing was reserved")
    out = fx_reservations.place(db, _partner_caller(http_request), cap, reservation_id=request.reservation_id, act=request.act, payee=payee,
                                amount=request.amount, work_share_pct=request.work_share_pct,
                                act_share_pct=request.act_share_pct, reserve=_FX_RESERVE_DID,
                                pool_balance=lambda: AgentCRUD.get_balance(db, _FX_RESERVE_DID))
    return {**out, "treaty": _treaty_said(db, http_request, td)}


@router.post("/fx/reservations")
async def fx_reservations_list(
    request: FxReservationsRequest,
    is_admin: Annotated[bool, Security(verify_admin_token)],
    db: Session = Depends(get_db),
    http_request: Request = None,
) -> Dict[str, Any]:
    """V0686 86-TX: a partner root's frame releases reservations (`close`) and names the whole list of those it still holds
    (`holds`; left out: it names none, and nothing is closed for it). The answer: its numbers here, what became of each
    one it named, and how the treaty stands on this side. It moves nothing, and it answers while the treaty winds down
    and right after it ended. V0687 87-TG: a reservation in `renew` is closed too, so that its payout can not run any more, and its
    room goes on under the new id beside it, unless its payout was made or is in flight."""
    td = _reservation_partner(http_request, "fx/reservations")
    treaty = _treaty_said(db, http_request, td)
    out = fx_reservations.settle_list(db, td, fx_peers.named().get(td), close=request.close, holds=request.holds,
                                      reserve=_FX_RESERVE_DID, renew=request.renew)
    return {**out, "treaty": treaty}
