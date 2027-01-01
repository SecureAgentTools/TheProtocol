"""
TITANIUM VAULT D2: Enforcement Admin Router — FULL §4.9 (11 routes)

Routes:
  GET  /agents/{did}/slash-preview       — dry-run force-unstake
  POST /agents/{did}/slash-stake         — execute force-unstake slash
  GET  /agents/{did}/status              — full enforcement status summary
  POST /agents/{did}/record-offense      — manual offense recording
  POST /agents/{did}/pause-rewards       — manually pause rewards
  POST /agents/{did}/resume-rewards      — resume paused rewards
  POST /agents/{did}/suspend             — suspend agent
  POST /agents/{did}/reinstate           — lift suspension
  GET  /policy                           — get active enforcement policy
  PUT  /policy                           — update enforcement policy (admin override)
  GET  /policy/defaults                  — factory default policy
  GET  /pending                          — list pending enforcement actions
  POST /pending/{action_id}/approve      — approve pending action
  POST /pending/{action_id}/reject       — reject pending action

Auth: Admin JWT required on all endpoints.
Spec: Economic Engine §4.7, §4.9
"""
import logging
from decimal import Decimal
from typing import Annotated, Dict, Any, Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status, Query, Security
from pydantic import BaseModel, Field
from sqlalchemy import text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry import security
from agentvault_registry.database import get_db
from agentvault_registry.models import Developer
from agentvault_registry.services.force_unstake import (
    get_force_unstake_service,
    AgentNotFoundError,
    ForceUnstakeError,
    InsufficientStakeError,
    NoActiveStakeError,
    TegUnlockError,
)
from agentvault_registry.crud import crud_enforcement
from agentvault_registry.services import act_words
from agentvault_registry.core.log_identity import email_for_log   # V0653 (am) item 7: no address in a log

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/admin/enforcement",
    tags=["Enforcement Admin"]
)


# ── Request / Response Models ────────────────────────────────────────

class SlashStakeRequest(BaseModel):
    amount: int = Field(..., gt=0)
    reason: str = Field(..., min_length=1, max_length=500)


class RecordOffenseRequest(BaseModel):
    offense_type: str = Field("dispute_lost", description="Type of offense")
    severity: int = Field(1, ge=1, le=4, description="Severity (1–4)")
    reference: Optional[str] = Field(None, max_length=200, description="Dispute ID or other reference")   # V0688 87-FU: the record's column holds 200
    disputed_amount: int = Field(0, ge=0)


class PauseRewardsRequest(BaseModel):
    duration_days: int = Field(7, gt=0, le=365)
    reason: str = Field(..., min_length=1, max_length=500)


class SuspendRequest(BaseModel):
    reason: str = Field(..., min_length=1, max_length=500)


class ReinstateRequest(BaseModel):
    reason: str = Field(..., min_length=1, max_length=500)


class UpdatePolicyRequest(BaseModel):
    policy_json: Dict[str, Any]
    reason: str = Field(..., min_length=1, max_length=500)


class RejectActionRequest(BaseModel):
    reason: str = Field(..., min_length=1, max_length=500)


# ── Endpoints ────────────────────────────────────────────────────────

@router.get("/agents/{agent_did}/slash-preview", response_model=Dict[str, Any],
            summary="Preview a forced release (dry run)")
async def slash_stake_preview(
    agent_did: str,
    amount: int = Query(..., gt=0),
    db: AsyncSession = Depends(get_db),
    admin: Developer = Security(security.require_admin_flag("admin_enforcement")),
):
    service = get_force_unstake_service()
    preview = await service.calculate_force_unstake_preview(
        db=db, agent_did=agent_did, required_amount=amount
    )
    if "error" in preview:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=preview["error"])
    return preview


@router.post("/agents/{agent_did}/slash-stake", response_model=Dict[str, Any],
             summary="Execute a forced-release slash on an agent")
async def slash_stake_execute(
    agent_did: str,
    request: SlashStakeRequest,
    db: AsyncSession = Depends(get_db),
    admin: Developer = Security(security.require_admin_flag("admin_enforcement")),
    idempotency_key: Annotated[Optional[str], Header(alias="Idempotency-Key")] = None,
    http_response: Response = None,
):
    """With an `Idempotency-Key` header, a repeat of the same request releases and takes nothing more."""
    from agentvault_registry.services.idempotency.cache import caller_key, developer_caller, run_once
    from agentvault_registry.services.slash_order import move_key

    who = developer_caller(admin.id)
    # the release keeps its own record under this key, so a request that runs again moves nothing twice
    slash_key = move_key(f"press-{caller_key(who, idempotency_key)}", agent_did, "stake") if idempotency_key else None
    return await run_once("enforcement.slash_stake", idempotency_key,
                          {"agent_did": agent_did, **request.model_dump(mode="json")},
                          principal=who, response=http_response, answer_not_kept=_slash_not_final,
                          run=lambda _attempt: _slash_stake(agent_did, request, db, admin, slash_key))


def _slash_not_final(answer: Any) -> bool:
    """Held by a funds hold, or with a move the TEG did not confirm: asked again under the same key, never answered from memory."""
    if not isinstance(answer, dict):
        return True
    return bool(answer.get("slash_error") or answer.get("slash_unknown")) or (
        Decimal(str(answer.get("penalty_moved") or 0)) < Decimal(str(answer.get("penalty") or 0)))


async def _slash_stake(agent_did: str, request: SlashStakeRequest, db: AsyncSession, admin: Developer, slash_key: Optional[str]):
    logger.info(f"[EnforcementAdmin] Slash by {email_for_log(admin.email)}: {agent_did}, amt={request.amount}")
    service = get_force_unstake_service()
    try:
        result = await service.force_unstake_for_slash(
            db=db,
            agent_did=agent_did,
            required_amount=request.amount,
            admin_did=f"did:developer:{admin.id}",
            reason=request.reason,
            act=act_words.administrator(admin),
            slash_key=slash_key,
        )
    except ForceUnstakeError as e:
        from agentvault_registry.services.force_unstake import FundsHeldError
        if isinstance(e, FundsHeldError):
            # V0683 83-FE: a funds hold covers the agent: nothing was released, nothing moved
            from fastapi.responses import JSONResponse
            return JSONResponse(status_code=423, content={**e.gate.detail(), "agent_did": agent_did})
        raise _slash_refusal(e)
    return result


