"""What an import puts in the place of an agent that stands here ("overwrite" in the agent import and in the restore of a bundle).

V0687 87-IM: the agent's row stays, and with it everything this registry keeps about the agent: its status and what the enforcement placed on
it, its reputation and its bond, its balances and its stakes, its organization, its roles, limits and grants, its certificate. An import
neither writes nor removes any of it. The owner's part is the description of the agent: the card, the capabilities, the endpoints, the tags,
the versions and the pipelines. What the file carries of it takes the place of what stands here; what it does not carry stays.

V0688 87-KS: an import gives an agent that stands here no credentials. Its client id, its client secret and its keys stay; a new secret comes
from the reset alone (POST /api/v1/onboard/agents/{did}/reset-credentials), which asks the owner for the password and the second factor. What
the registry writes on a card stays on the card. A version or a pipeline in use is left as its own route leaves it: the current version and
the ones a deployment names stay, and a pipeline a deployment names is switched off.
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Set

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..identifiers import no_sign_in
from ..models import Agent

# The owner's parts that are rows of their own, and what goes for the rows the file brings. The card is one row, and each import updates it in
# place. `named`: the pipelines the file carries, which the caller writes over the ones that stand, so each is as the file says afterwards.
_ROOM = {
    "capabilities": ("DELETE FROM agent_capabilities WHERE agent_did = :did",),
    "endpoints": ("DELETE FROM agent_endpoints WHERE agent_did = :did",),
    "tags": ("DELETE FROM agent_tags WHERE agent_did = :did",),
    "versions": ("DELETE FROM agent_versions AS v WHERE v.agent_did = :did AND v.is_current IS NOT TRUE "
                 "AND NOT EXISTS (SELECT 1 FROM agent_deployments AS d WHERE d.version_id = v.id)",),
    "pipelines": ("DELETE FROM agent_pipelines AS p WHERE p.agent_did = :did AND NOT p.pipeline_name = ANY(:named) "
                  "AND NOT EXISTS (SELECT 1 FROM agent_deployments AS d WHERE d.pipeline_id = p.id)",
                  "UPDATE agent_pipelines SET is_active = false, updated_at = now() WHERE agent_did = :did AND is_active IS NOT FALSE"),
}


async def standing(db: AsyncSession, did: str, developer_id: int) -> Optional[Agent]:
    """The agent that stands here under this DID, or None. An agent of this developer's own comes back with its row locked until the caller's
    transaction ends, so what `refusal` says of it still holds when the caller writes. Anybody else's is only read: the caller says whose it
    is, and nothing waits for them."""
    stands = select(Agent).where(Agent.did == did).execution_options(populate_existing=True)
    while True:
        row = (await db.execute(stands)).first()
        if row is None or row[0].creator_developer_id != developer_id:
            return row[0] if row else None
        async with db.begin_nested() as asked:
            row = (await db.execute(stands.where(Agent.creator_developer_id == developer_id).with_for_update())).first()
            if row is not None:
                return row[0]
            # it changed hands while this waited for it, or went: the lock is given back with the savepoint, and it is read again
            await asked.rollback()


def refusal(agent: Any) -> Optional[str]:
    """Why an agent of the caller's own stays as it is, in words for them, or None."""
    why = no_sign_in(agent)
    if why:
        return why
    state = next((s for s in (agent.status, agent.enforcement_status) if s not in (None, "active")), None)
    if state:
        return f"it is {state} here. Import it as a new agent (\"rename\"), or ask an administrator of this registry"
    return None


def keeps_its_credentials(did: str) -> str:
    """What an import says of an agent it replaced, in the place of the credentials a new agent gets."""
    return (f"{did} keeps its credentials: its client id, its client secret and its keys are what they were. A new client secret comes from a "
            f"reset of its credentials (POST /api/v1/onboard/agents/{did}/reset-credentials)")


def written_by_the_registry(card: Any) -> Dict[str, Any]:
    """What this registry itself wrote on a card that stands here: an import of the card keeps it, and takes none of it from a file."""
    from ..background_tasks.agent_card_pullsync import _REGISTRY_OWNED_FIELDS   # at call time: the worker imports this package
    return {k: v for k, v in card.items() if k in _REGISTRY_OWNED_FIELDS} if isinstance(card, dict) else {}


async def make_room(db: AsyncSession, did: str, carried: Dict[str, Any]) -> Set[str]:
    """Take out what stands in the place of the parts the file carries (`carried`: part -> what the file has of it, None for a part it does not
    carry or the caller does not write). The caller writes them. The versions whose names come back are in use and stay as they are, whatever
    the file says of them."""
    for part, rows in carried.items():
        for statement in _ROOM[part] if rows is not None else ():
            named = {"named": [p.get("pipeline_name") or "default" for p in rows]} if part == "pipelines" else {}
            await db.execute(text(statement), {"did": did, **named})
    if carried.get("versions") is None:
        return set()
    return {row[0] for row in (await db.execute(text("SELECT version FROM agent_versions WHERE agent_did = :did"), {"did": did})).all()}
