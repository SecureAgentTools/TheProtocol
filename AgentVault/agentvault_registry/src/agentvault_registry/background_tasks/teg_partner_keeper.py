"""V0690 90-NF: the ledger learns its partners from the registry again.

The ledger keeps the partners that were added while it ran in its cache, which has no disk: after a restart the list is empty,
and a leg a peer calls is refused until this registry happens to add that peer again (an operator's payment to its parent
until the parent pays the operator once). The registry therefore tells its own ledger:

  * at its start, every partner that may move units now, and
  * every few minutes, those the ledger's list no longer holds.

What was taken off the list stays off (reactor_helpers, teg_partners_removed): a removal is also made on another registry's
event, while the own row of that peer still reads fine, and re-adding is a grant of trust this registry makes for itself. An
act here that adds the partner ends the note. A removal the ledger never answered is made again. A deactivation's note lasts
only until the ledger has answered: this registry's own row says INACTIVE by then, and a peer's deactivation may name a
double. Peers are compared by the ledger's key, so another spelling of a name is the same partner.

Who may (`may_be_told`): an ACTIVE peer row with an address that this registry did not merely discover, whose network licence
has not ended, whose operator licence is not suspended or revoked, and that is not held in quarantine; an operator only its
own trust domain (its parent's list also gives it rows of other networks, which its ledger never held). These are the rules
under which this registry takes a partner off the list or refuses a movement of units, read here from the same places. After
the telling they are read once more, and whoever left in the meantime is taken off again.

V0692 92-CN point 4: the ledger's list of blocked agents lies in the same cache. This registry's own suspended agents are
put back on it, and one of its own that is active on two looks in a row is taken off (a lost call after a reinstatement
would leave an agent nobody abroad can pay). Agents of other registries are never touched: their home tells its own ledger.

Nothing moves. One worker of a registry does this (leader election).
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import timezone
from typing import Dict, Optional, Set, Tuple

from sqlalchemy import func, or_, select

from .. import models
from ..core.mtls_auth import _own_trust_domain
from .reactor_helpers import (
    block_agent_on_teg, note_removal_heard, partner_note_key, register_peer_partner_on_teg, remove_partner_on_teg,
    removed_partners, unblock_agent_on_teg)

logger = logging.getLogger(__name__)

INTERVAL_S = 120
_SOURCE = "partner-keeper"
_task: Optional[asyncio.Task] = None
_stop = False
_told_all = False
_listed_while_active: Set[str] = set()     # own agents the last look found listed although active (point 4 above)


async def may_be_told(db, peer) -> bool:
    """Whether this peer may stand on the ledger's list of partners now. Raises when that cannot be read."""
    from ..services.federation_license_gate import licence_withdrawn, quarantined_registry
    if peer.status != "ACTIVE" or peer.peer_type == "discovered" or not (peer.base_url or "").strip():
        return False
    if (os.getenv("OPERATOR_DID") or "").strip():
        own = _own_trust_domain()
        if not own or (peer.trust_domain or "").strip().lower() != own:
            return False
    if await quarantined_registry(db, peer.name):
        return False
    return await licence_withdrawn(db, peer) is None


async def eligible_partners(sessions) -> Dict[str, str]:
    """{the ledger's partner id: the peer's name} of everybody who may be told now. A peer whose state cannot be read is left
    out. Each call reads in a session of its own, so a second call sees what was committed since the first."""
    from ..services.cloud_provisioner import _safe_name
    out: Dict[str, str] = {}
    async with sessions() as db:
        peers = list((await db.execute(select(models.PeerRegistry).where(models.PeerRegistry.status == "ACTIVE")
                                       .order_by(models.PeerRegistry.id))).scalars().all())
        for peer in peers:
            safe = _safe_name(peer.name or "")
            try:
                if safe and await may_be_told(db, peer):
                    out[f"teg-{safe}"] = peer.name
            except Exception as exc:  # noqa: BLE001
                logger.warning("[PartnerKeeper] the state of peer '%s' cannot be read, left out: %s", peer.name, exc)
    return out


async def ledger_partners() -> Optional[Tuple[str, Set[str]]]:
    """(the ledger's own id, the partner ids it holds), or None when it cannot be asked."""
    base = os.getenv("TEG_API_BASE_URL", "http://teg-layer:8080").rstrip("/")
    key = os.getenv("TEG_ADMIN_API_KEY", "")
    if not key:
        return None
    try:
        from ..routers.teg_integration import _get_teg_client
        answer = await _get_teg_client().get(f"{base}/api/v1/cross-teg/config",
                                             headers={"Authorization": f"Bearer {key}"}, timeout=10.0)
        if answer.status_code != 200:
            logger.warning("[PartnerKeeper] the ledger's partner list answered %s", answer.status_code)
            return None
        body = answer.json()
        return str(body.get("teg_id") or ""), {str(p.get("teg_id")) for p in body["partner_tegs"]}
    except Exception as exc:  # noqa: BLE001
        logger.warning("[PartnerKeeper] the ledger's partner list cannot be read: %s", exc)
        return None


