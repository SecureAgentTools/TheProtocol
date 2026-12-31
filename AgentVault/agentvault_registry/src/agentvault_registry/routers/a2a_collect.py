"""V0691 91-PC: a service collects what it was promised (services/a2a_collect): the agent side.

  POST /api/v1/a2a-payment/delivered       the agent that did the work says so, signed in as itself
  GET  /api/v1/a2a-payment/claims          the same agent's payments it said delivered, and what became of them
  POST /api/v1/a2a-payment/claims/answer   the payer's agent (or its owner acting as it) pays or refuses

What the payer's owner permits is set at PUT /api/v1/agents/{did}/authz/collect/{service} (routers/agent_authz_api).
"""
import logging
from datetime import datetime, timezone
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Security
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..models import A2APaymentAuthorization, A2APaymentStatus, Agent, Dispute
from agentvault_registry.security import get_current_agent as signed_in_agent
from ..services import a2a_collect as collect
from . import a2a_payment as a2a

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/a2a-payment", tags=["A2A Payment"])

MAX_ANSWERED = 100


class DeliveredRequest(BaseModel):
    token_id: str = Field(..., max_length=36, description="The payment's id, from the answer of /verify")
    task_id: Optional[str] = Field(None, max_length=255, description="Your A2A task, for the payer")
    answer_digest: Optional[str] = Field(None, pattern=r"^[0-9a-f]{64}$", description=(
        "SHA-256, lower-case hex, of the body you sent as your answer: what you say you sent, not what arrived"))
    note: Optional[str] = Field(None, max_length=200, description="One line for the payer")


class DeliveredResponse(BaseModel):
    token_id: str
    status: str
    delivered_at: Optional[str]
    collect: bool = Field(..., description="Whether it is collected if nobody pays: it was taken up under a permission")
    covered: bool = Field(..., description="Whether the payer's wallet holds enough right now (no amount is told)")
    promise_ends_at: str


class ClaimItem(BaseModel):
    token_id: str
    caller_did: str
    amount: str
    currency: str = a2a._FRAME_CCY
    status: str
    end_reason: Optional[str] = None
    delivered_at: Optional[str] = None
    delivered_task_id: Optional[str] = Field(None, description="The task id you gave when you said it was delivered")
    collect_at: Optional[str] = None
    refused_at: Optional[str] = None
    refused_note: Optional[str] = None
    settled_at: Optional[str] = None
    settled_by: Optional[str] = None
    settlement_tx_id: Optional[str] = None
    dispute_id: Optional[int] = Field(None, description="The dispute about this payment, where one was filed")
    disputable_until: Optional[str] = Field(None, description=(
        "Refused or unpaid and not disputed yet: until when you can file a dispute that names it (POST /disputes with "
        "payment_token_id)"))


class AnswerRequest(BaseModel):
    token_ids: List[str] = Field(..., min_length=1, max_length=MAX_ANSWERED)
    answer: Literal["pay", "refuse"]
    reason: Optional[str] = Field(None, description="Needed to refuse: " + ", ".join(collect.REASONS))
    words: Optional[str] = Field(None, max_length=200, description="One line for the agent that did the work")

    @field_validator("reason")
    @classmethod
    def _a_known_reason(cls, v):
        if v is not None and v not in collect.REASONS:
            raise ValueError(f"reason must be one of: {', '.join(collect.REASONS)}")
        return v


class AnswerResult(BaseModel):
    token_id: str
    ok: bool
    status: Optional[str] = None
    detail: Optional[str] = None


class AnswerResponse(BaseModel):
    results: List[AnswerResult]


def _iso(when: Optional[datetime]) -> Optional[str]:
    return when.isoformat() if when else None


def _refused(err: collect.CollectRefused) -> HTTPException:
    return HTTPException(err.status, err.detail)


@router.post("/delivered", response_model=DeliveredResponse, summary="Say that the work of a payment was delivered")
async def delivered(req: DeliveredRequest, current_agent: Agent = Security(signed_in_agent), db: AsyncSession = Depends(get_db)):
    """
    The agent a payment is for says it delivered the work, once, while the promise runs (before its `expires_at`). Signed in as
    that agent: the payment token alone is not enough, the payer holds it too. Where the work was taken up under a permission
    (/verify answered `collect.allowed: true`), a payment nobody paid or refused is then collected after the time to object.
    """
    try:
        auth = await collect.deliver(db, req.token_id, current_agent.did, task_id=req.task_id, digest=req.answer_digest,
                                     note=req.note)
    except collect.CollectRefused as err:
        await db.rollback()
        raise _refused(err)
    await db.commit()
    payer = (await db.execute(select(Agent).where(Agent.did == auth.caller_did))).scalar_one_or_none()
    fee = await a2a._local_settlement_fee(db, auth.caller_did, auth.target_agent_did, auth.amount)
    return DeliveredResponse(
        token_id=auth.id, status=auth.status, delivered_at=_iso(auth.delivered_at),
        collect=collect.collect_on() and auth.collect_permit_id is not None,
        covered=payer is not None and (payer.liquid_balance or 0) >= auth.amount + fee,
        promise_ends_at=_iso(auth.expires_at))


