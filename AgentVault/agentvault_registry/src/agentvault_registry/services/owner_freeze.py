"""V0683 83-PH: an owner's freeze of their own agent: easy to place, harder to lift (migration 0311).

OWNER_SUSPEND_MODE off | on (default off; any other value reads as off): whether an owner may freeze their own agent.

- Placing: the owner's session and the console's confirm, as Pocket's panic asks today, so stopping a misbehaving fleet
  waits on nothing. Never an API key in this version: the owner signed in places it. It runs the
  coordinated suspension (registry status, mTLS identity, TEG account, cross-TEG block) with suspension_source "owner",
  so every rail that refuses a suspended agent refuses this one. An agent an administrator or the enforcement policy
  suspended is not frozen again: that suspension stands, and stays theirs to lift.
- Lifting: presence at the posture's floor in every mode (PHYSICAL_PRESENCE_MODE does not soften it), from a method
  enrolled BEFORE the freeze was placed, never an API key (services/physical_presence). A session alone can freeze
  (every step logged), but cannot restart what the owner stopped, nor enrol a first credential to do it. An owner lifts only an owner's freeze; an owner with no older method asks an administrator, whose
  reinstatement ends the freeze too. Nothing resumes by itself: a machine stays at rest until new work is released.
- The freeze is economic. Toward a machine there is at most a park request, where the owner asked for one
  (services/safe_park); the machine's own controller decides how it comes to rest, and its emergency stop is never
  involved.

Every act lands in the security audit log under `owner_freeze.`.
"""
from __future__ import annotations

import datetime as dt
import logging
import os
from typing import Any, Dict, Optional

from sqlalchemy import select, text

from agentvault_registry import models
from agentvault_registry.identifiers import is_kept_account

logger = logging.getLogger(__name__)

ACTION_LIFT = "agent.owner_lift"


class FreezeError(Exception):
    def __init__(self, status: int, code: str, detail: str, extra: Optional[Dict[str, Any]] = None):
        self.status, self.code, self.detail, self.extra = status, code, detail, extra or {}
        super().__init__(detail)

    def response(self) -> Any:
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=self.status, content={"code": self.code, "detail": self.detail, **self.extra})


def mode() -> str:
    return "on" if (os.getenv("OWNER_SUSPEND_MODE", "off") or "off").strip().lower() == "on" else "off"


def _stamp(v: Any) -> Optional[str]:
    if v is None:
        return None
    if v.tzinfo is None:
        v = v.replace(tzinfo=dt.timezone.utc)
    return v.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


async def owned_agent(db: Any, did: str, dev: Any, *, lock: bool = False) -> Any:
    """The developer's own agent. Anyone else's, and an agent that does not exist, get the same 404. lock: the row is
    read FOR UPDATE, as committed now (the freeze and the lift decide on it and write it in one transaction, so a
    suspension committed meanwhile by an administrator waits for them, or is read by them)."""
    q = select(models.Agent).where(models.Agent.did == did)
    if lock:
        q = q.with_for_update().execution_options(populate_existing=True)
    agent = (await db.execute(q)).scalar_one_or_none()
    # V0688 88-LN: an account the registry keeps for an organization is no one's agent to freeze, whoever made it
    if agent is None or dev is None or agent.creator_developer_id != dev.id or is_kept_account(agent.did):
        raise FreezeError(404, "not_found", "No such agent")
    return agent


async def open_freeze(db: Any, did: str) -> Optional[Dict[str, Any]]:
    row = (await db.execute(text(
        "SELECT id, placed_at, placed_by FROM agent_owner_freezes WHERE agent_did = :d AND lifted_at IS NULL "
        "ORDER BY placed_at DESC LIMIT 1"), {"d": did})).mappings().first()
    return dict(row) if row else None


async def _audit(db: Any, action: str, dev: Any, did: str, details: Dict[str, Any], outcome: str = "success") -> None:
    from agentvault_registry.services.admin_audit import _log_action
    await _log_action(db, prefix="owner_freeze", action=action, actor_type="developer", actor_id=str(dev.id),
                      target_type="agent", target_id=did, outcome=outcome,
                      severity="warning" if action == "place" else "info", details=details)