async def tell(sessions, *, everyone: bool) -> Optional[int]:
    """Tell the ledger its partners: every one (`everyone`, which also renews their addresses), else those it does not hold,
    never one that was taken off. Returns how many were told, None when the ledger or the note of removals cannot be read."""
    listed = await ledger_partners()
    removed = await removed_partners()
    if listed is None or removed is None:
        return None
    own, held = listed
    if everyone:
        logger.info("[PartnerKeeper] passed over until an act here adds them: %s", ", ".join(
            f"{row.teg_id} (taken off {row.since.astimezone(timezone.utc):%Y-%m-%dT%H:%MZ})"
            for row in removed.values()) or "nobody")
    for row in removed.values():
        # Asked without a look at the list: the ledger removes by key, and may hold the peer under another id.
        if not row.heard and await remove_partner_on_teg(row.teg_id, source_label=_SOURCE, remember=False) is not None:
            await note_removal_heard(row.teg_id)
    told = {teg_id: name for teg_id, name in (await eligible_partners(sessions)).items()
            if teg_id != own and partner_note_key(teg_id) not in removed and (everyone or teg_id not in held)}
    for name in told.values():
        async with sessions() as db:
            await register_peer_partner_on_teg(db, name, source_label=_SOURCE, act_here=False)
    if told:
        # A partner that was suspended, quarantined or deactivated while being told: its own handler may have removed it
        # before our add, so ask once more and take it off.
        still, gone = await eligible_partners(sessions), await removed_partners()
        for teg_id in told:
            if partner_note_key(teg_id) in (gone or {}):
                # Taken off while it was told: asked with its note, so that a lost call is made again. until_heard=True
                # leaves a lasting note lasting and a passing one passing.
                await remove_partner_on_teg(teg_id, source_label=_SOURCE, until_heard=True)
            elif teg_id not in still:
                await remove_partner_on_teg(teg_id, source_label=_SOURCE, remember=False)
    return len(told)


async def ledger_blocked() -> Optional[Set[str]]:
    """The DIDs on the ledger's list of blocked agents, or None when it cannot be asked."""
    base = os.getenv("TEG_API_BASE_URL", "http://teg-layer:8080").rstrip("/")
    key = os.getenv("TEG_ADMIN_API_KEY", "")
    if not key:
        return None
    try:
        from ..routers.teg_integration import _get_teg_client
        answer = await _get_teg_client().get(f"{base}/api/v1/cross-teg/admin/agents/blocklist",
                                             headers={"Authorization": f"Bearer {key}"}, timeout=10.0)
        if answer.status_code != 200:
            logger.warning("[PartnerKeeper] the ledger's blocked list answered %s", answer.status_code)
            return None
        return {str(did) for did in answer.json()["agents"]}
    except Exception as exc:  # noqa: BLE001
        logger.warning("[PartnerKeeper] the ledger's blocked list cannot be read: %s", exc)
        return None


async def keep_blocked(sessions) -> Optional[Tuple[int, int]]:
    """V0692 92-CN point 4: (how many were put back, how many taken off), or None when the list cannot be read. A table that
    cannot be read raises, and nothing was changed."""
    global _listed_while_active
    listed = await ledger_blocked()
    if listed is None:
        return None
    agent = models.Agent
    enforced = func.coalesce(agent.enforcement_status, "active")
    async with sessions() as db:
        suspended = set((await db.execute(select(agent.did).where(
            or_(agent.status == "suspended", enforced == "suspended"), agent.status != "revoked", enforced != "revoked",
        ))).scalars())
        active = set((await db.execute(select(agent.did).where(
            agent.did.in_(sorted(listed)), agent.status == "active", enforced == "active"))).scalars())
    added = removed = 0
    for did in sorted(suspended - listed):
        added += await block_agent_on_teg(did, reason="suspended at its home", source_label=_SOURCE) is not None
    for did in sorted(active & _listed_while_active):
        removed += await unblock_agent_on_teg(did, reason="active at its home", source_label=_SOURCE) is not None
    _listed_while_active = active
    return added, removed


async def _loop() -> None:
    global _told_all
    from agentvault_registry.database import AsyncSessionLocal
    from . import vitals as _vitals
    from .leader import try_acquire_leadership
    await _vitals.register("teg_partner_keeper", module=__name__, pattern="hand-rolled",
                           interval_sec=INTERVAL_S, enabled=True)
    while not _stop:
        try:
            if await try_acquire_leadership("teg_partner_keeper"):
                async with _vitals.cycle("teg_partner_keeper") as _ctx:
                    told = await tell(AsyncSessionLocal, everyone=not _told_all)
                    if told is not None:
                        _told_all = True
                    blocked = await keep_blocked(AsyncSessionLocal)
                    _ctx.note(told=told, asked=told is not None, blocked=blocked)
                if told:
                    logger.info("[PartnerKeeper] told the ledger %s partner(s)", told)
                if blocked and any(blocked):
                    logger.info("[PartnerKeeper] blocked list: %s put back, %s taken off", *blocked)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[PartnerKeeper] cycle error: %s", exc)
        await asyncio.sleep(INTERVAL_S)


async def start_teg_partner_keeper() -> None:
    global _task, _stop, _told_all, _listed_while_active
    _stop, _told_all, _listed_while_active = False, False, set()
    if _task is None:
        _task = asyncio.create_task(_loop())


async def stop_teg_partner_keeper() -> None:
    global _task, _stop
    _stop = True
    if _task:
        _task.cancel()
        _task = None
