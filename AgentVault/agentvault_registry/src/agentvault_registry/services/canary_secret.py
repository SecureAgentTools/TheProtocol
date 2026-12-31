"""A test (canary) agent's client secret as it lies in canary_agents (V0691 90-KY point 3).

A new one is written wrapped with the key the registry wraps its own signing key with; without a passphrase there is nothing to
wrap with and it is written as it is. Both forms are read.
"""
from __future__ import annotations

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from .. import models
from .registry_card_keystore import _aesgcm_key, _decrypt_pem, _encrypt_pem


def wrapped(secret: str) -> str:
    return _encrypt_pem(secret) if _aesgcm_key() else secret


def opened(stored: str) -> str:
    return _decrypt_pem(stored)


async def follows(db: AsyncSession, agent: models.Agent, secret: str) -> None:
    """The agent has a new secret, and perhaps a new client id: its test row, where it has one, takes both in the same transaction.
    Call it before the commit of the door that made them."""
    await db.execute(update(models.CanaryAgent).where(models.CanaryAgent.agent_did == agent.did)
                     .values(client_id=agent.client_id, client_secret=wrapped(secret))
                     .execution_options(synchronize_session=False))
