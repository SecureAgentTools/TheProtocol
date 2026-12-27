"""V0689 89-SO: sign an agent out everywhere.

One act ends every token that speaks as the agent, and changes nothing else: the counter `agents.credential_epoch` goes up by one, in the
act's own transaction, beside its audit row. The counter is part of the fingerprint every agent token carries (`cv`,
security.agent_credential_version) and of the claim an owner's session token carries (`ce`, security.create_owner_session_token), so a token
issued before the act is refused at its next request (security.agent_token_refusal) and a token issued after it works. The client secret,
the agent's own key, its certificate, its client id and its status stay as they are: the agent signs in again as before.

Who: the agent's owner, and an administrator with the support flag, either of them with an account that is not suspended, deleted or
anonymized. Nobody else (a stranger and an agent, which the route does not admit, get nothing; a stranger gets the answer an agent that does
not exist gets). The counter is the one a release of the agent's own key and a change
of owner move too (services/agent_own_key.release, services/owner_change), and the row is locked while it moves.

No money moves, no event is emitted (nothing reads one), and the answer holds no secret and no counter value."""
from __future__ import annotations

import datetime as dt
import logging
from typing import Any, Dict, Optional

from sqlalchemy import func, select, update

from .. import identifiers, models, security
from ..core.typed_refusal import TypedRefusal
from . import act_words

logger = logging.getLogger(__name__)

ACTION = "agent.sign_out_everywhere"
TOOK_EFFECT = "at the next request of every token that speaks as this agent"
KEPT = ("client secret", "own key", "certificate")
NEXT = "the agent signs in again as before; an owner session token is minted again"


def _stamp(v: dt.datetime) -> str:
    if v.tzinfo is None:
        v = v.replace(tzinfo=dt.timezone.utc)
    return v.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def closed_account(developer: Any) -> Optional[str]:
    """Why this account may not act at all, in get_current_developer's words, or None."""
    if getattr(developer, "deleted_at", None) is not None:
        return "Account deleted"
    if getattr(developer, "is_suspended", False):
        return "Account suspended"
    if getattr(developer, "deletion_status", None) == "anonymized":
        return "Account anonymized"
    return None


def holds_support_flag(developer: Any) -> bool:
    """True for a developer who could be an administrator for this act: the platform administrator, or the support flag. The flag's whole
    check (the credential's scopes, the second factor, the password change) is security.require_admin_flag's, asked when this is true."""
    return bool(getattr(developer, "is_admin", False) or getattr(developer, "admin_support", False))


async def sign_out_everywhere(db: Any, did: str, developer: Any) -> Dict[str, Any]:
    """Move the counter of agent `did` by one and keep the act's words. The caller's session commits. Raises TypedRefusal: 401 for a suspended,
    deleted or anonymized account, 404 for a stranger and for an agent that is not there, 409 for a row without a sign-in, the administrator's
    own 403 where the flag's check refuses."""
    closed = closed_account(developer)
    if closed:
        raise TypedRefusal(401, closed, "account_closed")
    agent = (await db.execute(
        select(models.Agent).where(models.Agent.did == did).with_for_update().execution_options(populate_existing=True)
    )).scalar_one_or_none()
    owner = (agent is not None and developer is not None and agent.creator_developer_id == developer.id
             and not identifiers.is_kept_account(agent.did))
    if agent is None or not (owner or holds_support_flag(developer)):
        raise TypedRefusal(404, "No such agent", "not_found")
    if not owner:
        await security.require_admin_flag("admin_support")(current_developer=developer)   # the credential's scopes, the second factor, OPA
    no_sign_in = identifiers.no_sign_in(agent)
    if no_sign_in:
        raise TypedRefusal(409, f"Cannot sign this agent out: {no_sign_in}.", "no_sign_in")
    # one statement: the counter goes up by one whatever it holds now (NULL for an agent whose counter was never moved)
    moved = (await db.execute(
        update(models.Agent).where(models.Agent.did == did)
        .values(credential_epoch=func.coalesce(models.Agent.credential_epoch, 0) + 1).returning(models.Agent.did)
    )).first()
    if moved is None:
        raise TypedRefusal(404, "No such agent", "not_found")
    at = dt.datetime.now(dt.timezone.utc)
    actor = ("developer", str(developer.id)) if owner else act_words.administrator(developer)
    act_words.keep(db, action=ACTION, actor=actor, target_type="agent", target_id=did, words={}, severity="warning",
                   by="owner" if owner else "administrator")
    logger.warning("[SIGN-OUT-EVERYWHERE] agent %s signed out everywhere by %s %s", did, "owner" if owner else "administrator", developer.id)
    return {"agent_did": did, "signed_out_at": _stamp(at), "took_effect": TOOK_EFFECT, "kept": list(KEPT), "next": NEXT}