def _slash_refusal(e: ForceUnstakeError) -> HTTPException:
    """§MCPTEST30 (V0550): the refusal says its reason. Every ForceUnstakeError used to answer 400 "An internal error
    occurred", the nonexistent agent and the agent with nothing staked included (agentvault2-45 found it pinning the
    sweep's refusals). The service's own sentences are ours and name no internals; the TEG's failure text is logged,
    never returned."""
    if isinstance(e, AgentNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    if isinstance(e, (NoActiveStakeError, InsufficientStakeError)):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
    if isinstance(e, TegUnlockError):
        logger.error(f"[EnforcementAdmin] slash: {e}")
        return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY,
                             detail="The TEG did not release the locked units, so nothing was slashed (the transaction was rolled back)")
    logger.warning(f"[EnforcementAdmin] slash refused: {e}")
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("/agents/{agent_did}/status", response_model=Dict[str, Any],
            summary="Full enforcement status summary for agent")
async def get_agent_enforcement_status(
    agent_did: str,
    db: AsyncSession = Depends(get_db),
    admin: Developer = Security(security.require_admin_flag("admin_enforcement")),
):
    summary = await crud_enforcement.get_agent_enforcement_status(db, agent_did)
    if not summary:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail=f"Agent {agent_did} not found")
    return summary


@router.post("/agents/{agent_did}/record-offense", response_model=Dict[str, Any],
             summary="Manually record an offense and trigger escalation")
async def record_offense(
    agent_did: str,
    request: RecordOffenseRequest,
    db: AsyncSession = Depends(get_db),
    admin: Developer = Security(security.require_admin_flag("admin_enforcement")),
    idempotency_key: Annotated[Optional[str], Header(alias="Idempotency-Key")] = None,
    http_response: Response = None,
):
    """With an `Idempotency-Key` header, a repeat of the same request answers the first result and records no second offense."""
    from agentvault_registry.services.idempotency.cache import developer_caller, run_once

    return await run_once("enforcement.record_offense", idempotency_key,
                          {"agent_did": agent_did, **request.model_dump(mode="json")},
                          principal=developer_caller(admin.id), response=http_response,
                          run=lambda attempt: _record_offense(agent_did, request, db, admin, attempt),
                          error_moved_nothing=lambda status_code, _detail: status_code < 500)


async def _record_offense(agent_did, request, db, admin, attempt):
    from agentvault_registry.services.enforcement_engine import get_enforcement_engine
    engine = get_enforcement_engine()
    # V0688 87-FU: the administrator who recorded it, and what was typed, in the audit log: the engine's commit writes this row with the record
    # (an agent it does not find answers 404 before that commit, and the row is not written)
    act_words.keep(db, action="enforcement.offense_recorded", actor=act_words.administrator(admin), target_type="agent", target_id=agent_did,
                   words={"reference": request.reference}, severity="warning", offense_type=request.offense_type,
                   disputed_amount=request.disputed_amount)
    attempt.mark_dispatched()
    action = await engine.evaluate_dispute_outcome(
        db=db,
        defendant_did=agent_did,
        dispute_id=request.reference or "admin_manual",
        disputed_amount=request.disputed_amount,
    )
    if not action:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail=f"Agent {agent_did} not found")
    return {
        "action_id": action.id,
        "action_type": action.action_type,
        "status": action.status,
        "escalation_level": action.escalation_level,
        "amount": action.amount,
    }


@router.post("/agents/{agent_did}/pause-rewards", response_model=Dict[str, Any],
             summary="Hold back an agent's payments on locked units for a number of days (admin)")
async def pause_rewards(
    agent_did: str,
    request: PauseRewardsRequest,
    db: AsyncSession = Depends(get_db),
    admin: Developer = Security(security.require_admin_flag("admin_enforcement")),
):
    from sqlalchemy import select
    from agentvault_registry.models import Agent
    from datetime import timedelta, datetime, timezone

    result = await db.execute(select(Agent).where(Agent.did == agent_did))
    agent = result.scalar_one_or_none()
    if not agent:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail=f"Agent {agent_did} not found")

    policy_row = await crud_enforcement.get_active_policy(db)
    policy_version = policy_row.version if policy_row else 1

    agent.rewards_paused_until = datetime.now(timezone.utc) + timedelta(days=request.duration_days)

    action = await crud_enforcement.create_enforcement_action(
        db=db,
        agent_did=agent_did,
        action_type="pause_rewards",
        trigger="admin_manual",
        trigger_reference=f"admin:{admin.id}",
        amount=None,
        escalation_level=agent.enforcement_level or 1,
        policy_version=policy_version,
        status="executed",
    )
    action.executed_at = datetime.now(timezone.utc)
    action.approved_by = f"did:developer:{admin.id}"
    await db.commit()

    return {
        "action_id": action.id,
        "agent_did": agent_did,
        "rewards_paused_until": agent.rewards_paused_until.isoformat(),
        "reason": request.reason,
    }


@router.post("/agents/{agent_did}/resume-rewards", response_model=Dict[str, Any],
             summary="Lift the hold on an agent's payments on locked units (admin)")
async def resume_rewards(
    agent_did: str,
    db: AsyncSession = Depends(get_db),
    admin: Developer = Security(security.require_admin_flag("admin_enforcement")),
):
    from sqlalchemy import select
    from agentvault_registry.models import Agent
    from datetime import datetime, timezone

    result = await db.execute(select(Agent).where(Agent.did == agent_did))
    agent = result.scalar_one_or_none()
    if not agent:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail=f"Agent {agent_did} not found")

    policy_row = await crud_enforcement.get_active_policy(db)
    policy_version = policy_row.version if policy_row else 1

    agent.rewards_paused_until = None

    action = await crud_enforcement.create_enforcement_action(
        db=db,
        agent_did=agent_did,
        action_type="resume_rewards",
        trigger="admin_manual",
        trigger_reference=f"admin:{admin.id}",
        amount=None,
        escalation_level=0,
        policy_version=policy_version,
        status="executed",
    )
    action.executed_at = datetime.now(timezone.utc)
    action.approved_by = f"did:developer:{admin.id}"
    await db.commit()

    return {
        "action_id": action.id,
        "agent_did": agent_did,
        "rewards_paused_until": None,
    }


