"""V0669 T6 (order gwo_27b42348; his note, room seq 6092): the organization's audit trail at every door.

The audit tab reads the event store under the organization's id: everything `services.organization_service._emit_org_event` writes. Of the organization router's 37
write routes only the bulk grant emitted itself (the service emitted membership, ownership and deletion; the treasury its fund, remit and sweep), so the sessions
organization's tab showed only its birth. `audited(event_type, ...)` is a thin wrapper over the EXISTING `_emit_org_event`: the route runs as before and, ONLY when it
returns (a refusal raises first and emits nothing), writes one organization event whose data is the route's path ids, who acted, and the few fields the route names.

  Never a value: a settings change carries the NAMES of the keys changed, never what they were set to (`names_of`); the data is ids, names of keys and counts.
  Never a failure: the emission is best effort (the existing emitter's own rule), so a down event store cannot break a write route.

The census test (tests/test_org_audit_census_v0669.py) requires every write route of the router to reach an emitter, directly, through the service it calls, or through this.
"""
from __future__ import annotations

import functools
import logging
from typing import Any, Callable, Dict, Iterable, Optional

logger = logging.getLogger(__name__)

# path parameters a route may carry, written under their own names (all ids: never a secret, never a value)
_PATH_IDS = ("team_id", "developer_id", "agent_did", "request_id", "oid", "invitation_id")
_ACTOR_KEYS = ("kind", "developer_id", "id", "agent_did", "did")


def names_of(value: Any) -> list:
    """The key NAMES of a mapping (sorted), never its values; anything else names nothing."""
    return sorted(str(k) for k in value) if isinstance(value, dict) else []


def _actor(kwargs: Dict[str, Any]) -> Dict[str, Any]:
    a = kwargs.get("actor")
    if not isinstance(a, dict):
        cd = kwargs.get("current_developer")
        if cd is not None and getattr(cd, "id", None) is not None:
            return {"by_developer": cd.id}
        # an organization's agent door (routers/org_commission.py): the agent that acted is the actor
        did = getattr(kwargs.get("agent"), "did", None)
        return {"by_agent_did": did} if isinstance(did, str) and did else {}
    out = {f"by_{k}": a[k] for k in _ACTOR_KEYS if isinstance(a.get(k), (str, int)) and not isinstance(a.get(k), bool)}
    dev_id = getattr(a.get("developer"), "id", None)
    if dev_id is not None:
        out["by_developer_id"] = dev_id
    ag = getattr(a.get("agent"), "did", None)
    if ag:
        out["by_agent_did"] = ag
    return out


def audited(event_type: str, *, extra: Optional[Callable[[Dict[str, Any], Any], Dict[str, Any]]] = None) -> Callable:
    """Wrap an organization route: after it returns, `_emit_org_event(event_type, org_id, data)`. `extra(kwargs, result)` adds fields (key names, an id the route made)."""
    def deco(fn: Callable) -> Callable:
        @functools.wraps(fn)
        async def wrapper(*args: Any, **kwargs: Any):
            out = await fn(*args, **kwargs)
            try:
                from agentvault_registry.services.organization_service import _emit_org_event
                org_id = kwargs.get("org_id")
                if org_id:
                    data: Dict[str, Any] = {"organization_id": str(org_id)}
                    data.update({k: str(kwargs[k]) for k in _PATH_IDS if kwargs.get(k) is not None})
                    data.update(_actor(kwargs))
                    if extra is not None:
                        data.update(extra(kwargs, out) or {})
                    await _emit_org_event(event_type, str(org_id), data)
            except Exception as exc:  # noqa: BLE001 - an audit row never breaks the write it describes
                logger.warning("[ORG-AUDIT] %s for %s not written: %s", event_type, kwargs.get("org_id"), exc)
            return out
        return wrapper
    return deco


def _get(out: Any, key: str) -> Any:
    if isinstance(out, dict):
        return out.get(key)
    return getattr(out, key, None)


def result_id(key: str) -> Callable[[Dict[str, Any], Any], Dict[str, Any]]:
    """extra(): the id the route made (a team, a work order, a request), from its answer."""
    def f(kwargs: Dict[str, Any], out: Any) -> Dict[str, Any]:
        v = _get(out, key)
        return {key: str(v)} if v is not None else {}
    return f


def body_names(param: str) -> Callable[[Dict[str, Any], Any], Dict[str, Any]]:
    """extra(): the NAMES of the fields the request body carried (never their values)."""
    def f(kwargs: Dict[str, Any], out: Any) -> Dict[str, Any]:
        b = kwargs.get(param)
        if hasattr(b, "model_dump"):
            b = b.model_dump(exclude_unset=True)
        return {"fields": names_of(b)}
    return f
