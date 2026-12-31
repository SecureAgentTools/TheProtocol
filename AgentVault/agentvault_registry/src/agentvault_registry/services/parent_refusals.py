"""What an operator's parent refuses (V0691 90-SM: the parent's list; DESIGN_90SM, numbers 20 and 21).

An operator holds no quarantine and no licence state for its siblings: its network decides about those. So before money moves with a
registry of its own trust domain an operator asks its parent which registries the parent refuses, and refuses them too
(services/federation_license_gate.quarantined_registry). An answer stands for a short while. A parent that does not answer: its last
answer; with none, nothing changes.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select

from .. import models

logger = logging.getLogger(__name__)

PATH = "/api/v1/federation/licence/refused"
STANDS_S = 30.0          # how long an answer (or a try that got none) stands
MARK = "parent:"         # the state of a refusal that is the parent's, not this registry's own

_kept: Dict[str, Any] = {"tried": None, "rows": None}
_asking: Optional[asyncio.Lock] = None


def forget() -> None:
    """Nothing kept (tests)."""
    global _asking
    _kept.update(tried=None, rows=None)
    _asking = None


async def refused_here(db: Any) -> List[Dict[str, str]]:
    """The parent's side: every registry this one holds in quarantine or blacklisted, or whose licence has ended."""
    from .federation_license_gate import _quarantined_rows, _registry_key, licence_withdrawn
    held = {_registry_key(name): str(state).lower() for name, _td, _kind, state in await _quarantined_rows(db)}
    peers = (await db.execute(select(models.PeerRegistry).order_by(models.PeerRegistry.id))).scalars().all()
    out = []
    for peer in peers:
        state = held.get(_registry_key(peer.name)) or (None if peer.peer_type == "discovered" else await licence_withdrawn(db, peer))
        if state:
            out.append({"name": peer.name, "base_url": peer.base_url or "", "state": state})
    return out


async def _parents_rows(db: Any) -> Optional[List[Dict[str, str]]]:
    """The parent's list as last answered; None: it never answered."""
    global _asking
    if _asking is None:
        _asking = asyncio.Lock()
    async with _asking:
        if _kept["tried"] is not None and time.monotonic() - _kept["tried"] < STANDS_S:
            return _kept["rows"]
        from ..background_tasks.federation_sync import is_my_parent_frame, peer_fetch_json
        peers = (await db.execute(select(models.PeerRegistry).where(models.PeerRegistry.status == "ACTIVE"))).scalars().all()
        parent = next((p for p in peers if is_my_parent_frame(p)), None)
        if parent is None:
            return _kept["rows"]
        status, body = await peer_fetch_json(parent, PATH)
        _kept["tried"] = time.monotonic()
        rows = body.get("refused") if status == 200 and isinstance(body, dict) else None
        if isinstance(rows, list):
            _kept["rows"] = [r for r in rows if isinstance(r, dict)]
        else:
            logger.warning("[ParentRefusals] the parent's list was not read (HTTP %s): %s", status,
                           "its last answer stands" if _kept["rows"] is not None else "nothing is refused on its word")
        return _kept["rows"]


async def parent_refusal(db: Any, registry_id: Optional[str]) -> Optional[Tuple[str, str]]:
    """(peer name, "parent:<state>") when this operator's parent refuses the sibling `registry_id` (a peer's name, or the
    `registry-<slug>` id the money paths carry), else None. None on a registry that is no operator, and for anybody but a sibling."""
    if not (os.getenv("OPERATOR_DID") or "").strip():
        return None
    from ..background_tasks.federation_sync import is_my_parent_frame
    from ..core.mtls_auth import _own_trust_domain
    from .federation_license_gate import _registry_key, _url_key
    want, own = _registry_key(registry_id), (_own_trust_domain() or "").strip().lower()
    if not want or not own:
        return None
    peers = (await db.execute(select(models.PeerRegistry))).scalars().all()
    siblings = [p for p in peers if _registry_key(p.name) == want and (p.trust_domain or "").strip().lower() == own
                and not is_my_parent_frame(p)]
    if not siblings:
        return None
    for row in await _parents_rows(db) or []:
        for sibling in siblings:
            if _registry_key(row.get("name")) == want or (row.get("base_url") and _url_key(row["base_url"]) == _url_key(sibling.base_url)):
                return sibling.name, MARK + str(row.get("state") or "refused").lower()
    return None