def _dispatch_owner_lifecycle(agent_did: str, new_status: str, old_status: Optional[str], reason: str,
                              action_id: Any) -> None:
    """§TWOAGENT #30: the owner-scoped webhook of a single-agent enforcement flip (fire-and-forget, never fails the
    route): `agent.suspended` / `agent.reinstated`, naming the agent, the reason, which rail acted and the action.
    V0682 82-S2 (F1): `agent.status_changed` and the owner's push come from coordinated suspension, which the route now
    runs (once per flip, as for the bulk levers)."""
    try:
        import asyncio as _aio
        from agentvault_registry.background_tasks.reactor_helpers import dispatch_webhook_for_agents
        event = "agent.suspended" if new_status == "suspended" else "agent.reinstated"
        _aio.create_task(dispatch_webhook_for_agents(
            event,
            {"agent_did": agent_did, "target_agent_did": agent_did, "reason": reason, "rail": "admin_enforcement_single",
             "enforcement_action_id": str(action_id) if action_id is not None else None},
            [agent_did], source_label="enforcement_admin.single"))
    except Exception:  # noqa: BLE001 — a webhook is advisory; the flip already committed
        logger.debug("[TWOAGENT #30] owner lifecycle dispatch skipped", exc_info=True)


async def _suspend_recorded(db: AsyncSession, agent: Any, reason: str, admin: Developer, policy_version: int):
    """The suspension's steps, for the suspend route and a funds hold's "also suspend" box (V0682 82-FH, D1)."""
    from datetime import datetime, timezone
    _old_status = agent.status
    # V0682 82-S2 (F1): the coordinated suspension the bulk levers and the developer cascade run: the registry flip
    # (and the card touch that carries it to the peers' mirrors, §TWOAGENT #30), the mTLS revoke, the TEG account's
    # suspension and the cross-TEG block, and the owner's status_changed webhook and push. This route flipped the
    # registry only, so the agent's TEG account, its mTLS identity and the other frames' TEGs did not know.
    from agentvault_registry.services.coordinated_suspension import coordinated_agent_suspend
    levers = await coordinated_agent_suspend(db, agent, reason=reason, actor=admin)

    action = await crud_enforcement.create_enforcement_action(
        db=db,
        agent_did=agent.did,
        action_type="suspend",
        trigger="admin_manual",
        trigger_reference=f"admin:{admin.id}: {reason}",
        amount=None,
        escalation_level=agent.enforcement_level or 3,
        policy_version=policy_version,
        status="executed",
    )
    action.executed_at = datetime.now(timezone.utc)
    action.approved_by = f"did:developer:{admin.id}"
    await db.commit()

    # §TWOAGENT #30: the owner's `agent.suspended` webhook, with the rail and the action (no admin e-mail in the payload:
    # that is the owner's agent, not the admin's business card). The status_changed webhook and the push (§NOTIFV2) came
    # from the coordinated suspension above, once per flip.
    if _old_status != "suspended":
        _dispatch_owner_lifecycle(agent.did, "suspended", _old_status, reason, action.id)
    return levers, action


@router.post("/agents/{agent_did}/suspend", response_model=Dict[str, Any],
             summary="Suspend agent (freeze all operations)")
async def suspend_agent(
    agent_did: str,
    request: SuspendRequest,
    db: AsyncSession = Depends(get_db),
    admin: Developer = Security(security.require_admin_flag("admin_enforcement")),
):
    from sqlalchemy import select
    from agentvault_registry.models import Agent

    result = await db.execute(select(Agent).where(Agent.did == agent_did))
    agent = result.scalar_one_or_none()
    if not agent:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail=f"Agent {agent_did} not found")
    if "revoked" in (agent.status, agent.enforcement_status):
        # a suspension would replace the revocation, and a later reinstatement would make the agent active again
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="The agent is revoked: there is nothing to suspend, and it cannot be reinstated")

    policy_row = await crud_enforcement.get_active_policy(db)
    policy_version = policy_row.version if policy_row else 1

    levers, action = await _suspend_recorded(db, agent, request.reason, admin, policy_version)

    return {
        "action_id": action.id,
        "agent_did": agent_did,
        "enforcement_status": agent.enforcement_status,
        "reason": request.reason,
        "levers": levers.as_dict(),
    }


@router.post("/agents/{agent_did}/reinstate", response_model=Dict[str, Any],
             summary="Reinstate suspended agent")
async def reinstate_agent(
    agent_did: str,
    request: ReinstateRequest,
    db: AsyncSession = Depends(get_db),
    admin: Developer = Security(security.require_admin_flag("admin_enforcement")),
):
    from sqlalchemy import select
    from agentvault_registry.models import Agent
    from datetime import datetime, timezone

    result = await db.execute(select(Agent).where(Agent.did == agent_did))
    agent = result.scalar_one_or_none()
    if not agent:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail=f"Agent {agent_did} not found")

    if "revoked" in (agent.status, agent.enforcement_status):
        # V0682 82-S2 (F1): the status too, since the coordinated reinstatement below would reactivate the TEG account
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Cannot reinstate a revoked agent")

    policy_row = await crud_enforcement.get_active_policy(db)
    policy_version = policy_row.version if policy_row else 1

    _old_status = agent.status
    # V0682 82-S2 (F1): the coordinated reinstatement, the mirror of suspend_agent's: the registry flip and its card
    # touch, the mTLS identity the suspension revoked, the TEG account and the cross-TEG block, and the owner's
    # status_changed webhook and push.
    from agentvault_registry.services.coordinated_suspension import coordinated_agent_reinstate
    levers = await coordinated_agent_reinstate(db, agent, actor=admin)
    agent.rewards_paused_until = None

    action = await crud_enforcement.create_enforcement_action(
        db=db,
        agent_did=agent_did,
        action_type="reinstate",
        trigger="admin_manual",
        trigger_reference=f"admin:{admin.id}: {request.reason}",
        amount=None,
        escalation_level=0,
        policy_version=policy_version,
        status="executed",
    )
    action.executed_at = datetime.now(timezone.utc)
    action.approved_by = f"did:developer:{admin.id}"
    await db.commit()

    # §TWOAGENT #30: the owner's `agent.reinstated` webhook (see suspend_agent); status_changed and the push came from
    # the coordinated reinstatement above.
    if _old_status == "suspended":
        _dispatch_owner_lifecycle(agent_did, "active", _old_status, request.reason, action.id)

    return {
        "action_id": action.id,
        "agent_did": agent_did,
        "enforcement_status": agent.enforcement_status,
        "reason": request.reason,
        "levers": levers.as_dict(),
    }


