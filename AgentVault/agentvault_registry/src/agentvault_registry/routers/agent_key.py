"""V0688 87-KS: the key an agent signs in with, and what its owner decides about it.

  POST /api/v1/agent/own-key                      the agent hands its key over, with its secret and the proof that it has the key
  POST /api/v1/agents/{did}/client-secret/off     its owner switches the client secret off
  POST /api/v1/agents/{did}/own-key/release       its owner releases the key

The key's record is services/agent_own_key, the statements the key signs are services/agent_sign_in. The sign-in itself is the
agent token route (routers/auth_secure), and the owner reads the key at GET /api/v1/agents/{did}/own-key (routers/agent_mtls).
Switching the client secret on again is the credential reset (routers/onboarding): a new secret, shown once.

Both acts of the owner take what the reset takes: the account's password, and its second factor where it has one. Each of the
three is a row in the security audit log, written in the act's own transaction.
"""
import logging
import secrets
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response, Security, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry import models, security
from agentvault_registry.core.typed_refusal import TypedRefusal, agent_state
from agentvault_registry.database import get_db
from agentvault_registry.identifiers import no_sign_in
from agentvault_registry.middleware.rate_limiter import shared_limiter as limiter
from agentvault_registry.security import get_current_agent, get_current_developer_unified
from agentvault_registry.services import act_words, agent_own_key, agent_sign_in, stepup
from agentvault_registry.services.owner_freeze import FreezeError, owned_agent

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/agent", tags=["Agent mTLS (IRONHAND)"])
owner_router = APIRouter(prefix="/api/v1/agents", tags=["Agent mTLS (IRONHAND)"])

SECRET_OFF = "agent.secret_off"
RELEASE_KEY = "agent.release_own_key"


class OwnKeyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    proof: str = Field(..., min_length=1, max_length=agent_sign_in.MAX_CHARS,
                       description="A JWT (RFC 7515, compact) signed with ES256 by the key itself: its header has typ own-key+jwt and "
                                   "jwk (the public key: kty EC, crv P-256, x and y); iss and sub are this agent's DID or client_id, "
                                   "aud is this address at this registry, iat and exp are at most 300 seconds apart.")
    client_secret: str = Field(..., min_length=1, max_length=512,
                               description="The agent's client secret of today. A token alone, which somebody else may have got hold of "
                                           "for a while, hands no key over: a key signs the agent in from then on.")


class OwnerConfirms(BaseModel):
    """What the owner confirms the act with, as at the credential reset."""
    model_config = ConfigDict(extra="forbid")
    password: str = Field(..., description="Your account's current password")
    totp_code: Optional[str] = Field(None, max_length=16, description="The current code of your authenticator app, where your account "
                                                                      "has one and you do not approve this on your phone instead")
    challenge_id: Optional[str] = Field(None, max_length=44, description="The id of the confirmation you approved on your phone (Pocket, "
                                                                         "Approvals): it counts once, for this act on this agent")


def _signs_in(agent: models.Agent) -> None:
    """Refuse a row that has no sign-in of its own (identifiers.no_sign_in): it has no secret to switch off and takes no key."""
    why = no_sign_in(agent)
    if why:
        raise TypedRefusal(409, f"This account does not sign in with a secret or a key of its own: {why}.", "no_sign_in")


async def _state(db: AsyncSession, agent: models.Agent) -> Dict[str, Any]:
    return {"agent_did": agent.did, "own_key": await agent_own_key.in_force(db, agent),
            "client_secret_off_at": agent_own_key.stamp(agent.secret_off_at)}


async def _card_name(db: AsyncSession, did: str) -> str:
    """The agent's name on its card; its DID where it has none."""
    return (await db.execute(select(models.AgentCard.name).where(models.AgentCard.agent_did == did).limit(1))).scalar_one_or_none() or did


@router.post("/own-key", status_code=status.HTTP_201_CREATED, summary="Hand over the key the agent made itself",
             responses={200: {"description": "This registry holds that key already."},
                        400: {"description": "The proof is refused."},
                        403: {"description": "The client secret is not the agent's."},
                        409: {"description": "This registry holds another key for the agent, or the owner released this one."}})
