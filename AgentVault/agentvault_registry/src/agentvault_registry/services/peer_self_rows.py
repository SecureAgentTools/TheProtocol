"""V0672 72-OP3 (order gwo_638e07c16d3571d6d28518e6): a peer row that names this registry itself is recognised as itself
(core/operator_names.is_self_peer_row), never drawn as a peer, and deactivated with a reason, never deleted.

Deleting would be wrong twice over: a deleted row is re-inserted by the next fan-out that does not recognise the name, and
only a fully deleted row triggers federation_card_gc, which hard-deletes that peer's mirrored cards (CLAUDE.md PART 1,
ghost peer rows). An INACTIVE row is matched by name and left alone.
"""
from __future__ import annotations

import datetime as dt
import logging
import os
from typing import List

logger = logging.getLogger(__name__)

SELF_REASON = "self: this row names this registry"          # peer_registries.deactivated_reason is varchar(64)


def is_self(row) -> bool:
    from agentvault_registry.core.operator_names import is_self_peer_row
    from agentvault_registry.services.registry_card_builder import federation_name
    return is_self_peer_row(getattr(row, "name", None), getattr(row, "base_url", None), env=dict(os.environ),
                            federation_name=federation_name())


async def deactivate_self_rows(db) -> List[str]:
    """Every ACTIVE peer row that names this registry: INACTIVE, with the reason and the time. Returns their names."""
    from sqlalchemy import select
    from agentvault_registry.models import PeerRegistry
    rows = (await db.execute(select(PeerRegistry).where(PeerRegistry.status == "ACTIVE"))).scalars().all()
    hit = [r for r in rows if is_self(r)]
    if not hit:
        return []
    now = dt.datetime.now(dt.timezone.utc)
    for r in hit:
        r.status = "INACTIVE"
        r.deactivated_reason = SELF_REASON
        r.deactivated_at = now
    await db.commit()
    names = [r.name for r in hit]
    logger.warning("[PeerSelf] deactivated %d peer row(s) naming this registry itself: %s", len(names), ", ".join(names))
    return names