@router.get("/policy", response_model=Dict[str, Any],
            summary="Get active enforcement policy")
async def get_policy(
    db: AsyncSession = Depends(get_db),
    admin: Developer = Security(security.require_admin_flag("admin_enforcement")),
):
    row = await crud_enforcement.get_active_policy(db)
    if not row:
        return {
            "version": 0,
            "is_active": True,
            "modified_by": "factory_defaults",
            "policy_json": await crud_enforcement.get_policy_defaults(),
        }
    return {
        "id": row.id,
        "version": row.version,
        "is_active": row.is_active,
        "modified_by": row.modified_by,
        "modified_at": row.modified_at.isoformat(),
        "previous_version": row.previous_version,
        "policy_json": row.policy_json,
    }


@router.get("/policy/resolved", response_model=Dict[str, Any],
            summary="The policy this frame is ACTUALLY running (row merged onto defaults), with per-field provenance")
async def get_resolved_policy(
    db: AsyncSession = Depends(get_db),
    admin: Developer = Security(security.require_admin_flag("admin_enforcement")),
):
    """§FRAMEPOLICY — GET /policy returns the stored ROW, which is not what the
    frame runs: a row written before a section existed is missing that section,
    and every consumer silently falls back to the factory default (registry-a's
    row predates §REPBOND by five months and carries no slash_waterfall).

    This returns the RESOLVED document — the row deep-merged onto the defaults —
    plus, for every rule the frame's own code reads, whether the value was set
    HERE or is the shipped default. `policy_hash` is the same value published on
    the signed registry card and by /federation/policy-compliance.
    """
    from ..services.frame_policy import load as _load_frame_policy, GOVERNED_PATHS
    pol = await _load_frame_policy(db)
    return {
        "policy_version": pol.version,
        "policy_source": pol.source,
        "policy_hash": pol.hash(),
        "modified_by": pol.modified_by,
        "modified_at": pol.modified_at.isoformat() if pol.modified_at else None,
        "policy_json": pol.doc,
        "governed": pol.posture(GOVERNED_PATHS),
        "governed_paths": list(GOVERNED_PATHS),
    }


@router.put("/policy", response_model=Dict[str, Any],
            summary="Update enforcement policy (admin override)")
async def update_policy(
    request: UpdatePolicyRequest,
    db: AsyncSession = Depends(get_db),
    admin: Developer = Security(security.require_admin_flag("admin_enforcement")),
):
    modified_by = f"admin_override:developer_{admin.id}"
    return await _apply_policy_update(db, admin, request.policy_json, modified_by, request.reason)


async def _apply_policy_update(db: AsyncSession, admin: Developer, policy_json: Dict[str, Any],
                               modified_by: str, reason: str) -> Dict[str, Any]:
    """§REPBOND — ONE path for every policy write: validate (422 on a shape the engine
    could not execute), version, and when the SLASH WATERFALL changed, say so in the
    audit log and on the ledger (`SlashWaterfallChanged`) — the order a slash drains
    from is a security setting, not a preference."""
    # §FRAMEPOLICY (2026-09-11) — refuse a document the frame could not mean.
    # crud_enforcement.validate_policy_json checks the shapes the ENGINE must be
    # able to execute; it has no opinion on a key that does not exist, so until
    # now `standrd_quorum_percent` was accepted, stored, versioned, audited and
    # then read by nobody. An ignored rule is worse than a refused one.
    from ..services.frame_policy import validate_document as _validate_policy_doc
    from ..services.frame_policy import resolve as _resolve_policy
    _problems = _validate_policy_doc(_resolve_policy(policy_json))
    _unknown = [p for p in _problems if p.startswith("unknown policy key")]
    _bad = [p for p in _problems if not p.startswith("unknown policy key")]
    if _unknown or _bad:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="policy refused: " + "; ".join((_unknown + _bad)[:8]),
        )

    before_row = await crud_enforcement.get_active_policy(db)
    before_wf = (before_row.policy_json if before_row and before_row.policy_json
                 else crud_enforcement.DEFAULT_POLICY_JSON).get("slash_waterfall")
    kept: Dict[str, str] = {}

    def _keep(new_row: Any) -> None:
        """The audit row of a changed waterfall, in the new version's own transaction (V0687 87-EV)."""
        after = (new_row.policy_json or {}).get("slash_waterfall")
        if after != before_wf:
            kept["audit_id"] = act_words.keep(
                db, action="enforcement.slash_waterfall.changed", actor=act_words.administrator(admin),
                target_type="enforcement_policy", target_id=new_row.id, words={"reason": reason}, severity="warning",
                before=before_wf, after=after)

    try:
        new_policy = await crud_enforcement.update_policy(
            db=db, new_policy_json=policy_json, modified_by=modified_by, keep=_keep,
        )
    except ValueError as ve:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"policy refused: {ve}")
    logger.info(f"[EnforcementAdmin] Policy updated to v{new_policy.version} by {email_for_log(admin.email)}")
    after_wf = (new_policy.policy_json or {}).get("slash_waterfall")
    waterfall_changed = before_wf != after_wf
    if waterfall_changed:
        try:
            from agentvault_registry.event_emitter import get_event_emitter
            emitter = get_event_emitter()
            if emitter is not None:
                await emitter.emit(  # §EMITKEY: emit(), not emit_event()
                    aggregate_id=f"enforcement_policy:{new_policy.id}",
                    event_type="SlashWaterfallChanged",
                    data={"policy_id": new_policy.id, "version": new_policy.version,
                                "before": before_wf, "after": after_wf, "audit_id": kept.get("audit_id"),
                                "modified_by": modified_by},
                    idempotency_key=f"slashwf-policy-{new_policy.id}",
                )
        except Exception as e:  # noqa: BLE001
            logger.error(f"[EnforcementAdmin] SlashWaterfallChanged emit failed: {e}")
    return {
        "id": new_policy.id,
        "version": new_policy.version,
        "is_active": new_policy.is_active,
        "modified_by": new_policy.modified_by,
        "modified_at": new_policy.modified_at.isoformat(),
        "slash_waterfall_changed": waterfall_changed,
    }