async def place(db: Any, dev: Any, agent: Any, *, reason: str) -> Dict[str, Any]:
    from agentvault_registry.services import coordinated_suspension as cs
    from agentvault_registry.services import physical_presence, safe_park
    if mode() != "on":
        raise FreezeError(409, "owner_freeze_off", "An owner's freeze is not offered on this registry (OWNER_SUSPEND_MODE); "
                                                   "nothing changed. Pocket's panic still revokes every permit.")
    if physical_presence.credential() == "api_key":
        await _audit(db, "place", dev, agent.did, {"refused": "api_key"}, outcome="failure")
        raise FreezeError(403, "owner_freeze_api_key", "An owner's freeze is placed by the owner signed in, never with an API "
                                                       "key: nothing changed")
    agent = await owned_agent(db, agent.did, dev, lock=True)
    if agent.status == "revoked":
        raise FreezeError(409, "agent_revoked", "This agent is revoked: there is nothing to freeze")
    source = getattr(agent, "suspension_source", None)
    if agent.status == "suspended":
        existing = await open_freeze(db, agent.did)
        if source == cs.SOURCE_OWNER and existing:
            return {"frozen": True, "already": True, "agent_did": agent.did, "placed_at": _stamp(existing["placed_at"])}
        if source not in (cs.SOURCE_DEVELOPER, cs.SOURCE_OWNER):
            raise FreezeError(409, "suspended_by_registry", "This agent is already suspended by the registry's administrator "
                                                            "or its enforcement policy: it is stopped, and that suspension "
                                                            "stays theirs to lift")
    text_reason = " ".join(str(reason or "").split())[:200] or "frozen by its owner"
    result = await cs.coordinated_agent_suspend(db, agent, reason=f"owner's freeze: {text_reason}", actor=dev,
                                                source=cs.SOURCE_OWNER)
    now = dt.datetime.now(dt.timezone.utc)
    await db.execute(text(
        "INSERT INTO agent_owner_freezes (agent_did, placed_at, placed_by) VALUES (:d, :t, :by)"),
        {"d": agent.did, "t": now, "by": dev.id})
    park = await safe_park.choice(db, agent.did)
    await db.commit()
    levers = {"registry": result.registry, "mtls": result.mtls, "teg": result.teg, "cross_teg": result.cross_teg}
    await _audit(db, "place", dev, agent.did, {"reason": text_reason, "levers": levers, "safe_park": park})
    logger.warning("[OWNER-FREEZE] %s frozen by its owner (developer %s): %s", agent.did, dev.id, levers)
    return {"frozen": True, "agent_did": agent.did, "placed_at": _stamp(now), "levers": levers,
            "safe_park": "freeze_and_park" if park else "freeze_only",
            "lift": "with presence from a method enrolled before this freeze (a phone, or a two-factor code)"}


def _frozen_by_owner(agent: Any, freeze: Optional[Dict[str, Any]]) -> None:
    from agentvault_registry.services import coordinated_suspension as cs
    if agent.status != "suspended" or getattr(agent, "suspension_source", None) != cs.SOURCE_OWNER or not freeze:
        raise FreezeError(409, "not_frozen_by_owner", "This agent is not frozen by its owner: an administrator's suspension "
                                                      "stays the administrator's to lift; nothing changed")


async def lift(db: Any, dev: Any, agent: Any, *, totp_code: Optional[str] = None,
               challenge_id: Optional[str] = None) -> Dict[str, Any]:
    from agentvault_registry.services import coordinated_suspension as cs
    from agentvault_registry.services import physical_presence
    agent = await owned_agent(db, agent.did, dev, lock=True)
    freeze = await open_freeze(db, agent.did)
    _frozen_by_owner(agent, freeze)
    facts = {"act": "lift the owner's freeze", "agent_did": agent.did, "freeze_id": int(freeze["id"]),
             "placed_at": _stamp(freeze["placed_at"])}
    try:
        method, device_id = await physical_presence.prove(
            db, dev, agent_did=agent.did, action_type=ACTION_LIFT, facts=facts, totp_code=totp_code,
            challenge_id=challenge_id, enrolled_before=freeze["placed_at"], title="Lift your agent's freeze",
            message=f"Lift the freeze you placed on {agent.did}")
    except physical_presence.PresenceError as e:
        if e.status != 428:
            await _audit(db, "lift", dev, agent.did, {"refused": e.code}, outcome="failure")
        raise
    # read again under the lock before the write: presence may have ended the transaction that held it
    agent = await owned_agent(db, agent.did, dev, lock=True)
    again = await open_freeze(db, agent.did)
    _frozen_by_owner(agent, again if again and again["id"] == freeze["id"] else None)
    now = dt.datetime.now(dt.timezone.utc)
    await db.execute(text(
        "UPDATE agent_owner_freezes SET lifted_at = :t, lifted_by = :by, lift_method = :m, lift_device_id = :dev "
        "WHERE id = :i AND lifted_at IS NULL"), {"t": now, "by": dev.id, "m": method, "dev": device_id, "i": freeze["id"]})
    result = await cs.coordinated_agent_reinstate(db, agent, actor=dev)
    await db.commit()
    levers = {"registry": result.registry, "mtls": result.mtls, "teg": result.teg, "cross_teg": result.cross_teg}
    await _audit(db, "lift", dev, agent.did, {"method": method, "device_id": device_id, "levers": levers})
    logger.warning("[OWNER-FREEZE] %s lifted by its owner (developer %s, %s)", agent.did, dev.id, method)
    return {"frozen": False, "agent_did": agent.did, "lifted_at": _stamp(now), "method": method, "levers": levers,
            "note": "nothing resumes by itself: a machine stays at rest until new work is released"}


async def status(db: Any, dev: Any, agent: Any) -> Dict[str, Any]:
    from agentvault_registry.services import coordinated_suspension as cs
    from agentvault_registry.services import physical_presence, safe_park
    freeze = await open_freeze(db, agent.did)
    by_owner = agent.status == "suspended" and getattr(agent, "suspension_source", None) == cs.SOURCE_OWNER
    out: Dict[str, Any] = {"mode": mode(), "agent_did": agent.did, "status": agent.status,
                           "suspension_source": getattr(agent, "suspension_source", None),
                           "frozen_by_owner": bool(by_owner and freeze),
                           "placed_at": _stamp(freeze["placed_at"]) if freeze else None,
                           "safe_park": "freeze_and_park" if await safe_park.choice(db, agent.did) else "freeze_only"}
    if by_owner and freeze:
        devices = await physical_presence.devices_before(db, dev, freeze["placed_at"])
        out["lift_methods"] = ((["device"] if devices else [])
                               + (["totp"] if physical_presence.totp_before(dev, freeze["placed_at"]) else []))
    return out
