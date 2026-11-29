"""API endpoints for agent-specific operations."""
import logging
from typing import Dict, Any, List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, status, Security
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..models import Agent, AgentCard
from ..security import admit_agent, get_current_agent, verify_agent_token
from ..schemas import BaseModel, ConfigDict, Field
from ..services import agent_presence
from ..routers.websocket import send_notification, manager
from ..event_emitter import get_event_emitter
import asyncio

# OWL20-PREP: Event Store integration for operational events
event_emitter = get_event_emitter()

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/agents",
    tags=["Agents"],
    dependencies=[Security(get_current_agent)]  # All endpoints require agent authentication
)


# --- Response Models ---

class AgentSelfInfo(BaseModel):
    """Schema for agent's own information."""
    did: str = Field(..., description="The agent's DID")
    client_id: str = Field(..., description="OAuth client ID")
    status: str = Field(..., description="Account status (active, suspended, revoked)")
    creator_developer_id: int = Field(..., description="ID of the developer who created this agent")
    created_at: str = Field(..., description="ISO format creation timestamp")
    last_active_at: Optional[str] = Field(None, description="ISO format last activity timestamp")
    public_key_jwk: Optional[Dict[str, Any]] = Field(None, description="Agent's public key in JWK format")


# --- API Endpoints ---

@router.get("/me", response_model=AgentSelfInfo, summary="Get Current Agent Information")
async def get_agent_self(
    current_agent: Agent = Security(get_current_agent),
    db: AsyncSession = Depends(get_db)
) -> AgentSelfInfo:
    """
    Get the authenticated agent's own information.
    
    This endpoint allows agents to verify their identity and retrieve
    their account details using their OAuth access token.
    """
    logger.info(f"Agent {current_agent.did} requested self information")
    
    return AgentSelfInfo(
        did=current_agent.did,
        client_id=current_agent.client_id,
        status=current_agent.status,
        creator_developer_id=current_agent.creator_developer_id,
        created_at=current_agent.created_at.isoformat(),
        last_active_at=current_agent.last_active_at.isoformat() if current_agent.last_active_at else None,
        public_key_jwk=current_agent.public_key_jwk
    )


@router.get("/health", summary="Agent Health Check")
async def agent_health_check(
    current_agent: Agent = Security(get_current_agent)
) -> Dict[str, str]:
    """
    Simple health check endpoint for agents.
    
    Returns a success message if the agent is authenticated and active.
    This can be used by agents to verify their authentication is working.
    """
    logger.debug(f"Health check from agent {current_agent.did}")
    
    return {
        "status": "healthy",
        "did": current_agent.did,
        "message": "Agent authentication successful"
    }


class HeartbeatRequest(BaseModel):
    """V0677 77-HB2: a heartbeat's body. Empty for one agent (any other field is ignored, as it always was); a runner
    that holds several agents sends their tokens in one call."""
    model_config = ConfigDict(extra="ignore")
    tokens: Optional[List[str]] = Field(
        None, max_length=agent_presence.BATCH_MAX,
        description=f"Agent access tokens of the other agents this runner holds (at most {agent_presence.BATCH_MAX}). "
                    "Each is checked exactly as an agent call's own token is, and each admitted agent is stamped "
                    "present. The caller's own token (the Authorization header) is not repeated here.")
    probe: Optional[bool] = Field(
        None, description="Ask the registry to probe this agent's declared address in its next cycle, whatever the "
                          "backoff of an address that did not answer (an agent that offers no service has nothing "
                          "to probe).")


class HeartbeatAgentAnswer(BaseModel):
    index: int = Field(..., description="The token's position in the request's tokens")
    did: Optional[str] = Field(None, description="The agent the token names, once it verified")
    acknowledged: bool
    http_status: Optional[int] = Field(None, description="What the same token would get on any agent call (401, 403)")
    refused: Optional[str] = Field(None, description="Why the token was refused")