class PolicySectionUpdate(BaseModel):
    value: Any
    reason: str = Field(..., min_length=1, max_length=500)


@router.get("/policy/section/{name}", response_model=Dict[str, Any],
            summary="One section of the active enforcement policy (e.g. slash_waterfall, staking_reputation, reputation_bond)")
async def get_policy_section(
    name: str,
    db: AsyncSession = Depends(get_db),
    admin: Developer = Security(security.require_admin_flag("admin_enforcement")),
):
    if name not in crud_enforcement.DEFAULT_POLICY_JSON:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"unknown policy section {name!r}")
    row = await crud_enforcement.get_active_policy(db)
    pj = row.policy_json if row and row.policy_json else crud_enforcement.DEFAULT_POLICY_JSON
    return {"section": name, "value": pj.get(name, crud_enforcement.DEFAULT_POLICY_JSON.get(name)),
            "default": crud_enforcement.DEFAULT_POLICY_JSON.get(name),
            "version": row.version if row else 0, "source": "policy" if row and name in (row.policy_json or {}) else "default"}


@router.put("/policy/section/{name}", response_model=Dict[str, Any],
            summary="Replace ONE section of the enforcement policy (validated, versioned, audited)")
async def put_policy_section(
    name: str,
    body: PolicySectionUpdate,
    db: AsyncSession = Depends(get_db),
    admin: Developer = Security(security.require_admin_flag("admin_enforcement")),
):
    if name not in crud_enforcement.DEFAULT_POLICY_JSON:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"unknown policy section {name!r}")
    row = await crud_enforcement.get_active_policy(db)
    import copy as _copy
    pj = _copy.deepcopy(row.policy_json if row and row.policy_json else crud_enforcement.DEFAULT_POLICY_JSON)
    pj[name] = body.value
    modified_by = f"admin_section:{name}:developer_{admin.id}"
    out = await _apply_policy_update(db, admin, pj, modified_by, body.reason)
    out["section"] = name
    return out


@router.get("/policy/defaults", response_model=Dict[str, Any],
            summary="Get factory default enforcement policy")
async def get_policy_defaults(
    admin: Developer = Security(security.require_admin_flag("admin_enforcement")),
):
    return await crud_enforcement.get_policy_defaults()


@router.get("/pending", response_model=Dict[str, Any],
            summary="List pending enforcement actions requiring approval")
async def list_pending_actions(
    action_type: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    admin: Developer = Security(security.require_admin_flag("admin_enforcement")),
):
    """One page of the actions waiting for an administrator's decision, newest first: `items`, `page`, `per_page`, and
    `total`, the number of waiting actions under the same filter (pages of `per_page` cover them all)."""
    actions = await crud_enforcement.get_pending_enforcement_actions(
        db=db, action_type=action_type, page=page, per_page=per_page
    )
    # V0682 82-SM: the whole queue's size under the same filter, so a reader of one page knows whether more wait
    total = await crud_enforcement.count_pending_enforcement_actions(db=db, action_type=action_type)
    # V0683 83-FF: the steps a decision that stopped already made for each slash (null: their records could not be read)
    from agentvault_registry.services import slash_steps
    steps = await slash_steps.made_for(db, *[f"slash-{a.id}" for a in actions])
    return {
        "items": [
            {
                "id": a.id,
                "agent_did": a.agent_did,
                "action_type": a.action_type,
                "trigger": a.trigger,
                "trigger_reference": a.trigger_reference,
                "amount": a.amount,
                "escalation_level": a.escalation_level,
                "correlation_count": a.correlation_count,
                "correlation_multi": a.correlation_multi,
                "policy_version": a.policy_version,
                "created_at": a.created_at.isoformat(),
                "steps_made": None if steps is slash_steps.UNREADABLE else
                [x.view() for x in steps if x.slash_ref == f"slash-{a.id}"],
            }
            for a in actions
        ],
        "page": page,
        "per_page": per_page,
        "total": total,
    }


@router.post("/pending/{action_id}/approve", response_model=Dict[str, Any],
             summary="Approve and execute a pending enforcement action")
async def approve_pending_action(
    action_id: str,
    db: AsyncSession = Depends(get_db),
    admin: Developer = Security(security.require_admin_flag("admin_enforcement")),
):
    from agentvault_registry.services.enforcement_engine import get_enforcement_engine

    # V0682 82-S2 (F12): the approval locks the action and the execution runs in the same transaction (it commits), so
    # a second approval, or a rejection, made at the same moment waits and then finds the action decided (409).
    try:
        action = await crud_enforcement.approve_enforcement_action(
            db=db, action_id=action_id, approved_by=f"did:developer:{admin.id}"
        )
    except crud_enforcement.EnforcementActionDecided as e:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail=f"Enforcement action {action_id} was already decided: {e}")
    if not action:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail=f"Pending action {action_id} not found")

    engine = get_enforcement_engine()
    from agentvault_registry.services import slash_order
    try:
        action = await engine.execute_enforcement_action(db, action)
    except slash_order.DecisionRunning:
        # V0683 83-FE: another decision on this slash runs now (its drain commits between steps)
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail=f"Another decision on enforcement action {action_id} is running now; read it again")
    wait = getattr(action, "funds_hold_wait", None)
    if wait:
        # V0683 83-FE: the slash waits for a funds hold; the approval was not recorded and nothing was taken
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=423, content={**wait, "action_id": action.id, "status": action.status,
                                                      "approved_by": action.approved_by})
    stopped = getattr(action, "decision_stopped", None)
    if stopped:
        # V0683 83-FF: the decision stopped before its next step (its lock ended): what it made stays made, the
        # approval was taken back, and approving again makes only the steps not yet made
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=409, content={**stopped, "action_id": action.id, "status": action.status,
                                                      "approved_by": action.approved_by})
    conflict = getattr(action, "decision_conflict", None)
    if conflict:
        # V0683 83-FF: another decision ended the action while this one made its steps: nothing was written over it,
        # and the administrators were told
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=409, content={**conflict, "action_id": action.id, "status": action.status})

    return {
        "id": action.id,
        "status": action.status,
        "executed_at": action.executed_at.isoformat() if action.executed_at else None,
        "approved_by": action.approved_by,
    }


@router.post("/pending/{action_id}/reject", response_model=Dict[str, Any],
             summary="Reject a pending enforcement action")