@limiter.limit("10/minute")
async def hand_over_own_key(request: Request, response: Response, body: OwnKeyIn, agent: models.Agent = Security(get_current_agent),
                            db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    """
    From now on this registry holds the key for the agent: the key signs the agent's sign-in (POST /api/v1/auth/agent/token), and it is
    the only key that gets a certificate for this agent. The client secret keeps working until the agent's owner switches it off.

    The proof shows that the agent has the key; this registry never sees the private half. The owner is told at once and sees the
    key on the agent's page. Only the owner can release it. The same key again answers 200 and changes nothing.
    """
    await db.refresh(agent, with_for_update=True)       # as it is now: its owner may be resetting its credentials at this moment
    _signs_in(agent)
    if agent.status in ("suspended", "revoked"):         # stopped after its token was admitted: no key is taken for it
        raise agent_state(agent.status, f"Agent account is {agent.status}")
    if not security.verify_password(body.client_secret, agent.hashed_client_secret):
        logger.warning(f"[OWN-KEY] wrong client secret for {agent.did}: no key was taken")
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="The client secret is not this agent's of today. An agent hands a key of "
                                                              "its own over with its token and its client secret.")
    did, owner_id = agent.did, agent.creator_developer_id
    key, is_new = await agent_own_key.take(db, did, agent_sign_in.proof(body.proof, agent))
    if is_new:
        act_words.keep(db, action="own_key.taken", actor=("agent", did), target_type="agent", target_id=did, words={},
                       key_id=key.key_id)
    state, name = await _state(db, agent), await _card_name(db, did)
    await db.commit()
    from agentvault_registry.routers.agent_mtls import without_an_entry
    await without_an_entry(did)
    if is_new:
        _tell_owner(owner_id, did, name, key.key_id)
    else:
        response.status_code = status.HTTP_200_OK
    return state


def _tell_owner(owner_id: int, did: str, name: str, key_id: str) -> None:
    """After the commit, best effort: the agent's page shows the key in any case."""
    from agentvault_registry.background_tasks import push_notify
    push_notify.spawn_notice(push_notify.notify(
        "security.agent_key_taken", [owner_id],
        title=f"{name} signs in with a key of its own",
        message=f"This registry holds the key {key_id} for {did} now: it signs the agent in, and no other key gets a certificate for "
                f"it. If you did not set this up, reset the agent's credentials and release the key on the agent's page.",
        tags="key", priority="high", click=f"/ui/#/agent/{did}?tab=access"))


async def _confirmed(db: AsyncSession, developer: models.Developer, agent: models.Agent, body: OwnerConfirms, *, act: str,
                     says: str, consequence: str) -> Optional[JSONResponse]:
    """None once the owner has confirmed the act; else the answer that asks for the second factor, as the reset's does."""
    if not security.verify_password(body.password, developer.hashed_password):
        logger.warning(f"[OWN-KEY] wrong password for {act} on {agent.did} by developer {developer.id}")
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Invalid password. This takes your account's current password.")
    ok, payload = await stepup.require(
        db, developer, action_type=act, action_ref=agent.did,
        facts={"action": says, "agent_did": agent.did, "agent_name": await _card_name(db, agent.did), "consequence": consequence},
        totp_code=body.totp_code, challenge_id=body.challenge_id)
    if ok:
        return None
    await db.commit()                    # the confirmation that was just asked for has to be there when the phone answers it
    return JSONResponse(status_code=status.HTTP_401_UNAUTHORIZED, content={
        "error": "step_up_required", "message": "Confirm this on your phone, or send a current authenticator code.",
        "step_up": payload})


async def _key_in_use(db: AsyncSession, agent: models.Agent) -> Any:
    """The key that takes the client secret's place, or the refusal: without one the agent could not sign in at all."""
    _signs_in(agent)
    if agent.status == "revoked":
        raise TypedRefusal(409, "This agent is revoked: it does not sign in at all.", "agent_revoked")
    key = await agent_own_key.held(db, agent.did)
    if key is None:
        raise TypedRefusal(409, "This registry holds no key of this agent's own, so the client secret is the only way it signs in. "
                                "It stays on until the agent has handed its key over and signed in with it once.", "no_own_key")
    if key.signed_in_at is None:
        raise TypedRefusal(409, f"The agent has not signed in with its key {key.key_id} yet. The client secret stays on until it has "
                                f"done so once.", "own_key_not_used_yet")
    return key


@owner_router.post("/{did}/client-secret/off", summary="Switch an agent's client secret off (its owner)",
                   responses={401: {"description": "Your second factor is asked for (step_up)."},
                              403: {"description": "The password is wrong."}, 404: {"description": "No such agent of yours."},
                              409: {"description": "The agent has not signed in with its own key yet."}})