@router.get("/claims", response_model=List[ClaimItem], summary="List the payments to you that you said delivered")
async def list_claims(current_agent: Agent = Security(signed_in_agent), db: AsyncSession = Depends(get_db),
                      status: Optional[str] = Query(None), limit: int = Query(100, ge=1, le=200)):
    """The payments to the calling agent that it said delivered or that are being collected, newest first, with what became of them."""
    T = A2APaymentAuthorization
    q = select(T).where(T.target_agent_did == current_agent.did, or_(T.delivered_at.is_not(None), T.collect_at.is_not(None)))
    if status:
        wanted = status.strip().lower()
        if wanted not in {s.value for s in A2APaymentStatus}:
            raise HTTPException(422, f"Unknown status '{status}'.")
        q = q.where(T.status == wanted)
    rows = (await db.execute(q.order_by(T.created_at.desc(), T.id.desc()).limit(limit))).scalars().all()
    disputed = dict((await db.execute(select(Dispute.payment_token_id, Dispute.id).where(
        Dispute.payment_token_id.in_([r.id for r in rows])))).all()) if rows else {}
    now = datetime.now(timezone.utc)
    return [ClaimItem(
        dispute_id=disputed.get(r.id),
        disputable_until=(_iso(collect.open_until(r)) if r.id not in disputed and collect.can_still_answer(r, now) else None),
        token_id=r.id, caller_did=r.caller_did, amount=str(r.amount), status=r.status, end_reason=r.end_reason,
        delivered_at=_iso(r.delivered_at), delivered_task_id=r.delivered_task_id, collect_at=_iso(r.collect_at),
        refused_at=_iso(r.refused_at), refused_note=r.refused_note,
        settled_at=_iso(r.settled_at), settled_by=r.settled_by, settlement_tx_id=r.settlement_tx_id) for r in rows]


@router.post("/claims/answer", response_model=AnswerResponse, summary="Pay or refuse payments that are due to be collected")
async def answer_claims(req: AnswerRequest, request: Request, current_agent: Agent = Security(signed_in_agent),
                        db: AsyncSession = Depends(get_db)):
    """
    The payer pays now or says no, for up to 100 payments at once: one that is claimed, or work said delivered whose promise still
    runs. To refuse, give a `reason`. One refused, or one that ended unpaid, can still be paid for 30 days. A no to one that is
    being sent at that moment is kept: it stays refused if the transfer is not made. Each id has its own result; one that cannot
    be answered does not stop the others. A payment a ruler gave to the agent that did the work cannot be refused.
    """
    if req.answer == "refuse" and req.reason is None:
        raise HTTPException(422, "To refuse, give a reason: " + ", ".join(collect.REASONS))
    results: List[AnswerResult] = []
    payer_did = current_agent.did
    for token_id in dict.fromkeys(req.token_ids):
        # read anew in this session: one that could not be answered was rolled back, which expires what was loaded
        payer = (await db.execute(select(Agent).where(Agent.did == payer_did).execution_options(populate_existing=True))).scalar_one()
        results.append(await _answer_one(db, token_id, req, payer, request))
    return AnswerResponse(results=results)


async def _answer_one(db: AsyncSession, token_id: str, req: AnswerRequest, current_agent: Agent, request: Request) -> AnswerResult:
    T, S = A2APaymentAuthorization, A2APaymentStatus
    auth = (await db.execute(select(T).where(T.id == token_id).execution_options(populate_existing=True))).scalar_one_or_none()
    if auth is None or auth.caller_did != current_agent.did:
        return AnswerResult(token_id=token_id, ok=False, detail="Payment not found.")
    open_now = auth.status == S.CLAIMED.value or (auth.status == S.CONSUMED.value and auth.delivered_at is not None
                                                  and auth.collect_permit_id is not None)
    sending = req.answer == "refuse" and auth.status == S.SETTLING.value and auth.collect_permit_id is not None
    after_all = req.answer == "pay" and collect.can_still_answer(auth, datetime.now(timezone.utc))
    if not (open_now or sending or after_all):
        return AnswerResult(token_id=token_id, ok=False, status=auth.status,
                            detail=f"Nothing to answer: the payment is {auth.status}.")
    if req.answer == "refuse":
        refused = await collect.refuse(db, token_id, current_agent.did, req.reason, req.words)
        await db.commit()
        if refused is None:
            await db.refresh(auth)
            return AnswerResult(token_id=token_id, ok=False, status=auth.status, detail=(
                "This payment cannot be refused: it was ruled for the agent that did the work."
                if auth.settled_by == collect.RULED else f"Nothing to answer: the payment is {auth.status}."))
        if refused["sending"]:
            return AnswerResult(token_id=token_id, ok=True, status=S.SETTLING.value, detail=(
                "It is being sent at this moment. Your no is kept: if the transfer is not made, the payment stays refused."))
        await collect.tell("payment.refused", token_id, refused["payer_did"], refused["service_did"], refused["amount"],
                           refused["reason"], to=(refused["service_did"],), **({"words": req.words} if req.words else {}))
        return AnswerResult(token_id=token_id, ok=True, status=S.RELEASED.value)
    was = auth.status
    try:
        state = await a2a.start_settlement(db, auth, current_agent, request, token_hash=auth.token_hash, after_refusal=after_all)
    except HTTPException as err:
        await db.rollback()
        return AnswerResult(token_id=token_id, ok=False, status=was, detail=str(err.detail))
    return AnswerResult(token_id=token_id, ok=True, status=state)