async def reject_pending_action(
    action_id: str,
    request: RejectActionRequest,
    db: AsyncSession = Depends(get_db),
    admin: Developer = Security(security.require_admin_flag("admin_enforcement")),
):
    from agentvault_registry.services import slash_order, slash_steps
    try:
        # V0683 83-FE: not while an approval of the same slash runs (its drain commits between steps)
        async with slash_order.one_decision(db, f"enforcement-{action_id}"):
            # V0683 83-FF: a slash whose decision stopped after it took something is not closed as if nothing was taken
            pending = (await db.execute(sa_text("SELECT status FROM enforcement_actions WHERE id = :i"),
                                        {"i": action_id})).scalar() == "pending_approval"
            steps = await slash_steps.made_for(db, f"slash-{action_id}") if pending else []
            refused = slash_steps.refusal(steps)
            if refused:
                await db.rollback()
                from fastapi.responses import JSONResponse
                return JSONResponse(status_code=409, content={
                    "error": "slash_steps_made", "message": refused, "action_id": action_id,
                    "status": "pending_approval", "slash_ref": f"slash-{action_id}",
                    "steps_made": None if steps is slash_steps.UNREADABLE else [x.view() for x in steps]})
            action = await crud_enforcement.reject_enforcement_action(
                db=db, action_id=action_id, rejected_reason=request.reason
            )
    except slash_order.DecisionRunning:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail=f"Another decision on enforcement action {action_id} is running now; read it again")
    except crud_enforcement.EnforcementActionDecided as e:   # V0682 82-S2 (F12)
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail=f"Enforcement action {action_id} was already decided: {e}")
    if not action:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail=f"Pending action {action_id} not found")
    return {
        "id": action.id,
        "status": action.status,
        "rejected_reason": action.rejected_reason,
    }


# ============================================================================
# Phase 3 Pull: Registry-Level Quarantine & Blacklist Management
# Routes: /api/v1/admin/enforcement/registries/*
# ============================================================================

from sqlalchemy import select as sa_select
from agentvault_registry.models import FederatedRegistryCompliance, PeerRegistry
from agentvault_registry.services.federation_compliance_monitor import (
    NotQuarantined,
    get_federation_compliance_monitor,
)
from agentvault_registry.core.base_network_params import DriftSeverity


class RegistryQuarantineRequest(BaseModel):
    reason: str = Field(..., min_length=5, max_length=500)
    grace_hours: int = Field(0, ge=0, le=336, description="Grace period in hours (0 = immediate)")


class RegistryLiftQuarantineRequest(BaseModel):
    new_policy_hash: str = Field(
        ..., min_length=64, max_length=64,
        description="SHA-256 hash of the corrected policy JSON submitted by the operator"
    )


class RegistryBlacklistRequest(BaseModel):
    reason: str = Field(
        ..., min_length=10, max_length=500,
        description="Detailed reason for blacklisting (IRREVERSIBLE from API)"
    )


@router.get("/registries/quarantined",
            summary="List all currently quarantined federated registries")
async def list_quarantined_registries(
    db: AsyncSession = Depends(get_db),
    admin: Developer = Security(security.require_admin_flag("admin_enforcement")),
):
    """Return all peers currently in quarantined state with their compliance context."""
    result = await db.execute(
        sa_select(FederatedRegistryCompliance, PeerRegistry)
        .join(PeerRegistry, FederatedRegistryCompliance.peer_registry_id == PeerRegistry.id)
        .where(FederatedRegistryCompliance.federation_status == "quarantined")
    )
    rows = result.all()

    return {
        "quarantined_count": len(rows),
        "registries": [
            {
                "peer_registry_id": compliance.peer_registry_id,
                "peer_name": peer.name,
                "peer_url": peer.base_url,
                "federation_status": compliance.federation_status,
                "quarantine_reason": compliance.quarantine_reason,
                "quarantine_since": compliance.quarantine_since.isoformat()
                    if compliance.quarantine_since else None,
                "grace_expires": compliance.quarantine_grace_expires.isoformat()
                    if compliance.quarantine_grace_expires else None,
                "grace_active": compliance.in_grace_period(),
                "compliance_score": compliance.compliance_score,
                "drift_events_count": compliance.drift_events_count,
                "consecutive_poll_failures": compliance.consecutive_poll_failures,
            }
            for compliance, peer in rows
        ],
    }


@router.post("/registries/{peer_id}/quarantine",
             summary="Manually quarantine a federated registry (admin decision)")
async def quarantine_registry(
    peer_id: int,
    request: RegistryQuarantineRequest,
    db: AsyncSession = Depends(get_db),
    admin: Developer = Security(security.require_admin_flag("admin_enforcement")),
):
    """Manually transition a federated peer to QUARANTINED state."""
    monitor = get_federation_compliance_monitor()
    try:
        await monitor.trigger_quarantine(
            db=db,
            peer_id=peer_id,
            reason=request.reason,
            severity=DriftSeverity.HIGH,
            grace_hours=request.grace_hours,
            admin_email=admin.email,
            admin_id=admin.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))

    return {
        "peer_registry_id": peer_id,
        "federation_status": "quarantined",
        "grace_hours": request.grace_hours,
        "quarantined_by": admin.email,
    }


@router.post("/registries/{peer_id}/lift-quarantine",
             summary="Lift quarantine after operator submits corrected policy")
async def lift_registry_quarantine(
    peer_id: int,
    request: RegistryLiftQuarantineRequest,
    db: AsyncSession = Depends(get_db),
    admin: Developer = Security(security.require_admin_flag("admin_enforcement")),
):
    """Restore FEDERATED status once operator has corrected the policy drift."""
    monitor = get_federation_compliance_monitor()
    try:
        await monitor.lift_quarantine(
            db=db,
            peer_id=peer_id,
            new_policy_hash=request.new_policy_hash,
            admin_email=admin.email,
            admin_id=admin.id,
        )
    except NotQuarantined as exc:      # §MCPTEST30 (V0638): a federated peer has no quarantine to lift
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    return {
        "peer_registry_id": peer_id,
        "federation_status": "federated",
        "new_policy_hash": request.new_policy_hash,
        "lifted_by": admin.email,
    }


@router.post("/registries/{peer_id}/blacklist",
             summary="Permanently blacklist a federated registry (IRREVERSIBLE from API)")
