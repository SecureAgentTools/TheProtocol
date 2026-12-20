"""What an import puts in the place of an agent that stands here ("overwrite" in the agent import and in the restore of a bundle).

V0687 87-IM: the agent's row stays, and with it everything this registry keeps about the agent: its status and what the enforcement placed on
it, its reputation and its bond, its balances and its stakes, its organization, its roles, limits and grants, its certificate. An import
neither writes nor removes any of it. The owner's part is the description of the agent: the card, the capabilities, the endpoints, the tags,
the versions and the pipelines. What the file carries of it takes the place of what stands here; what it does not carry stays. And the agent
gets a new secret, so the old one ends and the tokens it had with it (security.agent_credential_version). Its client id stays.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..identifiers import no_sign_in
from ..models import Agent

# The owner's parts that are rows of their own, and where they stand. The card is one row, and each import updates it in place.
PARTS = {"capabilities": "agent_capabilities", "endpoints": "agent_endpoints", "tags": "agent_tags", "versions": "agent_versions",
         "pipelines": "agent_pipelines"}


async def standing(db: AsyncSession, did: str, developer_id: int) -> Optional[Agent]:
    """The agent that stands here under this DID, or None. An agent of this developer's own comes back with its row locked until the caller's
    transaction ends, so what `refusal` says of it still holds when the caller writes. Anybody else's is only read: the caller says whose it
    is, and nothing waits for them."""
    stands = select(Agent).where(Agent.did == did).execution_options(populate_existing=True)
    while True:
        row = (await db.execute(stands)).first()
        if row is None or row[0].creator_developer_id != developer_id:
            return row[0] if row else None
        row = (await db.execute(stands.where(Agent.creator_developer_id == developer_id).with_for_update())).first()
        if row is not None:
            return row[0]
        # it changed hands between the two, or went: read again


def refusal(agent: Any) -> Optional[str]:
    """Why an agent of the caller's own stays as it is, in words for them, or None."""
    why = no_sign_in(agent)
    if why:
        return why
    state = next((s for s in (agent.status, agent.enforcement_status) if s not in (None, "active")), None)
    if state:
        return f"it is {state} here. Import it as a new agent (\"rename\"), or ask an administrator of this registry"
    return None


async def replace(db: AsyncSession, agent: Agent, *, hashed_client_secret: str, public_key_jwk: Any, carried: Dict[str, Any]) -> None:
    """Give the agent its new secret and make room for the parts the file carries (`carried`: part -> what the file has of it, None for a
    part it does not carry or the caller does not write). The caller writes them."""
    agent.hashed_client_secret = hashed_client_secret
    if public_key_jwk:
        agent.public_key_jwk = public_key_jwk
    await db.flush()
    for part, rows in carried.items():
        if rows is not None:
            await db.execute(text(f"DELETE FROM {PARTS[part]} WHERE agent_did = :did"), {"did": agent.did})