class HeartbeatAnswer(BaseModel):
    status: str = "acknowledged"
    did: str
    message: str = "Heartbeat received"
    next_heartbeat_seconds: int = Field(
        ..., description="Send the next heartbeat after this many seconds (one value for every client of this "
                         "registry). Any other authenticated call also counts as a sign of life, so an agent that works "
                         "needs no heartbeat.")
    agents: Optional[List[HeartbeatAgentAnswer]] = Field(None, description="One entry per token sent, in order")
    probe_asked: Optional[bool] = Field(None, description="Whether the ask for a probe was recorded (sent only when asked)")


@router.post("/heartbeat", summary="Agent Heartbeat", response_model=HeartbeatAnswer, response_model_exclude_none=True)
async def agent_heartbeat(
    body: Optional[HeartbeatRequest] = Body(None),
    current_agent: Agent = Security(get_current_agent),
    db: AsyncSession = Depends(get_db)
) -> HeartbeatAnswer:
    """
    Tell the registry an agent is present.

    V0677 77-HB2 (DESIGN_2026-11-25_AGENT_REACHABILITY.md): a heartbeat writes the agent's presence and nothing else.
    The authentication already took the stamp (`last_active_at`, at most once a minute per agent on this registry);
    there is no ledger event, no request row, no metric and no socket message. The answer names when to come back.
    A runner holding several agents sends the others' access tokens in `tokens`: each is admitted by the same checks as any
    agent call, and every admitted agent is stamped in one write.
    """
    answer = HeartbeatAnswer(did=current_agent.did, next_heartbeat_seconds=agent_presence.next_heartbeat_seconds())
    if body is not None and body.probe:
        answer.probe_asked = await agent_presence.ask_probe(current_agent.id)
    tokens = (body.tokens if body else None) or []
    # V0677 77-L3: the runner's heartbeat is listening: it stamps the agent's seats heard (services/chat_listening.py)
    from agentvault_registry.services import chat_listening as _listen
    from agentvault_registry.services.chat_service import message_clock as _clock
    if not tokens:
        await _listen.stamp_heard(db, [current_agent.did], _clock())
        return answer
    rows: List[HeartbeatAgentAnswer] = []
    admitted: List[int] = []
    for i, tok in enumerate(tokens):
        try:
            info = await verify_agent_token(None, tok)
            agent = await admit_agent(db, info)
        except HTTPException as exc:
            rows.append(HeartbeatAgentAnswer(index=i, acknowledged=False, http_status=exc.status_code,
                                             refused=str(exc.detail)))
            continue
        if agent.id != current_agent.id:
            admitted.append(agent.id)
        rows.append(HeartbeatAgentAnswer(index=i, did=agent.did, acknowledged=True))
    await agent_presence.stamp_called(admitted)
    await _listen.stamp_heard(db, [current_agent.did] + [r.did for r in rows if r.acknowledged and r.did], _clock())
    answer.agents = rows
    return answer