async def blacklist_registry(
    peer_id: int,
    request: RegistryBlacklistRequest,
    db: AsyncSession = Depends(get_db),
    admin: Developer = Security(security.require_admin_flag("admin_enforcement")),
):
    """
    Permanently blacklist a federated registry.

    ⚠️  IRREVERSIBLE from the API. Requires direct DB intervention to undo.
    The UI must show a confirmation dialog before calling this endpoint.
    Emits RegistryBlacklisted event to the immutable EventStore.
    """
    monitor = get_federation_compliance_monitor()
    try:
        await monitor.trigger_blacklist(
            db=db,
            peer_id=peer_id,
            reason=request.reason,
            admin_email=admin.email,
            automated=False,
            admin_id=admin.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))

    return {
        "peer_registry_id": peer_id,
        "federation_status": "blacklisted",
        "reason": request.reason,
        "blacklisted_by": admin.email,
        "warning": "This action is IRREVERSIBLE from the API.",
    }


# ── V0682 82-FH: the funds hold (services/funds_hold) ────────────────────────────────────────────────────────────
# A hold keeps an agent's units in its account while a person looks at it; the TEG holds the money, these routes take the
# acts and keep their record. Every act takes the enforcement flag and, with FUNDS_HOLD_PRESENCE on (the default), a
# person's presence: placing and renewing a code or the phone, releasing and escalating the phone. A refusal answers
# {"error", "message", ...}; 428 carries the step-up challenge to approve and send again with challenge_id.

from decimal import Decimal as _Decimal
from fastapi.responses import JSONResponse as _JSONResponse