@limiter.limit("30/hour")
async def switch_client_secret_off(request: Request, did: str, body: OwnerConfirms,
                                   developer: models.Developer = Depends(get_current_developer_unified),
                                   db: AsyncSession = Depends(get_db)):
    """
    From now on the agent signs in with its own key alone, and whoever has a copy of its client secret signs in no more. It takes a
    key this registry holds for the agent and one sign-in with it, and it ends the agent's access tokens: the agent signs in again.

    The secret is gone, not set aside. Switching it on again is the credential reset (POST
    /api/v1/onboard/agents/{did}/reset-credentials), which makes a new one; the key goes on working then. While the secret is off,
    an administrator cannot rotate it. Already off: answers the state and changes nothing.
    """
    try:
        agent = await owned_agent(db, did, developer)
        if agent.secret_off_at is not None:
            return await _state(db, agent)
        await _key_in_use(db, agent)
        asked = await _confirmed(db, developer, agent, body, act=SECRET_OFF, says="Switch the client secret off",
                                 consequence="The agent signs in with its own key alone. Its client secret stops working at once.")
        if asked is not None:
            return asked
        agent = await owned_agent(db, did, developer, lock=True)
    except FreezeError as e:
        return e.response()
    if agent.secret_off_at is None:
        key = await _key_in_use(db, agent)
        agent.hashed_client_secret = security.hash_password(secrets.token_urlsafe(48))      # of a value nobody has
        agent.secret_off_at = datetime.now(timezone.utc)
        act_words.keep(db, action=SECRET_OFF, actor=("developer", str(developer.id)), target_type="agent", target_id=did, words={},
                       severity="warning", key_id=key.key_id)
    state = await _state(db, agent)
    await db.commit()
    return state


@owner_router.post("/{did}/own-key/release", summary="Release the key an agent made itself (its owner)",
                   responses={401: {"description": "Your second factor is asked for (step_up)."},
                              403: {"description": "The password is wrong."}, 404: {"description": "No such agent of yours."},
                              409: {"description": "This registry holds no key for the agent."}})
@limiter.limit("30/hour")
async def release_own_key(request: Request, did: str, body: OwnerConfirms,
                          developer: models.Developer = Depends(get_current_developer_unified),
                          db: AsyncSession = Depends(get_db)):
    """
    The key signs the agent in no more and gets no more certificates, the agent's access tokens end at once, and its mTLS enrollment
    ends as POST /api/v1/agent/disable-mtls ends it. A certificate that is out already runs until its end, an hour at most. A released
    key is never taken again: the agent makes a new one.

    Where the client secret is switched off, the agent cannot sign in at all after this until its credentials are reset (POST
    /api/v1/onboard/agents/{did}/reset-credentials).
    """
    none_held = TypedRefusal(409, "This registry holds no key of this agent's own: there is nothing to release.", "no_own_key")
    try:
        agent = await owned_agent(db, did, developer)
        if await agent_own_key.held(db, did) is None:
            raise none_held
        asked = await _confirmed(db, developer, agent, body, act=RELEASE_KEY, says="Release the agent's own key",
                                 consequence="The key signs the agent in no more and gets no more certificates. Its access tokens end at once."
                                             + (" Its client secret is off, so it cannot sign in until you reset its credentials."
                                                if agent.secret_off_at is not None else ""))
        if asked is not None:
            return asked
        agent = await owned_agent(db, did, developer, lock=True)
    except FreezeError as e:
        return e.response()
    key = await agent_own_key.release(db, agent)
    if key is None:
        raise none_held
    from agentvault_registry.routers.agent_mtls import announce_leaving, leave, without_an_entry
    enrolled = agent.mtls_enabled
    # a suspended agent keeps its SPIFFE ID, so that its reinstatement enrolls it again: that ends here too
    old_spiffe_id = await leave(db, agent) if enrolled or agent.spiffe_id else None
    act_words.keep(db, action=RELEASE_KEY, actor=("developer", str(developer.id)), target_type="agent", target_id=did, words={},
                   severity="warning", key_id=key.key_id)
    state = await _state(db, agent)
    await db.commit()
    if enrolled:
        await without_an_entry(did)
        await announce_leaving(agent, old_spiffe_id, "own_key_released")
    return state