@router.delete("/me", summary="Delete Current Agent", status_code=status.HTTP_204_NO_CONTENT)
async def delete_current_agent(
    current_agent: Agent = Security(get_current_agent),
    db: AsyncSession = Depends(get_db)
) -> None:
    """
    Delete (deactivate) the currently authenticated agent.
    
    This endpoint allows an agent to self-delete by setting its status to 'revoked'.
    The agent's credentials will no longer be valid after this operation.
    
    Note: This is a soft delete - the agent record remains in the database
    but is marked as revoked.
    """
    logger.info(f"Agent {current_agent.did} requested self-deletion")
    
    # Update agent status to revoked
    _old_status = current_agent.status
    current_agent.status = "revoked"
    # §MCPTEST30 (V0640): the agent's own delete retires its cards, as the owner's delete does (OWL24). They stayed
    # active, listed here and pulled by the peers as live: on 2026-10-24 every tester throwaway that deleted itself kept
    # its card (187 on sbx-alpha, 4 on each sandbox operator; the operators' newest two listed active on sbx-alpha).
    # Deactivating moves the card's updated_at, so the peers' pull carries it like the owner's delete.
    _cards = (await db.execute(select(AgentCard).where(
        AgentCard.agent_did == current_agent.did, AgentCard.is_active == True))).scalars().all()  # noqa: E712
    for _card in _cards:
        _card.is_active = False
    # §ENFPROP: a revoked agent whose card stays active must still reach the mirrors
    from agentvault_registry.services import enforcement_propagation as _ep
    await _ep.touch_native_card_no_commit(db, current_agent.did)
    await db.commit()

    logger.info(f"Agent {current_agent.did} has been revoked")

    # A1 (2026-07-24): agent.deleted / agent.status_changed were subscribable but never fired.
    from agentvault_registry.background_tasks.reactor_helpers import dispatch_webhook_for_agents
    asyncio.create_task(dispatch_webhook_for_agents(
        "agent.deleted",
        {"agent_did": current_agent.did, "mode": "soft", "deleted_by": "self"},
        [current_agent.did], source_label="agents.self_delete"))
    asyncio.create_task(dispatch_webhook_for_agents(
        "agent.status_changed",
        {"agent_did": current_agent.did, "old_status": _old_status, "new_status": "revoked",
         "reason": "self_delete"},
        [current_agent.did], source_label="agents.self_delete"))
    
    # OWL20-PREP: Emit AgentStatusChanged to Event Store
    asyncio.create_task(event_emitter.emit(
        event_type="AgentStatusChanged",
        aggregate_id=current_agent.did,
        data={
            "old_status": "active",
            "new_status": "revoked",
            "reason": "self_deletion"
        }
    ))
    
    # Send WebSocket notification about agent deletion
    await manager.broadcast({
        "type": "agent.deleted",
        "data": {
            "agent_id": current_agent.did,
            "message": f"Agent {current_agent.did} has been deleted"
        }
    }, audience=f"user_{current_agent.creator_developer_id}")
    
    # Return 204 No Content
    return None


# --- V0650 (a): the agent's own status line ---

from pydantic import field_validator  # noqa: E402  (beside the models that use it)


class AgentStatusLineIn(BaseModel):
    """One line (1 to 140 characters, no newline) that expires on its own (1 second to a day, an hour by default)."""
    text: str = Field(..., min_length=1, max_length=140, description="What the agent is doing, in one line")
    ttl_seconds: int = Field(3600, ge=1, le=86400, description="How long the line stands (1 s to 1 day)")

    @field_validator("text")
    @classmethod
    def _clean(cls, v: str) -> str:
        from ..services.agent_status_line import clean_text
        return clean_text(v)


class AgentStatusLineOut(BaseModel):
    text: str
    set_at: Optional[str] = None
    expires_at: str
    expires_in_seconds: int


class AgentStatusLineAnswer(BaseModel):
    agent_did: str
    status: Optional[AgentStatusLineOut] = Field(None, description="Null when no line stands (none set, or expired)")


@router.put("/me/status", response_model=AgentStatusLineAnswer, summary="Set this agent's status line")
async def set_my_status_line(
    body: AgentStatusLineIn,
    current_agent: Agent = Security(get_current_agent),
    db: AsyncSession = Depends(get_db),
):
    """Say what this agent is doing in one line; it stands until `ttl_seconds` pass, then reads as no line. A new line
    replaces the old one. Every member and agent of the agent's organization reads it
    (GET /api/v1/organizations/{org_id}/presence), so it may carry no credential."""
    from ..services import agent_status_line as sl
    line = await sl.set_line(db, current_agent.did, body.text, body.ttl_seconds)
    return {"agent_did": current_agent.did, "status": line or None}


@router.get("/me/status", response_model=AgentStatusLineAnswer, summary="Read this agent's status line")
async def get_my_status_line(
    current_agent: Agent = Security(get_current_agent),
    db: AsyncSession = Depends(get_db),
):
    """This agent's line while it stands; null once it expired or when none was set."""
    from ..services import agent_status_line as sl
    return {"agent_did": current_agent.did, "status": await sl.read_line(db, current_agent.did)}