class FundsHoldPresence(BaseModel):
    totp_code: Optional[str] = Field(default=None, max_length=16)
    challenge_id: Optional[str] = Field(default=None, max_length=44)
    act_id: Optional[str] = Field(default=None, min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")


class FundsHoldPlaceRequest(FundsHoldPresence):
    source: Literal["admin", "claim"] = "admin"
    amount: Optional[_Decimal] = Field(default=None, gt=0, description="a claim's hold: the claimed amount; an admin's "
                                                                        "hold covers the whole account (leave it empty)")
    reason: str = Field(..., min_length=20, max_length=4000, description="the statement of reasons the owner is sent, "
                                                                         "in words")
    claim_ref: Optional[str] = Field(default=None, max_length=255)
    also_suspend: bool = False
    # the registry marks a placement's act id fhp_ (services/funds_hold.place), so the caller's own is at most 60
    act_id: Optional[str] = Field(default=None, min_length=8, max_length=60, pattern=r"^[A-Za-z0-9_.:-]+$")


class FundsHoldReleaseRequest(FundsHoldPresence):
    reason: Literal["released", "resolved"] = "released"


class FundsHoldEscalateRequest(FundsHoldPresence):
    max_amount: _Decimal = Field(..., gt=0, description="the most the slash may take out of the held account, its bond, "
                                                        "its locks and its units together")
    slash_ref: str = Field(..., min_length=7, max_length=300,
                           description="the one slash this lets take money, as its answer names it: "
                                       "slash-<enforcement action id> or settlement-approve-<settlement id>; it must be "
                                       "waiting for approval")
    escalation_id: Optional[str] = Field(default=None, min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")


def _refused(e: Any) -> _JSONResponse:
    # a JSONResponse, never HTTPException(detail=dict): the problem-details handler would turn the challenge into a string
    return _JSONResponse(status_code=e.status, content=e.body())


async def _held_agent(db: AsyncSession, agent_did: str):
    from sqlalchemy import select
    from agentvault_registry.models import Agent
    agent = (await db.execute(select(Agent).where(Agent.did == agent_did))).scalar_one_or_none()
    if agent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Agent {agent_did} not found")
    return agent


@router.get("/funds-holds", response_model=Dict[str, Any], summary="The funds holds in force on this registry")
async def list_funds_holds(
    db: AsyncSession = Depends(get_db),
    admin: Developer = Security(security.require_admin_flag("admin_enforcement")),
    include_ended: bool = Query(False),
    limit: int = Query(100, ge=1, le=500),
):
    from sqlalchemy import select
    from agentvault_registry.models import AgentFundsHold
    from agentvault_registry.services import funds_hold as fh
    q = select(AgentFundsHold)
    if not include_ended:
        q = q.where(AgentFundsHold.released_at.is_(None))
    rows = (await db.execute(q.order_by(AgentFundsHold.released_at.isnot(None), AgentFundsHold.placed_at.desc())
                             .limit(limit))).scalars().all()
    return {"mode": fh.mode(), "presence": fh.presence_mode(), "holds": [fh.hold_out(h) for h in rows]}


@router.get("/agents/{agent_did}/funds-hold", response_model=Dict[str, Any], summary="An agent's funds holds")
async def get_funds_holds(
    agent_did: str,
    db: AsyncSession = Depends(get_db),
    admin: Developer = Security(security.require_admin_flag("admin_enforcement")),
):
    from agentvault_registry.services import funds_hold as fh
    await _held_agent(db, agent_did)
    try:
        holds = await fh.holds_of_agent(db, agent_did)
        purse = await fh.purse_of(db, agent_did)
    except fh.FundsHoldError as e:      # the account an agent spends could not be read (503)
        return _refused(e)
    out = []
    for h in holds:
        item = fh.hold_out(h)
        item["acts"] = await fh.acts_of(db, h)
        out.append(item)
    return {"agent_did": agent_did, "purse_did": purse, "held_on_purse": purse != agent_did, "mode": fh.mode(),
            "presence": fh.presence_mode(), "held": any(h.released_at is None for h in holds), "holds": out}


@router.get("/agents/{agent_did}/funds-hold/context", response_model=Dict[str, Any],
            summary="Where an agent's money could have gone: its owner's other agents, what it sent them, its spawned agents")
async def get_funds_hold_context(
    agent_did: str,
    db: AsyncSession = Depends(get_db),
    admin: Developer = Security(security.require_admin_flag("admin_enforcement")),
    days: int = Query(14, ge=1, le=90),
):
    from agentvault_registry.services import funds_hold as fh
    agent = await _held_agent(db, agent_did)
    try:
        return await fh.context(db, agent, days=days)
    except fh.FundsHoldError as e:      # the account the agent spends could not be read (503)
        return _refused(e)


@router.post("/agents/{agent_did}/funds-hold", summary="Place a funds hold (the enforcement flag and a person's presence)")
async def place_funds_hold(
    agent_did: str,
    body: FundsHoldPlaceRequest,
    db: AsyncSession = Depends(get_db),
    admin: Developer = Security(security.require_admin_flag("admin_enforcement")),
):
    from agentvault_registry.services import funds_hold as fh
    agent = await _held_agent(db, agent_did)
    try:
        if fh.mode() == "off":
            raise fh.FundsHoldError(409, fh.OFF_CODE, f"the funds hold is off on this registry ({fh.ENV}); nothing was held")
        purse = await fh.purse_of(db, agent.did)
        facts = fh.place_facts(agent.did, purse, body.source, body.amount, " ".join(body.reason.split()), body.also_suspend)
        method = await fh.presence(db, admin, act="place", agent_did=agent.did, facts=facts, totp_code=body.totp_code,
                                   challenge_id=body.challenge_id)
        hold = await fh.place(db, admin, agent, source=body.source, amount=body.amount, reason=body.reason,
                              claim_ref=body.claim_ref, also_suspend=body.also_suspend, presence_method=method,
                              act_id=body.act_id)
    except fh.FundsHoldError as e:
        return _refused(e)
    out: Dict[str, Any] = {"hold": fh.hold_out(hold)}
    if body.also_suspend:
        # D1: the box runs the suspend route's own steps; the hold stands whatever they answer, and never reinstates
        if "revoked" in (agent.status, agent.enforcement_status):
            out["suspension"] = {"done": False, "why": "the agent is revoked: there is nothing to suspend"}
        else:
            try:
                policy_row = await crud_enforcement.get_active_policy(db)
                levers, action = await _suspend_recorded(db, agent, f"funds hold {hold.teg_hold_id}: {hold.reason}"[:500],
                                                         admin, policy_row.version if policy_row else 1)
                out["suspension"] = {"done": True, "action_id": action.id, "levers": levers.as_dict()}
            except Exception as exc:  # noqa: BLE001
                logger.error("[FUNDS-HOLD] also-suspend of %s with hold %s failed: %s", agent.did, hold.teg_hold_id, exc)
                out["suspension"] = {"done": False, "why": "the suspension failed; the hold stands: suspend the agent "
                                                           "from its own control"}
    return out


@router.post("/agents/{agent_did}/funds-hold/{hold_id}/renew", summary="Renew a funds hold (a person's presence)")
async def renew_funds_hold(
    agent_did: str,
    hold_id: str,
    body: FundsHoldPresence,
    db: AsyncSession = Depends(get_db),
    admin: Developer = Security(security.require_admin_flag("admin_enforcement")),
):
    from agentvault_registry.services import funds_hold as fh
    try:
        hold = await fh.load_hold(db, agent_did, hold_id)
        fh.refuse_teg_gone(hold, "renewed")     # V0683 83-FF: before a person is asked to confirm anything
        method = await fh.presence(db, admin, act="renew", agent_did=hold.agent_did,
                                   facts=fh.hold_facts("renew", hold, lasts_hours=int(fh.DURATION[hold.source].total_seconds() // 3600)),
                                   totp_code=body.totp_code, challenge_id=body.challenge_id)
        hold = await fh.renew(db, admin, hold, presence_method=method, act_id=body.act_id)
    except fh.FundsHoldError as e:
        return _refused(e)
    return {"hold": fh.hold_out(hold)}


@router.post("/agents/{agent_did}/funds-hold/{hold_id}/release", summary="Release a funds hold (the phone's presence)")
async def release_funds_hold(
    agent_did: str,
    hold_id: str,
    body: FundsHoldReleaseRequest,
    db: AsyncSession = Depends(get_db),
    admin: Developer = Security(security.require_admin_flag("admin_enforcement")),
):
    from agentvault_registry.services import funds_hold as fh
    try:
        hold = await fh.load_hold(db, agent_did, hold_id)
        if hold.released_at is not None:
            raise fh.FundsHoldError(409, "funds_hold_released", f"hold {hold.teg_hold_id} has ended ({hold.release_reason})")
        method = await fh.presence(db, admin, act="release", agent_did=hold.agent_did,
                                   facts=fh.hold_facts("release", hold, release_reason=body.reason),
                                   totp_code=body.totp_code, challenge_id=body.challenge_id)
        hold = await fh.release(db, admin, hold, reason=body.reason, presence_method=method, act_id=body.act_id)
    except fh.FundsHoldError as e:
        return _refused(e)
    return {"hold": fh.hold_out(hold), "teg_released": hold.teg_released_at is not None}


@router.post("/agents/{agent_did}/funds-hold/{hold_id}/escalate",
             summary="Let a slash take up to an amount out of a held account (the phone's presence)")
async def escalate_funds_hold(
    agent_did: str,
    hold_id: str,
    body: FundsHoldEscalateRequest,
    db: AsyncSession = Depends(get_db),
    admin: Developer = Security(security.require_admin_flag("admin_enforcement")),
):
    from agentvault_registry.services import funds_hold as fh
    try:
        hold = await fh.load_hold(db, agent_did, hold_id)
        if fh.mode() == "off":
            raise fh.FundsHoldError(409, fh.OFF_CODE, f"the funds hold is off on this registry ({fh.ENV}); nothing was escalated")
        if hold.released_at is not None:
            raise fh.FundsHoldError(409, "funds_hold_released", f"hold {hold.teg_hold_id} has ended ({hold.release_reason})")
        fh.refuse_teg_gone(hold, "escalated")   # V0683 83-FF: before a person is asked to confirm anything
        slash = await fh.pending_slash(db, hold, body.slash_ref)
        method = await fh.presence(db, admin, act="escalate", agent_did=hold.agent_did,
                                   facts=fh.hold_facts("escalate", hold, max_amount=body.max_amount,
                                                       slash_ref=slash["slash_ref"], slash_amount=slash["slash_amount"]),
                                   totp_code=body.totp_code, challenge_id=body.challenge_id)
        esc = await fh.escalate(db, admin, hold, max_amount=body.max_amount, presence_method=method, slash=slash,
                                escalation_id=body.escalation_id, act_id=body.act_id)
    except fh.FundsHoldError as e:
        return _refused(e)
    return {"hold": fh.hold_out(hold), "escalation": esc}
