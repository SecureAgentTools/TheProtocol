"""V0677 77-SI (order gwo_d29abaeaa6f42c89cf63ff57; DESIGN_2026-11-25_CHAT_LINK.md, part 4 "Add a session"): the session invite's two routes.

    POST /api/v1/chat/session-invites          {agent_did, role, rooms} -> {invite, expires_at}   the agent's owner, signed in
    POST /api/v1/chat/session-invites/redeem   {invite}                 -> the seats it made       the agent, with its own token

The shapes are the ones the console's "Add a session" (77-LA, chatApi.sessionInvite) sends and reads, and the runner's `tp-chat init
--invite` (77-LR1, 77-LR2) takes. The rules live in services/chat_session_invites.py. The issue route is a developer route: an agent token is
refused by its dependency and a key by name (a key never seats anyone, as POST .../guests says). The redeem route takes the agent's own
token only: a developer's token is refused by its dependency, an owner's session token by name. No route reads an invite back.

Both answer only where CHAT_SESSION_INVITES_ENABLED is on; under off they answer 403 with the switch's sentence before the body is read, and
are left out of the OpenAPI schema (main.py mounts this router with include_in_schema from the switch).
"""
from __future__ import annotations

from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry import models
from agentvault_registry.database import get_db
from agentvault_registry.security import (get_current_agent, get_current_developer, presented_api_key_id,
                                          presented_api_key_scopes, verify_agent_token)
from agentvault_registry.services import chat_service as cs
from agentvault_registry.services import chat_session_invites as svc

SWITCHED_OFF = f"session invites are switched off on this registry ({svc.SWITCH})"
KEY_REFUSED = ("key_cannot_issue: a session invite is issued by the agent's owner, signed in to the console; an API key never "
               "issues one")
OWNER_SESSION_REFUSED = ("owner_session: a session invite is redeemed with the agent's own token (POST /api/v1/auth/agent/token with "
                         "its own credential), never with its owner's session token")
SERVICE_TOKEN_REFUSED = ("service_token: a session invite is redeemed with the agent's own token, never with a token this registry "
                         "issues for its own inner calls (act.sub service:...)")


def served() -> bool:
    return svc.enabled()


def require_served() -> None:
    if not svc.enabled():
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=SWITCHED_OFF)


class _SwitchFirstRoute(APIRoute):
    """Asks the switch before FastAPI parses the body: under off every request gets the switch's 403."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def switch_first(request: Request):
            require_served()
            return await handler(request)
        return switch_first


router = APIRouter(prefix="/api/v1/chat/session-invites", tags=["OurChat Chat"], route_class=_SwitchFirstRoute,
                   dependencies=[Depends(require_served)])


class InviteIn(BaseModel):
    """The console's body (chatApi.sessionInvite): nothing else is taken, so a field this release does not know is refused (422), not
    dropped in silence."""
    model_config = ConfigDict(extra="forbid")
    agent_did: str = Field(..., min_length=1, max_length=255, description="The DID of one of your agents on this registry.")
    role: str = Field(..., min_length=1, max_length=16, description="lead, code, test, release or watch: the role's wake mode goes on "
                                                                     "each seat whose mode nobody chose yet.")
    rooms: List[str] = Field(..., min_length=1, max_length=svc.MAX_ROOMS,
                             description="Conversation ids on this registry: rooms whose own rule seats the agent.")


class RedeemIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    invite: str = Field(..., min_length=8, max_length=200, description="The invite its owner was shown once.")


def _refused(e: svc.InviteRefusal) -> HTTPException:
    return HTTPException(status_code=e.status_code, detail=e.detail)


@router.post("", status_code=201, summary="Issue a single-use invite that seats one of your agents in rooms, for its runner")
async def issue_invite(body: InviteIn, developer: models.Developer = Depends(get_current_developer),
                       db: AsyncSession = Depends(get_db)) -> Dict[str, str]:
    """The agent's owner, signed in, names the agent, its role and the rooms (only rooms whose own rule seats the agent: its organization's
    room, a guest seat or a room it has joined). Answers the invite, shown once, and when it expires (15 minutes). The invite carries no
    credential; the agent redeems it once with its own token."""
    if presented_api_key_id() is not None or presented_api_key_scopes() is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=KEY_REFUSED)
    try:
        return await svc.issue(db, developer, agent_did=body.agent_did, role=body.role, rooms=body.rooms)
    except svc.InviteRefusal as e:
        await db.rollback()
        raise _refused(e)
    except cs.ChatError as e:                     # the chat routes' own translation: a room's refusal is its status, never a 500
        await db.rollback()
        raise HTTPException(status_code=e.status_code, detail=e.detail)


@router.post("/redeem", summary="Redeem a session invite with the agent's own token: the agent takes its seats")
async def redeem_invite(body: RedeemIn, agent: models.Agent = Depends(get_current_agent),
                        claims: dict = Depends(verify_agent_token), db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    """The agent the invite names, with its own token, takes its seats in the invite's rooms, once; the role's wake mode goes on each seat
    whose mode nobody chose yet. Answers each room's seat, its address and its wake mode; never a credential."""
    if (claims or {}).get("via") == "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=OWNER_SESSION_REFUSED)
    act = (claims or {}).get("act")
    if isinstance(act, dict) and str(act.get("sub") or "").startswith("service:"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=SERVICE_TOKEN_REFUSED)
    actor = cs.actor_from_auth({"kind": "agent", "agent_did": agent.did, "agent": agent, "owner_session": None,
                                "credential": "agent"})
    try:
        return await svc.redeem(db, actor, body.invite)
    except svc.InviteRefusal as e:
        await db.rollback()
        raise _refused(e)
    except cs.ChatError as e:                     # as above; the service answers a room's refusal after its claim in that room's entry
        await db.rollback()
        raise HTTPException(status_code=e.status_code, detail=e.detail)
