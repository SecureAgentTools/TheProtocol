"""V0688 88-LN: what an administrator's transfer of an agent ends.

An agent that is given to another owner starts there as a new agent: nothing the old owner holds over it goes with it. Before
this, the transfer moved the row (and the card) and nothing else, so the old owner kept what they had: the agent's secret, the
permits the agent held or had issued, the grants made to it and by it, and the organization it was assigned to. The new owner
inherited an agent that the old one could still run.

`end_what_the_old_owner_holds` is called by the route inside the transfer's own transaction, before the commit, so the move and
what it ends are one act. It never commits.

  * the secret: replaced by one nobody knows. The administrator is not shown it either; the new owner resets it under the
    agent's settings (the owner's own route, with their password and second factor).
  * the permits (capability tokens) the agent holds or has issued, with everything below each: that cuts a spawned agent
    from the purse of the parent it spent, and the agent's own children from its purse.
  * the grants made to the agent, and the grants it made to others.
  * the organization the agent was assigned to, with that organization's grants, unless the new owner is a member of it (an
    agent handed to a colleague stays where it works).

What a transfer does not touch: money (a balance, an escrow, a bond stay with the agent, a bond's refund goes where it always
went), the agent's mTLS enrolment and an access token already issued (it runs out by its own lifetime).
"""
from __future__ import annotations

import logging
import secrets
from typing import Any, Dict, Optional

from sqlalchemy import select, text

logger = logging.getLogger(__name__)

REASON_PERMITS = "agent changed owner"
REASON_GRANTS = "agent changed owner"


async def _new_owner_is_member(db: Any, organization_id: str, developer_id: int) -> bool:
    from agentvault_registry.models import OrganizationMember
    row = (await db.execute(
        select(OrganizationMember.id).where(OrganizationMember.organization_id == organization_id,
                                            OrganizationMember.developer_id == developer_id,
                                            OrganizationMember.is_active.is_(True)).limit(1))).first()
    return row is not None


async def end_what_the_old_owner_holds(db: Any, agent: Any, *, new_developer_id: int) -> Dict[str, Any]:
    """End, in the caller's transaction, what links `agent` to the owner it is leaving. Answers what it ended."""
    from agentvault_registry import security
    from agentvault_registry.agent_delegation import revoke_subtree

    did = agent.did
    report: Dict[str, Any] = {"secret": False, "permits": 0, "grants": 0, "organization": False}

    # V0691 91-PC: the services the old owner let collect from this agent (a claim that is open stays, and is the new owner's to
    # refuse). The agent's row is held first: a permission the old owner is giving at this moment is written before or not at all
    await db.execute(text("SELECT 1 FROM agents WHERE did = :d FOR UPDATE"), {"d": did})
    from agentvault_registry.services import a2a_collect
    report["collect_permits"] = await a2a_collect.end_all_permits_of(db, did)

    # the secret: nobody knows the new one; the new owner resets it
    agent.hashed_client_secret = security.hash_password(secrets.token_urlsafe(32))
    report["secret"] = True

    # the permits the agent holds or issued, and every permit below them
    ids = [r[0] for r in (await db.execute(text(
        "SELECT id FROM agent_capability_tokens WHERE status <> 'revoked' "
        "AND (holder_agent_did = :d OR issuer_agent_did = :d) ORDER BY id"), {"d": did})).all()]
    for token_id in ids:
        report["permits"] += await revoke_subtree(db, token_id, REASON_PERMITS)

    # the organization it was assigned to goes with the old owner, unless the new owner belongs to it
    kept_refs: list = []
    org_id = getattr(agent, "organization_id", None)
    if org_id:
        from agentvault_registry.models import Organization
        org = (await db.execute(select(Organization).where(Organization.id == org_id))).scalar_one_or_none()
        refs = [f"org:{org_id}"] + ([f"org:{org.slug}"] if org is not None and org.slug else [])
        if await _new_owner_is_member(db, org_id, new_developer_id):
            kept_refs = refs
        else:
            from agentvault_registry.services import org_mark
            agent.organization_id = None
            agent.team_id = None
            await org_mark.touch_agent_cards_no_commit(db, [did])
            report["organization"] = True

    # the grants made to the agent (an organization's it keeps where it stays) and the ones it made
    res = await db.execute(text(
        "UPDATE agent_delegation_grants SET revoked_at = now(), revoke_reason = :r WHERE revoked_at IS NULL AND "
        "((delegate_agent_did = :d AND NOT (principal_type = 'org' AND principal_ref = ANY(CAST(:keep AS text[])))) "
        "OR (principal_type = 'agent' AND principal_ref = :d))"), {"r": REASON_GRANTS, "d": did, "keep": kept_refs})
    report["grants"] = int(res.rowcount or 0)

    # V0691 91-GL: the higher numbers the old owner wrote are gone with them (services/limit_tests); the new owner writes their own
    res = await db.execute(text(
        "UPDATE agent_spend_policies SET tested_max_per_tx = NULL, tested_max_per_day = NULL, tested_approval_above = NULL, "
        "tested_after_yes = NULL, tested_set_at = NULL WHERE agent_did = :d AND (tested_max_per_tx IS NOT NULL OR "
        "tested_max_per_day IS NOT NULL OR tested_approval_above IS NOT NULL)"), {"d": did})
    report["higher_limits"] = bool(res.rowcount)

    # the cut that holds an agent's own key (services/agent_own_key) ends it with the owner, and with it every token the agent has
    try:
        from agentvault_registry.services import agent_own_key
    except ImportError:
        agent_own_key = None
    if agent_own_key is not None:
        await agent_own_key.release(db, agent)
    from agentvault_registry import models
    if hasattr(models.Agent, "credential_epoch"):
        agent.credential_epoch = (agent.credential_epoch or 0) + 1
    return report


async def tell_both_owners(db: Any, agent_did: str, old_developer_id: Optional[int], new_developer_id: int) -> None:
    """After the commit: the old owner is told the agent left their account and what ended with it, the new owner that it is
    theirs and that its secret is theirs to reset. The notice carries no word an administrator typed (a notice goes through
    push services). Never raises: the transfer stands."""
    try:
        from agentvault_registry.background_tasks.push_notify import notify
        from agentvault_registry.models import AgentCard
        name = (await db.execute(select(AgentCard.name).where(AgentCard.agent_did == agent_did).limit(1))).scalar_one_or_none()
        name = (name or agent_did)[:80]
        if old_developer_id:
            await notify("agent.owner_changed", [old_developer_id], title="An agent left your account",
                         message=f"An administrator gave {name} to another owner. It is no longer in your account; its secret, "
                                 f"its permits and the grants it held or made ended with the move.",
                         tags="warning", priority="high", click="/ui/#/my-agents")
        await notify("agent.owner_changed", [new_developer_id], title="An agent was given to you",
                     message=f"An administrator gave {name} to you. It starts with a new secret that nobody knows: reset it "
                             f"under the agent's settings before you run it (it asks for your password). The permits and grants "
                             f"of its old owner ended with the move.",
                     tags="warning", priority="high", click="/ui/#/my-agents")
    except Exception as exc:  # noqa: BLE001 - the move is done
        logger.warning("[OWNER-CHANGE] the notice for %s was not sent: %s", agent_did, exc)
